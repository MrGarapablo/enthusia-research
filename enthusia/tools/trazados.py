"""Reconstruye en planta el eje CSL de un mapa de Enthusia NTSC."""
import argparse
import cmath
import csv
import math
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))  # enthusia_bin y enthusia_car (antes en el toolkit de GT3R)
from enthusia_bin import Enthusia, iso_find, reloc_sections


def perfil(csl, base, s):
    """Curva cúbica por intervalos de distancia absoluta."""
    n, _, offset = struct.unpack_from("<III", csl, base)
    limites = struct.unpack_from(f"<{n+1}f", csl, base+16)
    for i, (a, b) in enumerate(zip(limites, limites[1:])):
        if a-.001 <= s <= b+.001 and b > a:
            p, q, r, t = struct.unpack_from("<4f", csl, base+offset+16*i)
            u = (s-a)/(b-a)
            v = 1-u
            return v**3*p + 3*v*v*u*q + 3*v*u*u*r + u**3*t
    raise ValueError(f"Sin perfil en {s} m")


def parrilla(datos):
    a, n = reloc_sections(datos)[1]
    pos = datos[a:a+n]
    cantidad, inicio = struct.unpack_from("<II", pos, 48)
    if pos[:4] != b"POS " or inicio+112*cantidad != n:
        raise ValueError("Formato POS desconocido")
    for j in range(cantidad):
        p = inicio+112*j
        tipo, indice = struct.unpack_from("<II", pos, p+96)
        if tipo == 1:
            yield indice, *struct.unpack_from("<3f", pos, p+48)


def bloque_csl(datos):
    secciones = [datos[a:a+n] for a, n in reloc_sections(datos)]
    bloque = secciones[3]
    inicio, tam = struct.unpack_from("<II", bloque, 4)
    csl = bloque[inicio:inicio+tam]
    if csl[:4] != b"CSL\0":
        raise ValueError("Falta CSL")
    largo = struct.unpack_from("<f", csl, 48)[0]
    pvc = secciones[5]
    # La visibilidad PVC repite la longitud del eje, pero no siempre al centímetro (124/175: 9 cm más que
    # su CSL). Solo sirve para detectar datos de otro trazado.
    if pvc[:4] != b"PVC\0" or abs(struct.unpack_from("<f", pvc, 20)[0] - largo) > 1:
        raise ValueError("Longitud PVC incompatible")
    return csl


def subbloques_csl(datos):
    """Sub-bloques de la sección 3 por firma y código: 'CSL', 'CSLW/HO', 'CSLD/RL', 'CSLE/FP', 'CSLP/RM'."""
    a, n = reloc_sections(datos)[3]
    bloque = datos[a:a+n]
    salida = {}
    for i in range(struct.unpack_from("<I", bloque, 0)[0]):
        inicio, tam = struct.unpack_from("<II", bloque, 4+8*i)
        firma = bloque[inicio:inicio+4].rstrip(b"\0").decode("latin1")
        codigo = bloque[inicio+4:inicio+6].rstrip(b"\0").decode("latin1")
        salida[f"{firma}/{codigo}" if codigo else firma] = bloque[inicio:inicio+tam]
    return salida


def linea_carrera(datos):
    """Trazada de la IA de Enthusia (sub-bloque `CSLD`, código «RL»): función s -> desplazamiento lateral (m).

    Mismo formato que los perfiles de CSL: en +0x30 el número de curvas y el offset de la primera (desde +0x30);
    cada curva son tramos de distancia absoluta con una cúbica de Bézier. Como en CSL, el lateral positivo
    apunta a la izquierda. Devuelve None si el circuito no la trae.
    """
    rl = subbloques_csl(datos).get("CSLD/RL")
    if rl is None:
        return None
    curvas, primera = struct.unpack_from("<II", rl, 0x30)
    if curvas < 1:
        return None
    return lambda s: perfil(rl, 0x30+primera, s)


