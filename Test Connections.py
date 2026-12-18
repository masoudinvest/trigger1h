"""Connectivity test for GitHub Actions: Telegram + Bybit.
Run manually once. Prints PASS/FAIL. No secrets required for reachability test.
If TELEGRAM_BOT_TOKEN secret is set, also tests getMe (does not send a message)."""
import os, requests

H = {"User-Agent": "Mozilla/5.0 Trigger1H-Test/1.0"}

def check(name, url, params=None):
    try:
        r = requests.get(url, params=params, headers=H, timeout=20)
        body = r.text[:300].replace("\n", " ")
        print(f"{name}: HTTP {r.status_code}  ->  {body}")
        return r
    except Exception as e:
        print(f"{name}: FAIL -> {type(e).__name__}: {e}")
        return None

print("=== TEST 1: Telegram ===")
r = check("api.telegram.org", "https://api.telegram.org/")
# 404 on root = REACHABLE (good). Connection error / 403 / 503 = blocked.
tok = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
if tok:
    check("telegram getMe (token test)", f"https://api.telegram.org/bot{tok}/getMe")
else:
    print("(token secret not set yet - reachability only)")

print("\n=== TEST 2: Bybit market data ===")
r2 = check("api.bybit.com kline BTC 1H",
           "https://api.bybit.com/v5/market/kline",
           {"category": "linear", "symbol": "BTCUSDT", "interval": "60", "limit": "2"})
ok = False
if r2 is not None:
    try:
        ok = (r2.status_code == 200 and r2.json().get("retCode") == 0)
    except Exception:
        ok = False
print("Bybit result:", "PASS ✅" if ok else "FAIL ❌ (likely blocked US/cloud IP)")

print("\n=== DONE ===")
print("Telegram reachable if HTTP 404/200 above (not a connection error).")
