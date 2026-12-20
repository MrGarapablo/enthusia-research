"""Empaqueta los 12 clásicos y deportivos europeos de Enthusia como mod instalable de GT4R."""
import argparse
from pathlib import Path
from packs_enthusia import construir_pack as empaquetar
from mallas import Enthusia

# (entrada, label, name, maker, year, price, list_page, donor_override)
CATALOGO = [
    (332, "enth_sprite_mk1", "Sprite Mk I '58", "Austin-Healey", 1958, 22000, "legendary", None),
    (373, "enth_alfa_sz", "SZ '89", "Alfa Romeo", 1989, 65000, "legendary", None),
    (415, "enth_saxo_vts", "Saxo VTS '00", "Citroen", 2000, 18500, "new", "xsara_vtr_03"),
    (442, "enth_lancia_037", "Rally 037 Stradale '82", "Lancia", 1982, 180000, "legendary", None),
    (445, "enth_db5_vantage", "DB5 Vantage '64", "Aston Martin", 1964, 350000, "legendary", None),
    (447, "enth_esprit_s2", "Esprit S2 '78", "Lotus", 1978, 42000, "legendary", None),
    (455, "enth_ds23_pallas", "DS 23 Pallas '73", "Citroen", 1973, 32000, "legendary", "xsara_vtr_03"),
    (468, "enth_mgb", "MGB '68", "MG", 1968, 24000, "legendary", "mgf_vvc_97"),
    (481, "enth_131_rally", "Abarth 131 Rally '76", "Fiat", 1976, 95000, "legendary", None),
    (485, "enth_dauer_eb110", "EB110 SS '95", "Dauer", 1995, 550000, "legendary", None),
    (502, "enth_ruf_turbo_r", "Turbo R '98", "RUF", 1998, 280000, "new", None),
    (520, "enth_m3_e30_evo", "M3 Sport Evolution (E30) '90", "BMW", 1990, 85000, "legendary", None),
]


def construir_pack(iso, gt4, gt4tool, destino):
    lista = [(eid, label, maker, nombre, *resto)
             for eid, label, nombre, maker, *resto in CATALOGO]
    empaquetar(Enthusia(iso), "eu12", lista, destino, gt4, gt4tool)
    (destino / "mod.ini").write_text(
        "[mod]\nname = Enthusia - Clásicos y deportivos europeos (12)\nversion = 0.1\n", encoding="utf-8")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("iso", type=Path)
    p.add_argument("gt4", type=Path)
    p.add_argument("gt4tool", type=Path)
    p.add_argument("destino", type=Path)
    a = p.parse_args()
    construir_pack(a.iso, a.gt4, a.gt4tool, a.destino)
