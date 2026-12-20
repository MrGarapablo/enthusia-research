#!/usr/bin/env python3
"""Logotipos reales de las marcas, descargados de internet, para el concesionario y las matrículas de GT4R.

Fuente: el repositorio público `filippofilip95/car-logos-dataset` (PNG con transparencia). Son marcas registradas de
sus titulares; uso personal en un mod local. Se descargan a una carpeta de caché (`salida/logos_web`).

- `rotulo(clave)`: PNG RGBA de 252x90 (`[dealer] logo` y emblema de la matrícula).
- `icono(clave)` / `cabecera(clave)`: 128x84 y 378x135 (`[maker] icon` / `logo`) de un fabricante nuevo.

Los logotipos oscuros (Audi, Nissan, VW, Maserati, Jaguar...) se pasan a blanco para leerse sobre el fondo oscuro del
concesionario y de la placa.
"""
from pathlib import Path
import urllib.request

import numpy as np
from PIL import Image, ImageFile, ImageFilter

ImageFile.LOAD_TRUNCATED_IMAGES = True
BASE = "https://raw.githubusercontent.com/filippofilip95/car-logos-dataset/master/logos/{carpeta}/{nombre}.png"
CACHE = Path(__file__).resolve().parents[3] / "salida" / "logos_web"

# clave: (archivo, modo, recorte (x0, y0, x1, y1) en fracciones del contenido visible)
# modo: "" tal cual, "blanco" todo a blanco, "claro" aclara solo los píxeles oscuros y poco saturados
MARCAS = {
    "alfa-romeo": ("alfa-romeo", "", None, "optimized"),
    "aston-martin": ("aston-martin", "claro", None),
    "audi": ("audi", "blanco", None),
    "bmw": ("bmw", "", None),
    "bmw-m": ("bmw-m", "", None),
    "bugatti": ("bugatti", "", None),
    "cadillac": ("cadillac", "claro", (0.0, 0.0, 1.0, 0.66)),
    "caterham": ("caterham", "claro", None),
    "chevrolet": ("chevrolet", "", (0.0, 0.0, 1.0, 0.62)),
    "citroen": ("citroen", "blanco", None),
    "corvette": ("chevrolet-corvette", "claro", (0.0, 0.0, 1.0, 0.72)),
    "de-tomaso": ("de-tomaso", "claro", None),
    "dodge": ("dodge", "", None),
    "ferrari": ("ferrari", "", None),
    "fiat": ("fiat", "", None),
    "ford": ("ford", "", None),
    "honda": ("honda", "", (0.0, 0.0, 1.0, 0.66)),
    "jaguar": ("jaguar", "blanco", None),
    "koenigsegg": ("koenigsegg", "claro", None),
    "lamborghini": ("lamborghini", "", None),
    "lancia": ("lancia", "", None),
    "land-rover": ("land-rover", "", None),
    "lexus": ("lexus", "", None),
    "lotus": ("lotus", "", None),
    "maserati": ("maserati", "blanco", None),
    "mazda": ("mazda", "", None),
    "mclaren": ("mclaren", "claro", None),
    "mercedes-benz": ("mercedes-benz", "claro", None),
    "mg": ("mg", "claro", None),
    "mini": ("mini", "blanco", None),
    "mitsubishi": ("mitsubishi", "", (0.0, 0.0, 1.0, 0.62)),
    "nissan": ("nissan", "claro", None),
    "nissan-gt-r": ("nissan-gt-r", "", None),
    "opel": ("opel", "blanco", None),
    "pagani": ("pagani", "", None),
    "plymouth": ("plymouth", "", None),
    "pontiac": ("pontiac", "", (0.0, 0.0, 1.0, 0.68)),
    "porsche": ("porsche", "", (0.2, 0.0, 0.78, 0.6)),
    "ruf": ("ruf", "claro", None),
    "saab": ("saab", "", None),
    "smart": ("smart", "claro", None),
    "subaru": ("subaru", "", None),
    "toyota": ("toyota", "claro", None),
    "tvr": ("tvr", "claro", None),
    "volkswagen": ("volkswagen", "blanco", None),
    "volvo": ("volvo", "claro", None),
    "wiesmann": ("wiesmann", "", None),
}

# Coche -> marca (el logotipo del modelo si el repositorio tiene uno propio: Corvette, GT-R, BMW M)
COCHES = {
    "prostreet": {
        "997gt2": "porsche", "997gt3": "porsche", "997gt3rs": "porsche", "997tt": "porsche", "caymans": "porsche",
        "carreragt": "porsche", "bmwm3e92": "bmw-m", "bmwmz4": "bmw-m", "camaron": "chevrolet",
        "cobaltss": "chevrolet", "corvette": "corvette", "corvettez06": "corvette", "challenger71": "dodge",
        "challengern": "dodge", "ctsv": "cadillac", "dbr9": "aston-martin", "focusst": "ford", "cosworth": "ford",
        "mustangshlbyn": "ford", "mustangshlbyo": "ford", "gtrproto": "nissan-gt-r", "skyliner35": "nissan-gt-r",
        "is350": "lexus", "lancerevo9": "mitsubishi", "lancerevox": "mitsubishi", "mazdaspeed3": "mazda",
        "mclarenf1": "mclaren", "murcielago640": "lamborghini", "zonda": "pagani", "veyron": "bugatti",
        "ccx": "koenigsegg", "r32": "volkswagen", "r8prod": "audi", "rs4": "audi", "s3": "audi", "s4": "audi",
        "ttn": "audi", "roadrunner": "plymouth", "solsticegxp": "pontiac", "civicsi": "honda",
    },
    "carbon": {"brera": "alfa-romeo", "charger06": "dodge", "europa": "lotus", "jaguarxk": "jaguar",
               "gallardo": "lamborghini"},
    "mw": {"997s": "porsche", "murcielago": "lamborghini", "corvettec6r": "corvette", "punto": "fiat"},
}
PREFIJOS = {"prostreet": "nfsp_", "carbon": "nfsc_", "mw": "nfsm_"}


