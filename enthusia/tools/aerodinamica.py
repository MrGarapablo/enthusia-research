#!/usr/bin/env python3
"""Aerodinámica de serie de Enthusia a partir de `carvdp` y del modelo del ejecutable (SLUS_209.67 v1.01).

Rutinas del EE (direcciones virtuales), llamadas en cada paso desde `10B2E0`:

  10BB08  resistencia: F = ½ (1,225 − 0,6 S) · 0,32 · (0,75 · ancho · alto) · |v|²  (ancho V+0x08, alto V+0x0C)
  10BC38  carga:       L = ½ · 1,225 · v² · 0,45 · (V[0x30] · g / 850,694)
          → 850,694 = ½ · 1,225 · 0,45 · (200/3,6)²: V[0x30] son kg de carga a 200 km/h exactos.
  10BCA0  vector de carga (0, −L, ∓L/18): componente horizontal L/18 contra la marcha (L/D = 18).
  10BD08  reparto: detrás L · V[0x20], delante el resto (mismo reparto que la masa estática).
  10B788  rebufo S (máximo entre rivales), 0..1:
          S = (1 − d/(3,6 v))² · clamp(v/83,33, 0, 1) · clamp((cos θ − 0,99)/0,01, 0, 1)
          con d distancia al rival, v rapidez propia (> 8,33 m/s), θ ángulo entre la velocidad y el rival.

    python enthusia/tools/aerodinamica.py "$ISO" [entradas...]
"""
import argparse
import struct
import sys
from math import pi, sqrt
from pathlib import Path

RHO, CD, AREA, CL_K, V_REF, LD = 1.225, 0.32, 0.75, 0.45, 200 / 3.6, 18.0
G = 9.806649208068848


def ficha(d):
    secciones = [struct.unpack_from("<II", d, 0x14 + 8 * i) for i in range(5)]
    off = next((o for o, s in secciones if s == 0x1E8), None)
    return None if off is None else d[off:off + 0x1E8]


def aero(v):
    """Coeficientes de serie: CdA (m²), carga a 200 km/h (kg) y reparto trasero."""
    f = lambda o: struct.unpack_from("<f", v, o)[0]
    ancho, alto, carga, trasero = f(0x08), f(0x0C), f(0x30), f(0x20)
    return {"cd": CD, "area": AREA * ancho * alto, "cda": CD * AREA * ancho * alto,
            "kg_200": carga, "cla": carga * G / (0.5 * RHO * V_REF ** 2), "trasero": trasero}


def resistencia(a, kmh, rebufo=0.0):
    v = kmh / 3.6
    return 0.5 * (RHO - 0.6 * rebufo) * a["cda"] * v * v + carga(a, kmh) * G / LD


def carga(a, kmh):
    """kg de carga aerodinámica a esa velocidad (escala con v²)."""
    return a["kg_200"] * (kmh / 3.6 / V_REF) ** 2


def potencia_max(v):
    """kW máximos de la curva de par (+0xA4: pares rpm, kgf·m)."""
    pares = [(r, t) for r, t in struct.iter_unpack("<ff", v[0xA4:0x164]) if t > 0]
    return max((r * t * G * 2 * pi / 60 / 1000 for r, t in pares), default=0.0)


def punta_aero(a, kw):
    """km/h donde la potencia iguala a la aerodinámica sola (cota superior: sin rodadura ni pérdidas)."""
    lo, hi = 1.0, 800.0
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if resistencia(a, mid) * mid / 3.6 < kw * 1000 else (lo, mid)
    return lo


# GT4 (SCES-51719, bloque estático 0x620CD8 servido por GT4R): densidad = byte +0 / 10 = 1,2; la resistencia suma
# los dos coeficientes de carga por el byte +0x0A por mil (40 = 4 %). Coeficientes = ½ ρ A · byte / 100 (convert.cpp).
RHO_GT4, INDUCIDA_GT4 = 1.2, 0.040


def gt4r(v, rm=None):
    """Aerodinámica de Enthusia en GT4R: (cd, área m², {offset RACINGMODIFY: byte}).

    Área = 0,75 · ancho · alto (la de Enthusia). Carga: bytes por eje tales que ½·1,2·A·b/100·v² iguale la de Enthusia
    (`+0x30` kg a 200 km/h, reparto `+0x20`). Cd: el de Enthusia corregido por densidad y por la diferencia de
    resistencia inducida (Enthusia L/18, GT4 4 % de los coeficientes). `rm`: fila RACINGMODIFY de serie del donante,
    para ensanchar sus límites (+0x0D/+0x0E mín/máx y +0x0F serie delante; +0x10/+0x11/+0x12 detrás).
    """
    a = aero(v)
    q = 0.5 * RHO_GT4 * a["area"]
    total = a["cla"] * 0.5 * RHO / q * 100  # bytes de carga sumando ejes
    bytes_eje = [min(255, round(total * (1 - a["trasero"]))), min(255, round(total * a["trasero"]))]
    real = sum(bytes_eje) / 100 * q  # coeficiente de carga que verá GT4R (N/(m/s)²)
    inducida = a["cla"] * 0.5 * RHO / LD - INDUCIDA_GT4 * real
    cd = (0.5 * RHO * a["cda"] + inducida) / q
    filas = {}
    for base, b in ((0x0D, bytes_eje[0]), (0x10, bytes_eje[1])):
        lo, hi = (rm[base], rm[base + 1]) if rm else (b, b)
        filas[base], filas[base + 1], filas[base + 2] = min(lo, b), max(hi, b), b
    return round(cd, 2), round(a["area"], 3), filas


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("enthusia")
    p.add_argument("entradas", nargs="*", type=int)
    a = p.parse_args()
    from enthusia_bin import Enthusia
    disco = Enthusia(a.enthusia)
    print("entrada  CdA_m2  area_m2  kg@200  kg@300  tras  F@200_N  kW    punta_aero_kmh")
    for e in a.entradas or range(312, 523):
        v = ficha(disco.read(e))
        if v is None:
            continue
        x, kw = aero(v), potencia_max(v)
        print(f"{e:7d}  {x['cda']:.3f}   {x['area']:.3f}    {x['kg_200']:6.0f}  {carga(x, 300):6.0f}  "
              f"{x['trasero']:.2f}  {resistencia(x, 200):7.0f}  {kw:5.0f} {punta_aero(x, kw):6.0f}")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    main()
