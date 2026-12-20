#!/usr/bin/env python3
"""Muelles de serie de los coches de Enthusia en GT4R, a partir de la frecuencia natural de su ficha.

`carvdp` +0x64 y +0x7C son la frecuencia natural del muelle delantero y trasero en Hz (64 coches comparados con su
equivalente de GT4 PAL: mediana GT4/Enthusia 1,01 delante y 1,02 detrás; ver `memoria/enthusia/suspension.md`).
GT4R escala los muelles del donante por la carga de cada eje y luego aplica `[raw.SUSPENSION]` a la fila de serie;
aquí se calcula el byte de muelle (0,1 kgf/mm) que da esa frecuencia con la relación de movimiento (+0x3A/+0x3B) y
la masa no suspendida (+0x64/+0x65) del donante, con el mismo modelo lineal que `suspension_gt4r.diagnostico`.

    python -B enthusia/tools/suspension_enthusia.py "Enthusia PR.iso" "Gran Turismo 4.iso" gt4tool --coches 412:r34_gtr_rtune_99
"""
import argparse
import struct
import subprocess
import sys
from math import pi
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
if __package__:
    from .amortiguadores import amortiguadores
else:
    from amortiguadores import amortiguadores
from gt4r.comun.tools.suspension_gt4r import masas_por_rueda, muelle_serie  # noqa: E402

FRECUENCIAS = (0x64, 0x7C)  # Hz, delante y detrás
FRENO_TRASERO = 0.85  # fracción del freno trasero del donante escalado (prueba del usuario, 2026-12-16)


def suspensiones_disco(gt4tool, iso):
    """Filas de serie de cada coche de GT4: etiqueta -> {"su": SUSPENSION, "fr": BRAKE, "kg": masa de CHASSIS}."""
    def tabla(nombre):
        filas = {}
        salida = subprocess.check_output([str(gt4tool), "db", str(iso), nombre, "20000"]).decode(errors="replace")
        for linea in salida.splitlines():
            campos = linea.split(None, 2)
            if len(campos) == 3 and campos[0].isdigit():
                filas[int(campos[0])] = (campos[1], bytes.fromhex(campos[2]))
        return filas

    coches, equipos = tabla("GENERIC_CAR"), tabla("DEFAULT_PARTS")
    suspensiones, frenos, chasis, lsd = tabla("SUSPENSION"), tabla("BRAKE"), tabla("CHASSIS"), tabla("LSD")
    transmisiones, modificaciones = tabla("DRIVETRAIN"), tabla("RACINGMODIFY")
    resultado = {}
    for nombre, coche in coches.values():
        equipo = equipos.get(struct.unpack_from("<I", coche)[0])
        if not equipo:
            continue
        refs = {tipo: ref for ref, tipo in struct.iter_unpack("<II", equipo[1])}
        if refs.get(3) in suspensiones and refs.get(1) in frenos and refs.get(6) in chasis:
            resultado[nombre] = {"su": suspensiones[refs[3]][1], "fr": frenos[refs[1]][1], "ch": chasis[refs[6]][1],
                                 "lsd": lsd[refs[24]][1] if refs.get(24) in lsd else None,
                                 "dt": transmisiones[refs[10]][1] if refs.get(10) in transmisiones else None,
                                 "rm": modificaciones[refs[7]][1] if refs.get(7) in modificaciones else None,
                                 "kg": struct.unpack_from("<H", chasis[refs[6]][1], 6)[0]}
    return resultado


def frecuencias(v):
    return [struct.unpack_from("<f", v, o)[0] for o in FRECUENCIAS]


def muelles(v, su, kg, reparto):
    """Bytes de muelle (delante, detrás) que dan en GT4R la frecuencia de Enthusia con la fila `su` del donante."""
    resultado = []
    for eje, (hz, masa) in enumerate(zip(frecuencias(v), masas_por_rueda(su, kg, reparto))):
        relacion = su[0x3A + eje] / 100
        k = masa * (2 * pi * hz) ** 2  # N/m en la rueda
        resultado.append(max(1, min(255, round(k / (980 * relacion)))))
    return resultado


def barras(v):
    """Estabilizadoras (delante, detrás) en la escala de GT4 a partir de carvdp +0x68/+0x80.

    Recta ajustada con las parejas de calle de GT4 PAL (error mediano ~12); ver memoria/enthusia/suspension.md.
    """
    return [max(1, min(255, round(a * struct.unpack_from("<f", v, o)[0] + b)))
            for o, a, b in ((0x68, 14.5, 99.5), (0x80, 15.3, 83.2))]


