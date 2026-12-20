"""Small synthetic fixtures only. No game files or network required."""
import math
import struct
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "enthusia/tools"))
from amortiguadores import escala_enthusia, fuerza
from enthusia_bin import reloc_sections
from mallas import tiras


class FormatTests(unittest.TestCase):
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
