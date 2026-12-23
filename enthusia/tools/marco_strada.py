"""Marco Strada nocturno (mapa 120): carretera RNW4 y reflejos nativos de GT4R."""
import argparse
from collections import defaultdict
from pathlib import Path
import struct

import numpy as np
from PIL import Image

from autumn_hill import (
    ESCALA_ESPEJO, G, _construir_skybox, _en_rango, banco, carretera, construir,
    extras_circuito,
)
from carretera_gt4 import circuito
from escenario import con_material_info, rangos_bg06
from texturas_bg import dilatar_alfa, texturas
from trazados import Enthusia, eje, sectores_elf

# Calzada reflectante de Marco Strada 120: en BG06 dw10 == 0x250000 también marca pianos,
# rejillas, hierba y tierra, así que se acota a los pavimentos que reflejan el cielo/fachadas.
PAVIMENTO = {246, 247, 248, 249, 250, 251, 252, 253, 254, 264, 276, 277}


def _clasificar_material(info, tex):
    """Clasifica un material BG06: sprite billboard omitido, halo de farola y pavimento reflectante."""
    dw8 = info["dw8"]
    dw10 = info["dw10"]
    dw14 = info["dw14"]
    es_sprite = dw8 in (0x48, 0x58) and bool(dw14 & 0x02)
    # Solo los halos reales de farola (0x48/0x053001/0x0d020); los 0x58/0x333001 (como el reloj
    # astronómico gs386 y fachadas iluminadas) deben permanecer en la escena principal.
    es_halo = (dw8 == 0x48 and dw10 == 0x053001 and dw14 == 0x0d020) and not es_sprite
    es_pavimento = (tex in PAVIMENTO) and not es_halo and not es_sprite
    return es_sprite, es_halo, es_pavimento


def mdls(gtm):
    """Reutilizar paquetes y programas GTM1 del generador en la tabla MDLS."""
    modelos, formas, materiales, juegos = struct.unpack_from("<4H", gtm, 16)
    programas, chunks, mat, tex, esferas = struct.unpack_from("<5I", gtm, 32)
    base = 128
    out = bytearray(base)+gtm
    out[:4] = b"MDLS"

    def puntero(p):
        return base+struct.unpack_from("<I", gtm, p)[0]

    for tabla, cantidad in ((chunks, formas), (tex, juegos)):
        for i in range(tabla, tabla+4*cantidad, 4):
            struct.pack_into("<I", out, base+i, puntero(i))
    lista = len(out)
    out.extend(struct.pack("<4I", base+tex, 0, 0, 0))
    registros = len(out)
    for i in range(modelos):
        x, y, z, r = struct.unpack_from("<4f", gtm, esferas+16*i)
        out.extend(struct.pack("<8x4fI12x", r, x, y, z, puntero(programas+4*i)))
    struct.pack_into("<I2x5H", out, 16, len(out), modelos, formas, materiales, juegos, 1)
    struct.pack_into("<4I", out, 56, registros, base+chunks, base+mat, lista)
    return out


def _marcar_mojado(road):
    """Activa el bit 0x02 (superficie mojada / spray) en los triángulos exteriores de RNW4."""
    buf = bytearray(road)
    n_tris = struct.unpack_from("<H", buf, 0x48)[0]
    tris_off = struct.unpack_from("<I", buf, 0x78)[0]
    for i in range(n_tris):
        off = tris_off + 12 * i + 6
        mk = struct.unpack_from("<H", buf, off)[0]
        if not ((mk >> 8) & 0x08):  # mantener el túnel (0x08) seco
            struct.pack_into("<H", buf, off, mk | (0x02 << 8))
    return bytes(buf)


def _construir_con_aditivos(builder, materiales, nodos_opacos, nodos_aditivos, *, mascara=False):
    """Emite nodos opacos y nodos aditivos por separado para que ALPHA 0x48 no afecte a geometría opaca."""
    for nodos, es_aditivo in ((nodos_opacos, False), (nodos_aditivos, True)):
        for nodo in nodos.values():
            if not nodo:
                continue
            draws = defaultdict(list)
            for tex, tris in nodo.items():
                juego, indice = materiales[tex]
                paquetes = [(G.vif_packet(v, s, blend=es_aditivo), indice, len(v), len(s))
                            for v, s in G.triangles_to_packets(tris)]
                for j in range(0, len(paquetes), 400):
                    draws[juego].append(builder.add_chunk(G.chunk(paquetes[j:j+400])))
            puntos = np.array([v[:3] for tris in nodo.values() for tri in tris for v in tri])
            centro = puntos.mean(0)
            radio = np.linalg.norm(puntos - centro, axis=1).max()
            programa = sorted(draws.items())
            if mascara:
                # FBMSK: escribir solo el alfa que modula el reflejo.
                programa = [b"\x1b\x25\x24\xff\xff\xff\x00", *programa,
                            b"\x1a\x26\x24\x00\x00\x00\x00"]
            if es_aditivo:
                programa = [b"\x20\x48\x00", *programa]
            builder.add_node((*centro, radio), programa)
    return builder.build()


