#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# GS addressing tables: Copyright 2002-2026 PCSX2 Dev Team.
# Adapted to Python by Enthusia Research contributors, 2026-12-20.
# Source: https://github.com/PCSX2/pcsx2/blob/v2.8.2/pcsx2/GS/GSTables.cpp
"""Exploración de texturas de VRAM GS, a partir de TEX0 del CSV de gs_inspect.

Uso: python -I gs_texturas.py VRAM.bin vertices_gif.csv DIRECTORIO_NUEVO HOJA.png
Los TEX0 se eligen por región de pantalla; pueden pertenecer a otros objetos.
La CLUT CSM1 se interpreta desde VRAM al guardar el estado, no desde la caché
CLUT que pudiera estar activa en el instante de cada dibujo.
"""
import collections
import csv
import pathlib
import sys

import numpy as np
from PIL import Image, ImageDraw

# Direccionamiento basado en GSTables.cpp de PCSX2 v2.8.2.
B32 = ((0,1,4,5,16,17,20,21),(2,3,6,7,18,19,22,23),
       (8,9,12,13,24,25,28,29),(10,11,14,15,26,27,30,31))
B16 = ((0,2,8,10),(1,3,9,11),(4,6,12,14),(5,7,13,15),
       (16,18,24,26),(17,19,25,27),(20,22,28,30),(21,23,29,31))
C8 = (
 (0,4,16,20,32,36,48,52,2,6,18,22,34,38,50,54),
 (8,12,24,28,40,44,56,60,10,14,26,30,42,46,58,62),
 (33,37,49,53,1,5,17,21,35,39,51,55,3,7,19,23),
 (41,45,57,61,9,13,25,29,43,47,59,63,11,15,27,31))
CLUT4 = (0,1,4,5,8,9,12,13,2,3,6,7,10,11,14,15)