def chasis(v, ch):
    """Agarre por eje (CHASSIS +0x0E/+0x10, milésimas) y término de altura del centro de gravedad (+0x1E, mm).

    carvdp +0x2C es el agarre del neumático (0,8-1,2 en calle, 1,6 en competición) y +0x28 la altura del centro de
    gravedad en metros; rectas ajustadas con las parejas de calle de GT4 PAL (memoria/enthusia/suspension.md). En
    competición (+0x2C >= 1,5) GT4 da el agarre con el compuesto: se conserva el del donante. Devuelve None si no aplica.
    """
    agarre, cg = struct.unpack_from("<f", v, 0x2C)[0], struct.unpack_from("<f", v, 0x28)[0]
    if agarre >= 1.5:
        return None
    objetivo = 286.1 * agarre + 673.4
    d, t = (struct.unpack_from("<H", ch, o)[0] for o in (0x0E, 0x10))
    escala = objetivo / max(1, (d + t) / 2)  # conserva el reparto delantero/trasero del donante
    return round(d * escala), round(t * escala), max(1, min(255, round(174.1 * cg + 4.9)))


# Nivel de autoblocante de Enthusia -> LSD de serie habitual de GT4 (tipo, precarga, aceleración, retención).
# Contraste con 64 parejas: 0 -> abierto en 20/27, 2 -> 5/20/10 o 3/18/8 en 16/22, 3 -> 7/30/15 en 9/16, 4 -> 10/40/20
# en 5/6; 1 reparte entre viscoso (118) y 5/20/10.
LSD_NIVEL = {0: (110, 0, 0, 0), 1: (118, 50, 80, 0), 2: (104, 5, 20, 10), 3: (109, 7, 30, 15), 4: (109, 10, 40, 20)}


def diferencial(v):
    """Autoblocantes de Enthusia: {"d" o "t": nivel 0-4} de los ejes motrices, tipo de central y reparto trasero.

    carvdp +0x24 tracción (0 FR, 1 FF, 2 MR, 3 RR, 4 4WD); +0x194 nivel del eje motriz (el delantero en 4WD);
    +0x1A0 nivel del trasero en 4WD; +0x1AC central (1 viscoso, 5 activo: ATTESA, ACD, WRC); +0x1B4 fracción del par
    detrás en 4WD (0,5 casi siempre, 0,73 en el EB110).
    """
    i = lambda o: struct.unpack_from("<i", v, o)[0]
    traccion = i(0x24)
    if traccion == 4:
        return {"d": i(0x194), "t": i(0x1A0), "central": i(0x1AC), "trasero": struct.unpack_from("<f", v, 0x1B4)[0]}
    return {("d" if traccion == 1 else "t"): i(0x194)}


def sistema_4wd(v, marca=""):
    """Sistema 4WD de GT4 (DRIVETRAIN +0x11) para la central de Enthusia (+0x1AC), o None si no es 4WD.

    GT4: 1 viscoso (Legacy, Celica GT-Four, Evo GSR), 2 central regulable (Impreza, WRC, la mayoría), 3 ATTESA (los
    35 GT-R, R35 Concept incluido), 4 ACD (Evo VII GT-A/RS, Airtrek). Enthusia: 1 viscoso o pasivo, 2 Torsen (Audi,
    Pajero Evo), 5 activo (GT-R, Stagea, Evo, WRC).
    """
    if struct.unpack_from("<i", v, 0x24)[0] != 4:
        return None
    central = struct.unpack_from("<i", v, 0x1AC)[0]
    if central == 5:
        return {"nissan": 3, "nismo": 3, "mitsubishi": 4}.get(marca.lower(), 2)
    return {1: 1, 2: 2}.get(central, 2)


def aviso_lsd(v, donante):
    """Texto de aviso si el LSD de serie del donante no es el que corresponde al nivel de Enthusia (None si encaja)."""
    fila = donante.get("lsd")
    if not fila:
        return None
    avisos = []
    for eje, base in (("d", 0x03), ("t", 0x0F)):
        nivel = diferencial(v).get(eje)
        if nivel is None or nivel not in LSD_NIVEL:
            continue
        actual = (fila[base], fila[base + 3], fila[base + 7], fila[base + 11])
        if actual != LSD_NIVEL[nivel]:
            avisos.append(f"{eje}: Enthusia nivel {nivel} {LSD_NIVEL[nivel]}, donante {actual}")
    return "; ".join(avisos) or None


