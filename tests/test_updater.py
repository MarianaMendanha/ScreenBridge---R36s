"""Updater: GitHub check, download with SHA-256, safe unpack, installer call — no network."""

import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge import updater  # noqa: E402


def make_zip(version="9.9.9", evil=False) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("ScreenBridge.sh", "#!/bin/bash\n")
        zf.writestr("ScreenBridge/VERSION", version + "\n")
        zf.writestr("ScreenBridge/scripts/install.sh", "#!/bin/bash\nexit 0\n")
        if evil:
            zf.writestr("../../escape.txt", "x")
    return buf.getvalue()


class FakeResp(io.BytesIO):
    def __init__(self, data):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def manifest_for(version, payload):
    return {"version": version, "page": "https://example/rel",
            "console": {"name": f"ScreenBridge-{version}-console.zip", "url": "https://dl/c.zip",
                        "size": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}}


def opener_for(release: dict, payload: bytes, manifest=None, seen=None):
    def op(req, timeout=0):
        url = req.full_url
        if seen is not None:
            seen.append(url)
        if url.endswith("/latest.json"):
            if manifest is None:
                raise updater.urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            return FakeResp(json.dumps(manifest).encode())
        if "api.github.com" in url:
            if release is None:
                raise updater.urllib.error.HTTPError(url, 403, "rate limit", {}, None)
            return FakeResp(json.dumps(release).encode())
        return FakeResp(payload)
    return op


def release(version="9.9.9", payload=b"", digest=True):
    return {"tag_name": "v" + version, "html_url": "https://example/rel",
            "assets": [{"name": "GUIA.pdf", "browser_download_url": "https://dl/GUIA.pdf", "size": 1},
                       {"name": f"ScreenBridge-{version}-console.zip", "browser_download_url": "https://dl/c.zip",
                        "size": len(payload),
                        "digest": ("sha256:" + hashlib.sha256(payload).hexdigest()) if digest else None}]}


