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
import autumn_hill
import trazados
from autumn_hill import (ADOQUIN_MOJADO, ASFALTO, NIEVE, SECA_DE_MOJADA, TIERRA, _cortina_bruma, _luz_diurna_coches,
                         clase_superficie, sol_cep, tipo_textura)
from escenario import animaciones_material, scroll_uv
from marco_strada import _marcar_mojado
from moviles import objetos_moviles
from visibilidad import _opacidad, _ventana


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


    def test_spin_without_travel(self):
        bg, params = 0x20, 0x620
        pc = bytearray(params + 0x100)
        struct.pack_into("<II", pc, 4, bg, params)
        struct.pack_into("<I", pc, 0x10, params)
        struct.pack_into("<H", pc, bg + 0x10, 1)
        struct.pack_into("<HH", pc, bg + 0x18, 0, 1)
        struct.pack_into("<I", pc, bg + 0x20, 0x300)
        struct.pack_into("<f", pc, params + 0xC0, 0.25)
        found = objetos_moviles(container(bytes(pc)))
        self.assertEqual([m.giro for m in found], [0.25])


class VisibilityTests(unittest.TestCase):
    def test_window_kind_follows_flag_priority(self):
        block = bytearray(0x100)
        struct.pack_into("<4f", block, 0xA0, 0, 0, 80, 100)
        struct.pack_into("<4f", block, 0xE0, 10, 20, 30, 40)
        for flags, kind, window in ((0x210000, 1, (0, 0, 80, 100)), (0x200000, 3, (10, 20, 30, 40)), (0, 0, (0, 0, 0, 0))):
            struct.pack_into("<I", block, 0x50, flags)
            self.assertEqual(_ventana(block, 0), (kind, window))

    def test_opacity_ramps(self):
        window = (10, 20, 30, 40)
        self.assertEqual([_opacidad(window, x) for x in (5, 15, 25, 35, 45)], [0.0, 0.5, 1.0, 0.5, 0.0])
        self.assertEqual(_opacidad((0, 0, 0, 0), 999), 1.0)


class ObstacleTests(unittest.TestCase):
    def test_posts_and_boxes(self):
        block = bytearray(0x40 + 64)
        struct.pack_into("<I", block, 0x30, 2)
        struct.pack_into("<I7f", block, 0x40, 0, 0, 5, 7, 0.25, 0, 0, 0)
        struct.pack_into("<I7f", block, 0x60, 1, 0, 0, 0, 3, 4, 2, 0)
        with mock.patch.object(trazados, "subbloques_csl", return_value={"CSLW/HO": bytes(block)}):
            post, box = trazados.obstaculos(b"")
        self.assertEqual(len(post), 4)
        for x, z in post:
            self.assertAlmostEqual(math.hypot(x - 5, z - 7), 0.25)
        self.assertEqual({(round(x), round(z)) for x, z in box}, {(2, 1), (-2, 1), (-2, -1), (2, -1)})



