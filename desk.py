"""
desk.py — the Trading Desk: signal terminal · risk manager · profit-target run.
==============================================================================

Everything the 🎯 Strategy panel needs on the trading side, ported from the
AYT ATM 2.4 desk to the Windows ARIA agent:

  SIGNAL TERMINAL   Every trade the agent takes is posted here the moment the
                    MT5 order tool answers.  Signals are appended to
                    ``~/.aria/signals.jsonl`` (append-only, newest last).

  RISK MANAGER      The user's risk profile (entry mode/offset, SL %, TP %,
                    risk per trade %, max open trades, trades/day, cooldown,
                    daily-loss stop, drawdown stop, max lot).  It is enforced:
                    ``check_order()`` REFUSES an order that breaks a limit,
                    with a message that says which one and by how much.

  PROFIT TARGET     A target (percent of equity, or a cash amount) plus a
                    continuous run: the desk keeps handing the active strategy
                    to the agent, trade after trade, until the target is hit,
                    a stop rule fires, or the user presses STOP.

Nothing here touches the agent's reasoning loop.  The wiring is three hooks:
    check_order   called before an MT5 order tool runs   → allow / refuse
    observe_tool  called after  an MT5 order tool ran    → posts the signal
    prompt_block  appended to the system prompt          → the rules the
                                                           model must follow

Storage (under ``~/.aria``; ``ARIA_HOME`` overrides — tests sandbox it):
    desk.json      {"risk": {...}, "target": {...}, "day": {...}}
    signals.jsonl  one signal per line
"""
from __future__ import annotations

import csv
import io
import json
import math
import os
import re
import threading
import time
import uuid

import strategy as _strategy

# ---------------------------------------------------------------------------
# constants
# ---------------------------------------------------------------------------
RISK_DEFAULTS = {
    "enabled": True,
    "entry_mode": "market",       # market | limit
    "entry_offset_pct": 0.0,      # limit orders: how far from price, in %
    "sl_pct": 0.5,                # stop loss, % of entry price
    "tp_pct": 1.0,                # take profit, % of entry price
    "risk_per_trade_pct": 1.0,    # % of equity risked per trade
    "min_rr": 1.5,                # minimum reward:risk
    "max_open_trades": 1,
    "max_trades_per_day": 5,
    "max_trades_per_hour": 2,
    "cooldown_minutes": 15,
    "max_daily_loss_pct": 3.0,
    "max_drawdown_pct": 8.0,
    "max_lot": 1.0,
    "require_sl": True,
    "require_tp": True,
}

TARGET_DEFAULTS = {
    "enabled": True,
    "kind": "percent",            # percent | amount
    "value": 5.0,
    "max_trades": 0,              # 0 = unlimited — runs until STOP or target
    "max_loss_pct": 0.0,          # 0 = off
    "poll_seconds": 15,           # wait between checks while a trade is open
    "between_trades_seconds": 5,  # pause between runs
    "message": "",                # extra instruction sent with every run
}

# clamp ranges for normalisation (min, max)
_RISK_RANGE = {
    "entry_offset_pct": (0.0, 20.0), "sl_pct": (0.01, 50.0), "tp_pct": (0.01, 100.0),
    "risk_per_trade_pct": (0.01, 100.0), "min_rr": (0.0, 20.0),
    "max_open_trades": (1, 50), "max_trades_per_day": (1, 500),
    "max_trades_per_hour": (1, 200), "cooldown_minutes": (0, 1440),
    "max_daily_loss_pct": (0.0, 100.0), "max_drawdown_pct": (0.0, 100.0),
    "max_lot": (0.01, 100.0),
}
_TARGET_RANGE = {
    "value": (0.01, 100000.0), "max_trades": (0, 100000), "max_loss_pct": (0.0, 100.0),
    "poll_seconds": (1, 3600), "between_trades_seconds": (0, 3600),
}

# MT5 order tools (name without the mcp_ prefix) → what kind of action it is
ORDER_KINDS = {
    "place_market_order": "market",
    "place_pending_order": "pending",
    "modify_position": "modify",
    "modify_pending_order": "modify",
    "close_position": "close",
    "close_all_positions": "close",
    "close_all_positions_by_symbol": "close",
    "close_all_profitable_positions": "close",
    "close_all_losing_positions": "close",
    "cancel_pending_order": "cancel",
    "cancel_all_pending_orders": "cancel",
    "cancel_pending_orders_by_symbol": "cancel",
}
OPEN_KINDS = ("market", "pending")

_LOCK = threading.RLock()


# ---------------------------------------------------------------------------
# paths
# ---------------------------------------------------------------------------
def home() -> str:
    return os.environ.get("ARIA_HOME") or os.path.expanduser("~/.aria")


def state_path() -> str:
    return os.path.join(home(), "desk.json")


def signals_path() -> str:
    return os.path.join(home(), "signals.jsonl")


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def _num(v, default=0.0) -> float:
    try:
        f = float(v)
        if math.isnan(f) or math.isinf(f):
            return float(default)
        return f
    except Exception:
        return float(default)


def _clamp(v, lo, hi) -> float:
    return max(lo, min(hi, v))


