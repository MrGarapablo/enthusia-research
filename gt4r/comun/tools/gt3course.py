#!/usr/bin/env python3
"""Escritores de las piezas de un fichero de circuito de GT3 (formato de docs/formats/course.md de
GT3 Revisited) a partir de datos propios, sin partir de un modelo del disco:

  tex1_set()     un Tex1 de texturas PSMCT32 (subidas como PSMCT32 lineal: no hace falta swizzle)
  Gtm1Builder    un GTM1 de escenario: nodos -> juego de texturas -> chunks pre-iluminados
                 (kind 0: posición, color V4-8, ST) en paquetes VIF como los de Trial Mountain
  gtrw()         la carretera: segmentos, materiales, muros, checkpoints, parrilla y las
                 rejillas de búsqueda A (triángulos) y B (puntos de muro)
  ai_lines()     la ranura 31 (versión 8): rectas y arcos entre puntos
  container()    las 48 ranuras

Coordenadas: las de GT3 (metros, mano derecha, Y arriba). Las trazadas IA se guardan en el marco
del simulador (x negada, 1/4096 m).
"""
import math
import struct


def align(b, n=16):
    b.extend(b'\0' * ((-len(b)) % n))


# ---------------------------------------------------------------- Tex1 ----------------------------

def csm1_swizzle(i):
    """Permutación CSM1 de paletas CT32 de 256 entradas (es su propia inversa)."""
    return (i & ~0x18) | ((i & 0x08) << 1) | ((i & 0x10) >> 1)


