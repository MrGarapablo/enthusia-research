"""Inventario y primera revisión visual de packs de Enthusia ya generados."""
import argparse
import html
import json
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "gt4r/comun/tools"))
from tomas_coches_gt4r import ejecutar, ojo, posicion


def leer_modelo(ruta):
    with ruta.open("rb") as f:
        magic, version, tam, n, tipo = struct.unpack("<4sIIII", f.read(20))
        if (magic, version, tam, tipo) != (b"glTF", 2, ruta.stat().st_size, 0x4E4F534A) or n > tam - 20:
            raise ValueError(f"GLB inválido: {ruta.name}")
        glb = json.loads(f.read(n))
    capas = {n.get("extras", {}).get("gt3r", {}).get("layer") for n in glb["nodes"]}
    return [m.get("name", "") for m in glb["materials"]], capas


def inventario(ini):
    # Las pinturas pueden tener nombres vacíos y repetidos.
    campos = {}
    seccion = ""
    for linea in ini.read_text(encoding="utf-8-sig").splitlines():
        if linea.startswith("["):
            seccion = linea.strip("[] ")
        elif "=" in linea:
            k, v = linea.split("=", 1)
            campos[seccion, k.strip()] = v.strip()
    pack = ini.parents[1]
    etiqueta = campos["car", "label"]
    if etiqueta != ini.stem or not re.fullmatch(r"[a-zA-Z0-9_]+", etiqueta):
        raise ValueError(f"Etiqueta inesperada: {etiqueta}")
    dia, capas_dia = leer_modelo(pack / campos["model", "file"])
    noche, capas_noche = leer_modelo(pack / campos["model", "night"])
    avisos = []
    for clave in (("car", "engine_fits_donor"), ("model", "exhaust"), ("car", "allow_wing"),
                  ("raw.LSD", "0x03"), ("raw.LSD", "0x0F"),
                  ("raw.SUSPENSION.all", "0x36"), ("raw.SUSPENSION.all", "0x39")):
        if not campos.get(clave):
            avisos.append(f"falta [{clave[0]}] {clave[1]}")
    curvas = [f"0x{i:02X}" for i in range(0x40, 0x64)]
    if not all(("raw.SUSPENSION", k) in campos for k in curvas):
        avisos.append("faltan amortiguadores de serie")
    if any(("raw.SUSPENSION.all", k) in campos for k in curvas):
        avisos.append("se sobrescriben los amortiguadores de las mejoras")
    activo = ("raw.RACINGMODIFY", "0x18") in campos
    sustituible = campos.get(("car", "allow_wing")) == "yes"
    if sustituible and (activo or campos.get(("car", "category")) == "racing"):
        avisos.append("GT Auto permite sustituir un alerón protegido")
    if sustituible != bool(campos.get(("model", "wing"))):
        avisos.append("allow_wing y wing no coinciden")
    for variante, capas in (("día", capas_dia), ("noche", capas_noche)):
        if activo != ("speed_part_0" in capas):
            avisos.append(f"{variante}: controlador y speed_part_0 no coinciden")
        if sustituible != ("wing_body" in capas):
            avisos.append(f"{variante}: allow_wing y wing_body no coinciden")
    for prefijo, aviso in (("chrome_", "espejo"), ("glass_", "cristal"), ("placa_", "placa")):
        if not any(m.startswith(prefijo) for m in dia):
            avisos.append(f"sin material separado: {aviso}")
    for grupo in ("head", "tail", "brake"):
        if not campos.get(("lamps", grupo)):
            avisos.append(f"sin puntos {grupo}")
    for nombres, clave in ((dia, "brake_dia"), (noche, "head")):
        if not any(clave in m for m in nombres):
            avisos.append(f"sin material {clave}")
    if not (pack / campos.get(("dealer", "logo"), "")).is_file():
        avisos.append("sin logotipo")
    rueda = campos.get(("model", "wheel"), "")
    if not (pack / "wheels" / f"{rueda}.ini").is_file():
        avisos.append("sin llanta propia")
    sonido = campos["powertrain", "sound_id"]
    if not any((pack / "files/sound").rglob(sonido)):
        avisos.append("sin banco de sonido")
    return dict(pack=pack.name, etiqueta=etiqueta, nombre=campos["car", "name"],
                donante=campos["car", "donor"], sonido=sonido, avisos=avisos,
                largo=float(campos["body", "length_mm"])/1000,
                alto=float(campos["body", "height_mm"])/1000, fotos=[])


