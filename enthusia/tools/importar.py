"""Banco genérico de carrocerías diurnas y llantas de selección CA06."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import struct
import subprocess
from tempfile import TemporaryDirectory
from typing import NamedTuple

import numpy as np
from PIL import Image
import trimesh

from banco_pantera import _lampara, piezas
from contrastar_espejos import contrastar
from mallas import Enthusia, exportar, nivel, paquetes, u32
from materiales import bloque_pinturas, canal_luz, corte_alfa, cubierta_reflectante, estado_aditivo, nombres_pintura, paleta
from nodos import movimiento, poses, ruedas
from pantera import ficha, roja_gt4r
from smart import ejecutar, malla, ojo
from sonido import convertir
from superficies import detectar, opticas_delanteras
from tomas_coches_gt4r import posicion
from aleron_escapes_gt4r import detectar_escapes_glb, filtrar_escapes_glb, formatear_exhaust, inyectar_wing_body
from suspension_enthusia import bloque as bloque_muelles, suspensiones_disco


def materiales_pintura(d, color=None):
    """GT4R comparte los parámetros de material entre los colores de un GLB."""
    pal = paleta(d)
    if color is None and len(pal) == 1:
        color = 0
    bloques = ["""[material.paint_mate_ca]
specular = 0
reflection = 0
[material.brillo_ca]
specular = 1
shininess = 8
reflection = 0.45
[material.estructura_ca]
specular = 0
reflection = 0.06
ambient = 0.78
diffuse = 0.62"""]
    for i in range(4):
        if color is None:
            # Mediana de la paleta CA06 del coche para distinguir clásicos sólidos de metalizados modernos.
            fila = np.median(pal[:, i].astype(float), axis=0) / 128
        else:
            # SLUS-20967: 9a62 usa RGBA (4,5,6,10), 9d62 RGB (7,8,9).
            # Aproximación al brillo especular y al reflejo escalar de GT4R.
            fila = pal[color, i].astype(float)/128
        especular = " ".join(f"{c:.4f}" for c in fila[7:10])
        reflejo = .5 * fila[10]
        ajustes = f"specular = {especular}\nshininess = 8\nreflection = {reflejo:.4f}"
        bloques.append(f"[material.pintura_{i}_ca]\n{ajustes}")
        if i == 0:
            bloques.append(f"[material.paint_ca]\n{ajustes}")
    return "\n".join(bloques)


# Ajuste por coche: ópticas brillo con alfa variable pasan a lente_ca (menos luz
# y reflejo) solo en el CLK-DTM (497), con faros gris humo en el selector de
# Enthusia (captura PCSX2 del usuario, 18/12/2026), y en la Odyssey (351), gris
# humo en carrera (volcado del 22/12/2026) aunque clara en el selector. En los
# 79 coches con esa firma apagaba el cromo.
ENTRADAS_LENTE = {351, 497}
# Piezas 0x9012 junto a un faro descartadas como tulipa por ser opacas en sus
# caras (censos y diagnóstico).
TULIPAS_OPACAS = []
ALFA_OPACO_TULIPA = 250

# La pasada aditiva refleja la textura de encendido incluso sin pisar el freno.
OPTICAS_INI = """[material.gs_brake_dia_ca]
reflection = 0
[material.lamp_pos_ca]
emission = 0.65 0.08 0.05
[material.optica_ca]
ambient = 1.65
diffuse = 1.65
reflection = 0.75
[material.tulipa_ca]
reflection = 0.35
[material.lente_ca]
ambient = 0.7
diffuse = 0.6
specular = 0.25
shininess = 16
reflection = 0.12"""


def separar(d, menu, obj, color=0, nodos=(0, 9, 10, 11, 12, 13, 14), fase=None):
    """Conservar la identidad VIF hasta asignar el rol, antes de agrupar por material."""
    detecciones = list(detectar(d))
    # Un paquete de cromados puede abarcar techo y espejos. Dar prioridad
    # al cristal con pasada 9a2x si también existe el candidato débil 9a6x.
    claros = {p for p, rol, *_, firma in detecciones
              if rol == "cristal" and firma.split("/")[1] in ("9a20", "9a22")}
    roles = {p: rol for p, rol, *_ in detecciones
             if rol != "cristal" or not claros or p in claros}
    propios = {p for p, rol in roles.items() if rol == "espejo"}
    extra = []
    if propios:
        extra, _ = contrastar(d, menu, propios)
    else:
        otros = {p for p, rol, *_ in detectar(menu) if rol == "espejo"}
        if otros:
            _, (_, _, extra) = contrastar(menu, d, otros)
    espejos = {indice for indice, _, _ in extra}
    origen = []
    exportar(d, obj, False, True, color=color, procedencia=origen, fase=fase)
    # Las pasadas pertenecen al paquete, no al material. Incluso una luz
    # de posición o un intermitente pueden llevar un freno en otra pasada.
    tabla = 96 + u32(d, 124)
    secundarias = {}
    barnizados = set()
    sin_barniz = {}
    cubiertas = set()
    for p, _, _, enlaces in paquetes(d, nivel(d, 0), nodos):
        m = enlaces[0][0]
        if any((u32(d, tabla + 64*m2 + 56) & 0xffff) in (0x9a62, 0x9d62, 0x9d22)
               for m2, _ in enlaces[1:]):
            barnizados.add(m)
            roles.setdefault(p, "base_barniz")
        else:
            sin_barniz[p] = m
        secundarias[p] = tuple((m, g) for m, g in enlaces[1:]
                               if canal_luz(d, tabla + 64*m) in (2, 3, 4, 7))
        if cubierta_reflectante(d, tabla, enlaces):
            cubiertas.add(p)
    # Separar antes de agrupar por textura. Si el mismo material se pinta
    # también con barniz, su parte mate debe seguir el color del concesionario.
    for p, m in sin_barniz.items():
        if m in barnizados:
            roles.setdefault(p, "base_mate")
    # La firma óptica y el barniz pueden coexistir en un paquete.
    for p in cubiertas:
        rol = roles.get(p, "base")
        if rol in ("base", "base_mate", "base_barniz", "cristal"):
            roles[p] = "cubierta_" + rol
    etiquetas = (("espejo" if i in espejos else roles.get(p, "base"), secundarias.get(p, ()))
                 for p, i in origen)
    lotes = []
    for (nodo, m, gs, (rol, luces)), *datos in piezas(obj, nodos, etiquetas):
        lotes.append(((nodo, m, gs, rol), *datos))
        for m2, g2 in luces:
            lotes.append(((nodo, m2, g2, "secundaria"), *datos))
    return lotes


def _tiene_escamoteables(d, tabla):
    """Detectar si el coche tiene faros escamoteables (nodos móviles con luz 2 o 7)."""
    ns = nivel(d, 0)
    p0 = poses(d, ns, None)
    try:
        p1 = poses(d, ns, 1.0)
    except ValueError:
        return False
    mov = [n for n in range(9, 15) if n in p0 and n in p1
           and (not np.allclose(p0[n][0], p1[n][0], atol=1e-4)
                or not np.allclose(p0[n][1], p1[n][1], atol=1e-4))]
    if not mov:
        return False
    return any(canal_luz(d, tabla + 64*m) in (2, 7)
               for _, _, _, enlaces in paquetes(d, ns, mov) for m, _ in enlaces)


class ParteAro(NamedTuple):
    material: int
    gs: int
    vertices: np.ndarray
    caras: np.ndarray
    uv: np.ndarray
    normales: np.ndarray | None
    textura: Path
    interior: float
    radio: float
    fondo: float
    borde: float


# Suelo de luminosidad del tapacubos cromado (alfa de PS2 x factor).
TAPACUBOS_BASE = .55
# Con barniz 0xNN9d62 y sin pase 0x9c62 (Bluebird 510, Astro…), plata mate
# iluminada como en Enthusia: el reflejo cromado de GT4R la oscurecía.
TAPACUBOS_MATE = 1.25


def _tapacubos_cromado(im):
    """Negro con máscara de reflejo gradual, no un recorte opaco de radios."""
    rgba = np.asarray(im)
    alfa = rgba[:, :, 3]
    oscuro = rgba[:, :, :3].max(axis=2) < 25
    return np.mean(oscuro & (alfa > 150) & (alfa < 255)) >= .10


FLANCO_LUZ = 1.4  # solo luz ambiente en el flanco de Enthusia


def _flanco(v, f, uv, textura, radio, nominal, m):
    """Flanco de Enthusia aplanado 3 mm delante de la cara exterior de GT4R.

    Se recorta en la textura lo que queda dentro del aro para no tapar su labio.
    """
    if uv is None:
        return None
    usados = np.unique(f)
    r = np.linalg.norm(v[usados, 1:], axis=1)
    c = (uv[usados].min(0) + uv[usados].max(0))/2
    rho = np.linalg.norm(uv[usados] - c, axis=1)
    k, b = np.polyfit(rho, r, 1) if np.ptp(rho) > 1e-3 else (0., 0.)
    radial = k > 0 and np.abs(k*rho + b - r).max() <= .01
    if not radial:
        # Textura en tira: no es el flanco, sino el hombro de la banda de
        # rodadura. Aplanado, su dibujo flotaba alrededor de la goma de GT4R
        # (smart, EB110).
        return None
    im = Image.open(textura).convert("RGBA")
    a = np.asarray(im).copy()
    h, w = a.shape[:2]
    alfa = a[:, :, 3] > 8
    y, x = np.mgrid[:h, :w]
    alfa &= k*np.hypot((x + .5)/w - c[0], 1 - (y + .5)/h - c[1]) + b >= radio
    # Sin luz, el color de la textura x1,4 da la goma (~40) y la línea clara
    # (~150) de la captura de Enthusia del Bluebird.
    a[:, :, :3] = np.clip(a[:, :, :3]*1.4, 0, 255)
    a[:, :, 3] = np.where(alfa, 255, 0)
    v = v.copy()
    v[:, 0] = .003
    v /= nominal
    n = np.zeros_like(v)
    n[:, 0] = 1
    mesh = malla(v, f, uv, n, f"mat_flanco_{m}", Image.fromarray(a), "MASK")
    mesh.remove_unreferenced_vertices()
    return mesh


def llanta(menu, ruta):
    """Separar la cara del aro de los flancos, planos auxiliares y banda de rodadura."""
    centro = ruedas(menu)[1]
    nominal = struct.unpack_from("<f", ficha(menu), 68)[0] * .0127
    tabla = 96 + u32(menu, 124)
    reflectantes, barnizados = set(), set()
    for _, _, _, enlaces in paquetes(menu, nivel(menu, 0), (1,)):
        pases = {u32(menu, tabla + 64*m + 56) for m, _ in enlaces[1:]}
        # Reflejo de entorno (0x9a62) con un segundo pase 0x9c62 o con el
        # barniz 0xNN9d62 (Chevrolet Astro 394): el tapacubos negro toma su
        # color del reflejo. _tapacubos_cromado decide luego por la textura.
        if 0x9a62 in pases and (0x9c62 in pases or any(p & 0xffff == 0x9d62 for p in pases)):
            reflectantes.add(enlaces[0][0])
            if 0x9c62 not in pases:
                barnizados.add(enlaces[0][0])
    candidatos, flancos = [], []
    with TemporaryDirectory(dir=ruta.parent) as tmp:
        obj = Path(tmp)/"aro.obj"
        exportar(menu, obj, False, True, solo_nodos={1})
        for (_, m, gs), v, f, uv, n in piezas(obj, (1,)):
            textura = obj.parent/f"aro_texturas/gs{gs:03}.png"
            flags = u32(menu, 96 + u32(menu, 124) + 64*m + 56)
            if not textura.exists() and flags != 0x9a62:
                continue
            v -= centro
            r = np.linalg.norm(v[:, 1:], axis=1)
            # Flanco del neumático: disco con la llanta de acero pintada. GT4R
            # pone su neumático liso desde el radio nominal; sin este flanco la
            # rueda parece más pequeña que en Enthusia (Bluebird 510).
            usados = np.unique(f)
            if (textura.exists() and nominal*.85 < r[usados].min() < nominal*1.4
                    and r[usados].max() > nominal*1.4):
                cara = f[(v[f, 0] > 0).all(1)]
                if len(cara) >= 8:
                    flancos.append((m, gs, v.copy(), cara, uv, textura))
            # Los planos de fondo pueden compartir material con los radios.
            f = f[(r[f] <= nominal*1.18).all(1)]
            if len(f) < 4:
                continue
            usados = np.unique(f)
            candidatos.append(ParteAro(m, gs, v, f, uv, n, textura, r[usados].min(),
                                       r[usados].max(), v[usados, 0].min(), v[usados, 0].max()))
        centros = [p for p in candidatos if len(p.caras) >= 32 and p.interior < nominal*.5 and p.radio >= nominal*.7]
        if not centros:
            return None
        partes = [max(centros, key=lambda p: len(p.caras))]
        # Capas adicionales de radios con transparencia (p. ej. llantas de radios MGB 690).
        for p in candidatos:
            # Una tira de radios puede ocupar la otra mitad del atlas del aro
            # y tener menos de 32 caras. No añadir los planos de giro.
            radios = (p.gs == partes[0].gs and p.interior < nominal*.5
                      and p.radio >= nominal*.7 and p.fondo > 0)
            if (p not in partes and (p in centros or radios)
                    and (u32(menu, 96 + u32(menu, 124) + 64*p.material + 56) & 0xffff) == 0x9012):
                partes.append(p)
        # Aro exterior independiente (p. ej. 037, 22B, Saab 9-5 Aero 613).
        anillos = [p for p in candidatos if p not in partes and len(p.caras) >= 32
                   and nominal*.65 < p.interior < nominal*.95
                   and p.radio > max(nominal*.9, partes[0].radio) and p.fondo > 0]
        if anillos:
            partes.append(max(anillos, key=lambda p: len(p.caras)))
        # Tapón central o emblema independiente (p. ej. BMW M3 E30 742).
        for p in candidatos:
            if p in partes or p.radio >= nominal*.55 or not p.textura.exists():
                continue
            # El tapón puede compartir material con un cono hasta el reverso
            # del buje. Comprobar la cara exterior, no el fondo de todo el lote.
            x = p.vertices[:, 0]
            caras = p.caras[(x[p.caras] > 0).all(1)]
            if len(caras) >= 4 and p.borde >= partes[0].borde - nominal*.25:
                partes.append(p._replace(caras=caras, fondo=x[caras].min()))
        radio = max(p.radio for p in partes)
        borde = max(p.borde for p in partes if p.radio >= nominal*.7)
        # GT4R coloca el freno del donante a partir del labio exterior.
        # Limitar la garganta con una transformación común a radios y tapón.
        # Medir los radios, no la pared del barril ni los conos del buje:
        # sus vértices traseros pueden llegar al flanco opuesto.
        puntos = np.vstack([p.vertices[np.unique(p.caras)] for p in partes])
        r = np.linalg.norm(puntos[:, 1:], axis=1)/radio
        radios_x = puntos[(r > .12) & (r < .83), 0]
        profundidad = borde - np.median(radios_x) if len(radios_x) else 0
        escala_x = min(1., .18*radio/max(profundidad, 1e-6))
        escena = trimesh.Scene()
        materiales = []
        for m, gs, v, f, uv, n, textura, *_ in partes:
            v[:, 0] = (v[:, 0] - borde)*escala_x
            if n is not None and escala_x < 1:
                n = n.copy()
                n[:, 0] /= escala_x
                n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)
            # GT4R dibuja la llanta en unidades del radio nominal (pulgadas
            # x 12,7 mm, car_spec.cpp y car_pose.cpp). Forzar el borde a 1,02
            # empequeñecía las llantas con labio sobre la medida nominal
            # (Bluebird 510: 168 mm en vez de 183).
            v /= nominal
            # Abanicos de radios sin normales: cada sector une el eje con
            # dos puntos de la corona. Las tiras pueden alternar el sentido;
            # al promediar sus normales se anulaban en el centro.
            r = np.linalg.norm(v[f, 1:], axis=2)
            abanico = n is None and np.all((r < .01).sum(1) == 1) and np.all((r > .7).sum(1) == 2)
            if abanico:
                a, b, c = v[f].transpose(1, 0, 2)
                inversas = np.cross(b-a, c-a)[:, 0] < 0
                f = f.copy()
                f[inversas] = f[inversas, ::-1]
                n = np.zeros_like(v)
                n[:, 0] = 1
            nombre = f"aro_{m}"
            if textura.exists():
                im = Image.open(textura).convert("RGBA")
                rgb = im.convert("RGB")
                if not abanico:
                    rgb = rgb.point(lambda x: min(255, round(x*1.25)))
                alfa = im.getchannel("A")
                es_blend = (u32(menu, 96 + u32(menu, 124) + 64*m + 56) & 0xffff) == 0x9012
                if es_blend and alfa.getextrema()[0] < 200:
                    tex, modo = Image.merge("RGBA", (*rgb.split(), alfa)), "MASK"
                else:
                    tex, modo = rgb, "OPAQUE"
                    if m in reflectantes and _tapacubos_cromado(im):
                        # GT4R refleja el entorno, pero en sombra el cromo
                        # necesita también una base derivada del alfa de PS2.
                        factor = TAPACUBOS_MATE if m in barnizados else TAPACUBOS_BASE
                        base = np.asarray(alfa.point(lambda a: min(255, int(a*factor))))
                        tex = Image.fromarray(np.maximum(np.asarray(rgb), base[:, :, None]))
                        if m not in barnizados:
                            nombre = f"chrome_{nombre}"
                    elif m in reflectantes:
                        # PS2 suma el entorno ponderado por el alfa (pase
                        # 0x9a62) a una base oscura: tapas plateadas del S600L,
                        # Allroad, GTV, R8 y Pick Up, que aquí salían negras.
                        suma = np.asarray(rgb, dtype=np.float32) + np.asarray(alfa, dtype=np.float32)[:, :, None]*.5
                        tex = Image.fromarray(np.clip(suma, 0, 255).astype(np.uint8))
            else:
                tex, modo = Image.new("RGB", (1, 1), (160, 160, 160)), "OPAQUE"
            mesh = malla(v, f, uv, n, nombre, tex, modo)
            mesh.remove_unreferenced_vertices()
            escena.add_geometry(mesh)
            materiales.append(dict(material=m, gs=gs, caras=len(f), mapa=textura.exists()))
        flanco = None
        if flancos:
            m, gs, v, f, uv, textura = max(flancos, key=lambda x: len(x[3]))
            mesh = _flanco(v, f, uv, textura, radio, nominal, m)
            if mesh is not None:
                escena.add_geometry(mesh)
                flanco = dict(material=m, gs=gs, caras=len(f))
        def sin_luz(arbol):
            # El flanco de Enthusia no recibe la luz de la llanta de GT4R: con
            # ella salía una banda gris brillante en vez de goma oscura.
            for mat in arbol.get("materials", []):
                # (KHR_materials_unlit no vale: GT4R dibuja entonces solo el
                # color de los vértices, sin la textura.)
                if mat.get("name", "").startswith("mat_flanco"):
                    mat.setdefault("extras", {})["gt3r"] = {"lighting": {
                        "ambient": [FLANCO_LUZ]*3, "diffuse": [0, 0, 0], "specular": [0, 0, 0]}}
        ruta.write_bytes(escena.export(file_type="glb", tree_postprocessor=sin_luz))
        return dict(archivo=ruta.name, partes=materiales, flanco=flanco, radio_mm=round(radio*1000, 1),
                    unidades=round(radio/nominal, 3), escala_x=round(escala_x, 3))


def _central(v):
    xmin, xmax = v[:, 0].min(), v[:, 0].max()
    return xmax - xmin < .42 and abs(xmin + xmax) < .2


def puntos_ca06(d):
    """Lee el bloque de 256 B tras los materiales CA06: faros halógenos (0), xenón (3), pilotos (1) y escapes (2)."""
    n_mats = u32(d, 0x70) >> 16
    off_post = 96 + u32(d, 0x7C) + n_mats * 64
    off_fin = 96 + u32(d, 0x80)
    res = {"head_hal": [], "head_xen": [], "tail": [], "exhaust": []}
    if off_fin - off_post != 256:
        return res
    mitad_z = ruedas(d)[1][2] / 2.0
    mapa = {0: "head_hal", 1: "tail", 2: "exhaust", 3: "head_xen"}
    sin_tipo = []
    for j in range(off_post, off_fin, 16):
        x, y, z, tag = struct.unpack_from("<3fI", d, j)
        if not (x or y or z):
            continue
        p = (float(x), float(y), float(z - mitad_z))
        tipo = (tag >> 8) & 0xFF
        if tipo in mapa:
            res[mapa[tipo]].append(p)
        elif tipo == 0xFF:
            sin_tipo.append(p)
    # Los registros 0xFF son restos sin tipo. Solo se aprovechan los del voladizo
    # trasero cuando falta el tipo propio: bajos = escape (473 Savanna),
    # altos = pilotos (450 Z4). Los del habitáculo o el frontal se ignoran.
    traseros = [p for p in sin_tipo if p[2] < -mitad_z - .3]
    if not res["exhaust"]:
        res["exhaust"] = [p for p in traseros if p[1] < .45]
    if not res["tail"]:
        res["tail"] = [p for p in traseros if p[1] >= .45]
    for clave in res:
        res[clave].sort(key=lambda p: p[0])
    return res


def _puntos_luces(emisores, desplegados, nativos=None):
    """Calcular [lamps] (head, tail, brake) usando los puntos nativos CA06 (halógeno/xenón/pilotos) y freno geométrico."""
    grupos = {"head": [], "tail": [], "brake": []}
    centros_freno = []

    def agregar(grupo, v, frente):
        lados = (0,) if not frente and _central(v) else (-1, 1)
        for signo in lados:
            pts = v[v[:, 0]*signo > 0] if signo else v
            if not len(pts):
                continue
            centro = (pts.min(0) + pts.max(0))/2
            if grupo == "brake":
                # Varias capas de una misma bombilla conservan su textura,
                # pero no deben multiplicar el halo en [lamps].
                if any(np.linalg.norm(centro[:2] - otro[:2]) < .03
                       and abs(centro[2] - otro[2]) < .08 for otro in centros_freno):
                    continue
                centros_freno.append(centro)
            test = centro.copy()
            test[2] = pts[:, 2].max()+.05 if frente else pts[:, 2].min()-.05
            if frente:
                # El halo es circular incluso en faros alargados. Usar el lado
                # del cuadrado de igual área frontal y evitar que ambos halos
                # se solapen en el centro del capó.
                ancho, alto = np.ptp(pts[:, :2], axis=0)
                diametro = np.clip(2.5*np.sqrt(ancho*alto), .55, .85)
                diametro = min(diametro, 2*abs(centro[0]))
                escala = (diametro, diametro)
            else:
                escala = (.7, .16) if signo == 0 else (.5, .5)
            grupos[grupo].append(_lampara(
                centro, delante=frente, test=test,
                color=(1, .92, .76) if frente else (1, 0, 0),
                power=16 if frente else 4, escala=escala))

    def agregar_nativos(grupo, pts_color, frente, power, base_diam):
        arr = [np.array(p) for p, _ in pts_color]
        for idx, (p, col) in enumerate(pts_color):
            c = arr[idx]
            dists = [np.linalg.norm(c[:2] - otro[:2]) for j, otro in enumerate(arr) if j != idx]
            diam = base_diam
            if dists:
                diam = min(diam, max(0.28, 1.35 * min(dists)))
            test = c.copy()
            test[2] += 0.06 if frente else -0.06
            grupos[grupo].append(_lampara(c, delante=frente, test=test, color=col,
                                          power=power, escala=(diam, diam)))

    nat_head = []
    if nativos:
        nat_head = ([(p, (1, .92, .76)) for p in nativos["head_hal"]]
                    + [(p, (.82, .93, 1)) for p in nativos["head_xen"]])
    if nat_head:
        agregar_nativos("head", nat_head, True, 16, 0.56 if len(nat_head) > 2 else 0.72)
    else:
        delanteros = (desplegados or [v for c, frente, _, v in emisores if frente and c == 7]
                      or [v for c, frente, _, v in emisores if frente and c == 2])
        if delanteros:
            agregar("head", max(delanteros, key=len), True)

    nat_tail = [(p, (1, 0, 0)) for p in nativos["tail"]] if nativos and nativos["tail"] else []
    if nat_tail:
        agregar_nativos("tail", nat_tail, False, 4, 0.40 if len(nat_tail) > 2 else 0.50)
    else:
        pos_tra = [v for c, frente, placa, v in emisores if not frente and not placa
                   and c in (2, 3, 7) and not _central(v)]
        if pos_tra:
            agregar("tail", max(pos_tra, key=len), False)

    frenos = [v for c, frente, placa, v in emisores if not frente and not placa and c in (4, 3)]
    for v in frenos:
        agregar("brake", v, False)
    return "\n".join(f"{k} = {', '.join(vs)}" for k, vs in grupos.items() if vs)


def _es_placa(canal, frente, v):
    """Luz de matrícula: centrada. Algunas pasan de los 36 cm (CLK-DTM, smart, GTV…);
    las distingue de una pareja de pilotos que llegan hasta cerca del centro."""
    if frente or canal not in (2, 7):
        return False
    x = np.abs(v[:, 0])
    # El alto descarta las dos tiras bajas del Mazda 787B (325), a 23 cm del centro.
    return bool(x.max() < .36 or (x.max() < .5 and (
        x.min() < .06 or (x.min() < .3 and np.ptp(v[:, 1]) > .15))))


def piezas_por_cara(v, f):
    """Agrupar por conectividad geométrica incluso en las costuras UV."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    _, ids = np.unique(v.round(5), axis=0, return_inverse=True)
    indices = ids.reshape(-1)[f]
    i, j = indices[:, :2].ravel(), indices[:, 1:].ravel()
    _, grupos = connected_components(coo_matrix((np.ones(len(i)), (i, j)),
                                               shape=(len(v), len(v))), directed=False)
    return grupos[indices[:, 0]]


