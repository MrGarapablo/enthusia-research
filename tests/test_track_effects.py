"""Synthetic regression tests for track material animation, sun, haze cards and surfaces."""
import math
import struct
import sys
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image
from scipy.spatial import cKDTree

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "enthusia/tools"))
import trazados
from autumn_hill import (ADOQUIN_MOJADO, ASFALTO, NIEVE, SECA_DE_MOJADA, TIERRA, _cortina_bruma, _luz_diurna_coches,
                         clase_superficie, sol_cep, tipo_textura)
from escenario import animaciones_material, scroll_uv
from marco_strada import _marcar_mojado
from moviles import objetos_moviles


def container(*sections):
    """Relocatable container with the 0x1000fc87 signature."""
    header = 12 + 8 * len(sections)
    table, body = b"", b""
    for s in sections:
        table += struct.pack("<II", header + len(body), len(s))
        body += s
    return struct.pack("<III", 0x1000FC87, 0, len(sections)) + table + body


def bg06_with_animations(records, materials=4):
    """Section 0 with a BG06 header, a material table and the animation list after it."""
    bg = 0x10
    pc = bytearray(bg + 0x20)
    struct.pack_into("<I", pc, 4, bg)
    struct.pack_into("<H", pc, bg + 18, materials)
    struct.pack_into("<I", pc, bg + 28, 0x20)
    pc += bytes(64 * materials)
    lista = bytearray(0x80)
    for k, (index, _kind, _reg) in enumerate(records):
        struct.pack_into("<H", lista, 2 * k, index)
    struct.pack_into("<H", lista, 0x7E, len(records))
    pc += lista
    for _index, kind, reg in records:
        rec = bytearray(0x80)
        struct.pack_into("<I", rec, 0, kind)
        for offset, fmt, values in reg:
            struct.pack_into(fmt, rec, offset, *values)
        pc += rec
    return bytes(pc)


class MaterialAnimationTests(unittest.TestCase):
    def test_records_follow_material_table(self):
        data = container(bg06_with_animations([
            (1, 2, [(0x28, "<2f", (0.0, 25 / 4096))]),        # UV scroll
            (3, 1, []),                                        # RGBA pulse
            (2, 3, [(0x28, "<2f", (-50 / 4096, 0.0))]),       # scroll and pulse
        ]))
        anims = animaciones_material(data)
        self.assertEqual({i: k for i, (k, _r) in anims.items()}, {1: 2, 3: 1, 2: 3})
        scroll = scroll_uv(data)
        self.assertEqual(set(scroll), {1, 2})
        self.assertAlmostEqual(scroll[1][1], 25 / 4096)
        self.assertEqual(scroll[1][0], 0.0)
        self.assertAlmostEqual(scroll[2][0], -50 / 4096)

    def test_invalid_list_is_ignored(self):
        data = container(bg06_with_animations([(9, 2, [])], materials=4))
        self.assertEqual(animaciones_material(data), {})


class SunTests(unittest.TestCase):
    def test_cep_angles(self):
        cep = bytearray(168)
        cep[4:8] = b"cep\0"
        struct.pack_into("<2f", cep, 0x48, 30.0, -150.0)
        data = container(b"\0" * 16, b"\0" * 16, bytes(cep))
        self.assertEqual(sol_cep(data), (30.0, -150.0))
        self.assertIsNone(sol_cep(container(b"\0" * 16)))

    def test_sun_disc_matches_car_light(self):
        env = bytearray(0x1000)
        _luz_diurna_coches(env, True, (30.0, 60.0))
        x, y, z = struct.unpack_from("<3f", env, 0xD0)
        e, az = map(math.radians, struct.unpack_from("<2f", env, 0x9DC))
        # GT4R SunParams::direction = (-sin az cos e, sin e, cos az cos e).
        disc = (-math.sin(az) * math.cos(e), math.sin(e), math.cos(az) * math.cos(e))
        for a, b in zip((x, y, z), disc):
            self.assertAlmostEqual(a, b, places=5)
        self.assertAlmostEqual(struct.unpack_from("<f", env, 0xAB8)[0], 0.0)