def _load_state() -> dict:
    """desk.json → {"risk":…, "target":…, "day":…}; never raises."""
    with _LOCK:
        try:
            with open(state_path(), "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
        return {}


def _write_state(state: dict) -> None:
    with _LOCK:
        try:
            os.makedirs(home(), exist_ok=True)
            tmp = state_path() + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(state, fh, indent=2)
            os.replace(tmp, state_path())
        except Exception:
            pass


# ---------------------------------------------------------------------------
# RISK
# ---------------------------------------------------------------------------
def normalise_risk(payload: dict | None, base: dict | None = None) -> dict:
    """Clean whatever the UI sent into a valid risk profile."""
    out = dict(RISK_DEFAULTS)
    if isinstance(base, dict):
        for k in RISK_DEFAULTS:
            if k in base:
                out[k] = base[k]
    payload = payload or {}
    for k, default in RISK_DEFAULTS.items():
        if k not in payload:
            continue
        v = payload[k]
        if k in ("enabled", "require_sl", "require_tp"):
            out[k] = bool(v) if not isinstance(v, str) else v.strip().lower() in ("1", "true", "yes", "on")
        elif k == "entry_mode":
            s = str(v or "market").strip().lower()
            out[k] = s if s in ("market", "limit") else "market"
        elif k in _RISK_RANGE:
            lo, hi = _RISK_RANGE[k]
            n = _num(v, default)
            out[k] = _clamp(n, lo, hi)
            if k in ("max_open_trades", "max_trades_per_day", "max_trades_per_hour",
                     "cooldown_minutes"):
                out[k] = int(round(out[k]))
    return out


def risk() -> dict:
    st = _load_state()
    return normalise_risk(st.get("risk") or {})


def save_risk(payload: dict) -> dict:
    with _LOCK:
        st = _load_state()
        st["risk"] = normalise_risk(payload, st.get("risk"))
        _write_state(st)
        return st["risk"]


# ---------------------------------------------------------------------------
# TARGET
# ---------------------------------------------------------------------------
def normalise_target(payload: dict | None, base: dict | None = None) -> dict:
    out = dict(TARGET_DEFAULTS)
    if isinstance(base, dict):
        for k in TARGET_DEFAULTS:
            if k in base:
                out[k] = base[k]
    payload = payload or {}
    for k, default in TARGET_DEFAULTS.items():
        if k not in payload:
            continue
        v = payload[k]
        if k == "enabled":
            out[k] = bool(v) if not isinstance(v, str) else v.strip().lower() in ("1", "true", "yes", "on")
        elif k == "kind":
            s = str(v or "percent").strip().lower()
            out[k] = s if s in ("percent", "amount") else "percent"
        elif k == "message":
            out[k] = str(v or "")[:600]
        elif k in _TARGET_RANGE:
            lo, hi = _TARGET_RANGE[k]
            out[k] = _clamp(_num(v, default), lo, hi)
            if k in ("max_trades", "poll_seconds", "between_trades_seconds"):
                out[k] = int(round(out[k]))
    return out


def target() -> dict:
    st = _load_state()
    return normalise_target(st.get("target") or {})


def save_target(payload: dict) -> dict:
    with _LOCK:
        st = _load_state()
        st["target"] = normalise_target(payload, st.get("target"))
        _write_state(st)
        return st["target"]


# ---------------------------------------------------------------------------
# the day ledger (for daily-loss / drawdown stops)
# ---------------------------------------------------------------------------
def _today(now: float | None = None) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(now if now else time.time()))


def _update_day(equity: float, now: float | None = None) -> dict:
    """Roll the day over and track the equity peak.  Returns the day dict."""
    with _LOCK:
        st = _load_state()
        day = st.get("day") if isinstance(st.get("day"), dict) else {}
        today = _today(now)
        if day.get("date") != today:
            day = {"date": today, "start_equity": equity, "peak_equity": equity}
        else:
            if not day.get("start_equity"):
                day["start_equity"] = equity
            day["peak_equity"] = max(_num(day.get("peak_equity"), equity), equity)
        day["last_equity"] = equity
        st["day"] = day
        _write_state(st)
        return day


# ---------------------------------------------------------------------------
# SIGNALS
# ---------------------------------------------------------------------------
def _signal_id() -> str:
    return "sig_" + uuid.uuid4().hex[:8]


def order_kind(tool_name: str) -> str:
    """'mcp_place_market_order' → 'market'.  '' for anything that is not an order."""
    n = str(tool_name or "").strip().lower()
    if n.startswith("mcp_"):
        n = n[4:]
    if n in ORDER_KINDS:
        return ORDER_KINDS[n]
    for k, v in ORDER_KINDS.items():
        if n.endswith("_" + k) or n.endswith("." + k) or n.endswith("/" + k):
            return v
    return ""


def parse_result(text) -> dict:
    """Pull {success, message, ticket, deal, price} out of an MT5 tool answer.

    The MetaQuotes MCP server answers ``{"success": bool, "message": str,
    "data": OrderSendResult}`` as JSON text; ``data`` may be a dict or the
    namedtuple serialised as a list
    [retcode, deal, order, volume, price, bid, ask, comment, request_id, …].
    """
    out = {"success": None, "message": "", "ticket": None, "deal": None, "price": None}
    raw = text
    if isinstance(raw, (dict, list)):
        data = raw
    else:
        s = str(raw or "").strip()
        data = None
        if s:
            try:
                data = json.loads(s)
            except Exception:
                i, j = s.find("{"), s.rfind("}")
                if 0 <= i < j:
                    try:
                        data = json.loads(s[i:j + 1])
                    except Exception:
                        data = None
        if data is None:
            out["message"] = s[:200]
            return out
    if not isinstance(data, dict):
        return out
    for key in ("success", "ok"):
        if key in data and isinstance(data[key], bool):
            out["success"] = data[key]
    if "error" in data:
        e = data["error"]
        if isinstance(e, bool) and e:
            out["success"] = False
        elif isinstance(e, str) and e.strip() and e.strip().lower() not in ("false", "none"):
            out["success"] = False
            out["message"] = e[:200]
    out["message"] = str(data.get("message") or data.get("detail") or out["message"])[:300]
    d = data.get("data")
    if isinstance(d, dict):
        for k, dst in (("order", "ticket"), ("ticket", "ticket"), ("position", "ticket"),
                       ("deal", "deal"), ("price", "price")):
            if dst != "ticket" and out[dst] is None and d.get(k) is not None:
                out[dst] = d.get(k)
            if dst == "ticket" and out["ticket"] is None and d.get(k) not in (None, 0):
                out["ticket"] = d.get(k)
    elif isinstance(d, (list, tuple)) and d:
        # MT5 OrderSendResult: retcode, deal, order, volume, price, bid, ask, …
        try:
            if len(d) > 2 and out["ticket"] is None and d[2]:
                out["ticket"] = d[2]
            if len(d) > 1 and out["deal"] is None and d[1]:
                out["deal"] = d[1]
            if len(d) > 4 and out["price"] is None and _num(d[4], 0) > 0:
                out["price"] = d[4]
        except Exception:
            pass
    if out["success"] is None:
        # no explicit flag: a non-empty "data" that is not an error counts as success
        out["success"] = bool(d) and "error" not in str(out["message"]).lower()
    return out


