"""
mt5auto.py — make the MetaTrader 5 MCP server "just work" on a fresh machine.
===========================================================================

The MT5 tools the trading side of ARIA calls (mcp_get_account_info,
mcp_place_market_order, ...) come from one external MCP server:

    metatrader-mcp-server  (PyPI, MIT — module: metatrader_mcp.cli)

Out of the box it needs three things that are easy to get wrong:

  1. it has to be INSTALLED         → pip install metatrader-mcp-server
  2. it has to be REGISTERED        → ~/.aria/mcp_servers.json entry
  3. it has to reach the terminal   → MetaTrader 5 must be found, launched if
                                      needed, and logged in

Step 3 is where "MetaTrader 5 not found" came from: the upstream client only
probes three hard-coded paths (see mt5locate.py).  We pass our own detected
``--path`` instead.

This module does all three automatically on start-up (and on demand from the
Strategy → 🔌 MT5 panel):

    auto_setup(mcp)  →  detect terminal → install if missing → register/refresh
                        the "metatrader" server entry → connect → report

Every step is best-effort and never raises: a machine with no MetaTrader 5
simply reports ``state: "no_terminal"`` and the rest of ARIA is unaffected.

Storage (under ~/.aria, ARIA_HOME overrides — tests sandbox it):
    mt5.json   {"login": "...", "password": "...", "server": "...",
                "terminal_path": "..."}   (chmod 600)
"""
from __future__ import annotations

import glob
import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import time

# The server name in ~/.aria/mcp_servers.json — the one the desk panel manages.
SERVER_NAME = "metatrader"
PACKAGE = "metatrader-mcp-server"          # pip name
MODULE = "metatrader_mcp.cli"              # python -m metatrader_mcp.cli
INSTALL_TIMEOUT = 900                      # seconds — first install pulls pandas/numpy

_LOCK = threading.RLock()
_STATUS = {"at": 0.0, "state": "unknown", "detail": ""}
_INSTALL_TRIED = {"done": False, "ok": False, "log": ""}


# ---------------------------------------------------------------------------
# paths
# ---------------------------------------------------------------------------
def home() -> str:
    return os.environ.get("ARIA_HOME") or os.path.expanduser("~/.aria")


def config_path() -> str:
    return os.path.join(home(), "mt5.json")


# ---------------------------------------------------------------------------
# credentials / settings (mt5.json)
# ---------------------------------------------------------------------------
_DEFAULTS = {"login": "", "password": "", "server": "", "terminal_path": "",
             "auto": True}