def _perfil_clamp(csl, base, s):
    """Evalúa `perfil()` acotando `s` al rango de la curva."""
    n = struct.unpack_from("<I", csl, base)[0]
    a = struct.unpack_from("<f", csl, base + 16)[0]
    b = struct.unpack_from("<f", csl, base + 16 + 4 * n)[0]
    if b >= a:
        s = min(b, max(a, float(s)))
    return perfil(csl, base, s)


def ambiente_rm(datos):
    """Parámetros de niebla, luz y clima del sub-bloque `CSLP/RM`.

    Indexa las entradas por `(ident, sub)` para distinguir `sub=1` y `sub=2` (p. ej. niebla
    RGB en 115, 118, 120 y 127). Mantiene compatibilidad con `niebla_rgb` y `luz_s` y añade:
      - `niebla_rgb_s2`: tuple `(r, g, b)` cuando existe `sub=2`
      - `niebla_inicio` (id=3), `niebla_fin` (id=5), `niebla_min` (id=6)
      - `far_clip` (id=15, acotado a [600, 5000] m)
      - `sol_intensidad` (id=16 / 255.0), `es_noche` (id16 == 0), `tiene_sol_directo` (id20 y id16 > 0)
      - `tinte_s`: fn(s) -> (r/128, g/128, b/128) desde id=17, 18, 19
      - `luz_s`: fn(s) -> 0..1 desde id=13 / 255.0
      - `luz_tunel_s`: fn(s) -> 0..1 combinando id=13 / 255.0 con id=12
      - `ambiente_s`: fn(s) -> (r/128, g/128, b/128) desde id=9, 10, 11
      - `sol_s`: fn(s) -> opacidad de la sombra del sol, 0..1.5, desde id=20
      - `gamma_rm` (id=14), `cielo_tinte` (id=21, 22, 23)
    Devuelve None si falta el sub-bloque.
    """
    rm = subbloques_csl(datos).get("CSLP/RM")
    if rm is None:
        return None
    n_rm, base_rm = struct.unpack_from("<II", rm, 0x30)
    por_id_sub = {}
    for i in range(n_rm):
        off_rel, ident, sub, _ = struct.unpack_from("<4I", rm, 0x40 + 16 * i)
        key = (ident, sub)
        if key not in por_id_sub:
            por_id_sub[key] = 0x30 + base_rm + off_rel

    def rm_base(ident, sub=None):
        if sub is not None:
            return por_id_sub.get((ident, sub))
        for cand in (0xFFFFFFFF, 1, 2, 0):
            if (ident, cand) in por_id_sub:
                return por_id_sub[(ident, cand)]
        for (i, _s), off in por_id_sub.items():
            if i == ident:
                return off
        return None

    def rm_val(ident, s=0.0, sub=None):
        off = rm_base(ident, sub=sub)
        if off is None:
            return None
        return _perfil_clamp(rm, off, s)

    def rm_rgb(ids, scale=255.0, sub=None):
        offs = [rm_base(k, sub=sub) for k in ids]
        if any(o is None for o in offs):
            return None
        return tuple(min(1.0, max(0.0, _perfil_clamp(rm, o, 0.0) / scale)) for o in offs)

    res = {}
    fog1 = rm_rgb((0, 1, 2), 255.0, sub=None)
    if fog1 is not None:
        res["niebla_rgb"] = fog1
    fog2 = rm_rgb((0, 1, 2), 255.0, sub=2)
    if fog2 is not None:
        res["niebla_rgb_s2"] = fog2

    # SLUS_209.67 0x135318/0x2619b0: FOG lineal de 2,55·(100−id4) en id3 m a 2,55·(100−id6) en id5 m.
    for clave, ident in (("niebla_inicio", 3), ("niebla_pct_inicio", 4), ("niebla_fin", 5),
                         ("niebla_min", 6), ("gamma_rm", 14)):
        v = rm_val(ident, 0.0)
        if v is not None:
            res[clave] = float(v)

    far_v = rm_val(15, 0.0)
    if far_v is not None:
        res["far_clip"] = float(min(5000.0, max(600.0, far_v)))

    id16 = rm_val(16, 0.0)
    if id16 is not None:
        res["sol_intensidad"] = min(1.0, max(0.0, float(id16) / 255.0))
        res["es_noche"] = id16 <= 0.5
        res["tiene_sol_directo"] = (rm_base(20) is not None) and (id16 > 0.5)
    elif rm_base(20) is not None:
        res["tiene_sol_directo"] = False

    cielo = rm_rgb((21, 22, 23), 255.0)
    if cielo is not None:
        res["cielo_tinte"] = cielo

    p13 = rm_base(13)
    p12 = rm_base(12)
    if p13 is not None:
        res["luz_s"] = lambda s, _p13=p13: min(1.0, max(0.0, _perfil_clamp(rm, _p13, float(s)) / 255.0))
    if p13 is not None or p12 is not None:
        def _luz_tunel(s, _p13=p13, _p12=p12):
            f13 = min(1.0, max(0.0, _perfil_clamp(rm, _p13, float(s)) / 255.0)) if _p13 is not None else 1.0
            f12 = min(1.0, max(0.0, _perfil_clamp(rm, _p12, float(s)))) if _p12 is not None else 1.0
            return f13 * f12
        res["luz_tunel_s"] = _luz_tunel

    p17, p18, p19 = rm_base(17), rm_base(18), rm_base(19)
    if None not in (p17, p18, p19):
        res["tinte_s"] = lambda s, _ps=(p17, p18, p19): tuple(
            max(0.0, _perfil_clamp(rm, o, float(s)) / 128.0) for o in _ps
        )

    p9, p10, p11 = rm_base(9), rm_base(10), rm_base(11)
    if None not in (p9, p10, p11):
        res["ambiente_s"] = lambda s, _ps=(p9, p10, p11): tuple(
            max(0.0, _perfil_clamp(rm, o, float(s)) / 128.0) for o in _ps
        )

    p20 = rm_base(20)
    if p20 is not None:
        res["sol_s"] = lambda s, _p=p20: max(0.0, _perfil_clamp(rm, _p, float(s)))

    return res or None


