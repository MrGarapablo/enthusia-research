"""Course map and racing line helpers from the GT3R toolkit."""
import math
import struct
import shutil
import subprocess
import gt3course as G

SEG_WP = 6

SIMPLE_TOL = 0.4

SIMPLE_MIN_RUN = 2

def fit_circle(pts):
    """Centro y radio (sin signo) del círculo de mínimos cuadrados (Kasa) que mejor ajusta `pts`
    [(x, z)]; None si están prácticamente alineados (el sistema sale mal condicionado)."""
    n = len(pts)
    sx = sum(p[0] for p in pts); sz = sum(p[1] for p in pts)
    sxx = sum(p[0] * p[0] for p in pts); szz = sum(p[1] * p[1] for p in pts)
    sxz = sum(p[0] * p[1] for p in pts)
    sxxx = sum(p[0] ** 3 for p in pts); szzz = sum(p[1] ** 3 for p in pts)
    sxzz = sum(p[0] * p[1] * p[1] for p in pts); sxxz = sum(p[0] * p[0] * p[1] for p in pts)
    mx, mz = sx / n, sz / n
    a11 = sxx - sx * mx; a12 = sxz - sx * mz
    a21 = sxz - sz * mx; a22 = szz - sz * mz
    b1 = 0.5 * (sxxx + sxzz - (sxx + szz) * mx)
    b2 = 0.5 * (szzz + sxxz - (sxx + szz) * mz)
    det = a11 * a22 - a12 * a21
    if abs(det) < 1e-9:
        return None
    cx = (b1 * a22 - b2 * a12) / det
    cz = (b2 * a11 - b1 * a21) / det
    r = math.sqrt(sum((p[0] - cx) ** 2 + (p[1] - cz) ** 2 for p in pts) / n)
    return cx, cz, r

def _straight_dev(pts):
    ax, az = pts[0]; bx, bz = pts[-1]
    dx, dz = bx - ax, bz - az
    length = math.hypot(dx, dz)
    if length < 1e-6:
        return 0.0
    dx, dz = dx / length, dz / length
    return max(abs((p[0] - ax) * dz - (p[1] - az) * dx) for p in pts)

def _arc_dev(pts, fit):
    if fit is None:
        return math.inf
    cx, cz, r = fit
    if r > 1500:
        return math.inf  # por encima de esto siempre se prefiere recta (ver build_simple_points)
    return max(abs(math.hypot(p[0] - cx, p[1] - cz) - r) for p in pts)

def segment_track(points, tol=SIMPLE_TOL, min_run=SIMPLE_MIN_RUN, vetados=()):
    """`points`: lista NO circular (ya rotada para empezar donde convenga) de (x, z). Ajuste voraz:
    extiende cada tramo (recta o arco) mientras quepa dentro de `tol`; devuelve
    [(start, end, es_recta, fit_circulo_o_None)] con tramos consecutivos que comparten extremos,
    cubriendo todo el índice 0..len(points)-1. Ningún tramo acaba en un índice de `vetados`."""
    n = len(points)
    segs = []
    start = 0
    while start < n - 1:
        end = min(start + min_run, n - 1)
        last_good = None
        while end < n:
            window = points[start:end + 1]
            sd = _straight_dev(window)
            fit = fit_circle(window) if len(window) >= 3 else None
            ad = _arc_dev(window, fit)
            if sd <= tol or ad <= tol:
                if end not in vetados:
                    last_good = (end, sd <= tol, fit)
                end += 1
            else:
                break
        if last_good is None:  # ni con el tramo mínimo cabe: se acepta igual (caso raro)
            end = min(start + min_run, n - 1)
            while end in vetados and end < n - 1:
                end += 1
            window = points[start:end + 1]
            fit = fit_circle(window) if len(window) >= 3 else None
            segs.append((start, end, False, fit))
            start = end
            continue
        e, is_straight, fit = last_good
        segs.append((start, e, is_straight, fit))
        start = e
    return segs


