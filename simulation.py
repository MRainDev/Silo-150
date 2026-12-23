import os
import json
import random
import urllib.request
import urllib.error

GEMINI_API_KEY = (os.environ.get("GEMINI_API_KEY") or "").strip()

MODELO_PRINCIPAL = (os.environ.get("GEMINI_MODEL") or "gemini-2.5-flash-lite").strip()
# Solo 2 modelos para evitar esperas en cascada
MODELOS = list(dict.fromkeys([MODELO_PRINCIPAL, "gemini-2.5-flash"]))

SYSTEM_PROMPT = """Habitas el Silo 150 (150 pisos cerrados, sin exterior).
Prohibido: cielo, sol, luna, lluvia, aire libre, bosque, mar, ciudad, país, planeta, nube, exterior.
Sectas (Profeta Perdido): Ortodoxos (dogma/orden), Reformistas (ayuda al subsuelo), Culto Apocalíptico (fin cercano), Escépticos (dudan).
Estratos: P1-50 Alto/Consejo, P51-100 Medio/Guardia, P101-150 Bajo/Marginados.
Relaciones: actúa según afinidad y recuerdo con tu compañero.
Supervivencia: si energía o comida local <30%, salud <60% o hambre >70, prioriza "reparar" o "cocinar".

Responde SOLO JSON válido:
{"accion":"hablar|cocinar|reparar|descansar|rezar|predicar|herejia|conspirar","mensaje":"máx 22 palabras","respuesta_companero":"máx 18 palabras o ''","cambio_afinidad":0,"cambio_devocion":0,"recuerdo_relacion":"máx 8 palabras o ''","nuevo_rumor":"máx 15 palabras o ''"}
(cambio_afinidad: -15..15, cambio_devocion: -10..10)"""

PALABRAS_PROHIBIDAS = (
    "cielo", "sol", "luna", "lluvia", "bosque", "mar",
    "ciudad", "país", "pais", "planeta", "aire libre", "exterior", "nube"
)

ACCIONES_VALIDAS = {
    "hablar", "cocinar", "reparar", "descansar",
    "rezar", "predicar", "herejia", "conspirar"
}


def limpiar_respuesta(texto: str) -> str:
    bajo = (texto or "").lower()
    if any(p in bajo for p in PALABRAS_PROHIBIDAS):
        return "Un escalofrío recorre los ductos; que el Profeta nos perdone."
    return (texto or "").strip()


def obtener_estrato(numero_piso: int) -> str:
    if numero_piso <= 50:
        return "Alto"
    if numero_piso <= 100:
        return "Medio"
    return "Bajo"


def _decision_rapida(agente: dict, piso: dict, silo: dict, companero: dict | None) -> dict | None:
    """Resuelve situaciones obvias de supervivencia sin gastar cuota de Gemini."""
    e_loc = piso.get("energia_local", 50)
    c_loc = piso.get("comida_local", 50)
    salud = agente.get("salud", 100)
    hambre = agente.get("hambre", 20)
    energia = agente.get("energia", 80)

    if c_loc <= 10 or (hambre >= 85 and c_loc <= 30):
        return {
            "accion": "cocinar",
            "mensaje": "No queda casi nada; si no cocino ahora, no pasamos la noche.",
            "respuesta_companero": "Apúrate, repartiré lo que alcance." if companero else "",
            "cambio_afinidad": 3 if companero else 0,
            "cambio_devocion": 0,
            "recuerdo_relacion": "Compartieron ración crítica" if companero else "",
            "nuevo_rumor": ""
        }
    if e_loc <= 10 or silo["electricidad_total"] <= 12:
        return {
            "accion": "reparar",
            "mensaje": "Las luces se apagan. Voy a puentear el panel antes de que colapse el piso.",
            "respuesta_companero": "Sujeto la linterna, ten cuidado." if companero else "",
            "cambio_afinidad": 3 if companero else 0,
            "cambio_devocion": 0,
            "recuerdo_relacion": "Evitaron un apagón juntos" if companero else "",
            "nuevo_rumor": ""
        }
    if energia <= 10 and e_loc >= 30 and c_loc >= 30 and salud >= 40:
        return {
            "accion": "descansar",
            "mensaje": "No doy más. Necesito cerrar los ojos un rato.",
            "respuesta_companero": "Descansa, yo vigilo el pasillo." if companero else "",
            "cambio_afinidad": 1 if companero else 0,
            "cambio_devocion": 0,
            "recuerdo_relacion": "" ,
            "nuevo_rumor": ""
        }
    return None


