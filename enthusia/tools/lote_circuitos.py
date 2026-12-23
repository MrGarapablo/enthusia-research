"""Exporta de una vez los circuitos cerrados de Enthusia a un solo mod `enth_tracks`, con su nombre y etiqueta.

Quedan fuera los trazados punto a punto (132–151 y 182: la versión oficial de GT4R no acaba la carrera en su meta; con
`--abiertos` se añaden), Nürburgring y los Tsukuba de día (ya están en GT4), la 184 (sin escenario) y 185–191, copias con menos detalle de 119, 125, 129, 130, 170, 176 y 180.
Los nombres salen de la lista de Nenkai (EnthusiaVolumeFS); entrada = índice ELF + 112.
"""
import argparse
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")   # un hilo por proceso: el paralelismo es por circuito

# entrada directa: (etiqueta, nombre, entrada inversa o None)
CIRCUITOS = {
    113: ("autumn_hill", "Autumn Hill", 164),
    114: ("autumn_mountain", "Autumn Mountain", 165),
    115: ("victoria_garden", "Victoria Garden", 166),
    116: ("victoria_road", "Victoria Road", 167),
    117: ("route_seine", "Route de la Seine", 168),
    118: ("burgenschlucht", "Burgenschlucht", 169),
    119: ("wintertraum", "Wintertraum", 170),
    120: ("marco_night", "Marco Strada Night Wet", 171),
    121: ("marco_day", "Marco Strada", 172),
    123: ("tsukuba_night", "Tsukuba Circuit Night", 174),
    126: ("pacific_gateway", "Pacific Gateway", 177),
    127: ("lowenseering", "Löwenseering", 178),
    128: ("rev_city", "Rev City", 179),
    129: ("speediapolis", "Speediapolis Ring", None),
    130: ("mystic_caveway", "Mystic Caveway", 180),
    131: ("edge_road", "Edge of the Road", 181),
    152: ("cosmic_eggway", "Cosmic Eggway", None),
    153: ("cosmic_winding", "Cosmic Winding", 183),
    154: ("wild_west", "Wild West Enduro", None),
}
YA_EN_GT4 = {   # no se exportan salvo que se pidan con --entradas
    122: ("tsukuba_cloudy", "Tsukuba Circuit Cloudy", 173),
    124: ("tsukuba_wet", "Tsukuba Circuit Wet", 175),
    125: ("nordschleife", "Nürburgring Nordschleife", 176),
}
ABIERTOS = {
    132: ("dragon_up", "Dragon Range Uphill"), 182: ("dragon_down", "Dragon Range Downhill"),
    133: ("airport_square", "Airport Square"), 134: ("ocean_bridge", "Ocean Bridge"),
    135: ("ocean_bridge_wet", "Ocean Bridge Wet"),
    **{136 + k: (f"mirage_{k + 1:02d}", f"Mirage Crossing {k + 1}") for k in range(16)},
}


def lista(abiertos=False, repetidos=False):
    """{entrada: (etiqueta, nombre)} de todo lo que se exporta."""
    salida = {}
    for entrada, (etiqueta, nombre, inversa) in (CIRCUITOS | (YA_EN_GT4 if repetidos else {})).items():
        salida[entrada] = f"enth_{etiqueta}", nombre
        if inversa:
            salida[inversa] = f"enth_{etiqueta}_r", f"{nombre} Reverse"
    if abiertos:
        salida |= {e: (f"enth_{etiqueta}", nombre) for e, (etiqueta, nombre) in ABIERTOS.items()}
    return dict(sorted(salida.items()))


def exportar(iso, plantilla, tmp, entrada, etiqueta, nombre, icerace=None):
    from autumn_hill import generar
    with open(tmp / f"{etiqueta}.log", "w", encoding="utf-8") as log:
        sys.stdout = log
        try:
            generar(iso, plantilla, tmp / etiqueta, entrada=entrada, etiqueta=etiqueta, nombre=nombre,
                    indice_elf=entrada - 112, icerace=icerace)
        finally:
            sys.stdout = sys.__stdout__
    return tmp / etiqueta


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("iso", type=Path, help="Disco NTSC de Enthusia")
    parser.add_argument("plantilla", type=Path, help="Circuito de GT4 que sirve de plantilla (crs/route5)")
    parser.add_argument("mods", type=Path, help="Carpeta de salida, donde se crea enth_tracks")
    parser.add_argument("--entradas", type=int, nargs="+", help="Solo estas entradas")
    parser.add_argument("--abiertos", action="store_true", help="Incluir los trazados punto a punto")
    parser.add_argument("--pilotos-icerace", type=Path, dest="icerace",
                        help="crs/icerace.ad extraído de tu GT4 (nieve, tierra y Marco Strada mojado)")
    parser.add_argument("--procesos", type=int, default=4)
    args = parser.parse_args()
    circuitos = lista(args.abiertos or bool(args.entradas), bool(args.entradas))
    if args.entradas:
        if ajenas := set(args.entradas) - set(circuitos):
            parser.error(f"Entradas no exportables: {sorted(ajenas)}")
        circuitos = {e: circuitos[e] for e in args.entradas}
    if (args.mods / "enth_tracks").exists():
        parser.error(f"Ya existe {args.mods / 'enth_tracks'}")
    from agrupar_mods import agregar
    args.mods.mkdir(parents=True, exist_ok=True)
    fallos, paquetes = [], []
    with TemporaryDirectory(dir=args.mods) as tmp, ProcessPoolExecutor(args.procesos) as grupo:
        tareas = {e: grupo.submit(exportar, args.iso, args.plantilla, Path(tmp), e, *c, args.icerace) for e, c in circuitos.items()}
        for entrada, tarea in tareas.items():
            try:
                paquetes.append(tarea.result())
                print(f"{entrada} {circuitos[entrada][1]}", flush=True)
            except Exception as error:   # noqa: BLE001 — un circuito malo no para el lote
                fallos.append(entrada)
                print(f"FALLA {entrada} {circuitos[entrada][1]}: {error!r}", flush=True)
        if paquetes:
            agregar(args.mods.resolve(), paquetes, "enth_tracks")
    print(f"{len(paquetes)} circuitos, {len(fallos)} fallos")
    return bool(fallos)


if __name__ == "__main__":
    sys.exit(main())