def load_config() -> dict:
    cfg = dict(_DEFAULTS)
    try:
        with open(config_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            for k in _DEFAULTS:
                if k in data:
                    cfg[k] = data[k]
    except Exception:
        pass
    for k in ("login", "password", "server", "terminal_path"):
        cfg[k] = str(cfg.get(k) or "")
    cfg["auto"] = bool(cfg.get("auto", True))
    return cfg


def save_config(patch: dict) -> dict:
    """Merge ``patch`` into mt5.json (0600).  Returns the merged config."""
    patch = patch or {}
    with _LOCK:
        cfg = load_config()
        for k in _DEFAULTS:
            if k in patch:
                cfg[k] = patch[k]
        for k in ("login", "password", "server", "terminal_path"):
            cfg[k] = str(cfg.get(k) or "").strip()
        cfg["auto"] = bool(cfg.get("auto", True))
        try:
            os.makedirs(home(), exist_ok=True)
            tmp = config_path() + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(cfg, fh, indent=2)
            try:
                os.chmod(tmp, 0o600)
            except Exception:
                pass
            os.replace(tmp, config_path())
        except Exception:
            pass
    return cfg


def has_credentials(cfg: dict | None = None) -> bool:
    cfg = cfg if cfg is not None else load_config()
    return bool(cfg.get("login") and cfg.get("password") and cfg.get("server"))


# ---------------------------------------------------------------------------
# is the package installed?
# ---------------------------------------------------------------------------
def module_available() -> bool:
    """True when ``import metatrader_mcp`` would work in this interpreter."""
    try:
        return importlib.util.find_spec("metatrader_mcp") is not None
    except Exception:
        return False


def console_script() -> str:
    """Path of the ``metatrader-mcp-server`` console script, if one exists."""
    for name in ("metatrader-mcp-server.exe", "metatrader-mcp-server"):
        d = os.path.dirname(sys.executable)
        for cand in (os.path.join(d, name),
                     os.path.join(d, "Scripts", name),
                     os.path.join(os.path.dirname(d), "Scripts", name)):
            try:
                if os.path.isfile(cand):
                    return cand
            except OSError:
                continue
    # PATH lookup without shutil.which (keeps this importable in tests)
    for folder in (os.environ.get("PATH") or "").split(os.pathsep):
        for name in ("metatrader-mcp-server.exe", "metatrader-mcp-server"):
            cand = os.path.join(folder, name)
            try:
                if os.path.isfile(cand):
                    return cand
            except OSError:
                continue
    return ""


def is_installed() -> bool:
    if _is_mac():
        # macOS: what matters is the Windows python INSIDE the bottle
        tc = mac_toolchain()
        return bool(tc.get("module"))
    return module_available() or bool(console_script())


def install(timeout: int = INSTALL_TIMEOUT) -> tuple[bool, str]:
    """``pip install metatrader-mcp-server`` into THIS interpreter.

    Only runs once per process (a failed pip is not retried in a loop).
    Returns ``(ok, log_tail)``.
    """
    with _LOCK:
        if module_available():
            return True, "already installed"
        if _INSTALL_TRIED["done"]:
            return _INSTALL_TRIED["ok"], _INSTALL_TRIED["log"]
        if _is_mac():
            ok, log = mac_install(timeout=timeout)
            _INSTALL_TRIED.update({"done": True, "ok": ok, "log": (log or "")[-800:]})
            return ok, _INSTALL_TRIED["log"]
        cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
               "--no-input", PACKAGE]
        log = ""
        ok = False
        try:
            p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, timeout=timeout)
            log = (p.stdout or "")[-2000:]
            ok = p.returncode == 0 and module_available()
        except Exception as e:                      # timeout, no pip, no network …
            log = f"{type(e).__name__}: {e}"
            ok = False
        finally:
            # importlib caches the failed find_spec — drop it so the next
            # check sees a fresh install
            try:
                import importlib
                importlib.invalidate_caches()
            except Exception:
                pass
        _INSTALL_TRIED.update({"done": True, "ok": ok, "log": log[-800:]})
        return ok, _INSTALL_TRIED["log"]


# ---------------------------------------------------------------------------
# the argv the MCP server is launched with
# ---------------------------------------------------------------------------
def server_argv(cfg: dict | None = None) -> list[str]:
    """argv for the stdio server, with the detected terminal path filled in.

    ``--login/--password/--server`` are *required* by the upstream CLI, so they
    are only passed when we actually have them (the desktop app may run with a
    terminal that is already logged in and no saved credentials yet).
    """
    cfg = cfg if cfg is not None else load_config()
    import mt5locate
    if _is_mac():
        # macOS: the launcher script (wine + Windows python inside the bottle)
        wpath = write_wrapper(cfg)
        if wpath:
            return [wpath]
        return [sys.executable, "-m", MODULE]      # not usable, but honest
    script = console_script()
    argv = [script] if script else [sys.executable, "-m", MODULE]
    if has_credentials(cfg):
        argv += ["--login", str(cfg["login"]), "--password", str(cfg["password"]),
                 "--server", str(cfg["server"])]
    argv += ["--transport", "stdio"]
    terminal = mt5locate.resolve_terminal(cfg)
    if terminal:
        argv += ["--path", terminal]
    return argv


def server_env(cfg: dict | None = None) -> dict:
    cfg = cfg if cfg is not None else load_config()
    import mt5locate
    terminal = mt5locate.mcp_terminal(cfg)
    return {"MT5_PATH": terminal} if terminal else {}


