"""smart fortwo cabrio (379/601) de Enthusia NTSC en un perfil aislado."""
import argparse
from pathlib import Path
import re
import subprocess
import sys

import numpy as np
from PIL import Image, ImageDraw
import trimesh

from banco_pantera import Enthusia, exportar, piezas, ruedas, u32, _lampara
from logos_web_gt4r import _componer
from pantera import ficha, mecanica, logo, TOOLS
from sonido import convertir
from tomas_coches_gt4r import ejecutar, ojo

LABEL = "enth_smart_fortwo"


def malla(v, f, uv, normales, nombre, tex, modo="OPAQUE", color=(255, 255, 255, 255)):
    mat = trimesh.visual.material.PBRMaterial(name=nombre, baseColorTexture=tex, baseColorFactor=color,
                                             alphaMode=modo, alphaCutoff=.25, doubleSided=True)
    visual = trimesh.visual.TextureVisuals(uv=uv, material=mat)
    return trimesh.Trimesh(v, f, vertex_normals=normales, visual=visual, process=False)


def aro(data, salida):
    obj = salida/"0601.obj"
    exportar(data, obj, False, True)
    _, v, f, uv, n = next(p for p in piezas(obj, (1,)) if p[0] == (1, 29, 8))
    v -= ruedas(data)[1]
    r = np.linalg.norm(v[:, 1:], axis=1)
    f = f[(r[f] < .20).all(axis=1)]
    usados = np.unique(f)
    v[:, 0] -= v[usados, 0].max()
    v *= 1.02 / r[usados].max()
    tex = Image.open(salida/"0601_texturas/gs008.png").convert("RGB")
    mesh = malla(v, f, uv, n, "chrome_smart", tex.point(lambda x: min(255, round(x*1.65))))
    mesh.remove_unreferenced_vertices()
    return mesh.export(file_type="glb")


def rotulo(carpeta):
    # GS40 es el emblema real del portón. El dibujo está en alfa, con V invertida.
    alfa = Image.open(carpeta/"gs040.png").getchannel("A").transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    alfa = alfa.crop(alfa.getbbox())
    im = Image.new("RGBA", (256, 50), "white")
    im.putalpha(alfa.resize(im.size, Image.Resampling.LANCZOS))
    return im


def luces(planos):
    grupos = {"head": [], "tail": [], "brake": []}
    for m, grupo in [(53, "head"), (51, "tail"), (51, "brake"), (48, "brake")]:
        frente = grupo == "head"
        for signo in ((0,) if m == 48 else (-1, 1)):
            v = planos[m]
            if signo:
                v = v[v[:, 0]*signo > 0]
            centro = (v.min(0) + v.max(0))/2
            test = centro.copy()
            test[2] = v[:, 2].max()+.05 if frente else v[:, 2].min()-.05
            escala = (.7, .16) if m == 48 else ((.85, .85) if frente else (.48, .48))
            grupos[grupo].append(_lampara(centro, delante=frente, test=test,
                color=(1, .95, .82) if frente else (1, 0, 0), power=16 if frente else 4, escala=escala))
    return "\n".join(f"{nombre} = {', '.join(lista)}" for nombre, lista in grupos.items())


