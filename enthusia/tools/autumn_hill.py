"""Banco de Drive: escenario BG06 y superficie provisional sobre el eje CSL."""
import argparse
from collections import defaultdict
import math
from pathlib import Path
import struct
import sys

import numpy as np
from PIL import Image

from escenario import ENTORNO, con_material_info, con_pasadas, estado_gs, rangos_bg06, reflejo_bg06
import carretera_gt4
from texturas_bg import dilatar_alfa, texturas
from trazados import (
    Enthusia, ambiente_rm, camaras_sec4, eje, laterales, linea_carrera,
    parrilla, salida_meta_elf, sectores_elf, suavizar_lateral, zonas_fp,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "gt4r" / "comun" / "tools"))
import gt3course as G
import trk2gt3 as R


def _crear_clut_scroll_agua(im, *, cols=16, rows=16, frame_secs=0.075, sentido=1,
                            brillo=1.0, alfa_escala=1.0):
    """Genera (indices_u8, frames_rgba, frame_secs) para animar una textura de agua/cascada con Tex1 CLUT.

    Divide la textura en cols x rows = 256 celdas y desplaza la paleta verticalmente en bucle continuo.
    Con avg_dy/dv > 0 (cascada), sentido=+1 pone en `row` el color de `(row + f) % rows`, moviendo el
    agua hacia v decreciente (hacia abajo en el mundo).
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
                pal[c * rows + r] = base[c, src_r]
        frames.append(pal.tobytes())
    return indices, frames, frame_secs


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


def _construir_skybox(datos, imagenes_dict, *, entrada=None):
    """Construye el GTM1 del skybox original de Enthusia (nodo 0 +0x20 de BG06) respetando (capa, orden).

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
        if entrada == 117 and info["dw8"] == 0x48:
            # Los halos aditivos del cielo no admiten la mezcla normal de GT4R.
            continue
        orden = info["orden"]
        clave = (capa, orden, tex)
        estados.setdefault(clave, (info["dw8"], info["dw10"]))
        tiene_alfa = any(v[3][3] < 128 for v in vertices)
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
    # girada 180° y sin el desvanecimiento de los extremos (opaca). Si la cobertura no es de media
    # vuelta, se pinta antes una cúpula opaca con el degradado de color de esas capas (media de la
    # fila de textura de cada anillo x color de vértice), para no dejar ver el negro de GT4R.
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
    altas = {k: acimut(tris) for k, (tris, _) in grupos.items()
             if tris and max(v[1] for t in tris for v in t) > 5.0 * 10.0}
    parciales = [k for k, cob in altas.items() if cob.sum() < 300]
    cobertura = np.logical_or.reduce([altas[k] for k in parciales]).sum() if parciales else 360
    if entrada == 117:
        # La cúpula del Sena se desvanece aun cubriendo 360°. Reconstruir
        # el color de fondo con sus anillos, sin incluir las nubes pequeñas.
        parciales = [k for k in altas if max(v[1] for t in grupos[k][0] for v in t) > 200.]
        cobertura = 0 if parciales else cobertura
    if 170 <= cobertura <= 200:
        for k in parciales:
            tris = [tuple((*v[:8], 128) for v in tri) for tri in grupos[k][0]]
            grupos[k] = [tris + [tuple((-v[0], v[1], -v[2], *v[3:]) for v in tri) for tri in tris], False]
    elif cobertura < 300:
        # De noche (182, Dragon Range: solo un panel de unos 70° con la ciudad, nubes y luna) el resto del
        # cielo es el color de borrado del juego; se toma el de la niebla de CSLP/RM (casi negro) en vez
        # del degradado de las capas, que daba un techo gris.
        rm = ambiente_rm(datos) or {}
        niebla = rm.get("niebla_rgb_s2") or rm.get("niebla_rgb") if rm.get("es_noche") else None
        anillos = defaultdict(list)  # y redondeada -> [(radio xz, rgb)]
        for k in parciales:
            filas = np.asarray(imagenes_dict[k[2]].convert("RGB"), dtype=np.float32).mean(axis=1)
            for tri in grupos[k][0]:
                for v in tri:
                    fila = filas[int((v[4] % 1.0) * len(filas)) % len(filas)]
                    color = np.array(niebla) * 255.0 if niebla else fila * np.array(v[5:8]) / 128.0
                    anillos[round(v[1])].append((math.hypot(v[0], v[2]), color))
        niveles = sorted((y, np.mean([r for r, _ in m]), np.mean([c for _, c in m], axis=0)) for y, m in anillos.items())
        niveles.append((niveles[-1][0] + 25.0, 0.0, niveles[-1][2]))   # cenit
        niveles.insert(0, (niveles[0][0] - 80.0, niveles[0][1], niveles[0][2]))  # faldón
        fondo = []
        pasos = 32
        for (y0, r0, c0), (y1, r1, c1) in zip(niveles, niveles[1:]):
            for j in range(pasos):
                a0, a1 = 2 * math.pi * j / pasos, 2 * math.pi * (j + 1) / pasos
                def p(y, r, c, a):
                    rgb = [int(min(255, max(0, round(x * 128 / 255)))) for x in c]
                    return (r * math.cos(a), y, r * math.sin(a), 0.5, 0.5, *rgb, 128)
                q00, q01, q10, q11 = p(y0, r0, c0, a0), p(y0, r0, c0, a1), p(y1, r1, c1, a0), p(y1, r1, c1, a1)
                fondo += [(q00, q10, q01), (q01, q10, q11)]
        imagenes_dict = {**imagenes_dict, FONDO_CIELO: Image.new("RGBA", (8, 8), "white")}
        grupos[(0, -1, FONDO_CIELO)] = [fondo, False]

    # Cerrar el cenit sobre la capa más alta (la cúpula, opaca o con alfa como las nubes de 121) y el
    # faldón inferior sobre la capa base opaca. Nunca sobre una banda del horizonte: en 121 la silueta
    # de la ciudad gs123 (opaca, y <= 1,3 m) cerraba un cono que tapaba todo el cielo.
    base_layer = min(c for c, _, _ in grupos)
    base_claves = [k for k in sorted(grupos) if k[0] == base_layer and grupos[k][0] and not grupos[k][1]]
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
    if verts_base:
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

    ids = sorted({tex for _, _, tex in grupos})
    # Clamp V solo en texturas del skybox cuyos UV están en [0, 1]; si salen de rango (p. ej. gs188 en 114
    # con v=-0.67..1.00) se deja en repeat para evitar franjas planas en el cenit.
    clamps_sky = {}
    for i in ids:
        vs_i = [v[4] for (_, _, t), (tris, _) in grupos.items() if t == i for tri in tris for v in tri]
        if vs_i and min(vs_i) >= -0.02 and max(vs_i) <= 1.02:
            clamps_sky[i] = 0x04
    builder, mats = banco(((i, imagenes_dict[i]) for i in ids), clamps=clamps_sky if clamps_sky else None)
    programa = []
    # Respetar exactamente el orden (capa, orden) de BG06 (sorted(grupos) lo garantiza; el fondo de
    # cielo usa capa 0 y va el primero). Cada grupo lleva el estado GS de su material:
    # sin TEST, GT4R aplica su prueba por defecto (GREATER 0x20, AFAIL KEEP) y descarta en seco los
    # fragmentos de alfa baja; eso hacía los trapecios y triángulos del horizonte (121: gs434, alfa de
    # vértice 70 -> 0) y las franjas de las nubes y montañas (gs361/gs362, gs199 en 114). Las capas del
    # cielo llevan TEST 0x5360b (GEQUAL 0x60, AFAIL RGB_ONLY): lo que falla se pinta igual, sin Z.
    for clave in sorted(grupos):
        tris, es_blend = grupos[clave]
        if not tris:
            continue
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
        programa.append(estado_gs(dw8 if es_blend else 0x44, dw10, restaurar_z=False) + b"\x25")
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


