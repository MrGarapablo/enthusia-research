# Enthusia Professional Racing · Ingeniería inversa

[Guía técnica](https://mrgarapablo.github.io/enthusia-re/) · [Comentar un hallazgo](https://github.com/MrGarapablo/enthusia-re/discussions) · [Informar de un error](https://github.com/MrGarapablo/enthusia-re/issues)

Cómo pasar de una entrada del disco de PS2 a un coche en [GT4 Revisited](https://github.com/matt-pulsipher/GT4-revisited). La guía sigue el Dauer EB110 SS desde el índice de sectores hasta la ficha que devuelve `gt4tool`. Incluye los formatos, las decisiones de conversión y las comprobaciones que quedan pendientes.

## Reproducir el ejemplo

Python 3.10+ y una copia propia de Enthusia NTSC-U (SLUS-20967). Para el último paso hacen falta también GT4 PAL y [GT4R 0.2.2](https://github.com/matt-pulsipher/GT4-revisited/releases/tag/v0.2.2) con su `gt4tool`. Desde la raíz en Linux, sustituye las rutas por las tuyas:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
ISO="/ruta/Enthusia PR.iso"
python enthusia/tools/enthusia_bin.py "$ISO" map 485
python enthusia/tools/mallas.py "$ISO" 485 --texturas --salida salida/modelo
```

Abre `salida/modelo/0485.obj` en Blender con los materiales y texturas en su ubicación original. Para generar el mod usa un destino nuevo: el exportador sustituye los packs del mismo nombre. Puede consultar servicios externos para imágenes de fabricantes.

```sh
python enthusia/tools/packs_enthusia.py "$ISO" "/ruta/Gran Turismo 4.iso" "/ruta/gt4tool" salida/prueba --entradas 485
python enthusia/tools/revision_lote.py salida/prueba salida/inventario
```

## Herramientas

En [`enthusia/tools`](enthusia/tools) están los lectores y conversores; [`gt4r/comun/tools`](gt4r/comun/tools) contiene las dependencias comunes. Consulta `--help` en los programas con opciones.

| Tarea | Punto de entrada |
|---|---|
| Índice y secciones | `enthusia_bin.py` con `ls`, `map` o `extract` |
| OBJ y texturas | `mallas.py`, `nodos.py`, `materiales.py`, `gs02_texturas.py` |
| Carrocerías, llantas y luces | `importar.py`, `superficies.py`, `contrastar_espejos.py` |
| Donantes y física | `donante_enthusia.py`, `suspension_enthusia.py`, `amortiguadores.py`, `comprobar_amortiguadores.py` |
| Audio | `sonido.py`; `comparar_escapes.py` requiere FFmpeg |
| Exportación y revisión | `packs_enthusia.py`, `revision_lote.py` |

Esta edición se centra en los coches de la versión comercial. Los bancos experimentales pueden requerir una compilación específica de GT4R. Código procedente de los toolkits de GT3R y GT4R de MrGarapablo, desarrollado con asistencia de IA. Referencias y límites en la [guía](docs/index.html).

Para compartir resultados indica edición del disco, entrada, comando, versión de GT4R y resultado esperado y observado. Omite rutas personales. No adjuntes discos, ejecutables, modelos, texturas, sonidos ni packs extraídos. Proyecto independiente sin afiliación con Konami, Sony o Polyphony Digital.