def cuerpo(lotes, carpeta, placa, noche, batalla):
    escena = trimesh.Scene()
    planos = {}
    for (_, m, gs), xyz, caras, uv, normales in lotes:
        # Los canales 5 son intermitentes. GS14 es una pasada de brillo del cristal.
        if m in (38, 45, 47, 49, 50, 92) or (not noche and m in (52, 53)):
            continue
        ruta = carpeta/f"gs{gs:03}.png"
        tex = Image.open(ruta).convert("RGBA") if ruta.exists() else None
        rol, modo = "base", "OPAQUE"
        color = [255]*4 if tex else [7, 7, 7, 255]
        if m == 1:
            rol, modo = "chrome", "MASK"
            tex = Image.merge("RGBA", (Image.new("L", tex.size, 155),)*3 + (tex.getchannel("A"),))
        elif m == 3:
            # Tinte del Pantera, sin modularlo con el alfa de la textura.
            rol, modo, color, tex = "glass", "BLEND", [2, 3, 4, 195], None
        elif m in (5, 41):
            modo = "MASK"
            tex.putalpha(tex.getchannel("A").point(lambda x: 255 if x > 220 else 0))
        elif m == 9:
            tex = placa
        elif m == 25:
            rol = "paint"
            tex = tex.convert("RGB").point(lambda x: min(255, round(x*255/89)))
        elif m in (13, 24):
            rol = "metal"
        elif m in (48, 51):
            rol = "brake_posicion" if noche and m == 51 else "brake_dia"
            modo = "MASK"
        elif m in (52, 53):
            rol, modo = ("lamp_placa" if m == 52 else "head"), "BLEND"
        elif m in (0, 32, 33, 34, 35, 36, 37, 42, 44, 87, 88):
            modo = "MASK"
        if modo == "OPAQUE" and tex:
            tex = tex.convert("RGB")
        v = xyz - [0, 0, batalla/2]
        planos[m] = v
        mesh = malla(v, caras, uv, normales, f"{rol}_ca{m}", tex, modo, color)
        escena.add_geometry(mesh, node_name=f"smart_{m}")
    return escena.export(file_type="glb"), luces(planos) if noche else None


def generar(iso, gt4, salida):
    disco = Enthusia(iso)
    d, sel = disco.read(379), disco.read(601)
    if ficha(d) != ficha(sel):
        raise ValueError("No coinciden las fichas del Smart")
    datos = mecanica(ficha(d), cilindrada=698, motor="L3", admision="Turbo", traccion="RR")
    perfil = salida/"perfil"
    mod = perfil/"mods"/LABEL
    for carpeta in ("cars", "makers", "images", "models", "wheels"):
        (mod/carpeta).mkdir(parents=True)
    (perfil/"config.ini").write_text(f"[game]\ndisc = {gt4.resolve()}\n[video]\nfullscreen = off\nshowroom_wheels = on\n")
    obj = salida/"0379.obj"
    exportar(d, obj, False, True)
    carpeta = salida/"0379_texturas"
    marca = logo("12/2/smart-logo-png_seeklogo-128097.png", aclarar=False)
    modelo = rotulo(carpeta)
    for nombre, im, tam in [("icon", marca, (128, 84)), ("marca", marca, (378, 135)),
                             ("fortwo", modelo, (252, 90))]:
        _componer(im, tam, .88, .8).save(mod/f"images/{nombre}.png")
    placa = Image.new("RGBA", (512, 132), "#191919")
    ImageDraw.Draw(placa).rectangle((4, 4, 507, 127), outline="#777777", width=4)
    placa.alpha_composite(_componer(modelo, placa.size, .72, .58))
    lotes = list(piezas(obj))
    for noche, nombre in enumerate(("dia", "noche")):
        glb, puntos = cuerpo(lotes, carpeta, placa.transpose(Image.Transpose.FLIP_TOP_BOTTOM),
                             noche, ruedas(d)[1][2])
        (mod/f"models/{nombre}.glb").write_bytes(glb)
    (mod/"models/aro.glb").write_bytes(aro(sel, salida))
    (mod/"wheels/smart.ini").write_text("[wheel]\nlabel = enth_smart_rim\nbrand = smart\nmodel = models/aro.glb\n")
    (mod/"mod.ini").write_text("[mod]\nname = Enthusia - smart fortwo cabrio\nversion = 0.1\n")
    (mod/"makers/smart.ini").write_text("""[maker]
name = smart
country = DE
description = smart - city cars since 1998.
icon = images/icon.png
logo = images/marca.png
""")
    sid = convertir(disco, 379, mod)
    datos = datos.replace("[powertrain]", f"[powertrain]\nsound_id = {sid}")
    p = u32(d, 52)
    pinturas = "\n".join(f"CA{i} = #{d[p+12+52*i:p+15+52*i].hex()}" for i in range(u32(d, p)))
    (mod/f"cars/{LABEL}.ini").write_text(f"""[car]
label = {LABEL}
name = fortwo cabrio
maker = smart
year = 2004
price = 14500
category = normal
donor = _500_r_72
model = a160_98
{datos}[tires]
front = 145/65R15
rear = 175/55R15
[dealer]
for_sale = yes
logo = images/fortwo.png
[model]
file = models/dia.glb
night = models/noche.glb
wheel = enth_smart_rim
lower_mm = 0
[lamps]
{puntos}
[material.brake_dia]
ambient = 0.48
diffuse = 0.48
[material.brake_posicion]
emission = 0.35 0.06 0.04
[material.head_ca53]
emission = 1.25
[material.lamp_placa]
emission = 0.8
[paints]
{pinturas}
""")
    return perfil


