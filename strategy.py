"""
strategy.py — STEP-GATED strategies + journal for ARIA (Windows)
================================================================

Ported from the AYT ATM 2.4 trading desk's *Strategy Mode*.  There, a playbook
is an ORDERED list of steps the market must satisfy one after the other before
an order may be sent — the model is never allowed to improvise a trade.

Here the same idea gates the PC agent.  A **Strategy** is a named, ordered list
of steps the user wrote.  While a strategy is ACTIVE:

  * the steps are injected into the system prompt as a hard gate;
  * step N is only ever accepted once step N-1 is done — a step can never be
    skipped, reordered or satisfied out of sequence;
  * a step cannot be marked done without EVIDENCE (the tool output that proves
    it really happened) — the same proof rule as ``update_step``;
  * if a step fails, the strategy cannot be completed and the supervisor
    refuses ``task_complete``: the run ends INCOMPLETE instead of pretending;
  * every transition is written to the journal (JSONL) — the same idea as the
    per-mode journal in the trading app.

Nothing in here touches the agent loop's own logic: with no active strategy
``begin_run()`` returns ``None`` and the caller behaves exactly as it did
before.  Everything is additive.

Storage (under ``~/.aria`` — ``ARIA_HOME`` overrides it, for tests):
    strategies.json   {"active": "<id>", "items": [ ...strategies ]}
    journal.jsonl     one JSON object per line, newest last (file order)
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid

# ---------------------------------------------------------------------------
# constants
# ---------------------------------------------------------------------------
DEFAULT_NAME = "Untitled strategy"
MAX_STEPS = 40
MAX_TEXT = 500
MAX_WHEN = 400
MAX_EVIDENCE = 400
MAX_TASK = 200
MAX_DETAIL = 400
PROOF_MIN = 12          # a verbatim chunk this long counts as quoted tool proof

NO_RUN = ("No strategy run is in progress. Either no strategy is active, or this "
          "run was not started with one (activate a strategy in the 🎯 Strategy panel).")

# events the UI filter chips map to
KIND_EVENTS = {
    "runs": ("run_started", "run_completed", "run_incomplete",
             "task_completed", "task_incomplete"),
    "steps": ("step_done", "step_failed"),
    "notes": ("note",),
    "strategy": ("strategy_saved", "strategy_deleted",
                 "strategy_activated", "strategy_deactivated",
                 "step_done", "step_failed",
                 "run_started", "run_completed", "run_incomplete"),
}

_LOCK = threading.RLock()
_TLS = threading.local()          # per-thread active run (see begin_run)
_LAST = {"obj": None}             # last run object — for the UI


# ---------------------------------------------------------------------------
# paths
# ---------------------------------------------------------------------------
def home() -> str:
    """Data directory.  ``ARIA_HOME`` (env) wins so tests can sandbox it."""
    return os.environ.get("ARIA_HOME") or os.path.expanduser("~/.aria")


def strategies_path() -> str:
    return os.path.join(home(), "strategies.json")


def journal_path() -> str:
    return os.path.join(home(), "journal.jsonl")


# ---------------------------------------------------------------------------
# journal — append-only JSONL, never raises
# ---------------------------------------------------------------------------
def _one_line(v, n=MAX_DETAIL) -> str:
    return " ".join(str(v if v is not None else "").split())[:n]


def journal(event: str, **fields):
    """Append one entry to the journal.  Never raises.  Returns the entry."""
    try:
        entry = {"event": str(event)}
        entry.update(fields)
        entry.setdefault("ts", time.time())
        entry.setdefault("time", time.strftime("%Y-%m-%d %H:%M:%S"))
        with _LOCK:
            d = home()
            if d and not os.path.isdir(d):
                os.makedirs(d, exist_ok=True)
            with open(journal_path(), "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, default=str) + "\n")
        return entry
    except Exception:
        return None


def describe_entry(e: dict) -> str:
    """One-line human summary of a journal entry (the UI shows this)."""
    ev = str(e.get("event") or "")
    if ev in ("step_done", "step_failed"):
        verb = "done" if ev == "step_done" else "FAILED"
        return (f"step {e.get('step')}/{e.get('steps_total', '?')} "
                f"“{_one_line(e.get('step_name'), 90)}” {verb} — {_one_line(e.get('detail'), 200)}")
    if ev == "run_started":
        return f"run started · {e.get('strategy', '')} · {e.get('steps', '?')} step(s) · {_one_line(e.get('task'), 120)}"
    if ev == "run_completed":
        return (f"strategy {e.get('strategy', '')} COMPLETED · {e.get('steps_done', '?')}/"
                f"{e.get('steps_total', '?')} steps")
    if ev == "run_incomplete":
        return (f"strategy {e.get('strategy', '')} INCOMPLETE · {e.get('steps_done', '?')}/"
                f"{e.get('steps_total', '?')} steps · {_one_line(e.get('detail'), 160)}")
    if ev == "strategy_saved":
        return f"{e.get('strategy', '')} saved · {e.get('steps', '?')} step(s)"
    if ev == "strategy_deleted":
        return f"{e.get('strategy', '')} deleted"
    if ev == "strategy_activated":
        return f"{e.get('strategy', '')} ACTIVATED — every run is now gated by it"
    if ev == "strategy_deactivated":
        return "strategy deactivated — Strategy Mode is OFF"
    if ev == "note":
        return _one_line(e.get("text"), 300)
    if ev == "task_completed":
        return f"task completed · {_one_line(e.get('task'), 120)}"
    if ev == "task_incomplete":
        return f"task incomplete · {_one_line(e.get('task'), 120)}"
    return _one_line(e.get("detail") or e.get("text") or "", 300)


def read_journal(limit: int = 200, kind: str = "") -> list:
    """Last ``limit`` journal entries, NEWEST FIRST.  ``kind`` filters by chip."""
    try:
        limit = max(1, min(2000, int(limit)))
    except Exception:
        limit = 200
    want = KIND_EVENTS.get(str(kind or "").lower())
    out = []
    try:
        with open(journal_path(), "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    e = json.loads(line)
                except Exception:
                    continue
                if not isinstance(e, dict):
                    continue
                if want and e.get("event") not in want:
                    continue
                e["line"] = describe_entry(e)
                out.append(e)
    except Exception:
        return []
    return out[-limit:][::-1]


def clear_journal() -> int:
    """Truncate the journal.  Returns how many entries were removed."""
    with _LOCK:
        n = len(read_journal(2000))
        try:
            os.makedirs(home(), exist_ok=True)
            with open(journal_path(), "w", encoding="utf-8") as fh:
                fh.write("")
        except Exception:
            return 0
        return n


# ---------------------------------------------------------------------------
# storage
# ---------------------------------------------------------------------------
def _load_store() -> dict:
    with _LOCK:
        try:
            with open(strategies_path(), "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict) and isinstance(data.get("items"), list):
                return {"active": str(data.get("active") or ""),
                        "items": [s for s in data["items"] if isinstance(s, dict)]}
        except Exception:
            pass
        return {"active": "", "items": []}


def _write_store(store: dict) -> None:
    with _LOCK:
        d = home()
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        path = strategies_path()
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(store, fh, indent=2, default=str)
        os.replace(tmp, path)


def normalise_steps(raw) -> list:
    """Coerce whatever the UI sent into a clean, ORDERED list of steps.

    Accepts strings or dicts.  Empty text is dropped.  Ids are re-numbered
    1..n in array order — the order IS the strategy.
    """
    out = []
    for item in (raw or []):
        if isinstance(item, str):
            item = {"text": item}
        if not isinstance(item, dict):
            continue
        text = _one_line(item.get("text"), MAX_TEXT)
        if not text:
            continue
        out.append({"text": text,
                    "done_when": _one_line(item.get("done_when"), MAX_WHEN),
                    "enabled": bool(item.get("enabled", True))})
        if len(out) >= MAX_STEPS:
            break
    for i, s in enumerate(out):
        s["id"] = i + 1
    return out


def list_strategies() -> list:
    return _load_store()["items"]


def get_strategy(sid: str):
    sid = str(sid or "")
    for s in _load_store()["items"]:
        if s.get("id") == sid:
            return s
    return None


def get_active():
    """The active strategy dict, or None."""
    store = _load_store()
    aid = store.get("active") or ""
    if not aid:
        return None
    for s in store["items"]:
        if s.get("id") == aid:
            return s
    return None


def save_strategy(payload: dict):
    """Create or update a strategy.  Returns ``(ok, strategy | error message)``."""
    payload = dict(payload or {})
    steps = normalise_steps(payload.get("steps"))
    if not steps:
        return False, ("REFUSED: a strategy needs at least one step. Add a step with "
                       "some text, then save again.")
    if not any(s.get("enabled", True) for s in steps):
        return False, ("REFUSED: every step is switched off — enable at least one step "
                       "or the strategy could never complete.")
    name = _one_line(payload.get("name"), 120) or DEFAULT_NAME
    desc = str(payload.get("description") or "")[:600]
    now = time.time()
    with _LOCK:
        store = _load_store()
        sid = str(payload.get("id") or "").strip()
        item = None
        for s in store["items"]:
            if s.get("id") == sid:
                item = s
                break
        if item is None:
            sid = "st_" + uuid.uuid4().hex[:8]
            item = {"id": sid, "created": now}
            store["items"].append(item)
        item.update({"id": sid, "name": name, "description": desc,
                     "steps": steps, "updated": now})
        _write_store(store)
    journal("strategy_saved", strategy=name, strategy_id=sid, steps=len(steps),
            detail=" → ".join(s["text"][:60] for s in steps if s.get("enabled", True)))
    return True, item


def delete_strategy(sid: str):
    """Delete a strategy.  Returns ``(ok, message)``."""
    sid = str(sid or "")
    with _LOCK:
        store = _load_store()
        keep = [s for s in store["items"] if s.get("id") != sid]
        if len(keep) == len(store["items"]):
            return False, f"no strategy with id '{sid}'"
        gone = next(s for s in store["items"] if s.get("id") == sid)
        store["items"] = keep
        if store.get("active") == sid:
            store["active"] = ""
        _write_store(store)
    journal("strategy_deleted", strategy=gone.get("name", ""), strategy_id=sid)
    if store.get("active") == "":
        journal("strategy_deactivated")
    return True, f"deleted '{gone.get('name', sid)}'"


def set_active(sid: str):
    """Activate a strategy (``""`` or ``None`` deactivates).  Returns ``(ok, item|msg)``."""
    sid = str(sid or "")
    with _LOCK:
        store = _load_store()
        if not sid:
            was = store.get("active") or ""
            store["active"] = ""
            _write_store(store)
            journal("strategy_deactivated", strategy_id=was)
            return True, None
        item = next((s for s in store["items"] if s.get("id") == sid), None)
        if item is None:
            return False, f"no strategy with id '{sid}'"
        if not any(s.get("enabled", True) for s in (item.get("steps") or [])):
            return False, "that strategy has no enabled steps — nothing to follow"
        store["active"] = sid
        _write_store(store)
    journal("strategy_activated", strategy=item.get("name", ""), strategy_id=sid,
            steps=len([s for s in item.get("steps") or [] if s.get("enabled", True)]))
    return True, item


# ---------------------------------------------------------------------------
# the step gate
# ---------------------------------------------------------------------------
class StrategyRun:
    """One live pass through a strategy's steps — STRICTLY SEQUENTIAL.

    Mirrors ``PlaybookRunner`` in the trading app: the next step is the only
    one that may be satisfied; a later step is refused while an earlier one is
    pending; a step needs evidence; a failed step can never be "completed by
    silence".
    """

    def __init__(self, strategy: dict, task: str = ""):
        self.run_id = "run_" + uuid.uuid4().hex[:8]
        self.strategy_id = str(strategy.get("id") or "")
        self.strategy_name = str(strategy.get("name") or DEFAULT_NAME)
        self.task = _one_line(task, MAX_TASK)
        self.started = time.time()
        self.steps = []
        n = 0
        for st in (strategy.get("steps") or []):
            if not st.get("enabled", True):
                continue
            n += 1
            self.steps.append({"id": n, "text": str(st.get("text") or ""),
                               "done_when": str(st.get("done_when") or ""),
                               "status": "pending", "evidence": "", "reason": "",
                               "ts": 0.0})
        self.finished = False
        self.tool_proofs = []        # successful tool outputs seen during this run

    # -- evidence ---------------------------------------------------------
    def note_tool_output(self, name, text):
        """Remember a SUCCESSFUL tool output so evidence can be grounded in it.

        Called by the agent loop for every tool call that returned ok=True.
        Errors are never recorded — quoting an error proves nothing.
        """
        t = " ".join(str(text if text is not None else "").split())
        if not t:
            return
        self.tool_proofs.append({"name": str(name or ""), "text": t[:4000],
                                 "ts": time.time()})
        if len(self.tool_proofs) > 60:
            del self.tool_proofs[0]

    def _grounded(self, evidence: str) -> bool:
        """True when the evidence quotes a successful tool output verbatim."""
        ev = " ".join(str(evidence or "").split()).lower()
        if not ev:
            return False
        for p in self.tool_proofs:
            t = p["text"].lower()
            if not t:
                continue
            if t in ev or ev in t:
                return True
            for i in range(0, max(0, len(ev) - PROOF_MIN + 1)):
                if ev[i:i + PROOF_MIN] in t:
                    return True
        return False

    # -- state ----------------------------------------------------------
    def get(self, sid):
        try:
            sid = int(sid)
        except Exception:
            return None
        for s in self.steps:
            if s["id"] == sid:
                return s
        return None

    def progress(self):
        return sum(1 for s in self.steps if s["status"] == "done"), len(self.steps)

    def pending(self):
        return [s for s in self.steps if s["status"] != "done"]

    def next_step(self):
        p = self.pending()
        return p[0] if p else None

    def failed(self):
        return [s for s in self.steps if s["status"] == "failed"]

    def all_done(self):
        return bool(self.steps) and all(s["status"] == "done" for s in self.steps)

    # -- transitions -----------------------------------------------------
    def mark_done(self, step_id, evidence=""):
        """Complete ONE step.  Returns ``(ok, message)``.  Refuses skips."""
        if not self.steps:
            return False, "this strategy has no enabled steps"
        step = self.get(step_id)
        if step is None:
            return False, (f"no step {step_id} — the strategy has steps "
                           f"1..{len(self.steps)}")
        if step["status"] == "done":
            return False, f"step {step_id} is already complete — nothing changed"
        ev = _one_line(evidence, MAX_EVIDENCE)
        if not ev:
            return False, ("REFUSED: marking a step done requires evidence — the exact "
                           "tool output that proves it really happened. Nothing was "
                           "changed. Verify the step first, then call "
                           "strategy_step_done again with the evidence.")
        before = [s for s in self.steps
                  if s["id"] < step["id"] and s["status"] != "done"]
        if before:
            b = before[0]
            return False, (f"REFUSED: step {step_id} cannot be completed before step "
                           f"{b['id']} (“{b['text']}”). The strategy is executed in "
                           f"order — no step may be skipped. Do step {b['id']} first.")
        if self.tool_proofs and not self._grounded(ev):
            return False, ("REFUSED: the evidence does not quote any SUCCESSFUL tool "
                           "output from this run, so it proves nothing. Copy the "
                           "actual line a tool returned (e.g. the path, the value, "
                           "the text it printed). If the step could NOT be done, do "
                           "not mark it done — call strategy_step_fail(step_id, "
                           "reason) and say so honestly.")
        step["status"] = "done"
        step["evidence"] = ev
        step["reason"] = ""
        step["ts"] = time.time()
        journal("step_done", strategy=self.strategy_name, strategy_id=self.strategy_id,
                run_id=self.run_id, step=step["id"], steps_total=len(self.steps),
                step_name=step["text"], detail=ev)
        if self.all_done():
            self.finished = True
            # The run_completed journal entry is written once, by
            # note_run_outcome() when the run really ends — not twice.
        return True, f"step {step['id']} → done (evidence: {ev[:120]})"

    def mark_fail(self, step_id, reason=""):
        """Mark a step FAILED.  Returns ``(ok, message)``."""
        if not self.steps:
            return False, "this strategy has no enabled steps"
        step = self.get(step_id)
        if step is None:
            return False, (f"no step {step_id} — the strategy has steps "
                           f"1..{len(self.steps)}")
        if step["status"] == "done":
            return False, (f"step {step_id} is already complete — it cannot be marked "
                           f"failed afterwards")
        rz = _one_line(reason, MAX_EVIDENCE)
        if not rz:
            return False, ("reason is required — say what blocked the step so the "
                           "journal is honest")
        before = [s for s in self.steps
                  if s["id"] < step["id"] and s["status"] != "done"]
        if before:
            b = before[0]
            return False, (f"REFUSED: step {step_id} is not the current step — step "
                           f"{b['id']} (“{b['text']}”) comes first.")
        step["status"] = "failed"
        step["reason"] = rz
        step["ts"] = time.time()
        journal("step_failed", strategy=self.strategy_name, strategy_id=self.strategy_id,
                run_id=self.run_id, step=step["id"], steps_total=len(self.steps),
                step_name=step["text"], detail=rz)
        return True, f"step {step['id']} → FAILED ({rz[:120]})"

    # -- rendering -------------------------------------------------------
    def render(self) -> str:
        d, n = self.progress()
        out = [f"STRATEGY: “{self.strategy_name}”  —  {d}/{n} steps done"]
        if not self.steps:
            out.append("  (no enabled steps)")
        for s in self.steps:
            mark = {"pending": "☐", "done": "☑", "failed": "✗"}.get(s["status"], "·")
            extra = ""
            if s.get("evidence"):
                extra = f" — evidence: {s['evidence'][:140]}"
            elif s.get("reason"):
                extra = f" — reason: {s['reason'][:140]}"
            when = f"  (done when: {s['done_when']})" if s.get("done_when") else ""
            out.append(f"  {mark} {s['id']}. {s['text']}{when}{extra}")
        return "\n".join(out)

    def prompt_block(self) -> str:
        """The system-prompt section that turns the strategy into a hard gate."""
        d, n = self.progress()
        lines = [
            "# Strategy Mode — ACTIVE STRATEGY (hard gate)",
            f'The user activated the strategy “{self.strategy_name}” (id {self.strategy_id}).',
            "It is THEIR OWN ordered plan for this run — a hard gate, not a suggestion.",
            "",
            f"Steps ({d}/{n} already done before this run started):" if d else "Steps:",
        ]
        for s in self.steps:
            when = f"   [done when: {s['done_when']}]" if s.get("done_when") else ""
            lines.append(f"  {s['id']}. {s['text']}{when}")
        lines += [
            "",
            "Rules — no exceptions:",
            "- Execute the steps STRICTLY IN ORDER. Never skip, reorder or merge a step.",
            "- A step counts only after you have really done it AND verified it with a",
            "  read-only tool. Record it with strategy_step_done(step_id, evidence) and",
            "  COPY the line the tool actually returned into evidence — evidence that does",
            "  not quote a successful tool output from this run is refused.",
            "- If a step cannot be done, call strategy_step_fail(step_id, reason). Never pretend.",
            "- task_complete — and any text-only final answer — is REFUSED while a step is",
            "  unfinished or failed. If the plan cannot be completed, say so plainly.",
            "- strategy_status() shows where the run stands at any time.",
        ]
        return "\n".join(lines)

    def gate_message(self) -> str:
        """The supervisor's rejection message while the strategy is incomplete."""
        pend = self.pending()
        if not pend:
            return ""
        s = pend[0]
        d, n = self.progress()
        if s["status"] == "failed":
            return (f"STRATEGY GATE: step {s['id']} of {n} — “{s['text']}” — FAILED "
                    f"({s['reason'][:200]}). A failed step means the strategy cannot be "
                    f"completed, so this run may NOT be reported as done. Either redo "
                    f"that step and prove it with strategy_step_done({s['id']}, evidence), "
                    f"or finish and tell the user plainly which step failed and why.")
        return (f"STRATEGY GATE: the active strategy “{self.strategy_name}” is NOT "
                f"complete — {d}/{n} steps done. Next step is {s['id']}: “{s['text']}”. "
                f"Follow the strategy in order (no skipping), then record it with "
                f"strategy_step_done(step_id, evidence) once you have actually done and "
                f"verified it. task_complete is refused until every step is done.")

    def to_dict(self) -> dict:
        d, n = self.progress()
        return {"run_id": self.run_id, "strategy_id": self.strategy_id,
                "strategy_name": self.strategy_name, "task": self.task,
                "started": self.started, "finished": self.finished,
                "done": d, "total": n,
                "steps": [dict(s) for s in self.steps]}


