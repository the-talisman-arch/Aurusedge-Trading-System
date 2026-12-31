
"""
Telegram Alert Module — AurusEdge Portfolio
Sends signals, TP hits, stop hits, and macro reports to Telegram
"""

import os
import requests

TELEGRAM_TOKEN   = os.environ.get("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = "7292278692"

def send_telegram(msg, parse_mode="HTML"):
    """Send message to Telegram."""
    try:
        url  = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
        data = {
            "chat_id":    TELEGRAM_CHAT_ID,
            "text":       msg,
            "parse_mode": parse_mode,
        }
        r = requests.post(url, data=data, timeout=10)
        if r.status_code != 200:
            print(f"[TELEGRAM] Failed: {r.text}")
        return r.status_code == 200
    except Exception as e:
        print(f"[TELEGRAM] Error: {e}")
        return False

def tg_signal(engine, direction, symbol, entry, sl, tp1, tp2, lots, risk, session="", bias=""):
    """Format and send a trade entry signal."""
    arrow = "BUY" if direction.lower() == "long" else "SELL"
    emoji = "🟢" if direction.lower() == "long" else "🔴"
    msg = (
        f"{emoji} <b>ENTRY SIGNAL — {engine}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"<b>Direction:</b>  {arrow}\n"
        f"<b>Symbol:</b>     {symbol}\n"
        f"<b>Entry:</b>      {entry}\n"
        f"<b>Stop Loss:</b>  {sl}\n"
        f"<b>TP1:</b>        {tp1}\n"
        f"<b>TP2:</b>        {tp2}\n"
        f"<b>Lots:</b>       {lots}\n"
        f"<b>Risk $:</b>     ${risk:.2f}\n"
        f"<b>Session:</b>    {session}\n"
        f"<b>Bias:</b>       {bias}\n"
        f"━━━━━━━━━━━━━━━━━━━━"
    )
    send_telegram(msg)

def tg_tp1(engine, symbol, price, entry, rr):
    """TP1 hit notification."""
    msg = (
        f"🎯 <b>TP1 HIT — {engine}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"<b>Symbol:</b>   {symbol}\n"
        f"<b>TP1 Price:</b> {price}\n"
        f"<b>Entry was:</b> {entry}\n"
        f"<b>Result:</b>   +{rr}R — 50% closed\n"
        f"<b>Stop moved to breakeven</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━"
    )
    send_telegram(msg)

def tg_tp2(engine, symbol, price, risk_amt, rr):
    """TP2 full win notification."""
    pnl = risk_amt * rr
    msg = (
        f"✅ <b>FULL WIN — {engine}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"<b>Symbol:</b>   {symbol}\n"
        f"<b>TP2 Price:</b> {price}\n"
        f"<b>Result:</b>   +{rr}R\n"
        f"<b>Est. Profit:</b> +${pnl:.2f}\n"
        f"━━━━━━━━━━━━━━━━━━━━"
    )
    send_telegram(msg)

def tg_stop(engine, symbol, price, tp1_hit=False):
    """Stop loss hit notification."""
    res  = "BREAKEVEN" if tp1_hit else "STOP LOSS"
    emoji = "⚪" if tp1_hit else "❌"
    msg = (
        f"{emoji} <b>{res} HIT — {engine}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"<b>Symbol:</b>  {symbol}\n"
        f"<b>Exit:</b>    {price}\n"
        f"<b>Result:</b>  {'0R — protected' if tp1_hit else '-1R'}\n"
        f"━━━━━━━━━━━━━━━━━━━━"
    )
    send_telegram(msg)

def tg_macro(score, bias, rec, indicators, probs=None):
    """Daily macro report notification."""
    score_bar = "█" * int(abs(score) * 2)
    direction = "▲" if score > 0 else ("▼" if score < 0 else "─")
    msg = (
        f"📊 <b>DAILY GOLD MACRO REPORT</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"<b>Score:</b>  {score:+.2f}/±10  {direction}\n"
        f"<b>Bias:</b>   {bias}\n"
        f"<b>Action:</b> {rec}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
    )
    # Add indicators
    ind_map = {
        "dxy":        "DXY",
        "real_yield": "Real Yield",
        "fed_policy": "Fed Policy",
        "inflation":  "Inflation",
        "vix":        "VIX",
        "gold_etf":   "Gold ETF",
        "cot":        "COT",
        "volume":     "Volume",
    }
    for key, name in ind_map.items():
        ind = indicators.get(key, {})
        val  = ind.get("value", "N/A")
        ibias = ind.get("bias", "N/A")
        sc   = ind.get("score", 0)
        arrow = "▲" if sc > 0 else ("▼" if sc < 0 else "─")
        msg += f"{arrow} <b>{name}:</b> {val} — {ibias}\n"

    if probs:
        msg += (
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"<b>P(Stop):</b>  {probs['p_sl']}%\n"
            f"<b>P(TP1):</b>   {probs['p_tp1']}%\n"
            f"<b>P(TP2):</b>   {probs['p_tp2']}%\n"
            f"<b>Edge:</b>     {probs['edge_r']:+.3f}R\n"
        )
    msg += "━━━━━━━━━━━━━━━━━━━━"
    send_telegram(msg)

def tg_engine_start(engine, symbol, balance):
    """Engine startup notification."""
    msg = (
        f"🚀 <b>{engine} ENGINE STARTED</b>\n"
        f"<b>Symbol:</b>  {symbol}\n"
        f"<b>Balance:</b> ${balance:,.2f}\n"
        f"<b>Mode:</b>    DEMO — Auto execution ON"
    )
    send_telegram(msg)

def tg_engine_stop(engine):
    """Engine stopped notification."""
    msg = f"⛔ <b>{engine} ENGINE STOPPED</b>"
    send_telegram(msg)
