import os
import json
import random
import urllib.request
import urllib.error

GEMINI_API_KEY = (os.environ.get("GEMINI_API_KEY") or "").strip()

MODELO_PRINCIPAL = (os.environ.get("GEMINI_MODEL") or "gemini-2.5-flash-lite").strip()
# Solo 2 modelos para evitar esperas en cascada
MODELOS = list(dict.fromkeys([MODELO_PRINCIPAL, "gemini-2.5-flash"]))

SYSTEM_PROMPT = """Habitas el Silo 150: una torre subterránea de 150 niveles unida por una escalera de caracol central. No sabes quién lo construyó ni por qué. El Pacto prohíbe investigar el pasado, guardar reliquias o pedir salir a limpiar.
Prohibido nombrar: cielo, sol, luna, lluvia, aire libre, bosque, mar, ciudad, país, planeta, nube, exterior.
Zonas: Los Altos P1-35 (Cafetería y Pantalla, Alcaldía, Judicial, Servidores TI), Los Medios P36-100 (Sheriff, Granjas Hidropónicas, Clínica, Vivienda), La Profundidad P101-150 (Reciclaje, Bombas, Mecánica y Generador Principal).
Tono: industrial, contenido, claustrofóbico y paranoico. Se susurra en la escalera por miedo a los micrófonos de Judicial.
Posturas: Ortodoxos del Pacto, Devotos de la Pantalla, Buscadores de Reliquias, Reformistas de la Profundidad, Escépticos (con Síndrome si el miedo es alto).
Relaciones: actúa según afinidad, sospecha y recuerdo con tu compañero.
Supervivencia: si energía o comida local <30%, salud <60% o hambre >70, prioriza "reparar" o "cocinar".

Responde SOLO JSON válido:
{"accion":"hablar|cocinar|reparar|descansar|rezar|predicar|herejia|conspirar|investigar|vigilar|salir","mensaje":"máx 24 palabras","respuesta_companero":"máx 18 palabras o ''","cambio_afinidad":0,"cambio_devocion":0,"cambio_sospecha":0,"recuerdo_relacion":"máx 8 palabras o ''","nuevo_rumor":"máx 15 palabras o ''"}
(cambio_afinidad: -15..15, cambio_devocion: -10..10, cambio_sospecha: -10..25)"""

PALABRAS_PROHIBIDAS = (
    "cielo", "sol", "luna", "lluvia", "bosque", "mar",
    "ciudad", "país", "pais", "planeta", "aire libre", "exterior", "nube"
)

ACCIONES_VALIDAS = {
    "hablar", "cocinar", "reparar", "descansar",
    "rezar", "predicar", "herejia", "conspirar",
    "investigar", "vigilar", "salir"
}


def limpiar_respuesta(texto: str) -> str:
    bajo = (texto or "").lower()
    if any(p in bajo for p in PALABRAS_PROHIBIDAS):
        return "Baja la voz en la escalera; El Pacto prohíbe esas palabras y Judicial escucha."
    return (texto or "").strip()


def obtener_estrato(numero_piso: int) -> str:
    if numero_piso <= 35:
        return "Los Altos"
    if numero_piso <= 100:
        return "Los Medios"
    return "La Profundidad"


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
            "mensaje": "Las bandejas de la granja no alcanzan; si no raciono ahora, no llegamos al próximo turno.",
            "respuesta_companero": "Cierra la escotilla y reparte antes de que baje el Sheriff." if companero else "",
            "cambio_afinidad": 3 if companero else 0,
            "cambio_devocion": 0,
            "cambio_sospecha": 0,
            "recuerdo_relacion": "Compartieron ración crítica" if companero else "",
            "nuevo_rumor": ""
        }
    if e_loc <= 10 or silo["electricidad_total"] <= 12:
        return {
            "accion": "reparar",
            "mensaje": "Las luces ámbar parpadean. Si el Generador cae, todo el Silo se apaga con nosotros dentro.",
            "respuesta_companero": "Sujeto la lámpara y vigilo la válvula." if companero else "",
            "cambio_afinidad": 3 if companero else 0,
            "cambio_devocion": 0,
            "cambio_sospecha": 0,
            "recuerdo_relacion": "Sostuvieron la red juntos" if companero else "",
            "nuevo_rumor": ""
        }
    if energia <= 10 and e_loc >= 30 and c_loc >= 30 and salud >= 40:
        return {
            "accion": "descansar",
            "mensaje": "Demasiados tramos de escalera hoy. Necesito cerrar los ojos junto al muro.",
            "respuesta_companero": "Descansa; yo vigilo el descansillo." if companero else "",
            "cambio_afinidad": 1 if companero else 0,
            "cambio_devocion": 0,
            "cambio_sospecha": 0,
            "recuerdo_relacion": "",
            "nuevo_rumor": ""
        }
    return None


