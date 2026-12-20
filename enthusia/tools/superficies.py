"""Candidatos de carrocería CA06 por paquete, no por índice de material."""
import argparse
from collections import Counter
import csv
from pathlib import Path
import struct

import numpy as np

from mallas import Enthusia, batches, exportar, nivel, paquetes, poses, u32
from materiales import canal_luz, memoria_gs, textura_local


def opticas_delanteras(d, lotes, tolerancia=.004):
    """Localiza superficies que repiten la malla de una luz delantera apagada.

    Lotes (material, vértices, caras) en coordenadas CA06. Solo se devuelve
    un material completo si todas sus caras coinciden, para no aclarar el panel
    que lo rodea cuando comparten textura o material.
    """
    from scipy.spatial import cKDTree
    tabla = 96 + u32(d, 124)
    eje = poses(d, nivel(d, 0), None)[1][0][2]
    luces, bases = [], {}
    for m, v, f in lotes:
        canal = canal_luz(d, tabla + 64*m)
        if canal in (2, 7):
            tri = v[f]
            luces.extend(tri[tri[:, :, 2].mean(1) > eje])
        elif canal is None:
            bases.setdefault(m, []).append(v[f])
    if not luces:
        return set()
    luces = np.asarray(luces)
    arbol = cKDTree(luces.mean(1))
    resultado = set()
    for m, partes in bases.items():
        tri = np.concatenate(partes)
        if not len(tri) or tri[:, :, 2].min() < eje-tolerancia:
            continue
        dist, idx = arbol.query(tri.mean(1))
        if dist.max() > tolerancia or len(np.unique(idx)) != len(idx):
            continue
        # La orientación y el primer vértice pueden cambiar entre pasadas.
        delta = tri[:, :, None, :] - luces[idx, None, :, :]
        cerca = np.linalg.norm(delta, axis=-1) <= tolerancia
        if cerca.any(1).all() and cerca.any(2).all():
            resultado.add(m)
    return resultado


def clasificar(v, flags, tam, batalla):
    """Heurísticas de LOD0. +Z delante, origen en el eje trasero."""
    dx, dy, dz = np.ptp(v, axis=0)
    x, y, z = v.T
    lateral = np.abs(x)
    # Las variantes 9010/9012 y 9a20/9a22 comparten función en el habitáculo.
    firma = tuple(f & ~2 for f in flags[:2])
    if (firma == (0x9010, 0x9a20) and dx > .55 and dy > .10
            and -.55 < z.mean() < batalla+.25 and y.mean() > .55):
        return "cristal"
    if (firma == (0x9010, 0x9a60) and dx > .8 and dy > .20 and dz > 1
            and y.min() > .55 and y.mean() > .8):
        return "cristal"
    if (firma == (0x9010, 0x9a60)
            and lateral.min() > .43 and .045 < np.ptp(lateral) < .34
            and .04 < dy < .34 and dz < .32 and y.mean() > .55
            and 0 < z.mean() < batalla + .35):
        return "espejo"
    if flags[0] == 0x8002 and tam == (128, 64):
        lados = []
        for lado, puntos in (("trasera", v[z < 0]), ("delantera", v[z > batalla])):
            if not 4 <= len(puntos) <= 32:
                continue
            ancho, alto, fondo = np.ptp(puntos, axis=0)
            if .26 < ancho < .56 and .08 < alto < .21 and fondo < .09:
                lados.append(lado)
        if lados:
            return "placa_" + "_".join(lados)
    return ""


