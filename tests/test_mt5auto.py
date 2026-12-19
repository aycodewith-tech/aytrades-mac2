"""
tests/test_mt5auto.py — the MetaTrader 5 MCP server installs + connects itself.

Covers
  * mt5.json credentials store (0600, merge, defaults)
  * the server argv: always --transport stdio, --path from the detected
    terminal, credentials only when we have them
  * registration in mcp_servers.json: add when missing, refresh our own entry
    when the terminal moved, NEVER clobber a foreign wrapper script
  * probe(): reads the account JSON, reports failures cleanly
  * auto_setup(): no_terminal / connected / needs_login / install_failed
  * is_installed()/install() bookkeeping

Run:  python3 tests/test_mt5auto.py
"""
import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

_SANDBOX = tempfile.mkdtemp(prefix="aria_mt5auto_test_")
os.environ["HOME"] = _SANDBOX
os.environ["USERPROFILE"] = _SANDBOX
os.environ.pop("ARIA_HOME", None)

import mt5auto                      # noqa: E402
import mt5locate                    # noqa: E402

ACCOUNT = {"balance": 5211.11, "equity": 5211.11, "profit": 0.0,
           "currency": "USD", "leverage": 1000, "account_type": "real"}


class _FakeMCP:
    """The bit of tools.MCPManager that mt5auto touches."""
    def __init__(self):
        self.servers = []
        self.rpc_calls = []
        self.answer = ACCOUNT
        self.raise_on_rpc = None

    def list(self):
        return list(self.servers)

    def add(self, name, command, args=None, env=None):
        e = {"name": name, "command": command, "args": args or [],
             "env": env or {}, "enabled": True}
        self.servers.append(e)
        return e

    def update(self, name, **kw):
        for s in self.servers:
            if s["name"] == name:
                s.update(kw)
                return True
        return False

    def _rpc(self, srv, method, params=None, timeout=25):
        self.rpc_calls.append((srv.get("name"), method, params))
        if self.raise_on_rpc:
            raise self.raise_on_rpc
        return {"content": [{"type": "text", "text": json.dumps(self.answer)}]}


def _wipe():
    shutil.rmtree(mt5auto.home(), ignore_errors=True)


class _Base(unittest.TestCase):
    """These cases describe the DESKTOP code path shared by Windows/Linux.

    The macOS build adds a Wine-specific branch (``_is_mac()``) that only makes
    sense on a real Mac with MetaTrader 5.app installed — it has its own suite
    (tests/test_macos.py).  Here the platform predicate is pinned off so the
    generic behaviour is what gets tested, whatever machine runs the suite.
    """

    def setUp(self):
        _wipe()
        mt5auto.reset_install_cache()
        mt5locate._CACHE.update({"ts": 0.0, "data": None})
        self._mac_auto = mt5auto._is_mac
        self._mac_locate = mt5locate._is_mac
        mt5auto._is_mac = lambda: False
        mt5locate._is_mac = lambda: False

    def tearDown(self):
        mt5auto._is_mac = self._mac_auto
        mt5locate._is_mac = self._mac_locate
        _wipe()


# ---------------------------------------------------------------------------
# 1. config store
# ---------------------------------------------------------------------------
class ConfigTest(_Base):
    def test_defaults_are_empty_and_auto_on(self):
        cfg = mt5auto.load_config()
        self.assertEqual(cfg["login"], "")
        self.assertEqual(cfg["password"], "")
        self.assertEqual(cfg["server"], "")
        self.assertTrue(cfg["auto"])

    def test_save_then_load_roundtrip(self):
        mt5auto.save_config({"login": "5856944", "password": "pw", "server": "Deriv-Demo"})
        cfg = mt5auto.load_config()
        self.assertEqual(cfg["login"], "5856944")
        self.assertEqual(cfg["password"], "pw")
        self.assertEqual(cfg["server"], "Deriv-Demo")
        self.assertTrue(mt5auto.has_credentials())

    def test_file_is_0600(self):
        mt5auto.save_config({"login": "1", "password": "p", "server": "s"})
        mode = stat.S_IMODE(os.stat(mt5auto.config_path()).st_mode)
        self.assertEqual(mode, 0o600)

    def test_partial_save_keeps_other_fields(self):
        mt5auto.save_config({"login": "1", "password": "p", "server": "s"})
        mt5auto.save_config({"terminal_path": "/x/terminal64.exe"})
        cfg = mt5auto.load_config()
        self.assertEqual(cfg["login"], "1")
        self.assertEqual(cfg["terminal_path"], "/x/terminal64.exe")

    def test_has_credentials_is_false_until_all_three(self):
        mt5auto.save_config({"login": "1", "password": "p"})
        self.assertFalse(mt5auto.has_credentials())
        mt5auto.save_config({"server": "s"})
        self.assertTrue(mt5auto.has_credentials())

    def test_corrupt_file_does_not_raise(self):
        os.makedirs(mt5auto.home(), exist_ok=True)
        with open(mt5auto.config_path(), "w") as fh:
            fh.write("{not json")
        self.assertEqual(mt5auto.load_config()["login"], "")


