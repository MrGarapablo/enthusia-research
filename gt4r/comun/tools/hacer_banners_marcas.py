#!/usr/bin/env python3
"""Hace el banner (pase de dos fotos) de la sala de un fabricante nuevo del concesionario de GT4 Revisited.

GT4 guarda el banner de cada concesionario en `piece/tuner_screen/<fabricante>.strb`: dos texturas de 640x182 en 8 bits
(paleta de 256 entradas con el orden de entradas de PS2, alfa 0..128) que se alternan. GT4R lee ese fichero también para
un fabricante de un mod si el mod lo trae en `files/piece/tuner_screen/<clave>.strb`.

Gran Turismo 4 Spec II no usa ese fichero: su sala muestra fotos sueltas de 960x450, `piece/tuner_screen/img/<clave>_<n>.img`
(`Tex1` de 8 bits, n desde 0). Se escriben siempre las dos versiones; cada disco lee la suya y no se estorban. GT4R 0.3.0
declara cero fotos para las marcas de mod y por eso Spec II solo enseña la `_0`: pon primero la mejor.

    python hacer_banners_marcas.py <plantilla.strb> <salida> <clave>=<foto1>[@cx;cy]|<foto2>[@cx;cy] ...

`plantilla.strb` es el `renault.strb` del disco (`gt4tool extract <iso> piece/tuner_screen/renault.strb <dir>`).
`cx;cy` (0..1) es el centro del recorte en la foto (por defecto 0.5,0.5). Escribe `<salida>/<clave>.strb` y
`<salida>/img/<clave>_<n>.img`. `--spec2 <clave>=<foto>[@cx;cy]|...` da a Spec II otras fotos u otro recorte (de una en
adelante); con `--spec2` y sin `banners` solo se escriben las de Spec II.

Desde Python, `banner_commons()` descarga las dos fotos de Wikimedia Commons (licencias libres), escribe el `.strb` y
devuelve las líneas de atribución (URL, autor y licencia leídos de la API de Commons).
"""

import argparse
import json
import re
import shutil
import struct
import time
import urllib.parse
import urllib.request
from pathlib import Path

from PIL import Image

UA = {"User-Agent": "gt4r-mod-tools/1.0"}

ANCHO, ALTO = 640, 182
OFS_PIXELES = (0x6C00, 0x23700 + (0x6C00 - 0x6B90))  # píxeles de cada textura (la cabecera "Tex1" está 0x70 antes)
PALETA = 1024

ANCHO_S2, ALTO_S2 = 960, 450
# Cabecera de las fotos de Spec II, igual en las 244 de 433136 bytes: una textura T8 de 960x450 con los píxeles en 0x70
# y la paleta detrás.
CABECERA_S2 = bytes.fromhex(
    "546578310000000000000000f09b0600" "00000110010002003000000058000000" "00000000000000000000000000000000"
    "00003469060002206000000000000000" "00000000000000000000000000000000" "0ac0ef00040700007000000000001013"
    "c003c201f09706000010010010001000")


def recorte(ruta: str, centro: tuple[float, float], tamano: tuple[int, int] = (ANCHO, ALTO)) -> Image.Image:
    ancho, alto = tamano
    foto = Image.open(ruta).convert("RGB")
    escala = max(ancho / foto.width, alto / foto.height)
    foto = foto.resize((max(ancho, round(foto.width * escala)), max(alto, round(foto.height * escala))), Image.LANCZOS)
    x = min(max(round(foto.width * centro[0] - ancho / 2), 0), foto.width - ancho)
    y = min(max(round(foto.height * centro[1] - alto / 2), 0), foto.height - alto)
    return foto.crop((x, y, x + ancho, y + alto))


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


def foto_spec2(imagen: Image.Image) -> bytes:
    """Fichero `piece/tuner_screen/img/<clave>_<n>.img` de Spec II con una imagen de 960x450."""
    base = imagen.quantize(256, method=Image.Quantize.MEDIANCUT, kmeans=1)
    # Con tramado: a este tamaño los cielos y degradados hacen bandas con 256 colores.
    cuantizada = imagen.quantize(palette=base, dither=Image.Dither.FLOYDSTEINBERG)
    colores = (base.getpalette()[:768] + [0] * 768)[:768]
    paleta = bytearray(PALETA)
    for i in range(256):
        struct.pack_into("4B", paleta, indice_paleta(i) * 4, *colores[i * 3:i * 3 + 3], 0x80)
    return CABECERA_S2 + cuantizada.tobytes() + bytes(paleta)


def escribir_spec2(salida: Path, clave: str, fotos: list[tuple[str, tuple[float, float]]]) -> None:
    """`<salida>/img/<clave>_<n>.img` con las fotos `[(ruta, (cx, cy)), ...]`; quita las que sobren de otra vez."""
    carpeta = salida / "img"
    carpeta.mkdir(parents=True, exist_ok=True)
    for viejo in fotos_spec2(salida, clave):
        viejo.unlink()
    for n, (ruta, centro) in enumerate(fotos):
        (carpeta / f"{clave}_{n}.img").write_bytes(foto_spec2(recorte(ruta, centro, (ANCHO_S2, ALTO_S2))))


