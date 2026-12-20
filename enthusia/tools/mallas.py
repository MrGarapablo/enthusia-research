"""Exporta un nivel CA06 desde la ISO NTSC de Enthusia."""
import argparse
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))  # enthusia_bin y enthusia_car (antes en el toolkit de GT3R)
from enthusia_bin import Enthusia
from enthusia_car import batches, render_filled, u32
from materiales import materiales, paquetes, vista
from nodos import nivel, poses


def tiras(data, pos, fin):
    # MSCNT y, al comienzo, ITOP preceden a los UNPACK V4-16.
    while pos + 4 <= fin:
        cmd = u32(data, pos)
        pos += 4
        if cmd >> 24 in (0x17, 0x04, 0):
            continue
        if cmd & 0xff00ffff != 0x6d00c000:
            return
        n = (cmd >> 16) & 255
        if not n or pos + n * 8 > fin:
            raise ValueError(f"Tira truncada en {pos:#x}")
        yield np.frombuffer(data, "<u2", n * 4, pos).reshape(n, 4)
        pos += n * 8


def exportar(data, destino, captura, texturas=False, color=0, lod=0, fase=None,
             auxiliares=False, luces=(), roles=None, espejos=None, procedencia=None,
             solo_nodos=None):
    if procedencia is not None and not texturas:
        raise ValueError("La procedencia por paquete requiere texturas")
    nodos = nivel(data, lod)
    transformaciones = poses(data, nodos, fase, auxiliares)
    if solo_nodos is not None:
        transformaciones = {i: t for i, t in transformaciones.items() if i in solo_nodos}
    fin = nodos[-1][0]
    vertices, caras, grupos = [], [], []
    lineas, atributos = [], []
    if texturas:
        rangos = list(paquetes(data, nodos, transformaciones))
        mapas, emisores = materiales(data, rangos, destino, color, luces)
        if roles is not None:
            colores = {"cristal": (20, 200, 255), "espejo": (255, 40, 190),
                       "placa": (255, 220, 20), "": (95, 95, 95)}
            mapas = {k: np.array([[[*rgb, 255]]], dtype=np.uint8) for k, rgb in colores.items()}
            emisores = set()
        if luces and not emisores:
            raise ValueError(f"No hay emisores para {luces} en este nivel")
        lineas.append(f"mtllib {destino.stem}.mtl")
        pendientes = iter(rangos)
        limite = 0
    nt = nn = num_tiras = iniciales = 0
    for inicio, p, xyz in batches(data[:fin]):
        if inicio < nodos[0][0]:
            continue
        nodo = max(i for off, i in nodos if off <= inicio)
        if nodo not in transformaciones:
            continue
        origen, rotacion = transformaciones[nodo]
        xyz = xyz @ rotacion + origen
        normales = None
        if data[p + 3] == 0x69:
            n = data[p + 2]
            # CA06 guarda el sentido inverso al normal exterior de OBJ/glTF.
            # Corregirlo antes de orientar las caras: GT4R descarta el reverso
            # en la pasada de reflejos aunque la base sea de doble cara.
            normales = np.frombuffer(data, "<i2", n * 3, p + 4).reshape(n, 3) / -16384
            normales = normales @ rotacion
            p += 4 + ((6 * n + 3) & ~3)
        if data[p + 3] != 0x64:
            raise ValueError(f"Faltan UV en {p:#x}")
        n = data[p + 2]
        uv = np.frombuffer(data, "<f4", n * 2, p + 4).reshape(n, 2)
        base = len(vertices)
        vertices.extend(xyz)
        lineas.extend(f"v {x} {y} {z}" for x, y, z in xyz)
        lineas.extend(f"vt {u} {1.0-float(v)}" for u, v in uv)
        if normales is not None:
            lineas.extend(f"vn {x} {y} {z}" for x, y, z in normales)
        if not grupos or grupos[-1] != nodo:
            lineas.append(f"g nodo_{nodo}")
        if texturas and inicio >= limite:
            primero, limite, grupo, enlaces = next(pendientes)
            if not (primero <= inicio < limite and grupo == nodo):
                raise ValueError(f"Desfase en el paquete {inicio:#x}")
            mat, gs = enlaces[0]
            pasadas = [mat] + [m for m, _ in enlaces[1:] if m in emisores]
            if roles is not None:
                pasadas = [roles.get(primero, "").split("_")[0]]
            lineas.append("# pasadas " + " ".join(f"m{i}_gs{t}" for i, t in enlaces))
            lineas.append(f"usemtl m{mat}_gs{gs}")
        bloques = list(tiras(data, p + 4 + n * 8, fin))
        if not bloques:
            raise ValueError(f"Sin tiras en {inicio:#x}")
        num_tiras += len(bloques)
        for j, bloque in enumerate(bloques):
            idx = (bloque[:, :3] & 0x1fff).astype(int)
            for k in np.flatnonzero((bloque[:, 0] & 0x8000) == 0):
                if k < 2:
                    raise ValueError(f"Inicio de tira inesperado en {inicio:#x}")
                tri = idx[k-2:k+1].copy()
                if len(set(tri[:, 0])) < 3:
                    continue
                invertir = bool(bloque[k, 0] & 0x4000)
                if normales is not None:
                    a, b, c = xyz[tri[:, 0]]
                    invertir = np.cross(b-a, c-a) @ normales[tri[:, 1]].sum(0) < 0
                if invertir:
                    tri[[0, 1]] = tri[[1, 0]]
                if tri[:, 0].max() >= len(xyz) or tri[:, 2].max() >= len(uv):
                    raise ValueError(f"Índice fuera de lote en {inicio:#x}")
                caras.append(tri[:, 0] + base)
                if procedencia is not None:
                    procedencia.append((primero, (inicio, j, int(k))))
                grupos.append(nodo)
                if texturas and captura:
                    espejo = roles is not None and espejos and (inicio, j, k) in espejos
                    atributos.append((["espejo"] if espejo else pasadas, uv[tri[:, 2]]))
                iniciales += j == 0
                lineas.append("f " + " ".join(
                    f"{base+x+1}/{nt+t+1}" + (f"/{nn+y+1}" if normales is not None else "")
                    for x, y, t in tri))
        nt += len(uv)
        if normales is not None:
            nn += len(normales)
    if not caras:
        raise ValueError("Sin caras")
    destino.write_text("\n".join(lineas) + "\n", encoding="ascii")
    print(destino, num_tiras, "tiras;", iniciales, "->", len(caras), "triángulos")
    if captura:
        render_filled(destino.with_suffix(".png"), np.asarray(vertices), caras,
                      [int(1 <= i % 16 <= 8) for i in grupos])
        if texturas:
            sufijo = "_roles.png" if roles is not None else "_color.png"
            vista(destino.with_name(destino.stem + sufijo), np.asarray(vertices),
                  caras, atributos, mapas, emisores, diagnostico=roles is not None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso")
    parser.add_argument("indices", type=int, nargs="+")
    parser.add_argument("--salida", type=Path, default=Path("salida/enthusia"))
    parser.add_argument("--captura", action="store_true")
    parser.add_argument("--texturas", action="store_true")
    parser.add_argument("--color", type=int, default=0)
    parser.add_argument("--lod", type=int, choices=range(4), default=0)
    parser.add_argument("--fase", type=float, help="Fase normalizada de la primera animación")
    parser.add_argument("--auxiliares", action="store_true", help="Incluye nodos 5–8 de rueda")
    parser.add_argument("--luz", type=int, action="append", default=[], choices=(2, 3, 4, 5, 7),
                        help="Activa un canal CA06; se puede repetir e implica --texturas")
    args = parser.parse_args()
    if args.fase is not None and not 0 <= args.fase <= 1:
        parser.error("--fase debe estar entre 0 y 1")
    args.salida.mkdir(parents=True, exist_ok=True)
    disco = Enthusia(args.iso)
    luces = sorted(set(args.luz))
    for indice in args.indices:
        nombre = f"{indice:04}" + (f"_lod{args.lod}" if args.lod else "")
        if args.fase is not None:
            nombre += f"_fase{args.fase:g}"
        if args.auxiliares:
            nombre += "_aux"
        if luces:
            nombre += "_luz" + "".join(map(str, luces))
        exportar(disco.read(indice), args.salida / f"{nombre}.obj", args.captura,
                 args.texturas or bool(luces), args.color, args.lod, args.fase,
                 args.auxiliares, luces)