# ---------------------------------------------------------------------------
# 2. the argv we launch the MCP server with
# ---------------------------------------------------------------------------
class ArgvTest(_Base):
    def _patched(self, terminal="/opt/MetaTrader 5/terminal64.exe"):
        return [mock.patch.object(mt5locate, "resolve_terminal", lambda cfg=None: terminal),
                mock.patch.object(mt5auto, "console_script", lambda: "")]

    def test_transport_is_stdio_and_module_fallback(self):
        ps = self._patched()
        for p in ps:
            p.start()
        try:
            argv = mt5auto.server_argv({"login": "", "password": "", "server": ""})
        finally:
            for p in ps:
                p.stop()
        self.assertIn("-m", argv)
        self.assertIn(mt5auto.MODULE, argv)
        self.assertIn("--transport", argv)
        self.assertEqual(argv[argv.index("--transport") + 1], "stdio")

    def test_detected_terminal_is_passed_as_path(self):
        ps = self._patched("/opt/MetaTrader 5/terminal64.exe")
        for p in ps:
            p.start()
        try:
            argv = mt5auto.server_argv({"login": "", "password": "", "server": ""})
        finally:
            for p in ps:
                p.stop()
        self.assertIn("--path", argv)
        self.assertEqual(argv[argv.index("--path") + 1], "/opt/MetaTrader 5/terminal64.exe")

    def test_no_path_argument_when_no_terminal(self):
        ps = self._patched("")
        for p in ps:
            p.start()
        try:
            argv = mt5auto.server_argv({"login": "", "password": "", "server": ""})
        finally:
            for p in ps:
                p.stop()
        self.assertNotIn("--path", argv)

    def test_credentials_are_passed_when_present(self):
        ps = self._patched("/x/terminal64.exe")
        for p in ps:
            p.start()
        try:
            argv = mt5auto.server_argv({"login": "5856944", "password": "pw",
                                        "server": "Deriv-Demo"})
        finally:
            for p in ps:
                p.stop()
        self.assertEqual(argv[argv.index("--login") + 1], "5856944")
        self.assertEqual(argv[argv.index("--password") + 1], "pw")
        self.assertEqual(argv[argv.index("--server") + 1], "Deriv-Demo")

    def test_no_credential_flags_without_credentials(self):
        ps = self._patched("/x/terminal64.exe")
        for p in ps:
            p.start()
        try:
            argv = mt5auto.server_argv({"login": "", "password": "", "server": ""})
        finally:
            for p in ps:
                p.stop()
        self.assertNotIn("--login", argv)
        self.assertNotIn("--password", argv)

    def test_env_carries_MT5_PATH(self):
        with mock.patch.object(mt5locate, "resolve_terminal", lambda cfg=None: "C:\\MT5\\terminal64.exe"):
            env = mt5auto.server_env({"login": "", "password": "", "server": ""})
        self.assertEqual(env["MT5_PATH"], "C:\\MT5\\terminal64.exe")

    def test_console_script_wins_over_module_when_it_exists(self):
        with mock.patch.object(mt5auto, "console_script", lambda: "/usr/bin/metatrader-mcp-server"), \
             mock.patch.object(mt5locate, "resolve_terminal", lambda cfg=None: ""):
            argv = mt5auto.server_argv({"login": "", "password": "", "server": ""})
        self.assertEqual(argv[0], "/usr/bin/metatrader-mcp-server")
        self.assertNotIn("-m", argv)


