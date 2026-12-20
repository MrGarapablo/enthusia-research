#!/usr/bin/env python3
"""Explorador experimental de paquetes de geometría CA06 de Enthusia.

Uso: python -I enthusia_car.py ENTRADA.bin SALIDA.obj CAPTURA.png [--compacto-estimado]
   o: python -I enthusia_car.py ENTRADA.bin SALIDA.obj CAPTURA.png --textura R G B [INDICE_GS02_CARROCERIA [INDICE_GS02_LLANTA]]
La opción estimada coloca las ruedas con las cotas de ficha (vía/batalla)
del propio coche; no es una jerarquía descifrada, solo una aproximación
válida para cualquier entrada de coche con bloque de ficha de 0x1e8 bytes.
--textura exporta además SALIDA.obj/.mtl/2 PNG: carrocería con su UV real
teñida del color R,G,B indicado (debe salir de un color de vértice ya
confirmado por imagen, no inventado) y sombreada con el alfa de la textura
GS02 INDICE_GS02_CARROCERIA (por defecto 7, confirmada como el mapa de
paneles); ruedas con la textura GS02 INDICE_GS02_LLANTA (por defecto 1,
una llanta con detalle visible en el alfa, pero su asignación a la rueda
real NO está confirmada, es la mejor candidata). Todos los lotes de 397
han salido con UV propia: no se ha podido aislar así la capota (queda del
mismo color que la carrocería; ver memoria).
Los cortes de las tiras son una hipótesis, no un decodificador completo.
"""
import pathlib
import struct
import sys

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from gs02_texturas import build_vram
from gs_texturas import decode as decode_gs_texture


def u32(data, offset):
    return struct.unpack_from("<I", data, offset)[0]


def batches(data):
    """Localiza lotes V3-32 seguidos de otro UNPACK coherente."""
    if len(data) < 0x70 or u32(data, 0) != 0x1000fc87 or data[0x60:0x64] != b"CA06":
        raise ValueError("No es una entrada CA06 compatible")
    # Tamaño del bloque CA06, relativo a su comienzo. No explorar texturas ni cola.
    model_end = min(len(data), 0x60 + u32(data, 0x6c))
    for pos in range(0x100, model_end - 16, 4):
        word = u32(data, pos)
        count = (word >> 16) & 255
        if word >> 24 != 0x68 or word & 0xffff != 0x4000 or not count:
            continue
        end = pos + 4 + count * 12
        if end + 4 > model_end:
            continue
        following = u32(data, end)
        if following >> 24 not in (0x69, 0x64):
            continue
        verts = np.frombuffer(data, dtype="<f4", count=count * 3, offset=pos + 4).reshape(-1, 3).copy()
        if not np.isfinite(verts).all() or np.max(np.abs(verts)) > 20:
            continue
        yield pos, end, verts


def ficha(data):
    """Busca la sección de ficha (0x1e8 bytes) y devuelve sus medidas en metros.

    Mismo campo en todas las entradas de coche comprobadas (313/535, 397/619):
    +0x00 masa, +0x04 longitud, +0x08 ancho, +0x0c alto, +0x10 batalla,
    +0x14 vía delantera, +0x18 vía trasera. Sin verificar en más coches.
    """
    sections = [struct.unpack_from("<II", data, 0x14 + 8 * i) for i in range(5)]
    off = next((off for off, size in sections if size == 0x1e8), None)
    if off is None or off + 0x1c > len(data):
        return None
    mass, length, width, height, wheelbase, track_f, track_r = struct.unpack_from("<7f", data, off)
    return {"masa": mass, "longitud": length, "ancho": width, "alto": height,
            "batalla": wheelbase, "via_delantera": track_f, "via_trasera": track_r}


def find_block(data, start, limit, cmd):
    """Primera UNPACK V2-32 (cmd=0x64) en [start, limit); usada para las UV."""
    for off in range(start, limit - 4, 4):
        word = u32(data, off)
        if word >> 24 != cmd:
            continue
        num = (word >> 16) & 255
        if not num or off + 4 + num * 8 > limit:
            continue
        return off, num
    return None, 0


