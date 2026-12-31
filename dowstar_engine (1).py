"""
╔══════════════════════════════════════════════════════════════╗
║         DOWSTAR — US30 ENGINE v1.0                           ║
║         Opening Range Breakout Strategy                      ║
║         Built by AurusEdge | Talisman Systems               ║
╚══════════════════════════════════════════════════════════════╝

STRATEGY LOGIC:
  1. Bias  (H1)  — EMA21 vs EMA50 (VALIDATED ON H1, not H4 — do not
                    swap this for H4 without re-backtesting)
  2. POI  (Daily) — Opening Range: High/Low formed 14:00-14:30 UTC.
                    Must be 40-250 points wide or the day is skipped.
  3. Trigger      — Candle closes beyond OR High/Low with body >=
                    30% of its own range, AND H1 bias does not
                    oppose the breakout direction
  4. Entry        — Open of the candle AFTER the breakout candle
  5. Stop         — 30% inside the Opening Range from the broken
                    boundary (NOT at the opposite OR boundary)
  6. Targets      — TP1 @ 0.8R (close 50%), TP2 @ 2.5R
  7. Session      — Force-close ALL positions by 16:00 UTC
  8. One trade per day maximum

BACKTEST RESULTS (real Wall Street 30 M5 data, 103 days):
  Full sample:     33 trades | 66.7% win rate | +0.230R expectancy
  In-sample (70%): 23 trades | 65.2% win rate | +0.209R expectancy
  Out-of-sample:   10 trades | 70.0% win rate | +0.279R expectancy
  Max drawdown:    -3.0%

  CAUTION: 33 trades is a real but still modest sample. This has
  NOT yet been validated on fresh out-of-sample data collected
  after the parameter sweep that found it. Demo validation
  (minimum 4 weeks, matching your other engines) is not optional.

REQUIREMENTS:
  pip install MetaTrader5 pandas numpy requests

SETUP:
  1. Open MT5, log into DEMO account
  2. Confirm SYMBOL below matches your broker's exact ticker
     (confirmed as "Wall Street 30" on this account — verify yours
     via: python dowstar_engine.py --find-symbols)
  3. Run: python dowstar_engine.py --status
  4. Run: python dowstar_engine.py
"""

import MetaTrader5 as mt5
import pandas as pd
import numpy as np
import requests
import time
import csv
import os as os_module
import winsound
from datetime import datetime, timezone, timedelta

# Macro gate (optional — reuses your existing macro_dashboard.py if present)
try:
    import sys, os
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from macro_dashboard import get_engine_gate
    MACRO_AVAILABLE = True
except ImportError:
    MACRO_AVAILABLE = False
    def get_engine_gate(name): return True, "Macro module not found"

# ================================================================
#  CONFIGURATION — labeled per the Phase 1-3 validated findings
# ================================================================

SYMBOL          = "Wall Street 30"     # CONFIRM exact name on your broker
TIMEFRAME       = mt5.TIMEFRAME_M5
TF_H1           = mt5.TIMEFRAME_H1     # bias timeframe — VALIDATED ON H1, not H4
CANDLES_M5      = 150
CANDLES_H1      = 100

# ---- Opening Range (POI) definition ----
OR_START_HOUR   = 14                   # UTC — validated best vs 13:00/13:30
OR_START_MIN    = 0
OR_WINDOW_MIN   = 30                   # OR window: 14:00-14:30 UTC
TRADE_END_HOUR  = 16                   # force-close by 16:00 UTC — validated best

# ---- OR quality filter ----
MIN_OR_RANGE    = 40                   # points — below this, range is noise
MAX_OR_RANGE    = 250                  # points — above this, move already happened

# ---- Breakout confirmation ----
BREAKOUT_CONF   = 1.0                  # points beyond OR boundary to count as real
MIN_BODY_RATIO  = 0.3                  # breakout candle body >= 30% of its range

# ---- Stop loss — 30% INSIDE the OR from the broken boundary ----
SL_OFFSET_PCT   = 0.3

# ---- Targets ----
TP1_RR          = 0.8                  # close 50% at 0.8R
TP2_RR          = 2.5                  # close remainder at 2.5R

# ---- Bias (H1 EMA) ----
BIAS_EMA_FAST   = 21
BIAS_EMA_SLOW   = 50

# ---- Risk ----
RISK_PCT        = 0.001                # 0.1% demo-safe mode
MAX_TRADES_DAY  = 1
MAX_DAY_DD      = 0.02                 # 2% daily drawdown limit — engine pauses

# ---- News filter ----
NEWS_BUFFER_MIN = 30
NEWS_CURRENCIES = ['USD']