def append_signal(rec: dict) -> dict:
    rec = dict(rec or {})
    rec.setdefault("id", _signal_id())
    rec.setdefault("ts", time.time())
    rec.setdefault("time", time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(rec["ts"])))
    rec.setdefault("status", "posted")
    with _LOCK:
        try:
            os.makedirs(home(), exist_ok=True)
            with open(signals_path(), "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, default=str) + "\n")
        except Exception:
            pass
    return rec


def read_signals(limit: int = 200) -> list:
    """Last ``limit`` signals, NEWEST FIRST."""
    try:
        limit = max(1, min(2000, int(limit)))
    except Exception:
        limit = 200
    rows = []
    try:
        with open(signals_path(), "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    e = json.loads(line)
                except Exception:
                    continue
                if isinstance(e, dict):
                    rows.append(e)
    except Exception:
        return []
    return rows[-limit:][::-1]


def clear_signals() -> int:
    with _LOCK:
        n = len(read_signals(2000))
        try:
            os.makedirs(home(), exist_ok=True)
            with open(signals_path(), "w", encoding="utf-8") as fh:
                fh.write("")
        except Exception:
            return 0
        return n


def _opens(now: float | None = None) -> list:
    """Signals that actually opened a trade (market / pending, posted ok)."""
    out = []
    for s in read_signals(500):
        if str(s.get("kind") or "") in OPEN_KINDS and str(s.get("status") or "") == "posted":
            out.append(s)
    return out


def _day_start(now: float | None = None) -> float:
    lt = time.localtime(now if now else time.time())
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))


# ---------------------------------------------------------------------------
# TALKING TO THE METATRADER MCP SERVER
# ---------------------------------------------------------------------------
# NOTE: tools.MCPManager.call_tool() fans a call out over every registered
# server and returns the first answer — a browser MCP that errors first would
# mask the trade.  The desk therefore talks to the metatrader server directly.
def _mt5_entry(mcp):
    try:
        for s in mcp.list():
            if str(s.get("name", "")).lower() in ("metatrader", "meta trader", "mt5") \
                    and s.get("enabled", True):
                return s
    except Exception:
        pass
    return None


def mcp_call(mcp, tool: str, args: dict | None = None, timeout: float = 45.0) -> tuple:
    """Call one MetaTrader MCP tool on the metatrader server.  ``(ok, text)``."""
    if mcp is None:
        return False, "no MCP manager"
    tname = str(tool or "")
    if tname.startswith("mcp_"):
        tname = tname[4:]
    entry = _mt5_entry(mcp)
    if entry is None:
        return False, "the 'metatrader' MCP server is not registered"
    try:
        r = mcp._rpc(entry, "tools/call", {"name": tname, "arguments": args or {}},
                     timeout=timeout)
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"
    content = r.get("content") or []
    txt = "\n".join(str(c.get("text", "")) for c in content
                    if isinstance(c, dict) and c.get("type") == "text")
    return (not r.get("isError", False)), txt


def _jsonish(text):
    s = str(text or "").strip()
    if not s:
        return None
    try:
        return json.loads(s)
    except Exception:
        pass
    i, j = s.find("{"), s.rfind("}")
    if 0 <= i < j:
        try:
            return json.loads(s[i:j + 1])
        except Exception:
            return None
    return None


def _parse_positions(text) -> list:
    """get_all_positions answers with CSV (…,id,time,symbol,type,volume,open,
    stop_loss,take_profit,profit).  Returns a list of dicts."""
    s = str(text or "").strip()
    if not s:
        return []
    rows = []
    try:
        rd = csv.DictReader(io.StringIO(s))
        for r in rd:
            if not r:
                continue
            r = {(k or "").strip(): v for k, v in r.items() if k is not None}
            if any(str(v or "").strip() for v in r.values()):
                rows.append(r)
    except Exception:
        pass
    return rows


def snapshot(mcp) -> dict:
    """Account + open positions — what the desk needs to police the risk."""
    out = {"ok": False, "equity": None, "balance": None, "profit": 0.0,
           "currency": "", "positions": 0, "position_rows": [], "error": ""}
    if mcp is None:
        out["error"] = "no MCP manager"
        return out
    ok, txt = mcp_call(mcp, "get_account_info")
    data = _jsonish(txt) if ok else None
    if not isinstance(data, dict) or ("equity" not in data and "balance" not in data):
        out["error"] = str(txt)[:200] or "no account info"
        return out
    out.update({"ok": True,
                "equity": _num(data.get("equity"), _num(data.get("balance"), 0.0)),
                "balance": _num(data.get("balance"), 0.0),
                "profit": _num(data.get("profit"), 0.0),
                "currency": str(data.get("currency") or ""),
                "leverage": data.get("leverage")})
    ok2, txt2 = mcp_call(mcp, "get_all_positions")
    if ok2:
        rows = _parse_positions(txt2)
        out["position_rows"] = rows
        out["positions"] = len(rows)
    if out["equity"]:
        try:
            _update_day(out["equity"])
        except Exception:
            pass
    return out


# ---------------------------------------------------------------------------
# position sizing helpers (same heuristics as the AYT desk's risk.py)
# ---------------------------------------------------------------------------
_UNIT_VALUE_HINTS = {
    "XAUUSD": 100.0, "XAGUSD": 5000.0, "XPTUSD": 100.0,
    "BTCUSD": 1.0, "ETHUSD": 1.0, "XRPUSD": 1.0, "LTCUSD": 1.0,
    "SOLUSD": 1.0, "ADAUSD": 1.0, "US30": 1.0, "US500": 1.0, "USTEC": 1.0,
    "NAS100": 1.0, "SPX500": 1.0, "GER40": 1.0, "UK100": 1.0, "JP225": 1.0,
    "USOIL": 1000.0, "UKOIL": 1000.0, "XNGUSD": 1000.0,
}
_SYNTHETIC_PREFIXES = ("VOLATILITY", "VOL", "BOOM", "CRASH", "STEP", "JUMP",
                       "RANGE BREAK", "DRIFT SWITCH", "SKEW STEP", "MULTIPLIER", "PAIN", "DEX")
_QUOTE_RATES = {"JPY": 149.5, "CHF": 0.882, "CAD": 1.362, "GBP": 1.265, "EUR": 1.072,
                "AUD": 0.658, "NZD": 0.612}


