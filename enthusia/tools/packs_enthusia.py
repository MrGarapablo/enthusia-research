#!/usr/bin/env python3
"""Empaquetar los 92 coches de Enthusia que no están en GT4 PAL (52 nuevos y 40 variantes) en packs para GT4R, con concesionarios nuevos.

Selección razonada en memoria/enthusia/seleccion-catalogo.md.
"""
import argparse
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "enthusia" / "tools"))
sys.path.insert(0, str(RAIZ / "gt4r" / "comun" / "tools"))

from agrupar_mods import agregar
from importar import OPTICAS_INI, ajustes_gt4r, generar, materiales_pintura, mecanica_auto, shashu_info
from hacer_banners_marcas import banner_commons
from logos_web_gt4r import _componer
from mallas import Enthusia
from materiales import bloque_pinturas
from pantera import ficha
from sonido import convertir
from suspension_enthusia import suspensiones_disco
from categoria_gt4r import categoria
from donante_enthusia import catalogo_gt4, datos_enthusia, elegir_donante, leer_nombres_enthusia
from logos_modelo_enthusia import leer_tim2, rotulo as rotulo_modelo


# (entrada, label, maker, nombre, año, precio, pagina_dealer, donor_override)
PACKS = {
    "enth_eu_clasicos": [
        (332, "enth_sprite_mk1",  "Austin-Healey", "Sprite Mk I '58",              1958,  22000, "legendary", None),
        (373, "enth_alfa_sz",     "Alfa Romeo",    "SZ '89",                       1989,  65000, "new", None),
        (415, "enth_saxo_vts",    "Citroen",       "Saxo VTS '00",                 2000,  16000, "new", "xsara_vtr_03"),
        (442, "enth_lancia_037",  "Lancia",        "Rally 037 Stradale '82",       1982, 180000, "legendary", None),
        (445, "enth_db5_vantage", "Aston Martin",  "DB5 Vantage '64",              1964, 240000, "legendary", None),
        (447, "enth_esprit_s2",   "Lotus",         "Esprit S2 '78",                1978,  45000, "legendary", None),
        (455, "enth_ds23_pallas", "Citroen",       "DS 23 Pallas '73",             1973,  38000, "legendary", "xsara_vtr_03"),
        (468, "enth_mgb",         "MG",            "MGB '68",                      1968,  24000, "legendary", "mgf_vvc_97"),
        (481, "enth_131_rally",   "Fiat",          "Abarth 131 Rally '76",         1976, 110000, "legendary", None),
        (485, "enth_dauer_eb110", "Dauer",         "EB110 SS '95",                 1995, 550000, "new", None),
        (502, "enth_ruf_turbo_r", "RUF",           "Turbo R '98",                  1998, 280000, "new", None),
        (520, "enth_m3_e30_evo",  "BMW",           "M3 Sport Evolution (E30) '90", 1990,  75000, "legendary", None),
        (449, "enth_pantera_gts", "De Tomaso",     "Pantera GTS '73",              1973,  95000, "legendary", None),
    ],
    "enth_eu_modernos": [
        (358, "enth_mb_g500l",      "Mercedes-Benz", "G500L '03",                    2003,  95000, "new", "sl500_02"),
        (359, "enth_mb_c32_amg",    "Mercedes-Benz", "C32 AMG '01",                  2001,  68000, "new", "sl500_02"),
        (360, "enth_mb_s600l",      "Mercedes-Benz", "S600L '03",                    2003, 145000, "new", "sl500_02"),
        (361, "enth_mb_cl55_amg",   "Mercedes-Benz", "CL55 AMG '03",                 2003, 135000, "new", "sl500_02"),
        (364, "enth_audi_allroad",  "Audi",          "Allroad Quattro '03",          2003,  52000, "new", "a3_32_quattro_03"),
        (366, "enth_audi_a4_30",    "Audi",          "A4 3.0 Quattro Sport '03",     2003,  42000, "new", "a3_32_quattro_03"),
        (367, "enth_opel_vita_gsi", "Opel",          "Vita GSi '01",                 2001,  18000, "new", "opel_corsa_comf_14_3dr_01"),
        (370, "enth_jag_xtype",     "Jaguar",        "X-Type 2.5 V6 Sport '02",      2002,  38000, "new", "s_type_r_02"),
        (372, "enth_jag_xjr",       "Jaguar",        "XJR 4.0 Supercharged V8 '02",  2002,  82000, "new", "s_type_r_02"),
        (385, "enth_range_rover",   "Land Rover",    "Range Rover '03",              2003,  88000, "new", "land_range_stormer_04"),
        (387, "enth_volvo_v70r",    "Volvo",         "V70R '03",                     2003,  54000, "new", "s60_t5_sport_03"),
        (391, "enth_saab_95_aero",  "Saab",          "9-5 Aero 2.3TS '03",           2003,  44000, "new", "golf_gti_05"),
        (487, "enth_audi_a8_42",    "Audi",          "A8 4.2 Quattro '03",           2003,  85000, "new", "a3_32_quattro_03"),
        (496, "enth_vw_touareg",    "Volkswagen",    "Touareg '03",                  2003,  62000, "new", "golf_r32_3d_03"),
        (379, "enth_smart_cabrio",  "Smart",         "fortwo cabrio '04",            2004,  14000, "new", None),
    ],
    "enth_usa": [
        (331, "enth_mustang_66",    "Ford",          "Mustang GT '66",               1966,  42000, "legendary", "mustang_gt_05"),
        (392, "enth_cad_seville",   "Cadillac",      "Seville STS '03",              2003,  52000, "new", "cien_dmv_02"),
        (394, "enth_chevy_astro",   "Chevrolet",     "Astro '03",                    2003,  28000, "new", "silverado_sst_02"),
        (458, "enth_trans_am_73",   "Pontiac",       "Firebird Trans Am SD-455 '73", 1973,  48000, "legendary", "pontiac_gto_57_coupe_04"),
        (494, "enth_thunderbird",   "Ford",          "Thunderbird '03",              2003,  44000, "new", "mustang_gt_05"),
        (495, "enth_mustang_mach1", "Ford",          "Mustang Mach 1 '03",           2003,  46000, "new",       "mustang_gt_05"),
    ],
    "enth_japon": [
        (323, "enth_civic_rs",      "Honda",         "Civic RS '74",                 1974,  18000, "legendary", "civic_1500_25i_3d_83"),
        (328, "enth_ek_wagon",      "Mitsubishi",    "eK Wagon '03",                 2003,  11000, "new", "mirage_cyborg_zr_97"),
        (335, "enth_soarer_25tt",   "Toyota",        "Soarer 2.5GT-TwinTurbo '91",   1991,  32000, "legendary", "supra_rz_97"),
        (338, "enth_celsior",       "Toyota",        "Celsior '03",                  2003,  65000, "new", "supra_rz_97"),
        (340, "enth_estima_hyb",    "Toyota",        "Estima Hybrid '03",            2003,  34000, "new", "celica_gt_four_rc_91"),
        (341, "enth_corolla_lux",   "Toyota",        "Corolla 1.8 Luxel '03",        2003,  19000, "new", "celica_gt_four_rc_91"),
        (345, "enth_cima_450xv",    "Nissan",        "Cima 450XV '03",               2003,  58000, "new", "fairlady_z_st_02"),
        (355, "enth_forester",      "Subaru",        "Forester '03",                 2003,  28000, "new", "impreza_wrx_sti_00"),
        (383, "enth_mobilio",       "Honda",         "Mobilio '03",                  2003,  16000, "new", "civic_1500_25i_3d_83"),
        (388, "enth_pajero_short",  "Mitsubishi",    "Pajero Short '03",             2003,  36000, "new", "lancer_evo8_gsr_03"),
        (390, "enth_funcargo",      "Toyota",        "FunCargo '03",                 2003,  14000, "new", "celica_gt_four_rc_91"),
        (406, "enth_nissan_moco",   "Nissan",        "Moco '03",                     2003,  11000, "new", "micra_12c_5d_03"),
        (410, "enth_landcruiser",   "Toyota",        "Land Cruiser 100 '03",         2003,  56000, "new", "celica_gt_four_rc_91"),
        (411, "enth_elgrand",       "Nissan",        "Elgrand '03",                  2003,  38000, "new", "fairlady_z_st_02"),
        (413, "enth_nismo_s15",     "Nissan",        "Nismo S15 Silvia R-Tune '00",  2000,  55000, "new", "_200sx_silvia_eu_96"),
        (414, "enth_wingroad",      "Nissan",        "Wingroad '03",                 2003,  19000, "new", "primera_20v_eu_01"),
        (425, "enth_180sx_typex",   "Nissan",        "180SX Type X (RPS13) '96",     1996,  24000, "legendary", "_200sx_silvia_eu_96"),
        (473, "enth_savanna_ap",    "Mazda",         "Savanna AP GT '73",            1973,  26000, "legendary", "rx7_gt_lim_eu_85"),
        (474, "enth_savanna_rx7",   "Mazda",         "Savanna RX-7 GT-X (SA22C) '83",1983,  24000, "legendary", "rx7_gt_lim_eu_85"),
        (493, "enth_alphard_v",     "Toyota",        "Alphard V '03",                2003,  36000, "new", "celica_gt_four_rc_91"),
        (382, "enth_atenza_sedan",  "Mazda",         "Atenza Sedan 23E '02",         2002,  21000, "new", None),
        (386, "enth_atenza_sport",  "Mazda",         "Atenza Sport 23Z '03",         2003,  23000, "new", None),
        (401, "enth_lancaster6",    "Subaru",        "Legacy Lancaster 6 '01",       2001,  34000, "new", None),
    ],
    "enth_competicion": [
        (432, "enth_gzox_nsx",      "Honda",         "G'Zox-NSX '03",                2003, 950000, "new", "takata_dome_nsx_03"),
        (490, "enth_astra_v8_24h",  "Opel",          "Astra V8 Coupe 24h '03",       2003, 750000, "new", "opel_astra_race_00"),
        (513, "enth_pickup_rally",  "Nissan",        "Pick Up Rally Car '04",        2004, 450000, "new", "r34_gtr_rtune_99"),
        (518, "enth_bmw_30_csl",    "BMW",           "3.0 CSL Race Car '75",         1975, 480000, "legendary", "m3_gtr_alms_01"),
        (519, "enth_bmw_m1_procar", "BMW",           "M1 Procar '79",                1979, 580000, "legendary", "m3_gtr_alms_01"),
        (511, "enth_abarth_1000_tcr", "Fiat",        "Abarth 1000 TCR '70",          1970, 120000, "legendary", None),
        (420, "enth_focus_wrc_03",  "Ford",          "Focus Rally Car '03",          2003, 800000, "new", None),
        (435, "enth_evo7_wrc",      "Mitsubishi",    "Lancer Evolution VII Rally Car '03", 2003, 800000, "new", None),
        (492, "enth_xsara_wrc_02",  "Citroen",       "Xsara Rally Car '02",          2002, 800000, "new", None),
        (512, "enth_pajero_evo_04", "Mitsubishi",    "Pajero Evolution Rally Raid Car '04", 2004, 1250000, "new", None),
        (497, "enth_clk_dtm_02",    "Mercedes-Benz", "CLK-DTM '02",                  2002, 600000, "new", None),
        (486, "enth_r8_goh_03",     "Audi",          "R8 Team Goh '03",              2003, 4500000, "new", None),
        (522, "enth_r8_goh_04",     "Audi",          "R8 Team Goh '04",              2004, 4500000, "new", None),
        (516, "enth_f1_gtr_96",     "BMW",           "McLaren F1 GTR '96",           1996, 3500000, "new", None),
    ],
    "enth_variantes": [
        (365, "enth_tt_roadster",   "Audi",          "TT Roadster 1.8T Quattro '01", 2001,  45000, "new",       "tt_00"),
        (374, "enth_alfa_spider_qv","Alfa Romeo",    "Spider Quadrifoglio Verde '86",1986,  28000, "legendary", "spider_duetto_66"),
        (375, "enth_alfa_156_gta",  "Alfa Romeo",    "156 GTA '02",                  2002,  46000, "new",       "_156_25v6_98"),
        (403, "enth_volvo_s60r",    "Volvo",         "S60 R '03",                    2003,  52000, "new",       "s60_t5_sport_03"),
        (408, "enth_cerbera_45",    "TVR",           "Cerbera 4.5 '00",              2000,  78000, "new",       "cerbera_speed6_97"),
        (412, "enth_nismo_r34_stune","NISMO",        "R34 Skyline GT-R S-Tune '00",  2000,  85000, "new",       "r34_gtr_rtune_99"),
        (419, "enth_2cv_charleston","Citroen",       "2CV6 Charleston '82",          1982,  14000, "legendary", "_2cv_typea_54"),
        (438, "enth_caterham_r500", "Caterham",      "Super 7 Superlight R500 '00",  2000,  62000, "new",       "caterham_7_fb_02"),
        (440, "enth_mini_1275s",    "MINI",          "Cooper 1275S Mk I '67",        1967,  26000, "legendary", "mini_cooper_s_02"),
        (456, "enth_delta_evo2",    "Lancia",        "Delta Integrale Evo II '93",   1993,  58000, "legendary", "delta_hf_integrale_evo_91"),
        (322, "enth_bluebird_coupe", "Nissan",       "Bluebird 1600 SSS Coupe (510) '70", 1970, 27000, "legendary", None),
        (329, "enth_young_ss",      "Subaru",        "Young SS '68",                 1968,  38000, "legendary", None),
        (334, "enth_5_turbo2",      "Renault",       "5 Turbo 2 '83",                1983,  70000, "legendary", None),
        (344, "enth_stagea_m35",    "Nissan",        "Stagea (M35) '01",             2001,  34000, "new", None),
        (351, "enth_odyssey_abs",   "Honda",         "Odyssey Absolute '02",         2002,  31000, "new", None),
        (353, "enth_legacy_bh5",    "Subaru",        "Legacy Touring Wagon GT-B E-tune II '01", 2001, 31000, "new", None),
        (363, "enth_polo_9n",       "Volkswagen",    "Polo '02",                     2002,  15000, "new", None),
        (376, "enth_gtv_32",        "Alfa Romeo",    "GTV 3.2 V6 24V '03",           2003,  52000, "new", None),
        (400, "enth_corvette_z51",  "Chevrolet",     "Corvette Z51 (C5) '02",        2002,  47000, "new", None),
        (457, "enth_elan_s3",       "Lotus",         "Elan S3 SE '66",               1966,  60000, "legendary", None),
        (466, "enth_fit_15t",       "Honda",         "Fit 1.5T '02",                 2002,  14000, "new", None),
    ],
}

