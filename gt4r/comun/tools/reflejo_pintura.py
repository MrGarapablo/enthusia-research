#!/usr/bin/env python3
"""Capa extra de reflejo sobre la pintura de los GLB de coches importados (NFS) para GT3 Revisited.

GT3R da a los materiales `paint*` un reflejo de entorno de peso fijo (0,32; gltf.cpp, `role == Paint`),
no regulable desde el glTF, y la pintura de NFS (luz ya pintada en la textura) queda plana junto a los
coches de serie. Truco sin tocar el motor: se duplica cada primitiva de pintura 1,5 mm hacia fuera
(a lo largo de la normal) con un material `metal_sheen` en modo BLEND y alfa 0. La base no se ve, pero
GT3R dibuja para cualquier material `metal` el pase de reflejo aditivo (peso 0,45), que se suma al de
la pintura. Medido en Grand Valley (de día): con 1 capa el rojo gana viveza y el capó/techo reflejan el
cielo; con 2-3 el velo lava los tonos oscuros. Coste con 1 capa en el León Cupra (16.698 triángulos):
+6.622 triángulos y +109 KB por GLB (+6 %), carga y fotogramas sin diferencia medible (Intel HD 630).

Es idempotente (si el GLB ya trae `metal_sheen`, no hace nada) y no toca primitivas con alpha MASK
(GT3R no les pone reflejo). Debe ir DESPUÉS de lo que cree o renombre los materiales de pintura
(paletas de HP2, modelos nocturnos).

Uso:  reflejo_pintura.py <mod|glb> [--capas N] [--etiqueta coche] [--materiales NOMBRE[,NOMBRE]]
      (por defecto 1 capa; 0 = no hace nada; variable NFS_REFLEJO_CAPAS cambia el valor por defecto)
En las fichas: "reflejo_capas": 0 desactiva la capa para ese coche.
"""

import argparse
import json
import os
import struct
import sys
from pathlib import Path

import numpy as np

NOMBRE = "metal_sheen"
CAPAS_POR_DEFECTO = 1
SEPARACION_MM = 1.5


def capas_por_defecto():
    return int(os.environ.get("NFS_REFLEJO_CAPAS", CAPAS_POR_DEFECTO))


def _leer(ruta):
    d = Path(ruta).read_bytes()
    if d[:4] != b"glTF":
        raise ValueError(f"{ruta}: no es un GLB")
    o, j, b = 12, None, bytearray()
    while o + 8 <= len(d):
        n, t = struct.unpack_from("<II", d, o)
        trozo = d[o + 8:o + 8 + n]
        if t == 0x4E4F534A:
            j = json.loads(trozo)
        elif t == 0x004E4942 and not b:
            b = bytearray(trozo)
        o += 8 + n
    if j is None:
        raise ValueError(f"{ruta}: sin JSON")
    return j, b


def _guardar(ruta, j, b):
    b += b"\0" * (-len(b) % 4)
    j["buffers"] = [{"byteLength": len(b)}]
    t = json.dumps(j, separators=(",", ":")).encode()
    t += b" " * (-len(t) % 4)
    cuerpo = (struct.pack("<II", len(t), 0x4E4F534A) + t + struct.pack("<II", len(b), 0x004E4942) + bytes(b))
    Path(ruta).write_bytes(struct.pack("<4sII", b"glTF", 2, 12 + len(cuerpo)) + cuerpo)


def _vec3(j, b, a):
    ac = j["accessors"][a]
    if ac["componentType"] != 5126 or ac["type"] != "VEC3" or "sparse" in ac:
        raise ValueError("solo accesores VEC3 float sin sparse")
    bv = j["bufferViews"][ac["bufferView"]]
    off = bv.get("byteOffset", 0) + ac.get("byteOffset", 0)
    paso = bv.get("byteStride") or 12
    return np.ndarray((ac["count"], 3), "<f4", bytes(b), off, (paso, 4)).copy()


def aplicar_glb(ruta, capas=None, mm=SEPARACION_MM, *, materiales=()):
    """Añade reflejo in situ a paint* y a los nombres exactos en `materiales`. Devuelve las primitivas nuevas."""
    capas = capas_por_defecto() if capas is None else capas
    if capas <= 0:
        return 0
    j, b = _leer(ruta)
    mats = j.get("materials", [])
    if any(m.get("name") == NOMBRE for m in mats):
        return 0
    nombres = set(materiales)
    pinturas = {i for i, m in enumerate(mats) if m.get("alphaMode") != "MASK"
                and (m.get("name", "").lower().startswith("paint") or m.get("name") in nombres)}
    if not pinturas:
        return 0
    mats.append({"name": NOMBRE, "alphaMode": "BLEND",
                 "pbrMetallicRoughness": {"baseColorFactor": [1, 1, 1, 0], "metallicFactor": 0, "roughnessFactor": 1}})
    mi = len(mats) - 1
    nuevas = 0
    for malla in j["meshes"]:
        extra = []
        for p in malla["primitives"]:
            if p.get("material") not in pinturas or "NORMAL" not in p["attributes"] or "indices" not in p:
                continue
            pos = _vec3(j, b, p["attributes"]["POSITION"])
            nor = _vec3(j, b, p["attributes"]["NORMAL"])
            for k in range(1, capas + 1):
                q = (pos + nor * (mm * 0.001 * k)).astype("<f4")
                b += b"\0" * (-len(b) % 4)
                j["bufferViews"].append({"buffer": 0, "byteOffset": len(b), "byteLength": q.nbytes})
                b += q.tobytes()
                ac = {k2: v for k2, v in j["accessors"][p["attributes"]["POSITION"]].items() if k2 != "byteOffset"}
                ac.update(bufferView=len(j["bufferViews"]) - 1, min=q.min(0).tolist(), max=q.max(0).tolist())
                j["accessors"].append(ac)
                extra.append({"attributes": {**p["attributes"], "POSITION": len(j["accessors"]) - 1},
                              "indices": p["indices"], "mode": 4, "material": mi})
                nuevas += 1
        malla["primitives"].extend(extra)
    if not nuevas:
        mats.pop()
        return 0
    _guardar(ruta, j, b)
    return nuevas


def aplicar_mod(mod, etiqueta=None, capas=None, *, materiales=()):
    """Aplica la capa a los GLB de carrocería de `mod/models` (no a las llantas `*_rim.glb`)."""
    total = 0
    for glb in sorted((Path(mod) / "models").glob("*.glb")):
        if glb.stem.endswith("_rim") or (etiqueta and not glb.stem.startswith(etiqueta)):
            continue
        n = aplicar_glb(glb, capas, materiales=materiales)
        if n:
            print(f"reflejo_pintura: {glb.name}: {n} primitivas")
        total += n
    return total


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("destino", type=Path, help="carpeta de un mod (con models/) o un .glb")
    p.add_argument("--capas", type=int, default=None)
    p.add_argument("--etiqueta", help="solo los GLB cuyo nombre empiece así")
    p.add_argument("--materiales", default="", metavar="NOMBRE[,NOMBRE]",
                   help="nombres exactos adicionales, separados por comas")
    a = p.parse_args()
    materiales = [nombre.strip() for nombre in a.materiales.split(",") if nombre.strip()]
    if a.destino.suffix.lower() == ".glb":
        print(aplicar_glb(a.destino, a.capas, materiales=materiales))
    else:
        print(aplicar_mod(a.destino, a.etiqueta, a.capas, materiales=materiales))


if __name__ == "__main__":
    sys.exit(main())