def suavizar_lateral(offsets, pasos, max_pendiente=0.18, vueltas=4):
    """Limita la pendiente lateral (m de desplazamiento por m de avance) en una polilínea cerrada.

    Útil para suavizar las líneas de adelantamiento 1/2 tras recortar contra `MARGEN_BORDE`.
    """
    out = [float(x) for x in offsets]
    n = len(out)
    if n < 2 or max_pendiente <= 0:
        return out
    for _ in range(vueltas):
        for k in range(n):
            j = (k - 1) % n
            lim = max_pendiente * float(pasos[j])
            if out[k] > out[j] + lim:
                out[k] = out[j] + lim
            elif out[k] < out[j] - lim:
                out[k] = out[j] - lim
        for k in range(n - 1, -1, -1):
            j = (k + 1) % n
            lim = max_pendiente * float(pasos[k])
            if out[k] > out[j] + lim:
                out[k] = out[j] + lim
            elif out[k] < out[j] - lim:
                out[k] = out[j] - lim
    return out


def obstaculos(datos):
    """Obstáculos del sub-bloque `CSLW/HO` (pilares, barreras y postes dentro o junto a la calzada), como polígonos
    [(x, z), ...]. Registros de 32 B desde +0x40: tipo, s, x, z del centro y, con tipo 0 (poste), el radio; con tipo 1
    (caja), radio envolvente, largo, ancho y rumbo (el largo va por (cos, −sin))."""
    ho = subbloques_csl(datos).get("CSLW/HO")
    salida = []
    if ho is None or len(ho) < 0x40:
        return salida
    for i in range(struct.unpack_from("<I", ho, 0x30)[0]):
        tipo, _s, x, z, a, largo, ancho, rumbo = struct.unpack_from("<I7f", ho, 0x40 + 32*i)
        if tipo == 0:
            n = 8 if a >= .5 else 4
            salida.append([(x + a*math.cos(2*math.pi*k/n), z + a*math.sin(2*math.pi*k/n)) for k in range(n)])
        elif tipo == 1:
            u, v = (largo/2*math.cos(rumbo), -largo/2*math.sin(rumbo)), (ancho/2*math.sin(rumbo), ancho/2*math.cos(rumbo))
            salida.append([(x + p*u[0] + q*v[0], z + p*u[1] + q*v[1]) for p, q in ((1, 1), (-1, 1), (-1, -1), (1, -1))])
    return salida