def tex1_set(images, clamps=None, clut_anims=None, tccs=None):
    """images: [(w, h, rgba)] con w, h potencias de 2 entre 8 y 1024 y alfa 0..255.
    clamps: secuencia opcional de registros GS CLAMP por textura (0x00=repeat UV,
    0x01=clamp U, 0x04=clamp V, 0x05=clamp UV). Por defecto usa 0 (repetir).
    tccs: secuencia opcional de TEX0.TCC por textura (0=RGB sin alfa de textura,
    1=RGBA). Por defecto usa 1 (RGBA).
    clut_anims: dict opcional {idx_textura: (indices_u8, frames_rgba, frame_seconds)} donde
    indices_u8 tiene w*h bytes (0..255) y frames_rgba es una lista de paletas de 256×4 bytes
    (RGBA 0..255, orden lógico 0..255; aquí se aplica CSM1 y alfa GS 0..128).
    Cada textura ocupa sus propias páginas de GS (64x32 texels); el juego no puede pasar de 4 MB."""
    n = len(images)
    if clamps is not None and len(clamps) != n:
        raise ValueError(f'clamps debe tener longitud {n}, recibida {len(clamps)}')
    if tccs is not None and len(tccs) != n:
        raise ValueError(f'tccs debe tener longitud {n}, recibida {len(tccs)}')
    clut_anims = clut_anims or {}
    n_clut = len(clut_anims)
    n_bufs = n + n_clut
    hdr = 0x30
    tex_off = hdr
    buf_off = tex_off + 0x28 * n
    data_off = (buf_off + 12 * n_bufs + 0x7F) & ~0x7F
    out = bytearray(data_off)
    out[0:4] = b'Tex1'
    page = 0
    recs, bufs, blobs = [], [], []
    anim_specs = []  # (target_off, frames_pal_bytes, frame_seconds)
    pos = data_off

    def _pack_pal(pal_rgba):
        raw = bytearray(256 * 4)
        for i in range(256):
            si = csm1_swizzle(i)
            r, g, b, a = pal_rgba[i * 4:i * 4 + 4]
            raw[si * 4:si * 4 + 4] = bytes((r, g, b, (a * 128 + 127) // 255))
        return bytes(raw)

    for idx, (w, h, rgba) in enumerate(images):
        assert w & (w - 1) == 0 and h & (h - 1) == 0, (w, h)
        clamp = int(clamps[idx]) if clamps is not None else 0
        tcc = (1 if tccs[idx] else 0) if tccs is not None else 1
        tw, th = w.bit_length() - 1, h.bit_length() - 1
        if idx in clut_anims:
            indices_u8, frames_rgba, frame_secs = clut_anims[idx]
            assert len(indices_u8) == w * h, (idx, len(indices_u8), w * h)
            # Buffer de índices PSMT8 (0x13): 1 byte/texel, páginas de 128×64 (mín. 1 página GS)
            tbw = max(1, w // 64)
            pages = max(1, ((w + 127) // 128) * ((h + 63) // 64))
            tbp = page * 32
            page += pages
            # Buffer de paleta CT32 (16×16 = 256 entradas = 1024 B = 1 página GS)
            cbp = page * 32
            page += 1
            # TEX0: TBP, TBW, PSM=0x13 (T8), TW, TH, TCC, TFX=MODULATE(0), CBP, CPSM=0(CT32), CSM=0, CSA=0, CLD=1
            tex0 = (tbp | (tbw << 14) | (0x13 << 20) | (tw << 26) | (th << 30)
                    | (tcc << 34) | (cbp << 37) | (1 << 61))
            recs.append(struct.pack('<QQQQQ', tex0, 0x60, 0, 0, clamp))
            # Buffer de texels T8
            bufs.append(struct.pack('<IHBBHH', pos, tbp, tbw, 0x13, w, h))
            blobs.append(bytes(indices_u8))
            pos += len(indices_u8)
            pos = (pos + 0x7F) & ~0x7F
            # Buffer de paleta CT32 (16×16)
            pal_frames = [_pack_pal(f) for f in frames_rgba]
            target_off = pos
            bufs.append(struct.pack('<IHBBHH', pos, cbp, 1, 0, 16, 16))
            blobs.append(pal_frames[0])
            pos += len(pal_frames[0])
            pos = (pos + 0x7F) & ~0x7F
            anim_specs.append((target_off, pal_frames, float(frame_secs)))
        else:
            tbw = max(1, w // 64)
            pages = tbw * ((h + 31) // 32)
            tbp = page * 32
            page += pages
            tex0 = tbp | (tbw << 14) | (0 << 20) | (tw << 26) | (th << 30) | (tcc << 34)  # CT32, TCC, MODULATE
            # Tex1 (0x28 B): TEX0, TEX1 (0x60=lineal), MIPTBP1, MIPTBP2, CLAMP.
            recs.append(struct.pack('<QQQQQ', tex0, 0x60, 0, 0, clamp))
            px = bytearray(rgba)
            for i in range(3, len(px), 4):
                px[i] = (px[i] * 128 + 127) // 255  # alfa de GS: 0x80 = opaco
            bufs.append(struct.pack('<IHBBHH', pos, tbp, tbw, 0, w, h))
            blobs.append(bytes(px))
            pos += len(px)
            pos = (pos + 0x7F) & ~0x7F
    if page > 512:
        raise ValueError('juego de texturas de %d páginas (máx. 512 = 4 MB)' % page)
    struct.pack_into('<HHHHII', out, 0x10, 0, page * 32, n, n_bufs, tex_off, buf_off)
    out[tex_off:tex_off + 0x28 * n] = b''.join(recs)
    out[buf_off:buf_off + 12 * n_bufs] = b''.join(bufs)
    for b in blobs:
        out += b
        align(out, 0x80)
    if anim_specs:
        anim_hdr = len(out)
        struct.pack_into('<I', out, 0x24, anim_hdr)
        entries_off = anim_hdr + 16
        out += struct.pack('<IIII', len(anim_specs), entries_off, 0, 0)
        entry_pos = len(out)
        out += b'\0' * (0x20 * len(anim_specs))
        for ai, (target_off, pal_frames, frame_secs) in enumerate(anim_specs):
            ftab_off = len(out)
            out += b'\0' * (8 * len(pal_frames))
            align(out, 16)
            for fi, pf in enumerate(pal_frames):
                pf_off = len(out)
                out += pf
                align(out, 16)
                struct.pack_into('<fI', out, ftab_off + 8 * fi, frame_secs, pf_off)
            struct.pack_into('<HHHHII', out, entry_pos + 0x20 * ai,
                             0, 0, 256, len(pal_frames), target_off, ftab_off)
    struct.pack_into('<I', out, 0x0C, len(out))
    return bytes(out)


def tex_pages(w, h):
    return max(1, w // 64) * ((h + 31) // 32)


# ---------------------------------------------------------------- GTM1 ----------------------------

def _vif(cmd, num, addr, payload):
    code = struct.pack('<I', (cmd << 24) | ((num & 0xFF) << 16) | 0xC000 | addr)
    p = bytearray(payload)
    align(p, 4)
    return code + bytes(p)


def vif_packet(verts, strips, textured=True, blend=False, normals=None, env=False, uv2=None):
    """verts: [(x, y, z, u, v, r, g, b, a)] (color en unidades de GS, 0x80 = 1,0); strips: longitudes.
    Mismo orden de UNPACK que los paquetes de GT3: etiqueta GIF, posiciones, tabla de tiras, colores, ST.
    uv2: UV del segundo fotograma clave (misma posición y color); el peso lo pone la orden 0x4C de un MDLS."""
    n = len(verts)
    assert 3 <= n <= 255 and sum(strips) == n and len(strips) < 255
    assert uv2 is None or (n <= 32 and textured and not env)  # cada fotograma ocupa la mitad de su zona de la VU
    prim = 0x0C | (0x10 if textured else 0) | 0x20 | (0x40 if blend else 0)  # tira, IIP, TME, FGE, ABE
    gif = struct.pack('<III', n | 0x8000, (1 << 14) | (prim << 15) | (3 << 28), 0x412)
    out = bytearray()
    out += _vif(0x68, 1, 0xC0, gif)
    posiciones = b''.join(struct.pack('<3f', *v[:3]) for v in verts)
    out += _vif(0x68, n, 0x00, posiciones)
    if uv2 is not None:
        out += _vif(0x68, n, 0x20, posiciones)
    out += _vif(0x62, len(strips) + 1, 0x40, bytes([len(strips)] + [(s - 2) * 3 for s in strips]))
    if env:
        # pase de reflejo (chunk kind 2): colores (peso del reflejo) en 0x80 y la normal en el hueco de las UV
        # (V3-32 con máscara en 0x40), como las llantas de menú del disco
        out += _vif(0x6E, n, 0x80, b''.join(bytes(v[5:9]) for v in verts))
        out += _vif(0x78, n, 0x40, b''.join(struct.pack('<3f', *nv) for nv in normals))
        align(out, 16)
        return bytes(out)
    if normals is not None:
        # paquete iluminado (chunk kind 1): normales V3-32 en 0x80 en lugar de los colores (car_model.md, «Chunks»)
        out += _vif(0x68, n, 0x80, b''.join(struct.pack('<3f', *nv) for nv in normals))
    else:
        out += _vif(0x6E, n, 0x80, b''.join(bytes(v[5:9]) for v in verts))
    if textured:
        out += _vif(0x74, n, 0x40, b''.join(struct.pack('<2f', v[3], v[4]) for v in verts))
        if uv2 is not None:
            out += _vif(0x74, n, 0x60, b''.join(struct.pack('<2f', *t) for t in uv2))
    align(out, 16)
    return bytes(out)


def triangles_to_packets(tris, max_tris=40):
    """tris: [(v0, v1, v2)] -> [(verts, strips)]: un triángulo por tira (3 vértices)."""
    out = []
    for i in range(0, len(tris), max_tris):
        part = tris[i:i + max_tris]
        out.append(([v for t in part for v in t], [3] * len(part)))
    return out


def chunk(packets, kind=0):
    """packets: [(vif bytes, mat, nverts, ntris)] -> bytes de chunk (cabecera + entradas + paquetes)."""
    head = 0x10 + 8 * len(packets)
    head = (head + 15) & ~15
    out = bytearray(head)
    nv = sum(p[2] for p in packets)
    nt = sum(p[3] for p in packets)
    struct.pack_into('<HHHH', out, 8, kind, len(packets), min(nv, 0xFFFF), min(nt, 0xFFFF))
    for k, (vif, mat, _, _) in enumerate(packets):
        struct.pack_into('<IHH', out, 0x10 + 8 * k, len(out), len(vif) // 16, mat)
        out += vif
    return bytes(out)


class Gtm1Builder:
    def __init__(self):
        self.sets = []    # bytes de cada Tex1
        self.chunks = []  # bytes de cada chunk
        self.nodes = []   # (esfera (x, y, z, r), [(juego, [chunks])])

    def add_set(self, tex1):
        self.sets.append(tex1)
        return len(self.sets) - 1

    def add_chunk(self, data):
        self.chunks.append(data)
        return len(self.chunks) - 1

    def add_node(self, sphere, draws):
        self.nodes.append((sphere, draws))

    def build(self):
        out = bytearray(0x50)
        out[0:4] = b'GTM1'
        mat_tab = len(out)
        out += struct.pack('<16f', 1, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0, 1) + b'\0' * 0x10
        progs = []
        for _, draws in self.nodes:
            p = bytearray(b'\x2e')  # sin culling: las caras de RACE 07 no siguen el sentido de GT3
            for item in draws:
                if isinstance(item, (bytes, bytearray)):
                    p += item  # órdenes de programa en bruto (ALPHA, ZMSK, ATE...: car_model.md, «Programs»)
                    continue
                s, cs = item
                p += struct.pack('<BH', 0x2C, s)
                for c in cs:
                    p += struct.pack('<BH', 0x05, c)
            p.append(0)
            progs.append(len(out))
            out += p
        align(out)
        node_tab = len(out)
        out += struct.pack('<%dI' % len(progs), *progs)
        align(out)
        sphere_tab = len(out)
        for sph, _ in self.nodes:
            out += struct.pack('<4f', *sph)
        chunk_offs = []
        for c in self.chunks:
            align(out)
            chunk_offs.append(len(out))
            out += c
        align(out)
        chunk_tab = len(out)
        out += struct.pack('<%dI' % len(chunk_offs), *chunk_offs)
        set_offs = []
        for t in self.sets:
            align(out, 0x80)
            set_offs.append(len(out))
            out += t
        align(out)
        set_tab = len(out)
        out += struct.pack('<%dI' % len(set_offs), *set_offs)
        align(out)
        struct.pack_into('<6H', out, 0x10, len(self.nodes), len(self.chunks), 1, len(self.sets), 0, 0)
        struct.pack_into('<8I', out, 0x20, node_tab, chunk_tab, mat_tab, set_tab, sphere_tab, 0, 0, 0)
        return bytes(out)


# ---------------------------------------------------------------- GTRW ----------------------------

class Grid:
    """rejilla de búsqueda de GTRW: celdas de `step` m; cada celda lista grupos (segmento, ids)."""

    def __init__(self, x0, z0, x1, z1, step=8.0):
        self.xs = [x0 + step * i for i in range(int(math.ceil((x1 - x0) / step)) + 1)]
        self.zs = [z0 + step * i for i in range(int(math.ceil((z1 - z0) / step)) + 1)]
        self.step = step
        self.nx, self.nz = len(self.xs) - 1, len(self.zs) - 1
        self.cells = {}

    def cell_range(self, xmin, zmin, xmax, zmax):
        ix0 = max(0, int((xmin - self.xs[0]) // self.step))
        iz0 = max(0, int((zmin - self.zs[0]) // self.step))
        ix1 = min(self.nx - 1, int((xmax - self.xs[0]) // self.step))
        iz1 = min(self.nz - 1, int((zmax - self.zs[0]) // self.step))
        for iz in range(iz0, iz1 + 1):
            for ix in range(ix0, ix1 + 1):
                yield iz * self.nx + ix

    def add(self, cell, seg, ident):
        self.cells.setdefault(cell, {}).setdefault(seg, []).append(ident)

    def encode(self, base):
        """bytes de la rejilla colocada en `base` (offset dentro de GTRW)."""
        nx, nz = len(self.xs), len(self.zs)
        head = 8 + 4 * (nx + nz)
        cells_off = base + head
        ncell = self.nx * self.nz
        lists_off = cells_off + 4 * ncell
        out = bytearray(struct.pack('<Ihh', cells_off, nx, nz))
        out += struct.pack('<%df' % nx, *self.xs) + struct.pack('<%df' % nz, *self.zs)
        lists = bytearray(b'\0\0\0\0')  # la lista vacía, compartida
        offs = []
        for c in range(ncell):
            groups = self.cells.get(c)
            if not groups:
                offs.append(lists_off)
                continue
            offs.append(lists_off + len(lists))
            for seg in sorted(groups):
                ids = sorted(set(groups[seg]))
                for k in range(0, len(ids), 4000):
                    part = ids[k:k + 4000]
                    lists += struct.pack('<HH%dH' % len(part), len(part), seg, *part)
            lists += b'\0\0'
            align(lists, 4)
        out += struct.pack('<%dI' % ncell, *offs)
        out += lists
        return bytes(out)


def gtrw(course_id, length, segments, walls, checkpoints, grid_slots, step=8.0):
    """segments: [{'v': [(x, y, z)], 't': [(a, b, c, material, flags)], 'nb': [ids], 'cp': [ids]}]
    walls: [[(x, y, z, seg)]] polilíneas cerradas (lo transitable a la izquierda de su sentido)
    checkpoints: [(x0, z0, x1, z1, dist, dx, dz, d)] en orden de distancia
    grid_slots: 8 x (x, y, z, yaw)"""
    out = bytearray(0x60)
    out[0:4] = b'GTRW'
    markers = struct.pack('<HhfHhf', 0, -1, 0.0, 1, -1, 0.0)
    mark_off = len(out)
    out += markers
    align(out)
    grid_off = len(out)
    for s in grid_slots:
        out += struct.pack('<4f', *s)
    out += b'\0' * 0x30  # u16 0 en segments - 0x2A: el segmento -1 no tiene vecinos
    align(out)
    seg_off = len(out)
    out += b'\0' * (0x40 * len(segments))
    for i, s in enumerate(segments):
        align(out)
        voff = len(out)
        for (x, y, z) in s['v']:
            out += struct.pack('<3fHH', x, y, z, 0xFFFF, 0xFFFF)
        toff = len(out)
        for (a, b, c, m, f) in s['t']:
            out += struct.pack('<4H4H', a, b, c, 0, m, 0, f, 0)
        coff = len(out)
        out += struct.pack('<%dH' % len(s['cp']), *s['cp'])
        align(out)
        nb = s['nb'][:20]
        rec = struct.pack('<HHIIIIHH', len(s['v']), len(s['t']), voff, toff, 0, coff, len(s['cp']), len(nb))
        rec += struct.pack('<%dH' % len(nb), *nb)
        out[seg_off + 0x40 * i:seg_off + 0x40 * i + len(rec)] = rec
    align(out)
    wall_off = len(out)
    wall_pts = []
    for line in walls:
        n = len(line)
        for k, (x, y, z, seg) in enumerate(line):
            tag = n if k == 0 else ((-n) & 0xFFFF if k == n - 1 else 0)
            wall_pts.append((x, y, z, seg))
            out += struct.pack('<3fI', x, y, z, tag)
    cp_off = len(out)
    for c in checkpoints:
        out += struct.pack('<8f', *c)
    # rejillas
    xs = [v[0] for s in segments for v in s['v']] + [p[0] for p in wall_pts]
    zs = [v[2] for s in segments for v in s['v']] + [p[2] for p in wall_pts]
    x0, z0 = math.floor(min(xs) / step) * step - step, math.floor(min(zs) / step) * step - step
    x1, z1 = max(xs) + step, max(zs) + step
    ga = Grid(x0, z0, x1, z1, step)
    for si, s in enumerate(segments):
        V = s['v']
        for ti, (a, b, c, _, _) in enumerate(s['t']):
            tx = (V[a][0], V[b][0], V[c][0])
            tz = (V[a][2], V[b][2], V[c][2])
            for cell in ga.cell_range(min(tx), min(tz), max(tx), max(tz)):
                ga.add(cell, si, ti)
    gb = Grid(x0, z0, x1, z1, step)
    for pi, (x, y, z, seg) in enumerate(wall_pts):
        for cell in gb.cell_range(x, z, x, z):
            gb.add(cell, seg, pi)
    align(out)
    ga_off = len(out)
    out += ga.encode(ga_off)
    align(out)
    gb_off = len(out)
    out += gb.encode(gb_off)
    align(out)
    struct.pack_into('<IIIfIHHI', out, 0x0C, len(out), 9, course_id, length, 0x3CCD0000, 1, 2, mark_off)
    struct.pack_into('<10I', out, 0x28, len(grid_slots), grid_off, len(segments), seg_off, len(wall_pts), wall_off,
                     len(checkpoints), cp_off, ga_off, gb_off)
    return bytes(out)


# ---------------------------------------------------------------- trazadas IA ---------------------

def ai_point(x, z, seg, heading_phys, radius=0.0, brake_adjust=0, speed_adjust=0):
    """un punto: x, z en el marco del mundo de GT3; rumbo del simulador (rad); radius != 0: arco hasta el
    siguiente punto (con signo: centro a la izquierda, sentido antihorario, en el marco del simulador
    (x, -z)), si no, recta. brake_adjust (s8, %): multiplica la distancia de frenada hacia este punto
    (ai_braking, tick_ai_plan.cpp); speed_adjust (s8, km/h): se suma al objetivo de velocidad del punto
    (ai_corner_speed). Ambos sólo importan cuando el punto es un arco (kind != 0); el programa los
    empaqueta en el mismo entero que kind: kind | brake_adjust<<8 | speed_adjust<<16 (ai_setup.cpp)."""
    packed = int(round((heading_phys - math.pi) / (2 * math.pi) * 4096)) % 4096
    if packed >= 2048:
        packed -= 4096
    kind = 1 if radius else 0
    flags = (kind & 0xFF) | ((brake_adjust & 0xFF) << 8) | ((speed_adjust & 0xFF) << 16)
    return struct.pack('<iiiiiiiiii', flags, int(round(-x * 4096)), int(round(z * 4096)), 0, seg, 0,
                       int(round(radius * 4096)), 0, 0, packed)


def ai_point_fields(raw):
    """(kind, x, z, seg, radius, heading_phys, brake_adjust, speed_adjust) de un punto ya empaquetado."""
    flags, rx, rz, _, seg, _, rr, _, _, packed = struct.unpack('<iiiiiiiiii', raw)
    kind = flags & 0xFF
    brake_adjust = flags >> 8 & 0xFF
    if brake_adjust >= 0x80:
        brake_adjust -= 0x100
    speed_adjust = flags >> 16 & 0xFF
    if speed_adjust >= 0x80:
        speed_adjust -= 0x100
    heading = (packed / 4096) * 2 * math.pi + math.pi
    return kind, -rx / 4096, rz / 4096, seg, rr / 4096, heading, brake_adjust, speed_adjust


def ai_point_adjust(raw, brake_adjust=None, speed_adjust=None):
    """Copia `raw` (un punto ya empaquetado) con brake_adjust y/o speed_adjust sustituidos; deja x, z,
    seg, radius, heading y kind tal cual."""
    kind, x, z, seg, radius, heading, old_b, old_s = ai_point_fields(raw)
    b = old_b if brake_adjust is None else brake_adjust
    s = old_s if speed_adjust is None else speed_adjust
    return ai_point(x, z, seg, heading, radius, brake_adjust=b, speed_adjust=s)


def ai_lines(lines, stamp='build 11/23/26 00:00:00'):
    """lines: 7 listas de puntos (bytes de ai_point) o None."""
    out = bytearray(0x48)
    st = (stamp + '\n').encode()[:0x20]
    out[0x28:0x28 + len(st)] = st
    offs = []
    cache = {}
    for pts in lines:
        if not pts:
            offs.append(0)
            continue
        key = id(pts)
        if key not in cache:
            cache[key] = len(out)
            out += struct.pack('<I', len(pts)) + b''.join(pts)
        offs.append(cache[key])
    align(out)
    struct.pack_into('<III', out, 0, len(out), 8, 0)
    struct.pack_into('<7I', out, 0x0C, *offs)
    return bytes(out)


def ai_ad(lines, sets=None):
    """Fichero nativo de conductores de GT4 (`crs/<circuito>.ad`): ranura 1 en formato `ADLN`
    (puntos de 0x40 bytes en float32) y ranuras 2..5 opcionales con los cuatro driver sets de
    0x80 bytes. Si `sets` es None o un elemento es None, GT4 usa su conjunto interno (builtin).
    `lines` es una lista de 7 líneas (índices GT4 1..7: 1 derecha, 2 izquierda, 3 boxes,
    4 parada en boxes, 5 reservada, 6 principal, 7 variante). Cada punto puede ser una tupla
    en coma flotante `(kind, x, z, seg, radius, heading, brake_adjust, speed_adjust)` (sin
    cuantizar) o los bytes empaquetados de `ai_point`."""
    adln = bytearray(0x40)
    adln[0:4] = b'ADLN'
    struct.pack_into('<II', adln, 0x14, 8, 0x20)
    line_offs = [0] * 8
    cache = {}
    for li, pts in enumerate(lines, start=1):
        if li >= 8 or not pts:
            continue
        key = id(pts)
        if key not in cache:
            cache[key] = len(adln)
            hdr = bytearray(0x40)
            struct.pack_into('<I', hdr, 0, len(pts))
            adln += hdr
            for item in pts:
                if isinstance(item, (bytes, bytearray)):
                    kind, x, z, _seg, rad, hdg, ba, sa = ai_point_fields(item)
                else:
                    kind, x, z, _seg, rad, hdg, ba, sa = item
                pt = bytearray(0x40)
                struct.pack_into('<BbbB', pt, 0, kind, ba, sa, 0)
                struct.pack_into('<ff', pt, 4, -x, z)
                struct.pack_into('<H', pt, 0x10, 0xFFFF)
                struct.pack_into('<f', pt, 0x18, rad)
                struct.pack_into('<f', pt, 0x24, hdg - math.pi)
                adln += pt
        line_offs[li] = cache[key]
    struct.pack_into('<8I', adln, 0x20, *line_offs)
    struct.pack_into('<I', adln, 0x0C, len(adln))
    out = bytearray(0x80)
    offs = [0] * 32
    offs[1] = len(out)
    out += adln
    align(out, 0x10)
    if sets:
        for c, sb in enumerate(sets[:4]):
            if sb is None:
                continue
            offs[2 + c] = len(out)
            buf = bytearray(0x80)
            buf[:min(len(sb), 0x80)] = sb[:0x80]
            out += buf
    struct.pack_into('<32I', out, 0, *offs)
    return bytes(out)


# ---------------------------------------------------------------- contenedor ----------------------

def slots_of(data):
    offs = struct.unpack_from('<48I', data, 0)
    present = sorted(o for o in offs if o)
    out = {}
    for i, o in enumerate(offs):
        if o:
            nxt = [p for p in present if p > o]
            out[i] = data[o:nxt[0] if nxt else len(data)]
    return out


def container(slots):
    out = bytearray(0xC0)
    for i in sorted(slots):
        if not slots[i]:
            continue
        align(out, 0x40)
        struct.pack_into('<I', out, 4 * i, len(out))
        out += slots[i]
    align(out, 0x40)
    return bytes(out)
