"""Qué dibuja Enthusia desde cada punto del trazado, como listas de visibilidad Vls0 de GT4.

Los nodos BG06 fijos tienen una lista por celda de 10 m (sección PVC). Los objetos, una ventana de fundido
[a, b, c, d] según su bloque de parámetros (flags en +0x50; SLUS 0x25f250 la carga y 0x25d880 la aplica):
  0x10000   distancia en línea recta a la cámara (+0xA0): niveles de detalle, telones cercanos
  0x200     lo mismo, con dos valores (+0x5C, +0x60)
  0x100000  distancia por el trazado (+0xD0)
  0x80000   lo mismo, con dos valores (+0xC8, +0xCC)
  0x200000  posición de la cámara en la vuelta (+0xE0), siempre en metros del sentido directo: SLUS 0x108d40
            la vuelve del revés en los circuitos inversos
GT4R no funde por distancia: el objeto se dibuja si su opacidad llega a la mitad.
"""
import math
import struct

import numpy as np

from enthusia_bin import reloc_sections

INVERSAS = range(164, 185)   # entrada directa + 51 (o + 50 desde la 130)
PASO = 10.                   # m entre puntos de vista, como las celdas de PVC
SIN_FIN = 0xFFFF


def _opacidad(v, x):
    a, b, c, d = v
    if d == 0:
        return 1.
    if d != SIN_FIN and x >= d:
        return 0.
    if d != SIN_FIN and x > c:
        return (d - x) / (d - c)
    if x >= b:
        return 1.
    return (x - a) / (b - a) if x > a else 0.


def _ventana(pc, p):
    """(tipo, [a, b, c, d]) del bloque de parámetros `p`; tipo 1 = recta, 2 = por la pista, 3 = tramo, 0 = siempre."""
    fl = struct.unpack_from("<I", pc, p + 0x50)[0]

    def par(o):
        x, y = struct.unpack_from("<2f", pc, p + o)
        return (0, 0, x, y) if x <= y else (y, x, SIN_FIN, SIN_FIN)
    if fl & 0x10000:
        tipo, v = 1, struct.unpack_from("<4f", pc, p + 0xA0)
    elif fl & 0x200:
        tipo, v = 1, par(0x5C)
    elif fl & 0x100000:
        tipo, v = 2, struct.unpack_from("<4f", pc, p + 0xD0)
    elif fl & 0x80000:
        tipo, v = 2, par(0xC8)
    elif fl & 0x200000:
        tipo, v = 3, struct.unpack_from("<4f", pc, p + 0xE0)
    else:
        return 0, (0, 0, 0, 0)
    return tipo, v


def _ordenada(v):
    """Como 0x25f218: enteros, sin negativos y crecientes."""
    res, previo = [], 0
    for x in v:
        previo = max(previo, int(x))
        res.append(previo)
    return res


