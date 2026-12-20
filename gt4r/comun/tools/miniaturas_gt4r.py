#!/usr/bin/env python3
"""Miniaturas de coche (`[dealer] thumb`) con el aspecto de las de GT4: 160x100, fondo transparente, vista 3/4 frontal
baja desde la izquierda del coche y sombra suave.

Cada coche se renderiza en GT4R (carrera en Tsukuba, cámara fija `eye=`/`fov=`) dos veces con la misma cámara: con el coche
en la parrilla y, tras acelerar, con el coche ya fuera de plano. La diferencia da la máscara del coche y de su sombra;
el recorte se coloca como en el disco (coche de ~117 px de ancho, apoyado en la fila 86).

    python miniaturas_gt4r.py <perfil GT4R_DATA_DIR> <iso> <gt4r> <salida> <etiqueta>... [--mini]

Escribe `<salida>/<etiqueta>.png` (160x100) y con `--mini` también `<etiqueta>_mini.png` (50x30).
"""

import argparse
import math
import os
import re
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from scipy import ndimage

ANCHO, ALTO = 160, 100


def posicion(perfil: Path, iso: Path, gt4r: Path, etiqueta: str, circuito: str) -> tuple[tuple[float, float, float], tuple[float, float]]:
    """Posición y rumbo (x, z) del coche en la parrilla, de la línea "Drive: the car at (...) heading (...)" del juego."""
    entorno = dict(os.environ, GT4R_DATA_DIR=str(perfil),
                   GT4R_RACE=f"course={circuito},car={etiqueta},paint=0,cars=1,start=none,view=chase,hud=0,log=1")
    salida = subprocess.run([str(gt4r), str(iso), "--screen", "race", "--headless", "--pace", "off", "--shot-frame", "8",
                             "--shot", os.devnull + ".png"], env=entorno, capture_output=True, text=True)
    salida = salida.stdout + salida.stderr
    m = re.search(r"the car at \(([-\d.]+), ([-\d.]+), ([-\d.]+)\) heading \(([-\d.]+), ([-\d.]+)\)", salida)
    if not m:
        raise SystemExit(f"{circuito}: el juego no dice dónde está el coche")
    x, y, z, hx, hz = (float(v) for v in m.groups())
    return (x, y, z), (hx, hz)


def camara(coche, rumbo, distancia: float, yaw: float, altura: float, lado: float, objetivo: float) -> str:
    """eye=x:y:z:tx:ty:tz a `distancia` m del coche, `yaw` grados respecto a su morro; lado +1/-1 = a un lado u otro."""
    (cx, cy, cz), (hx, hz) = coche, rumbo
    a = math.radians(yaw)
    lx, lz = -hz, hx  # el costado
    ex = cx + distancia * (math.cos(a) * hx + lado * math.sin(a) * lx)
    ez = cz + distancia * (math.cos(a) * hz + lado * math.sin(a) * lz)
    return f"{ex:.2f}:{cy + altura - 0.4:.2f}:{ez:.2f}:{cx:.2f}:{cy + objetivo - 0.4:.2f}:{cz:.2f}"


