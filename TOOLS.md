# Tool reference

Start with [setup and path variables](README.md#setup). Run from the repository root. Script names, options and some console messages retain their original Spanish spelling. `--salida` means output directory, `--coches` selects cars and `--entradas` selects disc entries. Use a fresh directory for each export.

## Common tasks

```sh
# List occupied sectors and file signatures, then inspect one entry.
python enthusia/tools/enthusia_bin.py "$ISO" ls
python enthusia/tools/enthusia_bin.py "$ISO" map 485
python enthusia/tools/enthusia_bin.py "$ISO" extract output/raw 485

# Export a textured OBJ and render a preview.
python enthusia/tools/mallas.py "$ISO" 485 --lod 0 --texturas --captura --salida output/obj

# Build body and rim assets. Check informe.jsonl for missing parts.
python enthusia/tools/importar.py "$ISO" output/body --coches 485

# Convert engine audio to the GT4R mod directory layout.
python enthusia/tools/sonido.py "$ISO" 485 output/audio

# These commands also need GT4 and TOOL from the README.
python enthusia/tools/comprobar_amortiguadores.py "$ISO" "$GT4" "$TOOL"
python enthusia/tools/packs_enthusia.py "$ISO" "$GT4" "$TOOL" output/pack --entradas 485
# Enthusia's drag and downforce are applied by default; --aero-donante keeps the donor's.
python enthusia/tools/revision_lote.py output/pack output/report
```

Car exports are grouped in a single `enth_cars` mod and tracks in `enth_tracks`. `packs/` inside each one lists the files of every pack. Exporting a pack or track that is already in the group fails; use a fresh directory.

`extract` without IDs extracts the entire volume. `packs_enthusia.py` without a selection builds six packs containing 92 cars; `--todos` requests all 211. Review `output/report/indice.html` and `informe.json` before installing. Inventory checks cannot detect visual defects.

## Tracks

Use the [README setup](README.md#setup) and the `GT4` and `TOOL` variables from the EB110 example. The first two commands only require Enthusia.

```sh
python enthusia/tools/trazados.py "$ISO" output/layouts 113 117 120 121 182
python enthusia/tools/escenario.py "$ISO" 113 output/layouts/113.obj --texturas
```

On the US disc, the Autumn Hill OBJ test produced 93,556 vertices, 49,896 faces and 256 textures. Two draw packets remained unresolved, so the preview is incomplete.

For GT4R, create a fresh, isolated profile and extract a course template from your own GT4 PAL disc:

```sh
export GT4R_DATA_DIR="$(mktemp -d)"
"$TOOL" extract "$GT4" crs/route5 "$GT4R_DATA_DIR/template"
BASE="$GT4R_DATA_DIR/template/crs/route5"
python enthusia/tools/autumn_hill.py "$ISO" "$BASE" "$GT4R_DATA_DIR/mods" \
  --entrada 117 --etiqueta enth_seine --nombre "Route de la Seine" --indice-elf 5
"$TOOL" extract "$GT4" crs/icerace.ad "$GT4R_DATA_DIR/template"  # AI drivers for snow, dirt and rain
python enthusia/tools/autumn_hill.py "$ISO" "$BASE" "$GT4R_DATA_DIR/mods" \
  --entrada 119 --etiqueta enth_wintertraum --nombre "Wintertraum" --indice-elf 7 \
  --pilotos-icerace "$GT4R_DATA_DIR/template/crs/icerace.ad"
python enthusia/tools/marco_strada.py "$ISO" "$BASE" "$GT4R_DATA_DIR/mods-marco"
```

To export every closed circuit at once, or only some of them:

```sh
python enthusia/tools/lote_circuitos.py "$ISO" "$BASE" output/tracks \
  --pilotos-icerace "$GT4R_DATA_DIR/template/crs/icerace.ad" --entradas 120 171
```

Without `--entradas` it builds 35 circuits. `--abiertos` adds the point-to-point stages.

`--indice-elf` selects the sector timing table in the US executable. It differs from the disc entry: the index is the entry minus 112 (Mystic Caveway is entry 130 with `--indice-elf 18`; its reverse, 180, uses 68). `--superficie auto|asfalto|tierra|nieve` sets the road surface; `auto` reads each RNW4 cell's surface from the CSL strips (scene textures are the fallback) and writes `surface = dirt` or `snow` to the course file when loose surface covers at least 40% of the road, or `road = wet` on rainy tracks. On snow, dirt and Marco Strada at night, `--pilotos-icerace` takes `crs/icerace.ad` from your own GT4 disc; without it the exporter prints a warning and AI cars hit the walls more often. See [track rendering notes](RESEARCH.md#track-rendering-notes) for fog, sun, material animation and AI line details. For Marco Strada at night, use `autumn_hill.py --entrada 120 --indice-elf 8`, or the batch command: it has the wet reflections, sea, beams and AI described in the research notes. `marco_strada.py` is the earlier dedicated exporter and lacks them. Use matching GT4R tools with upstream change #687 for loading mod AI lines from the virtual filesystem. Point-to-point finishes on Dragon Range require additional engine support. The temporary profile may be removed by the operating system.

| Module | Purpose |
|---|---|
| `trazados`, `carretera_gt4` | Reconstruct the CSL path, sample track boundaries and build RNW4 road data. |
| `escenario`, `texturas_bg` | Read BG06 scenery, draw state, GS02 textures and section 7 palette curves. |
| `autumn_hill`, `marco_strada` | Build experimental course mods; `marco_strada` is an earlier nighttime prototype whose helpers are still used. |
| `lote_circuitos`, `agrupar_mods` | Export circuits in parallel and group packs into `enth_cars` and `enth_tracks`. |
| `moviles` | Convert traffic, birds, spinning objects and scrolling screens to animated GT4R models. Used by `autumn_hill`. |
| `visibilidad` | Convert BG06 visibility windows and PVC lists to GT4R `Vls0` lists. Used by `autumn_hill`. |
| `nevada` | Recreate falling snow on snowy tracks. Used by `autumn_hill`; `--copos` sets the density in flakes per m³, and 0 disables it. |
| `gt3course`, `trk2gt3` | Shared binary writers, racing-line fitting and HUD map generation. The map uses ImageMagick when available or Pillow otherwise. |

## Script index

Names below omit `.py`. Some files are helper modules, others are experimental test benches. Use `--help` on argument-based commands. The examples above are the recommended entry points.

### [Enthusia tools](enthusia/tools)

| Scripts | Purpose |
|---|---|
| `enthusia_bin`, `enthusia_car` | Read ISO volumes and explore raw CA06 geometry. Prefer `mallas` for full strips. |
| `mallas`, `nodos`, `materiales` | Export OBJ, resolve LOD nodes and poses, link draw passes to palettes. |
| `gs02_texturas`, `gs_texturas` | Reconstruct GS video memory and decode textures. |
| `censo_materiales`, `superficies`, `contrastar_espejos` | Inventory draw passes, classify body surfaces and compare mirror geometry. |
| `importar`, `logos_modelo_enthusia` | Generate car assets and extract dealer model badges. |
| `donante_enthusia`, `suspension_enthusia` | Rank GT4 donors and convert suspension settings. |
| `aerodinamica` | Report each car's drag area, downforce at 200 km/h and an aero-only top-speed bound, and convert them for GT4R (applied by default by the exporters). |
| `amortiguadores`, `comprobar_amortiguadores` | Fit damper curves and measure errors across 211 records. |
| `sonido`, `comparar_escapes` | Convert SDAT to ENGN and compare Pantera exhaust banks. Video comparison requires FFmpeg. |
| `packs_enthusia`, `pack_eu12`, `revision_lote` | Build general or European packs and inspect their contents. |
| `pantera`, `smart`, `abarth`, `banco_pantera` | Car-specific prototypes and material comparisons. |
| `banco_eb110`, `banco_cuatro_canales`, `probar_aleron` | Experimental active-wing and animation tests. Some require a custom GT4R build. |

### [Shared GT4R helpers](gt4r/comun/tools)

| Modules | Purpose |
|---|---|
| `carroceria_gt4r`, `reflejo_pintura`, `aleron_escapes_gt4r` | Build day/night bodies, paint reflections, wing layers and exhaust positions. |
| `categoria_gt4r`, `suspension_gt4r` | Assign GT4 categories and read stock PAL suspension data. |
| `hacer_banners_marcas`, `logos_web_gt4r`, `miniaturas_gt4r` | Prepare dealer banners (GT4 strips and the 960×450 photos of GT4 Spec II), manufacturer logos and thumbnails. Some operations use the network. |
| `gles_gt4r`, `tomas_coches_gt4r` | Configure OpenGL ES and capture review images in a test profile. |