class TestUpdater(unittest.TestCase):
    def test_versions(self):
        p = updater.parse_version
        self.assertGreater(p("v0.2.10"), p("0.2.9"))
        self.assertEqual(p("1.0"), (1, 0, 0))
        self.assertGreater(p("0.3.0"), p("0.2.2"))

    def test_check_finds_console_zip(self):
        data = make_zip()
        info = updater.check(opener=opener_for(release(payload=data), data))
        self.assertTrue(info["newer"])
        self.assertEqual((info["latest"], info["url"]), ("9.9.9", "https://dl/c.zip"))
        self.assertEqual(info["sha256"], hashlib.sha256(data).hexdigest())
        same = updater.check(opener=opener_for(release(updater.__version__, data), data))
        self.assertFalse(same["newer"])

    def test_manifest_first_no_api_needed(self):
        data = make_zip()
        seen = []
        info = updater.check(opener=opener_for(None, data, manifest_for("9.9.9", data), seen))
        self.assertEqual((info["latest"], info["newer"]), ("9.9.9", True))
        self.assertEqual(info["sha256"], hashlib.sha256(data).hexdigest())
        self.assertFalse(any("api.github.com" in u for u in seen), "the rate-limited API is not used")
        self.assertTrue(seen[0].startswith("https://github.com/") and seen[0].endswith("/releases/latest/download/latest.json"))

    def test_webrtc_install_keeps_the_webrtc_package(self):
        data, dataw = make_zip(), make_zip() + b"w"
        m = manifest_for("9.9.9", data)
        m["console_webrtc"] = {"name": "ScreenBridge-9.9.9-console-webrtc.zip", "url": "https://dl/cw.zip",
                               "size": len(dataw), "sha256": hashlib.sha256(dataw).hexdigest()}
        op = opener_for(None, data, m)
        self.assertEqual(updater.check_manifest(opener=op, variant="webrtc")["url"], "https://dl/cw.zip")
        self.assertEqual(updater.check_manifest(opener=op, variant="standard")["url"], "https://dl/c.zip")
        rel = release(payload=data)
        rel["assets"].append({"name": "ScreenBridge-9.9.9-console-webrtc.zip", "browser_download_url": "https://dl/cw.zip",
                              "size": len(dataw), "digest": None})
        op = opener_for(rel, data)
        self.assertEqual(updater.check_api(opener=op, variant="webrtc")["url"], "https://dl/cw.zip")
        self.assertEqual(updater.check_api(opener=op, variant="standard")["url"], "https://dl/c.zip")
        # a release without the webrtc package: the standard one, never nothing
        op = opener_for(release(payload=data), data, manifest_for("9.9.9", data))
        self.assertEqual(updater.check_manifest(opener=op, variant="webrtc")["url"], "https://dl/c.zip")
        self.assertEqual(updater.check_api(opener=op, variant="webrtc")["url"], "https://dl/c.zip")
        self.assertIn(updater.installed_variant(), ("webrtc", "standard"))

    def test_rate_limit_message(self):
        with self.assertRaises(updater.UpdateError) as cm:
            updater.check(opener=opener_for(None, b""))
        self.assertIn("excesso de consultas", str(cm.exception))

    def test_offline_message(self):
        def boom(req, timeout=0):
            raise updater.urllib.error.URLError("no route")
        with self.assertRaises(updater.UpdateError) as cm:
            updater.check(opener=boom)
        self.assertIn("sem internet", str(cm.exception))

    def test_bad_digest_installs_nothing(self):
        data = make_zip()
        info = updater.check(opener=opener_for(release(payload=data), data))
        info["sha256"] = "0" * 64
        run = mock.Mock()
        with self.assertRaises(updater.UpdateError) as cm:
            updater.update(info, opener=opener_for({}, data), run=run)
        self.assertIn("não confere", str(cm.exception))
        run.assert_not_called()

    def test_update_runs_package_installer_and_cleans_up(self):
        data = make_zip()
        info = updater.check(opener=opener_for(release(payload=data), data))
        calls, stages = [], []

        def run(cmd, **kw):
            calls.append(cmd)
            self.assertTrue(Path(cmd[1]).is_file())  # the downloaded package's install.sh
            return mock.Mock(returncode=0, stdout="ok", stderr="")
        prefix = Path(tempfile.mkdtemp())
        v = updater.update(info, lambda s, f: stages.append(s), prefix=prefix, opener=opener_for({}, data), run=run)
        self.assertEqual(v, "9.9.9")
        self.assertEqual(calls[0][2:], ["--yes", "--no-service", "--menu", "--prefix", str(prefix)])
        self.assertEqual(stages[0], "Baixando")
        self.assertIn("Instalando", stages)
        self.assertFalse(Path(calls[0][1]).exists(), "temporary folder removed")

    def test_installer_failure_is_reported(self):
        data = make_zip()
        info = updater.check(opener=opener_for(release(payload=data), data))
        with self.assertRaises(updater.UpdateError) as cm:
            updater.update(info, opener=opener_for({}, data),
                           run=lambda cmd, **kw: mock.Mock(returncode=1, stdout="", stderr="falhou"))
        self.assertIn("versão atual continua", str(cm.exception))

    def test_unpack_rejects_bad_packages(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "evil.zip").write_bytes(make_zip(evil=True))
        with self.assertRaises(updater.UpdateError):
            updater.unpack(tmp / "evil.zip", tmp / "x")
        self.assertFalse((tmp.parent / "escape.txt").exists())
        (tmp / "junk.zip").write_bytes(b"not a zip")
        with self.assertRaises(updater.UpdateError):
            updater.unpack(tmp / "junk.zip", tmp / "y")


if __name__ == "__main__":
    unittest.main()


class TestCommandLine(unittest.TestCase):
    def run_main(self, argv):
        out = io.StringIO()
        with mock.patch.object(updater, "check") as check, mock.patch.object(updater, "update") as update, \
                mock.patch("sys.stdout", out):
            check.return_value = {"current": "1.0.0", "latest": "2.0.0", "newer": True}
            update.return_value = "2.0.0"
            code = updater.main(argv)
        return code, check.called, update.called, out.getvalue()

    def test_help_changes_nothing(self):
        # 0.2.18 installed the update when asked for --help
        for argv in (["--help"], ["-h"], ["help"]):
            code, checked, updated, out = self.run_main(argv)
            self.assertEqual(code, 0)
            self.assertFalse(checked or updated)
            self.assertIn("uso:", out)

    def test_unknown_argument_changes_nothing(self):
        code, checked, updated, _ = self.run_main(["--yes"])
        self.assertEqual(code, 2)
        self.assertFalse(checked or updated)
        self.assertFalse(self.run_main(["check", "now"])[2])

    def test_check_and_update(self):
        self.assertEqual(self.run_main(["check"])[1:3], (True, False))
        self.assertEqual(self.run_main([])[1:3], (True, True))
        self.assertEqual(self.run_main(["update"])[1:3], (True, True))