def estructura_tubular_trasera(v, f):
    """Reconocer el conjunto metálico de una caja abierta por sus barras largas."""
    if v[:, 2].max() >= 0 or np.ptp(v[:, 2]) < .5:
        return False
    piezas = piezas_por_cara(v, f)
    barras = 0
    for pieza in np.unique(piezas):
        puntos = v[np.unique(f[piezas == pieza])]
        if len(puntos) < 6 or np.linalg.norm(np.ptp(puntos, axis=0)) < .4:
            continue
        # Medir en los ejes de la pieza para incluir tirantes diagonales.
        puntos = puntos - puntos.mean(0)
        ejes = np.linalg.svd(puntos, full_matrices=False)[2]
        largo, ancho, fondo = np.ptp(puntos @ ejes.T, axis=0)
        if largo > .4 and .01 < min(ancho, fondo) and max(ancho, fondo) < .09:
            barras += 1
            if barras >= 4:
                return True
    return False


def reflectores_redondos(v, f, luces):
    """Buscar pares de focos empotrados que comparten atlas con la carrocería."""
    piezas = piezas_por_cara(v, f)
    candidatos = {}
    for pieza, total in enumerate(np.bincount(piezas)):
        if total < 12:
            continue
        puntos = v[f[piezas == pieza]].reshape(-1, 3)
        ancho, alto, fondo = np.ptp(puntos, axis=0)
        if not (.05 <= alto <= .20 and .8*alto <= ancho <= 1.2*alto and .005 < fondo < .6*alto):
            continue
        centro = (puntos.min(0) + puntos.max(0))/2
        # La superficie luminosa está por delante del reflector apagado.
        delta = luces - centro
        if ((abs(delta[:, 0]) < ancho/2) & (abs(delta[:, 1]) < alto/2)
                & (delta[:, 2] > 0) & (delta[:, 2] < .15)).any():
            candidatos[pieza] = centro
    pares = [i for i, c in candidatos.items() if any(
        i != j and np.allclose(c * [-1, 1, 1], otro, atol=.005)
        for j, otro in candidatos.items())]
    return np.isin(piezas, pares)