def escena(datos, *, entrada=113):
    """Escenario BG06 (ranura 1) y skybox con el estado GS de cada material y las dos pasadas 0x202."""
    sky_rng, _ = rangos_bg06(datos)
    refl_rng = reflejo_bg06(datos)
    crudas = dict(texturas(datos))
    dilatadas = {}
    luminancias = {}
    clut_anims = {}
    if entrada == 114:
        # Animación nativa Tex1 CLUT solo en la cascada (gs274, 16x16 suave) y el lago (gs234).
        # gs167 es niebla/bruma del bosque y lago (cortinas de 50 m en n205..n210): se deja en CT32 original.
        for tid, secs, sentido, brillo, alfa_esc in (
            (274, 0.075, 1, 1.15, 1.18),  # cascada principal: blanca y continua sobre la roca
            (234, 0.220, 1, 1.00, 1.00),  # lago exterior
        ):
            if tid in crudas:
                clut_anims[tid] = _crear_clut_scroll_agua(
                    crudas[tid], cols=16, rows=16, frame_secs=secs,
                    sentido=sentido, brillo=brillo, alfa_escala=alfa_esc,
                )
    # Grupos por celda de 180 m y por (fase, clave_tex, estado GS, mezcla, entorno). Fases en el orden
    # de dibujo de GT4R: 0 bases opacas (escriben el alfa del framebuffer: máscara de reflejo de la
    # calzada y las ventanas), 1 reflejos de entorno ponderados por ese alfa (ALPHA 0x58), 2 mezclas
    # (0x44 y otras) y 3 aditivas 0x48, que GT4R mezcla como normales (alfa = luminancia).
    nodos = [defaultdict(lambda: defaultdict(list)) for _ in range(4)]
    imagenes_usadas = {}  # clave_tex -> Image
    clamps_usados = {}    # clave_tex -> GS CLAMP literal de BG06
    tccs_usados = {}      # clave_tex -> TEX0.TCC (0=RGB, 1=RGBA)
    clut_usados = {}      # clave_tex -> clut_anim
    for offset, vertices, normales, pasadas in con_pasadas(datos):
        if not vertices or _en_rango(offset, sky_rng) or _en_rango(offset, refl_rng):
            continue
        # Máscara de capas BG06 (bits 0..3): bit 0 = vista principal 1P de máximo detalle.
        # Filtra automáticamente capas pares (2, 4, 8: LODs/vistas alternativas) sin perder
        # bloques +0x28 con bit 0 activo (p. ej. capa 11/15 en otros circuitos).
        capa = pasadas[0][1]["capa"]
        if (capa & 1) == 0:
            continue
        if entrada == 117:
            # Telones lejanos de árboles situados en plena recta de meta.
            if offset in (0x40001C, 0x400184):
                continue
            vertices = [(f, (x, _paso_inferior_sena(x, y, z), z), uv, rgba)
                        for f, (x, y, z), uv, rgba in vertices]
        # El telón GS197 del pueblo cruza la calzada a s=448 m (Z=-415).
        # Retrasarlo entero más allá del extremo del eje (Z=-433), sin
        # alterar los otros seis telones que comparten la textura.
        if entrada == 114 and offset == 0x2D2DE4 and pasadas[0][0] == 197:
            vertices = [(f, (x, y, z - 75), uv, rgba) for f, (x, y, z), uv, rgba in vertices]
        for tex, info, es_env in pasadas:
            if tex not in crudas:
                continue
            dw8, dw10 = info["dw8"], info["dw10"]
            tcc = info["tcc"]
            clamp_val = info["dw12"]
            if info.get("pasada") is None and info.get("base") and info["dw14"] & ENTORNO and not es_env:
                continue  # pasada de entorno sin normales: su UV no es la del paquete
            # Aplicar dilatar_alfa() solo a cutouts/blends reales con TCC=1 y ATE GEQUAL/GREATER;
            # nunca a texturas TCC=0 ni a bases ATE=0 donde alpha==0 guarda RGB real opaco.
            ate = dw10 & 1
            atst = (dw10 >> 1) & 7
            usar_dilatada = bool(tcc and ate and atst in (5, 6) and dw8 in (0x00, 0x44))
            if es_env:
                # 0x58 (Cs*Ad + Cd) y 0x54 ((Cs-Cd)*Ad + Cd): GT4R suma por el alfa del framebuffer
                # (DestAlphaAdd); 0x54 se aproxima igual (cristales de las ventanas).
                fase, mezcla, estado = 1, True, estado_gs(0x58, dw10)
                modo_tex = 0
            elif dw8 == 0x48:
                fase, mezcla, estado = 3, True, estado_gs(0x44, dw10)
                tcc = 1
                modo_tex = 2  # variante luminancia -> alfa
            elif dw8 == 0:
                fase, mezcla, estado = 0, False, estado_gs(0x44, dw10)
                modo_tex = 1 if usar_dilatada else 0
            else:
                fase, mezcla, estado = 2, True, estado_gs(dw8, dw10)
                modo_tex = 1 if usar_dilatada else 0
            clave_tex = (tex, tcc, modo_tex, clamp_val)
            if clave_tex not in imagenes_usadas:
                if modo_tex == 2:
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
                if tex in clut_anims and modo_tex != 2:
                    clut_usados[clave_tex] = clut_anims[tex]
            tira = []
            paridad = 0
            for k, (flag, xyz, (u, v), (r, g, b, a)) in enumerate(vertices):
                extra = normales[k] if es_env else ()
                tira.append((*xyz, u/512, v/512, r, g, b, a if mezcla else 128, *extra))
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
                celda = tuple(math.floor((a0[k2]+b0[k2]+c0[k2])/180) for k2 in (0, 2))
                nodos[fase][celda][(clave_tex, estado, mezcla, es_env)].append((a0, b0, c0))
    builder, materiales = banco(
        imagenes_usadas.items(),
        clamps=clamps_usados,
        clut_anims=clut_usados,
        tccs=tccs_usados,
    )
    return (_construir_escena(builder, materiales, nodos), _construir_skybox(datos, crudas, entrada=entrada),
            _construir_reflejo(datos, crudas))


