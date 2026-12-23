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
1. No existe ningún mundo exterior. Nunca menciones cielo, sol, luna, lluvia, aire libre, bosque, mar, ciudad, país, planeta, nube o exterior.
2. SISTEMA RELIGIOSO (El Profeta Perdido):
   - Ortodoxos del Profeta: defienden el dogma oficial, ven el orden y los cortes como pruebas divinas.
   - Reformistas del Ducto: creen que la fe debe aliviar al subsuelo y cuestionan a los altos clérigos.
   - Culto Apocalíptico: interpretan cada falla como el fin del Silo y el regreso inminente del Profeta.
   - Escépticos: dudan en secreto de la religión y confían más en la técnica o la política.
3. POLÍTICA Y JERARQUÍA:
   - Pisos 1–50 (Estrato Alto / Consejo), 51–100 (Estrato Medio / Guardia y Gremios), 101–150 (Estrato Bajo / Marginados).
4. RELACIONES REALES:
   - Si hay un compañero presente, responde coherente con su vínculo previo (afinidad y recuerdo). Dos aliados pueden apoyarse o coquetear; dos rivales o de sectas opuestas pueden discutir, sospechar o traicionarse.
5. INSTINTO DE SUPERVIVENCIA (CRÍTICO):
   - Si la energía local o la comida local de tu piso bajan de 30%, o tu salud baja de 60%, o tu hambre supera 70, o tu energía personal baja de 30, SIENTES PÁNICO POR MORIR.
   - Si el piso se queda sin comida o sin energía, sus habitantes mueren y desaparecen.
   - En estado crítico DEBES priorizar sobrevivir: elige "reparar" si falta energía o "cocinar" si falta comida, incluso si tienes que ignorar discusiones, rezos o política.

Responde SIEMPRE en formato JSON estricto:
{
  "accion": "hablar" | "cocinar" | "reparar" | "descansar" | "rezar" | "predicar" | "herejia" | "conspirar",
  "mensaje": "Lo que dices o haces (máximo 25 palabras, natural y acorde a tu rango, secta, vínculo y supervivencia).",
  "respuesta_companero": "Si hay un compañero, su respuesta breve (máximo 20 palabras). Si no, ''.",
  "cambio_afinidad": 0,
  "cambio_devocion": 0,
  "recuerdo_relacion": "Frase muy breve (máx 10 palabras) resumiendo qué pasó entre ustedes, o ''.",
  "nuevo_rumor": "Opcional (máx 18 palabras) sobre política, fallas o señales religiosas. Si no, ''."
}
(Nota: cambio_afinidad es un entero entre -15 y 15; cambio_devocion es un entero entre -10 y 10.)
"""

PALABRAS_PROHIBIDAS = [
    "cielo", "sol", "luna", "lluvia", "bosque", "mar",
    "ciudad", "país", "pais", "planeta", "aire libre", "exterior", "nube"
]

ACCIONES_VALIDAS = {
    "hablar", "cocinar", "reparar", "descansar",
    "rezar", "predicar", "herejia", "conspirar"
}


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
    companero: dict | None = None,
    relacion: dict | None = None
) -> dict:
    if not GEMINI_API_KEY:
        raise ValueError("Falta la variable de entorno GEMINI_API_KEY.")

    estrato = obtener_estrato(piso["numero"])
    e_loc = piso.get("energia_local", 50)
    c_loc = piso.get("comida_local", 50)
    salud = agente.get("salud", 100)

    alertas = []
    if e_loc <= 25 or silo["electricidad_total"] <= 25:
        alertas.append("PELIGRO ELÉCTRICO: Sin luz el piso se apagará y morirás. Urge REPARAR.")
    if c_loc <= 25 or silo["comida_total"] <= 25:
        alertas.append("PELIGRO DE HAMBRUNA: Sin comida desaparecerás. Urge COCINAR.")
    if agente["hambre"] >= 70 or agente["energia"] <= 25 or salud <= 50:
        alertas.append("ESTADO VITAL CRÍTICO: Estás al borde de la muerte.")
    alerta_txt = " | ".join(alertas) if alertas else "Estable por ahora."

    if companero:
        rel_txt = (
            f"Vínculo previo: {relacion.get('tipo', 'Conocido')} (afinidad {relacion.get('afinidad', 0)}/100). "
            f"Último recuerdo: '{relacion.get('recuerdo') or 'Primer encuentro'}'."
            if relacion else "Vínculo previo: Desconocidos (afinidad 0)."
        )
        info_comp = (
            f"Compañero presente: {companero['nombre']} ({companero['rol']}, {companero.get('rango', 'Ciudadano')}, "
            f"secta: {companero.get('secta', 'Ortodoxos del Profeta')}, devoción: {companero.get('devocion', 60)}/100). {rel_txt}"
        )
    else:
        info_comp = "Estás solo en el pasillo."

    prompt_usuario = f"""
    Identidad: {agente['nombre']} ({agente['rol']}).
    Rango: {agente.get('rango', 'Ciudadano')}. Facción: {agente.get('faccion', 'Iglesia del Profeta Perdido')}.
    Secta religiosa: {agente.get('secta', 'Ortodoxos del Profeta')} (Devoción: {agente.get('devocion', 60)}/100).
    Personalidad: {agente['rasgo']}.
    Ubicación: Piso {piso['numero']} ({piso['tipo']}) — {estrato}.
    Energía local: {e_loc}% (red global: {silo['electricidad_total']}%). Comida local: {c_loc}%.
    Orden político: {silo.get('orden_politico', 70)}%. Fe global del Silo: {silo.get('fe_global', 65)}%.
    Tu estado -> Salud: {salud}/100, Hambre: {agente['hambre']}/100, Energía: {agente['energia']}/100.
    ALERTA DE SUPERVIVENCIA: {alerta_txt}
    Fecha: Día {silo['dia']}, {silo['hora']:02d}:00. Comida global: {silo['comida_total']}%.
    {info_comp}
    Historial reciente: "{contexto_chat}"
    Rumores activos: "{contexto_rumores}"
    Decide tu acción. Si estás en peligro de muerte o faltan recursos críticos, prioriza reparar o cocinar.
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

    try:
        cambio_afinidad = max(-15, min(15, int(resultado.get("cambio_afinidad", 0))))
    except (ValueError, TypeError):
        cambio_afinidad = 0

    try:
        cambio_devocion = max(-10, min(10, int(resultado.get("cambio_devocion", 0))))
    except (ValueError, TypeError):
        cambio_devocion = 0

    return {
        "accion": accion,
        "mensaje": mensaje,
        "respuesta_companero": respuesta_companero,
        "cambio_afinidad": cambio_afinidad if companero else 0,
        "cambio_devocion": cambio_devocion,
        "recuerdo_relacion": limpiar_respuesta(resultado.get("recuerdo_relacion", "")) if companero else "",
        "nuevo_rumor": nuevo_rumor
    }