def roof_heuristic(points, node, specs):
    """¿Es este lote compatible con el techo/capota?

    No hay ningún campo en el disco que diga «esto es la capota»: en el
    volcado GS de carrera, sus primitivas son justo las que van SIN TEX0
    (PRIM.TME=0, color de vértice negro liso), a diferencia de toda la
    carrocería pintada (TME=1); eso no se puede leer de la malla en disco.
    Aquí se aprovecha en su lugar que es geométricamente el panel más alto,
    centrado y a media longitud del coche (comprobado por imagen con el
    Beat: capturas/verificar_capota.png calca el techo). Umbrales como
    fracción de alto/ancho/largo de ficha para poder probarlo en otros
    coches; no es un descifrado del selector real de material.
    """
    if node != 0 or specs is None:
        return False
    ymax = points[:, 1].max()
    cx, cz = points[:, 0].mean(), points[:, 2].mean()
    return (ymax > 0.80 * specs["alto"] and abs(cx) < 0.36 * specs["ancho"]
            and 0.27 * specs["longitud"] < cz < 0.70 * specs["longitud"])


def decode_textured(data, selected_nodes=None, wheel_centres=None):
    """Como decode(), pero recuperando también las UV (ST) de cada lote.

    Usa el tercer u16 (enmascarado con 0x1fff) de cada registro de tira
    como índice a la UV del lote, igual que el primero ya se usa como
    índice de posición. Todos los lotes de 397 han salido con UV propia
    (has_uv no sirve para distinguir la capota, ver `roof_heuristic`).
    Devuelve vértices, caras, uvs (incluye una UV 0,0 de reserva en el
    índice 0 para las caras sin UV), caras-de-uv, si cada cara tiene UV
    propia, el nodo de cada cara y si de cada cara es techo/capota.
    """
    specs = ficha(data)
    found = list(batches(data))
    vertices, faces, uv_faces, has_uv, is_roof = [], [], [], [], []
    uvs = [(0.0, 0.0)]
    count = struct.unpack_from("<H", data, 0x70)[0]
    nodes = []
    if 0 < count <= 256:
        for i in range(count):
            p = 0x80 + i * 0x100
            if p + 0x1a > len(data):
                break
            start = u32(data, p)
            if start and struct.unpack_from("<H", data, p + 0x0c)[0]:
                nodes.append((start + 0x60, i))
        nodes.sort()
    node_of_face = []
    for k, (pos, end, points) in enumerate(found):
        node = next((idx for off, idx in reversed(nodes) if off <= pos), -1)
        if selected_nodes is not None and node not in selected_nodes:
            continue
        if wheel_centres and node in wheel_centres:
            points = points + wheel_centres[node]
        limit = found[k + 1][0] if k + 1 < len(found) else len(data)
        limit = min(limit, end + 8192)
        candidate = None
        strip_off = limit
        for off in range(end, limit - 4, 4):
            word = u32(data, off)
            n = (word >> 16) & 255
            if word >> 24 != 0x6d or word & 0xffff != 0xc000 or n < 3 or off + 4 + 8 * n > limit:
                continue
            records = np.frombuffer(data, dtype="<u2", count=n * 4, offset=off + 4).reshape(-1, 4)
            if np.max(records[:, 0] & 0x1fff) >= len(points):
                continue
            candidate = records.copy()
            strip_off = off
            break
        # La UV (si existe) va siempre antes de la primera tira válida: acotar
        # la búsqueda a [end, strip_off) evita arrastrar la UV de otro lote.
        uv_off, uv_count = find_block(data, end, strip_off, 0x64)
        batch_uv = None
        if uv_off is not None:
            batch_uv = np.frombuffer(data, dtype="<f4", count=uv_count * 2,
                                      offset=uv_off + 4).reshape(-1, 2)
        roof = roof_heuristic(points, node, specs)
        base = len(vertices)
        vertices.extend(points.tolist())
        if candidate is None:
            continue
        uv_base = len(uvs)
        if batch_uv is not None:
            uvs.extend(batch_uv.tolist())
        for i in range(2, len(candidate)):
            # Bit 15: ver nota en decode(); se probó quitarlo y sustituirlo
            # por un filtro de longitud de arista (fase 9) y el resultado
            # cambia huecos por púas sueltas, no mejora con claridad. Se
            # mantiene el bit tal cual hasta tener algo mejor.
            if candidate[i, 0] & 0x8000:
                continue
            tri = [int(x & 0x1fff) + base for x in candidate[i - 2:i + 1, 0]]
            if batch_uv is not None:
                uv_tri = [uv_base + (int(x & 0x1fff) if int(x & 0x1fff) < len(batch_uv) else 0)
                          for x in candidate[i - 2:i + 1, 2]]
            else:
                uv_tri = [0, 0, 0]
            if i & 1:
                tri[0], tri[1] = tri[1], tri[0]
                uv_tri[0], uv_tri[1] = uv_tri[1], uv_tri[0]
            if len(set(tri)) == 3:
                faces.append(tri)
                uv_faces.append(uv_tri)
                node_of_face.append(node)
                has_uv.append(batch_uv is not None)
                is_roof.append(roof)
    print(f"Lotes con UV: {sum(1 for b in (batches(data)))} explorados; "
          f"caras con UV propia={sum(has_uv)}/{len(faces)}; caras de techo/capota={sum(is_roof)}")
    return np.array(vertices), faces, np.array(uvs), uv_faces, has_uv, node_of_face, is_roof