def zonas_fp(datos):
    """Zonas de ambiente/efecto del sub-bloque `CSLE/FP`: lista de (s_inicio, s_fin, tipo).

    En Enthusia, tipo 210 marca túneles (eco/reverb) y tipo 211 zonas de gradas/público.
    """
    fp = subbloques_csl(datos).get("CSLE/FP")
    if fp is None or len(fp) < 0x40:
        return []
    n = struct.unpack_from("<I", fp, 0x30)[0]
    salida = []
    for i in range(n):
        off = 0x40 + 0x60 * i
        if off + 12 > len(fp):
            break
        s0, s1, tipo = struct.unpack_from("<ffI", fp, off)
        salida.append((s0, s1, tipo))
    return salida


def camaras_sec4(datos):
    """Cámaras de repetición de la sección 4 del RELOC: lista de (s_ini, s_fin, (x, y, z), fov)."""
    a, n = reloc_sections(datos)[4]
    s4 = datos[a:a+n]
    if len(s4) < 0x40:
        return []
    u0, _, o1, o2 = struct.unpack_from("<4I", s4, 0)
    if not (o1 < o2 < u0 <= len(s4)) or (o2 - o1) % 32:
        return []
    n_cams = (o2 - o1) // 32
    if (u0 - o2) < 0xB0 * n_cams:
        return []
    salida = []
    for i in range(n_cams):
        s0, s1 = struct.unpack_from("<2f", s4, o1 + 32 * i)
        idx = struct.unpack_from("<I", s4, o1 + 32 * i + 12)[0]
        base = o2 + 0xB0 * idx
        if base + 0xB0 > u0:
            continue
        xyz = struct.unpack_from("<3f", s4, base)
        fov = struct.unpack_from("<f", s4, base + 0x48)[0]
        salida.append((s0, s1, xyz, fov))
    return salida


def _tabla_sectores_elf(iso, indice_circuito):
    """Valores de la tabla 0x37ff90 de SLUS_209.67 para un circuito ([] si no está)."""
    with open(iso, "rb") as f:
        lba, sz = iso_find(f, "SLUS_209.67")
        f.seek(lba * 2048)
        elf = f.read(sz)
    vdiff = 0x374600 - 0x275600
    ptr_off = 0x37FF90 + 4 * indice_circuito
    if ptr_off + 4 > len(elf):
        return []
    target = struct.unpack_from("<I", elf, ptr_off)[0] - vdiff
    if not (0x27EC00 <= target < 0x27F800):
        return []
    vals = []
    off = target
    while off + 4 <= len(elf):
        if struct.unpack_from("<I", elf, off)[0] == 0xFFFFFFFF:
            break
        vals.append(struct.unpack_from("<f", elf, off)[0])
        off += 4
    return vals


def salida_meta_elf(iso, indice_circuito):
    """Línea de salida y meta (m) de un trazado punto a punto en la tabla 0x37ff90 de SLUS_209.67.

    La tabla es [antes de la salida, salida, (parcial, parcial - 100, parcial)..., meta]. En los circuitos la
    meta es la propia salida; en Dragon Range son distintas: subida (mapa 132, índice 20) 670 y 5715,4 m;
    bajada (mapa 182, índice 70) 408,3 y 5453,5 m. None si la tabla no está.
    """
    vals = _tabla_sectores_elf(iso, indice_circuito)
    if len(vals) < 3:
        return None
    return float(vals[1]), float(vals[-1])