class DriverTests(unittest.TestCase):
    def crest(self, height):
        """200 m of road with one 100 m radius arc, on a parabolic crest."""
        s = np.arange(0, 200, 5.0)
        wps = [{"P": (0.0, height * (1 - ((x - 100) / 100) ** 2), float(x))} for x in s]
        pts = [(0, 0.0, 0.0, 0, 0.0, 0.0, 0, 0), (1, 0.0, 80.0, 80 // 5 // autumn_hill.R.SEG_WP, 100.0, 0.0, 0, 0),
               (0, 0.0, 120.0, 120 // 5 // autumn_hill.R.SEG_WP, 0.0, 0.0, 0, 0)]
        return autumn_hill._frenar_en_crestas(pts, wps, s, 195.0)

    def test_flat_corner_is_unchanged(self):
        self.assertEqual([p[6:] for p in self.crest(0.0)], [(0, 0)] * 3)

    def test_crest_lowers_speed_and_brakes_earlier(self):
        points = self.crest(20.0)
        # k = 2 * 20 / 100**2 = 0.004: sqrt(11.76 / (0.01 + 1.2 * 0.004)) - sqrt(1176) = -6.1 m/s = -22 km/h
        self.assertEqual(points[1][6:], (autumn_hill.FRENADA_CRESTA, -22))
        self.assertEqual(points[0][6:], (0, 0))

    def driver_file(self):
        """Four distinct 34-byte driver sets in slots 2 to 5."""
        ad = bytearray(0x300)
        for k in range(4):
            struct.pack_into("<I", ad, 8 + 4 * k, 0x100 + 0x80 * k)
            ad[0x100 + 0x80 * k:0x100 + 0x80 * k + 34] = bytes(range(10 * k + 1, 10 * k + 35))
        return bytes(ad)

    def test_slow_drivers_come_from_the_second_set(self):
        sets = autumn_hill.pilotos_lentos(self.driver_file())
        self.assertEqual(len(sets), 4)
        self.assertEqual((len(sets[0]), sets[0][0], sets[0][1], sets[0][2], sets[0][3], sets[0][33]), (0x80, 11, 75, 13, 40, 44))
        self.assertEqual(autumn_hill.pilotos_lentos(self.driver_file(), 85)[0][1], 85)
        with self.assertRaises(ValueError):
            autumn_hill.pilotos_lentos(bytes(0x80))

    def test_dirt_drivers_keep_the_four_sets(self):
        self.assertEqual([s[:2] for s in autumn_hill.pilotos_tierra(self.driver_file())],
                         [bytes((10 * k + 1, 10 * k + 2)) for k in range(4)])


class BridgeTests(unittest.TestCase):
    def crossing(self, height):
        """Open road along Z that later crosses over itself along X at s = 300, `height` metres up."""
        below = [((0.0, 0.0, float(z)), (1.0, 0.0, 0.0)) for z in range(-50, 51, 5)]
        above = [((float(x), height, 0.0), (0.0, 0.0, 1.0)) for x in range(-50, 51, 5)]
        s = np.concatenate([np.arange(0, 101, 5.0), np.arange(250, 351, 5.0)])
        wps = [{"P": p, "Q": q} for p, q in below + above]
        sections = [[(-5.0, 0.0), (5.0, 0.0)]] * len(wps)
        return autumn_hill._bajo_puentes(wps, s, 350.0, sections, np.zeros(len(wps)))

    def test_only_points_below_the_bridge_are_rejected(self):
        self.assertEqual(self.crossing(6.0), {9, 10, 11})  # z = -5, 0 and 5
        self.assertEqual(self.crossing(0.5), set())

    def test_segments_never_end_on_rejected_points(self):
        points = [(float(i), 0.0 if i < 10 else (i - 10) * 1.0) for i in range(21)]
        ends = [e for _, e, *_ in autumn_hill.R.segment_track(points)]
        rejected = {ends[0]}
        self.assertFalse(rejected & {e for _, e, *_ in autumn_hill.R.segment_track(points, vetados=rejected)})


class BlendTests(unittest.TestCase):
    def test_shadow_that_never_passes_alpha_is_a_decal(self):
        info = {"dw8": 0x44, "tcc": 1, "dw10": 0x5360B}
        vertices = [(0, (0, 0, 0), (0, 0), (128, 128, 128, 128))]
        self.assertTrue(autumn_hill._calcomania_sin_z(Image.new("RGBA", (4, 4), (0, 0, 0, 145)), info, vertices))
        self.assertFalse(autumn_hill._calcomania_sin_z(Image.new("RGBA", (4, 4), (0, 0, 0, 255)), info, vertices))

    def test_puddle_mask_keeps_the_alpha_pattern(self):
        image = Image.new("RGBA", (2, 1), (10, 20, 30, 0))
        image.putpixel((1, 0), (10, 20, 30, 255))
        mask = autumn_hill._mascara_pavimento(image)
        self.assertEqual([mask.getpixel((x, 0)) for x in (0, 1)], [(255, 255, 255, 0), (255, 255, 255, 255)])

    def test_buried_reflections_are_recognized(self):
        self.assertTrue(autumn_hill._reflejo_propio({"dw8": 0x58, "dw10": 0x333001}))
        self.assertFalse(autumn_hill._reflejo_propio({"dw8": 0x58, "dw10": 0x53001}))


class OpenLineTests(unittest.TestCase):
    def test_open_line_never_mixes_its_ends(self):
        n = 60
        wps = [{"P": (0.0, 0.0, 5.0 * i), "Q": (1.0, 0.0, 0.0), "path": (0.0,), "score": (0.0, 5.0 * i)} for i in range(n)]
        points = autumn_hill.R.build_simple_points_raw(wps, n, 295.0, cerrado=False)[0]
        self.assertAlmostEqual(points[0][2], 0.0)
        self.assertAlmostEqual(points[-1][2], 5.0 * (n - 2 * autumn_hill.R.SEG_WP - 1))


if __name__ == "__main__":
    unittest.main()
