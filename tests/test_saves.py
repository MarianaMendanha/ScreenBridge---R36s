"""Game saves: finding them, naming the game, zipping, sending back, the PC backup folder."""

import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from unittest import mock

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "server"))
sys.path.insert(0, os.path.join(HERE, "..", "client", "desktop"))
sys.path.insert(0, HERE)

from screenbridge import saves  # noqa: E402
from saves_fixture import PNG, make_cards, param_sfo, write  # noqa: E402
import screenbridge_desktop as desk  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.base, True)
        c = make_cards(self.base)
        self.tf1, self.tf2 = c["tf1"], c["tf2"]
        self.cards = [("tf1", "Cartão 1 (TF1)", self.tf1), ("tf2", "Cartão 2 (TF2)", self.tf2)]
        p = mock.patch.object(saves, "playing", return_value={"playing": False, "game": ""})
        p.start()
        self.addCleanup(p.stop)

    def scan(self):
        return saves.scan(self.cards, ra_saves=None)

    def by_game(self):
        return {i["game"]: i for i in self.scan()}

    def zip_of(self, items):
        buf = io.BytesIO()
        saves.pack(items, buf)
        path = os.path.join(self.base, "up.zip")
        with open(path, "wb") as f:
            f.write(buf.getvalue())
        return path


class FindTest(Base):
    def test_finds_saves_and_names_the_game(self):
        g = self.by_game()
        self.assertEqual(set(g), {"God of War®: Ghost of Sparta", "Spyro 2 - Riptos Rage", "Pokemon Diamond",
                                  "Advance Wars"})
        gow = g["God of War®: Ghost of Sparta"]
        self.assertEqual((gow["kind"], gow["files"], gow["system_name"]), ("psp", 3, "PSP"))
        self.assertIn("Ruins of Atlantis", gow["detail"])
        self.assertTrue(gow["image"])                         # the save's own icon
        self.assertTrue(g["Spyro 2 - Riptos Rage"]["image"])  # box art next to the ROM
        self.assertTrue(g["Pokemon Diamond"]["has_rom"])     # DraStic: nds/backup, ROM one folder up
        self.assertEqual(g["Advance Wars"]["card"], "tf2")

    def test_titles(self):
        self.assertEqual(saves.nice_title("Super Mario 64 (E) (M3) [!]-45676429"), "Super Mario 64")
        self.assertEqual(saves.nice_title("Phantasy Star II.f2d46a63b34cf6e5a2c8264fb59c06e7"), "Phantasy Star II")
        self.assertEqual(saves.nice_title("0010 Super King Kong 1"), "Super King Kong 1")
        self.assertEqual(saves.nice_title("Spyro the Dragon"), "Spyro the Dragon")

    def test_one_save_by_ref_and_no_way_out(self):
        for it in self.scan():
            got = saves.item_from(it["ref"], self.cards, ra_saves=None)
            self.assertEqual((got["id"], got["game"]), (it["id"], it["game"]))
        for bad in ("tf2:../tf1/psp", "tf2:/etc/passwd", "tf9:psx/x.srm", "tf2:psx/Spyro 2 - Riptos Rage.chd"):
            self.assertIsNone(saves.item_from(bad, self.cards, ra_saves=None), bad)

    def test_same_save_same_key_and_hash_on_either_card(self):
        shutil.copytree(os.path.join(self.tf1, "psp"), os.path.join(self.tf2, "PSP", "ppsspp"))
        os.rename(os.path.join(self.tf2, "PSP", "ppsspp"), os.path.join(self.tf2, "PSP", "tmp"))
        os.makedirs(os.path.join(self.tf2, "PSP", "ppsspp"))
        os.rename(os.path.join(self.tf2, "PSP", "tmp", "PSP"), os.path.join(self.tf2, "PSP", "ppsspp", "PSP"))
        gows = [saves.public(i) for i in self.scan() if i["kind"] == "psp"]
        self.assertEqual(len(gows), 2)
        self.assertEqual(gows[0]["key"], gows[1]["key"])
        self.assertEqual(gows[0]["hash"], gows[1]["hash"])
        self.assertNotIn("path", gows[0])  # no absolute paths to the page


