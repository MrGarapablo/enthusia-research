"""Carretera RNW4 de GT4R para un circuito cerrado de dos bordes."""
import struct

import numpy as np


def circuito(ranuras):
    """Tabla de GT4: la carretera va en la ranura 55 de 64."""
    data = bytearray(256)
    for i, bloque in sorted(ranuras.items()):
        struct.pack_into("<I", data, 4*i, len(data))
        data.extend(bloque)
        data.extend(bytes(-len(data) % 64))
    return data


def _ordenar_superficies(tipos, ventana=3, minimo=0.05):
    """Limpia la superficie por celda (0 asfalto, 1 tierra, 2 nieve; filas x franjas).

    - Moda a lo largo del circuito (±`ventana` filas) en cada franja, contra las manchas sueltas.
    - La pista de cada fila lleva una sola superficie, la mayoritaria (las orillas de hojas o tierra de 113 quedaban
      como franjas sueltas dentro del asfalto).
    - Márgenes y bordes bajo la barrera: conservan su voto (un arcén de tierra junto al asfalto), salvo asfalto (roca,
      muros) en una fila suelta, que toma la superficie de la pista.
    - Un tipo suelto con menos del `minimo` de las celdas sueltas se une al otro (falsos positivos).
    """
    n, ancho = tipos.shape
    idx = (np.arange(n)[:, None] + np.arange(-ventana, ventana + 1)[None, :]) % n
    votos = np.stack([(tipos[idx] == t).sum(1) for t in range(CLASES)])  # (CLASES, n, ancho)
    tipos = votos.argmax(0)
    for i in range(n):
        pista = tipos[i, 3:ancho-3]
        fila = np.bincount(pista, minlength=CLASES).argmax()
        tipos[i, 3:ancho-3] = fila
        if fila in (1, 2):
            for k in [*range(3), *range(ancho-3, ancho)]:
                if tipos[i, k] == 0:
                    tipos[i, k] = fila
    sueltas = np.bincount(tipos.ravel(), minlength=CLASES)[1:3]
    if sueltas.sum() and sueltas.min() < minimo * sueltas.sum():
        tipos[(tipos == 1) | (tipos == 2)] = 1 + int(sueltas.argmax())
    return tipos


# Clases de superficie por celda: 0 asfalto (material 0, 1 en los márgenes), 1 tierra (5 pista, 3 márgenes; 4 y 3
# si hay nieve), 2 nieve suelta (5), 3 agarre alto (9, 110 %), 4 firme de menos agarre con compuesto de calle (1, 90 %),
# 5 adoquín mojado: una fila de cada FILAS_AGUA es material 12 con la marca de mojado (GT4R levanta agua, pero esa
# superficie, la 21, no bota) y el resto material 1 (bota 5 mm, sin agua). Al rodar se notan los dos efectos.
# Como los circuitos de GT4 (crs/tsukuba, crs/midfield): 6 piano (material 1), 7 césped (2), 8 grava (3).
CLASES = 9
FILAS_AGUA = 3


