#!/usr/bin/env python3
"""Genera carrocerías de día y de noche de coches de calle para GT4 Revisited.

Extiende a otros modelos de calle de ProStreet el método validado con el SEAT León Cupra 0.3
(`carroceria_leon_cupra_gt4r.py`):

- Renombra todos los materiales verificando el papel que les da `role_of` (`gltf.cpp`): las piezas
  `*_BODY` y `*_WINDOW_*` que no son carrocería pintada ni cristal (chasis, marcos negros, emblemas,
  juntas, desempañador o el techo `CARBONFIBRE_BODY` del BMW M3 E92) quedan en papel `normal`.
- Descarta las mallas `WINDOW_*` duplicadas que exporta ProStreet (ventanillas laterales y, en el
  GT-R R35, también la luneta trasera) y usa cristales oscuros `[10, 12, 16, 224]` sin `doubleSided`.
- Tulipas delanteras claras y tulipas traseras sin pase de reflejo para no lavar el rojo.
- Separa luces de posición nocturna, freno y tercera luz mediante capas `MASK` a 2 mm de la óptica,
  fieles a cada coche real (anillo exterior y semicírculo de freno en el Golf R32, barras LED Celis
  en aletas y maletero con freno solo exterior en el M3 E92, cámara superior en el Focus ST y los
  cuatro aros de 12 LED en el GT-R R35, más la tercera luz de cada uno).
- Faros nocturnos con emisión `1,9` en parábolas y proyectores (y aros 3D en el M3 E92).
- Matrículas al estilo de GT4 (europeas `0,47 × 0,10 m` o japonesas `0,33 × 0,165 m`) colocadas por
  trazado de rayos sobre el hueco real del paragolpes o del portón.
"""

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import re
import struct
import sys

import numpy as np
import trimesh
from PIL import Image


SEPARACION = 0.002
SEPARACION_MATRICULA = 0.004
EMISION_POSICION = [0.55, 0.08, 0.06]
EMISION_FARO = [1.9, 1.9, 1.8]

CRISTAL = [10, 12, 16, 224]
# Cristal oscuro y casi transparente: el velo gris claro anterior apagaba la parábola cromada.
TULIPA_FARO = [16, 20, 26, 32]
TULIPA_PILOTO = [255, 236, 236, 28]

CROMO = (92, 96, 102, 255)  # difusa metálica media-oscura: GT4R suma el reflejo ambiental sobre metal_*
COLOR_ESCAPE = (62, 62, 66, 255)  # acero oscuro reflectante (metal_escape_*)
GRIS_PLACA = (46, 48, 50)
FUENTES = ("arialbd.ttf", "Arial Bold.ttf", "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf")

PALABRAS = {
    "BODY": "CASCO", "WINDOW": "VENTANA", "GLASS": "VIDRIO", "LIGHT": "LUZ", "LAMP": "FOCO",
    "HEAD": "CABEZA", "BRAKE": "FRENO", "TAIL": "COLA", "METAL": "MTL", "CHROME": "CROMO",
    "PAINT": "PINTURA",
}


@dataclass(frozen=True)
class PlacaSpec:
    pieza: str
    altura: float
    tamano: tuple[float, float] = (0.47, 0.10)
    tema: str = "oscura"  # "oscura" (VW, BMW, Nissan, Ford en GT4) o "clara" (SEAT en GT4)
    x_centro: float = 0.0  # desplazamiento lateral (p. ej. matrícula descentrada del Evo X)
    # `pieza` admite varias piezas separadas por coma ("TRUNK,BUMPER_REAR"): se traza contra todas.


@dataclass(frozen=True)
class LogoSpec:
    """Emblema recortado de `<CARPETA>_BADGING.png` (caja en píxeles de la textura de 256x256)."""
    caja: tuple[int, int, int, int]
    ancho_max: float = 0.80  # fracción del ancho útil de la placa
    alto_max: float = 0.70   # fracción del alto de la placa
    brillo: float = 1.0      # >1 aclara el emblema (insignias grises y finas que se pierden sobre la placa oscura)


@dataclass(frozen=True)
class LuzTraseraSpec:
    nombre: str
    piezas: tuple[str, ...]
    zona: tuple[float, float, float, float]
    modo: str  # "freno_pos", "freno", "posicion"
    metodo: str = "diff"  # "diff", "atlas_tdu", "anillo_r32", "barras_celis", "puntos"
    dilatar: int = 1
    intensidad: float = 0.55
    umbral: int = 24  # incremento mínimo on/off del método "diff" (texturas de poco contraste necesitan menos)
    puntos: float = 0.0
    por_centro_uv: bool = False
    es_tercera: bool = False
    partir_x: float | None = None  # separa aro exterior/interior por |x| para [lamps]


@dataclass(frozen=True)
class FaroSpec:
    subindices: tuple[str, ...] | None
    zona: tuple[float, float, float, float]
    excluir: tuple[float, float, float, float] | None = None
    subindices_extra: tuple[str, ...] = ()  # p. ej. aros angel-eyes 3D del M3 E92
    auto: bool = False  # selecciona las caras brillantes del atlas HEADLIGHT_ON (sin zonas a mano)


@dataclass(frozen=True)
class RecetaCarroceria:
    carpeta: str
    up: float
    fwd: float
    texto_matricula: tuple[tuple[str, tuple[int, int, int]], ...]
    placa_delantera: "PlacaSpec | None"
    placa_trasera: "PlacaSpec | None"
    faro: FaroSpec
    luces_traseras: tuple[LuzTraseraSpec, ...]
    luces_por_signo: bool = False  # una pieza trae los dos lados (Carbon): los puntos se parten por el signo de x
    faro_rugosidad: float = 0.2  # el metal del faro refleja el cielo; con un valor alto sale mate en lugar de blanco lechoso
    sin_luz_central: bool = False  # sin destello de [lamps] en el centro (barra de luz continua)
    logo: LogoSpec | None = None  # si existe, la placa lleva el emblema (y el texto, si lo hay, a su derecha)
    # Logotipo del modelo (`logo_modelo_gt4r.py`, el mismo del concesionario): sustituye al texto de la placa
    logo_imagen: object = None


RECETAS: dict[str, RecetaCarroceria] = {
    "leoncupra": RecetaCarroceria(
        carpeta="LEONCUPRA",
        up=0.0693,
        fwd=-0.0400,
        texto_matricula=(("Leon ", GRIS_PLACA), ("Cupra", (176, 22, 30))),
        placa_delantera=PlacaSpec("BUMPER_FRONT", 0.335, tema="clara"),
        placa_trasera=PlacaSpec("BUMPER_REAR", 0.330, tema="clara"),
        faro=FaroSpec(subindices=None, zona=(0.0, 0.0, 0.75, 1.0), excluir=(0.66, 0.55, 1.0, 1.0)),
        luces_traseras=(
            LuzTraseraSpec("aro_porton", ("TRUNK",), (0.29, 0.0, 0.57, 0.53), modo="freno_pos"),
            LuzTraseraSpec("aro_aleta", ("OPTICA_TRASERA_LEFT", "OPTICA_TRASERA_RIGHT"),
                           (0.29, 0.0, 0.57, 0.53), modo="posicion"),
            LuzTraseraSpec("tercera", ("TRUNK",), (0.37, 0.80, 1.0, 1.0), modo="freno",
                           metodo="puntos", dilatar=0, puntos=3.5, por_centro_uv=True, es_tercera=True),
        ),
    ),
    "r32": RecetaCarroceria(
        carpeta="R32",
        up=0.0507,
        fwd=0.0760,
        texto_matricula=(), logo=LogoSpec((104, 90, 256, 130)),
        placa_delantera=PlacaSpec("BUMPER_FRONT", 0.365),
        placa_trasera=PlacaSpec("BUMPER_REAR", 0.375),
        faro=FaroSpec(subindices=("2", "3"), zona=(0.0, 0.0, 0.80, 0.77)),
        luces_traseras=(
            # En el Golf V europeo real, de noche luce el anillo circular completo del piloto exterior
            # (rodeando el intermitente central); al frenar se aviva el semicírculo exterior + 3.ª luz.
            LuzTraseraSpec("freno_exterior", ("OPTICA_TRASERA_LEFT", "OPTICA_TRASERA_RIGHT"),
                           (0.25, 0.16, 0.49, 0.80), modo="freno_pos"),
            LuzTraseraSpec("anillo_interior", ("OPTICA_TRASERA_LEFT", "OPTICA_TRASERA_RIGHT"),
                           (0.47, 0.16, 0.64, 0.80), modo="posicion", metodo="anillo_r32",
                           dilatar=0, intensidad=0.85),
            LuzTraseraSpec("tercera", ("SPOILER",), (0.74, 0.0, 1.0, 0.15), modo="freno",
                           por_centro_uv=False, es_tercera=True),
        ),
    ),
    "focusst": RecetaCarroceria(
        carpeta="FOCUSST",
        up=0.0555,
        fwd=0.0075,
        texto_matricula=(), logo=LogoSpec((140, 195, 256, 250), ancho_max=0.55),
        placa_delantera=PlacaSpec("BUMPER_FRONT", 0.305),
        placa_trasera=PlacaSpec("TRUNK", 0.675),
        faro=FaroSpec(subindices=("1",), zona=(0.0, 0.0, 0.77, 0.78)),
        luces_traseras=(
            LuzTraseraSpec("piloto", ("OPTICA_TRASERA_LEFT", "OPTICA_TRASERA_RIGHT"),
                           (0.0, 0.0, 0.44, 0.68), modo="freno_pos"),
            LuzTraseraSpec("tercera", ("SPOILER",), (0.0, 0.73, 0.88, 1.0), modo="freno",
                           por_centro_uv=True, es_tercera=True),
        ),
    ),
    "bmwm3e92": RecetaCarroceria(
        carpeta="BMWM3E92",
        up=0.0073,
        fwd=-0.1250,
        texto_matricula=(("M3", (232, 235, 238)),), logo=LogoSpec((78, 78, 162, 168), ancho_max=0.45),
        placa_delantera=PlacaSpec("BUMPER_FRONT", 0.335),
        placa_trasera=PlacaSpec("TRUNK", 0.635),
        faro=FaroSpec(subindices=("1",), zona=(0.0, 0.50, 0.74, 1.0), subindices_extra=("2",)),
        luces_traseras=(
            # E92 Coupé real: barras horizontales LED Celis de posición en aleta y maletero;
            # freno solo en la cámara superior exterior y en la tercera luz de la luneta.
            LuzTraseraSpec("freno_aleta", ("OPTICA_TRASERA_LEFT", "OPTICA_TRASERA_RIGHT"),
                           (0.35, 0.01, 0.96, 0.17), modo="freno"),
            LuzTraseraSpec("celis_aleta", ("OPTICA_TRASERA_LEFT", "OPTICA_TRASERA_RIGHT"),
                           (0.03, 0.16, 0.96, 0.33), modo="posicion", metodo="barras_celis",
                           dilatar=1, intensidad=0.95),
            LuzTraseraSpec("celis_maletero", ("TRUNK",),
                           (0.24, 0.44, 0.96, 0.85), modo="posicion", metodo="barras_celis",
                           dilatar=1, intensidad=0.95),
            LuzTraseraSpec("tercera", ("BASE",), (0.18, 0.88, 1.0, 1.0), modo="freno",
                           por_centro_uv=True, es_tercera=True),
        ),
    ),
    "skyliner35": RecetaCarroceria(
        carpeta="SKYLINER35",
        up=0.0049,
        fwd=-0.0260,
        texto_matricula=(), logo=LogoSpec((0, 0, 95, 72)),
        placa_delantera=PlacaSpec("BUMPER_FRONT", 0.345, tamano=(0.33, 0.165)),
        placa_trasera=PlacaSpec("BUMPER_REAR", 0.475, tamano=(0.33, 0.165)),
        faro=FaroSpec(subindices=("0",), zona=(0.0, 0.25, 1.0, 0.67)),
        luces_traseras=(
            LuzTraseraSpec("aros", ("OPTICA_TRASERA_LEFT", "OPTICA_TRASERA_RIGHT"),
                           (0.0, 0.0, 0.82, 0.78), modo="freno_pos", partir_x=0.58),
            LuzTraseraSpec("tercera", ("SPOILER",), (0.0, 0.79, 0.65, 1.0), modo="freno",
                           por_centro_uv=True, es_tercera=True),
        ),
    ),
}


