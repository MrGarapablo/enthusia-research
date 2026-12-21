# Continuing the research

> AI assistants carried out nearly all of this research. The steps below separate disc observations, executable analysis and GT4R measurements so you can check each claim independently.

**What does `+0x30` mean, and does the EB110's moving wing count twice?** Start with [Python setup](README.md#setup) and your own US retail disc (SLUS-20967, executable version 1.01). Only the export and driving tests require GT4 PAL and GT4R. Without either disc, you can still run the [synthetic tests](CONTRIBUTING.md).

## 1. Locate the vehicle record

```sh
python enthusia/tools/enthusia_bin.py "$ISO" map 485
python enthusia/tools/aerodinamica.py "$ISO" 485 449 511
```

`D000.BIN` indexes 2,048-byte sectors relative to `D001.BIN`. The `map` command instead reports **bytes relative to the entry**. For the EB110, section 4 starts at `0xA3F00` and spans `0x1E8` bytes. Read the load at `0xA3F00 + 0x30` in that entry. For other cars, locate the 488-byte section by size as [`ficha`](enthusia/tools/aerodinamica.py) does.

### Vehicle field reference

Offsets below are relative to the start of `carvdp`. Values are little-endian `float32`. GT4's `RACINGMODIFY` offsets belong to a separate record.

| Offset | Interpretation | Reader or calculation |
|---|---|---|
| `0x00` | Vehicle mass in kg before the suspension calculation adds 70 kg | [`escala_enthusia`](enthusia/tools/amortiguadores.py) |
| `0x08`, `0x0C` | Width and height in meters | [`aero`](enthusia/tools/aerodinamica.py) |
| `0x10`, `0x14`, `0x18` | Wheelbase, front and rear track widths in meters | [`ruedas`](enthusia/tools/nodos.py) |
| `0x20` | Rear fraction of static mass and downforce | [`gt4r`](enthusia/tools/aerodinamica.py) |
| `0x30` | Downforce in kg-equivalent at 200 km/h | [`carga`](enthusia/tools/aerodinamica.py) |
| `0x64`, `0x7C` | Front and rear natural frequencies in Hz | [`escala_enthusia`](enthusia/tools/amortiguadores.py) |
| `0xA4` to `0x164` exclusive | 24 pairs of engine speed (rpm) and torque (kgf·m) | [`potencia_max`](enthusia/tools/aerodinamica.py) |

## 2. Establish the units

Cross-game correlations suggested downforce but could not establish the reference speed. At Emotion Engine virtual address `0x10BC38`, the divisor 850.694 matches `½ × 1.225 × 0.45 × (200/3.6)²`. Simplifying gives `load_kg = V[0x30] × (speed_kmh/200)²`. Multiply by gravity for newtons. `0x10BCA0` adds drag equal to one eighteenth of the vertical force. `0x10BD08` splits load between axles. The fixed drag coefficient 0.32 comes from `0x10BB08`.

Expected output, rounded, with no slipstream:

| Entry | CdA (m²) | Load at 200 km/h (kg) | Load at 300 km/h (kg) | Resistance at 200 km/h (N) |
|---|---:|---:|---:|---:|
| 485 · EB110 | 0.524 | 100 | 225 | 1,045 |
| 449 · Pantera | 0.502 | 0 | 0 | 948 |
| 511 · Abarth | 0.443 | 0 | 0 | 838 |

These are model calculations. The two controls show why zero downforce can coexist with substantial drag. The CLI's `punta_aero_kmh` is an aerodynamic speed bound that omits gearing and drivetrain losses.

## 3. Compare two exports