def unit_value(symbol: str, price: float = 0.0) -> float:
    """Account-currency value of a 1.0 price move per 1.00 lot."""
    s = str(symbol or "").upper()
    if s in _UNIT_VALUE_HINTS:
        return _UNIT_VALUE_HINTS[s]
    for p in _SYNTHETIC_PREFIXES:
        if s.startswith(p):
            return 1.0
    if s.startswith("XAU"):
        return 100.0
    if s.startswith("XAG"):
        return 5000.0
    if s.startswith(("BTC", "ETH")):
        return 1.0
    if len(s) == 6 and s.isalpha():
        quote = s[3:]
        if quote == "USD":
            return 100000.0
        return 100000.0 / _QUOTE_RATES.get(quote, 1.0)
    return 1.0


def sl_tp_for(side: str, entry: float, r: dict | None = None) -> tuple:
    """(stop_loss, take_profit) prices for ``side`` at ``entry`` from the risk %."""
    r = r if r is not None else risk()
    side = str(side or "").upper()
    entry = _num(entry, 0.0)
    if entry <= 0:
        return 0.0, 0.0
    sl_pct = _num(r.get("sl_pct"), 0.5)
    tp_pct = _num(r.get("tp_pct"), 1.0)
    if side.startswith("SELL"):
        return entry * (1 + sl_pct / 100.0), entry * (1 - tp_pct / 100.0)
    return entry * (1 - sl_pct / 100.0), entry * (1 + tp_pct / 100.0)


def position_size(equity: float, entry: float, sl_price: float, symbol: str,
                  r: dict | None = None) -> float:
    """Lots that risk exactly ``risk_per_trade_pct`` of equity at this stop."""
    r = r if r is not None else risk()
    equity = _num(equity, 0.0)
    entry = _num(entry, 0.0)
    sl_price = _num(sl_price, 0.0)
    dist = abs(entry - sl_price)
    if equity <= 0 or dist <= 0:
        return 0.0
    risk_amount = equity * _num(r.get("risk_per_trade_pct"), 1.0) / 100.0
    per_lot = dist * unit_value(symbol, entry)
    if per_lot <= 0:
        return 0.0
    lots = risk_amount / per_lot
    lots = _clamp(lots, 0.0, _num(r.get("max_lot"), 1.0))
    # broker lots are 2-decimal step at the finest; never round a size UP
    return math.floor(lots * 100.0) / 100.0


# ---------------------------------------------------------------------------
# post-trade observation → SIGNAL
# ---------------------------------------------------------------------------
_SIGNAL_KEEP = ("kind", "symbol", "side", "volume", "price", "sl", "tp",
                "sl_pct", "tp_pct", "rr", "ticket", "deal", "status", "note",
                "source", "strategy", "strategy_id", "run_id", "message")


def _pct_dist(entry, level) -> float | None:
    e, l = _num(entry, 0.0), _num(level, 0.0)
    if e <= 0 or l <= 0:
        return None
    return abs(l - e) / e * 100.0


def observe_tool(name: str, args: dict | None, ok: bool, out) -> dict | None:
    """A tool just ran.  If it was an MT5 order tool → post/label a signal."""
    kind = order_kind(name)
    if not kind:
        return None
    args = args or {}
    res = parse_result(out)
    success = bool(ok) and (res.get("success") is not False)
    st = _loop_state.get("active") or {}
    rec = {
        "kind": kind,
        "source": str(name),
        "status": "posted" if success else "rejected",
        "message": res.get("message") or ("" if success else "refused"),
        "strategy": st.get("strategy_name", "") or "",
        "strategy_id": st.get("strategy_id", "") or "",
        "run_id": st.get("run_id", "") or "",
        "ticket": res.get("ticket"),
        "deal": res.get("deal"),
    }
    if kind in OPEN_KINDS:
        rec["symbol"] = str(args.get("symbol") or "").upper()
        rec["side"] = str(args.get("type") or args.get("side") or "").upper()
        rec["volume"] = _num(args.get("volume"), 0.0)
        price = res.get("price") or args.get("price") or 0
        rec["price"] = _num(price, 0.0) or None
        sl = args.get("stop_loss") or args.get("sl") or 0
        tp = args.get("take_profit") or args.get("tp") or 0
        rec["sl"] = _num(sl, 0.0) or None
        rec["tp"] = _num(tp, 0.0) or None
        if rec["price"] and rec["sl"]:
            rec["sl_pct"] = round(_pct_dist(rec["price"], rec["sl"]) or 0, 3)
        if rec["price"] and rec["tp"]:
            rec["tp_pct"] = round(_pct_dist(rec["price"], rec["tp"]) or 0, 3)
        if rec.get("sl_pct") and rec.get("tp_pct"):
            rec["rr"] = round(rec["tp_pct"] / rec["sl_pct"], 2) if rec["sl_pct"] else None
        if success and kind == "market":
            rec["note"] = "market order — SL/TP must be attached with modify_position"
    elif kind == "modify":
        rec["ticket"] = args.get("id") or res.get("ticket")
        rec["sl"] = _num(args.get("stop_loss") or args.get("sl"), 0.0) or None
        rec["tp"] = _num(args.get("take_profit") or args.get("tp"), 0.0) or None
        rec["note"] = "stop loss / take profit updated"
    elif kind == "close":
        rec["ticket"] = args.get("id") or None
        rec["note"] = "position closed"
    elif kind == "cancel":
        rec["ticket"] = args.get("id") or None
        rec["note"] = "pending order cancelled"

    rec = append_signal(rec)
    # ---- journal (the same JSONL the Strategy journal shows) ----
    try:
        if success:
            _strategy.journal(
                "signal_posted",
                detail=signal_line(rec),
                symbol=rec.get("symbol", ""), side=rec.get("side", ""),
                volume=rec.get("volume", 0), ticket=rec.get("ticket"),
                kind=kind, signal_id=rec.get("id"))
        else:
            _strategy.journal("signal_rejected", detail=signal_line(rec),
                              symbol=rec.get("symbol", ""), side=rec.get("side", ""),
                              kind=kind, detail_raw=rec.get("message", ""))
    except Exception:
        pass
    return rec


