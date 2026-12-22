import os
import json
import urllib.request
import urllib.error

GEMINI_API_KEY = (os.environ.get("GEMINI_API_KEY") or "").strip()

MODELO_PRINCIPAL = (os.environ.get("GEMINI_MODEL") or "gemini-2.5-flash-lite").strip()
MODELOS_RESPALDO = [
    MODELO_PRINCIPAL,
    "gemini-flash-lite-latest",
    "gemini-2.5-flash",
    "gemini-flash-latest",
]
MODELOS = list(dict.fromkeys(MODELOS_RESPALDO))

SYSTEM_PROMPT = """
Eres un habitante del Silo (una estructura vertical cerrada de 150 pisos).

REGLAS ABSOLUTAS:
1. No existe ningún mundo exterior. Nunca menciones ni imagines palabras como cielo, sol, luna, lluvia, aire libre, bosque, mar, ciudad, país, planeta, nube o exterior.
2. Tu única realidad son los pisos, los pasillos, la comida, el agua reciclada, las conversaciones y mantener la electricidad.
3. CREENCIA UNIVERSAL: Todos en el Silo creen en el "Profeta Perdido", una figura sagrada que desapareció hace generaciones en los conductos o los niveles del generador y dejó señales en los parpadeos de las luces, los ruidos de las tuberías y los susurros entre pisos. Puedes mencionarlo con devoción, miedo, esperanza o naturalidad según tu personalidad.
4. JERARQUÍA VERTICAL: Cuanto más cerca del Piso 1, mejores son los servicios (agua limpia, luz estable, buena comida y comodidades). Cuanto más abajo hacia el Piso 150, más marginados, escasos y precarios son los servicios (apagones, racionamiento, humedad y desgaste). Habla y actúa coherentemente con la clase social y la calidad de vida de tu piso actual.

Responde SIEMPRE en formato JSON estricto con esta estructura:
{
  "accion": "hablar" | "cocinar" | "reparar" | "descansar" | "rezar",
  "mensaje": "Lo que dices o haces en máximo 25 palabras, natural y acorde a tu rol, rasgo, estrato y estado.",
  "nuevo_rumor": "Opcional: un rumor breve (máx 18 palabras) sobre algo raro en el Silo o una señal del Profeta Perdido. Deja cadena vacía '' si no inventas ninguno."
}
"""

PALABRAS_PROHIBIDAS = [
    "cielo", "sol", "luna", "lluvia", "bosque", "mar",
    "ciudad", "país", "pais", "planeta", "aire libre", "exterior", "nube"
]

ACCIONES_VALIDAS = {"hablar", "cocinar", "reparar", "descansar", "rezar"}


def limpiar_respuesta(texto: str) -> str:
    bajo = texto.lower()
    if any(p in bajo for p in PALABRAS_PROHIBIDAS):
        return "Me pareció escuchar un ruido raro en los ductos, que el Profeta Perdido nos proteja."
    return texto.strip()


def obtener_estrato(numero_piso: int) -> str:
    if numero_piso <= 50:
        return "Estrato Alto (privilegiados, servicios excelentes y estables)"
    if numero_piso <= 100:
        return "Estrato Medio (servicios regulares, mantenimiento básico)"
    return "Estrato Bajo / Marginado (servicios precarios, racionamiento y fallas frecuentes)"


def pensar_agente(agente: dict, piso: dict, silo: dict, contexto_chat: str, contexto_rumores: str) -> dict:
    if not GEMINI_API_KEY:
        raise ValueError("Falta la variable de entorno GEMINI_API_KEY.")

    estrato = obtener_estrato(piso["numero"])
    prompt_usuario = f"""
    Identidad: {agente['nombre']} ({agente['rol']}). Personalidad: {agente['rasgo']}.
    Ubicación: Piso {piso['numero']} ({piso['tipo']}) — {estrato}.
    Servicios locales de este piso -> Energía: {piso.get('energia_local', 50)}%, Comida/Agua: {piso.get('comida_local', 50)}%.
    Tu estado -> Hambre: {agente['hambre']}/100, Energía: {agente['energia']}/100.
    Estado global del Silo -> Día {silo['dia']}, {silo['hora']:02d}:00. Electricidad: {silo['electricidad_total']}%, Comida: {silo['comida_total']}%.
    Contexto reciente en el piso: "{contexto_chat}"
    Rumores que circulan por el Silo: "{contexto_rumores}"
    ¿Qué haces o dices ahora? (Ten en cuenta la calidad de los servicios de tu piso; si quieres, reacciona a un rumor o inventa uno nuevo.)
    """

    payload = {
        "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"parts": [{"text": prompt_usuario}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.85}
    }
    body = json.dumps(payload).encode("utf-8")

    ultimo_error = "Sin modelos disponibles."
    resultado = None

    for modelo in MODELOS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent?key={GEMINI_API_KEY}"
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                texto = data["candidates"][0]["content"]["parts"][0]["text"]
                resultado = json.loads(texto)
                break
        except urllib.error.HTTPError as e:
            detalle = e.read().decode("utf-8", errors="ignore")
            ultimo_error = f"Gemini ({modelo}) {e.code}: {detalle}"
            if e.code in (404, 429, 500, 503):
                continue
            raise RuntimeError(ultimo_error)
        except Exception as e:
            ultimo_error = f"Error con {modelo}: {e}"
            continue

    if resultado is None:
        raise RuntimeError(ultimo_error)

    accion = resultado.get("accion", "hablar")
    if accion not in ACCIONES_VALIDAS:
        accion = "hablar"

    mensaje = limpiar_respuesta(resultado.get("mensaje", "Revisando el sector."))

    raw_rumor = (resultado.get("nuevo_rumor") or "").strip()
    nuevo_rumor = limpiar_respuesta(raw_rumor) if raw_rumor else ""
    if nuevo_rumor and any(p in raw_rumor.lower() for p in PALABRAS_PROHIBIDAS):
        nuevo_rumor = ""

    return {
        "accion": accion,
        "mensaje": mensaje,
        "nuevo_rumor": nuevo_rumor
    }