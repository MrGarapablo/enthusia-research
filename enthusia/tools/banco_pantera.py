"""Banco A/B de materiales CA06 del Pantera 449 en un perfil desechable de GT4R."""
import argparse
from collections import defaultdict
import os
from pathlib import Path
import re
import subprocess
import sys

import numpy as np
from PIL import Image, ImageDraw
import trimesh

from mallas import Enthusia, exportar, u32
from nodos import ruedas

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "gt4r/comun/tools"))
from carroceria_gt4r import _lampara

PESOS = {"paint": .5, "glass": .5, "chrome": .6, "metal": .3, "satin": .12}


def piezas(obj, nodos=(0, 9, 14), roles=None):
    """Conserva las costuras de UV y normales y separa los nodos de las ruedas."""
    v, vt, vn = [], [], []
    caras = defaultdict(list)
    for linea in obj.read_text("ascii").splitlines():
        op, *args = linea.split()
        if op in ("v", "vt", "vn"):
            {"v": v, "vt": vt, "vn": vn}[op].append(list(map(float, args)))
        elif op == "g":
            nodo = int(args[0].split("_")[1])
        elif op == "usemtl":
            m, gs = args[0].split("_")
            clave = nodo, int(m[1:]), int(gs[2:])
        elif op == "f":
            grupo = clave if roles is None else (*clave, next(roles))
            if nodo in nodos:
                caras[grupo].extend(args)
    for clave, indices in caras.items():
        unicos, inversa = np.unique(indices, return_inverse=True)
        registros = [s.split("/") for s in unicos]
        xyz = np.array([v[int(r[0])-1] for r in registros])
        uv = np.array([vt[int(r[1])-1] for r in registros])
        normales = None
        if all(len(r) == 3 for r in registros):
            normales = np.array([vn[int(r[2])-1] for r in registros])
        yield clave, xyz, inversa.reshape(-1, 3), uv, normales


def placa_nocturna(imagen, luz, placa, soporte):
    """Proyecta el plano m77 sobre m28. Ambas UV tienen el borde superior en V=0."""
    w, h = imagen.size
    limites = (np.array([placa.min(0), placa.max(0)]) - soporte.min(0))[:, :2]
    limites /= np.ptp(soporte[:, :2], axis=0)
    caja = tuple((limites * luz.size).ravel())
    mapa = np.array(luz.resize((w, h), Image.Resampling.BILINEAR, box=caja), dtype=float)
    # En la placa X y U tienen signos contrarios a los del plano de luz.
    mapa = mapa[:, ::-1]
    nivel = mapa[:, :, :3] * (mapa[:, :, 3:] / 255)
    rgb = np.asarray(imagen.convert("RGB")) * (.46 + nivel / 105)
    return Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8))