def signal_line(s: dict) -> str:
    """One-line terminal rendering of a signal."""
    kind = str(s.get("kind") or "")
    sym = str(s.get("symbol") or "")
    side = str(s.get("side") or "")
    vol = s.get("volume")
    st = str(s.get("status") or "")
    icon = "🟢" if st == "posted" else "🔴"
    if kind in OPEN_KINDS:
        bits = [f"{icon} {side} {sym}".strip()]
        if vol:
            bits.append(f"{vol:g} lot")
        if s.get("price"):
            bits.append(f"@{s['price']}")
        if s.get("sl"):
            bits.append(f"SL {s['sl']}")
        if s.get("tp"):
            bits.append(f"TP {s['tp']}")
        if s.get("rr"):
            bits.append(f"R:R {s['rr']}")
        if s.get("ticket"):
            bits.append(f"#{s['ticket']}")
        if st != "posted" and s.get("message"):
            bits.append(f"— {s['message'][:120]}")
        return "  ".join(bits)
    label = {"modify": "🛠 modify", "close": "⛔ close", "cancel": "🚫 cancel"}.get(kind, kind)
    bits = [label]
    if s.get("ticket"):
        bits.append(f"#{s['ticket']}")
    if s.get("sl"):
        bits.append(f"SL {s['sl']}")
    if s.get("tp"):
        bits.append(f"TP {s['tp']}")
    if st != "posted" and s.get("message"):
        bits.append(f"— {s['message'][:120]}")
    return "  ".join(bits)


# ---------------------------------------------------------------------------
# THE RISK GATE — called before an MT5 order tool runs
# ---------------------------------------------------------------------------
def check_order(name: str, args: dict | None, mcp=None, now: float | None = None) -> tuple:
    """``(ok, message)``.  Refuses an opening order that breaks a risk rule.

    Only *opening* orders (market / pending) are policed: modifying a stop or
    closing a position must always be possible — that is how risk is REDUCED.
    """
    kind = order_kind(name)
    if kind not in OPEN_KINDS:
        return True, ""
    r = risk()
    if not r.get("enabled", True):
        return True, ""
    args = args or {}
    now = time.time() if now is None else now

    # ---- 1. cooldown ------------------------------------------------------
    opens = _opens()
    last_ts = max([_num(s.get("ts"), 0) for s in opens], default=0.0)
    cool = _num(r.get("cooldown_minutes"), 0) * 60.0
    if cool > 0 and last_ts and (now - last_ts) < cool:
        left = (cool - (now - last_ts)) / 60.0
        return False, (f"RISK BLOCK — cooldown: the last trade was "
                       f"{int((now - last_ts) / 60)} min ago. Wait {left:.0f} more minute(s) "
                       f"(cooldown {r['cooldown_minutes']} min).")

    # ---- 2. trades per day / per hour ------------------------------------
    day0 = _day_start(now)
    today = [s for s in opens if _num(s.get("ts"), 0) >= day0]
    if int(_num(r.get("max_trades_per_day"), 0)) and len(today) >= int(r["max_trades_per_day"]):
        return False, (f"RISK BLOCK — max trades per day reached: {len(today)}/"
                       f"{int(r['max_trades_per_day'])} trades today.")
    hour = [s for s in today if _num(s.get("ts"), 0) >= now - 3600]
    if int(_num(r.get("max_trades_per_hour"), 0)) and len(hour) >= int(r["max_trades_per_hour"]):
        return False, (f"RISK BLOCK — max trades per hour reached: {len(hour)}/"
                       f"{int(r['max_trades_per_hour'])} in the last hour.")

    # ---- 3. account state: open trades, daily loss, drawdown -------------
    snap = snapshot(mcp) if mcp is not None else {"ok": False}
    equity = _num(snap.get("equity"), 0.0) if snap.get("ok") else 0.0
    if snap.get("ok"):
        n_open = int(snap.get("positions") or 0)
        if int(_num(r.get("max_open_trades"), 0)) and n_open >= int(r["max_open_trades"]):
            return False, (f"RISK BLOCK — {n_open} trade(s) already open "
                           f"(max_open_trades {int(r['max_open_trades'])}). "
                           f"Close one before opening another.")
        day = _load_state().get("day") or {}
        start_eq = _num(day.get("start_equity"), equity) or equity
        peak = _num(day.get("peak_equity"), equity) or equity
        if equity and start_eq:
            loss_pct = (start_eq - equity) / start_eq * 100.0
            cap = _num(r.get("max_daily_loss_pct"), 0.0)
            if cap > 0 and loss_pct >= cap:
                return False, (f"RISK BLOCK — daily loss limit hit: -{loss_pct:.2f}% "
                               f"(max {cap:.2f}%). Trading stops for today.")
            dd = (peak - equity) / peak * 100.0 if peak else 0.0
            cap = _num(r.get("max_drawdown_pct"), 0.0)
            if cap > 0 and dd >= cap:
                return False, (f"RISK BLOCK — drawdown limit hit: -{dd:.2f}% from the "
                               f"equity peak (max {cap:.2f}%).")

    # ---- 4. lot size ------------------------------------------------------
    volume = _num(args.get("volume") or args.get("lots"), 0.0)
    max_lot = _num(r.get("max_lot"), 0.0)
    if volume > 0 and max_lot and volume > max_lot + 1e-9:
        return False, (f"RISK BLOCK — volume {volume:g} is above max_lot {max_lot:g}. "
                       f"Use {max_lot:g} lot(s) or less.")

    # ---- 5. SL / TP required (pending orders carry them) ------------------
    if kind == "pending":
        if r.get("require_sl") and _num(args.get("stop_loss") or args.get("sl"), 0) <= 0:
            return False, ("RISK BLOCK — a pending order needs a stop_loss "
                           "(require_sl is on).")
        if r.get("require_tp") and _num(args.get("take_profit") or args.get("tp"), 0) <= 0:
            return False, ("RISK BLOCK — a pending order needs a take_profit "
                           "(require_tp is on).")

    # ---- 6. is the risk per trade respected? ------------------------------
    if volume > 0 and equity > 0:
        price = _num(args.get("price"), 0.0)
        side = str(args.get("type") or args.get("side") or "").upper()
        if price <= 0 and mcp is not None:
            okp, txtp = mcp_call(mcp, "get_symbol_price",
                                 {"symbol_name": str(args.get("symbol") or "")})
            if okp:
                d = _jsonish(txtp) or {}
                price = _num(d.get("ask") if side.startswith("BUY") else d.get("bid"), 0.0)
        if price > 0:
            sl = _num(args.get("stop_loss") or args.get("sl"), 0.0)
            if sl <= 0:
                # market order: the stop comes from the user's sl_pct
                sl, _tp = sl_tp_for(side, price, r)
            dist = abs(price - sl)
            if dist > 0:
                implied = volume * dist * unit_value(str(args.get("symbol") or ""), price)
                implied_pct = implied / equity * 100.0
                allowed = _num(r.get("risk_per_trade_pct"), 0.0)
                if allowed > 0 and implied_pct > allowed * 1.05:
                    sized = position_size(equity, price, sl, str(args.get("symbol") or ""), r)
                    return False, (
                        f"RISK BLOCK — that lot risks {implied_pct:.2f}% of equity "
                        f"(max {allowed:g}% per trade). With SL {sl:.5f} the correct size "
                        f"is {sized:g} lot(s) — use that.")
    return True, ""