def build_simple_points_raw(main_wp, n, lap, tol=SIMPLE_TOL, cerrado=True, vetados=()):
    """Segmenta la trazada suavizada y devuelve una lista de tuplas en coma flotante
    `(kind, x, z, seg, radius, heading, brake_adjust, speed_adjust)` (sin cuantizar a 1/4096),
    con centro y tangente exactos para cada arco. Devuelve `(pts, n_puntos, n_arcos)`.
    Con `cerrado=False` (punto a punto) no se mezclan ni se unen la salida y el final.
    `vetados`: índices de `main_wp` donde no puede haber un punto (p. ej. bajo un puente)."""
    raw = [(w['P'][0] + w['Q'][0] * w['path'][0], w['P'][2] + w['Q'][2] * w['path'][0]) for w in main_wp]
    smooth = [(sum(raw[(i + j) % n][0] for j in range(-2, 3)) / 5, sum(raw[(i + j) % n][1] for j in range(-2, 3)) / 5)
              for i in range(n)]
    if cerrado:
        dists = [w['score'][1] % lap for w in main_wp]
        k0 = min(range(n), key=lambda i: dists[i])
        order = list(range(k0, n)) + list(range(0, k0))
        pts_ord = [smooth[i] for i in order] + [smooth[order[0]]]  # cierra el círculo con una copia
    else:
        # La media de 5 muestras se estrecha en los extremos: nunca toma puntos del otro cabo.
        for i in (0, 1, n - 2, n - 1):
            m = min(i, n - 1 - i)
            v = raw[i - m:i + m + 1]
            smooth[i] = (sum(p[0] for p in v) / len(v), sum(p[1] for p in v) / len(v))
        # Terminar dos segmentos antes del borde: en los últimos metros GT4R no encuentra tramo de carretera, da
        # distancia 0 al punto y `CourseLines::place` toma siempre el tramo del último punto al primero.
        order = list(range(n - 2 * SEG_WP))
        pts_ord = [smooth[i] for i in order]
    segs = segment_track(pts_ord, tol=tol, vetados={k for k, i in enumerate(order) if i in vetados})

    def seg_field(i):
        return order[i % n] // SEG_WP

    out = []
    arcs = 0
    for (s, e, is_straight, fit) in segs:
        x, z = pts_ord[s]
        xn, zn = pts_ord[s + 1]  # vecino inmediato dentro del propio tramo, para el rumbo en rectas
        tx, ty = xn - x, -(zn - z)
        tl = math.hypot(tx, ty)
        tx, ty = tx / tl, ty / tl
        h = math.atan2(-tx, ty)
        radius = 0.0
        if not is_straight and fit is not None and fit[2] <= 1500:
            cx, cz, r = fit
            # GT3/GT4 reconstruyen el centro como (a.x - r*cos(h), a.y - r*sin(h)) en el marco
            # del simulador (x, -z). Proyectamos el centro sobre la mediatriz de a..b y calculamos
            # r y h exactos sobre ese círculo para que el arco pase por ambos extremos sin abombarse.
            ax, ay = x, -z
            bx, by = pts_ord[e][0], -pts_ord[e][1]
            cy = -cz
            dx, dy = cx - ax, cy - ay
            cr = tx * dy - ty * dx
            sign = 1.0 if cr > 0 else -1.0
            mx, my = 0.5 * (ax + bx), 0.5 * (ay + by)
            ux, uy = bx - ax, by - ay
            chord = math.hypot(ux, uy)
            if chord > 1e-6:
                nx, ny = -uy / chord, ux / chord
                proj = (cx - mx) * nx + (cy - my) * ny
                cx2, cy2 = mx + proj * nx, my + proj * ny
                r2 = math.hypot(ax - cx2, ay - cy2)
                if r2 <= 1500:
                    radius = sign * r2
                    h = math.atan2(ay - cy2, ax - cx2) if radius > 0 else math.atan2(cy2 - ay, cx2 - ax)
        kind = 1 if radius else 0
        out.append((kind, x, z, seg_field(s), radius, h, 0, 0))
        if radius:
            arcs += 1
    if not cerrado:
        # El último tramo termina en su propio punto, no en el primero.
        (xa, za), (x, z) = pts_ord[-2:]
        out.append((0, x, z, seg_field(len(order) - 1), 0.0, math.atan2(-(x - xa), -(z - za)), 0, 0))
    return out, len(out), arcs


HAVE_MAGICK = shutil.which('magick') is not None

def course_map(points):
    """GTCM del HUD, trazado a partir de las coordenadas GT3 de la línea de carrera."""
    size = 128
    xs, zs = zip(*points)
    ox, oz = (min(xs) + max(xs)) / 2, (min(zs) + max(zs)) / 2
    scale = (size - 16) / max(max(xs) - min(xs), max(zs) - min(zs))
    coords = ' '.join('%.2f,%.2f' % (size / 2 + (x - ox) * scale,
                                     size / 2 + (z - oz) * scale) for x, z in points)
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128">'
           '<polyline points="%s" fill="none" stroke="#111" stroke-width="5" '
           'stroke-linejoin="round" stroke-linecap="round"/>'
           '<polyline points="%s" fill="none" stroke="white" stroke-width="3" '
           'stroke-linejoin="round" stroke-linecap="round"/></svg>') % (coords, coords)
    if HAVE_MAGICK:
        rgba = subprocess.run(['magick', '-background', 'none', 'svg:-', '-depth', '8', 'rgba:-'],
                              input=svg.encode(), capture_output=True, check=True).stdout
    else:  # Windows sin ImageMagick: la misma polilínea con Pillow (4x de supermuestreo)
        from PIL import Image, ImageDraw
        k = 4
        img = Image.new('RGBA', (size * k, size * k), (0, 0, 0, 0))
        dr = ImageDraw.Draw(img)
        pts = [(size / 2 * k + (x - ox) * scale * k, size / 2 * k + (z - oz) * scale * k) for x, z in points]
        dr.line(pts, fill=(17, 17, 17, 255), width=5 * k, joint='curve')
        dr.line(pts, fill=(255, 255, 255, 255), width=3 * k, joint='curve')
        rgba = img.convert('RGBa').resize((size, size), Image.LANCZOS).convert('RGBA').tobytes()
    if len(rgba) != size * size * 4:
        raise ValueError('tamaño inesperado del mapa')
    header = bytearray(0x30)
    header[:4] = b'GTCM'
    struct.pack_into('<IIffffI', header, 0x10, size, size, ox, oz, scale, 0, 0x30)
    texture = G.tex1_set([(size, size, rgba)])
    struct.pack_into('<I', header, 0x0c, len(header) + len(texture))
    return bytes(header) + texture