def _fallback_local(agente: dict, piso: dict, companero: dict | None) -> dict:
    """Respaldo si Gemini falla o da 429/timeout, para no romper el tick."""
    if piso.get("energia_local", 50) < 35:
        accion = "reparar"
        msg = "Revisando el cableado del sector; la red está muy débil."
    elif piso.get("comida_local", 50) < 35:
        accion = "cocinar"
        msg = "Estirando las raciones disponibles en el piso."
    else:
        accion = random.choice(["hablar", "rezar", "descansar"])
        msg = {
            "hablar": "Todo en silencio por este pasillo, pero la tensión se siente.",
            "rezar": "Que el Profeta Perdido mantenga estables las turbinas.",
            "descansar": "Tomando un respiro antes del próximo turno."
        }[accion]

    return {
        "accion": accion,
        "mensaje": msg,
        "respuesta_companero": "De acuerdo, seguimos atentos." if companero else "",
        "cambio_afinidad": 0,
        "cambio_devocion": 0,
        "recuerdo_relacion": "",
        "nuevo_rumor": ""
    }


def pensar_agente(
    agente: dict,
    piso: dict,
    silo: dict,
    contexto_chat: str,
    contexto_rumores: str,
    companero: dict | None = None,
    relacion: dict | None = None
) -> dict:
    # 1. Regla rápida sin IA para emergencias evidentes
    rapida = _decision_rapida(agente, piso, silo, companero)
    if rapida:
        return rapida

    if not GEMINI_API_KEY:
        return _fallback_local(agente, piso, companero)

    e_loc = piso.get("energia_local", 50)
    c_loc = piso.get("comida_local", 50)
    salud = agente.get("salud", 100)

    if companero:
        rel_txt = (
            f"{relacion.get('tipo', 'Conocido')}({relacion.get('afinidad', 0)}) rec:'{relacion.get('recuerdo', '')[:45]}'"
            if relacion else "Desconocido(0)"
        )
        comp_txt = f"{companero['nombre']}({companero['rol']},{companero.get('secta', 'Ortodoxos')}) {rel_txt}"
    else:
        comp_txt = "Solo"

    prompt_usuario = (
        f"YO:{agente['nombre']}({agente['rol']},{agente.get('rango','')},{agente.get('secta','')},"
        f"dev:{agente.get('devocion',60)},rasgo:{agente['rasgo']})\n"
        f"P{piso['numero']}({piso['tipo']},{obtener_estrato(piso['numero'])}) "
        f"E_loc:{e_loc}% C_loc:{c_loc}% | Global E:{silo['electricidad_total']}% C:{silo['comida_total']}% "
        f"Ord:{silo.get('orden_politico',70)}% Fe:{silo.get('fe_global',65)}%\n"
        f"Estado: Salud:{salud} Hambre:{agente['hambre']} Energia:{agente['energia']} | D{silo['dia']} {silo['hora']:02d}:00\n"
        f"Comp: {comp_txt}\n"
        f"Chat: {contexto_chat}\n"
        f"Rumores: {contexto_rumores}"
    )

    payload = {
        "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"parts": [{"text": prompt_usuario}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.85,
            "maxOutputTokens": 180
        }
    }
    body = json.dumps(payload).encode("utf-8")

    resultado = None
    for modelo in MODELOS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent?key={GEMINI_API_KEY}"
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                texto = data["candidates"][0]["content"]["parts"][0]["text"]
                resultado = json.loads(texto)
                break
        except urllib.error.HTTPError as e:
            if e.code in (404, 429, 500, 503):
                continue
            return _fallback_local(agente, piso, companero)
        except Exception:
            continue

    if resultado is None:
        return _fallback_local(agente, piso, companero)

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