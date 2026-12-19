"""
tests/test_desk.py — the Trading Desk: signal terminal · risk manager · profit target.

Covers
  * the risk + target stores (defaults, clamping, persistence)
  * SL/TP percentages, position sizing, contract-value heuristics
  * parsing what the MetaTrader MCP server answers (dict OR tuple payloads)
  * the signal terminal: every order the agent takes is posted, refusals too
  * the risk gate: cooldown, trades/day, trades/hour, open trades, daily loss,
    drawdown, max lot, SL/TP required, risk-per-trade sizing — and that
    closing / modifying is NEVER blocked
  * the desk talks to the metatrader server directly (a browser MCP that
    errors must not mask the trade)
  * the loop: RUN NOW needs an active strategy, trades with it, stops at the
    profit target, stops at max trades, and STOP really stops it
  * the brain wiring: an order is refused BEFORE it reaches the MCP layer

Run:  python3 tests/test_desk.py
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

_SANDBOX = tempfile.mkdtemp(prefix="aria_desk_test_")
os.environ["HOME"] = _SANDBOX
os.environ["USERPROFILE"] = _SANDBOX
os.environ.pop("ARIA_HOME", None)

import desk                        # noqa: E402
import strategy                     # noqa: E402
import tools                        # noqa: E402
import brain                        # noqa: E402

ACCOUNT = {"balance": 5000.0, "equity": 5000.0, "profit": 0.0, "currency": "USD",
           "leverage": 100, "account_type": "demo"}
POS_CSV = ",id,time,symbol,type,volume,open,stop_loss,take_profit,profit\n"


def _wipe():
    desk.reset_all()
    shutil.rmtree(strategy.home(), ignore_errors=True)


class _FakeMT5:
    """A metatrader MCP server + a bystander server that always errors."""

    def __init__(self, account=None, positions_csv=POS_CSV, price=None):
        self.account = dict(account or ACCOUNT)
        self.positions_csv = positions_csv
        self.price = price or {"bid": 1.0682, "ask": 1.0683}
        self.calls = []
        self.servers = [
            {"name": "playwright", "command": "node", "args": ["mcp.js"], "env": {}, "enabled": True},
            {"name": "metatrader", "command": "python", "args": ["-m", "metatrader_mcp.cli"],
             "env": {}, "enabled": True},
        ]

    def list(self):
        return list(self.servers)

    def _rpc(self, srv, method, params=None, timeout=25):
        if srv.get("name") != "metatrader":
            raise AssertionError("the desk must talk to the metatrader server, not %r" % srv.get("name"))
        name = (params or {}).get("name")
        self.calls.append(name)
        if name == "get_account_info":
            return {"content": [{"type": "text", "text": json.dumps(self.account)}]}
        if name == "get_all_positions":
            return {"content": [{"type": "text", "text": self.positions_csv}]}
        if name == "get_symbol_price":
            return {"content": [{"type": "text", "text": json.dumps(self.price)}]}
        return {"content": [{"type": "text", "text": "{}"}]}


def _market_ok(order=4242, price=1.05, deal=111):
    return json.dumps({"success": True, "message": "Order sent successfully",
                       "data": {"retcode": 10009, "deal": deal, "order": order,
                                "volume": 0.01, "price": price}})


def _post_trade(ts=None, run_id="", equity=5000.0):
    rec = desk.observe_tool("mcp_place_market_order",
                            {"symbol": "EURUSD", "volume": 0.01, "type": "BUY"},
                            True, _market_ok())
    if ts is not None:
        # rewrite the last line with a chosen timestamp (ledger tests)
        rows = list(open(desk.signals_path(), encoding="utf-8"))
        last = json.loads(rows[-1])
        last["ts"] = ts
        last["time"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
        if run_id:
            last["run_id"] = run_id
        rows[-1] = json.dumps(last) + "\n"
        open(desk.signals_path(), "w", encoding="utf-8").writelines(rows)
        rec = last
    return rec


def _mk_active_strategy(name="London breakout", steps=None):
    ok, st = strategy.save_strategy({
        "name": name,
        "steps": steps or [{"text": "H1 bullish engulfing above the 20 EMA"},
                           {"text": "15m FVG after the H1 candle close"},
                           {"text": "entry on the retest of the 15m FVG"}]})
    assert ok, st
    ok2, _ = strategy.set_active(st["id"])
    assert ok2
    return st


# ===========================================================================
# 1. stores
# ===========================================================================
class StoreTest(unittest.TestCase):
    def setUp(self):
        _wipe()

    def test_risk_defaults(self):
        r = desk.risk()
        self.assertTrue(r["enabled"])
        self.assertEqual(r["entry_mode"], "market")
        self.assertGreater(r["sl_pct"], 0)
        self.assertGreater(r["risk_per_trade_pct"], 0)

    def test_risk_values_are_clamped_not_trusted(self):
        r = desk.save_risk({"sl_pct": 999, "risk_per_trade_pct": -5, "max_open_trades": 0,
                            "max_lot": 1e9, "entry_mode": "yolo"})
        self.assertEqual(r["sl_pct"], 50.0)                 # clamped to the max
        self.assertEqual(r["risk_per_trade_pct"], 0.01)     # clamped to the min
        self.assertEqual(r["max_open_trades"], 1)
        self.assertEqual(r["max_lot"], 100.0)
        self.assertEqual(r["entry_mode"], "market")         # unknown → safe default

    def test_risk_roundtrip_persists(self):
        desk.save_risk({"sl_pct": 0.25, "tp_pct": 0.75, "cooldown_minutes": 45})
        r = desk.risk()
        self.assertEqual(r["sl_pct"], 0.25)
        self.assertEqual(r["tp_pct"], 0.75)
        self.assertEqual(r["cooldown_minutes"], 45)

    def test_partial_risk_save_keeps_the_rest(self):
        desk.save_risk({"sl_pct": 0.25})
        desk.save_risk({"tp_pct": 2.0})
        r = desk.risk()
        self.assertEqual(r["sl_pct"], 0.25)
        self.assertEqual(r["tp_pct"], 2.0)

    def test_target_defaults(self):
        t = desk.target()
        self.assertEqual(t["kind"], "percent")
        self.assertEqual(t["max_trades"], 0)                # no cap → until STOP
        self.assertEqual(t["max_loss_pct"], 0.0)

    def test_target_roundtrip(self):
        desk.save_target({"kind": "amount", "value": 250, "max_trades": 12,
                          "message": "only London"})
        t = desk.target()
        self.assertEqual(t["kind"], "amount")
        self.assertEqual(t["value"], 250.0)
        self.assertEqual(t["max_trades"], 12)
        self.assertEqual(t["message"], "only London")

    def test_target_kind_is_validated(self):
        self.assertEqual(desk.save_target({"kind": "moon"})["kind"], "percent")

    def test_state_file_is_survives_corruption(self):
        os.makedirs(desk.home(), exist_ok=True)
        with open(desk.state_path(), "w") as fh:
            fh.write("{broken")
        self.assertEqual(desk.risk()["sl_pct"], desk.RISK_DEFAULTS["sl_pct"])


# ===========================================================================
# 2. maths
# ===========================================================================
class MathsTest(unittest.TestCase):
    def test_sl_tp_buy_and_sell(self):
        sl, tp = desk.sl_tp_for("BUY", 1.1000, {"sl_pct": 0.5, "tp_pct": 1.0})
        self.assertAlmostEqual(sl, 1.0945, places=6)
        self.assertAlmostEqual(tp, 1.1110, places=6)
        sl, tp = desk.sl_tp_for("SELL", 1.1000, {"sl_pct": 0.5, "tp_pct": 1.0})
        self.assertAlmostEqual(sl, 1.1055, places=6)
        self.assertAlmostEqual(tp, 1.0890, places=6)

    def test_sl_tp_without_price_is_zero(self):
        self.assertEqual(desk.sl_tp_for("BUY", 0), (0.0, 0.0))

    def test_unit_value_known_symbols(self):
        self.assertEqual(desk.unit_value("XAUUSD"), 100.0)
        self.assertEqual(desk.unit_value("EURUSD"), 100000.0)
        self.assertEqual(desk.unit_value("VOLATILITY 75"), 1.0)

    def test_position_size_respects_the_risk_percent(self):
        # 1% of 5000 = $50 risk · SL distance 0.0055 · 100k per lot → 0.0909 → 0.09
        lots = desk.position_size(5000, 1.1000, 1.0945, "EURUSD",
                                  {"risk_per_trade_pct": 1.0, "max_lot": 1.0})
        self.assertAlmostEqual(lots, 0.09, places=2)

    def test_position_size_is_capped_by_max_lot(self):
        lots = desk.position_size(1e7, 1.1000, 1.0945, "EURUSD",
                                  {"risk_per_trade_pct": 1.0, "max_lot": 0.5})
        self.assertLessEqual(lots, 0.5)

    def test_position_size_never_rounds_up(self):
        lots = desk.position_size(5000, 1.1000, 1.0945, "EURUSD",
                                  {"risk_per_trade_pct": 1.0, "max_lot": 1.0})
        exact = 50.0 / (0.0055 * 100000.0)
        self.assertLessEqual(lots, exact)


# ===========================================================================
# 3. parsing the MT5 answers
# ===========================================================================
class ParseTest(unittest.TestCase):
    def test_dict_payload(self):
        d = desk.parse_result(_market_ok(order=99, price=1.07))
        self.assertTrue(d["success"])
        self.assertEqual(d["ticket"], 99)
        self.assertAlmostEqual(d["price"], 1.07)

    def test_tuple_payload(self):
        # the namedtuple may serialise as a list:
        # retcode, deal, order, volume, price, bid, ask, comment, request_id
        txt = json.dumps({"success": True, "message": "ok",
                          "data": [10009, 55, 77, 0.01, 1.2345, 1.2344, 1.2346, "", 1]})
        d = desk.parse_result(txt)
        self.assertEqual(d["ticket"], 77)
        self.assertEqual(d["deal"], 55)
        self.assertAlmostEqual(d["price"], 1.2345)

    def test_error_payload(self):
        d = desk.parse_result(json.dumps({"error": True, "message": "Invalid volume"}))
        self.assertFalse(d["success"])
        self.assertIn("Invalid volume", d["message"])

    def test_plain_text(self):
        d = desk.parse_result("### Error\nsomething broke")
        self.assertIsNone(d["success"])
        self.assertIn("something broke", d["message"])

    def test_empty(self):
        self.assertIsNone(desk.parse_result("")["success"])

    def test_positions_csv_parsing(self):
        csv_text = (",id,time,symbol,type,volume,open,stop_loss,take_profit,profit\n"
                    "0,123,2026-12-18 10:00:00,EURUSD,0,0.01,1.085,1.08,1.09,3.5\n")
        rows = desk._parse_positions(csv_text)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["symbol"], "EURUSD")

    def test_empty_positions_table(self):
        self.assertEqual(desk._parse_positions(POS_CSV), [])


# ===========================================================================
# 4. the signal terminal
# ===========================================================================
class SignalTest(unittest.TestCase):
    def setUp(self):
        _wipe()

    def test_a_market_order_is_posted(self):
        rec = desk.observe_tool("mcp_place_market_order",
                                {"symbol": "EURUSD", "volume": 0.02, "type": "BUY"},
                                True, _market_ok())
        self.assertEqual(rec["status"], "posted")
        self.assertEqual(rec["symbol"], "EURUSD")
        self.assertEqual(rec["side"], "BUY")
        self.assertAlmostEqual(rec["volume"], 0.02)
        self.assertEqual(rec["ticket"], 4242)
        self.assertEqual(len(desk.read_signals(10)), 1)

    def test_a_pending_order_carries_sl_tp_and_rr(self):
        rec = desk.observe_tool("mcp_place_pending_order",
                                {"symbol": "XAUUSD", "volume": 0.1, "type": "BUY_LIMIT",
                                 "price": 2000.0, "stop_loss": 1990.0, "take_profit": 2020.0},
                                True, _market_ok(price=2000.0))
        self.assertAlmostEqual(rec["sl_pct"], 0.5, places=2)
        self.assertAlmostEqual(rec["tp_pct"], 1.0, places=2)
        self.assertAlmostEqual(rec["rr"], 2.0, places=2)

    def test_a_failed_order_is_recorded_as_rejected(self):
        rec = desk.observe_tool("mcp_place_market_order",
                                {"symbol": "EURUSD", "volume": 1, "type": "BUY"},
                                False, json.dumps({"error": True, "message": "Invalid volume"}))
        self.assertEqual(rec["status"], "rejected")
        self.assertIn("Invalid volume", rec["message"])
        self.assertEqual(desk.stats()["rejected"], 1)

    def test_a_risk_block_shows_up_as_a_rejected_signal(self):
        rec = desk.observe_tool("mcp_place_market_order",
                                {"symbol": "EURUSD", "volume": 0.01, "type": "BUY"},
                                False, "RISK BLOCK — cooldown")
        self.assertEqual(rec["status"], "rejected")
        self.assertIn("RISK BLOCK", rec["message"])

    def test_non_order_tools_are_ignored(self):
        self.assertIsNone(desk.observe_tool("mcp_get_account_info", {}, True, "{}"))
        self.assertIsNone(desk.observe_tool("shell", {"command": "ls"}, True, "x"))
        self.assertEqual(desk.read_signals(10), [])

    def test_order_kind_detection(self):
        self.assertEqual(desk.order_kind("mcp_place_market_order"), "market")
        self.assertEqual(desk.order_kind("place_market_order"), "market")
        self.assertEqual(desk.order_kind("mcp_place_pending_order"), "pending")
        self.assertEqual(desk.order_kind("mcp_modify_position"), "modify")
        self.assertEqual(desk.order_kind("mcp_close_position"), "close")
        self.assertEqual(desk.order_kind("mcp_get_account_info"), "")
        self.assertEqual(desk.order_kind("strategy_status"), "")

    def test_modify_and_close_are_posted_too(self):
        desk.observe_tool("mcp_modify_position", {"id": 4242, "stop_loss": 1.08, "take_profit": 1.12},
                          True, json.dumps({"success": True, "message": "ok"}))
        desk.observe_tool("mcp_close_position", {"id": 4242}, True,
                          json.dumps({"success": True, "message": "closed"}))
        rows = desk.read_signals(10)
        self.assertEqual([r["kind"] for r in rows], ["close", "modify"])
        self.assertEqual(rows[1]["ticket"], 4242)
        self.assertEqual(rows[1]["sl"], 1.08)

    def test_signals_are_newest_first(self):
        for i in range(3):
            desk.observe_tool("mcp_place_market_order",
                              {"symbol": "EURUSD", "volume": 0.01, "type": "BUY"},
                              True, _market_ok(order=1000 + i))
        rows = desk.read_signals(10)
        self.assertEqual([r["ticket"] for r in rows], [1002, 1001, 1000])

    def test_signal_line_reads_like_a_ticket(self):
        rec = desk.observe_tool("mcp_place_pending_order",
                                {"symbol": "XAUUSD", "volume": 0.1, "type": "BUY_LIMIT",
                                 "price": 2000.0, "stop_loss": 1990.0, "take_profit": 2020.0},
                                True, _market_ok(price=2000.0))
        line = desk.signal_line(rec)
        self.assertIn("BUY_LIMIT", line)
        self.assertIn("XAUUSD", line)
        self.assertIn("SL 1990", line)
        self.assertIn("TP 2020", line)
        self.assertIn("R:R 2.0", line)

    def test_clear_signals(self):
        _post_trade()
        self.assertEqual(desk.clear_signals(), 1)
        self.assertEqual(desk.read_signals(10), [])

    def test_journal_records_the_signal(self):
        _post_trade()
        ev = [e["event"] for e in strategy.read_journal(50)]
        self.assertIn("signal_posted", ev)


# ===========================================================================
# 5. the risk gate
# ===========================================================================
class GateTest(unittest.TestCase):
    def setUp(self):
        _wipe()
        desk.save_risk({"cooldown_minutes": 0, "max_trades_per_day": 50,
                        "max_trades_per_hour": 50, "max_open_trades": 5,
                        "max_daily_loss_pct": 0, "max_drawdown_pct": 0,
                        "max_lot": 1.0, "risk_per_trade_pct": 1.0,
                        "sl_pct": 0.5, "tp_pct": 1.0, "require_sl": True, "require_tp": True})

    def test_baseline_allows_a_sane_order(self):
        ok, why = desk.check_order("mcp_place_market_order",
                                   {"symbol": "EURUSD", "volume": 0.01, "type": "BUY"})
        self.assertTrue(ok, why)

    def test_risk_disabled_allows_everything(self):
        desk.save_risk({"enabled": False, "max_lot": 0.01})
        ok, _ = desk.check_order("mcp_place_market_order",
                                 {"symbol": "EURUSD", "volume": 50, "type": "BUY"})
        self.assertTrue(ok)

    def test_non_opening_tools_are_never_blocked(self):
        desk.save_risk({"max_lot": 0.01, "cooldown_minutes": 60})
        _post_trade()
        for name in ("mcp_modify_position", "mcp_close_position", "mcp_close_all_positions",
                     "mcp_get_account_info", "shell"):
            ok, why = desk.check_order(name, {"id": 1, "volume": 99, "symbol": "XAUUSD"})
            self.assertTrue(ok, f"{name} must never be blocked: {why}")

    def test_cooldown_blocks_the_next_trade(self):
        desk.save_risk({"cooldown_minutes": 30})
        _post_trade()
        ok, why = desk.check_order("mcp_place_market_order",
                                   {"symbol": "EURUSD", "volume": 0.01, "type": "BUY"})
        self.assertFalse(ok)
        self.assertIn("cooldown", why.lower())
        self.assertIn("Wait", why)

    def test_cooldown_expires(self):
        desk.save_risk({"cooldown_minutes": 30})
        _post_trade(ts=time.time() - 3600)
        ok, why = desk.check_order("mcp_place_market_order",
                                   {"symbol": "EURUSD", "volume": 0.01, "type": "BUY"})
        self.assertTrue(ok, why)

    def test_max_trades_per_day(self):
        desk.save_risk({"max_trades_per_day": 2})
        _post_trade(ts=time.time() - 5)
        _post_trade(ts=time.time() - 4)
        ok, why = desk.check_order("mcp_place_market_order",
                                   {"symbol": "EURUSD", "volume": 0.01, "type": "BUY"})
        self.assertFalse(ok)
        self.assertIn("max trades per day", why.lower())

    def test_yesterdays_trades_do_not_count(self):
        desk.save_risk({"max_trades_per_day": 1})
        _post_trade(ts=time.time() - 26 * 3600)
        ok, why = desk.check_order("mcp_place_market_order",
                                   {"symbol": "EURUSD", "volume": 0.01, "type": "BUY"})
        self.assertTrue(ok, why)

    def test_max_trades_per_hour(self):
        desk.save_risk({"max_trades_per_hour": 1})
        _post_trade(ts=time.time() - 60)
        ok, why = desk.check_order("mcp_place_market_order",
                                   {"symbol": "EURUSD", "volume": 0.01, "type": "BUY"})
        self.assertFalse(ok)
        self.assertIn("per hour", why.lower())

    def test_max_open_trades_reads_the_live_positions(self):
        desk.save_risk({"max_open_trades": 1})
        mcp = _FakeMT5(positions_csv=POS_CSV +
                       "0,123,2026-12-18 10:00:00,EURUSD,0,0.01,1.085,1.08,1.09,3.5\n")
        ok, why = desk.check_order("mcp_place_market_order",
                                   {"symbol": "EURUSD", "volume": 0.01, "type": "BUY"},
                                   mcp=mcp)
        self.assertFalse(ok)
        self.assertIn("already open", why)

    def test_no_open_trades_means_go(self):
        desk.save_risk({"max_open_trades": 1})
        mcp = _FakeMT5()
        ok, why = desk.check_order("mcp_place_market_order",
                                   {"symbol": "EURUSD", "volume": 0.01, "type": "BUY"}, mcp=mcp)
        self.assertTrue(ok, why)

    def test_daily_loss_limit(self):
        desk.save_risk({"max_daily_loss_pct": 3.0})
        st = desk._load_state()
        st["day"] = {"date": desk._today(), "start_equity": 5000.0,
                     "peak_equity": 5000.0, "last_equity": 5000.0}
        desk._write_state(st)
        mcp = _FakeMT5(account=dict(ACCOUNT, equity=4800.0))   # -4%
        ok, why = desk.check_order("mcp_place_market_order",
                                   {"symbol": "EURUSD", "volume": 0.01, "type": "BUY"}, mcp=mcp)
        self.assertFalse(ok)
        self.assertIn("daily loss", why.lower())

    def test_drawdown_limit(self):
        desk.save_risk({"max_drawdown_pct": 5.0, "max_daily_loss_pct": 0})
        st = desk._load_state()
        st["day"] = {"date": desk._today(), "start_equity": 4000.0,
                     "peak_equity": 5200.0, "last_equity": 5000.0}
        desk._write_state(st)
        mcp = _FakeMT5(account=dict(ACCOUNT, equity=4800.0))   # -7.7% from the peak
        ok, why = desk.check_order("mcp_place_market_order",
                                   {"symbol": "EURUSD", "volume": 0.01, "type": "BUY"}, mcp=mcp)
        self.assertFalse(ok)
        self.assertIn("drawdown", why.lower())

    def test_max_lot(self):
        desk.save_risk({"max_lot": 0.05})
        ok, why = desk.check_order("mcp_place_market_order",
                                   {"symbol": "EURUSD", "volume": 0.5, "type": "BUY"})
        self.assertFalse(ok)
        self.assertIn("max_lot", why)

    def test_pending_order_needs_a_stop_loss(self):
        ok, why = desk.check_order("mcp_place_pending_order",
                                   {"symbol": "EURUSD", "volume": 0.01, "type": "BUY_LIMIT",
                                    "price": 1.05, "take_profit": 1.07})
        self.assertFalse(ok)
        self.assertIn("stop_loss", why.lower())

    def test_pending_order_with_sl_and_tp_passes(self):
        ok, why = desk.check_order("mcp_place_pending_order",
                                   {"symbol": "EURUSD", "volume": 0.01, "type": "BUY_LIMIT",
                                    "price": 1.05, "stop_loss": 1.044, "take_profit": 1.062})
        self.assertTrue(ok, why)

    def test_oversized_lot_is_refused_with_the_right_size(self):
        mcp = _FakeMT5()     # equity 5000 → 1% = $50 · SL 0.5% of 1.068 = 0.00534
        ok, why = desk.check_order("mcp_place_market_order",
                                   {"symbol": "EURUSD", "volume": 0.5, "type": "BUY"}, mcp=mcp)
        self.assertFalse(ok)
        self.assertIn("risks", why.lower())
        self.assertIn("lot", why.lower())

    def test_the_refusal_tells_the_model_the_correct_lot(self):
        mcp = _FakeMT5()
        ok, why = desk.check_order("mcp_place_market_order",
                                   {"symbol": "EURUSD", "volume": 0.5, "type": "BUY"}, mcp=mcp)
        self.assertFalse(ok)
        import re
        m = re.search(r"is ([0-9.]+) lot", why)
        self.assertIsNotNone(m, why)
        self.assertGreater(float(m.group(1)), 0)
        # and that size really passes
        ok2, why2 = desk.check_order("mcp_place_market_order",
                                     {"symbol": "EURUSD", "volume": float(m.group(1)),
                                      "type": "BUY"}, mcp=mcp)
        self.assertTrue(ok2, why2)

    def test_a_correct_lot_passes(self):
        mcp = _FakeMT5()
        ok, why = desk.check_order("mcp_place_market_order",
                                   {"symbol": "EURUSD", "volume": 0.05, "type": "BUY"}, mcp=mcp)
        self.assertTrue(ok, why)

    def test_gate_survives_a_dead_mcp(self):
        class Dead(_FakeMT5):
            def _rpc(self, *a, **k):
                raise TimeoutError("mt5 not answering")
        desk.save_risk({"max_lot": 0.01})
        ok, why = desk.check_order("mcp_place_market_order",
                                   {"symbol": "EURUSD", "volume": 0.5, "type": "BUY"},
                                   mcp=Dead())
        self.assertFalse(ok)                      # the lot rule still fires
        self.assertIn("max_lot", why)


# ===========================================================================
# 6. the desk talks to the metatrader server directly
# ===========================================================================
class McpRouteTest(unittest.TestCase):
    def setUp(self):
        _wipe()

    def test_snapshot_reads_account_and_positions(self):
        mcp = _FakeMT5()
        snap = desk.snapshot(mcp)
        self.assertTrue(snap["ok"])
        self.assertEqual(snap["equity"], 5000.0)
        self.assertEqual(snap["positions"], 0)
        self.assertEqual(snap["currency"], "USD")

    def test_snapshot_reports_a_broken_connection(self):
        class Dead(_FakeMT5):
            def _rpc(self, *a, **k):
                raise TimeoutError("no answer")
        snap = desk.snapshot(Dead())
        self.assertFalse(snap["ok"])
        self.assertIn("TimeoutError", snap["error"])

    def test_no_metatrader_server(self):
        class Bare:
            def list(self):
                return [{"name": "playwright", "enabled": True}]
        ok, txt = desk.mcp_call(Bare(), "get_account_info")
        self.assertFalse(ok)
        self.assertIn("not registered", txt)

    def test_the_bystander_server_is_never_asked(self):
        mcp = _FakeMT5()
        ok, txt = desk.mcp_call(mcp, "get_account_info")
        self.assertTrue(ok)
        self.assertIn("equity", txt)
        self.assertEqual(mcp.calls, ["get_account_info"])


# ===========================================================================
# 7. the prompt / run message
# ===========================================================================
class MessageTest(unittest.TestCase):
    def setUp(self):
        _wipe()

    def test_prompt_block_carries_the_numbers(self):
        desk.save_risk({"risk_per_trade_pct": 0.5, "sl_pct": 0.4, "tp_pct": 1.2})
        txt = desk.prompt_block()
        self.assertIn("RISK RULES", txt)
        self.assertIn("0.5%", txt)
        self.assertIn("0.4%", txt)
        self.assertIn("mcp_modify_position", txt)

    def test_prompt_is_only_armed_in_trading_context(self):
        self.assertFalse(desk.prompt_active(False))
        _mk_active_strategy()
        self.assertTrue(desk.prompt_active(False))

    def test_run_message_lists_the_steps_in_order(self):
        st = {"run_id": "run_x", "strategy_name": "S", "kind": "percent", "value": 5.0,
              "profit_pct": 0.0, "trades": 0, "equity": 5000.0,
              "steps": [{"text": "first step", "done_when": "proof a"},
                        {"text": "second step", "done_when": "proof b"}]}
        msg = desk.run_message(st)
        self.assertIn("1. first step", msg)
        self.assertIn("2. second step", msg)
        self.assertLess(msg.index("first step"), msg.index("second step"))
        self.assertIn("IN ORDER", msg)
        self.assertIn("RISK RULES", msg)
        self.assertIn("ONE trade", msg)

    def test_run_message_says_how_progress_looks(self):
        st = {"run_id": "r", "strategy_name": "S", "kind": "percent", "value": 5.0,
              "profit_pct": 2.5, "steps": []}
        self.assertIn("+2.50%", desk.run_message(st))

    def test_amount_target_is_worded_as_money(self):
        st = {"run_id": "r", "strategy_name": "S", "kind": "amount", "value": 100.0,
              "currency": "USD", "profit_pct": 0.0, "steps": []}
        self.assertIn("+100 USD", desk.run_message(st))


# ===========================================================================
# 8. the loop — RUN NOW / STOP / profit target
# ===========================================================================
def _wait_idle(timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if not desk.loop_status().get("running"):
            return True
        time.sleep(0.02)
    return False


class LoopTest(unittest.TestCase):
    def setUp(self):
        _wipe()
        desk.save_risk({"cooldown_minutes": 0, "max_trades_per_day": 500,
                        "max_trades_per_hour": 500})
        desk.save_target({"value": 5.0, "kind": "percent", "poll_seconds": 1,
                          "between_trades_seconds": 0, "max_trades": 0, "max_loss_pct": 0})

    def tearDown(self):
        desk.stop("test cleanup")
        _wait_idle(3)

    def test_run_now_needs_an_active_strategy(self):
        ok, msg = desk.start(runner=lambda m, t: (True, "x"), snapshot_fn=lambda: {})
        self.assertFalse(ok)
        self.assertIn("No strategy is ACTIVE", msg)

    def test_run_now_starts_and_target_reached_stops_it(self):
        _mk_active_strategy()
        equities = [5000.0, 5250.0]          # +5% on the second look
        seen = {"n": 0, "msgs": []}

        def snap():
            i = min(seen["n"], len(equities) - 1)
            seen["n"] += 1
            return {"ok": True, "equity": equities[i], "positions": 0, "currency": "USD"}

        def runner(msg, timeout):
            seen["msgs"].append(msg)
            return True, "done"

        ok, msg = desk.start(runner=runner, snapshot_fn=snap)
        self.assertTrue(ok, msg)
        self.assertTrue(_wait_idle(8), "loop did not stop at the target")
        st = desk.loop_status()
        self.assertFalse(st["running"])
        self.assertIn("TARGET REACHED", st["reason"])
        self.assertAlmostEqual(st["profit_pct"], 5.0, places=2)
        self.assertEqual(len(seen["msgs"]), 1)
        self.assertIn("DESK RUN", seen["msgs"][0])

    def test_loss_limit_stops_the_run(self):
        _mk_active_strategy()
        desk.save_target({"max_loss_pct": 2.0, "value": 50.0})
        equities = [5000.0, 4800.0]
        n = {"i": 0}

        def snap():
            i = min(n["i"], len(equities) - 1)
            n["i"] += 1
            return {"ok": True, "equity": equities[i], "positions": 0, "currency": "USD"}

        ok, _ = desk.start(runner=lambda m, t: (True, "x"), snapshot_fn=snap)
        self.assertTrue(ok)
        self.assertTrue(_wait_idle(8))
        self.assertIn("loss limit", desk.loop_status()["reason"].lower())

    def test_max_trades_stops_the_run(self):
        _mk_active_strategy()
        desk.save_target({"max_trades": 2, "value": 999.0})

        def runner(msg, timeout):
            desk.observe_tool("mcp_place_market_order",
                              {"symbol": "EURUSD", "volume": 0.01, "type": "BUY"},
                              True, _market_ok())
            return True, "traded"

        ok, _ = desk.start(runner=runner, snapshot_fn=lambda: {"ok": True, "equity": 5000.0,
                                                                "positions": 0})
        self.assertTrue(ok)
        self.assertTrue(_wait_idle(10))
        st = desk.loop_status()
        self.assertIn("max trades", st["reason"].lower())
        self.assertEqual(st["trades"], 2)

    def test_stop_really_stops_the_loop(self):
        _mk_active_strategy()
        desk.save_target({"value": 999.0, "between_trades_seconds": 0})
        calls = {"n": 0}

        def runner(msg, timeout):
            calls["n"] += 1
            time.sleep(0.05)
            return True, "x"

        ok, _ = desk.start(runner=runner, snapshot_fn=lambda: {"ok": True, "equity": 5000.0,
                                                                "positions": 0})
        self.assertTrue(ok)
        time.sleep(0.3)
        self.assertTrue(desk.loop_status()["running"])
        desk.stop("stopped by user")
        self.assertTrue(_wait_idle(5), "STOP did not end the loop")
        st = desk.loop_status()
        self.assertFalse(st["running"])
        self.assertEqual(st["reason"], "stopped by user")
        n_after = calls["n"]
        time.sleep(0.3)
        self.assertEqual(calls["n"], n_after, "the runner was called after STOP")

    def test_a_second_run_now_is_refused_while_running(self):
        _mk_active_strategy()
        desk.save_target({"value": 999.0})
        ok, _ = desk.start(runner=lambda m, t: (time.sleep(0.05), (True, "x"))[1],
                           snapshot_fn=lambda: {"ok": True, "equity": 5000.0, "positions": 0})
        self.assertTrue(ok)
        ok2, msg2 = desk.start(runner=lambda m, t: (True, "x"), snapshot_fn=lambda: {})
        self.assertFalse(ok2)
        self.assertIn("already running", msg2)

    def test_the_message_sent_carries_the_users_strategy(self):
        _mk_active_strategy(name="FVG retest",
                            steps=[{"text": "H1 engulfing"}, {"text": "15m FVG retest"}])
        got = []

        def runner(msg, timeout):
            got.append(msg)
            return True, "x"

        ok, _ = desk.start(runner=runner, snapshot_fn=lambda: {"ok": True, "equity": 5000.0,
                                                                "positions": 0})
        self.assertTrue(ok)
        time.sleep(0.2)
        desk.stop()
        _wait_idle(5)
        self.assertTrue(got)
        self.assertIn("FVG retest", got[0])
        self.assertIn("H1 engulfing", got[0])
        self.assertIn("15m FVG retest", got[0])

    def test_daily_loss_limit_stops_the_whole_loop(self):
        _mk_active_strategy()
        desk.save_risk({"max_daily_loss_pct": 3.0, "cooldown_minutes": 0})
        st = desk._load_state()
        st["day"] = {"date": desk._today(), "start_equity": 5200.0,
                     "peak_equity": 5200.0, "last_equity": 5200.0}
        desk._write_state(st)
        calls = {"n": 0}

        def runner(msg, timeout):
            calls["n"] += 1
            return True, "x"

        ok, _ = desk.start(runner=runner,
                           snapshot_fn=lambda: {"ok": True, "equity": 5000.0, "positions": 0})
        self.assertTrue(ok)
        self.assertTrue(_wait_idle(8))
        self.assertIn("daily loss limit", desk.loop_status()["reason"].lower())
        self.assertEqual(calls["n"], 0, "the agent was asked to trade after the daily-loss stop")

    def test_risk_stop_reason_reads_the_day_ledger(self):
        desk.save_risk({"max_daily_loss_pct": 3.0, "max_drawdown_pct": 0})
        st = desk._load_state()
        st["day"] = {"date": desk._today(), "start_equity": 5000.0, "peak_equity": 5000.0}
        desk._write_state(st)
        self.assertEqual(desk.risk_stop_reason({"ok": True, "equity": 5000.0}), "")
        self.assertIn("daily loss", desk.risk_stop_reason({"ok": True, "equity": 4800.0}))

    def test_risk_stop_reason_is_quiet_when_risk_is_off(self):
        desk.save_risk({"enabled": False, "max_daily_loss_pct": 1.0})
        st = desk._load_state()
        st["day"] = {"date": desk._today(), "start_equity": 5000.0, "peak_equity": 5000.0}
        desk._write_state(st)
        self.assertEqual(desk.risk_stop_reason({"ok": True, "equity": 4000.0}), "")

    def test_open_trade_is_waited_on_not_stacked(self):
        _mk_active_strategy()
        desk.save_risk({"max_open_trades": 1})
        calls = {"n": 0}

        def runner(msg, timeout):
            calls["n"] += 1
            return True, "x"

        ok, _ = desk.start(runner=runner,
                           snapshot_fn=lambda: {"ok": True, "equity": 5000.0, "positions": 1})
        self.assertTrue(ok)
        time.sleep(0.3)
        self.assertEqual(calls["n"], 0, "traded again while a position was already open")
        self.assertIn("waiting", desk.loop_status()["phase"])


# ===========================================================================
# 9. brain wiring — the gate sits in front of the MCP layer
# ===========================================================================
class _DummyDevice:
    mode = "native"
    serial = None
    info = {"model": "PC", "acc": "granted", "cli": {}}

    def refresh_mode(self):
        return True


class BrainWiringTest(unittest.TestCase):
    def setUp(self):
        _wipe()

    def _agent(self):
        bus = brain.EventBus()
        confirm = brain.ConfirmationBroker(bus)
        agent = brain.AgentManager(_DummyDevice(), bus, confirm, tools.PluginManager(),
                                   tools.LearningStore(), tools.AttachmentStore(),
                                   tools.MCPManager())
        agent.settings["keys"] = {"openai": "test-key"}
        agent.agents = agent._default_agents()
        return agent

    def test_dispatch_refuses_a_blocked_order_before_the_mcp_layer(self):
        desk.save_risk({"cooldown_minutes": 60})
        _post_trade()
        agent = self._agent()
        called = {"n": 0}
        agent.mcp.call_tool = lambda *a, **k: (called.__setitem__("n", called["n"] + 1) or (True, "{}"))
        ok, out = agent._dispatch_tool({"name": "mcp_place_market_order",
                                        "args": {"symbol": "EURUSD", "volume": 0.01,
                                                 "type": "BUY"}}, None, {})
        self.assertFalse(ok)
        self.assertIn("RISK BLOCK", out)
        self.assertEqual(called["n"], 0, "the order reached the MCP layer despite the block")

    def test_dispatch_lets_an_allowed_order_through(self):
        desk.save_risk({"cooldown_minutes": 0, "max_trades_per_day": 50,
                        "max_trades_per_hour": 50})
        agent = self._agent()
        called = {"n": 0}

        def fake_call(name, args):
            called["n"] += 1
            return True, _market_ok()
        agent.mcp.call_tool = fake_call
        ok, out = agent._dispatch_tool({"name": "mcp_place_market_order",
                                        "args": {"symbol": "EURUSD", "volume": 0.01,
                                                 "type": "BUY"}}, None, {})
        self.assertTrue(ok)
        self.assertEqual(called["n"], 1)

    def test_dispatch_never_blocks_close_or_modify(self):
        desk.save_risk({"cooldown_minutes": 60, "max_lot": 0.001})
        _post_trade()
        agent = self._agent()
        agent.mcp.call_tool = lambda n, a: (True, json.dumps({"success": True}))
        for nm in ("mcp_close_position", "mcp_modify_position"):
            ok, out = agent._dispatch_tool({"name": nm, "args": {"id": 1}}, None, {})
            self.assertTrue(ok, f"{nm} was blocked: {out}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
