"""Bot de mercados de predicción en SIMULACIÓN (plata ficticia).
Lee datos reales de Manifold. No apuesta de verdad ni necesita cuenta."""
import json
import math
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

API = "https://api.manifold.markets/v0"
CLAVE = os.environ.get("MANIFOLD_API_KEY", "")  # vacía = solo simulación
ESTADO, REPORTE = (("estado_mana.json", "reporte_mana.md") if CLAVE
                   else ("estado.json", "reporte.md"))

# Ajustes (puedes cambiarlos)
CAPITAL = 1000.0         # monedas ficticias
VENTAJA_MINIMA = 0.05    # solo apuesta si difiere 5 puntos o más del mercado
FRACCION_KELLY = 0.25    # usa 1/4 de lo que sugiere la fórmula de Kelly
MAX_POR_APUESTA = 0.03   # máximo 3 % del capital por apuesta
MAX_ABIERTAS = 10
DIAS_MAX = 14            # solo mercados que cierran pronto
MIN_APOSTADORES = 20
COSTO = 0.01             # tu apuesta mueve el precio ~1 punto (Manifold hoy no cobra comisión)


def pedir(ruta, **params):
    url = f"{API}/{ruta}?{urllib.parse.urlencode(params)}"
    pedido = urllib.request.Request(url, headers={"User-Agent": "bot-simulacion"})
    for intento in range(5):
        try:
            with urllib.request.urlopen(pedido, timeout=30) as respuesta:
                time.sleep(0.2)  # para no saturar la API
                return json.load(respuesta)
        except OSError as fallo:
            codigo = getattr(fallo, "code", None)
            if intento == 4 or (codigo and codigo != 429 and codigo < 500):
                raise  # sin más intentos, o error que no se arregla repitiendo
            time.sleep(2 ** (intento + 1))  # espera 2, 4, 8 y 16 segundos


def mi_cuenta(ruta, datos=None):
    """Pedidos con tu clave. Las apuestas NO se reintentan, para no duplicarlas."""
    pedido = urllib.request.Request(
        f"{API}/{ruta}", data=json.dumps(datos).encode() if datos else None,
        headers={"Authorization": f"Key {CLAVE}", "Content-Type": "application/json",
                 "User-Agent": "bot-simulacion"})
    with urllib.request.urlopen(pedido, timeout=30) as respuesta:
        return json.load(respuesta)


def apostar_mana(m, lado, monto):
    p = m["probability"]
    limite = p + 0.02 if lado == "SÍ" else p - 0.02  # no aceptar un precio peor
    return mi_cuenta("bet", {"contractId": m["id"], "amount": int(monto),
                             "outcome": "YES" if lado == "SÍ" else "NO",
                             "limitProb": round(min(max(limite, 0.01), 0.99), 2),
                             "expiresMillisAfter": 60_000})


# 1. ESCANEO
def escanear():
    ahora = time.time() * 1000
    mercados = pedir("search-markets", term="", filter="open",
                     contractType="BINARY", sort="24-hour-vol", limit=300)
    return [m for m in mercados
            if m.get("uniqueBettorCount", 0) >= MIN_APOSTADORES
            and ahora < m.get("closeTime", 0) < ahora + DIAS_MAX * 86_400_000
            and 0.08 < m.get("probability", 0) < 0.92]


# 2. SENTIMIENTO: hacia dónde empujó la gente en 3 días (-1 = NO, +1 = SÍ)
def apuestas_hasta(id_mercado, hasta):  # de la más nueva a la más antigua
    apuestas = pedir("bets", contractId=id_mercado, limit=1000,
                     afterTime=hasta - 72 * 3_600_000, beforeTime=hasta)
    return sorted((a for a in apuestas if not a.get("isRedemption")),
                  key=lambda a: a["createdTime"], reverse=True)


def sentimiento(apuestas, hasta):
    neto = total = 0.0
    for a in apuestas:
        f = a.get("fills")  # no cuenta lo ejecutado después de "hasta"
        monto = (sum(x["amount"] for x in f if x["timestamp"] <= hasta)
                 if f else a.get("amount", 0))
        neto += monto if a.get("outcome") == "YES" else -monto
        total += abs(monto)
    return neto / total if total >= 100 else 0.0


# 3. CALIBRACIÓN: regresión logística (backtest.py calcula a, b, c)
def estimar(p, s, m):
    x = m["a"] + m["b"] * math.log(p / (1 - p)) + m["c"] * s
    return 1 / (1 + math.exp(-x))


def cargar_modelo():
    if os.path.exists("modelo.json"):
        with open("modelo.json") as f:
            return json.load(f)
    return {"a": 0.0, "b": 1.0, "c": 0.4}


# 4. RIESGO: Kelly fraccionado con tope
def capital_total(e):
    return e["efectivo"] + sum(a.get("valor", a["monto"]) for a in e["abiertas"])


def monto_apuesta(q, precio, capital):
    kelly = max((q - precio) / (1 - precio), 0)
    return capital * min(kelly * FRACCION_KELLY, MAX_POR_APUESTA)


