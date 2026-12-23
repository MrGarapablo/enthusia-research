"""Vínculos de dibujo CA06 y paletas de los descriptores GS02."""
import struct
import unicodedata

import numpy as np
from PIL import Image

from enthusia_car import u32
from gs_texturas import address, decode


def memoria_gs(data):
    base = 64 + u32(data, 72)
    if data[base:base+4] != b"GS02":
        raise ValueError("Falta GS02")
    total, clut, bloques4, bloques8 = struct.unpack_from("<HH4xHH", data, base+4)
    dma = base + u32(data, base+16)
    ancho, alto, registro = struct.unpack_from("<III", data, dma+64)
    if (ancho != 64 or registro != 0x52 or alto != clut + bloques4 + bloques8
            or not 0 < alto <= 16384 or alto % 32 or total*48+32 > dma-base
            or dma+112+alto*256 > base+u32(data, base+28)):
        raise ValueError("Subida GS02 no compatible")
    # Una página PSMCT32 por fila de páginas. También sirve para las
    # subidas de más de 1024 líneas de las entradas 708 y 735.
    orden = [address(0, x, y, 0, 1)[0]//4 for y in range(32) for x in range(64)]
    vram = bytearray(4194304)
    paginas = np.frombuffer(vram, "<u4", ancho*alto).reshape(-1, 2048)
    paginas[:, orden] = np.frombuffer(data, "<u4", ancho*alto, dma+112).reshape(-1, 2048)
    return vram, base, total, clut, bloques4


def textura_local(data, memoria, i):
    vram, base, total, desplazamiento, bloques4 = memoria
    if not 0 <= i < total:
        raise ValueError(f"GS02 {i} fuera de tabla")
    p = base + 32 + i*48
    tex = struct.unpack_from("<Q", data, p+16)[0]
    psm = tex >> 20 & 63
    if (tex & 0x3fff) == 0x3fff or psm not in (0x13, 0x14):
        return None
    # TBP relativo al final de las CLUT. +3 indica la página de 256 colores.
    tex += desplazamiento + (bloques4 if psm == 0x13 else 0)
    tex |= data[p+3] << 39
    return decode(vram, tex)


def paquetes(data, nodos, seleccion):
    tabla = 0x60 + u32(data, 0x7c)
    cantidad = u32(data, 0x70) >> 16
    for (p, nodo), (fin, _) in zip(nodos, nodos[1:]):
        if nodo not in seleccion:
            continue
        while p < fin - 16:
            qwc, tipo, *ids = struct.unpack_from("<8H", data, p)
            siguiente = p + 32 + 16 * qwc
            ids = ids[:tipo >> 8]
            if not ids or max(ids) >= cantidad or siguiente > fin:
                raise ValueError(f"Cabecera de material inválida en {p:#x}")
            enlaces = [(i, u32(data, tabla + 64*i) >> 16) for i in ids]
            yield p, siguiente, nodo, enlaces
            p = siguiente


def _tabla_pinturas(data):
    """Una fila por acabado, cuatro bloques de 11 bytes tras los dos offsets."""
    for j in range(5):
        p, size = struct.unpack_from("<II", data, 20 + j*8)
        if size < 56:
            continue
        n = u32(data, p)
        if 0 < n <= 256 and 4 + 52*n == u32(data, p+8) < size:
            filas = np.frombuffer(data, np.uint8, n*52, p+4).reshape(n, 52)
            return p, size, filas
    raise ValueError("No se encontró la paleta CA06")


def paleta(data):
    return _tabla_pinturas(data)[2][:, 8:].reshape(-1, 4, 11)


def nombres_pintura(data):
    """Offsets relativos al inicio de la tabla. CP932 incluye números romanos."""
    p, size, filas = _tabla_pinturas(data)
    nombres = []
    for i, fila in enumerate(filas):
        offset = int.from_bytes(fila[4:8], "little")
        nombre = ""
        if 4 + len(filas)*52 <= offset < size:
            fin = data.find(b"\0", p+offset, p+size)
            if fin >= 0:
                texto = data[p+offset:fin].decode("cp932", errors="replace")
                nombre = unicodedata.normalize("NFKC", texto).strip()
        if (not nombre or nombre == "Unknown Name Color" or not nombre.isprintable()
                or any(c in nombre for c in "[]=;#\ufffd")):
            nombre = f"CA{i}"
        nombres.append(nombre)
    return nombres


# Nombres reales de fábrica para los 6 coches de calle cuyo disco trae CA0 o '-'.
# Los 21 coches de competición de color único van sin nombre (' = #rrggbb', norma nombres-pintura.md).
NOMBRES_PINTURA_FABRICA = {
    (418, 0): "Bleu Alpine",
    (442, 0): "Rosso Arancio",
    (446, 0): "Brushed Stainless Steel",
    (449, 0): "Giallo",
    (481, 0): "Rosso Arancio",
    (515, 2): "Candy White",
}


def bloque_pinturas(data, color=None, entrada=None):
    nombres = nombres_pintura(data)
    colores = paleta(data)[:, 0, :3]
    indices = range(len(nombres)) if color is None else [color]
    lineas = []
    for i in indices:
        nm = nombres[i].strip()
        if nm in ("CA0", "Unknown Name", "-", ""):
            nm = NOMBRES_PINTURA_FABRICA.get((entrada, i), "")
        pref = f"{nm} = " if nm else " = "
        lineas.append(f"{pref}#{bytes(colores[i]).hex()}")
    return "\n".join(lineas)


def tintes(data, indice):
    colores = paleta(data)
    if not 0 <= indice < len(colores):
        raise ValueError(f"Color fuera de rango: 0–{len(colores)-1}")
    return colores[indice, :, :3].astype(np.float32)


def pintura(data, indice):
    return tintes(data, indice)[0].astype(int)


def canal_luz(data, registro):
    # El bit 28 solo no basta: 0x190090xx incluye efectos en las ruedas.
    if u32(data, registro+56) >> 24 == 0x10:
        return data[registro+4]
    return None


def estado_aditivo(posicion, freno, mezcla, placa=False):
    """Conservar la base apagada y sumar solo la emisión que corresponda."""
    # 0x48: Cs * As + Cd. 0x58 usa Ad en lugar de As; sin alfa de
    # destino en el coche, el motor lo aproxima mediante suma normal.
    # Para los frenos 0x44 GT4R modula la emisión, no el alfa con el pedal:
    # se suma el aporte Cs * As sin tapar la óptica cuando está apagado.
    flags = ["add", "noDepthWrite"]
    if mezcla == 0x58:
        flags.extend(["addByFrameAlpha", "keepFrameAlpha"])
    elif freno or placa:
        # Con lighting_shading = full GT4R pinta las sumas normales de un GLB
        # como brillo fijo (discos, llamas), sin mirar el pedal; esta marca
        # las excluye de ese pase y se ve igual con la iluminación original.
        # En la luz de la matrícula evita que la placa se queme en blanco.
        flags.append("addByFrameAlpha")
    return {
        "flags": flags,
        "lighting": {
            "ambient": [0]*3, "diffuse": [0]*3, "specular": [0]*3,
            "emission": posicion,
            # Neutro: la textura de encendido ya trae su color (naranja en R34 y
            # EB110); un tinte rojo lo aplanaba frente a PCSX2.
            "lampEmission": [1]*3 if freno else [0]*3,
        },
    }


def cubierta_reflectante(data, tabla, enlaces):
    """Base translúcida, reflejo aditivo y acabado en el mismo paquete CA06."""
    reg = tabla + 64*enlaces[0][0]
    if u32(data, reg+56) & 0xffff not in (0x9010, 0x9012):
        return False
    pases = [(u32(data, tabla+64*m+56) & 0xffff, u32(data, tabla+64*m+32))
             for m, _ in enlaces[1:]]
    return ((0x9b12, 0x44) in pases and
            any(p in ((0x9a20, 0x48), (0x9a22, 0x48)) for p in pases))


def corte_alfa(test):
    """Referencia GEQUAL solo cuando el fallo impide escribir color."""
    # ATE=1, ATST=5; KEEP y ZB_ONLY descartan el color. FB_ONLY y
    # RGB_ONLY sí lo escriben. GS02 expande el alfa de 0..128 a 0..255.
    if test & 0xf == 0xb and (test >> 12) & 3 in (0, 2):
        return min(255, 2*((test >> 4) & 255))
    return None


def materiales(data, paquetes_nodo, destino, color, luces):
    tabla = 96 + u32(data, 124)
    if luces:
        disponibles = {canal_luz(data, tabla + 64*m)
                       for _, _, _, enlaces in paquetes_nodo for m, _ in enlaces} - {None}
        if not set(luces) <= disponibles:
            raise ValueError(f"Canales solicitados: {luces}; disponibles: {sorted(disponibles)}")
    memoria = memoria_gs(data)
    directorio = destino.parent / (destino.stem + "_texturas")
    directorio.mkdir(exist_ok=True)
    mtl = []
    mapas = {}
    emisores = set()
    colores = tintes(data, color)
    for _, _, _, enlaces in paquetes_nodo:
        for mat, i in enlaces:
            if mat in mapas:
                continue
            imagen = textura_local(data, memoria, i)
            mtl.append(f"newmtl m{mat}_gs{i}")
            registro = tabla + 64*mat
            flags = u32(data, registro + 56)
            if imagen is None:
                # Sin mapa local: no tapar el reflector con el pase de brillo
                # de la tulipa (p. ej. material 92 de la entrada 379).
                alfa = {0x19f12: 0, 0x9a22: 48}.get(flags, 255)
                mtl.extend(["Kd 0.12 0.12 0.12", f"d {alfa/255}"])
                mapas[mat] = np.array([[[31, 31, 31, alfa]]], dtype=np.uint8)
                continue
            nombre = f"gs{i:03}.png"
            imagen.save(directorio / nombre)
            rgba = np.array(imagen)
            ranura = data[registro+5]
            if ranura != 255:
                # Aproximación de brillo; una misma GS puede llevar varios tintes.
                rgba[:, :, :3] = np.clip(rgba[:, :, :3] * colores[ranura] / 80, 0, 255)
                nombre = f"pintura{i:03}_{ranura}.png"
                mtl.append(f"# CA06 tinte {ranura}")
                Image.fromarray(rgba).save(directorio / nombre)
            mapas[mat] = rgba
            mtl.extend(["Kd 1 1 1", f"map_Kd {directorio.name}/{nombre}"])
            canal = canal_luz(data, registro)
            if canal is not None:
                mtl.append(f"# CA06 luz {canal}")
                if canal in luces:
                    emisores.add(mat)
                    mtl.extend(["Ke 1 1 1", f"map_Ke {directorio.name}/{nombre}"])
                    mascara = f"emision{mat:03}.png"
                    Image.fromarray(rgba[:, :, 3]).save(directorio / mascara)
                    mtl.append(f"map_d {directorio.name}/{mascara}")
                else:
                    rgba[:, :, 3] = 0
                    mtl.append("d 0")
            elif flags & 0x1000 and rgba[:, :, 3].min() < 255:
                mascara = f"alfa{i:03}.png"
                Image.fromarray(rgba[:, :, 3]).save(directorio / mascara)
                mtl.append(f"map_d {directorio.name}/{mascara}")
            else:
                rgba[:, :, 3] = 255
    destino.with_suffix(".mtl").write_text("\n".join(mtl) + "\n", encoding="ascii")
    return mapas, emisores


def vista(destino, vertices, caras, atributos, mapas, emisores, diagnostico=False):
    """Vista ortográfica con una pasada aditiva de diagnóstico para las luces."""
    imagen = Image.new("RGB", (1600, 600))
    capas = ((cara, (m, uv)) for cara, (ids, uv) in zip(caras, atributos) for m in ids)
    orden = sorted(capas, key=lambda par: par[1][0] in emisores)
    for panel, eje in enumerate(((1, .42, -1.25), (1, .32, 1.25))):
        z = eje / np.linalg.norm(eje)
        x = np.cross([0, 1, 0], z)
        x /= np.linalg.norm(x)
        puntos = vertices @ np.stack([x, np.cross(x, z), z], axis=1)
        xy = puntos[:, :2]
        xy -= (xy.max(0) + xy.min(0))/2
        xy *= min([750, 550] / np.ptp(xy, axis=0))
        xy += [400, 300]
        fondo = np.full((600, 800, 3), 225, dtype=np.uint8)
        depth = np.full((600, 800), -np.inf)
        for indices, (mat, uv) in orden:
            tri = puntos[indices]
            u, v = tri[:, :2].min(0).astype(int)
            r, s = tri[:, :2].max(0).astype(int) + 1
            matriz = np.column_stack((tri[:, :2], np.ones(3)))
            if abs(np.linalg.det(matriz)) < 1e-5:
                continue
            yy, xx = np.mgrid[v:s, u:r]
            pesos = np.stack((xx, yy, np.ones_like(xx)), axis=-1) @ np.linalg.inv(matriz)
            dist = pesos @ tri[:, 2]
            if diagnostico and mat:
                # Destacar las pasadas coincidentes sobre la base opaca de diagnóstico.
                dist += .008
            zona = depth[v:s, u:r]
            emite = mat in emisores
            # Algunos pilotos comparten plano con el reflector apagado.
            valido = (pesos.min(axis=2) >= 0) & (dist > zona - (.001 if emite else 0))
            if not valido.any():
                continue
            textura = mapas[mat]
            h, w = textura.shape[:2]
            st = np.clip(pesos @ uv * [w, h], 0, [w-1, h-1]).astype(int)
            pixel = textura[st[:, :, 1], st[:, :, 0]]
            valido &= pixel[:, :, 3] >= 16
            a, b, c = vertices[indices]
            n = np.cross(b-a, c-a)
            luz = .55 + .45 * abs(n @ [.4, .85, -.3]) / max(np.linalg.norm(n), 1e-12)
            capa = fondo[v:s, u:r]
            alfa = pixel[valido, 3:4] / 255
            if emite:
                capa[valido] = np.minimum(255, capa[valido] + pixel[valido, :3]*alfa*2)
                continue
            capa[valido] = pixel[valido, :3] * luz * alfa + capa[valido] * (1-alfa)
            zona[valido] = dist[valido]
        imagen.paste(Image.fromarray(fondo), (800*panel, 0))
    imagen.save(destino)