def material(data, carpeta, nodo, m, gs, noche, planos, placa=None):
    registro = 96 + u32(data, 124) + m*64
    flags = u32(data, registro+56)
    tinte = data[registro+5]
    if flags == 0x19f12 or (flags & 0x10000000 and
                            m not in ((71, 75, 76) if noche else (71,))):
        return None
    ruta = carpeta / f"gs{gs:03}.png"
    imagen = Image.open(ruta).convert("RGBA") if ruta.exists() else None
    rol, modo = "base", "OPAQUE"
    color = [255]*4 if imagen else [6, 6, 6, 255]
    if m == 28 and placa is not None:
        imagen = placa.copy()
    if m == 28 and noche:
        imagen = placa_nocturna(imagen, Image.open(carpeta / "gs022.png"), planos[28], planos[77])
        rol = "lamp_placa"
    elif m == 71:
        # M71 y M79 tienen el mismo dibujo. Una sola capa para que la
        # emisión de posición no oculte el incremento del freno.
        rol = "brake_posicion" if noche else "brake_dia"
        modo = "MASK"
    elif m in (75, 76):
        rol = "head"
    elif nodo == 14:
        # Dos superficies casi coincidentes; una sola capa de doble cara.
        if m != 69:
            return None
        rol, modo = "glass", "BLEND"
        imagen = None
        color = [2, 3, 4, 195]
    elif m == 11:
        rol, modo = "chrome", "MASK"
        imagen = Image.merge("RGBA", (Image.new("L", imagen.size, 155),)*3 +
                             (imagen.getchannel("A"),))
    elif tinte == 0 and imagen:
        rol = "paint"
        # La zona neutra de GS15 vale 89. GT4R aplica el color de [paints].
        imagen = imagen.convert("RGB").point(lambda x: min(255, round(x*255/89)))
    elif tinte == 1:
        rol = "satin"
        # Acabado oscuro fijo del capó y la cubierta trasera del GTS.
        imagen = imagen.convert("RGB").point(lambda x: round(x*20/89))
    elif m in (7, 9, 30, 32, 54, 63):
        rol = "metal"
    if modo == "OPAQUE" and imagen:
        if flags & 0x1000 and imagen.mode == "RGBA" and imagen.getchannel("A").getextrema()[0] < 16:
            modo = "MASK"
        else:
            imagen = imagen.convert("RGB")
    return trimesh.visual.material.PBRMaterial(
        name=f"{rol}_ca{m}", baseColorFactor=color, baseColorTexture=imagen,
        alphaMode=modo, alphaCutoff=.25, doubleSided=True)


def llanta(data, salida):
    """M37 de selección: cara y garganta, sin neumático ni disco plano auxiliar."""
    obj = salida / "0671.obj"
    exportar(data, obj, False, True)
    _, xyz, caras, uv, normales = next(p for p in piezas(obj, (1,)) if p[0] == (1, 37, 47))
    xyz -= ruedas(data)[1]
    # El aro termina en 186 mm; ocho vértices a 252 mm pertenecen al plano de fondo.
    radio = np.linalg.norm(xyz[:, 1:], axis=1)
    caras = caras[(radio[caras] < .20).all(axis=1)]
    usados = np.unique(caras)
    xyz[:, 0] -= xyz[usados, 0].max()
    xyz *= 1.02 / radio[usados].max()
    tex = Image.open(salida / "0671_texturas/gs047.png").convert("RGB")
    mat = trimesh.visual.material.PBRMaterial(name="chrome_pantera", doubleSided=True,
        baseColorTexture=tex.point(lambda x: min(255, round(x*1.65))))
    visual = trimesh.visual.TextureVisuals(uv=uv, material=mat)
    mesh = trimesh.Trimesh(xyz, caras, vertex_normals=normales, visual=visual, process=False)
    mesh.remove_unreferenced_vertices()
    return mesh.export(file_type="glb")


def puntos(planos, batalla):
    grupos = {"head": [], "tail": [], "brake": []}
    for m, grupo, escala in ((75, "head", 1), (76, "head", .42),
                             (79, "tail", .55), (71, "brake", .75)):
        frente = grupo == "head"
        for signo in (-1, 1):
            v = planos[m]
            v = v[v[:, 0]*signo > 0]
            centro = (v.min(0)+v.max(0))/2
            centro[2] -= batalla/2
            test = centro.copy()
            test[2] = (v[:, 2].max()+.04 if frente else v[:, 2].min()-.035) - batalla/2
            grupos[grupo].append(_lampara(centro, delante=frente, test=test,
                color=(1, .95, .82) if frente else (1, 0, 0), power=16 if frente else 4,
                escala=(escala, escala)))
    return "\n".join(f"{nombre} = {', '.join(lista)}" for nombre, lista in grupos.items())