def mascara_espejo(d, lotes, rotacion, im):
    """Comprobar el rectángulo UV local, no el resto del atlas."""
    uv, normales = [], []
    for pos in lotes:
        if d[pos+3] == 0x69:
            n = d[pos+2]
            normales.append(np.frombuffer(d, "<i2", n*3, pos+4).reshape(-1, 3))
            pos += 4 + ((6*n+3) & ~3)
        if d[pos+3] != 0x64:
            return False
        uv.append(np.frombuffer(d, "<f4", d[pos+2]*2, pos+4).reshape(-1, 2))
    st = np.vstack(uv)
    if not np.isfinite(st).all():
        return False
    bajo, alto = im.getextrema()[3]
    if bajo == 0 and alto >= 160 and max(mx for _, mx in im.getextrema()[:3]) <= 10:
        return True
    if not normales:
        return False
    # Las normales V3-16 apuntan hacia dentro en el fichero. El espejo mira a -Z.
    normal = np.vstack(normales).mean(0) @ rotacion / -16384
    if normal[2] > -.5:
        return False
    a = np.floor(st.min(0)*im.size).astype(int).clip(0, im.size)
    b = np.ceil(st.max(0)*im.size).astype(int).clip(0, im.size)
    if (b-a < 3).any():
        return False
    region = np.asarray(im.crop((*a, *b)))
    alfa = region[:, :, 3]
    return alfa.min() == 0 and alfa.max() >= 160 and np.median(region[alfa >= 160, :3]) <= 10


def detectar(d):
    ns = nivel(d, 0)
    transformaciones = poses(d, ns, None)
    batalla = transformaciones[1][0][2]
    tabla = 96 + u32(d, 124)
    gs = 96 + u32(d, 72)
    lotes = iter(batches(d[:ns[-1][0]]))
    lote = next(lotes, None)
    placas = {}
    memoria = None
    texturas = {}
    for p, fin, nodo, enlaces in paquetes(d, ns, transformaciones):
        if 1 <= nodo <= 8:
            continue
        puntos = []
        atributos = []
        while lote is not None and lote[0] < fin:
            if lote[0] >= p:
                puntos.append(lote[2])
                atributos.append(lote[1])
            lote = next(lotes, None)
        if not puntos:
            continue
        origen, rotacion = transformaciones[nodo]
        v = np.vstack(puntos) @ rotacion + origen
        flags = tuple(u32(d, tabla+64*m+56) for m, _ in enlaces)
        m, g = enlaces[0]
        tam = struct.unpack_from("<HH", d, gs+48*g+8)
        if flags[0] == 0x8002 and tam == (128, 64):
            # El EB110 reparte su placa trasera entre dos paquetes simétricos.
            placas.setdefault((nodo, m, g, flags), []).append((p, v))
            continue
        rol = clasificar(v, flags, tam, batalla)
        if rol == "espejo":
            # Descartar intermitentes y emblemas con la misma firma de reflexión.
            if g not in texturas:
                memoria = memoria or memoria_gs(d)
                texturas[g] = textura_local(d, memoria, g)
            im = texturas[g]
            if im is None or not mascara_espejo(d, atributos, rotacion, im):
                continue
        if rol:
            yield p, rol, nodo, m, g, "/".join(f"{f:x}" for f in flags)
    for (nodo, m, g, flags), partes in placas.items():
        v = np.vstack([xyz for _, xyz in partes])
        rol = clasificar(v, flags, (128, 64), batalla)
        for p, xyz in partes:
            lados = [lado for lado, presente in (("trasera", (xyz[:, 2] < 0).any()),
                                                ("delantera", (xyz[:, 2] > batalla).any()))
                     if presente and lado in rol]
            if lados:
                yield p, "placa_" + "_".join(lados), nodo, m, g, "/".join(f"{f:x}" for f in flags)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso")
    parser.add_argument("salida", type=Path)
    parser.add_argument("--capturas", nargs="+", type=int, default=[])
    args = parser.parse_args()
    disco = Enthusia(args.iso)
    args.salida.mkdir(parents=True, exist_ok=True)
    with (args.salida/"superficies.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow("entrada paquete candidato nodo material gs pasadas".split())
        for primero in (312, 534):
            resumen = Counter()
            for j in range(primero, primero+211):
                d = disco.read(j)
                roles = {}
                for p, rol, *info in detectar(d):
                    w.writerow((j, p, rol, *info))
                    roles[p] = rol
                resumen.update({r.split("_")[0] for r in roles.values()})
                if j in args.capturas:
                    exportar(d, args.salida/f"{j:04}.obj", True, True, roles=roles)
            print(primero, dict(resumen))