# ---------------------------------------------------------------------------
# THE PROMPT BLOCK — what the model is told
# ---------------------------------------------------------------------------
def risk_summary(r: dict | None = None) -> str:
    r = r if r is not None else risk()
    parts = [f"risk {r['risk_per_trade_pct']:g}% of equity per trade",
             f"SL {r['sl_pct']:g}% / TP {r['tp_pct']:g}% from entry",
             f"min R:R {r['min_rr']:g}",
             f"max {r['max_open_trades']} open",
             f"{r['max_trades_per_day']}/day, {r['max_trades_per_hour']}/hour",
             f"cooldown {r['cooldown_minutes']} min",
             f"daily-loss stop {r['max_daily_loss_pct']:g}%",
             f"drawdown stop {r['max_drawdown_pct']:g}%",
             f"max lot {r['max_lot']:g}"]
    return " · ".join(parts)


def prompt_block() -> str:
    """System-prompt addendum: the risk rules + the live target run, if any."""
    r = risk()
    lines = ["# TRADING DESK — RISK RULES (enforced hardware: an order that breaks one is REFUSED)"]
    if not r.get("enabled", True):
        lines.append("Risk management is switched OFF by the user — size trades yourself, carefully.")
    else:
        lines.append(f"- {risk_summary(r)}")
        lines.append(f"- Entry: {r['entry_mode']}" + (
            f" — place a LIMIT order about {r['entry_offset_pct']:g}% away from the current price"
            if r.get("entry_mode") == "limit" else " — buy/sell at the current price"))
        if r.get("require_sl"):
            lines.append("- A stop loss is REQUIRED. For a BUY at price P the stop is "
                         f"P × (1 − {r['sl_pct']:g}%); for a SELL at P it is P × (1 + {r['sl_pct']:g}%). "
                         f"Take profit is {r['tp_pct']:g}% the other way.")
        lines.append("- mcp_place_market_order() has NO stop-loss argument: right after it "
                     "returns, you MUST call mcp_modify_position(id=<ticket>, stop_loss=<price>, "
                     "take_profit=<price>). A trade without a stop loss blocks the next trade.")
        lines.append("- Size the lot so that (entry − stop) × lot × contract value ≈ "
                     f"{r['risk_per_trade_pct']:g}% of equity. If you are refused, the refusal "
                     "message tells you the correct lot — use it.")
        lines.append("- Never place more than ONE trade per run. Never re-enter after a refusal "
                     "until the reason is cleared.")
    st = _loop_state.get("active")
    if st and st.get("running"):
        lines.append("")
        lines.append("# PROFIT-TARGET RUN IN PROGRESS")
        lines.append(f"- Target: {target_text(st)} · progress: {progress_text(st)}")
        lines.append(f"- Trades taken this run: {st.get('trades', 0)}"
                     + (f" of {st['max_trades']}" if st.get("max_trades") else " (no cap — runs until STOP)"))
        if st.get("message"):
            lines.append(f"- The user adds: {st['message']}")
    return "\n".join(lines)


def prompt_active(strategy_active: bool = False) -> bool:
    """Should the desk block go into the system prompt for this run?

    Yes while a profit-target run is going, or when a strategy is ACTIVE.
    A plain desktop task (open Notepad, rename files…) keeps a clean prompt.
    """
    st = _loop_state.get("active")
    if st and st.get("running"):
        return True
    if strategy_active:
        return True
    try:
        return _strategy.get_active() is not None
    except Exception:
        return False


def target_text(st: dict) -> str:
    if st.get("kind") == "amount":
        return f"+{st.get('value', 0):g} {st.get('currency', '') or ''} profit".strip()
    return f"+{st.get('value', 0):g}% profit"


def progress_text(st: dict) -> str:
    p = st.get("profit_pct")
    if p is None:
        return "equity unknown"
    return f"{p:+.2f}%"


# ---------------------------------------------------------------------------
# THE RUN MESSAGE sent to the agent for every iteration
# ---------------------------------------------------------------------------
def run_message(st: dict | None = None, r: dict | None = None) -> str:
    """The exact text handed to the agent when the desk fires a run."""
    st = st or _loop_state.get("active") or {}
    r = r if r is not None else risk()
    strat = st.get("strategy_name") or "(no strategy active)"
    steps = st.get("steps") or []
    L = []
    L.append(f"▶ DESK RUN — profit-target run {st.get('run_id', '')}")
    L.append("")
    L.append(f"GOAL: reach {target_text(st)} on the trading account using your strategy "
             f"“{strat}”. Progress so far: {progress_text(st)}"
             + (f" · equity {st.get('equity'):.2f}" if st.get("equity") else "") + ".")
    if steps:
        L.append("")
        L.append("STRATEGY — the step gate is ACTIVE. These steps must be completed IN ORDER, "
                 "each with proof, before any order is placed:")
        for i, s in enumerate(steps, 1):
            line = f"  {i}. {s.get('text', '')}"
            if s.get("done_when"):
                line += f"   (done when: {s.get('done_when')})"
            L.append(line)
        L.append("No step may be skipped. If the conditions are not met, do NOT trade — "
                 "say so and finish.")
    L.append("")
    if r.get("enabled", True):
        L.append("RISK RULES (a trade that breaks one is REFUSED by the terminal):")
        L.append(f"  • {risk_summary(r)}")
        if r.get("entry_mode") == "limit":
            L.append(f"  • Entry: LIMIT order about {r['entry_offset_pct']:g}% away from the price.")
        else:
            L.append("  • Entry: market at the current price.")
        L.append(f"  • Stop loss {r['sl_pct']:g}% from entry, take profit {r['tp_pct']:g}% "
                 f"(min R:R {r['min_rr']:g}).")
        L.append("  • Right after mcp_place_market_order you MUST call mcp_modify_position"
                 "(id=<ticket>, stop_loss=<price>, take_profit=<price>).")
    L.append("")
    L.append("WHAT TO DO NOW:")
    L.append("  1. Check the market with the MT5 tools (candles / prices) and work through "
             "the strategy steps in order.")
    L.append("  2. Only when EVERY step is satisfied, place exactly ONE trade, sized to the "
             "risk rules, with its stop loss and take profit.")
    L.append("  3. If the steps are not aligned — place NO trade and say why.")
    if st.get("message"):
        L.append(f"  4. {st['message']}")
    return "\n".join(L)


