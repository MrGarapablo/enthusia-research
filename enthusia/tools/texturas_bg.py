"""Reconstruye el banco GS02 de un escenario BG06 de Enthusia NTSC."""
import argparse
from pathlib import Path
import struct

import numpy as np
from PIL import Image, ImageDraw

from trazados import Enthusia, reloc_sections
from gs_texturas import address, decode


def _aplicar_tcd_paleta(pal_bytes, tcd_bytes):
    """Aplica SEC 7 (Tone Curve Data, 128 B) sobre la paleta CLUT de GS02 (SLUS_209.67:0x264488)."""
    if len(tcd_bytes) < 128:
        return pal_bytes
    luts = []
    sat = 1.0
    for ch in range(4):
        in_b, out_b, in_w, out_w, gamma, s_val = struct.unpack_from("<6f", tcd_bytes, ch * 32)
        if ch == 0:
            sat = s_val
        in_rng = max(in_w - in_b, 0.0625)
        out_rng = max(out_w - out_b, 0.0625)
        xs = np.arange(256, dtype=np.float32) / 255.0
        t = np.clip((xs - in_b) / in_rng, 0.0, 1.0)
        y = np.clip(out_b + out_rng * np.power(t, gamma), 0.0, 1.0)
        luts.append(y)
    arr = np.frombuffer(pal_bytes, dtype=np.uint8).reshape(-1, 4).copy()
    mask = (arr[:, 3] & 1) == 0  # entradas con bit 0 de alfa activo se omiten intactas
    if not mask.any():
        return pal_bytes
    r = luts[1][arr[mask, 0]]
    g = luts[2][arr[mask, 1]]
    b = luts[3][arr[mask, 2]]
    y = np.clip(0.299 * r + 0.587 * g + 0.114 * b, 0.0, 1.0)
    cb = (-0.168736 * r - 0.331264 * g + 0.5 * b) * sat
    cr = (0.5 * r - 0.418688 * g - 0.081312 * b) * sat
    yp = luts[0][np.clip((y * 255.0).astype(np.int32), 0, 255)]
    arr[mask, 0] = np.clip((yp + 1.402 * cr) * 255.0, 0.0, 255.0).astype(np.uint8)
    arr[mask, 1] = np.clip((yp - 0.344136 * cb - 0.714136 * cr) * 255.0, 0.0, 255.0).astype(np.uint8)
    arr[mask, 2] = np.clip((yp + 1.772 * cb) * 255.0, 0.0, 255.0).astype(np.uint8)
    return arr.tobytes()


def texturas(datos, *, aplicar_tcd=True):
    secciones = reloc_sections(datos)
    a, n = secciones[0]
    pc = datos[a:a+n]
    inicio, fin = struct.unpack_from("<II", pc, 4)
    b = pc[fin:]
    if pc[inicio:inicio+4] != b"BG06" or b[:4] != b"GS02":
        raise ValueError("Se esperaba BG06 con banco GS02")
    total, clut, _, _, b4, b8, dma, pix, p4, tabla = struct.unpack_from("<6H4I", b, 4)
    if (tabla != 32+48*total or pix+256*b8 != p4 or p4+256*b4 != dma
            or struct.unpack_from("<III", b, dma+64) != (64, clut, 0x52)
            or dma+112+256*clut > len(b) or clut+b8+b4 > 16384):
        raise ValueError("Distribución GS02 no compatible")
    # La paleta está tras los píxeles en disco. En VRAM va delante.
    pal = b[dma+112:dma+112+256*clut]
    if aplicar_tcd and len(secciones) > 7:
        a7, n7 = secciones[7]
        if n7 >= 128:
            pal = _aplicar_tcd_paleta(pal, datos[a7:a7+n7])
    raw = pal + b[pix:dma]
    orden = [address(0, x, y, 0, 1)[0]//4 for y in range(32) for x in range(64)]
    vram = bytearray(4194304)
    paginas = np.frombuffer(vram, "<u4", len(raw)//4).reshape(-1, 2048)
    paginas[:, orden] = np.frombuffer(raw, "<u4").reshape(-1, 2048)
    for i in range(total):
        p = 32+48*i
        bloque, = struct.unpack_from("<H", b, p+4)
        tex, = struct.unpack_from("<Q", b, p+16)
        if bloque >= b8+b4:
            raise ValueError(f"Bloque de textura {i} fuera del banco")
        # El bloque absoluto ya incluye el desplazamiento dentro de la página.
        tex = (tex & ~0x3fff) | (clut+bloque) | (b[p+3] << 39)
        yield i, decode(vram, tex)


def dilatar_alfa(im, pasadas=12):
    """Propaga el RGB de los píxeles opacos hacia los transparentes (a == 0) para eliminar halos en bordes."""
    arr = np.array(im, copy=True)
    a = arr[:, :, 3]
    if a.min() > 0 or a.max() == 0:
        return im
    mask = a > 0
    rgb = arr[:, :, :3].astype(np.float32)
    h, w = mask.shape
    for _ in range(pasadas):
        if mask.all():
            break
        acc = np.zeros_like(rgb)
        cnt = np.zeros((h, w), dtype=np.float32)
        for sy, dy, sx, dx in (
            (slice(0, h - 1), slice(1, h), slice(None), slice(None)),
            (slice(1, h), slice(0, h - 1), slice(None), slice(None)),
            (slice(None), slice(None), slice(0, w - 1), slice(1, w)),
            (slice(None), slice(None), slice(1, w), slice(0, w - 1)),
        ):
            m = mask[sy, sx]
            acc[dy, dx] += rgb[sy, sx] * m[:, :, None]
            cnt[dy, dx] += m
        nuevo = (~mask) & (cnt > 0)
        if not nuevo.any():
            break
        rgb[nuevo] = acc[nuevo] / cnt[nuevo, None]
        mask |= nuevo
    arr[:, :, :3] = np.clip(np.rint(rgb), 0, 255).astype(np.uint8)
    return Image.fromarray(arr, "RGBA")


def exportar(datos, destino):
    destino.mkdir(parents=True, exist_ok=True)
    miniaturas = []
    for i, imagen in texturas(datos):
        imagen.save(destino / f"gs{i:03}.png")
        imagen.thumbnail((80, 80))
        miniaturas.append(imagen.convert("RGB"))
    hoja = Image.new("RGB", (880, 100*((len(miniaturas)+9)//10)), "#323232")
    dibujo = ImageDraw.Draw(hoja)
    for i, imagen in enumerate(miniaturas):
        x, y = 88*(i % 10), 100*(i//10)
        hoja.paste(imagen, (x, y))
        dibujo.text((x, y+80), str(i), fill="white")
    hoja.save(destino / "resumen.jpg", quality=92)
    print(f"{len(miniaturas)} texturas en {destino}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso")
    parser.add_argument("entrada", type=int)
    parser.add_argument("destino", type=Path)
    args = parser.parse_args()
    exportar(Enthusia(args.iso).read(args.entrada), args.destino)