def carroceria(data, salida, noche, placa=None):
    obj = salida / ("0449_noche.obj" if noche else "0449.obj")
    exportar(data, obj, False, True, fase=1 if noche else 0)
    batalla = ruedas(data)[1][2]
    lotes = list(piezas(obj))
    planos = {m: xyz.copy() for (_, m, _), xyz, *_ in lotes if m in (28, 71, 75, 76, 77, 79)}
    escena = trimesh.Scene()
    for (nodo, m, gs), xyz, caras, uv, normales in lotes:
        mat = material(data, salida / f"{obj.stem}_texturas", nodo, m, gs, noche, planos, placa)
        if mat is None:
            continue
        xyz[:, 2] -= batalla/2
        visual = trimesh.visual.TextureVisuals(uv=uv, material=mat)
        mesh = trimesh.Trimesh(xyz, caras, vertex_normals=normales, visual=visual, process=False)
        escena.add_geometry(mesh, node_name=f"n{nodo}_{mat.name}")
    return escena.export(file_type="glb"), puntos(planos, batalla)


def preparar(iso, disco_gt4, salida, aislar, placa=None):
    salida.mkdir(parents=True, exist_ok=False)
    disco = Enthusia(iso)
    data = disco.read(449)
    centros = ruedas(data)
    batalla = centros[1][2]
    glb, _ = carroceria(data, salida, False, placa)
    nocturno, luces = carroceria(data, salida, True, placa)
    aro = llanta(disco.read(671), salida)
    col = u32(data, 52)
    pinturas = "".join(f"CA{i} = #{data[col+12+52*i:col+15+52*i].hex()}\n"
                       for i in range(u32(data, col)))
    variantes = ["mate", "reflejos"] if placa is None else ["reflejos"]
    if aislar:
        variantes.extend(PESOS)
    for nombre in variantes:
        perfil = salida / nombre
        mod = perfil / "mods" / "banco_ca06"
        (mod / "cars").mkdir(parents=True)
        (mod / "models").mkdir()
        (perfil / "config.ini").write_text(
            f"[game]\ndisc = {disco_gt4.resolve()}\n[video]\nfullscreen = off\nshowroom_wheels = on\n")
        (mod / "mod.ini").write_text("[mod]\nname = Banco CA06\nversion = 0.1\n")
        (mod / "models/banco.glb").write_bytes(glb)
        (mod / "models/noche.glb").write_bytes(nocturno)
        (mod / "models/aro.glb").write_bytes(aro)
        (mod / "wheels").mkdir()
        (mod / "wheels/pantera.ini").write_text(
            "[wheel]\nlabel = pantera_ca06_rim\nbrand = De Tomaso\nmodel = models/aro.glb\n")
        ini = f"""[car]
label = banco_ca06
name = Banco CA06
donor = nsx_r_02
[body]
length_mm = 4270
width_mm = 1900
height_mm = 1100
wheelbase_mm = {round(1000*batalla)}
front_track_mm = {round(2000*centros[1][0])}
rear_track_mm = {round(2000*centros[3][0])}
[tires]
front = 225/50R15
rear = 285/50R15
[dealer]
for_sale = no
[model]
file = models/banco.glb
night = models/noche.glb
wheel = pantera_ca06_rim
lower_mm = -35
[lamps]
{luces}
[material.head_ca75]
emission = 1.15
[material.head_ca76]
emission = 0.9
[material.brake_dia_ca71]
ambient = 0.52
diffuse = 0.52
[material.brake_posicion]
emission = 0.35 0.06 0.04
[material.lamp_placa]
emission = 0.65
ambient = 0.6
diffuse = 0.3
[paints]
{pinturas}"""
        for rol, valor in PESOS.items():
            peso = valor if nombre in ("reflejos", rol) else 0
            ini += f"\n[material.{rol}_ca]\nreflection = {peso}\n"
        (mod / "cars/banco.ini").write_text(ini)
    return variantes