def _fallback_local(agente: dict, piso: dict, companero: dict | None) -> dict:
    """Respaldo si Gemini falla o da 429/timeout, para no romper el tick."""
    rol = agente.get("rol", "")
    sospecha = agente.get("sospecha", 0)
    if piso.get("energia_local", 50) < 35 or (rol in ("Mecanico", "Tecnico") and random.random() < 0.4):
        accion = "reparar"
        msg = random.choice([
            "Ajustando las válvulas de vapor; la turbina vibra más fuerte de lo que marca el tablero.",
            "Revisando el cableado tras el mamparo; Mecánica no duerme mientras la red esté baja."
        ])
    elif piso.get("comida_local", 50) < 35:
        accion = "cocinar"
        msg = "Estirando las raciones de hidroponía; en el Pacto nadie admite la escasez."
    elif rol in ("Judicial", "Guardia", "Sheriff") and random.random() < 0.45:
        accion = "vigilar"
        msg = "Patrullando el descansillo. Cualquier reliquia sin registrar se entrega a Judicial."
    elif sospecha >= 78 and random.random() < 0.25:
        accion = "salir"
        msg = "Ya no soporto los espejos ni las mentiras de la Pantalla... quiero salir."
    elif random.random() < 0.16:
        accion = "investigar"
        msg = "Encontré marcas raras detrás del panel de ventilación; esto es más viejo que el Pacto."
    else:
        accion = random.choice(["hablar", "rezar", "descansar"])
        msg = {
            "hablar": "El eco en la escalera hoy se siente distinto. No mires mucho hacia arriba.",
            "rezar": "Que El Pacto y la memoria de los Fundadores mantengan firme el concreto.",
            "descansar": "Tomando un respiro lejos de las cámaras del pasillo."
        }[accion]

    return {
        "accion": accion,
        "mensaje": msg,
        "respuesta_companero": (
            "Shh, habla más bajo cerca de las rejillas." if accion in ("investigar", "herejia", "conspirar", "salir")
            else "Seguimos el turno como manda El Pacto."
        ) if companero else "",
        "cambio_afinidad": 0,
        "cambio_devocion": 0,
        "cambio_sospecha": 18 if accion == "salir" else (7 if accion == "investigar" else (-4 if accion == "vigilar" else 0)),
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
    sector = piso.get("sector") or piso.get("tipo", "Sector")

    if companero:
        rel_txt = (
            f"{relacion.get('tipo', 'Conocido')}({relacion.get('afinidad', 0)}) rec:'{relacion.get('recuerdo', '')[:45]}'"
            if relacion else "Desconocido(0)"
        )
        comp_txt = f"{companero['nombre']}({companero['rol']},{companero.get('faccion','')},{companero.get('secta', '')}) {rel_txt}"
    else:
        comp_txt = "Solo"

    prompt_usuario = (
        f"YO:{agente['nombre']}({agente['rol']},{agente.get('rango','')},{agente.get('faccion','')},"
        f"{agente.get('secta','')},dev:{agente.get('devocion',60)},sosp:{agente.get('sospecha',0)},rasgo:{agente['rasgo']})\n"
        f"P{piso['numero']}({sector},{obtener_estrato(piso['numero'])}) "
        f"E_loc:{e_loc}% C_loc:{c_loc}% | Global E:{silo['electricidad_total']}% C:{silo['comida_total']}% "
        f"Pacto/Ord:{silo.get('orden_politico',70)}% Fe:{silo.get('fe_global',65)}% Sensor:{silo.get('sensor_claridad',72)}%\n"
        f"Estado: Salud:{salud} Hambre:{agente['hambre']} Energia:{agente['energia']} Sindrome:{agente.get('sindrome',0)} | D{silo['dia']} {silo['hora']:02d}:00\n"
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
            "maxOutputTokens": 230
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

    mensaje = limpiar_respuesta(resultado.get("mensaje", "Revisando el mamparo."))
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

    try:
        cambio_sospecha = max(-10, min(25, int(resultado.get("cambio_sospecha", 0))))
    except (ValueError, TypeError):
        cambio_sospecha = 0

    return {
        "accion": accion,
        "mensaje": mensaje,
        "respuesta_companero": respuesta_companero,
        "cambio_afinidad": cambio_afinidad if companero else 0,
        "cambio_devocion": cambio_devocion,
        "cambio_sospecha": cambio_sospecha,
        "recuerdo_relacion": limpiar_respuesta(resultado.get("recuerdo_relacion", "")) if companero else "",
        "nuevo_rumor": nuevo_rumor
    }