# ---------------------------------------------------------------------------
# run lifecycle
# ---------------------------------------------------------------------------
_CONTINUE_HINTS = ("continue from where you left off", "continue")


def begin_run(agent_name: str = "", task: str = ""):
    """Start (or resume) the run for the ACTIVE strategy.

    Returns ``None`` when no strategy is active — the caller then behaves
    exactly as it always did.
    """
    strat = get_active()
    if not strat:
        _TLS.run = None          # never leave a stale run on this thread
        return None
    steps = [s for s in (strat.get("steps") or []) if s.get("enabled", True)]
    if not steps:
        _TLS.run = None
        return None
    t = _one_line(task, MAX_TASK).lower()
    prev = _LAST.get("obj")
    resumed = False
    if (prev is not None and prev.strategy_id == strat.get("id")
            and not prev.all_done() and t.startswith(_CONTINUE_HINTS)):
        run = prev
        resumed = True
    else:
        run = StrategyRun(strat, task)
    _TLS.run = run
    _LAST["obj"] = run
    if not resumed:
        journal("run_started", strategy=run.strategy_name,
                strategy_id=run.strategy_id, run_id=run.run_id,
                steps=len(run.steps), task=run.task, agent=agent_name)
    return run


def current_run():
    """The run belonging to this thread (None if there is none)."""
    return getattr(_TLS, "run", None)