def bloque_lsd(v):
    """`[raw.LSD.all]` (mejoras, respetando límites 5..60) y `[raw.LSD]` (serie exacta de Enthusia)."""
    dif = diferencial(v)
    lineas = []
    ajustes = []
    for eje, base in (("d", 0x03), ("t", 0x0F)):
        nivel = dif.get(eje)
        if nivel in (2, 3, 4):
            _, ini, acel, ret = LSD_NIVEL[nivel]
            ajustes += [
                f"0x{base + 3:02X} = {max(5, min(60, ini))}",
                f"0x{base + 7:02X} = {max(5, min(60, acel))}",
                f"0x{base + 11:02X} = {max(5, min(60, ret))}",
            ]
    if ajustes:
        lineas += ["[raw.LSD.all]"] + ajustes
    lineas.append("[raw.LSD]")
    for eje, base in (("d", 0x03), ("t", 0x0F)):
        nivel = dif.get(eje)
        if nivel is not None and nivel in LSD_NIVEL:
            tipo, ini, acel, ret = LSD_NIVEL[nivel]
        else:
            tipo, ini, acel, ret = 102, 0, 0, 0
        lineas.append(f"0x{base:02X} = {tipo}")
        for i in range(3):
            lineas.append(f"0x{base + 1 + i:02X} = {ini}")
        for i in range(4):
            lineas.append(f"0x{base + 4 + i:02X} = {acel}")
        for i in range(4):
            lineas.append(f"0x{base + 8 + i:02X} = {ret}")
    return "\n".join(lineas)


def bloque(v, donante, kg, reparto, freno_trasero=FRENO_TRASERO, marca=""):
    """`[raw.SUSPENSION]` (muelles, amortiguadores y barras) y `[raw.BRAKE]` (freno trasero del donante escalado
    por masa como hace GT4R y reducido por `freno_trasero`, como aconseja la guía de TeaKanji para PAL).
    Incluye `[raw.SUSPENSION.all]` y `[raw.LSD.all]`/`[raw.LSD]`."""
    su = donante["su"]
    m = muelles(v, su, kg, reparto)
    lineas = []
    # En mejoras de suspensión solo fijamos el valor por defecto para respetar los límites [min, max] de cada pieza.
    lineas += ["[raw.SUSPENSION.all]", f"0x36 = {m[0]}", f"0x39 = {m[1]}"]
    lineas.append("[raw.SUSPENSION]")
    curvas = amortiguadores(su, masas_por_rueda(su, kg, reparto), m)
    lineas.extend(f"0x{i:02X} = {n}" for i, n in enumerate(curvas, 0x40))
    for eje, byte in enumerate(m):
        lineas += [f"0x{0x34 + 3 * eje + i:02X} = {byte}" for i in range(3)]
    for eje, byte in enumerate(barras(v)):
        lineas += [f"0x{0x67 + 4 * eje + i:02X} = {byte}" for i in range(2)]
    trasero = donante["fr"][4] * kg / donante["kg"]
    lineas += ["[raw.BRAKE]", f"0x04 = {max(1, min(255, round(trasero * freno_trasero)))}"]
    # GT4R, si el donante no es 4WD, pone el sistema 4WD más frecuente (2): se escribe el de Enthusia.
    sistema = sistema_4wd(v, marca)
    if sistema is not None and donante.get("dt") and donante["dt"][0x10] != 2:
        lineas += ["[raw.DRIVETRAIN]", f"0x11 = {sistema}"]
    ch = chasis(v, donante["ch"])
    if ch:
        lineas += ["[raw.CHASSIS]", f"0x0E:u16 = {ch[0]}", f"0x10:u16 = {ch[1]}", f"0x1E = {ch[2]}"]
    lineas.append(bloque_lsd(v))
    return "\n".join(lineas)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("enthusia", type=Path)
    p.add_argument("gt4", type=Path)
    p.add_argument("gt4tool", type=Path)
    p.add_argument("--coches", nargs="+", required=True, help="entrada:donante")
    a = p.parse_args()
    from enthusia_bin import Enthusia
    from enthusia_car import ficha  # noqa: F401  (comprueba que la ficha existe)
    disco, filas = Enthusia(str(a.enthusia)), suspensiones_disco(a.gt4tool, a.gt4)
    for par in a.coches:
        entrada, donante = par.split(":")
        d = disco.read(int(entrada))
        secciones = [struct.unpack_from("<II", d, 0x14 + 8 * i) for i in range(5)]
        off = next(o for o, s in secciones if s == 0x1E8)
        v = d[off:off + 0x1E8]
        kg, trasero = struct.unpack_from("<f", v, 0)[0], struct.unpack_from("<f", v, 0x20)[0]
        reparto = round(100 * (1 - trasero))
        su = filas[donante]["su"]
        print(f"{entrada} ({donante}): {frecuencias(v)} Hz, {kg:.0f} kg, {reparto} % delante; "
              f"donante {[muelle_serie(su, e) for e in (0, 1)]} -> {muelles(v, su, kg, reparto)}; barras {barras(v)}")
        print(bloque(v, filas[donante], kg, reparto))
        print("diferencial", diferencial(v), "| aviso LSD:", aviso_lsd(v, filas[donante]))


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    main()
