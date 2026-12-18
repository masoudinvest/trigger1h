"""
Trigger Scanner V2 - permanent - 1H - for Tabdeal professional leverage (manual execution)
Price source: Bybit USDT perps (global price). You execute manually on Tabdeal.

Pattern (from your GRASS/HYPE charts):
  - horizontal trigger (support or resistance) with >=4 touches in last 120x 1H
  - price now <=1.2% away from trigger
  - PLUS candle confirmation (pinbar / engulfing / strong body)
  - PLUS volume confirmation (spike vs 20-candle average)

Default universe: 38 liquid coins that are also on Tabdeal.
Run once:
  python3 trigger_scanner_v2.py --once
Loop forever (permanent, Telegram alerts):
  python3 trigger_scanner_v2.py --loop --interval 1800 --telegram

Telegram:
  export TELEGRAM_BOT_TOKEN="..."
  export TELEGRAM_CHAT_ID="..."
"""
import argparse, os, sys, time, json
from datetime import datetime, timezone
import requests

BASE = "https://api.bybit.com"
HEADERS = {"User-Agent": "Mozilla/5.0 HooshaBot/1.0"}

# ---- fixed coin list (chosen by me): liquid globally + available on Tabdeal ----
COIN_LIST = [
    "BTCUSDT","ETHUSDT","SOLUSDT","XRPUSDT","DOGEUSDT","ADAUSDT","LINKUSDT",
    "AVAXUSDT","DOTUSDT","TRXUSDT","LTCUSDT","BCHUSDT","NEARUSDT","ATOMUSDT",
    "ARBUSDT","OPUSDT","SUIUSDT","APTUSDT","INJUSDT","SEIUSDT","TIAUSDT",
    "WLDUSDT","FETUSDT","RENDERUSDT","GRASSUSDT","HYPEUSDT","BNBUSDT",
    "PEPEUSDT","BONKUSDT","SHIBUSDT","JUPUSDT","ONDOUSDT",
    "AAVEUSDT","UNIUSDT","FILUSDT","ETCUSDT","XLMUSDT","MNTUSDT",
]

STATE_FILE = "signals_seen.json"

def get_json(url, params=None, timeout=20):
    r = requests.get(url, params=params, headers=HEADERS, timeout=timeout)
    r.raise_for_status()
    j = r.json()
    if j.get("retCode") != 0:
        raise RuntimeError(f"Bybit error: {j}")
    return j["result"]

def _base_of(symbol):
    if symbol.endswith("USDT"):
        return symbol[:-4]
    return symbol


def _try_binance_vision(symbol, hourly):
    try:
        r = requests.get("https://data-api.binance.vision/api/v3/klines",
                         params={"symbol": symbol, "interval": "1h" if hourly else "1d", "limit": 200},
                         headers=HEADERS, timeout=20)
        if r.status_code != 200:
            return None
        out = []
        for c in r.json():
            out.append({"start": int(c[0]), "open": float(c[1]), "high": float(c[2]),
                        "low": float(c[3]), "close": float(c[4]), "vol": float(c[5])})
        return out or None
    except Exception:
        return None

def _try_kraken(base, hourly):
    cands = []
    if base == "BTC":
        cands += ["XBTUSDT", "XBTUSD", "BTCUSDT", "BTCUSD"]
    elif base == "DOGE":
        cands += ["XDGUSDT", "DOGEUSDT", "XDGUSD", "DOGEUSD"]
    cands += [f"{base}USDT", f"{base}USD"]
    interval = 60 if hourly else 1440
    for pair in cands:
        try:
            r = requests.get("https://api.kraken.com/0/public/OHLC",
                             params={"pair": pair, "interval": interval},
                             headers=HEADERS, timeout=20)
            j = r.json()
            if j.get("error"):
                continue
            res = j.get("result") or {}
            lst = next(iter(res.values()), []) if res else []
            out = []
            for c in lst:  # [time, open, high, low, close, vwap, volume, count]
                out.append({"start": int(c[0]), "open": float(c[1]), "high": float(c[2]),
                            "low": float(c[3]), "close": float(c[4]), "vol": float(c[6])})
            out.sort(key=lambda x: x["start"])
            if out:
                return out
        except Exception:
            continue
    return None