def _construir_escena(builder, materiales, nodos):
    """Un nodo por celda y fase; cada grupo lleva su estado GS (ALPHA, TEST) delante de sus chunks."""
    for fase in nodos:
        for nodo in fase.values():
            if not nodo:
                continue
            programa = []
            for (tex, estado, mezcla, es_env), tris in sorted(nodo.items(), key=lambda kv: kv[0][:2]):
                juego, indice = materiales[tex]
                if es_env:
                    paquetes = [(G.vif_packet([x[:9] for x in v], s, blend=True, normals=[x[9:12] for x in v], env=True),
                                 indice, len(v), len(s)) for v, s in G.triangles_to_packets(tris)]
                else:
                    paquetes = [(G.vif_packet(v, s, blend=mezcla), indice, len(v), len(s))
                                for v, s in G.triangles_to_packets(tris)]
                programa.append(estado)
                for j in range(0, len(paquetes), 400):
                    programa.append((juego, [builder.add_chunk(G.chunk(paquetes[j:j+400], kind=2 if es_env else 0))]))
            puntos = np.array([v[:3] for tris in nodo.values() for tri in tris for v in tri])
            centro = puntos.mean(0)
            radio = np.linalg.norm(puntos - centro, axis=1).max()
            builder.add_node((*centro, radio), programa)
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
MARGEN_BORDE = 1.5               # m que se dejan hasta el borde de la sección