# ---------------------------------------------------------------------------
# 3. registration
# ---------------------------------------------------------------------------
class RegisterTest(_Base):
    def setUp(self):
        super().setUp()
        self.p = mock.patch.object(mt5locate, "resolve_terminal",
                                   lambda cfg=None: "/mt5/terminal64.exe")
        self.p.start()
        self.mcp = _FakeMCP()

    def tearDown(self):
        self.p.stop()
        super().tearDown()

    def test_adds_the_entry_when_missing(self):
        changed, detail = mt5auto.ensure_registered(self.mcp)
        self.assertTrue(changed)
        self.assertIn("registered", detail)
        e = mt5auto.find_entry(self.mcp)
        self.assertIsNotNone(e)
        self.assertEqual(e["name"], "metatrader")
        self.assertIn("--path", e["args"])
        self.assertEqual(e["args"][e["args"].index("--path") + 1], "/mt5/terminal64.exe")

    def test_second_call_is_a_no_op(self):
        mt5auto.ensure_registered(self.mcp)
        changed, detail = mt5auto.ensure_registered(self.mcp)
        self.assertFalse(changed)
        self.assertIn("up to date", detail)
        self.assertEqual(len([s for s in self.mcp.list() if s["name"] == "metatrader"]), 1)

    def test_terminal_moving_refreshes_our_entry(self):
        mt5auto.ensure_registered(self.mcp)
        with mock.patch.object(mt5locate, "resolve_terminal", lambda cfg=None: "/new/MT5/terminal64.exe"):
            changed, _ = mt5auto.ensure_registered(self.mcp)
        self.assertTrue(changed)
        e = mt5auto.find_entry(self.mcp)
        self.assertEqual(e["args"][e["args"].index("--path") + 1], "/new/MT5/terminal64.exe")

    def test_credentials_added_later_refresh_the_entry(self):
        mt5auto.ensure_registered(self.mcp)
        mt5auto.save_config({"login": "5856944", "password": "pw", "server": "Deriv-Demo"})
        changed, _ = mt5auto.ensure_registered(self.mcp)
        self.assertTrue(changed)
        e = mt5auto.find_entry(self.mcp)
        self.assertIn("--login", e["args"])
        self.assertEqual(e["args"][e["args"].index("--server") + 1], "Deriv-Demo")

    def test_a_foreign_wrapper_is_never_clobbered(self):
        self.mcp.add("metatrader", "/usr/local/bin/run-metatrader-mcp.sh", [], {})
        changed, detail = mt5auto.ensure_registered(self.mcp)
        self.assertFalse(changed)
        self.assertIn("wrapper kept", detail)
        e = mt5auto.find_entry(self.mcp)
        self.assertEqual(e["command"], "/usr/local/bin/run-metatrader-mcp.sh")
        self.assertEqual(e["args"], [])

    def test_force_replaces_even_a_wrapper(self):
        self.mcp.add("metatrader", "/usr/local/bin/run-metatrader-mcp.sh", [], {})
        changed, _ = mt5auto.ensure_registered(self.mcp, force=True)
        self.assertTrue(changed)
        e = mt5auto.find_entry(self.mcp)
        self.assertNotEqual(e["command"], "/usr/local/bin/run-metatrader-mcp.sh")
        self.assertIn("--path", e["args"])

    def test_disabled_entry_is_re_enabled(self):
        mt5auto.ensure_registered(self.mcp)
        self.mcp.servers[0]["enabled"] = False
        changed, _ = mt5auto.ensure_registered(self.mcp)
        self.assertTrue(changed)
        self.assertTrue(self.mcp.servers[0]["enabled"])

    def test_other_servers_are_untouched(self):
        self.mcp.add("mac-system", "/usr/bin/python3", ["server.py"], {})
        mt5auto.ensure_registered(self.mcp)
        names = [s["name"] for s in self.mcp.list()]
        self.assertEqual(names.count("mac-system"), 1)
        self.assertEqual(names.count("metatrader"), 1)


