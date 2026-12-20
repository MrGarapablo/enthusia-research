"""Suspensión de serie de GT4 PAL, sin lastre ni ajustes del usuario."""

from math import pi, sqrt


def masas_por_rueda(su, kg, reparto):
    """Masas suspendidas de una rueda de cada eje para un turismo de cuatro ruedas."""
    suspendida = kg - (su[0x64] + su[0x65]) / 2
    if suspendida <= 0 or not 0 < reparto < 100:
        raise ValueError(f"Masa suspendida o reparto no válidos: {suspendida}, {reparto}")
    return [suspendida * pct / 200 for pct in (reparto, 100 - reparto)]


def muelle_serie(su, eje):
    i = 0x34 + 3 * eje
    return min(su[i + 1], max(su[i], su[i + 2]))


def escalar_amortiguadores(su, factores):
    """Escala los límites de fuerza, nunca el índice de ajuste que los sigue."""
    for eje, factor in enumerate(factores):
        for inicio in (0x49, 0x4C, 0x50, 0x53):
            i = inicio + 14 * eje
            for j in (i, i + 1):
                if su[j]:
                    su[j] = min(255, max(1, round(su[j] * factor)))


def ajuste(su, inicio, limites, selector):
    pasos = su[inicio]
    bajo, alto = su[limites:limites + 2]
    if pasos < 2:
        return bajo
    indice = min(pasos, max(1, su[selector]))
    return bajo + int((alto - bajo) * (indice - 1) / (pasos - 1))


def diagnostico(su, kg, reparto):
    """Modelo lineal de un cuarto de coche; no incluye flexión del neumático."""
    resultado = []
    for eje, masa in enumerate(masas_por_rueda(su, kg, reparto)):
        relacion = su[0x3A + eje] / 100
        k = muelle_serie(su, eje) * 980 * relacion
        if k <= 0:
            raise ValueError("Muelle o relación de movimiento nulos")
        barra = 0x66 + 4 * eje
        datos = {"masa_suspendida_kg": masa, "relacion": relacion, "k_n_m": k,
                 "frecuencia_hz": sqrt(k / masa) / (2 * pi), "hundimiento_mm": masa * 9800 / k,
                 "barra": ajuste(su, barra, barra + 1, barra + 3)}
        for fase, nombre in enumerate(("compresion", "extension")):
            base = 0x48 + 14 * eje + 7 * fase
            # car_spec.cpp reutiliza los selectores de compresión para la extensión delantera.
            selector = base if eje else 0x48
            puntos = []
            for i in range(2):
                velocidad = su[0x40 + eje + 4 * fase + 2 * i] / (100 * relacion)
                fuerza = ajuste(su, base, base + 1 + 3 * i, selector + 3 + 3 * i) * 49
                puntos.append([velocidad, fuerza])
            datos[nombre + "_m_s_n"] = puntos
        resultado.append(datos)
    return resultado
