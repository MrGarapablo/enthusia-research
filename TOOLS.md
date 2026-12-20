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
python enthusia/tools/revision_lote.py output/pack output/report
```

`extract` without IDs extracts the entire volume. `packs_enthusia.py` without a selection builds six packs containing 92 cars; `--todos` requests all 211. Review `output/report/indice.html` and `informe.json` before installing. Inventory checks cannot detect visual defects.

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
| `hacer_banners_marcas`, `logos_web_gt4r`, `miniaturas_gt4r` | Prepare dealer banners, manufacturer logos and thumbnails. Some operations use the network. |
| `gles_gt4r`, `tomas_coches_gt4r` | Configure OpenGL ES and capture review images in a test profile. |
