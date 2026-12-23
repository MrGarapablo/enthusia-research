# Enthusia Professional Racing · Research Notes & Tools

This is a research archive about the PS2 game's file formats, cars, tracks and physics. It is **not a PC port or a recompilation**. The experimental exporters target [GT4 Revisited](https://github.com/matt-pulsipher/GT4-revisited), a separate project.

> **AI disclosure:** AI assistants carried out nearly all of the reverse engineering and helped write the tools and documentation. The project owner provided the discs, directed the work and tested results in-game. Treat interpretations as provisional until independently reproduced.

[Technical guide](https://mrgarapablo.github.io/enthusia-research/) · [Tool reference](TOOLS.md) · [Contribute a pull request](CONTRIBUTING.md) · [Issues](https://github.com/MrGarapablo/enthusia-research/issues) · [Discussions](https://github.com/MrGarapablo/enthusia-research/discussions)

Two starting points: follow the 1995 Dauer EB110 SS from entry 485 to a GT4R car record, or [study Route de la Seine](https://mrgarapablo.github.io/enthusia-research/#tracks) to see how road geometry, scenery and draw state fit together.

**Continuing the research?** [Reproduce the EB110 experiment](RESEARCH.md) to trace a vehicle field from disc to track, check the [car data reference](RESEARCH.md#car-data-reference) and [track notes](RESEARCH.md#track-rendering-notes), and pick an open question.

## Setup

Use Python 3.10+ and your own copy of Enthusia NTSC-U (SLUS-20967). Only the GT4R steps require GT4 PAL and matching `gt4r` and `gt4tool` binaries from [GT4R 0.2.2](https://github.com/matt-pulsipher/GT4-revisited/releases/tag/v0.2.2). Run these Linux examples from the repository root.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
ISO="/path/to/Enthusia PR.iso"
```

## Reproduce the EB110 example

```sh
python enthusia/tools/enthusia_bin.py "$ISO" map 485
python enthusia/tools/mallas.py "$ISO" 485 --texturas --salida output/model
```

Import `output/model/0485.obj` into Blender. Keep the material and texture files alongside it. At LOD 0 the exporter reported **199 strips and 5,356 triangles**.

For GT4R, use a fresh destination. The exporter writes one `enth_cars` mod and may fetch manufacturer artwork from external services.

```sh
GT4="/path/to/Gran Turismo 4.iso"
TOOL="/path/to/gt4tool"
python enthusia/tools/packs_enthusia.py "$ISO" "$GT4" "$TOOL" output/export --entradas 485
python enthusia/tools/revision_lote.py output/export output/review
```

The exporter applies Enthusia's own drag and downforce, decoded from the executable; add `--aero-donante` to keep the donor's instead. See [Aerodynamics](https://mrgarapablo.github.io/enthusia-research/#aero).

## Explore tracks

```sh
python enthusia/tools/trazados.py "$ISO" output/layouts 113 117 120 121 182
```

This reads the centerlines of Autumn Hill, Route de la Seine, both Marco Strada variants and Dragon Range Downhill. See the [track tool reference](TOOLS.md#tracks) for textured OBJ export, GT4R experiments and exporting several circuits at once.

## Contributing

**Pull requests are welcome.** [Fork this repository](https://github.com/MrGarapablo/enthusia-research/fork) and follow the [contribution guide](CONTRIBUTING.md). The automated tests use synthetic inputs, so you can run them without either game:

```sh
python -m unittest discover -s tests -v
```

Please report bugs in [Issues](https://github.com/MrGarapablo/enthusia-research/issues) and share research in [Discussions](https://github.com/MrGarapablo/enthusia-research/discussions). Keep game files, extracted assets and personal paths out of submissions.

## Licensing

- **Code**, including tests and code examples: [GNU GPL version 3](LICENSE) or, at your option, any later version (`GPL-3.0-or-later`). Copyright © 2026 MrGarapablo and contributors. Distributed without warranty, including any implied warranty of merchantability or fitness for a particular purpose.
- **Original documentation**, including the prose and tables in Markdown and on GitHub Pages: [Creative Commons Attribution 4.0 International](https://creativecommons.org/licenses/by/4.0/) (`CC-BY-4.0`, [legal text](CC-BY-4.0.txt)). Suggested credit: “[Enthusia Research](https://github.com/MrGarapablo/enthusia-research) by MrGarapablo and contributors, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).” Link to the source and license, retain notices and indicate any changes.
- **Screenshots, game assets, logos and trademarks** are excluded from these grants. Third-party material retains its own terms. No rights to the games or their extracted content are granted here.

The GS addressing tables in [`gs_texturas.py`](enthusia/tools/gs_texturas.py) are based on [PCSX2 v2.8.2, `GSTables.cpp`](https://github.com/PCSX2/pcsx2/blob/v2.8.2/pcsx2/GS/GSTables.cpp), © 2002–2026 PCSX2 Dev Team, GPL-3.0-or-later. The tables were adapted to Python for this texture reader.

## Acknowledgements

Thanks to **Nenkai** for [EnthusiaVolumeFS](https://github.com/Nenkai/EnthusiaVolumeFS) (volume structure and `cardb/carvdp`), **real-xp** for [Enthusia-Notes](https://github.com/real-xp/Enthusia-Notes) (executable analysis), **ravenDS** for [enthusia-importer](https://github.com/ravenDS/enthusia-importer) (model research), and **matt-pulsipher and contributors** for [GT4 Revisited and gt4tool](https://github.com/matt-pulsipher/GT4-revisited). The first three are research references; they are not required to run the examples.

The scripts come from MrGarapablo’s GT3R and GT4R toolkits. Thanks to the NumPy, Pillow, SciPy, trimesh and FFmpeg projects. Optional artwork sources include Wikimedia Commons and the [Car Logos Dataset](https://github.com/filippofilip95/car-logos-dataset).

Independent project, unaffiliated with Konami, Sony or Polyphony Digital.
