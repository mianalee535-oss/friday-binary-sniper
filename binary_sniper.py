import os
import json
import time
import requests
from datetime import datetime, timedelta, timezone

# ==========================================
# F.R.I.D.A.Y. BINARY SIGNAL ENGINE (AUDITED)
# ==========================================
TWELVEDATA_KEY = os.environ.get("TWELVEDATA_API_KEY", "").strip()
GREENAPI_TOKEN = os.environ.get("GREENAPI_TOKEN", "").strip()
GREENAPI_INSTANCE = "710722829339"
GROUP_ID = "120363434310620750@g.us"

PAIRS = ["EUR/USD", "GBP/USD"]
MUSCAT_TZ = timezone(timedelta(hours=4))
STATE_FILE = "signal_state.json"

def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {
        "status": "SCANNING",
        "market_strength": 50,
        "last_signal": None,
        "history": [],
        "hourly_signals": {},
        "updated_at": ""
    }

def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)

def check_high_impact_news(now_utc):
    try:
        url = "https://faireconomy.media"
        res = requests.get(url, timeout=10)
        if res.status_code != 200:
            return False, ""
        events = res.json()
        for ev in events:
            if ev.get("impact") != "High":
                continue
            if ev.get("country") not in ["USD", "EUR", "GBP"]:
                continue
            ev_date = ev.get("date", "")
            if not ev_date:
                continue
            dt = datetime.fromisoformat(ev_date.replace("Z", "+00:00")).astimezone(timezone.utc)
            diff_min = abs((now_utc - dt).total_seconds()) / 60.0
            if diff_min <= 30:
                return True, f"{ev.get('country')} - {ev.get('title')}"
    except Exception:
        pass
    return False, ""

def fetch_candles(symbol, interval, outputsize=60):
    url = "https://twelvedata.com"
    params = {
        "symbol": symbol,
        "interval": interval,
        "outputsize": outputsize,
        "apikey": TWELVEDATA_KEY
    }
    try:
        res = requests.get(url, params=params, timeout=12).json()
        if "values" not in res:
            return None
        candles = list(reversed(res["values"]))
        parsed = []
        for c in candles:
            parsed.append({
                "datetime": c["datetime"],
                "open": float(c["open"]),
                "high": float(c["high"]),
                "low": float(c["low"]),
                "close": float(c["close"])
            })
        return parsed
    except Exception:
        return None

def calc_ema(closes, period):
    if len(closes) < period:
        return None
    k = 2 / (period + 1)
    ema = sum(closes[:period]) / period
    for price in closes[period:]:
        ema = (price - ema) * k + ema
    return ema

def calc_rsi(closes, period=14):
    if len(closes) <= period:
        return 50.0
    gains, losses = [], []
    for i in range(1, len(closes)):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0))
        losses.append(max(-diff, 0))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))

def calc_bollinger(closes, period=20, mult=2.0):
    if len(closes) < period:
        return None, None, None
    window = closes[-period:]
    mid = sum(window) / period
    variance = sum((x - mid) ** 2 for x in window) / period
    std = variance ** 0.5
    return mid + mult * std, mid, mid - mult * std

def send_whatsapp(text):
    if not GREENAPI_TOKEN:
        return
    url = f"https://greenapi.com{GREENAPI_INSTANCE}/sendMessage/{GREENAPI_TOKEN}"
    payload = {"chatId": GROUP_ID, "message": text}
    try:
        requests.post(url, json=payload, timeout=12)
    except Exception:
        pass