def last_run_dict():
    r = _LAST.get("obj")
    return r.to_dict() if r is not None else None


def note_run_outcome(agent_name: str, user_input, out, ok: bool):
    """Called once when a run finishes — journals the outcome.  Never raises."""
    try:
        run = getattr(_TLS, "run", None)
        _TLS.run = None
        task = _one_line(user_input, MAX_TASK)
        text = _one_line(out, MAX_DETAIL)
        if run is not None:
            d, n = run.progress()
            ev = "run_completed" if (ok and run.all_done()) else "run_incomplete"
            journal(ev, strategy=run.strategy_name, strategy_id=run.strategy_id,
                    run_id=run.run_id, steps_done=d, steps_total=n,
                    ok=bool(ok), task=task, detail=text)
        else:
            journal("task_completed" if ok else "task_incomplete",
                    agent=agent_name, task=task, detail=text)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# tools
# ---------------------------------------------------------------------------
STRATEGY_TOOL_NAMES = ("strategy_status", "strategy_step_done", "strategy_step_fail")
JOURNAL_TOOL_NAMES = ("journal_note", "journal_read")
TOOL_NAMES = STRATEGY_TOOL_NAMES + JOURNAL_TOOL_NAMES


def tool_schemas() -> list:
    """The step-gate tools — offered to the model ONLY while a run exists."""
    return [
        {"name": "strategy_status",
         "description": ("Show the active strategy: every step, which are done (with "
                         "their evidence) and which step is next."),
         "parameters": {"type": "object", "properties": {}, "required": []}},
        {"name": "strategy_step_done",
         "description": ("Mark ONE step of the active strategy complete. Steps MUST be "
                         "completed in order — marking step N before step N-1 is refused. "
                         "'evidence' is required: the exact tool output that proves the "
                         "step really happened."),
         "parameters": {"type": "object",
                        "properties": {
                            "step_id": {"type": "integer",
                                        "description": "1-based step number"},
                            "evidence": {"type": "string",
                                         "description": "The tool output that proves it"}},
                        "required": ["step_id", "evidence"]}},
        {"name": "strategy_step_fail",
         "description": ("Mark a step as FAILED inside the active strategy. Use it when "
                         "the step cannot be done — the run can then never be reported "
                         "as complete."),
         "parameters": {"type": "object",
                        "properties": {
                            "step_id": {"type": "integer"},
                            "reason": {"type": "string",
                                       "description": "What blocked the step"}},
                        "required": ["step_id", "reason"]}},
    ]