class HazeCardTests(unittest.TestCase):
    def setUp(self):
        self.axis = np.array([[0.0, z] for z in range(-50, 51, 5)], float)
        self.tangent = np.tile([0.0, 1.0], (len(self.axis), 1))
        self.tree = cKDTree(self.axis)

    def card(self, ramp):
        vertices = []
        for x in (-10.0, 0.0, 10.0):
            for y, alpha in ((0.0, 0), (2.5, 60), (5.0, 0)):
                z = y * 2 if ramp else 0.0
                vertices.append((None, (x, y, z), None, (128, 128, 128, alpha)))
        return vertices

    def test_vertical_card_across_road_is_dropped(self):
        self.assertTrue(_cortina_bruma(self.card(False), {"dw8": 0x44}, self.tree, self.axis, self.tangent))

    def test_sloped_road_blend_is_kept(self):
        self.assertFalse(_cortina_bruma(self.card(True), {"dw8": 0x44}, self.tree, self.axis, self.tangent))

    def test_other_blend_modes_are_kept(self):
        self.assertFalse(_cortina_bruma(self.card(False), {"dw8": 0x48}, self.tree, self.axis, self.tangent))


class SurfaceTests(unittest.TestCase):
    def test_texture_classes(self):
        self.assertEqual(tipo_textura(Image.new("RGB", (8, 8), (110, 80, 50))), TIERRA)
        self.assertEqual(tipo_textura(Image.new("RGB", (8, 8), (60, 60, 62))), ASFALTO)
        snow = Image.fromarray(np.tile(np.array([[170], [200]], np.uint8), (4, 8)).repeat(3).reshape(8, 8, 3))
        self.assertEqual(tipo_textura(snow), NIEVE)
        self.assertIsNone(tipo_textura(Image.new("RGB", (8, 8), (2, 2, 2))))

    def test_surface_index_classes(self):
        row = (0.8, 0.6, 0.0, 0.0, 1.0, 0.01, 0.68)
        self.assertEqual(clase_superficie(row, 0x16), NIEVE)
        self.assertEqual(clase_superficie(row, 0x14), ADOQUIN_MOJADO)
        self.assertEqual(clase_superficie(row, 0x0C), TIERRA)
        self.assertEqual(clase_superficie(None, -1), ASFALTO)
        self.assertEqual(SECA_DE_MOJADA[0x01], 0x00)

    def surface(self, strips, s, lateral):
        lines = {i: x for i, (x, _ranges) in enumerate(strips)}
        sections = [(0.0, [(i, i, ranges) for i, (_x, ranges) in enumerate(strips)])]
        with mock.patch.object(trazados, "bloque_csl", return_value=b""), \
                mock.patch.object(trazados, "franjas_superficie", return_value=sections), \
                mock.patch.object(trazados, "_perfil_clamp", side_effect=lambda _csl, a, _s: lines[a]):
            return trazados.SuperficieCSL(b"")(s, lateral)

    def test_forward_strip_starts_at_its_line(self):
        strips = [(8.0, [(0, 100, 9)]), (5.0, [(0, 100, 0)]), (-5.0, [])]
        self.assertEqual([self.surface(strips, 50, x) for x in (7.0, 0.0)], [9, 0])

    def test_reverse_strip_ends_at_its_line(self):
        strips = [(5.0, []), (-5.0, [(0, 100, 0)]), (-8.0, [(0, 100, 9)])]
        self.assertEqual([self.surface(strips, 50, x) for x in (0.0, -7.0)], [0, 9])

    def test_wet_flag_skips_tunnels(self):
        road = bytearray(0x80 + 24)
        struct.pack_into("<H", road, 0x48, 2)
        struct.pack_into("<I", road, 0x78, 0x80)
        road[0x80 + 12 + 7] = 0x08
        wet = _marcar_mojado(road)
        self.assertEqual((wet[0x87], wet[0x87 + 12]), (0x02, 0x08))


class MovingObjectTests(unittest.TestCase):
    def test_only_objects_with_speed_and_travel_move(self):
        bg, params = 0x20, 0x620
        pc = bytearray(params + 0x200)
        struct.pack_into("<II", pc, 4, bg, params)
        struct.pack_into("<I", pc, 0x10, params)
        struct.pack_into("<H", pc, bg + 0x10, 2)
        struct.pack_into("<HH", pc, bg + 0x18, 0, 2)
        for i in range(2):
            struct.pack_into("<I", pc, bg + 0x100 * i + 0x20, 0x300 + 0x40 * i)
        struct.pack_into("<I3f", pc, params + 0xB0, 0, 127.75, -50.0, 50.0)
        found = objetos_moviles(container(bytes(pc)))
        self.assertEqual(len(found), 1)
        self.assertEqual((found[0].inicio, found[0].fin), (-50.0, 50.0))


if __name__ == "__main__":
    unittest.main()
