"""Inventario CA06 por paquete y pasada, sin extraer imágenes."""
import argparse
from collections import Counter
import csv
from pathlib import Path
import struct

import numpy as np

from mallas import Enthusia, nivel, paquetes, u32
from materiales import canal_luz, paleta


def filas(d, indice, cambios):
    tabla = 96 + u32(d, 124)
    gs = 64 + u32(d, 72)
    total = struct.unpack_from("<H", d, gs+4)[0]
    for lod in range(4 if indice < 534 else 2):
        ns = nivel(d, lod)
        for inicio, _, nodo, enlaces in paquetes(d, ns, range(16*lod, 16*lod+15)):
            for paso, (m, g) in enumerate(enlaces):
                r = tabla + m*64
                t = d[r+5]
                if g >= total or t not in (0, 1, 2, 3, 255):
                    raise ValueError((indice, lod, m, g, t))
                tex = struct.unpack_from("<Q", d, gs+48+48*g)[0]
                local = tex & 0x3fff != 0x3fff and (tex >> 20 & 63) in (19, 20)
                yield (indice, lod, nodo % 16, inicio, paso, m, g, f"{u32(d,r+56):08x}",
                       t if t != 255 else "", int(cambios[t]) if t != 255 else "",
                       canal_luz(d, r), int(local), f"{u32(d,r+32):08x}", f"{u32(d,r+40):08x}")


def censar(iso, destino):
    disco = Enthusia(iso)
    resumen = Counter()
    destino.parent.mkdir(parents=True, exist_ok=True)
    with destino.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow("entrada lod nodo paquete pasada material gs flags tinte varia_rgb luz local alpha test".split())
        for j in range(312, 523):
            carrera, menu = disco.read(j), disco.read(j+222)
            p = paleta(carrera)
            cambios = np.ptp(p[:, :, :3], axis=0).any(axis=1)
            resumen["acabados"] += len(p)
            resumen["paletas_distintas"] += int(not np.array_equal(p, paleta(menu)))
            for k in np.flatnonzero(cambios):
                resumen[f"varia_{k}"] += 1
            for indice, d in ((j, carrera), (j+222, menu)):
                for fila in filas(d, indice, cambios):
                    w.writerow(fila)
                    resumen["pasadas"] += 1
                    if fila[4] == 0:
                        resumen["paquetes"] += 1
                    elif fila[10] is not None:
                        resumen["luces_secundarias"] += 1
    print(dict(resumen))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso")
    parser.add_argument("csv", type=Path)
    args = parser.parse_args()
    censar(args.iso, args.csv)
