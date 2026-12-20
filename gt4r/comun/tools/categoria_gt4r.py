"""Categoría de GT4 (`[car] category`) de un coche importado: normal, racing, tuning o concept.

Los reglamentos de los eventos la usan: «coches de serie» solo admite `normal` y «de carreras» solo `racing`.
Si la ficha trae `categoria`, manda; si no, se deduce del nombre y del fabricante.

    python -B gt4r/comun/tools/categoria_gt4r.py "Shelby Cobra Concept" "Nissan GT-R Nismo" --fabricante Nismo
"""
import argparse
import re

CATEGORIAS = ("normal", "racing", "tuning", "concept")

# Prototipos y coches de salón. «Proto» va aquí: el GT-R Proto de ProStreet es un concept.
CONCEPT = re.compile(r"\b(concept|prototype|proto|study|vision|show ?car)\b", re.I)
# Coches de competición. No se incluyen GT2 ni GT3, que también son versiones de calle (911 GT3, 997 GT2).
RACING = re.compile(r"\b(race ?car|racing|racer|wtcc|stcc|btcc|dtm|jgtc|super ?gt|gt-?1|gts-r|gt3 ?r|gt3 cup|cup car|"
                    r"le ?mans|lmp\d?|wrc|rally ?car|group ?[abcn5]|gr\. ?[abcn5]|touring car|tcr|nascar|indy|"
                    r"formula|f1 car|time attack)\b", re.I)
# Preparadores: en GT4 sus coches van en la categoría de tuning.
PREPARADORES = ("nismo", "mugen", "spoon", "tom's", "toms", "hks", "mine's", "amuse", "blitz", "top secret",
                "opera performance", "abt", "hamann", "ac schnitzer", "gemballa", "techart", "9ff", "brabus",
                "tommykaira", "rays", "c-west", "veilside", "rocket bunny")
TUNING = re.compile(r"\b(tuned|tuning|kit|" + "|".join(re.escape(p) for p in PREPARADORES) + r")\b", re.I)


def categoria(nombre: str, fabricante: str = "", explicita: str | None = None) -> str:
    """Categoría de GT4 del coche. `explicita` (la de la ficha) tiene prioridad y debe ser válida."""
    if explicita:
        valor = explicita.strip().lower()
        if valor not in CATEGORIAS:
            raise ValueError(f"Categoría «{explicita}» no válida: {', '.join(CATEGORIAS)}")
        return valor
    texto = f"{fabricante} {nombre}"
    if RACING.search(texto):
        return "racing"
    if CONCEPT.search(texto):
        return "concept"
    if TUNING.search(texto):
        return "tuning"
    return "normal"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("nombres", nargs="+")
    p.add_argument("--fabricante", default="")
    a = p.parse_args()
    for n in a.nombres:
        print(f"{categoria(n, a.fabricante):8} {n}")


if __name__ == "__main__":
    main()