def lineas_ia(datos, wps, s, n, largo):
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
        lineas = [dict(w, path=(float(d),)) for w, d in zip(wps, desplazamientos)]
        return R.build_simple_points_raw(lineas, n, largo)[0]

    rl = linea_carrera(datos)
    if rl is None:
        eje_pts = puntos(np.zeros(n))
        return [eje_pts, eje_pts, None, None, None, eje_pts, None]
    derecha = -np.array([rl(x) for x in s])
    secciones = list(laterales(datos, s))
    minimo = np.array([min(p[0] for p in sec) for sec in secciones]) + MARGEN_BORDE
    maximo = np.array([max(p[0] for p in sec) for sec in secciones]) - MARGEN_BORDE
    principal = puntos(derecha)
    pasos_s = np.diff(s, append=largo + s[0]) if s[-1] < largo else np.diff(s, append=2 * s[-1] - s[-2])
    d_der = np.clip(suavizar_lateral(np.clip(derecha + SEPARACION_ADELANTAMIENTO, minimo, maximo), pasos_s), minimo, maximo)
    d_izq = np.clip(suavizar_lateral(np.clip(derecha - SEPARACION_ADELANTAMIENTO, minimo, maximo), pasos_s), minimo, maximo)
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


def _tangentes(p, abierto):
    """Diferencias centradas; en una carretera abierta, sin unir el final con el principio."""
    return np.gradient(p, axis=0) if abierto else np.roll(p, -1, axis=0)-np.roll(p, 1, axis=0)