def sectores_elf(iso, indice_circuito):
    """Distancias de los checkpoints de sector (T1, T2...) desde la tabla 0x37ff90 de SLUS_209.67.

    Índices conocidos: 1=Autumn Hill (800, 1145 m), 2=Autumn Mountain, 3=Victoria Garden,
    8/9=Marco Strada (540, 1165 m). Devuelve [] si no se encuentra la tabla.
    """
    with open(iso, "rb") as f:
        lba, sz = iso_find(f, "SLUS_209.67")
        f.seek(lba * 2048)
        elf = f.read(sz)
    vdiff = 0x374600 - 0x275600
    ptr_off = 0x37FF90 + 4 * indice_circuito
    if ptr_off + 4 > len(elf):
        return []
    target = struct.unpack_from("<I", elf, ptr_off)[0] - vdiff
    if not (0x27EC00 <= target < 0x27F800):
        return []
    # Formato: [pre_meta, meta, s1, s1-100, s1, s2, s2-100, s2, ..., meta, 0xffffffff]
    vals = []
    off = target
    while off + 4 <= len(elf):
        raw = struct.unpack_from("<I", elf, off)[0]
        if raw == 0xFFFFFFFF:
            break
        vals.append(struct.unpack_from("<f", elf, off)[0])
        off += 4
    # Los cortes de sector están en índices 2, 5, 8... (cada triple [s, s-100, s]), excluyendo el cierre final.
    if len(vals) < 6:
        return []
    cortes = []
    k = 2
    while k + 2 < len(vals):
        s_val = vals[k]
        if abs(vals[k + 2] - s_val) < 1.0 and s_val > 0.0:
            cortes.append(float(s_val))
        k += 3
    return cortes


def franjas_superficie(datos):
    """Superficie física del CSL: por tramo del eje, franjas transversales y rangos de distancia con su índice.

    El juego (0x1070e8 -> 0x101e68/0x101d90 -> 0x1013b8, NTSC) busca el tramo por distancia y, en él, la franja que
    contiene el desplazamiento lateral; la palabra de superficie de la rueda (coche +0xDF0 + 0xF0·rueda) es
    (valor << 8) | 1 del rango de capa 1 o 2 que contiene s, e índice de la tabla 0x39F948 = valor − 1.
    Formato: tramo p = 64 + 80·i, +68 (tabla, franjas, base); franja de 16 B en curvas+tabla: (curva A, curva B,
    rangos, n), curvas en curvas+base+desplazamiento (perfiles laterales con signo CSL, positivo a la izquierda);
    rango de 16 B en curvas+base+rangos: (s_ini, s_fin, capa, valor). La capa 3 no es superficie de rueda.
    Devuelve [(s_tramo, [(curva_a, curva_b, [(s_ini, s_fin, indice), ...]), ...]), ...] (curvas: bases para perfil)."""
    csl = bloque_csl(datos)
    n, _, curvas = struct.unpack_from("<III", csl, 52)
    salida = []
    for i in range(n):
        p = 64 + 80*i
        s_tramo = struct.unpack_from("<f", csl, p+32)[0]
        tabla, cantidad, base = struct.unpack_from("<III", csl, p+68)
        franjas = []
        for j in range(cantidad):
            a, b, rangos, nr = struct.unpack_from("<IIII", csl, curvas+tabla+16*j)
            lista = []
            for k in range(nr):
                s0, s1, capa, valor = struct.unpack_from("<ffII", csl, curvas+base+rangos+16*k)
                if capa in (1, 2) and valor > 0:
                    lista.append((s0, s1, valor - 1))
            franjas.append((curvas+base+a, curvas+base+b, lista))
        salida.append((s_tramo, franjas))
    return salida