# ---------------------------------------------------------------------------
# 4. probe + json parsing
# ---------------------------------------------------------------------------
class ProbeTest(_Base):
    def test_json_from_text_plain(self):
        self.assertEqual(mt5auto._json_from_text('{"a": 1}'), {"a": 1})

    def test_json_from_text_wrapped(self):
        self.assertEqual(mt5auto._json_from_text('### Result\n{"balance": 5}\n'), {"balance": 5})

    def test_json_from_text_garbage(self):
        self.assertIsNone(mt5auto._json_from_text("no json here"))

    def test_probe_reads_the_account(self):
        mcp = _FakeMCP()
        mcp.add("metatrader", "python", ["-m", "metatrader_mcp.cli"], {})
        ok, acct, msg = mt5auto.probe(mcp)
        self.assertTrue(ok)
        self.assertEqual(acct["equity"], 5211.11)
        self.assertEqual(msg, "connected")

    def test_probe_targets_the_metatrader_entry(self):
        mcp = _FakeMCP()
        mcp.add("mac-system", "python", ["x.py"], {})
        mcp.add("metatrader", "python", ["-m", "metatrader_mcp.cli"], {})
        mt5auto.probe(mcp)
        self.assertEqual(mcp.rpc_calls[0][0], "metatrader")
        self.assertEqual(mcp.rpc_calls[0][2]["name"], "get_account_info")

    def test_probe_without_entry(self):
        ok, _, msg = mt5auto.probe(_FakeMCP())
        self.assertFalse(ok)
        self.assertIn("not registered", msg)

    def test_probe_disabled_entry(self):
        mcp = _FakeMCP()
        mcp.add("metatrader", "python", ["-m", "metatrader_mcp.cli"], {})
        mcp.servers[0]["enabled"] = False
        ok, _, msg = mt5auto.probe(mcp)
        self.assertFalse(ok)
        self.assertIn("disabled", msg)

    def test_probe_rpc_exception_is_reported_not_raised(self):
        mcp = _FakeMCP()
        mcp.add("metatrader", "python", ["-m", "metatrader_mcp.cli"], {})
        mcp.raise_on_rpc = TimeoutError("no answer")
        ok, _, msg = mt5auto.probe(mcp)
        self.assertFalse(ok)
        self.assertIn("TimeoutError", msg)

    def test_probe_rejects_an_answer_that_is_not_an_account(self):
        mcp = _FakeMCP()
        mcp.add("metatrader", "python", ["-m", "metatrader_mcp.cli"], {})
        mcp.answer = {"message": "not an account"}
        ok, _, msg = mt5auto.probe(mcp)
        self.assertFalse(ok)


# ---------------------------------------------------------------------------
# 5. auto_setup — the whole flow
# ---------------------------------------------------------------------------
class AutoSetupTest(_Base):
    def test_no_terminal_is_reported_clearly(self):
        mcp = _FakeMCP()
        with mock.patch.object(mt5locate, "find_terminals", lambda force=False: []), \
             mock.patch.object(mt5locate, "resolve_terminal", lambda cfg=None: ""):
            rep = mt5auto.auto_setup(mcp, allow_install=False)
        self.assertEqual(rep["state"], "no_terminal")
        self.assertIn("metatrader5.com", rep["hint"])
        self.assertFalse(rep["connected"])

    def test_connected_when_everything_lines_up(self):
        mcp = _FakeMCP()
        with mock.patch.object(mt5locate, "find_terminals", lambda force=False: [{"path": "/x/terminal64.exe"}]), \
             mock.patch.object(mt5locate, "resolve_terminal", lambda cfg=None: "/x/terminal64.exe"), \
             mock.patch.object(mt5auto, "is_installed", lambda: True):
            rep = mt5auto.auto_setup(mcp, allow_install=False)
        self.assertEqual(rep["state"], "connected")
        self.assertTrue(rep["connected"])
        self.assertEqual(rep["account"]["equity"], 5211.11)
        self.assertTrue(rep["registered"])

    def test_needs_login_when_no_credentials_and_probe_fails(self):
        mcp = _FakeMCP()
        mcp.raise_on_rpc = RuntimeError("Authorization failed")
        with mock.patch.object(mt5locate, "find_terminals", lambda force=False: [{"path": "/x/terminal64.exe"}]), \
             mock.patch.object(mt5locate, "resolve_terminal", lambda cfg=None: "/x/terminal64.exe"), \
             mock.patch.object(mt5auto, "is_installed", lambda: True):
            rep = mt5auto.auto_setup(mcp, allow_install=False)
        self.assertEqual(rep["state"], "needs_login")
        self.assertIn("login", rep["hint"].lower())

    def test_not_connected_when_credentials_exist_but_probe_fails(self):
        mt5auto.save_config({"login": "1", "password": "p", "server": "s"})
        mcp = _FakeMCP()
        mcp.raise_on_rpc = RuntimeError("Authorization failed")
        with mock.patch.object(mt5locate, "find_terminals", lambda force=False: [{"path": "/x/terminal64.exe"}]), \
             mock.patch.object(mt5locate, "resolve_terminal", lambda cfg=None: "/x/terminal64.exe"), \
             mock.patch.object(mt5auto, "is_installed", lambda: True):
            rep = mt5auto.auto_setup(mcp, allow_install=False)
        self.assertEqual(rep["state"], "not_connected")
        self.assertIn("algorithmic trading", rep["hint"].lower())

    def test_install_failure_is_reported_not_swallowed(self):
        mcp = _FakeMCP()
        with mock.patch.object(mt5locate, "find_terminals", lambda force=False: [{"path": "/x/terminal64.exe"}]), \
             mock.patch.object(mt5locate, "resolve_terminal", lambda cfg=None: "/x/terminal64.exe"), \
             mock.patch.object(mt5auto, "is_installed", lambda: False), \
             mock.patch.object(mt5auto, "install", lambda: (False, "no network")), \
             mock.patch.object(sys, "platform", "win32"):
            rep = mt5auto.auto_setup(mcp, allow_install=True)
        self.assertEqual(rep["state"], "install_failed")
        self.assertIn("pip install", rep["hint"])

    def test_last_status_is_cached_for_the_ui(self):
        mcp = _FakeMCP()
        with mock.patch.object(mt5locate, "find_terminals", lambda force=False: []), \
             mock.patch.object(mt5locate, "resolve_terminal", lambda cfg=None: ""):
            mt5auto.auto_setup(mcp, allow_install=False)
        self.assertEqual(mt5auto.last_status()["state"], "no_terminal")

    def test_status_dict_shape_for_the_ui(self):
        d = mt5auto.status_dict()
        for k in ("state", "installed", "connected", "login", "server",
                  "has_password", "found", "package"):
            self.assertIn(k, d)
        self.assertEqual(d["package"], "metatrader-mcp-server")

    def test_auto_setup_never_raises(self):
        class Boom(_FakeMCP):
            def list(self):
                raise RuntimeError("mcp is broken")
        with mock.patch.object(mt5locate, "find_terminals", lambda force=False: [{"path": "/x"}]), \
             mock.patch.object(mt5locate, "resolve_terminal", lambda cfg=None: "/x/terminal64.exe"), \
             mock.patch.object(mt5auto, "is_installed", lambda: True):
            rep = mt5auto.auto_setup(Boom(), allow_install=False)
        self.assertIn("state", rep)


