"""Amortiguador de serie de SLUS_209.67 y aproximación para GT4R 0.2.2 PAL."""
from functools import lru_cache
from math import pi, sqrt
from struct import unpack_from

import numpy as np


def escala_enthusia(v, eje):
    """Escala de fuerza en N, antes del factor de compresión o extensión."""
    # 1885D0, 109448 y 113DF8. El término aerodinámico entra sin dividir entre dos.
    kg = unpack_from("<f", v)[0]
    trasero = unpack_from("<f", v, 0x20)[0]
    carga = unpack_from("<f", v, 0x30)[0]
    hz = unpack_from("<f", v, 0x64 + 24 * eje)[0]
    parte = trasero if eje else 1 - trasero
    masa = (kg + 70) * parte / 2
    k = (2 * pi * (hz if hz > 0 else 1.4)) ** 2 * (masa + carga * parte)
    # +30 de la suspensión = 2 sqrt((k / 9806,65) m / 2 / 9806,65).
    return sqrt(2 * k * masa) * 9.80665


def fuerza(velocidad, extension):
    """Magnitud de 1147C0 dividida por escala, a velocidad filtrada absoluta (m/s)."""
    u = np.asarray(velocidad)
    # Interpolación VU entre (0,1; 0,1) y (0,05; 0,6) y segundo tramo hacia (0,6; 0,6).
    x, y = (0.08, 0.30) if extension else (0.095, 0.15)
    curva = np.where(u < x, u * y / x, y + (u - x) * (0.6 - y) / (0.6 - x))
    return curva * (0.1 * np.minimum(1, u / 0.07) ** 2 if extension else 0.06)


def curva_pal(u, v1, f1, v2, f2):
    """convert.cpp y rules_body.cpp, para dos puntos admisibles en m/s y N."""
    d = f1 * v2 - f2 * v1
    r = f1 * f2 * (f2 - f1) / d
    t = ((f1**2 * v2 - f2**2 * v1) / (2 * d)) ** 2 / r

    def raiz(x):
        return np.sqrt(r) * (np.sqrt(x + t) - np.sqrt(t))

    f = raiz(np.minimum(u, 1))
    return np.where(u < 0.08, 0.1 * f + 0.9 * raiz(0.08) * (u / 0.08)**2, f)


@lru_cache(maxsize=256)
def ajustar(factor, relacion, extension):
    """Busca dos puntos enteros que minimicen el error cuadrático en 0,01…1 m/s."""
    if not 0 < relacion <= 255 or not 0 < factor < np.inf:
        raise ValueError(f"Escala o relación de amortiguador inválidas: {factor}, {relacion}")
    u = np.arange(1, 101) / 100
    objetivo = factor * fuerza(u, extension)
    # Explorar velocidades de anclaje y fuerzas próximas a las originales. No
    # imponer el codo de Enthusia: el ajuste de raíz puede anularse por completo.
    a, b, i, j = (x.ravel() for x in np.meshgrid(
        np.unique(np.maximum(1, np.rint(relacion * np.array([.08, .15, .25, .35])))),
        np.unique(np.maximum(2, np.rint(relacion * np.array([.5, .7, .85, 1.])))),
        np.arange(-3, 4), np.arange(-3, 4)))
    c = np.rint(factor * fuerza(a / relacion, extension) / 49) + i
    d = np.rint(factor * fuerza(b / relacion, extension) / 49) + j
    # Desigualdades estrictas para evitar las fronteras de redondeo del EE.
    ok = (a < b) & (c > 0) & (c < d) & (d <= 255) & (c*b > d*a) & (c*c*b < d*d*a)
    if not ok.any():
        raise ValueError(f"Sin curva PAL válida: {factor}, {relacion}, {extension}")
    a, b, c, d = (x[ok, None] for x in (a, b, c, d))
    pred = curva_pal(u, a / relacion, c * 49, b / relacion, d * 49)
    n = np.argmin(np.sum((pred - objetivo)**2, axis=1))
    return tuple(int(x[n, 0]) for x in (a, c, b, d))


def escala_gt4(masa, k):
    """Conservar F/(2 sqrt(k m)) a igual velocidad de rueda.

    El cociente entre amortiguaciones críticas cancela el sqrt(k m) de
    Enthusia. Aquí se usan masa suspendida y muelle ya cuantizado de GT4.
    """
    return sqrt(2 * k * masa) * 9.80665


def amortiguadores(su, masas, muelles):
    """Bytes 40…63 de la fila de serie. Las piezas de taller conservan sus curvas."""
    fila = bytearray(36)
    for eje in range(2):
        relacion = su[0x3A + eje]
        factor = escala_gt4(masas[eje], 980 * muelles[eje] * (relacion / 100))
        for fase in range(2):
            a, c, b, d = ajustar(factor, relacion, bool(fase))
            i = eje + 4 * fase
            fila[i], fila[i + 2] = a, b
            base = 8 + 14 * eje + 7 * fase
            fila[base:base + 7] = bytes([1, c, c, 1, d, d, 1])
    return bytes(fila)