# ---------------------------------------------------------------------------
# macOS: MetaTrader 5 only exists inside a Wine bottle — so the MCP server
# runs there too
# ---------------------------------------------------------------------------
# On macOS the PyPI "MetaTrader5" package is unusable: it ships win_amd64
# wheels only, so macOS python cannot import it and the upstream MCP server
# cannot connect to the terminal at all.  MetaTrader 5 for macOS *is* a Wine
# bottle (/Applications/MetaTrader 5.app → ~/Library/Application Support/
# net.metaquotes.wine.metatrader5).  The fix is to run the MCP server with the
# Windows CPython that lives inside that same bottle — it shares the bottle's
# IPC namespace, so MetaTrader5's initialize() attaches to terminal64.exe.
#
# This block:
#   * finds the bundle, the bottle and the Windows python inside it
#   * checks/installs  metatrader-mcp-server  with that Windows python
#   * writes a launcher  <ARIA_HOME>/mcp/metatrader-mcp/run-metatrader-mcp.sh
#     (wine loader + --path C:\...\terminal64.exe) and registers THAT as the
#     MCP server — exactly the shape that is known to work on this platform.

MAC_WRAPPER_NAME = "run-metatrader-mcp.sh"
MAC_CRED_NAME = "credentials.env"
_MAC_TOOLCHAIN_CACHE: dict = {}


def _is_mac() -> bool:
    return sys.platform == "darwin"


def mac_bundle() -> str:
    """The MetaTrader 5 .app bundle ('' when not installed)."""
    try:
        import mt5locate
        rec = mt5locate.best_record()
        if rec and rec.get("bundle"):
            return rec["bundle"]
        rows = mt5locate.mac_app_bundles()
        return rows[0] if rows else ""
    except Exception:
        return ""


def mac_prefix() -> str:
    """The Wine bottle that holds the terminal ('' when none)."""
    try:
        import mt5locate
        rec = mt5locate.best_record()
        if rec and rec.get("bottle"):
            return rec["bottle"]
        rows = mt5locate.mac_bottles()
        return rows[0] if rows else ""
    except Exception:
        return ""


def mac_wine_loader(bundle: str = "") -> str:
    """The wine binary shipped inside MetaTrader 5.app."""
    for b in (bundle, mac_bundle(), "/Applications/MetaTrader 5.app"):
        if not b:
            continue
        for rel in (os.path.join("Contents", "SharedSupport", "wine", "bin", "wine"),
                    os.path.join("Contents", "SharedSupport", "wine", "bin", "wine64")):
            cand = os.path.join(b, rel)
            if os.path.isfile(cand):
                return cand
    return ""


def mac_wine_env(bundle: str = "") -> dict:
    """Environment for anything that must run inside the bottle."""
    b = bundle or mac_bundle()
    env: dict = {}
    loader = mac_wine_loader(b)
    if loader:
        env["WINELOADER"] = loader
        env["WINEDLLPATH"] = os.path.normpath(
            os.path.join(os.path.dirname(loader), "..", "lib", "wine"))
    prefix = mac_prefix()
    if prefix:
        env["WINEPREFIX"] = prefix
    env["WINEDEBUG"] = "-all"
    return env


def mac_win_python(prefix: str = "") -> str:
    """Host path of the Windows CPython inside the bottle ('' when missing)."""
    prefix = prefix or mac_prefix()
    if not prefix:
        return ""
    drive_c = os.path.join(prefix, "drive_c")
    cands = [os.path.join(drive_c, "aria-mcp", "Python311", "python.exe"),
             os.path.join(drive_c, "aria-mcp", "Python312", "python.exe"),
             os.path.join(drive_c, "Python311", "python.exe"),
             os.path.join(drive_c, "Python312", "python.exe"),
             os.path.join(drive_c, "Python310", "python.exe")]
    for c in cands:
        if os.path.isfile(c):
            return c
    # last resort: any python.exe under aria-mcp / Python3xx (bounded)
    for pat in ("aria-mcp/Python3*/python.exe", "Python3*/python.exe",
                "Program Files/Python3*/python.exe"):
        for hit in sorted(glob.glob(os.path.join(drive_c, pat))):
            if os.path.isfile(hit):
                return hit
    return ""