def _try_coinbase(base, hourly):
    try:
        gran = 3600 if hourly else 86400
        prod = f"{base}-USD"
        r = requests.get(f"https://api.exchange.coinbase.com/products/{prod}/candles",
                         params={"granularity": gran}, headers=HEADERS, timeout=20)
        if r.status_code != 200:
            return None
        out = []
        for c in r.json():  # [time, low, high, open, close, volume]
            out.append({"start": int(c[0]), "open": float(c[3]), "high": float(c[2]),
                        "low": float(c[1]), "close": float(c[4]), "vol": float(c[5])})
        out.sort(key=lambda x: x["start"])
        return out or None
    except Exception:
        return None

def _try_gate(base, hourly):
    try:
        pair = f"{base}_USDT"
        r = requests.get("https://api.gateio.ws/api/v4/spot/candlesticks",
                         params={"interval": "1h" if hourly else "1d",
                                 "currency_pair": pair, "limit": 200 if hourly else 100},
                         headers=HEADERS, timeout=20)
        if r.status_code != 200:
            return None
        out = []
        for c in r.json():  # [time, quote_vol, close, high, low, open, base_vol, finished]
            out.append({"start": int(c[0]) * 1000, "open": float(c[5]), "high": float(c[3]),
                        "low": float(c[4]), "close": float(c[2]), "vol": float(c[6])})
        out.sort(key=lambda x: x["start"])
        return out or None
    except Exception:
        return None

def _try_binanceus(symbol, hourly):
    try:
        r = requests.get("https://api.binance.us/api/v3/klines",
                         params={"symbol": symbol, "interval": "1h" if hourly else "1d", "limit": 200},
                         headers=HEADERS, timeout=20)
        if r.status_code != 200:
            return None
        out = []
        for c in r.json():
            out.append({"start": int(c[0]), "open": float(c[1]), "high": float(c[2]),
                        "low": float(c[3]), "close": float(c[4]), "vol": float(c[5])})
        return out or None
    except Exception:
        return None

def _try_bybit(symbol, hourly):
    try:
        res = get_json(f"{BASE}/v5/market/kline",
                       {"category": "linear", "symbol": symbol,
                        "interval": "60" if hourly else "D", "limit": 200})
        lst = sorted(res.get("list", []), key=lambda c: int(c[0]))
        out = []
        for c in lst:
            out.append({"start": int(c[0]), "open": float(c[1]), "high": float(c[2]),
                        "low": float(c[3]), "close": float(c[4]), "vol": float(c[5])})
        return out or None
    except Exception:
        return None

def get_klines(symbol, interval="60", limit=200):
    """Multi-source candles. Order: Kraken -> Coinbase -> Gate -> BinanceUS -> Bybit.
    Kraken/Coinbase work from US GitHub runners; Bybit is blocked there (403)."""
    hourly = (str(interval) == "60")
    base = _base_of(symbol)
    need = 150 if hourly else 50
    sources = [
        ("binance_vision", lambda: _try_binance_vision(symbol, hourly)),
        ("kraken", lambda: _try_kraken(base, hourly)),
        ("coinbase", lambda: _try_coinbase(base, hourly)),
        ("gate", lambda: _try_gate(base, hourly)),
        ("binanceus", lambda: _try_binanceus(symbol, hourly)),
        ("bybit", lambda: _try_bybit(symbol, hourly)),
    ]
    for name, fn in sources:
        try:
            out = fn()
        except Exception:
            out = None
        if not out or len(out) < need:
            continue
        if hourly and sum(c["vol"] for c in out[-20:]) <= 0:
            continue  # stale / zero-volume source, skip
        print(f"  [{symbol}] source={name} candles={len(out)}")
        return out[-limit:] if len(out) > limit else out
    raise RuntimeError(f"no data source worked for {symbol}")

def sma(vals, n):
    if len(vals) < n: return None
    return sum(vals[-n:]) / n

def atr(candles, n=14):
    if len(candles) < n+1: return None
    trs = []
    for i in range(1, len(candles)):
        h, l, pc = candles[i]["high"], candles[i]["low"], candles[i-1]["close"]
        trs.append(max(h-l, abs(h-pc), abs(l-pc)))
    return sum(trs[-n:]) / n if len(trs) >= n else None

def count_touches(window, level, side, tol):
    n = 0
    for c in window:
        ref = c["high"] if side=="res" else c["low"]
        if level and abs(ref-level)/level*100 <= tol:
            n += 1
    return n