class PlayingTest(unittest.TestCase):
    def test_running_game_blocks(self):
        d = tempfile.mkdtemp()
        cur, proc = os.path.join(d, "current-game"), os.path.join(d, "proc")
        os.makedirs(proc)
        with open(cur, "w") as f:
            f.write(f"/roms/psx/Spyro the Dragon (USA).chd\n{os.getpid()}\npsx\nretroarch\n")
        self.assertEqual(saves.playing(cur, os.path.join(d, "x"), proc), {"playing": True, "game": "Spyro the Dragon"})
        with open(cur, "w") as f:
            f.write("/roms/psx/a.chd\n999999\n")  # stale: PID gone
        self.assertFalse(saves.playing(cur, os.path.join(d, "x"), proc)["playing"])
        write(os.path.join(proc, "4242", "comm"), b"PPSSPPSDL\n")  # started outside runemu.sh
        self.assertEqual(saves.playing(cur, os.path.join(d, "x"), proc)["game"], "PPSSPPSDL")

    def test_nothing_written_while_playing(self):
        with mock.patch.object(saves, "playing", return_value={"playing": True, "game": "Spyro"}):
            with self.assertRaises(saves.SavesError):
                saves.apply("/nonexistent", "x.zip", [0], "/tmp")


class SendBackTest(Base):
    def plan(self, path, name="up.zip"):
        return saves.plan(path, name, self.cards)

    def test_round_trip_is_the_same(self):
        path = self.zip_of(self.scan())
        self.assertEqual({r["action"] for r in self.plan(path)}, {"same"})

    def test_new_card_puts_saves_back_where_they_were(self):
        path = self.zip_of(self.scan())
        os.remove(os.path.join(self.tf2, "nds", "backup", "Pokemon Diamond.dsv"))
        shutil.rmtree(os.path.join(self.tf1, "psp", "PSP"))
        rows = {r["game"]: r for r in self.plan(path)}
        self.assertEqual(rows["Pokemon Diamond"]["action"], "new")
        self.assertIn("nds/backup/Pokemon Diamond.dsv", rows["Pokemon Diamond"]["target"])
        self.assertEqual(rows["God of War®: Ghost of Sparta"]["action"], "new")
        res = saves.apply(path, "up.zip", [r["n"] for r in rows.values()], os.path.join(self.base, "bk"), self.cards)
        self.assertEqual(len(res["done"]), 2)
        self.assertTrue(os.path.isfile(os.path.join(self.tf1, "psp", "PSP", "SAVEDATA", "ULUS10336DATA0", "DATA.BIN")))
        self.assertEqual(res["backup"], "")  # nothing was replaced

    def test_replacing_keeps_a_copy_and_the_date(self):
        srm = os.path.join(self.tf2, "psx", "Spyro 2 - Riptos Rage.srm")
        path = self.zip_of([i for i in self.scan() if i["game"].startswith("Spyro")])
        sent_mtime = int(os.path.getmtime(srm))
        write(srm, b"MC" + b"\2" * 300, time.time() - 3 * 86400)  # console: different and older
        (row,) = self.plan(path)
        self.assertEqual(row["action"], "newer")
        res = saves.apply(path, "up.zip", [0], os.path.join(self.base, "bk"), self.cards)
        with open(srm, "rb") as f:
            self.assertEqual(f.read(), b"MC" + b"\1" * 300)
        self.assertEqual(int(os.path.getmtime(srm)), sent_mtime)
        kept = [os.path.join(dp, f) for dp, _, fs in os.walk(res["backup"]) for f in fs]
        self.assertEqual(len(kept), 1)
        with open(kept[0], "rb") as f:
            self.assertEqual(f.read(), b"MC" + b"\2" * 300)

    def test_console_newer_is_not_ticked(self):
        srm = os.path.join(self.tf2, "psx", "Spyro 2 - Riptos Rage.srm")
        path = self.zip_of([i for i in self.scan() if i["game"].startswith("Spyro")])
        write(srm, b"MC newer", time.time())
        self.assertEqual(self.plan(path)[0]["action"], "older")

    def test_loose_file_goes_next_to_its_game(self):
        p = os.path.join(self.base, "Advance Wars (USA).srm")
        write(p, b"other")
        (row,) = self.plan(p, "Advance Wars (USA).srm")
        self.assertEqual(row["action"], "newer" if row["mtime"] >= row["console_mtime"] else "older")
        self.assertIn("gba/Advance Wars (USA).srm", row["target"])
        q = os.path.join(self.base, "Jogo Que Nao Tem.srm")
        write(q, b"x")
        self.assertEqual(self.plan(q, "Jogo Que Nao Tem.srm")[0]["action"], "no_game")
        with self.assertRaises(saves.SavesError):
            self.plan(q, "foto.jpg")

    def test_psp_folders_zip_without_manifest(self):
        z = os.path.join(self.base, "psp.zip")
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("SAVEDATA/ULUS10391DATA00/PARAM.SFO", param_sfo({"TITLE": "Patapon", "SAVEDATA_TITLE": "Game data"}))
            zf.writestr("SAVEDATA/ULUS10391DATA00/ICON0.PNG", PNG)
            zf.writestr("SAVEDATA/ULUS10391DATA00/SECURE.BIN", b"s")
            zf.writestr("../../evil.srm", b"x")  # never outside the card
        rows = self.plan(z, "psp.zip")
        psp = [r for r in rows if r["kind"] == "psp"]
        self.assertEqual((psp[0]["game"], psp[0]["action"]), ("Patapon", "new"))
        self.assertIn("psp/PSP/SAVEDATA/ULUS10391DATA00", psp[0]["target"])
        saves.apply(z, "psp.zip", [r["n"] for r in rows], os.path.join(self.base, "bk"), self.cards)
        self.assertTrue(os.path.isfile(os.path.join(self.tf1, "psp", "PSP", "SAVEDATA", "ULUS10391DATA00", "SECURE.BIN")))
        self.assertFalse(os.path.exists(os.path.join(self.base, "evil.srm")))

    def test_two_copies_to_one_place_newest_wins(self):
        old = os.path.join(self.tf2, "PSP", "ppsspp", "PSP", "SAVEDATA")
        shutil.copytree(os.path.join(self.tf1, "psp", "PSP", "SAVEDATA"), old)  # the old ArkOS copy
        items = [i for i in self.scan() if i["kind"] == "psp"]
        self.assertEqual(len(items), 2)
        path = self.zip_of(items)
        shutil.rmtree(old)
        rows = self.plan(path)
        self.assertEqual(sorted(r["action"] for r in rows), ["dup", "same"])


