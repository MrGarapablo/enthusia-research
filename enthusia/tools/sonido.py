"""Convierte los bancos de motor SDAT de Enthusia SLUS-20967 a ENGN de GT4R."""
import argparse
from pathlib import Path
from struct import pack, unpack_from

from mallas import Enthusia, u32


def muestra(d, indice):
    cantidad = u32(d, 0x804)
    if d[0x800:0x804] != b"SDAT" or not 0 <= indice < cantidad <= 32:
        raise ValueError(f"SDAT inesperado: muestra {indice} de {cantidad}")
    bloque, longitud, hz = unpack_from("<3I", d, 0x810 + 32*indice)
    inicio = 0x820 + 32*cantidad + 16*bloque
    pcm = bytearray(d[inicio:inicio + 16*longitud])
    if not longitud or len(pcm) != 16*longitud or not hz:
        raise ValueError(f"Muestra vacía o truncada: {indice}")
    # Solo se complementa el byte predictor/escala. El resto ya es PS-ADPCM.
    pcm[::16] = pcm[::16].translate(INVERTIR)
    flags = pcm[1::16]
    if (any(b >> 4 > 4 or b & 15 > 12 for b in pcm[::16])
            or flags.count(6) != 1 or flags.count(3) != 1 or flags.index(6) >= flags.index(3)):
        raise ValueError(f"ADPCM o bucle inválido: {indice}")
    return hz, pcm


INVERTIR = bytes(reversed(range(256)))


def banco(d, tabla, ralenti):
    capas = bytearray()
    audio = bytearray()
    anterior = -1
    for pos in range(tabla, tabla + 320, 32):
        rpm, indice, _, bajo, alto, _ = unpack_from("<fI4f", d, pos)
        if indice == 0xffffffff:
            break
        hz, bucle = muestra(d, indice)
        # La primera toma tiene referencia 0; GT4R necesita un divisor real.
        # Prius y Estima Hybrid tienen ralentí cero: referencia de la segunda toma.
        base = round(rpm) or ralenti or round(unpack_from("<f", d, tabla+32)[0])
        lo = round(bajo)
        hi = 30000 if alto == 9999 else round(alto)
        if not (base > 0 and anterior < lo <= hi):
            raise ValueError(f"Cruce de capas inválido en {pos:#x}: {anterior}, {lo}, {hi}")
        capas.extend(pack("<HhhhII", base, lo, hi, 14500, round(hz*4096/44100), len(audio)))
        audio.extend(bucle)
        anterior = hi
    if not capas:
        raise ValueError("Tabla de capas vacía")
    inicio = 48 + len(capas)
    return pack("<4s11I", b"ENGN", 0, inicio, 0, len(audio), inicio,
                len(capas)//16, 48, 0, 0, 127, 127) + capas + audio


def convertir(disco, carrera, destino=None):
    k = carrera - 312
    if not 0 <= k < 211:
        raise ValueError("Entrada de carrera fuera de 312..522")
    coche = disco.read(carrera)
    p = next(u32(coche, j) for j in range(20, 60, 8) if u32(coche, j+4) == 488)
    ralenti = round(unpack_from("<f", coche, p+0x94)[0])
    bancos = {}
    for variante in range(4):
        datos = disco.read(2869 + 4*k + variante)
        motor = banco(datos, 0, ralenti)
        if variante == 0:
            bancos["engine"] = motor
        escape = banco(datos, 0x140, ralenti)
        for prefijo in ("normal", "turbo"):
            bancos[f"{prefijo}{variante}"] = escape
    sonido = 62000 + k
    if destino:
        for carpeta, contenido in bancos.items():
            ruta = destino/"files/sound"/carpeta/str(sonido)
            ruta.parent.mkdir(parents=True, exist_ok=True)
            ruta.write_bytes(contenido)
    return sonido


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("iso", type=Path)
    p.add_argument("carrera", type=int)
    p.add_argument("destino", type=Path, help="Carpeta raíz del mod")
    a = p.parse_args()
    print("sound_id =", convertir(Enthusia(a.iso), a.carrera, a.destino))
