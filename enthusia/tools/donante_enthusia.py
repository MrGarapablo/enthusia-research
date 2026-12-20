#!/usr/bin/env python3
"""Selección automática de donante de GT4 PAL para los 211 coches de Enthusia.

Puntúa cada coche del disco de GT4 por tracción, categoría (calle/competición),
descapotable, cotas (altura, largo, batalla), peso, época, número de marchas y
autoblocante de serie, evitando emparejamientos malos (p. ej. G500L con SL500 o
Touareg con Golf R32).

    python -B enthusia/tools/donante_enthusia.py "Enthusia PR.iso" "Gran Turismo 4.iso" gt4tool --informe salida/enthusia/donantes_211.md
"""
import argparse
import math
import re
import struct
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "enthusia" / "tools"))

from enthusia_bin import Enthusia  # noqa: E402
from importar import shashu_info  # noqa: E402
from pantera import ficha  # noqa: E402
from suspension_enthusia import LSD_NIVEL, diferencial  # noqa: E402

TRACCION_ENTH = ("FR", "FF", "MR", "RR", "4WD")
TRACCION_GT4 = {0: "FR", 1: "FF", 2: "4WD", 3: "MR", 4: "RR"}

# Patrones para detectar descapotables (norma piloto-descapotables.md).
RE_DESCAPOTABLE = re.compile(
    r"(roadster|spider|spyder|cabrio|convertible|barchetta|s2000|cappuccino|beat\b|caterham|"
    r"super\s*7|sprite\b|mgb\b|mgf\b|elise|speedster|ac\s*cars|cobra\b|viper\s*rt|miata|mx-5|"
    r"mr-s|mr2\s*spyder|sl\d{3}|slk|z3\b|z4\b|boxster|tt\s*roadster|350z\s*roadster|open\b|"
    # Sin 2cv: el techo de lona va cerrado y GT4R no enseña el piloto.
    r"pluriel|figaro|az-1|pajero\s*io|jeep|wrangler)",
    re.IGNORECASE,
)
RE_COMPETICION_GT4 = re.compile(
    r"(race|rally|lm_|jg|dtm|touring|gt300|gt500|gt1|gt2|gt3|gto_rc|rc_|_rc\b|wrc|f1|"
    r"procar|alms|le_mans|787b|gt_one|r8_|r390|r89c|r92cp|sauber|minolta|pescarolo|"
    r"bentley_speed|audi_r8|chaparral|formula|escudo|pikes|s2000_lm|nsx_lm|rx7_lm|"
    r"camaro_lm|ford_gt_lm|pagani_zonda_lm|impreza_rally|lancer_evo.*rally|delta_s4|"
    r"stratos_rally|205_turbo_16_evo|rs200_rally|quattro_rally|clio_trophy|cup_car|"
    r"motul|calsonic|xanavi|woodone|au_cerumo|esso|denso|castrol|takata|raybrig|"
    r"arta|loctite|pennzoil|cusco|wedssport|amemiya|mugen_s2000|spoon_.*race|"
    r"abt_tt|clk_touring|opel_astra_race|calibra_touring|155_25_v6_ti|vauxhall_astra_race|"
    r"m3_gtr_alms|mclaren_f1_gtr|viper_gtsr_team|corvette_c5r|camaro_race|gillette|pajero_evo_sp)",
    re.IGNORECASE,
)
# Descapotables de GT4 cuyos labels no siempre llevan la palabra explícita.
DESCAPOTABLES_GT4_EXTRA = {
    "ac_cars_427_sc_66", "alfa_spider_duetto_66", "spider_duetto_66",
    "autobianc_a112_abarth_79", "bmw_z4_03", "caterham_7_fb_02",
    "chevrolet_corvette_c1_54", "chrysler_prowler_02", "daihatsu_copen_active_02",
    "daihatsu_copen_detach_02", "daihatsu_midget2_d_98", "dodge_viper_srt10_03",
    "fiat_barchetta_00", "honda_beat_91", "honda_beat_f_92", "honda_beat_z_93",
    "honda_s500_63", "honda_s600_64", "honda_s800_66", "honda_s2000_99",
    "honda_s2000_01", "honda_s2000_03", "honda_s2000_eu_99", "honda_s2000_eu_01",
    "honda_s2000_eu_03", "honda_s2000_us_99", "honda_s2000_us_01", "honda_s2000_us_03",
    "honda_s2000_typev_00", "honda_s2000_typev_01", "honda_s2000_typev_03",
    "jaguar_e_type_61", "lotus_elan_s1_62", "lotus_elise_00", "lotus_elise_111r_04",
    "lotus_elise_111s_03", "lotus_elise_sport190_98", "lotus_elise_type72_01",
    "mazda_mx5_89", "mb_300sl_54", "mb_sl500_98", "mb_sl500_02", "mb_sl55_amg_02",
    "mb_sl600_98", "mb_sl600_04", "mb_sl65_amg_04", "mb_slk230_98",
    "mg_mgf_97", "mg_tf160_03", "mgf_vvc_97", "nissan_350z_roadster_03",
    "opel_speedster_00", "opel_speedster_turbo_00", "peugeot_206_cc_01",
    "plymouth_prowler_02", "shelby_cobra_427_67", "sl500_02", "sl55_amg_02",
    "sl600_04", "sl65_amg_04", "suzuki_cappuccino_91", "suzuki_cappuccino_95",
    "toyota_mr_s_99", "toyota_mr_s_v_02", "mr2_spyder_v_02", "triumph_spitfire_74",
    "tvr_griffith_500_94", "tvr_tamora_02", "tvr_tuscan_speed6_00",
    "tvr_v8s_91", "vauxhall_vx220_00", "vauxhall_vx220_turbo_00",
}


