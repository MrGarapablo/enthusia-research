"""Comprueba las curvas de serie de las 211 fichas de Enthusia contra GT4 PAL."""
import argparse
from pathlib import Path
import struct

import numpy as np

from amortiguadores import curva_pal, escala_enthusia, escala_gt4, fuerza
from packs_enthusia import (Enthusia, catalogo_gt4, datos_enthusia, elegir_donante,
                            entradas_a_lista, ficha, shashu_info)
from suspension_enthusia import bloque, suspensiones_disco
from gt4r.comun.tools.suspension_gt4r import diagnostico


def comprobar(v, fila):
    kg = struct.unpack_from("<f", v)[0]
    reparto = round(100 * (1 - struct.unpack_from("<f", v, 0x20)[0]))
    su = bytearray(fila["su"])
    texto = bloque(v, fila, kg, reparto)
    escritos = set()
    seccion = ""
    for linea in texto.splitlines():
        if linea.startswith("["):
            seccion = linea
        elif linea and seccion.startswith("[raw.SUSPENSION"):
            clave, valor = linea.split("=")
            i = int(clave, 16)
            if seccion == "[raw.SUSPENSION.all]" and i not in (0x36, 0x39):
                raise ValueError(f"Se altera una mejora: {clave}")
            su[i] = int(valor)
            escritos.add(i)
    if not escritos.issuperset(range(0x40, 0x64)):
        raise ValueError("Curvas incompletas")
    u = np.arange(1, 1001) / 1000
    for eje, datos in enumerate(diagnostico(su, kg, reparto)):
        for fase, nombre in enumerate(("compresion", "extension")):
            (a, c), (b, d) = datos[nombre + "_m_s_n"]
            if not (0 < a < b and 0 < c < d and c*b > d*a and c*c*b < d*d*a):
                raise ValueError(f"Curva inválida: {eje}, {nombre}, {a}, {c}, {b}, {d}")
            original = escala_enthusia(v, eje) * fuerza(u, fase)
            objetivo = escala_gt4(datos["masa_suspendida_kg"], datos["k_n_m"]) * fuerza(u, fase)
            real = curva_pal(u, a, c, b, d)
            delta = real - objetivo
            yield (np.linalg.norm(delta) / np.linalg.norm(objetivo), abs(delta[69] / objetivo[69]),
                   np.linalg.norm(real - original) / np.linalg.norm(original))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for clave in ("enthusia", "gt4", "gt4tool"):
        parser.add_argument(clave, type=Path)
    args = parser.parse_args()
    # Referencia de 1147C0 con S+30 = 1 y ajuste neutro (D·1000·g²).
    u = np.array([.02, .07, .08, .095, .1, .3, .7, 1.])
    for extension, referencia in enumerate((
        [182.218, 637.761, 728.870, 865.533, 891.242, 1919.599, 3976.311, 5518.846],
        [58.880, 2524.472, 2885.111, 2968.335, 2996.076, 4105.734, 6325.050, 7989.538],
    )):
        np.testing.assert_allclose(fuerza(u, extension) * 1000 * 9.80665**2, referencia, atol=.005)
    disco = Enthusia(str(args.enthusia))
    sh = shashu_info(disco)
    cat = catalogo_gt4(args.gt4tool, args.gt4)
    candidatos = {c["label"]: c for c in cat}
    filas = suspensiones_disco(args.gt4tool, args.gt4)
    errores = []
    for eid, _, marca, nombre, anio, _, _, donor in entradas_a_lista(args.enthusia, disco, range(312, 523)):
        v = ficha(disco.read(eid))
        info = sh[eid]
        coche = datos_enthusia(v, f"{marca} {nombre}", anio=info["anio"] or anio,
                               descapotable=info["descapotable"], competicion=info["competicion"])
        if not donor or (candidatos[donor]["descapotable"] and not coche["descapotable"]):
            donor = elegir_donante(coche, cat)[0]["label"]
        errores.extend(comprobar(v, filas[donor]))
    print(f"{len(errores)} curvas; error relativo (%) normalizado global, normalizado a 0,07 m/s "
          "y de fuerza original (mediana, P95, máximo):")
    print(np.round(np.percentile(errores, [50, 95, 100], axis=0) * 100, 2))
    if len(errores) != 211 * 4 or not np.isfinite(errores).all():
        raise ValueError("Catálogo incompleto o error de ajuste no finito")
    # Regresión del catálogo PAL: máximo medido del 4,94 % en la norma global.
    if max(fila[0] for fila in errores) > 0.05:
        raise ValueError("El error normalizado global supera el 5 % en alguna curva")


if __name__ == "__main__":
    main()