# Concesionarios nuevos que no existen en GT4 PAL:
# (clave, país, descripción, entrada D001 con el logotipo de la marca en Enthusia, fotos del banner en Commons)
# Los logotipos de marca de Enthusia son TIM2 de 256x128 en las entradas 1320-1381 (memoria/enthusia/catalogo-datos.md).
# Fotos: [(título en Wikimedia Commons, "cx;cy" del recorte)]; atribución en makers/fuentes_banners.md del pack.
NUEVOS_MAKERS = {
    "Austin-Healey": ("austin_healey", "GB", "Austin-Healey, Reino Unido, 1952.", 1329, [
        ("1958 Austin-Healey Sprite 1.jpg", "0.5;0.6"), ("405XVC 1959 Austin Healey 3000.jpg", "0.5;0.6")]),
    # Commons no tiene fotos del Dauer EB110: un EB110 SS (su base) y el Dauer 962 LM de Le Mans 1994.
    "Dauer":         ("dauer",         "DE", "Dauer Sportwagen, Nuremberg, 1987.", 1381, [
        ("1993 Bugatti EB110 SS LC25.jpg", "0.5;0.6"),
        ("Dauer 962 LM - Mauro Baldi, Yannick Dalmas & Hurley Haywood at Mulsanne Corner at the 1994 Le Mans (31130420074).jpg", "0.6;0.7")]),
    "De Tomaso":     ("de_tomaso",     "IT", "De Tomaso Automobili, Modena, 1959.", 1348, [
        ("1972 De Tomaso Pantera 1.jpg", "0.5;0.6"), ("1971 DeTomaso Pantera Coupe (32777492292).jpg", "0.5;0.6")]),
    "Saab":          ("saab",          "SE", "Saab Automobile, Trollhattan, 1945.", 1334, [
        ("2003 Saab 9-5 Aero Sedan in Silver Metallic, Front Left, 03-16-2023.jpg", "0.5;0.6"),
        ("2005 Saab 9-5 Aero Automatic 2.3.jpg", "0.5;0.6")]),
    "Smart":         ("smart",         "DE", "Smart, Alemania, 1994.", 1345, [
        ("Smart 450 4a.jpg", "0.5;0.55"), ("2004 Smart Roadster Speedsilver Automatic 700cc Front.jpg", "0.5;0.6")]),
}
# Fotos de la sala en Spec II (960x450, una o más por marca; ver hacer_banners_marcas.py). La primera es la que se ve en
# GT4R 0.3.0 y enseña el modelo que vende la sala; a este tamaño las de la franja de 640x182 cortaban varios coches.
FOTOS_SPEC2 = {
    "Austin-Healey": [("Austin Healey Sprite BW 2019-06-16 14-19-43.jpg", "0.5;0.55"),
                      ("Austin-Healey 100-6 BN4 (1957) Solitude Revival 2019 IMG 1839.jpg", "0.5;0.55")],
    "Dauer": [("1995 Bugatti EB110SS in Blu Bugatti, front left (Greenwich).jpg", "0.5;0.6"),
              ("1995 Bugatti EB110SS in Blu Bugatti, rear left1 (Greenwich).jpg", "0.5;0.6"),
              ("Dauer 962 LM - Mauro Baldi, Yannick Dalmas & Hurley Haywood at Mulsanne Corner at the 1994 Le Mans (31130420074).jpg", "0.6;0.7")],
    "De Tomaso": [("1974 De Tomaso Pantera GTS in Red and Black, front left.jpg", "0.5;0.6"),
                  ("De Tomaso Pantera GTS (1972) Classic-Gala 2022 1X7A0371.jpg", "0.5;0.5")],
    "Saab": [("2005 Saab 9-5 Aero Automatic 2.3.jpg", "0.5;0.6"),
             ("Saab 9-5 3.0T Griffin 2003 (13522331175) (cropped).jpg", "0.5;0.45")],
    "Smart": [("Smart fortwo (6449093).jpg", "0.5;0.42"),
              ("2004 Smart Roadster Speedsilver Automatic 700cc Front.jpg", "0.5;0.6")],
}
FOTOS_CACHE = RAIZ / "salida" / "enthusia" / "makers_fotos"

