"""Small synthetic fixtures only. No game files or network required."""
import math
import struct
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "enthusia/tools"))
from aerodinamica import aero, carga, gt4r, resistencia
from amortiguadores import escala_enthusia, fuerza
from enthusia_bin import reloc_sections
from mallas import tiras


class FormatTests(unittest.TestCase):
    def test_aero_reference_speed(self):
        v = bytearray(0x1E8)
        struct.pack_into("<ff", v, 0x08, 1.8, 1.2)
        struct.pack_into("<f", v, 0x20, 0.5)
        struct.pack_into("<f", v, 0x30, 100.0)
        a = aero(bytes(v))
        self.assertAlmostEqual(a["cda"], 0.32 * 0.75 * 1.8 * 1.2)
        self.assertAlmostEqual(carga(a, 200), 100.0)
        self.assertAlmostEqual(carga(a, 100), 25.0)
        drag = 0.5 * 1.225 * a["cda"] * (200 / 3.6) ** 2 + 100 * 9.806649208068848 / 18
        self.assertAlmostEqual(resistencia(a, 200), drag, places=6)
        self.assertLess(resistencia(a, 200, rebufo=1.0), drag)

    def test_aero_gt4r_downforce_matches(self):
        v = bytearray(0x1E8)
        struct.pack_into("<ff", v, 0x08, 1.9, 1.1)
        struct.pack_into("<f", v, 0x20, 0.55)
        struct.pack_into("<f", v, 0x30, 500.0)
        cd, area, rm = gt4r(bytes(v), bytes([0] * 0x0D + [30, 60, 50, 40, 90, 70] + [0] * 0x10))
        newtons = 0.5 * 1.2 * area * (rm[0x0F] + rm[0x12]) / 100 * (200 / 3.6) ** 2
        self.assertAlmostEqual(newtons / 9.806649208068848, 500, delta=5)
        self.assertLessEqual(rm[0x0D], rm[0x0F])
        self.assertGreaterEqual(rm[0x0E], rm[0x0F])
        self.assertTrue(0.32 < cd < 0.36)

    def test_nested_offsets_are_absolute(self):
        blob = b"prefix" + struct.pack("<5I", 0x1000FC87, 0, 1, 20, 2) + b"ab"
        self.assertEqual(reloc_sections(blob, 6), [(26, 2)])

    def test_section_must_fit_nested_container(self):
        blob = struct.pack("<5I", 0x1000FC87, 0, 1, 20, 2) + b"ab"
        with self.assertRaises(ValueError):
            reloc_sections(blob, size=21)

    def test_separate_vif_strips(self):
        block = struct.pack("<I4H", 0x6D01C000, 0x8001, 2, 3, 0)
        data = block + struct.pack("<I", 0x17000000) + block
        strips = list(tiras(data, 0, len(data)))
        self.assertEqual(len(strips), 2)
        for strip in strips:
            np.testing.assert_array_equal(strip, [[0x8001, 2, 3, 0]])

    def test_truncated_vif(self):
        with self.assertRaises(ValueError):
            list(tiras(struct.pack("<I", 0x6D01C000), 0, 4))

    def test_damper_breakpoints(self):
        self.assertAlmostEqual(fuerza(0.08, True), 0.030)
        self.assertAlmostEqual(fuerza(0.095, False), 0.009)
        self.assertAlmostEqual(fuerza(0.035, True), 0.00328125)

    def test_frequency_and_fallback(self):
        record = bytearray(488)
        for offset, value in [(0, 1130), (0x20, 0.5), (0x64, 1.5)]:
            struct.pack_into("<f", record, offset, value)
        for axle, hz in enumerate([1.5, 1.4]):
            expected = math.sqrt(2) * 2 * math.pi * hz * 300 * 9.80665
            self.assertAlmostEqual(escala_enthusia(record, axle), expected)