def caras_tulipa(v, f, bajos, altos):
    """Conservar la opacidad de cada pieza entera, incluso en las costuras UV."""
    piezas = piezas_por_cara(v, f)
    centros = v[f].mean(1)
    cerca = np.zeros(len(f), dtype=bool)
    for a, b in zip(bajos, altos):
        cerca |= ((centros >= a) & (centros <= b)).all(1)
    # Un adhesivo del capó puede rozar el faro por una esquina. Exigir
    # mayoría de superficie, no de triángulos (la teselación no es uniforme).
    a, b, c = v[f].transpose(1, 0, 2)
    areas = np.linalg.norm(np.cross(b-a, c-a), axis=1)
    saldo = np.bincount(piezas, weights=np.where(cerca, areas, -areas))
    return saldo[piezas] > 0


def recortar_lote(lote, mascara):
    clave, v, f, uv, n = lote
    indices, caras = np.unique(f[mascara], return_inverse=True)
    return (clave, v[indices], caras.reshape(-1, 3),
            uv[indices] if uv is not None else None, n[indices] if n is not None else None)


def _z_mascara(puntos, triangulos):
    """Z de la máscara sobre la vertical XY de cada punto (la más exterior); NaN fuera."""
    a, e1, e2 = triangulos[:, 0], triangulos[:, 1]-triangulos[:, 0], triangulos[:, 2]-triangulos[:, 0]
    den = e1[:, 0]*e2[:, 1] - e1[:, 1]*e2[:, 0]
    ok = np.abs(den) > 1e-12
    a, e1, e2, den = a[ok], e1[ok], e2[ok], den[ok]
    bajo, alto = np.minimum(a, np.minimum(a+e1, a+e2)), np.maximum(a, np.maximum(a+e1, a+e2))
    res = np.full(len(puntos), np.nan)
    for k, q in enumerate(puntos):
        h = ((q[:2] >= bajo[:, :2]-1e-9) & (q[:2] <= alto[:, :2]+1e-9)).all(1)
        if not h.any():
            continue
        w = q[:2] - a[h, :2]
        r = (w[:, 0]*e2[h, 1] - w[:, 1]*e2[h, 0])/den[h]
        t = (e1[h, 0]*w[:, 1] - e1[h, 1]*w[:, 0])/den[h]
        dentro = (r >= -1e-9) & (t >= -1e-9) & (r+t <= 1+1e-9)
        if dentro.any():
            z = a[h, 2][dentro] + r[dentro]*e1[h, 2][dentro] + t[dentro]*e2[h, 2][dentro]
            res[k] = z.max() if q[2] > 0 else z.min()
    return res