# Tabla completa de los 46 fabricantes de ShashuInfo (D000[108] +0x14) -> nombre de marca GT4R.
FABRICANTES_ENTHUSIA = {
    0: "ASL", 1: "BMW", 2: "DMC", 3: "MG", 4: "TVR", 5: "Audi",
    7: "Aston Martin", 9: "Alfa Romeo", 11: "Austin-Healey", 12: "Opel",
    13: "Cadillac", 14: "Chrysler", 15: "Caterham", 16: "Saab", 18: "Shelby",
    19: "Citroen", 20: "Chevrolet", 21: "Jaguar", 22: "Suzuki", 23: "Subaru",
    24: "Smart", 25: "Daihatsu", 26: "Dodge", 27: "De Tomaso",
    28: "Tommy Kaira", 29: "Toyota", 31: "Nissan", 32: "Hyundai", 33: "Fiat",
    35: "Ford", 36: "Volkswagen", 38: "Peugeot", 40: "Volvo", 41: "Honda",
    42: "Pontiac", 45: "Mazda", 46: "Mitsubishi", 47: "MINI",
    48: "Mercedes-Benz", 49: "MINI", 50: "Lancia", 51: "Land Rover",
    52: "RUF", 53: "Renault", 54: "Lotus", 56: "Dauer",
}
# GT4R busca `maker` entre las claves del disco sin espacios ni guiones
# (`gt4tool menu-names`): «Mercedes-Benz» no casa con `mercedes` ni «MG» con
# `mg_mini`, y el coche se queda en la sala de la marca del donante (S600L con
# donante 300C en Chrysler). Solo afecta a la línea `maker` del INI.
MAKER_GT4 = {"Mercedes-Benz": "Mercedes", "MG": "MG Mini"}
# Sub-marcas que en Enthusia comparten ID con la matriz pero en GT4 tienen marca propia.
MAKER_EXCEPCION = {412: "NISMO", 418: "Alpine", 485: "Dauer"}
# Precio orientativo según la clase de Enthusia (ShashuInfo +0x4C: 0=Competición, 1=A..6=N).
PRECIO_CLASE = {0: 450000, 1: 120000, 2: 55000, 3: 35000, 4: 24000, 5: 16000, 6: 12000}