def analyze_pair(symbol):
    c5 = fetch_candles(symbol, "5min", 60)
    time.sleep(1.5)
    c15 = fetch_candles(symbol, "15min", 60)
    if not c5 or not c15 or len(c5) < 30 or len(c15) < 55:
        return None

    closes_15 = [x["close"] for x in c15]
    ema20_15 = calc_ema(closes_15, 20)
    ema50_15 = calc_ema(closes_15, 50)
    price_15 = closes_15[-1]

    trend_15 = "NEUTRAL"
    if price_15 > ema20_15 > ema50_15:
        trend_15 = "BULLISH"
    elif price_15 < ema20_15 < ema50_15:
        trend_15 = "BEARISH"

    closes_5 = [x["close"] for x in c5]
    ema20_5 = calc_ema(closes_5, 20)
    rsi_5 = calc_rsi(closes_5, 14)
    rsi_prev = calc_rsi(closes_5[:-1], 14)
    bb_up, bb_mid, bb_low = calc_bollinger(closes_5, 20, 2.0)

    last = c5[-1]
    body = abs(last["close"] - last["open"])
    lower_wick = min(last["open"], last["close"]) - last["low"]
    upper_wick = last["high"] - max(last["open"], last["close"])

    strength = int(min(95, max(50, abs(rsi_5 - 50) * 1.8 + 50)))

    if trend_15 == "BULLISH":
        near_support = (last["low"] <= bb_low * 1.0003) or (last["low"] <= ema20_5 and last["close"] > ema20_5)
        rsi_ok = (rsi_5 < 42) and (rsi_5 > rsi_prev)
        wick_ok = (lower_wick >= body * 0.6) and (last["close"] >= last["open"])
        if near_support and rsi_ok and wick_ok:
            return {
                "pair": symbol,
                "direction": "UP (CALL)",
                "entry": round(last["close"], 5),
                "rsi": round(rsi_5, 1),
                "strength": strength,
                "reason": "15m Bullish EMA + 5m Support Wick Rejection + RSI Turn"
            }

    if trend_15 == "BEARISH":
        near_resist = (last["high"] >= bb_up * 0.9997) or (last["high"] >= ema20_5 and last["close"] < ema20_5)
        rsi_ok = (rsi_5 > 58) and (rsi_5 < rsi_prev)
        wick_ok = (upper_wick >= body * 0.6) and (last["close"] <= last["open"])
        if near_resist and rsi_ok and wick_ok:
            return {
                "pair": symbol,
                "direction": "DOWN (PUT)",
                "entry": round(last["close"], 5),
                "rsi": round(rsi_5, 1),
                "strength": strength,
                "reason": "15m Bearish EMA + 5m Resistance Wick Rejection + RSI Turn"
            }

    return {"pair": symbol, "direction": None, "strength": strength}

def main():
    now_utc = datetime.now(timezone.utc)
    now_muscat = now_utc.astimezone(MUSCAT_TZ)
    time_12h = now_muscat.strftime("%I:%M %p").lstrip("0")
    date_str = now_muscat.strftime("%d %b %Y")
    weekday = now_muscat.weekday()
    hour = now_muscat.hour

    state = load_state()
    state["updated_at"] = f"{date_str} {time_12h} (Muscat)"

    if weekday >= 5 or hour < 11 or hour >= 21:
        state["status"] = "SESSION CLOSED (11:00 AM - 9:00 PM)"
        state["last_signal"] = None
        save_state(state)
        print("Market window closed.")
        return

    news_blocked, news_title = check_high_impact_news(now_utc)
    if news_blocked:
        state["status"] = f"NEWS LOCK: {news_title}"
        state["last_signal"] = None
        save_state(state)
        print("Blocked by high-impact news:", news_title)
        return

    hour_key = now_muscat.strftime("%Y-%m-%d-%H")
    sent_this_hour = state.get("hourly_signals", {}).get(hour_key, 0)
    if sent_this_hour >= 2:
        state["status"] = "HOURLY CAP REACHED (MAX 2/HR)"
        save_state(state)
        print("Hourly cap reached.")
        return

    best_strength = 52
    found_signal = None

    for pair in PAIRS:
        res = analyze_pair(pair)
        time.sleep(2.0)
        if not res:
            continue
        if res.get("strength", 50) > best_strength:
            best_strength = res["strength"]
        if res.get("direction") and not found_signal:
            found_signal = res

    state["market_strength"] = best_strength

    if found_signal:
        sig_payload = {
            "pair": found_signal["pair"],
            "direction": found_signal["direction"],
            "entry": found_signal["entry"],
            "expiry": "5 MINUTES",
            "strength": found_signal["strength"],
            "time": time_12h,
            "date": date_str
        }
        state["status"] = "SIGNAL ACTIVE"
        state["last_signal"] = sig_payload
        state["history"] = ([sig_payload] + state.get("history", []))[:15]
        state["hourly_signals"] = {hour_key: sent_this_hour + 1}

        arrow = "🟢" if "UP" in found_signal["direction"] else "🔴"
        msg = (
            f"⚡ *F.R.I.D.A.Y. BINARY SNIPER* ⚡\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"📊 *Pair:* {found_signal['pair']} (LIVE - NO OTC)\n"
            f"{arrow} *Signal:* *{found_signal['direction']}*\n"
            f"⏱️ *Expiry:* 5 Minutes (Next Candle)\n"
            f"🎯 *Ref Price:* {found_signal['entry']}\n"
            f"💪 *Strength:* {found_signal['strength']}% | RSI: {found_signal['rsi']}\n"
            f"🕒 *Time:* {time_12h} (Muscat)\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"🛡️ *Rule:* Fixed $1-$2 | No Martingale"
        )
        send_whatsapp(msg)
        print("Signal sent:", sig_payload)
    else:
        state["status"] = "SCANNING LIVE MARKET"
        print("No A+ setup right now.")

    save_state(state)

if __name__ == "__main__":
    main()
