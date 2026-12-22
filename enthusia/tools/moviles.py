"""Objetos móviles del escenario BG06 (tráfico, autobuses, aves…) como modelos animados de GT4R.

Enthusia (SLUS_209.67 0x1c2f60) desplaza cada objeto sobre su eje Z local:
`fase += B4/60` por fotograma; al llegar a 1024 vuelve a 0. Z = B8 + (BC − B8)·fase/1024, y con
B0 = 1 la fase sube y baja dentro del mismo ciclo. En GT4R la ranura 1 pasa a ser un MDLS con un
script por objeto que escribe la traslación en tres registros; el programa de dibujo la aplica
con la orden 0x45. GT4R no anima las paletas de estos modelos: el aleteo de las aves (atlas de
celdas, tipo 4) se hace con una forma por celda y un conmutador 0x4D. Solo cambia el fichero de los circuitos que tienen objetos móviles.
"""
from dataclasses import dataclass, field
import math
import struct

import numpy as np
from PIL import Image

from enthusia_bin import reloc_sections

FASE_INICIAL = 541  # fotogramas de adelanto sobre el cronómetro (medido en tres savestates de la 117)
MS_POR_PASO = 16    # GT4R avanza `time` trunc(1000/60) ms por paso de 1/60 s
CELDAS = 4          # registros por móvil: traslación X, Y, Z y celda del atlas


@dataclass
class Movil:
    nodo: int
    rangos: list                 # [(inicio, fin)] de su geometría en la sección PC
    eje: tuple                   # Z local en coordenadas de mundo
    velocidad: float             # B4: fase por segundo
    inicio: float                # B8, en metros
    fin: float                   # BC, en metros
    triangular: bool             # B0 = 1
    celdas: int = 0              # celdas del atlas de vuelo; 0 si no tiene
    paso: int = 0                # avance del atlas por fotograma, en 1/32768 de celda
    fases: list = field(default_factory=lambda: [{} for _ in range(4)])  # grupos por fase de dibujo

    @property
    def periodo(self):
        """Fotogramas por ciclo. Con cociente exacto son uno más (241/361/481 en los savestates)."""
        return math.floor(1024 * 60 / self.velocidad + 1e-3) + 1

    def contiene(self, offset):
        return any(a <= offset < b for a, b in self.rangos)


def objetos_moviles(datos):
    """Objetos BG06 con velocidad de fase (`+0xB4` de su bloque de parámetros) y recorrido no nulos."""
    a, tam = reloc_sections(datos)[0]
    pc = datos[a:a+tam]
    bg, fin = struct.unpack_from("<II", pc, 4)
    parametros = struct.unpack_from("<I", pc, 0x10)[0]
    n_nodos = struct.unpack_from("<H", pc, bg + 0x10)[0]
    primero, n_obj = struct.unpack_from("<HH", pc, bg + 0x18)
    geometria = [[bg + o for o in struct.unpack_from("<I4xI", pc, bg + 0x100*i + 0x20) if o] for i in range(n_nodos)]
    inicios = sorted({o for g in geometria for o in g}) + [fin]
    siguiente = dict(zip(inicios, inicios[1:]))
    salida = []
    for i in range(primero, min(primero + n_obj, n_nodos)):
        modo, vel, z0, z1 = struct.unpack_from("<I3f", pc, parametros + 0x100*(i - primero) + 0xB0)
        if not vel > 0 or z0 == z1 or not geometria[i]:
            continue
        salida.append(Movil(i, [(o, siguiente[o]) for o in geometria[i]],
                            struct.unpack_from("<3f", pc, bg + 0x100*i + 0x80), vel, z0, z1, modo == 1))
    return salida


