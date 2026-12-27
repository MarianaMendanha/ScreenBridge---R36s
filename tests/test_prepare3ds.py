"""Melhorias > 3DS com amigos: the ArchR edits to Pocket Native's run script, settings, games found, undo."""
import io
import hashlib
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge import prepare3ds as p  # noqa: E402

RUN = """#!/bin/bash
root="$dir/.."
export ZAKURO_FAST=1 ZAKURO_KMS=1 ZAKURO_ROOT="$root"
es=$(pgrep -f "^/usr/bin/emulationstation/emulationstation( |$)" || true)
[ -n "$es" ] && kill -STOP $es
if systemctl is-active -q sway.service 2>/dev/null && command -v chvt >/dev/null; then
    chvt 12
fi
exec "$dir/pocket-native" "$@"
"""


class RunPatchTest(unittest.TestCase):
    def test_edits(self):
        out = p.patch_run(RUN, "/storage/pocket-native/shim/liblowhole.so")
        self.assertIn('LD_PRELOAD="/storage/pocket-native/shim/liblowhole.so"${LD_PRELOAD:+:$LD_PRELOAD}', out)
        self.assertIn("archr-launcher", out)
        self.assertIn('if { [ -n "$PN_VT" ]', out)
        self.assertIn("pocket-native-nox11", out)
        self.assertNotIn("{shim}", out)
        self.assertTrue(out.endswith('exec "$dir/pocket-native" "$@"\n'))

    def test_other_version_refused(self):
        with self.assertRaises(p.PrepareError):
            p.patch_run(RUN.replace("ZAKURO_KMS=1", "ZAKURO_KMS=2"), "/x.so")


class SettingsTest(unittest.TestCase):
    def test_set_and_add(self):
        old = 'name = "Luan"\nlocal_wireless = false\n\n[mapping]\na = 1\n'
        out = p.set_settings(old, {"local_wireless": True, "wireless_port": 24880, "name": "Mari"})
        self.assertIn("local_wireless = true", out)
        self.assertIn('name = "Mari"', out)
        self.assertLess(out.index("wireless_port = 24880"), out.index("[mapping]"))
        self.assertIn("a = 1", out)

    def test_empty(self):
        self.assertEqual(p.set_settings("", {"local_wireless": True}), "local_wireless = true\n")