def luces_sinteticas(d, tabla, lotes, centro):
    """Faros y posición que el disco no trae (demo del Impreza 444, SLPM_685.19).

    Solo actúa si faltan esas capas: sin canal 2/7 delantero, los cristales
    delanteros de la capa de reflejo sin mapa (0x9a2x, RGB_ONLY) se encienden
    como faros; sin canal 2/3/7 trasero lateral, la geometría lateral del freno
    (canal 4) se duplica como posición. Añade los lotes al final y devuelve
    {índice: (canal, color RGBA)}.
    """
    delante, detras = False, False
    for (_, m, _, _), v, f, *_ in lotes:
        canal = canal_luz(d, tabla + 64*m)
        if canal not in (2, 3, 7):
            continue
        vc = v - centro
        if vc[:, 2].mean() > 0:
            delante |= canal in (2, 7)
        # La barra central de canal 3 (356, 430) también es posición.
        elif canal == 3 or (not _es_placa(canal, False, vc) and not _central(vc)):
            detras = True
    nuevas = {}
    for lote in list(lotes):
        (nodo, m, gs, rol), v, f, *_ = lote
        reg = tabla + 64*m
        if nodo != 0:
            continue
        centros = (v - centro)[f, 2].mean(1)
        if not delante and u32(d, reg+56) & 0xfff0 == 0x9a20 and u32(d, reg+40) & 0xffff == 0x3001:
            sel = centros > 0
            if sel.any():
                lotes.append(recortar_lote(lote, sel))
                nuevas[len(lotes)-1] = (7, (255, 244, 220, 255))
        elif not detras and canal_luz(d, reg) == 4:
            sel = centros < 0
            vc = v - centro
            if sel.any() and not _central(vc[np.unique(f[sel])]):
                lotes.append(recortar_lote(lote, sel))
                nuevas[len(lotes)-1] = (2, (255, 40, 25, 255))
    return nuevas


def recortar_tras_mascaras(d, tabla, lotes, centro, profundidad=4):
    """Quitar lo que en PS2 tapaba una máscara ZB_ONLY dibujada antes.

    La máscara (GS TEST 0x2001) solo escribe profundidad: lo dibujado después
    y detrás de ella no aparece. En el TVR Cerbera (408) la carrocería pasa
    1 cm por delante de los faros y la máscara abre su hueco; sin ella los
    faros quedaban del color de la carrocería. Se recorta en la vista frontal
    o trasera (proyección en Z), subdividiendo los triángulos del borde.
    """
    orden = {}
    for i, (_, _, _, enlaces) in enumerate(paquetes(d, nivel(d, 0), (0,))):
        orden.setdefault(enlaces[0][0], i)
    es_mascara = lambda m: u32(d, tabla + 64*m + 40) & 0xffff == 0x2001
    mascaras = [v[f] - centro for (_, m, _, _), v, f, *_ in lotes if es_mascara(m)]
    if not mascaras:
        return 0
    primera = min(orden.get(m, 10**6) for (_, m, _, _), *_ in lotes if es_mascara(m))
    tri_m = np.vstack(mascaras)
    bajo, alto = tri_m.reshape(-1, 3).min(0) - .01, tri_m.reshape(-1, 3).max(0) + .01

    def tapado(p):
        z = _z_mascara(p, tri_m)
        dz = (z - p[:, 2])*np.sign(p[:, 2])
        return (dz > .0005) & (dz < .10)

    quitadas = 0
    for j, ((nodo, m, gs, rol), v, f, uv, n) in enumerate(lotes):
        if nodo != 0 or es_mascara(m) or orden.get(m, -1) <= primera:
            continue
        vc = v - centro
        tri = vc[f]
        cand = ((tri.max(1) >= bajo) & (tri.min(1) <= alto)).all(1)
        normal = np.cross(tri[:, 1]-tri[:, 0], tri[:, 2]-tri[:, 0])
        normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-12)
        cand &= np.abs(normal[:, 2]) > .3
        if not cand.any():
            continue
        nuevos_v, nuevos_uv, nuevos_n, nuevas_f = [], [], [], []
        quitar = np.zeros(len(f), dtype=bool)
        base = len(v)
        for k in np.flatnonzero(cand):
            # Subdividir en baricéntricas; descartar lo tapado.
            pendientes = [(np.eye(3), 0)]
            hojas, tocado = [], False
            while pendientes:
                b, nivel_b = pendientes.pop()
                esquinas = b @ tri[k]
                t = tapado(np.vstack([esquinas, esquinas.mean(0, keepdims=True)]))
                if t.all() and nivel_b >= 2:
                    tocado = True
                    continue
                if (t.any() or nivel_b < 2) and nivel_b < profundidad + 2:
                    m01, m12, m20 = (b[0]+b[1])/2, (b[1]+b[2])/2, (b[2]+b[0])/2
                    for h in ((b[0], m01, m20), (m01, b[1], m12), (m20, m12, b[2]), (m01, m12, m20)):
                        pendientes.append((np.array(h), nivel_b+1))
                    continue
                if t[3]:
                    tocado = True
                    continue
                hojas.append(b)
            if not tocado:
                continue
            quitar[k] = True
            for b in hojas:
                nuevas_f.append(base + np.arange(3))
                base += 3
                nuevos_v.append(b @ v[f[k]])
                if uv is not None:
                    nuevos_uv.append(b @ uv[f[k]])
                if n is not None:
                    nn = b @ n[f[k]]
                    nuevos_n.append(nn/np.maximum(np.linalg.norm(nn, axis=1, keepdims=True), 1e-12))
        if not quitar.any():
            continue
        quitadas += int(quitar.sum())
        f2 = np.vstack([f[~quitar]] + nuevas_f) if nuevas_f else f[~quitar]
        v2 = np.vstack([v] + nuevos_v) if nuevos_v else v
        uv2 = (np.vstack([uv] + nuevos_uv) if nuevos_uv else uv) if uv is not None else None
        n2 = (np.vstack([n] + nuevos_n) if nuevos_n else n) if n is not None else None
        lotes[j] = recortar_lote(((nodo, m, gs, rol), v2, f2, uv2, n2), np.ones(len(f2), dtype=bool))
    return quitadas