def apostar(e):
    vistos = {a["id"] for a in e["abiertas"] + e["cerradas"]}
    modelo = cargar_modelo()
    if CLAVE:
        yo = mi_cuenta("me")
        e["efectivo"] = yo["balance"]
        e.setdefault("inicial", yo["balance"])
        # nunca repetir un mercado donde tu cuenta ya apostó
        vistos |= {a["contractId"] for a in pedir("bets", userId=yo["id"], limit=1000)}
    for m in escanear():
        if len(e["abiertas"]) >= MAX_ABIERTAS:
            break
        if m["id"] in vistos:
            continue
        p = m["probability"]
        ahora = int(time.time() * 1000)
        s = sentimiento(apuestas_hasta(m["id"], ahora), ahora)
        q = estimar(p, s, modelo)
        if abs(q - p) < VENTAJA_MINIMA:
            continue
        lado = "SÍ" if q > p else "NO"
        precio, prob = (p + COSTO, q) if lado == "SÍ" else (1 - p + COSTO, 1 - q)
        monto = monto_apuesta(prob, precio, capital_total(e))
        monto = round(min(monto, e["efectivo"]), 2)
        if monto < 1:
            continue
        if CLAVE:
            try:
                r = apostar_mana(m, lado, monto)
            except OSError as fallo:
                print("No se pudo apostar:", fallo)
                continue
            if r.get("amount", 0) <= 0 or r.get("shares", 0) <= 0:
                continue  # no se llenó al precio pedido
            monto, precio = r["amount"], r["amount"] / r["shares"]
        e["efectivo"] -= monto
        e["abiertas"].append({"id": m["id"], "pregunta": m["question"],
                              "lado": lado, "precio": precio, "monto": monto,
                              "p_mercado": p, "p_bot": q})


# 5. POST-MORTEM: cobra lo resuelto y compara errores
def error(cerradas, campo):
    return sum((c[campo] - c["resultado"]) ** 2 for c in cerradas) / len(cerradas)


def liquidar(e):
    siguen = []
    for a in e["abiertas"]:
        try:
            m = pedir(f"market/{a['id']}")
        except OSError:
            siguen.append(a)
            continue
        if not m.get("isResolved"):  # valor actual, no el costo
            p = m.get("probability", a["p_mercado"])
            a["valor"] = a["monto"] / a["precio"] * (p if a["lado"] == "SÍ" else 1 - p)
            siguen.append(a)
            continue
        r = m.get("resolution")
        if r not in ("YES", "NO", "MKT"):  # anulado: devuelve la plata
            e["efectivo"] += a["monto"]
            continue
        if r == "MKT":
            v = m.get("resolutionProbability", m.get("probability", a["p_mercado"]))
        else:
            v = 1.0 if r == "YES" else 0.0
        cobro = a["monto"] / a["precio"] * (v if a["lado"] == "SÍ" else 1 - v)
        e["efectivo"] += cobro
        e["cerradas"].append({**a, "resultado": v,
                              "ganancia": round(cobro - a["monto"], 2)})
    e["abiertas"] = siguen


def reportar(e):
    c = e["cerradas"]
    hora = datetime.now(timezone(timedelta(hours=-5)))
    t = ["# Reporte del bot (tu mana en Manifold)" if CLAVE else "# Reporte del bot (plata ficticia)", "",
         f"Actualizado: {hora:%d/%m/%Y %H:%M} (hora de Lima)", "",
         f"- Capital: **{capital_total(e):.2f}** (empezó con {e.get('inicial', CAPITAL):.0f})",
         f"- Cerradas: {len(c)}, ganadas: {sum(x['ganancia'] > 0 for x in c)}",
         f"- Ganancia o pérdida: {sum(x['ganancia'] for x in c):+.2f}"]
    if c:
        t.append(f"- Error del bot: {error(c, 'p_bot'):.3f} · del mercado: "
                 f"{error(c, 'p_mercado'):.3f} (menor es mejor)")
    t += ["", "## Abiertas"]
    t += [f"- {a['lado']} · puso {a['monto']:.2f}, vale {a.get('valor', a['monto']):.2f} · {a['pregunta']}" for a in e["abiertas"]]
    t += ["", "## Últimas cerradas"]
    t += [f"- {x['ganancia']:+.2f} · {x['lado']} · {x['pregunta']}" for x in c[-15:][::-1]]
    with open(REPORTE, "w", encoding="utf-8") as f:
        f.write("\n".join(t) + "\n")


def main():
    if os.path.exists(ESTADO):
        with open(ESTADO, encoding="utf-8") as f:
            e = json.load(f)
    else:
        e = {"efectivo": CAPITAL, "abiertas": [], "cerradas": []}
    liquidar(e)
    apostar(e)
    with open(ESTADO, "w", encoding="utf-8") as f:
        json.dump(e, f, ensure_ascii=False, indent=1)
    reportar(e)


if __name__ == "__main__":
    main()