def gs02_alpha(data, gs02_index, size):
    """Textura GS02 `gs02_index` reescalada a `size`, como gris normalizado
    (0..1) de su canal alfa; el canal RGB de estas texturas no se usa (la
    paleta/CLUT real no está resuelta, ver memoria). Sirve tanto para
    sombrear la pintura como, sin teñir, para las llantas (ya se comprobó
    por imagen que el detalle de la llanta vive en el alfa: hoja
    capturas/texturas_beat.png, índice 1)."""
    vram, base, count, dma, width, height = build_vram(data)
    rec = base + 0x20 + gs02_index * 0x30
    tex = struct.unpack_from("<Q", data, rec + 0x10)[0]
    img = decode_gs_texture(vram, tex)
    alpha = np.asarray(img.getchannel("A"), dtype=float)
    lo, hi = alpha.min(), alpha.max()
    grey = (alpha - lo) / max(hi - lo, 1e-6)
    grey = np.array(Image.fromarray((grey * 255).astype(np.uint8)).resize(size, Image.BILINEAR), dtype=float) / 255
    return grey, tex


def body_shading(data, gs02_index, size):
    grey, tex = gs02_alpha(data, gs02_index, size)
    return 0.7 + 0.3 * grey, tex


def export_textured(obj_path, mtl_path, texture_path, vertices, faces, uvs, uv_faces,
                     has_uv, node_of_face, is_roof, wheel_nodes, paint_rgb, data, gs02_index,
                     wheel_gs02_index):
    """Exporta OBJ+MTL+2 PNG: carrocería con textura UV teñida de pintura,
    ruedas (wheel_nodes) con la textura GS02 de llanta (su propio UV),
    y lo que quede sin UV propia en negro liso (capota/interior; de momento
    no ha aparecido ningún lote así: ver memoria)."""
    size = (512, 256)
    shade, tex = body_shading(data, gs02_index, size)
    paint = np.array(paint_rgb, dtype=float)
    body = np.clip(shade[..., None] * paint, 0, 255).astype(np.uint8)
    Image.fromarray(body, "RGB").save(texture_path)
    wheel_grey, wheel_tex = gs02_alpha(data, wheel_gs02_index, size)
    wheel_png = pathlib.Path(obj_path).with_name(pathlib.Path(obj_path).stem + "_rueda.png")
    Image.fromarray((np.clip(wheel_grey, 0, 1) * 255).astype(np.uint8), "L").convert("RGB").save(wheel_png)
    mtl_name = pathlib.Path(mtl_path).name
    with open(mtl_path, "w", encoding="utf-8") as mtl:
        mtl.write("newmtl carroceria\n")
        mtl.write(f"map_Kd {pathlib.Path(texture_path).name}\nKd 1 1 1\n\n")
        mtl.write("newmtl sin_textura\nKd 0.02 0.02 0.02\n\n")
        mtl.write("newmtl rueda\n")
        mtl.write(f"map_Kd {wheel_png.name}\nKd 1 1 1\n")
    current = None
    with open(obj_path, "w", encoding="utf-8") as out:
        out.write("# Reconstrucción experimental con textura/color de pintura confirmado por vértice\n")
        out.write(f"mtllib {mtl_name}\n")
        for v in vertices:
            out.write("v %.7g %.7g %.7g\n" % tuple(v))
        for u, v in uvs:
            out.write("vt %.7g %.7g\n" % (u, 1 - v))
        for index, (f, uf) in enumerate(zip(faces, uv_faces)):
            node = node_of_face[index]
            if node in wheel_nodes:
                material = "rueda"
            elif is_roof[index] or not has_uv[index]:
                material = "sin_textura"
            else:
                material = "carroceria"
            if material != current:
                current = material
                out.write(f"usemtl {material}\n")
            out.write("f %d/%d %d/%d %d/%d\n" % (f[0]+1, uf[0]+1, f[1]+1, uf[1]+1, f[2]+1, uf[2]+1))
    return tex, wheel_tex


