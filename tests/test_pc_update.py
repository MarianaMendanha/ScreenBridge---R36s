"""The PC app sees a new release and the Windows app updates itself in place."""

import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "client", "desktop"))

import screenbridge_desktop as desk  # noqa: E402


def manifest(version, win=None):
    m = {"version": version, "page": f"https://example/v{version}"}
    if win:
        m["windows"] = win
    return json.dumps(m).encode()


class TestCheck(unittest.TestCase):
    def setUp(self):
        desk._update_cache.update(t=0.0, info=None)

    def test_versions_compare_as_numbers(self):
        self.assertGreater(desk.parse_version("0.2.10"), desk.parse_version("0.2.9"))
        self.assertEqual(desk.parse_version("v0.2.15"), (0, 2, 15))

    def test_newer_release_is_reported(self):
        win = {"url": "https://x/w.zip", "sha256": "ab", "size": 1}
        info = desk.check_update(force=True, get=lambda url, timeout=10: manifest("9.0.0", win))
        self.assertTrue(info["newer"])
        self.assertEqual(info["latest"], "9.0.0")
        self.assertEqual(info["page"], "https://example/v9.0.0")
        # running from Python (not the Windows app): told, but not installed in place
        self.assertFalse(info["can_install"])
        with mock.patch.object(desk, "app_folder", return_value=Path("C:/SB")):
            info = desk.check_update(force=True, get=lambda url, timeout=10: manifest("9.0.0", win))
        self.assertTrue(info["can_install"])

    def test_same_or_older_is_not_new(self):
        info = desk.check_update(force=True, get=lambda url, timeout=10: manifest(desk.VERSION))
        self.assertFalse(info["newer"])
        self.assertFalse(desk.check_update(force=True, get=lambda url, timeout=10: manifest("0.0.1"))["newer"])

    def test_offline_is_quiet(self):
        def fail(url, timeout=10):
            raise OSError("no network")
        info = desk.check_update(force=True, get=fail)
        self.assertFalse(info["newer"])
        self.assertIn("no network", info["error"])

    def test_github_is_asked_at_most_every_half_hour(self):
        calls = []

        def get(url, timeout=10):
            calls.append(url)
            return manifest("9.0.0")
        desk.check_update(force=True, get=get)
        desk.check_update(get=get)
        self.assertEqual(len(calls), 1)


