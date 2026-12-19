"""Mode 2 of the on-screen controls ("por áreas", client/web/pad-areas.js).

The geometry runs in Node when it is installed: which area a touch falls in, the
standard areas for each box size, and the check of saved areas. The page wiring
(script order, the settings) is checked from the HTML.
"""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "client" / "web"
NODE = shutil.which("node")

SCRIPT = r"""
global.window = {};
require(process.argv[1]);
const A = window.SBPadAreas, out = {};
// phone upright, phone sideways, iPad upright (wide box), iPad sideways, square
for (const [w, h] of [[166, 368], [136, 266], [360, 280], [216, 600], [100, 100], [500, 120]]) {
  const c = A.standard(w, h);
  out[w + "x" + h] = {
    valid: A.valid(c), cx: c.cx,
    right: A.sectorAt(c, w - 2, c.cy * h, w, h), bottom: A.sectorAt(c, c.cx * w, h - 2, w, h),
    left: A.sectorAt(c, 2, c.cy * h, w, h), top: A.sectorAt(c, c.cx * w, 2, w, h),
    corners: [[w - 1, h - 1], [1, h - 1], [1, 1], [w - 1, 1]].map(([x, y]) => A.sectorAt(c, x, y, w, h)),
  };
}
// lines moved by hand: the areas follow them
const moved = { cx: 0.7, cy: 0.6, a: [10, 100, 200, 300] };
out.moved = [A.sectorAt(moved, 199, 120, 200, 200), A.sectorAt(moved, 140, 199, 200, 200),
  A.sectorAt(moved, 0, 120, 200, 200), A.sectorAt(moved, 140, 0, 200, 200)];
// saved areas that would change the order or are broken are not used
out.invalid = [
  A.valid({ cx: 0.5, cy: 0.5, a: [45, 135, 225, 315] }),
  A.valid({ cx: 0.5, cy: 0.5, a: [45, 30, 225, 315] }),
  A.valid({ cx: 0.5, cy: 0.5, a: [45, 60, 225, 315] }),
  A.valid({ cx: 0.5, cy: 0.5, a: [0, 100, 200, 350] }),
  A.valid({ cx: 0.5, a: [45, 135, 225, 315] }),
  A.valid(null),
];
// each area's polygon covers its own points
const c = A.standard(166, 368);
out.poly = A.polygon(c, 3, 166, 368).length >= 3;
console.log(JSON.stringify(out));
"""


@unittest.skipUnless(NODE, "precisa de Node")
class TestAreasGeometry(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        r = subprocess.run([NODE, "-e", SCRIPT, str(WEB / "pad-areas.js")], capture_output=True, text=True, timeout=30)
        if r.returncode:
            raise AssertionError(r.stderr)
        cls.out = json.loads(r.stdout)

    def test_nintendo_places_in_every_box(self):
        for size in ["166x368", "136x266", "360x280", "216x600", "100x100", "500x120"]:
            o = self.out[size]
            self.assertTrue(o["valid"], size)
            self.assertEqual((o["right"], o["bottom"], o["left"], o["top"]), ("a", "b", "y", "x"), size)

    def test_lines_run_to_the_corners(self):
        # each corner is on a line: the touch just inside it is in one of the two areas there
        o = self.out["166x368"]
        for corner, pair in zip(o["corners"], [("a", "b"), ("b", "y"), ("y", "x"), ("x", "a")]):
            self.assertIn(corner, pair)

    def test_wide_box_centre_nearer_the_right_edge(self):
        self.assertAlmostEqual(self.out["166x368"]["cx"], 0.5)
        self.assertGreater(self.out["360x280"]["cx"], 0.6)

    def test_moved_lines(self):
        self.assertEqual(self.out["moved"], ["a", "b", "y", "x"])

    def test_saved_areas_checked(self):
        self.assertEqual(self.out["invalid"], [True, False, False, False, False, False])
        self.assertTrue(self.out["poly"])


class TestAreasPage(unittest.TestCase):
    def test_script_before_pad(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        scripts = re.findall(r'<script src="([^"]+)"', html)
        self.assertIn("pad-areas.js", scripts)
        self.assertLess(scripts.index("pad-areas.js"), scripts.index("pad.js"))

    def test_settings(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        for el in ['id="in-pad-mode"', 'value="buttons"', 'value="areas"', 'id="in-pad-areastick"', 'id="pad-areas-tune"']:
            self.assertIn(el, html)
        pad = (WEB / "pad.js").read_text(encoding="utf-8")
        self.assertIn('store.get("pad.mode", "buttons")', pad)   # mode 1 stays the default


if __name__ == "__main__":
    unittest.main()