def logo_marca_enthusia(disco, entrada: int) -> Image.Image:
    """Logotipo de marca del disco de Enthusia (TIM2 256x128), recortado a lo visible."""
    im = leer_tim2(disco.read(entrada))
    caja = im.getchannel("A").point(lambda a: 255 if a > 8 else 0).getbbox()
    return im.crop(caja) if caja else im


def plantilla_banner(gt4: Path, gt4tool: Path, carpeta: Path) -> Path:
    """`piece/tuner_screen/renault.strb` del disco de GT4, base de los banners de las salas."""
    ruta = carpeta / "piece" / "tuner_screen" / "renault.strb"
    if not ruta.is_file():
        subprocess.run([str(gt4tool), "extract", str(gt4), "piece/tuner_screen/renault.strb", str(carpeta)], check=True)
    return ruta


def crear_maker(mod: Path, maker: str, disco, plantilla: Path):
    if maker not in NUEVOS_MAKERS:
        return
    clave, pais, desc, entrada_logo, fotos = NUEVOS_MAKERS[maker]
    carp = mod / "makers"
    carp.mkdir(parents=True, exist_ok=True)
    if (carp / f"{clave}.ini").exists():
        return
    im = logo_marca_enthusia(disco, entrada_logo)
    _componer(im, (128, 84), 0.82, 0.82).save(carp / f"{clave}_icon.png")
    _componer(im, (378, 135), 0.86, 0.78).save(carp / f"{clave}_logo.png")
    (carp / f"{clave}.ini").write_text(f"""[maker]
name = {maker}
country = {pais}
description = {desc}
icon = makers/{clave}_icon.png
logo = makers/{clave}_logo.png
""", encoding="utf-8")
    if fotos:
        # Fotos de la sala del concesionario: files/piece/tuner_screen/<clave>.strb (GT4) e img/<clave>_<n>.img (Spec II).
        fuentes = banner_commons(plantilla, mod / "files" / "piece" / "tuner_screen", clave, fotos, FOTOS_CACHE,
                                 FOTOS_SPEC2.get(maker))
        with (carp / "fuentes_banners.md").open("a", encoding="utf-8") as f:
            f.write("\n".join(fuentes) + "\n")


