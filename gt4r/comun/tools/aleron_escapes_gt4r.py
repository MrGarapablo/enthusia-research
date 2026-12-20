#!/usr/bin/env python3
"""Cálculo común de `[model] wing`, `[model] exhaust` y capa GLB `wing_body` para GT4R.

Convención glTF de los importadores del toolkit:
  +Z = morro, -Z = cola, +X = izquierda del coche, +Y = arriba.

Los soportes de `wing_body` se adaptan al perfil de la carrocería (berlina/cupé,
hatchback/familiar, motor central, todoterreno) con mástiles finos inclinados
hacia atrás y pies asentados sobre la pendiente real de la malla, tomando como
referencia el Mustang GT '05 y el 206 RC '03 del disco de GT4.
"""
import json
import struct
import numpy as np
import trimesh as tm


def _leer_glb(glb: bytes):
    n = struct.unpack_from("<I", glb, 12)[0]
    j = json.loads(glb[20:20 + n])
    buf = bytearray(glb[28 + n:])
    return j, buf


def _escribir_glb(j: dict, buf: bytearray) -> bytes:
    j["buffers"][0]["byteLength"] = len(buf)
    js = json.dumps(j, separators=(",", ":")).encode("utf-8")
    js += b" " * (-len(js) % 4)
    while len(buf) % 4:
        buf.append(0)
    total = 28 + len(js) + len(buf)
    return (
        struct.pack("<4sIII4s", b"glTF", 2, total, len(js), b"JSON")
        + js
        + struct.pack("<I4s", len(buf), b"BIN\0")
        + bytes(buf)
    )