def _obstaculos(obstaculos, centros, derecha, perfiles, muros):
    """Añade a `muros` una cadena cerrada por obstáculo (polígono (x, z)) y devuelve {fila: [primer vértice de cada
    arista]} de las filas cercanas. Las cadenas dejan la zona libre a su izquierda (vistas desde arriba, con −z hacia
    arriba, van en sentido horario) y sus vértices son esquinas (indicador 1), para que un poste no pase entre dos puntos
    de la carrocería. Se omiten los que quedan enteros fuera de los muros del borde."""
    filas = {}
    n = len(centros)
    for poligono in obstaculos:
        q = np.asarray(poligono, float)
        if np.sum(q[:, 0]*-np.roll(q[:, 1], -1) - np.roll(q[:, 0], -1)*-q[:, 1]) > 0:
            q = q[::-1]
        cerca, dentro = set(), False
        for a, b in zip(q, np.roll(q, -1, 0)):
            for p in a + (b - a) * np.linspace(0, 1, int(np.linalg.norm(b - a)) + 2)[:, None]:
                d = np.hypot(centros[:, 0] - p[0], centros[:, 2] - p[1])
                i = int(d.argmin())
                if d[i] > 40:
                    continue
                lado = (p[0] - centros[i, 0])*derecha[i, 0] + (p[1] - centros[i, 2])*derecha[i, 2]
                dentro = dentro or perfiles[i][0][0] + .1 < lado < perfiles[i][-1][0] - .1
                cerca.add(i)
        if not dentro:
            continue
        inicio = len(muros)
        for j, p in enumerate(q):
            i = int(np.hypot(centros[:, 0] - p[0], centros[:, 2] - p[1]).argmin())
            lado = (p[0] - centros[i, 0])*derecha[i, 0] + (p[1] - centros[i, 2])*derecha[i, 2]
            altura = centros[i, 1] + np.interp(lado, *np.array(perfiles[i]).T)
            tag = len(q) if j == 0 else -len(q) if j == len(q)-1 else 0
            muros.append((p[0], altura, p[1], (tag & 0xffff) | 0x10000))
        for i in {(i + k) % n for i in cerca for k in range(-5, 6)}:
            filas.setdefault(i, []).extend(range(inicio, len(muros)))
    return filas


