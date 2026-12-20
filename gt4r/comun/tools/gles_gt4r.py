#!/usr/bin/env python3
"""Activa OpenGL ES (ANGLE) en un perfil de GT4R.

GT4R 0.2.1 no reconoce la opción `--gles` de la línea de órdenes (solo la lee el motor de GT3R): arranca con Vulkan
aunque se le pase. El motor se elige con `[video] gpu = gles` en el `config.ini` del perfil (`GT4R_DATA_DIR`);
`gles_driver` usa el OpenGL ES del controlador en vez de ANGLE. Escribe sin BOM: con BOM, GT4R 0.1.x ignoraba la
cabecera `[video]`. Ver `memoria/repo/vulkan-intel-costuras.md`.

    python -B gt4r/comun/tools/gles_gt4r.py <perfil> [--driver]
"""
import argparse
import re
from pathlib import Path


def activar_gles(perfil, valor="gles"):
    """Escribe `gpu = <valor>` en la sección [video] de `<perfil>/config.ini`, creándola si falta."""
    ruta = Path(perfil) / "config.ini"
    texto = ruta.read_text(encoding="utf-8-sig") if ruta.exists() else ""
    if re.search(r"^\[video\]\s*$", texto, re.M):
        bloque = re.search(r"^\[video\]\s*$(.*?)(?=^\[|\Z)", texto, re.M | re.S)
        cuerpo = bloque.group(1)
        if re.search(r"^gpu\s*=", cuerpo, re.M):
            cuerpo = re.sub(r"^gpu\s*=.*$", f"gpu = {valor}", cuerpo, flags=re.M)
        else:
            cuerpo = f"\ngpu = {valor}" + cuerpo
        texto = texto[:bloque.start(1)] + cuerpo + texto[bloque.end(1):]
    else:
        texto = texto.rstrip("\n") + ("\n\n" if texto else "") + f"[video]\ngpu = {valor}\n"
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(texto, encoding="utf-8")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("perfil", type=Path)
    p.add_argument("--driver", action="store_true", help="gles_driver: OpenGL ES del controlador, sin ANGLE")
    a = p.parse_args()
    activar_gles(a.perfil, "gles_driver" if a.driver else "gles")
    print(f"{a.perfil / 'config.ini'}: gpu = {'gles_driver' if a.driver else 'gles'}")


if __name__ == "__main__":
    main()