def mac_module_in_bottle(prefix: str = "") -> bool:
    """Is ``metatrader_mcp`` installed for the Windows python inside the bottle?"""
    prefix = prefix or mac_prefix()
    if not prefix:
        return False
    drive_c = os.path.join(prefix, "drive_c")
    try:
        for pat in ("aria-mcp/Python3*/Lib/site-packages/metatrader_mcp",
                    "Python3*/Lib/site-packages/metatrader_mcp",
                    "Program Files/Python3*/Lib/site-packages/metatrader_mcp"):
            if glob.glob(os.path.join(drive_c, pat)):
                return True
    except Exception:
        pass
    return False


def mac_toolchain(force: bool = False) -> dict:
    """Everything the macOS connection needs, in one dict (never raises)."""
    global _MAC_TOOLCHAIN_CACHE
    if _MAC_TOOLCHAIN_CACHE and not force:
        return dict(_MAC_TOOLCHAIN_CACHE)
    bundle = mac_bundle()
    prefix = mac_prefix()
    tc = {
        "bundle": bundle, "bundle_ok": bool(bundle) and os.path.isdir(bundle),
        "prefix": prefix, "prefix_ok": bool(prefix) and os.path.isdir(prefix),
        "wine": mac_wine_loader(bundle),
        "win_python": mac_win_python(prefix),
        "module": mac_module_in_bottle(prefix),
        "ready": False,
    }
    tc["ready"] = bool(tc["wine"] and tc["win_python"] and tc["module"])
    _MAC_TOOLCHAIN_CACHE = dict(tc)
    return tc


def wrapper_dir() -> str:
    return os.path.join(home(), "mcp", "metatrader-mcp")


def wrapper_path() -> str:
    return os.path.join(wrapper_dir(), MAC_WRAPPER_NAME)


_MAC_WRAPPER = """#!/bin/bash
# ---------------------------------------------------------------------------
# AYTRADES - ARIA · MetaTrader 5 MCP launcher (macOS + Wine)
# generated automatically by mt5auto.py — do not edit by hand
# ---------------------------------------------------------------------------
# The PyPI package "MetaTrader5" only ships win_amd64 wheels, so the MCP
# server runs with the Windows CPython inside the MetaTrader 5 wine bottle
# and talks to the terminal in the same bottle.
# STDOUT IS THE MCP TRANSPORT: nothing may be printed here except the server.
# ---------------------------------------------------------------------------
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

CRED_FILE="${MT5_CRED_FILE:-$HERE/%(cred_name)s}"
if [ -f "$CRED_FILE" ]; then
  # shellcheck disable=SC1090
  . "$CRED_FILE"
fi

export WINEPREFIX="${MT5_WINEPREFIX:-%(prefix)s}"
export WINEDEBUG="-all"
export WINELOADER="%(wine)s"
export WINEDLLPATH="%(dllpath)s"

MT5_PYWIN="%(winpython)s"
MT5_TERMINAL="${MT5_TERMINAL:-%(terminal)s}"

if [ ! -x "$WINELOADER" ]; then
  echo "[metatrader-mcp] wine loader not found: $WINELOADER" >&2
  exit 127
fi
if [ ! -f "$WINEPREFIX/drive_c/%(pyrel)s" ]; then
  echo "[metatrader-mcp] windows python missing inside the bottle: $MT5_PYWIN" >&2
  exit 127
fi

cli=( --transport stdio --path "$MT5_TERMINAL" )
if [ -n "${MT5_LOGIN:-}" ]; then
  cli=( --login "$MT5_LOGIN" --password "${MT5_PASSWORD:-}" --server "${MT5_SERVER:-}" "${cli[@]}" )
fi

exec "$WINELOADER" "$MT5_PYWIN" -u -m metatrader_mcp.cli "${cli[@]}"
"""