def guardar(destino, filas):
    paginas = ['<!doctype html><meta charset="utf-8"><title>Revisión de Enthusia</title>',
               '<style>body{background:#202124;color:white;font:16px sans-serif}img{width:49%}</style>',
               '<h1>Enthusia · primera pasada</h1><p>Los avisos son indicios. Las fotos requieren revisión visual.</p>']
    for fila in filas:
        texto = " · ".join([fila["pack"], fila["etiqueta"], fila.get("nombre", ""),
                            fila.get("donante", ""), *fila.get("avisos", []), fila.get("error", "")])
        paginas.append(f"<h3>{html.escape(texto)}</h3>")
        for foto in fila.get("fotos", []):
            paginas.append(f'<a href="{foto}"><img loading="lazy" src="{foto}"></a>')
    (destino/"indice.html").write_text("\n".join(paginas), encoding="utf-8")
    (destino/"informe.json").write_text(json.dumps(filas, indent=2, ensure_ascii=False), encoding="utf-8")


def capturar(motor, perfil, destino, fila):
    etiqueta = fila["etiqueta"]
    # La colocación en la parrilla cambia con las dimensiones del coche.
    pos = posicion(motor, perfil, False, etiqueta)
    alto = fila["alto"]
    for vista, angulo in (("frente", 32), ("trasera", 148)):
        foto = destino/f"{etiqueta}_{vista}.png"
        camara = ojo(pos, 2.85 + fila["largo"]*.55, angulo, alto*.85, 1, alto*.48)
        log = ejecutar(motor, perfil, False, etiqueta, "midfield", 1, "chase", camara, foto, 20)
        if (f"Car {etiqueta}:" not in log or "Course midfield:" not in log
                or "the car at (" not in log or not foto.exists()):
            (destino/f"{etiqueta}_{vista}.log").write_text(log, encoding="utf-8")
            raise RuntimeError(f"No se confirmó la carga en {vista}")
        with Image.open(foto) as im:
            im.verify()
        fila["fotos"].append(foto.name)
        fila["motor"] = next((s.strip() for s in log.splitlines() if "3D renderer: SDL_GPU" in s), "")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mods", type=Path)
    p.add_argument("destino", type=Path)
    p.add_argument("--capturas", nargs=2, type=Path, metavar=("GT4R", "DISCO_GT4"))
    p.add_argument("--packs", nargs="+")
    a = p.parse_args()
    destino = a.destino.resolve()
    agrupado = a.mods.resolve() / "enth_cars"
    indices = {p.parent.name: p for p in agrupado.glob("packs/*/archivos.json")}
    seleccion = set(a.packs or ())
    rutas = {ruta for nombre in seleccion & indices.keys()
             for ruta in json.loads(indices[nombre].read_text(encoding="utf-8"))}
    packs = sorted(q for q in a.mods.resolve().glob("enth_*") if (q/"cars").is_dir()
                   and (not seleccion or q.name in seleccion or (q == agrupado and rutas)))
    if not packs or seleccion - indices.keys() - {q.name for q in packs}:
        p.error("Faltan packs en la carpeta de mods")
    destino.mkdir(parents=True)
    filas = []
    for pack in packs:
        for ini in sorted((pack/"cars").glob("*.ini")):
            if pack == agrupado and seleccion and pack.name not in seleccion and f"cars/{ini.name}" not in rutas:
                continue
            try:
                filas.append(inventario(ini))
            except (OSError, ValueError, KeyError, struct.error) as exc:
                filas.append(dict(pack=pack.name, etiqueta=ini.stem, error=str(exc)))
    guardar(destino, filas)
    if a.capturas:
        motor, disco = (q.resolve(strict=True) for q in a.capturas)
        for pack in packs:
            grupo = [f for f in filas if f["pack"] == pack.name and "error" not in f]
            if not grupo:
                continue
            with TemporaryDirectory(dir=destino) as tmp:
                perfil = Path(tmp)
                shutil.copytree(pack, perfil/"mods"/pack.name)
                (perfil/"config.ini").write_text(f"[game]\ndisc = {disco}\n[video]\nfullscreen = off\n"
                                                 "gpu = auto\nshowroom_wheels = on\n", encoding="utf-8")
                for fila in grupo:
                    try:
                        capturar(motor, perfil, destino, fila)
                    except (OSError, RuntimeError, subprocess.TimeoutExpired, SystemExit) as exc:
                        fila["error"] = str(exc)
                    guardar(destino, filas)
                    print(fila["etiqueta"], fila.get("error", "capturado"), flush=True)
    errores = sum("error" in f for f in filas)
    print(f"{len(filas)} coches, {errores} errores")
    if errores:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