# Filas de la carretera RNW4: las caras se indexan con 16 bits (17 puntos por fila, 32 caras por intervalo).
MAX_FILAS_RNW4 = 2000


def carretera(datos, *, invertir_filas=False, sectores=None, salida_meta=None, galeria=False, entrada=None):
    """RNW4, IA y mapa. Con el eje abierto (Dragon Range) la carretera es punto a punto: `salida_meta` da la línea
    de salida y la meta (m) del ELF, que van a la cabecera RNW4 (+0x18, +0x1C)."""
    muestras, largo, cerrado, error = eje(datos)
    if error > .01:
        raise ValueError("Eje discontinuo")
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

    cortes = list(sectores) if sectores else [largo / 3.0, 2.0 * largo / 3.0]
    perfiles = list(laterales(datos, dist))
    if entrada == 117:
        for i, (x, y, z) in enumerate(centros):
            centros[i, 1] = _paso_inferior_sena(x, y, z)
    mapa_p = p
    if any(not fila[0][0] < 0 < fila[-1][0] for fila in perfiles):
        # CSL puede medir ambos muros desde fuera de la carretera (Sena).
        # Trasladar solo la referencia de RNW4 y el mapa. RL y POS ya están
        # situados respecto del eje original y no deben desplazarse dos veces.
        desplazamiento = np.array([(fila[0][0] + fila[-1][0]) / 2 for fila in perfiles])
        centros += normales * desplazamiento[:, None]
        perfiles = [[(x - delta, y) for x, y in fila]
                    for fila, delta in zip(perfiles, desplazamiento)]
        mapa_p = p + q * np.interp(s, dist, desplazamiento)[:, None]
    road = carretera_gt4.carretera(largo, centros, normales, dist, slots, perfiles,
                                   sectores=cortes, luz_s=luz,
                                   tuneles=tuneles, abierto=abierto,
                                   salida=salida_meta[0] if abierto else 0.0, meta=salida_meta[1] if abierto else 0.0)
    lineas = lineas_ia(datos, wps, s, n, largo)
    lineas_fijas = [
        [G.ai_point(x, z, seg, h, rad, brake_adjust=ba, speed_adjust=sa)
         for (_k, x, z, seg, rad, h, ba, sa) in pts] if pts else None
        for pts in lineas
    ]
    ai = G.ai_lines(lineas_fijas)
    ad = G.ai_ad(lineas)
    mapa = R.course_map([(x, z) for x, _, z in (mapa_p if abierto else [*mapa_p, mapa_p[0]])])
    return road, ai, ad, mapa


