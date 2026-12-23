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
| `0x1C` | Minimum ground clearance in meters. GT4's ride height is 25–110 mm larger, so the exporter does not copy it | — |
| `0x20` | Rear fraction of static mass and downforce | [`gt4r`](enthusia/tools/aerodinamica.py) |
| `0x24` | Drivetrain (`int32`): 0 FR, 1 FF, 2 MR, 3 RR, 4 4WD | [`diferencial`](enthusia/tools/suspension_enthusia.py) |
| `0x30` | Downforce in kg-equivalent at 200 km/h | [`carga`](enthusia/tools/aerodinamica.py) |
| `0x64`, `0x7C` | Front and rear natural frequencies in Hz | [`escala_enthusia`](enthusia/tools/amortiguadores.py) |
| `0x84`, `0x8C`, `0x90`, `0x94` | Displacement in cc, red-line start, rev limit and idle speed in rpm | [`mecanica_auto`](enthusia/tools/importar.py) |
| `0x88` | Engine type (`int32`): 0 naturally aspirated, 1 and 6 turbo (difference unknown), 2 rotary, 3 turbo rotary, 4 supercharged, 5 hybrid | [`ASPIRACION`](enthusia/tools/importar.py) |
| `0xA4` to `0x164` exclusive | 24 pairs of engine speed (rpm) and torque (kgf·m) | [`potencia_max`](enthusia/tools/aerodinamica.py) |
| `0x168`, from `0x16C` | Number of gears (`u32`) and their ratios | [`mecanica_auto`](enthusia/tools/importar.py) |
| `0x18C`, `0x190` | Reverse and final drive ratios | [`mecanica_auto`](enthusia/tools/importar.py) |
| `0x194`, `0x1A0` | Limited-slip level 0–4 (`int32`) of the driven axle (front on 4WD), and of the rear axle on 4WD | [`diferencial`](enthusia/tools/suspension_enthusia.py) |
| `0x1AC`, `0x1B4` | 4WD only: center differential (`int32`: 1 viscous or passive, 2 Torsen, 5 active) and fraction of torque sent to the rear | [`diferencial`](enthusia/tools/suspension_enthusia.py) |
| `0x1B8`, `0x1BC` | HUD tachometer (`int32`): end of scale (0 on 20 cars) and red-zone start | [`mecanica_auto`](enthusia/tools/importar.py) |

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
INI=enth_cars/cars/enth_dauer_eb110.ini
diff -u "$OUT/donor/$INI" "$OUT/original/$INI"
```

Exports are grouped in one `enth_cars` mod. Expect `diff` to exit with status 1 for differences. In both tests the donor was `_3000gt_mr_95`. The default export added `[body] cd = 0.33`, `frontal_area_m2 = 1.637` and stock `[raw.RACINGMODIFY]` bytes `0x0F = 13` and `0x12 = 20`, plus their limits. The adjusted `cd` compensates for GT4's air density and induced drag. The axle bytes encode quantized coefficients, not kilograms.

## 4. Check the wing separately

The Enthusia force routines use speed and the vehicle record without reading the wing animation. In GT4R, `rules_chassis.cpp` scales the moving wing's rear contribution using `RACINGMODIFY +0x1C`. That byte is zero for this donor. The wing still moves, but it adds no second load. Check the byte again before extrapolating to other donors or cars.

On GT4 PAL with GT4R 0.2.2, the AI drove Test Course in isolated profiles. The wing was folded at 29 mph and deployed at 162 mph in both variants. The speed comparison measures the combined export settings; the coefficient check explains the wing behavior.

| Observation | Donor aerodynamics | Enthusia conversion |
|---|---:|---:|
| 25 s | 260.7 km/h | 260.6 km/h |
| 60 s | 322.3 km/h | 319.8 km/h |
| 98 s | 331.0 km/h | 327.9 km/h |
| Peak recorded | 332.6 km/h | 329.4 km/h |

## Car data reference

Counts cover the 211 race models of the US disc. Field meanings come from comparing all cars with their known specifications, unless an executable address is given.

### Master table: entry 108

`D001` entry 108 is a container (signature `0x1000FC87`, count at `+0x08`, offset/size pairs from `+0x0C`) with one 192-byte record per car, in entry order from 312. The executable calls it `ShashuInfo`. [`shashu_info`](enthusia/tools/importar.py) reads it.

| Offset | Type | Meaning |
|---|---|---|
| `0x14`, `0x16` | `u16` | Manufacturer (46 values) and model year |
| `0x1A`–`0x28` | `u16` × 8 | Length, width, height, wheelbase, front and rear track (mm), mass (kg), displacement (cc) |
| `0x2A`, `0x2C` | `u16` | Maximum power in PS and kW; 0 when the card uses another unit |
| `0x34`, `0x3C` | `u16` | Engine speed at maximum power and torque |
| `0x40`, `0x44` | `u16` | Front and rear tire width (mm; 0 on some race cars) |
| `0x48` | `u8` | Country: 0 US, 1 Germany, 2 Japan, 3 France, 4 UK, 5 Italy, 6 Sweden, 7 Korea |
| `0x49` | `u8` | Open car (25 cars) |
| `0x4C`, `0x4D` | `u8` | Class (0 competition, then A, B, C, D, E, N) and segment (7 is competition, 20 cars) |
| `0x52`, `0x53` | `u8` | Automatic transmission; number of seats |
| `0x55`, `0x56` | `u8` | Engine layout (0 inline, 1 V, 2 flat, 4 rotary, 5 hybrid) and cylinders or rotors |
| `0x57`–`0x59` | `u8` | Aspiration, drivetrain, gears |
| `0x5A`–`0x5D` | `u8` | Tire aspect ratio and rim diameter (inches), front then rear |

Entry 110 is a 211 × 46 byte matrix, cars by tracks, with values from `0x1E` to `0x50`. It may be a difficulty or points table; no code reading it has been located.

### Light and exhaust points in the model

Each `CA06` model has 16 records of 16 bytes between `96 + u32(0x7C) + 64 × materials` and `96 + u32(0x80)`: three floats and a tag. Byte 1 of the tag is the type.

| Type | Meaning | Points | Cars |
|---|---|---:|---:|
| 0 | Halogen headlamp | 408 | 153 |
| 3 | Xenon headlamp | 232 | 84 |
| 1 | Tail lamp | 486 | 202 |
| 2 | Exhaust outlet | 322 | 205 |
| `0xFF` | Untyped; on 450 they are the tail lamps and on 473 the exhaust | 11 | 7 |

Every car has type 0 or 3; four have both. Four exhaust records are wrong on the disc itself (353, 377, 463, 503): they sit 30 to 95 cm from the body, against 9.5 cm at most elsewhere. The exporter drops outlets more than 12 cm from the mesh and looks for the pipes in the geometry instead. [`puntos_ca06`](enthusia/tools/importar.py) reads the table.

### Engine sound banks

Entries 2869–3712 hold four banks per car: `2869 + 4k + variant` for race entry `312 + k`. Two tables, engine at `0x00` and exhaust at `0x140`, have up to ten `<fI4fII>` records: reference rpm, sample index, fade-in start and end, fade-out start and end, and two unknown integers. An end of −1 closes the table. Curves from `0x2A0` on are not converted.

`SDAT` starts at `0x800` with the sample count at `+4` and 32-byte descriptors from `0x810` (start and length in 16-byte blocks, then Hz). Samples are PS-ADPCM with **only the first byte of each block XORed with `0xFF`**. All 844 banks convert with [`sonido.py`](enthusia/tools/sonido.py). Assigning the four variants to GT4R's four exhaust stages by order is our choice.

### What the car conversion had to correct

Checked in GT4R with GT4 PAL. The brake comparison uses seven PCSX2 GS dumps of three cars plus the Odyssey.

| Symptom in GT4R | Cause | Conversion |
|---|---|---|
| Brake lights too red | The lit texture already carries its color (orange on the R34 and EB110), and we multiplied it by red. | Neutral factor. Mean color of the lit pixels: R34 (237, 32, 24) → (237, 96, 51), against (229, 79, 48) in PCSX2; EB110 (168, 25, 18) → (168, 71, 22), against (196, 108, 85). Ambient light differs between the two games. |
| Brake lights always on with `lighting_shading = full` | GT4R 0.3.0 and earlier paint every additive primitive of a mod's GLB as a constant glow, whatever the pedal does. | The material also gets `addByFrameAlpha`, which that pass skips; the original lighting looks the same. Reported upstream as [#758](https://github.com/matt-pulsipher/GT4-revisited/issues/758), with a fix proposed in [#764](https://github.com/matt-pulsipher/GT4-revisited/pull/764). |
| License plates burnt out or tinted red at night | Same glow, plus plate lamps wider than 36 cm taken for tail lamps. | Same flag, and a wider test for centered lamps. It changes 16 of 211 cars, nine of them not yet viewed in game. |
| Dark ring floating around the tires | On most cars with a separate tire texture it is a strip, the tread shoulder, not the sidewall. Flattened onto GT4R's tire, it hung in the air. | Only circular textures are used as sidewalls: 7 of 211 cars. It changed 22 of the 92 exported cars. |
| Red zone up to 4,300 rpm wide | We copied the HUD's end of scale (`+0x1B8`) into GT4's tachometer. | GT4R picks the dial from the rev limit, as GT4 does; only the red-zone start is written. |
| Odyssey headlights white in races | They are smoke gray on track and bright only in the car selector, whose studio light adds a reflection. | Lens material on 351 and 497. **Do not use the selector to judge brightness**; compare race captures. |

The EB110's unlit rear lens is still darker and redder than in Enthusia.

## Track rendering notes

Measured on the US disc with GT4 PAL and a GT4R build that loads mod AI lines from the virtual filesystem. The visibility, light, glass, obstacle and spin notes were checked with the official 0.2.3-nightly.20261221 on Linux; they come from the executable, the disc and GT4R captures, and **have not been compared with Enthusia running in PCSX2**. The Marco Strada night, dirt and AI-under-bridges notes were checked with GT4R 0.3.0. Executable addresses refer to SLUS-20967. [`autumn_hill.py`](enthusia/tools/autumn_hill.py) applies all of these to every exported track; [`tests/test_track_effects.py`](tests/test_track_effects.py) covers the parsers with synthetic data.

| Topic | Disc or executable observation | GT4R conversion |
|---|---|---|
| Fog | `0x1e7490`, `0x135318`, `0x2619b0`: linear fog between `2.55·(100−id4)` at `id3` m and `2.55·(100−id6)` at `id5` m (CSLP/RM ids; 0–2 are the fog color). | GT4R fog is hyperbolic. Far density `b = (100−id6)/100`, distance `A = (id3+id5)/4` to match the midpoint; no fog when `id6 = 0`. `id4` has no equivalent. |
| Sun | Section 2 `cep` record (168 bytes, named `%03d_00.cep` at `0x1D96C0`): elevation and azimuth in degrees at `+0x48`/`+0x4C`. The azimuth is the **sun's position**, measured from +Z towards +X: direction to the sun = (cos e·sin a, sin e, cos e·cos a). **Correction:** we previously said it points where the light travels. The sky halo matches it on entries 119 (−51.7° both), 123 (−76.4° vs −76.9°) and 132 (−9.0° both), and baked vertex colors agree on 115, 116, 122, 128 and 129. The code that reads it has not been located. | Car light at Env0 `+0xD0`; sun disc and glare at `+0x9DC`/`+0x9E0` with the same direction. |
| Halos | Draws with `dw14 & 0x20`, and every material of animation type 8 or 9, store geometry around the origin; the world pivot is an `UNPACK V4-32` to `0xFF` inside the packet. VU1 microcode from `0x370554` places it and fades it by `max(0, 1 − w_clip·k)`, with k in the pivot's w. That it also turns towards the camera is an inference. | Translated to the pivot; centered squares are drawn as a crossed pair (GT4R does not billboard track geometry). The distance fade is not reproduced. |
| Subtractive blends | ALPHA `0x42`/`0x52` (tire marks, shadows). | Emitted as a blend towards black with alpha = texture luminance × vertex alpha. |
| Haze cards | Vertical `0x44` cards about 32 m tall cross the road with vertex alpha 0 on their top and bottom rows; Enthusia does not show them up close. | Dropped only when the card is vertical (absolute normal y ≤ 0.5); sloped road transitions with the same alpha profile are kept. |
| Object visibility | Each BG06 object has one window `[a, b, c, d]`, faded in from a to b and out from c to d, loaded at `0x25f250` and applied at `0x25d880`. Flags at `+0x50` of its 0x100-byte parameter block choose the kind, tested in this order: `0x10000` (`+0xA0`) straight-line distance to the camera; `0x200` (`+0x5C`/`+0x60`) the same with two values; `0x100000` (`+0xD0`) distance along the track; `0x80000` (`+0xC8`/`+0xCC`) the same with two values; `0x200000` (`+0xE0`) camera position on the lap. The last one is always in meters of the **forward** layout: `0x108d40` mirrors it on reverse entries. Fixed nodes use one list per 10 m cell in the `PVC` section. **Correction:** our notes previously covered only the `0x200000` windows and removed far duplicates by geometry. | [`visibilidad.py`](enthusia/tools/visibilidad.py) writes `Vls0` lists in slots 2, 3, 4 and 8 (10 and 14 with the wet reflection), one viewpoint every 10 m. This removed backdrops that blocked the road on 115, 118 and 131, floating trees and white planes on 127, a veil in 128's tunnel and fog triangles on 129. GT4R does not fade by distance, so objects switch at half opacity. |
| Material animation | After the BG06 material table (`table + 64·n`): a u16 list of animated materials, count at `+0x7E`, then one 0x80-byte record per material from `+0x80`. Type at `+0`: 1 RGBA pulse, 2 UV scroll (dU, dV floats at `+0x28`/`+0x2C` per 59.94 Hz frame, multiples of 25/4096), 3 scroll + pulse, 4 2×2 or 4×2 bird atlas flip-book, 8 pivoted geometry (not animated, see Halos), 9 pulse plus pivot. 625 animated materials in 42 entries. | Scroll, pulse and atlas become palette (CLUT) animations, since GT4R has no UV scroll on tracks. |
| Light along the lap | CSLP/RM curves: id 20 is the opacity of the car's sun shadow (0 under tunnels, bridges and buildings), ids 9–11 the car's main light, ids 17–19 its tint, id 13 an overall level. CSLE/FP zones of type 210 mark tunnels and caves. | GT4R reads two light bytes per RNW4 vertex (sun A/255, sky B/127). Sun = id 20; sky = light × tint against the lap's 90th percentile, capped by id 13, averaged over 20 m. The averaging and normalization are our choices. Without id 20, type 210 zones get sun 0 with a 6 m ramp. Env0 `+0xAB4` and `+0xAB8` = 0. |
| AI line | — | The first `.ad` point of a loop starts one sample after the finish line; otherwise GT4 assigns it almost a full lap and the AI turns around. Point-to-point lines are no longer treated as loops and end 30 m before the road does: GT4R gives distance 0 to a point with no road under it, and one such point at the end sent cars into the wall about 400 m into 136–151. With `drive=auto`, all 21 open entries (132–151 and 182) now reach the finish. The `.ad` file follows the format of official GT4R mod courses (slot 1 `ADLN`, sets 2–5). |
| Surface | Grip is set per wheel at `0x10CF7C` from a surface index (wheel word `>> 8` − 1, read by `fn_2712a0`) and the surface table at `0x39F948`: 38 entries of six floats (f0/f1 grip, f2 rolling resistance, f3 a force flag, f4/f5 bump period and amplitude). Wheel `+0x70` = f0·x and `+0x74` = f0·x − f0 + f1, where x depends on the car or its tires (see the table below). The index comes from the CSL block, not from collision triangles or textures: each section (64 + 80·i) holds at `+68` (table, strip count, base); each 16-byte strip is {lateral curve, height curve, range offset, count}; each 16-byte range is {s start, s end, layer, value}; index = value − 1 on layers 1–2. **On reverse layouts** the strips are mirrored but the ranges are not shifted: a range belongs to the line that closes its strip, and the strip without ranges is the first instead of the last. | RNW4 material per cell from the CSL strips (texture color only as a fallback): relative grip ≥ 105 % → 9, 95–104 % → 0, 85–94 % → 1, dirt (< 85 % with f2 ≥ 0.05, plus 0x0C and 0x10) → 5 (see Dirt circuits), snow 0x16/0x17 → 5 with white smoke, cobbles 0x14/0x15 → see Wet cobbles. `surface = dirt` or `snow` when that class covers ≥ 40 % of cells. Tire smoke color per class comes from Env0 `+0x4D0 + 0x44·c`. |
| Wet tracks | Indices 0x01, 0x03, 0x05, 0x07, 0x0A, 0x0D, 0x19 and 0x1F replace 0x00, 0x02, 0x04, 0x06, 0x09, 0x0C, 0x18 and 0x1E on wet tracks: 120/121 and 124/123 have the same strips with these swapped. Only 0x01 was read in memory. Wet entries: 120/171 (Marco Strada night), 124/175 (Tsukuba) and 135 (time-attack bridge, from the table only). | Each wet index takes the class of its dry partner; GT4R supplies the wet grip through `[conditions] road = wet`, the wet flag on RNW4 triangles (bit 1 of `+0x07`) and the spray of `crs/tsukuba_wet`. Braking 38–10 km/h with the same car: 0.999 g on entry 124 and on GT4's own wet Tsukuba, 1.70 g on dry Tsukuba. |
| Dirt circuits | On Mystic Caveway (130/180) the central strip from 245 to 1,552 m is index 0x04, with almost tarmac grip (0.978), under a dirt texture. | It became asphalt on 77 % of the road, so grip and sound changed in patches. On 130, 131, 154 and their reverses, firm or unlabeled cells with a dirt texture are now material 5, and so are the edges: nothing on screen marks them as gravel. This departs from Enthusia's grip on purpose. Same car on 130: 0.790 → 0.666 g accelerating and 1.718 → 1.057 g braking, against 0.666 and 1.074 on GT4's Grand Canyon. |
| Wet cobbles | Wintertraum's cobbles throw water from the tires. | GT4R's wet surface sprays but has no bumps, and material 1 bumps but does not spray. One road row in three is material 12 with the wet flag; the others stay on material 1. This is a conversion choice. Braking 50–10 km/h drops from 1.405 to 1.276 g. |
| Wet asphalt look | On 124/175 the pavement (TEST `0x250000`) is almost black (about 4/255). A sky hemisphere below the ground, blended with ALPHA `0x58`, supplies most of the visible brightness. | Hemisphere in slot 50, pavement mask in slot 13. Near the car: 39/42/41 against 30/34/33 in PCSX2 (7/5/2 before). The vertical streaks of the floodlights are missing. |
| Marco Strada at night | On 120/171 the pavement uses the same TEST `0x250000` but is not nearly black. Its texture alpha holds the puddles and joints. Enthusia also **models reflections below the road**: lamp streaks, the clock and signs, with ALPHA `0x58` (`Cs·Ad + Cd`) and TEST `0x333001`, which always passes the depth test. | GT4R does test depth, so those reflections stayed buried. They now go to the mirror scene (slot 9), and the pavement mask (slot 13) keeps the alpha pattern instead of its average. The mask reaches 45 m from the centerline and 1.2 m in height; tighter limits left dry patches in the squares. The covered gallery stays dry because its floor is a different draw on the disc. |
| Night sea | Texture 340 on 120/171 is only a ripple, scrolled and added (ALPHA `0x48`) to the clear color. Enthusia fogs it before adding, so the sea brightens with distance. | True addition as a scrolling screen, over a base in the clear color that receives the fog. It reads about 30–39 out of 255, against 62–67 in PCSX2, from different camera positions. |
| Rotating light beams | The lighthouse and rotating lamps on 120/171 (texture 410) add light with dim vertex colors. | Converting them to a normal blend painted black beams. GT4R does support true addition on animated models, so they keep ALPHA `0x48`. Static additive layers on these two entries use an equivalent blend with luminance as alpha. |
| Painted shadows | Tree shadows on 131 (texture 126) have a maximum alpha of 0.57 and a test threshold of 0.75 with AFAIL `RGB_ONLY`: they never write depth. | GT4R drew them before the terrain transitions, which covered them in pieces. Blends whose alpha can never pass the test are now drawn last. |
| Sky layer order | Blended sky layers without depth writes can carry an alpha test that has no effect on color. | GT4R split each layer in two by that test and shuffled clouds and mountains, leaving a straight edge on 131. The test is removed there, except on additive halos (117, 126) and layers followed by an unblended one (153). |
| Start and finish | Table at `0x37FF90`, one pointer per course index: a point before the start, start, (split, split − 100) pairs, finish. On loops the finish repeats the start. | Dragon Range uphill (132) runs from 670 to 5,715.4 m and downhill (182) from 408.3 to 5,453.5 m: 5,045 m each. |
| Reflection under façades | Some two-pass (0x202) draws put an environment pass first and the façade (ALPHA `0x44`) over it, so it only shows through glass. There are two variants. Additive (ALPHA `0x48`): 115, 116, 118, 119, 128 and their variants. Opaque (ALPHA 0, TEST `0x05060b`), which also writes depth: seen on 116 and 126. | The additive pass is skipped: GT4R added it on top and turned distant walls white. This loses the faint reflection in those windows. The opaque pass is now drawn as an opaque base; exporting it as an additive reflection left hollow buildings. |
| Sky background | BG06 `+0xC0` is the frame's clear color, copied by `0x25f5d0` and used at `0x1363c8`. It is not the fog color. On entry 117 it is (123, 155, 232), the value found in four PCSX2 GS dumps. | Drawn behind every sky layer, also below the horizon. |
| Moving objects | Routine `0x1c2f60`. The 0x100-byte parameter block of each object (pointer at PC `+0x10`, first object at BG06 `+0x18`) holds at `+0xB0` the mode (0 repeat, 1 back and forth), `+0xB4` the phase speed (per second, cycle 1024) and `+0xB8`/`+0xBC` the start and end offsets on local Z. On 117, four cars (45, 60, 60 and 90 km/h) and four buses. Also present in 118, 119, 128, 129, 168, 169, 170, 179, 185 and 189. | [`moviles.py`](enthusia/tools/moviles.py): slot 1 becomes an MDLS with one script per object; no engine change. Measured on 117: 44.8 and 59.8 km/h for the 45 and 60 km/h cars. Motion was seen on 117, 118 (birds), 119 (horse cart) and 128 (elevators) only. These objects draw after the scenery. The starting phase (541 frames) was only checked for the 117 cars. |
| Spinning objects | `+0xC0` of the same parameter block is a speed in **turns per second** about the object's local Z axis, centered on the node origin (`0x1c316c`: angle += `C0`·2π/60 per frame). Found on 115, 116, 118, 120, 127, 134 and 154. | One script per object with draw command `0x48`. Rotation was seen in GT4R on 118, 120 and 127. It is barely visible on 116 (0.01 turns/s) and unchecked on 115, 134 and 154. The starting angle has not been measured. |
| Obstacles on the road | CSL sub-block `CSLW/HO`: count at `+0x30`, then 32-byte records from `+0x40`: type, s, x, z; type 0 is a post (radius at `+0x10`), type 1 a box (bounding radius, length, width, heading; the length runs along (cos h, −sin h)). | Closed RNW4 walls on 115, 118, 123, 131, 166, 169, 174 and 181. Before this, cars drove through the arch on Victoria Garden. |
| Kerbs and grass | Surface `0x18` is kerb, `0x09` grass and `0x0B` gravel. | On paved tracks: materials 1, 2 and 3, as in GT4's `crs/tsukuba`. Grass previously behaved like gravel. Grip and sound have not been compared with Enthusia. |
| Scrolling screens | Advertising screens on 128 use UV scroll (type 2). | Palette animation reduces them to 16×16, so slow scrolls on small detailed faces use two key shapes and draw command `0x4C`. Materials 806–808 (scroll plus pulse) are still 16×16. |
| Mirror sky | — | GT4R clips the mirror view at 120 m (60 m in split screen). Slot 24 holds a 45 m copy of the sky dome; the 300 m one left a black sky in the mirror. |
| Coplanar reflections | — | GT4R separates coplanar layers in depth only within one node. The `0x58` pavement reflection now sits in the node of its base; elsewhere it vanished in whole cells and the road changed brightness abruptly (129). |
| Falling snow | GS dumps of Wintertraum show white sprites (228/255, alpha 0.34, median 2.6 pixels) around the camera. | [`nevada.py`](enthusia/tools/nevada.py) recreates it with world-fixed flakes in a corridor along the track, drawn within 50 m of a car (`--copos 0` disables it). Flake size, speed and wind were tuned by eye, not read from the disc. Cost with six cars: 6.38 to 6.73 ms per frame. |
| Track names | Pointer table at `0x279a48`, one per course index (entry − 112). | Mystic Caveway is 130 (index 18), reverse 180 (68); Loernseering is 127/178; Wintertraum is 119; Wild West Enduro is 154 (index 42). Entry 184 (its reverse) has no scenery and cannot be exported. |

Of the 70 track entries (113–154 and 164–191), 69 export; only 184 fails. Most reverse variants have not been reviewed visually.

### Surface grip read from memory

Wheel records from PCSX2 savestates match the executable's table. In time attack the player's four 0xF0-byte wheel blocks started at `0x1535a10`; in a Wintertraum race they were at `0x1536e60`. The table's formula gives exactly these values:

| Surface | Index | x | `+0x70` | `+0x74` |
|---|---|---:|---:|---:|
| Tsukuba, dry | 0x00 | 1.20 | 1.200 | 1.150 |
| Tsukuba, wet | 0x01 | 1.20 | 1.104 | 0.984 |
| Route de la Seine | 0x02 | 1.20 | 1.164 | 1.114 |
| Wild West Enduro, dirt | 0x0C | 1.15 | 0.978 | 0.828 |
| Wild West Enduro, edge | 0x08 | 1.15 | 0.920 | 0.820 |
| Wintertraum, cobbles | 0x14 | 1.20 | 0.960 | 0.810 |
| Wintertraum, snow | 0x16 | 1.20 | 0.960 | 0.760 |

At x = 1.2, wet Tsukuba has 14 % less grip than dry and Wintertraum's snow 34 % less.

**Snow in GT4R.** Particles and grip follow the material under each wheel, not `surface`. With the snow on material 5, an Impreza Rally Car '99 measured 0.592 g accelerating, 1.134 g braking and 0.785 g lateral. GT4's Chamonix, with its whole road forced to material 5, gave 0.615, 1.141 and 0.790. The project owner raced Wintertraum for two laps against one AI car and approved the handling, fog, AI line, façades and water spray.

**Reverse layouts.** Before the strip fix, part of the road was dirt on several reverse tracks (31 % of cells on 173–175, 40 % on 176/190). Sampled at the same positions, reverse and forward surfaces now agree on 91–100 % of points.

**Performance.** With six cars and GT4R's `--benchmark` (canonical settings), the visibility lists and the other changes together lowered mean frame time on all five tracks measured: 116 from 6.46 to 5.23 ms, 127 from 5.62 to 5.07, 117 from 5.50 to 5.26, 128 from 6.55 to 5.65 and 119 from 5.80 to 5.53. Two runs each; one outlier (8.36 ms, old version, 128) was dropped.

**Provisional: the smoke aircraft on 127.** Löwenseering's planes with colored smoke are exported with their original path, about 20 s per pass, visible between 6,000 and 7,500 m. The project owner remembers them only on the first lap. We have not found that condition, so they appear on every lap. Their starting phase is unchecked, and thin dark lines beside the smoke are unexplained.

**AI on crests.** GT4R plans corner speed and braking as if the road were flat. At speed v on a crest of vertical curvature k, a car loses v²·k of its weight, so the limit drops from v² = a·R to v² = a / (1/R + a·k/g). On Pacific Gateway Reverse (177), a corner crowns a 23% climb at s ≈ 2,620 m. Cars entered at 126 km/h, ran wide and stopped against the outer wall. The exporter now writes two standard per-point `.ad` fields on such corners: the speed offset (`+0x02`, km/h) from that formula with a = 1.2 g, and 50% more braking distance (`+0x01`, percent).

| 177, six cars per race | Laps | Stopped, total | Spins per lap | Wall hits per lap | Mean lap |
|---|---|---|---|---|---|
| Street cars, no correction | three 300 s races | 171 s | 5.0 | 6.7 | 135.9 s |
| Street cars, speed only | three 300 s races | 0 s | 0 | 1.7 | 121.5 s |
| Supercars, speed only | 144 | 34 s | 0.38 | 2.7 | 111.5 s |
| Supercars, speed and braking | 144 | 4 s | 0.02 | 2.2 | 110.8 s |

The supercar grid is one the project owner raced, where a Cizeta V16T kept getting trapped. Once a car is in that pocket, GT4R's recovery (reverse, forward, repeat) aims through a wall corner. The export prevents the mistake; it does not change the recovery. Speed and braking together changed 29 of 35 tracks, with no general regression over two 240 s races per version. Victoria Garden Reverse went from 23 to 7 s stopped. Marco Strada at night went from 10 to 26 s over 12 races, which is inconclusive; its reverse was already bad (126 to 140 s). See AI in the wet for the later fix.

**AI under bridges.** Edge of the Road (131) crosses itself: s = 580 m passes over the tunnel at s = 827. GT4R finds the road under each `.ad` point from above, so the point in the tunnel received the distance of the bridge. Every car hit the fence at s ≈ 808 on every lap, and GT4R discarded both overtaking lines because their distances no longer increased. The exporter no longer places line points where another stretch passes overhead. Of 35 tracks, only 131 was affected. The Pick Up's lap went from 149.4 to 139.5 s and its wall hits from 1.0 to 0.

**AI in the wet.** On Marco Strada at night every car hit the same wall at s ≈ 520 on every lap. There were two causes. The line fit allowed 0.4 m of error, enough to merge the gallery and the tighter corner after it into one 77 m arc. GT4R's built-in drivers also corner too fast for a wet road. Either fix alone was not enough. Entry 120 now uses a 0.3 m fit and 85 % corner speed; 171 needs 0.2 m and 75 %. The rest of the driver set is the one used on snow. Nine rally cars driven one at a time, then a grid of six, 200 s each; wall hits per lap:

| Entry | Alone, before | Alone, after | Grid, before | Grid, after | Mean lap, alone |
|---|---:|---:|---:|---:|---|
| 120 | 4.31 | 0 | 4.40 | 0.73 | 58.0 → 58.8 s |
| 171 | 3.81 | 0 | 3.87 | 0.13 | 61.0 → 63.1 s |

The project owner then raced it and approved the reflections, sea, lighthouse and AI. Contacts in traffic remain, mostly at the exit of the chicane on 120 (s ≈ 1,000).

**AI on dirt.** With `--pilotos-icerace`, dirt circuits use the four driver sets of Ice Arena unchanged. Ten cars, 330 s, wall hits per lap with the built-in drivers and with Ice Arena's: 2.2 → 0.6 on 130, 0.7 → 0.1 on 180, 3.5 → 2.5 on 131 and 4.3 → 4.0 on 181. Laps were 1 to 10 s faster. On 181 two cars got worse, and 3 to 5 hits per lap remain.

**AI on snow.** GT4R's built-in drivers took Wintertraum's first corner (radius 67 m) at 98–104 km/h, about 1.2 g, on a surface that gives about 0.8 g. `--pilotos-icerace` (formerly `--pilotos-nieve`, still accepted) reads the second driver set from your own GT4 `crs/icerace.ad` and changes two bytes: corner speed (byte 1) to 75 and steering response (byte 3) to 40. No GT4 table is included here. The two overtaking lines also get a 30 m moving average: clipping them to the road edge had created a false 23 m arc. With both changes, 18 rally cars per direction over 200 s:

| Entry | Cars hitting a wall in the first 300 m | Wall hits per lap | Mean lap |
|---|---|---|---|
| 119 | 8 → 1 | 6.9 → 1.4 | 90.9 → 90.5 s |
| 170 | 14 → 1 | 12.7 → 1.0 | 92.8 → 91.3 s |

These figures come from GT4R's simulation without graphics (a fork build from 2026-12-20, GT4 PAL). The project owner then raced Wintertraum and Pacific Gateway in the official 0.2.3-nightly.20261221 and approved both. Snowy tracks skip the crest correction. These changes are GT4R conversion choices, not Enthusia behavior.

Still open: wall hits on Edge of the Road Reverse, what limits the aircraft on 127 to the first lap, the starting angle of spinning objects, straight cuts in GT4R's snow cloud, and floodlight streaks on wet Tsukuba.

## Open questions

1. **Cornering:** repeat both exports with identical tires, assists and racing line. Compare speed and lateral acceleration at the same marker over several laps. Straight-line speed cannot establish cornering grip.
2. **Night sea brightness:** the missing water on Marco Strada at night (120) is solved, but it is darker than in PCSX2. Capture both games from the same bridge and compare the sea row by row. Is the difference in the fog, the ripple or the clear color? See Night sea in the [track notes](#track-rendering-notes).
3. **Exhaust sound:** trace an SDAT bank through [`sonido.py`](enthusia/tools/sonido.py). Compare the Pantera at matched rpm and load while changing only the exhaust bank. Record sample selection and any discontinuities during rpm sweeps.

When [contributing](CONTRIBUTING.md), report the revision, disc edition, entry, command, expected and observed results, limitations and what would disprove your interpretation. Share measurements or synthetic fixtures without game files.