def revisar(perfil, motor, etiqueta=LABEL, semibatalla=.905, frenos=3, tomas=None, gles=False):
    vistas = {"frente": (4.4, 32, 1.3, -1, .88), "trasera": (4.4, 145, 1.35, -1, .88),
              "retrovisor": (1.7, 120, 1.2, -1, 1.05, .4), "interior": (.36, 90, 1.54, 1, 1.56, .12),
              "delantera": (1.85, 90, .52, -1, .30, semibatalla), "posterior": (1.85, 90, .52, -1, .30, -semibatalla),
              "placa": (2.65, 180, 1.02, -1, .84), "faros": (2.65, 0, .87, -1, .68)}
    vistas.update(tomas or {})
    for curso in ("midfield", "route5"):
        log = ejecutar(motor, perfil, gles, etiqueta, curso, 1, "chase", None, perfil/f"{curso}.png", 8)
        sitio = re.search(r"the car at \(([-\d.]+), ([-\d.]+), ([-\d.]+)\) heading \(([-\d.]+), ([-\d.]+)\)", log)
        if not sitio or f"2 head, 2 tail, {frenos} brake" not in log:
            raise RuntimeError(log[-2000:])
        pos = tuple(map(float, sitio.groups()))
        for nombre, params in {**vistas, "freno": vistas["trasera"]}.items():
            if curso == "route5" and nombre in ("delantera", "posterior", "retrovisor", "interior"):
                continue
            foto = perfil/f"{curso}_{nombre}.png"
            log = ejecutar(motor, perfil, gles, etiqueta, curso, 1, "chase", ojo(pos, *params),
                           foto, 30, "brake=1,wait30" if nombre == "freno" else None)
            if not foto.exists():
                raise RuntimeError(log[-1000:])


def presentar(perfil, gt4, motor):
    mod = perfil/"mods"/LABEL
    tool = motor.with_name("gt4tool")
    subprocess.run([sys.executable, TOOLS/"miniaturas_gt4r.py", perfil, gt4, motor,
                    mod/"images", LABEL, "--objetivo", "0.68"], check=True)
    ini = mod/f"cars/{LABEL}.ini"
    ini.write_text(ini.read_text().replace("[dealer]", f"[dealer]\nthumb = images/{LABEL}.png"))
    banner = Path("piece/tuner_screen/ford.strb")
    subprocess.run([tool, "extract", gt4, banner, perfil.parent], check=True)
    subprocess.run([sys.executable, TOOLS/"hacer_banners_marcas.py", perfil.parent/banner,
                    mod/"files"/banner.parent,
                    f"smart={perfil}/midfield_frente.png|{perfil}/route5_trasera.png"], check=True)
    subprocess.run([tool, "modcar", gt4, mod], check=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("enthusia", "gt4", "gt4r", "salida"):
        p.add_argument(arg, type=Path)
    a = p.parse_args()
    perfil = generar(a.enthusia, a.gt4, a.salida.resolve())
    revisar(perfil, a.gt4r.resolve())
    presentar(perfil, a.gt4.resolve(), a.gt4r.resolve())