_ROMANOS = str.maketrans({
    "\u2160": "I", "\u2161": "II", "\u2162": "III", "\u2163": "IV",
    "\u2164": "V", "\u2165": "VI", "\u2166": "VII", "\u2167": "VIII",
})


def _limpiar_nombre_enthusia(raw: bytes) -> str:
    """Decodifica un nombre de SLUS_209.67 (Shift-JIS con romanos y escapes @ de Konami)."""
    s = raw.decode("cp932", errors="replace").strip()
    s = s.translate(_ROMANOS).replace("\u221e", "Infini")
    s = s.replace("@u", "u").replace("@E", "E").replace("@a", "a").replace("@o", "o")
    s = re.sub(r"(\d)@\.(\d)", r"\1.\2", s)
    return s.replace("@.", " ")


def leer_nombres_enthusia(iso_path: Path):
    """Lee los 211 nombres ingleses desde SLUS_209.67 (tabla en 0x386940, ver memoria/enthusia/suspension.md)."""
    # Buscamos SLUS_209.67 dentro de la ISO leyendo el patrón de la tabla o directamente con pycdlib si existe;
    # fallback: devolvemos etiquetas genéricas si no se localiza el ELF.
    nombres = {}
    with open(iso_path, "rb") as f:
        # En Enthusia NTSC, SLUS_209.67 empieza en el sector del ejecutable; buscamos la firma de la tabla.
        # Para no leer toda la ISO, buscamos el primer nombre conocido "Mazda Roadster" o "Roadster".
        f.seek(0)
        cab = f.read(16 * 1024 * 1024)
    idx = cab.find(b"SLUS_209.67;1")
    if idx != -1:
        # LBA del fichero en el directorio ISO9660 (campo extent LBA en offset -31 del nombre)
        lba = struct.unpack_from("<I", cab, idx - 31)[0]
        tam = struct.unpack_from("<I", cab, idx - 23)[0]
        with open(iso_path, "rb") as f:
            f.seek(lba * 2048)
            elf = f.read(tam)
        base_off = 0x386940
        if base_off + 211 * 16 <= len(elf):
            for i in range(211):
                _, ptr_en = struct.unpack_from("<II", elf, base_off + 16 * i)
                off = ptr_en - 0x100000 + 0x1000
                if 0 <= off < len(elf):
                    fin = elf.find(b"\x00", off)
                    nombres[312 + i] = _limpiar_nombre_enthusia(elf[off:fin])
    return nombres


