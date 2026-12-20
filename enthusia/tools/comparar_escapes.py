"""Compara los cuatro bancos de escape del Pantera sin variar la potencia."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import wave

import numpy as np


def comparar(mod, disco, motor, salida):
    salida.mkdir(parents=True, exist_ok=False)
    carrera = ("course=testcourse_1000m,car=enth_pantera_gts,paint=0,cars=1,"
               "laps=1,start=1,view=chase,hud=1,ai=1")
    entradas, filtros, orden = [], [], ""
    for nivel, nombre in enumerate(("Serie", "Deportivo", "Semicarreras", "Carreras")):
        perfil = salida/f"nivel{nivel}"
        copia = perfil/"mods/enth_pantera_gts"
        shutil.copytree(mod, copia)
        (perfil/"config.ini").write_text(f"[game]\ndisc = {disco}\n[video]\nfullscreen = off\n")
        # Mantener el equipamiento de serie y cambiar únicamente la muestra que lee.
        original = mod/f"files/sound/normal{nivel}/62137"
        for tipo in ("normal", "turbo"):
            shutil.copyfile(original, copia/f"files/sound/{tipo}0/62137")
        video = perfil/"salida.mkv"
        audio = perfil/"salida.sfx.wav"
        with (perfil/"registro.txt").open("w") as log:
            subprocess.run([motor, "--screen", "race", "--headless", "--pace", "off",
                            "--record", video, "--record-frames", "620"], check=True,
                           env=dict(os.environ, GT4R_DATA_DIR=str(perfil), GT4R_RACE=carrera),
                           stdout=log, stderr=subprocess.STDOUT, timeout=180)
        with wave.open(str(audio)) as wav:
            pcm = np.frombuffer(wav.readframes(wav.getnframes()), "<i2").astype(float)
            if wav.getnframes() != 496000 or not pcm.any():
                raise ValueError(f"Grabación incompleta: {audio}")
            print(nombre, round(20*np.log10(np.std(pcm)/32768), 2), "dBFS", flush=True)
        entradas.extend(["-i", str(video), "-i", str(audio)])
        filtros.append(f"[{2*nivel}:v]drawtext=text='Pantera GTS   /   {nivel}   {nombre}'"
                       f":fontsize=27:x=32:y=30:fontcolor=white:box=1:boxcolor=black@0.75:"
                       f"boxborderw=10[v{nivel}]")
        orden += f"[v{nivel}][{2*nivel+1}:a]"
    filtros.append(orden+"concat=n=4:v=1:a=1[v][a]")
    subprocess.run(["ffmpeg", "-loglevel", "error", *entradas, "-filter_complex", ";".join(filtros),
                    "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast",
                    "-crf", "21", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "256k",
                    "-movflags", "+faststart", salida/"escapes.mp4"], check=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("mod", "gt4", "gt4r", "salida"):
        p.add_argument(arg, type=Path)
    a = p.parse_args()
    comparar(a.mod, a.gt4.resolve(), a.gt4r.resolve(), a.salida.resolve())