def separar_atlas(moviles, animaciones, imagenes, clamps, tccs):
    """Cambia en los móviles cada textura de atlas animado (tipo 4) por una textura fija por celda."""
    registros = {reg: struct.unpack_from("<BBH", reg, 0x28) for tipo, reg in animaciones.values() if tipo == 4}
    for movil in moviles:
        for fase, grupos in enumerate(movil.fases):
            nuevos = {}
            for (clave, *estado), tris in grupos.items():
                reg = clave[-1][1] if isinstance(clave[-1], tuple) and clave[-1][0] == "anim" else None
                cols, filas, paso = registros.get(reg, (0, 0, 0))
                n = cols*filas
                if not paso or not 1 < n <= 16 or movil.celdas not in (0, n):
                    nuevos[(clave, *estado)] = tris
                    continue
                movil.celdas, movil.paso = n, paso
                im = imagenes[clave]
                for c in range(n):
                    de_celda = (*clave[:-1], ("celda", reg, c))
                    y, x = divmod(c, cols)
                    imagenes[de_celda] = Image.fromarray(
                        np.roll(np.asarray(im), (-y*(im.height//filas), -x*(im.width//cols)), axis=(0, 1)))
                    clamps[de_celda], tccs[de_celda] = clamps[clave], tccs[clave]
                    nuevos[(de_celda, *estado)] = tris
            movil.fases[fase] = nuevos


def celda_de(clave):
    """Celda del atlas de una clave de textura de `separar_atlas`, o None."""
    return clave[-1][2] if isinstance(clave[-1], tuple) and clave[-1][0] == "celda" else None


def _codificar(ordenes):
    """Órdenes de Gtm1Builder.build() en bytes: en bruto o (juego, [chunks])."""
    return b"".join(o if isinstance(o, bytes) else struct.pack("<BH", 0x2C, o[0])
                    + b"".join(struct.pack("<BH", 0x05, c) for c in o[1]) for o in ordenes)


def programa(k, fijas, por_celda):
    """Programa del móvil k: trasladar según sus registros, dibujar lo fijo y la celda que toque."""
    p = struct.pack("<BH", 0x45, CELDAS*k) + _codificar(fijas)
    if por_celda:
        casos = [_codificar(o) for o in por_celda]
        n = len(casos)
        # 0x4D registro, n, saltos relativos a su propia entrada; cada caso acaba en un salto 0x09 al final.
        inicios = [2*n + 3 + sum(len(c) + 3 for c in casos[:i]) for i in range(n + 1)]
        p += struct.pack("<BHB", 0x4D, CELDAS*k + 3, n) + b"".join(struct.pack("<h", a - 2*i) for i, a in enumerate(inicios[:n]))
        p += struct.pack("<Bh", 0x09, inicios[n] - 2*n - 1)
        for c, fin in zip(casos, inicios[1:]):
            p += c + struct.pack("<Bh", 0x09, inicios[n] - fin + 2)
    return p


def _script(movil, celda, auxiliar):
    """Script de dibujo: traslación en los registros `celda`…`celda + 2` y celda del atlas en el siguiente."""
    entero = lambda v: struct.pack("<Bi", 0x11, v)     # noqa: E731
    real = lambda v: struct.pack("<Bf", 0x11, v)       # noqa: E731
    leer = lambda c: struct.pack("<BH", 0x12, c)       # noqa: E731
    guardar = lambda c: struct.pack("<BH", 0x14, c)    # noqa: E731
    vueltas = movil.velocidad / (60 * 1024) * (2 if movil.triangular else 1)
    # auxiliar = ((time/16 + inicial) % periodo) · fase por fotograma, en 0..1 (0..2 si es triangular)
    c = (leer(0x8000) + entero(MS_POR_PASO) + b"\x33" + entero(FASE_INICIAL) + b"\x30"
         + entero(movil.periodo) + b"\x34\x3c" + real(vueltas) + b"\x82" + guardar(auxiliar))
    if movil.triangular:
        vuelta = real(2.) + leer(auxiliar) + b"\x81" + guardar(auxiliar)
        c += leer(auxiliar) + real(1.) + b"\x87\x26" + struct.pack("<h", len(vuelta)) + vuelta
    c += real(movil.fin - movil.inicio) + leer(auxiliar) + b"\x82" + real(movil.inicio) + b"\x80" + guardar(auxiliar)
    for k, v in enumerate(movil.eje):
        c += leer(auxiliar) + real(v) + b"\x82" + guardar(celda + k)
    if movil.celdas:
        c += (leer(0x8000) + entero(MS_POR_PASO) + b"\x33\x3c" + real(movil.paso / 32768) + b"\x82\x8c"
              + entero(movil.celdas) + b"\x34" + guardar(celda + 3))
    return c + b"\x23\x00"


def envolver(gtm, moviles):
    """MDLS del GTM1 de la escena, cuyos últimos nodos son los móviles, en orden, con sus scripts."""
    from marco_strada import mdls
    out = bytearray(mdls(gtm))
    modelos = struct.unpack_from("<H", out, 0x16)[0]
    registros = struct.unpack_from("<I", out, 0x38)[0]
    for i in range(modelos):
        struct.pack_into("<3i", out, registros + 0x28*i + 0x1C, -1, -1, -1)
    tabla = len(out)
    out += struct.pack("<IHH", tabla + 8, 1, 0) + b"time\0\0\0\0"
    codigo = len(out)
    auxiliar = CELDAS*len(moviles)
    for k, movil in enumerate(moviles):
        struct.pack_into("<i", out, registros + 0x28*(modelos - len(moviles) + k) + 0x24, len(out) - codigo)
        out += _script(movil, CELDAS*k, auxiliar)
    out += b"\0" * (-len(out) % 16)
    struct.pack_into("<I", out, 0x10, len(out))
    struct.pack_into("<3H", out, 0x20, auxiliar + 1, 0, 1)
    struct.pack_into("<I", out, 0x4C, tabla)
    struct.pack_into("<I", out, 0x5C, codigo)
    return bytes(out)


def reflejos_como_gtm1(env):
    """En un MDLS, Env0 +0x30/+0x34 pesan los reflejos de entorno del escenario; en un GTM1 el peso es 1."""
    struct.pack_into("<2f", env, 0x30, 0., 1.)
