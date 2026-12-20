"""Coche geométrico de diagnóstico para los cuatro canales de GT4R, sin recursos de juegos."""
import argparse
import json
from pathlib import Path
import struct


def caja_glb():
    # Un cubo compartido. Se instancian los mismos objetos en cada pose.
    vertices = [(x, y, z) for x in (-.5, .5) for y in (-.5, .5) for z in (-.5, .5)]
    caras = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1),
             (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    puntos = [vertices[i] for a, b, c, d in caras for i in (a, b, c, c, d, a)]
    datos = b"".join(struct.pack("<3f", *v) for v in puntos)
    colores = [[.1, .14, .2], [.02, .04, .06], [1, .6, .02], [.02, .75, 1]]
    piezas = [
        (0, [0, .51, 0], [1.84, .48, 4.1]),
        (1, [0, .94, .18], [1.46, .38, 1.65]),
        (2, [.65, .79, -1.65], [.39, .09, .43]),
        (2, [-.65, .79, -1.65], [.39, .09, .43]),
        (3, [.215, .79, -1.65], [.39, .09, .43]),
        (3, [-.215, .79, -1.65], [.39, .09, .43]),
    ]
    nodos, raices = [], []
    for canal in (-1, 0, 1, 2, 3):
        hijos = []
        for i, (m, pos, escala) in enumerate(piezas):
            xyz = pos.copy()
            if i >= 2 and i-2 == canal:
                xyz[1] += .38
            hijos.append(len(nodos))
            nodos.append({"mesh": m, "translation": xyz, "scale": escala})
        raiz = {"children": hijos}
        if canal >= 0:
            raiz["extras"] = {"gt3r": {"layer": f"speed_part_{canal}"}}
        raices.append(len(nodos))
        nodos.append(raiz)
    doc = {
        "asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": raices}], "nodes": nodos,
        "buffers": [{"byteLength": len(datos)}],
        "bufferViews": [{"buffer": 0, "byteLength": len(datos)}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "type": "VEC3",
                       "count": len(puntos), "min": [-.5]*3, "max": [.5]*3}],
        "materials": [{"doubleSided": True, "pbrMetallicRoughness": {"baseColorFactor": c+[1]}}
                      for c in colores],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "material": i}]}
                   for i in range(len(colores))],
    }
    texto = json.dumps(doc, separators=(",", ":")).encode()
    texto += b" " * (-len(texto) % 4)
    return (struct.pack("<4sIII4s", b"glTF", 2, 28+len(texto)+len(datos), len(texto), b"JSON")
            + texto + struct.pack("<I4s", len(datos), b"BIN\0") + datos)


def generar(iso, perfil):
    mod = perfil/"mods/prueba_canales"
    (mod/"cars").mkdir(parents=True)
    (mod/"models").mkdir()
    (perfil/"config.ini").write_text(f"[game]\ndisc = {iso.resolve()}\n[video]\nfullscreen = off\n")
    (mod/"models/test.glb").write_bytes(caja_glb())
    (mod/"mod.ini").write_text("[mod]\nname = Speed parts test\n")
    (mod/"cars/test.ini").write_text("""[car]
label = prueba_canales
name = Speed parts test
donor = hsr2_concept_89
[dealer]
for_sale = no
[model]
file = models/test.glb
[raw.RACINGMODIFY]
0x18 = 4
0x19 = 25
0x1A = 50
0x1B = 4
""")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("gt4", type=Path)
    p.add_argument("perfil", type=Path)
    a = p.parse_args()
    generar(a.gt4, a.perfil)