class Visibilidad:
    """Nodos BG06 que Enthusia dibuja con la cámara en cada punto de vista del eje."""

    def __init__(self, datos, entrada, eje_m, largo, cerrado=True):
        secciones = reloc_sections(datos)
        a, n = secciones[0]
        pc = datos[a:a + n]
        bg, fin = struct.unpack_from("<II", pc, 4)
        n_nodos = struct.unpack_from("<H", pc, bg + 0x10)[0]
        f0, n_obj = struct.unpack_from("<HH", pc, bg + 0x18)
        f0 = f0 if n_obj else n_nodos
        nodos = [(i, *struct.unpack_from("<I4xI", pc, bg + 0x100*i + 0x20)) for i in range(n_nodos)]
        self._inicios = sorted({(bg + o, i) for i, oa, ob in nodos for o in (oa, ob) if o})
        self._claves = np.array([o for o, _i in self._inicios])
        eje_m = np.asarray(eje_m)
        cuantos = max(2, round(largo / PASO))
        s = (np.arange(cuantos) + .5) * largo / cuantos
        m = np.vstack([eje_m, [largo, *eje_m[0, 1:]]]) if cerrado and eje_m[-1, 0] < largo else eje_m
        # La cámara persigue al coche a unos 1,5 m de la calzada.
        self.puntos = np.column_stack([np.interp(s, m[:, 0], m[:, k]) for k in (1, 5, 2)]) + (0, 1.5, 0)
        self.vis = np.ones((cuantos, n_nodos), bool)
        # Nodos fijos: PVC. Sin tabla se ven siempre.
        a, n = secciones[5]
        pvc = datos[a:a + n]
        if pvc[:4] == b"PVC\0":
            celdas, _largo, paso = struct.unpack_from("<I2f", pvc, 0x10)
            if celdas and 1 <= paso <= 100 and 32 + 4*celdas <= n:
                listas = []
                for o in struct.unpack_from(f"<{celdas}I", pvc, 32):
                    c = struct.unpack_from("<h", pvc, o)[0] if o else 0
                    listas.append([x & 0x7FF for x in struct.unpack_from(f"<{c}H", pvc, o + 2)])
                self.vis[:, :f0] = False
                for k, x in enumerate(s):
                    # La vecina de cada lado: GT4R cambia de lista en el punto medio, no al cruzar la celda.
                    j = int(x / paso)
                    for q in (j - 1, j, j + 1):
                        q = q % celdas if cerrado else min(max(q, 0), celdas - 1)
                        self.vis[k, [i for i in listas[q] if i < f0]] = True
        p0 = struct.unpack_from("<I", pc, 0x10)[0]
        for i in range(f0, min(f0 + n_obj, n_nodos)):
            tipo, v = _ventana(pc, p0 + 0x100*(i - f0))
            if not tipo:
                continue
            centro = np.array(struct.unpack_from("<3f", pc, bg + 0x100*i + 0x90))
            if tipo == 3 and entrada in INVERSAS:
                total = 2*largo if largo < v[3] else largo
                v = [total - x for x in reversed(v)]
            v = _ordenada(v)
            if tipo == 1:
                x = np.linalg.norm(self.puntos - centro, axis=1)
            elif tipo == 2:
                s0 = eje_m[((eje_m[:, [1, 2]] - centro[[0, 2]])**2).sum(1).argmin(), 0]
                x = np.abs(s - s0)
                x = np.minimum(x, largo - x) if cerrado else x
            else:
                x = np.where(s < v[3] - largo, s + largo, s)
            self.vis[:, i] = [_opacidad(v, y) >= .5 for y in x]

    def nodo(self, offset):
        """Nodo BG06 al que pertenece un paquete, o -1."""
        k = np.searchsorted(self._claves, offset, side="right") - 1
        return self._inicios[k][1] if k >= 0 else -1

    def vls0(self, orden):
        """Bloque Vls0 de una escena cuyos nodos GTM1 salen de los nodos BG06 `orden` (-1: siempre visible)."""
        orden = np.asarray(orden)
        listas = [np.flatnonzero((orden < 0) | v[orden]) for v in self.vis]
        lo = self.puntos[:, [0, 2]].min(0) - 100
        tam = self.puntos[:, [0, 2]].max(0) + 100 - lo
        nx, nz = (int(min(64, max(1, math.ceil(t / 30)))) for t in tam)
        cab = 0x30
        sal = bytearray(cab + 4*nx*nz)
        # Listas de nodos (compartidas) y puntos de vista.
        sitio, pos_punto = {}, []
        for p, lista in zip(self.puntos, listas):
            crudo = struct.pack(f"<{len(lista) + 1}H", len(lista), *lista)
            if crudo not in sitio:
                sal += bytes(-len(sal) % 4)
                sitio[crudo] = len(sal)
                sal += crudo
            pos_punto.append((sitio[crudo], p))
        sal += bytes(-len(sal) % 4)
        offs = []
        for o, p in pos_punto:
            offs.append(len(sal))
            sal += struct.pack("<I3f", o, *p)
        # Cada celda lleva todos los puntos que pueden ser el más cercano desde algún sitio de ella.
        xz = self.puntos[:, [0, 2]]
        paso = tam / (nx, nz)
        for iz in range(nz):
            for ix in range(nx):
                a = lo + paso*(ix, iz)
                b = a + paso
                cerca = np.linalg.norm(np.maximum(np.maximum(a - xz, xz - b), 0), axis=1)
                lejos = np.linalg.norm(np.maximum(np.abs(xz - a), np.abs(xz - b)), axis=1)
                idx = np.flatnonzero(cerca <= lejos.min() + 10)
                struct.pack_into("<I", sal, cab + 4*(iz*nx + ix), len(sal))
                sal += struct.pack(f"<{len(idx) + 1}I", *(offs[j] for j in idx), 0)
        struct.pack_into("<4s", sal, 0, b"Vls0")
        struct.pack_into("<2HI6f", sal, 0x10, nx, nz, cab, *lo, *tam, *(1 / tam))
        return bytes(sal) + bytes(-len(sal) % 16)
