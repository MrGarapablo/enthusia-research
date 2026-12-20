"""Banco de carrera del Fiat Abarth 1000 TCR de Enthusia (511/733)."""
import argparse
from pathlib import Path
import subprocess
import sys

import numpy as np
from PIL import Image
import trimesh

from banco_pantera import Enthusia, exportar, piezas, ruedas, _lampara
from contrastar_espejos import caras, contrastar, detectar
from logos_modelo_enthusia import rotulo as rotulo_modelo
from pantera import ficha, mecanica, TOOLS
from smart import malla, revisar, _componer
from sonido import convertir
from superficies import opticas_delanteras

LABEL = "enth_abarth_1000_tcr"


def separar_espejos(d, menu, obj):
    candidatos = {p for p, rol, *_ in detectar(d) if rol == "espejo"}
    extra, (_, _, pares) = contrastar(d, menu, candidatos)
    if not pares:
        raise ValueError("No se pudieron contrastar los espejos")
    indices = {i for i, _, _ in extra}
    claves = {c for c, i, p, _ in caras(d) if p in candidatos or i in indices}
    encontrados = 0
    for (_, m, g), v, f, uv, n in piezas(obj, (0,)):
        puntos = np.rint(v*10000).astype(int)
        mask = np.array([tuple(sorted(map(tuple, puntos[t]))) in claves for t in f])
        encontrados += mask.sum()
        for espejo, grupo in ((True, f[mask]), (False, f[~mask])):
            if len(grupo):
                yield m, g, v, grupo, uv, n, espejo
    if encontrados != len(claves):
        raise ValueError("Caras de espejo ambiguas en el OBJ")


def llanta(menu, salida):
    obj = salida/"0733.obj"
    exportar(menu, obj, False, True)
    (_, _, gs), v, f, uv, n = max((p for p in piezas(obj, (1,))
                                   if np.ptp(p[1][:, 0]) < .12), key=lambda p: len(p[2]))
    v -= ruedas(menu)[1]
    v[:, 0] -= v[:, 0].max()
    v *= 1.02/np.linalg.norm(v[:, 1:], axis=1).max()
    tex = Image.open(salida/f"0733_texturas/gs{gs:03}.png").convert("RGB")
    return malla(v, f, uv, n, "chrome_tcr", tex.point(lambda x: min(255, round(2*x)))).export(file_type="glb")


