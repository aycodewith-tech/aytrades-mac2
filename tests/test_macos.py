"""
tests/test_macos.py — the macOS build: native device, Wine MT5 detection,
the generated MCP launcher, and the prewarm / tool-cache fast path.

Why these tests exist
---------------------
MetaTrader 5 on macOS is a Wine-wrapped .app bundle, and the PyPI MetaTrader5
package has no macOS wheels — so the MCP server must run with the *Windows*
python inside that bottle and be given a C:\\...\\terminal64.exe for --path.
On top of that the MCP server takes ~10 s to cold-start (Wine + python + the
terminal login), which used to be paid on the FIRST tool call — i.e. right
when an order was about to be placed.

Covered here
  * MacDevice: native mode, macOS info, key-combo parsing, honest refusals
  * mt5locate: bundle + bottle + terminal inside it, C:\\ path derivation,
    the macOS row outranks the plain Wine probe
  * mt5auto: toolchain detection, wrapper generation (ordering, perms,
    credentials file 0600), registration, "our wrapper" is refreshed but a
    foreign wrapper is never clobbered
  * MCPManager: prewarm() starts the server so the first real call is fast,
    tools/list is cached, and two racing threads do not spawn two servers

Run:  python3 tests/test_macos.py
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import mt5auto                      # noqa: E402
import mt5locate as loc             # noqa: E402


# ---------------------------------------------------------------------------
# a fake MCP stdio server (newline-delimited JSON-RPC 2.0)
# ---------------------------------------------------------------------------
FAKE_SERVER = r'''
import json, sys, time, os
LOG = os.environ.get("FAKE_MCP_LOG", "")
def log(ev):
    if LOG:
        with open(LOG, "a") as fh: fh.write(ev + "\n")
TOOLS = [{"name": "get_account_info", "description": "acct",
          "inputSchema": {"properties": {}, "required": []}},
         {"name": "place_market_order", "description": "order",
          "inputSchema": {"properties": {"symbol": {"type": "string"}}, "required": ["symbol"]}}]
log("spawn")
for line in sys.stdin:
    line = line.strip()
    if not line: continue
    try: msg = json.loads(line)
    except Exception: continue
    m = msg.get("method"); rid = msg.get("id")
    if m == "initialize":
        log("initialize")
        out = {"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": "2024-11-05",
               "capabilities": {"tools": {}}, "serverInfo": {"name": "fake", "version": "1"}}}
    elif m == "tools/list":
        log("tools/list")
        out = {"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}}
    elif m == "tools/call":
        log("tools/call:" + str(msg.get("params", {}).get("name")))
        out = {"jsonrpc": "2.0", "id": rid, "result": {"content": [
               {"type": "text", "text": json.dumps({"equity": 100.0, "balance": 100.0})}]}}
    else:
        continue
    sys.stdout.write(json.dumps(out) + "\n"); sys.stdout.flush()
'''


def _write(path, text="", mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    if mode is not None:
        os.chmod(path, mode)
    return path


# ===========================================================================
# 1. the macOS device layer
# ===========================================================================
class MacDeviceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import tools
        cls.tools = tools
        cls.d = tools.MacDevice()

    def test_it_is_the_native_mac_device(self):
        self.assertIs(self.tools.WindowsDevice, self.tools.MacDevice)
        self.assertEqual(self.d.mode, "native")
        self.assertEqual(self.d.info.get("platform"), "macOS")
        self.assertTrue(self.d.info.get("macos"))
        self.assertIn(self.d.info.get("acc"), ("granted", "not-granted"))

    def test_combos_map_to_applescript_modifiers(self):
        mods, part = self.d._parse_combo("cmd+shift+4")
        self.assertEqual(mods, ["command down", "shift down"])
        self.assertEqual(part, "4")
        mods, part = self.d._parse_combo("win+tab")      # Windows spelling still works
        self.assertEqual(mods, ["command down"])
        self.assertEqual(part, "tab")
        self.assertIsNone(self.d._parse_combo("a+b+c"))

    def test_key_names_are_mac_virtual_codes(self):
        for name in ("return", "tab", "esc", "up", "down", "left", "right", "space"):
            self.assertIn(name, self.d.KEYCODES)
        self.assertEqual(self.d.KEYCODES["return"], 36)
        self.assertEqual(self.d.KEYCODES["escape"], 53)

    def test_unknown_key_is_refused_not_guessed(self):
        ok, msg = self.d.press_key("definitely-not-a-key")
        self.assertFalse(ok)
        self.assertIn("unknown key", msg)

    def test_screen_size_is_real(self):
        w, h = self.d.screen_size()
        self.assertGreaterEqual(w, 800)
        self.assertGreaterEqual(h, 600)

    def test_apps_are_listed(self):
        apps = self.d.list_packages()
        self.assertGreater(len(apps), 5)
        self.assertTrue(any("MetaTrader" in a or "Safari" in a for a in apps), apps[:10])

    def test_android_only_helpers_say_no_honestly(self):
        ok, msg = self.d.pair_wireless(1234, "code")
        self.assertFalse(ok)
        self.assertIn("Android", msg)

    def test_unlock_is_refused_with_a_reason(self):
        ok, msg = self.d.unlock_screen()
        self.assertFalse(ok)
        self.assertIn("password", msg.lower())

    def test_clipboard_roundtrip(self):
        prev = self.d.clipboard_get()
        try:
            self.assertTrue(self.d.clipboard_set("aria-mac-test-✓"))
            self.assertEqual(self.d.clipboard_get(), "aria-mac-test-✓")
        finally:
            self.d.clipboard_set(prev or "")

    def test_storage_and_volume_are_reported(self):
        ok, txt = self.d.storage_status()
        self.assertTrue(ok)
        self.assertIn("GB", txt)
        ok, txt = self.d.volume_get()
        self.assertTrue(ok)
        self.assertTrue(txt.endswith("%"))


# ===========================================================================
# 2. mt5locate on macOS — bundle + bottle + C:\ path
# ===========================================================================
class MacLocateTest(unittest.TestCase):
    """A fake MetaTrader 5.app + wine bottle inside a sandbox HOME."""

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="aria_mac_locate_")
        self._env = dict(os.environ)
        os.environ["HOME"] = self.home
        os.environ.pop("ARIA_HOME", None)
        loc._CACHE.update({"ts": 0.0, "data": None})
        loc._MAC_BUNDLE_CACHE.update({"ts": 0.0, "data": []})
        loc._MAC_BOTTLE_CACHE.update({"ts": 0.0, "data": []})
        # the bundle lives in the sandbox too
        self.bundle = os.path.join(self.home, "Applications", "MetaTrader 5.app")
        _write(os.path.join(self.bundle, "Contents", "Info.plist"), "plist")
        self.bottle = os.path.join(self.home, "Library", "Application Support",
                                   "net.metaquotes.wine.metatrader5")
        self.terminal = _write(os.path.join(self.bottle, "drive_c", "Program Files",
                                            "MetaTrader 5", "terminal64.exe"), "MZ")
        self._apps = loc.mac_app_bundles
        self._roots = ["/Applications", os.path.expanduser("~/Applications"),
                       "/Applications/Utilities", "/Applications/Trading"]
        roots = [os.path.join(self.home, "Applications")]
        loc.mac_app_bundles = lambda force=False: [self.bundle]

    def tearDown(self):
        loc.mac_app_bundles = self._apps
        os.environ.clear(); os.environ.update(self._env)
        loc._CACHE.update({"ts": 0.0, "data": None})
        loc._MAC_BUNDLE_CACHE.update({"ts": 0.0, "data": []})
        loc._MAC_BOTTLE_CACHE.update({"ts": 0.0, "data": []})
        shutil.rmtree(self.home, ignore_errors=True)

    def test_bottle_is_found(self):
        self.assertIn(self.bottle, loc.mac_bottles(force=True))

    def test_terminal_inside_the_bottle_is_found_with_its_c_path(self):
        rows = loc._mac_terminals()
        paths = {r["path"]: r for r in rows}
        self.assertIn(self.terminal, paths)
        r = paths[self.terminal]
        self.assertEqual(r["wine_path"], r"C:\Program Files\MetaTrader 5\terminal64.exe")
        self.assertEqual(r["bottle"], self.bottle)
        self.assertEqual(r["bundle"], self.bundle)

    def test_find_terminals_returns_the_mac_fields(self):
        rows = loc.find_terminals(force=True)
        self.assertTrue(rows)
        top = rows[0]
        self.assertEqual(top["wine_path"], r"C:\Program Files\MetaTrader 5\terminal64.exe")
        self.assertTrue(top["bundle"].endswith("MetaTrader 5.app"))

    def test_mcp_terminal_is_the_windows_style_path(self):
        # --path must be the C:\ path: the MCP server runs inside the bottle
        self.assertEqual(loc.mcp_terminal(), r"C:\Program Files\MetaTrader 5\terminal64.exe")

    def test_wine_path_is_empty_outside_the_bottle(self):
        self.assertEqual(loc._wine_path(self.bottle, "/etc/hosts"), "")


# ===========================================================================
# 3. mt5auto on macOS — toolchain, wrapper, registration
# ===========================================================================
class MacMt5AutoTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="aria_mac_auto_")
        self._env = dict(os.environ)
        os.environ["HOME"] = self.home
        os.environ["ARIA_HOME"] = os.path.join(self.home, ".aria")
        os.makedirs(os.environ["ARIA_HOME"], exist_ok=True)
        loc._CACHE.update({"ts": 0.0, "data": None})
        loc._MAC_BOTTLE_CACHE.update({"ts": 0.0, "data": []})
        loc._MAC_BUNDLE_CACHE.update({"ts": 0.0, "data": []})
        self.bundle = os.path.join(self.home, "Applications", "MetaTrader 5.app")
        self.wine = _write(os.path.join(self.bundle, "Contents", "SharedSupport",
                                        "wine", "bin", "wine"), "#!/bin/sh\n", 0o755)
        self.bottle = os.path.join(self.home, "Library", "Application Support",
                                   "net.metaquotes.wine.metatrader5")
        self.terminal = _write(os.path.join(self.bottle, "drive_c", "Program Files",
                                            "MetaTrader 5", "terminal64.exe"), "MZ")
        self.winpy = _write(os.path.join(self.bottle, "drive_c", "aria-mcp", "Python311",
                                         "python.exe"), "MZ")
        self.pkg = os.path.join(self.bottle, "drive_c", "aria-mcp", "Python311", "Lib",
                                "site-packages", "metatrader_mcp")
        os.makedirs(self.pkg, exist_ok=True)
        self._b = loc.mac_app_bundles
        loc.mac_app_bundles = lambda force=False: [self.bundle]
        mt5auto._MAC_TOOLCHAIN_CACHE = {}
        mt5auto.reset_install_cache()

    def tearDown(self):
        loc.mac_app_bundles = self._b
        os.environ.clear(); os.environ.update(self._env)
        loc._CACHE.update({"ts": 0.0, "data": None})
        loc._MAC_BOTTLE_CACHE.update({"ts": 0.0, "data": []})
        loc._MAC_BUNDLE_CACHE.update({"ts": 0.0, "data": []})
        mt5auto._MAC_TOOLCHAIN_CACHE = {}
        shutil.rmtree(self.home, ignore_errors=True)

    def test_toolchain_is_detected(self):
        tc = mt5auto.mac_toolchain(force=True)
        self.assertTrue(tc["bundle_ok"] and tc["prefix_ok"])
        self.assertEqual(tc["wine"], self.wine)
        self.assertEqual(tc["win_python"], self.winpy)
        self.assertTrue(tc["module"])
        self.assertTrue(tc["ready"])

    def test_installed_means_installed_inside_the_bottle(self):
        self.assertTrue(mt5auto.is_installed())
        shutil.rmtree(self.pkg)
        mt5auto._MAC_TOOLCHAIN_CACHE = {}
        self.assertFalse(mt5auto.is_installed())

    def test_wrapper_is_written_with_the_right_order_and_perms(self):
        path = mt5auto.write_wrapper({"login": "5856944", "password": "p'w",
                                      "server": "Deriv-Demo"})
        self.assertEqual(path, mt5auto.wrapper_path())
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode) & 0o111, 0o111)
        body = open(path, encoding="utf-8").read()
        self.assertIn('exec "$WINELOADER" "$MT5_PYWIN" -u -m metatrader_mcp.cli "${cli[@]}"', body)
        self.assertIn('MT5_TERMINAL="${MT5_TERMINAL:-C:\\Program Files\\MetaTrader 5\\terminal64.exe}"', body)
        self.assertIn('WINELOADER="' + self.wine + '"', body)
        self.assertIn('WINEPREFIX="${MT5_WINEPREFIX:-' + self.bottle + '}"', body)
        # credentials go to their own 0600 file, not into the script
        cred = os.path.join(mt5auto.wrapper_dir(), mt5auto.MAC_CRED_NAME)
        self.assertEqual(stat.S_IMODE(os.stat(cred).st_mode), 0o600)
        ctext = open(cred, encoding="utf-8").read()
        self.assertIn("MT5_LOGIN='5856944'", ctext)
        self.assertIn("""MT5_PASSWORD='p'"'"'w'""", ctext)   # shell-safe quoting
        self.assertNotIn("p'w", body)

    def test_the_wrapper_hands_the_right_argv_to_the_windows_python(self):
        """Run the generated launcher with a stub wine and read the argv."""
        out = os.path.join(self.home, "argv.txt")
        _write(self.wine, '#!/bin/sh\nprintf "%s\\n" "$@" > ' + out + '\n', 0o755)
        path = mt5auto.write_wrapper({"login": "5856944", "password": "pw",
                                      "server": "Deriv-Demo"})
        r = subprocess.run(["/bin/bash", path], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        argv = open(out, encoding="utf-8").read().splitlines()
        # python first, then its module, THEN the CLI flags (this ordering bug
        # made the real server exit with "unknown option --login")
        self.assertEqual(argv[0], r"C:\aria-mcp\Python311\python.exe")
        self.assertEqual(argv[1:4], ["-u", "-m", "metatrader_mcp.cli"])
        self.assertEqual(argv[4:7], ["--login", "5856944", "--password"])
        self.assertIn("--transport", argv)
        self.assertIn("stdio", argv)
        i = argv.index("--path")
        self.assertEqual(argv[i + 1], r"C:\Program Files\MetaTrader 5\terminal64.exe")
        self.assertIn("--server", argv)

    def test_the_wrapper_is_valid_bash(self):
        path = mt5auto.write_wrapper({"login": "1", "password": "p", "server": "S"})
        r = subprocess.run(["/bin/bash", "-n", path], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_server_argv_is_the_wrapper(self):
        argv = mt5auto.server_argv({"login": "1", "password": "p", "server": "S"})
        self.assertEqual(argv, [mt5auto.wrapper_path()])
        self.assertTrue(os.path.isfile(argv[0]))

    def test_registration_adds_and_then_keeps_our_wrapper(self):
        class FakeMCP(dict):
            pass
        servers = []
        class M:
            def list(self): return list(servers)
            def add(self, name, command, args=None, env=None):
                e = {"name": name, "command": command, "args": args or [],
                     "env": env or {}, "enabled": True}
                servers.append(e); return e
            def update(self, name, **kw):
                for s in servers:
                    if s["name"] == name:
                        s.update(kw); return True
                return False
        m = M()
        mt5auto.save_config({"login": "1", "password": "p", "server": "S"})
        changed, detail = mt5auto.ensure_registered(m)
        self.assertTrue(changed)
        e = mt5auto.find_entry(m)
        self.assertEqual(e["command"], mt5auto.wrapper_path())
        self.assertEqual(e["env"]["MT5_PATH"], r"C:\Program Files\MetaTrader 5\terminal64.exe")
        # second call: nothing to do (our wrapper is recognised as ours)
        changed2, detail2 = mt5auto.ensure_registered(m)
        self.assertFalse(changed2, detail2)

    def test_a_foreign_wrapper_is_not_clobbered(self):
        servers = [{"name": "metatrader", "command": "/Users/x/custom-mt5.sh", "args": [],
                    "env": {}, "enabled": True}]
        class M:
            def list(self): return servers
            def add(self, *a, **k): raise AssertionError("must not add")
            def update(self, *a, **k): raise AssertionError("must not update")
        changed, detail = mt5auto.ensure_registered(M())
        self.assertFalse(changed)
        self.assertIn("kept", detail)


# ===========================================================================
# 4. the fast path — prewarm + cached tool lists + single spawn
# ===========================================================================
class PrewarmTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="aria_mac_prewarm_")
        self.server = _write(os.path.join(self.home, "fake_mcp.py"), FAKE_SERVER)
        self.log = os.path.join(self.home, "log.txt")
        self._env = dict(os.environ)
        os.environ["ARIA_HOME"] = os.path.join(self.home, ".aria")
        os.makedirs(os.environ["ARIA_HOME"], exist_ok=True)
        import tools
        self.tools = tools
        self.mcp = tools.MCPManager()
        self.mcp.servers = [{"name": "fake", "command": sys.executable,
                             "args": [self.server], "env": {"FAKE_MCP_LOG": self.log},
                             "enabled": True}]
        self.mcp._procs_cache = {}
        self.mcp._tools_cache_map = {}

    def tearDown(self):
        for ent in (self.mcp._procs_cache or {}).values():
            try: ent["proc"].terminate()
            except Exception: pass
        os.environ.clear(); os.environ.update(self._env)
        shutil.rmtree(self.home, ignore_errors=True)

    def _log(self):
        try:
            return open(self.log).read().split()
        except Exception:
            return []

    def test_prewarm_starts_the_server_before_any_call(self):
        self.assertFalse(self.mcp.is_warm("fake"))
        rep = self.mcp.prewarm()
        self.assertTrue(rep["fake"]["ok"], rep)
        self.assertEqual(rep["fake"]["tools"], 2)
        self.assertTrue(self.mcp.is_warm("fake"))
        self.assertIn("initialize", self._log())

    def test_after_prewarm_a_tool_call_is_fast_and_does_not_respawn(self):
        self.mcp.prewarm()
        t0 = time.time()
        ok, txt = self.mcp.call_tool("mcp_get_account_info", {})
        dt = time.time() - t0
        self.assertTrue(ok, txt)
        self.assertLess(dt, 1.0, f"call took {dt:.2f}s after prewarm")
        self.assertEqual(self._log().count("spawn"), 1, self._log())

    def test_tools_list_is_cached_between_turns(self):
        self.mcp.prewarm()
        n0 = self._log().count("tools/list")
        self.mcp.tool_schemas(); self.mcp.tool_schemas(); self.mcp.tool_schemas()
        self.assertEqual(self._log().count("tools/list"), n0,
                         "tools/list must be cached, not re-asked every turn")
        self.mcp.tool_schemas()
        self.assertTrue(self.mcp._tools_cache_map["fake"]["tools"])

    def test_changing_a_server_invalidates_the_cache(self):
        self.mcp.prewarm()
        self.mcp._tools_cache_map["fake"]["ts"] = 0.0     # pretend it expired
        self.mcp.update("fake", env={"FAKE_MCP_LOG": self.log, "X": "1"})
        self.assertEqual(self.mcp._tools_cache_map, {})

    def test_two_threads_do_not_spawn_two_servers(self):
        out = []
        def go():
            out.append(self.mcp.prewarm(name="fake"))
        ts = [threading.Thread(target=go) for _ in range(4)]
        for t in ts: t.start()
        for t in ts: t.join()
        self.assertEqual(self._log().count("spawn"), 1, self._log())
        self.assertTrue(all(r["fake"]["ok"] for r in out), out)

    def test_ensure_warm_is_a_no_op_when_already_warm(self):
        self.mcp.prewarm()
        self.assertEqual(self.mcp.ensure_warm(), {})
        self.assertEqual(self._log().count("spawn"), 1)

    def test_the_mt5_server_is_identified_by_name(self):
        # ensure_warm(name=...) only touches that server
        self.mcp.servers.append({"name": "other", "command": "/nonexistent/xyz",
                                 "args": [], "env": {}, "enabled": True})
        rep = self.mcp.ensure_warm(name="fake")
        self.assertIn("fake", rep)
        self.assertNotIn("other", rep)


if __name__ == "__main__":
    unittest.main(verbosity=2)
