"""Exportación experimental de tiras BG06 con color de vértice y texturas opcionales."""
import argparse
from pathlib import Path
import re
import struct

from trazados import Enthusia, reloc_sections


def paquetes(datos, normales=False, *, color_animado=False):
    """Paquetes VIF de BG06: (offset XYZ, [(flag, xyz, uv, rgba)]).

    Con `normales=True` devuelve además la lista de normales (V4-16 en 1/4096, la cuarta
    componente es la marca de tira) o None si el paquete no las trae. Las pasadas de entorno
    de las llamadas 0x202 las necesitan: la VU calcula su UV a partir de ellas.
    """
    a, tam = reloc_sections(datos)[0]
    pc = datos[a:a+tam]
    inicio, fin = struct.unpack_from("<II", pc, 4)
    if pc[inicio:inicio+4] != b"BG06" or not inicio < fin <= tam:
        raise ValueError("Se esperaba un escenario BG06")
    for m in re.compile(rb"\x01\x80.\x68", re.S).finditer(pc, inicio, fin):
        p = m.start()
        n = pc[p+2]
        uv = p-4*n-4
        flags = uv-4-4*((n+1)//2)
        color = p+4+12*n
        if p % 4 or n < 3 or flags < inicio or color+4+4*n > fin:
            continue
        # V4-8 con máscara: el juego sustituye los ceros por el pulso RGBA.
        mascara = color_animado and pc[color:color+4] == bytes((3, 192, n, 126))
        if not mascara and pc[color:color+4] != bytes((3, 192, n, 110)):
            continue
        nrm = None
        if pc[flags:flags+4] == bytes((2, 128, n, 97)):
            primero, paso = flags+4, 2
        elif pc[uv-8*n-4:uv-8*n] == bytes((2, 128, n, 109)):
            # V4-16: normal XYZ y la marca de tira en la cuarta componente.
            primero, paso = uv-8*n+6, 8
            nrm = [tuple(c / 4096 for c in struct.unpack_from("<3h", pc, uv-8*n+8*i)) for i in range(n)]
        else:
            yield (p, [], None) if normales else (p, [])
            continue
        if pc[uv:uv+4] != bytes((0, 128, n, 101)):
            yield (p, [], None) if normales else (p, [])
            continue
        vertices = [
            (struct.unpack_from("<H", pc, primero+paso*i)[0],
             struct.unpack_from("<3f", pc, p+4+12*i),
             struct.unpack_from("<2h", pc, uv+4+4*i),
             (128, 128, 128, 128) if mascara else struct.unpack_from("<4B", pc, color+4+4*i))
            for i in range(n)]
        yield (p, vertices, nrm) if normales else (p, vertices)


def materiales(datos):
    a, n = reloc_sections(datos)[0]
    pc = datos[a:a+n]
    bg, fin = struct.unpack_from("<II", pc, 4)
    cantidad = struct.unpack_from("<H", pc, bg+18)[0]
    tabla = bg+struct.unpack_from("<I", pc, bg+28)[0]
    # Una llamada puede abarcar varios UNPACK consecutivos.
    for r in range(bg, fin-32, 16):
        largo, tipo, indice = struct.unpack_from("<3H", pc, r)
        if tipo == 0x202:
            # Doble pasada: usar el segundo material (difuso) sin el reflejo.
            indice = struct.unpack_from("<H", pc, r+6)[0]
        if (tipo not in (0x102, 0x202) or indice >= cantidad or not largo
                or pc[r+32:r+36] not in (b"\x04\x01\x00\x01", b"\x01\x00\x00\x04")):
            continue
        ident, textura = struct.unpack_from("<HH", pc, tabla+64*indice)
        if ident == indice:
            yield r+32, r+32+16*largo, textura


def rangos_bg06(datos):
    """Rangos (inicio, fin) en la sección PC para el skybox (nodo 0 +0x20) y bloques secundarios (+0x28, Layer 8).

    En BG06 cada nodo de 0x100 bytes apunta a su geometría principal (+0x20) y, opcionalmente, a una
    geometría secundaria duplicada (+0x28, capa 8: LOD lejano/reflejo que incluye pianos simplificados
    más altos, copas oscuras y telones de bosque superpuestos). El nodo 0 (+0x20) contiene el skybox.
    """
    a, tam = reloc_sections(datos)[0]
    if not tam:
        raise ValueError("La entrada no trae escenario (sección PC vacía)")
    pc = datos[a:a+tam]
    bg, fin = struct.unpack_from("<II", pc, 4)
    if pc[bg:bg+4] != b"BG06":
        raise ValueError("Se esperaba un escenario BG06")
    n_nodos = struct.unpack_from("<H", pc, bg + 16)[0]
    nodos = []
    for i in range(n_nodos):
        off_a, off_b = struct.unpack_from("<I4xI", pc, bg + 0x100 * i + 0x20)
        nodos.append((bg + off_a if off_a else 0, bg + off_b if off_b else 0))
    inicios = sorted({x for oa, ob in nodos for x in (oa, ob) if x})
    inicios.append(fin)
    siguiente = {inicios[k]: inicios[k + 1] for k in range(len(inicios) - 1)}
    skybox = (nodos[0][0], siguiente[nodos[0][0]]) if nodos and nodos[0][0] else None
    secundarios = [(ob, siguiente[ob]) for _, ob in nodos if ob]
    return skybox, secundarios


def reflejo_bg06(datos):
    """Rango del cielo del reflejo de los coches: el bloque +0x28 del nodo 0.

    En los circuitos estudiados (113, 114, 115, 120, 121, 132) es una pirámide de radio 30 m
    con una textura opaca proyectada desde el cenit (UV 0,5/0,5 arriba, esquinas en el
    horizonte), el equivalente a la ranura 23 de GT4. None si el nodo 0 no lo trae.
    """
    a, tam = reloc_sections(datos)[0]
    pc = datos[a:a+tam]
    bg, fin = struct.unpack_from("<II", pc, 4)
    _, ob = struct.unpack_from("<I4xI", pc, bg + 0x20)
    if not ob:
        return None
    _, secundarios = rangos_bg06(datos)
    return next((r for r in secundarios if r[0] == bg + ob), None)


def animaciones_material(datos):
    """Animaciones por material de BG06: {indice: (tipo, registro de 0x80 bytes)}.

    Tras la tabla de materiales (tabla + 64*cantidad) hay una lista de índices u16 de materiales
    animados; en +0x7e, su número, y desde +0x80, un registro de 0x80 bytes por material. Tipo
    (+0x00) 2 = desplazamiento de UV: dU, dV en float (+0x28, +0x2c) por fotograma de 59,94 Hz
    (comprobado con volcados GS en 117 y 130). SLUS 0x25dc80: bit 0 = pulso RGBA,
    bits 1..2 = modo UV (1 desplazamiento, 2 atlas); bit 3 sin identificar.
    """
    a, n = reloc_sections(datos)[0]
    pc = datos[a:a+n]
    bg = struct.unpack_from("<I", pc, 4)[0]
    cantidad = struct.unpack_from("<H", pc, bg+18)[0]
    lista = bg + struct.unpack_from("<I", pc, bg+28)[0] + 64 * cantidad
    if lista + 0x80 > n:
        return {}
    total = struct.unpack_from("<H", pc, lista + 0x7e)[0]
    if not 0 < total <= 0x3f or lista + 0x80 * (total + 1) > n:
        return {}
    indices = struct.unpack_from(f"<{total}H", pc, lista)
    if any(i >= cantidad for i in indices):
        return {}
    res = {}
    for k, i in enumerate(indices):
        r = lista + 0x80 * (k + 1)
        res[i] = (struct.unpack_from("<I", pc, r)[0], pc[r:r+0x80])
    return res


def scroll_uv(datos):
    """{indice de material: (dU, dV) por fotograma} de los tipos 2 y 3."""
    res = {}
    for i, (tipo, reg) in animaciones_material(datos).items():
        if tipo & 6 == 2:
            du, dv = struct.unpack_from("<2f", reg, 0x28)
            if max(abs(du), abs(dv)) >= 1e-6:
                res[i] = (0.0 if abs(du) < 1e-6 else du, 0.0 if abs(dv) < 1e-6 else dv)
    return res


def materiales_info(datos):
    """Igual que materiales(), pero devuelve (inicio, fin, textura, info) con metadatos BG06.

    info es un dict con:
      - dw5 (+0x14): 0x04 indica uso real de alfa (cutout/blend/brillo).
      - dw8 (+0x20): byte bajo del registro GS ALPHA (0x00 opaco, 0x44 blend, 0x48/0x58 aditivo, 0x42 sustractivo).
      - dw10 (+0x28): estado (0x05060b opaco/cutout, 0x05360b blend, 0x053001 aditivo, 0x250000 pavimento reflectante).
      - dw14 (+0x38): flags (0x40000 skybox, 0x00020 halo/brillo, 0x00002 sprite billboard con pivote local).
      - capa: byte r+16 de la llamada BG06 (1..7 en +0x20, 8 en +0x28).
      - tipo: tipo de llamada (0x102 o 0x202).
      - orden: índice secuencial de la llamada dentro de BG06.
    """
    a, n = reloc_sections(datos)[0]
    pc = datos[a:a+n]
    bg, fin = struct.unpack_from("<II", pc, 4)
    cantidad = struct.unpack_from("<H", pc, bg+18)[0]
    tabla = bg+struct.unpack_from("<I", pc, bg+28)[0]
    orden = 0
    for r in range(bg, fin-32, 16):
        largo, tipo, indice = struct.unpack_from("<3H", pc, r)
        if tipo == 0x202:
            indice = struct.unpack_from("<H", pc, r+6)[0]
        if (tipo not in (0x102, 0x202) or indice >= cantidad or not largo
                or pc[r+32:r+36] not in (b"\x04\x01\x00\x01", b"\x01\x00\x00\x04")):
            continue
        ident, textura = struct.unpack_from("<HH", pc, tabla+64*indice)
        if ident == indice:
            dw = struct.unpack_from("<16I", pc, tabla+64*indice)
            info = {
                "dw5": dw[5],
                "dw8": dw[8],
                "dw10": dw[10],
                "dw12": dw[12] | (dw[13] << 32),
                "dw14": dw[14],
                "tcc": 1 if (dw[5] & 0x4) else 0,
                "vu_mode": (dw[14] >> 8) & 0xF,
                "capa": pc[r+16],
                "tipo": tipo,
                "orden": orden,
                "indice": indice,
            }
            if tipo == 0x202:
                # Doble pasada: normalmente r+4 es la base y r+6 el reflejo/calcomanía, pero un 33 %
                # vienen invertidas (r+4 env-map y r+6 marco/cristal con alfa).
                i1 = struct.unpack_from("<H", pc, r+4)[0]
                if i1 < cantidad:
                    id1, tex1 = struct.unpack_from("<HH", pc, tabla+64*i1)
                    d1 = struct.unpack_from("<16I", pc, tabla+64*i1)
                    if id1 == i1:
                        info["base"] = {
                            "tex": tex1, "indice": i1, "dw5": d1[5], "dw8": d1[8], "dw10": d1[10],
                            "dw12": d1[12] | (d1[13] << 32), "dw14": d1[14],
                            "tcc": 1 if (d1[5] & 0x4) else 0,
                            "vu_mode": (d1[14] >> 8) & 0xF,
                        }
            orden += 1
            yield r+32, r+32+16*largo, textura, info


def transformaciones_bg06(datos):
    """Rangos (inicio, fin, (row0, row1, row2, trans)) en la sección PC para nodos locales de BG06.

    En BG06, los nodos con `+0x38 != 0xffff0000` (excluyendo el nodo 0 del skybox) almacenan su
    geometría en coordenadas locales con matriz 3x3 row-major en `+0x60/+0x70/+0x80` y traslación
    en `+0x90`. En Autumn Mountain (114) ahí estaban la cascada `gs274` y el agua `gs273`.
    """
    a, tam = reloc_sections(datos)[0]
    pc = datos[a:a+tam]
    bg, fin = struct.unpack_from("<II", pc, 4)
    if pc[bg:bg+4] != b"BG06":
        raise ValueError("Se esperaba un escenario BG06")
    n_nodos = struct.unpack_from("<H", pc, bg + 16)[0]
    nodos = []
    for i in range(n_nodos):
        base = bg + 0x100 * i
        oa, ob = struct.unpack_from("<I4xI", pc, base + 0x20)
        f38 = struct.unpack_from("<I", pc, base + 0x38)[0]
        r0 = struct.unpack_from("<3f", pc, base + 0x60)
        r1 = struct.unpack_from("<3f", pc, base + 0x70)
        r2 = struct.unpack_from("<3f", pc, base + 0x80)
        tr = struct.unpack_from("<3f", pc, base + 0x90)
        es_ident = (
            abs(r0[0] - 1) < 1e-4 and abs(r0[1]) < 1e-4 and abs(r0[2]) < 1e-4 and
            abs(r1[0]) < 1e-4 and abs(r1[1] - 1) < 1e-4 and abs(r1[2]) < 1e-4 and
            abs(r2[0]) < 1e-4 and abs(r2[1]) < 1e-4 and abs(r2[2] - 1) < 1e-4 and
            abs(tr[0]) < 1e-4 and abs(tr[1]) < 1e-4 and abs(tr[2]) < 1e-4
        )
        mat = None if (i == 0 or f38 == 0xFFFF0000 or es_ident) else (r0, r1, r2, tr)
        nodos.append((bg + oa if oa else 0, bg + ob if ob else 0, mat))
    inicios = sorted({x for oa, ob, _ in nodos for x in (oa, ob) if x})
    inicios.append(fin)
    siguiente = {inicios[k]: inicios[k + 1] for k in range(len(inicios) - 1)}
    salida = []
    for oa, ob, mat in nodos:
        if mat is None:
            continue
        if oa:
            salida.append((oa, siguiente[oa], mat))
        if ob:
            salida.append((ob, siguiente[ob], mat))
    salida.sort()
    return salida


def _aplicar_transform(vertices, mat):
    r0, r1, r2, tr = mat
    return [
        (flag, (
            x * r0[0] + y * r1[0] + z * r2[0] + tr[0],
            x * r0[1] + y * r1[1] + z * r2[1] + tr[1],
            x * r0[2] + y * r1[2] + z * r2[2] + tr[2],
        ), uv, rgba)
        for flag, (x, y, z), uv, rgba in vertices
    ]


def con_material_info(datos):
    """Igual que con_material(), pero devuelve (offset, vertices, id_gs, info).

    Aplica automáticamente la matriz de los nodos locales de BG06 (`transformaciones_bg06`).
    """
    llamadas = iter(materiales_info(datos))
    transforms = transformaciones_bg06(datos)
    ti = 0
    fin = 0
    info = None
    for p, vertices in paquetes(datos):
        while p >= fin:
            inicio, fin, id_gs, info = next(llamadas, (p+1, p+1, None, None))
        if vertices and inicio > p:
            raise ValueError(f"Falta material en {p:#x}")
        if vertices and transforms:
            while ti < len(transforms) and p >= transforms[ti][1]:
                ti += 1
            if ti < len(transforms) and transforms[ti][0] <= p < transforms[ti][1]:
                vertices = _aplicar_transform(vertices, transforms[ti][2])
        yield p, vertices, id_gs, info


ENTORNO = 0x40  # dw14: máscara de operación dependiente del destino (compatibilidad)
MODOS_ENV = (1, 5, 6, 8, 11)  # (dw14 >> 8) & 0xF: modos VU de reflejo de entorno con normales


def con_pasadas(datos):
    """Paquetes con todas sus pasadas: (offset, vertices, normales, [(id_gs, info, es_entorno)]).

    Las llamadas 0x102 tienen una pasada. Las 0x202 tienen dos: r+4 (`info["base"]`) y r+6.
    Reconoce tanto el orden normal (base + env) como el invertido (env + marco/cristal con alfa).
    Aplica la matriz de los nodos locales a posiciones y normales.
    """
    llamadas = iter(materiales_info(datos))
    transforms = transformaciones_bg06(datos)
    ti = 0
    fin = 0
    id_gs = info = None
    pulsos = {i for i, (tipo, _) in animaciones_material(datos).items() if tipo & 1}
    a, _ = reloc_sections(datos)[0]
    for p, vertices, nrm in paquetes(datos, normales=True, color_animado=bool(pulsos)):
        while p >= fin:
            inicio, fin, id_gs, info = next(llamadas, (p+1, p+1, None, None))
        if vertices and datos[a+p+7+12*len(vertices)] == 0x7e and (
                info is None or info["indice"] not in pulsos):
            continue
        if vertices and inicio > p:
            raise ValueError(f"Falta material en {p:#x}")
        if vertices and transforms:
            while ti < len(transforms) and p >= transforms[ti][1]:
                ti += 1
            if ti < len(transforms) and transforms[ti][0] <= p < transforms[ti][1]:
                mat = transforms[ti][2]
                vertices = _aplicar_transform(vertices, mat)
                if nrm:
                    r0, r1, r2, _ = mat
                    nrm = [(x*r0[0] + y*r1[0] + z*r2[0], x*r0[1] + y*r1[1] + z*r2[1],
                            x*r0[2] + y*r1[2] + z*r2[2]) for x, y, z in nrm]
        pasadas = []
        if info is not None:
            base = info.get("base")
            if base:
                base_env = base["vu_mode"] in MODOS_ENV and nrm is not None
                pasadas.append((base["tex"], {**info, **base, "pasada": 1}, base_env))
            seg_env = bool(base) and (info["vu_mode"] in MODOS_ENV or bool(info["dw14"] & ENTORNO)) and nrm is not None
            pasadas.append((id_gs, info, seg_env))
        yield p, vertices, nrm, pasadas


def estado_gs(dw8, dw10, *, restaurar_z=True):
    """Operaciones de programa GTM1 con el estado GS del material BG06.

    dw8 es el byte bajo del registro ALPHA y dw10 el registro TEST tal cual (comprobado con
    volcados GS de PCSX2): ATE bit 0, ATST bits 1-3, AREF bits 4-11, AFAIL bits 12-13,
    DATE bit 14. GT4R lee 0x20 (ALPHA), 0x1A/0x1B (ATE), 0x1C (ATST, AREF), 0x2F (AFAIL),
    0x1D/0x1E (DATE), 0x25/0x26 (ZMSK) y 0x24 (FBMSK).

    En PS2, Enthusia usa ATST=NEVER (0) + AFAIL=RGB_ONLY (3) o FB_ONLY (1) para desactivar
    escritura Z (y escritura de alfa destino). GT4R ignora ATST=NEVER/ALWAYS y cae al
    alpha-test por defecto: se traduce explícitamente a GEQUAL 0 + ZMSK(0x25) + FBMSK.
    """
    ate = dw10 & 1
    atst = (dw10 >> 1) & 7
    aref = (dw10 >> 4) & 0xFF
    afail = (dw10 >> 12) & 3
    date = (dw10 >> 14) & 1
    alpha_op = bytes((0x20, dw8 & 0xFF, 0))
    if ate and atst == 0 and afail in (1, 3):
        # ATST=NEVER + AFAIL=RGB_ONLY/FB_ONLY: sin Z-write y sin recorte de alfa.
        z_op = b"\x25"
        fb_op = b"\x24\x00\x00\x00\xff" if afail == 3 else b"\x24\x00\x00\x00\x00"
        return (alpha_op + b"\x1a\x1c\x05\x00\x2f\x00"
                + bytes((0x1d if date else 0x1e,)) + z_op + fb_op)
    if not ate or atst == 1:
        # Sin prueba de alfa (ATE=0 o ALWAYS): evitar el fallback opt.alpha_test de GT4R.
        test_ops = b"\x1a\x1c\x05\x00\x2f\x00"
    else:
        test_ops = bytes((0x1a, 0x1c, atst, aref, 0x2f, afail))
    z_fb = b"\x26\x24\x00\x00\x00\x00" if restaurar_z else b""
    return alpha_op + test_ops + bytes((0x1d if date else 0x1e,)) + z_fb


def con_material(datos):
    llamadas = iter(materiales(datos))
    fin = 0
    for p, vertices in paquetes(datos):
        while p >= fin:
            inicio, fin, id_gs = next(llamadas, (p+1, p+1, None))
        if vertices and inicio > p:
            raise ValueError(f"Falta material en {p:#x}")
        yield p, vertices, id_gs


def exportar(datos, destino, texturas=False):
    omitidos = caras = total = 0
    if texturas:
        from texturas_bg import exportar as banco
        carpeta = destino.with_name(destino.stem+"_gs")
        banco(datos, carpeta)
        usados = set()
    with destino.open("w") as f:
        if texturas:
            f.write(f"mtllib {destino.stem}.mtl\n")
        grupos = con_material(datos) if texturas else ((p, v, None) for p, v in paquetes(datos))
        for p, vertices, id_gs in grupos:
            if not vertices:
                omitidos += 1
                continue
            f.write(f"g vif_{p:x}\n")
            if texturas:
                if not (carpeta / f"gs{id_gs:03}.png").is_file():
                    raise ValueError(f"Falta material en {p:#x}")
                usados.add(id_gs)
                f.write(f"usemtl gs{id_gs:03}\n")
            for i, (flag, xyz, uv, rgba) in enumerate(vertices):
                x, y, z = xyz
                r, g, b, _ = rgba
                f.write(f"v {x} {y} {z} {r/255:.5f} {g/255:.5f} {b/255:.5f}\n")
                u, v = (uv[0]/512, 1-uv[1]/512) if texturas else uv
                f.write(f"vt {u} {v}\n")
                total += 1
                if i < 2 or flag & 0x8000:
                    continue
                a, b = total-2, total-1
                if flag & 0x4000:
                    a, b = b, a
                f.write(f"f {a}/{a} {b}/{b} {total}/{total}\n")
                caras += 1
    if texturas:
        with destino.with_suffix(".mtl").open("w") as f:
            for i in sorted(usados):
                f.write(f"newmtl gs{i:03}\nKd 1 1 1\nmap_Kd {carpeta.name}/gs{i:03}.png\n\n")
        print(f"{len(usados)} materiales")
    print(f"{total} vértices, {caras} caras, {omitidos} paquetes sin resolver")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso")
    parser.add_argument("entrada", type=int)
    parser.add_argument("obj", type=Path)
    parser.add_argument("--texturas", action="store_true")
    args = parser.parse_args()
    args.obj.parent.mkdir(parents=True, exist_ok=True)
    exportar(Enthusia(args.iso).read(args.entrada), args.obj, args.texturas)