class SuperficieCSL:
    """Índice de superficie de Enthusia en (s, lateral CSL), o -1 si no hay franja ni rango."""

    def __init__(self, datos):
        self.csl = bloque_csl(datos)
        self.tramos = franjas_superficie(datos)
        self.inicios = [t[0] for t in self.tramos]
        self.vacio = not any(r for _, fr in self.tramos for *_, r in fr)
        # En los circuitos de sentido inverso las franjas están reflejadas sin desplazar los rangos: cada uno va con
        # la línea que cierra la franja, no con la que la abre, y la que queda sin rangos es la primera, no la última.
        self.inverso = (any(not fr[0][2] for _, fr in self.tramos if fr)
                        and all(fr[-1][2] for _, fr in self.tramos if fr))

    def __call__(self, s, lateral):
        import bisect
        i = max(0, bisect.bisect_right(self.inicios, s) - 1)
        # Cada franja ocupa desde su línea (curva A, lateral) hasta la de la franja siguiente, hacia la derecha; la
        # curva B es la altura, como en `laterales`. Wintertraum (119): el adoquín de meta (0x14) entre +10,2 y
        # −6,0 m y la nieve (0x16) entre +5 y −5 m, como en los savestates.
        franjas = self.tramos[i][1]
        lineas = []
        for a, _b, _r in franjas:
            try:
                lineas.append(_perfil_clamp(self.csl, a, s))
            except ValueError:
                lineas.append(None)
        mejor, dmin = -1, math.inf
        for j, (_a, _b, rangos) in enumerate(franjas):
            indice = next((v for s0, s1, v in rangos if s0 - .01 <= s <= s1 + .01), None)
            if indice is None or lineas[j] is None:
                continue
            otras = lineas[:j][::-1] if self.inverso else lineas[j+1:]
            siguiente = next((x for x in otras if x is not None), None)
            if siguiente is None:
                continue
            lo, hi = min(lineas[j], siguiente), max(lineas[j], siguiente)
            d = 0.0 if lo <= lateral <= hi else min(abs(lateral - lo), abs(lateral - hi))
            if d < dmin:
                mejor, dmin = indice, d
        return mejor


def tabla_superficies_elf(iso):
    """Tabla de superficies de SLUS_209.67 (0x39F948, 38 entradas de 6 floats) con el agarre relativo.

    f0, f1: agarre (con a1=1, rueda +0x74 = f0·x − f0 + f1; x = 1,2 en el coche medido); f2: resistencia a la
    rodadura (0x111f38: (f2 + 0,01)·…); f3: entero, ×0,4 si no es 0 (0x110050; 0 en todas); f4, f5: periodo y
    amplitud del traqueteo (0x18ac18). Agarre relativo = (0,2·f0 + f1) / (0,2·f0 + f1 de 0x02, asfalto)."""
    with open(iso, "rb") as f:
        lba, sz = iso_find(f, "SLUS_209.67")
        f.seek(lba * 2048)
        elf = f.read(sz)
    filas = [struct.unpack_from("<6f", elf, 0x39F948 - 0xFF000 + 24*i) for i in range(38)]
    ref = .2*filas[2][0] + filas[2][1]
    return [(*fila, (.2*fila[0] + fila[1]) / ref) for fila in filas]


def laterales(datos, distancias):
    """Secciones de izquierda a derecha (distancia lateral, altura relativa)."""
    csl = bloque_csl(datos)
    n, _, curvas = struct.unpack_from("<III", csl, 52)
    tramos = [64+80*i for i in range(n)]
    for s in distancias:
        p = next(p for p in reversed(tramos) if struct.unpack_from("<f", csl, p+32)[0] <= s)
        tabla, cantidad, base = struct.unpack_from("<III", csl, p+68)
        puntos = []
        for i in range(cantidad):
            x, y = struct.unpack_from("<II", csl, curvas+tabla+16*i)
            try:
                # El lateral positivo de CSL apunta a la izquierda.
                punto = (-perfil(csl, curvas+base+x, s), perfil(csl, curvas+base+y, s))
            except ValueError:
                # Algunos bordillos solo ocupan parte del tramo.
                if i in (0, cantidad-1):
                    raise
                continue
            # Al terminar un piano hay perfiles coincidentes a distintas
            # alturas. Conservar la cota interior de la calzada.
            if puntos and abs(punto[0]-puntos[-1][0]) < .2:
                if punto[0] < 0:
                    puntos[-1] = (min(puntos[-1][0], punto[0]), punto[1])
                else:
                    puntos[-1] = (max(puntos[-1][0], punto[0]), puntos[-1][1])
            else:
                puntos.append(punto)
        yield sorted(puntos)