def candle_info(c):
    o,h,l,cl = c["open"],c["high"],c["low"],c["close"]
    rng = h-l
    body = abs(cl-o)
    upper = h-max(o,cl)
    lower = min(o,cl)-l
    bull = cl>o
    bear = cl<o
    return {"range":rng,"body":body,"upper":upper,"lower":lower,"bull":bull,"bear":bear}

def is_hammer(c):
    f = candle_info(c)
    if f["range"]<=0: return False
    return f["lower"]>=2*max(f["body"],1e-12) and f["lower"]>=0.5*f["range"] and f["bull"]

def is_shooting(c):
    f = candle_info(c)
    if f["range"]<=0: return False
    return f["upper"]>=2*max(f["body"],1e-12) and f["upper"]>=0.5*f["range"] and f["bear"]

def is_bull_engulf(prev, cur):
    fp, fc = candle_info(prev), candle_info(cur)
    if not (fp["bear"] and fc["bull"]): return False
    if not (cur["open"] <= prev["close"]*1.002 and cur["close"] >= prev["open"]*0.998): return False
    return fc["body"] > fp["body"]*0.9

def is_bear_engulf(prev, cur):
    fp, fc = candle_info(prev), candle_info(cur)
    if not (fp["bull"] and fc["bear"]): return False
    if not (cur["open"] >= prev["close"]*0.998 and cur["close"] <= prev["open"]*1.002): return False
    return fc["body"] > fp["body"]*0.9

def is_strong_bull(c):
    f = candle_info(c)
    return f["bull"] and f["range"]>0 and f["body"]>=0.6*f["range"]

def is_strong_bear(c):
    f = candle_info(c)
    return f["bear"] and f["range"]>0 and f["body"]>=0.6*f["range"]

def daily_trend(symbol):
    try:
        d = get_klines(symbol, "D", 60)
        closes = [c["close"] for c in d]
        s = sma(closes, 50)
        if s is None: return "نامشخص"
        last = closes[-2] if len(closes)>=2 else closes[-1]
        return "صعودی (بالای SMA50)" if last>s else "نزولی (زیر SMA50)"
    except Exception:
        return "نامشخص"

def analyze(symbol, kl, tol=0.8, maxdist=1.2, touches=4, volmult=1.2):
    if len(kl) < 150:
        return None
    # last element = forming candle -> ignore it. last_closed = -2
    last = kl[-2]; prev = kl[-3]
    window = kl[-(120+3):-3]  # 120 candles before prev (pure history)
    if len(window) < 100:
        return None
    close = last["close"]
    res = max(c["high"] for c in window)
    sup = min(c["low"] for c in window)
    d_res = (res-close)/close*100
    d_sup = (close-sup)/close*100
    t_res = count_touches(window, res, "res", tol)
    t_sup = count_touches(window, sup, "sup", tol)
    # volume
    vols = [c["vol"] for c in kl[-23:-3]]  # 20 closed before last
    avgv = sum(vols)/len(vols) if vols and sum(vols)>0 else 0
    vratio = (last["vol"]/avgv) if avgv>0 else 0
    a = atr(kl[:-1], 14)
    sig = None
    if 0 <= d_res <= maxdist and t_res >= touches:
        # short candidate: need bearish confirmation
        conf = None
        if is_shooting(last): conf="پین‌بار نزولی (شوتینگ)"
        elif is_bear_engulf(prev,last): conf="انگالف نزولی"
        elif is_strong_bear(last): conf="بدنه قوی نزولی"
        if conf and vratio >= volmult:
            sig={"dir":"SHORT","level":res,"dist":d_res,"touches":t_res,"conf":conf}
    elif 0 <= d_sup <= maxdist and t_sup >= touches:
        conf = None
        if is_hammer(last): conf="پین‌بار صعودی (همر)"
        elif is_bull_engulf(prev,last): conf="انگالف صعودی"
        elif is_strong_bull(last): conf="بدنه قوی صعودی"
        if conf and vratio >= volmult:
            sig={"dir":"LONG","level":sup,"dist":d_sup,"touches":t_sup,"conf":conf}
    if not sig:
        return None
    stop_dist = None; sug_stop=None; qty_2usd=None
    if a and a>0:
        buf = a*0.25
        if sig["dir"]=="LONG":
            sug_stop = sig["level"]-buf
            stop_dist = (close-sug_stop)/close*100 if sug_stop<close else (a*0.5/close*100)
            if sug_stop>=close:
                sug_stop = close-a*0.5
                stop_dist = a*0.5/close*100
        else:
            sug_stop = sig["level"]+buf
            stop_dist = (sug_stop-close)/close*100 if sug_stop>close else (a*0.5/close*100)
            if sug_stop<=close:
                sug_stop = close+a*0.5
                stop_dist = a*0.5/close*100
        if stop_dist and stop_dist>0:
            qty_2usd = 2/(stop_dist/100*close)
    return {"symbol":symbol,"close":close,"dir":sig["dir"],"level":sig["level"],
            "dist":sig["dist"],"touches":sig["touches"],"conf":sig["conf"],
            "vratio":vratio,"atr":a,"stop":sug_stop,"stop_pct":stop_dist,
            "qty_2usd":qty_2usd,"time":datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}

