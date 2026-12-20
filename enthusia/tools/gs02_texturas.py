#!/usr/bin/env python3
"""Explorador GS02 de coches Enthusia; interpreta la subida PSMCT32 embebida.

Uso: python -I gs02_texturas.py ENTRADA.bin DIRECTORIO_NUEVO HOJA.png
Los colores de CLD=0 dependen de la caché CLUT; se usa una hipótesis de banco
para poder inspeccionarlos. Los PNG no garantizan materiales ni alfa correctos.
"""
import pathlib
import struct
import sys

from PIL import Image, ImageDraw, ImageOps
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent))
from gs_texturas import address, decode


def build_vram(data):
    """Reconstruye la VRAM (bp=0,bw=1,PSMCT32) de la subida GS02 incrustada en una entrada CA06.

    Devuelve (vram, base, count): base es el offset del bloque GS02 (para
    componer direcciones de registro con base+0x20+indice*0x30) y count el
    número de descriptores de la tabla.
    """
    if len(data)<0x80 or data[0x60:0x64]!=b"CA06":
        raise ValueError("Entrada CA06 inválida")
    base=0x40+struct.unpack_from("<I",data,0x48)[0]
    if base+32>len(data) or data[base:base+4]!=b"GS02":
        raise ValueError("Bloque GS02 no encontrado")
    count=struct.unpack_from("<H",data,base+4)[0]
    if count>256 or base+0x20+count*0x30>len(data):
        raise ValueError("Tabla GS02 fuera de rango")
    dma=base+struct.unpack_from("<I",data,base+0x10)[0]
    if dma+0x70>len(data):
        raise ValueError("Cabecera DMA truncada")
    width,height=struct.unpack_from("<II",data,dma+0x40)
    if (struct.unpack_from("<I",data,dma+0x48)[0]!=0x52 or width!=64 or
            height>1024 or dma+0x70+width*height*4>len(data)):
        raise ValueError("Subida GS02 no compatible")
    pixels=data[dma+0x70:dma+0x70+width*height*4]
    vram=bytearray(4194304)
    for y in range(height):
        for x in range(width):
            pos,_=address(0,x,y,0,1)
            off=(y*width+x)*4
            vram[pos:pos+4]=pixels[off:off+4]
    return vram, base, count, dma, width, height


def main():
    if len(sys.argv)!=4:
        raise SystemExit(__doc__)
    source=pathlib.Path(sys.argv[1])
    data=source.read_bytes()
    vram, base, count, dma, width, height = build_vram(data)
    dest=pathlib.Path(sys.argv[2])
    dest.mkdir(parents=True,exist_ok=False)
    pictures=[]
    for index in range(count):
        rec=base+0x20+index*0x30
        tex=struct.unpack_from("<Q",data,rec+0x10)[0]
        if tex&0xffff==0xffff:
            continue
        try:
            img=decode(vram,tex)
        except ValueError:
            continue
        img.save(dest/f"{index:02d}_{tex:016x}.png")
        # Si la paleta es negra, la información puede residir en el alfa;
        # solo en la hoja se estira su contraste, nunca en el PNG original.
        alpha=img.getchannel("A")
        alpha_range=alpha.getextrema()
        rgb_range=img.convert("RGB").getextrema()
        mono=all(lo==hi for lo,hi in rgb_range)
        if mono and alpha_range[0]!=alpha_range[1]:
            display=ImageOps.autocontrast(alpha).convert("RGB")
            mode="alfa realzado"
        else:
            bg=Image.new("RGBA",img.size,(110,110,110,255))
            bg.alpha_composite(img)
            display=bg.convert("RGB")
            mode="color"
        if display.getbbox() is None or all(lo==hi for lo,hi in display.getextrema()):
            continue
        display.thumbnail((220,150),Image.Resampling.NEAREST)
        pictures.append((index,rec,tex,mode,display))
    sheet=Image.new("RGB",(960,max(1,(len(pictures)+3)//4)*190),"white")
    draw=ImageDraw.Draw(sheet)
    for k,(i,rec,tex,mode,img) in enumerate(pictures):
        x,y=k%4*240,k//4*190
        sheet.paste(img,(x,y))
        draw.text((x+3,y+153),f"{source.stem} GS02 #{i} +{rec:x}",fill="black")
        draw.text((x+3,y+169),f"{mode} {tex:016x}",fill="black")
    sheet.save(sys.argv[3])
    print(f"GS02=0x{base:x}, descriptores={count}, DMA=0x{dma:x}, datos=0x{dma+0x70:x}, {width}x{height}, imágenes={len(pictures)}")


if __name__=="__main__":
    main()