class PcFolderTest(Base):
    """The PC app's backup folder: versions, same hash as the console, back as a zip."""

    def test_backup_versions_and_back(self):
        root = desk.Path(self.base) / "Backups"
        spyro = next(i for i in self.scan() if i["game"].startswith("Spyro"))
        gow = next(i for i in self.scan() if i["kind"] == "psp")

        def one(it):
            buf = io.BytesIO()
            saves.pack([it], buf)
            return buf.getvalue()
        r1 = desk.store_backup(root, one(spyro))
        self.assertFalse(r1["same"])
        self.assertTrue(desk.store_backup(root, one(spyro))["same"])  # no copy of the same thing
        desk.store_backup(root, one(gow))
        idx = desk.backup_index(root)
        self.assertEqual(len(idx), 2)
        v = next(x for x in idx if x["kind"] == "psp")
        self.assertEqual((v["key"], v["hash"]), (saves.key_of(gow), saves.item_hash(gow)))
        self.assertTrue(v["icon"])
        self.assertTrue(v["dir"].startswith("PSP/God of War"))
        # a newer save of the same game: a second version, the first one stays
        write(spyro["path"], b"MC" + b"\3" * 300)
        spyro2 = saves.item_from(spyro["ref"], self.cards, ra_saves=None)
        desk.store_backup(root, one(spyro2))
        vs = [x for x in desk.backup_index(root) if x["key"] == saves.key_of(spyro)]
        self.assertEqual(len(vs), 2)
        self.assertEqual(len({x["hash"] for x in vs}), 2)
        self.assertIn(saves.item_hash(spyro2), {x["hash"] for x in vs})
        # send the older version back: the plan sees it as different from the console's
        old = next(x for x in vs if x["hash"] != saves.item_hash(spyro2))
        z = os.path.join(self.base, "back.zip")
        with open(z, "wb") as f:
            f.write(desk.backup_zip(root, old["dir"]))
        (row,) = saves.plan(z, "back.zip", self.cards)
        self.assertIn(row["action"], ("newer", "older"))
        self.assertIn("psx/Spyro 2 - Riptos Rage.srm", row["target"])
        with self.assertRaises(ValueError):
            desk.backup_zip(root, "../../etc")

    def test_backups_say_which_console_newest_first(self):
        root = desk.Path(self.base) / "Backups"
        spyro = next(i for i in self.scan() if i["game"].startswith("Spyro"))
        gow = next(i for i in self.scan() if i["kind"] == "psp")

        def one(it, cid, name):
            buf = io.BytesIO()
            saves.pack([it], buf, console={"id": cid, "name": name})
            return buf.getvalue()
        desk.store_backup(root, one(spyro, "aaa111", "R36S sala"))
        time.sleep(1.1)
        desk.store_backup(root, one(gow, "aaa111", "R36S sala"))
        self.assertTrue(desk.store_backup(root, one(spyro, "bbb222", "R36S quarto"))["same"])
        idx = desk.backup_index(root)
        self.assertEqual([v["game"] for v in idx][0], gow["game"])          # the newest first
        sp = next(v for v in idx if v["key"] == saves.key_of(spyro))
        self.assertEqual([c["id"] for c in sp["consoles"]], ["aaa111", "bbb222"])  # same save, both consoles
        self.assertTrue(desk.store_backup(root, one(spyro, "bbb222", "R36S quarto"))["same"])
        sp = next(v for v in desk.backup_index(root) if v["key"] == saves.key_of(spyro))
        self.assertEqual(len(sp["consoles"]), 2)                            # not twice

    def test_console_id_is_stable(self):
        mid = os.path.join(self.base, "machine-id")
        write(mid, b"0123456789abcdef\n")
        with mock.patch.dict(os.environ, {"SCREENBRIDGE_CONSOLE_NAME": "Meu R36S", "SCREENBRIDGE_MACHINE_ID": ""}):
            a, b = saves.console_id(mid), saves.console_id(mid)
        self.assertEqual(a, b)
        self.assertEqual((a["name"], len(a["id"])), ("Meu R36S", 12))

    def test_folder_names_work_on_windows(self):
        self.assertEqual(desk.safe_part('Pokémon: "Black"?'), "Pokémon_ _Black__")
        self.assertEqual(desk.safe_part("..."), "save")
        self.assertFalse(desk.safe_part("x" * 79 + " from Earth").endswith(" "))
        listing = desk.list_dir(self.base)
        self.assertIn("tf1", listing["dirs"])