def generar(disco, entrada, destino, color=0):
    d, menu = disco.read(entrada), disco.read(entrada+222)
    tabla = 96 + u32(d, 124)
    pal = paleta(d)
    varia_0 = len(pal) > 1 and np.ptp(pal[:, 0, :3], axis=0).any()
    # En las libreas fijas el atlas ya contiene los colores. La fila 0
    # puede ser un gris casi neutro (117, 117, 115 en el M1 Procar).
    librea_fija = (len(pal) == 1 and np.ptp(pal[0, 0, :3]) <= 3
                   and nombres_pintura(d)[0] in ("CA0", "Unknown Name"))
    centro = np.array([0, 0, ruedas(d)[1][2]/2])
    escamoteables = _tiene_escamoteables(d, tabla)
    cuenta = Counter()
    emisores = []
    desplegados = []

    def construir(fase, incluir_luces):
        escena = trimesh.Scene()
        estados = {}

        def aplicar_estados(arbol):
            for mat in arbol["materials"]:
                if mat["name"] in estados:
                    mat.setdefault("extras", {})["gt3r"] = estados[mat["name"]]

        with TemporaryDirectory(dir=destino) as tmp:
            obj = Path(tmp)/"coche.obj"
            lotes = separar(d, menu, obj, color, fase=fase)
            recortadas = recortar_tras_mascaras(d, tabla, lotes, centro)
            if not incluir_luces:
                cuenta["recortado_tras_mascara"] += recortadas
            # Un mismo paquete GS puede iluminar los faros y la matrícula.
            # Separarlos antes de calcular sus centros y asignar la emisión.
            traseros = []
            for j, lote in enumerate(lotes):
                (_, m, _, _), v, f, *_ = lote
                if canal_luz(d, tabla + 64*m) not in (2, 3, 4, 7):
                    continue
                delante = v[f, 2].mean(1) > centro[2]
                if delante.any() and not delante.all():
                    lotes[j] = recortar_lote(lote, delante)
                    traseros.append(recortar_lote(lote, ~delante))
            lotes.extend(traseros)
            opticas = opticas_delanteras(d, ((m, v, f) for (_, m, _, _), v, f, *_ in lotes))
            # Emisores (delanteros y traseros, canales 2, 3, 4 y 7) para localizar tulipas 0x9012.
            # Un material puede abarcar ambos ejes y los dos lados. Una caja
            # global incluiría también la parrilla, las puertas y el interior.
            sinteticas = luces_sinteticas(d, tabla, lotes, centro)
            luces = []
            intermitentes = []
            for k, ((_, m, _, _), v, f, *_) in enumerate(lotes):
                canal = sinteticas[k][0] if k in sinteticas else canal_luz(d, tabla + 64*m)
                if canal == 5:
                    intermitentes.append(v[f])
                if canal not in (2, 3, 4, 7):
                    continue
                frente = (v[:, 2].min() + v[:, 2].max())/2 > centro[2]
                # La luz de matrícula suele rozar el emblema del portón.
                if not _es_placa(canal, frente, v):
                    luces.append(v[f])
            triangulos = np.vstack(luces) if luces else np.empty((0, 3, 3))
            # La cubierta envuelve el faro por los lados, pero no debe
            # alcanzar los adhesivos situados por encima, en el capó.
            margen = np.array([.04, 0., .04])
            bajos, altos = triangulos.min(1) - margen, triangulos.max(1) + margen
            # Con firma de cubierta, admitir un reflector más hundido.
            # Ampliar solo hacia el exterior, nunca hacia el habitáculo.
            delanteros = triangulos[:, :, 2].mean(1) > centro[2]
            bajos_ext, altos_ext = bajos.copy(), altos.copy()
            bajos_ext[~delanteros, 2] -= margen[2]
            altos_ext[delanteros, 2] += margen[2]
            # La tulipa del faro suele envolver también el intermitente (canal 5),
            # que no es luz propia en GT4R. Sin su caja, la tulipa del Seville (392),
            # que llega a la esquina, quedaba fuera y velaba de gris el faro.
            # Solo los pegados a un faro o piloto (< 15 cm): los repetidores de
            # las aletas (372, 382, 384, 386) no comparten tulipa.
            if intermitentes and len(triangulos):
                t5 = np.vstack(intermitentes)
                c5 = t5.mean(1)
                lo, hi = triangulos.min(1), triangulos.max(1)
                dist = np.linalg.norm(np.maximum(0, np.maximum(lo[None] - c5[:, None], c5[:, None] - hi[None])), axis=2).min(1)
                t5 = t5[dist < .15]
            else:
                t5 = np.empty((0, 3, 3))
            if len(t5):
                b5, a5 = t5.min(1) - margen, t5.max(1) + margen
                bajos_t, altos_t = np.vstack([bajos, b5]), np.vstack([altos, a5])
                bajos_ext_t, altos_ext_t = np.vstack([bajos_ext, b5]), np.vstack([altos_ext, a5])
            else:
                bajos_t, altos_t, bajos_ext_t, altos_ext_t = bajos, altos, bajos_ext, altos_ext
            # Máscaras ZB_ONLY (GS TEST 0x2001: ATST=NEVER, AFAIL=ZB_ONLY): en PS2 escriben
            # solo profundidad para evitar que la carrocería tape ópticas/placas 1 mm detrás.
            zb_pts = [v for (_, m, _, _), v, *_ in lotes
                      if (u32(d, tabla + 64*m + 40) & 0xffff) == 0x2001]
            zb_arr = np.vstack(zb_pts) if zb_pts else None
            cristales = [(g, v.min(0), v.max(0)) for (_, _, g, rol), v, *_ in lotes if rol == "cristal"]
            tulipas = []
            alfa_original = set()
            adicionales = []
            for indice, ((nodo, m, gs, rol), v, f, uv, normales) in enumerate(lotes):
                reflectante = rol.startswith("cubierta_")
                if reflectante:
                    # El resto del lote conserva su acabado original.
                    rol = rol.removeprefix("cubierta_")
                    lotes[indice] = ((nodo, m, gs, rol), v, f, uv, normales)
                ruta = obj.parent/f"coche_texturas/gs{gs:03}.png"
                if rol not in ("base", "base_mate", "base_barniz", "cristal") or canal_luz(d, tabla + 64*m) is not None or not ruta.exists():
                    continue
                # El mismo 9012 también dibuja rótulos y emblemas recortados
                # (KEEP). La tulipa mezcla con el fondo incluso por debajo
                # de la referencia (FB_ONLY).
                reg = tabla + 64*m
                if u32(d, reg+32) != 0x44 or (u32(d, reg+40) & 0x300f) != 0x100b:
                    continue
                vmin, vmax = v.min(0), v.max(0)
                inf, sup = (bajos_ext_t, altos_ext_t) if reflectante else (bajos_t, altos_t)
                cerca = ((vmin <= sup) & (vmax >= inf)).all(1)
                if not cerca.any():
                    continue
                with Image.open(ruta) as mapa:
                    ext = mapa.getextrema()
                    max_rgb = max(hi for _, hi in ext[:3])
                    es_blend = (u32(d, tabla + 64*m + 56) & 0xfff0) == 0x9010
                    if rol == "cristal" and not reflectante:
                        if max_rgb > 160 or vmax[1] >= .90:
                            continue
                    elif not (es_blend and (reflectante or max_rgb <= 160) and ext[3][0] < 240):
                        continue
                mascara = caras_tulipa(v, f, inf[cerca], sup[cerca])
                if not mascara.any():
                    continue
                if uv is not None and not reflectante:
                    # El alfa del atlas puede ser translúcido en otra zona: la
                    # parrilla opaca del Bluebird (322) toca la caja del faro y
                    # pasaba a tulipa (alfa / 6, se veía el fondo).
                    with Image.open(ruta) as mapa:
                        alfa = np.asarray(mapa.convert("RGBA").getchannel("A"))
                    h, w = alfa.shape
                    uvc = uv[f[mascara]].mean(1)
                    muestra = alfa[np.clip(((1 - uvc[:, 1])*h).astype(int), 0, h-1),
                                   np.clip((uvc[:, 0]*w).astype(int), 0, w-1)]
                    if np.median(muestra) >= ALFA_OPACO_TULIPA:
                        TULIPAS_OPACAS.append((m, gs, int(mascara.sum())))
                        continue
                if not mascara.all():
                    adicionales.append(recortar_lote(lotes[indice], ~mascara))
                    lotes[indice] = recortar_lote(lotes[indice], mascara)
                    _, v, f, *_ = lotes[indice]
                tulipas.append((indice, len(f), v.min(0), v.max(0)))
                if reflectante:
                    alfa_original.add(indice)
            lotes.extend(adicionales)
            focos = triangulos[delanteros].mean(1)
            if len(focos) and not incluir_luces:
                for j, lote in enumerate(lotes.copy()):
                    (nodo, m, gs, rol), v, f, *_ = lote
                    reg = tabla + 64*m
                    if (j in sinteticas or rol not in ("base", "base_mate") or m in opticas or d[reg+5] != 255
                            or u32(d, reg+40) & 0xffff == 0x2001
                            or not (obj.parent/f"coche_texturas/gs{gs:03}.png").exists()
                            or len(f) < 24 or canal_luz(d, reg) is not None
                            or any(j == t for t, *_ in tulipas) or v[:, 2].max() < focos[:, 2].min()-.15):
                        continue
                    mascara = reflectores_redondos(v, f, focos)
                    if mascara.any():
                        if not mascara.all():
                            lotes.append(recortar_lote(lote, ~mascara))
                        lotes[j] = ((nodo, m, gs, "optica"), *recortar_lote(lote, mascara)[1:])
            # Ajuste lente por coche (ENTRADAS_LENTE): separar por caras las
            # ópticas brillo dentro de las cajas de luz. En el Impreza de la demo
            # el faro comparte pieza (m16, atlas gs18) con medio coche.
            lentes = set()
            if entrada in ENTRADAS_LENTE and len(bajos):
                for j, lote in enumerate(list(lotes)):
                    (nodo, m, gs, rol), v, f, *_ = lote
                    reg = tabla + 64*m
                    ruta = obj.parent/f"coche_texturas/gs{gs:03}.png"
                    if (j in sinteticas or rol != "base_barniz" or d[reg+5] != 255
                            or canal_luz(d, reg) is not None or not ruta.exists()):
                        continue
                    with Image.open(ruta) as mapa:
                        if mapa.convert("RGBA").getchannel("A").getextrema()[0] >= 240:
                            continue
                    cen = v[f].mean(1)
                    dentro = np.zeros(len(f), dtype=bool)
                    for a, b in zip(bajos, altos):
                        dentro |= ((cen >= a) & (cen <= b)).all(1)
                    if not dentro.any():
                        continue
                    # Mayoría dentro: la pieza entera es óptica (estrías
                    # exteriores de la Odyssey). Minoría: atlas compartido.
                    if dentro.mean() <= .5:
                        lotes.append(recortar_lote(lote, ~dentro))
                        lotes[j] = recortar_lote(lote, dentro)
                    lentes.add(j)
            for j, ((nodo, m, gs, rol), v, f, uv, n) in enumerate(lotes):
                reg = tabla + 64*m
                test = u32(d, reg+40)
                if j in sinteticas:
                    # Luz que el disco no trae (demo del Impreza 444): solo de noche.
                    canal, tono = sinteticas[j]
                    if incluir_luces:
                        vc = v - centro
                        frente = vc[:, 2].mean() > 0
                        # Detrás de la capa original, para no parpadear con ella.
                        vc = vc.copy()
                        vc[:, 2] += -.0008 if frente else .0008
                        placa = _es_placa(canal, frente, vc)
                        emisores.append((canal, frente, placa, vc))
                        tex = Image.new("RGBA", (1, 1), tono)
                        nombre = f"{'head' if frente else 'lamp_pos'}_ca{m}"
                        escena.add_geometry(malla(vc, f, np.zeros((len(vc), 2)), n, nombre, tex, "BLEND", [255]*4),
                                            node_name=f"n{nodo}_m{m}_{j}_sintetica")
                    else:
                        cuenta[f"luz_sintetica_{canal}"] += len(f)
                    continue
                if test & 0xffff == 0x2001:
                    if not incluir_luces:
                        cuenta["omitido_solo_profundidad"] += len(f)
                    continue
                canal = canal_luz(d, reg)
                if canal is not None:
                    vc = v - centro
                    if zb_arr is not None:
                        zb_min, zb_max = zb_arr.min(0) - .02, zb_arr.max(0) + .02
                        en_caja = ((v >= zb_min) & (v <= zb_max)).all(1)
                        if en_caja.any():
                            idx = np.where(en_caja)[0]
                            d2 = ((v[idx, None, :] - zb_arr[None, :, :]) ** 2).sum(2).min(1)
                            cerca = idx[d2 < 0.08**2]
                            if len(cerca):
                                vc = vc.copy()
                                vc[cerca, 2] += np.where(vc[cerca, 2] >= 0, 0.011, -0.011)
                    frente = (vc[:, 2].min() + vc[:, 2].max())/2 > 0
                    # El canal 3 lateral comparte posición y freno. Una barra
                    # central elevada es el tercer freno, sin posición fija.
                    if not frente and canal == 3 and _central(vc) and vc[:, 1].min() > .9:
                        canal = 4
                    if rol == "secundaria":
                        # Separar el emisor superpuesto de su base en el búfer Z.
                        vc[:, 2] += .001 if frente else -.001
                    mezcla = u32(d, reg+32)
                    freno = not frente and canal in (3, 4)
                    aditiva = mezcla in (0x48, 0x58) or (mezcla == 0x44 and freno)
                    if not incluir_luces:
                        if freno:
                            ruta = obj.parent/f"coche_texturas/gs{gs:03}.png"
                            tex = Image.open(ruta).convert("RGBA") if ruta.exists() else None
                            nombre = f"brake_dia_ca{m}"
                            if aditiva:
                                nombre = f"gs_brake_dia_ca{m}"
                                estados[nombre] = estado_aditivo([0]*3, True, mezcla)
                            mesh_freno = malla(vc, f, uv, n, nombre, tex, "BLEND", [255, 255, 255, 255 if aditiva else 8])
                            escena.add_geometry(mesh_freno, node_name=f"n{nodo}_m{m}_{j}")
                            cuenta["brake_dia"] += len(f)
                        else:
                            cuenta[f"omitido_luz_{canal}"] += len(f)
                    elif canal in (2, 3, 4, 7):
                        placa = _es_placa(canal, frente, vc)
                        emisores.append((canal, frente, placa, vc))
                        if frente and nodo in range(9, 15) and canal in (2, 7):
                            desplegados.append(vc)
                        ruta = obj.parent/f"coche_texturas/gs{gs:03}.png"
                        tex = Image.open(ruta).convert("RGBA") if ruta.exists() else None
                        rol_luz = ("head" if frente else "lamp_placa" if placa else
                                   "lamp_pos" if canal in (2, 7) else "tail" if canal == 3 else "brake")
                        nombre = f"{rol_luz}_ca{m}"
                        if aditiva:
                            # El INI sobrescribe emission incluso con extras:
                            # reservar un prefijo distinto para las pasadas GS.
                            nombre = "gs_" + nombre
                            fija = ([1.25]*3 if frente else [.45]*3 if placa else
                                    [.32, .05, .025] if canal in (2, 3, 7) else [0]*3)
                            estados[nombre] = estado_aditivo(fija, freno, mezcla, placa)
                        mesh_luz = malla(vc, f, uv, n, nombre, tex, "BLEND", [255]*4)
                        escena.add_geometry(mesh_luz, node_name=f"n{nodo}_m{m}_{j}")
                    continue
                tinte = d[reg+5]
                barniz = rol == "base_barniz"
                usar_paint = tinte == 0 and rol in ("base_barniz", "base_mate") and varia_0
                if rol in ("base_barniz", "base_mate"):
                    rol = "base"
                # Segunda malla de cristal con otra triangulación: en GT4R, de
                # doble cara, se superpondría a la primera y parpadearía.
                if rol == "base" and n is None and any(
                        gs == g and np.allclose(v.min(0), a, atol=.001) and np.allclose(v.max(0), b, atol=.001)
                        for g, a, b in cristales):
                    if not incluir_luces:
                        cuenta["omitido_reverso_cristal"] += len(f)
                    continue
                archivo = f"gs{gs:03}.png"
                ruta = obj.parent/"coche_texturas"/archivo
                tex = Image.open(ruta).convert("RGBA") if ruta.exists() else None
                modo, factor = "OPAQUE", [255]*4
                if tex is None:
                    # Las capas de reflejo 0x9a2x sin mapa local (RGB_ONLY sobre
                    # la óptica) se omiten: como cristal gris aclaraban el negro
                    # del faro del Focus WRC (420), negro en Enthusia.
                    if u32(d, reg+56) not in (0x28f02, 0x8002, 0x8000) or (u32(d, reg+40) & 1):
                        if not incluir_luces:
                            cuenta["omitido_sin_mapa"] += len(f)
                        continue
                    rol, factor = "interior", [9, 9, 9, 255]
                elif rol == "espejo":
                    modo = "MASK"
                    tex = Image.merge("RGBA", (Image.new("L", tex.size, 160),)*3 + (tex.getchannel("A"),))
                elif any(j == t for t, *_ in tulipas):
                    rol, modo = "tulipa", "BLEND"
                    if j not in alfa_original:
                        tex.putalpha(tex.getchannel("A").point(lambda a: a//6))
                elif rol == "cristal":
                    modo = "BLEND"
                    tex.putalpha(tex.getchannel("A").point(lambda a: 255-(255-a)//2))
                else:
                    # El reflector cóncavo comparte contorno y borde frontal,
                    # pero sus caras interiores no coinciden con el emisor plano.
                    reflector = any(len(f) == total and np.allclose(v.min(0)[:2], a[:2], atol=.002)
                                    and np.allclose(v.max(0), b, atol=.002) and v[:, 2].min() < a[2]
                                    for _, total, a, b in tulipas)
                    if (m in opticas or reflector) and rol == "base":
                        rol = "optica"
                    elif usar_paint:
                        rol = "paint" if barniz else "paint_mate"
                        hi = max(h for _, h in tex.convert("RGB").getextrema())
                        if 0 < hi < 255:
                            # Conservar el alfa: recorta tiradores y emblemas (Range Rover 385).
                            alfa = tex.getchannel("A")
                            tex = tex.convert("RGB").point(lambda x: min(255, round(x*255/hi))).convert("RGBA")
                            tex.putalpha(alfa)
                    elif tinte != 255 and rol == "base":
                        rol = f"pintura_{tinte}" if barniz else f"tinte_{tinte}"
                        if tinte != 0 or not librea_fija:
                            rgb_t = pal[color, tinte, :3]
                            arr = np.asarray(tex, dtype=np.float32)
                            arr[:, :, :3] = np.clip(arr[:, :, :3] * (rgb_t / 255.0), 0, 255)
                            tex = Image.fromarray(arr.astype(np.uint8), "RGBA")
                    elif tinte == 255 and rol == "base" and barniz:
                        # Las barras, soportes y chapas de la caja comparten
                        # atlas y reflejo, pero no el acabado de la carrocería.
                        rol = "estructura" if estructura_tubular_trasera(v - centro, f) else "brillo"
                        # Óptica opaca con reflejo 9a62: en PS2 el alfa de la
                        # textura pondera el entorno. Con el reflejo escalar de
                        # brillo_ca las estrías de la Odyssey (351) salían blancas.
                        # Solo en ENTRADAS_LENTE (separadas antes, en `lentes`):
                        # en los demás coches apagaba el cromo.
                        if rol == "brillo" and j in lentes:
                            rol = "lente"
                    # GS TEST: con ATE desactivado el alfa no recorta el reflector.
                    es_blend = (u32(d, reg+56) & 0xfff0) == 0x9010
                    a_ext = tex.getchannel("A").getextrema()
                    corte = corte_alfa(test)
                    if es_blend and a_ext[0] < 240:
                        modo = "BLEND"
                        if corte is not None:
                            tex.putalpha(tex.getchannel("A").point(lambda a: a if a >= corte else 0))
                    elif corte is not None and a_ext[0] < corte:
                        modo = "MASK"
                        tex.putalpha(tex.getchannel("A").point(lambda a: 255 if a >= corte else 0))
                    else:
                        tex = tex.convert("RGB")
                if not incluir_luces:
                    cuenta[rol] += len(f)
                v_out = v - centro
                # Compensar máscaras ZB_ONLY (0x2001): adelantar +6 mm los vértices de piezas
                # no pintadas (pilotos, placas) que en PS2 quedaban protegidos tras la máscara.
                if zb_arr is not None and not usar_paint and tinte == 255 and rol in ("base", "brillo", "lente", "estructura", "optica", "placa_trasera", "placa_delantera"):
                    zb_min, zb_max = zb_arr.min(0) - .02, zb_arr.max(0) + .02
                    en_caja = ((v >= zb_min) & (v <= zb_max)).all(1)
                    if en_caja.any():
                        idx = np.where(en_caja)[0]
                        d2 = ((v[idx, None, :] - zb_arr[None, :, :]) ** 2).sum(2).min(1)
                        cerca = idx[d2 < 0.08**2]
                        if len(cerca):
                            v_out = v_out.copy()
                            v_out[cerca, 2] += np.where(v_out[cerca, 2] >= 0, 0.006, -0.006)
                nombre = {"espejo": "chrome", "cristal": "glass"}.get(rol, rol)
                mesh = malla(v_out, f, uv, n, f"{nombre}_ca{m}", tex, modo, factor)
                escena.add_geometry(mesh, node_name=f"n{nodo}_m{m}_{j}")
            return escena.export(file_type="glb", tree_postprocessor=aplicar_estados)

    glb = construir(None, False)
    glb_noche = construir(1.0 if escamoteables else None, True)
    activo = _tiene_aleron_activo(d)
    if activo:
        glb = _inyectar_speed_part(glb, d, centro)
        glb_noche = _inyectar_speed_part(glb_noche, d, centro)
    ruta = destino/f"{entrada:04}_{color}.glb"
    ruta.write_bytes(glb)
    ruta_noche = destino/f"{entrada:04}_{color}_noche.glb"
    ruta_noche.write_bytes(glb_noche)
    lamps = _puntos_luces(emisores, desplegados, nativos=puntos_ca06(d))
    (destino/f"{entrada:04}_{color}_lamps.txt").write_text(lamps)
    aro = llanta(menu, destino/f"{entrada:04}_aro.glb")
    return dict(entrada=entrada, archivo=ruta.name, noche=ruta_noche.name,
                acabados=len(pal), caras=dict(cuenta), llanta=aro, lamps=bool(lamps),
                speed_part=activo)


def _tiene_aleron_activo(d):
    """True si la entrada tiene animación trasera activa en el nodo 9 (485 EB110, 514 SLR)."""
    try:
        m0 = movimiento(d, 0)
    except ValueError:
        return False
    if not m0:
        return False
    m1 = movimiento(d, 1)
    p0, r0 = m0[0]
    p1, r1 = m1[0]
    return bool(p0[2] < 0 and (not np.allclose(p0, p1) or not np.allclose(r0, r1)))


def _inyectar_speed_part(glb, d, centro):
    """Añade la capa `speed_part_0` (PR #580) moviendo solo los nodos n9_* sin duplicar mallas ni texturas."""
    p0, r0 = movimiento(d, 0)[0]
    p1, r1 = movimiento(d, 1)[0]
    matriz = np.eye(4)
    matriz[:3, :3] = r0.T @ r1
    matriz[3, :3] = p1 - centro - (p0 - centro) @ matriz[:3, :3]
    fin = 20 + u32(glb, 12)
    doc = json.loads(glb[20:fin])
    nodos = doc["nodes"]
    raices = doc["scenes"][doc.get("scene", 0)]["nodes"]
    hijos = []
    for i in raices:
        nodo = nodos[i].copy()
        if "children" in nodo or "matrix" in nodo or "mesh" not in nodo:
            continue
        if nodo.get("name", "").startswith("n9_"):
            nodo["matrix"] = matriz.flatten().tolist()
        hijos.append(len(nodos))
        nodos.append(nodo)
    raices.append(len(nodos))
    nodos.append({"name": "Aleron", "extras": {"gt3r": {"layer": "speed_part_0"}}, "children": hijos})
    texto = json.dumps(doc, separators=(",", ":")).encode()
    texto += b" " * (-len(texto) % 4)
    resto = glb[fin:]
    return glb[:8] + struct.pack("<II4s", 20 + len(texto) + len(resto), len(texto), b"JSON") + texto + resto


TRACCIONES = ("FR", "FF", "MR", "RR", "4WD")
# carvdp +0x88 (int): tipo de motor de Enthusia. 0 atmosférico (135 coches), 1 turbo (47), 2 rotativo atmosférico
# (787B, Cosmo, RX-8, Savanna AP), 3 rotativo turbo (RX-7), 4 compresor (C32, XJR, 037, SLR…), 5 híbrido (Estima,
# Insight), 6 turbo (11 coches: S600L, TT 1.8T, V70R, Land Cruiser 4.2 TD…; sin distinción conocida frente a 1).
ASPIRACION = {0: "na", 1: "turbo", 2: "na", 3: "turbo", 4: "supercharger", 5: "na", 6: "turbo"}
DONANTES = {"FR": "m3_04", "FF": "golf_gti_05", "MR": "elise_111s_03", "RR": "_500_r_72", "4WD": "a3_32_quattro_03"}


def escapes_nativos(d):
    """Lee las salidas de escape nativas (tipo 2) de la tabla de 256 B tras los materiales CA06 (en coords glTF)."""
    return puntos_ca06(d)["exhaust"]


def shashu_info(disco):
    """Lee D000[108] (ShashuInfo, 211 registros de 192 B): año real (+0x16), disposición (+0x55) y cilindros (+0x56)."""
    d = disco.read(108)
    n = struct.unpack_from("<I", d, 8)[0]
    info = {}
    for i in range(n):
        off, sz = struct.unpack_from("<II", d, 12 + 8 * i)
        rec = d[off:off + sz]
        anio = struct.unpack_from("<H", rec, 0x16)[0]
        disp, cil = rec[0x55], rec[0x56]
        if disp == 0:
            layout = f"I{cil}"
        elif disp == 1:
            layout = f"V{cil}"
        elif disp == 2:
            layout = f"Flat-{cil}"
        elif disp == 4:
            layout = "Rotary"
        elif disp == 5:
            layout = "Hybrid"
        else:
            layout = ""
        info[312 + i] = {
            "fabricante_id": struct.unpack_from("<H", rec, 0x14)[0],
            "anio": anio, "disp": disp, "cilindros": cil, "layout": layout,
            "pais": rec[0x48], "descapotable": bool(rec[0x49]),
            "clase": rec[0x4C], "segmento": rec[0x4D],
            "competicion": rec[0x4D] == 7,
            "automatico": bool(rec[0x52]), "plazas": rec[0x53],
        }
    return info


def relaciones_marchas(declaradas) -> list[float]:
    """Relaciones del cambio, corrigiendo las marchas a 0 del disco.

    El Evo VII WRC (435) declara 6 marchas con la sexta a 0 (en Enthusia, con sexta no acelera); el real lleva un
    secuencial de 6. Si hay relaciones nulas se reparten tantas marchas como declara el disco entre la primera y la más
    larga válidas, interpolando en escala logarítmica la curva de las marchas válidas.
    """
    validas = [x for x in declaradas if x > 0]
    n = len(declaradas)
    if len(validas) == n or len(validas) < 2:
        return validas
    pos = np.linspace(0, n - 1, len(validas))
    return [round(float(x), 3) for x in np.exp(np.interp(np.arange(n), pos, np.log(validas)))]


def mecanica_auto(v, sid, layout=""):
    """Extraer [body], [powertrain], [drivetrain] y donante base desde los 488 bytes de carvdp."""
    masa, largo, ancho, alto, batalla, via_d, via_t = struct.unpack_from("<7f", v)
    altura_libre, trasero, tr_idx = struct.unpack_from("<ffi", v, 0x1c)
    traccion = TRACCIONES[tr_idx]
    cc, zona, corte, ralenti = struct.unpack_from("<f4xfff", v, 0x84)
    aspiracion = ASPIRACION[struct.unpack_from("<i", v, 0x88)[0]]
    # carvdp +0x1B4: fracción del par al eje trasero en 4WD (0,5 en 42 coches; 0,6-0,8 en X-Type, Pajero, Astro,
    # EB110 y RUF Turbo R). Sin ella GT4R hereda el reparto del donante 4WD o pone 50/50.
    reparto_par = ""
    if traccion == "4WD":
        reparto_par = f"\nfront_torque_pct = {round(100 * (1 - struct.unpack_from('<f', v, 0x1B4)[0]))}"
    pares = [(r, t) for r, t in struct.iter_unpack("<ff", v[0xa4:0x164]) if t > 0]
    curva = " ".join(f"{r:.0f}:{t*9.80665:.3f}" for r, t in pares)
    n = u32(v, 0x168)
    marchas = " ".join(f"{x:g}" for x in relaciones_marchas(struct.unpack_from(f"<{n}f", v, 0x16c)))
    atras, grupo = struct.unpack_from("<ff", v, 0x18c)
    r1bc = struct.unpack_from("<i", v, 0x1BC)[0]
    linea_roja = r1bc if ralenti < r1bc <= corte else (zona if ralenti < zona <= corte else corte - 500)
    roja_centenas = roja_gt4r(linea_roja, corte)
    # Sin 0x6E: GT4R elige la esfera con (corte + 900) / 1000, como en GT4. La escala
    # de Enthusia (+0x1B8) daba zonas rojas de hasta 4300 rpm; el margen de roja_gt4r
    # basta para que el sector se dibuje siempre.
    layout_lin = f"\nlayout = {layout}" if layout else ""
    # No escribir ride_height_mm desde carvdp +0x1C: en Enthusia es la altura libre mínima
    # de los bajos (40-110 mm menor que el ride_height de referencia de GT4), y en GT4R hunde
    # el origen del chasis y todas las cámaras del donante dentro del techo sin bajar la malla GLB.
    bloque = f"""[body]
weight_kg = {masa:g}
front_weight_pct = {100*(1-trasero):.0f}
length_mm = {1000*largo:.0f}
width_mm = {1000*ancho:.0f}
height_mm = {1000*alto:.0f}
wheelbase_mm = {1000*batalla:.0f}
front_track_mm = {1000*via_d:.0f}
rear_track_mm = {1000*via_t:.0f}
[powertrain]
sound_id = {sid}
displacement = {cc:g}{layout_lin}
aspiration = {aspiracion}
max_rpm = {corte:g}
idle_rpm = {ralenti:g}
curve = {curva}
[drivetrain]
drive = {traccion}{reparto_par}
gears = {marchas}
reverse = {atras:g}
final_drive = {grupo:g}
[raw.ENGINE]
0x6D = {roja_centenas}"""
    return DONANTES[traccion], bloque


# Excepciones de alerón integrado de serie sin carga aerodinámica en carvdp (+0x30 == 0).
# Los que tienen carvdp +0x30 > 0 (412, 413, 456, 485, 502, 520, etc.) se detectan automáticamente.
ALERON_PROPIO = {387, 425, 442, 481, 495, 514}
# Controladores RACINGMODIFY (+0x18..+0x1B) para alerones/aerofrenos activos con speed_part_0.
SPEED_PART_CTRL = {
    485: (1, 60, 80, 10),  # Dauer EB110: alerón por velocidad (60/80 km/h)
    514: (6, 65, 95, 10),  # Mercedes-Benz SLR: aerofreno
}
# Donantes de mejoras de motor (engine_fits_donor, PR #679) según la aspiración real de Enthusia.
ENGINE_FITS = {"na": "m3_04", "turbo": "supra_rz_97", "supercharger": "mini_cooper_s_02"}


def ajustes_gt4r(eid, d, v, fila_donante, maker, cat_coche, glb_dia, glb_noche, aero=True):
    """Aplica la misma mecánica y carrocería en el banco individual y en los packs de GT4R 0.2.2."""
    # Muelles, amortiguadores y barras de Enthusia y freno trasero -15 % sobre el donante.
    kg, trasero = struct.unpack_from("<f", v, 0)[0], struct.unpack_from("<f", v, 0x20)[0]
    mec_bloque = bloque_muelles(v, fila_donante, kg, round(100 * (1 - trasero)), marca=maker)

    tiene_aleron = (eid in ALERON_PROPIO) or (struct.unpack_from("<f", v, 0x30)[0] > 0)
    permite_aleron = False
    model_extra = ""
    nativos = escapes_nativos(d)
    salidas = filtrar_escapes_glb(glb_dia, nativos)
    if not salidas:
        # Nativos fuera de la malla (353, 377, 463, 503): se detectan en el GLB.
        # Si el disco acierta el lado y la altura pero no la profundidad
        # (503 Avantime), se quedan solo las colas detectadas que coinciden.
        salidas = detectar_escapes_glb(glb_dia)
        coinciden = [s for s in salidas if any(
            abs(s[0] - n[0]) < .05 and abs(s[1] - n[1]) < .05 for n in nativos)]
        salidas = coinciden or salidas
    if salidas:
        model_extra += f"exhaust = {formatear_exhaust(salidas)}\n"
    if cat_coche != "racing" and eid not in SPEED_PART_CTRL:
        glb_dia, info_wing = inyectar_wing_body(glb_dia, quitar_serie=tiene_aleron)
        if info_wing:
            glb_noche, _ = inyectar_wing_body(glb_noche, quitar_serie=tiene_aleron)
            model_extra += f"wing = {info_wing['linea']}\n"
            permite_aleron = True

    bloqueo = "allow_wing = yes\n" if permite_aleron else "allow_wing = no\n"
    asp = ASPIRACION[struct.unpack_from("<i", v, 0x88)[0]]
    engine_fits = f"engine_fits_donor = {ENGINE_FITS[asp]}\n"
    if aero:
        # Aerodinámica del SLUS (aerodinamica.py): Cd, área y carga de serie por eje en lugar de las del donante.
        from aerodinamica import gt4r as aero_gt4r
        cd, area, rm = aero_gt4r(v, fila_donante.get("rm"))
        mec_bloque += f"\n[body]\ncd = {cd}\nfrontal_area_m2 = {area}\n[raw.RACINGMODIFY]\n"
        mec_bloque += "\n".join(f"0x{o:02X} = {b}" for o, b in sorted(rm.items()))
    if eid in SPEED_PART_CTRL:
        t, c0, c1, dt = SPEED_PART_CTRL[eid]
        mec_bloque += f"\n[raw.RACINGMODIFY]\n0x18 = {t}\n0x19 = {c0}\n0x1A = {c1}\n0x1B = {dt}"
    return glb_dia, glb_noche, engine_fits + bloqueo, model_extra, mec_bloque


def probar(disco, entrada, glb, motor, gt4, gles=False, solo_luces=False, color=None, aero=True):
    """Escala, ejes, mecánica carvdp, luces nocturnas y sonido reales."""
    d = disco.read(entrada)
    perfil = glb.parent/glb.stem
    perfil.mkdir()
    etiqueta = f"ca06_{glb.stem}"
    mod = perfil/"mods"/etiqueta
    (mod/"cars").mkdir(parents=True)
    (perfil/"config.ini").write_text(f"[game]\ndisc = {gt4}\n[video]\nfullscreen = off\nshowroom_wheels = on\n")
    (mod/"mod.ini").write_text(f"[mod]\nname = Banco {etiqueta}\n")
    noche = glb.with_name(f"{glb.stem}_noche.glb")
    lamps_txt = glb.with_name(f"{glb.stem}_lamps.txt")
    lamps = f"[lamps]\n{lamps_txt.read_text()}\n" if lamps_txt.exists() and lamps_txt.read_text().strip() else ""
    sid = convertir(disco, entrada, mod)
    aro = glb.with_name(f"{glb.stem.split('_')[0]}_aro.glb")
    rueda = ""
    if aro.exists():
        (mod/"wheels").mkdir()
        (mod/"aro.glb").write_bytes(aro.read_bytes())
        (mod/"wheels/aro.ini").write_text(
            f"[wheel]\nlabel = {etiqueta}_rim\nbrand = Enthusia\nmodel = aro.glb\n")
        rueda = f"wheel = {etiqueta}_rim"
    v = ficha(d)
    masa, largo, ancho, alto, batalla, via_d, via_t = struct.unpack_from("<7f", v)
    info = shashu_info(disco)[entrada]
    donante, bloque_mec = mecanica_auto(v, sid, layout=info["layout"])
    herramienta = motor.with_name("gt4tool" + motor.suffix)
    fila = suspensiones_disco(herramienta, gt4)[donante]
    categoria = "racing" if info["competicion"] else "normal"
    dia, nocturno, car_extra, model_extra, ajustes = ajustes_gt4r(
        entrada, d, v, fila, "", categoria, glb.read_bytes(), noche.read_bytes(), aero=aero)
    (mod/"modelo.glb").write_bytes(dia)
    (mod/"noche.glb").write_bytes(nocturno)
    # La cabina del monovolumen atraviesa el techo en las carrocerías bajas.
    referencia = "elise_111s_03" if alto < 1.30 else "a160_98"

    def neumatico(offset):
        a, b, c = struct.unpack_from("<3f", v, offset)
        # GT4R exige múltiplos de cinco incluso en perfiles históricos (82).
        return f"{5*round(200*a)}/{5*round(20*b)}R{c:.0f}"

    pinturas = bloque_pinturas(d, color, entrada=entrada)
    (mod/f"cars/{etiqueta}.ini").write_text(f"""[car]
label = {etiqueta}
name = Banco {etiqueta}
donor = {donante}
category = {categoria}
{car_extra}model = {referencia}
{bloque_mec}
{ajustes}
[tires]
front = {neumatico(60)}
rear = {neumatico(72)}
[dealer]
for_sale = no
[model]
file = modelo.glb
night = noche.glb
{model_extra}{rueda}
lower_mm = 0
{lamps}[paints]
{pinturas}
[material.brake_dia_ca]
ambient = 0.48
diffuse = 0.48
[material.head_ca]
emission = 1.25
[material.tail_ca]
emission = 0.65 0.08 0.05
[material.brake_ca]
emission = 0.35 0.06 0.04
[material.lamp_placa_ca]
emission = 0.45
{materiales_pintura(d, color)}
{OPTICAS_INI}
""")
    control = subprocess.run([herramienta, "modcar", gt4, mod],
                             capture_output=True, text=True, check=True)
    if etiqueta not in control.stdout:
        raise RuntimeError(control.stderr or control.stdout)
    pos = posicion(motor, perfil, gles, etiqueta)

    def comprobar(log):
        # Con llanta propia no se imprime «Car ...: showroom wheel».
        if (f"({etiqueta}):" not in log or f"Mod car {etiqueta} " in log
                or "the car at (" not in log):
            avisos = [s for s in log.splitlines() if etiqueta in s]
            raise RuntimeError("No se confirmó la carga: " + " ".join(avisos[:3]))

    def posicion_nocturna():
        log = ejecutar(motor, perfil, gles, etiqueta, "route5", 1, "chase", None, perfil/"route5.png", 8)
        comprobar(log)
        datos = re.search(r"the car at \(([-\d.]+), ([-\d.]+), ([-\d.]+)\) heading \(([-\d.]+), ([-\d.]+)\)", log)
        if not datos:
            raise RuntimeError(log[-800:])
        return tuple(map(float, datos.groups()))

    comprobar((perfil/"gt4r.log").read_text())
    if solo_luces:
        # Mismo fotograma y cámara para aislar el efecto del pedal.
        hoja = Image.new("RGB", (1440, 540))
        for fila, pista in enumerate(("midfield", "route5")):
            if pista == "route5":
                pos = posicion_nocturna()
            for col, toma in enumerate(("faros", "posicion", "freno")):
                camara = ojo(pos, largo/2+1.6, 180 if col else 0, .82, -1, .67)
                foto = perfil/f"{pista}_{toma}.png"
                teclas = "wait10,brake=1,wait30" if col == 2 else None
                log = ejecutar(motor, perfil, gles, etiqueta, pista, 1, "chase", camara, foto, 24, teclas=teclas)
                comprobar(log)
                with Image.open(foto) as im:
                    hoja.paste(im.resize((480, 270)), (480*col, 270*fila))
        hoja.save(perfil/"luces.jpg", quality=95)
        return
    vistas = {str(a): (largo*1.35, a, alto, -1, alto*.5) for a in (35, 90, 145)}
    vistas.update(faros=(largo/2+1.5, 0, .76, -1, .64),
                  rueda=(ancho/2+1.1, 90, .47, -1, .32, batalla/2),
                  trasera=(ancho/2+1.1, 90, .47, -1, .32, -batalla/2))
    for nombre, params in vistas.items():
        camara = ojo(pos, *params)
        foto = perfil/f"{nombre}.png"
        log = ejecutar(motor, perfil, gles, etiqueta, "midfield", 1, "chase", camara, foto, 30)
        comprobar(log)
        if not foto.exists():
            raise RuntimeError(log[-800:])
    if noche.exists():
        pos_n = posicion_nocturna()
        for nombre, ang in (("route5_frente", 35), ("route5_trasera", 145)):
            camara = ojo(pos_n, largo*1.35, ang, alto, -1, alto*.5)
            foto = perfil/f"{nombre}.png"
            log = ejecutar(motor, perfil, gles, etiqueta, "route5", 1, "chase", camara, foto, 30)
            comprobar(log)
            if not foto.exists():
                raise RuntimeError(log[-800:])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("iso", type=Path)
    p.add_argument("salida", type=Path)
    grupo = p.add_mutually_exclusive_group(required=True)
    grupo.add_argument("--coches", nargs="+", type=int, choices=range(312, 523), metavar="N")
    grupo.add_argument("--todos", action="store_true")
    p.add_argument("--color", type=int, help="Índice CA06 desde 0; con --probar fija ese acabado y sus reflejos")
    p.add_argument("--gles", action="store_true")
    p.add_argument("--solo-luces", action="store_true", help="Con --probar: faros, posición y freno de día y de noche")
    p.add_argument("--aero-donante", action="store_true",
                   help="Con --probar: conserva la aerodinámica del donante en vez de la del SLUS (aerodinamica.py)")
    p.add_argument("--probar", nargs=2, type=Path, metavar=("GT4R", "DISCO_GT4"))
    a = p.parse_args()
    if a.solo_luces and not a.probar:
        p.error("--solo-luces requiere --probar")
    a.salida = a.salida.resolve()
    a.salida.mkdir(parents=True)
    disco = Enthusia(a.iso)
    errores = 0
    with (a.salida/"informe.jsonl").open("w") as informe:
        for i in range(312, 523) if a.todos else a.coches:
            try:
                fila = generar(disco, i, a.salida, a.color if a.color is not None else 0)
                if a.probar:
                    probar(disco, i, a.salida/fila["archivo"], *(x.resolve() for x in a.probar),
                           gles=a.gles, solo_luces=a.solo_luces, color=a.color, aero=not a.aero_donante)
            except Exception as exc:
                fila = dict(entrada=i, error=f"{type(exc).__name__}: {exc}")
                errores += 1
            print(json.dumps(fila, ensure_ascii=False), file=informe, flush=True)
    if errores:
        raise SystemExit(f"{errores} fallos; consulta informe.jsonl")