# ---------------------------------------------------------------------------
# THE LOOP — continuous trading until the target or STOP
# ---------------------------------------------------------------------------
_loop_state = {"active": None}
_LOOP_LOCK = threading.RLock()
_STOP_EV = {"ev": None}


def _blank_state() -> dict:
    return {"running": False, "run_id": "", "started": 0.0, "stopped": 0.0,
            "reason": "", "kind": "percent", "value": 0.0, "currency": "",
            "strategy_id": "", "strategy_name": "", "steps": [],
            "start_equity": None, "equity": None, "profit_pct": None, "profit": None,
            "trades": 0, "max_trades": 0, "max_loss_pct": 0.0,
            "iterations": 0, "phase": "", "last_reply": "", "message": "",
            "errors": 0, "last_error": ""}


def loop_status() -> dict:
    st = _loop_state.get("active")
    return dict(st) if st else _blank_state()


def stop(reason: str = "stopped by user") -> dict:
    """Press STOP: end the loop and (if a run is in flight) cancel the agent."""
    ev = _STOP_EV.get("ev")
    if ev is not None:
        try:
            ev.set()
        except Exception:
            pass
    st = _loop_state.get("active")
    if st and st.get("running"):
        st["reason"] = reason
        st["phase"] = "stopping…"
    return loop_status()


def target_reached(equity: float, st: dict) -> bool:
    start = st.get("start_equity")
    if start is None or not start or equity is None:
        return False
    if st.get("kind") == "amount":
        return (equity - start) >= _num(st.get("value"), 0.0)
    return ((equity - start) / start * 100.0) >= _num(st.get("value"), 0.0)


def loss_limit_hit(equity: float, st: dict) -> bool:
    start = st.get("start_equity")
    cap = _num(st.get("max_loss_pct"), 0.0)
    if cap <= 0 or not start or equity is None:
        return False
    return ((start - equity) / start * 100.0) >= cap


def risk_stop_reason(snap: dict, r: dict | None = None) -> str:
    """A reason to stop the whole desk run because a RISK stop was hit.

    The gate refuses an order that breaks the daily-loss / drawdown cap; the
    loop also STOPS outright instead of knocking on a closed door forever.
    """
    r = r if r is not None else risk()
    if not r.get("enabled", True):
        return ""
    if not isinstance(snap, dict) or not snap.get("ok"):
        return ""
    equity = _num(snap.get("equity"), 0.0)
    if equity <= 0:
        return ""
    day = _load_state().get("day") or {}
    start = _num(day.get("start_equity"), 0.0)
    peak = _num(day.get("peak_equity"), equity)
    cap = _num(r.get("max_daily_loss_pct"), 0.0)
    if cap > 0 and start:
        loss = (start - equity) / start * 100.0
        if loss >= cap:
            return f"daily loss limit hit (-{loss:.2f}% · max {cap:g}%)"
    cap = _num(r.get("max_drawdown_pct"), 0.0)
    if cap > 0 and peak:
        dd = (peak - equity) / peak * 100.0
        if dd >= cap:
            return f"drawdown limit hit (-{dd:.2f}% · max {cap:g}%)"
    return ""


def _trades_in_run(run_id: str) -> int:
    if not run_id:
        return 0
    n = 0
    for s in read_signals(500):
        if str(s.get("run_id") or "") == run_id and str(s.get("kind") or "") in OPEN_KINDS \
                and str(s.get("status") or "") == "posted":
            n += 1
    return n


def start(runner, snapshot_fn=None, agent_name: str = "", timeout: float = 900.0,
          extra_message: str = "") -> tuple:
    """RUN NOW — start the continuous profit-target loop.

    ``runner(message, timeout) -> (ok, text)`` must block until the agent's run
    has finished.  ``snapshot_fn() -> snapshot dict`` reads the live account.
    Returns ``(ok, message)``.
    """
    with _LOOP_LOCK:
        cur = _loop_state.get("active")
        if cur and cur.get("running"):
            return False, "the desk is already running — press STOP first"
        t = target()
        r = risk()
        strat = _strategy.get_active()
        if not strat:
            return False, ("No strategy is ACTIVE. Open 🎯 Strategy Mode, pick your strategy "
                           "and press ▶ Activate — the desk trades only with the user's strategy.")
        steps = [{"text": s.get("text", ""), "done_when": s.get("done_when", "")}
                 for s in (strat.get("steps") or []) if s.get("enabled", True)]
        if not steps:
            return False, "the active strategy has no enabled steps"
        if t.get("enabled") and _num(t.get("value"), 0) <= 0:
            return False, "set a profit target first (Target panel)"
        ev = threading.Event()
        _STOP_EV["ev"] = ev
        st = _blank_state()
        st.update({"running": True, "run_id": "run_" + uuid.uuid4().hex[:6],
                   "started": time.time(), "strategy_id": strat.get("id", ""),
                   "strategy_name": strat.get("name", ""), "steps": steps,
                   "kind": t.get("kind", "percent"), "value": _num(t.get("value"), 0.0),
                   "max_trades": int(_num(t.get("max_trades"), 0)),
                   "max_loss_pct": _num(t.get("max_loss_pct"), 0.0),
                   "message": str(extra_message or t.get("message") or "")[:400],
                   "phase": "starting"})
        _loop_state["active"] = st

    def worker():
        try:
            _loop_body(st, ev, runner, snapshot_fn, timeout, agent_name, t, r)
        except Exception as e:                       # never leave "running" stuck
            st["last_error"] = f"{type(e).__name__}: {e}"
            st["errors"] = int(st.get("errors", 0)) + 1
        finally:
            st["running"] = False
            st["stopped"] = time.time()
            st["phase"] = "stopped"
            if not st.get("reason"):
                st["reason"] = "stopped"
            try:
                _strategy.journal("desk_run_stopped",
                                  detail=f"desk run {st.get('run_id')} stopped — {st.get('reason')} "
                                         f"· {progress_text(st)} · {st.get('trades', 0)} trade(s)")
            except Exception:
                pass

    threading.Thread(target=worker, daemon=True, name="desk-loop").start()
    try:
        _strategy.journal("desk_run_started",
                          detail=f"desk run {st['run_id']} — strategy “{st['strategy_name']}” · "
                                 f"target {target_text(st)} · {len(steps)} step(s)")
    except Exception:
        pass
    return True, f"RUN NOW — desk run {st['run_id']} started with “{st['strategy_name']}”"