class PortsTest(Base):
    """Ports keep their saves inside their own folder, each in its own place."""

    def setUp(self):
        super().setUp()
        t = time.time() - 86400
        ports = os.path.join(self.tf1, "ports")
        self.hk = os.path.join(ports, "hollowknight")
        write(os.path.join(ports, "Hollow Knight.sh"), b'#!/bin/bash\nGAMEDIR="/$directory/ports/hollowknight"\n')
        write(os.path.join(ports, "gamelist.xml"), b"<gameList><game><path>./Hollow Knight.sh</path>"
              b"<name>Hollow Knight</name><image>./media/hk.png</image></game></gameList>")
        write(os.path.join(ports, "media", "hk.png"), PNG)
        write(os.path.join(self.hk, "conf", "user1.dat"), b"hk-save" * 40, t)
        write(os.path.join(self.hk, "conf", "shared_prefs", "prefs.xml"), b"<prefs/>", t)
        write(os.path.join(self.hk, "conf", "Player.log"), b"noise")                  # a log, not a save
        write(os.path.join(self.hk, "gamedata", "Data", "level1.assets"), b"x" * 999)  # the game itself
        pn = os.path.join(ports, "pocket-native 3ds")                                  # one folder, two games
        for tid in ("0004000000055D00", "0004000000164800"):
            write(os.path.join(pn, "games", tid, "data", "user", "savedata", "main"), tid.encode() * 9, t)
        write(os.path.join(ports, "Pokemon X.sh"), b'exec "$(dirname "$0")/pocket-native 3ds/run.sh" 0004000000055D00\n')
        write(os.path.join(ports, "PortMaster", "saves", "x.sav"), b"tool")            # PortMaster: not a game

    def ports(self):
        return {i["game"]: i for i in saves.scan(self.cards, ra_saves=None, ports=True) if i["kind"] == "port"}

    def test_off_unless_asked(self):
        self.assertFalse([i for i in self.scan() if i["kind"] == "port"])  # older PC apps would flatten them

    def test_finds_port_saves_and_leaves_the_rest(self):
        p = self.ports()
        self.assertEqual(set(p), {"Hollow Knight", "Pokemon X", "pocket-native 3ds (0004000000164800)"})
        hk = p["Hollow Knight"]
        self.assertEqual(sorted(hk["pfiles"]), ["conf/shared_prefs/prefs.xml", "conf/user1.dat"])
        self.assertEqual((hk["system_name"], hk["key"] if "key" in hk else saves.key_of(hk)), ("Ports", "port/hollowknight"))
        self.assertTrue(hk["image"].endswith("hk.png"))
        self.assertEqual(saves.item_from(hk["ref"], self.cards, ra_saves=None)["pfiles"], hk["pfiles"])
        px = p["Pokemon X"]
        self.assertEqual(px["pfiles"], ["games/0004000000055D00/data/user/savedata/main"])
        self.assertEqual(saves.item_from(px["ref"], self.cards, ra_saves=None)["pfiles"], px["pfiles"])
        self.assertIsNone(saves.item_from("tf1:ports/hollowknight#../../x", self.cards, ra_saves=None))

    def test_round_trip_and_restore(self):
        hk = self.ports()["Hollow Knight"]
        path = self.zip_of([hk])
        (row,) = saves.plan(path, "up.zip", self.cards)
        self.assertEqual(row["action"], "same")
        shutil.rmtree(os.path.join(self.hk, "conf"))
        (row,) = saves.plan(path, "up.zip", self.cards)
        self.assertEqual(row["action"], "new")
        self.assertIn("ports/hollowknight", row["target"])
        saves.apply(path, "up.zip", [0], os.path.join(self.base, "bk"), self.cards)
        with open(os.path.join(self.hk, "conf", "user1.dat"), "rb") as f:
            self.assertEqual(f.read(), b"hk-save" * 40)
        self.assertTrue(os.path.isfile(os.path.join(self.hk, "conf", "shared_prefs", "prefs.xml")))
        shutil.rmtree(self.hk)
        self.assertEqual(saves.plan(path, "up.zip", self.cards)[0]["action"], "no_game")

    def test_no_way_out_of_the_port(self):
        z = os.path.join(self.base, "evil.zip")
        man = {"version": 1, "items": [{"kind": "port", "card": "tf1", "rel": "ports/hollowknight", "system": "ports",
                                        "game": "HK", "key": "port/hollowknight",
                                        "files": [{"arc": "a", "name": "../../../evil.sav", "mtime": 1}]}]}
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("manifest.json", json.dumps(man))
            zf.writestr("a", b"x")
        rows = saves.plan(z, "evil.zip", self.cards)
        self.assertFalse([r for r in rows if r.get("kind") == "port"])
        self.assertFalse(saves.safe_rel("conf/../../x") or saves.safe_rel("/etc/passwd") or saves.safe_rel("a\\b"))
        self.assertTrue(saves.safe_rel("conf/shared_prefs/prefs.xml"))

    def test_pc_keeps_the_subfolders_and_sends_them_back(self):
        hk = self.ports()["Hollow Knight"]
        buf = io.BytesIO()
        saves.pack([hk], buf)
        root = desk.Path(self.base) / "Backups"
        self.assertFalse(desk.store_backup(root, buf.getvalue())["same"])
        self.assertTrue(desk.store_backup(root, buf.getvalue())["same"])
        (v,) = desk.backup_index(root)
        self.assertEqual((v["key"], v["hash"]), (saves.key_of(hk), saves.item_hash(hk)))
        self.assertTrue((root / v["dir"] / "conf" / "shared_prefs" / "prefs.xml").is_file())
        z = os.path.join(self.base, "back.zip")
        with open(z, "wb") as f:
            f.write(desk.backup_zip(root, v["dir"]))
        (row,) = saves.plan(z, "back.zip", self.cards)
        self.assertEqual(row["action"], "same")