def render_textured(path, vertices, faces, uvs, uv_faces, has_uv, node_of_face, is_roof,
                     wheel_nodes, paint_rgb, data, gs02_index, wheel_gs02_index):
    """Igual que render_filled, pero muestreando el color real de cada cara
    (pintura+sombreado para la carrocería, textura de llanta para las
    ruedas, negro para el resto) en vez de un color de diagnóstico fijo."""
    size = (512, 256)
    shade, _ = body_shading(data, gs02_index, size)
    paint = np.array(paint_rgb, dtype=float)
    body_tex = np.clip(shade[..., None] * paint, 0, 255)
    wheel_grey, _ = gs02_alpha(data, wheel_gs02_index, size)
    wheel_tex = np.clip(wheel_grey[..., None] * 255, 0, 255) * np.array([1.0, 1.02, 1.05])
    image = Image.new("RGB", (1500, 500), "#e8e8e8")
    labels = ("Tres cuartos delantero", "Lateral", "Trasero")
    directions = ((1.3, .7, 1.7), (1, .12, 0), (0, .12, -1))
    for panel, (direction, label) in enumerate(zip(directions, labels)):
        view = np.asarray(direction, dtype=float)
        view /= np.linalg.norm(view)
        right = np.cross([0, 1, 0], view)
        right /= np.linalg.norm(right)
        up = np.cross(view, right)
        screen = np.column_stack((vertices @ right, vertices @ up, vertices @ view))
        lo, hi = np.percentile(screen[:, :2], [0.5, 99.5], axis=0)
        scale = min(455/max(hi[0]-lo[0], .01), 410/max(hi[1]-lo[1], .01))
        xy = (screen[:, :2]-(lo+hi)/2)*[scale, -scale]+[250, 260]
        canvas = np.full((500, 500, 3), 232, dtype=np.uint8)
        depth = np.full((500, 500), -np.inf)
        light = np.array([-.4, .8, -.5])
        light /= np.linalg.norm(light)
        for index, tri in enumerate(faces):
            node = node_of_face[index]
            p = xy[tri]
            xmin, ymin = np.maximum(np.floor(p.min(axis=0)).astype(int), 0)
            xmax, ymax = np.minimum(np.ceil(p.max(axis=0)).astype(int), 499)
            if xmax < xmin or ymax < ymin:
                continue
            a, b, c = p
            den = (b[1]-c[1])*(a[0]-c[0])+(c[0]-b[0])*(a[1]-c[1])
            if abs(den) < 1e-8:
                continue
            yy, xx = np.mgrid[ymin:ymax+1, xmin:xmax+1]
            w0 = ((b[1]-c[1])*(xx-c[0])+(c[0]-b[0])*(yy-c[1]))/den
            w1 = ((c[1]-a[1])*(xx-c[0])+(a[0]-c[0])*(yy-c[1]))/den
            w2 = 1-w0-w1
            z = w0*screen[tri[0], 2]+w1*screen[tri[1], 2]+w2*screen[tri[2], 2]
            region = depth[ymin:ymax+1, xmin:xmax+1]
            mask = (w0 >= 0) & (w1 >= 0) & (w2 >= 0) & (z > region)
            normal = np.cross(vertices[tri[1]]-vertices[tri[0]], vertices[tri[2]]-vertices[tri[0]])
            norm = np.linalg.norm(normal)
            brightness = .35 + .65*abs(normal @ light)/norm if norm else .35
            if has_uv[index] and not (is_roof[index] and node not in wheel_nodes):
                uf = uv_faces[index]
                uv0, uv1, uv2 = uvs[uf[0]], uvs[uf[1]], uvs[uf[2]]
                uu = w0*uv0[0]+w1*uv1[0]+w2*uv2[0]
                vv = w0*uv0[1]+w1*uv1[1]+w2*uv2[1]
                tx = np.clip((uu*size[0]).astype(int), 0, size[0]-1)
                ty = np.clip((vv*size[1]).astype(int), 0, size[1]-1)
                table = wheel_tex if node in wheel_nodes else body_tex
                pixel = table[ty, tx][mask] * brightness
            else:
                color = np.array([8., 8., 8.])
                pixel = color * brightness
            canvas[ymin:ymax+1, xmin:xmax+1][mask] = np.clip(pixel, 0, 255).astype(np.uint8)
            region[mask] = z[mask]
        image.paste(Image.fromarray(canvas), (panel*500, 0))
        ImageDraw.Draw(image).text((panel*500+8, 8), label, fill="black")
    image.save(path)


