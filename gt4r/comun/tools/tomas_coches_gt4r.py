#!/usr/bin/env python3
"""Tomas de revisión visual de un mod de GT4R (coches de cualquier juego) y hoja de contacto.

Para cada coche del mod hace doce tomas sin ventana en Mid-Field y Route 5: lateral, tres cuartos
delantero y trasero, frontal, trasera, rueda delantera de cerca, tres cuartos (con `cars=4` para ver el piloto de los
abiertos), faros nocturnos y zaga con y sin freno de día y de noche. Monta `hoja_<etiqueta>.png`. Es la lista de
`memoria/normas/revision-visual.md`: mira retrovisores sin cuadrado negro, ventanillas, tulipas claras con el
reflector, llantas enteras, matrículas centradas y luces de noche.

    python -B gt4r/comun/tools/tomas_coches_gt4r.py <mod> <perfil> --gt4r <gt4r> [--coches <etiqueta>...] [--gles]

El perfil es una carpeta `GT4R_DATA_DIR` con su `config.ini` (`disc =`, `fullscreen = off`); el mod se copia a
`<perfil>/mods/` (se sustituye si ya estaba). Las tomas quedan en `<perfil>/tomas/<etiqueta>/`.
"""
import argparse
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gles_gt4r import activar_gles  # noqa: E402


def ejecutar(gt4r, perfil, gles, etiqueta, curso, ncoches, vista, eye, destino, frame=12, teclas=None, hud=0):
    carrera = f"course={curso},car={etiqueta},paint=0,cars={ncoches},start=none,view={vista},hud={hud},log=1"
    if eye:
        carrera += f",eye={eye}"
    orden = [str(gt4r), "--screen", "race", "--headless", "--pace", "off", "--shot-frame", str(frame),
             "--shot", str(destino)]
    if gles:  # GT4R ignora --gles: se elige en el config.ini del perfil
        activar_gles(perfil)
    if teclas:
        orden += ["--keys", teclas]
    env = dict(os.environ, GT4R_DATA_DIR=str(perfil), GT4R_RACE=carrera)
    r = subprocess.run(orden, env=env, capture_output=True, text=True, timeout=600)
    return r.stdout + r.stderr


def posicion(gt4r, perfil, gles, etiqueta, ncoches=1):
    log = ejecutar(gt4r, perfil, gles, etiqueta, "midfield", ncoches, "chase", None, perfil / "_pos.png", 8)
    m = re.search(r"the car at \(([-\d.]+), ([-\d.]+), ([-\d.]+)\) heading \(([-\d.]+), ([-\d.]+)\)", log)
    if not m:
        raise SystemExit(f"{etiqueta}: no se pudo cargar el coche en midfield:\n{log[-1200:]}")
    return tuple(map(float, m.groups()))


def ojo(pos, dist, yaw, alto, lado=-1, mira=0.45, avance=0.0):
    """Cámara a `dist` m del punto del coche desplazado `avance` m hacia delante (yaw 0 = morro, 90 = costado)."""
    cx, cy, cz, hx, hz = pos
    n = math.hypot(hx, hz)
    hx, hz = hx / n, hz / n
    lx, lz = -hz, hx
    px, pz = cx + avance * hx, cz + avance * hz
    a = math.radians(yaw)
    ex = px + dist * (math.cos(a) * hx + lado * math.sin(a) * lx)
    ez = pz + dist * (math.cos(a) * hz + lado * math.sin(a) * lz)
    return f"{ex:.2f}:{cy + alto - 0.4:.2f}:{ez:.2f}:{px:.2f}:{cy + mira - 0.4:.2f}:{pz:.2f}"


def tomas(gt4r, perfil, gles, etiqueta, destino):
    destino.mkdir(parents=True, exist_ok=True)
    pos = posicion(gt4r, perfil, gles, etiqueta)
    vistas = {
        "1_lado": (5.0, 90, 0.7, -1, 0.45, 0.0), "2_tres_del": (5.8, 30, 1.2, -1, 0.5, 0.0),
        "3_tres_tra": (5.8, 150, 1.2, -1, 0.5, 0.0), "4_frente": (5.0, 0, 0.8, 1, 0.5, 0.0),
        "5_atras": (5.0, 180, 0.9, 1, 0.5, 0.0), "6_rueda": (2.6, 90, 0.5, -1, 0.3, 1.3),
    }
    salida = []
    for nombre, (d, yaw, al, lado, mira, avance) in vistas.items():
        ruta = destino / f"{nombre}.png"
        ejecutar(gt4r, perfil, gles, etiqueta, "midfield", 1, "chase", ojo(pos, d, yaw, al, lado, mira, avance), ruta, 30)
        salida.append((nombre, ruta))
    # Piloto con la parrilla de cuatro coches (con los donantes del disco solo se ve la figura con dos como máximo)
    pos4 = posicion(gt4r, perfil, gles, etiqueta, 4)
    ruta = destino / "7_piloto_4coches.png"
    ejecutar(gt4r, perfil, gles, etiqueta, "midfield", 4, "chase", ojo(pos4, 3.0, 60, 1.5, -1, 0.7), ruta, 30)
    salida.append(("7_piloto_4coches", ruta))
    # El casco puede quedar oculto tras el parabrisas (XLR-V, Tuscan).
    # Guardar también una cenital a resolución completa junto a la hoja.
    ejecutar(gt4r, perfil, gles, etiqueta, "midfield", 4, "chase",
             ojo(pos4, 1, 95, 3, -1, 0.6, -0.4), destino / "7b_cabina_4coches.png", 30)
    # chase muestra la zaga; back mira hacia el morro.
    for nombre, curso, vista, freno in (
        ("8_noche_freno", "route5", "chase", True),
        ("9_noche_frente", "route5", "back", False),
        ("10_dia_sin_freno", "midfield", "chase", False),
        ("11_dia_freno", "midfield", "chase", True),
        ("12_noche_posicion", "route5", "chase", False),
    ):
        ruta = destino / f"{nombre}.png"
        teclas = "wait30,gas=1,wait30,gas=0,brake=" + ("1" if freno else "0") + ",wait40"
        ejecutar(gt4r, perfil, gles, etiqueta, curso, 1, vista, None, ruta, 90, teclas=teclas)
        salida.append((nombre, ruta))
    ancho, alto = 640, 360
    lienzo = Image.new("RGB", (ancho * 3, alto * ((len(salida) + 2) // 3)))
    for i, (nombre, ruta) in enumerate(salida):
        if not ruta.is_file():
            continue
        im = Image.open(ruta).convert("RGB").resize((ancho, alto))
        ImageDraw.Draw(im).text((8, 8), f"{etiqueta} {nombre}", fill=(255, 255, 0))
        lienzo.paste(im, ((i % 3) * ancho, (i // 3) * alto))
    lienzo.save(destino / f"hoja_{etiqueta}.png")
    return destino / f"hoja_{etiqueta}.png"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("mod", type=Path)
    p.add_argument("perfil", type=Path)
    p.add_argument("--gt4r", type=Path, required=True)
    p.add_argument("--coches", nargs="*")
    p.add_argument("--gles", action="store_true")
    a = p.parse_args()
    destino_mod = a.perfil / "mods" / a.mod.name
    if destino_mod.exists():
        shutil.rmtree(destino_mod)
    shutil.copytree(a.mod, destino_mod)
    for etiqueta in a.coches or sorted(q.stem for q in (a.mod / "cars").glob("*.ini")):
        print(tomas(a.gt4r, a.perfil.resolve(), a.gles, etiqueta, a.perfil / "tomas" / etiqueta))


if __name__ == "__main__":
    sys.exit(main())