def original(clave: str, cache: Path = CACHE) -> Image.Image:
    archivo, _modo, _recorte, *carpeta = MARCAS[clave]
    carpeta = carpeta[0] if carpeta else "original"
    destino = cache / f"{archivo}_{carpeta}.png"
    if not destino.is_file():
        cache.mkdir(parents=True, exist_ok=True)
        peticion = urllib.request.Request(BASE.format(carpeta=carpeta, nombre=archivo),
                                          headers={"User-Agent": "gt4r-mod-tools/1.0"})
        destino.write_bytes(urllib.request.urlopen(peticion, timeout=60).read())
    return Image.open(destino).convert("RGBA")


def preparar(clave: str, cache: Path = CACHE) -> Image.Image:
    """Logotipo recortado a lo visible, con el recorte y el color de legibilidad de `MARCAS`."""
    _, modo, recorte, *_ = MARCAS[clave]
    imagen = original(clave, cache)
    caja = imagen.getchannel("A").point(lambda a: 255 * (a > 20)).getbbox()
    imagen = imagen.crop(caja)
    if recorte:
        w, h = imagen.size
        imagen = imagen.crop((round(recorte[0] * w), round(recorte[1] * h), round(recorte[2] * w), round(recorte[3] * h)))
        imagen = imagen.crop(imagen.getchannel("A").point(lambda a: 255 * (a > 20)).getbbox())
    rgba = np.asarray(imagen).astype(float)
    luz = rgba[..., :3] @ np.array([0.299, 0.587, 0.114])
    if modo == "blanco":
        rgba[..., :3] = 245
    elif modo == "claro":
        sat = rgba[..., :3].max(axis=2) - rgba[..., :3].min(axis=2)
        oscuro = (luz < 95) & (sat < 60)
        rgba[oscuro, :3] = 235
    return Image.fromarray(rgba.astype(np.uint8), "RGBA")


def _componer(logo: Image.Image, tamano: tuple[int, int], ancho_max: float, alto_max: float, escala: int = 3) -> Image.Image:
    ancho, alto = tamano[0] * escala, tamano[1] * escala
    k = min(ancho_max * ancho / logo.width, alto_max * alto / logo.height)
    grande = logo.resize((max(1, round(logo.width * k)), max(1, round(logo.height * k))), Image.LANCZOS)
    lienzo = Image.new("RGBA", (ancho, alto), (0, 0, 0, 0))
    x, y = (ancho - grande.width) // 2, (alto - grande.height) // 2
    # Sombra suave: separa el logotipo del fondo, como en los rótulos de GT4.
    sombra = Image.new("RGBA", grande.size, (0, 0, 0, 255))
    sombra.putalpha(grande.getchannel("A").point(lambda a: int(a * 0.55)))
    capa = Image.new("RGBA", lienzo.size, (0, 0, 0, 0))
    capa.paste(sombra, (x + escala, y + 2 * escala), sombra)
    lienzo = Image.alpha_composite(lienzo, capa.filter(ImageFilter.GaussianBlur(1.5 * escala)))
    lienzo.alpha_composite(grande, (x, y))
    return lienzo.resize(tamano, Image.LANCZOS)


def rotulo(clave: str, cache: Path = CACHE) -> Image.Image:
    """252x90 del concesionario (`car_logo2`) y de la matrícula."""
    return _componer(preparar(clave, cache), (252, 90), 0.84, 0.78)


def icono(clave: str, cache: Path = CACHE) -> Image.Image:
    return _componer(preparar(clave, cache), (128, 84), 0.82, 0.82)


def cabecera(clave: str, cache: Path = CACHE) -> Image.Image:
    return _componer(preparar(clave, cache), (378, 135), 0.80, 0.80)


def generar_coches(juego: str, salida: Path, claves=None, cache: Path = CACHE) -> list[str]:
    """Escribe `<prefijo><coche>.png` (252x90) de cada coche del juego."""
    salida.mkdir(parents=True, exist_ok=True)
    hechos = []
    for coche, marca in COCHES[juego].items():
        if claves and coche not in claves:
            continue
        etiqueta = f"{PREFIJOS[juego]}{coche}"
        rotulo(marca, cache).save(salida / f"{etiqueta}.png")
        hechos.append(etiqueta)
    return hechos


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("salida", type=Path)
    p.add_argument("--juego", choices=PREFIJOS, nargs="+", default=list(PREFIJOS))
    p.add_argument("--makers", nargs="+", help="Marcas para icono y cabecera (<marca>_icon.png, <marca>_logo.png)")
    a = p.parse_args()
    for j in a.juego:
        print(*generar_coches(j, a.salida))
    for m in a.makers or ():
        icono(m).save(a.salida / f"{m}_icon.png")
        cabecera(m).save(a.salida / f"{m}_logo.png")
        print(m)