def decode(data, selected_nodes=None, wheel_centres=None, with_groups=False):
    found = list(batches(data))
    vertices, faces, groups = [], [], []
    count = struct.unpack_from("<H", data, 0x70)[0]
    nodes = []
    if 0 < count <= 256:
        for i in range(count):
            p = 0x80 + i * 0x100
            if p + 0x1a > len(data):
                break
            start = u32(data, p)
            # SLUS_209.67:0x262fd0: si +0x0c o el puntero son cero,
            # el inicializador deja el nodo inactivo.
            if start and struct.unpack_from("<H", data, p+0x0c)[0]:
                nodes.append((start + 0x60, i))
        nodes.sort()
    matched = 0
    for k, (start, end, points) in enumerate(found):
        node = next((idx for off, idx in reversed(nodes) if off <= start), -1)
        if selected_nodes is not None and node not in selected_nodes:
            continue
        if wheel_centres and node in wheel_centres:
            points += wheel_centres[node]
        limit = found[k + 1][0] if k + 1 < len(found) else len(data)
        limit = min(limit, end + 8192)
        candidate = None
        for off in range(end, limit - 4, 4):
            word = u32(data, off)
            n = (word >> 16) & 255
            if word >> 24 != 0x6d or word & 0xffff != 0xc000 or n < 3 or off + 4 + 8*n > limit:
                continue
            records = np.frombuffer(data, dtype="<u2", count=n*4, offset=off+4).reshape(-1, 4)
            if np.max(records[:, 0] & 0x1fff) >= len(points):
                continue
            candidate = records.copy()
            break
        base = len(vertices)
        vertices.extend(points.tolist())
        if candidate is None:
            continue
        matched += 1
        for i in range(2, len(candidate)):
            # Hipótesis: bit 15 inhibe la emisión del triángulo. Probado en
            # la fase 9 a quitarlo y sustituirlo por un filtro de longitud
            # de arista: cambia huecos grandes por púas sueltas, no está
            # claro que mejore (ver memoria); se mantiene esta hipótesis.
            if candidate[i, 0] & 0x8000:
                continue
            tri = [int(x & 0x1fff) + base for x in candidate[i-2:i+1, 0]]
            if i & 1:
                tri[0], tri[1] = tri[1], tri[0]
            if len(set(tri)) == 3:
                faces.append(tri)
                groups.append(node)
    print(f"Lotes: {len(found)}, con índices candidatos: {matched}; vértices: {len(vertices)}, caras: {len(faces)}")
    result = (np.array(vertices), faces)
    return (*result, groups) if with_groups else result


