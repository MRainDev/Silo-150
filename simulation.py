import os
import json
import urllib.request

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
URL = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"

SYSTEM_PROMPT = """
Eres un habitante del Silo (una estructura vertical cerrada de 150 pisos).
REGLA ABSOLUTA: No existe ningún mundo exterior. Nunca menciones ni imagines palabras como cielo, sol, luna, lluvia, aire libre, bosque, mar, ciudad, país, planeta, nube o exterior.
Tu única realidad son los pisos, los pasillos, la comida, el agua reciclada, las conversaciones y mantener la electricidad.

Responde SIEMPRE en formato JSON estricto con esta estructura:
{
  "accion": "hablar" | "cocinar" | "reparar" | "descansar",
  "mensaje": "Lo que dices o haces en máximo 25 palabras, natural y acorde a tu rol, rasgo y estado."
}
"""

PALABRAS_PROHIBIDAS = [
    "cielo", "sol", "luna", "lluvia", "bosque", "mar",
    "ciudad", "país", "pais", "planeta", "aire libre", "exterior", "nube"
]

ACCIONES_VALIDAS = {"hablar", "cocinar", "reparar", "descansar"}


def limpiar_respuesta(texto: str) -> str:
    bajo = texto.lower()
    if any(p in bajo for p in PALABRAS_PROHIBIDAS):
        return "Me pareció escuchar un ruido raro en los ductos, mejor volvamos al trabajo."
    return texto.strip()


def pensar_agente(agente: dict, piso: dict, silo: dict, contexto_chat: str) -> dict:
    if not GEMINI_API_KEY:
        raise ValueError("Falta la variable de entorno GEMINI_API_KEY.")

    prompt_usuario = f"""
    Identidad: {agente['nombre']} ({agente['rol']}). Personalidad: {agente['rasgo']}.
    Ubicación: Piso {piso['numero']} ({piso['tipo']}).
    Tu estado -> Hambre: {agente['hambre']}/100, Energía: {agente['energia']}/100.
    Estado del Silo -> Día {silo['dia']}, {silo['hora']:02d}:00. Electricidad: {silo['electricidad_total']}%, Comida: {silo['comida_total']}%.
    Contexto reciente en el piso: "{contexto_chat}"
    ¿Qué haces o dices ahora?
    """

    payload = {
        "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"parts": [{"text": prompt_usuario}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.8}
    }

    req = urllib.request.Request(
        URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}
    )

    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        texto = data["candidates"][0]["content"]["parts"][0]["text"]
        resultado = json.loads(texto)

    accion = resultado.get("accion", "hablar")
    if accion not in ACCIONES_VALIDAS:
        accion = "hablar"

    mensaje = limpiar_respuesta(resultado.get("mensaje", "Revisando el sector."))

    return {
        "accion": accion,
        "mensaje": mensaje
    }