def _accessor_array(j: dict, buf: bytearray, idx: int) -> np.ndarray:
    a = j["accessors"][idx]
    bv = j["bufferViews"][a["bufferView"]]
    off = bv.get("byteOffset", 0) + a.get("byteOffset", 0)
    ctype = a["componentType"]
    dtype = {5121: "<u1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}[ctype]
    ncomp = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[a["type"]]
    arr = np.frombuffer(buf, dtype=dtype, count=a["count"] * ncomp, offset=off).copy()
    return arr.reshape(-1, ncomp) if ncomp > 1 else arr


def _add_accessor(j: dict, buf: bytearray, arr: np.ndarray) -> int:
    while len(buf) % 4:
        buf.append(0)
    i = len(j["accessors"])
    is_scalar = arr.ndim == 1
    j["accessors"].append({
        "componentType": 5125 if is_scalar else 5126,
        "type": "SCALAR" if is_scalar else "VEC3",
        "bufferView": len(j["bufferViews"]),
        "count": len(arr),
        "min": [int(arr.min())] if is_scalar else arr.min(0).astype(float).tolist(),
        "max": [int(arr.max())] if is_scalar else arr.max(0).astype(float).tolist(),
    })
    j["bufferViews"].append({"buffer": 0, "byteOffset": len(buf), "byteLength": arr.nbytes})
    buf.extend(arr.tobytes())
    return i


def _triangulos_raiz(j: dict, buf: bytearray):
    """Extrae los triángulos (N, 3, 3) de los nodos raíz estáticos del GLB."""
    roots = j["scenes"][j.get("scene", 0)]["nodes"]
    tris = []
    for ni in roots:
        nodo = j["nodes"][ni]
        if "mesh" not in nodo or "extras" in nodo:
            continue
        mi = nodo["mesh"]
        for pr in j["meshes"][mi]["primitives"]:
            pos = _accessor_array(j, buf, pr["attributes"]["POSITION"])
            if "indices" in pr:
                ix = _accessor_array(j, buf, pr["indices"]).reshape(-1, 3)
                tris.append(pos[ix])
            else:
                n3 = (len(pos) // 3) * 3
                tris.append(pos[:n3].reshape(-1, 3, 3))
    return np.concatenate(tris, axis=0) if tris else np.zeros((0, 3, 3), dtype=np.float32)


def _altura_superficie(tris: np.ndarray, x: float, z: float):
    """Intersección vertical (rayo hacia abajo) con los triángulos; devuelve Y máxima o None."""
    if len(tris) == 0:
        return None
    a, b, c = tris[:, 0, :], tris[:, 1, :], tris[:, 2, :]
    u, v = b - a, c - a
    det = u[:, 0] * v[:, 2] - u[:, 2] * v[:, 0]
    ok = np.abs(det) > 1e-8
    if not ok.any():
        return None
    det_ok = det[ok]
    s = ((x - a[ok, 0]) * v[ok, 2] - (z - a[ok, 2]) * v[ok, 0]) / det_ok
    t = ((z - a[ok, 2]) * u[ok, 0] - (x - a[ok, 0]) * u[ok, 2]) / det_ok
    hit = (s >= -1e-4) & (t >= -1e-4) & (s + t <= 1.0001)
    if not hit.any():
        return None
    ys = a[ok, 1][hit] + s[hit] * u[ok, 1][hit] + t[hit] * v[ok, 1][hit]
    return float(ys.max())


def _altura_techo(pts: np.ndarray) -> float:
    """Altura real del techo (percentil 99 para ignorar antenas finas como en el Saxo VTS)."""
    return float(np.percentile(pts[:, 1], 99.0))


def _borde_techo_trasero(pts: np.ndarray, y_techo: float):
    """Devuelve la coordenada Z más trasera del techo (descartando antenas estrechas)."""
    techo = pts[(pts[:, 1] >= y_techo - 0.08) & (np.abs(pts[:, 0]) <= 0.55)]
    if len(techo) < 6:
        techo = pts[pts[:, 1] >= y_techo - 0.12]
    if len(techo) == 0:
        return float(pts[:, 2].mean())
    return float(np.percentile(techo[:, 2], 5))


def clasificar_perfil(tris: np.ndarray) -> str:
    """Clasifica la carrocería en todoterreno, hatchback, motor_central o berlina_cupe."""
    pts = tris.reshape(-1, 3)
    y_techo = _altura_techo(pts)
    z_min, z_max = float(pts[:, 2].min()), float(pts[:, 2].max())
    largo = max(1.0, z_max - z_min)
    if y_techo >= 1.62:
        return "todoterreno"
    if y_techo <= 1.24:
        return "motor_central"
    z_techo = _borde_techo_trasero(pts, y_techo)
    # En hatchbacks y familiares (Delta Evo II, Saxo, 206 RC, V70 R), el techo llega al último 27% del largo.
    if (z_techo - z_min) <= 0.27 * largo:
        return "hatchback"
    return "berlina_cupe"


def _construir_soporte_inclinado(x: float, y_base: float, z_base: float, y_top: float, z_top: float, pendiente: float):
    """Soporte fino inclinado con pie asentado a la pendiente local y abrazadera superior."""
    partes = []
    # 1. Pie inferior inclinado según la pendiente dy/dz del maletero o techo
    pie = tm.creation.box([0.052, 0.018, 0.105])
    ang = float(np.clip(np.arctan(pendiente), -0.45, 0.45))
    R_pie = tm.transformations.rotation_matrix(-ang, [1, 0, 0])
    pie.apply_transform(R_pie)
    pie.apply_translation([x, y_base + 0.002, z_base])
    partes.append(pie)

    # 2. Mástil fino inclinado desde (y_base, z_base) hasta (y_top, z_top)
    dy = max(0.04, y_top - y_base)
    dz = z_top - z_base
    long_mastil = float(np.hypot(dy, dz))
    ang_mastil = float(np.arctan2(dz, dy))
    mastil = tm.creation.box([0.018, long_mastil, 0.068])
    R_m = tm.transformations.rotation_matrix(ang_mastil, [1, 0, 0])
    mastil.apply_transform(R_m)
    mastil.apply_translation([x, (y_base + y_top) / 2, (z_base + z_top) / 2])
    partes.append(mastil)

    # 3. Abrazadera superior bajo la pala
    top = tm.creation.box([0.046, 0.016, 0.095])
    top.apply_translation([x, y_top - 0.008, z_top])
    partes.append(top)
    return partes


def _filtrar_aleron_serie(j: dict, buf: bytearray, roots: list):
    """Separa y omite componentes conexos de alerón trasero de serie para construir `wing_body`.

    Devuelve `(children_limpios, tris_limpios, caras_quitadas)`. Si no encuentra ningún
    componente suelto de alerón trasero, `caras_quitadas == 0`.
    """
    entradas = []  # (ni, mi, prim_idx, pos, ix)
    todos_verts = []
    todas_caras = []
    origen_cara = []  # (entrada_idx, local_face_idx)
    offset_v = 0

    for ni in roots:
        nodo = j["nodes"][ni]
        if "mesh" not in nodo or "extras" in nodo:
            continue
        mi = nodo["mesh"]
        for pi, pr in enumerate(j["meshes"][mi]["primitives"]):
            pos = _accessor_array(j, buf, pr["attributes"]["POSITION"])
            if "indices" in pr:
                ix = _accessor_array(j, buf, pr["indices"]).reshape(-1, 3)
            else:
                n3 = (len(pos) // 3) * 3
                ix = np.arange(n3, dtype=np.uint32).reshape(-1, 3)
            e_idx = len(entradas)
            entradas.append((ni, mi, pi, pos, ix))
            todos_verts.append(pos)
            todas_caras.append(ix.astype(np.int64) + offset_v)
            origen_cara.extend((e_idx, fi) for fi in range(len(ix)))
            offset_v += len(pos)

    if not todos_verts:
        return [], np.zeros((0, 3, 3), dtype=np.float32), 0

    verts = np.vstack(todos_verts)
    caras = np.vstack(todas_caras)
    z_min, z_max = float(verts[:, 2].min()), float(verts[:, 2].max())
    largo = max(1.0, z_max - z_min)

    # Union-Find sobre vértices cuantizados a 2 mm
    q = np.round(verts * 500.0).astype(np.int64)
    _, inv = np.unique(q, axis=0, return_inverse=True)
    n = int(inv.max()) + 1
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    f_q = inv[caras]
    for a, b, c in f_q:
        ra, rb, rc = find(int(a)), find(int(b)), find(int(c))
        if ra != rb:
            parent[rb] = ra
        if ra != rc:
            parent[rc] = ra

    grupos = {}
    for fi, (a, _, _) in enumerate(f_q):
        grupos.setdefault(find(int(a)), []).append(fi)

    # 1. Detectar componentes principales del alerón trasero
    cajas_aleron = []
    quitar_caras = set()
    for fids in grupos.values():
        if len(fids) < 8:
            continue
        pts = verts[caras[fids].ravel()]
        bmin, bmax = pts.min(0), pts.max(0)
        dx, dy, _ = bmax - bmin
        if (bmax[2] < z_min + 0.28 * largo and dx > 0.70 and dy < 0.45
                and bmin[1] > 0.65 and abs((bmin[0] + bmax[0]) / 2) < 0.15):
            cajas_aleron.append((bmin, bmax))
            quitar_caras.update(fids)

    if not cajas_aleron:
        return [], np.zeros((0, 3, 3), dtype=np.float32), 0

    # 2. Detectar posibles soportes laterales sueltos inmediatamente debajo del alerón
    for fids in grupos.values():
        if fids[0] in quitar_caras or len(fids) > 120:
            continue
        pts = verts[caras[fids].ravel()]
        bmin, bmax = pts.min(0), pts.max(0)
        dx, dy, dz = bmax - bmin
        if dy > 0.28 or dx > 0.35 or dz > 0.45:
            continue
        for amin, amax in cajas_aleron:
            if (bmin[0] >= amin[0] - 0.04 and bmax[0] <= amax[0] + 0.04
                    and bmin[2] >= amin[2] - 0.04 and bmax[2] <= amax[2] + 0.04
                    and bmax[1] >= amin[1] - 0.03 and bmin[1] >= amin[1] - 0.22):
                quitar_caras.update(fids)
                break

    # Agrupar caras quitadas por entrada (nodo/primitiva)
    quitadas_por_entrada = {}
    for gfi in quitar_caras:
        e_idx, lfi = origen_cara[gfi]
        quitadas_por_entrada.setdefault(e_idx, set()).add(lfi)

    # Reconstruir children y triángulos limpios (reutilizando mallas intactas)
    children = []
    tris_limpios = []
    por_nodo = {}
    for e_idx, (ni, mi, pi, pos, ix) in enumerate(entradas):
        por_nodo.setdefault(ni, []).append((e_idx, mi, pi, pos, ix))

    for ni, items in por_nodo.items():
        mi = items[0][1]
        if all(e_idx not in quitadas_por_entrada for e_idx, *_ in items):
            children.append(len(j["nodes"]))
            j["nodes"].append({"mesh": mi})
            for _, _, _, pos, ix in items:
                tris_limpios.append(pos[ix])
            continue

        nuevas_prims = []
        for e_idx, _, pi, pos, ix in items:
            qset = quitadas_por_entrada.get(e_idx, set())
            if len(qset) == len(ix):
                continue
            pr_orig = j["meshes"][mi]["primitives"][pi]
            if not qset:
                nuevas_prims.append(pr_orig)
                tris_limpios.append(pos[ix])
            else:
                keep = np.array([i for i in range(len(ix)) if i not in qset], dtype=np.int64)
                ix_nuevo = ix[keep]
                tris_limpios.append(pos[ix_nuevo])
                pr_nuevo = dict(pr_orig)
                pr_nuevo["indices"] = _add_accessor(j, buf, ix_nuevo.ravel().astype("<u4"))
                nuevas_prims.append(pr_nuevo)

        if nuevas_prims:
            nuevo_mi = len(j["meshes"])
            j["meshes"].append({"primitives": nuevas_prims})
            children.append(len(j["nodes"]))
            j["nodes"].append({"mesh": nuevo_mi})

    tris_arr = np.concatenate(tris_limpios, axis=0) if tris_limpios else np.zeros((0, 3, 3), dtype=np.float32)
    return children, tris_arr, len(quitar_caras)


def calcular_aleron_tris(tris: np.ndarray, perfil: str = None):
    """Calcula perfil, puntos de apoyo y parámetros de `[model] wing` desde una matriz de triángulos."""
    if len(tris) == 0:
        return None
    pts = tris.reshape(-1, 3)
    z_min, z_max = float(pts[:, 2].min()), float(pts[:, 2].max())
    largo = max(1.0, z_max - z_min)
    perf = perfil or clasificar_perfil(tris)

    # Zona de apoyo de los pies y desplazamiento hacia atrás de la pala según perfil
    if perf in ("hatchback", "todoterreno"):
        z_techo = _borde_techo_trasero(pts, _altura_techo(pts))
        z_base = z_techo + 0.045  # pies asentados en el borde trasero del techo
        dz_pala = -0.175  # unión muy echada hacia atrás respecto al techo (estilo 206 RC / GT4)
        h_soporte = 0.085 if perf == "hatchback" else 0.075
        factor_ancho = 0.76
    elif perf == "motor_central":
        z_base = z_min + 0.055 * largo
        dz_pala = -0.065
        h_soporte = 0.17
        factor_ancho = 0.84
    else:  # berlina_cupe (estilo Mustang '05)
        z_base = z_min + 0.048 * largo
        dz_pala = -0.055
        h_soporte = 0.165
        factor_ancho = 0.84

    franja = pts[(pts[:, 2] >= z_base - 0.12) & (pts[:, 2] <= z_base + 0.12)]
    ancho_zona = float(franja[:, 0].max() - franja[:, 0].min()) if len(franja) else float(pts[:, 0].max() - pts[:, 0].min())
    ancho = float(np.clip(ancho_zona * factor_ancho, 1.05, 1.58))
    x_pie = ancho * 0.27

    y_izq = _altura_superficie(tris, x_pie, z_base)
    y_der = _altura_superficie(tris, -x_pie, z_base)
    if y_izq is None or y_der is None:
        y_ref = float(np.percentile(franja[:, 1], 90)) if len(franja) else float(pts[:, 1].max() * 0.7)
        y_izq = y_izq if y_izq is not None else y_ref
        y_der = y_der if y_der is not None else y_ref

    y_adel = _altura_superficie(tris, x_pie, z_base + 0.05) or y_izq
    y_atras = _altura_superficie(tris, x_pie, z_base - 0.05) or y_izq
    pendiente = (y_adel - y_atras) / 0.10

    y_base = max(y_izq, y_der)
    y_pala = y_base + h_soporte
    z_pala = z_base + dz_pala
    return dict(
        perfil=perf, x_pie=x_pie, z_base=z_base, y_izq=y_izq, y_der=y_der,
        y_pala=y_pala, z_pala=z_pala, ancho=ancho, pendiente=pendiente,
        linea=f"0 {y_pala:.4f} {z_pala:.4f} {ancho:.3f}",
    )


def calcular_aleron_glb(glb: bytes, perfil: str = None):
    """Calcula perfil, puntos de apoyo y parámetros de `[model] wing` desde el GLB."""
    j, buf = _leer_glb(glb)
    return calcular_aleron_tris(_triangulos_raiz(j, buf), perfil=perfil)


def inyectar_wing_body(glb: bytes, perfil: str = None, quitar_serie: bool = False):
    """Añade la capa `wing_body` con soportes inclinados al GLB y devuelve `(glb_nuevo, info_wing)`.

    Si `quitar_serie=True`, intenta retirar el alerón de serie por componentes conexos; si no
    encuentra un alerón separable, devuelve `(glb, None)` sin modificar el GLB.
    """
    j, buf = _leer_glb(glb)
    roots = j["scenes"][j.get("scene", 0)]["nodes"]
    # Evitar duplicar si ya existe wing_body
    for ni in roots:
        if j["nodes"][ni].get("extras", {}).get("gt3r", {}).get("layer") == "wing_body":
            return glb, calcular_aleron_tris(_triangulos_raiz(j, buf), perfil=perfil)

    if quitar_serie:
        children, tris_base, quitadas = _filtrar_aleron_serie(j, buf, roots)
        if quitadas == 0:
            return glb, None
    else:
        tris_base = _triangulos_raiz(j, buf)
        children = []
        for ni in roots:
            nodo = j["nodes"][ni]
            if "mesh" not in nodo or "extras" in nodo:
                continue
            children.append(len(j["nodes"]))
            j["nodes"].append({"mesh": nodo["mesh"]})

    info = calcular_aleron_tris(tris_base, perfil=perfil)
    if not info:
        return glb, None

    # Material negro satinado para los soportes
    mat_idx = len(j["materials"])
    j["materials"].append({
        "name": "wing_stays_gt4r",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.12, 0.12, 0.13, 1.0],
            "metallicFactor": 0.15,
            "roughnessFactor": 0.52,
        },
    })

    partes = []
    for x, yb in ((-info["x_pie"], info["y_der"]), (info["x_pie"], info["y_izq"])):
        partes.extend(_construir_soporte_inclinado(
            x, yb - 0.012, info["z_base"], info["y_pala"], info["z_pala"], info["pendiente"],
        ))
    malla_soportes = tm.util.concatenate(partes)
    prim = {
        "attributes": {
            "POSITION": _add_accessor(j, buf, malla_soportes.vertices.astype("<f4")),
            "NORMAL": _add_accessor(j, buf, malla_soportes.vertex_normals.astype("<f4")),
        },
        "indices": _add_accessor(j, buf, malla_soportes.faces.flatten().astype("<u4")),
        "material": mat_idx,
        "mode": 4,
    }
    children.append(len(j["nodes"]))
    j["nodes"].append({"mesh": len(j["meshes"])})
    j["meshes"].append({"primitives": [prim]})

    roots.append(len(j["nodes"]))
    j["nodes"].append({
        "name": "wing_body",
        "children": children,
        "extras": {"gt3r": {"layer": "wing_body"}},
    })
    return _escribir_glb(j, buf), info


def detectar_escapes_glb(glb: bytes):
    """Detecta las salidas de escape `[model] exhaust` desde los tubos traseros bajos del GLB.

    En glTF: +Z morro, -Z cola, +X izquierda. Filtra materiales metálicos/base (descartando
    carrocería pintada, bajos `interior*`, cristales y luces) y agrupa por componentes conexos
    pequeños en la zona trasera baja (`z <= z_min + 0.22`, `0.14 <= y <= 0.44`) para localizar
    bocas de escape reales (1, 2 o 4 colas) sin falsos positivos del paragolpes.
    """
    j, buf = _leer_glb(glb)
    roots = j["scenes"][j.get("scene", 0)]["nodes"]
    tris_todos = _triangulos_raiz(j, buf)
    if len(tris_todos) == 0:
        return []
    pts_all = tris_todos.reshape(-1, 3)
    z_min = float(pts_all[:, 2].min())
    x_max = float(np.abs(pts_all[:, 0]).max())

    # Recoger triángulos de materiales no pintados/no interiores en la zona trasera baja
    excluir = ("paint", "pintura_", "tinte_", "interior", "glass", "tulipa", "lamp", "head", "tail", "brake", "gs_")
    verts_tubo, caras_tubo = [], []
    off_v = 0
    for ni in roots:
        nodo = j["nodes"][ni]
        if "mesh" not in nodo or "extras" in nodo:
            continue
        mi = nodo["mesh"]
        for pr in j["meshes"][mi]["primitives"]:
            mat_idx = pr.get("material")
            mat_name = j["materials"][mat_idx].get("name", "").lower() if mat_idx is not None else ""
            if mat_name.startswith(excluir):
                continue
            pos = _accessor_array(j, buf, pr["attributes"]["POSITION"])
            if "indices" in pr:
                ix = _accessor_array(j, buf, pr["indices"]).reshape(-1, 3)
            else:
                n3 = (len(pos) // 3) * 3
                ix = np.arange(n3, dtype=np.uint32).reshape(-1, 3)
            tri = pos[ix]
            # Quedarse solo con triángulos en la zona trasera baja
            en_zona = (tri[:, :, 2].min(1) <= z_min + 0.22) & (tri[:, :, 1].max(1) >= 0.14) & (tri[:, :, 1].min(1) <= 0.44)
            if not en_zona.any():
                continue
            ix_ok = ix[en_zona]
            verts_tubo.append(pos)
            caras_tubo.append(ix_ok.astype(np.int64) + off_v)
            off_v += len(pos)

    if verts_tubo:
        v_t = np.vstack(verts_tubo)
        c_t = np.vstack(caras_tubo)
        # Union-Find a 8 mm para aislar cada cola de escape
        q = np.round(v_t * 125.0).astype(np.int64)
        _, inv = np.unique(q, axis=0, return_inverse=True)
        n = int(inv.max()) + 1
        parent = list(range(n))

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        f_q = inv[c_t]
        for a, b, c in f_q:
            ra, rb, rc = find(int(a)), find(int(b)), find(int(c))
            if ra != rb:
                parent[rb] = ra
            if ra != rc:
                parent[rc] = ra

        grupos = {}
        for fi, (a, _, _) in enumerate(f_q):
            grupos.setdefault(find(int(a)), []).append(fi)

        salidas = []
        for fids in grupos.values():
            if len(fids) < 4:
                continue
            pts = v_t[c_t[fids].ravel()]
            bmin, bmax = pts.min(0), pts.max(0)
            dx, dy, dz = bmax - bmin
            # Una cola de escape (o pareja pegada) es compacta y está bajo el paragolpes
            if 0.03 <= dx <= 0.26 and 0.03 <= dy <= 0.22 and bmax[1] <= 0.46 and bmin[2] <= z_min + 0.16:
                cx = float((bmin[0] + bmax[0]) / 2)
                cy = float((bmin[1] + bmax[1]) / 2)
                cz = float(bmin[2])
                salidas.append((round(cx, 3), round(cy, 3), round(cz, 3)))

        if salidas:
            salidas.sort(key=lambda s: (s[0], s[2]))
            # Deduplicar boca interior/exterior del mismo tubo (< 4 cm en XY)
            unicas = []
            for s in salidas:
                if not any(abs(s[0] - u[0]) < 0.04 and abs(s[1] - u[1]) < 0.04 for u in unicas):
                    unicas.append(s)
            # Limitar a máximo 4 salidas (capacidad de ExhaustFlames en GT4R)
            if len(unicas) <= 4:
                return unicas
            return unicas[:2] + unicas[-2:]

    # Fallback seguro si no se distinguen tubos separados: salida izquierda bajo el paragolpes
    return [(round(x_max * 0.42, 3), 0.28, round(z_min + 0.03, 3))]


def filtrar_escapes_glb(glb: bytes, salidas, tolerancia: float = 0.12):
    """Descarta las salidas de escape que no tocan la carrocería del GLB.

    Las coordenadas nativas de algunos juegos traen restos fuera del coche
    (bajo el suelo o fuera del ancho). Las válidas quedan a pocos centímetros
    de un vértice de la malla, incluidas las laterales; las erróneas, a decenas.
    """
    if not salidas:
        return []
    j, buf = _leer_glb(glb)
    pts = _triangulos_raiz(j, buf).reshape(-1, 3)
    if len(pts) == 0:
        return list(salidas)
    validas = []
    for s in salidas:
        if s[1] > 0 and np.linalg.norm(pts - np.asarray(s, dtype=np.float32), axis=1).min() <= tolerancia:
            validas.append(s)
    return validas


def formatear_exhaust(salidas) -> str:
    return ", ".join(f"{x:.3f} {y:.3f} {z:.3f}" for x, y, z in salidas)