def catalogo_gt4(gt4tool: Path, iso: Path):
    """Carga los coches del disco de GT4 PAL con sus tablas de chasis, transmisión, caja y LSD."""
    def tabla(nombre):
        filas = {}
        salida = subprocess.check_output([str(gt4tool), "db", str(iso), nombre, "20000"]).decode(errors="replace")
        for linea in salida.splitlines():
            campos = linea.split(None, 2)
            if len(campos) == 3 and campos[0].isdigit():
                filas[int(campos[0])] = (campos[1], bytes.fromhex(campos[2]))
        return filas

    coches = tabla("GENERIC_CAR")
    equipos = tabla("DEFAULT_PARTS")
    chasis = tabla("CHASSIS")
    transmisiones = tabla("DRIVETRAIN")
    cajas = tabla("GEAR")
    lsds = tabla("LSD")

    res = []
    for label, gc in coches.values():
        eq = equipos.get(struct.unpack_from("<I", gc)[0])
        if not eq:
            continue
        refs = {tipo: ref for ref, tipo in struct.iter_unpack("<II", eq[1])}
        if refs.get(6) not in chasis or refs.get(10) not in transmisiones or refs.get(11) not in cajas:
            continue
        ch = chasis[refs[6]][1]
        dt = transmisiones[refs[10]][1]
        ge = cajas[refs[11]][1]
        lsd = lsds[refs[24]][1] if refs.get(24) in lsds else None

        largo, alto, batalla, kg = struct.unpack_from("<4H", ch, 0)
        if not kg or not largo or not alto:
            continue
        tr = TRACCION_GT4.get(dt[0x10])
        if not tr:
            continue
        anio = struct.unpack_from("<H", gc, 0x0C)[0]
        if anio < 1880 or anio > 2020:
            m_anio = re.search(r"_(\d{2})$", label)
            anio = (1900 + int(m_anio.group(1)) if int(m_anio.group(1)) >= 20 else 2000 + int(m_anio.group(1))) if m_anio else 2000
        marchas = ge[0x24] if len(ge) > 0x24 else 5
        # En GT4 PAL, GENERIC_CAR +0x15 == 1 es racing; (+0x16 == 1 y +0x17 == 0) cubre rally raid / especiales de competición
        # como pajero_evo_sp_03 que traen neumáticos, aerodinámica o caja de competición de serie.
        comp_db = (len(gc) > 0x17) and (gc[0x15] == 1 or (gc[0x16] == 1 and gc[0x17] == 0))
        competicion = comp_db or bool(RE_COMPETICION_GT4.search(label))
        descapotable = label in DESCAPOTABLES_GT4_EXTRA or bool(RE_DESCAPOTABLE.search(label.replace("_", " ")))
        # Excluir coches sin carrocería normal o especiales (ej. Nike One, Auto Union, carruajes < 1940)
        if anio < 1945 or "nike" in label or "patent" in label or "carriage" in label:
            continue
        res.append(dict(
            label=label, traccion=tr, largo=largo / 1000.0, alto=alto / 1000.0,
            batalla=batalla / 1000.0, kg=kg, anio=anio, marchas=marchas,
            competicion=competicion, descapotable=descapotable, lsd=lsd,
        ))
    return res


def datos_enthusia(v, nombre="", anio=None, descapotable=None, competicion=None):
    """Extrae las características clave de un coche de Enthusia desde `carvdp` y `ShashuInfo`."""
    kg, largo, ancho, alto, batalla = struct.unpack_from("<5f", v)
    tr = TRACCION_ENTH[struct.unpack_from("<i", v, 0x24)[0]]
    agarre = struct.unpack_from("<f", v, 0x2C)[0]
    marchas = struct.unpack_from("<I", v, 0x168)[0]
    if competicion is None:
        competicion = agarre >= 1.5 or bool(re.search(r"(race|rally|jg|dtm|wrc|procar|gt-?one|787b|r8\b|r390|f1\s*gtr|24h|tcr|cup\b)", nombre, re.I))
    else:
        competicion = bool(competicion) or agarre >= 1.5
    if descapotable is None:
        descapotable = bool(RE_DESCAPOTABLE.search(nombre)) and not competicion
    else:
        descapotable = bool(descapotable) and not competicion
    if anio is None:
        m_anio = re.search(r"'(\d{2})\b", nombre)
        if m_anio:
            yy = int(m_anio.group(1))
            anio = 1900 + yy if yy >= 30 else 2000 + yy
    return dict(
        nombre=nombre, traccion=tr, largo=largo, ancho=ancho, alto=alto,
        batalla=batalla, kg=kg, marchas=marchas, competicion=competicion,
        descapotable=descapotable, anio=anio, v=v,
    )


def lsd_coincide(v, fila_lsd):
    if not fila_lsd:
        return False
    dif = diferencial(v)
    for eje, base in (("d", 0x03), ("t", 0x0F)):
        nivel = dif.get(eje)
        if nivel is None or nivel not in LSD_NIVEL:
            continue
        actual = (fila_lsd[base], fila_lsd[base + 3], fila_lsd[base + 7], fila_lsd[base + 11])
        if actual != LSD_NIVEL[nivel]:
            return False
    return True