# ---- Telegram Alerts ----
TELEGRAM_ENABLED    = True
TELEGRAM_BOT_TOKEN  = os_module.environ.get("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID    = "7292278692"
TELEGRAM_TIMEOUT    = 10                        # seconds — never let a slow API call stall trading

LOG_FILE        = "dowstar_log.txt"
EXECUTION_LOG   = "dowstar_execution_log.csv"   # structured demo-vs-live comparison log
ALERT_SOUND     = True

# ================================================================
#  LOGGING
# ================================================================

def log(msg, level="INFO"):
    ts   = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] [{level}] {msg}"
    print(line)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass

def beep(freq=800, dur=300):
    if ALERT_SOUND:
        try: winsound.Beep(freq, dur)
        except Exception: pass

# ================================================================
#  TELEGRAM ALERTS — entry signals, TP/SL hits, session events
#  (same integration pattern as your other engines / macro dashboard)
# ================================================================

def send_telegram(msg):
    """
    Send a message to your configured Telegram chat.
    Non-blocking failure: a Telegram outage must NEVER crash or
    stall the trading loop, so every error here is swallowed and
    logged locally instead of raised.
    """
    if not TELEGRAM_ENABLED:
        return False
    if not TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID == "YOUR_CHAT_ID_HERE":
        log("Telegram not configured — set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID "
            "at the top of the script to enable alerts.", "WARN")
        return False
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        payload = {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": f"🏛 *DowStar — US30*\n{msg}",
            "parse_mode": "Markdown",
        }
        r = requests.post(url, json=payload, timeout=TELEGRAM_TIMEOUT)
        if r.status_code != 200:
            log(f"Telegram send failed: HTTP {r.status_code} — {r.text[:200]}", "WARN")
            return False
        return True
    except Exception as e:
        log(f"Telegram send failed (non-fatal): {e}", "WARN")
        return False

def alert(msg):
    log(msg, "SIGNAL")
    beep(800,200); beep(1000,200); beep(1200,400)
    send_telegram(msg)

# ================================================================
#  EXECUTION LOGGING — slippage & latency tracking
#
#  PURPOSE: this is the specific instrumentation gap that makes
#  demo-vs-live discrepancies undiagnosable (the exact problem
#  described in the freelance job posting that prompted this build).
#  Every order_send call is timed and its requested vs actual fill
#  price is recorded here, so a live account showing losses can be
#  directly compared against demo fills for the same setups.
# ================================================================