def papel(nombre: str) -> str:
    """El papel que da `role_of` de gltf.cpp (motor GT3R compartido con GT4R)."""
    n = nombre.lower()
    for claves, rol in (
        (("paint", "body"), "pintura"),
        (("glass", "window"), "cristal"),
        (("chrome", "metal"), "metal"),
        (("brake", "tail"), "freno"),
        (("head", "lamp", "light"), "lampara"),
    ):
        if any(k in n for k in claves):
            return rol
    return "normal"


def neutro(texto: str) -> str:
    for palabra, cambio in PALABRAS.items():
        texto = re.sub(palabra, cambio, texto, flags=re.IGNORECASE)
    return texto.lower()


def material(nombre: str, rol: str, *, textura=None, color=(255, 255, 255, 255), alfa=None,
             emision=None, rugosidad=0.5, doble=False, corte=0.5):
    if papel(nombre) != rol:
        raise ValueError(f"{nombre}: GT4R lo leería como {papel(nombre)}, no como {rol}")
    kw = {}
    if textura is not None:
        kw["baseColorTexture"] = textura
    if emision is not None:
        kw["emissiveFactor"] = emision
    if alfa == "MASK":
        kw["alphaCutoff"] = corte
    return trimesh.visual.material.PBRMaterial(
        name=nombre, baseColorFactor=list(color), alphaMode=alfa, metallicFactor=0.0,
        roughnessFactor=rugosidad, doubleSided=doble, **kw,
    )


def _dilatar(mascara: np.ndarray, dentro: np.ndarray, pasos: int) -> np.ndarray:
    led = mascara.copy()
    for _ in range(pasos):
        crecido = led.copy()
        crecido[1:] |= led[:-1]
        crecido[:-1] |= led[1:]
        crecido[:, 1:] |= led[:, :-1]
        crecido[:, :-1] |= led[:, 1:]
        led = crecido & dentro
    return led


