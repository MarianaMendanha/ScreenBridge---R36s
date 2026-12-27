"""Multiplayer games list: card scan, player counts, user choices, covers, launching."""

import gzip
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge import library as L  # noqa: E402
from screenbridge.console_ui import __main__ as menu  # noqa: E402
from screenbridge.console_ui import thumbs as T  # noqa: E402
from screenbridge.console_ui.render import Canvas  # noqa: E402


def wait_for(cond, limit: float = 5.0) -> None:
    """The link/code screens work in a thread: wait until it is done."""
    end = time.monotonic() + limit
    while not cond():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.01)


def touch(path: Path, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


GAMELIST = """<?xml version="1.0"?>
<gameList>
  <game><path>./Bomber Party.sfc</path><name>Bomber Party Deluxe</name><players>1-4</players>
        <thumbnail>./media/images/Bomber Party.png</thumbnail></game>
  <game><path>./Solo Quest (USA).sfc</path><name>Solo Quest</name><players>1</players></game>
</gameList>
"""
GAMEINFO = """<?xml version="1.0"?>
<gameList><game><path>./Cuphead.sh</path><name>Cuphead</name><image>./cuphead/cover.png</image></game></gameList>
"""


class TestNames(unittest.TestCase):
    def test_norm_name_ignores_regions_tags_articles_and_accents(self):
        self.assertEqual(L.norm_name("Super Bomberman 2 (USA) [!]"), "superbomberman2")
        self.assertEqual(L.norm_name("Legend of Zelda, The - A Link to the Past (USA)"),
                         L.norm_name("The Legend of Zelda - A Link to the Past"))
        self.assertEqual(L.norm_name("Pokémon Red"), "pokemonred")
        self.assertEqual(L.norm_name("Tom & Jerry"), "tomandjerry")

    def test_parse_players(self):
        for text, n in (("2", 2), ("1-4", 4), ("1 - 2", 2), ("2+", 2), ("4 Players", 4), ("", 0), (None, 0),
                        ("abc", 0), ("1", 1)):
            self.assertEqual(L.parse_players(text), n, text)

    def test_clean_name(self):
        self.assertEqual(L.clean_name("Contra (USA)"), "Contra")
        self.assertEqual(L.clean_name("Mega_Man_2 (E) [!]"), "Mega Man 2")


class TestDatabase(unittest.TestCase):
    def test_shipped_database_knows_classic_multiplayer_games(self):
        db = L.load_db()
        self.assertEqual(db["snes"][L.norm_name("Super Bomberman 2 (USA)")], 4)
        self.assertEqual(db["n64"][L.norm_name("Mario Kart 64 (USA)")], 4)
        self.assertEqual(db["nes"][L.norm_name("Contra (USA)")], 2)
        self.assertTrue(db["snes"] is db["sfc"])  # one table, several folders
        self.assertIn("megadrive", db)
        self.assertIn("genesis", db)

    def test_extra_list_spans_several_folders(self):
        extra = L.load_extra()
        self.assertEqual(extra["ports"][L.norm_name("Cuphead")], 2)
        self.assertEqual(extra["fbn"][L.norm_name("tmnt")], 4)
        self.assertEqual(extra["mame"], extra["arcade"])
        self.assertNotIn("_comment", extra)


class TestScan(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        r = self.tmp / "roms"
        touch(r / "snes" / "Bomber Party.sfc")
        touch(r / "snes" / "Solo Quest (USA).sfc")
        touch(r / "snes" / "Super Bomberman 2 (USA).sfc")
        touch(r / "snes" / "Super Bomberman 2 (USA).srm")  # a save, not a game
        touch(r / "snes" / "media" / "images" / "Bomber Party.png")
        touch(r / "snes" / "media" / "images" / "Super Bomberman 2 (USA).jpg")
        (r / "snes" / "gamelist.xml").write_text(GAMELIST)
        touch(r / "psx" / "Crash Bash (USA).cue")
        touch(r / "psx" / "Crash Bash (USA).bin")  # its track
        touch(r / "nes" / "sub" / "Contra (USA).nes")
        touch(r / "gba" / "Pokemon - FireRed Version (USA, Europe).gba")
        touch(r / "ports" / "Cuphead.sh")
        touch(r / "ports" / "ScreenBridge.sh")
        touch(r / "ports" / "cuphead" / "cover.png")
        touch(r / "ports" / "cuphead" / "helper.sh")  # inside a port's folder: not a port
        (r / "ports" / "cuphead" / "gameinfo.xml").write_text(GAMEINFO)
        touch(r / "bios" / "scph1001.bin")
        self.db = {"snes": {L.norm_name("Super Bomberman 2"): 4, L.norm_name("Solo Quest"): 2},
                   "nes": {L.norm_name("Contra"): 2},
                   "gba": {L.norm_name("Pokemon - FireRed Version"): 2}}
        self.extra = {"psx": {L.norm_name("Crash Bash"): 4}, "ports": {L.norm_name("Cuphead"): 2}}

    def scan(self, overrides=None, extensions=None):
        games = L.scan(roots=[str(self.tmp / "roms")], db=self.db, extra=self.extra,
                       overrides=overrides or {}, extensions=extensions or {})
        return {g["name"]: g for g in games}

    def test_finds_games_and_counts_players_by_precedence(self):
        g = self.scan()
        self.assertEqual(set(g), {"Bomber Party Deluxe", "Solo Quest", "Super Bomberman 2", "Crash Bash",
                                  "Contra", "Pokemon - FireRed Version", "Cuphead"})
        self.assertEqual((g["Bomber Party Deluxe"]["players"], g["Bomber Party Deluxe"]["source"]), (4, "gamelist"))
        # the scraper says 1: it wins over the database's 2
        self.assertEqual((g["Solo Quest"]["players"], g["Solo Quest"]["source"]), (1, "gamelist"))
        self.assertEqual((g["Super Bomberman 2"]["players"], g["Super Bomberman 2"]["source"]), (4, "libretro"))
        self.assertEqual((g["Crash Bash"]["players"], g["Crash Bash"]["source"]), (4, "lista"))
        self.assertEqual(g["Contra"]["system"], "nes")
        self.assertTrue(g["Pokemon - FireRed Version"]["link"])
        self.assertFalse(g["Contra"]["link"])

    def test_covers_from_gamelist_media_folders_and_port_gameinfo(self):
        g = self.scan()
        self.assertTrue(g["Bomber Party Deluxe"]["image"].endswith("media/images/Bomber Party.png"))
        self.assertTrue(g["Super Bomberman 2"]["image"].endswith("Super Bomberman 2 (USA).jpg"))
        self.assertTrue(g["Cuphead"]["image"].endswith("cuphead/cover.png"))
        self.assertEqual(g["Contra"]["image"], "")

    def test_systems_cfg_extensions_are_respected(self):
        g = self.scan(extensions={"snes": {".smc"}})
        self.assertFalse([n for n, x in g.items() if x["system"] == "snes"])

    def test_skips_lost_found_and_folders_that_are_not_systems(self):
        r = self.tmp / "roms"
        for i in range(30):
            touch(r / "LOST+FOUND" / f"#{i}.sfc")
        touch(r / "themes" / "art.sfc")
        g = self.scan()
        self.assertFalse([x for x in g.values() if x["system"] in ("LOST+FOUND", "themes")])
        # with ArchR's catalog, only its systems' folders (and ports) are read
        touch(r / "psx-data" / "x.cue")
        g = self.scan(extensions={"snes": {".sfc"}, "nes": {".nes"}})
        self.assertEqual({x["system"] for x in g.values()}, {"snes", "nes", "ports"})

    def test_collection_numbers_in_front_of_names(self):
        r = self.tmp / "roms"
        touch(r / "nes" / "021 Contra.nes")
        touch(r / "snes" / "0003 Solo Quest.sfc")
        g = L.scan(roots=[str(r)], db=self.db, extra=self.extra, overrides={}, extensions={})
        by_path = {os.path.basename(x["path"]): x for x in g}
        self.assertEqual((by_path["021 Contra.nes"]["name"], by_path["021 Contra.nes"]["players"]), ("Contra", 2))
        self.assertEqual(by_path["0003 Solo Quest.sfc"]["players"], 2)
        self.assertEqual(L.name_keys("1942"), ["1942"])
        self.assertEqual(L.clean_name("1943 Kai"), "1943 Kai")

    def test_same_port_on_both_cards_is_listed_once(self):
        touch(self.tmp / "card2" / "ports" / "Cuphead.sh")
        games = L.scan(roots=[str(self.tmp / "roms"), str(self.tmp / "card2")], db=self.db, extra=self.extra,
                       overrides={}, extensions={})
        self.assertEqual(sum(1 for x in games if x["name"] == "Cuphead"), 1)

    def test_user_choice_wins_and_hides(self):
        path = str(self.tmp / "roms" / "snes" / "Solo Quest (USA).sfc")
        bomber = str(self.tmp / "roms" / "snes" / "Super Bomberman 2 (USA).sfc")
        g = self.scan(overrides={path: {"players": 3}, bomber: {"hidden": True}})
        self.assertEqual((g["Solo Quest"]["players"], g["Solo Quest"]["source"]), (3, "voce"))
        shown = [x["name"] for x in L.multiplayer(list(g.values()))]
        self.assertNotIn("Super Bomberman 2", shown)
        self.assertIn("Solo Quest", shown)
        self.assertEqual(shown[0:2], ["Bomber Party Deluxe", "Crash Bash"])  # most players first, then name
        everything = L.multiplayer(list(g.values()), show_all=True)
        self.assertEqual(len(everything), len(g))

    def test_overrides_file_round_trip(self):
        f = self.tmp / "games.json"
        L.save_override("/a.sfc", players=2, file=f)
        L.save_override("/a.sfc", hidden=True, file=f)
        self.assertEqual(L.load_overrides(f), {"/a.sfc": {"players": 2, "hidden": True}})
        L.save_override("/a.sfc", players=0, hidden=False, file=f)
        self.assertEqual(L.load_overrides(f), {})

    def test_refresh_uses_cache_until_cards_change(self):
        roots = [str(self.tmp / "roms")]
        cache = self.tmp / "cache.json"
        calls = []

        def counting_scan():
            calls.append(1)
            return L.scan(roots=roots, db=self.db, extra=self.extra, overrides={}, extensions={})

        def refresh(force=False):
            return L.refresh(force, roots=roots, cache_file=cache, scan_fn=counting_scan)

        g1, re1 = refresh()
        g2, re2 = refresh()
        touch(self.tmp / "roms" / "snes" / "New Game.sfc")
        os.utime(self.tmp / "roms" / "snes", ns=(1, 1))
        g3, re3 = refresh()
        g4, re4 = refresh(force=True)
        self.assertEqual((re1, re2, re3, re4), (True, False, True, True))
        self.assertEqual(g2, g1)
        self.assertEqual(len(g3), len(g1) + 1)
        self.assertEqual(len(calls), 3)


class TestLaunch(unittest.TestCase):
    def test_controllers_argument_matches_the_launcher(self):
        pads = [(0, "19000000010000000100000000010000"), (1, "030000005e0400008e02000014010000")]
        self.assertEqual(L.controllers_arg(pads),
                         " -p1index 0 -p1guid 19000000010000000100000000010000 "
                         " -p2index 1 -p2guid 030000005e0400008e02000014010000 ")
        self.assertEqual(L.controllers_arg([(i, "g") for i in range(6)]).count("index"), 4)

    def test_lobby_waits_for_two_or_the_games_own_minimum(self):
        self.assertEqual(L.lobby_min({"players": 4}), 2)
        self.assertEqual(L.lobby_min({"players": 4, "min_players": 3}), 3)
        self.assertEqual(L.lobby_min({"players": 2, "min_players": 5}), 2)   # never above the game's max
        self.assertEqual(L.lobby_min({"players": 4, "min_players": 1}), 1)
        self.assertEqual(L.lobby_min({}), 2)

    def test_close_other_games_keeps_the_port_and_drops_the_previous(self):
        port = (4, b"/bin/bash\0/usr/bin/runemu.sh\0/storage/roms/ports/ScreenBridge.sh\0")
        procs = [
            (3, b"/usr/bin/retroarch\0-L\0/tmp/cores/nestopia_libretro.so\0"),
            (5, b"/usr/bin/retroarch32\0-L\0/tmp/cores/gpsp_libretro.so\0"),
            (6, b"/bin/bash\0/usr/bin/runemu.sh\0/storage/games-external/nes/021 Contra.nes\0"),
            (7, b"sh\0-c\0exec\0screenbridge.console_ui\0/usr/bin/runemu.sh\0/rom.nes\0"),
            (8, b"/usr/bin/python3\0-m\0screenbridge.console_ui\0--open\0games\0"),
            (9, b"/usr/bin/python3\0-m\0screenbridge\0"),
            port,
        ]
        killed = []
        victims = L.close_other_games(processes=procs, kill=killed.append, keep={4, 8})
        self.assertEqual(sorted(victims), [3, 5, 6, 7])
        self.assertEqual(killed, [[3, 5, 6, 7]])
        self.assertIsNone(L.game_kind(port[1]))
        self.assertEqual(L.game_kind(procs[0][1]), "emulator")
        self.assertEqual(L.game_kind(procs[2][1]), "launcher")

    def test_launch_args(self):
        g = {"path": "/storage/roms/nes/Contra (USA).nes", "system": "nes"}
        self.assertEqual(L.launch_args(g, [(0, "aa")]),
                         ["/usr/bin/runemu.sh", "/storage/roms/nes/Contra (USA).nes", "-Pnes",
                          "--controllers= -p1index 0 -p1guid aa "])
        self.assertEqual(L.launch_args(g), ["/usr/bin/runemu.sh", "/storage/roms/nes/Contra (USA).nes", "-Pnes"])

    def test_start_game_execs_a_shell_that_returns_to_the_list(self):
        g = {"path": "/storage/roms/nes/Contra (USA).nes", "system": "nes"}
        # never the real close_other_games(): on a console it would close the game on screen
        with mock.patch.object(menu.os, "execv") as ex, \
                mock.patch.object(menu.library, "close_other_games") as close:
            menu.start_game(g, [(0, "aa")])
        close.assert_called_once_with()
        prog, argv = ex.call_args[0]
        self.assertEqual(prog, "/bin/sh")
        self.assertEqual(argv[:2], ["sh", "-c"])
        self.assertIn("--open games", argv[2])
        self.assertEqual(argv[3:], ["sh"] + L.launch_args(g, [(0, "aa")]))  # the ROM is an argument, never code


def png(mode, size=(30, 40)):
    from PIL import Image
    im = Image.new("RGB", size)
    px = im.load()
    for y in range(size[1]):
        for x in range(size[0]):
            px[x, y] = ((x * 9 + y) % 256, (y * 5) % 256, (x * y) % 256)
    im = im.convert(mode) if mode != "P4" else im.quantize(16)
    b = io.BytesIO()
    im.save(b, "PNG", **({"bits": 4} if mode == "P4" else {}))
    return b.getvalue(), im.convert("RGBA").tobytes()


class TestThumbs(unittest.TestCase):
    def setUp(self):
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest("Pillow makes the reference images")

    def test_png_decoder_matches_pillow(self):
        for mode in ("RGB", "RGBA", "L", "LA", "P", "P4"):
            data, ref = png(mode)
            w, h, rows = T.decode_png(data)
            self.assertEqual((w, h), (30, 40), mode)
            self.assertEqual(b"".join(rows), ref, mode)

    def test_unsupported_png_gives_none(self):
        self.assertIsNone(T.decode_png(b"not a png"))
        from PIL import Image
        b = io.BytesIO()
        Image.new("RGB", (8, 8)).save(b, "PNG")
        data = bytearray(b.getvalue())
        data[28] = 1  # IHDR interlace method: Adam7
        self.assertIsNone(T.decode_png(bytes(data)))

    def test_sdl_image_matches_pillow_when_present(self):
        if not T._sdl_image():
            self.skipTest("no SDL2_image here")
        tmp = Path(tempfile.mkdtemp())
        for mode in ("RGB", "RGBA", "P"):
            data, ref = png(mode)
            w, h, rows = T.decode_sdl(str(touch(tmp / f"{mode}.png", data)))
            self.assertEqual((w, h), (30, 40))
            self.assertEqual(b"".join(rows), ref, mode)
        self.assertIsNone(T.decode_sdl(str(tmp / "missing.png")))

    def test_fit_letterboxes_and_caches(self):
        tmp = Path(tempfile.mkdtemp())
        data, _ = png("RGB", (100, 50))
        f = touch(tmp / "c.png", data)
        t = T.load(str(f), 44, 58, (1, 2, 3), cache_dir=tmp / "cache")
        self.assertEqual((t.w, t.h, len(t.rows), len(t.rows[0])), (44, 58, 58, 44 * 4))
        self.assertEqual(t.rows[0][:4], bytes((3, 2, 1, 255)))  # the bar above a wide cover is the background
        self.assertEqual(len(list((tmp / "cache").iterdir())), 1)
        with mock.patch.object(T, "decode_png", side_effect=AssertionError("decoded twice")), \
                mock.patch.object(T, "decode_sdl", side_effect=AssertionError("decoded twice")):
            self.assertEqual(T.load(str(f), 44, 58, (1, 2, 3), cache_dir=tmp / "cache").rows, t.rows)
        self.assertIsNone(T.load(str(tmp / "missing.png"), 44, 58, (0, 0, 0), cache_dir=tmp / "cache"))


class TestMenuScreen(unittest.TestCase):
    def app(self):
        a = menu.MenuApp(controller(), demo=True)
        a.screen = "games"
        return a

    def test_filters_options_and_drawing(self):
        a = self.app()
        c = Canvas(menu.W, menu.H)
        a.draw(c)
        names = [g["name"] for g in a.game_view()]
        self.assertEqual(names[:3], ["Contra", "Crash Bash", "Cuphead"])  # A to Z: easier to find
        a.act("right")  # 2 players
        self.assertTrue(all(g["players"] == 2 and not g["link"] for g in a.game_view()))
        a.act("left")
        a.act("left")  # link
        self.assertEqual([g["name"] for g in a.game_view()], ["Pokémon FireRed"])
        a.act("start")
        self.assertEqual(a.g_menu, 0)
        a.draw(c)
        a.act("back")
        self.assertIsNone(a.g_menu)
        a.act("back")
        self.assertEqual(a.screen, "main")

    def test_players_choice_and_hide(self):
        a = self.app()
        g = a.game_view()[0]
        a.act("start")  # Ajustes, on Jogadores
        a.act("right")  # automatic -> 1
        self.assertEqual((g["players"], g["source"]), (1, "voce"))
        self.assertNotIn(g, a.game_view())  # one player: off the list
        a.act("back")
        g2 = a.game_view()[0]
        a.act("start")
        a.act("down")  # Aparece na lista: Sim
        a.act("ok")
        self.assertTrue(g2["hidden"])
        self.assertNotIn(g2, a.game_view())
        self.assertIsNone(a.g_menu)  # it left the list: the panel closes

    def test_start_panel_holds_settings_only_in_two_groups(self):
        a = self.app()
        g = a.game_view()[0]
        groups = a.game_option_groups(g)
        self.assertEqual([h for h, _ in groups], ["Este jogo", "Lista de jogos", "Som"])
        keys = [k for k, _l, _v in a.game_options(g)]
        self.assertEqual(keys, ["players", "hide", "pause", "sys", "all", "rescan", "music", "opening"])   # playing is A, never here
        self.assertEqual([k for k, _l, _v in a.game_options(None)], ["sys", "all", "rescan", "music", "opening"])
        a.act("x")      # X (blue) opens Ajustes
        self.assertEqual(a.g_menu, 0)
        a.draw(Canvas(menu.W, menu.H))
        a.act("x")      # X again closes it
        self.assertIsNone(a.g_menu)

    def test_link_games_without_a_cable_offer_each_on_their_own_console(self):
        # GBA Pokémon FireRed: the wireless adapter (gpSP), each with its own save, tested 25/12
        a = self.app()
        a.act("left")  # Outro console
        g = a.game_view()[0]
        self.assertTrue(g["link"])
        a.act("ok")
        self.assertEqual(a.screen, "gplay")
        cards = menu.gamemenu.play_cards(g)
        self.assertEqual([c["key"] for c in cards], ["solo", "cable"])
        self.assertEqual(cards[1]["title"], "Adaptador sem fio")
        a.draw(Canvas(menu.W, menu.H))
        a.gp_sel = 1
        with mock.patch.object(a, "friends_store", return_value=None):
            a.act("ok")       # no friends: a hint, stays on the list
        self.assertEqual(a.screen, "games")
        a.act("ok")
        a.gp_sel = 1
        a.act("ok")           # the demo has friends: choose who to call
        self.assertEqual((a.screen, a.f_link[0]), ("flink", g))

    def test_play_in_demo_only_warns(self):
        a = self.app()
        a.act("ok")                       # how to play (a game for 2)
        self.assertEqual(a.screen, "gplay")
        a.gp_sel = 0                      # Jogar sozinho
        self.assertTrue(a.act("ok"))
        self.assertIsNone(a.launch)

    def test_play_on_archr_opens_the_lobby_then_the_host_starts(self):
        a = self.app()
        a.demo = False
        a.ctl.lobby.return_value = None
        a.st.update(running=True, room_on=True)
        with mock.patch.object(menu.library, "can_launch", return_value=True):
            # 2P with the room open: the lobby, not the game yet
            self.assertFalse(a.try_launch(a.game_view()[0]))
        self.assertIsNone(a.launch)
        self.assertEqual(a.g_wait.game["name"], "Contra")
        a.draw(Canvas(menu.W, menu.H))
        self.assertTrue(a.act("ok"))      # alone: A does nothing
        self.assertIsNone(a.launch)
        a.act("back")
        self.assertIsNone(a.g_wait)
        self.assertEqual(a.screen, "games")
        with mock.patch.object(menu.library, "can_launch", return_value=True):
            a.try_launch(a.game_view()[0])
            a.g_wait.seated = 2           # a guest took P2
            self.assertFalse(a.act("ok"))
        self.assertEqual(a.launch["name"], "Contra")

    def test_play_with_the_room_closed_opens_the_game_at_once(self):
        a = self.app()
        a.demo = False
        a.st.update(running=True, room_on=False)
        with mock.patch.object(menu.library, "can_launch", return_value=True):
            a.act("ok")                   # how to play: Jogar sozinho opens it at once
            a.gp_sel = 0
            self.assertFalse(a.act("ok"))
        self.assertEqual(a.launch["name"], "Contra")

    def test_main_menu_lists_the_games_entry(self):
        a = menu.MenuApp(controller(), demo=True)
        keys = [k for k, _, _ in a.items()]
        self.assertEqual(keys[1:4], ["msgs", "join", "games"])
        self.assertEqual(a.items()[3][2], "7 jogos")
        a.sel = 3
        with mock.patch.object(a, "scan_games") as scan:
            a.act("ok")
        self.assertEqual(a.screen, "games")
        scan.assert_called_once()


class TestJogarJunto(unittest.TestCase):
    def app(self):
        a = menu.MenuApp(controller(), demo=True)
        a.friends_store()  # the demo friends (a temporary file), before demo is turned off
        a.demo = False
        a.st.update(running=True, room_on=False)
        return a

    def test_three_cards_then_the_games_then_back(self):
        a = self.app()
        a.screen = "together"
        c = Canvas(menu.W, menu.H)
        a.draw(c)
        a.act("down")
        self.assertEqual(a.j_sel, 1)
        a.draw(c)
        with mock.patch.object(a, "scan_games"):
            a.act("ok")
        self.assertEqual((a.screen, a.j_mode), ("games", "link"))
        a.act("back")
        self.assertEqual(a.screen, "together")
        a.act("back")
        self.assertEqual((a.screen, a.j_mode), ("main", None))

    def test_a_on_a_game_asks_how_to_play(self):
        a = self.app()
        a.screen = "games"
        g = a.game_view()[0]
        c = Canvas(menu.W, menu.H)
        a.act("ok")
        self.assertEqual((a.screen, a.gp_game), ("gplay", g))
        a.draw(c)
        a.gp_sel = 1                                  # NES: each one on their own console
        a.act("ok")
        self.assertEqual((a.screen, a.f_link[0]), ("flink", g))
        a.act("back")
        a.act("ok")
        a.gp_sel = 2                                  # Chamar amigos: the friends list
        a.act("ok")
        self.assertEqual((a.screen, a.j_game), ("jpick", g))
        a.act("back")
        a.act("ok")
        a.gp_sel = 4                                  # Alguém do seu lado: lobby + a code

        def host():
            a.q_code = "ABCDEF"
            return True, ""
        with mock.patch.object(a, "cloud", return_value=object()), \
                mock.patch.object(a, "_quick_host", side_effect=host):
            a.act("ok")
            wait_for(lambda: not a.share.get("busy"))
        self.assertEqual((a.screen, a.share), ("share", {"kind": "code"}))
        self.assertEqual(a.q_code, "ABCDEF")
        self.assertIs(a.g_wait.game, g)
        a.draw(c)
        a.act("back")
        self.assertEqual(a.screen, "games")           # back to the lobby
        a.act("y")                                    # Chamar mais gente
        self.assertEqual(a.screen, "lmore")
        a.draw(c)
        a.lm_sel = 0
        a.act("ok")
        self.assertEqual(a.screen, "jpick")
        rows = a.online_friends()
        a.act("ok")                                   # mark the first friend
        with mock.patch.object(a, "_invite_friend"):
            a.act("y")
        self.assertIs(a.g_wait.game, g)               # the same lobby, one more invited
        self.assertEqual([i["fid"] for i in a.g_wait.invited], [rows[0][0]])

    def test_one_player_game_opens_at_once(self):
        a = self.app()
        g = dict(a.game_view()[0], players=1)
        with mock.patch.object(menu.library, "can_launch", return_value=True):
            self.assertFalse(a.open_play(g))
        self.assertIs(a.launch, g)

    def test_join_a_match(self):
        a = self.app()
        a.sel = 2
        a.act("ok")
        self.assertEqual(a.screen, "join")
        a.draw(Canvas(menu.W, menu.H))
        a.jn_sel = 0
        a.act("ok")
        self.assertEqual((a.screen, a.f_mode), ("fedit", "match"))
        fr = a.friends_store()
        with fr.edit() as d:
            d["calls"] = {"a1b2c3d4e5f60718": {"nick": "Lucas", "t": 0}}
        self.assertEqual(a.invites_value(), "1")
        a.screen, a.jn_sel = "join", 1
        a.act("ok")
        self.assertEqual(a.screen, "jinv")
        a.draw(Canvas(menu.W, menu.H))
        with mock.patch.object(a, "decline_call") as no:
            a.act("y")
        no.assert_called_once_with("a1b2c3d4e5f60718")

    def test_no_invites_stays_on_join(self):
        a = self.app()
        a.screen, a.jn_sel = "join", 1
        a.act("ok")                                   # nothing to answer: a hint, no empty list
        self.assertEqual(a.screen, "join")
        self.assertIn("Nenhum convite", a.toast[0])
        a.draw(Canvas(menu.W, menu.H))

    def test_code_failure_shows_on_the_screen_and_a_tries_again(self):
        a = self.app()
        a.screen = "games"
        a.q_code = ""
        with mock.patch.object(a, "cloud", return_value=None):
            a._start_code()
            wait_for(lambda: not a.share.get("busy"))
        self.assertEqual(a.screen, "share")
        self.assertIn("não está configurado", a.share["error"])
        a.draw(Canvas(menu.W, menu.H))
        with mock.patch.object(a, "cloud", return_value=object()), \
                mock.patch.object(a, "_quick_host", side_effect=OSError("offline")):
            a.act("ok")                               # A: try again
            wait_for(lambda: not a.share.get("busy"))
        self.assertIn("internet", a.share["error"])
        with mock.patch.object(a, "cloud", return_value=object()), \
                mock.patch.object(a, "_quick_host", side_effect=ValueError("x")):
            a.act("ok")
            wait_for(lambda: not a.share.get("busy"))
        self.assertIn("Tente de novo", a.share["error"])   # never stuck on "gerando código…"
        a.act("back")
        self.assertEqual(a.screen, "games")

    def test_room_link_without_tailscale_points_to_the_room_page(self):
        a = self.app()
        a.screen = "games"
        a.funnel_st = {"state": "missing"}
        with mock.patch.object(a, "check_funnel"):
            a._room_link(a.game_view()[0])
            self.assertEqual((a.screen, a.share.get("fix")), ("share", "qr"))
            a.draw(Canvas(menu.W, menu.H))
            a.act("ok")                               # A: the room page, to connect
        self.assertEqual((a.screen, a.qr_page), ("qr", len(a.qr_pages()) - 1))

    def test_room_link_error_goes_back_to_the_games_not_home(self):
        a = self.app()
        a.screen = "games"
        a.funnel_st = None
        with mock.patch.object(a, "funnel", return_value=None):
            a._room_link(a.game_view()[0])
            wait_for(lambda: not a.share.get("busy"))
        self.assertIn("desligada", a.share["error"])
        a.act("back")
        self.assertEqual(a.screen, "games")
        self.assertIsNone(a.g_wait)

    def test_leaving_while_the_room_turns_on_opens_no_lobby(self):
        a = self.app()
        a.screen = "games"
        a.funnel_st = None
        go = threading.Event()
        f = mock.Mock()
        f.status.side_effect = lambda: (go.wait(5), {"on": True})[1]
        a.ctl.room_invite.return_value = {"ok": True, "url": "https://x.ts.net/#sala=a", "pin": "1234"}
        with mock.patch.object(a, "funnel", return_value=f):
            a._room_link(a.game_view()[0])
            a.act("back")                             # B while "Ligando a Sala…"
            self.assertEqual(a.screen, "games")
            sh = a.share
            go.set()
            wait_for(lambda: not sh.get("busy"))
        self.assertIsNone(a.g_wait)

    def test_y_enters_a_code(self):
        a = self.app()
        a.screen = "together"
        a.act("y")
        self.assertEqual((a.screen, a.f_mode), ("fedit", "match"))

    def test_link_needs_the_room_and_code_opens_the_lobby(self):
        a = self.app()
        g = {"name": "Contra", "system": "nes", "players": 2}
        a.j_mode = "link"
        with mock.patch.object(a, "open_lobby") as lob:
            self.assertFalse(a.try_launch(g))
            lob.assert_not_called()  # the room is off: the link has nowhere to go
            a.st["room_on"] = True
            self.assertFalse(a.try_launch(g))
            lob.assert_called_once_with(g, 2)
        a.j_mode = "code"
        with mock.patch.object(a, "open_lobby") as lob, mock.patch.object(a, "_start_code") as code:
            self.assertFalse(a.try_launch(g))
            lob.assert_called_once()
            code.assert_called_once()   # the code on its own screen
        with mock.patch.object(a, "open_lobby") as lob:
            self.assertFalse(a.try_launch(dict(g, players=1)))
            lob.assert_not_called()

    def test_friends_marked_get_called_and_hold_a_seat(self):
        a = self.app()
        g = {"name": "Bomberman", "system": "snes", "players": 4}
        a.j_mode = "friends"
        with mock.patch.object(menu.threading, "Thread"):
            self.assertFalse(a.try_launch(g))
        self.assertEqual(a.screen, "jpick")
        rows = a.online_friends()
        self.assertTrue(rows)
        a.act("y")  # nobody marked
        self.assertEqual(a.screen, "jpick")
        a.act("ok")
        self.assertEqual(a.j_marks, {rows[0][0]})
        with mock.patch.object(a, "ctl"), mock.patch.object(menu.threading, "Thread") as th:
            a.act("y")
        self.assertEqual(a.screen, "games")
        self.assertEqual([i["nick"] for i in a.g_wait.invited], [rows[0][1]])
        self.assertEqual(a.g_wait.invite_seats(), {2: a.g_wait.invited[0]})
        self.assertTrue(any(c[1].get("target") == a._invite_friend for c in th.call_args_list))
        c = Canvas(menu.W, menu.H)
        a.g_wait.draw(c, menu.draw_hint, menu.draw_button, menu.text_mid)
        # the friend answers no: the seat is free again
        fid = rows[0][0]
        with mock.patch.object(a.friends_store(), "reload",
                               return_value={"replies": {fid: {"ok": False, "t": a.g_wait.invited[0]["t"]}}}):
            a.invite_tick()
        self.assertEqual(a.g_wait.invited, [])


class TestTelegramRow(unittest.TestCase):
    def test_row_link_screen_and_off(self):
        a = menu.MenuApp(controller(), demo=True)
        a.friends_store()
        cl = mock.Mock()
        cl.tg_link.return_value = "https://t.me/sb_bot?start=abc"
        a.cloud = lambda: cl
        a.tab = [n for n, _k in menu.TABS].index("Amigos")
        keys = [k for k, *_ in a.items()]
        a.sel = keys.index("f_me")                               # Amigos > you: nickname, presence, Telegram
        a.act("ok")
        self.assertEqual(a.screen, "fme")
        a.act("ok")
        self.assertEqual(a.screen, "fopts")
        self.assertEqual([r[0] for r in a.fopts_rows()], ["f_pic", "f_nick", "f_code", "f_show"])  # no bot: no Telegram row
        a.f_tg = (True, False)
        self.assertEqual([r[0] for r in a.fopts_rows()], ["f_pic", "f_nick", "f_code", "f_show", "f_tg"])
        a.run_bg = lambda fn, done_msg=None: fn()
        a.o_sel = 4
        a.act("ok")
        self.assertEqual((a.screen, a.tg_url), ("tglink", "https://t.me/sb_bot?start=abc"))
        a.draw(Canvas(menu.W, menu.H))
        a.act("back")
        self.assertEqual(a.screen, "main")
        a.f_tg = (True, True)
        a.screen, a.o_sel = "fopts", 4   # picture, nick, code, show, Telegram
        a.act("ok")
        cl.tg_off.assert_called_once()
        self.assertEqual(a.f_tg, (True, False))


def controller():
    c = mock.Mock()
    c.status.return_value = menu.MenuApp._demo_status()
    return c


if __name__ == "__main__":
    unittest.main()


class VisitFriendsTest(unittest.TestCase):
    """Animal Crossing: its shortcut opens 0.6.5, "Visitar ilha dos amigos" the 0.7.5 copy."""

    def test_a_asks_solo_or_visit_and_visit_opens_the_other_launcher(self):
        with tempfile.TemporaryDirectory() as d:
            sh = Path(d) / "Animal croising.sh"
            sh.write_text("#!/bin/bash\n")
            visit = Path(d) / ".pocket-native" / "visitar" / "Animal croising.sh"
            visit.parent.mkdir(parents=True)
            visit.write_text("#!/bin/bash\n")
            g = {"path": str(sh), "system": "ports", "name": "Animal croising", "players": 1}
            from screenbridge.console_ui import gamemenu
            self.assertEqual([c["key"] for c in gamemenu.play_cards(g)], ["solo", "visit"])
            a = menu.MenuApp(controller(), demo=True)
            a.demo = False
            a.open_play(g)
            self.assertEqual(a.screen, "gplay")
            a.draw(Canvas(menu.W, menu.H))
            a.gp_sel = 1
            with mock.patch.object(menu.library, "can_launch", return_value=True):
                self.assertFalse(a.act("ok"))
            self.assertEqual(a.launch["path"], str(visit))
            sh2 = Path(d) / "Cuphead.sh"
            sh2.write_text("#!/bin/bash\n")
            self.assertEqual(gamemenu.visit_path({"path": str(sh2)}), "")


class WirelessPortsTest(unittest.TestCase):
    def test_a_3ds_port_with_wireless_is_listed_for_two(self):
        with tempfile.TemporaryDirectory() as d:
            ports = Path(d) / "ports"
            ports.mkdir()
            (ports / "Pokemon Y.sh").write_text("#!/bin/bash\n# ScreenBridge Melhorias: Pocket Native 0.7.5 com modo sem fio\nexec x\n")
            (ports / "Solo.sh").write_text("#!/bin/bash\nexec y\n")
            (ports / "Animal.sh").write_text("#!/bin/bash\nexec z\n")
            (ports / ".pocket-native" / "visitar").mkdir(parents=True)
            (ports / ".pocket-native" / "visitar" / "Animal.sh").write_text("#!/bin/bash\n")
            games = L.scan(roots=(d,), db={}, extra={}, overrides={}, extensions={})
            by = {g["name"]: g for g in games}
            self.assertEqual(by["Pokemon Y"]["players"], 2)
            self.assertTrue(by["Pokemon Y"]["link"])
            self.assertEqual(by["Solo"]["players"], 0)
            self.assertEqual([g["name"] for g in L.multiplayer(games)], ["Animal", "Pokemon Y"])
