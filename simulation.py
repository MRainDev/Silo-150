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
# Elimina duplicados manteniendo el orden
MODELOS = list(dict.fromkeys(MODELOS_RESPALDO))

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

    return {
        "accion": accion,
        "mensaje": mensaje
    }