def _sh_quote(v: str) -> str:
    """Single-quote a value for /bin/sh."""
    return "'" + str(v).replace("'", "'\"'\"'") + "'"


def write_wrapper(cfg: dict | None = None) -> str:
    """(Re)write the macOS launcher + credentials file.  Returns the path ('' on failure)."""
    cfg = cfg if cfg is not None else load_config()
    if not _is_mac():
        return ""
    tc = mac_toolchain(force=True)
    if not (tc["wine"] and tc["win_python"] and tc["prefix"]):
        return ""
    import mt5locate
    terminal = mt5locate.mcp_terminal(cfg) or ""
    if not terminal:
        return ""
    d = wrapper_dir()
    try:
        os.makedirs(d, exist_ok=True)
        try:
            os.chmod(d, 0o700)
        except Exception:
            pass
        path = wrapper_path()
        pyrel = os.path.relpath(tc["win_python"], os.path.join(tc["prefix"], "drive_c"))
        body = _MAC_WRAPPER % {
            "cred_name": MAC_CRED_NAME,
            "prefix": tc["prefix"],
            "wine": tc["wine"],
            "dllpath": os.path.normpath(os.path.join(os.path.dirname(tc["wine"]), "..", "lib", "wine")),
            "winpython": "C:\\" + pyrel.replace(os.sep, "\\"),
            "pyrel": pyrel,
            "terminal": terminal,
        }
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(body)
        os.chmod(tmp, 0o755)
        os.replace(tmp, path)
        # credentials live in their own 0600 file so the script stays readable
        cred = os.path.join(d, MAC_CRED_NAME)
        lines = ["MT5_LOGIN=" + _sh_quote(cfg.get("login", "")),
                 "MT5_PASSWORD=" + _sh_quote(cfg.get("password", "")),
                 "MT5_SERVER=" + _sh_quote(cfg.get("server", "")),
                 "MT5_TERMINAL=" + _sh_quote(terminal)]
        tmpc = cred + ".tmp"
        with open(tmpc, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        try:
            os.chmod(tmpc, 0o600)
        except Exception:
            pass
        os.replace(tmpc, cred)
        return path
    except Exception:
        return ""


def mac_install(timeout: int = INSTALL_TIMEOUT) -> tuple[bool, str]:
    """pip install metatrader-mcp-server with the Windows python in the bottle."""
    tc = mac_toolchain(force=True)
    if not (tc["wine"] and tc["win_python"]):
        return False, "no Windows python inside the MetaTrader 5 bottle yet"
    if tc["module"]:
        return True, "already installed"
    env = dict(os.environ)
    env.update(mac_wine_env())
    cmd = [tc["wine"], "C:\\" + os.path.relpath(tc["win_python"],
             os.path.join(tc["prefix"], "drive_c")).replace(os.sep, "\\"),
           "-m", "pip", "install", "--disable-pip-version-check", "--no-input", PACKAGE]
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           text=True, timeout=timeout, env=env)
        log = (p.stdout or "")[-2000:]
        ok = p.returncode == 0 and mac_module_in_bottle()
    except Exception as e:
        log, ok = f"{type(e).__name__}: {e}", False
    _MAC_TOOLCHAIN_CACHE = {}
    return ok, log[-800:]


# ---------------------------------------------------------------------------
# registration in ~/.aria/mcp_servers.json
# ---------------------------------------------------------------------------
def find_entry(mcp) -> dict | None:
    try:
        for s in (mcp.list() if mcp is not None else []):
            if isinstance(s, dict) and str(s.get("name", "")) == SERVER_NAME:
                return s
    except Exception:
        return None
    return None


def _drop_procs(mcp) -> None:
    """Forget (and terminate) any cached stdio process for the metatrader server."""
    try:
        procs = mcp._procs() if hasattr(mcp, "_procs") else None
        ent = (procs or {}).get(SERVER_NAME)
        if ent and ent.get("proc") is not None:
            try:
                ent["proc"].terminate()
            except Exception:
                pass
        if procs and SERVER_NAME in procs:
            procs.pop(SERVER_NAME, None)
    except Exception:
        pass
    for attr in ("_procs_cache", "procs"):
        try:
            if hasattr(mcp, attr) and isinstance(getattr(mcp, attr), dict):
                getattr(mcp, attr).pop(SERVER_NAME, None)
        except Exception:
            pass
    try:
        mcp._procs_cache = {}
    except Exception:
        pass


