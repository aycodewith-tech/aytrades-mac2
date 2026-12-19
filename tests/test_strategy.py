"""
tests/test_strategy.py — Strategy Mode + Journal (ported from AYT ATM 2.4).

Run:   python3 tests/test_strategy.py        (or: python3 -m unittest tests.test_strategy)

Covers
  * the strategy store (ordered steps, enable/disable, edit, delete, reorder)
  * the step gate   (no skipping, evidence required, failure blocks completion)
  * the journal     (JSONL events, filters, notes)
  * the brain wiring (prompt block, tool dispatch, completion gate)
  * a scripted end-to-end agentic loop: a model that tries to call
    task_complete before the steps are done is REFUSED
  * the HTTP endpoints the UI uses

Everything runs in a throw-away HOME so the real ~/.aria is never touched.
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# Sandbox: tools.py derives ARIA_HOME from ~ at import time, so set HOME first.
_SANDBOX = tempfile.mkdtemp(prefix="aria_strategy_test_")
os.environ["HOME"] = _SANDBOX
os.environ["USERPROFILE"] = _SANDBOX
os.environ.pop("ARIA_HOME", None)

import strategy                     # noqa: E402
import tools                        # noqa: E402
import brain                        # noqa: E402
import app as appmod               # noqa: E402


def _wipe():
    shutil.rmtree(strategy.home(), ignore_errors=True)


def _mk_strategy(name="Test strategy", steps=None):
    steps = steps or [{"text": "Step one", "done_when": "proof one"},
                      {"text": "Step two", "done_when": "proof two"}]
    ok, st = strategy.save_strategy({"name": name, "steps": steps})
    assert ok, st
    return st


class _DummyDevice:
    """Only what AgentManager/WebServer touch on the routes we exercise."""
    mode = "native"
    serial = None
    info = {"model": "PC", "acc": "granted", "cli": {}}

    def refresh_mode(self):
        return True


def _make_agent():
    bus = brain.EventBus()
    confirm = brain.ConfirmationBroker(bus)
    plugins = tools.PluginManager()
    learnings = tools.LearningStore()
    attachments = tools.AttachmentStore()
    mcp = tools.MCPManager()
    agent = brain.AgentManager(_DummyDevice(), bus, confirm, plugins,
                               learnings, attachments, mcp)
    agent.settings["keys"] = {"openai": "test-key"}
    agent.settings["default_provider"] = "openai"
    agent.settings["default_model"] = "gpt-4o-mini"
    agent.agents = agent._default_agents()
    return agent, bus, confirm, plugins, learnings, attachments, mcp


# ===========================================================================
# 1. the store
# ===========================================================================
class StoreTests(unittest.TestCase):
    def setUp(self):
        _wipe()

    def test_save_needs_at_least_one_step(self):
        ok, err = strategy.save_strategy({"name": "x", "steps": []})
        self.assertFalse(ok)
        self.assertIn("at least one step", err)
        self.assertEqual(strategy.list_strategies(), [])

    def test_save_renumbers_steps_in_array_order(self):
        st = _mk_strategy(steps=[
            {"text": "first"},
            {"text": "second"},
            {"text": "third"},
        ])
        self.assertEqual([s["id"] for s in st["steps"]], [1, 2, 3])
        self.assertEqual([s["text"] for s in st["steps"]],
                         ["first", "second", "third"])

    def test_blank_step_text_is_dropped(self):
        st = _mk_strategy(steps=[{"text": "  "}, {"text": "real"}, {"text": ""}])
        self.assertEqual([s["text"] for s in st["steps"]], ["real"])

    def test_update_keeps_the_id_and_created(self):
        st = _mk_strategy()
        created = st["created"]
        ok, st2 = strategy.save_strategy({"id": st["id"], "name": "Renamed",
                                          "steps": [{"text": "only step"}]})
        self.assertTrue(ok)
        self.assertEqual(st2["id"], st["id"])
        self.assertEqual(st2["created"], created)
        self.assertEqual(st2["name"], "Renamed")
        self.assertEqual(len(strategy.list_strategies()), 1)

    def test_reorder_is_what_gets_saved(self):
        st = _mk_strategy(steps=[{"text": "A"}, {"text": "B"}, {"text": "C"}])
        steps = st["steps"]
        steps[0], steps[1] = steps[1], steps[0]          # move up
        ok, st2 = strategy.save_strategy({"id": st["id"], "name": st["name"],
                                          "steps": steps})
        self.assertTrue(ok)
        self.assertEqual([s["text"] for s in st2["steps"]], ["B", "A", "C"])
        self.assertEqual([s["id"] for s in st2["steps"]], [1, 2, 3])

    def test_disabled_steps_are_kept_but_flagged(self):
        st = _mk_strategy(steps=[{"text": "A", "enabled": False}, {"text": "B"}])
        self.assertEqual([s["enabled"] for s in st["steps"]], [False, True])

    def test_all_steps_disabled_is_refused(self):
        ok, err = strategy.save_strategy({"name": "x",
                                          "steps": [{"text": "A", "enabled": False}]})
        self.assertFalse(ok)
        self.assertIn("switched off", err)

    def test_activate_then_deactivate(self):
        st = _mk_strategy()
        ok, item = strategy.set_active(st["id"])
        self.assertTrue(ok)
        self.assertEqual(strategy.get_active()["id"], st["id"])
        ok, _ = strategy.set_active("")
        self.assertTrue(ok)
        self.assertIsNone(strategy.get_active())

    def test_activate_unknown_id_is_refused(self):
        ok, err = strategy.set_active("st_nope")
        self.assertFalse(ok)
        self.assertIn("no strategy", err)

    def test_delete_clears_active(self):
        st = _mk_strategy()
        strategy.set_active(st["id"])
        ok, msg = strategy.delete_strategy(st["id"])
        self.assertTrue(ok)
        self.assertEqual(strategy.list_strategies(), [])
        self.assertEqual(strategy.get_active(), None)

    def test_store_is_written_to_disk(self):
        st = _mk_strategy()
        with open(strategy.strategies_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        self.assertEqual(data["items"][0]["id"], st["id"])
        self.assertEqual(len(data["items"][0]["steps"]), 2)


# ===========================================================================
# 2. the step gate — the heart of Strategy Mode
# ===========================================================================
class GateTests(unittest.TestCase):
    def setUp(self):
        _wipe()
        self.st = _mk_strategy(steps=[{"text": "Open File Explorer"},
                                       {"text": "Create the folder Reports"},
                                       {"text": "Move the CSVs"}])
        strategy.set_active(self.st["id"])
        self.run = strategy.begin_run("macOS Auto-Pilot", "run my routine")
        assert self.run is not None

    def test_begin_run_is_none_when_no_strategy_is_active(self):
        strategy.set_active("")
        self.assertIsNone(strategy.begin_run("macOS Auto-Pilot", "anything"))

    def test_a_step_cannot_be_skipped(self):
        ok, msg = self.run.mark_done(2, "evidence for step 2")
        self.assertFalse(ok)
        self.assertIn("cannot be completed before step 1", msg)
        self.assertEqual(self.run.progress(), (0, 3))

    def test_last_step_cannot_be_done_first(self):
        ok, msg = self.run.mark_done(3, "evidence")
        self.assertFalse(ok)
        self.assertIn("step 1", msg)

    def test_a_step_needs_evidence(self):
        ok, msg = self.run.mark_done(1, "   ")
        self.assertFalse(ok)
        self.assertIn("requires evidence", msg)
        self.assertEqual(self.run.progress(), (0, 3))

    def test_steps_complete_in_order_and_finish_the_run(self):
        for i, ev in ((1, "screenshot: explorer is open"),
                      (2, "shell: Test-Path Reports -> True"),
                      (3, "list_dir: 3 files inside")):
            ok, msg = self.run.mark_done(i, ev)
            self.assertTrue(ok, msg)
        self.assertTrue(self.run.all_done())
        self.assertTrue(self.run.finished)
        self.assertEqual(self.run.gate_message(), "")

    def test_unknown_step_id_is_refused(self):
        ok, msg = self.run.mark_done(9, "x")
        self.assertFalse(ok)
        self.assertIn("no step 9", msg)

    def test_failure_blocks_the_completion_gate(self):
        self.run.mark_done(1, "proof 1")
        ok, msg = self.run.mark_fail(2, "the Reports folder is read-only")
        self.assertTrue(ok, msg)
        self.assertFalse(self.run.all_done())
        gate = self.run.gate_message()
        self.assertIn("FAILED", gate)
        self.assertIn("read-only", gate)

    def test_a_failed_step_can_be_retried_and_completed(self):
        self.run.mark_done(1, "proof 1")
        self.run.mark_fail(2, "locked")
        ok, _ = self.run.mark_done(2, "unlocked, folder created")
        self.assertTrue(ok)
        self.assertEqual(self.run.progress(), (2, 3))
        self.assertEqual(self.run.failed(), [])

    def test_mark_fail_needs_a_reason(self):
        ok, msg = self.run.mark_fail(1, "")
        self.assertFalse(ok)
        self.assertIn("reason is required", msg)

    def test_fail_is_refused_out_of_order(self):
        ok, msg = self.run.mark_fail(2, "nope")
        self.assertFalse(ok)
        self.assertIn("step 1", msg)

    def test_a_done_step_cannot_become_failed(self):
        self.run.mark_done(1, "proof")
        ok, msg = self.run.mark_fail(1, "changed my mind")
        self.assertFalse(ok)
        self.assertIn("already complete", msg)

    def test_disabled_steps_are_not_part_of_the_gate(self):
        st = _mk_strategy(name="With a disabled step", steps=[
            {"text": "A"},
            {"text": "B", "enabled": False},
            {"text": "C"},
        ])
        strategy.set_active(st["id"])
        run = strategy.begin_run("macOS Auto-Pilot", "do it")
        self.assertEqual([s["text"] for s in run.steps], ["A", "C"])
        self.assertEqual([s["id"] for s in run.steps], [1, 2])
        self.assertTrue(run.mark_done(1, "proof a")[0])
        self.assertTrue(run.mark_done(2, "proof c")[0])
        self.assertTrue(run.all_done())

    def test_prompt_block_lists_every_step_in_order(self):
        block = self.run.prompt_block()
        self.assertIn("ACTIVE STRATEGY (hard gate)", block)
        self.assertIn("1. Open File Explorer", block)
        self.assertIn("2. Create the folder Reports", block)
        self.assertIn("3. Move the CSVs", block)
        self.assertIn("strictly".lower(), block.lower())
        self.assertIn("strategy_step_done", block)
        self.assertLess(block.index("1. Open File Explorer"),
                        block.index("2. Create the folder Reports"))

    def test_gate_message_names_the_next_step(self):
        gate = self.run.gate_message()
        self.assertIn("NOT complete", gate)
        self.assertIn("0/3", gate)
        self.assertIn("Open File Explorer", gate)
        self.run.mark_done(1, "done really")
        self.assertIn("Create the folder Reports", self.run.gate_message())
        self.assertIn("1/3", self.run.gate_message())

    def test_evidence_must_quote_a_successful_tool_output(self):
        run = strategy.begin_run("macOS Auto-Pilot", "run my routine")
        run.note_tool_output("write_file", "wrote 5 chars to /tmp/x.txt")
        ok, msg = run.mark_done(1, "I definitely did it, trust me")
        self.assertFalse(ok)
        self.assertIn("does not quote any SUCCESSFUL tool output", msg)
        self.assertEqual(run.progress(), (0, 3))
        ok, msg = run.mark_done(1, 'write_file said "wrote 5 chars to /tmp/x.txt"')
        self.assertTrue(ok, msg)

    def test_evidence_grounding_is_skipped_when_no_tool_ran(self):
        # a step recorded before any successful tool output is not blocked
        run = strategy.begin_run("macOS Auto-Pilot", "run my routine")
        self.assertEqual(run.tool_proofs, [])
        ok, _ = run.mark_done(1, "proved by hand")
        self.assertTrue(ok)

    def test_continue_resumes_the_same_run(self):
        self.run.mark_done(1, "proof")
        again = strategy.begin_run("macOS Auto-Pilot",
                                   "Continue from where you left off. Finish the task.")
        self.assertIs(again, self.run)
        self.assertEqual(again.progress(), (1, 3))

    def test_a_new_task_starts_a_fresh_run(self):
        self.run.mark_done(1, "proof")
        fresh = strategy.begin_run("macOS Auto-Pilot", "something completely new")
        self.assertIsNot(fresh, self.run)
        self.assertEqual(fresh.progress(), (0, 3))


# ===========================================================================
# 3. the journal
# ===========================================================================
class JournalTests(unittest.TestCase):
    def setUp(self):
        _wipe()

    def test_saving_and_activating_are_journaled(self):
        st = _mk_strategy()
        strategy.set_active(st["id"])
        ev = [e["event"] for e in strategy.read_journal(50)]
        self.assertIn("strategy_saved", ev)
        self.assertIn("strategy_activated", ev)

    def test_every_step_transition_is_journaled(self):
        st = _mk_strategy()
        strategy.set_active(st["id"])
        run = strategy.begin_run("macOS Auto-Pilot", "task")
        run.mark_done(1, "screenshot proof")
        run.mark_fail(2, "blocked by admin rights")
        strategy.note_run_outcome("macOS Auto-Pilot", "task", "incomplete", False)
        ev = [e["event"] for e in strategy.read_journal(50)[::-1]]
        self.assertEqual(ev, ["strategy_saved", "strategy_activated", "run_started",
                              "step_done", "step_failed", "run_incomplete"])
        entries = strategy.read_journal(50)
        step = next(e for e in entries if e["event"] == "step_done")
        self.assertEqual(step["step"], 1)
        self.assertEqual(step["step_name"], "Step one")
        self.assertIn("screenshot proof", step["detail"])
        self.assertTrue(step["line"])

    def test_read_is_newest_first(self):
        st = _mk_strategy()
        strategy.set_active(st["id"])
        entries = strategy.read_journal(10)
        self.assertEqual(entries[0]["event"], "strategy_activated")

    def test_kind_filter(self):
        st = _mk_strategy()
        strategy.set_active(st["id"])
        run = strategy.begin_run("macOS Auto-Pilot", "t")
        run.mark_done(1, "proof")
        strategy.journal("note", text="a note")
        self.assertEqual([e["event"] for e in strategy.read_journal(50, "notes")], ["note"])
        self.assertEqual([e["event"] for e in strategy.read_journal(50, "steps")], ["step_done"])
        runs = [e["event"] for e in strategy.read_journal(50, "runs")]
        self.assertIn("run_started", runs)
        strat = [e["event"] for e in strategy.read_journal(50, "strategy")]
        self.assertIn("strategy_saved", strat)
        self.assertIn("step_done", strat)

    def test_clear_journal(self):
        strategy.journal("note", text="one")
        strategy.journal("note", text="two")
        self.assertEqual(strategy.clear_journal(), 2)
        self.assertEqual(strategy.read_journal(10), [])

    def test_journal_note_tool(self):
        ok, out = strategy.handle_tool("journal_note", {"text": "hello journal"}, {})
        self.assertTrue(ok, out)
        self.assertEqual(strategy.read_journal(5)[0]["text"], "hello journal")

    def test_journal_read_tool(self):
        strategy.journal("note", text="readable note")
        ok, out = strategy.handle_tool("journal_read", {"limit": 5}, {})
        self.assertTrue(ok)
        self.assertIn("readable note", out)

    def test_corrupt_lines_never_break_the_reader(self):
        strategy.journal("note", text="good")
        with open(strategy.journal_path(), "a", encoding="utf-8") as fh:
            fh.write("{not json\n")
        strategy.journal("note", text="also good")
        texts = [e.get("text") for e in strategy.read_journal(10)]
        self.assertEqual(texts, ["also good", "good"])


# ===========================================================================
# 4. the brain wiring
# ===========================================================================
class BrainTests(unittest.TestCase):
    def setUp(self):
        _wipe()
        (self.agent, self.bus, self.confirm, self.plugins,
         self.learnings, self.attachments, self.mcp) = _make_agent()
        self.agent.settings["supervisor"] = True
        strategy._TLS.run = None          # fresh thread state for every test

    def test_gate_is_inert_without_a_strategy(self):
        # no active strategy -> exactly the old behaviour (None = may finish)
        self.assertIsNone(self.agent._completion_block({"plan": None}, 0))
        self.assertIsNone(strategy.begin_run("macOS Auto-Pilot", "hello"))

    def test_gate_blocks_completion_even_with_the_supervisor_off(self):
        st = _mk_strategy()
        strategy.set_active(st["id"])
        run = strategy.begin_run("macOS Auto-Pilot", "task")
        ctx = {"plan": None, "strategy_run": run}
        self.agent.settings["supervisor"] = False
        block = self.agent._completion_block(ctx, 0)
        self.assertIsNotNone(block)
        self.assertIn("STRATEGY GATE", block)
        self.agent.settings["supervisor"] = True

    def test_gate_allows_completion_when_every_step_is_done(self):
        st = _mk_strategy()
        strategy.set_active(st["id"])
        run = strategy.begin_run("macOS Auto-Pilot", "task")
        ctx = {"plan": None, "strategy_run": run}
        run.mark_done(1, "proof")
        run.mark_done(2, "proof")
        self.assertTrue(run.all_done())
        self.assertIsNone(self.agent._completion_block(ctx, 0))

    def test_tool_dispatch_strategy_step_done_and_refusals(self):
        st = _mk_strategy()
        strategy.set_active(st["id"])
        run = strategy.begin_run("macOS Auto-Pilot", "task")
        ctx = {"strategy_run": run}
        ok, out = self.agent._core_tool("strategy_status", {}, None, ctx)
        self.assertTrue(ok)
        self.assertIn("0/2 steps done", out)
        ok, out = self.agent._core_tool("strategy_step_done",
                                        {"step_id": 2, "evidence": "x"}, None, ctx)
        self.assertFalse(ok)
        self.assertIn("cannot be completed before step 1", out)
        ok, out = self.agent._core_tool("strategy_step_done",
                                        {"step_id": 1, "evidence": "screenshot shows it"},
                                        None, ctx)
        self.assertTrue(ok, out)
        self.assertEqual(run.progress(), (1, 2))

    def test_tool_dispatch_strategy_step_fail(self):
        st = _mk_strategy()
        strategy.set_active(st["id"])
        run = strategy.begin_run("macOS Auto-Pilot", "task")
        ctx = {"strategy_run": run}
        ok, out = self.agent._core_tool("strategy_step_fail",
                                        {"step_id": 1, "reason": "app missing"}, None, ctx)
        self.assertTrue(ok, out)
        self.assertEqual(run.failed()[0]["reason"], "app missing")

    def test_strategy_tools_only_offered_while_a_run_exists(self):
        names = [t["name"] for t in tools.WIN_TOOLS]
        self.assertIn("journal_note", names)          # journal is always on
        self.assertIn("journal_read", names)
        self.assertNotIn("strategy_step_done", names)  # only added per run
        self.assertEqual({t["name"] for t in strategy.tool_schemas()},
                         {"strategy_status", "strategy_step_done", "strategy_step_fail"})

    def test_run_outcome_is_journaled(self):
        strategy.note_run_outcome("macOS Auto-Pilot", "a task", "all good", True)
        e = strategy.read_journal(5)[0]
        self.assertEqual(e["event"], "task_completed")
        self.assertEqual(e["task"], "a task")


# ===========================================================================
# 5. end-to-end: a scripted model inside the real agentic loop
# ===========================================================================
class ScriptedLoopTests(unittest.TestCase):
    """Drives brain.AgentManager._run_agentic with a fake LLM."""

    def setUp(self):
        _wipe()
        (self.agent, self.bus, self.confirm, self.plugins,
         self.learnings, self.attachments, self.mcp) = _make_agent()
        self.agent.settings["supervisor"] = True
        self.agent.settings["plan_mode"] = False
        self.agent.settings["brain_improvements"] = False
        self.confirm.auto_yes = True          # don't block on the confirm broker
        strategy._TLS.run = None
        self.sys_prompts = []
        self.tool_names = []

    def _run(self, script):
        """script: list of responses; each is ('text', str) or ('call', name, args)."""
        calls = {"n": 0}
        real = brain.call_llm

        def fake(provider, key, model, system, messages, tools_, thinking=None):
            self.sys_prompts.append(system)
            self.tool_names.append([t["name"] for t in tools_])
            i = calls["n"]
            calls["n"] += 1
            if i >= len(script):
                return {"type": "text", "text": "out of script", "usage": {}}
            step = script[i]
            if step[0] == "text":
                return {"type": "text", "text": step[1], "usage": {}}
            _, name, args = step
            return {"type": "tool_use", "text": "", "usage": {},
                    "calls": [{"id": "c%d" % i, "name": name, "args": args}]}

        brain.call_llm = fake
        try:
            agent = self.agent.agents["macOS Auto-Pilot"]
            out, ok = self.agent._run_agentic("macOS Auto-Pilot", agent,
                                              "run my strategy", tools.CancelToken(), False)
            # same lifecycle as AgentManager.run_agent's worker thread
            strategy.note_run_outcome("macOS Auto-Pilot", "run my strategy", out, ok)
        finally:
            brain.call_llm = real
        return out, ok

    def test_the_strategy_block_and_tools_reach_the_model(self):
        st = _mk_strategy()
        strategy.set_active(st["id"])
        self._run([("text", "done")])
        self.assertIn("# Strategy Mode — ACTIVE STRATEGY (hard gate)", self.sys_prompts[0])
        self.assertIn("1. Step one", self.sys_prompts[0])
        self.assertIn("strategy_step_done", self.tool_names[0])

    def test_model_cannot_finish_before_the_steps_are_done(self):
        st = _mk_strategy()
        strategy.set_active(st["id"])
        target = os.path.join(_SANDBOX, "proof_note.txt")
        proof = f'write_file -> "wrote 24 chars to {target}"'
        out, ok = self._run([
            ("call", "write_file", {"path": target, "content": "one two three four five!"}),
            ("call", "task_complete", {"summary": "all done, promise"}),
            ("call", "strategy_step_done", {"step_id": 1, "evidence": proof}),
            ("call", "task_complete", {"summary": "done now"}),
            ("call", "strategy_step_done", {"step_id": 2, "evidence": proof}),
            ("call", "read_file", {"path": target}),                     # proof-before-claims check
            ("call", "task_complete", {"summary": "everything is really done"}),
        ])
        self.assertTrue(ok, out)
        self.assertIn("everything is really done", out)
        # the blocked attempts did not end the run early
        self.assertGreaterEqual(len(self.sys_prompts), 5)
        run = strategy.last_run_dict()
        self.assertEqual(run["done"], 2)
        self.assertEqual(run["total"], 2)
        events = [e["event"] for e in strategy.read_journal(50)]
        self.assertIn("run_completed", events)

    def test_run_ends_incomplete_when_the_model_never_does_the_steps(self):
        st = _mk_strategy()
        strategy.set_active(st["id"])
        out, ok = self._run([("call", "task_complete", {"summary": "done"})] * 7)
        self.assertFalse(ok, out)
        self.assertIn("INCOMPLETE", out)
        self.assertIn("STRATEGY GATE", out)
        self.assertFalse(strategy.last_run_dict()["finished"])

    def test_the_worker_journals_the_outcome_of_a_gated_run(self):
        """The real AgentManager.run_agent path (worker thread) journals the outcome."""
        st = _mk_strategy()
        strategy.set_active(st["id"])
        done = threading.Event()
        holder = {}
        real = brain.call_llm

        def fake(*a, **k):
            return {"type": "tool_use", "text": "", "usage": {},
                    "calls": [{"id": "c1", "name": "task_complete",
                               "args": {"summary": "done"}}]}

        brain.call_llm = fake
        try:
            self.agent.run_agent("macOS Auto-Pilot", "run my strategy",
                                 lambda out: (holder.setdefault("out", out), done.set()))
            self.assertTrue(done.wait(30), "the run did not finish")
        finally:
            brain.call_llm = real
        events = [e["event"] for e in strategy.read_journal(50)]
        self.assertIn("run_started", events)
        self.assertIn("run_incomplete", events)
        self.assertIn("STRATEGY GATE", holder["out"])

    def test_no_strategy_means_no_gate_and_no_extra_tools(self):
        out, ok = self._run([("call", "task_complete", {"summary": "plain task done"})])
        self.assertTrue(ok, out)
        self.assertNotIn("Strategy Mode", self.sys_prompts[0])
        self.assertNotIn("strategy_step_done", self.tool_names[0])
        self.assertIn("journal_note", self.tool_names[0])


# ===========================================================================
# 6. the HTTP endpoints the UI calls
# ===========================================================================
class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _wipe()
        (cls.agent, cls.bus, cls.confirm, cls.plugins,
         cls.learnings, cls.attachments, cls.mcp) = _make_agent()
        cls.web = appmod.WebServer(_DummyDevice(), cls.agent, cls.bus, cls.confirm,
                                   tools.ScheduleStore(), cls.plugins, cls.learnings,
                                   cls.attachments, cls.mcp, port=0)
        cls.httpd = cls.web.serve_forever()
        cls.port = cls.web.port
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def _get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=10) as r:
            return json.loads(r.read().decode())

    def _post(self, path, payload):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(payload).encode(), method="POST",
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode())

    def test_round_trip_save_activate_journal(self):
        _wipe()
        d = self._get("/api/strategies")
        self.assertEqual(d["strategies"], [])
        self.assertEqual(d["active"], "")

        saved = self._post("/api/strategies/save", {
            "name": "UI round trip",
            "steps": [{"text": "do A", "done_when": "A seen"},
                      {"text": "do B"}]})
        self.assertTrue(saved["ok"])
        sid = saved["strategy"]["id"]
        self.assertEqual(len(saved["strategy"]["steps"]), 2)

        act = self._post("/api/strategies/activate", {"id": sid})
        self.assertTrue(act["ok"])
        d = self._get("/api/strategies")
        self.assertEqual(d["active"], sid)
        self.assertEqual(len(d["strategies"]), 1)

        self.assertTrue(self._post("/api/journal/add", {"text": "note over http"})["ok"])
        j = self._get("/api/journal?limit=50")
        self.assertEqual(j["entries"][0]["line"], "note over http")
        self.assertTrue(any(e["event"] == "strategy_activated" for e in j["entries"]))

        kinds = self._get("/api/journal?limit=50&kind=notes")
        self.assertEqual([e["event"] for e in kinds["entries"]], ["note"])

        off = self._post("/api/strategies/activate", {"id": ""})
        self.assertTrue(off["ok"])
        self.assertEqual(self._get("/api/strategies")["active"], "")

        gone = self._post("/api/strategies/delete", {"id": sid})
        self.assertTrue(gone["ok"])
        self.assertEqual(self._get("/api/strategies")["strategies"], [])

    def test_saving_an_empty_strategy_is_rejected_with_a_message(self):
        d = self._post("/api/strategies/save", {"name": "nothing", "steps": []})
        self.assertFalse(d["ok"])
        self.assertIn("at least one step", d["error"])

    def test_the_page_ships_the_strategy_and_journal_ui(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/", timeout=10) as r:
            html = r.read().decode()
        for needle in ("openStrategy()", "openJournal()", "st-body", "jd-note",
                       "/api/strategies/save", "🎯", "📓"):
            self.assertIn(needle, html)


if __name__ == "__main__":
    unittest.main(verbosity=2)
