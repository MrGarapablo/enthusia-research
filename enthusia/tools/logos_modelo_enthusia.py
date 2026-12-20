#!/usr/bin/env python3
"""Rótulos de modelo (`[dealer] logo`) de los coches de Enthusia, sacados del propio disco.

El selector de coches de Enthusia muestra arriba a la derecha el logotipo del modelo. Está en D001.BIN:
la entrada `coche + 797` (carrera 312..522 → 1109..1319) contiene una imagen TIM2 de 256x128 con el rótulo
en blanco sobre transparente. Desde la 1320 vienen logotipos de marcas y preparadores, que no se usan aquí.

    python -B enthusia/tools/logos_modelo_enthusia.py "Enthusia PR.iso" salida/logos_enthusia [--coches 332 449]

Escribe `<salida>/<coche>.png` (252x90, el tamaño de `piece/car_logo2` de GT4) y una hoja `_hoja.png`.
"""
import argparse
import struct
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
from enthusia_bin import Enthusia  # noqa: E402

DESPLAZAMIENTO = 797  # entrada del rótulo = entrada de carrera del coche + 797
PRIMERO, ULTIMO = 312, 522
ANCHO, ALTO = 252, 90


def _colores(raw: bytes, tipo: int, n: int) -> np.ndarray:
    if tipo == 3:  # RGBA32 con alfa de PS2 (0..128)
        c = np.frombuffer(raw, np.uint8)[: n * 4].reshape(-1, 4).copy()
    elif tipo == 2:  # RGBA16
        v = np.frombuffer(raw, "<u2")[:n].astype(np.uint32)
        c = np.stack([(v & 31) << 3, ((v >> 5) & 31) << 3, ((v >> 10) & 31) << 3,
                      np.where(v >> 15, 128, 0)], 1).astype(np.uint8)
    else:  # RGB24
        c = np.frombuffer(raw, np.uint8)[: n * 3].reshape(-1, 3)
        c = np.concatenate([c, np.full((len(c), 1), 128, np.uint8)], 1)
    c[:, 3] = np.clip(c[:, 3].astype(np.int32) * 2, 0, 255)
    return c


def _clut_lineal(c: np.ndarray) -> np.ndarray:
    """Deshace el entrelazado CSM1 de las paletas de 256 colores (bloques 8-15 ↔ 16-23)."""
    if len(c) != 256:
        return c
    c = c.reshape(8, 2, 2, 8, -1).copy()
    c[:, 0, 1], c[:, 1, 0] = c[:, 1, 0].copy(), c[:, 0, 1].copy()
    return c.reshape(256, -1)


def leer_tim2(d: bytes) -> Image.Image:
    """Primera imagen de la primera TIM2 de la entrada (indexada de 4/8 bits o RGBA32)."""
    p = d.find(b"TIM2")
    if p < 0:
        raise ValueError("sin TIM2")
    q = p + 16
    _, clen, ilen, hlen, ncol, _, _, ctipo, itipo, w, h = struct.unpack_from("<IIIHHBBBBHH", d, q)
    img = d[q + hlen: q + hlen + ilen]
    clut = d[q + hlen + ilen: q + hlen + ilen + clen]
    if itipo == 5:
        pal = _colores(clut, ctipo & 0x3F, ncol)
        px = (pal if ctipo & 0x80 else _clut_lineal(pal))[np.frombuffer(img, np.uint8)[: w * h]]
    elif itipo == 4:
        b = np.frombuffer(img, np.uint8)[: w * h // 2]
        px = _colores(clut, ctipo & 0x3F, ncol)[np.stack([b & 15, b >> 4], 1).ravel()]
    elif itipo == 3:
        px = _colores(img, 3, w * h)
    else:
        raise ValueError(f"TIM2 de tipo {itipo} no admitido")
    return Image.fromarray(px.reshape(h, w, 4), "RGBA")


def rotulo(disco: Enthusia, coche: int) -> Image.Image:
    """Rótulo del modelo `coche` (entrada de carrera 312..522 o de selección +222) en 252x90."""
    if coche > ULTIMO:
        coche -= 222
    if not PRIMERO <= coche <= ULTIMO:
        raise ValueError(f"entrada {coche} fuera de los coches")
    im = leer_tim2(disco.read(coche + DESPLAZAMIENTO))
    caja = im.getchannel("A").point(lambda a: 255 if a > 8 else 0).getbbox()
    if not caja:
        raise ValueError(f"rótulo vacío en {coche}")
    im = im.crop(caja)
    escala = min((ANCHO - 8) / im.width, (ALTO - 8) / im.height)
    im = im.resize((max(1, round(im.width * escala)), max(1, round(im.height * escala))), Image.LANCZOS)
    lienzo = Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0, 0))
    lienzo.alpha_composite(im, ((ANCHO - im.width) // 2, (ALTO - im.height) // 2))
    return lienzo


def hoja(imagenes: list[tuple[int, Image.Image]], destino: Path) -> None:
    cols = 6
    h = Image.new("RGB", (ANCHO * cols, (ALTO + 14) * ((len(imagenes) + cols - 1) // cols)), (70, 70, 70))
    d = ImageDraw.Draw(h)
    for i, (c, im) in enumerate(imagenes):
        x, y = (i % cols) * ANCHO, (i // cols) * (ALTO + 14)
        h.paste(im, (x, y + 14), im)
        d.text((x + 3, y + 1), str(c), fill=(255, 255, 0))
    h.save(destino)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("iso", type=Path)
    p.add_argument("salida", type=Path)
    p.add_argument("--coches", type=int, nargs="+", default=list(range(PRIMERO, ULTIMO + 1)))
    a = p.parse_args()
    a.salida.mkdir(parents=True, exist_ok=True)
    disco = Enthusia(str(a.iso))
    hechos = []
    for c in a.coches:
        im = rotulo(disco, c)
        im.save(a.salida / f"{c}.png")
        hechos.append((c, im))
    hoja(hechos, a.salida / "_hoja.png")
    print(f"{len(hechos)} rótulos en {a.salida}")


if __name__ == "__main__":
    main()