def address(psm, x, y, bp, bw):
    """Dirección de byte (y nibble en PSMT4); VRAM circular de 4 MiB."""
    if psm in (0x13, 0x14):
        four = psm == 0x14
        pw, ph, bx, by = (128,128,32,16) if four else (128,64,16,16)
        blocks = B16 if four else B32
        pages_per_row = max(1, bw >> 1)
        page = (y//ph)*pages_per_row + x//pw
        block = blocks[(y%ph)//by][(x%pw)//bx]
        xx, yy = x%bx, y%by
        c8 = (C8[yy&3][(xx&7)|((xx&16)>>1) if four else xx] ^ (32 if yy&4 else 0)) + (yy//4)*64
        if four:
            nib = 2*c8 - (c8&1) + ((xx&8)>>2)
            return (bp*256+page*8192+block*256+nib//2) % 4194304, nib&1
        return (bp*256+page*8192+block*256+c8) % 4194304, 0
    if psm in (0, 1, 2):
        sixteen = psm == 2
        pw, ph, bx, by = (64,64,16,8) if sixteen else (64,32,8,8)
        blocks = B16 if sixteen else B32
        page = (y//ph)*max(1,bw) + x//pw
        block = blocks[(y%ph)//by][(x%pw)//bx]
        xx, yy = x%bx, y%by
        if sixteen:
            col = ((yy//2)*32 + (yy%2)*4 + (xx%8//2)*8 + (xx%2)*2 + (xx//8))
            offset = col*2
        else:
            col = (yy//2)*16+(yy%2)*2+(xx//2)*4+(xx%2)
            offset = col*4
        return (bp*256+page*8192+block*256+offset) % 4194304, 0
    raise ValueError(f"PSM {psm:#x} no soportado")


def clut32(vram, bp, size):
    """CLUT CSM1 de 32 bits; véase clutTableT32I4/I8 en GSTables.cpp."""
    colors = np.zeros((size,4), dtype=np.uint8)
    for i in range(size):
        if size == 16:
            j = CLUT4[i]
        else:
            j = ((i&128) | ((i&64)>>1) | ((i&32)>>1) | ((i&16)<<2) |
                 ((i&8)>>2) | ((i&4)<<1) | ((i&2)<<1) | (i&1))
        p = (bp*256+j*4) % len(vram)
        colors[i] = np.frombuffer(vram[p:p+4], dtype=np.uint8)
    colors[:,3] = np.minimum(colors[:,3].astype(np.uint16)*2,255)
    return colors


def decode(vram, tex0):
    bp, bw, psm = tex0&0x3fff, (tex0>>14)&63, (tex0>>20)&63
    w, h = 1<<((tex0>>26)&15), 1<<((tex0>>30)&15)
    cbp, cpsm, csm = (tex0>>37)&0x3fff, (tex0>>51)&15, (tex0>>55)&1
    if len(vram) != 4194304 or not bw or w*h > 512*512 or psm not in (0,1,2,0x13,0x14):
        raise ValueError("Formato, dimensiones o TBW no compatibles")
    if psm in (0x13,0x14) and (cpsm != 0 or csm != 0):
        raise ValueError("Solo CLUT CSM1 PSMCT32")
    pal = None
    if psm in (0x13,0x14):
        csa, cld = (tex0>>56)&31, (tex0>>61)&7
        if psm == 0x14 and cld == 0 and csa:
            # Hipótesis: paleta de 256 colores cargada con anterioridad; CLD=0
            # reutiliza la caché y CSA selecciona un banco, no recarga 16.
            bank = min(csa,15)*16
            pal = clut32(vram, cbp, 256)[bank:bank+16]
        else:
            pal = clut32(vram, cbp, 16 if psm==0x14 else 256)
    out = np.zeros((h,w,4), dtype=np.uint8)
    for y in range(h):
        for x in range(w):
            pos, shift = address(psm,x,y,bp,bw)
            if psm == 0x14:
                out[y,x] = pal[(vram[pos]>>(4*shift))&15]
            elif psm == 0x13:
                out[y,x] = pal[vram[pos]]
            elif psm in (0,1):
                out[y,x,:3] = np.frombuffer(vram[pos:pos+3],dtype=np.uint8)
                out[y,x,3] = 255 if psm==1 else min(vram[(pos+3)%len(vram)]*2,255)
            else:
                v = int.from_bytes(vram[pos:pos+2], "little")
                out[y,x] = [(v&31)*255//31,((v>>5)&31)*255//31,((v>>10)&31)*255//31,255 if v&0x8000 else 0]
    return Image.fromarray(out)


def main():
    if len(sys.argv)!=5:
        raise SystemExit(__doc__)
    vram = pathlib.Path(sys.argv[1]).read_bytes()
    counts = collections.Counter()
    with open(sys.argv[2],encoding="utf-8",newline="") as f:
        for row in csv.DictReader(f):
            x,y = float(row["x"]),float(row["y"])
            if 190 <= x < 415 and 165 <= y < 310:
                counts[int(row["tex0"])] += 1
    dest=pathlib.Path(sys.argv[3])
    dest.mkdir(parents=True,exist_ok=False)
    items=[]
    for tex,count in counts.most_common(100):
        try:
            image=decode(vram,tex)
        except ValueError:
            continue
        name=f"tex0_{tex:016x}.png"
        image.save(dest/name)
        thumb=image.copy()
        # Componer sobre gris para no ocultar datos con alfa transparente.
        background=Image.new("RGBA",thumb.size,(90,90,90,255))
        background.alpha_composite(thumb)
        background.thumbnail((230,150),Image.Resampling.NEAREST)
        items.append((tex,count,background.convert("RGB")))
        if len(items)>=40:
            break
    sheet=Image.new("RGB",(1000,((len(items)+3)//4)*190),"white")
    draw=ImageDraw.Draw(sheet)
    for i,(tex,count,img) in enumerate(items):
        x,y=(i%4)*250,(i//4)*190
        sheet.paste(img,(x,y))
        draw.text((x+3,y+153),f"{tex:016x}",fill="black")
        draw.text((x+3,y+169),f"PSM {(tex>>20)&63:02x}  n={count}",fill="black")
    sheet.save(sys.argv[4])
    print(f"{len(items)} candidatos en {dest}; región de pantalla no atribuida al coche")


if __name__=="__main__":
    main()