class SavesServerTest(unittest.TestCase):
    """Through the server: list, one save, send back, refused during a game."""

    @classmethod
    def setUpClass(cls):
        from test_server_e2e import ServerThread
        cls.base = tempfile.mkdtemp()
        cls.env = make_cards(cls.base)["env"]
        cls.patch = mock.patch.dict(os.environ, {"SCREENBRIDGE_SAVES_CARDS": cls.env})
        cls.patch.start()
        cls.srv = ServerThread().__enter__()
        cls.url = f"http://127.0.0.1:{cls.srv.port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.__exit__()
        cls.patch.stop()
        shutil.rmtree(cls.base, True)

    def req(self, path, body=None, raw=None):
        data = raw if raw is not None else json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(self.url + path, data=data, method="POST" if data is not None else "GET")
        try:
            with urllib.request.urlopen(r, timeout=30) as resp:
                b = resp.read()
                return resp.status, (json.loads(b) if resp.headers.get("Content-Type", "").startswith("application/json") else b)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_list_download_send(self):
        code, j = self.req("/api/saves")
        self.assertEqual(code, 200)
        self.assertEqual(len(j["items"]), 4)
        spyro = next(i for i in j["items"] if i["game"].startswith("Spyro"))
        code, z = self.req("/api/saves/download", {"refs": [spyro["ref"]]})
        self.assertEqual(code, 200)
        with zipfile.ZipFile(io.BytesIO(z)) as zf:
            man = json.loads(zf.read("manifest.json"))
        self.assertEqual(man["items"][0]["hash"], spyro["hash"])
        code, img = self.req("/api/saves/image?ref=" + urllib.request.quote(spyro["ref"]))
        self.assertEqual(img[:4], b"\x89PNG")
        code, up = self.req("/api/saves/upload?name=back.zip", raw=z)
        self.assertEqual((code, up["rows"][0]["action"]), (200, "same"))
        code, res = self.req("/api/saves/apply", {"upload": up["upload"], "picks": [0]})
        self.assertEqual((code, res["done"]), (200, []))
        code, res = self.req("/api/saves/apply", {"upload": up["upload"], "picks": [0]})
        self.assertEqual(code, 400)  # an upload is used once

    def test_refused_during_a_game(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        cur = os.path.join(d, "current-game")
        with open(cur, "w") as f:
            f.write(f"/roms/psx/Spyro 2 - Riptos Rage.chd\n{os.getpid()}\npsx\nretroarch\n")
        with mock.patch.dict(os.environ, {"SCREENBRIDGE_CURRENT_GAME": cur}):
            code, j = self.req("/api/saves")
            self.assertEqual((code, j["playing"], j["game"]), (200, True, "Spyro 2 - Riptos Rage"))
            code, j = self.req("/api/saves/download", {"all": True})
            self.assertEqual(code, 409)
            self.assertIn("jogo", j["error"])
            code, j = self.req("/api/saves/upload?name=x.srm", raw=b"x")
            self.assertEqual(code, 409)

if __name__ == "__main__":
    unittest.main()