def neumatico(v, off):
    a, r, p = struct.unpack_from("<fff", v, off)
    return f"{round(a*200)*5}/{round(r*20)*5}R{round(p)}"


def construir_pack(disco, nombre_pack, lista, dest: Path, gt4: Path, gt4tool: Path,
                   *, donante_auto=False, aero_enthusia=True):
    if dest.exists():
        shutil.rmtree(dest)
    (dest / "cars").mkdir(parents=True)
    (dest / "models").mkdir()
    (dest / "wheels").mkdir()
    tmp = dest.parent / f"_tmp_{nombre_pack}"
    tmp.mkdir(exist_ok=True)

    makers_usados = set()
    plantilla = None
    if any(m in NUEVOS_MAKERS and NUEVOS_MAKERS[m][4] for _, _, m, *_ in lista):
        plantilla = plantilla_banner(gt4, gt4tool, dest.parent / "_plantilla_banner")
    filas_su = suspensiones_disco(gt4tool, gt4)
    cat_gt4 = catalogo_gt4(gt4tool, gt4) if donante_auto or any(d is None for *_, d in lista) else None
    shashu = shashu_info(disco)
    for eid, label, maker, nombre, anio, precio, pagina, donor_ov in lista:
        if maker in NUEVOS_MAKERS:
            crear_maker(dest, maker, disco, plantilla)
            makers_usados.add(maker)
        d = disco.read(eid)
        v = ficha(d)
        # El conversor escribe files/sound en la raíz del mod y devuelve el ID de esos bancos.
        sid = convertir(disco, eid, dest)
        sh = shashu.get(eid, {})
        anio_real = sh.get("anio") or anio
        donor_base, mec_bloque = mecanica_auto(v, sid, layout=sh.get("layout", ""))
        coche = datos_enthusia(v, f"{maker} {nombre}", anio=anio_real,
                               descapotable=sh.get("descapotable"),
                               competicion=sh.get("competicion"))
        if donor_ov and not donante_auto:
            # Un donante abierto pone piloto y casco a la vista en un coche
            # cerrado (C32 y CL55 con sl500_02).
            if cat_gt4 is None:
                cat_gt4 = catalogo_gt4(gt4tool, gt4)
            fila_ov = next((c for c in cat_gt4 if c["label"] == donor_ov), None)
            # Solo en ese sentido: el Thunderbird, el TT Roadster y el 2CV
            # constan como descapotables pero su malla lleva el techo puesto;
            # con un donante abierto el casco atravesaba el techo rígido.
            if fila_ov and fila_ov["descapotable"] and not coche["descapotable"]:
                print(f"  AVISO donante {label}: {donor_ov} es descapotable y el coche no; se elige otro", flush=True)
                donor_ov = None
        if donante_auto or donor_ov is None:
            donor = elegir_donante(coche, cat_gt4)[0]["label"]
        else:
            donor = donor_ov or donor_base
        res = generar(disco, eid, tmp, color=0)

        glb_dia = (tmp / f"{eid:04}_0.glb").read_bytes()
        glb_noche = (tmp / f"{eid:04}_0_noche.glb").read_bytes()
        # La ficha identifica también los coches de carreras sin «Race Car» en el nombre.
        cat_coche = categoria(nombre, maker, "racing" if sh.get("competicion") else None)
        glb_dia, glb_noche, car_extra, model_extra, ajustes = ajustes_gt4r(
            eid, d, v, filas_su[donor], maker, cat_coche, glb_dia, glb_noche, aero=aero_enthusia)
        mec_bloque += "\n" + ajustes
        (dest / "models" / f"{label}.glb").write_bytes(glb_dia)
        (dest / "models" / f"{label}_noche.glb").write_bytes(glb_noche)
        rueda = ""
        if res["llanta"]:
            shutil.copy2(tmp / f"{eid:04}_aro.glb", dest / "models" / f"{label}_aro.glb")
            rueda = f"wheel = {label}_rim"
            (dest / "wheels" / f"{label}_rim.ini").write_text(
                f"[wheel]\nlabel = {label}_rim\nbrand = {maker}\nmodel = models/{label}_aro.glb\n",
                encoding="utf-8",
            )
        # Miniaturas y logotipos si existen en caché local
        dealer_extra = ""
        # thumbs_92: las 92 de los packs (miniaturas_gt4r.py, 2026-12-18); thumbs_71, las anteriores.
        thumbs_src = next((c for c in (RAIZ / "salida" / "enthusia" / n for n in ("thumbs_92", "thumbs_71"))
                           if (c / f"{label}.png").exists()), RAIZ / "salida" / "enthusia" / "thumbs_92")
        if (thumbs_src / f"{label}.png").exists():
            (dest / "thumbs").mkdir(exist_ok=True)
            shutil.copy2(thumbs_src / f"{label}.png", dest / "thumbs" / f"{label}.png")
            dealer_extra += f"thumb = thumbs/{label}.png\n"
        # Rótulo del modelo del selector de Enthusia (norma logos-modelo)
        (dest / "images").mkdir(exist_ok=True)
        rotulo_modelo(disco, eid).save(dest / "images" / f"{label}_logo.png")
        dealer_extra += f"logo = images/{label}_logo.png\n"
        lamps_txt = (tmp / f"{eid:04}_0_lamps.txt").read_text().strip()
        lamps = f"[lamps]\n{lamps_txt}\n" if lamps_txt else ""
        pinturas = bloque_pinturas(d, entrada=eid)

        ini = f"""[car]
label = {label}
donor = {donor}
{car_extra}name = {nombre}
maker = {MAKER_GT4.get(maker, maker)}
year = {anio_real}
price = {precio}
category = {cat_coche}
{mec_bloque}
[tires]
front = {neumatico(v, 60)}
rear = {neumatico(v, 72)}
[dealer]
for_sale = yes
{dealer_extra}list = {pagina}
[model]
file = models/{label}.glb
night = models/{label}_noche.glb
{model_extra}{rueda}
lower_mm = 0
{lamps}[paints]
{pinturas}
[material.brake_dia_ca]
ambient = 0.48
diffuse = 0.48
[material.head_ca]
emission = 1.25
[material.tail_ca]
emission = 0.65 0.08 0.05
[material.brake_ca]
emission = 0.35 0.06 0.04
[material.lamp_placa_ca]
emission = 0.45
{materiales_pintura(d)}
{OPTICAS_INI}
"""
        (dest / "cars" / f"{label}.ini").write_text(ini, encoding="utf-8")
        print(f"  [{nombre_pack}] OK {eid} -> {label} ({maker} {nombre})", flush=True)

    shutil.rmtree(tmp, ignore_errors=True)
    subprocess.run([str(gt4tool), "modcar", str(gt4), str(dest)], check=True)