# ---------------------------------------------------------------------------
# 6. install bookkeeping
# ---------------------------------------------------------------------------
class InstallTest(_Base):
    def test_module_available_is_a_bool(self):
        self.assertIsInstance(mt5auto.module_available(), bool)

    def test_install_skips_when_module_present(self):
        with mock.patch.object(mt5auto, "module_available", lambda: True):
            ok, msg = mt5auto.install()
        self.assertTrue(ok)
        self.assertIn("already", msg)

    def test_install_runs_pip_once(self):
        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return type("R", (), {"returncode": 0, "stdout": "installed"})()

        with mock.patch.object(mt5auto, "module_available", lambda: False), \
             mock.patch.object(mt5auto.subprocess, "run", fake_run):
            ok, log = mt5auto.install()
            ok2, log2 = mt5auto.install()
        self.assertEqual(len(calls), 1)                   # not retried in a loop
        self.assertIn("pip", calls[0])
        self.assertIn("metatrader-mcp-server", calls[0])
        self.assertEqual(ok, ok2)

    def test_install_timeout_is_not_fatal(self):
        def timeout_run(cmd, **kw):
            raise subprocess_timeout()

        with mock.patch.object(mt5auto, "module_available", lambda: False), \
             mock.patch.object(mt5auto.subprocess, "run", timeout_run):
            ok, log = mt5auto.install(timeout=1)
        self.assertFalse(ok)
        self.assertIn("TimeoutExpired", log)

    def test_is_installed_or_console_script(self):
        with mock.patch.object(mt5auto, "module_available", lambda: False), \
             mock.patch.object(mt5auto, "console_script", lambda: ""):
            self.assertFalse(mt5auto.is_installed())
        with mock.patch.object(mt5auto, "module_available", lambda: False), \
             mock.patch.object(mt5auto, "console_script", lambda: "/x/metatrader-mcp-server.exe"):
            self.assertTrue(mt5auto.is_installed())


class subprocess_timeout(Exception):
    pass


subprocess_timeout.__name__ = "TimeoutExpired"


if __name__ == "__main__":
    unittest.main(verbosity=2)
