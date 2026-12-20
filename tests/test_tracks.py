"""Synthetic track renderer regression tests."""
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "enthusia/tools"))
from autumn_hill import G
from escenario import estado_gs
from texturas_bg import _aplicar_tcd_paleta


class TrackTests(unittest.TestCase):
    def test_texture_alpha_per_draw(self):
        image = (8, 8, bytes(8 * 8 * 4))
        bank = G.tex1_set([image, image], tccs=[0, 1])
        for i in range(2):
            tex0, = struct.unpack_from("<Q", bank, 0x30 + 40 * i)
            self.assertEqual((tex0 >> 34) & 1, i)

    def test_rgb_only_preserves_destination_alpha(self):
        rgb = estado_gs(0, 0x053001)
        fb = estado_gs(0, 0x051001)
        self.assertIn(b"\x1a\x1c\x05\x00", rgb)
        self.assertTrue(rgb.endswith(b"\x25\x24\x00\x00\x00\xff"))
        self.assertTrue(fb.endswith(b"\x25\x24\x00\x00\x00\x00"))

    def test_tone_curve_skips_flagged_palette_entries(self):
        palette = bytes([128, 128, 128, 128, 128, 128, 128, 129])
        curves = struct.pack("<6f8x", 0, 0, 1, 1, 2, 1) * 4
        result = _aplicar_tcd_paleta(palette, curves)
        self.assertLess(result[0], 128)
        self.assertEqual(result[3:], palette[3:])