def export_obj(path, vertices, faces, groups=None):
    with open(path, "w", encoding="utf-8") as out:
        out.write("# Reconstrucción experimental: conectividad y cortes sin verificar\n")
        for v in vertices:
            out.write("v %.7g %.7g %.7g\n" % tuple(v))
        current = None
        for index, f in enumerate(faces):
            if groups is not None and current != groups[index]:
                current = groups[index]
                name = "carroceria" if current == 0 else f"nodo_{current:02d}"
                out.write(f"g {name}\n")
            out.write("f %d %d %d\n" % tuple(x+1 for x in f))


def render_filled(path, vertices, faces, groups):
    """Proyección ortográfica y z-buffer; colores de diagnóstico, no materiales."""
    image = Image.new("RGB", (1500, 500), "#e8e8e8")
    labels = ("Tres cuartos delantero (estimado)", "Lateral", "Trasero (estimado)")
    directions = ((1.3, .7, 1.7), (1, .12, 0), (0, .12, -1))
    for panel, (direction, label) in enumerate(zip(directions, labels)):
        view = np.asarray(direction, dtype=float)
        view /= np.linalg.norm(view)
        right = np.cross([0, 1, 0], view)
        right /= np.linalg.norm(right)
        up = np.cross(view, right)
        screen = np.column_stack((vertices @ right, vertices @ up, vertices @ view))
        lo, hi = np.percentile(screen[:, :2], [0.5, 99.5], axis=0)
        scale = min(455/max(hi[0]-lo[0], .01), 410/max(hi[1]-lo[1], .01))
        xy = (screen[:, :2]-(lo+hi)/2)*[scale, -scale]+[250, 260]
        canvas = np.full((500, 500, 3), 232, dtype=np.uint8)
        depth = np.full((500, 500), -np.inf)
        light = np.array([-.4, .8, -.5])
        light /= np.linalg.norm(light)
        for tri, group in zip(faces, groups):
            p = xy[tri]
            xmin, ymin = np.maximum(np.floor(p.min(axis=0)).astype(int), 0)
            xmax, ymax = np.minimum(np.ceil(p.max(axis=0)).astype(int), 499)
            if xmax < xmin or ymax < ymin:
                continue
            a, b, c = p
            den = (b[1]-c[1])*(a[0]-c[0])+(c[0]-b[0])*(a[1]-c[1])
            if abs(den) < 1e-8:
                continue
            yy, xx = np.mgrid[ymin:ymax+1, xmin:xmax+1]
            w0 = ((b[1]-c[1])*(xx-c[0])+(c[0]-b[0])*(yy-c[1]))/den
            w1 = ((c[1]-a[1])*(xx-c[0])+(a[0]-c[0])*(yy-c[1]))/den
            w2 = 1-w0-w1
            z = w0*screen[tri[0], 2]+w1*screen[tri[1], 2]+w2*screen[tri[2], 2]
            region = depth[ymin:ymax+1, xmin:xmax+1]
            mask = (w0 >= 0) & (w1 >= 0) & (w2 >= 0) & (z > region)
            normal = np.cross(vertices[tri[1]]-vertices[tri[0]], vertices[tri[2]]-vertices[tri[0]])
            norm = np.linalg.norm(normal)
            brightness = .35 + .65*abs(normal @ light)/norm if norm else .35
            color = np.array((112, 147, 177) if group == 0 else (48, 48, 48))
            canvas[ymin:ymax+1, xmin:xmax+1][mask] = (color*brightness).astype(np.uint8)
            region[mask] = z[mask]
        image.paste(Image.fromarray(canvas), (panel*500, 0))
        ImageDraw.Draw(image).text((panel*500+8, 8), label, fill="black")
    image.save(path)