def fotos_spec2(carpeta: Path, clave: str) -> list[Path]:
    return sorted(f for f in (carpeta / "img").glob(f"{clave}_*.img") if re.fullmatch(re.escape(clave) + r"_\d+", f.stem))


def copiar_banner(strb: Path, mod: Path) -> None:
    """Lleva a un mod el banner `<clave>.strb` y, si están a su lado en `img/`, las fotos de Spec II."""
    destino = mod / "files" / "piece" / "tuner_screen"
    destino.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(strb, destino / strb.name)
    for foto in fotos_spec2(strb.parent, strb.stem):
        (destino / "img").mkdir(exist_ok=True)
        shutil.copyfile(foto, destino / "img" / foto.name)


def pedir(url: str, reintentos: int = 5) -> bytes:
    for i in range(reintentos):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60).read()
        except Exception as e:  # 429 de Commons: se espera y se reintenta
            print("  reintento", i + 1, e)
            time.sleep(8 * (i + 1))
    raise RuntimeError(url)


def descargar_commons(titulo: str, destino: Path, ancho: int | None = 1280) -> None:
    """Descarga `File:<titulo>` de Commons (reducido a `ancho` px si se indica) si no está ya en `destino`.

    Usa un ancho de miniatura estándar (960, 1280, 1920...): con otros, Commons responde 429.
    """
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


def banner_commons(plantilla: Path, salida: Path, clave: str, fotos: list[tuple[str, str]], carpeta_fotos: Path,
                   spec2: list[tuple[str, str]] | None = None) -> list[str]:
    """Banner `<salida>/<clave>.strb` con dos fotos de Commons `[(título, "cx;cy"), ...]`; devuelve la atribución.

    Escribe también las fotos de Spec II: las de `spec2` (mismo formato, una o más) o, si no se da, las mismas.
    """
    datos = bytearray(plantilla.read_bytes())
    fuentes = []
    fotos = fotos[:len(OFS_PIXELES)]
    spec2 = spec2 or fotos

    def local(titulo: str) -> str:
        # La caché va por título: si se cambia la foto de una marca no se reutiliza la anterior.
        ruta = carpeta_fotos / re.sub(r"[^\w.-]+", "_", titulo)
        descargar_commons(titulo, ruta)
        return str(ruta)

    for desplazamiento, (titulo, centro) in zip(OFS_PIXELES, fotos):
        escribir(datos, desplazamiento, recorte(local(titulo), leer_centro(centro)))
    escribir_spec2(salida, clave, [(local(titulo), leer_centro(centro)) for titulo, centro in spec2])
    for n, titulo in enumerate(dict.fromkeys(t for t, _ in (*fotos, *spec2)), 1):
        url, autor, licencia = metadatos_commons(titulo)
        fuentes.append(f"- `{clave}` foto {n}: {titulo} — {url} — autor: {autor or 'sin indicar'} — licencia: {licencia}")
    salida.mkdir(parents=True, exist_ok=True)
    (salida / f"{clave}.strb").write_bytes(datos)
    return fuentes


def leer_centro(texto: str) -> tuple[float, float]:
    cx, cy = (float(v) for v in texto.split(";")) if texto else (0.5, 0.5)
    return cx, cy


def leer_fotos(texto: str) -> tuple[str, list[tuple[str, tuple[float, float]]]]:
    """`clave=foto1[@cx;cy]|foto2[@cx;cy]` -> (clave, [(ruta, centro), ...])"""
    clave, fotos = texto.split("=", 1)
    return clave, [(ruta, leer_centro(centro)) for ruta, _, centro in (f.partition("@") for f in fotos.split("|"))]


def principal() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("plantilla", type=Path)
    p.add_argument("salida", type=Path)
    p.add_argument("banners", nargs="*", help="clave=foto1[@cx;cy]|foto2[@cx;cy]")
    p.add_argument("--spec2", nargs="+", default=[], metavar="clave=foto[@cx;cy]|...", help="fotos propias para Spec II")
    a = p.parse_args()
    if not a.banners and not a.spec2:
        p.error("indica algún banner o --spec2")
    plantilla = a.plantilla.read_bytes() if a.banners else b""
    propias = dict(leer_fotos(t) for t in a.spec2)
    a.salida.mkdir(parents=True, exist_ok=True)
    for texto in a.banners:
        clave, fotos = leer_fotos(texto)
        datos = bytearray(plantilla)
        for desplazamiento, (ruta, centro) in zip(OFS_PIXELES, fotos):
            escribir(datos, desplazamiento, recorte(ruta, centro))
        (a.salida / f"{clave}.strb").write_bytes(datos)
        propias.setdefault(clave, fotos)
        print(clave, "ok")
    for clave, fotos in propias.items():
        escribir_spec2(a.salida, clave, fotos)
        print(clave, "Spec II:", len(fotos), "fotos")


if __name__ == "__main__":
    principal()