def init_execution_log():
    """Create the execution log CSV with headers if it doesn't exist yet."""
    if not os_module.path.exists(EXECUTION_LOG):
        with open(EXECUTION_LOG, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow([
                "timestamp_sent", "timestamp_filled", "latency_ms",
                "action", "direction", "ticket",
                "requested_price", "fill_price", "slippage_points",
                "volume", "sl", "tp", "account_type", "retcode", "comment"
            ])

def log_execution(action, direction, ticket, requested_price, result,
                   sent_ts, filled_ts, volume, sl=None, tp=None):
    """
    Record one execution event (open, partial close, full close, SL modify)
    with requested vs actual fill price and round-trip latency.

    This is the data needed to answer: 'is live losing because of
    slippage, latency, spread, or something else entirely?' — without
    it, that question can't be answered, only guessed at.
    """
    try:
        latency_ms = (filled_ts - sent_ts).total_seconds() * 1000
        fill_price = getattr(result, 'price', None) if result else None
        retcode    = getattr(result, 'retcode', None) if result else None
        comment    = getattr(result, 'comment', '') if result else 'NO_RESULT'

        slippage = None
        if fill_price is not None and requested_price is not None:
            raw_slip = fill_price - requested_price
            # For shorts, a "worse" fill is a LOWER price; normalize so
            # positive slippage always means "cost you money" regardless
            # of direction.
            slippage = raw_slip if direction == 'long' else -raw_slip

        info = mt5.account_info()
        account_type = "DEMO" if (info and info.trade_mode == 0) else "LIVE/UNKNOWN"

        with open(EXECUTION_LOG, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow([
                sent_ts.isoformat(), filled_ts.isoformat(), round(latency_ms, 1),
                action, direction, ticket,
                requested_price, fill_price,
                round(slippage, 2) if slippage is not None else None,
                volume, sl, tp, account_type, retcode, comment
            ])

        if slippage is not None and abs(slippage) > 0:
            log(f"EXECUTION | {action} | Requested:{requested_price:.2f} | "
                f"Filled:{fill_price:.2f} | Slippage:{slippage:+.2f} pts | "
                f"Latency:{latency_ms:.0f}ms", "EXEC")
    except Exception as e:
        log(f"Execution logging failed (non-fatal): {e}", "WARN")

# ================================================================
#  MT5 CONNECTION
# ================================================================

def connect():
    if not mt5.initialize():
        log(f"MT5 init failed: {mt5.last_error()}", "ERROR")
        return False
    info = mt5.account_info()
    if info is None:
        log("Cannot get account info. Is MT5 logged in?", "ERROR")
        return False
    log(f"Connected | Account: {info.login} | Balance: ${info.balance:.2f} | Server: {info.server}")
    if info.trade_mode != 0:
        log("WARNING: Not a demo account. Stopping for safety.", "ERROR")
        return False
    return True

def get_balance():
    info = mt5.account_info()
    return info.balance if info else None

def get_symbol_info():
    mt5.symbol_select(SYMBOL, True)
    return mt5.symbol_info(SYMBOL)

# ================================================================
#  DATA
# ================================================================

def fetch(timeframe, n):
    mt5.symbol_select(SYMBOL, True)
    rates = mt5.copy_rates_from_pos(SYMBOL, timeframe, 0, n)
    if rates is None or len(rates) == 0:
        return None
    df = pd.DataFrame(rates)
    df['time'] = pd.to_datetime(df['time'], unit='s', utc=True)
    df.rename(columns={'open':'Open','high':'High','low':'Low','close':'Close'}, inplace=True)
    return df.reset_index(drop=True)

# ================================================================
#  BIAS ENGINE (H1 EMA) — validated timeframe, do not swap to H4
# ================================================================

def get_bias(h1_df):
    if len(h1_df) < BIAS_EMA_SLOW + 5:
        return 'neutral'
    ema_fast = h1_df['Close'].ewm(span=BIAS_EMA_FAST, adjust=False).mean().iloc[-1]
    ema_slow = h1_df['Close'].ewm(span=BIAS_EMA_SLOW, adjust=False).mean().iloc[-1]
    if ema_fast > ema_slow: return 'bullish'
    elif ema_fast < ema_slow: return 'bearish'
    return 'neutral'

# ================================================================
#  SESSION WINDOWS
# ================================================================

def in_or_window():
    """True during the Opening Range build window (14:00-14:30 UTC)."""
    now = datetime.now(timezone.utc)
    tmin = now.hour * 60 + now.minute
    start = OR_START_HOUR * 60 + OR_START_MIN
    end   = start + OR_WINDOW_MIN
    return start <= tmin < end

def in_trading_window():
    """True during the post-OR trade window (14:30-16:00 UTC)."""
    now = datetime.now(timezone.utc)
    tmin = now.hour * 60 + now.minute
    or_end = OR_START_HOUR * 60 + OR_START_MIN + OR_WINDOW_MIN
    trade_end = TRADE_END_HOUR * 60
    return or_end <= tmin < trade_end

def past_trade_end():
    now = datetime.now(timezone.utc)
    return now.hour >= TRADE_END_HOUR

# ================================================================
#  NEWS FILTER
# ================================================================

def get_news_events():
    try:
        r = requests.get("https://nfs.faireconomy.media/ff_calendar_thisweek.json", timeout=10)
        if r.status_code == 200:
            return [e for e in r.json()
                    if e.get('impact','').lower()=='high'
                    and e.get('country','') in NEWS_CURRENCIES]
    except Exception as ex:
        log(f"News fetch failed: {ex} — trading without news filter", "WARN")
    return []

def news_clear(events):
    if not events: return True
    now = datetime.now(timezone.utc)
    for e in events:
        try:
            et = datetime.fromisoformat(e.get('date','')).astimezone(timezone.utc)
            diff = abs((now - et).total_seconds() / 60)
            if diff <= NEWS_BUFFER_MIN:
                log(f"NEWS FILTER: {e.get('title','?')} in {diff:.0f} mins — skipping", "WARN")
                return False
        except Exception:
            continue
    return True

# ================================================================
#  POSITION SIZING
# ================================================================

def calc_position(entry, sl, direction, balance, sym_info):
    stop_dist = abs(entry - sl)
    if stop_dist <= 0 or stop_dist > 500:
        return None

    if direction == 'long':
        tp1 = entry + stop_dist * TP1_RR
        tp2 = entry + stop_dist * TP2_RR
    else:
        tp1 = entry - stop_dist * TP1_RR
        tp2 = entry - stop_dist * TP2_RR

    risk_amt  = balance * RISK_PCT
    point_val = sym_info.trade_contract_size * sym_info.point
    raw_lots  = risk_amt / (stop_dist * point_val) if point_val > 0 else risk_amt / stop_dist
    lots      = max(sym_info.volume_min,
                    min(sym_info.volume_max,
                        round(raw_lots / sym_info.volume_step) * sym_info.volume_step))

    return {
        'entry': round(entry, sym_info.digits), 'sl': round(sl, sym_info.digits),
        'tp1': round(tp1, sym_info.digits), 'tp2': round(tp2, sym_info.digits),
        'lots': round(lots, 2), 'risk_amt': round(risk_amt, 2),
        'stop_pts': round(stop_dist, 1), 'rr_tp1': TP1_RR, 'rr_tp2': TP2_RR,
        'digits': sym_info.digits,
    }

# ================================================================
#  MT5 ORDER EXECUTION
# ================================================================

def place_order(pos, direction):
    tick = mt5.symbol_info_tick(SYMBOL)
    if tick is None:
        log("Cannot get tick price", "ERROR"); return None
    price      = tick.ask if direction == 'long' else tick.bid
    order_type = mt5.ORDER_TYPE_BUY if direction == 'long' else mt5.ORDER_TYPE_SELL
    request = {
        "action": mt5.TRADE_ACTION_DEAL, "symbol": SYMBOL, "volume": pos['lots'],
        "type": order_type, "price": price, "sl": pos['sl'], "tp": pos['tp2'],
        "deviation": 30, "magic": 20250005, "comment": "DowStar v1.0",
        "type_time": mt5.ORDER_TIME_GTC, "type_filling": mt5.ORDER_FILLING_FOK,
    }

    sent_ts = datetime.now(timezone.utc)
    result  = mt5.order_send(request)
    filled_ts = datetime.now(timezone.utc)

    log_execution("OPEN", direction, getattr(result, 'order', None), price,
                   result, sent_ts, filled_ts, pos['lots'], sl=pos['sl'], tp=pos['tp2'])

    if result is None or result.retcode != mt5.TRADE_RETCODE_DONE:
        log(f"Order failed: {mt5.last_error()} | {getattr(result,'comment','')}", "ERROR")
        return None

    actual_fill = getattr(result, 'price', price)
    slip_note = ""
    if actual_fill != price:
        slip_note = f" | REQUESTED:{price:.2f} FILLED:{actual_fill:.2f}"

    log(f"ORDER PLACED | Ticket:{result.order} | {direction.upper()} | "
        f"Price:{actual_fill:.1f}{slip_note} | SL:{pos['sl']:.1f} | TP:{pos['tp2']:.1f} | "
        f"Lots:{pos['lots']} | Risk:${pos['risk_amt']:.2f}", "TRADE")
    return result.order

def close_partial(ticket, lots, direction):
    tick = mt5.symbol_info_tick(SYMBOL)
    if tick is None: return False
    price      = tick.bid if direction == 'long' else tick.ask
    close_type = mt5.ORDER_TYPE_SELL if direction == 'long' else mt5.ORDER_TYPE_BUY
    request = {
        "action": mt5.TRADE_ACTION_DEAL, "symbol": SYMBOL, "volume": lots,
        "type": close_type, "position": ticket, "price": price, "deviation": 30,
        "magic": 20250005, "comment": "DowStar TP1",
        "type_time": mt5.ORDER_TIME_GTC, "type_filling": mt5.ORDER_FILLING_FOK,
    }

    sent_ts = datetime.now(timezone.utc)
    result  = mt5.order_send(request)
    filled_ts = datetime.now(timezone.utc)

    # closing a long = selling, so fill direction is inverted for slippage sign
    log_execution("TP1_PARTIAL", direction, ticket, price, result, sent_ts, filled_ts, lots)

    if result is None or result.retcode != mt5.TRADE_RETCODE_DONE:
        log(f"Partial close failed: {mt5.last_error()}", "ERROR"); return False

    actual_fill = getattr(result, 'price', price)
    log(f"TP1 PARTIAL CLOSE | Lots:{lots} | Requested:{price:.1f} | Filled:{actual_fill:.1f}", "TRADE")
    return True

def modify_sl(ticket, new_sl, tp2, digits):
    request = {
        "action": mt5.TRADE_ACTION_SLTP, "symbol": SYMBOL, "position": ticket,
        "sl": round(new_sl, digits), "tp": round(tp2, digits),
    }
    result = mt5.order_send(request)
    if result is None or result.retcode != mt5.TRADE_RETCODE_DONE:
        log(f"SL modify failed: {mt5.last_error()}", "ERROR"); return False
    log(f"STOP → BREAKEVEN | New SL: {new_sl:.1f}", "TRADE")
    return True

def close_full(ticket, lots, direction, reason=""):
    tick = mt5.symbol_info_tick(SYMBOL)
    if tick is None: return False
    price      = tick.bid if direction == 'long' else tick.ask
    close_type = mt5.ORDER_TYPE_SELL if direction == 'long' else mt5.ORDER_TYPE_BUY
    request = {
        "action": mt5.TRADE_ACTION_DEAL, "symbol": SYMBOL, "volume": lots,
        "type": close_type, "position": ticket, "price": price, "deviation": 30,
        "magic": 20250005, "comment": f"DowStar {reason}",
        "type_time": mt5.ORDER_TIME_GTC, "type_filling": mt5.ORDER_FILLING_FOK,
    }

    sent_ts = datetime.now(timezone.utc)
    result  = mt5.order_send(request)
    filled_ts = datetime.now(timezone.utc)

    log_execution(f"CLOSE_{reason}", direction, ticket, price, result, sent_ts, filled_ts, lots)

    if result is None or result.retcode != mt5.TRADE_RETCODE_DONE:
        log(f"Full close failed: {mt5.last_error()}", "ERROR"); return False

    actual_fill = getattr(result, 'price', price)
    log(f"POSITION CLOSED ({reason}) | Requested:{price:.1f} | Filled:{actual_fill:.1f}", "TRADE")
    return True

def position_alive(ticket):
    positions = mt5.positions_get(ticket=ticket)
    return positions is not None and len(positions) > 0

def get_lots(ticket):
    positions = mt5.positions_get(ticket=ticket)
    return positions[0].volume if positions else None

# ================================================================
#  DAILY STATE — tracks the POI (Opening Range) for the current day
# ================================================================

class DailyState:
    def __init__(self):
        self.date      = None
        self.or_high   = None
        self.or_low    = None
        self.or_range  = None
        self.or_ready  = False
        self.traded    = False
        self.start_bal = None

    def reset(self, balance):
        today = datetime.now(timezone.utc).date()
        if self.date != today:
            self.date      = today
            self.or_high   = None
            self.or_low    = None
            self.or_range  = None
            self.or_ready  = False
            self.traded    = False
            self.start_bal = balance
            log(f"New day: {today} | Balance: ${balance:.2f} | "
                f"OR window: {OR_START_HOUR:02d}:{OR_START_MIN:02d}-"
                f"{OR_START_HOUR:02d}:{OR_START_MIN+OR_WINDOW_MIN:02d} UTC | "
                f"Trade end: {TRADE_END_HOUR:02d}:00 UTC")
            return True
        return False

    def can_trade(self, balance):
        if self.traded:
            return False, "Already traded today"
        if self.start_bal and balance < self.start_bal * (1 - MAX_DAY_DD):
            return False, "Daily drawdown limit hit"
        return True, "OK"

# ================================================================
#  TRADE STATE
# ================================================================

class Trade:
    def __init__(self): self.reset()
    def reset(self):
        self.active=False; self.ticket=None; self.direction=None
        self.entry=None; self.sl=None; self.tp1=None; self.tp2=None
        self.lots=None; self.tp1_hit=False; self.risk_amt=None; self.pos=None
    def open(self, ticket, direction, pos):
        self.active=True; self.ticket=ticket; self.direction=direction
        self.entry=pos['entry']; self.sl=pos['sl']
        self.tp1=pos['tp1']; self.tp2=pos['tp2']
        self.lots=pos['lots']; self.risk_amt=pos['risk_amt']
        self.pos=pos; self.tp1_hit=False

# ================================================================
#  MAIN ENGINE
# ================================================================

def run():
    log("=" * 60)
    log("  DOWSTAR ENGINE v1.0 — STARTING")
    log(f"  Symbol:    {SYMBOL}")
    log(f"  Strategy:  Opening Range Breakout (POI = OR High/Low)")
    log(f"  Bias TF:   H1 EMA{BIAS_EMA_FAST}/{BIAS_EMA_SLOW} (validated on H1)")
    log(f"  OR Window: {OR_START_HOUR:02d}:{OR_START_MIN:02d}-"
        f"{OR_START_HOUR:02d}:{OR_START_MIN+OR_WINDOW_MIN:02d} UTC")
    log(f"  Trade End: {TRADE_END_HOUR:02d}:00 UTC")
    log(f"  Risk:      {RISK_PCT*100:.1f}% per trade (DEMO MODE)")
    log("=" * 60)

    if not connect(): return

    init_execution_log()
    log(f"Execution log ready: {EXECUTION_LOG} (tracks requested vs filled price, "
        f"slippage, and latency on every order — use this to compare demo vs live)")

    sym_info = get_symbol_info()
    if sym_info is None:
        log(f"Cannot find {SYMBOL}. Check exact name in Market Watch.", "ERROR"); return

    log(f"Symbol | Point: {sym_info.point} | Min lot: {sym_info.volume_min} | Digits: {sym_info.digits}")

    send_telegram(
        f"✅ Engine started\n"
        f"Symbol: {SYMBOL}\n"
        f"OR Window: {OR_START_HOUR:02d}:{OR_START_MIN:02d}-"
        f"{OR_START_HOUR:02d}:{OR_START_MIN+OR_WINDOW_MIN:02d} UTC\n"
        f"Trade End: {TRADE_END_HOUR:02d}:00 UTC\n"
        f"Risk: {RISK_PCT*100:.1f}% per trade"
    )

    daily = DailyState()
    trade = Trade()
    news  = []
    last_news    = None
    last_m5_time = None
    or_bars      = []

    log("Engine live. Monitoring daily OR window...")

    while True:
        try:
            balance = get_balance()
            if balance is None:
                log("MT5 connection lost. Reconnecting...", "WARN")
                if not connect(): time.sleep(15); continue

            is_new_day = daily.reset(balance)
            if is_new_day:
                or_bars = []

            now_utc = datetime.now(timezone.utc)

            if last_news is None or (now_utc - last_news).seconds > 3600:
                news = get_news_events()
                last_news = now_utc
                log(f"News refreshed: {len(news)} high-impact USD events this week")

            m5_df = fetch(TIMEFRAME, CANDLES_M5)
            if m5_df is None:
                log("M5 data unavailable. Retrying...", "WARN")
                time.sleep(30); continue

            completed     = m5_df.iloc[:-1].copy()
            latest_m5_t   = completed['time'].iloc[-1]
            current_price = m5_df['Close'].iloc[-1]
            new_candle    = latest_m5_t != last_m5_time
            if new_candle:
                last_m5_time = latest_m5_t
                log(f"Candle | {latest_m5_t} | Price: {current_price:.1f}")

            # ── Manage open position ──────────────────────────────
            if trade.active:
                if not position_alive(trade.ticket):
                    log(f"Position {trade.ticket} closed by broker", "TRADE")
                    trade.reset(); continue

                hi = completed['High'].iloc[-1]
                lo = completed['Low'].iloc[-1]
                d  = trade.direction

                if past_trade_end():
                    lots = get_lots(trade.ticket)
                    if lots: close_full(trade.ticket, lots, d, "SESSION_END")
                    alert(f"SESSION END | Position closed at {current_price:.1f}")
                    trade.reset(); time.sleep(30); continue

                act_sl = trade.entry if trade.tp1_hit else trade.sl

                if d == 'long':
                    if lo <= act_sl:
                        lots = get_lots(trade.ticket)
                        if lots: close_full(trade.ticket, lots, d, "STOP")
                        res = "BREAKEVEN" if trade.tp1_hit else "STOP"
                        alert(f"{res} HIT | Long | Entry:{trade.entry:.1f} | Exit:{act_sl:.1f}")
                        trade.reset()
                    elif not trade.tp1_hit and hi >= trade.tp1:
                        half = round(trade.lots/2, 2)
                        sym  = get_symbol_info()
                        if half >= sym.volume_min:
                            if close_partial(trade.ticket, half, d):
                                modify_sl(trade.ticket, trade.entry, trade.tp2, trade.pos['digits'])
                                trade.tp1_hit = True
                                alert(f"TP1 HIT | Long | +{TP1_RR}R | Stop → Breakeven {trade.entry:.1f}")
                                beep(600,150); beep(900,150); beep(1200,300)
                        else:
                            close_full(trade.ticket, trade.lots, d, "TP1_FULL")
                            trade.reset()
                    elif trade.tp1_hit and hi >= trade.tp2:
                        lots = get_lots(trade.ticket)
                        if lots: close_full(trade.ticket, lots, d, "TP2")
                        alert(f"FULL WIN — TP2 HIT | Long | +{TP2_RR}R | "
                              f"Est. +${trade.risk_amt*TP2_RR:.2f}")
                        beep(500,100); beep(700,100); beep(900,100); beep(1200,400)
                        trade.reset()
                else:
                    if hi >= act_sl:
                        lots = get_lots(trade.ticket)
                        if lots: close_full(trade.ticket, lots, d, "STOP")
                        res = "BREAKEVEN" if trade.tp1_hit else "STOP"
                        alert(f"{res} HIT | Short | Entry:{trade.entry:.1f} | Exit:{act_sl:.1f}")
                        trade.reset()
                    elif not trade.tp1_hit and lo <= trade.tp1:
                        half = round(trade.lots/2, 2)
                        sym  = get_symbol_info()
                        if half >= sym.volume_min:
                            if close_partial(trade.ticket, half, d):
                                modify_sl(trade.ticket, trade.entry, trade.tp2, trade.pos['digits'])
                                trade.tp1_hit = True
                                alert(f"TP1 HIT | Short | +{TP1_RR}R | Stop → Breakeven {trade.entry:.1f}")
                                beep(600,150); beep(900,150); beep(1200,300)
                        else:
                            close_full(trade.ticket, trade.lots, d, "TP1_FULL")
                            trade.reset()
                    elif trade.tp1_hit and lo <= trade.tp2:
                        lots = get_lots(trade.ticket)
                        if lots: close_full(trade.ticket, lots, d, "TP2")
                        alert(f"FULL WIN — TP2 HIT | Short | +{TP2_RR}R | "
                              f"Est. +${trade.risk_amt*TP2_RR:.2f}")
                        beep(500,100); beep(700,100); beep(900,100); beep(1200,400)
                        trade.reset()

                time.sleep(30); continue

            # ── Outside OR + trading windows — idle ────────────────
            if not in_or_window() and not in_trading_window():
                time.sleep(60); continue

            # ── Build the Opening Range (the POI) ──────────────────
            if in_or_window() and not daily.or_ready:
                window_bars = completed[
                    (completed['time'].dt.hour == OR_START_HOUR) &
                    (completed['time'].dt.minute >= OR_START_MIN) &
                    (completed['time'].dt.minute < OR_START_MIN + OR_WINDOW_MIN)
                ]
                if len(window_bars) >= 3:
                    daily.or_high  = window_bars['High'].max()
                    daily.or_low   = window_bars['Low'].min()
                    daily.or_range = daily.or_high - daily.or_low
                    log(f"OR building (POI) | Bars: {len(window_bars)} | "
                        f"High: {daily.or_high:.1f} | Low: {daily.or_low:.1f} | "
                        f"Range: {daily.or_range:.1f} pts")
                time.sleep(30); continue

            # ── OR window just closed — validate the POI ───────────
            if not daily.or_ready and daily.or_high is not None:
                if daily.or_range < MIN_OR_RANGE:
                    log(f"OR too tight ({daily.or_range:.1f} < {MIN_OR_RANGE}). Skipping today.", "WARN")
                    daily.traded = True
                    send_telegram(f"⏭ No trade today — OR too tight ({daily.or_range:.1f} pts, "
                                  f"min {MIN_OR_RANGE})")
                elif daily.or_range > MAX_OR_RANGE:
                    log(f"OR too wide ({daily.or_range:.1f} > {MAX_OR_RANGE}). Skipping today.", "WARN")
                    daily.traded = True
                    send_telegram(f"⏭ No trade today — OR too wide ({daily.or_range:.1f} pts, "
                                  f"max {MAX_OR_RANGE})")
                else:
                    daily.or_ready = True
                    log(f"OR CONFIRMED (POI locked) | High: {daily.or_high:.1f} | "
                        f"Low: {daily.or_low:.1f} | Range: {daily.or_range:.1f} pts | "
                        f"Watching for breakout...", "SIGNAL")
                    beep(400, 200)
                    send_telegram(f"📍 POI locked\nHigh: {daily.or_high:.1f}\n"
                                  f"Low: {daily.or_low:.1f}\nRange: {daily.or_range:.1f} pts\n"
                                  f"Watching for breakout until {TRADE_END_HOUR:02d}:00 UTC")

            if not daily.or_ready or daily.traded or not in_trading_window():
                time.sleep(30); continue

            can_trade, reason = daily.can_trade(balance)
            if not can_trade:
                log(f"Trade skipped: {reason}", "WARN")
                time.sleep(30); continue

            if not news_clear(news):
                time.sleep(30); continue

            macro_ok, macro_msg = get_engine_gate('dowstar')
            if not macro_ok:
                log(f"MACRO GATE: {macro_msg}", "WARN")
                time.sleep(30); continue
            else:
                log(f"Macro: {macro_msg}")

            if not new_candle:
                time.sleep(30); continue

            # ── Breakout detection against the POI (OR High/Low) ───
            bar        = completed.iloc[-1]
            body       = abs(bar['Close'] - bar['Open'])
            cr         = bar['High'] - bar['Low']
            body_ratio = body / cr if cr > 0 else 0

            h1_df = fetch(TF_H1, CANDLES_H1)
            bias  = get_bias(h1_df.iloc[:-1]) if h1_df is not None else 'neutral'

            direction = None
            sl = None

            if (bar['Close'] > daily.or_high + BREAKOUT_CONF and
                bar['Close'] > bar['Open'] and
                body_ratio  >= MIN_BODY_RATIO and
                bias        != 'bearish'):
                direction = 'long'
                sl        = daily.or_high - daily.or_range * SL_OFFSET_PCT

            elif (bar['Close'] < daily.or_low - BREAKOUT_CONF and
                  bar['Open']  > bar['Close'] and
                  body_ratio   >= MIN_BODY_RATIO and
                  bias         != 'bullish'):
                direction = 'short'
                sl        = daily.or_low + daily.or_range * SL_OFFSET_PCT

            if direction is None:
                time.sleep(30); continue

            entry    = m5_df['Open'].iloc[-1]
            sym_info = get_symbol_info()
            pos      = calc_position(entry, sl, direction, balance, sym_info)

            if pos is None:
                log("Position calc invalid — skipping", "WARN")
                time.sleep(30); continue

            log(f"\n{'='*55}", "SIGNAL")
            log(f"  DOWSTAR ENTRY SIGNAL", "SIGNAL")
            log(f"{'='*55}", "SIGNAL")
            log(f"  Direction:    {direction.upper()}", "SIGNAL")
            log(f"  H1 Bias:      {bias.upper()}", "SIGNAL")
            log(f"  POI (OR):     {daily.or_low:.1f} — {daily.or_high:.1f} ({daily.or_range:.1f} pts)", "SIGNAL")
            log(f"  Entry:        {pos['entry']:.1f}", "SIGNAL")
            log(f"  Stop Loss:    {pos['sl']:.1f}  ({pos['stop_pts']:.1f} pts, "
                f"{SL_OFFSET_PCT*100:.0f}% inside POI)", "SIGNAL")
            log(f"  Take Profit1: {pos['tp1']:.1f}  ({pos['rr_tp1']}R)", "SIGNAL")
            log(f"  Take Profit2: {pos['tp2']:.1f}  ({pos['rr_tp2']}R)", "SIGNAL")
            log(f"  Lot Size:     {pos['lots']}", "SIGNAL")
            log(f"  Risk $:       ${pos['risk_amt']:.2f}", "SIGNAL")
            log(f"{'='*55}", "SIGNAL")

            ticket = place_order(pos, direction)
            if ticket:
                trade.open(ticket, direction, pos)
                daily.traded = True
                alert(f"ORDER PLACED | {direction.upper()} {SYMBOL} | "
                      f"Entry:{pos['entry']:.1f} | SL:{pos['sl']:.1f} | "
                      f"TP1:{pos['tp1']:.1f} | TP2:{pos['tp2']:.1f}")

        except KeyboardInterrupt:
            log("Engine stopped by user.")
            if trade.active:
                log(f"WARNING: Position {trade.ticket} may still be open on MT5.", "WARN")
                send_telegram(f"🛑 Engine stopped manually — WARNING: position "
                              f"{trade.ticket} may still be open, check MT5.")
            else:
                send_telegram("🛑 Engine stopped manually. No open position.")
            break
        except Exception as e:
            log(f"Unexpected error: {e}", "ERROR")
            send_telegram(f"⚠️ Unexpected error, engine still running: {e}")
            time.sleep(30)

        time.sleep(30)

    mt5.shutdown()
    log("DowStar engine shut down cleanly.")

# ================================================================
#  UTILITIES
# ================================================================

def find_symbols():
    if not mt5.initialize():
        print(f"MT5 init failed: {mt5.last_error()}"); return
    syms = mt5.symbols_get()
    print("\nDow/US30 symbols on your MT5:")
    print("-" * 40)
    for s in syms:
        if any(x in s.name.upper() for x in ['WALL','DOW','DJ','US30']):
            print(f"  {s.name}  —  {s.description}")
    mt5.shutdown()

# ================================================================
#  ENTRY POINT
# ================================================================

if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1 and sys.argv[1] == "--find-symbols":
        find_symbols()

    elif len(sys.argv) > 1 and sys.argv[1] == "--status":
        if not connect(): exit()
        h1   = fetch(TF_H1, CANDLES_H1)
        tick = mt5.symbol_info_tick(SYMBOL)
        now  = datetime.now(timezone.utc)
        bias = get_bias(h1.iloc[:-1]) if h1 is not None else 'N/A'
        print(f"\nDowStar Status Check")
        print(f"  Symbol:    {SYMBOL}")
        print(f"  Price:     {tick.ask:.1f}" if tick else "  Price:   N/A")
        print(f"  H1 Bias:   {bias.upper()}")
        print(f"  UTC Time:  {now.strftime('%H:%M')} UTC")
        print(f"  OR Window: {'ACTIVE' if in_or_window() else f'Inactive ({OR_START_HOUR:02d}:{OR_START_MIN:02d}-{OR_START_HOUR:02d}:{OR_START_MIN+OR_WINDOW_MIN:02d} UTC)'}")
        print(f"  Trade Win: {'ACTIVE' if in_trading_window() else f'Inactive (until {TRADE_END_HOUR:02d}:00 UTC)'}")
        mt5.shutdown()

    else:
        run()