class TestPackage(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def zip_with(self, names):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for n in names:
                zf.writestr(n, b"x")
        p = self.tmp / "w.zip"
        p.write_bytes(buf.getvalue())
        return p

    def test_download_is_checked(self):
        data = b"package"
        good = {"url": "u", "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        opener = lambda u: io.BytesIO(data)  # noqa: E731
        seen = []
        out = desk.download_checked(good, self.tmp / "a.zip", opener=opener, progress=lambda d, t: seen.append((d, t)))
        self.assertEqual(out.read_bytes(), data)
        self.assertEqual(seen[-1], (len(data), len(data)))
        with self.assertRaises(ValueError):
            desk.download_checked({**good, "sha256": "00" * 32}, self.tmp / "b.zip", opener=opener)
        self.assertFalse((self.tmp / "b.zip").exists())  # a bad download never looks like a package
        with self.assertRaises(ValueError):
            desk.download_checked({**good, "size": 3}, self.tmp / "c.zip", opener=opener)

    def test_download_streams_in_pieces(self):
        data = bytes(range(256)) * 5000  # 1.28 MB: several reads
        good = {"url": "u", "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        seen = []
        desk.download_checked(good, self.tmp / "big.zip", opener=lambda u: io.BytesIO(data),
                              progress=lambda d, t: seen.append(d))
        self.assertGreater(len(seen), 3)
        self.assertEqual((self.tmp / "big.zip").read_bytes(), data)

    def test_unpack_finds_the_app(self):
        z = self.zip_with(["ScreenBridge-Windows/ScreenBridge.exe", "ScreenBridge-Windows/_internal/a.dll"])
        new = desk.unpack_windows(z, self.tmp / "pkg")
        self.assertTrue((new / "_internal" / "a.dll").is_file())

    def test_unpack_refuses_bad_packages(self):
        with self.assertRaises(ValueError):
            desk.unpack_windows(self.zip_with(["ScreenBridge-Windows/../../evil.exe"]), self.tmp / "p1")
        with self.assertRaises(ValueError):
            desk.unpack_windows(self.zip_with(["other/readme.txt"]), self.tmp / "p2")

    def test_swap_script_keeps_a_copy_and_reopens(self):
        app, new, keep, work = Path("C:/SB/ScreenBridge-Windows"), Path("T/pkg"), Path("L/previous"), Path("T")
        bat = desk.swap_script(1234, new, app, keep, work)
        lines = bat.split("\r\n")
        self.assertIn('PID eq 1234', lines[2])
        backup = next(i for i, ln in enumerate(lines) if f'"{app}" "{keep}"' in ln)
        swap = next(i for i, ln in enumerate(lines) if f'"{new}" "{app}"' in ln)
        self.assertLess(backup, swap)  # the copy is made before anything is replaced
        self.assertTrue(any("errorlevel 8" in ln for ln in lines))  # failed copy: the old files come back
        self.assertTrue(any(ln.startswith('start ""') and "ScreenBridge.exe" in ln for ln in lines))

    def test_swap_waits_without_timeout(self):
        # timeout.exe fails at once without a console window, so the wait would spin
        bat = desk.swap_script(1234, Path("n"), Path("a"), Path("k"), Path("w"))
        self.assertNotIn("timeout", bat)
        self.assertIn("ping -n 2 127.0.0.1", bat)

    def test_swap_leaves_the_apps_job(self):
        calls = []

        def popen(args, creationflags=0, **kw):
            calls.append(creationflags)
            if len(calls) == 1:
                raise PermissionError("job does not allow breakaway")
        with mock.patch.object(desk.sys, "platform", "win32"):
            desk.start_swap(Path("T/update.cmd"), popen=popen)
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0] & 0x01000000)  # first try: out of the job
        self.assertFalse(calls[1] & 0x01000000)  # job refuses: started as before
        self.assertTrue(calls[1] & 0x200)

    def test_not_the_windows_app_installs_nothing(self):
        with self.assertRaises(ValueError):
            desk.install_update({"can_install": True})


class TestBackgroundUpdate(unittest.TestCase):
    def setUp(self):
        desk._update_state.update(busy=False, error="", stage="", done=0, total=0, _token=None)

    def wait(self, cond, t=3.0):
        end = time.monotonic() + t
        while time.monotonic() < end and not cond():
            time.sleep(0.02)

    def test_post_returns_at_once_and_reports_progress(self):
        gate = threading.Event()

        def install(info, progress):
            progress(10, 100)
            gate.wait(2)
            raise ValueError("sem rede")
        self.assertTrue(desk.start_update(install=install, check=lambda: {}))
        self.assertFalse(desk.start_update(install=install, check=lambda: {}))  # one at a time
        self.wait(lambda: desk._update_state["done"] == 10)
        self.assertTrue(desk._update_state["busy"])
        self.assertEqual(desk._update_state["total"], 100)
        gate.set()
        self.wait(lambda: not desk._update_state["busy"])
        self.assertEqual(desk._update_state["error"], "sem rede")

    def test_a_stuck_download_is_given_up(self):
        stuck = threading.Event()

        def install(info, progress):
            progress(5, 100)
            stuck.wait(5)  # like the write that never returned on the 0.2.17 -> 0.2.18 update
        self.assertTrue(desk.start_update(install=install, check=lambda: {}, stall_s=0.3))
        self.wait(lambda: not desk._update_state["busy"])
        self.assertFalse(desk._update_state["busy"])
        self.assertIn("parou", desk._update_state["error"])
        stuck.set()
        self.assertTrue(desk.start_update(install=lambda i, progress: None, check=lambda: {}))  # can try again


class TestVersion(unittest.TestCase):
    def test_every_copy_of_the_version_matches(self):
        # 0.2.17 shipped a Windows app that called itself 0.2.16 and kept offering 0.2.17
        ver = (Path(ROOT) / "VERSION").read_text().strip()
        self.assertEqual(desk.VERSION, ver)
        init = (Path(ROOT) / "server" / "screenbridge" / "__init__.py").read_text()
        self.assertIn(f'__version__ = "{ver}"', init)
        self.assertTrue((Path(ROOT) / "docs" / "releases" / f"v{ver}.md").is_file())


class TestManifest(unittest.TestCase):
    def test_lists_the_pc_packages(self):
        out = Path(tempfile.mkdtemp())
        ver = (Path(ROOT) / "VERSION").read_text().strip()
        for kind in ("console", "windows", "pc"):
            (out / f"ScreenBridge-{ver}-{kind}.zip").write_bytes(kind.encode())
        r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "make_manifest.py"), str(out)],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        m = json.loads((out / "latest.json").read_text())
        self.assertEqual(m["windows"]["sha256"], hashlib.sha256(b"windows").hexdigest())
        self.assertTrue(m["windows"]["url"].endswith(f"/v{ver}/ScreenBridge-{ver}-windows.zip"))
        self.assertIn("pc", m)
        self.assertIn("console", m)


if __name__ == "__main__":
    unittest.main()