def _loop_body(st, ev, runner, snapshot_fn, timeout, agent_name, t, r):
    poll = max(1, int(_num(t.get("poll_seconds"), 15)))
    gap = max(0, int(_num(t.get("between_trades_seconds"), 5)))

    while not ev.is_set():
        st["iterations"] += 1

        # ---- live account state ----
        snap = {}
        if snapshot_fn is not None:
            try:
                snap = snapshot_fn() or {}
            except Exception as e:
                snap = {"ok": False, "error": str(e)}
        if snap.get("ok"):
            equity = _num(snap.get("equity"), 0.0)
            if st["start_equity"] is None and equity:
                st["start_equity"] = equity
            st["equity"] = equity
            st["currency"] = snap.get("currency") or ""
            if st["start_equity"]:
                st["profit"] = equity - st["start_equity"]
                st["profit_pct"] = st["profit"] / st["start_equity"] * 100.0
            # -- TARGET --
            if target_reached(equity, st):
                st["reason"] = f"TARGET REACHED ({progress_text(st)})"
                break
            if loss_limit_hit(equity, st):
                st["reason"] = f"loss limit hit ({progress_text(st)}, max -{st['max_loss_pct']:g}%)"
                break
            # -- a risk stop (daily loss / drawdown) ends the whole run --
            _why = risk_stop_reason(snap, r)
            if _why:
                st["reason"] = _why
                break
            # -- already in a trade? wait --
            n_open = int(snap.get("positions") or 0)
            if r.get("enabled", True) and int(_num(r.get("max_open_trades"), 0)) \
                    and n_open >= int(r["max_open_trades"]):
                st["phase"] = f"waiting — {n_open} trade(s) open"
                ev.wait(poll)
                continue
        else:
            st["last_error"] = str(snap.get("error") or "")[:200]

        st["trades"] = _trades_in_run(st["run_id"])
        if st["max_trades"] and st["trades"] >= st["max_trades"]:
            st["reason"] = f"max trades reached ({st['trades']}/{st['max_trades']})"
            break

        # ---- fire one agent run ----
        st["phase"] = "running agent"
        msg = run_message(st, r)
        t0 = time.time()
        try:
            ok, text = runner(msg, timeout)
        except Exception as e:
            ok, text = False, f"{type(e).__name__}: {e}"
        st["last_reply"] = str(text or "")[:400]
        st["last_run_seconds"] = round(time.time() - t0, 1)
        st["trades"] = _trades_in_run(st["run_id"])

        if ev.is_set():
            break
        # stop immediately if this run hit the target
        if snapshot_fn is not None:
            try:
                s2 = snapshot_fn() or {}
            except Exception:
                s2 = {}
            if s2.get("ok"):
                eq = _num(s2.get("equity"), 0.0)
                st["equity"] = eq
                if st["start_equity"]:
                    st["profit"] = eq - st["start_equity"]
                    st["profit_pct"] = st["profit"] / st["start_equity"] * 100.0
                if target_reached(eq, st):
                    st["reason"] = f"TARGET REACHED ({progress_text(st)})"
                    break
                if loss_limit_hit(eq, st):
                    st["reason"] = (f"loss limit hit ({progress_text(st)}, "
                                    f"max -{st['max_loss_pct']:g}%)")
                    break

        st["phase"] = "waiting for the next run"
        ev.wait(gap if gap else 1)


# ---------------------------------------------------------------------------
# what the UI needs
# ---------------------------------------------------------------------------
def status_dict(mcp=None) -> dict:
    """Everything the Strategy → Risk / Target / Signals panels render."""
    out = {
        "risk": risk(),
        "target": target(),
        "loop": loop_status(),
        "signals": read_signals(100),
        "stats": stats(),
    }
    if mcp is not None:
        try:
            out["account"] = snapshot(mcp)
        except Exception as e:
            out["account"] = {"ok": False, "error": str(e)}
    return out


def stats() -> dict:
    """Counters shown above the signal terminal."""
    now = time.time()
    opens = _opens()
    day0 = _day_start(now)
    today = [s for s in opens if _num(s.get("ts"), 0) >= day0]
    return {
        "trades_total": len(opens),
        "trades_today": len(today),
        "trades_hour": len([s for s in today if _num(s.get("ts"), 0) >= now - 3600]),
        "last_trade_ts": max([_num(s.get("ts"), 0) for s in opens], default=0.0),
        "rejected": len([s for s in read_signals(200) if s.get("status") == "rejected"]),
    }


def reset_all() -> None:
    """Tests only — wipe desk state, signals and the loop."""
    with _LOOP_LOCK:
        st = _loop_state.get("active")
        if st:
            st["running"] = False
        _loop_state["active"] = None
        _STOP_EV["ev"] = None
    with _LOCK:
        try:
            os.remove(state_path())
        except Exception:
            pass
        try:
            os.remove(signals_path())
        except Exception:
            pass