def renderizar(perfil: Path, iso: Path, gt4r: Path, etiqueta: str, ojo: str, fov: float | None, destino: Path,
               circuito: str = "tsukuba", pintura: int = 0) -> tuple[Path, Path]:
    """Devuelve (con coche, sin coche)."""
    destino.mkdir(parents=True, exist_ok=True)
    carrera = f"course={circuito},car={etiqueta},paint={pintura},cars=1,start=none,view=chase,eye={ojo},hud=0"
    if fov:
        carrera += f",fov={fov}"
    entorno = dict(os.environ, GT4R_DATA_DIR=str(perfil), GT4R_RACE=carrera)
    subprocess.run([str(gt4r), str(iso), "--screen", "race", "--headless", "--pace", "off", "--shot-frame", "700",
                    "--keys", "wait12,shot:con,gas=1,wait250,shot:sin", "--shot", str(destino / "x.png")],
                   env=entorno, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return destino / "con.png", destino / "sin.png"


def mascara(con: Image.Image, sin: Image.Image) -> tuple[np.ndarray, np.ndarray]:
    """alfa (0..1) y color del coche; la sombra sale como negro con alfa parcial."""
    c = np.asarray(con.convert("RGB"), np.float32)
    s = np.asarray(sin.convert("RGB"), np.float32)
    dif = np.abs(c - s).max(axis=2)
    dif[:60, :200] = 0  # contador de FPS
    solido = dif > 20
    # la sombra proyectada conserva la textura del asfalto (correlación local alta con el fondo y más oscuro);
    # el costado oscuro del coche no
    lc, ls = c.mean(axis=2), s.mean(axis=2)
    hc, hs = lc - ndimage.gaussian_filter(lc, 3), ls - ndimage.gaussian_filter(ls, 3)
    mm = lambda x: ndimage.uniform_filter(x, 9)
    cov = mm(hc * hs)
    corr = cov / np.sqrt(np.maximum(mm(hc * hc) * mm(hs * hs), 1e-6))
    energia = mm(hs * hs) > 2.0
    oscuro = ndimage.gaussian_filter(lc, 2) < 0.97 * ndimage.gaussian_filter(ls, 2)
    plana = (corr > 0.7) & energia & oscuro
    plana = ndimage.binary_opening(plana, structure=np.ones((3, 3)))
    solido &= ~plana
    solido = ndimage.binary_closing(solido, structure=np.ones((7, 7)))  # reflejos iguales al fondo
    solido = ndimage.binary_fill_holes(solido)
    nucleo = ndimage.binary_opening(solido, structure=np.ones((11, 11)))  # fuera las tiras finas de sombra
    solido = ndimage.binary_dilation(nucleo, structure=np.ones((3, 3)), iterations=4) & solido
    etiquetas, n = ndimage.label(solido)
    if n > 1:  # solo el mayor bloque: el coche
        tamanos = ndimage.sum(solido, etiquetas, range(1, n + 1))
        solido = etiquetas == (1 + int(np.argmax(tamanos)))
    alfa = solido.astype(np.float32)  # la sombra se sintetiza en `componer` (la del juego cae hacia el sol)
    return alfa, c


def componer(alfa: np.ndarray, color: np.ndarray, ancho_coche: int = 117, base: int = 86) -> Image.Image:
    solido = alfa >= 0.99
    ys, xs = np.nonzero(solido)
    x0, x1, y0, y1 = xs.min(), xs.max(), ys.min(), ys.max()
    color = np.where(alfa[..., None] >= 0.99, color, 0)  # la sombra es negra
    rgba = np.dstack([color, alfa * 255]).astype(np.uint8)
    # el borde del coche: color sin mezclar con el fondo (se erosiona un píxel el alfa sólido)
    im = Image.fromarray(rgba, "RGBA")
    escala = ancho_coche / (x1 - x0 + 1)
    # caja del coche con margen para la sombra
    margen = 12
    recorte = im.crop((max(x0 - margen, 0), max(y0 - margen, 0), min(x1 + margen, im.width), min(y1 + margen, im.height)))
    recorte = recorte.resize((max(1, round(recorte.width * escala)), max(1, round(recorte.height * escala))), Image.LANCZOS)
    lienzo = Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0, 0))
    cx = (ANCHO - ancho_coche) // 2 + 1 - round(margen * escala) + round((x0 - max(x0 - margen, 0)) * escala) * 0
    px = (ANCHO - ancho_coche) // 2 - round(min(margen, x0) * escala)
    py = base - round((y1 - max(y0 - margen, 0)) * escala)
    sombra = Image.new("L", (ANCHO * 4, ALTO * 4), 0)
    ImageDraw.Draw(sombra).ellipse(((ANCHO / 2 - ancho_coche * 0.47) * 4, (base - 7) * 4, (ANCHO / 2 + ancho_coche * 0.47) * 4, (base + 3) * 4), fill=140)
    sombra = sombra.resize((ANCHO, ALTO), Image.LANCZOS).filter(ImageFilter.GaussianBlur(2.2))
    lienzo.paste((0, 0, 0, 255), (0, 0), sombra)  # óvalo suave bajo el coche, como el del disco
    lienzo.alpha_composite(recorte, (px, py))
    return lienzo


def principal() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("perfil", type=Path)
    p.add_argument("iso", type=Path)
    p.add_argument("gt4r", type=Path)
    p.add_argument("salida", type=Path)
    p.add_argument("etiquetas", nargs="+")
    # Óvalo (2026-12-12): desde este lado el sol deja la sombra detrás del coche (0 px fuera de él frente a ~15.000 en
    # midfield) y la luz es blanca y uniforme, como la de las miniaturas del disco; el recorte sale limpio.
    p.add_argument("--circuito", default="oval")
    p.add_argument("--objetivo", type=float, default=0.45, help="altura a la que mira la cámara sobre el suelo")
    p.add_argument("--distancia", type=float, default=5.8)
    p.add_argument("--yaw", type=float, default=24.0)
    p.add_argument("--altura", type=float, default=1.6)
    p.add_argument("--lado", type=float, default=-1.0)
    p.add_argument("--fov", type=float, default=None)
    p.add_argument("--mini", action="store_true")
    p.add_argument("--conservar", type=Path, help="carpeta donde dejar las capturas en bruto")
    a = p.parse_args()
    a.salida.mkdir(parents=True, exist_ok=True)
    coche = rumbo = None
    for etiqueta in a.etiquetas:
        if coche is None:
            coche, rumbo = posicion(a.perfil, a.iso, a.gt4r, etiqueta, a.circuito)
        ojo = camara(coche, rumbo, a.distancia, a.yaw, a.altura, a.lado, a.objetivo)
        with tempfile.TemporaryDirectory() as tmp:
            carpeta = a.conservar / etiqueta if a.conservar else Path(tmp)
            con, sin = renderizar(a.perfil, a.iso, a.gt4r, etiqueta, ojo, a.fov, carpeta, a.circuito)
            alfa, color = mascara(Image.open(con), Image.open(sin))
            miniatura = componer(alfa, color)
        miniatura.save(a.salida / f"{etiqueta}.png")
        if a.mini:
            miniatura.resize((50, 30), Image.LANCZOS).save(a.salida / f"{etiqueta}_mini.png")
        print(etiqueta, "ok")


if __name__ == "__main__":
    principal()
