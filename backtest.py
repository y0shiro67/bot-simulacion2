"""Prueba histórica con mercados ya resueltos: ¿el bot le habría ganado al mercado?
Se rehace cada 7 días con mercados nuevos."""
import json
import math
import random
import time

import bot

DIA = 86_400_000


def muestras():
    """(momento, resuelto, probabilidad, sentimiento, resultado), de varios meses."""
    datos, vistos = [], set()
    for atras in (240, 180, 120, 60):  # días hacia atrás
        mercados = bot.pedir("search-markets", term="", filter="resolved",
                             contractType="BINARY", sort="newest", limit=1000,
                             beforeTime=int(time.time() * 1000) - atras * DIA)
        tomados = 0
        for m in mercados:
            t = m["createdTime"] + 3 * DIA  # momento fijo: no usa nada posterior
            if (m["id"] in vistos or m.get("resolution") not in ("YES", "NO")
                    or m.get("uniqueBettorCount", 0) < bot.MIN_APOSTADORES
                    or m.get("closeTime", 0) <= t):
                continue
            a = bot.apuestas_hasta(m["id"], t)
            if not a or not 0.08 < a[0]["probAfter"] < 0.92:
                continue
            vistos.add(m["id"])
            datos.append((t, m.get("resolutionTime", m["closeTime"]), a[0]["probAfter"],
                          bot.sentimiento(a, t), int(m["resolution"] == "YES")))
            tomados += 1
            if tomados == 100:
                break
    return sorted(datos)


def ajustar(datos, pasos=3000, ritmo=0.1):
    m = {"a": 0.0, "b": 1.0, "c": 0.0}
    for _ in range(pasos):
        g = dict.fromkeys(m, 0.0)
        for p, s, y in datos:
            err = bot.estimar(p, s, m) - y
            g["a"] += err
            g["b"] += err * math.log(p / (1 - p))
            g["c"] += err * s
        for k in m:
            m[k] -= ritmo * g[k] / len(datos)
    return m


def evaluar(datos):
    """3 pruebas hacia adelante: cada una aprende solo de lo ya resuelto en ese momento."""
    n = len(datos)
    difs, errores, mejores, bloques = [], [], 0, 0
    ganancia, apuestas, ganadas = 0.0, 0, 0
    for i in (1, 2, 3):
        bloque = datos[n * i // 4: n * (i + 1) // 4]
        pasado = [d[2:] for d in datos if d[1] < bloque[0][0]]
        if len(pasado) < 40:
            continue
        modelo, del_bloque = ajustar(pasado), []
        for _, _, p, s, y in bloque:
            q = bot.estimar(p, s, modelo)
            del_bloque.append((q - y) ** 2 - (p - y) ** 2)
            errores.append((p - y) ** 2)
            if abs(q - p) < bot.VENTAJA_MINIMA:
                continue
            precio, prob, acierto = (p, q, y) if q > p else (1 - p, 1 - q, 1 - y)
            precio += bot.COSTO
            monto = bot.monto_apuesta(prob, precio, bot.CAPITAL)
            if monto >= 1:
                ganancia += monto / precio * acierto - monto
                apuestas += 1
                ganadas += acierto
        difs += del_bloque
        bloques += 1
        mejores += sum(del_bloque) < 0
    if not bloques:
        return None
    k = len(difs)
    # remuestreo (95 %): ¿la diferencia puede ser pura suerte?
    medias = sorted(sum(random.choices(difs, k=k)) / k for _ in range(2000))
    if medias[1949] < 0:
        veredicto = "En estas pruebas el bot le ganó al mercado (no garantiza el futuro)."
    elif medias[50] > 0:
        veredicto = "En estas pruebas el bot fue peor que el mercado."
    else:
        veredicto = "No hay evidencia de que el bot le gane al mercado."
    err = sum(errores) / k
    return "\n".join([
        f"**{veredicto}**", "",
        f"- Mercados probados: {k} en {bloques} periodos; el bot fue mejor en {mejores}",
        f"- Error del bot: {err + sum(difs) / k:.3f} · del mercado: {err:.3f} (menor es mejor)",
        f"- Apuestas: {apuestas}, ganadas: {ganadas}, resultado: {ganancia:+.2f}",
        "- Incluye 1 punto de costo por mover el precio."])


def main():
    if time.time() - bot.cargar_modelo().get("fecha", 0) < 7 * 86_400:
        return  # el modelo tiene menos de una semana
    datos = muestras()
    texto = evaluar(datos) if len(datos) >= 80 else None
    if texto is None:
        texto = f"Con {len(datos)} mercados útiles no alcanza para probar nada."
    else:
        modelo = ajustar([d[2:] for d in datos])  # con todo, para usar desde hoy
        modelo["fecha"] = time.time()
        with open("modelo.json", "w") as f:
            json.dump(modelo, f)
    with open("backtest.md", "w", encoding="utf-8") as f:
        f.write(f"# Prueba histórica ({time.strftime('%d/%m/%Y')})\n\n{texto}\n")
    print(texto)


if __name__ == "__main__":
    main()
