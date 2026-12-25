"""The lobby of her design (v4): colours and tags by how each person plays."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))

from screenbridge.console_ui import lobby  # noqa: E402


class LobbyDesignTest(unittest.TestCase):
    def test_tags(self):
        self.assertEqual(lobby.tag_text("host", True, "Mari"), "no seu console")
        self.assertEqual(lobby.tag_text("host", False, "Mari"), "no console de Mari")
        self.assertEqual(lobby.tag_text("own", True, "Mari"), "cada um no seu console")
        self.assertEqual(lobby.tag_text("video", True, "Mari"), "vendo a sua tela")
        self.assertEqual(lobby.tag_text("video", False, "Mari"), "vendo a tela de Mari")
        self.assertEqual(lobby.tag_text("web", True, "Mari"), "no celular")
        self.assertEqual(lobby.tag_text("wait", True, "Mari"), "esperando alguém")

    def test_short_tags_fit_four_seats(self):
        from screenbridge.console_ui.render import font
        w = lobby.seat_box(4, 1)[2] - 6
        for t in ("cada um no seu console", "vendo a tela de Mariana", "no console de Mariana"):
            self.assertLessEqual(font(14).width(lobby.short_tag(t)) + 14, w, t)

    def test_colours(self):
        self.assertEqual(lobby.ring_of("host"), (236, 72, 153))   # pink
        self.assertEqual(lobby.ring_of("own"), (34, 197, 94))     # green
        self.assertEqual(lobby.ring_of("video"), (234, 179, 8))   # yellow
        self.assertEqual(lobby.ring_of("web"), (59, 130, 246))    # blue

    def test_short_game(self):
        self.assertEqual(lobby.short_game("Pokemon - Red Version (USA, Europe)"), "Red Version")
        self.assertEqual(lobby.short_game("Tetris (World)"), "Tetris")

    def test_video_note(self):
        self.assertIn("port", lobby.video_note("Mari", "ports"))
        self.assertNotIn("port", lobby.video_note("Mari", "snes"))

    def test_cable_lobby_only_for_game_boy_link(self):
        pal = dict.fromkeys(("BG", "PANEL", "LINE", "TEXT", "MUTED", "ACCENT", "OK", "BAD"), (0, 0, 0))
        av = lobby.Avatars(lambda cid: None)
        gb = lobby.Lobby({"name": "Red", "system": "gb", "link": True}, 2, 2, {"nick": "Mari"}, av, pal)
        snes = lobby.Lobby({"name": "Bomberman", "system": "snes"}, 2, 4, {"nick": "Mari"}, av, pal)
        self.assertTrue(gb.cable)
        self.assertFalse(snes.cable)

    def test_wider_cards_with_fewer_seats(self):
        self.assertGreater(lobby.seat_box(2, 1)[2], lobby.seat_box(4, 1)[2])
        x, _y, w, _h = lobby.seat_box(4, 4)
        self.assertLessEqual(x + w, 640 - 16)


if __name__ == "__main__":
    unittest.main()