def eje(datos):
    csl = bloque_csl(datos)
    largo, n, cerrado, curvas = struct.unpack_from("<fIII", csl, 48)
    tramos = []
    for j in range(n):
        p = 64 + 80*j
        x, z, tx, tz = struct.unpack_from("<2f8x2f", csl, p)
        inicio, longitud, tipo, r_clotoide, radio = struct.unpack_from("<ffI4xf4xf", csl, p+32)
        if tipo in (1, 2):
            radio = r_clotoide
        tramos.append((complex(x, z), complex(tx, tz), inicio, longitud, tipo, radio))
    puntos = []
    errores = []
    for j, (a, t, s, l, tipo, r) in enumerate(tramos):
        siguiente = j+1 < n or cerrado
        b, v = tramos[(j+1) % n][:2]

        def posicion(d):
            if tipo == 3:
                return a + t*d
            if tipo == 0:
                return a + t*1j*r*(cmath.exp(-1j*d/r)-1)
            if tipo not in (1, 2) or not siguiente:
                raise ValueError(f"Tramo no resuelto: {j}, tipo {tipo}")
            # Clotoide exacta (espiral de Euler): tipo 1 entrada (0 -> 1/r), tipo 2 salida (1/r -> 0).
            if not math.isfinite(r) or r == 0.0 or l <= 0.0 or d <= 0.0:
                return a + t*d
            k0, k1 = (0.0, 1.0/r) if tipo == 1 else (1.0/r, 0.0)
            dk = (k1 - k0) / l
            pasos_cl = max(16, int(math.ceil(d * 4.0)))
            ds = d / pasos_cl
            th0 = cmath.phase(t)
            pos = a
            for idx in range(pasos_cl):
                sm = (idx + 0.5) * ds
                ang = th0 - (k0 * sm + 0.5 * dk * sm * sm)
                pos += cmath.exp(1j * ang) * ds
            return pos

        if j+1 < n and tipo in (0, 1, 2, 3):
            errores.append(abs(posicion(l)-b))
        # Algunas vueltas repiten el arco de meta a ambos lados del cero.
        ini, fin = max(0, s), min(largo, s+l)
        pasos = max(1, math.ceil((fin-ini)/2))
        for k in range(pasos+int(j == n-1)):
            m = ini + (fin-ini)*k/pasos
            xy = posicion(m-s)
            base = curvas + struct.unpack_from("<I", csl, 128+80*j)[0]
            puntos.append((m, xy.real, xy.imag, j, tipo, perfil(csl, base, m)))
    if cerrado:
        errores.append(math.dist(puntos[0][1:3], puntos[-1][1:3]))
    return puntos, largo, cerrado, max(errores, default=0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso")
    parser.add_argument("destino", type=Path)
    parser.add_argument("entradas", type=int, nargs="+")
    args = parser.parse_args()
    disco = Enthusia(args.iso)
    args.destino.mkdir(parents=True, exist_ok=True)
    for i in args.entradas:
        datos = disco.read(i)
        puntos, largo, cerrado, error = eje(datos)
        base = args.destino / f"mapa_{i}"
        with base.with_suffix(".csv").open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(("s_m", "x", "z", "tramo", "tipo", "y"))
            w.writerows(puntos)
        with base.with_suffix(".pos.csv").open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(("puesto", "x", "y_pos", "z"))
            w.writerows(parrilla(datos))
        xs, zs = zip(*[(x, z) for _, x, z, *_ in puntos])
        vista = f"{min(xs)-10} {min(zs)-10} {max(xs)-min(xs)+20} {max(zs)-min(zs)+20}"
        linea = " ".join(f"{x:.3f},{z:.3f}" for x, z in zip(xs, zs))
        base.with_suffix(".svg").write_text(
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{vista}">'
            f'<polyline points="{linea}" stroke="#238" stroke-width="4" fill="none"/>'
            f'<circle cx="{xs[0]}" cy="{zs[0]}" r="6" fill="red"/></svg>')
        aprox = len({j for _, _, _, j, tipo, _ in puntos if tipo in (1, 2)})
        print(f"{i}: {largo:.2f} m, cerrado={cerrado}, aproximados={aprox}, "
              f"error máximo recta/arco→siguiente={error:.4f} m")


if __name__ == "__main__":
    main()
