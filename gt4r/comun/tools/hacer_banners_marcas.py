#!/usr/bin/env python3
"""Hace el banner (pase de dos fotos) de la sala de un fabricante nuevo del concesionario de GT4 Revisited.

GT4 guarda el banner de cada concesionario en `piece/tuner_screen/<fabricante>.strb`: dos texturas de 640x182 en 8 bits
(paleta de 256 entradas con el orden de entradas de PS2, alfa 0..128) que se alternan. GT4R lee ese fichero también para
un fabricante de un mod si el mod lo trae en `files/piece/tuner_screen/<clave>.strb`.

    python hacer_banners_marcas.py <plantilla.strb> <salida> <clave>=<foto1>[@cx;cy]|<foto2>[@cx;cy] ...

`plantilla.strb` es el `renault.strb` del disco (`gt4tool extract <iso> piece/tuner_screen/renault.strb <dir>`).
`cx;cy` (0..1) es el centro del recorte en la foto (por defecto 0.5,0.5). Escribe `<salida>/<clave>.strb`.

Desde Python, `banner_commons()` descarga las dos fotos de Wikimedia Commons (licencias libres), escribe el `.strb` y
devuelve las líneas de atribución (URL, autor y licencia leídos de la API de Commons).
"""

import argparse
import json
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

from PIL import Image

UA = {"User-Agent": "gt4r-mod-tools/1.0"}

ANCHO, ALTO = 640, 182
OFS_PIXELES = (0x6C00, 0x23700 + (0x6C00 - 0x6B90))  # píxeles de cada textura (la cabecera "Tex1" está 0x70 antes)
PALETA = 1024


def recorte(ruta: str, centro: tuple[float, float]) -> Image.Image:
    foto = Image.open(ruta).convert("RGB")
    escala = max(ANCHO / foto.width, ALTO / foto.height)
    foto = foto.resize((max(ANCHO, round(foto.width * escala)), max(ALTO, round(foto.height * escala))), Image.LANCZOS)
    x = min(max(round(foto.width * centro[0] - ANCHO / 2), 0), foto.width - ANCHO)
    y = min(max(round(foto.height * centro[1] - ALTO / 2), 0), foto.height - ALTO)
    return foto.crop((x, y, x + ANCHO, y + ALTO))


def indice_paleta(i: int) -> int:
    """El orden de entradas de la paleta de PS2 (CSM1): se intercambian los bloques de 8 entradas 8-15 y 16-23."""
    return (i & 0xE7) | ((i & 8) << 1) | ((i & 16) >> 1)


def escribir(datos: bytearray, desplazamiento: int, imagen: Image.Image) -> None:
    cuantizada = imagen.quantize(256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    paleta = cuantizada.getpalette()[:768]
    paleta += [0] * (768 - len(paleta))
    datos[desplazamiento:desplazamiento + ANCHO * ALTO] = cuantizada.tobytes()
    base = desplazamiento + ANCHO * ALTO
    for i in range(256):
        j = indice_paleta(i)
        datos[base + j * 4:base + j * 4 + 4] = bytes((*paleta[i * 3:i * 3 + 3], 0x80))


def pedir(url: str, reintentos: int = 5) -> bytes:
    for i in range(reintentos):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60).read()
        except Exception as e:  # 429 de Commons: se espera y se reintenta
            print("  reintento", i + 1, e)
            time.sleep(8 * (i + 1))
    raise RuntimeError(url)


def descargar_commons(titulo: str, destino: Path, ancho: int | None = 1600) -> None:
    """Descarga `File:<titulo>` de Commons (reducido a `ancho` px si se indica) si no está ya en `destino`."""
    if destino.is_file():
        return
    destino.parent.mkdir(parents=True, exist_ok=True)
    sufijo = f"?width={ancho}" if ancho else ""
    destino.write_bytes(pedir("https://commons.wikimedia.org/wiki/Special:FilePath/" + urllib.parse.quote(titulo) + sufijo))
    time.sleep(3)


def metadatos_commons(titulo: str) -> tuple[str, str, str]:
    """(URL de la página, autor, licencia) de `File:<titulo>` según la API de Commons."""
    url = "https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode(
        dict(action="query", titles="File:" + titulo, prop="imageinfo", iiprop="extmetadata|url", format="json"))
    info = next(iter(json.loads(pedir(url))["query"]["pages"].values()))["imageinfo"][0]
    time.sleep(2)
    m = info["extmetadata"]
    autor = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", m.get("Artist", {}).get("value") or "")).strip()
    return info.get("descriptionurl", ""), autor, m.get("LicenseShortName", {}).get("value", "?")


def banner_commons(plantilla: Path, salida: Path, clave: str, fotos: list[tuple[str, str]], carpeta_fotos: Path) -> list[str]:
    """Banner `<salida>/<clave>.strb` con dos fotos de Commons `[(título, "cx;cy"), ...]`; devuelve la atribución."""
    datos = bytearray(plantilla.read_bytes())
    fuentes = []
    for n, (desplazamiento, (titulo, centro)) in enumerate(zip(OFS_PIXELES, fotos), 1):
        # La caché va por título: si se cambia la foto de una marca no se reutiliza la anterior.
        ruta = carpeta_fotos / re.sub(r"[^\w.-]+", "_", titulo)
        descargar_commons(titulo, ruta)
        cx, cy = (float(v) for v in centro.split(";"))
        escribir(datos, desplazamiento, recorte(str(ruta), (cx, cy)))
        url, autor, licencia = metadatos_commons(titulo)
        fuentes.append(f"- `{clave}` foto {n}: {titulo} — {url} — autor: {autor or 'sin indicar'} — licencia: {licencia}")
    salida.mkdir(parents=True, exist_ok=True)
    (salida / f"{clave}.strb").write_bytes(datos)
    return fuentes


def principal() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("plantilla", type=Path)
    p.add_argument("salida", type=Path)
    p.add_argument("banners", nargs="+", help="clave=foto1[@cx;cy]|foto2[@cx;cy]")
    a = p.parse_args()
    plantilla = a.plantilla.read_bytes()
    a.salida.mkdir(parents=True, exist_ok=True)
    for texto in a.banners:
        clave, fotos = texto.split("=", 1)
        datos = bytearray(plantilla)
        for desplazamiento, foto in zip(OFS_PIXELES, fotos.split("|")):
            ruta, _, centro = foto.partition("@")
            cx, cy = (float(v) for v in centro.split(";")) if centro else (0.5, 0.5)
            escribir(datos, desplazamiento, recorte(ruta, (cx, cy)))
        (a.salida / f"{clave}.strb").write_bytes(datos)
        print(clave, "ok")


if __name__ == "__main__":
    principal()