def render(path, vertices, faces):
    image = Image.new("RGB", (1500, 550), "#eeeeee")
    draw = ImageDraw.Draw(image)
    for col, (a, b, label) in enumerate(((2, 1, "Lateral ZY"), (0, 1, "Frontal XY"), (2, 0, "Cenital ZX"))):
        draw.text((col*500+15, 10), label, fill="black")
        coords = vertices[:, [a, b]]
        lo, hi = np.percentile(coords, [1, 99], axis=0)
        scale = min(460/max(hi[0]-lo[0], .01), 480/max(hi[1]-lo[1], .01))
        xy = (coords - (lo+hi)/2) * [scale, -scale] + [col*500+250, 280]
        for face in faces:
            p = xy[face]
            if np.max(np.abs(p)) < 5000:
                draw.line([tuple(p[0]), tuple(p[1]), tuple(p[2]), tuple(p[0])], fill=(50, 80, 110), width=1)
    image.save(path)


def wheel_centres_from_ficha(data):
    """Centros de rueda estimados a partir de la ficha (vía/batalla) del
    propio coche; generaliza lo que antes era exclusivo de 313/535. La
    altura del centro de rueda (0.285 m) sigue sin confirmar."""
    specs = ficha(data)
    if specs is None:
        raise SystemExit("No se encontró la sección de ficha (0x1e8 bytes) en esta entrada")
    tf, tr, wb = specs["via_delantera"] / 2, specs["via_trasera"] / 2, specs["batalla"]
    return {1: [tf, .285, 0], 2: [-tf, .285, 0], 3: [tr, .285, wb], 4: [-tr, .285, wb]}


def main():
    if len(sys.argv) < 4:
        raise SystemExit(__doc__)
    with open(sys.argv[1], "rb") as f:
        data = f.read()
    textured = len(sys.argv) >= 7 and sys.argv[4] == "--textura"
    estimated = len(sys.argv) == 5 and sys.argv[4] == "--compacto-estimado"
    if len(sys.argv) > 4 and not (estimated or textured):
        raise SystemExit("Opción desconocida")
    if textured:
        paint = tuple(int(x) for x in sys.argv[5:8])
        gs02_index = int(sys.argv[8]) if len(sys.argv) > 8 else 7
        wheel_gs02_index = int(sys.argv[9]) if len(sys.argv) > 9 else 1
        wheels = wheel_centres_from_ficha(data)
        vertices, faces, uvs, uv_faces, has_uv, node_of_face, is_roof = decode_textured(
            data, {0, 1, 2, 3, 4}, wheels)
        if len(vertices) == 0:
            raise SystemExit("No se han encontrado lotes compatibles")
        texture_path = sys.argv[2].rsplit(".", 1)[0] + "_textura.png"
        mtl_path = sys.argv[2].rsplit(".", 1)[0] + ".mtl"
        tex, wheel_tex = export_textured(sys.argv[2], mtl_path, texture_path, vertices, faces, uvs,
                                          uv_faces, has_uv, node_of_face, is_roof, {1, 2, 3, 4}, paint,
                                          data, gs02_index, wheel_gs02_index)
        print(f"Textura de carrocería: GS02 #{gs02_index} TEX0={tex:016x}, pintura RGB={paint}; "
              f"llanta: GS02 #{wheel_gs02_index} TEX0={wheel_tex:016x} (asignación sin confirmar); "
              f"techo/capota: {sum(is_roof)} caras por heurística geométrica (ver memoria)")
        render_textured(sys.argv[3], vertices, faces, uvs, uv_faces, has_uv,
                         node_of_face, is_roof, {1, 2, 3, 4}, paint, data, gs02_index, wheel_gs02_index)
        return
    if estimated:
        wheels = wheel_centres_from_ficha(data)
        vertices, faces, groups = decode(data, {0, 1, 2, 3, 4}, wheels, True)
    else:
        vertices, faces = decode(data)
    if len(vertices) == 0:
        raise SystemExit("No se han encontrado lotes compatibles")
    if estimated:
        export_obj(sys.argv[2], vertices, faces, groups)
        render_filled(sys.argv[3], vertices, faces, groups)
    else:
        export_obj(sys.argv[2], vertices, faces)
        render(sys.argv[3], vertices, faces)


if __name__ == "__main__":
    main()

