"""Nodos de cada nivel CA06, neumáticos de ficha y poses de piezas móviles."""
import struct

import numpy as np

from enthusia_car import u32


def nivel(data, lod):
    inicio = 16 * lod
    fin = 96 + u32(data, 108)
    nodos = sorted((p + 96, i) for i in range(u32(data, 112) & 65535)
                   if (p := u32(data, 128 + 256*i)))
    elegidos = [(p, i) for p, i in nodos if inicio <= i < inicio + 16]
    if not elegidos or elegidos[0][1] != inicio:
        raise ValueError(f"No existe el LOD {lod}")
    siguiente = next((p for p, i in nodos if i >= inicio + 16), fin)
    return elegidos + [(siguiente, None)]


def ruedas(data):
    p = next(u32(data, j) for j in range(20, 60, 8) if u32(data, j+4) == 488)
    batalla, delante, detras = struct.unpack_from("<3f", data, p+16)
    centros = {}
    for eje, via in enumerate((delante, detras)):
        ancho, perfil, pulgadas = struct.unpack_from("<3f", data, p+60+12*eje)
        radio = ancho*perfil + pulgadas*0.0127
        if not 0.15 < radio < 0.65:
            raise ValueError(f"Radio de neumático no válido: {radio}")
        for lado in range(2):
            # La entrada 414 conserva las traslaciones de 1 y 3 en el disco.
            centros[1 + 2*eje + lado] = ((.5-lado)*via, radio, (1-eje)*batalla)
    return centros


def giro(q):
    """Cuaternión XYZW del juego, para multiplicar vértices fila por la derecha."""
    x, y, z, w = q / np.linalg.norm(q)
    return np.array([[1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)],
                     [2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)],
                     [2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)]])


def movimiento(data, fase):
    """Primera pista del contenedor anidado de carrera: posición y giro."""
    base, size = struct.unpack_from("<II", data, 20)
    if not size or u32(data, base) != 0x1000fc87:
        raise ValueError("Sin animación en esta entrada; prueba su pareja de carrera")
    offset, longitud = next((par for par in struct.iter_unpack(
        "<II", data[base+20:base+12+8*u32(data, base+8)]) if par[1]), (0, 0))
    p = base + offset
    fin = p + longitud
    if not longitud or fin > base+size or u32(data, p) != 0x1100002:
        raise ValueError("Pista de animación no compatible")
    tiempo = fase * struct.unpack_from("<f", data, p+4)[0]
    cantidad = u32(data, p+8)
    p += 20
    pistas = []
    for _ in range(cantidad):
        posicion, rotacion = u32(data, p), u32(data, p+4)
        p += 16
        valores = []
        for n in (posicion, rotacion):
            # El primer contador no empieza alineado, los vectores sí.
            tam = ((p + n*4 + 15) & ~15) - p
            if not n or p + tam + n*16 > fin:
                raise ValueError("Dimensiones de pista no compatibles")
            tiempos = np.frombuffer(data, "<f4", n, p)
            if not np.all(np.diff(tiempos) >= 0):
                raise ValueError("Tiempos de pista desordenados")
            p += tam
            claves = np.frombuffer(data, "<f4", n*4, p).reshape(n, 4)
            p += n*16
            valores.append(np.array([np.interp(tiempo, tiempos, c) for c in claves.T]))
        pistas.append((valores[0][:3], giro(valores[1])))
    if p != fin:
        raise ValueError("Tamaño de pista no compatible")
    return pistas


def poses(data, nodos, fase, auxiliares=False):
    centros = ruedas(data)
    pistas = movimiento(data, fase) if fase is not None else []
    resultado = {}
    animados = 0
    for _, i in nodos[:-1]:
        tipo = i % 16
        if tipo == 15 or (5 <= tipo <= 8 and not auxiliares):
            continue
        if tipo == 0:
            # La carrocería ya está en coordenadas del coche. En 671 el
            # registro aún contiene el pivote de los faros del 449.
            resultado[i] = np.zeros(3), np.eye(3)
            continue
        if 1 <= tipo <= 8:
            resultado[i] = centros[1+(tipo-1) % 4], np.eye(3)
            continue
        matriz = np.frombuffer(data, "<f4", 16, 192+256*i).reshape(4, 4)
        origen = matriz[3, :3]
        resultado[i] = origen, matriz[:3, :3]
        if pistas and 9 <= tipo <= 12:
            if tipo-9 >= len(pistas):
                raise ValueError(f"Falta pista para el nodo {i}")
            resultado[i] = pistas[tipo-9]
            animados += 1
    if pistas and not animados:
        raise ValueError("Este LOD no contiene piezas móviles identificadas")
    return resultado
