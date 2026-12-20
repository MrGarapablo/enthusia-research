"""Genera el Pantera GTS de Enthusia y su concesionario en un perfil aislado."""
import argparse
from pathlib import Path
import struct
import subprocess
import sys

import numpy as np
from PIL import Image, ImageDraw
from banco_pantera import Enthusia, preparar, comprobar_opticas, u32
from logos_web_gt4r import _componer
from sonido import convertir

LABEL = "enth_pantera_gts"
TOOLS = Path(__file__).resolve().parents[2] / "gt4r/comun/tools"


def ficha(data):
    p = next(u32(data, j) for j in range(20, 60, 8) if u32(data, j+4) == 488)
    return data[p:p+488]


def roja_gt4r(zona, corte):
    """Inicio en centenas de rpm, con al menos 500 rpm hasta el corte."""
    return min(round(zona / 100), int(corte // 100) - 5)


def mecanica(v, *, cilindrada=5763, motor="V8", admision="NA", traccion="MR"):
    masa, largo, ancho, alto, batalla, via_d, via_t = struct.unpack_from("<7f", v)
    trasero = struct.unpack_from("<f", v, 0x20)[0]
    cc, _, zona, corte, ralenti, rpm_par, rpm_cv = struct.unpack_from("<7f", v, 0x84)
    pares = [(r, t) for r, t in struct.iter_unpack("<ff", v[0xa4:0x164]) if t > 0]
    curva = " ".join(f"{r:.0f}:{t*9.80665:.3f}" for r, t in pares)
    n = u32(v, 0x168)
    if not 1 <= n <= 8 or cc != cilindrada or not ralenti < zona <= corte:
        raise ValueError("Ficha carvdp inesperada")
    # Algunos coches (Evo VII WRC, 435) declaran una marcha más con relación 0: se descarta.
    marchas = " ".join(f"{x:g}" for x in struct.unpack_from(f"<{n}f", v, 0x16c) if x > 0)
    atras, grupo = struct.unpack_from("<ff", v, 0x18c)
    # Las rpm de referencia no siempre son muestras ni coinciden con el máximo.
    par, par_cv = np.interp([rpm_par, rpm_cv], *zip(*pares))
    pico, rpm_pico = max((t*r/716.197, r) for r, t in pares)
    print(f"{par:g} kgf·m a {rpm_par:g} rpm, {par_cv*rpm_cv/716.197:.1f} CV a {rpm_cv:g} rpm; "
          f"máximo muestreado {pico:.1f} CV a {rpm_pico:g} rpm")
    return f"""[body]
weight_kg = {masa:g}
front_weight_pct = {100*(1-trasero):.0f}
length_mm = {1000*largo:.0f}
width_mm = {1000*ancho:.0f}
height_mm = {1000*alto:.0f}
wheelbase_mm = {1000*batalla:.0f}
front_track_mm = {1000*via_d:.0f}
rear_track_mm = {1000*via_t:.0f}
ride_height_mm = {1000*struct.unpack_from('<f', v, 0x1c)[0]:.0f}
[powertrain]
layout = {motor}
aspiration = {admision}
displacement = {cc:g}
max_rpm = {corte:g}
idle_rpm = {ralenti:g}
curve = {curva}
[drivetrain]
drive = {traccion}
gears = {marchas}
reverse = {atras:g}
final_drive = {grupo:g}
[raw.ENGINE]
0x6D = {roja_gt4r(zona, corte)}
"""


def logo(nombre, aclarar=True):
    cache = TOOLS.parents[1] / "salida/logos_web" / nombre.split("/")[-1]
    if not cache.exists():
        cache.parent.mkdir(parents=True, exist_ok=True)
        png = subprocess.check_output(["curl", "-fsSL", "--max-time", "30",
                                       "https://images.seeklogo.com/logo-png/" + nombre])
        cache.write_bytes(png)
    im = Image.open(cache).convert("RGBA")
    im = im.crop(im.getbbox())
    if not aclarar:
        return im
    blanco = Image.new("RGBA", im.size, "white")
    blanco.putalpha(im.getchannel("A"))
    return blanco


def generar(iso, gt4, motor, salida):
    modelo = logo("18/2/detomaso-pantera-logo-png_seeklogo-187696.png")
    marca = logo("3/2/de-tomaso-logo-png_seeklogo-39223.png")
    placa = Image.new("RGBA", (512, 256), "#202020")
    ImageDraw.Draw(placa).rectangle((6, 6, 505, 249), outline="#888888", width=5)
    placa.alpha_composite(_componer(modelo, placa.size, .87, .8))
    disco = Enthusia(iso)
    v = ficha(disco.read(449))
    if v != ficha(disco.read(671)):
        raise ValueError("No coinciden las fichas de carrera y selección")
    datos = mecanica(v)
    preparar(iso, gt4, salida, False, placa.transpose(Image.Transpose.FLIP_TOP_BOTTOM))
    perfil = salida/"reflejos"
    mod = perfil/"mods"/LABEL
    (perfil/"mods/banco_ca06").rename(mod)
    sonido = convertir(disco, 449, mod)
    datos = datos.replace("[powertrain]", f"[powertrain]\nsound_id = {sonido}")
    (mod/"mod.ini").write_text("[mod]\nname = Enthusia - De Tomaso Pantera GTS\nversion = 0.3\n")
    (mod/"makers").mkdir()
    (mod/"makers/detomaso.ini").write_text("""[maker]
name = De Tomaso
country = IT
description = De Tomaso Automobili, Modena, 1959.
icon = images/icon.png
logo = images/marca.png
""")
    imagenes = mod/"images"
    imagenes.mkdir()
    _componer(marca, (128, 84), .82, .82).save(imagenes/"icon.png")
    _componer(marca, (378, 135), .8, .8).save(imagenes/"marca.png")
    _componer(modelo, (252, 90), .84, .78).save(imagenes/"pantera.png")
    banco = mod/"cars/banco.ini"
    resto = banco.read_text().split("[model]", 1)[1]
    # Enthusia trae «Unknown Name Color» en los cinco colores (norma nombres-pintura). Solo «Silver Metallic» tiene
    # fuente (código V613 de los Pantera de 1973, paintscratch.com); los demás son descriptivos, pendientes de fuente.
    for i, nombre in enumerate(("Yellow", "Silver Metallic", "Dark Red", "Blue", "Brown")):
        resto = resto.replace(f"\nCA{i} = #", f"\n{nombre} = #", 1)
    ini = mod/f"cars/{LABEL}.ini"
    ini.write_text(f"""[car]
label = {LABEL}
name = Pantera GTS
maker = detomaso
year = 1973
price = 95000
category = normal
donor = ford_gt_05
{datos}[tires]
front = 225/50R15
rear = 285/50R15
[dealer]
for_sale = yes
list = legendary
logo = images/pantera.png
[model]{resto}""")
    banco.unlink()
    tool = motor.with_name("gt4tool")
    subprocess.run([tool, "modcar", gt4, mod], check=True)
    comprobar_opticas(salida, motor, LABEL)
    subprocess.run([sys.executable, TOOLS/"miniaturas_gt4r.py", perfil, gt4, motor,
                    imagenes, LABEL], check=True)
    ini.write_text(ini.read_text().replace("[dealer]", f"[dealer]\nthumb = images/{LABEL}.png"))
    banner = Path("piece/tuner_screen/ford.strb")
    subprocess.run([tool, "extract", gt4, banner, salida], check=True)
    subprocess.run([sys.executable, TOOLS/"hacer_banners_marcas.py", salida/banner,
                    mod/"files"/banner.parent,
                    f"detomaso={perfil}/midfield_frente.png|{perfil}/route5_trasera.png"], check=True)
    subprocess.run([tool, "modcar", gt4, mod], check=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("enthusia", "gt4", "gt4r", "salida"):
        p.add_argument(arg, type=Path)
    a = p.parse_args()
    generar(a.enthusia, a.gt4.resolve(), a.gt4r.resolve(), a.salida.resolve())