def comparar(salida, motor, variantes):
    from tomas_coches_gt4r import ojo, posicion

    pos = posicion(motor, salida/"mate", False, "banco_ca06")
    hoja = Image.new("RGB", (1600, 800), "#171920")
    dibujo = ImageDraw.Draw(hoja)
    for fila, (angulo, pintura) in enumerate(((35, 0), (135, 3))):
        camara = ojo(pos, 4.7, angulo, 1.35)
        carrera = (f"course=midfield,car=banco_ca06,paint={pintura},cars=1,start=none,"
                   f"view=chase,hud=0,log=1,eye={camara}")
        for col, nombre in enumerate(variantes):
            perfil = salida/nombre
            ruta = perfil/f"vista_{angulo}.png"
            subprocess.run([motor, "--screen", "race", "--headless", "--pace", "off",
                            "--shot-frame", "12", "--shot", ruta], check=True, timeout=180,
                           env=dict(os.environ, GT4R_DATA_DIR=str(perfil), GT4R_RACE=carrera),
                           stdout=subprocess.DEVNULL)
            imagen = Image.open(ruta).convert("RGB")
            pixeles = np.asarray(imagen, dtype=int)
            if col == 0:
                base = pixeles
            cambios = np.count_nonzero(np.abs(pixeles-base).max(axis=2) > 3)
            print(angulo, nombre, cambios, "píxeles con diferencia > 3")
            if col < 2:
                origen = (800*col, 400*fila)
                dibujo.text((origen[0]+15, origen[1]+6), nombre.upper(), fill="white")
                recorte = imagen.resize((1280, 720)).crop((160, 105, 1120, 555))
                hoja.paste(recorte.resize((800, 375)), (origen[0], origen[1]+25))
    hoja.save(salida/"comparativa.png")


def comprobar_opticas(salida, motor, etiqueta="banco_ca06"):
    """Misma cámara relativa al coche en ambos trazados, incluida la prueba de freno."""
    from tomas_coches_gt4r import ejecutar, ojo

    perfil = salida/"reflejos"
    vistas = {
        "frente": (4.7, 28, 1.15),
        "placa": (3.15, 180, .62, -1, .56, -1.3),
        "trasera": (4.8, 165, 1.05),
        "llanta": (2.1, 90, .5, -1, .31, 1.26),
        "posterior": (2.1, 90, .5, -1, .32, -1.26),
    }
    for curso in ("midfield", "route5"):
        log = ejecutar(motor, perfil, False, etiqueta, curso, 1, "chase", None,
                       perfil/f"{curso}_pos.png", 8)
        sitio = re.search(r"the car at \(([-\d.]+), ([-\d.]+), ([-\d.]+)\) heading \(([-\d.]+), ([-\d.]+)\)", log)
        if not sitio or "4 head, 2 tail, 2 brake" not in log:
            raise RuntimeError(f"No se pudo validar la carga en {curso}:\n{log[-1000:]}")
        pos = tuple(map(float, sitio.groups()))
        for nombre, parametros in {**vistas, "freno": vistas["trasera"]}.items():
            ruta = perfil/f"{curso}_{nombre}.png"
            teclas = "brake=1,wait30" if nombre == "freno" else None
            log = ejecutar(motor, perfil, False, etiqueta, curso, 1, "chase",
                           ojo(pos, *parametros), ruta, 30, teclas)
            if not ruta.exists():
                raise RuntimeError(log[-1000:])

    hoja = Image.new("RGB", (1440, 960), "#171920")
    for fila, par in enumerate((("midfield_frente", "route5_frente"),
                               ("midfield_llanta", "route5_placa"),
                               ("route5_trasera", "route5_freno"))):
        for col, toma in enumerate(par):
            imagen = Image.open(perfil/f"{toma}.png").resize((1280, 720))
            y = 60 if "llanta" in toma else 120
            hoja.paste(imagen.crop((160, y, 1120, y+426)).resize((720, 320)),
                       (col*720, fila*320))
    hoja.save(salida/"opticas.png")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("enthusia", type=Path)
    parser.add_argument("gt4", type=Path)
    parser.add_argument("salida", type=Path)
    parser.add_argument("--gt4r", type=Path, help="Probar en Mid-Field y Route 5")
    parser.add_argument("--aislar", action="store_true", help="Añadir un perfil por acabado")
    args = parser.parse_args()
    variantes = preparar(args.enthusia, args.gt4, args.salida, args.aislar)
    if args.gt4r:
        comparar(args.salida.resolve(), args.gt4r.resolve(), variantes)
        comprobar_opticas(args.salida.resolve(), args.gt4r.resolve())