def configurar_env(env, datos):
    """Ajusta Env0 a partir de CSLP/RM para día nublado, despejado o noche."""
    rm = ambiente_rm(datos) or {}
    es_noche = rm.get("es_noche", False)
    tiene_sol = rm.get("tiene_sol_directo", False)
    fog_rgb = rm.get("niebla_rgb_s2") if es_noche and "niebla_rgb_s2" in rm else rm.get(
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
    fog_fin = float(rm.get("niebla_fin", 230.0))
    fog_a = 55.0 if fog_fin <= 300.0 else min(160.0, 55.0 * (fog_fin / 230.0))
    fog_b = 0.18 if fog_fin <= 300.0 else 0.40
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


def _luz_diurna_coches(env, soleado):
    """Una luz direccional y su sombra en Env0, sin relleno nocturno de la plantilla."""
    env[0x10] = (env[0x10] & 0xF0) | 1
    struct.pack_into("<3f", env, 0xEF0, 0., 0., 0.)
    if soleado:
        # Referencia de luz diurna: Tsukuba PAL.
        direccion = (-6., 8., 5.)
        ambiente, difusa, especular = (.30, .31, .33), (1.07, 1.04, 1.02), (1.15, 1.10, 1.)
    else:
        # Luz fría más suave bajo las nubes de Autumn Mountain.
        direccion = (-5., 8., 4.)
        ambiente, difusa, especular = (.36, .38, .41), (.80, .81, .83), (.78, .80, .84)
    x, y, z = np.array(direccion) / math.hypot(*direccion)
    for i, rgb in enumerate(((x, y, z), ambiente, difusa, especular)):
        struct.pack_into("<3f", env, 0xD0 + 16*i, *rgb)
    # GT4R reconstruye la dirección como normalizar(-shear.x, 1, -shear.z).
    struct.pack_into("<4f", env, 0xA6C, .70 if soleado else .50,
                     -math.degrees(math.asin(y)), math.degrees(math.atan2(x, -z)), 1/y)
    # Luz y sombra al pasar de cielo abierto a zonas cubiertas (RNW4).
    struct.pack_into("<8f", env, 0xAB0, 2. if soleado else 1.4, 0., .5, 0., .5, .3, .8, .7)


def _configurar_env_nublado(env, datos):
    configurar_env(env, datos)


def generar(iso, plantilla, destino, *, entrada=113, etiqueta="enth_autumn_hill",
            nombre="Autumn Hill", indice_elf=1):
    if destino.exists():
        raise FileExistsError(destino)
    datos = Enthusia(iso).read(entrada)
    tpl = G.slots_of(plantilla.read_bytes())
    env = bytearray(tpl[32])
    if env[:4] != b"Env0":
        raise ValueError("Falta Env0 en la plantilla")
    _configurar_env_nublado(env, datos)
    rm_env = ambiente_rm(datos) or {}
    if not rm_env.get("es_noche", False):
        _luz_diurna_coches(env, soleado=rm_env.get("tiene_sol_directo", False))
    mundo, skybox, reflejo = escena(datos, entrada=entrada)
    cortes = sectores_elf(iso, indice_elf) if indice_elf is not None else []
    salida_meta = salida_meta_elf(iso, indice_elf) if indice_elf is not None else None
    abierto = not eje(datos)[2]
    road, ai, ad, mapa = carretera(datos, sectores=cortes, salida_meta=salida_meta,
                                   galeria=entrada == 121, entrada=entrada)
    slots = {k: tpl[k] for k in (21, 23, 24, 26, 37, 38, 39, 40) if k in tpl}
    slots.update({1: mundo, 55: road, 31: ai, 32: bytes(env), 33: mapa})
    slots.update(extras_circuito(datos))
    if skybox is not None:
        slots.update({21: skybox, 23: skybox, 24: skybox})
    if reflejo is not None:
        slots[23] = reflejo  # el cielo propio del reflejo de los coches
    crs = destino / f"files/crs/{etiqueta}"
    crs.parent.mkdir(parents=True)
    crs.write_bytes(carretera_gt4.circuito(slots))
    crs.with_suffix(".ad").write_bytes(ad)
    sec_txt = "/".join(f"{int(round(x))}" for x in cortes) if cortes else "auto"
    rm = ambiente_rm(datos) or {}
    ambiente = "nocturno" if rm.get("es_noche") else "soleado" if rm.get("tiene_sol_directo") else "nublado"
    trazado = (f"punto a punto de {salida_meta[1] - salida_meta[0]:.0f} m (necesita la rama mod-course-point-to-point "
               f"del fork de GT4R para acabar en la meta), " if abierto else "")
    (destino / "mod.ini").write_text(
        f"[mod]\nname = {nombre} (Enthusia)\nversion = 0.9\n"
        f"description = {nombre} (entrada {entrada}): {trazado}skybox propio y ambiente {ambiente}, parciales "
        f"({sec_txt} m), eco de túnel, público CRSS, cámaras REP4 e IA .ad ({etiqueta}).\n",
        encoding="utf-8")
    # Ficha del circuito: la carrera rápida del fork (PR #687) lo lista con este nombre y parrilla.
    ficha = destino / f"courses/{etiqueta}.ini"
    ficha.parent.mkdir(parents=True, exist_ok=True)
    # way = 1 (como COURSE +0x12 de GT4): trazado punto a punto, la carrera acaba en la meta del RNW4.
    ficha.write_text(f"[course]\nname = {nombre}\ncars = 6\n" + ("way = 1\n" if abierto else ""), encoding="utf-8")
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
    args = parser.parse_args()
    generar(args.iso, args.plantilla, args.destino,
            entrada=args.entrada, etiqueta=args.etiqueta, nombre=args.nombre, indice_elf=args.indice_elf)
