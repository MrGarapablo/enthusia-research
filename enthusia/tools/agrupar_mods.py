"""Reúne paquetes de Enthusia en enth_cars y enth_tracks para GT4R."""
import argparse
import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory


def exportar_circuito(generar, iso, plantilla, mods, nombre_pack, **opciones):
    if not nombre_pack or Path(nombre_pack).name != nombre_pack or nombre_pack == "..":
        raise ValueError(f"Etiqueta no válida: {nombre_pack}")
    mods = mods.resolve()
    mods.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=mods.parent) as tmp:
        paquete = Path(tmp) / nombre_pack
        generar(iso, plantilla, paquete, **opciones)
        agregar(mods, [paquete], "enth_tracks")


def agregar(mods, paquetes, grupo):
    destino = mods / grupo
    mods.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=mods.parent) as tmp:
        raiz = Path(tmp) / grupo
        indices = raiz / "packs"
        if destino.exists():
            if destino.is_symlink() or not (destino / "packs").is_dir():
                raise ValueError(f"Destino ajeno al agrupador: {destino}")
            shutil.copytree(destino, raiz)
        indices.mkdir(parents=True, exist_ok=True)
        for pack in paquetes:
            carpeta = indices / pack.name
            carpeta.mkdir()
            rutas = []
            for origen in sorted(pack.rglob("*")):
                if not origen.is_file():
                    continue
                rel = origen.relative_to(pack)
                if rel.parts[0] == "packs":
                    raise ValueError(f"Paquete ya agrupado: {pack}")
                if rel.as_posix() in ("mod.ini", "makers/fuentes_banners.md"):
                    shutil.copy2(origen, carpeta / origen.name)
                    continue
                archivo = raiz / rel
                if archivo.exists():
                    if archivo.read_bytes() != origen.read_bytes():
                        raise ValueError(f"Conflicto en {pack.name}: {rel}")
                else:
                    archivo.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(origen, archivo)
                rutas.append(rel.as_posix())
            (carpeta / "archivos.json").write_text(json.dumps(rutas, indent=2) + "\n", encoding="utf-8")
        titulo = "Coches" if grupo == "enth_cars" else "Circuitos"
        nombres = ", ".join(sorted(p.name for p in indices.iterdir()))
        (raiz / "mod.ini").write_text(
            f"[mod]\nname = Enthusia - {titulo}\ndescription = {nombres}\n", encoding="utf-8")
        anterior = Path(tmp) / "anterior"
        if destino.exists():
            destino.rename(anterior)
        try:
            raiz.rename(destino)
        except OSError:
            if anterior.exists():
                anterior.rename(destino)
            raise
        print(f"{destino}: {nombres}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mods", type=Path, help="Carpeta de salida")
    parser.add_argument("paquetes", nargs="+", type=Path)
    args = parser.parse_args()
    grupos = {"enth_cars": [], "enth_tracks": []}
    for paquete in args.paquetes:
        paquete = paquete.resolve()
        if args.mods.resolve().is_relative_to(paquete):
            parser.error(f"El destino está dentro de {paquete}")
        if (paquete / "cars").is_dir():
            grupos["enth_cars"].append(paquete)
        elif (paquete / "courses").is_dir() or (paquete / "files/crs").is_dir():
            grupos["enth_tracks"].append(paquete)
        else:
            parser.error(f"Paquete desconocido: {paquete}")
    for grupo, paquetes in grupos.items():
        if paquetes:
            agregar(args.mods.resolve(), paquetes, grupo)