class FindTest(unittest.TestCase):
    def test_finds_ports_game(self):
        with tempfile.TemporaryDirectory() as d:
            g = Path(d, "PokemonX3DS", "games", "0004000000055D00")
            g.mkdir(parents=True)
            (g / "game.3ds").write_bytes(b"x")
            got = p.find_sources(p.POKEMON + p.NEW_LEAF, ports=(d,))
            self.assertEqual(list(got), ["0004000000055D00"])

    def test_none(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(p.PrepareError):
                p.prepare(p.NEW_LEAF, base=Path(d, "pn"), ports=(d,))


class _Resp(io.BytesIO):
    headers = {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class PrepareUndoTest(unittest.TestCase):
    def test_install_build_undo(self):
        with tempfile.TemporaryDirectory() as d:
            ports = Path(d, "ports")
            g = ports / "PokemonY3DS" / "games" / "0004000000055E00"
            (g / "data" / "user" / "savedata").mkdir(parents=True)
            (g / "data" / "user" / "savedata" / "main").write_bytes(b"save")
            (g / "game.3ds").write_bytes(b"rom")
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr("Pocket Native/engine/run", RUN)
                z.writestr("Pocket Native/engine/tools/3dsrecomp", "#!/bin/sh\n")
            data = buf.getvalue()
            base = Path(d, "pn")

            def fake_build(cmd, **kw):
                app, tid = Path(cmd[3]), Path(cmd[4]).stem
                (app / "games" / tid).mkdir(parents=True)
                (app / "games" / tid / "built.txt").write_text("0.7.5")
                (app / "games" / tid / "name.txt").write_text("Pokémon Y\n", encoding="utf-8")
                return mock.Mock(returncode=0, stdout=b"")

            with mock.patch.object(p, "PN_SIZE", len(data)), \
                    mock.patch.object(p, "PN_SHA256", hashlib.sha256(data).hexdigest()), \
                    mock.patch.object(p, "FREE_NEEDED", 0), \
                    mock.patch.object(p.subprocess, "run", side_effect=fake_build), \
                    mock.patch.object(p.shutil, "which", return_value=None):
                res = p.prepare(p.POKEMON, name="Mari", base=base, ports=(str(ports),),
                                opener=lambda req, timeout: _Resp(data))
            app = base / "Pocket Native"
            self.assertEqual(res["built"], ["0004000000055E00"])
            self.assertIn("liblowhole.so", (app / "engine" / "run").read_text())
            self.assertTrue((app / "engine" / "run.original").exists())
            self.assertIn("local_wireless = true", (app / "config" / "settings.toml").read_text())
            saved = app / "saves" / "0004000000055E00" / "user" / "savedata" / "main"
            self.assertEqual(saved.read_bytes(), b"save")
            self.assertEqual((g / "game.3ds").read_bytes(), b"rom")      # the port keeps its game
            sh = ports / "Pokémon Y.sh"
            self.assertIn("0004000000055E00", sh.read_text(encoding="utf-8"))
            kept = p.undo(base)
            self.assertFalse(sh.exists())
            self.assertFalse(base.exists())
            self.assertEqual((kept / "0004000000055E00" / "user" / "savedata" / "main").read_bytes(), b"save")
            self.assertEqual((g / "game.3ds").read_bytes(), b"rom")



class CarryShadersTest(unittest.TestCase):
    def test_old_port_shaders_join_the_new_list_once(self):
        from screenbridge.prepare3ds import carry_shaders, _EMPTY_HASH
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            port, pn = d / "port", d / "pn"
            (port / "shaders.txt.vertex").mkdir(parents=True)
            (port / "shaders.txt.vertex" / "aa.pica").write_bytes(b"v")
            k = ":".join(["1"] * 26)
            (port / "shaders.txt").write_text(f"zakuro-gles 5\n{k} 2001 c0=1\n{k} 2001 c0=2\n")
            pn.mkdir()
            (pn / "shaders.txt").write_text(f"zakuro-gles 5\n{k}:{_EMPTY_HASH} 2001 c0=1\n")
            self.assertEqual(carry_shaders(port, pn), 1)
            self.assertEqual(carry_shaders(port, pn), 0)
            lines = (pn / "shaders.txt").read_text().splitlines()
            self.assertEqual(lines[-1], f"{k}:{_EMPTY_HASH} 2001 c0=2")
            self.assertTrue((pn / "shaders.txt.vertex" / "aa.pica").exists())

    def test_other_list_versions_are_left_alone(self):
        from screenbridge.prepare3ds import carry_shaders
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "p").mkdir()
            (d / "p" / "shaders.txt").write_text("zakuro-gles 4\nx y\n")
            self.assertEqual(carry_shaders(d / "p", d / "n"), 0)


class OneShortcutTest(unittest.TestCase):
    def test_the_ports_own_shortcut_opens_075_and_comes_back_on_undo(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            ports, base = d / "ports", d / "ports" / ".pocket-native"
            g = ports / "pn jogos" / "games" / "0004000000086400"
            g.mkdir(parents=True)
            (g / "game.3ds").write_bytes(b"rom")
            old = ports / "Animal croising.sh"
            old_text = 'exec "$(dirname "$0")/pocket-native jogos/run.sh" 0004000000086400\n'
            old.write_text(old_text)
            leftover = ports / "Animal Crossing New Leaf (com amigos).sh"
            leftover.write_text(f"#!/bin/bash\n{p.MARK}\nexec bash x 0004000000086400\n")
            app = base / "Pocket Native"
            (app / "games" / "0004000000086400").mkdir(parents=True)
            (app / "games" / "0004000000086400" / "built.txt").write_text("0.7.5")
            (app / "engine").mkdir(parents=True)
            (app / "engine" / "run").write_text("x")
            (app / "engine" / "run.original").write_text("x")
            built = app / "saves" / "0004000000086400" / "shaders-built.txt"
            built.parent.mkdir(parents=True)
            built.write_text("prepared")
            mark = base / "cache" / "zakuro" / "gles" / "bb4f3a38e5c4381b.precached"
            mark.parent.mkdir(parents=True)
            mark.write_text("")
            base.mkdir(exist_ok=True)
            p.manifest_path(base).write_text('{"version": "0.7.5", "made": true, "games": [], '
                                             f'"launchers": ["{leftover.as_posix()}"]}}')
            with mock.patch.object(p, "FREE_NEEDED", 0), mock.patch.object(p.shutil, "which", return_value=None), \
                    mock.patch.dict(p.os.environ, {"XDG_CACHE_HOME": str(base / "cache")}):
                p.prepare(p.NEW_LEAF, base=base, ports=(str(ports),), opener=None)
                self.assertFalse(built.exists())        # its shaders are prepared again, whole, once
                self.assertFalse(mark.exists())
                built.write_text("prepared")
                p.prepare(p.NEW_LEAF, base=base, ports=(str(ports),), opener=None)
                self.assertTrue(built.exists())         # not at every update
            self.assertTrue((base / "shim" / "liblowhole.so").is_file())
            text = old.read_text()                      # its own name stays on 0.6.5 (no flicker)
            self.assertIn(p.MARK, text)
            self.assertIn("sync-save.sh", text)
            self.assertIn("pocket-native jogos/run.sh", text)
            self.assertNotIn("engine/run", text)
            visit = base / "visitar" / "Animal croising.sh"   # 0.7.5: ScreenBridge's "Visitar ilha dos amigos"
            vtext = visit.read_text()
            self.assertIn("sync-save.sh", vtext)
            self.assertIn("ZAKURO_FRAMESKIP=${ZAKURO_FRAMESKIP:-0}", vtext)
            self.assertNotIn("ZAKURO_SYNC_SHADERS", vtext)
            self.assertTrue((base / "sync-save.sh").is_file())
            self.assertFalse(leftover.exists())
            self.assertEqual(sorted(x.name for x in ports.glob("*.sh")), ["Animal croising.sh"])
            p.undo(base)
            self.assertEqual(old.read_text(), old_text)
            self.assertFalse(visit.exists())

    def test_a_pokemon_shortcut_naming_its_folder_opens_075(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            ports, base = d / "ports", d / "ports" / ".pocket-native"
            g = ports / "PokemonX3DS" / "games" / "0004000000055D00"
            g.mkdir(parents=True)
            (g / "game.3ds").write_bytes(b"rom")
            old = ports / "PokemonX 3DS.sh"
            old_text = '#!/bin/bash\nexec "$(dirname "$0")/PokemonX3DS/run.sh" 0004000000055D00\n'
            old.write_text(old_text)
            app = base / "Pocket Native"
            (app / "games" / "0004000000055D00").mkdir(parents=True)
            (app / "games" / "0004000000055D00" / "built.txt").write_text("0.7.5")
            (app / "engine").mkdir(parents=True)
            (app / "engine" / "run").write_text("x")
            (app / "engine" / "run.original").write_text("x")
            with mock.patch.object(p, "FREE_NEEDED", 0), mock.patch.object(p.shutil, "which", return_value=None), \
                    mock.patch.dict(p.os.environ, {"XDG_CACHE_HOME": str(base / "cache")}):
                p.prepare(p.POKEMON, base=base, ports=(str(ports),), opener=None)
            text = old.read_text()
            self.assertIn(p.MARK, text)
            self.assertIn("engine/run", text)
            self.assertNotIn("FRAMESKIP", text)         # Pokémon keeps skipping frames when behind
            self.assertEqual(sorted(x.name for x in ports.glob("*.sh")), ["PokemonX 3DS.sh"])
            p.undo(base)
            self.assertEqual(old.read_text(), old_text)


class GamesStatusTest(unittest.TestCase):
    def test_ready_games_are_checked_and_the_rest_say_their_room(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            ports, base = d / "ports", d / "ports" / ".pocket-native"
            for folder, tid in (("PokemonX3DS", "0004000000055D00"), ("Pokemon Y", "0004000000055E00")):
                g = ports / folder / "games" / tid
                g.mkdir(parents=True)
                (g / "game.3ds").write_bytes(b"rom")
            done = base / "Pocket Native" / "games" / "0004000000055D00"
            done.mkdir(parents=True)
            (done / "built.txt").write_text("0.7.5")
            st = p.games_status(p.POKEMON, base=base, ports=(str(ports),))
            rows = {r["tid"]: r for r in st["rows"]}
            self.assertEqual(set(rows), {"0004000000055D00", "0004000000055E00"})
            self.assertTrue(rows["0004000000055D00"]["done"])
            self.assertEqual(rows["0004000000055D00"]["need"], 0)
            self.assertFalse(rows["0004000000055E00"]["done"])
            self.assertEqual(rows["0004000000055E00"]["need"], p.BUILD_ROOM)   # same card: a link
            self.assertEqual(st["install"], 0)
            moon = base / "Pocket Native" / "games" / "0004000000175E00"   # no port left: still listed
            moon.mkdir(parents=True)
            (moon / "title.so").write_bytes(b"")
            st2 = p.games_status(p.POKEMON, base=base, ports=(str(ports),))
            self.assertIn({"tid": "0004000000175E00", "done": True, "need": 0}, st2["rows"])
            with mock.patch.object(p, "_can_link", return_value=False):   # exFAT: a copy of the game
                st = p.games_status(p.POKEMON, base=base, ports=(str(ports),))
            need = {r["tid"]: r["need"] for r in st["rows"]}["0004000000055E00"]
            self.assertEqual(need, p.BUILD_ROOM + 3 + (100 << 20))


if __name__ == "__main__":
    unittest.main()