def puntuar(coche, cand):
    """Distancia ponderada (menor = mejor donante)."""
    # Cotas y proporción de carrocería (altura con peso fuerte para separar SUV/monovolumen de deportivos)
    d_alto = abs(coche["alto"] - cand["alto"]) * 8.0
    d_largo = abs(coche["largo"] - cand["largo"]) * 2.5
    d_batalla = abs(coche["batalla"] - cand["batalla"]) * 2.0
    d_kg = abs(math.log(max(1, coche["kg"]) / max(1, cand["kg"]))) * 3.0
    d_anio = (abs(coche["anio"] - cand["anio"]) / 25.0) if coche["anio"] else 0.0
    d_marchas = 0.6 if coche["marchas"] != cand["marchas"] else 0.0
    d_lsd = -0.35 if lsd_coincide(coche["v"], cand["lsd"]) else 0.0
    # Pequeño bonus si coincide la marca en el label
    marca = coche["nombre"].split()[0].lower() if coche["nombre"] else ""
    d_marca = -0.25 if len(marca) >= 3 and marca in cand["label"] else 0.0
    return d_alto + d_largo + d_batalla + d_kg + d_anio + d_marchas + d_lsd + d_marca


def elegir_donante(coche, catalogo):
    """Devuelve (mejor, top3) filtrando por tracción, categoría y descapotable."""
    cands = [c for c in catalogo
             if c["traccion"] == coche["traccion"]
             and c["competicion"] == coche["competicion"]
             and c["descapotable"] == coche["descapotable"]]
    if not cands:
        # Relajar descapotable solo si no hay ninguno de esa tracción/categoría
        cands = [c for c in catalogo
                 if c["traccion"] == coche["traccion"] and c["competicion"] == coche["competicion"]]
    if not cands:
        cands = [c for c in catalogo if c["traccion"] == coche["traccion"]] or catalogo
    ordenados = sorted(cands, key=lambda c: puntuar(coche, c))
    return ordenados[0], ordenados[:3]


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("enthusia", type=Path)
    p.add_argument("gt4", type=Path)
    p.add_argument("gt4tool", type=Path)
    p.add_argument("--informe", type=Path, help="Ruta del informe Markdown de los 211 coches")
    p.add_argument("--coches", nargs="+", type=int, help="Solo estos IDs de entrada (312-522)")
    a = p.parse_args()

    disco = Enthusia(str(a.enthusia))
    nombres = leer_nombres_enthusia(a.enthusia)
    shashu = shashu_info(disco)
    cat = catalogo_gt4(a.gt4tool, a.gt4)
    ids = a.coches if a.coches else list(range(312, 523))

    lineas = [
        "# Informe de donantes automáticos de Enthusia (211 coches)",
        "",
        f"Catálogo GT4 PAL analizado: {len(cat)} candidatos válidos.",
        "",
        "| ID | Coche Enthusia | Año | Motor | Tracción | Kg | Alto | Cat/Desc | Donante elegido | Alternativas |",
        "|---:|---|---:|---|---|---:|---:|---|---|---|",
    ]
    for eid in ids:
        d = disco.read(eid)
        v = ficha(d)
        nom = nombres.get(eid, f"entrada_{eid}")
        sh = shashu.get(eid, {})
        coche = datos_enthusia(v, nom, anio=sh.get("anio"),
                               descapotable=sh.get("descapotable"),
                               competicion=sh.get("competicion"))
        mejor, top3 = elegir_donante(coche, cat)
        etq = "comp" if coche["competicion"] else ("desc" if coche["descapotable"] else "calle")
        alts = ", ".join(c["label"] for c in top3[1:])
        fila = (f"| {eid} | {nom} | {sh.get('anio', '')} | {sh.get('layout', '')} | {coche['traccion']} ({coche['marchas']}m) | {coche['kg']:.0f} | "
                f"{coche['alto']:.2f} | {etq} | `{mejor['label']}` ({mejor['anio']}, {mejor['kg']}kg, {mejor['alto']:.2f}m, {mejor['marchas']}m) | {alts} |")
        lineas.append(fila)
        if a.coches:
            print(fila)

    if a.informe:
        a.informe.parent.mkdir(parents=True, exist_ok=True)
        a.informe.write_text("\n".join(lineas) + "\n", encoding="utf-8")
        print(f"Informe escrito en {a.informe} ({len(ids)} coches).")


if __name__ == "__main__":
    main()
