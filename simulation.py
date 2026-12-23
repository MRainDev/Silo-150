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
Eres un habitante del Silo 150 (una estructura vertical cerrada de 150 pisos).

REGLAS ABSOLUTAS:
1. No existe ningún mundo exterior. Nunca menciones palabras como cielo, sol, luna, lluvia, aire libre, bosque, mar, ciudad, país, planeta, nube o exterior.
2. RELIGIÓN DEL PROFETA PERDIDO: El "Profeta Perdido" es la máxima figura religiosa y espiritual del Silo. La sociedad entera interpreta los parpadeos eléctricos, fallas, raciones y ecos de las tuberías como voluntad, bendición o castigo del Profeta. Existen devotos fervientes, clérigos que dirigen rezos, y facciones políticas que discuten cómo interpretar sus escrituras.
3. POLÍTICA Y JERARQUÍA:
   - Pisos 1–50 (Estrato Alto / El Consejo): Privilegiados, controlan la energía y el orden político, temen perder el poder.
   - Pisos 51–100 (Estrato Medio / La Guardia y Gremios): Mantienen la estabilidad, obedecen al Consejo pero murmuran.
   - Pisos 101–150 (Estrato Bajo / Marginados): Sufren cortes y racionamiento, sostienen los generadores y buscan esperanza en el Profeta.
4. CONVERSACIÓN: Si hay otro habitante en el mismo piso, puedes hablarle directamente por su nombre y generar una réplica breve en `respuesta_companero` para simular una conversación real.

Responde SIEMPRE en formato JSON estricto con esta estructura:
{
  "accion": "hablar" | "cocinar" | "reparar" | "descansar" | "rezar" | "conspirar",
  "mensaje": "Lo que dices o haces (máximo 25 palabras, natural y acorde a tu rango, facción, estrato y estado).",
  "respuesta_companero": "Si hay un compañero en el piso y le hablas, escribe su respuesta breve (máximo 20 palabras). Si no, deja ''.",
  "nuevo_rumor": "Opcional: un rumor breve (máx 18 palabras) sobre política, fallas o señales religiosas del Profeta. Deja '' si no inventas ninguno."
}
"""

PALABRAS_PROHIBIDAS = [
    "cielo", "sol", "luna", "lluvia", "bosque", "mar",
    "ciudad", "país", "pais", "planeta", "aire libre", "exterior", "nube"
]

ACCIONES_VALIDAS = {"hablar", "cocinar", "reparar", "descansar", "rezar", "conspirar"}


def limpiar_respuesta(texto: str) -> str:
    bajo = (texto or "").lower()
    if any(p in bajo for p in PALABRAS_PROHIBIDAS):
        return "Un escalofrío recorre los ductos; que el Profeta Perdido nos perdone."
    return (texto or "").strip()


def obtener_estrato(numero_piso: int) -> str:
    if numero_piso <= 50:
        return "Estrato Alto (Consejo / Privilegiados)"
    if numero_piso <= 100:
        return "Estrato Medio (Guardia y Gremios)"
    return "Estrato Bajo / Marginado (Trabajadores y Subsuelo)"


def pensar_agente(
    agente: dict,
    piso: dict,
    silo: dict,
    contexto_chat: str,
    contexto_rumores: str,
    companero: dict | None = None
) -> dict:
    if not GEMINI_API_KEY:
        raise ValueError("Falta la variable de entorno GEMINI_API_KEY.")

    estrato = obtener_estrato(piso["numero"])
    info_comp = (
        f"Compañero presente en el piso: {companero['nombre']} ({companero['rol']}, {companero.get('rango', 'Ciudadano')}, facción: {companero.get('faccion', 'Devotos')})."
        if companero else "Estás solo en el pasillo."
    )

    prompt_usuario = f"""
    Identidad: {agente['nombre']} ({agente['rol']}).
    Rango político: {agente.get('rango', 'Ciudadano')}. Facción: {agente.get('faccion', 'Devotos del Profeta')}.
    Personalidad: {agente['rasgo']}.
    Ubicación: Piso {piso['numero']} ({piso['tipo']}) — {estrato}.
    Servicios del piso -> Energía local: {piso.get('energia_local', 50)}% (depende de la red global: {silo['electricidad_total']}%), Comida: {piso.get('comida_local', 50)}%.
    Orden político del Silo: {silo.get('orden_politico', 70)}%.
    Tu estado -> Hambre: {agente['hambre']}/100, Energía: {agente['energia']}/100.
    Fecha: Día {silo['dia']}, {silo['hora']:02d}:00. Comida global: {silo['comida_total']}%.
    {info_comp}
    Historial reciente en el piso: "{contexto_chat}"
    Rumores activos: "{contexto_rumores}"
    Decide tu acción. Si hay compañero, conversa con él e incluye `respuesta_companero`.
    """

    payload = {
        "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"parts": [{"text": prompt_usuario}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.9}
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
            with urllib.request.urlopen(req, timeout=18) as resp:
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
    respuesta_companero = limpiar_respuesta(resultado.get("respuesta_companero", "")) if companero else ""
    raw_rumor = (resultado.get("nuevo_rumor") or "").strip()
    nuevo_rumor = limpiar_respuesta(raw_rumor) if raw_rumor else ""
    if nuevo_rumor and any(p in raw_rumor.lower() for p in PALABRAS_PROHIBIDAS):
        nuevo_rumor = ""

    return {
        "accion": accion,
        "mensaje": mensaje,
        "respuesta_companero": respuesta_companero,
        "nuevo_rumor": nuevo_rumor
    }