def _is_our_entry(entry: dict, cfg: dict) -> bool:
    """True when this entry is the plain `python -m metatrader_mcp.cli` one we own.

    A hand-written wrapper (a .sh/.cmd/.bat launcher, or any foreign command) is
    NOT ours — it is kept: it already knows how to reach this machine's terminal.
    """
    args = [str(a) for a in (entry.get("args") or [])]
    cmd = str(entry.get("command", ""))
    if MODULE in args:
        return True
    if _is_mac() and cmd and os.path.basename(cmd) == MAC_WRAPPER_NAME:
        return True                                    # the launcher we generate
    try:
        if cmd and os.path.basename(cmd).lower().startswith(("metatrader-mcp-server", "metatrader_mcp")):
            return True
    except Exception:
        pass
    return False


def ensure_registered(mcp, cfg: dict | None = None, force: bool = False) -> tuple[bool, str]:
    """Create/refresh the ``metatrader`` entry so it points at a REAL terminal.

    - no entry            → add one
    - our own entry       → refresh it whenever its args are out of date
      (e.g. the terminal moved → a fresh --path), or when ``force``
    - a foreign wrapper   → kept as-is unless ``force`` (it is a working custom
      launcher such as the Wine wrapper on macOS)
    Returns ``(changed, detail)``.
    """
    cfg = cfg if cfg is not None else load_config()
    argv = server_argv(cfg)
    command, args = argv[0], argv[1:]
    entry = find_entry(mcp)
    if _is_mac():
        # the wrapper embeds credentials + the C:\\ terminal path, which can
        # change at any time — so it is rewritten on every ensure_registered()
        # and the entry is refreshed when the command/args moved.
        write_wrapper(cfg)
    if entry is not None and entry.get("enabled", True) and not force:
        cur_args = [str(a) for a in (entry.get("args") or [])]
        if _is_our_entry(entry, cfg):
            if cur_args == args and str(entry.get("command", "")) == command:
                return False, "already registered and up to date"
        else:
            return False, f"existing wrapper kept ({os.path.basename(str(entry.get('command', '')))})"
    if entry is not None:
        mcp.update(SERVER_NAME, command=command, args=args,
                   env=server_env(cfg), enabled=True)
    else:
        mcp.add(SERVER_NAME, command, args, server_env(cfg))
    _drop_procs(mcp)
    return True, "registered " + " ".join([os.path.basename(command)] + args[:2])


# ---------------------------------------------------------------------------
# probing the live connection
# ---------------------------------------------------------------------------
def _json_from_text(txt: str):
    """MCP tools answer with text; grab the JSON out of it when there is one."""
    if isinstance(txt, (dict, list)):
        return txt
    s = str(txt or "").strip()
    if not s:
        return None
    try:
        return json.loads(s)
    except Exception:
        pass
    # "### Result\n{...}" style wrappers
    i = s.find("{")
    j = s.rfind("}")
    if 0 <= i < j:
        try:
            return json.loads(s[i:j + 1])
        except Exception:
            return None
    return None


