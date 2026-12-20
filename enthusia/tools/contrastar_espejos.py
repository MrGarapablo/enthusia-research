"""Contrasta candidatos de espejo de LOD0 entre carrera y selección."""
import argparse
import csv
from pathlib import Path

import numpy as np

from superficies import Enthusia, batches, detectar, exportar, nivel, paquetes, poses
from mallas import tiras


def caras(d, seleccion=None, vertices=None):
    """Clave geométrica en décimas de mm, independiente del orden de dibujo."""
    ns = nivel(d, 0)
    tr = poses(d, ns, None)
    rangos = iter(paquetes(d, ns, tr))
    fin = 0
    for inicio, pos, xyz in batches(d[:ns[-1][0]]):
        if inicio < ns[0][0]:
            continue
        while inicio >= fin:
            p, fin, nodo, enlaces = next(rangos, (0, len(d), 15, []))
        if inicio < p or nodo not in tr or 1 <= nodo <= 8:
            continue
        if seleccion is not None and p not in seleccion:
            continue
        origen, rotacion = tr[nodo]
        puntos = list(map(tuple, np.rint((xyz @ rotacion + origen)*10000).astype(int)))
        if vertices is not None and not vertices.intersection(puntos):
            continue
        if d[pos+3] == 0x69:
            pos += 4 + ((6*d[pos+2]+3) & ~3)
        if d[pos+3] != 0x64:
            raise ValueError(f"Faltan UV en {inicio:#x}")
        for j, bloque in enumerate(tiras(d, pos+4+8*d[pos+2], fin)):
            for k in np.flatnonzero((bloque[:, 0] & 0x8000) == 0):
                if k < 2:
                    raise ValueError(f"Tira inválida en {inicio:#x}")
                ids = bloque[k-2:k+1, 0] & 0x1fff
                clave = tuple(sorted(puntos[i] for i in ids))
                if len(set(clave)) == 3:
                    yield clave, (inicio, j, int(k)), p, enlaces[0][0]


def localizar(d, referencia):
    vertices = {v for c in referencia for v in c}
    candidatos = {}
    for c, indice, p, mat in caras(d, vertices=vertices):
        if c in referencia:
            candidatos.setdefault(c, []).append((indice, p, mat))
    # No elegir entre superficies superpuestas ni transferir una fracción del espejo.
    if not referencia or len(candidatos) != len(referencia) or any(
            len(opciones) != 1 for opciones in candidatos.values()):
        return len(referencia), len(candidatos), []
    return len(referencia), len(candidatos), [opciones[0] for opciones in candidatos.values()]


def contrastar(origen, destino, paquetes_espejo):
    base = list(caras(origen, seleccion=paquetes_espejo))
    referencia = {c for c, *_ in base}
    lados = {x > 0 for c in referencia for x, _, _ in c}
    adicionales = []
    if len(lados) == 1:
        # Buscar caras existentes al otro lado, sin generar geometría simétrica.
        opuestas = {tuple(sorted((-x, y, z) for x, y, z in c)) for c in referencia}
        _, _, coincidencias = localizar(origen, opuestas)
        if coincidencias and {m for _, _, m in coincidencias} == {m for *_, m in base}:
            referencia.update(opuestas)
            adicionales = coincidencias
    return adicionales, localizar(destino, referencia)


def ejecutar(iso, salida, capturas):
    disco = Enthusia(iso)
    salida.mkdir(parents=True, exist_ok=True)
    with (salida/"espejos.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow("origen destino paquete material lote tira fin_triangulo".split())
        for j in range(312, 523):
            datos = [disco.read(j), disco.read(j+222)]
            roles = [{p: rol for p, rol, *_ in detectar(d)} for d in datos]
            espejos = [{p for p, rol in r.items() if rol == "espejo"} for r in roles]
            if bool(espejos[0]) == bool(espejos[1]):
                continue
            a = 0 if espejos[0] else 1
            b = 1-a
            origen, destino = j+222*a, j+222*b
            adicionales, (total, comunes, indices) = contrastar(datos[a], datos[b], espejos[a])
            print(f"{origen} → {destino}: {comunes}/{total}, {len(indices)} caras aisladas")
            for k, caras_extra in ((a, adicionales), (b, indices)):
                for indice, p, m in caras_extra:
                    w.writerow((origen, j+222*k, p, m, *indice))
                if capturas:
                    exportar(datos[k], salida/f"{j+222*k:04}.obj", True, True, roles=roles[k],
                             espejos={i for i, _, _ in caras_extra})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso")
    parser.add_argument("salida", type=Path)
    parser.add_argument("--capturas", action="store_true")
    args = parser.parse_args()
    ejecutar(args.iso, args.salida, args.capturas)