# Clase de humo 5 de Env0 (agua pulverizada), como crs/tsukuba_wet.
SPRAY_AGUA = (1.04, 1.04, 1.04, 0.07, 1.0, 3.2, 1.26, 246.0, 0.04, 0.0)


def _configurar_spray_mojado(env):
    """Configura el spray de agua en neumáticos al estilo de crs/tsukuba_wet de GT4."""
    struct.pack_into("<3i", env, 0x914, 2, 0x48, 2)  # div_w=2, blend=0x48 (aditivo), div_h=2
    # kind 0: bruma fría; kind 5: spray de agua en calzada mojada
    struct.pack_into("<4f", env, 0x4D0, 0.44, 0.44, 0.48, 1.0)
    struct.pack_into("<10f", env, 0x4D0 + 0x44 * 5, *SPRAY_AGUA)


def capas(datos):
    sky_rng, sec_rngs = rangos_bg06(datos)
    normal_op, normal_ad = (defaultdict(lambda: defaultdict(list)) for _ in range(2))
    espejo_op, espejo_ad = (defaultdict(lambda: defaultdict(list)) for _ in range(2))
    mascara = defaultdict(lambda: defaultdict(list))
    halos, aditivos_normal, pavimentos = set(), set(), set()
    # Curva suave solo para geometría opaca no pavimento (recupera carteles oscuros como ENTHUSIA gs1).
    luz_osc = [round(128 * (i / 128) ** 0.70) if i < 128 else i for i in range(256)]
    puntos = np.array(eje(datos)[0])
    for offset, vertices, tex, info in con_material_info(datos):
        if not vertices or _en_rango(offset, sky_rng):
            continue
        en_sec = any(_en_rango(offset, r) for r in sec_rngs)
        es_sprite, es_halo, es_pavimento = _clasificar_material(info, tex)
        es_aditivo_overlay = info["dw8"] in (0x48, 0x58) and not es_sprite and not es_halo
        # En Marco Strada 120, +0x28 (Layer 8) contiene geometría única (carteles ENTHUSIA
        # gs1/gs10, gs43, gs137) además de los halos gs273-275: conservar los bloques opacos.
        if en_sec and info["dw8"] != 0 and not es_halo:
            continue
        # Sprites de luces con pivote local: no son posiciones de mundo.
        if es_sprite:
            continue
        if es_halo:
            halos.add(tex)
        if es_aditivo_overlay:
            aditivos_normal.add(tex)
        if es_pavimento:
            pavimentos.add(tex)
        tira = []
        for flag, xyz, (u, v), (r, g, b, _) in vertices:
            if not es_pavimento and not es_halo and not es_aditivo_overlay:
                r, g, b = luz_osc[r], luz_osc[g], luz_osc[b]
            tira.append((*xyz, u/512, v/512, r, g, b, 128))
            if len(tira) < 3 or flag & 0x8000:
                continue
            a, b, c = tira[-3:]
            tri = (b, a, c) if flag & 0x4000 else (a, b, c)
            celda = tuple(int(sum(v[k] for v in tri)//180) for k in (0, 2))
            if not es_halo:
                if es_aditivo_overlay:
                    normal_ad[celda][tex].append(tri)
                else:
                    normal_op[celda][tex].append(tri)
            if es_pavimento:
                mascara[celda][0].append([(x, y+.018, z, 0., 0., 128, 128, 128, 72)
                                          for x, y, z, *_ in tri])
            else:
                if es_halo or es_aditivo_overlay:
                    espejo_ad[celda][tex].append(tri)
                else:
                    espejo_op[celda][tex].append(tri)
    # Reflejar las fachadas respecto al plano de la calle más cercana.
    for espejo in (espejo_op, espejo_ad):
        for celda, grupos in espejo.items():
            x, z = ((i+.5)*60 for i in celda)
            altura = puntos[np.argmin((puntos[:, 1]-x)**2+(puntos[:, 2]-z)**2), 5]
            for tex, tris in grupos.items():
                grupos[tex] = [[(v[0], 2*altura-v[1], *v[2:]) for v in tri] for tri in tris]
    imagenes = {i: dilatar_alfa(im) for i, im in texturas(datos)}
    for i in pavimentos:
        if i in aditivos_normal:
            continue  # p. ej. gs276/gs277: su textura es overlay aditivo; la máscara usa blanco.
        # El alfa original controla el brillo del suelo, no su opacidad.
        if i in imagenes:
            imagenes[i].putalpha(255)
    for i in halos | aditivos_normal:
        if i in imagenes:
            # Convertir el fondo negro de overlays/halos aditivos en transparente (alfa = luminancia).
            imagenes[i].putalpha(imagenes[i].convert("L"))

    def modelo(opacos, aditivos):
        ids = sorted({t for g in (opacos, aditivos) for grupo in g.values() for t in grupo})
        return _construir_con_aditivos(*banco((i, imagenes[i]) for i in ids), opacos, aditivos)

    blanco = Image.new("RGBA", (8, 8), "white")
    skybox = _construir_skybox(datos, imagenes)
    res = {1: modelo(normal_op, normal_ad), 9: mdls(modelo(espejo_op, espejo_ad)),
           13: mdls(construir(*banco([(0, blanco)]), mascara, mascara=True))}
    if skybox is not None:
        res.update({21: skybox, 23: skybox, 24: _construir_skybox(datos, imagenes, factor=ESCALA_ESPEJO)})
    return res


def generar(iso, plantilla, destino):
    if destino.exists():
        raise FileExistsError(destino)
    datos = Enthusia(iso).read(120)
    original = plantilla.read_bytes()
    tabla = struct.unpack_from("<64I", original)
    if tabla[1] != 256 or original[tabla[32]:tabla[32]+4] != b"Env0":
        raise ValueError("Se necesita crs/route5 de GT4")
    # Omitir slot 22 (backdrop 3D de route5: puente colgante y skyline «Hong Kong»).
    slots = {k: original[p:min((x for x in tabla if x > p), default=len(original))]
             for k, p in enumerate(tabla) if p and k in (21, 23, 24, 26, 32, 39, 40)}
    env = bytearray(slots[32])
    flags = struct.unpack_from("<I", env, 0x10)[0]
    flags |= (1 << 15) | (1 << 16)  # noche + reflejar también los coches.
    flags &= ~(1 << 10)             # sin disco solar de noche.
    struct.pack_into("<I", env, 0x10, flags)
    _configurar_spray_mojado(env)
    # Conservar la niebla oscura de route5 (incluido el buffer de reflejo 0xC40 = 0,0,0)
    # para no lavar el asfalto nocturno con color scale 2.00.
    struct.pack_into("<f", env, 0xc1c, 1.)
    struct.pack_into("<3f", env, 0x980, 1., 1., 1.)
    struct.pack_into("<3I", env, 0xc24, 256, 128, 2)
    cortes = sectores_elf(iso, 8)
    # Los dos POS están en paralelo. GT4R asigna el rival a la primera
    # plaza y lo dirige hacia la derecha; evitar que se crucen al arrancar.
    road, ai, ad, mapa = carretera(datos, invertir_filas=True, sectores=cortes)
    road = _marcar_mojado(road)
    slots.update({32: env, 55: road, 31: ai, 33: mapa})
    slots.update(extras_circuito(datos))
    slots.update(capas(datos))
    crs = destino / "files/crs/enth_marco_night"
    crs.parent.mkdir(parents=True)
    crs.write_bytes(circuito(slots))
    crs.with_suffix(".ad").write_bytes(ad)
    (destino / "mod.ini").write_text(
        "[mod]\nname = Marco Strada Night (Enthusia)\nversion = 0.6\n"
        "description = Marco Strada nocturno sin backdrop de route5, pasada aditiva separada, mar nocturno, gamma suave, spray mojado (tsukuba_wet), parciales exactos (540/1165 m), CRSS/REP4 e IA .ad.\n",
        encoding="utf-8")
    ficha = destino / "courses/enth_marco_night.ini"
    ficha.parent.mkdir(parents=True, exist_ok=True)
    ficha.write_text("[course]\nname = Marco Strada Night\ncars = 6\n[conditions]\nroad = wet\n", encoding="utf-8")
    print(crs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("plantilla", type=Path)
    parser.add_argument("destino", type=Path)
    args = parser.parse_args()
    from agrupar_mods import exportar_circuito
    exportar_circuito(generar, args.iso, args.plantilla, args.destino, "enth_marco_night")
