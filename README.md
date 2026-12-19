# AYTRADES - ARIA for macOS — AI Agent that drives your Mac

A local AI agent that controls your Mac like a human would. It reads the screen,
clicks, types, launches apps, reads files, sends messages, runs shell commands —
and asks for confirmation before doing anything that can't be undone.

**macOS only.** This build runs natively on the Mac — there is no Termux, no
Android, no ADB, no root. Everything is done through macOS's own tools:
`osascript` / System Events, `cliclick`, `screencapture`, `say`, `pbcopy`,
`pmset`, `networksetup` and the Vision / Accessibility frameworks.

It is the macOS counterpart of AYTRADES - ARIA 2.2 (Windows): the agent loop,
prompts, memory, providers, planning, subagents, Strategy Mode, the journal and
the trading desk keep their behaviour — the platform layer was rewritten for
macOS, and **MetaTrader 5 is connected the macOS way** (see
[🔌 MT5 auto-setup](#-mt5-auto-setup) — MT5 lives inside a Wine bottle on a Mac,
so the MCP server runs there too).


## Installation

```bash
cd aytrades-mac-2.3

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Optional but recommended (mouse + keyboard automation)
brew install cliclick

# Optional: Vision OCR + the AXUIElement accessibility tree (read_screen)
pip install pyobjc-framework-Vision pyobjc-framework-ApplicationServices
```

```
app.py        entry point, web UI, HTTP server
brain.py      prompts, memory, providers, agent loop, subagents
tools.py      macOS tool implementations (MacDevice), plugins, MCP, storage
voice.py      speech-to-text, text-to-speech, voice-only summarising
strategy.py   Strategy Mode (step-gated playbooks) + the journal
desk.py       trading desk — signals, risk manager, profit target, RUN/STOP loop
mt5locate.py  finds MetaTrader 5 (macOS: .app bundle + Wine bottle + terminal64.exe)
mt5auto.py    installs / registers / connects the MT5 MCP server (macOS: wine launcher)
tests/        test_strategy.py · test_desk.py · test_mt5locate.py ·
              test_mt5auto.py · test_macos.py
README.md     this file
```

Run it: `python3 app.py` and open <http://127.0.0.1:8791>.
Or double-click `run.command`.

---

## Requirements

- **macOS 12 or newer** (developed and tested on macOS 15.7).
- **Python 3.8+** (developed and tested on Python 3.11).
- **Xcode Command Line Tools** (`osascript`, `screencapture`, `say`, `pmset`,
  `networksetup`, `/bin/zsh` all ship with macOS).
- **`cliclick`** — mouse and keyboard automation (`brew install cliclick`).
  Without it the rest of the app works; `tap` / `swipe` / `scroll` / `type_text`
  say exactly that they need it.
- **pyobjc** (optional) — Vision OCR for `read_screen` and the AXUIElement
  accessibility tree. Without it `ui_dump` reports that pyobjc is missing.
- **MetaTrader 5 for macOS** (optional, for the trading side) — the
  `/Applications/MetaTrader 5.app` bundle.

### Permissions

macOS asks for two permissions the first time they are used — both are one-time
toggles in **System Settings → Privacy & Security**:

| Capability | How it works on macOS | Permission |
| --- | --- | --- |
| Mouse + keyboard | `cliclick` + System Events (`osascript`) | Accessibility |
| Accessibility tree | AXUIElement API (pyobjc) / System Events | Accessibility |
| Screenshots | `screencapture -x` | Screen Recording |
| OCR (`read_screen`) | Vision framework (pyobjc) | — |
| Notifications | `display notification` (osascript) | Notification |
| Speech (`tts_speak`) | `say` | — |
| Volume / Wi-Fi / power | `osascript`, `networksetup`, `pmset`, AppleScript | — |

The web UI shows a badge (`Ready ✓`). Click the device bar to see what is
available on this Mac.

---

## Running

```bash
python3 app.py                        # web UI, opens the browser
python3 app.py --port 8791            # pick a port
python3 app.py --no-browser           # don't open the browser
python3 app.py --headless --input "list the files in ~/Downloads"
python3 app.py --selftest             # offline self-test, no API key needed
```

Flags: `--port`, `--no-browser`, `--no-shortcut`, `--headless --agent <name>
--input "..."`, `--selftest`.

---

## What it can do on macOS

| Area | Tools | macOS implementation |
| --- | --- | --- |
| Shell | `shell` | `/bin/zsh -lc` (your PATH applies) |
| Screen | `screenshot`, `see_screen`, `read_screen`, `screen_size` | `screencapture` + Vision OCR (pyobjc) |
| Screen tree | `ui_dump`, `find_element`, `click_text`, `click_element`, `wait_for_element` | AXUIElement tree of the front-most app (pyobjc) |
| Input | `tap`, `swipe`, `scroll`, `long_press`, `type_text`, `press_key` | `cliclick` + System Events (unicode via clipboard paste, `cmd+c` combos supported) |
| Apps | `launch_app`, `list_apps`, `force_stop`, `install_app`, `uninstall_app`, `clear_app_data` | `open -a`, `/Applications` scan, AppleScript quit + `pkill`, Trash, `~/Library` |
| Files | `list_dir`, `read_file`, `write_file`, `search_files` | Python + glob |
| Comms | `send_sms`, `send_whatsapp`, `send_email`, `call_number`, `share_text` | `sms:` / `https://wa.me/` / `mailto:` / `tel:` deep links, clipboard |
| System | `volume_set`, `brightness_get`, `brightness_set`, `wifi_toggle`, `reboot`, `lock_screen`, `wake_screen` | `osascript`, `networksetup`, `pmset`, `caffeinate`, System Events |
| Clipboard | `clipboard_get`, `clipboard_set` | `pbpaste` / `pbcopy` |
| Notify | `notify`, `toast` | `display notification` (osascript) |
| Speech | `tts_speak` | `say` |
| Info | `device_info`, `battery_status`, `wifi_status` | `sw_vers`, `sysctl`, `pmset -g batt`, `shutil.disk_usage`, `networksetup` |

### Tools that are NOT available on macOS (honest no-ops)

These existed in the Windows/Android builds and have no macOS equivalent;
calling them returns a clear message instead of pretending:

`unlock_screen` (macOS will not let a script type the password at the login
window), `vibrate` (no vibration hardware), and the Android-only ADB/root
endpoints (`/api/pair`, `/api/connect` now return an explanatory error).
`brightness_get` / `brightness_set` need the `brightness` CLI — macOS exposes no
public brightness API, so without it they say so.

---

## Features

- **AI BRAIN IMPROVEMENTS** — learns successful tool sequences and reuses them.
- **File attachments** — attach files; the agent can read or view them.
- **Plugins / MCP** — import, edit, delete plugins; add MCP servers; a README
  icon in the Plugins tab explains how to build plugins.
- **Subagents** — in long-term mode the agent can spawn subagents with their own
  context windows (sequentially or in parallel).
- **Adaptive thinking & effort controls** — auto / low / medium / high.
- **Interactive visualizations & app connectors** — charts, mermaid diagrams,
  inline HTML widgets, built-in mini-apps.
- **Continue button** — resume a run that was cut off.
- **Voice** — speech-to-text (browser Web Speech API), text-to-speech,
  language picker, and voice-only summarising of long replies.
- **Round limits** — normal and long-term max rounds in Settings.
- **🎯 Strategy Mode** — your own ordered playbook the agent must follow step
  by step, with evidence; no step can be skipped (see below).
- **📓 Journal** — every strategy step, run outcome and note, recorded
  automatically and readable in the Journal panel.

---

## 🎯 Strategy Mode + 📓 Journal  *(ported from AYT ATM 2.4)*

The trading app's **Strategy Mode** is a *step-gated playbook*: the desk only
acts when every step of the user's plan is satisfied, in order. That is now
the PC agent's strategy feature.

**A strategy is an ordered list of steps you write.** Each step has

| field | meaning |
| --- | --- |
| **text** | what must be done — e.g. *"Create the folder Reports on the Desktop"* |
| **done when** | optional — the proof that the step is really finished |
| **enabled** | switch a step off without deleting it |

Open **🎯** in the header to build one: **＋ Add step**, edit any step,
**↑ / ↓** to reorder, **✕ delete**, then **💾 Save strategy** and
**▶ Activate this strategy**. One strategy is active at a time.

### While a strategy is ACTIVE — the hard gate

1. The steps are injected into the system prompt as an **ordered plan**, and
   the agent is told it is a hard gate, not a suggestion.
2. The agent is given three extra tools: `strategy_status`,
   `strategy_step_done(step_id, evidence)`, `strategy_step_fail(step_id, reason)`.
3. **Step N cannot be completed before step N-1.** `strategy_step_done(2, …)`
   while step 1 is pending is *refused* — exactly like a skipped step in the
   trading playbook.
4. **Evidence is required — and it must be REAL.** Marking a step done with no
   evidence is refused, and so is evidence that does not quote a *successful*
   tool output from this run (the loop records every `ok=True` tool result;
   errors are never recorded, because quoting a failure proves nothing). So if
   a step cannot be done, the only honest option left to the agent is
   `strategy_step_fail`.
5. **The run cannot finish early.** `task_complete` — and a text-only final
   answer — is rejected with a `STRATEGY GATE` message naming the next step,
   whatever the supervisor switches say.
6. A step that **fails** blocks the strategy: the run ends **INCOMPLETE**
   and says which step failed and why. It can be retried and proved later.
7. Pressing **Continue** resumes the same run where it stopped; a new task
   starts the strategy again from step 1.

With **no strategy active** none of this happens: `begin_run()` returns
`None`, no extra tools, no prompt block, no gate — the agent behaves exactly
as it did before this feature existed.

### 📓 Journal

Every transition is appended to `~/.aria/journal.jsonl` as one JSON object per
line — the same idea as the per-mode journal in the trading app:

```
strategy_saved / strategy_activated / run_started /
step_done / step_failed / run_completed / run_incomplete /
task_completed / task_incomplete / note
```

Open **📓** in the header to read it, filter it (**All · Runs · Steps ·
Notes · Strategy**), add a note, or clear it. The agent can write to it too
(`journal_note` / `journal_read`).

### HTTP API (used by the UI)

| method | path | body | does |
| --- | --- | --- | --- |
| GET | `/api/strategies` | — | strategies, active id, last run, strategy journal |
| POST | `/api/strategies/save` | `{id?, name, description, steps:[{text, done_when, enabled}]}` | create / update |
| POST | `/api/strategies/activate` | `{id}` (`""` = deactivate) | activate / deactivate |
| POST | `/api/strategies/delete` | `{id}` | delete |
| GET | `/api/journal?limit=&kind=` | — | journal entries, newest first |
| POST | `/api/journal/add` | `{text}` | add a note |
| POST | `/api/journal/clear` | — | truncate the journal |

### Tests

```bash
python3 tests/test_strategy.py
```

52 tests — the store, the step gate (a skip is refused, evidence is
required and must quote a real tool output, a failed step blocks completion),
the journal, the brain wiring,
a scripted agentic loop where a model that tries to call `task_complete`
early is pushed back, and the HTTP endpoints. `python app.py --selftest`
also checks the gate (section `[14]`).

---

## 📡 Trading desk — signal terminal · risk manager · profit target  *(2.2.0)*

Inside 🎯 Strategy Mode there are now five tabs: **📋 Steps · 🛡 Risk ·
🎯 Target & Run · 📡 Signal terminal · 🔌 MT5**.

### 📡 Signal terminal

Every trade the agent takes is posted **the moment MetaTrader answers** —
entry, lots, SL, TP, R:R and the ticket number. Refused orders appear in red
with the reason. Signals live in `.aria\signals.jsonl` (append-only) and are
copied into the journal (`signal_posted` / `signal_rejected`).

| what the agent did | what the terminal shows |
| --- | --- |
| `mcp_place_market_order` | `🟢 BUY EURUSD 0.01 lot @1.0682 #880001` |
| `mcp_modify_position` | `🛠 modify #880001 SL 1.06286 TP 1.07888` |
| `mcp_close_position` | `⛔ close #880001` |
| the gate refused it | `🔴 BUY EURUSD 0.01 lot — RISK BLOCK — …` |

### 🛡 Risk manager — enforced, not advice

`desk.check_order()` runs **before** an MT5 order tool can reach the server.
An opening order that breaks a limit is refused and the refusal names the
rule (and, for size, the correct lot). Modifying a stop or closing a position
is **never** blocked — that is how risk is reduced.

| setting | what it enforces |
| --- | --- |
| Entry mode / Entry offset % | `market` at price, or a `limit` about N% away |
| Stop loss % / Take profit % | SL and TP distance from the entry price |
| Risk per trade % | (entry − stop) × lot × contract value ≤ this % of equity; a bigger lot is refused with the right size |
| Min R:R | reward : risk |
| Max open trades | read from the live `get_all_positions` |
| Max trades / day · / hour | counted from the signal ledger |
| Cooldown (min) | after a trade |
| Daily loss stop % · Max drawdown % | from the day's start equity / the equity peak |
| Max lot | hard lot cap |
| Require SL / Require TP | a pending order must carry both |

`mcp_place_market_order()` has no stop-loss argument, so the prompt makes the
model call `mcp_modify_position` immediately after — and that call is what the
signal terminal shows next.

### 🎯 Profit target + RUN NOW / STOP

Set a target (% of equity or a cash amount), an optional trade cap (0 = none)
and an optional loss cap. **▶ RUN NOW** hands the *active strategy* to the
agent, waits for that run to finish, re-reads the account and fires the next
run — trade after trade — until:

* the profit target is reached (`TARGET REACHED +5.02%`),
* the loss cap, daily-loss stop or drawdown stop fires,
* the trade cap is reached, or
* **■ STOP** is pressed (stops the loop *and* cancels the run in flight).

With no cap it keeps going until you stop it. The message sent each round is
`desk.run_message()` — the strategy steps in order, the risk numbers and
"place exactly ONE trade, or none if the steps are not aligned".

### 🔌 MT5 auto-setup — the macOS way

MetaTrader 5 on a Mac is **not** a native program: `/Applications/MetaTrader 5.app`
is a Wine-wrapped bundle, and the PyPI `MetaTrader5` package it needs **ships
win_amd64 wheels only** — macOS Python cannot even import it. So on macOS the
MCP server has to run with the *Windows* CPython that lives inside the same
Wine bottle, and `--path` must be the **`C:\…` path inside that bottle**, not
the host path under `~/Library/Application Support`.

On start-up (background thread) AYTRADES - ARIA:

1. **finds MetaTrader 5** — `/Applications/MetaTrader 5.app` (and
   `~/Applications`, broker-named bundles, Spotlight as a fallback), the Wine
   bottle (`net.metaquotes.wine.metatrader5`,
   `MetaTrader 5/Bottles/metatrader5`, `~/.wine`), and `terminal64.exe` /
   `terminal.exe` inside `drive_c` (any folder name, bounded walk), then derives
   the `C:\…` path (`mt5locate.py` → `mcp_terminal()`);
2. **installs the MCP server** — checks whether `metatrader_mcp` is importable by
   the Windows python in the bottle and runs
   `wine python -m pip install metatrader-mcp-server` there when it is missing;
3. **registers it** in `~/.aria/mcp_servers.json` as `metatrader`, pointing at a
   launcher ARIA writes itself:
   `~/.aria/mcp/metatrader-mcp/run-metatrader-mcp.sh` (0755) — the wine loader
   shipped inside the bundle + the Windows python + `--path C:\…\terminal64.exe`;
   credentials go in `credentials.env` next to it (0600) and are shell-quoted.
   A hand-written wrapper someone else registered is never clobbered;
4. **connects** — calls `get_account_info`; if the terminal is not running it
   launches `MetaTrader 5.app` and retries;
5. **prewarms** — spawning that server costs ~10 s (Wine + Windows Python + the
   terminal login) while every call after that is **8–25 ms**. The prewarm runs
   at start-up (and `RUN NOW` re-warms if the process ever died), so the first
   order of a session never pays the cold start. `tools/list` is cached for 30 s
   and one spawn lock prevents two threads starting two servers.

The 🔌 MT5 panel shows the state (`connected` / `needs_login` / `no_terminal` /
`install_failed`), the equity and the terminal path, and takes the login /
password / server once — saved to `~/.aria/mt5.json` (0600).

Measured on this Mac (macOS 15.7, MetaTrader 5.app, Deriv demo):

| | time |
| --- | --- |
| cold start (wine → `initialize`) | 10.8 s |
| `tools/call get_account_info` after prewarm | 8–25 ms |
| `GET /api/desk` (2 real MT5 calls) after start-up | 28–44 ms |

### HTTP API — desk

| method | path | body | does |
| --- | --- | --- | --- |
| GET | `/api/desk` | — | risk, target, loop state, signals, stats, account |
| POST | `/api/desk/risk` | risk fields | save the risk profile (clamped) |
| POST | `/api/desk/target` | target fields | save the profit target |
| POST | `/api/desk/run` | `{}` | **RUN NOW** — start the loop |
| POST | `/api/desk/stop` | `{}` | **STOP** — stop the loop, cancel the run |
| POST | `/api/desk/signals/clear` | `{}` | clear the terminal |
| GET | `/api/mt5` | — | MT5 auto-setup report |
| POST | `/api/mt5/save` | `{login, password?, server, terminal_path?}` | save the MT5 account |
| POST | `/api/mt5/connect` | `{force?}` | detect + register + connect now |

### Tests

```bash
python3 tests/test_desk.py          # 74 tests
python3 tests/test_mt5locate.py     # 24 tests
python3 tests/test_mt5auto.py       # 43 tests
python3 tests/test_macos.py         # 30 tests — macOS device + Wine MT5 + prewarm
python3 -m unittest discover -s tests   # everything: 223 tests
```

`selftest` section `[15]` covers the desk too. A note on the MCP layer:
`MCPManager.call_tool` now asks the server that **declares** the tool first —
before this, a browser MCP answering "browser already in use" masked every
`mcp_get_account_info` / `mcp_place_market_order` call.

---

## Data

Settings, sessions, learnings, plugins and attachments live in `%USERPROFILE%\.aria\`
(shared with the macOS and Android builds):

```
.aria\settings.json     .aria\sessions.json    .aria\learnings.json
.aria\plugins\          .aria\attachments\     .aria\mcp_servers.json
.aria\shortcuts\aria.cmd
.aria\strategies.json   .aria\journal.jsonl    <- Strategy Mode + journal
.aria\desk.json         .aria\signals.jsonl    <- risk · target · signal terminal
.aria\mt5.json                                  <- MT5 account (0600)
```

---

## Known limits

- **Brightness** — macOS exposes no public brightness API; `brightness_get` /
  `brightness_set` work only when the `brightness` CLI is installed, otherwise
  they return an honest "not scriptable" message.
- **`wifi_toggle`** uses `networksetup -setairportpower en0` (Wi-Fi device `en0`).
- **`unlock_screen`** cannot be scripted on macOS (the login window needs the
  password typed by a person).
- **`cliclick` is needed for input automation** — without it `tap` / `swipe` /
  `scroll` / `type_text` report that clearly (`brew install cliclick`).
- **`read_screen` OCR** needs pyobjc (Vision). Without it `ui_dump` still
  returns the accessibility text when pyobjc's AXUIElement is available.
- **Not everything is scriptable** — some apps (games, custom-drawn UIs) expose
  no accessibility tree; the agent reports what failed rather than guessing.
- **MetaTrader 5 on macOS** needs the MetaTrader 5.app (Wine) bundle, and the
  very first connect after a fresh install spends ~10 s inside Wine; that is
  paid at start-up, not on an order.

## Licence

MIT