def carretera(largo, centros, derecha, distancias, plazas, perfiles, *, sectores=(), luz_s=None, tuneles=(), mojado=False,
              abierto=False, salida=0.0, meta=0.0, tierra=False, superficie=None, cuenta_superficies=None,
              cuenta_materiales=None, pianos=None, obstaculos=(), margen_tierra=True):
    """RNW4 de dos bordes. `pianos`: (izquierdo, derecho) m de piano por fila; con ellos los márgenes de asfalto son
    material 0 (el 1 queda para los pianos) y la primera columna de cada margen acaba donde acaba el piano.
    `margen_tierra`: los márgenes de tierra son grava (material 3) en vez de la tierra de la pista (5).
    `obstaculos`: polígonos (x, z) sólidos dentro de la carretera (ver _obstaculos). `abierto`: carretera punto a punto (sin unir el final con el principio), con la línea de
    salida en `salida` (+0x18) y la meta en `meta` (+0x1C), distancias desde el principio de la carretera, como la
    recta de Las Vegas de GT4 (meta a 399,7 m de 817,1 m)."""
    n = len(centros)
    buf = bytearray(0xa0)
    struct.pack_into("<4sI8xIfff", buf, 0, b"RNW4", 0, 9, largo, salida, meta)

    def tabla(offset, formato, filas):
        buf.extend(bytes(-len(buf) % 16))
        pos = len(buf)
        if offset:
            struct.pack_into("<I", buf, offset, pos)
        for fila in filas:
            buf.extend(struct.pack("<"+formato, *fila))
        return pos

    if sectores:
        pos_sec = tabla(None, "f", [(float(x),) for x in sectores])
        tabla(0x58, "2I", [(len(sectores), pos_sec)])
        struct.pack_into("<H", buf, 0x38, 1)

    tabla(0x5c, "4f", plazas)
    pasos = 4
    puertas_3d, filas, margenes = [], [], []
    for i, (p, q, perfil) in enumerate(zip(centros, derecha, perfiles)):
        x, y = np.array(perfil).T
        if not x[0] < 0 < x[-1]:
            raise ValueError(f"Sección sin dos bordes en {distancias[i]}")
        if i % pasos == 0:
            p = p.copy()
            p[1] += np.interp(0, x, y)
            puertas_3d.append((*tuple(p+(x[0]-1)*q), *p, *tuple(p+(x[-1]+1)*q), distancias[i]))
            p = centros[i]
        # La calzada continúa bajo la barrera. Los puntos intermedios
        # reproducen el peralte y la subida al piano sin paredes verticales.
        # La IA simple centra el coche en la franja del mismo material.
        # Separar el arcén de la pista, sobre todo en las escapatorias.
        izq = x[x < 0].max()
        der = x[x > 0].min()
        margenes.append((izq > x[0], der < x[-1]))
        izq = max(izq, x[0]+.6)
        der = min(der, x[-1]-.6)
        lateral = np.r_[np.linspace(x[0], izq, 4), np.linspace(izq, der, 11)[1:],
                        np.linspace(der, x[-1], 4)[1:]]
        if pianos is not None:
            ai, ad = pianos[i]
            if ai and izq - ai > x[0] + .3:
                lateral[1:3] = (x[0] + izq - ai) / 2, izq - ai
            if ad and der + ad < x[-1] - .3:
                lateral[14:16] = der + ad, (x[-1] + der + ad) / 2
        fila = p+lateral[:, None]*q
        fila[:, 1] += np.interp(lateral, x, y)
        filas.append(fila)
    tabla(0x60, "10f", puertas_3d)
    ancho = len(filas[0])
    vertices = np.vstack(filas)
    bajo, alto = vertices.min(0), vertices.max(0)
    struct.pack_into("<6f", buf, 0x20, *bajo, *alto)
    if luz_s is not None:
        v_rows = []
        for i, fila in enumerate(filas):
            # luz_s(s): un factor para el sol y el cielo, o (sol, cielo). GT4R (Runway::light_at) lee el sol
            # en el byte A (/255) y el cielo en B (/127): de ellos salen la luz del coche y su sombra (Env0 +0xAB0..).
            f = luz_s(distancias[i])
            f_sol, f_cielo = f if isinstance(f, tuple) else (f, f)
            b_sun = max(0, min(255, round(255 * f_sol)))
            b_sky = max(0, min(127, round(127 * f_cielo)))
            for v in fila:
                v_rows.append((*v, -1, b_sun, b_sky))
        tabla(0x74, "3fhBB", v_rows)
    else:
        tabla(0x74, "3fhBB", [(*v, -1, 255, 127) for v in vertices])

    # El índice del muro apunta al comienzo de una arista orientada.
    # Cadenas cerradas de GT4R: la primera lleva su longitud en la etiqueta y la última -longitud. En un circuito,
    # una cadena por borde; en una carretera abierta, una sola que sigue un borde hacia delante y vuelve por el otro
    # (las tapas de los extremos cierran la carretera). Los índices de vecindad apuntan, como en el circuito, al
    # vértice j del primer borde y al de la fila j+1 del segundo.
    muros = []
    cadenas = ([[(i, -1) for i in range(n)] + [(i, 0) for i in reversed(range(n))]] if abierto
               else [[(i, -1) for i in range(n)], [(i, 0) for i in reversed(range(n))]])
    for cadena in cadenas:
        for j, (i, lado) in enumerate(cadena):
            tag = len(cadena) if j == 0 else -len(cadena) if j == len(cadena)-1 else 0
            muros.append((*filas[i][lado], tag & 0xffff))
    de_fila = _obstaculos(obstaculos, centros, derecha, perfiles, muros)
    tabla(0x84, "3fI", muros)
    indices = []
    caras = []
    # Superficie de cada celda (fila i, franja k): `superficie(puntos)` da 0 asfalto, 1 tierra o 2 nieve por centro de
    # celda; sin ella, todo tierra (`tierra`) o asfalto. Materiales de GT4: tierra como crs/grandcanyon (5 pista, 3
    # márgenes); nieve, 5 como crs/icerace y crs/nursnow (el humo blanco sale de Env0, `humo_superficies`). Si el
    # circuito mezcla tierra y nieve, la tierra pasa a 4 (arena) y 3 para que cada una tenga su clase de humo.
    filas_celda = range(n - 1 if abierto else n)
    if superficie is not None:
        centros_celda = np.array([(filas[i][k] + filas[i][k+1] + filas[(i+1) % n][k] + filas[(i+1) % n][k+1]) / 4
                                  for i in filas_celda for k in range(ancho-1)])
        tipos = np.asarray(superficie(centros_celda)).reshape(len(filas_celda), ancho-1)
        tipos = _ordenar_superficies(tipos)
    else:
        tipos = np.full((len(filas_celda), ancho-1), 1 if tierra else 0)
    if cuenta_superficies is not None:
        cuenta_superficies[:] = np.bincount(tipos.ravel(), minlength=CLASES)[:len(cuenta_superficies)]
    mezcla = (tipos == 1).any() and (tipos == 2).any()
    for i in filas_celda:
        # Ambos lados, también cuatro intervalos antes y después del coche.
        inicio = len(indices)
        if abierto:
            # Ida en j y vuelta en la fila j+1, en la misma cadena; cerca de los extremos, también sus tapas
            # (la arista n-1 -> n al final y la 2n-1 -> 0 al principio), para que el coche no salga por ellas.
            for j in sorted({min(max(j, 0), n - 2) for j in range(i-4, i+5)}):
                indices.extend([(j,), (2*n-2-j,)])
            if i >= n - 6:
                indices.append((n - 1,))
            if i <= 4:
                indices.append((2*n - 1,))
        for j in range(i-4, i+5) if not abierto else ():
            indices.extend([(j % n,), (n+(-j-2) % n,)])
        indices.extend((k,) for k in de_fila.get(i, ()))
        if len(indices)-inicio > 255:
            raise ValueError(f"Demasiados muros junto a la fila {i}")
        flags = inicio | ((len(indices)-inicio) << 24)
        en_tunel = any(s0 <= distancias[i] <= s1 for s0, s1 in tuneles)
        road_flags = 0x08 if en_tunel else (0x02 if mojado else 0)
        for k in range(ancho-1):
            a, b = ancho*i+k, ancho*((i+1) % n)+k
            margen = bool((k < 3 and margenes[i][0]) or (k >= ancho-4 and margenes[i][1]))
            # Sueltos para GT4R (sim::loose_surface 2..5); en asfalto, 0 y 1 (piano), como hasta ahora.
            tipo = tipos[i][k]
            if tipo == 3:
                material = 9
            elif tipo >= 6:
                material = (1, 2, 3)[tipo-6]
            elif tipo in (4, 5):
                material = 12 if tipo == 5 and i % FILAS_AGUA == 0 else 1
            else:
                material = (5 if tipo == 2 else 3 if margen and margen_tierra else 4 if mezcla else 5) if tipo else int(margen and pianos is None)
            if cuenta_materiales is not None:
                cuenta_materiales[material] = cuenta_materiales.get(material, 0) + 1
            mat_kind = material | ((road_flags | (0x02 if material == 12 else 0)) << 8)
            caras.extend([(a, a+1, b, mat_kind, flags), (b, a+1, b+1, mat_kind, flags)])
    if len(vertices) > 0xFFFF or len(caras) > 0xFFFF:
        raise ValueError(f"RNW4 con {len(vertices)} vértices y {len(caras)} caras: el máximo es 65535 (índices de 16 bits)")
    tabla(0x78, "4HI", caras)
    tabla(0x8c, "h", indices)
    struct.pack_into("<I", buf, 0x88, len(indices))

    # Árbol binario en preorden. Cada hoja incluye los triángulos que
    # cruzan su caja y las puertas contiguas para el contador de vueltas.
    cajas = vertices[np.array(caras)[:, :3]]
    minimo, maximo = cajas.min(1), cajas.max(1)
    nodos, hojas, puertas = [], [], []

    def partir(lo, hi, ids, nivel):
        if not nivel:
            por_puerta = 2*(ancho-1)*pasos
            ids_cp = sorted({(int(i)//por_puerta+k) % len(puertas_3d)
                             for i in ids for k in (-1, 0, 1, 2)})
            pos = tabla(None, "H", [(i,) for i in ids])
            hojas.append((len(ids), len(ids_cp), len(puertas), 0, pos, 0))
            puertas.extend((i,) for i in ids_cp)
            return
        eje = 0 if hi[0]-lo[0] > hi[2]-lo[2] else 2
        nodos.append(((eje << 6) | 31,))
        corte = lo[eje]+(hi[eje]-lo[eje])*31.5/64
        izq, der = hi.copy(), lo.copy()
        izq[eje] = der[eje] = corte
        partir(lo, izq, ids[minimo[ids, eje] <= corte+.01], nivel-1)
        partir(der, hi, ids[maximo[ids, eje] >= corte-.01], nivel-1)

    profundidad = 10
    partir(bajo, alto, np.arange(len(caras)), profundidad)
    tabla(0x64, "H", puertas)
    tabla(0x7c, "4H2I", hojas)
    tabla(0x80, "B", nodos)
    struct.pack_into("<3H", buf, 0x3a, len(plazas), len(puertas_3d), len(puertas))
    struct.pack_into("<5H", buf, 0x46, len(vertices), len(caras), len(hojas),
                     profundidad, len(muros))
    struct.pack_into("<I", buf, 8, len(buf))
    return buf


def sonido_crss(centros, distancias, gradas):
    """Bloque CRSS (slot 35) de sonido ambiental: aire exterior y público/vítores en las zonas de gradas."""
    def pos_en(s):
        k = int(np.argmin(np.abs(distancias - s)))
        return tuple(float(v) for v in centros[k])

    # Canales: 0=Air, 1=City, 2=Crowds (Doppler), 3=Cheer, 4=Sea
    canales = [[] for _ in range(5)]
    canales[0].append(((0.0, 0.0, 0.0), (0.0, 0.0, 0.0), [(0.0, 0.0, 0.0, 0.25)]))
    for s0, s1 in gradas:
        if s1 <= s0:
            continue
        ga = pos_en(s0)
        gb = pos_en(s1)
        n_pts = max(2, int(round((s1 - s0) / 15.0)) + 1)
        ss = np.linspace(s0, s1, n_pts)
        pts_crowds = [(*pos_en(x)[:1], pos_en(x)[1] + 2.0, pos_en(x)[2], 0.55) for x in ss]
        pts_cheer = [(*pos_en(x)[:1], pos_en(x)[1] + 2.0, pos_en(x)[2], 0.35) for x in ss]
        canales[2].append((ga, gb, pts_crowds))
        canales[3].append((ga, gb, pts_cheer))

    buf = bytearray(0x28)
    buf[0:4] = b"CRSS"
    list_offs = []
    for ch in canales:
        buf.extend(bytes(-len(buf) % 16))
        list_offs.append(len(buf))
        buf.extend(struct.pack("<I", len(ch)))
        # Reservar punteros a cada emisor
        ptrs_pos = len(buf)
        buf.extend(bytes(4 * len(ch)))
        for idx, (ga, gb, pts) in enumerate(ch):
            buf.extend(bytes(-len(buf) % 16))
            eo = len(buf)
            struct.pack_into("<I", buf, ptrs_pos + 4 * idx, eo)
            buf.extend(struct.pack("<I12x3f4x3f4x", len(pts), *ga, *gb))
            for x, y, z, w in pts:
                buf.extend(struct.pack("<4f", x, y, z, w))
    struct.pack_into("<5I", buf, 0x14, *list_offs)
    return bytes(buf)


def _empaquetar_rep4(largo, registros, *, lap_variants=1):
    """Empaqueta un bloque REP4 (slots 44 y 48) a partir de registros dict."""
    buf = bytearray(0x48)
    buf[0:4] = b"REP4"
    rec_base = 0x48
    buf.extend(bytes(0x7C * len(registros)))

    def escribir_curva(pares):
        if not pares:
            return 0
        buf.extend(bytes(-len(buf) % 4))
        off = len(buf)
        buf.extend(struct.pack("<I", len(pares)))
        for t, val in pares:
            buf.extend(struct.pack("<2f", float(t), float(val)))
        return off

    def constante(val):
        return escribir_curva([(0.0, val), (0.333, val), (0.666, val), (1.0, val)])

    def lineal(v0, v1):
        return escribir_curva([(0.0, v0), (1.0, v1)])

    t_max = 0.0
    for i, r in enumerate(registros):
        o = rec_base + 0x7C * i
        t_max = max(t_max, float(r["end"]))
        eye_p = [constante(c) for c in r["eye"]]
        if "look_end" in r:
            look_p = [lineal(a, b) for a, b in zip(r["look"], r["look_end"])]
        else:
            look_p = [constante(c) for c in r.get("look", (0.0, 0.0, 0.0))]
        lens_p = constante(r["lens"])
        off0_p = constante(0.0)
        off1_p = constante(0.0)
        fol0_p = constante(1.0)
        fol1_p = constante(1.0)
        roll_p = constante(0.0)
        struct.pack_into("<I7f", buf, o,
                         r["kind"], r["start"], r["end"],
                         0.0, 0.0, 0.0, r.get("dissolve", 0.0), r.get("aperture", 8.0))
        struct.pack_into("<9I", buf, o + 0x34, *eye_p, *look_p, lens_p, off0_p, off1_p)
        struct.pack_into("<2f4I", buf, o + 0x5C,
                         r.get("fov_min", 6.0), r.get("fov_max", 50.0),
                         fol0_p, fol1_p, roll_p, roll_p)

    struct.pack_into("<I", buf, 0x0C, len(buf))
    struct.pack_into("<2f3I", buf, 0x14, float(largo), float(t_max), int(lap_variants), len(registros), rec_base)
    return bytes(buf)


def repeticion_rep4(largo, camaras):
    """Genera el script de cámaras de repetición REP4 (slot 44) a partir de las cámaras de Enthusia (SEC 4).

    Escribe dos vueltas completas (0..2*L) para que ReplayScript::period() sea 1*L y haga wrap
    automáticamente en la salida y en todas las vueltas de la carrera.
    """
    if not camaras:
        return None
    # Normalizar tramos a [0, largo] ordenados por inicio (partiendo el que cruza meta si s1 <= s0).
    base = []
    for s0, s1, xyz, fov in camaras:
        f = max(8.0, min(35.0, float(fov) if fov > 1.0 else 20.0))
        if s1 > s0:
            base.append((s0, s1, xyz, f))
        else:
            if s1 > 0.0:
                base.append((0.0, s1, xyz, f))
            if s0 < largo:
                base.append((s0, largo, xyz, f))
    base.sort(key=lambda x: x[0])
    registros = []
    for vuelta in (0, 1):
        desp = vuelta * largo
        for k, (s0, s1, xyz, f) in enumerate(base):
            fin = s1 + desp
            if vuelta == 1 and k == len(base) - 1:
                fin += 5.0  # Garantiza int(end / L) == 2 -> period() == L
            registros.append({
                "kind": 4,  # mundo, siguiendo al coche (+0.4 m)
                "start": s0 + desp,
                "end": fin,
                "eye": xyz,
                "lens": f,
                "fov_min": max(5.0, f * 0.6),
                "fov_max": 50.0,
            })
    return _empaquetar_rep4(largo, registros, lap_variants=1)


def escenicas_rep4(largo, camaras, centros, distancias):
    """Genera cámaras escénicas (slot 48) para el fondo de los menús de carrera."""
    if not camaras:
        return None

    def pos_en(s):
        k = int(np.argmin(np.abs(distancias - (s % largo))))
        p = centros[k]
        return (float(p[0]), float(p[1]) + 1.5, float(p[2]))

    paso = max(1, len(camaras) // 5)
    seleccion = camaras[::paso][:5]
    registros = []
    for s0, s1, xyz, fov in seleccion:
        s_a = s0
        s_b = s1 if s1 > s0 else s0 + 80.0
        f = max(15.0, min(35.0, float(fov) if fov > 1.0 else 25.0))
        registros.append({
            "kind": 0x10,  # por tiempo, mirando a look-at
            "start": 0.0,
            "end": 6.0,
            "dissolve": 0.5,
            "eye": xyz,
            "look": pos_en(s_a),
            "look_end": pos_en(s_b),
            "lens": f,
            "fov_min": 10.0,
            "fov_max": 50.0,
        })
    return _empaquetar_rep4(largo, registros, lap_variants=0)