def probe(mcp, timeout: float = 90.0) -> tuple[bool, dict, str]:
    """Call get_account_info through the MCP manager.

    Talks to the ``metatrader`` entry directly (not through the generic
    call_tool fan-out) so it can use a longer timeout — the first launch of the
    server has to start the terminal, which is slow.

    Returns ``(ok, account_dict, message)``.
    """
    if mcp is None:
        return False, {}, "no MCP manager"
    entry = find_entry(mcp)
    if entry is None:
        return False, {}, "mcp server 'metatrader' is not registered"
    if not entry.get("enabled", True):
        return False, {}, "mcp server 'metatrader' is disabled"
    try:
        if hasattr(mcp, "_rpc"):
            r = mcp._rpc(entry, "tools/call",
                         {"name": "get_account_info", "arguments": {}},
                         timeout=timeout)
            content = r.get("content") or []
            txt = "\n".join(str(c.get("text", "")) for c in content
                             if isinstance(c, dict) and c.get("type") == "text")
            if r.get("isError"):
                return False, {}, txt[:300] or "tool error"
        else:                                     # simple test double
            ok, txt = mcp.call_tool("mcp_get_account_info", {})
            if not ok:
                return False, {}, str(txt)[:300]
    except Exception as e:
        return False, {}, f"{type(e).__name__}: {e}"
    data = _json_from_text(txt)
    if isinstance(data, dict) and ("equity" in data or "balance" in data):
        return True, data, "connected"
    return False, {}, str(txt)[:300] or "no answer"


# ---------------------------------------------------------------------------
# terminal process helpers
# ---------------------------------------------------------------------------
def terminal_running(terminal_path: str = "") -> bool:
    """Best-effort: is a MetaTrader 5 terminal process alive?

    Uses the name (terminal64.exe / terminal.exe) rather than the full path so
    it works no matter which folder the terminal was installed in.
    """
    try:
        if sys.platform.startswith("win"):
            out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"],
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 text=True, timeout=15).stdout or ""
            return "terminal64.exe" in out.lower() or "terminal.exe" in out.lower()
        out = subprocess.run(["ps", "-ax", "-o", "command"],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             text=True, timeout=15).stdout or ""
        return "terminal64.exe" in out or "/terminal.exe" in out
    except Exception:
        return False