def load_state():
    try:
        with open(STATE_FILE,"r") as f: return json.load(f)
    except Exception: return {}

def save_state(s):
    try:
        with open(STATE_FILE,"w") as f: json.dump(s,f)
    except Exception: pass

def send_telegram(text):
    tok=os.environ.get("TELEGRAM_BOT_TOKEN",""); chat=os.environ.get("TELEGRAM_CHAT_ID","")
    if not tok or not chat:
        print("TELEGRAM not set (BOT_TOKEN/CHAT_ID). message:\n"+text)
        return False
    try:
        r=requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                        json={"chat_id":chat,"text":text},headers=HEADERS,timeout=20)
        r.raise_for_status()
        return True
    except Exception as e:
        print("telegram failed:",e); return False



def send_bale(text):
    """Optional Bale (بله) via bot API. Only runs if secrets are set.
    Env: BALE_BOT_TOKEN, BALE_CHAT_ID"""
    tok=os.environ.get("BALE_BOT_TOKEN","").strip()
    chat=os.environ.get("BALE_CHAT_ID","").strip()
    if not tok or not chat:
        print("BALE skipped: BALE_BOT_TOKEN/BALE_CHAT_ID not set")
        return False
    try:
        r=requests.post(f"https://tapi.bale.ai/bot{tok}/sendMessage",
                        json={"chat_id":chat,"text":text},headers=HEADERS,timeout=20)
        print("Bale result:", r.status_code, r.text[:300])
        return r.status_code==200
    except Exception as e:
        print("bale failed:",e); return False

def send_sms_kavenegar(hits):
    """Optional SMS via Kavenegar. Only runs if secrets are set.
    Env: KAVENEGAR_API_KEY, SMS_RECEPTOR (09...), SMS_SENDER (optional, from panel)"""
    api_key=os.environ.get("KAVENEGAR_API_KEY","").strip()
    receptor=os.environ.get("SMS_RECEPTOR","").strip()
    sender=os.environ.get("SMS_SENDER","").strip()
    if not api_key or not receptor:
        print("SMS skipped: KAVENEGAR_API_KEY/SMS_RECEPTOR not set")
        return False
    lines=["Trigger1H:"]
    for h in hits[:3]:
        base=h["symbol"].replace("USDT","")
        lines.append(f"{base} {h['dir']} {h['dist']:.2f}% vol{h['vratio']:.1f}x")
    text=" ".join(lines)[:400]
    try:
        params={"receptor":receptor,"message":text}
        if sender:
            params["sender"]=sender
        r=requests.post(f"https://api.kavenegar.com/v1/{api_key}/sms/send.json",
                        data=params, headers=HEADERS, timeout=20)
        print("SMS result:", r.status_code, r.text[:300])
        return r.status_code==200
    except Exception as e:
        print("sms failed:",e); return False

