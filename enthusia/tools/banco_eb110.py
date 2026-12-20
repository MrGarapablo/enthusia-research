"""Banco de alerón por velocidad; geometría de carrera, sin acabado de concesionario."""
import argparse
import json
from pathlib import Path
import struct

import numpy as np
import trimesh
from PIL import Image

from banco_pantera import Enthusia, exportar, piezas, ruedas, u32
from nodos import movimiento


def agregar(escena, data, salida, fase, lod):
    obj = salida/f"eb110_{fase}_lod{lod}.obj"
    exportar(data, obj, False, True, fase=fase, lod=lod)
    for (nodo, m, gs), xyz, caras, uv, normales in piezas(obj, tuple(16*lod+i for i in (0, 9, 14))):
        nodo %= 16
        flags = u32(data, 96 + u32(data, 124) + m*64 + 56)
        if flags & 0x10000000 or flags == 0x19f12:
            continue
        ruta = salida/f"{obj.stem}_texturas/gs{gs:03}.png"
        imagen = Image.open(ruta).convert("RGBA") if ruta.exists() else None
        color = [255]*4 if imagen else [12, 12, 12, 255]
        rol, modo = "base", "MASK" if flags & 0x1000 else "OPAQUE"
        if nodo == 14:
            rol, modo, color, imagen = "glass", "BLEND", [8, 10, 14, 195], None
        elif m in (22, 23, 24):
            rol = "paint"
            imagen = imagen.convert("RGB").point(lambda x: min(255, round(x*255/89)))
        mat = trimesh.visual.material.PBRMaterial(name=f"{rol}_{m}", baseColorFactor=color,
            baseColorTexture=imagen, alphaMode=modo, alphaCutoff=.25, doubleSided=True)
        xyz[:, 2] -= ruedas(data)[1][2]/2
        visual = trimesh.visual.TextureVisuals(uv=uv, material=mat)
        mesh = trimesh.Trimesh(xyz, caras, vertex_normals=normales, visual=visual, process=False)
        escena.add_geometry(mesh, node_name=f"LOD{lod}_n{nodo}_m{m}")


def con_aleron(glb, data):
    """Reutiliza mallas, índices y texturas. Solo cambia el transform de los nodos 9."""
    p0, r0 = movimiento(data, 0)[0]
    p1, r1 = movimiento(data, 1)[0]
    centro = np.array([0, 0, ruedas(data)[1][2]/2])
    matriz = np.eye(4)
    matriz[:3, :3] = r0.T @ r1
    matriz[3, :3] = p1 - centro - (p0-centro) @ matriz[:3, :3]
    fin = 20 + u32(glb, 12)
    doc = json.loads(glb[20:fin])
    nodos = doc["nodes"]
    raices = doc["scenes"][doc.get("scene", 0)]["nodes"]
    hijos = []
    for i in raices:
        nodo = nodos[i].copy()
        if "children" in nodo or "matrix" in nodo or "mesh" not in nodo:
            raise ValueError("Se esperaba un GLB plano de trimesh")
        if "_n9_" in nodo["name"]:
            nodo["matrix"] = matriz.flatten().tolist()
        hijos.append(len(nodos))
        nodos.append(nodo)
    raices.append(len(nodos))
    nodos.append({"name": "Aleron", "extras": {"gt3r": {"layer": "speed_part_0"}}, "children": hijos})
    texto = json.dumps(doc, separators=(",", ":")).encode()
    texto += b" " * (-len(texto) % 4)
    resto = glb[fin:]
    return glb[:8] + struct.pack("<II4s", 20+len(texto)+len(resto), len(texto), b"JSON") + texto + resto


def generar(iso, gt4, salida, capas=False):
    data = Enthusia(iso).read(485)
    mod = salida/"mods/eb110_banco"
    (mod/"cars").mkdir(parents=True)
    (mod/"models").mkdir()
    (salida/"config.ini").write_text(f"[game]\ndisc = {gt4.resolve()}\n[video]\nfullscreen = off\n")
    (mod/"mod.ini").write_text("[mod]\nname = EB110 - banco de aleron\n")
    nombre = "eb110.glb" if capas else "eb110.speed0.glb"
    for fase in range(1 if capas else 2):
        escena = trimesh.Scene()
        for lod in range(3 if capas else 1):
            agregar(escena, data, salida, fase, lod)
        glb = escena.export(file_type="glb")
        archivo = nombre + (".out.glb" if fase else "")
        (mod/"models"/archivo).write_bytes(con_aleron(glb, data) if capas else glb)
    (mod/"cars/eb110.ini").write_text(f"""[car]
label = eb110_banco
name = EB110
donor = ford_gt_05
allow_wing = no
[body]
weight_kg = 1620
length_mm = 4400
width_mm = 1940
height_mm = 1125
wheelbase_mm = 2550
front_track_mm = 1550
rear_track_mm = 1618
[dealer]
for_sale = no
[model]
file = models/{nombre}
lower_mm = -35
[paints]
Azul = #2368c7
[raw.RACINGMODIFY]
0x18 = 1
0x19 = 60
0x1A = 80
0x1B = 10
""")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capas", action="store_true", help="Un GLB con la pose speed_part_0 para GT4R con el PR #580")
    for arg in ("enthusia", "gt4", "salida"):
        p.add_argument(arg, type=Path)
    a = p.parse_args()
    generar(a.enthusia, a.gt4, a.salida, a.capas)