def mascara_luces(texturas: Path, carpeta: str, spec: LuzTraseraSpec) -> Image.Image:
    """Construye la textura RGBA (alfa MASK) de una luz trasera."""
    if spec.metodo == "atlas_tdu":
        sufijo = "TAILLIGHT_MASK" if spec.modo == "posicion" else "BRAKELIGHT_MASK"
        with Image.open(texturas / f"{carpeta}_KIT00_{sufijo}.png") as imagen:
            rgba = np.array(imagen.convert("RGBA"))
        rgba[..., :3] = np.round(rgba[..., :3] * spec.intensidad).astype(np.uint8)
        return Image.fromarray(rgba)
    off = np.asarray(Image.open(texturas / f"{carpeta}_KIT00_BRAKELIGHT_OFF.png").convert("RGBA")).copy()
    imagen_on = Image.open(texturas / f"{carpeta}_KIT00_BRAKELIGHT_ON.png").convert("RGBA")
    if imagen_on.size != (off.shape[1], off.shape[0]):  # atlas ON y OFF de tamaños distintos (Mustang '67)
        off = np.asarray(Image.fromarray(off).resize(imagen_on.size, Image.LANCZOS)).copy()
    on = np.asarray(imagen_on).copy()
    alto, ancho = off.shape[:2]
    dentro = np.zeros((alto, ancho), dtype=bool)
    u0, v0, u1, v1 = spec.zona
    dentro[int(v0 * alto):int(np.ceil(v1 * alto)), int(u0 * ancho):int(np.ceil(u1 * ancho))] = True

    if spec.metodo == "anillo_r32":
        # Mitad interior del anillo circular de posición del Golf V R32 (simétrica al semicírculo ON).
        inc_on = (on[..., 0].astype(int) - off[..., 0].astype(int)) >= 24
        ys, xs = np.nonzero(inc_on & (np.arange(ancho)[None, :] < int(0.7 * ancho)))
        cx, cy = float(xs.max()), float((ys.min() + ys.max()) / 2)
        rad = float((ys.max() - ys.min()) / 2)
        yy, xx = np.mgrid[:alto, :ancho]
        dist = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
        rojo_off = off[..., 0].astype(int) - off[..., 1].astype(int) > 25
        led = dentro & (dist <= rad + 1.5) & (dist >= rad * 0.46) & rojo_off
        fuente_rgb = np.clip(off[..., :3].astype(float) * 1.45, 0, 255)
    elif spec.metodo == "barras_celis":
        # Tres barras horizontales de fibra óptica LED del BMW M3 E92 (dibujadas en el atlas OFF/ON).
        r_f = off[..., 0].astype(float)
        kernel = np.ones(15) / 15.0
        fondo_v = np.apply_along_axis(lambda col: np.convolve(col, kernel, mode="same"), 0, r_f)
        rojo_off = off[..., 0].astype(int) - off[..., 1].astype(int) > 45
        led = dentro & (r_f - fondo_v > 10.0) & rojo_off & (off[..., 0] >= 85)
        led = _dilatar(led, dentro, spec.dilatar)
        fuente_rgb = np.clip(off[..., :3].astype(float) * 1.35, 0, 255)
    else:
        incremento = on[..., 0].astype(int) - off[..., 0].astype(int)
        rojo = on[..., 0].astype(int) > on[..., 1].astype(int) + 32
        led = rojo & (incremento >= spec.umbral) & dentro
        led = _dilatar(led, dentro, spec.dilatar)
        if not led.any():  # luz encendida blanca o sin rojo dominante (Gallardo Spyder): se toma el aumento de brillo
            brillo = on[..., :3].astype(int).sum(axis=2) - off[..., :3].astype(int).sum(axis=2)
            led = _dilatar((brillo >= 3 * spec.umbral) & dentro, dentro, spec.dilatar)
        if spec.metodo == "puntos" and spec.puntos > 0:
            nucleo = (on[..., 1].astype(int) > 150) & dentro
            filas, columnas = np.nonzero(nucleo)
            yy, xx = np.mgrid[:alto, :ancho]
            led = np.zeros_like(led)
            centros = []
            for c in sorted(set(columnas // 10)):
                sel = columnas // 10 == c
                cy, cx = filas[sel].mean(), columnas[sel].mean()
                if centros and abs(cx - centros[-1][1]) < 8:
                    continue
                centros.append((cy, cx))
                led |= (yy - cy) ** 2 + (xx - cx) ** 2 <= spec.puntos ** 2
            led &= dentro
        fuente_rgb = on[..., :3].astype(float)

    if not led.any():
        raise ValueError(f"{carpeta}/{spec.nombre}: no hay píxeles de luz en la zona {spec.zona}")

    rgba = on.copy()
    rgba[..., :3] = np.clip(np.round(fuente_rgb * spec.intensidad), 0, 255).astype(np.uint8)
    rgba[..., 3] = np.where(led, 255, 0)
    return Image.fromarray(rgba)


def _recortar_logo(ruta: Path, spec: LogoSpec) -> Image.Image:
    """El emblema de la textura `BADGING`, recortado a su contenido visible."""
    im = Image.open(ruta).convert("RGBA")
    # Las cajas están en coordenadas de 256x256; algunos atlas (Europa de Carbon) son de 512x512.
    ex, ey = im.width / 256, im.height / 256
    x0, y0, x1, y1 = spec.caja
    im = im.crop((round(x0 * ex), round(y0 * ey), round(x1 * ex), round(y1 * ey))) if (ex, ey) != (1, 1) else im.crop(spec.caja)
    caja = Image.fromarray((np.asarray(im)[..., 3] > 40).astype(np.uint8) * 255).getbbox()
    im = im.crop(caja) if caja else im
    if spec.brillo != 1.0:
        r, g, b, a = im.split()
        rgb = Image.merge("RGB", (r, g, b)).point(lambda v: min(255, round(v * spec.brillo)))
        im = Image.merge("RGBA", (*rgb.split(), a))
    return im


def textura_matricula(texto, tamano=(0.47, 0.10), tema="oscura", fuente=None, logo=None,
                      logo_spec=None) -> Image.Image:
    """Placa al estilo de los coches de GT4 (oscura con marco claro o clara, europea o japonesa)."""
    from PIL import ImageDraw, ImageFont

    escala = 400 / tamano[1]
    ancho, alto = round(tamano[0] * escala), 400
    placa = Image.new("RGBA", (ancho, alto), (0, 0, 0, 0))
    d = ImageDraw.Draw(placa)
    radio = min(ancho, alto) * 0.11
    if tema == "oscura":
        borde, fondo = (148, 152, 156, 255), (20, 22, 24, 255)
    else:
        borde, fondo = (150, 152, 150, 255), (222, 225, 220, 255)
    d.rounded_rectangle((0, 0, ancho - 1, alto - 1), radio, fill=borde)
    d.rounded_rectangle((10, 10, ancho - 11, alto - 11), max(4, radio - 8), fill=fondo)

    ruta_fuente = None
    for nombre in ([fuente] if fuente else []) + list(FUENTES):
        try:
            ImageFont.truetype(nombre, 64)
            ruta_fuente = nombre
            break
        except OSError:
            continue
    if ruta_fuente is None:
        raise RuntimeError("no se encontró una fuente negrita para la matrícula (usa --fuente)")

    util = ancho * 0.86
    emblema = None
    if logo is not None:
        spec = logo_spec or LogoSpec((0, 0, 1, 1))
        k = min(util * spec.ancho_max / logo.width, alto * spec.alto_max / logo.height)
        emblema = logo.resize((max(1, round(logo.width * k)), max(1, round(logo.height * k))), Image.LANCZOS)
    hueco = alto * 0.10 if emblema is not None and texto else 0
    libre = util - (emblema.width + hueco if emblema is not None else 0)

    tam_px = int(alto * (0.46 if tamano[0] / tamano[1] < 2.5 else 0.62))
    letra = ImageFont.truetype(ruta_fuente, tam_px)
    total = sum(d.textlength(t, font=letra) for t, _ in texto)
    if texto and total > libre:
        tam_px = max(24, int(tam_px * libre / total))
        letra = ImageFont.truetype(ruta_fuente, tam_px)
        total = sum(d.textlength(t, font=letra) for t, _ in texto)

    conjunto = total + (emblema.width + hueco if emblema is not None else 0)
    x = (ancho - conjunto) / 2
    if emblema is not None:
        placa.alpha_composite(emblema, (round(x), round((alto - emblema.height) / 2)))
        x += emblema.width + hueco
    if texto:
        caja = d.textbbox((0, 0), "".join(t for t, _ in texto), font=letra)
        y = (alto - (caja[3] + caja[1])) / 2
        for trozo, color in texto:
            d.text((x, y), trozo, font=letra, fill=color + (255,))
            x += d.textlength(trozo, font=letra)
    out_size = (256, 128) if tamano[0] / tamano[1] < 2.5 else (512, 128)
    return placa.resize(out_size, Image.LANCZOS)


def _rayos_z(vertices, caras, origenes, direccion):
    """Distancia a lo largo de ±z hasta la primera cara (Möller-Trumbore)."""
    tri = vertices[caras]
    a, e1, e2 = tri[:, 0], tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]
    d = np.array([0.0, 0.0, direccion])
    p = np.cross(d, e2)
    det = (e1 * p).sum(axis=1)
    validas = np.abs(det) > 1e-12
    a, e1, e2, p, det = a[validas], e1[validas], e2[validas], p[validas], det[validas]
    salida = []
    for o in origenes:
        s = o - a
        u = (s * p).sum(axis=1) / det
        q = np.cross(s, e1)
        v = (q * d).sum(axis=1) / det
        t = (e2 * q).sum(axis=1) / det
        golpe = (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 0)
        salida.append(t[golpe].min() if golpe.any() else np.nan)
    return np.array(salida)


# `[lamps]` de GT4R 0.2.0: valores que escribe `gt4tool car-lamps` en los coches del disco.
COLOR_LUZ_FARO = (1.0, 0.97, 0.92)
COLOR_LUZ_PILOTO = (1.0, 0.0, 0.0)
POTENCIA_FARO = 16      # estrechez del haz: 16 en un faro, 4 en un piloto
POTENCIA_PILOTO = 4
ESCALA_TERCERA = (1.6, 0.3)  # tercera luz: barra ancha y baja
DISTANCIA_TEST_TRASERA = 0.015


def _num(valor: float) -> str:
    texto = f"{valor:.3f}".rstrip("0").rstrip(".")
    return "0" if texto in ("-0", "") else texto


def _lampara(punto, *, delante: bool, test, color, power: int, escala=None, fade: int = 1) -> str:
    """Una lámpara de `[lamps]` con todos los campos, sin nada heredado del donante.

    Marco glTF del cuerpo: +Z hacia delante. Un faro mira a +Z y un piloto a -Z; `across` es el
    lado largo de la lámpara (en el disco, -X en los faros y +X en los pilotos).
    """
    mira = (0, 0, 1) if delante else (0, 0, -1)
    lado = (-1, 0, 0) if delante else (1, 0, 0)
    sx, sy = escala if escala is not None else (1, 1)
    # En una barra (tercera luz) `across` y `scale` coinciden en su largo, como en el disco.
    return (f"{' '.join(_num(v) for v in punto)} faces {' '.join(map(str, mira))}"
            f" across {' '.join(map(str, lado))} scale {_num(sx)} {_num(sy)}"
            f" test {' '.join(_num(v) for v in test)} color {' '.join(_num(v) for v in color)}"
            f" power {power} fade {fade}")


def _normalizar_carbon(prefijo: str, pieza: str) -> tuple[str, str]:
    """Traduce los materiales de las ópticas de un coche de Carbon a los nombres de ProStreet.

    Carbon exporta `LEFT_OPTICA_TRASERA_KIT00_BULB`, `LEFT_OPTICA_DELANTERA_KIT00_ALUMINUM`,
    `LENTE_LEFT_PILOTO_KIT00_GLASS`...; ProStreet, `KIT00_OPTICA_TRASERA_OFF` / `KIT00_OPTICA_DELANTERA_ON` /
    `LENTE` con la pieza `OPTICA_TRASERA_LEFT`, `OPTICA_DELANTERA_GLASS_LEFT`... Con esos nombres funciona
    toda la cadena (receta automática, `[lamps]`, capas de luz).
    """
    m = re.fullmatch(r"(LEFT|RIGHT)_OPTICA_(TRASERA|DELANTERA)_KIT00_\w+", prefijo)
    if m:
        lado, tipo = m.group(1), m.group(2)
        return ("KIT00_OPTICA_TRASERA_OFF" if tipo == "TRASERA" else "KIT00_OPTICA_DELANTERA_ON",
                f"OPTICA_{tipo}_{lado}")
    m = re.fullmatch(r"LENTE_(LEFT|RIGHT)_(FARO|PILOTO)_KIT00_GLASS", prefijo)
    if m:
        return "LENTE", f"OPTICA_{'DELANTERA' if m.group(2) == 'FARO' else 'TRASERA'}_GLASS_{m.group(1)}"
    if prefijo == "LENTE_FOGLIGHT_GLASS":
        return "LENTE", "FOGLIGHT_GLASS"
    return prefijo, pieza


def _bin_hash(nombre: str) -> int:
    """Hash de nombres de NFS (ProStreet, Carbon y Most Wanted): h = h * 33 + c con semilla 0xFFFFFFFF."""
    h = 0xFFFFFFFF
    for c in nombre.encode():
        h = (h * 33 + c) & 0xFFFFFFFF
    return h


class CarroceriaGT4R:
    def __init__(self, modelo: str, export: Path, matriculas: bool = True, fuente: str | None = None,
                 lacado: bool = True, receta: "RecetaCarroceria | None" = None):
        if receta is None and modelo not in RECETAS:
            raise KeyError(f"modelo desconocido '{modelo}'; disponibles: {', '.join(RECETAS)}")
        self.modelo = modelo
        self.receta = receta or RECETAS[modelo]
        self.export = Path(export)
        self.matriculas = matriculas
        self.fuente = fuente
        self.lacado = lacado
        self.texturas = self.export / "textures"
        r = self.receta
        conv = np.array([[0, 1, 0, 0], [0, 0, 1, r.up], [1, 0, 0, r.fwd], [0, 0, 0, 1]], dtype=float)
        escena = trimesh.load(self.export / "stock_normales_agrupado.glb", force="scene", process=False)
        informe_ruta = self.export / "informe.json"
        informe = json.loads(informe_ruta.read_text(encoding="utf-8")) if informe_ruta.is_file() else {}
        self.origen_tdu = informe.get("origen") == "Test Drive Unlimited"
        self.matriculas_tdu_xy = informe.get("matriculas_tdu_xy_m", {})
        self.marcadores = informe.get("marcadores", {})
        self.matriculas_nfs = informe.get("matriculas_nfs", {})
        # ¿La exportación trae datos de placas del juego? ProStreet/Carbon: marcadores; MW: clave `matriculas_nfs`
        # (aunque esté vacía); TDU: `matriculas_tdu_xy_m`. Las exportaciones antiguas sin ellos usan el detector.
        self.placas_del_juego = bool(self.marcadores or "matriculas_nfs" in informe
                                     or (self.origen_tdu and self.matriculas_tdu_xy))
        materiales = informe.get("materiales", {})
        self.piezas = []
        self.escamoteables = {}
        for nodo in escena.graph.nodes_geometry:
            transformacion, nombre = escena.graph[nodo]
            malla = escena.geometry[nombre]
            mat = malla.visual.material
            prefijo = mat.name
            pieza = nombre[len(prefijo) + 1:].rsplit("_", 1)[0] if nombre.startswith(prefijo + "_") else nombre
            subindice = nombre.rsplit("_", 1)[-1] if "_" in nombre else ""
            prefijo, pieza = _normalizar_carbon(prefijo, pieza)
            total = conv @ transformacion
            vertices = trimesh.transformations.transform_points(malla.vertices, total)
            normales = malla.vertex_normals @ total[:3, :3].T
            uv = np.asarray(getattr(malla.visual, "uv", None) if getattr(malla.visual, "uv", None) is not None else np.zeros((len(malla.vertices), 2)), dtype=float)
            # Shader de ProStreet de la pieza (`informe.json`: nodo `<COCHE>_KIT00_<PIEZA>_A__<n>`).
            parte, _, indice = nodo.rpartition("__")
            shader = next((fila[1] for fila in materiales.get(parte, []) if str(fila[0]) == indice), None)
            self.piezas.append(dict(
                nodo=nodo, nombre=nombre, shader=shader, material=mat, prefijo=prefijo, pieza=pieza, subindice=subindice,
                v=vertices, n=normales, uv=uv, f=np.asarray(malla.faces),
            ))
            sombreado = (self.origen_tdu and prefijo == "PLASTICO") or (
                informe.get("sombreado_tdu") and prefijo == "paint_carbon") or (
                informe.get("oclusion_tdu") and not prefijo.startswith(("WINDOW_", "LENTE")))
            if sombreado and "color" in malla.visual.vertex_attributes:
                self.piezas[-1]["sombreado_tdu"] = malla.visual.vertex_attributes["color"]
            giro = informe.get("escamoteables", {}).get(nodo)
            if giro:
                if "transformacion" in giro:
                    cambio = np.asarray(giro["transformacion"])
                else:  # Primera exportación del F40, con ángulo estimado.
                    cambio = trimesh.transformations.rotation_matrix(
                        -np.deg2rad(giro["grados"]), giro["eje"], giro["pivote"])
                offset = conv[:3, 3]
                abiertos = trimesh.transform_points(vertices - offset, cambio) + offset
                self.escamoteables[nodo] = dict(self.piezas[-1], v=abiertos, n=normales @ cambio[:3, :3].T)
        # Recetas a mano (R32, Focus ST, M3, GT-R, León): sus placas iban en un paragolpes o maletero a ojo y con
        # delantera. Norma del usuario (2026-12-10): solo se pone lo que da el juego de origen, y donde lo da.
        if self.placas_del_juego and not self.origen_tdu:
            from dataclasses import replace as _reemplazar
            nuevas = {}
            for lado, nombre_spec in (("del", "placa_delantera"), ("tra", "placa_trasera")):
                spec = getattr(self.receta, nombre_spec)
                if spec is None or spec.pieza == "*":
                    continue
                marca = self.marcador_matricula(lado)
                nuevas[nombre_spec] = None if marca is None else _reemplazar(
                    spec, pieza="*", altura=marca[1] + self.receta.up, x_centro=marca[0])
            if nuevas:
                self.receta = _reemplazar(self.receta, **nuevas)
        # Algunos coches (Road Runner) exportan `SEAT_LEFT` con las dos butacas desplazadas respecto al eje y una
        # asoma por el lateral. Si la pieza abarca los dos lados y su centro se aparta más de 10 cm, se recentra.
        for q in self.piezas:
            if "SEAT" not in q["pieza"].upper() or not len(q["v"]):
                continue
            x_min, x_max = q["v"][:, 0].min(), q["v"][:, 0].max()
            centro = (x_min + x_max) / 2
            if x_min < -0.15 and x_max > 0.15 and abs(centro) > 0.10:
                q["v"] = q["v"] - np.array([centro, 0.0, 0.0])
        # Carbon exporta los dos techos (`KIT00_ROOF_A` macizo y `KIT00_ROOF_SUN_A` con cristal) superpuestos: el
        # macizo tapa a medias el cristal del Brera. Si hay techo de cristal se descarta el macizo.
        if any("_KIT00_ROOF_SUN_A__" in q["nodo"] for q in self.piezas):
            self.piezas = [q for q in self.piezas if "_KIT00_ROOF_A__" not in q["nodo"]]
        # TDU ya tiene la jerarquía y las dos ópticas instanciadas, con índices distintos.
        if not self.origen_tdu:
            self._espejar_faltantes()

    def marcador_matricula(self, lado: str) -> tuple[float, float] | None:
        """Centro (x lateral, y altura) de la placa que marca el modelo de NFS, en el marco de la exportación.

        ProStreet y Carbon guardan en cada paragolpes un marcador (80 bytes por entrada, nombre en hash BIN) llamado
        `LICENSE_PLATE_REAR`; `extraer_prostreet.py` los vuelca a `informe.json`. No hay marcador delantero.
        Devuelve None si el coche no lo trae. Aún sin `up`: el llamador lo suma.
        """
        # Most Wanted trae la malla `LICENSEPLATE` (límites en `matriculas_nfs`, con tamaño); ProStreet y Carbon, solo
        # un marcador con la posición (y la inclinación, sin tamaño). Nombres: ProStreet `LICENSE_PLATE_REAR`,
        # Carbon `REAR_LICENSE_PLATE`.
        malla = self.matriculas_nfs.get(lado)
        if malla:
            (_, y0, z0), (_, y1, z1) = malla
            return (y0 + y1) / 2, (z0 + z1) / 2
        # El lado lo da el signo de x (hacia delante): el Challenger '71 de Carbon trae dos marcadores
        # `REAR_LICENSE_PLATE`, uno en x=-2,38 (trasera) y otro en x=+2,38 (delantera).
        claves = {f"{_bin_hash(n):08x}" for n in ("LICENSE_PLATE_REAR", "REAR_LICENSE_PLATE",
                                                   "LICENSE_PLATE_FRONT", "FRONT_LICENSE_PLATE")}
        signo = 1 if lado == "del" else -1
        for pieza, marcas in self.marcadores.items():
            if "_KIT00_" not in pieza:
                continue
            for m in marcas:
                x_raw, y_raw, z_raw = m["posicion"]
                if m["hash"] in claves and x_raw * signo > 0:
                    return float(y_raw), float(z_raw)
        return None

    def _espejar_faltantes(self) -> None:
        """Crea la pieza espejada de las `*_LEFT` o `*_RIGHT` que ProStreet exporta sin su pareja."""
        claves = {(p["prefijo"], p["pieza"], p["subindice"]) for p in self.piezas}
        nuevas = []
        for p in self.piezas:
            for a, b in (("LEFT", "RIGHT"), ("RIGHT", "LEFT")):
                if a not in p["pieza"]:
                    continue
                if p["v"][:, 0].min() < -0.15 and p["v"][:, 0].max() > 0.15:
                    continue  # la pieza ya contiene los dos lados (IS 350)
                pieza = p["pieza"].replace(a, b)
                if (p["prefijo"], pieza, p["subindice"]) in claves:
                    continue
                q = dict(p)
                q["pieza"] = pieza
                q["nombre"] = p["nombre"].replace(a, b)
                q["v"] = p["v"] * np.array([-1.0, 1.0, 1.0])
                q["n"] = p["n"] * np.array([-1.0, 1.0, 1.0])
                q["f"] = p["f"][:, ::-1].copy()
                nuevas.append(q)
                claves.add((q["prefijo"], pieza, q["subindice"]))
        self.piezas.extend(nuevas)

    @staticmethod
    def _uv_imagen(p):
        uv = p["uv"].copy()
        uv[:, 1] = 1.0 - uv[:, 1]
        # Mallas simétricas en ProStreet (p. ej. faro izquierdo del GT-R R35) usan UVs espejadas u in [-1, 0].
        uv[:, 0] = np.where(uv[:, 0] < -1e-4, np.abs(uv[:, 0]), uv[:, 0])
        fuera = (uv < -1e-4) | (uv > 1.0001)
        if fuera.any():
            uv = np.where(np.isclose(uv, 1.0, atol=1e-4), 1.0, np.mod(uv, 1.0))
        return uv

    def _caras_zona(self, p, zona, por_centro=False, excluir=None):
        uv = self._uv_imagen(p)[p["f"]]
        u0, v0, u1, v1 = zona
        if por_centro:
            c = uv.mean(axis=1)
            dentro = (c[:, 0] >= u0) & (c[:, 0] <= u1) & (c[:, 1] >= v0) & (c[:, 1] <= v1)
        else:
            dentro = ((uv[..., 0] >= u0) & (uv[..., 0] <= u1) & (uv[..., 1] >= v0) & (uv[..., 1] <= v1)).any(axis=1)
        if excluir is not None:
            c = uv.mean(axis=1)
            eu0, ev0, eu1, ev1 = excluir
            dentro &= ~((c[:, 0] >= eu0) & (c[:, 0] <= eu1) & (c[:, 1] >= ev0) & (c[:, 1] <= ev1))
        return dentro

    @staticmethod
    def _anadir(escena, p, caras, mat, nombre, desplazar=0.0):
        usados, inverso = np.unique(p["f"][caras], return_inverse=True)
        v = p["v"][usados] + p["n"][usados] * desplazar
        malla = trimesh.Trimesh(vertices=v, faces=inverso.reshape(-1, 3), vertex_normals=p["n"][usados], process=False)
        malla.visual = trimesh.visual.TextureVisuals(uv=p["uv"][usados], material=mat)
        # TDU: pintura, plásticos y, con `oclusion_tdu`, todo lo opaco que el extractor exportó con color de vértice.
        if "sombreado_tdu" in p and not mat.name.startswith(("glass_", "tulipa_", "piloto_", "metal_faro_", "metal_reflector_")):
            malla.visual.vertex_attributes["color"] = p["sombreado_tdu"][usados]
        escena.add_geometry(malla, node_name=nombre, geom_name=nombre)

    def _base(self, p):
        pre, pieza, mat = p["prefijo"], p["pieza"], p["material"]
        textura = getattr(mat, "baseColorTexture", None)
        alfa = getattr(mat, "alphaMode", None)
        if pre == "paint_carbon":
            return material("paint_" + neutro(pieza), "pintura")
        if self.origen_tdu and pre == "PLASTICO":
            return material("trim_plastico_" + neutro(pieza), "normal", textura=textura, rugosidad=0.8)
        if pre.startswith("WINDOW_"):
            if self.origen_tdu and textura is not None:
                # Cristal de TDU con su serigrafía (marcos negros, rótulos): el tinte ya va en la textura.
                return material("glass_" + neutro(pieza), "cristal", textura=textura, alfa="BLEND", rugosidad=0.05)
            return material("glass_" + neutro(pieza), "cristal", color=CRISTAL, alfa="BLEND", rugosidad=0.05)
        if pre == "LENTE":
            if self.origen_tdu:
                return material("glass_" + neutro(pieza), "cristal", color=mat.baseColorFactor,
                                alfa="BLEND", rugosidad=mat.roughnessFactor, doble=mat.doubleSided)
            if pieza.startswith("OPTICA_DELANTERA"):
                return material("glass_tulipa_faro", "cristal", color=TULIPA_FARO, alfa="BLEND", rugosidad=0.05)
            if pieza.startswith("FOGLIGHT"):  # antiniebla (Carbon): cristal claro como el de los faros
                return material("glass_tulipa_faro", "cristal", color=TULIPA_FARO, alfa="BLEND", rugosidad=0.05)
            return material("tulipa_piloto", "normal", color=TULIPA_PILOTO, alfa="BLEND", rugosidad=0.0)
        if pre == "METAL_SWATCH":
            # `METAL_SWATCH.png` es una LUT interna de 16x16 (gris, negro y un verde fluorescente): enlazada
            # como difusa dejaba las piezas grises o negras. El shader `c15199ad` es pintura secundaria de la
            # carrocería (alerones, carcasas de retrovisor, faldones) y `bf30889b` es cromo o espejo.
            if p.get("shader") == "c15199ad":
                return material("paint_" + neutro(pieza), "pintura")
            if "EXHAUST" in pieza.upper():  # escapes (NFS): acero oscuro, como los de TDU; en cromo salían blancos
                return material("trim_escape_" + neutro(pieza), "normal", color=COLOR_ESCAPE, rugosidad=0.35)
            return material("metal_cromo_" + neutro(pieza), "metal", color=CROMO, rugosidad=0.1)
        if pre == "CARCASA_FARO":  # TDU: carcasa cromada oscura del faro
            return material("metal_carcasa_" + neutro(pieza), "metal", textura=textura,
                            color=(255, 255, 255, 255) if textura is not None else mat.baseColorFactor, rugosidad=0.25)
        if pre == "ESCAPE":  # TDU: acero/cromo de escape con reflejo ambiental (`REFLECTION: cubemap`)
            # Con difusa oscura + papel `metal` refleja el entorno como acero sin quemarse a blanco ni parecer PVC mate.
            return material("metal_escape_" + neutro(pieza), "metal", textura=textura,
                            color=(128, 128, 132, 255) if textura is not None else COLOR_ESCAPE, rugosidad=0.22)
        if pre == "RAYAS":
            # Bandas de la carrocería (TDU): como metal reflejan el cielo y quedan más claras que la pintura.
            return material("metal_rayas_" + neutro(pieza), "metal", textura=textura, alfa="MASK", rugosidad=0.3)
        if pre == "KIT00_OPTICA_TRASERA_OFF":
            return material("piloto_atlas", "normal", textura=textura, rugosidad=0.2)
        if pre == "KIT00_OPTICA_DELANTERA_ON":
            if self.origen_tdu and textura is not None and textura.mode == "RGBA" and textura.getextrema()[3][0] < 128:
                # Atlas recortado sobre la carcasa cromada de la óptica (TDU, `LGT_CHROME`).
                return material("metal_faro_atlas", "metal", textura=textura, alfa="MASK", rugosidad=0.2)
            return material("metal_faro_atlas", "metal", textura=textura, rugosidad=0.2)
        if pre == "OPTICA_REFLECTOR":
            return material("metal_reflector_atlas", "metal", textura=textura, rugosidad=0.2)
        if pre in ("DOORSEAM", "DOORLINE", "REAR_DEFROSTER"):
            # DOORLINE.png tiene alfa máximo 143/255: con MASK (corte 0,5) se perdía el 92 % de las juntas.
            alfa = "BLEND"
        color = getattr(mat, "baseColorFactor", None)
        textura_color = (150, 150, 150, 255) if "EXHAUST" in pieza.upper() else (255, 255, 255, 255)  # escapes más oscuros
        return material(
            f"trim_{neutro(pre)}_{neutro(pieza)}", "normal", textura=textura, alfa=alfa,
            color=textura_color if textura is not None or color is None else color,
            doble=self.origen_tdu and mat.doubleSided,
        )

    def _caras_faro(self, p):
        f = self.receta.faro
        if p["prefijo"] != "KIT00_OPTICA_DELANTERA_ON" or not p["pieza"].startswith("OPTICA_DELANTERA"):
            return np.zeros(len(p["f"]), dtype=bool)
        if f.auto:
            return self._caras_brillantes(p)
        if p["subindice"] in f.subindices_extra:
            return np.ones(len(p["f"]), dtype=bool)
        if f.subindices is not None and p["subindice"] not in f.subindices:
            return np.zeros(len(p["f"]), dtype=bool)
        return self._caras_zona(p, f.zona, por_centro=True, excluir=f.excluir)

    def _caras_brillantes(self, p) -> np.ndarray:
        """Caras del atlas `HEADLIGHT_ON` que son luz blanca: claras y no ámbar (intermitente)."""
        textura = getattr(p["material"], "baseColorTexture", None)
        if textura is None:
            return np.zeros(len(p["f"]), dtype=bool)
        atlas = np.asarray(textura.convert("RGB"), dtype=float)
        alto, ancho = atlas.shape[:2]
        c = self._uv_imagen(p)[p["f"]].mean(axis=1)
        px = np.clip((c[:, 0] * ancho).astype(int), 1, ancho - 2)
        py = np.clip((c[:, 1] * alto).astype(int), 1, alto - 2)
        rgb = np.stack([atlas[py + dy, px + dx] for dy in (-1, 0, 1) for dx in (-1, 0, 1)]).mean(axis=0)
        brillo = rgb.mean(axis=1)
        ambar = (rgb[:, 0] - rgb[:, 2] > 70) & (rgb[:, 1] < rgb[:, 0] * 0.8)
        for umbral in (95, 60, 25):
            sel = (brillo > umbral) & ~ambar
            if sel.any():
                return sel
        # Atlas oscuro o con UV fuera de la imagen: se usa la pieza entera antes que dejar el faro apagado.
        return np.ones(len(p["f"]), dtype=bool)

    def matricula(self, escena, signo: int, spec: PlacaSpec, textura: Image.Image) -> int:
        nombres = spec.pieza.split(",")
        # "*": toda la carrocería (menos cristales y lentes), para que la placa quede sobre la superficie visible
        tri = np.concatenate([
            p["v"][p["f"]] for p in self.piezas
            if (("*" in nombres and not p["prefijo"].startswith(("WINDOW_", "LENTE")))
                or p["pieza"] in nombres) and not p["prefijo"].startswith("WINDOW_")
        ])
        vertices, caras = tri.reshape(-1, 3), np.arange(len(tri) * 3).reshape(-1, 3)
        ancho, alto = spec.tamano
        yc = spec.altura
        xs = spec.x_centro + np.linspace(-ancho / 2, ancho / 2, 13)
        ys = np.linspace(yc - alto / 2 + 0.005, yc + alto / 2 - 0.005, 7)
        golpes = []
        for y in ys:
            t = _rayos_z(vertices, caras, [np.array([x, y, 4.0 * signo]) for x in xs], -signo)
            golpes.append(signo * (4.0 * signo - signo * t))
        golpes = np.array(golpes)
        if (np.isfinite(golpes).sum(axis=0) < 2).any():
            raise ValueError(f"{self.modelo}: la matrícula se sale de {spec.pieza} en y={yc}")
        pendientes, residuos = [], []
        for c in golpes.T:
            ok = np.isfinite(c)
            ajuste = np.polyfit(ys[ok], c[ok], 1)
            pendientes.append(ajuste[0])
            residuos.append(np.abs(np.polyval(ajuste, ys[ok]) - c[ok]).max())
        pendiente = float(np.median(pendientes)) if np.median(residuos) < 0.004 else 0.0
        base = np.nanmax(golpes - pendiente * (ys[:, None] - yc), axis=0) + SEPARACION_MATRICULA
        filas = (yc + alto / 2, yc - alto / 2)
        v, uv = [], []
        for y in filas:
            for i, x in enumerate(xs):
                v.append((x, y, signo * (base[i] + pendiente * (y - yc))))
                u = (x - spec.x_centro + ancho / 2) / ancho
                uv.append((u if signo > 0 else 1 - u, (y - (yc - alto / 2)) / alto))
        n = len(xs)
        caras_placa = []
        for f_idx in range(len(filas) - 1):
            for i in range(n - 1):
                a, b, c, d = f_idx * n + i, f_idx * n + i + 1, (f_idx + 1) * n + i, (f_idx + 1) * n + i + 1
                caras_placa += [(a, c, b), (b, c, d)]
        v, caras_placa = np.array(v), np.array(caras_placa)
        normal = np.cross(v[caras_placa[0, 1]] - v[caras_placa[0, 0]], v[caras_placa[0, 2]] - v[caras_placa[0, 0]])
        if normal[2] * signo < 0:
            caras_placa = caras_placa[:, ::-1]
        malla = trimesh.Trimesh(
            vertices=v, faces=caras_placa, process=False,
            vertex_normals=np.tile([0.0, 0.0, float(signo)], (len(v), 1)),
        )
        nombre_mat = f"matricula_{'del' if signo > 0 else 'tras'}"
        mat = material(nombre_mat, "normal", textura=textura, alfa="MASK", rugosidad=0.4)
        malla.visual = trimesh.visual.TextureVisuals(uv=np.array(uv), material=mat)
        nombre_nodo = "matricula_delantera" if signo > 0 else "matricula_trasera"
        escena.add_geometry(malla, node_name=nombre_nodo, geom_name=nombre_nodo)
        return len(caras_placa)

    def _z_lente(self, lado: str) -> float | None:
        """Cara frontal de la lente delantera de un lado (la tulipa de cristal), o None si no existe."""
        signo = 1 if lado == "LEFT" else -1
        zs = []
        for p in self.piezas:
            if p["prefijo"] == "LENTE" and p["pieza"].startswith("OPTICA_DELANTERA_GLASS"):
                lado_v = p["v"][p["v"][:, 0] * signo > 0]
                if len(lado_v):
                    zs.append(lado_v[:, 2].max())
        return float(max(zs)) if zs else None

    def _centro_mascara(self, piezas, atlas, lado, delante):
        """Punto realmente encendido de la óptica, ponderado por su superficie vista de frente o de atrás."""
        alfa = np.asarray(atlas.getchannel("A"))
        alto, ancho = alfa.shape
        # Muestras baricéntricas interiores: también alcanzan máscaras más estrechas que una cara.
        a, b = np.tril_indices(20)
        pesos_uv = np.column_stack((a - b + 0.25, b + 0.25, 19.5 - a)) / 20
        muestras, pesos = [], []
        signo = 1 if delante else -1
        for p in piezas:
            tri = p["v"][p["f"]]
            area = signo * np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])[:, 2]
            caras = area > 1e-8
            uv = pesos_uv @ self._uv_imagen(p)[p["f"][caras]]
            pixel = np.clip((uv * [ancho, alto]).astype(int), 0, [ancho - 1, alto - 1])
            puntos = pesos_uv @ tri[caras]
            encendidos = (alfa[pixel[..., 1], pixel[..., 0]] >= 128) & (puntos[..., 0] * lado > 0)
            muestras.append(puntos[encendidos])
            pesos.append(np.broadcast_to(area[caras, None], encendidos.shape)[encendidos])
        if not muestras or not any(len(p) for p in muestras):
            return None
        puntos, areas = np.concatenate(muestras), np.concatenate(pesos)
        if delante:
            # Si hay una segunda óptica mucho más baja, el destello principal pertenece al faro superior.
            alturas = np.sort(puntos[:, 1])
            saltos = np.diff(alturas)
            if len(saltos) and saltos.max() > 0.08:
                arriba = puntos[:, 1] > alturas[saltos.argmax()]
                puntos, areas = puntos[arriba], areas[arriba]
        centro = np.average(puntos, axis=0, weights=areas)
        return puntos[np.argmin(np.sum((puntos - centro) ** 2, axis=1))]

    def _faro_tdu(self, atlas, lado):
        prefijo = "KIT00_OPTICA_DELANTERA_ON"
        proyectores = [p for p in self.escamoteables.values() if p["prefijo"] == prefijo]
        punto = self._centro_mascara(proyectores or [p for p in self.piezas if p["prefijo"] == prefijo],
                                     atlas, lado, delante=True)
        if punto is None:
            return None
        x, y, z = punto
        lentes = [p["v"][p["f"]] for p in self.piezas
                  if p["prefijo"] == "LENTE" and p["pieza"].startswith("OPTICA_DELANTERA_GLASS")]
        borde = z
        if lentes:
            tri = np.concatenate(lentes)
            t = _rayos_z(tri.reshape(-1, 3), np.arange(tri.size // 3).reshape(-1, 3), [(x, y, 4.0)], -1)[0]
            if np.isfinite(t):
                borde = max(z, 4.0 - t)
        return _lampara((x, y, max(z, borde - 0.015)), delante=True, test=(x, y, borde + 0.025),
                        color=COLOR_LUZ_FARO, power=POTENCIA_FARO)

    def lamparas(self) -> dict[str, str]:
        """Calcula `[lamps]` (`head`, `tail`, `brake`) desde las mallas reales iluminadas.

        Desde GT4R 0.2.0 una lámpara que da `faces`, `color` y `power` no toma nada de la lámpara
        del donante. Cada lámpara sale con todos los campos escritos (`faces`, `across`, `scale`,
        `test`, `color`, `power`, `fade`), de modo que su posición, color, haz y tamaño son los del
        coche de ProStreet y no los del coche del disco.
        """
        faros = []
        mascara_faro = None
        ruta = self.texturas / f"{self.receta.carpeta}_KIT00_HEADLIGHT_EMISSIVE.png"
        if self.origen_tdu and ruta.is_file():
            with Image.open(ruta) as imagen:
                mascara_faro = imagen.convert("RGBA")
        for lado in ("LEFT", "RIGHT"):
            pts = []
            signo = 1 if lado == "LEFT" else -1
            if mascara_faro is not None and (faro := self._faro_tdu(mascara_faro, signo)) is not None:
                faros.append(faro)
                continue
            for p in self.piezas:
                if p["pieza"].startswith("OPTICA_DELANTERA") and not p["pieza"].startswith("OPTICA_DELANTERA_GLASS"):
                    # Para el destello principal usamos las parábolas/proyectores, sin subindices_extra.
                    # El lado se decide por el signo de x: una pieza puede traer los dos faros (IS 350).
                    f = self.receta.faro
                    if p["prefijo"] == "KIT00_OPTICA_DELANTERA_ON" and (
                        f.subindices is None or p["subindice"] in f.subindices
                    ):
                        sel = (self._caras_brillantes(p) if f.auto
                               else self._caras_zona(p, f.zona, por_centro=True, excluir=f.excluir))
                        if sel.any():
                            vs = p["v"][p["f"][sel]].reshape(-1, 3)
                            vs = vs[vs[:, 0] * signo > 0]
                            if len(vs):
                                pts.append(vs)
            if not pts:
                raise ValueError(f"{self.modelo}: no se encontraron vértices de faro en {lado}")
            x, y, z = np.concatenate(pts).mean(axis=0)
            # El centroide del proyector queda 15-20 cm detrás de la tulipa, dentro de la carcasa opaca.
            # El destello se coloca justo tras el cristal y `test` justo delante, donde se ve desde fuera.
            z_lente = self._z_lente(lado)
            if z_lente is not None:
                z, z_test = z_lente - 0.03, z_lente + 0.03
            else:
                z_test = z + 0.05
            faros.append(_lampara((x, y, z), delante=True, test=(x, y, z_test),
                                  color=COLOR_LUZ_FARO, power=POTENCIA_FARO))

        tails, brakes = [], []
        for spec in self.receta.luces_traseras:
            pts_por_pieza = []  # (x, y, z, escala | None)
            if spec.metodo == "atlas_tdu":
                atlas = mascara_luces(self.texturas, self.receta.carpeta, spec)
                piezas = [p for p in self.piezas
                          if p["prefijo"] == "KIT00_OPTICA_TRASERA_OFF" and p["pieza"] in spec.piezas]
                for signo_x in (1, -1):
                    punto = self._centro_mascara(piezas, atlas, signo_x, delante=False)
                    if punto is None and piezas:  # la máscara no cae sobre las UV de la pieza (Sky): centro de la óptica de ese lado
                        vs = np.concatenate([p["v"] for p in piezas])
                        vs = vs[vs[:, 0] * signo_x > 0.05]
                        if len(vs):
                            punto = tuple(vs.mean(axis=0))
                    if punto is None:
                        if pts_por_pieza or signo_x == -1:  # coche con la luz trasera de un solo lado en el modelo (Alfa 8C)
                            print(f"AVISO {self.modelo}/{spec.nombre}: el atlas no ilumina la óptica del lado {signo_x}")
                            continue
                        print(f"AVISO {self.modelo}/{spec.nombre}: el atlas no ilumina la óptica del lado {signo_x}")
                        continue
                    pts_por_pieza.append((*punto, (0.7, 0.7)))
                if not pts_por_pieza:
                    raise ValueError(f"{self.modelo}/{spec.nombre}: el atlas no ilumina ninguna óptica")
            for pieza_obj in (() if spec.metodo == "atlas_tdu" else spec.piezas):
                pts = []
                for p in self.piezas:
                    if p["prefijo"] == "KIT00_OPTICA_TRASERA_OFF" and p["pieza"] == pieza_obj:
                        sel = self._caras_zona(p, spec.zona, por_centro=spec.por_centro_uv)
                        if sel.any():
                            pts.append(p["v"][p["f"][sel]].mean(axis=1))
                if not pts:
                    continue
                centros = np.concatenate(pts)
                if spec.es_tercera:
                    x, y, z = centros.mean(axis=0)
                    pts_por_pieza.append((x, y, z, ESCALA_TERCERA))
                elif (pieza_obj in ("TRUNK", "BASE", "SPOILER") or not pieza_obj.endswith(("LEFT", "RIGHT"))
                      or self.receta.luces_por_signo):
                    for signo_x in (1, -1):
                        sub = centros[np.sign(centros[:, 0]) == signo_x]
                        if len(sub):
                            x, y, z = sub.mean(axis=0)
                            pts_por_pieza.append((x, y, z, None))
                elif spec.partir_x is not None:
                    for cond in (np.abs(centros[:, 0]) >= spec.partir_x, np.abs(centros[:, 0]) < spec.partir_x):
                        sub = centros[cond]
                        if len(sub):
                            x, y, z = sub.mean(axis=0)
                            pts_por_pieza.append((x, y, z, None))
                else:
                    x, y, z = centros.mean(axis=0)
                    pts_por_pieza.append((x, y, z, None))
            if spec.modo in ("freno_pos", "posicion"):
                tails.extend(pts_por_pieza)
            if spec.modo in ("freno_pos", "freno"):
                brakes.extend(pts_por_pieza)
        if self.receta.sin_luz_central:
            tails = [t for t in tails if abs(t[0]) >= 0.15]
            brakes = [b for b in brakes if abs(b[0]) >= 0.15]
        if self.receta.luces_por_signo:  # las piezas de Carbon repiten el mismo punto en LEFT y RIGHT
            unicos = []
            for b in brakes:
                if not any(np.linalg.norm(np.array(b[:3]) - np.array(u[:3])) < 0.05 for u in unicos):
                    unicos.append(b)
            brakes = unicos
        # Evitar puntos tail muy próximos (dos mitades del mismo anillo o conjunto óptico partido)
        min_dist_tail = 0.35 if self.modelo == "bmwm3e92" else 0.12
        tails_unicos = []
        for t in tails:
            c = np.array(t[:3])
            if not any(np.linalg.norm(c - np.array(prev[:3])) < min_dist_tail for prev in tails_unicos):
                tails_unicos.append(t if self.modelo != "bmwm3e92" else (*t[:3], (0.7, 0.7)))

        def trasera(punto):
            x, y, z, escala = punto
            return _lampara((x, y, z), delante=False, test=(x, y, z - DISTANCIA_TEST_TRASERA),
                            color=COLOR_LUZ_PILOTO, power=POTENCIA_PILOTO, escala=escala)

        return {"head": ", ".join(faros),
                "tail": ", ".join(trasera(t) for t in tails_unicos),
                "brake": ", ".join(trasera(b) for b in brakes)}

    def generar(self, destino: Path, noche: bool) -> dict[str, int]:
        escena = trimesh.Scene()
        r = self.receta
        mats_luz = {}
        for spec in r.luces_traseras:
            tex = mascara_luces(self.texturas, r.carpeta, spec)
            if spec.modo == "freno_pos":
                mats_luz[spec.nombre] = material(
                    f"brake_{spec.nombre}", "freno", alfa="MASK", rugosidad=0.2,
                    emision=([0.26, 0.05, 0.03] if spec.metodo == "atlas_tdu" else EMISION_POSICION) if noche else None,
                    textura=tex,
                )
            elif spec.modo == "freno":
                mats_luz[spec.nombre] = material(
                    f"brake_{spec.nombre}", "freno", alfa="MASK", rugosidad=0.2, textura=tex,
                )
            elif spec.modo == "posicion" and noche:
                mats_luz[spec.nombre] = material(
                    f"piloto_pos_{spec.nombre}", "normal", alfa="MASK", rugosidad=0.2,
                    emision=EMISION_POSICION, textura=tex,
                )

        cuenta = {"freno": 0, "posicion": 0, "faro": 0}
        capa_faro = None
        ruta = self.texturas / f"{r.carpeta}_KIT00_HEADLIGHT_EMISSIVE.png"
        if noche and ruta.is_file():
            with Image.open(ruta) as png:
                capa_faro = material("metal_faro_emisivo", "metal", textura=png.convert("RGBA"),
                                      alfa="MASK", emision=EMISION_FARO, rugosidad=0.2)
        ventanas_vistas = set()
        # El vidrio exterior debe mezclarse después de la luneta, que de otro
        # modo lo tapa desde la cámara trasera. Conservar los índices de nodo.
        piezas = enumerate(self.piezas)
        if self.origen_tdu:
            piezas = sorted(piezas, key=lambda par: par[1]["prefijo"] == "LENTE" and "ALERON" in par[1]["pieza"])
        for i, p in piezas:
            if noche:
                p = self.escamoteables.get(p["nodo"], p)
            if p["prefijo"].startswith("WINDOW_"):
                clave = (p["prefijo"], p["pieza"], len(p["f"]))
                if clave in ventanas_vistas:
                    continue
                ventanas_vistas.add(clave)
            base = self._base(p)
            if p["prefijo"] == "KIT00_OPTICA_DELANTERA_ON" and self.receta.faro_rugosidad > 0.5:
                # Faro mate (papel normal en lugar de metal): el metal refleja el cielo y sale blanco lechoso
                base = material("faro_atlas", "normal", textura=base.baseColorTexture, alfa=base.alphaMode,
                                rugosidad=self.receta.faro_rugosidad)
            todas = np.ones(len(p["f"]), dtype=bool)
            nombre = f"{base.name}_{i}"
            if capa_faro is not None and p["prefijo"] == "KIT00_OPTICA_DELANTERA_ON":
                self._anadir(escena, p, todas, capa_faro, f"{capa_faro.name}_{i}", SEPARACION)
                cuenta["faro"] += len(todas)
            elif noche:
                parabola = self._caras_faro(p)
                if parabola.any():
                    faro = material("metal_faro_parabola_noche", "metal", textura=base.baseColorTexture,
                                    emision=EMISION_FARO, rugosidad=0.2)
                    self._anadir(escena, p, parabola, faro, f"{faro.name}_{i}")
                    cuenta["faro"] += int(parabola.sum())
                    todas = ~parabola
            if todas.any():
                self._anadir(escena, p, todas, base, nombre)
                if self.lacado and base.name.startswith("paint_"):
                    # Barniz: pasada sin color (alfa 0) cuyo reflejo de entorno suma al de la pintura. El reflejo
                    # propio de `Role::Paint` (0,32) queda en ~0,14 tras el factor del circuito; el de los coches
                    # del disco es ~0,34. Sin esta capa la chapa se ve plana.
                    self._anadir(escena, p, todas, material(f"metal_lacado_{i}", "metal", color=(0, 0, 0, 0),
                                                            alfa="BLEND", rugosidad=0.05),
                                 f"metal_lacado_{i}")
            if p["prefijo"] != "KIT00_OPTICA_TRASERA_OFF":
                continue
            for spec in r.luces_traseras:
                if p["pieza"] not in spec.piezas or spec.nombre not in mats_luz:
                    continue
                caras_luz = self._caras_zona(p, spec.zona, por_centro=spec.por_centro_uv)
                if not caras_luz.any():
                    continue
                pref_nodo = "brake" if spec.modo in ("freno", "freno_pos") else "pos"
                self._anadir(escena, p, caras_luz, mats_luz[spec.nombre],
                             f"{pref_nodo}_{spec.nombre}_{i}", SEPARACION)
                if spec.modo in ("freno", "freno_pos"):
                    cuenta["freno"] += int(caras_luz.sum())
                if noche and spec.modo in ("posicion", "freno_pos"):
                    cuenta["posicion"] += int(caras_luz.sum())

        if not cuenta["freno"] or (noche and not (cuenta["posicion"] and cuenta["faro"])):
            raise ValueError(f"{self.modelo}: faltan caras de luz ({'noche' if noche else 'día'}): {cuenta}")
        if self.matriculas:
            logo, logo_spec, texto = None, r.logo, r.texto_matricula
            if r.logo_imagen is not None:
                # Recortado a lo visible (sin el margen transparente de 252x90) y sin texto al lado.
                logo = r.logo_imagen.crop(r.logo_imagen.getchannel("A").point(lambda a: 255 * (a > 40)).getbbox())
                logo_spec, texto = LogoSpec((0, 0, 1, 1), ancho_max=1.0, alto_max=0.62), ()
            elif r.logo is not None:
                logo = _recortar_logo(self.texturas / f"{r.carpeta}_BADGING.png", r.logo)
            cuenta["matricula"] = 0
            for signo, spec in ((1, r.placa_delantera), (-1, r.placa_trasera)):
                if spec is None:
                    continue
                textura = textura_matricula(texto, spec.tamano, spec.tema, self.fuente, logo, logo_spec)
                cuenta["matricula"] += self.matricula(escena, signo, spec, textura)
        destino.parent.mkdir(parents=True, exist_ok=True)
        escena.export(destino, include_normals=True)
        return cuenta


def comprobar(ruta: Path) -> dict[str, set[str]]:
    """Lista los materiales del GLB agrupados por el papel que les dará GT4R."""
    datos = Path(ruta).read_bytes()
    j = json.loads(datos[20:20 + struct.unpack_from("<I", datos, 12)[0]])
    papeles: dict[str, set[str]] = {}
    for m in j["materials"]:
        papeles.setdefault(papel(m["name"]), set()).add(m["name"])
    return papeles



TEXTO_PLACA_CLARO = (232, 235, 238)


def _altura_y_lado(vertices, caras, signo, tamano, y_pref, y_rango, paso_x=0.02, forzar=False):
    """Busca la altura y el desplazamiento lateral de una matrícula.

    Lanza rayos a lo largo de z y construye un mapa de profundidad. Primero busca el hueco de la
    matrícula: el bloque del tamaño de la placa más hundido y liso respecto a su entorno (la diferencia
    con el mapa suavizado). Si no hay hueco, usa la zona más plana cercana a `y_pref` y al eje.
    """
    from scipy import ndimage

    ancho, alto = tamano
    xs = np.arange(-0.6, 0.6001, paso_x)
    ys = np.arange(y_rango[0], y_rango[1] + 1e-9, 0.01)
    rejilla = np.full((len(ys), len(xs)), np.nan)
    for i, y in enumerate(ys):
        t = _rayos_z(vertices, caras, [np.array([x, y, 4.0 * signo]) for x in xs], -signo)
        rejilla[i] = signo * (4.0 * signo - signo * t)
    columnas = max(2, int(round(ancho / paso_x)))
    filas = max(2, int(round(alto / 0.01)))
    finito = np.isfinite(rejilla)
    relleno = np.where(finito, rejilla, np.nanmedian(rejilla))
    # sigma anisótropo: 6 celdas de 1 cm en y y 3 de 2 cm en x
    hp = relleno - ndimage.gaussian_filter(relleno, (6, 3))

    # 1) El hueco: bloque con la mayor profundidad media, liso y sin agujeros. Los huecos suelen ser más
    # bajos que la placa (una matrícula japonesa sobresale de su alojamiento): se detectan con ≤ 8 cm.
    filas_det = max(2, int(round(min(alto, 0.08) / 0.01)))
    mejor = None
    for j0 in range(0, len(xs) - columnas):
        xc = float(xs[j0:j0 + columnas].mean())
        if abs(xc) > 0.32:
            continue
        for i0 in range(0, len(ys) - filas_det):
            if not finito[i0:i0 + filas_det, j0:j0 + columnas].all():
                continue
            bloque = hp[i0:i0 + filas_det, j0:j0 + columnas]
            profundidad = -float(bloque.mean())
            if profundidad < 0.006:
                continue
            yc = float(ys[i0:i0 + filas_det].mean())
            # Los huecos de matrícula son someros: se limita la profundidad (el túnel de un alerón o una
            # toma de aire es mucho más profundo) y se penaliza la altura lejos de la esperada.
            puntos = min(profundidad, 0.03) - 2.0 * float(bloque.std()) - 0.35 * abs(xc) - 0.08 * abs(yc - y_pref)
            if mejor is None or puntos > mejor[0]:
                mejor = (puntos, yc, xc, i0, j0)
    if mejor is not None and mejor[0] > 0.0:
        # Centrado fino: el bloque salió en pasos de 2 cm y a veces queda a un lado. Se toma el centro del tramo
        # hundido (por debajo de la mitad de la profundidad) que rodea al bloque, si cae a menos de 8 cm.
        _, yc, xc, i0, j0 = mejor
        perfil = hp[i0:i0 + filas_det].mean(axis=0)
        umbral = 0.5 * float(perfil[j0:j0 + columnas].min())
        a = b = j0 + columnas // 2
        while a > 0 and perfil[a - 1] < umbral:
            a -= 1
        while b < len(perfil) - 1 and perfil[b + 1] < umbral:
            b += 1
        centro = float((xs[a] + xs[b]) / 2)
        if 0.2 <= float(xs[b] - xs[a]) <= 1.0 and abs(centro - xc) <= 0.08:
            xc = centro
        # Lo mismo en vertical: la penalización por la altura esperada deja la placa en la parte baja o alta del hueco
        perfil_y = hp[:, j0:j0 + columnas].mean(axis=1)
        umbral_y = 0.5 * float(perfil_y[i0:i0 + filas_det].min())
        c0 = i0 + filas_det // 2
        d = u = c0
        while d > 0 and perfil_y[d - 1] < umbral_y:
            d -= 1
        while u < len(perfil_y) - 1 and perfil_y[u + 1] < umbral_y:
            u += 1
        centro_y = float((ys[d] + ys[u]) / 2)
        if 0.08 <= float(ys[u] - ys[d]) <= 0.45 and abs(centro_y - yc) <= 0.07:
            yc = centro_y
        return round(yc, 3), round(xc, 3), "hueco"

    # 2) Sin hueco: la zona más plana
    for tol_desv, tol_rango in ((0.012, 0.12), (0.025, 0.20), (0.045, 0.32)):
        mejor = None
        for j0 in range(0, len(xs) - columnas):
            for i0 in range(0, len(ys) - filas):
                bloque = rejilla[i0:i0 + filas, j0:j0 + columnas]
                if not np.isfinite(bloque).all() or bloque.max() - bloque.min() > tol_rango:
                    continue
                yy = ys[i0:i0 + filas]
                desv = max(np.abs(np.polyval(np.polyfit(yy, c, 1), yy) - c).max() for c in bloque.T)
                if desv > tol_desv:
                    continue
                yc, xc = float(yy.mean()), float(xs[j0:j0 + columnas].mean())
                if forzar and abs(xc) > 0.12:
                    continue  # en un rango pedido a mano la placa va centrada
                puntos = desv * 5 + 0.15 * abs(yc - y_pref) + 0.25 * abs(xc)
                if mejor is None or puntos < mejor[0]:
                    mejor = (puntos, yc, xc)
        if mejor is not None:
            return round(mejor[1], 3), round(mejor[2], 3), "plano"
    if forzar:  # rango pedido a mano sin hueco ni zona plana (paragolpes con rejillas): centro del rango
        return round(y_pref, 3), 0.0, "forzado"
    return None


def receta_auto(modelo: str, export: Path, medidas: dict, texto: tuple, tamano=(0.47, 0.10),
                logo: "LogoSpec | None" = None, con_delantera: bool = True, ajustes: dict | None = None,
                excluir_traseras: tuple = (), sin_luz_central: bool = False,
                luces_por_signo: bool = False) -> RecetaCarroceria:
    """Receta de carrocería a partir de las piezas y atlas de la exportación.

    - Faros: las caras claras y no ámbar del atlas `HEADLIGHT_ON`.
    - Pilotos: todas las piezas con material `KIT00_OPTICA_TRASERA_OFF` situadas atrás; la capa de luz
      sale de la diferencia ON/OFF del atlas. Una pieza `SPOILER` centrada es la tercera luz.
    - Matrículas: límites medidos en el catálogo, pieza original de TDU o detección por profundidad.

    Es una primera pasada: no separa posición y freno ni afina los aros como las recetas de los cuatro
    primeros coches, que se hicieron a mano.
    """
    provisional = RecetaCarroceria(
        carpeta="", up=medidas["up"], fwd=medidas["fwd"], texto_matricula=texto,
        placa_delantera=PlacaSpec("BUMPER_FRONT", 0.34, tamano), placa_trasera=PlacaSpec("BUMPER_REAR", 0.5, tamano),
        faro=FaroSpec(None, (0, 0, 1, 1), auto=True), luces_traseras=(), logo=logo)
    c = CarroceriaGT4R(modelo, export, matriculas=False, receta=provisional)
    traseras = [p for p in c.piezas if p["prefijo"] == "KIT00_OPTICA_TRASERA_OFF" and p["v"][:, 2].mean() < -0.3
                and p["pieza"] not in excluir_traseras]
    if not traseras:
        raise ValueError(f"{modelo}: sin piezas de óptica trasera")
    # carpeta de las texturas ON/OFF
    ruta_on = next(iter(sorted(Path(export, "textures").glob("*_KIT00_BRAKELIGHT_ON.png"))), None)
    if ruta_on is None:
        raise ValueError(f"{modelo}: sin atlas BRAKELIGHT_ON")
    carpeta = ruta_on.name[: -len("_KIT00_BRAKELIGHT_ON.png")]
    specs = []
    laterales = tuple(sorted({p["pieza"] for p in traseras if p["pieza"] != "SPOILER"}))
    if laterales and c.origen_tdu and (c.texturas / f"{carpeta}_KIT00_BRAKELIGHT_MASK.png").is_file():
        zona_total = (0.0, 0.0, 1.0, 1.0)
        separadas = (c.texturas / f"{carpeta}_KIT00_TAILLIGHT_MASK.png").is_file()
        specs.append(LuzTraseraSpec("atlas_freno", laterales, zona_total, modo="freno" if separadas else "freno_pos",
                                    metodo="atlas_tdu", intensidad=0.88))
        if separadas:
            specs.append(LuzTraseraSpec("atlas_pos", laterales, zona_total, modo="posicion",
                                        metodo="atlas_tdu", intensidad=0.58))
    elif laterales:
        specs.append(LuzTraseraSpec("auto", laterales, tuple(ajustes_zona) if (ajustes_zona := (ajustes or {}).get("zona_tra")) else (0.0, 0.0, 1.0, 1.0), modo="freno_pos",
                                    intensidad=(ajustes or {}).get("intensidad_tra", 0.55),
                                    umbral=(ajustes or {}).get("umbral_tra", 24)))
    if (ajustes or {}).get("tercera_uv") and laterales:  # barra central de freno dentro del atlas de los laterales
        specs.append(LuzTraseraSpec("tercera_uv", laterales, tuple(ajustes["tercera_uv"]), modo="freno",
                                    por_centro_uv=True, es_tercera=True, intensidad=ajustes.get("intensidad_tra", 0.55)))
    if any(p["pieza"] == "SPOILER" for p in traseras):
        specs.append(LuzTraseraSpec("tercera", ("SPOILER",), (0.0, 0.0, 1.0, 1.0), modo="freno",
                                    por_centro_uv=True, es_tercera=True))
    ajustes = ajustes or {}
    tamano = ajustes.get("tam", tamano)

    def placa(lado, signo, rango_por_defecto):
        rango = ajustes.get(lado, rango_por_defecto)
        if not rango:
            return None
        # Los límites medidos a mano están en el marco final de GT4R; los de TDU llevan el `up` del coche.
        limites = ajustes.get(f"hueco_{lado}")
        if limites is not None:
            (x0, y0), (x1, y1) = limites
        elif (marca := c.marcador_matricula(lado)) is not None:
            # Marcador `LICENSE_PLATE_REAR` del modelo de NFS: centro exacto de la placa del coche real.
            return PlacaSpec("*", marca[1] + medidas["up"], tamano, x_centro=marca[0], tema=ajustes.get("tema", "oscura"))
        elif lado in c.matriculas_tdu_xy:
            (x0, y0), (x1, y1) = c.matriculas_tdu_xy[lado]
            y0, y1 = y0 + provisional.up, y1 + provisional.up
        elif c.placas_del_juego:
            # Norma del usuario (2026-12-10): solo se pone la matrícula que el juego de origen coloca. Si la
            # exportación trae los datos de placas del juego y no incluye esta, no se crea (ningún NFS de ProStreet
            # o Carbon trae delantera).
            return None
        else:
            tri = np.concatenate([p["v"][p["f"]] for p in c.piezas
                                  if not p["prefijo"].startswith(("WINDOW_", "LENTE"))])
            vertices, caras = tri.reshape(-1, 3), np.arange(len(tri) * 3).reshape(-1, 3)
            centro = _altura_y_lado(vertices, caras, signo, tamano, sum(rango) / 2, rango, forzar=lado in ajustes)
            if centro is None:
                return None
            return PlacaSpec("*", centro[0], tamano, x_centro=centro[1], tema=ajustes.get("tema", "oscura"))
        return PlacaSpec("*", (y0 + y1) / 2, (x1 - x0, y1 - y0), x_centro=(x0 + x1) / 2,
                         tema=ajustes.get("tema", "oscura"))

    return RecetaCarroceria(
        carpeta=carpeta, up=medidas["up"], fwd=medidas["fwd"], texto_matricula=texto,
        placa_delantera=placa("del", 1, (0.14, 0.60)) if con_delantera else None,
        placa_trasera=placa("tra", -1, (0.16, 0.95)),
        faro=FaroSpec(None, (0, 0, 1, 1), auto=True), luces_traseras=tuple(specs), logo=logo,
        sin_luz_central=sin_luz_central, luces_por_signo=luces_por_signo,
        faro_rugosidad=(ajustes or {}).get("faro_rugosidad", 0.2))

def generar(modelo: str, export: Path, salida_dia: Path, salida_noche: Path,
            capas_reflejo: int = 0,
            matriculas: bool = True, fuente: str | None = None,
            lacado: bool = True, receta: "RecetaCarroceria | None" = None) -> dict[str, dict[str, int]]:
    carroceria = CarroceriaGT4R(modelo, export, matriculas, fuente, lacado, receta)
    informe = {}
    for ruta, noche in ((salida_dia, False), (salida_noche, True)):
        informe[ruta.name] = carroceria.generar(ruta, noche)
        if capas_reflejo:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            from reflejo_pintura import aplicar_glb  # capa metal_sheen de GT3R
            aplicar_glb(ruta, capas_reflejo)
    return informe


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("modelo", choices=sorted(RECETAS), help="clave del modelo de ProStreet")
    parser.add_argument("export", type=Path, help="salida de extraer_prostreet.py para CARS/<MODELO>")
    parser.add_argument("dia", type=Path, help="GLB nuevo de día ([model] file)")
    parser.add_argument("noche", type=Path, help="GLB nuevo de noche ([model] night)")
    parser.add_argument("--toolkit-gt3r", type=Path, help=argparse.SUPPRESS)  # comandos anteriores; ya no hace falta
    parser.add_argument("--capas-reflejo", type=int, default=0,
                        help="capas metal_sheen sobre la pintura (por defecto 0 en GT4R)")
    parser.add_argument("--sin-matriculas", action="store_true", help="no añade las placas al estilo de GT4")
    parser.add_argument("--fuente", help="fuente TrueType negrita para las matrículas")
    args = parser.parse_args()
    for ruta in (args.dia, args.noche):
        if ruta.exists():
            parser.error(f"el destino ya existe: {ruta}")
    for nombre, cuenta in generar(args.modelo, args.export, args.dia, args.noche,
                                  args.capas_reflejo, not args.sin_matriculas, args.fuente).items():
        print(nombre, cuenta)
    for ruta in (args.dia, args.noche):
        for rol, nombres in sorted(comprobar(ruta).items()):
            print(f"  {ruta.name} {rol}: {len(nombres)}")


if __name__ == "__main__":
    main()
