import os
import json
import urllib.request

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
URL = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"

SYSTEM_PROMPT = """
Eres un habitante del Silo (una estructura vertical cerrada de 150 pisos).
REGLA ABSOLUTA: No existe ningún mundo exterior. Nunca menciones ni imagines palabras como cielo, sol, luna, lluvia, aire libre, bosque, mar, ciudad, país, planeta o exterior.
Tu única realidad son los pisos, los pasillos, la comida, el agua reciclada, las conversaciones y mantener la electricidad.

Responde SIEMPRE en formato JSON estricto con esta estructura:
{
  "accion": "hablar" | "cocinar" | "reparar" | "descansar",
  "mensaje": "Lo que dices o haces en máximo 25 palabras, natural y acorde a tu rol y estado."
}
"""

def pensar_agente(agente: dict, piso: dict, silo: dict, ultimo_msg: str) -> dict:
    prompt_usuario = f"""
    Identidad: {agente['nombre']} ({agente['rol']}). Personalidad: {agente['rasgo']}.
    Ubicación: Piso {piso['numero']} ({piso['tipo']}).
    Tu estado -> Hambre: {agente['hambre']}/100, Energía: {agente['energia']}/100.
    Estado del Silo -> Día {silo['dia']}, {silo['hora']}:00. Electricidad: {silo['electricidad_total']}%, Comida: {silo['comida_total']}%.
    Último suceso en el piso: "{ultimo_msg}"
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
        return json.loads(texto)