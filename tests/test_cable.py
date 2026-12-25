"""The real link cable for Game Boy / Color: each console its own game and save, Gambatte's
network link (ArchR's setsettings.sh sets it up from --core=gambatte and the netplay mode)."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge import friends, netplay  # noqa: E402
from screenbridge.console_ui import gamemenu  # noqa: E402


class CableTest(unittest.TestCase):
    def test_args(self):
        self.assertEqual(netplay.cable_host_args("Mari"), ["--core=gambatte", "--host", "--port=56399", "--nick=Mari"])
        self.assertEqual(netplay.cable_client_args("192.168.137.50", "Luan"),
                         ["--core=gambatte", "--connect=192.168.137.50", "--port=56399", "--nick=Luan"])
        self.assertEqual(netplay.CABLE_PORT, 56400)
        self.assertTrue(netplay.cable_ok("gbc"))
        self.assertFalse(netplay.cable_ok("gba"))

    def test_partner_versions(self):
        games = [{"system": "gb", "name": "Pokemon - Blue Version (USA, Europe)", "path": "/b"},
                 {"system": "nes", "name": "Pokemon - Red Version", "path": "/x"},
                 {"system": "gbc", "name": "Bomberman Max - Blue Champion (USA)", "path": "/m"}]
        sha = lambda p: "s" + p  # noqa: E731
        self.assertEqual(friends.cable_partner({"system": "gb", "name": "Pokemon - Red Version (USA)", "sha256": "zz"},
                                               games, sha), ("partner", games[0]))
        self.assertEqual(friends.cable_partner({"system": "gbc", "name": "Bomberman Max - Red Challenger (USA)"},
                                               games, sha)[0], "partner")
        self.assertEqual(friends.cable_partner({"system": "gb", "name": "Tetris"}, games, sha), ("missing", None))
        self.assertEqual(friends.cable_partner({"system": "gb", "name": "x", "sha256": "s/b"}, games, sha)[0], "same")

    def test_gba_wireless_adapter_for_pokemon(self):
        fr = "Pokemon - FireRed Version (USA)"
        self.assertTrue(netplay.cable_ok("gba", fr))
        self.assertTrue(netplay.wireless_ok("gba", "Pokemon - Emerald Version (USA, Europe)"))
        self.assertFalse(netplay.cable_ok("gba", "Advance Wars 2 - Black Hole Rising (USA)"))
        self.assertFalse(netplay.wireless_ok("gb", "Pokemon - Red Version (USA)"))
        self.assertEqual(netplay.cable_host_args("Mari", system="gba", name=fr),
                         ["--core=gpsp", "--host", "--port=55435", "--nick=Mari"])
        self.assertEqual(netplay.cable_client_args("192.168.137.50", "Luan", system="gba", name=fr),
                         ["--core=gpsp", "--connect=192.168.137.50", "--port=55435", "--nick=Luan"])
        self.assertEqual(netplay.cable_port("gba", fr), netplay.PORT)
        self.assertEqual(netplay.cable_port("gbc"), netplay.CABLE_PORT)
        games = [{"system": "gb", "name": "Pokemon - Blue Version (USA, Europe)", "path": "/b"},
                 {"system": "gba", "name": "Pokemon - LeafGreen Version (USA)", "path": "/lg"}]
        sha = lambda p: "s" + p  # noqa: E731
        # FireRed pairs with LeafGreen (GBA), never with Blue (Game Boy), and back
        self.assertEqual(friends.cable_partner({"system": "gba", "name": fr}, games, sha), ("partner", games[1]))
        self.assertEqual(friends.cable_partner({"system": "gb", "name": "Pokemon - Red Version"}, games, sha),
                         ("partner", games[0]))
        cards = [c["key"] for c in gamemenu.play_cards({"system": "gba", "name": fr, "players": 1, "link": True})]
        self.assertEqual(cards, ["solo", "cable"])
        self.assertEqual(gamemenu.play_cards({"system": "gba", "name": fr, "players": 1})[1]["title"],
                         "Adaptador sem fio")

    def test_gambatte_keys_go_again_when_the_file_was_not_there(self):
        d = tempfile.mkdtemp()
        opt, note = os.path.join(d, "Gambatte.opt"), os.path.join(d, "note.json")
        keep = {opt: ("gambatte_gb_link_mode", "gambatte_gb_link_network_port")}
        netplay.note_settings(keep, note)
        with open(opt, "w") as f:   # what setsettings.sh writes for the run
            f.write('gambatte_palette = "x"\ngambatte_gb_link_mode = "Network Server"\n'
                    'gambatte_gb_link_network_port = "55436"\n')
        netplay.restore_settings(note)
        with open(opt) as f:
            self.assertEqual(f.read().strip(), 'gambatte_palette = "x"')
        self.assertIn(netplay.GAMBATTE_OPT, netplay.KEEP)

    def test_cards(self):
        gb = gamemenu.play_cards({"link": True, "system": "gb"})
        gba = gamemenu.play_cards({"link": True, "system": "gba"})
        # her order: Jogar sozinho, Cabo link, Chamar amigos, Sala por link, Alguém do seu lado
        self.assertEqual([c["key"] for c in gb], ["solo", "cable", "friends", "link", "code"])
        self.assertEqual(gb[1]["chip"], "amigo com o próprio save")
        self.assertIn("próprio jogo", gb[1]["text"])
        # GBA, SNES...: each one on their own console (netplay, tested 25/12), second
        self.assertEqual([c["key"] for c in gba], ["solo", "cable", "friends", "link", "code"])
        self.assertEqual(gba[1]["title"], "Cada um no seu console")
        self.assertEqual([c["key"] for c in gamemenu.play_cards({"system": "snes"})],
                         ["solo", "cable", "friends", "link", "code"])
        # heavy systems: no netplay card
        self.assertEqual([c["key"] for c in gamemenu.play_cards({"system": "n64"})],
                         ["solo", "friends", "link", "code"])

    def test_cards_say_what_the_friend_gets(self):
        port = gamemenu.play_cards({"system": "ports", "players": 2})
        emu = gamemenu.play_cards({"system": "snes", "players": 2})
        self.assertEqual(port[1]["chip"], "vendo a sua tela")
        self.assertEqual(emu[1]["chip"], "amigo com o mesmo jogo")
        self.assertIn("vendo a sua tela", emu[2]["text"])

    def test_gba_netplay_uses_mgba_on_both(self):
        self.assertIn("--core=mgba", netplay.host_args("Mari", system="gba"))
        self.assertIn("--core=mgba", netplay.client_args("192.168.137.50", "Luan", system="gba"))
        self.assertFalse(any(a.startswith("--core") for a in netplay.host_args("Mari", system="snes")))
        self.assertEqual(netplay.SAME_OPTS["gba"][1], {"mgba_use_bios": "OFF"})
        self.assertEqual([c["key"] for c in gamemenu.play_cards({"system": "snes", "players": 1})], ["solo"])


if __name__ == "__main__":
    unittest.main()


class MultitapTest(unittest.TestCase):
    def test_ps1_with_three_pads_gets_the_multitap_and_it_goes_back(self):
        self.assertTrue(netplay.multitap_needed("psx", 3))
        self.assertFalse(netplay.multitap_needed("psx", 2))
        self.assertFalse(netplay.multitap_needed("n64", 4))
        with tempfile.TemporaryDirectory() as d:
            opt = os.path.join(d, "PCSX-ReARMed", "PCSX-ReARMed.opt")
            note = os.path.join(d, "note.json")
            os.makedirs(os.path.dirname(opt))
            with open(opt, "w") as f:
                f.write('pcsx_rearmed_frameskip = "0"\npcsx_rearmed_multitap = "disabled"\n')
            netplay.note_settings({opt: ("pcsx_rearmed_multitap",)}, note=note)
            netplay.set_multitap(opt)
            self.assertIn('pcsx_rearmed_multitap = "port 1"', open(opt).read())
            netplay.restore_settings(note)
            self.assertEqual(open(opt).read(), 'pcsx_rearmed_frameskip = "0"\npcsx_rearmed_multitap = "disabled"\n')

    def test_each_system_gets_its_own_adapter(self):
        a = netplay.adapter_settings
        snes, gpgx = netplay.core_remap("Snes9x"), netplay.core_remap("Genesis Plus GX")
        self.assertEqual(snes, "/storage/remappings/Snes9x/Snes9x.rmp")
        self.assertEqual(a("snes", "Super Bomberman 4", 4), {snes: {"input_libretro_device_p2": "257"}})
        self.assertEqual(a("megadrive", "Mega Bomberman", 4), {gpgx: {"input_libretro_device_p1": "1537"}})
        self.assertEqual(a("genesis", "FIFA Soccer '95", 3),
                         {gpgx: {"input_libretro_device_p1": "1025", "input_libretro_device_p2": "1025"}})
        self.assertEqual(a("megadrive", "Madden NFL '92", 3)[gpgx]["input_libretro_device_p1"], "1537")
        self.assertEqual(a("nes", "Gauntlet II (USA).nes", 4), {netplay.NESTOPIA_OPT: {"nestopia_select_adapter": "ntsc"}})
        self.assertEqual(a("nes", "Bomberman II (Japan).nes", 3)[netplay.NESTOPIA_OPT]["nestopia_select_adapter"], "famicom")
        self.assertEqual(a("famicom", "Bomberman II (USA).zip", 3)[netplay.NESTOPIA_OPT]["nestopia_select_adapter"], "ntsc")
        self.assertEqual(a("nes", "089 Bomberman II.nes", 3), {})
        self.assertEqual(a("pcengine", "Bomberman '93", 5), {})
        self.assertEqual(a("snes", "Super Bomberman 4", 2), {})

    def test_a_remap_file_made_for_the_adapter_goes_after(self):
        with tempfile.TemporaryDirectory() as d:
            note = os.path.join(d, "note.json")
            old = netplay.REMAP_DIR
            netplay.REMAP_DIR = os.path.join(d, "remappings")
            try:
                rmp = netplay.core_remap("Snes9x")
                netplay.note_settings({rmp: ("input_libretro_device_p2",)}, note=note)
                netplay.set_opts({rmp: {"input_libretro_device_p2": "257"}})
                self.assertIn('input_libretro_device_p2 = "257"', open(rmp).read())
                with open(rmp, "a") as f:  # RetroArch writes the whole remap when the game ends
                    f.write('input_libretro_device_p1 = "1"\ninput_remap_port_p1 = "0"\n')
                netplay.restore_settings(note)
                self.assertFalse(os.path.exists(rmp))
                with open(rmp, "w") as f:  # the user's own remap: only our line goes
                    f.write('input_player1_btn_a = "8"\n')
                netplay.note_settings({rmp: ("input_libretro_device_p2",)}, note=note)
                netplay.set_opts({rmp: {"input_libretro_device_p2": "257"}})
                netplay.restore_settings(note)
                self.assertEqual(open(rmp).read(), 'input_player1_btn_a = "8"\n')
            finally:
                netplay.REMAP_DIR = old

    def test_set_adapter_writes_and_restore_takes_it_out(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "retroarch.cfg")
            note = os.path.join(d, "note.json")
            with open(cfg, "w") as f:
                f.write('video_driver = "gl"\ninput_libretro_device_p2 = "1"\n')
            want = {cfg: {"input_libretro_device_p2": "257"}}
            netplay.note_settings({cfg: ("input_libretro_device_p2",)}, note=note)
            netplay.set_opts(want)
            self.assertIn('input_libretro_device_p2 = "257"', open(cfg).read())
            netplay.restore_settings(note)
            self.assertEqual(open(cfg).read(), 'video_driver = "gl"\ninput_libretro_device_p2 = "1"\n')
