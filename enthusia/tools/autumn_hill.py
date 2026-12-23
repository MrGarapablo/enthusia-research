"""Banco de Drive: escenario BG06 y superficie provisional sobre el eje CSL."""
import argparse
from collections import Counter, defaultdict
from fractions import Fraction
import math
from pathlib import Path
import struct
import sys

import numpy as np
from scipy.spatial import cKDTree
from PIL import Image

from escenario import (ENTORNO, animaciones_material, con_material_info, con_pasadas, estado_gs,
                       rangos_bg06, reflejo_bg06, scroll_uv)
import carretera_gt4
import moviles
import nevada
from visibilidad import Visibilidad
from texturas_bg import dilatar_alfa, texturas
from trazados import (
    Enthusia, ambiente_rm, camaras_sec4, eje, laterales, linea_carrera,
    obstaculos, parrilla, reloc_sections, salida_meta_elf, sectores_elf, suavizar_lateral, zonas_fp,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "gt4r" / "comun" / "tools"))
import gt3course as G
import trk2gt3 as R


def _crear_clut_scroll_agua(im, *, cols=16, rows=16, frame_secs=0.075, sentido=1,
                            brillo=1.0, alfa_escala=1.0, celdas_u=0):
    """Genera (indices_u8, frames_rgba, frame_secs) para animar una textura de agua/cascada con Tex1 CLUT.

    Divide la textura en cols x rows = 256 celdas y desplaza la paleta verticalmente en bucle continuo.
    Con avg_dy/dv > 0 (cascada), sentido=+1 pone en `row` el color de `(row + f) % rows`, moviendo el
    agua hacia v decreciente (hacia abajo en el mundo). celdas_u: columnas que avanza la U en el ciclo de
    
ows fotogramas (desplazamiento en diagonal; negativo hacia U decreciente).
    """
    assert cols * rows == 256, (cols, rows)
    w, h = im.size
    arr = np.array(im, dtype=np.float32)
    if brillo != 1.0:
        arr[..., :3] = np.clip(arr[..., :3] * brillo, 0, 255)
    if alfa_escala != 1.0:
        arr[..., 3] = np.clip(arr[..., 3] * alfa_escala, 0, 255)
    ys = np.arange(h)
    xs = np.arange(w)
    row_map = (ys * rows) // h
    col_map = (xs * cols) // w
    indices = (col_map[None, :] * rows + row_map[:, None]).astype(np.uint8).tobytes()
    base = np.zeros((cols, rows, 4), dtype=np.uint8)
    for c in range(cols):
        cx = col_map == c
        for r in range(rows):
            ry = row_map == r
            patch = arr[np.ix_(ry, cx)]
            if patch.size:
                base[c, r] = np.round(patch.mean(axis=(0, 1))).astype(np.uint8)
    frames = []
    for f in range(rows):
        pal = np.zeros((256, 4), dtype=np.uint8)
        for c in range(cols):
            for r in range(rows):
                src_r = (r + sentido * f) % rows
                src_c = (c + (celdas_u * f) // rows) % cols
                pal[c * rows + r] = base[src_c, src_r]
        frames.append(pal.tobytes())
    return indices, frames, frame_secs


def _clut_scroll_uv(im, du, dv):
    """Animación CLUT 16x16 que reproduce un desplazamiento de UV de (du, dv) por fotograma (59,94 Hz).

    El eje dominante avanza una celda por fotograma CLUT; el otro, las celdas enteras que le tocan en el
    ciclo (151/152 de la 130: U -0,0120 y V ±0,0021 -> 16 columnas y ±3 filas por vuelta).
    """
    if abs(dv) >= abs(du):
        return _crear_clut_scroll_agua(im, cols=16, rows=16, frame_secs=1 / (16 * abs(dv) * 59.94),
                                       sentido=1 if dv > 0 else -1, celdas_u=round(16 * du / abs(dv)))
    # U dominante: se trasponen los ejes de la imagen, se anima y se deshace la trasposición.
    indices, frames, secs = _crear_clut_scroll_agua(
        im.transpose(Image.Transpose.TRANSPOSE), cols=16, rows=16, frame_secs=1 / (16 * abs(du) * 59.94),
        sentido=1 if du > 0 else -1, celdas_u=round(16 * dv / abs(du)))
    w, h = im.size
    indices = np.frombuffer(indices, dtype=np.uint8).reshape(w, h).T.copy().tobytes()
    return indices, frames, secs


def _clut_atlas(im, reg):
    """SLUS 0x25de48: ave en vuelo. Agrupar píxeles por su secuencia RGBA completa."""
    cols, filas, paso = struct.unpack_from("<BBH", reg, 0x28)
    w, h = im.size
    if not paso or not 1 < cols * filas <= 16 or w % cols or h % filas:
        return None
    # Cada celda sigue teniendo sus UV originales: mover el atlas entero con repetición.
    secuencia = np.stack([
        np.roll(np.asarray(im), (-y * (h // filas), -x * (w // cols)), axis=(0, 1))
        for y in range(filas) for x in range(cols)
    ], axis=2).reshape(w * h, -1)
    # Corte por el canal con más variación; un único mapa de índices para todos los pasos.
    grupos = [np.arange(w * h)]
    for _ in range(8):
        nuevos = []
        for g in grupos:
            valores = secuencia[g]
            canal = np.ptp(valores, axis=0).argmax()
            v = valores[:, canal]
            izq = v <= (int(v.min()) + int(v.max())) // 2
            nuevos.extend([g] if izq.all() else [g[izq], g[~izq]])
        grupos = nuevos
    indices = np.empty(w * h, dtype=np.uint8)
    pal = np.zeros((256, cols * filas * 4), dtype=np.uint8)
    for i, g in enumerate(grupos):
        indices[g] = i
        pal[i] = np.rint(secuencia[g].mean(axis=0))
    frames = [p.tobytes() for p in pal.reshape(256, -1, 4).transpose(1, 0, 2)]
    return indices.tobytes(), frames, 32768 / (paso * 59.94)


def _clut_pulso(im, reg, desplazamiento=None):
    """SLUS 0x25dc90: subida, espera, bajada y reposo en punto fijo Q15."""
    pasos = struct.unpack_from("<4H", reg, 0x0c)
    if not all(pasos):
        return desplazamiento
    fase, resto = divmod(struct.unpack_from("<I", reg, 0x14)[0], 32768)
    duraciones = 32768 / np.array(pasos, dtype=float)
    limites = np.cumsum(duraciones)
    periodo = limites[-1]
    inicio = sum(duraciones[:fase % 4]) + resto / pasos[fase % 4]
    n = min(128, max(4, round(periodo)))
    ciclos = 1
    if desplazamiento:
        # Tipo 3: aproximar la relación entre ciclos para cerrar ambos sin salto.
        # Mantener la velocidad UV y ajustar solo el periodo del pulso (128/179).
        indices, paletas, segundos = desplazamiento
        vueltas = Fraction(periodo / (59.94 * segundos * len(paletas))).limit_denominator(5)
        if not 1 <= vueltas.numerator <= 12:
            return desplazamiento
        n = len(paletas) * vueltas.numerator
        ciclos = vueltas.denominator
    t = (inicio + np.arange(n) * periodo * ciclos / n) % periodo
    pesos = np.interp(t, [0, *limites], [0, 1, 1, 0, 0])
    a, b = np.frombuffer(reg, np.uint8, 8, 4).reshape(2, 4).astype(float)
    if desplazamiento:
        pal = np.frombuffer(b"".join(paletas), np.uint8).reshape(-1, 256, 4)
        frames = [np.clip(np.rint(pal[j % len(pal)] * ((a + p * (b - a)) / 128)), 0, 255)
                  .astype(np.uint8).tobytes() for j, p in enumerate(pesos)]
        return indices, frames, segundos
    # Aproximar la modulación de vértice sobre la paleta. Conservar RGBA incluso con alfa cero.
    colores, idx = np.unique(np.asarray(im).reshape(-1, 4), axis=0, return_inverse=True)
    if len(colores) > 256:
        q = im.quantize(colors=256, method=Image.Quantize.FASTOCTREE)
        colores, idx = np.unique(np.asarray(q.convert("RGBA")).reshape(-1, 4), axis=0, return_inverse=True)
    pal = np.zeros((256, 4))
    pal[:len(colores)] = colores / 128.
    frames = [np.clip(np.rint(pal * (a + p * (b - a))), 0, 255).astype(np.uint8).tobytes() for p in pesos]
    return idx.astype(np.uint8).tobytes(), frames, periodo / (n * 59.94)


def banco(imagenes_gs, clamps=None, clut_anims=None, tccs=None):
    builder = G.Gtm1Builder()
    grupo, paginas, imagenes, clamp_vals, tcc_vals, clut_local = 0, 0, [], [], [], {}
    materiales = {}
    clut_anims = clut_anims or {}
    for i, im in imagenes_gs:
        es_anim = i in clut_anims
        if es_anim:
            w, h = im.size
            coste = max(1, ((w + 127) // 128) * ((h + 63) // 64)) + 1  # T8 + paleta 16x16
        else:
            coste = G.tex_pages(*im.size)
        if paginas+coste > 480:
            builder.add_set(G.tex1_set(
                imagenes,
                clamps=clamp_vals if clamps is not None else None,
                clut_anims=clut_local if clut_local else None,
                tccs=tcc_vals if tccs is not None else None,
            ))
            grupo += 1
            paginas, imagenes, clamp_vals, tcc_vals, clut_local = 0, [], [], [], {}
        local_idx = len(imagenes)
        materiales[i] = grupo, local_idx + 1
        imagenes.append((*im.size, im.tobytes()))
        if clamps is not None:
            clamp_vals.append(clamps.get(i, 0))
        if tccs is not None:
            tcc_vals.append(tccs.get(i, 1))
        if es_anim:
            clut_local[local_idx] = clut_anims[i]
        paginas += coste
    builder.add_set(G.tex1_set(
        imagenes,
        clamps=clamp_vals if clamps is not None else None,
        clut_anims=clut_local if clut_local else None,
        tccs=tcc_vals if tccs is not None else None,
    ))
    return builder, materiales


def calcular_clamps(datos, *, excluir_sky=True, excluir_sec=True):
    """Deduce el registro GS CLAMP (0x01=U, 0x04=V) por textura según su rango UV real en BG06."""
    sky_rng, sec_rngs = rangos_bg06(datos)
    rangos = {}
    for offset, vertices, tex, _ in con_material_info(datos):
        if not vertices:
            continue
        if excluir_sky and _en_rango(offset, sky_rng):
            continue
        if excluir_sec and any(_en_rango(offset, r) for r in sec_rngs):
            continue
        us = [v[2][0] / 512.0 for v in vertices]
        vs = [v[2][1] / 512.0 for v in vertices]
        lo_u, hi_u, lo_v, hi_v = min(us), max(us), min(vs), max(vs)
        if tex in rangos:
            pu0, pu1, pv0, pv1 = rangos[tex]
            rangos[tex] = (min(pu0, lo_u), max(pu1, hi_u), min(pv0, lo_v), max(pv1, hi_v))
        else:
            rangos[tex] = (lo_u, hi_u, lo_v, hi_v)
    clamps = {}
    for tex, (u0, u1, v0, v1) in rangos.items():
        c = 0
        if u0 >= -0.02 and u1 <= 1.02:
            c |= 0x01
        if v0 >= -0.02 and v1 <= 1.02:
            c |= 0x04
        if c:
            clamps[tex] = c
    return clamps


def _en_rango(pos, rango):
    return rango is not None and rango[0] <= pos < rango[1]


def color_borrado(datos):
    """Color con que Enthusia borra la pantalla, en color de vértice (128 = 255) para una textura blanca.

    BG06 +0xC0: el cargador (SLUS 0x25f5d0) lo copia y 0x1363c8 lo pone en el RGBAQ del borrado de la vista
    principal. 113/114: (112, 123, 130), igual en los volcados GS de PCSX2; no es FOGCOL.
    """
    a, n = reloc_sections(datos)[0]
    pc = datos[a:a+n]
    base = struct.unpack_from("<I", pc, 4)[0] + 0xC0
    return [round(x * 128 / 255) for x in pc[base:base+3]]


ESCALA_ESPEJO = 0.15  # cielo del retrovisor: 300 m -> 45 m


def _construir_skybox(datos, imagenes_dict, *, entrada=None, factor=1.0):
    """Construye el GTM1 del skybox original de Enthusia (nodo 0 +0x20 de BG06) respetando (capa, orden).

    `factor` escala la cúpula de 300 m. El retrovisor de GT4R (`RaceWorld::render_mirror`) recorta a 120 m, y a 60 m
    a pantalla partida: el cielo de la ranura 24 tiene que caber dentro (`ESCALA_ESPEJO`; en GT4 mide 35-113 m) o
    sale negro.

    Cierra el cenit y el faldón inferior sobre la envolvente de la capa base (funciona también en cúpulas
    multitextura o con alfa de vértice como 115, 121 y 132).
    """
    sky_rng, _ = rangos_bg06(datos)
    if sky_rng is None:
        return None
    grupos = {}  # (capa, orden, tex) -> [tris, tiene_alfa]
    estados = {}  # (capa, orden, tex) -> (ALPHA, TEST) del material BG06
    for offset, vertices, tex, info in con_material_info(datos):
        if not vertices or not _en_rango(offset, sky_rng):
            continue
        capa = info["capa"]
        if (capa & 1) == 0:
            continue  # bit 0 = vista principal 1P; capas pares (2, 4, 8) son LOD/vistas secundarias
        orden = info["orden"]
        clave = (capa, orden, tex)
        estados.setdefault(clave, (info["dw8"], info["dw10"]))
        # Halos aditivos (0x48/0x58, sol de 119 y 117): mezcla con alfa = luminancia, nunca opacos.
        tiene_alfa = info["dw8"] in ADITIVAS or any(v[3][3] < 128 for v in vertices)
        if clave not in grupos:
            grupos[clave] = [[], tiene_alfa]
        else:
            grupos[clave][1] = grupos[clave][1] or tiene_alfa
        escala = 10.0  # radio normalizado 30 m -> 300 m, holgado dentro de Env0.far_clip
        tira = []
        for flag, xyz, (u, v), (r, g, b, a) in vertices:
            tira.append((xyz[0] * escala, xyz[1] * escala, xyz[2] * escala,
                         u / 512, v / 512, r, g, b, a if tiene_alfa else 128))
            if flag & 0x8000 or len(tira) < 3:
                continue
            p0, p1, p2 = tira[-3:]
            if flag & 0x4000:
                p0, p1 = p1, p0
            grupos[clave][0].append((p0, p1, p2))
    if not grupos:
        return None

    # Cúpulas parciales. En 121, gs361 + gs362 son un panorama opaco de nubes de 182° de acimut
    # cuyo alfa de vértice solo se desvanece en los 30° de cada extremo, y las dos texturas empalman
    # también por fuera (362 -> 361, como entre columnas vecinas): Enthusia muestra la media cúpula
    # girada hacia la cámara. GT4R no gira el cielo, así que se cierra el panorama con una copia
    # girada 180° y sin el desvanecimiento de los extremos (opaca).
    # Las bandas que ya dan la vuelta entera (121: gs434, bruma del horizonte) no cuentan.
    def acimut(tris):
        cob = np.zeros(360, bool)
        for tri in tris:
            az = sorted(math.degrees(math.atan2(v[2], v[0])) % 360 for v in tri)
            if az[2] - az[0] < 180:
                cob[int(az[0]):int(az[2]) + 1] = True
            else:
                cob[int(az[2]):] = True
                cob[:int(az[0]) + 1] = True
        return cob
    # Estrellas y luna son quads sueltos (<= 0,03 % de la esfera; la cúpula parcial más pequeña, 0,58 %):
    # tomadas por cúpula, sus colores salían como arcos concéntricos (123/174).
    def extensa(tris):
        t = np.array([[v[:3] for v in tri] for tri in tris])
        area = np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1).sum() / 2
        return area > 0.002 * 4 * math.pi * 300.0 ** 2
    # Los halos aditivos no son cúpula: no cuentan para la cobertura ni para las tapas.
    altas = {k: acimut(tris) for k, (tris, _) in grupos.items()
             if tris and estados[k][0] not in ADITIVAS and extensa(tris)
             and max(v[1] for t in tris for v in t) > 5.0 * 10.0}
    parciales = [k for k, cob in altas.items() if cob.sum() < 300]
    cobertura = np.logical_or.reduce([altas[k] for k in parciales]).sum() if parciales else 360
    sin_cupula = not altas or cobertura < 300 and not 170 <= cobertura <= 200
    if 170 <= cobertura <= 200:
        for k in parciales:
            tris = [tuple((*v[:8], 128) for v in tri) for tri in grupos[k][0]]
            grupos[k] = [tris + [tuple((-v[0], v[1], -v[2], *v[3:]) for v in tri) for tri in tris], False]

    # Cerrar el cenit sobre la capa más alta (la cúpula, opaca o con alfa como las nubes de 121) y el
    # faldón inferior sobre la capa base opaca. Nunca sobre una banda del horizonte: en 121 la silueta
    # de la ciudad gs123 (opaca, y <= 1,3 m) cerraba un cono que tapaba todo el cielo.
    base_layer = min(c for c, _, _ in grupos)
    base_claves = [k for k in sorted(grupos) if k[0] == base_layer and grupos[k][0] and not grupos[k][1]
                   and k[2] != FONDO_CIELO and extensa(grupos[k][0])]
    verts_base = [(k, v) for k in base_claves for tri in grupos[k][0] for v in tri]
    # Solo si las capas del borde superior dan juntas la vuelta (121: gs361 + gs362 y sus copias): sobre un
    # panel parcial (182, Dragon Range) el abanico del cenit cerraba con un triángulo enorme a través del hueco.
    verts_altos = [(k, v) for k in altas for tri in grupos[k][0] for v in tri]
    if verts_altos and max(v[1] for _, v in verts_altos) >= 100.0:  # cúpulas de más de 10 m
        y_max = max(v[1] for _, v in verts_altos)
        borde_sup = [(k, v) for k, v in verts_altos if v[1] >= y_max - 1.0]
        vuelta = np.logical_or.reduce([acimut(grupos[k][0]) for k in {k for k, _ in borde_sup}]).sum() >= 300
        if vuelta and min(math.hypot(v[0], v[2]) for _, v in borde_sup) > 20.0:
            # Asignar las tapas a la llamada base con más vértices en el borde superior.
            k_sup = max(
                {k for k, _ in borde_sup},
                key=lambda k: sum(1 for kk, _ in borde_sup if kk == k),
            )
            unicos = sorted({(round(v[0], 2), round(v[2], 2)): v for _, v in borde_sup}.values(),
                            key=lambda v: math.atan2(v[2], v[0]))
            u_top = sum(v[3] for v in unicos) / len(unicos)
            v_top = min(v[4] for v in unicos)
            polo_r = round(sum(v[5] for v in unicos) / len(unicos))
            polo_g = round(sum(v[6] for v in unicos) / len(unicos))
            polo_b = round(sum(v[7] for v in unicos) / len(unicos))
            polo_a = round(sum(v[8] for v in unicos) / len(unicos))
            polo = (0.0, y_max + 25.0, 0.0, u_top, v_top, polo_r, polo_g, polo_b, polo_a)
            for idx in range(len(unicos)):
                grupos[k_sup][0].append((unicos[idx], unicos[(idx + 1) % len(unicos)], polo))
    if verts_base and not sin_cupula:
        y_min = min(v[1] for _, v in verts_base)
        borde_inf = [(k, v) for k, v in verts_base if v[1] <= y_min + 1.0]
        if borde_inf and y_min > -10.0:
            k_inf = max(
                {k for k, _ in borde_inf},
                key=lambda k: sum(1 for kk, _ in borde_inf if kk == k),
            )
            unicos = sorted({(round(v[0], 2), round(v[2], 2)): v for _, v in borde_inf}.values(),
                            key=lambda v: math.atan2(v[2], v[0]))
            y_bajo = y_min - 80.0
            for idx in range(len(unicos)):
                a = unicos[idx]
                b = unicos[(idx + 1) % len(unicos)]
                a2 = (a[0], y_bajo, a[2], a[3], a[4], a[5], a[6], a[7], a[8])
                b2 = (b[0], y_bajo, b[2], b[3], b[4], b[5], b[6], b[7], b[8])
                grupos[k_inf][0].append((a, a2, b))
                grupos[k_inf][0].append((b, a2, b2))

    # Detrás de todo, el color de borrado de Enthusia: se ve donde no hay capas o su alfa baja (115).
    c = color_borrado(datos)
    niveles = [(-300.0, 0.0), (-150.0, 260.0), (0.0, 300.0), (150.0, 260.0), (300.0, 0.0)]
    fondo = []
    for (y0, r0), (y1, r1) in zip(niveles, niveles[1:]):
        for j in range(32):
            a0, a1 = 2 * math.pi * j / 32, 2 * math.pi * (j + 1) / 32
            def p(y, r, a):
                return (r * math.cos(a), y, r * math.sin(a), 0.5, 0.5, *c, 128)
            fondo += [(p(y0, r0, a0), p(y1, r1, a0), p(y0, r0, a1)), (p(y0, r0, a1), p(y1, r1, a0), p(y1, r1, a1))]
    imagenes_dict = {**imagenes_dict, FONDO_CIELO: Image.new("RGBA", (8, 8), "white")}
    grupos[(0, -1, FONDO_CIELO)] = [fondo, False]

    ids = sorted({tex for _, _, tex in grupos})
    # Clamp V solo en texturas del skybox cuyos UV están en [0, 1]; si salen de rango (p. ej. gs188 en 114
    # con v=-0.67..1.00) se deja en repeat para evitar franjas planas en el cenit.
    clamps_sky = {}
    for i in ids:
        vs_i = [v[4] for (_, _, t), (tris, _) in grupos.items() if t == i for tri in tris for v in tri]
        if vs_i and min(vs_i) >= -0.02 and max(vs_i) <= 1.02:
            clamps_sky[i] = 0x04
    aditivas = {k[2] for k, (dw8, _) in estados.items() if dw8 in ADITIVAS}
    for k, (dw8, _) in estados.items():
        if dw8 in ADITIVAS:
            grupos[k][0] = [tuple(_vertice_aditivo(v) for v in tri) for tri in grupos[k][0]]
    if factor != 1.0:
        for grupo in grupos.values():
            grupo[0] = [tuple((v[0] * factor, v[1] * factor, v[2] * factor, *v[3:]) for v in tri) for tri in grupo[0]]
    builder, mats = banco(((i, _variante_aditiva(imagenes_dict[i]) if i in aditivas else imagenes_dict[i])
                           for i in ids), clamps=clamps_sky if clamps_sky else None,
                          tccs={i: 1 for i in aditivas} or None)
    programa = []
    # Respetar exactamente el orden (capa, orden) de BG06 (sorted(grupos) lo garantiza; el fondo de
    # cielo usa capa 0 y va el primero). Cada grupo lleva el estado GS de su material:
    # sin TEST, GT4R aplica su prueba por defecto (GREATER 0x20, AFAIL KEEP) y descarta en seco los
    # fragmentos de alfa baja; eso hacía los trapecios y triángulos del horizonte (121: gs434, alfa de
    # vértice 70 -> 0) y las franjas de las nubes y montañas (gs361/gs362, gs199 en 114). Las capas del
    # cielo llevan TEST 0x5360b (GEQUAL 0x60, AFAIL RGB_ONLY): lo que falla se pinta igual, sin Z.
    claves = [k for k in sorted(grupos) if grupos[k][0]]
    for n, clave in enumerate(claves):
        tris, es_blend = grupos[clave]
        tex = clave[2]
        juego, indice = mats[tex]
        paquetes = [(G.vif_packet(v, s, blend=es_blend), indice, len(v), len(s))
                    for v, s in G.triangles_to_packets(tris)]
        dw8, dw10 = estados.get(clave, (0x44, 0))  # el fondo de cielo: opaco y sin prueba de alfa
        # Sin escritura Z (0x25): GT4R prueba la profundidad dentro del cielo, y las capas de BG06 son
        # esferas de 30 m con facetas distintas que se cortan (121: banda gs434 contra la cúpula de
        # nubes; 113/114: anillo de montañas gs185/gs199 contra la cúpula gs174/gs188). Solo se veía la
        # capa donde su faceta quedaba delante: polígonos pálidos y montañas en trapecio. Así se pintan
        # en el orden (capa, orden) de BG06. GT4R lee la 0x18 (sin prueba Z) pero no la aplica.
        dw8_sky = 0x44 if (not es_blend or dw8 in ADITIVAS) else dw8
        if (es_blend and dw8 not in ADITIVAS and (dw10 >> 12) & 3 in (1, 3)
                and all(grupos[k][1] for k in claves[n + 1:])):
            # Capa mezclada sin escritura Z: con AFAIL FB_ONLY/RGB_ONLY la prueba de alfa no cambia el color,
            # y GT4R partía la capa en dos (lo que pasa, con las opacas; lo que falla, con las mezclas) y
            # desordenaba nubes y montañas (131 y 181: rectángulo de montañas claras con borde recto). En
            # los halos aditivos y las capas sin mezcla la prueba sí recorta: sin ella salen rectángulos
            # (117, 126). Si detrás viene una capa sin mezcla, se deja partida: dibujada en orden, esa capa
            # tapaba las montañas (153: gs188/gs189 bajo gs23-25 y gs105).
            dw10 &= ~1
        programa.append(estado_gs(dw8_sky, dw10, restaurar_z=False) + b"\x25")
        for j in range(0, len(paquetes), 400):
            programa.append((juego, [builder.add_chunk(G.chunk(paquetes[j:j+400]))]))
    puntos = np.array([v[:3] for tris, _ in grupos.values() for tri in tris for v in tri])
    centro = puntos.mean(0)
    radio = np.linalg.norm(puntos - centro, axis=1).max()
    builder.add_node((*centro, radio), programa)
    return builder.build()


LUMINANCIA = 100000  # id de la copia de una textura con alfa = luminancia (pasadas aditivas 0x48)
FONDO_CIELO = 200000  # id de la textura blanca del fondo de las cúpulas parciales


def _variante_luminancia(im):
    """GT4R dibuja ALPHA 0x48 del escenario como mezcla normal: alfa = luminancia x alfa aproxima Cs + Cd."""
    out = im.copy()
    lum = np.array(im.convert("L"), dtype=np.uint16)
    alfa = np.array(im.getchannel("A"), dtype=np.uint16)
    out.putalpha(Image.fromarray((lum * alfa // 255).astype(np.uint8)))
    return out


def _variante_aditiva(im):
    """Textura para sumar con mezcla normal: Cs·As + Cd ≈ C'·A' + Cd·(1 - A'), con A' = máximo de RGB y C' = Cs / A'.

    Va con `_vertice_aditivo`, que hace lo mismo con el color de vértice. Con la luminancia solo en la textura, una
    capa tenue (126: gs307 y gs099, color de vértice 3-26 de 128) tapaba el cielo con gris oscuro en vez de aclararlo.
    """
    px = np.array(im.convert("RGBA"), dtype=np.float32)
    maximo = px[..., :3].max(-1)
    px[..., :3] *= (255.0 / np.maximum(maximo, 1.0))[..., None]
    px[..., 3] *= maximo / 255.0
    return Image.fromarray(np.clip(px + 0.5, 0, 255).astype(np.uint8), "RGBA")


def _vertice_aditivo(v):
    """Pasa el brillo del color de vértice a su alfa (128 = 1,0); ver `_variante_aditiva`."""
    m = min(128, max(v[5:8]))
    if m <= 0:
        return (*v[:8], 0)
    return (*v[:5], *(min(255, round(c * 128 / m)) for c in v[5:8]), round(v[8] * m / 128))


RESTA = (0x42, 0x52)  # ALPHA Cd - Cs*As / Cd - Cs*Ad
ADITIVAS = (0x48, 0x58)


def _variante_resta(im):
    """Aproxima la resta Cd - Cs·A con mezcla normal: RGB negro y alfa = luminancia de la textura."""
    lum = im.convert("L")
    out = Image.new("RGBA", im.size, (0, 0, 0, 0))
    out.putalpha(lum)
    return out


def _construir_reflejo(datos, imagenes_dict):
    """GTM1 del cielo del reflejo de los coches (ranura 23) con el bloque +0x28 del nodo 0 de BG06."""
    rango = reflejo_bg06(datos)
    if rango is None:
        return None
    grupos = defaultdict(list)
    for offset, vertices, tex, _ in con_material_info(datos):
        if not vertices or not _en_rango(offset, rango) or tex not in imagenes_dict:
            continue
        tira = []
        for flag, xyz, (u, v), (r, g, b, _a) in vertices:
            tira.append((xyz[0] * 10.0, xyz[1] * 10.0, xyz[2] * 10.0, u / 512, v / 512, r, g, b, 128))
            if flag & 0x8000 or len(tira) < 3:
                continue
            p0, p1, p2 = tira[-3:]
            if flag & 0x4000:
                p0, p1 = p1, p0
            grupos[tex].append((p0, p1, p2))
    if not grupos:
        return None
    builder, mats = banco((i, imagenes_dict[i]) for i in sorted(grupos))
    programa = []
    for tex, tris in sorted(grupos.items()):
        juego, indice = mats[tex]
        paquetes = [(G.vif_packet(v, s), indice, len(v), len(s)) for v, s in G.triangles_to_packets(tris)]
        programa.append((juego, [builder.add_chunk(G.chunk(paquetes))]))
    puntos = np.array([v[:3] for tris in grupos.values() for tri in tris for v in tri])
    builder.add_node((*puntos.mean(0), float(np.linalg.norm(puntos - puntos.mean(0), axis=1).max())), programa)
    return builder.build()


def _paso_inferior_sena(x, y, z):
    """Separar las dos calzadas del cruce para la consulta de suelo de GT4R (+5 m)."""
    t = min(1., max(0., (80. - math.hypot(x - 365., z + 105.)) / 55.))
    # La rampa termina antes del puente. Mantener el tablero superior y
    # adaptar la base de las paredes junto con el asfalto del túnel.
    return y - 1.5 * t*t*(3 - 2*t) * min(1., max(0., (4. - y) / 3.))


# Marco Strada de noche y su inverso. Su calzada también es TEST 0x250000, pero no tan oscura como la de Tsukuba
# mojado, y `_calzada_mojada` no la reconoce.
MARCO_NOCHE = {120, 171}
MAR_MARCO = 340  # gs340: rizado del mar, sumado sobre el color de borrado


def _reflejo_propio(info):
    """Reflejo que Enthusia trae modelado bajo la calzada (estelas de las farolas, reloj, rótulos): ALPHA 0x58
    (Cs·Ad + Cd, ponderado por el alfa del pavimento) y prueba de Z siempre superada. GT4R sí prueba la Z y lo
    dejaba enterrado."""
    return info["dw8"] == 0x58 and info["dw10"] == 0x333001


def _calzada_mojada(paquetes_bg, crudas, eje_m, eje_kd):
    """El pavimento reflectante (TEST 0x250000) es casi negro: la luz la pone el reflejo (124/175: 3,7/255;
    el resto de circuitos, 17 o más)."""
    medias, lum = {}, []
    for _offset, vertices, _normales, pasadas in paquetes_bg:
        tex, info, _ = pasadas[-1]
        if not vertices or info["dw10"] != 0x250000 or tex not in crudas:
            continue
        xyz = np.array([v[1] for v in vertices])
        dist, j = eje_kd.query(xyz[:, [0, 2]])
        if dist.min() >= 3 or np.abs(xyz[:, 1] - eje_m[j, 5]).min() >= .3:
            continue
        if tex not in medias:
            medias[tex] = np.asarray(crudas[tex].convert("RGB")).mean()
        lum.append(medias[tex] * np.mean([v[3][:3] for v in vertices]) / 128)
    return bool(lum) and np.median(lum) < 10


def _es_cielo_reflejado(vertices, info):
    """Semiesfera del disco que Enthusia suma a la calzada mojada: centrada en la cámara, bajo el suelo,
    ALPHA 0x58 (Cs·Ad + Cd) y sin escritura de Z."""
    if info["dw8"] != 0x58 or info["dw10"] & 0x7ffff != 0x33001:
        return False
    xyz = np.array([v[1] for v in vertices])
    return np.abs(xyz[:, [0, 2]]).max() <= 45 and xyz[:, 1].min() <= -20


def _cielo_reflejado(paquetes, crudas):
    """GTM1 de la ranura 50 (cielo del reflejo de la calzada) con esos paquetes."""
    grupos = defaultdict(list)
    for vertices, tex in paquetes:
        tira = []
        for flag, xyz, (u, v), (r, g, b, _a) in vertices:
            tira.append((*xyz, u / 512, v / 512, r, g, b, 128))
            if flag & 0x8000 or len(tira) < 3:
                continue
            grupos[tex].append(tuple(tira[-3:]))
    builder, mats = banco((i, crudas[i]) for i in sorted(grupos))
    programa = []
    for tex, tris in sorted(grupos.items()):
        juego, indice = mats[tex]
        trozos = [(G.vif_packet(v, s), indice, len(v), len(s)) for v, s in G.triangles_to_packets(tris)]
        programa.append((juego, [builder.add_chunk(G.chunk(trozos))]))
    builder.add_node((0., 0., 0., 100.), programa)
    return builder.build()


def _mascara_pavimento(im):
    """Máscara con el dibujo del alfa del pavimento (charcos y juntas), con la misma respuesta a^0,85 que la media."""
    a = np.asarray(im.convert("RGBA"))[..., 3] / 255
    out = Image.new("RGBA", im.size, "white")
    out.putalpha(Image.fromarray(np.rint(255 * a ** (1 / .85)).astype(np.uint8)))
    return out


def _reflejo_mojado(imagenes, clamps, clut_anims, tccs, nodos, eje_m, eje_kd, visibles, propios=None):
    """Ranuras 9 (escenario espejado bajo la calzada) y 13 (máscara de la calzada), como Marco Strada.

    El peso de la máscara es el alfa de destino que deja Enthusia: el de la textura del pavimento TEST 0x250000.
    `propios`: reflejos ya modelados bajo la calzada (`_reflejo_propio`), que van al espejo tal cual; con ellos la
    máscara conserva el dibujo del alfa."""
    reflectantes = {estado_gs(dw8, 0x250000) for dw8 in (0, 0x44)}
    alfas = {}
    from marco_strada import mdls
    mascara = defaultdict(lambda: defaultdict(list))
    espejo = [defaultdict(lambda: defaultdict(list)) for _ in nodos]
    for fase, celdas in enumerate(nodos):
        for celda, grupos in celdas.items():
            for clave, tris in grupos.items():
                puntos = np.array([v[:3] for t in tris for v in t])
                dist, j = eje_kd.query(puntos[:, [0, 2]])
                base = eje_m[j, 5].reshape(-1, 3)
                alto = puntos[:, 1].reshape(-1, 3) - base
                calzada = (np.abs(alto) < .5).all(1) & (dist.reshape(-1, 3) < 14).all(1)
                if propios is not None and clave[1] in reflectantes:
                    # Peraltes de hasta 0,85 m y plazas mucho más anchas que la pista: sin esto, la máscara salía a parches.
                    calzada = (np.abs(alto) < 1.2).all(1) & (dist.reshape(-1, 3) < 45).all(1)
                for tri, es, h, ys in zip(tris, calzada, alto, base):
                    if es:
                        if clave[1] not in reflectantes:
                            continue
                        if propios is not None:
                            mascara[celda][clave[0]].append([(v[0], v[1] + .018, v[2], v[3], v[4], 128, 128, 128, 128)
                                                             for v in tri])
                            continue
                        if clave[0] not in alfas:  # 255 en la imagen = 128 en el GS
                            peso = np.asarray(imagenes[clave[0]].convert("RGBA"))[..., 3].mean() / 255
                            # GT4R responde al alfa de la máscara como a^0,85 (medido con 6, 13, 20, 64 y 128).
                            alfas[clave[0]] = round(128 * peso ** (1 / .85))
                        mascara[celda][0].append([(v[0], v[1] + .018, v[2], 0., 0., 128, 128, 128, alfas[clave[0]])
                                                  for v in tri])
                    elif h.max() > .5:
                        espejo[fase][celda][clave].append([(v[0], 2*y - v[1], *v[2:]) for v, y in zip(tri, ys)])
    if propios:
        espejo.append(propios)
    mundo = _construir_escena(*banco(imagenes.items(), clamps=clamps, clut_anims=clut_anims, tccs=tccs), espejo)
    if propios is None:
        blanco = banco([(0, Image.new("RGBA", (8, 8), "white"))])
    else:
        usadas = sorted({t for g in mascara.values() for t in g})
        blanco = banco(((t, _mascara_pavimento(imagenes[t])) for t in usadas), clamps=clamps)
    # 10 y 14: sus listas de visibilidad.
    return {9: mdls(mundo), 10: visibles.vls0([c for f in espejo for c, g in f.items() if g]),
            13: mdls(construir(*blanco, mascara, mascara=True)), 14: visibles.vls0(list(mascara))}


def _calcomania_sin_z(imagen, info, vertices):
    """Sombra pintada (0x44, RGBA) cuyo alfa nunca llega al AREF con AFAIL = RGB_ONLY: en Enthusia
    no escribe Z y se ve sobre todo el suelo dibujado antes. GT4R ordena las mezclas por textura y
    por nodo, y las transiciones del terreno la tapaban a trozos (131: gs126 en s = 740-800)."""
    dw10 = info["dw10"]
    if info["dw8"] != 0x44 or not info["tcc"] or dw10 & 0x300F != 0x300B:
        return False
    alfa_tex = imagen.convert("RGBA").getextrema()[3][1] / 255
    alfa_vtx = max(v[3][3] for v in vertices) / 128
    return alfa_tex * alfa_vtx < ((dw10 >> 4) & 0xFF) / 128


def escena(datos, *, entrada=113, copos=0.):
    """Escenario BG06 (ranura 1) y skybox con el estado GS de cada material y las dos pasadas 0x202.

    `copos`: densidad de la nieve que cae (copos/m³), o 0. Los objetos móviles van aparte, al final de la ranura 1, que entonces es un MDLS con sus scripts."""
    sky_rng, _ = rangos_bg06(datos)
    refl_rng = reflejo_bg06(datos)
    crudas = dict(texturas(datos))
    dilatadas = {}
    luminancias = {}
    animaciones = animaciones_material(datos)
    scrolls = scroll_uv(datos)
    # Grupos por nodo BG06 (cada uno con su visibilidad: ver visibilidad.py) y por (fase, clave_tex, estado GS, mezcla, entorno). Fases en el orden
    # de dibujo de GT4R: 0 bases opacas (escriben el alfa del framebuffer: máscara de reflejo de la
    # calzada y las ventanas), 1 reflejos de entorno ponderados por ese alfa (ALPHA 0x58), 2 mezclas
    # (0x44 y otras) y 3 aditivas 0x48, que GT4R mezcla como normales (alfa = luminancia).
    nodos = [defaultdict(lambda: defaultdict(list)) for _ in range(4)]
    imagenes_usadas = {}  # clave_tex -> Image
    clamps_usados = {}    # clave_tex -> GS CLAMP literal de BG06
    tccs_usados = {}      # clave_tex -> TEX0.TCC (0=RGB, 1=RGBA)
    clut_usados = {}      # clave_tex -> clut_anim
    a_pc, n_pc = reloc_sections(datos)[0]
    pc_bg = datos[a_pc:a_pc+n_pc]
    animados = moviles.objetos_moviles(datos)
    ocultos = _bloques_objetos(pc_bg, OBJETOS_OCULTOS.get(entrada, set()))
    puente = _bloques_objetos(pc_bg, {0x135}) if entrada == 117 else []
    eje_m = np.asarray(eje(datos)[0])
    eje_p = eje_m[:, 1:3]
    eje_t = np.gradient(eje_p, axis=0)
    eje_t /= np.linalg.norm(eje_t, axis=1)[:, None]
    eje_kd = cKDTree(eje_p)
    paquetes_bg = list(con_pasadas(datos))
    _, largo_eje, cerrado, *_ = eje(datos)
    visibles = Visibilidad(datos, entrada, eje_m, largo_eje, cerrado)
    marco = entrada in MARCO_NOCHE
    mojada = marco or _calzada_mojada(paquetes_bg, crudas, eje_m, eje_kd)
    propios = defaultdict(dict) if marco else None  # reflejos ya modelados bajo la calzada
    cielo_bajo = []
    vertices_scroll = Counter()
    for _, vertices, _, pasadas in paquetes_bg:
        if pasadas and pasadas[0][1]["capa"] & 1:
            vertices_scroll[pasadas[-1][1]["indice"]] += len(vertices)
    pantallas = {}  # (material, nodo BG06) -> móvil con las UV en dos fotogramas clave
    for offset, vertices, normales, pasadas in paquetes_bg:
        if not vertices or _en_rango(offset, sky_rng) or _en_rango(offset, refl_rng):
            continue
        if mojada and not marco and _es_cielo_reflejado(vertices, pasadas[-1][1]):
            cielo_bajo.append((vertices, pasadas[-1][0]))
            continue
        # Máscara de capas BG06 (bits 0..3): bit 0 = vista principal 1P de máximo detalle.
        # Filtra automáticamente capas pares (2, 4, 8: LODs/vistas alternativas) sin perder
        # bloques +0x28 con bit 0 activo (p. ej. capa 11/15 en otros circuitos).
        capa = pasadas[0][1]["capa"]
        if (capa & 1) == 0:
            continue
        if any(a <= offset < b for a, b in ocultos):
            continue
        if _cortina_bruma(vertices, pasadas[-1][1], eje_kd, eje_p, eje_t):
            continue
        # Haces bajos de los focos del margen: una tarjeta aditiva animada,
        # transversal al eje y con la base sin fundir. Al congelarla se ve
        # un triángulo luminoso sobre la calzada. Conservar focos y halos.
        info_fx = pasadas[-1][1]
        nodo_bg = visibles.nodo(offset)
        movil = next((m for m in animados if m.contiene(offset)), None)
        if info_fx["dw8"] == 0x48 and info_fx["vu_mode"] == 9:
            xyz = np.asarray([v[1] for v in vertices])
            if .5 < np.ptp(xyz[:, 1]) < 1.5:
                xz = xyz[:, [0, 2]]
                dist, idx = eje_kd.query(xz)
                i = idx[dist.argmin()]
                lateral = np.ptp(xz @ np.array([-eje_t[i, 1], eje_t[i, 0]]))
                if dist.min() < 5 and lateral > 6 and np.ptp(xz @ eje_t[i]) < 3:
                    continue
        # Halos y destellos en coordenadas locales: a su pivote de mundo, en cruz.
        # Tipo 8 (bit 3): todos sus paquetes llevan pivote y VU1 los orienta a cámara,
        # también los que no son cuadrados centrados (haces, resplandores y la torre de la 116).
        if _halo_sin_colocar(vertices, info_fx) or animaciones.get(info_fx["indice"], (0,))[0] == 8:
            copias = _colocar_halo(pc_bg, offset, vertices)
            if copias is None:
                continue
        elif animaciones.get(info_fx["indice"], (0,))[0] == 9:
            # Los destellos con pulso también llevan pivote cuando sus planos ya
            # vienen orientados. No duplicar en cruz ni sumar dos veces el origen.
            piv = _pivote_halo(pc_bg, offset, len(vertices))
            if piv is None:
                continue
            copias = [[(f, tuple(a + b for a, b in zip(xyz, piv)), uv, color)
                       for f, xyz, uv, color in vertices]]
        else:
            copias = None
        if entrada == 117:
            # El remate del paso inferior atraviesa la calzada superior. Rebajar solo
            # la coronación próxima al eje; conservar la pared vista desde abajo.
            if pasadas[0][0] == 96 and any(a <= offset < b for a, b in puente):
                def altura(x, y, z):
                    distancia, i = eje_kd.query((x, z))
                    return min(y, eje_m[i, 5] - .2) if distancia < 10 else y
                vertices = [(f, (x, altura(x, y, z), z), uv, rgba) for f, (x, y, z), uv, rgba in vertices]
            vertices = [(f, (x, _paso_inferior_sena(x, y, z), z), uv, rgba)
                        for f, (x, y, z), uv, rgba in vertices]
        # El telón GS197 del pueblo cruza la calzada a s=448 m (Z=-415).
        # Retrasarlo entero más allá del extremo del eje (Z=-433), sin
        # alterar los otros seis telones que comparten la textura.
        if entrada == 114 and offset == 0x2D2DE4 and pasadas[0][0] == 197:
            vertices = [(f, (x, y, z - 75), uv, rgba) for f, (x, y, z), uv, rgba in vertices]
        for vertices in copias or [vertices]:
            for tex, info, es_env in pasadas:
                if tex not in crudas:
                    continue
                dw8, dw10 = info["dw8"], info["dw10"]
                if es_env and info.get("pasada") == 1 and dw8 == 0x48:
                    # Reflejo aditivo que Enthusia dibuja ANTES de la fachada, que lo tapa salvo en los cristales.
                    # GT4R lo sumaría encima: las paredes salían blancas (119, 118…).
                    continue
                tcc = info["tcc"]
                clamp_val = info["dw12"]
                if info.get("pasada") is None and info.get("base") and info["dw14"] & ENTORNO and not es_env:
                    continue  # pasada de entorno sin normales: su UV no es la del paquete
                # Aplicar dilatar_alfa() solo a cutouts/blends reales con TCC=1 y ATE GEQUAL/GREATER;
                # nunca a texturas TCC=0 ni a bases ATE=0 donde alpha==0 guarda RGB real opaco.
                ate = dw10 & 1
                atst = (dw10 >> 1) & 7
                usar_dilatada = bool(tcc and ate and atst in (5, 6) and dw8 in (0x00, 0x44))
                if es_env and dw8 == 0:
                    # Cristal de las 0x202 invertidas: entorno opaco que escribe Z; la fachada 0x44 se mezcla encima.
                    fase, mezcla, estado = 0, False, estado_gs(0x44, dw10)
                    modo_tex = 0
                elif es_env:
                    # 0x58 (Cs*Ad + Cd) y 0x54 ((Cs-Cd)*Ad + Cd): GT4R suma por el alfa del framebuffer
                    # (DestAlphaAdd); 0x54 se aproxima igual (cristales de las ventanas).
                    fase, mezcla, estado = 1, True, estado_gs(0x58, dw10)
                    modo_tex = 0
                    if info.get("pasada") is None and info["base"]["dw8"] == 0:
                        # Sobre su base opaca, en el mismo nodo: GT4R solo separa en profundidad las capas
                        # coplanares de un mismo nodo (mark_coplanar_overlays). En otro, el reflejo de la calzada
                        # se perdía en celdas enteras y el asfalto cambiaba de claro a oscuro de golpe (129).
                        fase = 0
                elif dw8 == 0x48:
                    # Destellos superpuestos de la Géode: la mezcla normal oscurece
                    # la fachada al repetir los halos de baja intensidad.
                    if entrada == 117 and tex == 29:
                        continue
                    fase, mezcla, estado = 3, True, estado_gs(0x44, dw10)
                    tcc = 1
                    modo_tex = 2  # variante luminancia -> alfa
                elif dw8 in RESTA:
                    # Cd - Cs*X: GT4R no resta en circuitos. Mezcla normal hacia negro con alfa =
                    # luminancia de la textura x luminancia del vértice (con TCC=0, As era el alfa de vértice
                    # = 128 y la textura casi negra salía como un polígono negro opaco: 116, gs644).
                    fase, mezcla, estado = 2, True, estado_gs(0x44, dw10)
                    tcc = 1
                    modo_tex = 3
                elif dw8 == 0:
                    fase, mezcla, estado = 0, False, estado_gs(0x44, dw10)
                    modo_tex = 1 if usar_dilatada else 0
                else:
                    fase, mezcla, estado = 2, True, estado_gs(dw8, dw10)
                    modo_tex = 1 if usar_dilatada else 0
                    if _calcomania_sin_z(crudas[tex], info, vertices):
                        fase = 3
                # El tipo 3 combina dos ciclos independientes: desplazamiento y pulso.
                indice = info.get("indice")
                tipo, reg = animaciones.get(indice, (0, None))
                scroll = scrolls.get(indice)
                if marco and dw8 in ADITIVAS and not es_env:
                    if movil is not None:
                        # Haces del faro y focos giratorios: los modelos animados sí admiten la suma Cs·As + Cd.
                        fase, mezcla, estado, modo_tex, tcc = 3, True, estado_gs(0x48, dw10), 0, info["tcc"]
                    else:
                        # Suma exacta con mezcla normal: con la luminancia solo en la textura, una luz tenue oscurecía.
                        fase, mezcla, estado, modo_tex, tcc = 3, True, estado_gs(0x44, dw10), 4, 1
                de_pantalla = (scroll and tipo == 2 and movil is None and copias is None and len(pasadas) == 1
                               and (marco and tex == MAR_MARCO or moviles.es_pantalla(crudas[tex], info, *scroll, vertices_scroll[indice])))
                if de_pantalla and dw8 == 0x48:
                    # Los modelos animados sí admiten la suma Cs·As + Cd.
                    fase, mezcla, estado, modo_tex, tcc = 3, True, estado_gs(0x48, dw10), 0, info["tcc"]
                # El alfa que aportaba la VU pasa a la paleta incluso en texturas RGB.
                alfa_pulso = tipo in (1, 9) and not tcc
                if alfa_pulso:
                    tcc = 1
                clave_tex = (tex, tcc, modo_tex, clamp_val)
                if scroll and not de_pantalla:
                    clave_tex = (*clave_tex, ("uv", *scroll, reg if tipo == 3 else None))
                elif tipo in (1, 4, 9):
                    clave_tex = (*clave_tex, ("anim", reg, alfa_pulso))
                if clave_tex not in imagenes_usadas:
                    if modo_tex == 4:
                        imagenes_usadas[clave_tex] = _variante_aditiva(
                            crudas[tex] if info["tcc"] else Image.merge("RGBA", (*crudas[tex].convert("RGB").split(),
                                                                                  Image.new("L", crudas[tex].size, 255))))
                    elif modo_tex == 3:
                        imagenes_usadas[clave_tex] = _variante_resta(crudas[tex])
                    elif modo_tex == 2:
                        if tex not in luminancias:
                            luminancias[tex] = _variante_luminancia(crudas[tex])
                        imagenes_usadas[clave_tex] = luminancias[tex]
                    elif modo_tex == 1:
                        if tex not in dilatadas:
                            dilatadas[tex] = dilatar_alfa(crudas[tex])
                        imagenes_usadas[clave_tex] = dilatadas[tex]
                    else:
                        imagenes_usadas[clave_tex] = crudas[tex]
                    clamps_usados[clave_tex] = clamp_val
                    tccs_usados[clave_tex] = tcc
                    im = imagenes_usadas[clave_tex]
                    if de_pantalla:
                        pass
                    elif scroll:
                        uv = _clut_scroll_uv(im, *scroll)
                        clut_usados[clave_tex] = _clut_pulso(im, reg, uv) if tipo == 3 else uv
                    elif tipo in (1, 4, 9):
                        if alfa_pulso:
                            im = im.copy()
                            im.putalpha(255)
                        anim = _clut_atlas(im, reg) if tipo == 4 else _clut_pulso(im, reg)
                        if anim:
                            clut_usados[clave_tex] = anim
                    elif entrada == 114 and tex == 234 and modo_tex != 2:
                        # Lago exterior (351): sin registro de animación en BG06.
                        clut_usados[clave_tex] = _crear_clut_scroll_agua(im, frame_secs=0.220)
                if marco and tex == MAR_MARCO:
                    # Enthusia funde el rizado con la niebla antes de sumarlo: el mar se aclara a lo lejos. GT4R apaga
                    # la niebla de las capas que suman: se la da una base del color de borrado, sin escribir Z.
                    clave_mar = (FONDO_CIELO, 1, 0, 0)
                    imagenes_usadas[clave_mar] = Image.new("RGBA", (8, 8), "white")
                    clamps_usados[clave_mar], tccs_usados[clave_mar] = 0, 1
                    c = color_borrado(datos)
                    base = [(*v[1], .5, .5, *c, 128) for v in vertices]
                    nodos[2][nodo_bg].setdefault((clave_mar, estado_gs(0x44, dw10), True, False), []).extend(
                        tuple(base[k-2:k+1]) for k in range(2, len(base)) if not vertices[k][0] & 0x8000)
                tira = []
                paridad = 0
                for k, (flag, xyz, (u, v), (r, g, b, a)) in enumerate(vertices):
                    extra = normales[k] if es_env else ()
                    if modo_tex == 3:
                        r, g, b, a = 128, 128, 128, min(128, round((0.299*r + 0.587*g + 0.114*b)))
                    tira.append((*xyz, u/512, v/512, r, g, b, a if mezcla else 128, *extra))
                    if modo_tex == 4:
                        tira[-1] = _vertice_aditivo(tira[-1])
                    if flag & 0x8000:
                        paridad = 0
                        continue
                    if len(tira) < 3:
                        continue
                    a0, b0, c0 = tira[-3:]
                    if paridad & 1:
                        a0, b0 = b0, a0
                    paridad += 1
                    if entrada == 117:
                        # Dos paneles de casas atraviesan la curva del metro 546.
                        if ((offset == 0x37F4B0 and k in (37, 38, 41, 42))
                                or (offset == 0x37EA0C and k in (43, 44, 51, 52))):
                            continue
                        # Los pretiles del túnel inferior sobresalen por encima
                        # del tablero y cierran la calzada superior a 1860 y 1886 m.
                        if (tex == 540 and 0x282008 <= offset <= 0x282EB4
                                and min(a0[1], b0[1], c0[1]) > 4.2):
                            continue
                    # Una transición de terreno (RGB, alfa por vértice) necesita un fondo
                    # opaco antes de dibujar el borde semitransparente. Si se ordena
                    # por textura, el borde escribe Z y deja ver el cielo (Mystic Caveway).
                    opaco = (dw8 == 0x44 and not tcc and dw10 == 0x5360B
                             and min(a0[8], b0[8], c0[8]) >= 128)
                    f = 0 if opaco else fase
                    if de_pantalla:
                        if (indice, nodo_bg) not in pantallas:
                            pantallas[indice, nodo_bg] = moviles.pantalla(*scroll, nodo_bg)
                        grupo = pantallas[indice, nodo_bg].fases[f]
                    elif marco and _reflejo_propio(info):
                        grupo = propios[nodo_bg]
                    else:
                        grupo = nodos[f][nodo_bg] if movil is None else movil.fases[f]
                    grupo.setdefault((clave_tex, estado, mezcla and not opaco, es_env), []).append((a0, b0, c0))
    animados = [m for m in animados if any(m.fases)] + list(pantallas.values())
    moviles.separar_atlas(animados, animaciones, imagenes_usadas, clamps_usados, tccs_usados)
    if copos:
        _, largo, _, _ = eje(datos)
        imagenes_usadas[nevada.CLAVE], clamps_usados[nevada.CLAVE], tccs_usados[nevada.CLAVE] = nevada.textura(), 5, 1
        animados += nevada.moviles_nieve(eje_m, largo, [(a, b) for a, b, t in zonas_fp(datos) if t == 210],
                                         estado_gs(0x44, 0x53001), densidad=copos)
    builder, materiales = banco(
        imagenes_usadas.items(),
        clamps=clamps_usados,
        clut_anims=clut_usados,
        tccs=tccs_usados,
    )
    mojado = {}
    if mojada:
        mojado = _reflejo_mojado(imagenes_usadas, clamps_usados, clut_usados, tccs_usados, nodos, eje_m, eje_kd, visibles,
                                 propios)
        if cielo_bajo:
            from marco_strada import mdls
            mojado[50] = mdls(_cielo_reflejado(cielo_bajo, crudas))
    if animados:
        moviles.reflejos_de_mdls(nodos)
    mundo = _construir_escena(builder, materiales, nodos, animados)
    if animados:
        mundo = moviles.envolver(mundo, animados)
    # Ranuras 2 (carrera), 3 (retrovisor), 4 (dos jugadores) y 8 (fotos).
    lista = visibles.vls0([c for f in nodos for c, g in f.items() if g] + [m.nodo for m in animados])
    mojado |= {k: lista for k in (2, 3, 4, 8)}
    cielos = [_construir_skybox(datos, crudas, entrada=entrada, factor=f) for f in (1.0, ESCALA_ESPEJO)]
    return (mundo, cielos,
            _construir_reflejo(datos, crudas), mojado)


def _construir_escena(builder, materiales, nodos, animados=()):
    """Un nodo por celda y fase; cada grupo lleva su estado GS (ALPHA, TEST) delante de sus chunks.
    Los móviles llevan un nodo cada uno, con todas sus fases detrás de la orden que los traslada."""
    def ordenes(grupos, uv=()):
        programa = []
        for (tex, estado, mezcla, es_env), tris in grupos:
            juego, indice = materiales[tex]
            if es_env:
                paquetes = [(G.vif_packet([x[:9] for x in v], s, blend=mezcla, normals=[x[9:12] for x in v], env=True),
                             indice, len(v), len(s)) for v, s in G.triangles_to_packets(tris)]
            elif uv:
                paquetes = [(G.vif_packet(v, s, blend=mezcla, uv2=[(x[3] + uv[1], x[4] + uv[2]) for x in v]),
                             indice, len(v), len(s)) for v, s in G.triangles_to_packets(tris, 10)]
            else:
                paquetes = [(G.vif_packet(v, s, blend=mezcla), indice, len(v), len(s))
                            for v, s in G.triangles_to_packets(tris)]
            programa.append(estado)
            for j in range(0, len(paquetes), 400):
                programa.append((juego, [builder.add_chunk(G.chunk(paquetes[j:j+400], kind=2 if es_env else 0))]))
        return programa

    def esfera(grupos):
        puntos = np.array([v[:3] for _, tris in grupos for tri in tris for v in tri])
        centro = puntos.mean(0)
        return (*centro, np.linalg.norm(puntos - centro, axis=1).max())

    def ordenar(nodo):
        # Los reflejos, detrás de las bases opacas: se ponderan con el alfa que estas escriben.
        return sorted(nodo.items(), key=lambda kv: (kv[0][3], *kv[0][:2]))

    for fase in nodos:
        for nodo in fase.values():
            if nodo:
                grupos = ordenar(nodo)
                builder.add_node(esfera(grupos), ordenes(grupos))
    for k, movil in enumerate(animados):
        grupos = [g for nodo in movil.fases for g in ordenar(nodo)]
        fijas, *celdas = [ordenes([g for g in grupos if moviles.celda_de(g[0][0]) == c], movil.uv)
                          for c in (None, *range(movil.celdas))]
        *centro, radio = esfera(grupos)
        if movil.giro:
            radio += 2 * math.dist(centro, movil.lugar)
        builder.add_node((*centro, radio + movil.margen), [moviles.programa(k, movil, fijas, celdas)])
    return builder.build()


def construir(builder, materiales, nodos, *, mascara=False, aditivos=()):
    for nodo in nodos.values():
        draws = defaultdict(list)
        for tex, tris in nodo.items():
            juego, indice = materiales[tex]
            paquetes = [(G.vif_packet(v, s, blend=tex in aditivos), indice, len(v), len(s))
                        for v, s in G.triangles_to_packets(tris)]
            for j in range(0, len(paquetes), 400):
                draws[juego].append(builder.add_chunk(G.chunk(paquetes[j:j+400])))
        puntos = np.array([v[:3] for tris in nodo.values() for tri in tris for v in tri])
        centro = puntos.mean(0)
        radio = np.linalg.norm(puntos-centro, axis=1).max()
        programa = sorted(draws.items())
        if mascara:
            # FBMSK: escribir solo el alfa que modula el reflejo.
            programa = [b"\x1b\x25\x24\xff\xff\xff\x00", *programa,
                        b"\x1a\x26\x24\x00\x00\x00\x00"]
        if aditivos:
            programa = [b"\x20\x48\x00", *programa]
        builder.add_node((*centro, radio), programa)
    return builder.build()


SEPARACION_ADELANTAMIENTO = 2.5  # m a cada lado de la trazada para las líneas 1 y 2
SUAVIZADO_LINEA = 30.0           # m de la media móvil de las líneas 1 y 2
MARGEN_BORDE = 1.5               # m que se dejan hasta el borde de la sección


# Marco Strada mojado: {entrada: (m entre la trazada y sus arcos, % de velocidad en curva)}; el resto, como en nieve. Hacen
# falta las dos cosas: con 0,4 m, la galería y la derecha de s = 520 eran un solo arco de 77 m y todos daban en el muro en
# cada vuelta, con cualquier piloto.
IA_MARCO_NOCHE = {120: (.3, 85), 171: (.2, 75)}

CURVA_NIEVE, DIRECCION_NIEVE = 75, 40  # % de velocidad en curva (byte 1) y respuesta de la dirección (byte 3)


def _conjuntos_icerace(ad):
    """Los cuatro conjuntos de pilotos del `crs/icerace.ad` (Ice Arena) del propio GT4 del usuario, ranuras 2 a 5."""
    res = []
    for ranura in struct.unpack_from("<6I", ad)[2:]:
        if not ranura or ranura + 0x80 > len(ad):
            raise ValueError("El .ad no trae conjuntos de pilotos (se espera crs/icerace.ad)")
        res.append(bytearray(ad[ranura:ranura + 34]).ljust(0x80, b"\0"))  # el resto, a cero, como se probó
    return res


def pilotos_lentos(ad, curva=CURVA_NIEVE):
    """Pilotos para nieve o mojado: el segundo conjunto de Ice Arena con otra velocidad en curva y dirección.

    Con los internos de GT4R, los rivales entraban a 100 km/h en la primera curva de la 119 y se abrían contra la valla.
    """
    conjunto = _conjuntos_icerace(ad)[1]
    conjunto[1], conjunto[3] = curva, DIRECCION_NIEVE
    return [bytes(conjunto)] * 4


def pilotos_tierra(ad):
    """Pilotos para tierra: los cuatro de Ice Arena. Con los internos la IA corre más lenta en 130 y 131 y suele tocar
    más el muro."""
    return [bytes(c) for c in _conjuntos_icerace(ad)]


AGARRE_CRESTA = 1.2  # g laterales con los que GT4R calcula las curvas en asfalto (y también en nieve)
FRENADA_CRESTA = 50  # % más de distancia de frenada en esas curvas: se frena ya sobre la cresta, con las ruedas descargadas


def _frenar_en_crestas(pts, wps, s, largo):
    """Baja la velocidad de las curvas que coronan una cuesta con el ajuste por punto de GT4 (km/h).

    GT4R calcula la curva como si fuera llana. En una cresta de curvatura k el coche se aligera v²·k: el límite pasa de
    v² = a·R a v² = a / (1/R + a·k/g). En la 177 (s = 2620, tras un 23 % de subida) entraban a 126 km/h y se empotraban.
    La frenada también se alarga (FRENADA_CRESTA): el Cizeta V16T llegaba a 113 km/h queriendo 90 y se quedaba atrapado.
    """
    n, cerrado = len(wps), s[-1] < largo
    y = np.array([w["P"][1] for w in wps])
    paso = float(np.median(np.diff(s)))
    m = max(1, round(15 / paso))  # curvatura sobre 30 m
    i = np.arange(n)
    ant, sig = (np.roll(i, m), np.roll(i, -m)) if cerrado else (np.clip(i - m, 0, n - 1), np.clip(i + m, 0, n - 1))
    cresta = np.maximum(0, (2 * y - y[ant] - y[sig]) / (m * paso) ** 2)
    if not cerrado:
        cresta[:m] = cresta[-m:] = 0
    xz = np.array([(w["P"][0], w["P"][2]) for w in wps])
    indices = []
    for p in pts:
        # El segmento del punto evita confundir tramos que se cruzan a distinta altura.
        cerca = np.arange(p[3] * R.SEG_WP - 2, (p[3] + 1) * R.SEG_WP + 2) % n
        indices.append(int(cerca[np.argmin(np.hypot(*(xz[cerca] - (p[1], p[2])).T))]))
    res, a = [], AGARRE_CRESTA * 9.8
    for j, p in enumerate(pts):
        if p[0] and p[4]:
            fin = indices[(j + 1) % len(pts)]
            tramo = np.arange(indices[j], fin + (n if fin < indices[j] else 0) + 1) % n
            radio, k = abs(p[4]), float(cresta[tramo].max())
            llano = min(math.sqrt(a * radio), 250 / 3.6)
            ajuste = round((min(llano, math.sqrt(a / (1 / radio + a * k / 9.8))) - llano) * 3.6)
            if ajuste <= -5:
                p = (*p[:6], FRENADA_CRESTA, max(-100, ajuste))
        res.append(p)
    return res


def _bajo_puentes(wps, s, largo, secciones, lateral, holgura=1.5):
    """Índices de `wps` cuyo punto de la línea (a `lateral` m del eje) tiene otro tramo de la pista por encima. GT4R
    busca la carretera de cada punto desde arriba (`course_distance`): bajo un puente le da la distancia del puente, el
    coche se va al muro y se anulan las líneas de adelantamiento (131: s = 580 cruza sobre el túnel de s = 827)."""
    P, Q = (np.array([w[k] for w in wps]) for k in "PQ")
    minimo, maximo = (np.array([f(p[0] for p in sec) for sec in secciones]) for f in (min, max))
    s = np.asarray(s)
    medio = float(np.median(np.diff(s))) / 2
    res = set()
    for i in range(len(P)):
        ds = np.abs(s - s[i])
        if s[-1] < largo:
            ds = np.minimum(ds, largo - ds)
        d = P[i] + Q[i] * lateral[i] - P
        lado = d[:, 0] * Q[:, 0] + d[:, 2] * Q[:, 2]
        frente = np.abs(d[:, 0] * Q[:, 2] - d[:, 2] * Q[:, 0])
        if ((ds > 60) & (d[:, 1] < -2) & (frente < medio + holgura) & (lado > minimo - holgura) & (lado < maximo + holgura)).any():
            res.add(i)
    return res


def lineas_ia(datos, wps, s, n, largo, tol=R.SIMPLE_TOL):
    """Líneas de la IA en nomenclatura nativa de GT4 (índices 1..7):
      - línea 1: adelantamiento por la derecha
      - línea 2: adelantamiento por la izquierda
      - línea 3/4: boxes (None, el circuito no tiene boxes)
      - línea 6: trazada principal (`CSLD`/«RL» de Enthusia; sin ella, el eje)
    Devuelve la lista de 7 líneas en tuplas float32 sin cuantizar (aptas para `G.ai_ad`),
    que también se pueden empaquetar en punto fijo para la ranura 31.

    `wps[i]['Q']` apunta a la derecha y el lateral de Enthusia a la izquierda: se resta.
    """
    def puntos(desplazamientos):
        # En circuitos cerrados, empezar una muestra después de meta. El suavizado
        # puede dejar el primer punto justo detrás de la puerta cero: GT4 le
        # asigna casi una vuelta y las distancias de la línea dejan de crecer.
        cerrado = s[-1] < largo
        vetados = _bajo_puentes(wps, s, largo, secciones, desplazamientos)
        inicio = s[1] if cerrado else 0.
        lineas = [dict(w, path=(float(d),), score=(0., x - inicio))
                  for w, d, x in zip(wps, desplazamientos, s)]
        pts = R.build_simple_points_raw(lineas, n, largo, tol=tol, cerrado=cerrado, vetados=vetados)[0]
        if inicio and pts[-1][3] == 0:
            # Al empezar en la muestra 1, la única muestra del segmento 0
            # que puede cerrar la línea es la 0, justo en meta. GT4 puede
            # leerla como distancia cero después de casi una vuelta (Tsukuba).
            # Reajustar los arcos con muestras intermedias: la puerta queda
            # entre dos puntos, sin retocar los extremos de un arco ya ajustado.
            xyz = np.array([w["P"] for w in wps]) + np.array([w["Q"] for w in wps]) * desplazamientos[:, None]
            medios = (xyz + np.roll(xyz, 1, axis=0)) / 2
            lineas = [dict(w, P=tuple(p), path=(0.,)) for w, p in zip(lineas, medios)]
            pts = R.build_simple_points_raw(lineas, n, largo, tol=tol, vetados=vetados)[0]
        return pts if _circuito_nevado(datos) else _frenar_en_crestas(pts, wps, s, largo)  # en nieve, pilotos_lentos()

    secciones = list(laterales(datos, s))
    rl = linea_carrera(datos)
    if rl is None:
        eje_pts = puntos(np.zeros(n))
        return [eje_pts, eje_pts, None, None, None, eje_pts, None]
    derecha = -np.array([rl(x) for x in s])
    minimo = np.array([min(p[0] for p in sec) for sec in secciones]) + MARGEN_BORDE
    maximo = np.array([max(p[0] for p in sec) for sec in secciones]) - MARGEN_BORDE
    principal = puntos(derecha)
    pasos_s = np.diff(s, append=largo + s[0]) if s[-1] < largo else np.diff(s, append=2 * s[-1] - s[-2])

    def adelantamiento(separacion):
        # El recorte contra el borde deja esquinas: en la primera curva de la 119 salía un arco de 23 m donde la
        # trazada tiene 67, y los coches que la tomaban frenaban a 52 km/h. Una media móvil de SUAVIZADO_LINEA m las
        # redondea.
        d = np.array(suavizar_lateral(np.clip(derecha + separacion, minimo, maximo), pasos_s))
        m = max(1, round(SUAVIZADO_LINEA / 2 / float(np.mean(pasos_s))))
        for _ in range(2):
            d = np.mean([np.roll(d, k) if s[-1] < largo else d[np.clip(np.arange(n) - k, 0, n - 1)] for k in range(-m, m + 1)], axis=0)
        return np.clip(d, minimo, maximo)

    d_der, d_izq = adelantamiento(SEPARACION_ADELANTAMIENTO), adelantamiento(-SEPARACION_ADELANTAMIENTO)
    lado_derecho = puntos(d_der)
    lado_izquierdo = puntos(d_izq)
    return [lado_derecho, lado_izquierdo, None, None, None, principal, None]


def extras_circuito(datos):
    """Genera bloques opcionales de GT4R (slot 35 CRSS, 44 REP4 y 48 escénicas) desde Enthusia."""
    muestras, largo, cerrado, error = eje(datos)
    if error > .01:
        return {}
    nseg = round(largo / 30)
    dist = np.linspace(0, largo, 2 * nseg * R.SEG_WP, endpoint=not cerrado)
    m = np.array(muestras)
    centros = np.column_stack([np.interp(dist, m[:, 0], m[:, k]) for k in (1, 5, 2)])
    zonas = zonas_fp(datos)
    gradas = [(s0, s1) for s0, s1, tipo in zonas if tipo == 211]
    cams = camaras_sec4(datos)
    res = {35: carretera_gt4.sonido_crss(centros, dist, gradas)}
    rep4 = carretera_gt4.repeticion_rep4(largo, cams)
    if rep4 is not None:
        res[44] = rep4
    esc4 = carretera_gt4.escenicas_rep4(largo, cams, centros, dist)
    if esc4 is not None:
        res[48] = esc4
    return res


def _halo_sin_colocar(vertices, info):
    """Halo o destello (`dw14 & 0x20`) en coordenadas locales: un cuadrado plano en Z = 0 centrado en el
    origen. Enthusia lo coloca en tiempo de ejecución (farolas de 118-120 y 132, sol de 135); sin ese
    pivote todos se amontonan en el origen del mundo, que en 135 cae sobre la calzada de salida."""
    if not info["dw14"] & 0x20:
        return False
    xs, ys, zs = zip(*(xyz for _f, xyz, _uv, _c in vertices))
    centro = ((max(xs)+min(xs))/2, (max(ys)+min(ys))/2, (max(zs)+min(zs))/2)
    return max(map(abs, centro)) < .5 and max(zs) - min(zs) < .01


def _cortina_bruma(vertices, info, kd, eje_p, eje_t):
    """Cortina de bruma (ALPHA 0x44): tarjeta vertical que cruza la calzada con el alfa de vértice a 0 en
    sus filas superior e inferior. Enthusia no la muestra al acercarse (volcados de PCSX2 en la meta de la
    117); GT4R la pintaba como un muro gris sin colisión. Marca 0-3 paquetes por circuito. Solo tarjetas verticales: las
    transiciones de calzada en rampa (gs56 en la boca de la cueva de la 130) también tienen alfa 0 arriba y abajo."""
    if info["dw8"] != 0x44:
        return False
    a = np.array([q[1] for q in vertices])
    alfa = np.array([q[3][3] for q in vertices])
    y0, y1 = a[:, 1].min(), a[:, 1].max()
    if y1 - y0 < 1.5 or alfa.max() == 0:
        return False
    if (alfa[a[:, 1] < y0 + .05] != 0).any() or (alfa[a[:, 1] > y1 - .05] != 0).any():
        return False
    # Solo tarjetas verticales: una transici├│n de calzada en pendiente (gs56 en la boca de
    # la cueva de la 130) tambi├®n tiene alfa 0 en sus extremos y cruza el eje.
    normal = np.linalg.svd(a - a.mean(0), full_matrices=False)[2][-1]
    if abs(normal[1]) > .5:
        return False
    dist, idx = kd.query(a[:, [0, 2]])
    if dist.min() > 15:
        return False
    lat = (a[:, 0]-eje_p[idx, 0])*(-eje_t[idx, 1]) + (a[:, 2]-eje_p[idx, 1])*eje_t[idx, 0]
    return lat.min() < -3 and lat.max() > 3


def _bloques_objetos(pc, ids):
    """Rangos (inicio, fin) de la geometría de los objetos BG06 cuyo id (`+0x38 >> 16`, con `+0x3C = 0xFFB8`)
    está en `ids`."""
    bg, fin = struct.unpack_from("<II", pc, 4)
    n_nodos = struct.unpack_from("<H", pc, bg + 16)[0]
    nodos = [(bg + 0x100*i, *struct.unpack_from("<I4xI", pc, bg + 0x100*i + 0x20)) for i in range(n_nodos)]
    inicios = sorted({bg + o for _b, oa, ob in nodos for o in (oa, ob) if o}) + [fin]
    siguiente = dict(zip(inicios, inicios[1:]))
    rangos = []
    for b, oa, ob in nodos:
        f38, f3c = struct.unpack_from("<II", pc, b + 0x38)
        if f3c == 0xFFB8 and f38 >> 16 in ids:
            rangos += [(bg + o, siguiente[bg + o]) for o in (oa, ob) if o]
    return rangos


# Objetos BG06 que Enthusia no dibuja en carrera aunque su ventana de proximidad (flag 0x100000, 0-60 m)
# lo permitiría: tres bloques grises de 20 x 2 x 4,6 m que cruzan la recta final de la 117 (s = 2555, 2609 y
# 2721 m). Comprobado con volcados GS de PCSX2 sobre el paso de cebra (2026-12-21). Sin regla general.
OBJETOS_OCULTOS = {117: {0x162, 0x164, 0x168}}


def _pivote_halo(pc, offset, n):
    """XYZ de mundo del halo: `UNPACK V4-32 @0xFF` (`ff c0 01 6c`) delante del paquete, con 4 floats.
    Comprobado en 118-120, 132 y 135 (en 120 cae a 0,2-0,3 m de la cabeza de cada farola)."""
    q = offset - 32 - 4*n - 4*((n + 1)//2)
    if q < 0 or pc[q:q+4] != b"\xff\xc0\x01\x6c":
        return None
    return struct.unpack_from("<3f", pc, q + 4)


def _colocar_halo(pc, offset, vertices):
    """Halo trasladado a su pivote y en cruz (plano XY y copia en ZY): GT4R no lo orienta a cámara."""
    piv = _pivote_halo(pc, offset, len(vertices))
    if piv is None:
        return None
    px, py, pz = piv
    plano = [(f, (x + px, y + py, z + pz), uv, c) for f, (x, y, z), uv, c in vertices]
    cruz = [(f, (z + px, y + py, x + pz), uv, c) for f, (x, y, z), uv, c in vertices]
    return [plano, cruz]


def _tangentes(p, abierto):
    """Diferencias centradas; en una carretera abierta, sin unir el final con el principio."""
    return np.gradient(p, axis=0) if abierto else np.roll(p, -1, axis=0)-np.roll(p, 1, axis=0)


# Filas de la carretera RNW4: las caras se indexan con 16 bits (17 puntos por fila, 32 caras por intervalo).
MAX_FILAS_RNW4 = 2000


def carretera(datos, *, invertir_filas=False, sectores=None, salida_meta=None, galeria=False, entrada=None,
              tierra=False, superficie=None, cuenta_superficies=None, cuenta_materiales=None, pianos=None, pilotos=None, margen_tierra=True):
    """RNW4, IA y mapa. Con el eje abierto (Dragon Range) la carretera es punto a punto: `salida_meta` da la línea
    de salida y la meta (m) del ELF, que van a la cabecera RNW4 (+0x18, +0x1C)."""
    muestras, largo, cerrado, error = eje(datos)
    # 118 (0,52 m, salto de 0,88° entre dos rectas) y 125 (0,42 m) traen una unión imperfecta en el dato
    # original; con muestras cada 2 m queda un quiebro leve en la carretera.
    if error > 1.0:
        raise ValueError(f"Eje discontinuo ({error:.3f} m)")
    if error > .01:
        print(f"AVISO: unión de tramos del eje con {error:.3f} m de salto", file=sys.stderr)
    abierto = not cerrado
    if abierto and salida_meta is None:
        raise ValueError("Eje abierto sin salida y meta (--indice-elf)")
    # Seis puntos por segmento, como en build_simple_points.
    nseg = round(largo/30)
    n = nseg*R.SEG_WP
    s = np.linspace(0, largo, n, endpoint=abierto)
    m = np.array(muestras)
    p = np.column_stack([np.interp(s, m[:, 0], m[:, k]) for k in (1, 5, 2)])
    t = _tangentes(p, abierto)
    t[:, 1] = 0
    t /= np.linalg.norm(t, axis=1)[:, None]
    q = np.column_stack((-t[:, 2], np.zeros(n), t[:, 0]))
    wps = [dict(P=tuple(p[i]), Q=tuple(q[i]), path=(0.,), score=(0., s[i]), w=(6., 6.))
           for i in range(n)]
    # Prolongar las dos filas originales de POS.
    plazas = sorted(parrilla(datos))
    if invertir_filas:
        plazas = [plazas[i ^ 1] for i in range(len(plazas))]
    slots = []
    for _, x, _, z in plazas:
        i = np.argmin((p[:, 0]-x)**2+(p[:, 2]-z)**2)
        slots.append((x, p[i, 1], z, math.atan2(t[i, 0], t[i, 2])))
    if len(slots) < 2:
        raise ValueError("Se necesitan dos posiciones POS para la parrilla")
    for k in range(len(slots)-2, 6):
        x, y, z, h = slots[k]
        if k < 2:
            slots.append((x-8*math.sin(h), y, z-8*math.cos(h), h))
        else:
            slots.append((2*x-slots[k-2][0], y, 2*z-slots[k-2][2], h))
    # Más muestras para las barreras que para el piloto simple.
    dist = np.linspace(0, largo, min(2*n, MAX_FILAS_RNW4), endpoint=abierto)
    centros = np.column_stack([np.interp(dist, m[:, 0], m[:, k]) for k in (1, 5, 2)])
    tang = _tangentes(centros, abierto)
    normales = np.column_stack((-tang[:, 2], np.zeros(len(dist)), tang[:, 0]))
    normales /= np.linalg.norm(normales, axis=1)[:, None]
    rm = ambiente_rm(datos) or {}
    tuneles = [(s0, s1) for s0, s1, tipo in zonas_fp(datos) if tipo == 210]
    luz = rm.get("luz_tunel_s") or rm.get("luz_s")
    if galeria and luz:
        # RM permanece a plena luz bajo la cubierta de cristal. Usar los
        # límites FP y dos filas de transición para atenuar la luz directa.
        original = luz

        def luz(s):
            interior = max((min(s - a, b - s) for a, b in tuneles), default=0)
            return original(s) * (1 - .45 * min(1, max(0, interior / 5)))

    rm["largo_rm"], rm["abierto"] = largo, abierto
    luz = _luz_cubierta(luz, tuneles, rm)
    cortes = list(sectores) if sectores else [largo / 3.0, 2.0 * largo / 3.0]
    perfiles = list(laterales(datos, dist))
    if entrada == 117:
        for i, (x, y, z) in enumerate(centros):
            centros[i, 1] = _paso_inferior_sena(x, y, z)
    mapa_p = p
    desplazamiento = np.zeros(len(dist))
    if any(not fila[0][0] < 0 < fila[-1][0] for fila in perfiles):
        # CSL puede medir ambos muros desde fuera de la carretera (Sena).
        # Trasladar solo la referencia de RNW4 y el mapa. RL y POS ya están
        # situados respecto del eje original y no deben desplazarse dos veces.
        desplazamiento = np.array([(fila[0][0] + fila[-1][0]) / 2 for fila in perfiles])
        centros += normales * desplazamiento[:, None]
        perfiles = [[(x - delta, y) for x, y in fila]
                    for fila, delta in zip(perfiles, desplazamiento)]
        mapa_p = p + q * np.interp(s, dist, desplazamiento)[:, None]
    anchos = None if pianos is None else _anchos_piano(pianos, dist, desplazamiento, perfiles)
    road = carretera_gt4.carretera(largo, centros, normales, dist, slots, perfiles,
                                   sectores=cortes, luz_s=luz,
                                   tuneles=tuneles, abierto=abierto, tierra=tierra, superficie=superficie, margen_tierra=margen_tierra,
                                   pianos=anchos, obstaculos=obstaculos(datos), cuenta_superficies=cuenta_superficies, cuenta_materiales=cuenta_materiales,
                                   salida=salida_meta[0] if abierto else 0.0, meta=salida_meta[1] if abierto else 0.0)
    tolerancia = IA_MARCO_NOCHE.get(entrada, (R.SIMPLE_TOL,))[0]
    lineas = lineas_ia(datos, wps, s, n, largo, tol=tolerancia)
    lineas_fijas = [
        [G.ai_point(x, z, seg, h, rad, brake_adjust=ba, speed_adjust=sa)
         for (_k, x, z, seg, rad, h, ba, sa) in pts] if pts else None
        for pts in lineas
    ]
    ai = G.ai_lines(lineas_fijas)
    ad = G.ai_ad(lineas, pilotos)
    mapa = R.course_map([(x, z) for x, _, z in (mapa_p if abierto else [*mapa_p, mapa_p[0]])])
    return road, ai, ad, mapa


def _luz_cubierta(luz, tuneles, rm, rampa=6.0):
    """(sol, cielo) por tramo para RNW4 en las zonas cubiertas (FP tipo 210: túneles, cuevas).

    Dentro no llega el sol (GT4R quita la difusa y la sombra del sol del coche con A = 0) y el cielo
    sale del ambiente (id 9-11) y el tinte (id 17-19) de RM frente a los de cielo abierto (el
    percentil 90 de la vuelta). Fuera se conserva `luz` (id 13). Rampa de `rampa` m en cada boca.
    """
    if "sol_s" in rm:
        return _luz_rm(rm, luz)
    if not tuneles:
        return luz
    amb, tin = rm.get("ambiente_s"), rm.get("tinte_s")
    base = luz or (lambda s: 1.0)

    def lum(fn, s):
        return sum(fn(s)) / 3.0 if fn else 1.0

    muestras = np.arange(0.0, max(b for _a, b in tuneles) + 2000.0, 10.0)
    fuera = [s for s in muestras if not any(a0 <= s <= a1 for a0, a1 in tuneles)] or list(muestras)
    ref_amb = float(np.percentile([lum(amb, s) for s in fuera], 90)) or 1.0
    ref_tin = float(np.percentile([lum(tin, s) for s in fuera], 90)) or 1.0

    def f(s):
        dentro = max((min(s - a0, a1 - s) for a0, a1 in tuneles), default=-1.0)
        abierto = base(s)
        if dentro <= -rampa:
            return abierto
        t = min(1.0, (dentro + rampa) / (2 * rampa))  # 0 fuera, 1 a `rampa` m dentro
        cielo = min(1.0, lum(amb, s) / ref_amb) * min(1.0, lum(tin, s) / ref_tin)
        cielo = min(abierto, cielo)
        return (abierto * (1 - t), abierto + (cielo - abierto) * t)
    return f


def _luz_rm(rm, luz=None, ventana=20.0):
    """(sol, cielo) por tramo para RNW4 con las curvas de luz del coche de RM, dentro y fuera de los túneles.

    El sol es la opacidad de su sombra (id 20: 0 bajo túneles, puentes y edificios) y el cielo, la luz principal del
    coche (id 9-11) por su tinte (id 17-19), frente a los tramos al sol (percentil 90), sin pasar de `luz` (id 13). Sin
    el tinte, el coche salía pálido en cuevas y sombras (116, 130). Así el coche no vuelve a pleno sol en los huecos
    entre túneles que Enthusia deja a la sombra (128, de 2432 m a la meta). Media móvil de `ventana` m.
    """
    sol, amb = rm["sol_s"], rm.get("ambiente_s")
    paso = np.arange(0.0, rm["largo_rm"], 2.0)
    maximo = max(map(sol, paso)) or 1.0
    ref = float(np.percentile([sum(amb(s)) for s in paso], 90)) or 1.0 if amb else 1.0
    tin = rm.get("tinte_s")
    ref_tin = float(np.percentile([sum(tin(s)) for s in paso], 90)) or 1.0 if tin else 1.0
    deltas = np.linspace(-ventana / 2, ventana / 2, 9)

    def cielo(s):
        b = min(1.0, sum(amb(s)) / ref) if amb else 1.0
        b *= min(1.0, sum(tin(s)) / ref_tin) if tin else 1.0
        return min(b, luz(s)) if luz else b

    def f(s):
        cerca = [min(max(s + d, 0.0), rm["largo_rm"]) if rm["abierto"] else (s + d) % rm["largo_rm"] for d in deltas]
        a = sum(map(sol, cerca)) / len(cerca) / maximo
        b = sum(map(cielo, cerca)) / len(cerca)
        return min(1.0, a), b
    return f


def ambiente(datos):
    """`ambiente_rm` con la noche y el sol decididos por el cielo.

    id16 = 0 no significa noche: también lo llevan circuitos de día (127, 152 y 153), y la 123, nocturna, no.
    El color de borrado sí los separa: 3-9 en 120, 123, 132, 135 y 154; 28 o más en el resto. Con el sol a menos
    de 5° (Nordschleife, 2°) también se corre con las luces puestas. `niebla_sub2` conserva la regla de id16.
    """
    rm = dict(ambiente_rm(datos) or {})
    rm["niebla_sub2"] = rm.get("es_noche", False)
    sol = sol_cep(datos)
    rm["es_noche"] = sum(color_borrado(datos)) / 3 < 18 or (sol is not None and sol[0] < 5)
    rm["tiene_sol_directo"] = not rm["es_noche"] and "cielo_tinte" in rm
    return rm


def configurar_env(env, datos):
    """Ajusta Env0 a partir de CSLP/RM para día nublado, despejado o noche."""
    rm = ambiente(datos)
    es_noche = rm.get("es_noche", False)
    tiene_sol = rm.get("tiene_sol_directo", False)
    fog_rgb = rm.get("niebla_rgb_s2") if rm["niebla_sub2"] and "niebla_rgb_s2" in rm else rm.get(
        "niebla_rgb", (165 / 255.0, 170 / 255.0, 188 / 255.0)
    )
    flags = struct.unpack_from("<I", env, 0x10)[0]
    # Quitar heat haze (bit 5) y color grade de la plantilla (bit 7).
    flags &= ~((1 << 5) | (1 << 7))
    if es_noche:
        flags |= (1 << 15)   # zona horaria nocturna: enciende faros/pilotos
        flags &= ~(1 << 10)  # sin disco solar de noche
    elif tiene_sol:
        flags &= ~(1 << 15)
        flags |= (1 << 10)   # disco solar y glare en circuitos soleados
    else:
        flags &= ~((1 << 10) | (1 << 15))
    struct.pack_into("<I", env, 0x10, flags)
    far_clip = max(3000.0, float(rm.get("far_clip", 3000.0)))
    struct.pack_into("<f", env, 0x20, far_clip)
    # Escala de color del escenario (+0x38): Enthusia pinta sus colores de vértice tal cual (128 = 1,0).
    # La plantilla nocturna crs/route5 trae 2,0 y Dragon Range salía el doble de claro que en PCSX2
    # (mediana del escenario 46-59 frente a 23-31; cielo 27/43/42 frente a FOGCOL 7/13/14).
    struct.pack_into("<f", env, 0x38, 1.0)
    # Niebla atmosférica (vista principal, retrovisor y reflejo).
    # Enthusia (SLUS_209.67 0x135318, 0x2619b0): FOG = clamp(lineal entre id3 e id5), con id6 = % de
    # niebla desde id5. GT4R (model.vert): F = 255·b + 255·(1−b)·min(W, A)/W, hiperbólica.
    # b iguala el límite lejano y A la visibilidad en el punto medio (id3 + id5)/2.
    fog_ini = float(rm.get("niebla_inicio", 30.0))
    fog_fin = float(rm.get("niebla_fin", 230.0))
    fog_pct = min(100.0, max(0.0, float(rm.get("niebla_min", 30.0))))
    fog_b = (100.0 - fog_pct) / 100.0
    fog_a = max(1.0, (fog_ini + fog_fin) / 4.0)
    if fog_pct <= 0.0 or fog_ini >= far_clip:
        fog_b, fog_a = 1.0, far_clip
    for off_rgb, off_ab in ((0x60, 0x70), (0xA90, 0xAA0), (0xC40, 0xC50)):
        struct.pack_into("<3f", env, off_rgb, *fog_rgb)
        struct.pack_into("<2f", env, off_ab, fog_a, fog_b)
    if es_noche:
        # Ambiente global suave para carrocerías de noche.
        struct.pack_into("<3f", env, 0xEF0, 0.08, 0.08, 0.10)
    else:
        # Luz de coche 0: día nublado o despejado suave.
        struct.pack_into("<4f", env, 0xD0, -2.0, 10.0, 2.0, 0.0)
        struct.pack_into("<4f", env, 0xE0, 0.44, 0.45, 0.49, 1.0)
        struct.pack_into("<4f", env, 0xF0, 0.50, 0.51, 0.54, 1.0)
        struct.pack_into("<4f", env, 0x100, 0.22, 0.23, 0.25, 1.0)
        struct.pack_into("<f", env, 0xA6C, 0.60)
        struct.pack_into("<f", env, 0xA78, 0.85)
        struct.pack_into("<f", env, 0xAB0, 1.15)
    struct.pack_into("<3f", env, 0x980, 1.0, 1.0, 1.0)


# (x, z) del acimut de cep: posición del sol medida desde +Z hacia +X. Comprobado con los halos del cielo de
# 119, 123 y 132 (menos de 1° de diferencia) y con el color de vértice de las fachadas de 115-117, 122, 128 y 129.
SOL_SIGNO = (1.0, -1.0)


def sol_cep(datos):
    """Elevación y acimut del sol (grados) de la SEC 2 `cep` (+0x48/+0x4C), o None.

    SLUS_209.67 forma el nombre `%03d_00.cep` en 0x1D96C0. Los pares +0x50 y +0x58 repiten
    o varían la dirección (90°/0° de noche); se usa el primero.
    """
    secciones = reloc_sections(datos)
    if len(secciones) < 3:
        return None
    a, n = secciones[2]
    cep = datos[a:a+n]
    if len(cep) < 0x50 or cep[4:8] != b"cep\0":
        return None
    return struct.unpack_from("<2f", cep, 0x48)


def _luz_diurna_coches(env, soleado, sol=None):
    """Una luz direccional y su sombra en Env0, sin relleno nocturno de la plantilla."""
    env[0x10] = (env[0x10] & 0xF0) | 1
    struct.pack_into("<3f", env, 0xEF0, 0., 0., 0.)
    direccion = None
    if sol is not None and 5.0 < sol[0] < 89.0:
        e, az = map(math.radians, sol)
        direccion = (SOL_SIGNO[0] * math.cos(e) * math.sin(az), math.sin(e),
                     -SOL_SIGNO[1] * math.cos(e) * math.cos(az))
    if soleado:
        # Referencia de luz diurna: Tsukuba PAL.
        direccion = direccion or (-6., 8., 5.)
        ambiente, difusa, especular = (.30, .31, .33), (1.07, 1.04, 1.02), (1.15, 1.10, 1.)
    else:
        # Luz fría más suave bajo las nubes de Autumn Mountain.
        direccion = direccion or (-5., 8., 4.)
        ambiente, difusa, especular = (.36, .38, .41), (.80, .81, .83), (.78, .80, .84)
    x, y, z = np.array(direccion) / math.hypot(*direccion)
    for i, rgb in enumerate(((x, y, z), ambiente, difusa, especular)):
        struct.pack_into("<3f", env, 0xD0 + 16*i, *rgb)
    # GT4R reconstruye la dirección como normalizar(-shear.x, 1, -shear.z).
    struct.pack_into("<4f", env, 0xA6C, .70 if soleado else .50,
                     -math.degrees(math.asin(y)), math.degrees(math.atan2(x, -z)), 1/y)
    # Disco solar y destello (sun_glare.cpp, SunParams::direction): dirección
    # (-sin az·cos e, sin e, cos az·cos e) con e = +0x9DC y az = +0x9E0; si no, quedaba el de la plantilla.
    struct.pack_into("<2f", env, 0x9DC, math.degrees(math.asin(y)), math.degrees(math.atan2(-x, z)))
    # Luz y sombra al pasar de cielo abierto a zonas cubiertas (RNW4).
    # +0xAB4 = 0: con 0,4, como Trial Mountain, el coche salía pálido en cuevas y sombras (116, 130).
    # +0xAB8 = 0: la sombra del sol depende solo de A (sol), sin quedar a medias en las zonas cubiertas.
    struct.pack_into("<8f", env, 0xAB0, 2. if soleado else 1.4, 0., 0., 0., .5, .3, .8, .7)


def _configurar_env_nublado(env, datos):
    configurar_env(env, datos)


ASFALTO, TIERRA, NIEVE, AGARRE_ALTO, CALLE_LENTO, ADOQUIN_MOJADO, PIANO, CESPED, GRAVA = range(9)
_ADOQUIN = {0x14, 0x15}  # adoquín de Wintertraum: mojado, las ruedas levantan agua en Enthusia
NOMBRES_SUPERFICIE = ("asfalto", "tierra", "nieve")
NOMBRES_CLASE = (*NOMBRES_SUPERFICIE, "agarre alto", "firme lento", "adoquín mojado", "piano", "césped", "grava")
# Tierra con f2 < 0,05: 0x10 (83 %) va con 0x0e en 130 y 131; 0x0c (78 %) es la pista de Wild West Enduro (154)
# y tiene el mismo agarre y traqueteo que 0x0d-0x0f.
_TIERRA_EXTRA = {0x0C, 0x10}
# Wintertraum: la nieve de calzada y la de los márgenes tienen el mismo agarre (68 %)
# aunque difiera la resistencia a la rodadura. Ambas usan el material 5, como la nieve de Chamonix (crs/nursnow).
_NIEVE_SUELTA = {0x16, 0x17}


# Superficies con lluvia y su pareja seca: 120 y 121 (Marco Strada de noche y de día) y 124 y 123 (Tsukuba) tienen
# las mismas franjas con estos índices cambiados. 0x01 comprobado en la RAM de la 124 (agarre 0,984 frente a 1,15).
SECA_DE_MOJADA = {0x01: 0x00, 0x03: 0x02, 0x05: 0x04, 0x07: 0x06, 0x0A: 0x09, 0x0D: 0x0C, 0x19: 0x18, 0x1F: 0x1E}


# En asfalto, por lo que se pisa (texturas bajo cada índice): piano rojo y blanco; hierba y arcenes de tierra;
# grava de las escapatorias (f2 = 0,4 y 1).
_POR_TIPO = {0x18: PIANO, **dict.fromkeys((0x09, 0x0C, 0x0D, 0x0E, 0x0F, 0x10), CESPED), 0x0B: GRAVA, 0x25: GRAVA}


def clase_superficie(fila, indice, asfalto=False):
    """Clase de celda (carretera_gt4) de un índice de la tabla 0x39F948 con su fila (f0..f5, agarre relativo).

    Agarre ≥ 105 % -> agarre alto (material 9); 95-104 % -> asfalto (0); 85-94 % -> material 1 (90 %); por debajo,
    nieve 0x16/0x17, tierra si rueda con f2 ≥ 0,05 o es de los circuitos de tierra y el resto (adoquín 0x14/0x15)
    material 1. El material 6 (mojado, 80 %) no se usa (la lluvia va con road = wet): en GT4R es de tipo 2
    (rules_effects slide_kind: chirrido y salpicaduras de mojado) y ensucia el coche."""
    if indice < 0:  # fuera de las franjas del CSL
        return ASFALTO
    if asfalto and indice in _POR_TIPO:
        return _POR_TIPO[indice]
    agarre, f2 = fila[6], fila[2]
    if indice in _ADOQUIN:
        return ADOQUIN_MOJADO
    if agarre >= 1.045:
        return AGARRE_ALTO
    if agarre >= .945:
        return ASFALTO
    if agarre >= .845:
        return CALLE_LENTO
    if indice in _NIEVE_SUELTA:
        return NIEVE
    if f2 >= .049 or indice in _TIERRA_EXTRA:  # 0,05 en float32 queda en 0,04999…
        return TIERRA
    return CALLE_LENTO


class SuperficiesCSL:
    """Índice de superficie de Enthusia por punto, según las franjas del CSL (trazados.SuperficieCSL)."""

    def __init__(self, datos):
        from trazados import SuperficieCSL
        self.csl = SuperficieCSL(datos)
        m = np.array(eje(datos)[0])
        self.s, self.p = m[:, 0], m[:, [1, 5, 2]]
        t = np.gradient(self.p, axis=0)
        t[:, 1] = 0
        self.t = t / np.linalg.norm(t, axis=1)[:, None]
        self.arbol = cKDTree(self.p * (1, 2, 1))

    def __call__(self, puntos):
        puntos = np.asarray(puntos, float)
        _, k = self.arbol.query(puntos * (1, 2, 1))
        d = puntos - self.p[k]
        t = self.t[k]
        s = self.s[k] + (d * t).sum(1)
        # q = (-tz, 0, tx) apunta a la derecha (laterales); el lateral CSL es positivo a la izquierda.
        lateral = -(d[:, 0]*-t[:, 2] + d[:, 2]*t[:, 0])
        return np.array([self.csl(a, b) for a, b in zip(s, lateral)], int)


def tipo_textura(img):
    """Asfalto, tierra o nieve según el color medio de la textura (sin el color de vértice), o None si no cuenta.

    Enthusia no guarda la superficie (CSL, FP, HO y el ELF revisados; el ELF solo nombra los efectos smoke,
    sandCloud, snowSpray, gravelCloud_e…, sin tabla por circuito). Medido (NTSC, 2026-12-21): tierra marrón de 130
    (s 0,44-0,48, v 0,24-0,36) y su grava clara de la recta (s 0,11-0,15, v 0,50-0,64), arena de 131 (s 0,18-0,24,
    v 0,51-0,70) y 136 (s ~0,4); nieve de 119 en gris puro
    con relieve (s 0,00, v 0,62-0,73, desviación > 0,04); asfalto gris u oscuro (113: s hasta 0,38 pero v 0,15;
    117: s 0,17 con v 0,24) y el blanco liso de 113 (177: s 0,05, sin relieve)."""
    import colorsys
    pix = np.asarray(img.convert("RGB"), float).reshape(-1, 3) / 255
    rgb = pix.mean(0)
    h, s, v = colorsys.rgb_to_hsv(*rgb)
    if v < 0.03:
        return None  # sombras y calcomanías negras
    relieve = float(pix.mean(1).std())
    if s < 0.03 and v >= 0.6 and relieve > 0.04:
        return NIEVE
    if 15/360 <= h <= 65/360 and ((s >= 0.10 and v >= 0.30) or (s >= 0.35 and v >= 0.20)):
        return TIERRA
    return ASFALTO


class Superficies:
    """Superficie de la calzada por punto: voto de los vértices de la escena cercanos según su textura."""

    def __init__(self, datos, ancho=15.0):
        from escenario import con_material
        m = np.array(eje(datos)[0])
        centro = m[:, [1, 5, 2]]
        arbol = cKDTree(centro[:, [0, 2]])
        tipos = {tex: tipo_textura(img) for tex, img in texturas(datos)}
        puntos, etiquetas = [], []
        for _p, vs, tex in con_material(datos):
            if not vs or tipos.get(tex) is None:
                continue
            xyz = np.array([v[1] for v in vs])
            dist, k = arbol.query(xyz[:, [0, 2]])
            ok = (dist < ancho) & (np.abs(xyz[:, 1] - centro[k, 1]) < 1.5)
            puntos.append(xyz[ok])
            etiquetas += [tipos[tex]] * int(ok.sum())
        self.etiquetas = np.array(etiquetas, int)
        self.arbol = cKDTree(np.vstack(puntos) * (1, 2, 1)) if etiquetas else None

    def __call__(self, puntos):
        puntos = np.asarray(puntos, float)
        if self.arbol is None:
            return np.zeros(len(puntos), int)
        q = puntos * (1, 2, 1)
        dist, idx = self.arbol.query(q, k=16, distance_upper_bound=3.0)
        tipos = np.zeros(len(puntos), int)
        for j in range(len(puntos)):
            ok = np.isfinite(dist[j])
            if ok.any():
                tipos[j] = np.bincount(self.etiquetas[idx[j][ok]], minlength=3).argmax()
            else:
                d1, i1 = self.arbol.query(q[j], distance_upper_bound=10.0)
                tipos[j] = self.etiquetas[i1] if np.isfinite(d1) else ASFALTO
        return tipos


# Clases de humo de Env0 (+0x4D0 + 0x44·c; GT4R TyreSmoke: material 3 -> clase 2, 4 -> 3, 5 -> 4). La plantilla
# crs/route5 las trae blancas y opacas para la grava y la tierra; GT4 las adapta por circuito: polvo marrón en
# crs/grandcanyon y blanco en crs/icerace (nieve).
_HUMO_GT4 = {
    "grandcanyon": (
        "2a5c0f3f92c2f53ef628dc3efcff7f3f9999193f656626409999193e0000f041cccccc3d000000000000000000000000"
        "ffff7f3f0000803f00000000000000003c000000",
        "2a5c0f3f8ec2f53ef428dc3e0000803f9999193fcccc2c409999193e0000f041cccccc3d000000000000000000000000"
        "ffff7f3f0000000034a01742000000003c000000",
        "295c0f3f8ec2f53ef428dc3e0000803f3233333fffff3f409999193e0000f041cccccc3d000000000000000000000000"
        "ffff7f3f46c2ab8146c27a351942ab7828000000"),
    "icerace": (
        "f2ff7f3ffdff7f3ffdff7f3ffdff7f3f9999193f656626409999193e0000f041cccccc3d000000000000000000000000"
        "ffff7f3f0000803f00000000000000003c000000",
        "f7ff7f3ffdff7f3ffdff7f3ffdff7f3f9999193fcccc2c409999193e0000f041cccccc3d000000000000000000000000"
        "ffff7f3f0000000034a01742000000003c000000",
        "feff7f3fb4707d3f0800803f0e33733f3233333ffeff7f40ffffff3e0000f041cccccc3d0000000000000000ffffff3e"
        "ffffff3e46c2ab8146c27a351942ab7828000000"),
}


def humo_superficies(env, cuenta):
    """Clases de humo 2-4 de Env0 según las superficies sueltas del circuito (ver carretera_gt4.carretera)."""
    tierra, nieve = cuenta[TIERRA] > 0, cuenta[NIEVE] > 0
    if not (tierra or nieve):
        return
    polvo, blanco = (bytes.fromhex(h) for h in _HUMO_GT4["grandcanyon"]), (bytes.fromhex(h) for h in _HUMO_GT4["icerace"])
    polvo, blanco = list(polvo), list(blanco)
    # Mezcla: nieve 5 (clase 4) blanca; tierra 4/3 (clases 3 y 2) marrón.
    clases = (polvo if tierra else blanco)[:2] + [blanco[2] if nieve else polvo[2]]
    for c, rec in zip((2, 3, 4), clases):
        env[0x4D0 + 0x44*c:0x4D0 + 0x44*(c+1)] = rec


def _circuito_suelto(datos, csl, tabla):
    """Calzada de tierra o nieve: al menos el 15 % del eje (130, 131, 154 y Wintertraum; los de asfalto, nada)."""
    m = np.asarray(eje(datos)[0])
    clases = [clase_superficie(tabla[i] if i >= 0 else None, i) for i in csl(m[:, [1, 5, 2]])]
    return bool(np.isin(clases, (TIERRA, NIEVE)).mean() >= .15)


_FIRMES = (ASFALTO, CALLE_LENTO, AGARRE_ALTO)


def _circuito_de_tierra(datos, csl, tabla):
    """Circuito suelto con más tierra que nieve en el eje (130, 131, 154 y sus inversos; Wintertraum, no)."""
    m = np.asarray(eje(datos)[0])
    clases = [clase_superficie(tabla[i] if i >= 0 else None, i) for i in csl(m[:, [1, 5, 2]])]
    return clases.count(TIERRA) > clases.count(NIEVE)


def _anchos_piano(csl, dist, desplazamiento, perfiles):
    """(izquierdo, derecho) m de piano por fuera de cada borde de la pista (0 sin piano), para que la carretera
    ponga ahí una columna de celdas: con el margen en tercios iguales, un piano de 0,7 m no cae en ningún centro."""
    pasos = np.arange(.05, 4.0, .1)
    anchos = []
    for s, delta, perfil in zip(dist, desplazamiento, perfiles):
        x = np.array(perfil)[:, 0]
        fila = []
        for lado, borde in ((-1, x[x < 0].max()), (1, x[x > 0].min())):
            piano = [SECA_DE_MOJADA.get(i, i) == 0x18 for i in (csl.csl(s, -(borde + lado*d + delta)) for d in pasos)]
            ini = next((k for k in range(5) if piano[k]), None)  # pegado al borde
            if ini is None:
                fila.append(0.)
                continue
            fin = next((k for k in range(ini, len(piano)) if not piano[k]), len(piano))
            fila.append(float(pasos[fin-1] + .05))
        anchos.append(fila)
    return anchos


def _circuito_nevado(datos):
    """Nieve suelta en al menos el 40 % del eje, según las franjas del CSL."""
    csl = SuperficiesCSL(datos)
    if csl.csl.vacio:
        return False
    m = np.asarray(eje(datos)[0])
    return bool(np.isin(csl(m[:, [1, 5, 2]]), list(_NIEVE_SUELTA)).mean() >= .4)


def generar(iso, plantilla, destino, *, entrada=113, etiqueta="enth_autumn_hill",
            nombre="Autumn Hill", indice_elf=1, superficie="auto", copos=None, icerace=None):
    if destino.exists():
        raise FileExistsError(destino)
    datos = Enthusia(iso).read(entrada)
    # auto: superficie por celda de RNW4 según las franjas del CSL (la que lee el juego para cada rueda), o, si el
    # circuito no las trae, según las texturas de la escena (Superficies); asfalto, tierra o nieve: todo el circuito.
    indices = {}  # celdas por índice de Enthusia (antes de limpiarlas)
    pilotos, de_tierra = None, False  # None: los internos de GT4R
    icerace = icerace.read_bytes() if icerace else None
    pianos = None  # las franjas del CSL, en los circuitos de asfalto: pianos, césped y grava propios
    if superficie == "auto":
        _csl = SuperficiesCSL(datos)
        if not _csl.csl.vacio:
            from trazados import tabla_superficies_elf
            tabla = tabla_superficies_elf(iso)
            asfalto = not _circuito_suelto(datos, _csl, tabla)
            pianos = _csl if asfalto else None
            # Circuitos de tierra: el firme duro de Enthusia (0x04, 98 %, en el centro de la cueva de 130/180 y en
            # 75 m de 131/181) y las celdas sin franja salían como asfalto (material 0 o 1), con agarre y sonido de
            # asfalto en GT4R. Pasan a tierra si la textura de la escena es tierra; si no, se quedan como están.
            _tex = Superficies(datos) if not asfalto and _circuito_de_tierra(datos, _csl, tabla) else None
            de_tierra = _tex is not None

            def por_celda(pts):
                idx = _csl(pts)
                for i in idx:
                    indices[int(i)] = indices.get(int(i), 0) + 1
                # Con lluvia, la clase es la de la superficie seca: el agarre mojado lo pone GT4R (road = wet).
                idx = [SECA_DE_MOJADA.get(int(i), int(i)) for i in idx]
                clases = np.array([clase_superficie(tabla[i] if i >= 0 else None, i, asfalto) for i in idx], int)
                if _tex is not None:
                    firme = np.isin(clases, _FIRMES)
                    if firme.any():
                        clases[np.flatnonzero(firme)[np.asarray(_tex(np.asarray(pts)[firme])) == TIERRA]] = TIERRA
                return clases
        else:
            # Reserva por textura. La nieve detectada se queda en asfalto (agarre de Enthusia, ver clase_superficie).
            _sup = Superficies(datos)

            def por_celda(pts):
                tipos = np.asarray(_sup(pts))
                return np.where(tipos == NIEVE, ASFALTO, tipos)
    else:
        tipo = NOMBRES_SUPERFICIE.index(superficie)
        por_celda = lambda pts: np.full(len(pts), tipo)  # noqa: E731
    cuenta = np.zeros(len(NOMBRES_CLASE), int)  # celdas de RNW4 por clase, tras limpiarlas (carretera_gt4)
    materiales = {}  # celdas por material RNW4
    tpl = G.slots_of(plantilla.read_bytes())
    env = bytearray(tpl[32])
    if env[:4] != b"Env0":
        raise ValueError("Falta Env0 en la plantilla")
    _configurar_env_nublado(env, datos)
    rm_env = ambiente(datos)
    if not rm_env.get("es_noche", False):
        _luz_diurna_coches(env, soleado=rm_env.get("tiene_sol_directo", False), sol=sol_cep(datos))
    if copos is None:
        copos = nevada.DENSIDAD if _circuito_nevado(datos) else 0.
    mundo, (skybox, cielo_espejo), reflejo, mojado = escena(datos, entrada=entrada, copos=copos)
    if 9 in mojado:
        # Activar el reflejo (también de los coches) con el buffer de Marco Strada.
        struct.pack_into("<I", env, 0x10, struct.unpack_from("<I", env, 0x10)[0] | (1 << 16))
        struct.pack_into("<3I", env, 0xc24, 256, 128, 2)
        # Compuesto a intensidad completa (Cs·Ad): la plantilla lo deja a la mitad.
        struct.pack_into("<4f", env, 0xc10, 1., 1., 1., 1.)
    nevado = _circuito_nevado(datos)
    if (nevado or de_tierra or entrada in IA_MARCO_NOCHE) and icerace is None:
        print("AVISO: circuito de nieve, tierra o mojado sin --pilotos-icerace: los rivales tocarán más el muro", file=sys.stderr)
    elif nevado or entrada in IA_MARCO_NOCHE:
        pilotos = pilotos_lentos(icerace, IA_MARCO_NOCHE.get(entrada, (None, CURVA_NIEVE))[1])
    elif de_tierra:
        pilotos = pilotos_tierra(icerace)
    cortes = sectores_elf(iso, indice_elf) if indice_elf is not None else []
    salida_meta = salida_meta_elf(iso, indice_elf) if indice_elf is not None else None
    abierto = not eje(datos)[2]
    road, ai, ad, mapa = carretera(datos, sectores=cortes, salida_meta=salida_meta, pilotos=pilotos,
                                   galeria=entrada == 121, entrada=entrada, superficie=por_celda,
                                   cuenta_superficies=cuenta, cuenta_materiales=materiales, pianos=pianos, margen_tierra=not de_tierra)
    total = cuenta.sum() or 1
    if indices:
        n_idx = sum(indices.values())
        print("Índice de Enthusia por celda (CSL): " + ", ".join(
            f"{'sin franja' if i < 0 else f'0x{i:02x}'} {100*c/n_idx:.1f} %" for i, c in sorted(indices.items())))
    print("Superficie por celda: " + ", ".join(f"{n} {100*c/total:.0f} %" for n, c in zip(NOMBRES_CLASE, cuenta) if c))
    print("Material RNW4 por celda: " + ", ".join(f"{m}: {100*c/total:.1f} %" for m, c in sorted(materiales.items())))
    # Ficha: la superficie suelta (tierra o nieve) si cubre al menos el 40 % de las celdas.
    suelta = TIERRA if cuenta[TIERRA] >= cuenta[NIEVE] else NIEVE
    clave = {TIERRA: "dirt", NIEVE: "snow"}[suelta] if cuenta[suelta] / total >= 0.4 else None
    humo_superficies(env, cuenta)
    if cuenta[CESPED]:
        # Al derrapar en la hierba no se levanta polvo marrón: clase de humo 1 (material 2) sin opacidad.
        struct.pack_into("<f", env, 0x4D0 + 0x44 + 0x0C, 0.)
    if cuenta[ADOQUIN_MOJADO]:
        # Clase de humo 5 (agua); la mezcla general se queda como está para no cambiar el polvo de nieve.
        # Más opaca que en tsukuba_wet (0,07): allí la mezcla es aditiva y toda la pista salpica.
        from marco_strada import SPRAY_AGUA
        struct.pack_into("<10f", env, 0x4D0 + 0x44*5, .9, .9, .9, .5, *SPRAY_AGUA[4:])
    lluvia = not clave and sum(c for i, c in indices.items() if i in SECA_DE_MOJADA) >= .4 * sum(indices.values()) > 0
    if lluvia:
        from marco_strada import _configurar_spray_mojado, _marcar_mojado
        road = _marcar_mojado(road)
        _configurar_spray_mojado(env)
        print("Pista mojada: road = wet")
    slots = {k: tpl[k] for k in (21, 23, 24, 26, 37, 38, 39, 40) if k in tpl}
    slots.update({1: mundo, 55: road, 31: ai, 32: bytes(env), 33: mapa})
    slots.update(extras_circuito(datos))
    slots.update(mojado)
    if skybox is not None:
        slots.update({21: skybox, 23: skybox, 24: cielo_espejo})
    if reflejo is not None:
        slots[23] = reflejo  # el cielo propio del reflejo de los coches
    crs = destino / f"files/crs/{etiqueta}"
    crs.parent.mkdir(parents=True)
    crs.write_bytes(carretera_gt4.circuito(slots))
    crs.with_suffix(".ad").write_bytes(ad)
    sec_txt = "/".join(f"{int(round(x))}" for x in cortes) if cortes else "auto"
    rm = ambiente(datos)
    momento = "nocturno" if rm.get("es_noche") else "soleado" if rm.get("tiene_sol_directo") else "nublado"
    trazado = (f"punto a punto de {salida_meta[1] - salida_meta[0]:.0f} m (necesita la rama mod-course-point-to-point "
               f"del fork de GT4R para acabar en la meta), " if abierto else "")
    (destino / "mod.ini").write_text(
        f"[mod]\nname = {nombre} (Enthusia)\nversion = 0.9\n"
        f"description = {nombre} (entrada {entrada}): {trazado}skybox propio y ambiente {momento}, parciales "
        f"({sec_txt} m), eco de túnel, público CRSS, cámaras REP4 e IA .ad ({etiqueta}).\n",
        encoding="utf-8")
    # Ficha del circuito: la carrera rápida del fork (PR #687) lo lista con este nombre y parrilla.
    ficha = destino / f"courses/{etiqueta}.ini"
    ficha.parent.mkdir(parents=True, exist_ok=True)
    # way = 1 (como COURSE +0x12 de GT4): trazado punto a punto, la carrera acaba en la meta del RNW4.
    # surface = dirt / snow: circuito suelto de tipo 2 o 3 (course_recipe.cpp).
    # Arcade elige neumáticos de tierra o nieve; cada rueda sigue leyendo el material de RNW4.
    ficha.write_text(f"[course]\nname = {nombre}\ncars = 6\n" + (f"surface = {clave}\n" if clave else "")
                     + ("way = 1\n" if abierto else "")
                     # Neumáticos, agarre, sonido y salpicaduras de mojado de GT4R.
                     + ("[conditions]\nroad = wet\n" if lluvia else ""), encoding="utf-8")
    print(crs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("plantilla", type=Path)
    parser.add_argument("destino", type=Path)
    parser.add_argument("--entrada", type=int, default=113, help="Índice de entrada Enthusia (113=Autumn Hill, 114=Autumn Mountain)")
    parser.add_argument("--etiqueta", default="enth_autumn_hill", help="Etiqueta del circuito en crs/ y courses/")
    parser.add_argument("--nombre", default="Autumn Hill", help="Nombre visible del circuito")
    parser.add_argument("--indice-elf", type=int, default=1, help="Índice en la tabla de sectores 0x37ff90 de SLUS_209.67")
    parser.add_argument("--superficie", choices=("auto", *NOMBRES_SUPERFICIE), default="auto",
                        help="Superficie de la calzada; auto: por celda de RNW4 según las franjas de superficie del "
                             "CSL (o las texturas de la escena si no las hay)")
    parser.add_argument("--copos", type=float, help="Nieve que cae, en copos/m³ (0: sin copos; por defecto, "
                        f"{nevada.DENSIDAD} en los circuitos nevados y ninguno en el resto)")
    parser.add_argument("--pilotos-icerace", "--pilotos-nieve", type=Path, dest="icerace",
                        help="crs/icerace.ad extraído de tu GT4: pilotos para los circuitos de nieve, tierra y Marco Strada mojado")
    args = parser.parse_args()
    from agrupar_mods import exportar_circuito
    exportar_circuito(generar, args.iso, args.plantilla, args.destino, args.etiqueta,
                      entrada=args.entrada, etiqueta=args.etiqueta, nombre=args.nombre, indice_elf=args.indice_elf,
                      superficie=args.superficie, copos=args.copos, icerace=args.icerace)