def base_tool_schemas() -> list:
    """The journal tools — always available (they are not strategy-specific)."""
    return [
        {"name": "journal_note",
         "description": ("Write a note into ARIA's journal. The user reads the journal "
                         "in the 📓 Journal panel."),
         "parameters": {"type": "object",
                        "properties": {"text": {"type": "string", "description": "The note"}},
                        "required": ["text"]}},
        {"name": "journal_read",
         "description": "Read the most recent journal entries.",
         "parameters": {"type": "object",
                        "properties": {"limit": {"type": "integer",
                                                 "description": "How many entries (default 20)"}},
                        "required": []}},
    ]


def status_text(run=None) -> str:
    """Rendered status for the strategy_status tool."""
    if run is None:
        run = current_run() or _LAST.get("obj")
    if run is None:
        act = get_active()
        if act:
            return ("A strategy is active (“%s”) but no run has started yet — the run "
                    "begins with the next task." % act.get("name", ""))
        return ("Strategy Mode is OFF — no strategy is active. The user can create and "
                "activate one in the 🎯 Strategy panel.")
    return run.render()


def handle_tool(name: str, args: dict, ctx: dict = None, agent=None):
    """Dispatch the strategy/journal tools.  Returns ``(ok, text)``."""
    args = dict(args or {})
    run = None
    if isinstance(ctx, dict):
        run = ctx.get("strategy_run")
    if run is None:
        run = current_run()

    if name == "strategy_status":
        return True, status_text(run)

    if name == "strategy_step_done":
        if run is None:
            return False, NO_RUN
        ok, msg = run.mark_done(args.get("step_id"), args.get("evidence", ""))
        return ok, (msg + "\n\n" + run.render()) if ok else msg

    if name == "strategy_step_fail":
        if run is None:
            return False, NO_RUN
        ok, msg = run.mark_fail(args.get("step_id"), args.get("reason", ""))
        return ok, (msg + "\n\n" + run.render()) if ok else msg

    if name == "journal_note":
        text = _one_line(args.get("text"), 600)
        if not text:
            return False, "text is required"
        journal("note", text=text, source="agent")
        return True, f"Journal note saved: {text[:200]}"

    if name == "journal_read":
        try:
            lim = max(1, min(200, int(args.get("limit") or 20)))
        except Exception:
            lim = 20
        entries = read_journal(lim)
        if not entries:
            return True, "The journal is empty."
        return True, "\n".join(f"{e.get('time', '')} · {e.get('event', '')} · {e.get('line', '')}"
                               for e in entries)

    return False, f"unknown strategy/journal tool '{name}'"


# ---------------------------------------------------------------------------
# UI snapshot
# ---------------------------------------------------------------------------
def status_dict() -> dict:
    """Everything the Strategy panel needs in one call."""
    store = _load_store()
    return {"strategies": store["items"], "active": store.get("active") or "",
            "run": last_run_dict(),
            "journal": read_journal(14, "strategy")}