def cuerpo(lotes, carpeta, noche, opticas):
    escena = trimesh.Scene()
    luces = []
    for m, g, v, f, uv, n, espejo in lotes:
        # M23 son los intermitentes. M9 (panel de matrícula) se conserva: el juego de origen la trae
        # (norma matriculas-del-juego, 2026-12-16).
        if m in (7, 16, 23) or (not noche and m in (22, 44)):
            continue
        xyz = v - [0, 0, 1]
        # M5 del nodo de carrocería es geometría sin textura, incluidos los pasos de rueda.
        tex = None if m == 5 else Image.open(carpeta/f"gs{g:03}.png").convert("RGBA")
        nombre, modo, color = "base", "OPAQUE", [255]*4
        if m == 5:
            nombre, color = "interior", [9, 9, 9, 255]
        elif espejo:
            nombre, modo = "chrome", "MASK"
            tex = Image.merge("RGBA", (Image.new("L", tex.size, 160),)*3 + (tex.getchannel("A"),))
        elif m == 13:
            nombre, modo = "glass", "BLEND"
            # Conservar los marcos opacos de GS7 y reducir la transmisión del cristal.
            tex.putalpha(tex.getchannel("A").point(lambda a: 255 - (255-a)//2))
        elif m in (0, 3, 14):
            nombre = "metal"
            tex = tex.convert("RGB").point(lambda x: min(255, round(1.65*x)))
            if m == 14:
                tex.putalpha(Image.open(carpeta/f"gs{g:03}.png").getchannel("A"))
                modo = "MASK"
        elif m in (12, 15, 18, 19, 43):
            modo = "MASK"
        elif m == 21:
            nombre, modo = ("brake_posicion" if noche else "brake_dia"), "MASK"
        elif m in (22, 44):
            nombre, modo = "head", "BLEND"
        if not noche and m in opticas:
            nombre = "optica_dia"
        if m in (21, 44):
            for signo in (-1, 1):
                lado = xyz[xyz[:, 0]*signo > 0]
                centro = (lado.min(0)+lado.max(0))/2
                frente = m == 44
                test = centro.copy()
                test[2] = lado[:, 2].max()+.04 if frente else lado[:, 2].min()-.04
                luces.append(_lampara(centro, delante=frente, test=test,
                    color=(1, .92, .75) if frente else (1, 0, 0),
                    power=14 if frente else 4, escala=(.65, .65) if frente else (.42, .42)))
        if modo == "OPAQUE" and tex is not None:
            tex = tex.convert("RGB")
        mesh = malla(xyz, f, uv, n, f"{nombre}_ca{m}", tex, modo, color)
        mesh.remove_unreferenced_vertices()
        escena.add_geometry(mesh, node_name=f"{nombre}_{m}")
    return escena.export(file_type="glb"), luces


def generar(iso, gt4, salida):
    disco = Enthusia(iso)
    d, menu = disco.read(511), disco.read(733)
    perfil = salida/"perfil"
    mod = perfil/"mods"/LABEL
    for sub in ("cars", "models", "images", "wheels"):
        (mod/sub).mkdir(parents=True)
    (perfil/"config.ini").write_text(f"[game]\ndisc = {gt4.resolve()}\n[video]\nfullscreen = off\nshowroom_wheels = on\n")
    obj = salida/"0511.obj"
    exportar(d, obj, False, True)
    lotes = list(separar_espejos(d, menu, obj))
    opticas = opticas_delanteras(d, ((m, v, f) for m, _, v, f, *_ in lotes))
    print("Ópticas diurnas:", sorted(opticas))
    carpeta = salida/"0511_texturas"
    for noche, nombre in enumerate(("dia", "noche")):
        glb, luces = cuerpo(lotes, carpeta, noche, opticas)
        (mod/f"models/{nombre}.glb").write_bytes(glb)
    (mod/"models/aro.glb").write_bytes(llanta(menu, salida))
    (mod/"wheels/tcr.ini").write_text("[wheel]\nlabel = enth_tcr_rim\nbrand = Fiat\nmodel = models/aro.glb\n")
    # Rótulo «ABARTH 1000 TCR» del selector de Enthusia.
    rotulo_modelo(disco, 511).save(mod/"images/tcr.png")
    sid = convertir(disco, 511, mod)
    datos = mecanica(ficha(d), cilindrada=982, motor="L4", traccion="RR")
    datos = datos.replace("[powertrain]", f"[powertrain]\nsound_id = {sid}")
    (mod/"mod.ini").write_text("[mod]\nname = Enthusia - Fiat Abarth 1000 TCR\nversion = 0.3.1\n")
    (mod/f"cars/{LABEL}.ini").write_text(f"""[car]
label = {LABEL}
name = Abarth 1000 TCR
maker = Fiat
year = 1970
price = 45000
category = racing
donor = _500_r_72
model = a160_98
{datos}[tires]
front = 225/50R13
rear = 225/50R13
[dealer]
for_sale = yes
list = legendary
logo = images/tcr.png
[paints]
Grigio Abarth = #B7BDBE
[model]
file = models/dia.glb
night = models/noche.glb
wheel = enth_tcr_rim
lower_mm = 0
[lamps]
head = {', '.join(luces[2:])}
tail = {', '.join(luces[:2])}
brake = {', '.join(luces[:2])}
[material.brake_dia]
ambient = 0.48
diffuse = 0.48
[material.brake_posicion]
emission = 0.35 0.06 0.04
[material.head_ca44]
emission = 1.25
[material.optica_dia]
ambient = 1.65
diffuse = 1.65
reflection = 0.75
""")
    return perfil


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("enthusia", "gt4", "gt4r", "salida"):
        p.add_argument(arg, type=Path)
    p.add_argument("--gles", action="store_true", help="OpenGL ES en el perfil (gpu = gles; Intel HD 630)")
    p.add_argument("--sin-miniatura", action="store_true", help="no genera la miniatura del concesionario")
    a = p.parse_args()
    perfil = generar(a.enthusia, a.gt4, a.salida.resolve())
    motor = a.gt4r.resolve()
    subprocess.run([motor.with_name("gt4tool"), "modcar", a.gt4, perfil/"mods"], check=True)
    revisar(perfil, motor, LABEL, 1, 2, {
        "lateral": (5.6, 90, .72, -1, .66),
        "frente": (4.8, 32, 1.22, -1, .67), "trasera": (5, 145, 1.42, -1, .68),
        "retrovisor": (1.5, 120, 1.05, -1, .87, .5), "interior": (.32, 90, 1.34, 1, 1.34, .2),
        "placa": (3.4, 180, 1.12, -1, .65), "faros": (3.1, 0, .8, -1, .55)}, gles=a.gles)
    if a.sin_miniatura:
        sys.exit()
    subprocess.run([sys.executable, TOOLS/"miniaturas_gt4r.py", perfil, a.gt4, motor,
                    perfil/"mods"/LABEL/"images", LABEL, "--objetivo", "0.65"], check=True)
    ini = perfil/"mods"/LABEL/f"cars/{LABEL}.ini"
    ini.write_text(ini.read_text().replace("[dealer]", f"[dealer]\nthumb = images/{LABEL}.png"))