def launch_terminal(terminal_path: str) -> tuple[bool, str]:
    """Start the terminal so the MT5 API has something to attach to."""
    if not terminal_path or not os.path.isfile(terminal_path):
        return False, "no terminal executable"
    try:
        if _is_mac():
            bundle = mac_bundle()
            if bundle and os.path.isdir(bundle):
                r = subprocess.run(["open", "-a", bundle], stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True, timeout=60)
                if r.returncode == 0:
                    return True, f"terminal launched ({os.path.basename(bundle)})"
                return False, (r.stderr or "").strip() or "open -a failed"
            # no bundle: start the exe with the wine loader inside the bottle
            tc = mac_toolchain(force=True)
            if tc["wine"]:
                env = dict(os.environ); env.update(mac_wine_env())
                subprocess.Popen([tc["wine"], terminal_path], env=env,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return True, "terminal launched (wine)"
            return False, "no MetaTrader 5.app bundle or wine loader found"
        kw = {}
        if sys.platform.startswith("win"):
            kw["creationflags"] = 0x00000008  # DETACHED_PROCESS
        subprocess.Popen([terminal_path], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, **kw)
        return True, "terminal launched"
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


# ---------------------------------------------------------------------------
# the one call the app makes
# ---------------------------------------------------------------------------
def auto_setup(mcp=None, force: bool = False, allow_install: bool = True) -> dict:
    """Detect → install → register → connect.  Never raises.

    Returns a report the UI renders (also cached in ``last_status()``).
    """
    import mt5locate
    cfg = load_config()
    rep = {"at": time.time(), "state": "unknown", "detail": "", "platform": sys.platform,
           "terminal": "", "terminals": 0, "installed": False, "registered": False,
           "connected": False, "account": {}, "credentials": has_credentials(cfg),
           "changed": False, "hint": ""}

    # 1 — is MetaTrader 5 on this machine at all?
    try:
        rows = mt5locate.find_terminals(force=force)
    except Exception as e:
        rows = []
        rep["detail"] = f"detection failed: {e}"
    rep["terminals"] = len(rows)
    terminal = mt5locate.resolve_terminal(cfg)
    rep["terminal"] = terminal
    if not terminal:
        rep["state"] = "no_terminal"
        rep["hint"] = (("MetaTrader 5 was not found on this Mac. Install MetaTrader 5 for "
                        "macOS (the .app goes into /Applications) — ARIA finds the terminal "
                        "inside its Wine bottle automatically.")
                       if _is_mac() else
                       ("MetaTrader 5 was not found on this PC. Install it from "
                        "metatrader5.com, or set the terminal path by hand below."))
        return _remember(rep)

    # 2 — is the MCP server package present?
    rep["installed"] = is_installed()
    _can_setup = sys.platform.startswith("win") or _is_mac()
    if not rep["installed"] and allow_install and _can_setup:
        ok, log = install()
        rep["installed"] = ok
        rep["install_log"] = log[-400:]
        if not ok:
            rep["state"] = "install_failed"
            rep["detail"] = "pip install metatrader-mcp-server failed"
            rep["hint"] = ("Could not install the MT5 MCP server (no internet? no pip?). "
                           "Run:  " + sys.executable + " -m pip install " + PACKAGE)
            return _remember(rep)

    # 3 — registered with a real --path?
    if mcp is None:
        rep["state"] = "no_mcp"
        rep["detail"] = "no MCP manager"
        return _remember(rep)
    try:
        changed, detail = ensure_registered(mcp, cfg, force=force)
        rep["changed"] = bool(changed)
        rep["register_detail"] = detail
        if _is_mac():
            rep["mac"] = mac_toolchain(force=True)
    except Exception as e:
        rep["detail"] = f"register failed: {e}"
    entry = find_entry(mcp)
    rep["registered"] = entry is not None and entry.get("enabled", True)

    # 4 — connect
    ok, account, msg = probe(mcp)
    if not ok and not terminal_running(terminal) and _can_setup:
        # MT5's python API can only attach to a live terminal — start it
        launched, lmsg = launch_terminal(terminal)
        rep["launched"] = launched
        if launched:
            for _ in range(6):
                time.sleep(2)
                ok, account, msg = probe(mcp)
                if ok:
                    break
    rep["connected"] = ok
    rep["account"] = account or {}
    if ok:
        rep["state"] = "connected"
        rep["detail"] = "MetaTrader 5 connected"
    elif not has_credentials(cfg):
        rep["state"] = "needs_login"
        rep["detail"] = msg[:200]
        rep["hint"] = ("MetaTrader 5 found — enter the account login, password and "
                       "server once and ARIA will connect automatically from then on.")
    else:
        rep["state"] = "not_connected"
        rep["detail"] = msg[:200]
        rep["hint"] = ("Terminal found but the connection failed. Check the login / "
                       "password / server and that 'Allow algorithmic trading' is on "
                       "in Tools → Options → Expert Advisors.")
    return _remember(rep)


def _remember(rep: dict) -> dict:
    with _LOCK:
        _STATUS.clear()
        _STATUS.update(rep)
    return rep


def last_status() -> dict:
    with _LOCK:
        return dict(_STATUS)


def status_dict() -> dict:
    """What the UI's 🔌 MT5 panel shows: the cached report + live config."""
    import mt5locate
    cfg = load_config()
    rep = last_status()
    try:
        rows = mt5locate.find_terminals()
    except Exception:
        rows = []
    out = dict(rep)
    out.update({
        "login": cfg.get("login", ""),
        "server": cfg.get("server", ""),
        "has_password": bool(cfg.get("password")),
        "configured_path": cfg.get("terminal_path", ""),
        "auto": cfg.get("auto", True),
        "found": [{"path": r["path"], "sources": r["sources"], "is_64": r["is_64"]} for r in rows],
        "live_terminal_running": terminal_running(),
        "installed": is_installed(),
        "package": PACKAGE,
    })
    if _is_mac():
        tc = mac_toolchain()
        out["mac"] = tc
        out["wrapper"] = wrapper_path() if os.path.isfile(wrapper_path()) else ""
        out["mcp_path"] = mt5locate.mcp_terminal(cfg)
    return out


def reset_install_cache() -> None:
    """Tests only."""
    _INSTALL_TRIED.update({"done": False, "ok": False, "log": ""})
    _STATUS.update({"at": 0.0, "state": "unknown", "detail": ""})
