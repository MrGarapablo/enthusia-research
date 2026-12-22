"""Nieve cayendo en los circuitos nevados de Enthusia (Wintertraum), con los objetos móviles de `moviles.py`.

Enthusia dibuja cientos de sprites blancos (228/255, alfa 0,34, mediana de 2,6 píxeles) alrededor de
la cámara (volcados GS del 22/12/2026). GT4R no tiene precipitación: aquí son copos fijos al mundo, en un
corredor a lo largo de la pista, que bajan en bloque con un script por tramo y capa. El patrón se repite en
vertical cada `CICLO` metros, justo lo que baja en un periodo, y el reinicio no se nota.

Cada copo es un triángulo: con miles de piezas pequeñas se cubren muchos menos píxeles que con láminas grandes.
"""
import math

import numpy as np
from PIL import Image

from moviles import Movil

DENSIDAD = .1          # copos por m³
ANCHO = 11.            # m a cada lado del eje
ALTO = 8.              # m sobre la calzada
CICLO = 4.             # m que baja el patrón antes de repetirse
TRAMO = 30.            # m de pista por objeto
ALCANCE = 50.          # m al coche más cercano: más allá el tramo no se dibuja (GT4R transforma sus vértices en la CPU)
CAPAS = ((1.1, .25), (1.7, -.45))   # (velocidad de caída en m/s, viento lateral en m por metro de caída)
RADIO = (.02, .042)     # m
CLAVE = ("copo", 1, 0, 5, ("celda", None, 0))   # celda 0: la única que dibuja el conmutador del móvil


def textura(n=32):
    """Punto blanco de borde suave, con el contorno transparente (la textura se usa con CLAMP)."""
    y, x = (np.mgrid[:n, :n] + .5) / n * 2 - 1
    alfa = np.clip((1 - np.hypot(x, y)) * 2.2, 0, 1)
    alfa[[0, -1]] = alfa[:, [0, -1]] = 0
    rgba = np.full((n, n, 4), 255, np.uint8)
    rgba[..., 3] = (alfa * 255).astype(np.uint8)
    return Image.fromarray(rgba, "RGBA")


def moviles_nieve(eje_m, largo, tuneles, estado, *, densidad=DENSIDAD, alcance=ALCANCE, semilla=119):
    """Un `Movil` por tramo y capa. `eje_m`: filas (s, x, z, …, y en la columna 5); `tuneles`: [(s0, s1)]."""
    azar = np.random.default_rng(semilla)
    s, x, z, y = eje_m[:, 0], eje_m[:, 1], eje_m[:, 2], eje_m[:, 5]
    salida = []
    n_tramos = max(1, round(largo / TRAMO))
    paso = largo / n_tramos
    for t in range(n_tramos):
        for caida, viento in CAPAS:
            n = round(densidad / len(CAPAS) * paso * 2*ANCHO * CICLO)
            c = azar.uniform(t*paso, (t + 1)*paso, n)
            lateral, base = azar.uniform(-ANCHO, ANCHO, n), azar.uniform(0, CICLO, n)
            radio, giro, vuelta = azar.uniform(*RADIO, n), azar.uniform(-.7, .7, n), azar.uniform(0, 2*math.pi, n)
            fuera = np.ones(n, bool)
            for a, b in tuneles:
                fuera &= (c < a) | (c > b)
            cx, cz, cy = (np.interp(c, s, v) for v in (x, z, y))
            tx, tz = np.interp(c + 1, s, x) - np.interp(c - 1, s, x), np.interp(c + 1, s, z) - np.interp(c - 1, s, z)
            m = np.hypot(tx, tz)
            tx, tz = tx/m, tz/m
            centro = len(c) and int(np.argsort(c)[len(c)//2])
            # Deriva horizontal de todo el tramo, transversal a la pista en su centro.
            eje = (-tz[centro]*viento*CICLO, -CICLO, tx[centro]*viento*CICLO)
            tris = []
            for i in np.flatnonzero(fuera):
                px, pz = cx[i] - tz[i]*lateral[i], cz[i] + tx[i]*lateral[i]
                # Plano del copo: de cara a la marcha, con un giro propio.
                ca, sa = math.cos(giro[i]), math.sin(giro[i])
                ux, uz = -tz[i]*ca + tx[i]*sa, tx[i]*ca + tz[i]*sa
                for piso in range(math.ceil(ALTO / CICLO) + 1):
                    # Copia `piso` justo en el desplazamiento contrario al de un ciclo.
                    ox, oy, oz = px - eje[0]*piso, cy[i] + base[i] + CICLO*piso, pz - eje[2]*piso
                    tri = []
                    for k in range(3):   # triángulo circunscrito al punto: vértices a dos radios
                        g = vuelta[i] + 2*math.pi*k/3
                        h, v = math.cos(g), math.sin(g)
                        tri.append((ox + ux*h*2*radio[i], oy + v*2*radio[i], oz + uz*h*2*radio[i],
                                    .5 + h, .5 + v, 128, 128, 128, 100))
                    tris.append(tuple(tri))
            if not tris:
                continue
            movil = Movil(-1, [], eje, 1024 * caida / CICLO, 0., 1., False, celdas=1, margen=float(np.linalg.norm(eje)),
                          lugar=(float(cx[centro]), float(cy[centro]), float(cz[centro])), alcance=alcance)
            movil.fases[2][(CLAVE, estado, True, False)] = tris
            salida.append(movil)
    return salida