def fmt(h, trend):
    emo="🟢 LONG" if h["dir"]=="LONG" else "🔴 SHORT"
    s=(f"{emo} {h['symbol']} (1H)\n"
       f"قیمت: {h['close']:.6g} | تریگر: {h['level']:.6g}\n"
       f"فاصله: {h['dist']:.2f}% | برخورد: {h['touches']}\n"
       f"تأیید کندل: {h['conf']}\n"
       f"حجم: {h['vratio']:.2f}x میانگین ۲۰ کندل ✅\n"
       f"روند روزانه: {trend}\n")
    if h["stop"]:
        s+=f"حد ضرر پیشنهادی: {h['stop']:.6g} (~{h['stop_pct']:.2f}%)\nتارگت 2R با استراتژی شکست-پولبک v1\n"
    if h["qty_2usd"]:
        s+=f"حجم با ریسک ۲ دلار: ~{h['qty_2usd']:.4g} واحد\n"
    s+="اجرا دستی روی تبدیل (اهرم ایزوله) + چک‌لیست ۷تایی ✅"
    return s

def scan_once(tol, maxdist, touches, volmult, symbols, with_trend=True):
    hits=[]
    for i,sym in enumerate(symbols,1):
        try:
            kl=get_klines(sym,"60",200)
            h=analyze(sym,kl,tol,maxdist,touches,volmult)
            if h:
                tr=daily_trend(sym) if with_trend else "-"
                h["trend"]=tr
                hits.append(h)
                print(f"[{i}/{len(symbols)}] {sym} *** {h['dir']} dist={h['dist']:.2f}% touches={h['touches']} {h['conf']} vol={h['vratio']:.2f}x trend={tr}")
            else:
                print(f"[{i}/{len(symbols)}] {sym} ... no")
        except Exception as e:
            print(f"[{i}/{len(symbols)}] {sym} error: {e}")
        time.sleep(0.25)
    hits.sort(key=lambda x: x["dist"])
    return hits

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--once",action="store_true",help="single scan and exit")
    ap.add_argument("--loop",action="store_true",help="permanent loop")
    ap.add_argument("--interval",type=int,default=1800,help="seconds between scans in loop")
    ap.add_argument("--tolerance",type=float,default=0.8)
    ap.add_argument("--maxdist",type=float,default=1.2)
    ap.add_argument("--touches",type=int,default=4)
    ap.add_argument("--volmult",type=float,default=1.2)
    ap.add_argument("--telegram",action="store_true")
    ap.add_argument("--symbols",type=str,default="")
    a=ap.parse_args()
    syms=[s.strip().upper() for s in a.symbols.split(",") if s.strip()] if a.symbols.strip() else COIN_LIST
    if a.once or not a.loop:
        print(f"scan {len(syms)} coins | tol={a.tolerance} maxdist={a.maxdist} touches>={a.touches} vol>={a.volmult}x")
        hits=scan_once(a.tolerance,a.maxdist,a.touches,a.volmult,syms,True)
        print(f"\n===== {len(hits)} سیگنال تأییدشده =====")
        for h in hits:
            print(fmt(h,h["trend"])+"\n---")
        if a.telegram and hits:
            send_telegram("🎯 اسکن تریگر 1H (تأیید کندل+حجم):\n\n"+"\n\n".join(fmt(h,h["trend"]) for h in hits[:10]))
        if hits:
            send_bale("🎯 اسکن تریگر 1H (تأیید کندل+حجم):\n\n"+"\n\n".join(fmt(h,h["trend"]) for h in hits[:10]))
        if hits:
            send_sms_kavenegar(hits)
        return
    # permanent loop
    print(f"permanent loop started: {len(syms)} coins every {a.interval}s. Ctrl+C to stop.")
    state=load_state()
    while True:
        try:
            hits=scan_once(a.tolerance,a.maxdist,a.touches,a.volmult,syms,True)
            now=time.time()
            fresh=[]
            for h in hits:
                key=f"{h['symbol']}_{h['dir']}_{round(h['level'],6)}"
                if key not in state or now-state[key]>6*3600:
                    fresh.append(h); state[key]=now
            save_state(state)
            if fresh and a.telegram:
                send_telegram("🎯 سیگنال جدید تریگر 1H:\n\n"+"\n\n".join(fmt(h,h["trend"]) for h in fresh[:10]))
            if fresh:
                send_bale("🎯 سیگنال جدید تریگر 1H:\n\n"+"\n\n".join(fmt(h,h["trend"]) for h in fresh[:10]))
            if fresh:
                send_sms_kavenegar(fresh)
            elif fresh:
                print(f"{len(fresh)} fresh (telegram off).")
            else:
                print("no new signals this round.")
        except Exception as e:
            print("loop error:",e)
        time.sleep(a.interval)

if __name__=="__main__":
    main()