Since [0ffb06f](https://github.com/MrGarapablo/enthusia-research/commit/0ffb06f), `packs_enthusia.py` and `importar.py --probar` apply Enthusia aerodynamics by default. If `--help` lists only `--aero-enthusia`, your older checkout defaults to the donor and the switch has the opposite purpose.

Set `GT4` and `TOOL` as in the [EB110 example](README.md#reproduce-the-eb110-example). Use a fresh directory, as exports replace same-name packs.

```sh
OUT="$(mktemp -d)"
python enthusia/tools/packs_enthusia.py "$ISO" "$GT4" "$TOOL" "$OUT/original" --entradas 485
python enthusia/tools/packs_enthusia.py "$ISO" "$GT4" "$TOOL" "$OUT/donor" --entradas 485 --aero-donante
INI=enth_seleccion/cars/enth_dauer_eb110.ini
diff -u "$OUT/donor/$INI" "$OUT/original/$INI"
```

Expect `diff` to exit with status 1 for differences. In both tests the donor was `_3000gt_mr_95`. The default export added `[body] cd = 0.33`, `frontal_area_m2 = 1.637` and stock `[raw.RACINGMODIFY]` bytes `0x0F = 13` and `0x12 = 20`, plus their limits. The adjusted `cd` compensates for GT4's air density and induced drag. The axle bytes encode quantized coefficients, not kilograms.

## 4. Check the wing separately

The Enthusia force routines use speed and the vehicle record without reading the wing animation. In GT4R, `rules_chassis.cpp` scales the moving wing's rear contribution using `RACINGMODIFY +0x1C`. That byte is zero for this donor. The wing still moves, but it adds no second load. Check the byte again before extrapolating to other donors or cars.

On GT4 PAL with GT4R 0.2.2, the AI drove Test Course in isolated profiles. The wing was folded at 29 mph and deployed at 162 mph in both variants. The speed comparison measures the combined export settings; the coefficient check explains the wing behavior.

| Observation | Donor aerodynamics | Enthusia conversion |
|---|---:|---:|
| 25 s | 260.7 km/h | 260.6 km/h |
| 60 s | 322.3 km/h | 319.8 km/h |
| 98 s | 331.0 km/h | 327.9 km/h |
| Peak recorded | 332.6 km/h | 329.4 km/h |

## Track rendering notes

Measured on the US disc with GT4 PAL and a GT4R build that loads mod AI lines from the virtual filesystem. Executable addresses refer to SLUS-20967. [`autumn_hill.py`](enthusia/tools/autumn_hill.py) applies all of these to every exported track; [`tests/test_track_effects.py`](tests/test_track_effects.py) covers the parsers with synthetic data.

| Topic | Disc or executable observation | GT4R conversion |
|---|---|---|
| Fog | `0x1e7490`, `0x135318`, `0x2619b0`: linear fog between `2.55·(100−id4)` at `id3` m and `2.55·(100−id6)` at `id5` m (CSLP/RM ids; 0–2 are the fog color). | GT4R fog is hyperbolic. Far density `b = (100−id6)/100`, distance `A = (id3+id5)/4` to match the midpoint; no fog when `id6 = 0`. `id4` has no equivalent. |
| Sun | Section 2 `cep` record (168 bytes, named `%03d_00.cep` at `0x1D96C0`): elevation and azimuth in degrees at `+0x48`/`+0x4C`. The azimuth points where the light travels, not towards the sun (checked against a PCSX2 capture of entry 117). | Car light at Env0 `+0xD0`; sun disc and glare at `+0x9DC`/`+0x9E0` with the same direction. The x sign still needs a track with an azimuth near ±90°. |
| Halos | Draws with `dw14 & 0x20` hold a square at the origin; the world pivot is an `UNPACK V4-32` to `0xFF` inside the packet. | Translated to the pivot and drawn as a crossed pair (GT4R does not billboard track geometry). |
| Subtractive blends | ALPHA `0x42`/`0x52` (tire marks, shadows). | Emitted as a blend towards black with alpha = texture luminance × vertex alpha. |
| Haze cards | Vertical `0x44` cards about 32 m tall cross the road with vertex alpha 0 on their top and bottom rows; Enthusia does not show them up close. | Dropped only when the card is vertical (absolute normal y ≤ 0.5); sloped road transitions with the same alpha profile are kept. |
| Object copies | Many BG06 objects exist in 2–4 copies with chained s windows (flag `0x200000`, window at `+0xE0` of the 0x100-byte parameter block). Some far copies overlap the near window. | One copy per window (the one containing the nearest centerline point); far duplicates whose vertices lie within 3.5 m of an overlapping object are removed. |
| Material animation | After the BG06 material table (`table + 64·n`): a u16 list of animated materials, count at `+0x7E`, then one 0x80-byte record per material from `+0x80`. Type at `+0`: 1 RGBA pulse, 2 UV scroll (dU, dV floats at `+0x28`/`+0x2C` per 59.94 Hz frame, multiples of 25/4096), 3 scroll + pulse, 4 2×2 or 4×2 bird atlas flip-book, 8 pivots (effect unknown), 9 pulse plus flare placement. 625 animated materials in 42 entries. | Scroll, pulse and atlas become palette (CLUT) animations, since GT4R has no UV scroll on tracks. |
| Covered sections | CSLE/FP zones of type 210 (tunnels, caves). | GT4R reads two light bytes per RNW4 vertex (sun A/255, sky B/127). Covered zones get sun 0 and a sky value from the RM ambient, with a 6 m ramp at the entrances; Env0 shadow floor `+0xAB8` = 0. |
| AI line | — | The first `.ad` point of a loop starts one sample after the finish line; otherwise GT4 assigns it almost a full lap and the AI turns around. The `.ad` file follows the format of official GT4R mod courses (slot 1 `ADLN`, sets 2–5). |
| Surface | Grip is set per wheel at `0x10CF7C` from a surface index (wheel word `>> 8` − 1, read by `fn_2712a0`) and the surface table at `0x39F948`: 38 entries of six floats (f0/f1 grip, f2 rolling resistance, f3 a force flag, f4/f5 bump period and amplitude). Grip = f0·x − f0 + f1 with x = 1.2 (0.81 on cobbles, index 0x14; 0.76 on snow, 0x16; checked against two PCSX2 savestates of Wintertraum). Relative to asphalt 0x02 = 100: cobbles 73, packed snow 68, rally dirt 78–83, highest 108 (0x13), lowest 43 (0x25). The index comes from the CSL block, not from collision triangles or textures: each section (64 + 80·i) holds at `+68` (table, strip count, base); each 16-byte strip is {lateral curve, height curve, range offset, count}; each 16-byte range is {s start, s end, layer, value}; index = value − 1 on layers 1–2. | RNW4 material per cell from the CSL strips (texture color only as a fallback): grip ≥ 105 % → 9, 95–104 % → 0, 85–94 % → 1, dirt (< 85 % with f2 ≥ 0.05) → 5 on the road and 3 on the edges, other low-grip surfaces (cobbles, packed snow) → 1, loose snow 0x17 → 5 with white smoke. GT4R grip per material: 0/7/8/10–12 100 %, 1 90 %, 9 110 %, 2–5 dirt compound, 6/20–22 wet 80 % (rejected: wet sounds, spray and dirt on the car). `surface = dirt` when dirt covers ≥ 40 % of cells. Tire smoke color per class comes from Env0 `+0x4D0 + 0x44·c`. |
| Track names | Pointer table at `0x279a48`, one per course index (entry − 112). | Mystic Caveway is 130 (index 18), reverse 180 (68); Loernseering is 127/178. |

Still open: animated traffic on the bridge of entry 117 (probably moved per object id near `0x1c3458`; GT4R would need animated mod course parts), the meaning of animation type 8 and bit 3, Wintertraum snow (with material 1 it drives like asphalt, does not slide like GT4's rally snow and lacks Enthusia's snow spray; next: loose material 5 with `surface = snow` and find what triggers GT4R snow particles), and entry 124, whose centerline does not close.

## Open questions

1. **Cornering:** repeat both exports with identical tires, assists and racing line. Compare speed and lateral acceleration at the same marker over several laps. Straight-line speed cannot establish cornering grip.
2. **Night water:** compare Marco Strada entries 121 (day) and 120 (night) from the same bridge. Locate the BG06 draw in [`escenario.py`](enthusia/tools/escenario.py). Check the view mask, TCC and TEST before editing textures. Is the geometry missing, or does the alpha test discard it?
3. **Exhaust sound:** trace an SDAT bank through [`sonido.py`](enthusia/tools/sonido.py). Compare the Pantera at matched rpm and load while changing only the exhaust bank. Record sample selection and any discontinuities during rpm sweeps.

When [contributing](CONTRIBUTING.md), report the revision, disc edition, entry, command, expected and observed results, limitations and what would disprove your interpretation. Share measurements or synthetic fixtures without game files.