def entradas_a_lista(iso: Path, disco, entradas):
    """Construye la lista de coches para cualquier subconjunto de las 211 entradas (312..522) sin colisiones."""
    por_id = {c[0]: c for lista in PACKS.values() for c in lista}
    sh_all = shashu_info(disco)
    nombres = leer_nombres_enthusia(iso)
    usadas = set()
    lista = []
    for eid in entradas:
        if eid in por_id:
            item = por_id[eid]
            usadas.add(item[1])
            lista.append(item)
            continue
        sh = sh_all[eid]
        maker = MAKER_EXCEPCION.get(eid, FABRICANTES_ENTHUSIA[sh["fabricante_id"]])
        nom = nombres.get(eid, f"Enthusia {eid}")
        anio = sh["anio"]
        sufijo = f"'{anio % 100:02d}"
        if sufijo not in nom and str(anio) not in nom:
            nom = f"{nom} {sufijo}"
        slug = re.sub(r"[^a-z0-9]+", "_", nom.lower()).strip("_")[:18].rstrip("_")
        label = f"enth_{eid}_{slug}"
        if label in usadas:
            label = f"enth_{eid}"
        usadas.add(label)
        precio = PRECIO_CLASE.get(sh["clase"], 28000)
        pagina = "legendary" if anio < 1995 else "new"
        lista.append((eid, label, maker, nom, anio, precio, pagina, None))
    return lista


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("iso", type=Path)
    p.add_argument("gt4", type=Path)
    p.add_argument("gt4tool", type=Path)
    p.add_argument("destino", type=Path)
    p.add_argument("--packs", nargs="+", choices=list(PACKS), default=list(PACKS))
    p.add_argument("--entradas", nargs="+", type=int, help="genera un pack con las entradas concretas (312..522)")
    p.add_argument("--todos", action="store_true", help="genera el catálogo completo de los 211 coches (312..522)")
    p.add_argument("--nombre-pack", default="enth_seleccion", help="nombre del pack con --entradas (o enth_todos con --todos)")
    p.add_argument("--aero-donante", action="store_true",
                   help="conserva la aerodinámica del donante en vez de la del SLUS de Enthusia (aerodinamica.py)")
    p.add_argument("--donante-auto", action="store_true", help="usa el selector automático de donante en todos los coches")
    a = p.parse_args()

    if not re.fullmatch(r"[\w-]+", a.nombre_pack):
        p.error("Nombre de paquete no válido")
    disco = Enthusia(a.iso)
    if a.todos or a.entradas:
        entradas = list(range(312, 523)) if a.todos else a.entradas
        nombre_pack = "enth_todos" if a.todos and a.nombre_pack == "enth_seleccion" else a.nombre_pack
        lista = entradas_a_lista(a.iso, disco, entradas)
        seleccion = {nombre_pack: lista}
    else:
        seleccion = {nombre: PACKS[nombre] for nombre in a.packs}
    a.destino = a.destino.resolve()
    a.destino.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=a.destino.parent) as tmp:
        for nombre, lista in seleccion.items():
            print(f"\n=== Generando {nombre} ({len(lista)} coches) ===", flush=True)
            construir_pack(disco, nombre, lista, Path(tmp) / nombre, a.gt4, a.gt4tool,
                           donante_auto=a.donante_auto, aero_enthusia=not a.aero_donante)
        agregar(a.destino, [Path(tmp) / n for n in seleccion], "enth_cars")


if __name__ == "__main__":
    main()
