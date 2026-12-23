import os
import json
import random
import sqlite3
import urllib.request
from flask import Flask, jsonify, render_template, request
from simulation import pensar_agente

try:
    import libsql_client
except ImportError:
    libsql_client = None

app = Flask(__name__)
DB_PATH = os.environ.get("DB_PATH", "silo.db")
TURSO_URL = os.environ.get("TURSO_DATABASE_URL")
TURSO_TOKEN = os.environ.get("TURSO_AUTH_TOKEN")
CRON_SECRET = os.environ.get("CRON_SECRET")
TELEGRAM_BOT_TOKEN = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
TELEGRAM_CHAT_ID = (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
TOTAL_PISOS = 150

NOMBRES = [
    "Mateo", "Elena", "Lucas", "Sofía", "Tomás", "Valeria", "Diego", "Clara",
    "Hugo", "Nadia", "Martín", "Irene", "Samuel", "Paula", "Andrés", "Lina",
    "Gabriel", "Camila", "Daniel", "Lucía", "Nicolás", "Sara", "Leo", "Marta"
]
RASGOS = [
    "metódico y reservado", "curioso pero prudente", "optimista práctico",
    "desconfiado con las fallas", "amable y conversador", "directo y trabajador",
    "ferviente creyente", "ambicioso en la política del sector"
]
ROLES = ["Tecnico", "Cocinero", "Agronomo", "Clerigo", "Guardia"]
FACCIONES = [
    "Iglesia del Profeta Perdido",
    "Consejo del Orden",
    "Hermandad del Subsuelo",
    "Gremio de Ingenieros"
]

RUMORES_ALEATORIOS = [
    "Un clérigo juró ver el rostro del Profeta Perdido en el reflejo del generador.",
    "Dicen que el Consejo está escondiendo raciones en los pisos superiores.",
    "Se escucharon cánticos extraños viajando por los ductos de ventilación.",
    "Un apagón menor en el piso 142 dejó un mensaje grabado en los paneles.",
    "La Hermandad del Subsuelo planea exigir más energía antes del próximo ciclo.",
    "Dicen que el agua reciclada del sector medio sabe distinta desde anoche.",
    "El Consejo teme que una nueva profecía incite una revuelta en el fondo.",
    "Un técnico afirmó que las luces parpadearon tres veces: señal del Profeta."
]


class DB:
    """Capa unificada compatible con Turso (libSQL) y SQLite local."""
    def __init__(self):
        self.es_turso = bool(TURSO_URL and TURSO_TOKEN and libsql_client)
        if self.es_turso:
            url = TURSO_URL.replace("libsql://", "https://")
            self.conn = libsql_client.create_client_sync(url=url, auth_token=TURSO_TOKEN)
        else:
            self.conn = sqlite3.connect(DB_PATH)
            self.conn.row_factory = sqlite3.Row

    def query_all(self, sql, params=()):
        if self.es_turso:
            rs = self.conn.execute(sql, list(params))
            return [dict(zip(rs.columns, row)) for row in rs.rows]
        rows = self.conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def query_one(self, sql, params=()):
        rows = self.query_all(sql, params)
        return rows[0] if rows else None

    def execute(self, sql, params=()):
        if self.es_turso:
            self.conn.execute(sql, list(params))
        else:
            self.conn.execute(sql, params)

    def commit(self):
        if not self.es_turso:
            self.conn.commit()

    def close(self):
        self.conn.close()


def estrato_de_piso(numero: int) -> str:
    if numero <= 50:
        return "Alto"
    if numero <= 100:
        return "Medio"
    return "Marginado"


def rango_por_estrato(numero: int) -> str:
    if numero <= 10:
        return random.choice(["Arconte del Consejo", "Sumo Sacerdote", "Alto Magistrado"])
    if numero <= 50:
        return random.choice(["Delegado del Consejo", "Clérigo Mayor", "Burgues"])
    if numero <= 100:
        return random.choice(["Oficial de Guardia", "Capataz de Gremio", "Predicador"])
    return random.choice(["Obrero del Subsuelo", "Custodio de Turbina", "Disidente Marginado"])


def calcular_energia_desde_global(numero: int, elec_global: int) -> int:
    """La energía local depende directamente de la global y de la jerarquía del piso."""
    ratio = (numero - 1) / (TOTAL_PISOS - 1)
    factor = 1.0 - (ratio * 0.65)
    valor = int(round(elec_global * factor))
    return max(0, min(100, valor))


def calcular_comida_base(numero: int) -> int:
    ratio = (numero - 1) / (TOTAL_PISOS - 1)
    return max(10, min(100, int(round(98 - ratio * 75))))


def sincronizar_energia_pisos(db, elec_global: int):
    """Recalcula la energía local de los 150 pisos a partir de la energía global."""
    for n in range(1, TOTAL_PISOS + 1):
        e_local = calcular_energia_desde_global(n, elec_global)
        db.execute("UPDATE pisos SET energia_local = ? WHERE numero = ?", (e_local, n))


def clasificar_efecto_rumor(texto: str) -> str:
    bajo = (texto or "").lower()
    if any(p in bajo for p in ["apagón", "apagon", "luz", "eléctric", "electric", "generador", "turbina", "corte"]):
        return "energia"
    if any(p in bajo for p in ["comida", "agua", "hambre", "ración", "racion", "hidropon", "sequía", "cocina"]):
        return "comida"
    if any(p in bajo for p in ["profeta", "milagro", "fe", "salvación", "bendición", "cántico", "sacerdote", "paz"]):
        return "fe"
    if any(p in bajo for p in ["revuelta", "consejo", "poder", "hermandad", "conspir", "ley", "polític"]):
        return "politica"
    if any(p in bajo for p in ["muerte", "peligro", "fuego", "colapso", "falla", "pánico", "ataque"]):
        return "panico"
    return "tension"


def aplicar_efecto_global_rumor(db, tipo_efecto: str, elec: int, comida: int, orden: int) -> tuple[int, int, int, str]:
    if tipo_efecto == "energia":
        elec = max(5, elec - 6)
        sincronizar_energia_pisos(db, elec)
        db.execute("UPDATE pisos SET estado = 'alerta' WHERE numero > 80")
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 5)")
        resumen = "⚡ Cae la energía global y arrastra los 150 pisos."
    elif tipo_efecto == "comida":
        comida = max(5, comida - 6)
        db.execute("UPDATE pisos SET comida_local = MAX(5, comida_local - 5), estado = 'alerta'")
        db.execute("UPDATE agentes SET hambre = MIN(100, hambre + 6)")
        resumen = "🍲 Racionamiento de comida en todos los pisos."
    elif tipo_efecto == "fe":
        elec = min(100, elec + 2)
        comida = min(100, comida + 2)
        orden = min(100, orden + 5)
        sincronizar_energia_pisos(db, elec)
        db.execute("UPDATE pisos SET comida_local = MIN(100, comida_local + 3), estado = 'charla'")
        db.execute("UPDATE agentes SET energia = MIN(100, energia + 10)")
        resumen = "✨ La fe en el Profeta Perdido calma y fortalece el Silo."
    elif tipo_efecto == "politica":
        orden = max(0, orden - 8)
        db.execute("UPDATE pisos SET estado = 'charla'")
        resumen = "⚖️ Tensión política entre el Consejo y los estratos bajos."
    elif tipo_efecto == "panico":
        elec = max(5, elec - 3)
        orden = max(0, orden - 5)
        sincronizar_energia_pisos(db, elec)
        db.execute("UPDATE pisos SET estado = 'alerta'")
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 8)")
        resumen = "🚨 El pánico sacude los 150 pisos."
    else:
        db.execute("UPDATE pisos SET estado = 'charla'")
        resumen = "💬 Murmullos recorren todos los sectores."
    return elec, comida, orden, resumen


def enviar_notificacion(texto: str):
    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID):
        return
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        payload = json.dumps({
            "chat_id": TELEGRAM_CHAT_ID,
            "text": texto
        }).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=8):
            pass
    except Exception as e:
        print(f"Error enviando notificación a Telegram: {e}")


def registrar_accion_web(db, tipo: str, descripcion: str, dia: int, hora: int):
    db.execute(
        "INSERT INTO acciones_web (tipo, descripcion, dia, hora) VALUES (?, ?, ?, ?)",
        (tipo, descripcion, dia, hora)
    )


def init_db():
    db = DB()
    with open("schema.sql", "r", encoding="utf-8") as f:
        sentencias = [s.strip() for s in f.read().split(";") if s.strip()]
    for sql in sentencias:
        db.execute(sql)

    migraciones = [
        "ALTER TABLE estado_silo ADD COLUMN orden_politico INTEGER DEFAULT 70",
        "ALTER TABLE pisos ADD COLUMN estrato TEXT DEFAULT 'Medio'",
        "ALTER TABLE agentes ADD COLUMN rango TEXT DEFAULT 'Ciudadano'",
        "ALTER TABLE agentes ADD COLUMN faccion TEXT DEFAULT 'Iglesia del Profeta Perdido'",
        "ALTER TABLE rumores ADD COLUMN visible_desde_hora INTEGER DEFAULT 0",
        "ALTER TABLE rumores ADD COLUMN tipo_efecto TEXT DEFAULT 'tension'",
        "ALTER TABLE rumores ADD COLUMN efecto_aplicado INTEGER DEFAULT 0",
    ]
    for sql in migraciones:
        try:
            db.execute(sql)
        except Exception:
            pass

    silo = db.query_one("SELECT * FROM estado_silo WHERE id = 1")
    elec_global = silo["electricidad_total"] if silo else 100

    existe = db.query_one("SELECT COUNT(*) AS total FROM pisos")["total"]
    if existe == 0:
        for n in range(1, TOTAL_PISOS + 1):
            if n >= 140:
                tipo = "Generador"
            elif n % 10 == 0:
                tipo = "Hidroponia"
            elif n % 5 == 0:
                tipo = "Cocina"
            else:
                tipo = "Vivienda"
            db.execute(
                """INSERT INTO pisos (numero, tipo, estado, energia_local, comida_local, estrato)
                   VALUES (?, ?, 'normal', ?, ?, ?)""",
                (n, tipo, calcular_energia_desde_global(n, elec_global), calcular_comida_base(n), estrato_de_piso(n))
            )
    else:
        for n in range(1, TOTAL_PISOS + 1):
            db.execute("UPDATE pisos SET estrato = ? WHERE numero = ?", (estrato_de_piso(n), n))

    ocupados_rows = db.query_all("SELECT piso_actual, COUNT(*) AS total FROM agentes GROUP BY piso_actual")
    ocupados = {r["piso_actual"]: r["total"] for r in ocupados_rows}

    for n in range(1, TOTAL_PISOS + 1):
        actual = ocupados.get(n, 0)
        objetivo = 2 if (n <= 5 or n >= 145 or n % 25 == 0) else 1
        while actual < objetivo:
            db.execute(
                """INSERT INTO agentes (nombre, rol, rango, faccion, piso_actual, hambre, energia, rasgo)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    f"{random.choice(NOMBRES)}-{n}{'' if actual == 0 else 'B'}",
                    random.choice(ROLES),
                    rango_por_estrato(n),
                    random.choice(FACCIONES),
                    n,
                    random.randint(10, 35),
                    random.randint(60, 95),
                    random.choice(RASGOS),
                ),
            )
            actual += 1

    sincronizar_energia_pisos(db, elec_global)
    db.commit()
    db.close()


init_db()


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/estado")
def api_estado():
    db = DB()
    silo = db.query_one("SELECT * FROM estado_silo WHERE id = 1")
    pisos = db.query_all("SELECT * FROM pisos ORDER BY numero ASC")
    ultimos = db.query_all("SELECT * FROM mensajes ORDER BY id DESC LIMIT 12")
    rumores = db.query_all("SELECT * FROM rumores ORDER BY id DESC LIMIT 15")
    conteo_rows = db.query_all("SELECT piso_actual, COUNT(*) AS total FROM agentes GROUP BY piso_actual")
    agentes_por_piso = {r["piso_actual"]: r["total"] for r in conteo_rows}
    db.close()
    return jsonify({
        "silo": silo,
        "hora_abs": silo["dia"] * 24 + silo["hora"],
        "pisos": pisos,
        "ultimos": ultimos,
        "rumores": rumores,
        "agentes_por_piso": agentes_por_piso
    })


@app.route("/api/piso/<int:numero>")
def api_piso(numero):
    db = DB()
    piso = db.query_one("SELECT * FROM pisos WHERE numero = ?", (numero,))
    if not piso:
        db.close()
        return jsonify({"error": "Piso no encontrado"}), 404

    agentes = db.query_all("SELECT * FROM agentes WHERE piso_actual = ?", (numero,))
    mensajes = db.query_all(
        "SELECT * FROM mensajes WHERE piso = ? ORDER BY id DESC LIMIT 30", (numero,)
    )
    db.close()
    return jsonify({"piso": piso, "agentes": agentes, "mensajes": mensajes})


@app.route("/api/rumor", methods=["POST"])
def crear_rumor_profeta():
    if CRON_SECRET:
        token = request.args.get("key") or request.headers.get("X-Cron-Key")
        if token != CRON_SECRET:
            return jsonify({"ok": False, "error": "No autorizado"}), 401

    data = request.get_json(silent=True) or {}
    texto = (data.get("texto") or "").strip()
    if not texto:
        return jsonify({"ok": False, "error": "Escribe un rumor primero"}), 400

    piso_origen = data.get("piso_origen", 148)
    try:
        piso_origen = max(1, min(TOTAL_PISOS, int(piso_origen)))
    except (ValueError, TypeError):
        piso_origen = 148

    db = DB()
    silo = db.query_one("SELECT * FROM estado_silo WHERE id = 1")
    hora_abs_actual = silo["dia"] * 24 + silo["hora"]
    visible_desde = hora_abs_actual + 1
    tipo_efecto = clasificar_efecto_rumor(texto)

    db.execute(
        """INSERT INTO rumores (texto, piso_origen, creado_por, dia, hora, visible_desde_hora, tipo_efecto, efecto_aplicado)
           VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
        (texto, piso_origen, "Profeta Perdido", silo["dia"], silo["hora"], visible_desde, tipo_efecto),
    )
    desc_web = f"Susurro del Profeta (P{piso_origen}): \"{texto}\""
    registrar_accion_web(db, "RUMOR", desc_web, silo["dia"], silo["hora"])
    db.commit()
    db.close()

    enviar_notificacion(
        f"🕸 ACCIÓN WEB — RUMOR | Día {silo['dia']} · {silo['hora']:02d}:00\n"
        f"📍 Piso {piso_origen}\n"
        f"🗣 \"{texto}\"\n"
        f"⏳ Se revelará en la próxima hora."
    )

    return jsonify({
        "ok": True,
        "tipo_efecto": tipo_efecto,
        "visible_desde_hora": visible_desde
    })


@app.route("/api/evento", methods=["POST"])
def ejecutar_evento_fisico():
    if CRON_SECRET:
        token = request.args.get("key") or request.headers.get("X-Cron-Key")
        if token != CRON_SECRET:
            return jsonify({"ok": False, "error": "No autorizado"}), 401

    data = request.get_json(silent=True) or {}
    tipo = (data.get("tipo") or "").strip()
    try:
        piso_num = max(1, min(TOTAL_PISOS, int(data.get("piso") or 148)))
    except (ValueError, TypeError):
        piso_num = 148

    db = DB()
    silo = db.query_one("SELECT * FROM estado_silo WHERE id = 1")
    dia, hora = silo["dia"], silo["hora"]
    hora_abs = dia * 24 + hora
    elec, comida = silo["electricidad_total"], silo["comida_total"]
    orden = silo.get("orden_politico", 70)

    if tipo == "apagon":
        elec = max(5, elec - 35)
        sincronizar_energia_pisos(db, elec)
        db.execute("UPDATE pisos SET estado = 'alerta'")
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 15)")
        orden = max(0, orden - 10)
        piso_log = 145
        desc = "⚡ FALLA CRÍTICA: Sobrecarga eléctrica masiva. Todas las plantas dependen de la red caída."
        tipo_rumor = "energia"

    elif tipo == "podrir_comida":
        comida = max(5, comida - 40)
        db.execute("UPDATE pisos SET comida_local = MAX(5, comida_local - 40), estado = 'alerta'")
        db.execute("UPDATE agentes SET hambre = MIN(100, hambre + 20)")
        orden = max(0, orden - 12)
        piso_log = 10
        desc = "☣️ CONTAMINACIÓN: Las reservas de comida e hidroponía se pudrieron en todo el Silo."
        tipo_rumor = "comida"

    elif tipo == "sabotear_generadores":
        elec = max(5, elec - 25)
        sincronizar_energia_pisos(db, elec)
        db.execute("UPDATE pisos SET estado = 'alerta' WHERE numero >= 140")
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 20) WHERE piso_actual >= 140")
        orden = max(0, orden - 8)
        piso_log = 145
        desc = "💥 SABOTAJE EN GENERADORES (140–150): La producción global cayó y se requieren reparaciones."
        tipo_rumor = "energia"

    elif tipo == "cortar_piso":
        db.execute(
            "UPDATE pisos SET comida_local = 5, estado = 'alerta' WHERE numero = ?",
            (piso_num,)
        )
        db.execute(
            "UPDATE agentes SET energia = MAX(0, energia - 20), hambre = MIN(100, hambre + 15) WHERE piso_actual = ?",
            (piso_num,)
        )
        piso_log = piso_num
        desc = f"🔒 AISLAMIENTO POLÍTICO: El Consejo cortó suministros y aisló el Piso {piso_num}."
        tipo_rumor = "politica"

    elif tipo == "bendicion":
        elec = min(100, elec + 25)
        comida = min(100, comida + 25)
        orden = min(100, orden + 12)
        sincronizar_energia_pisos(db, elec)
        db.execute("UPDATE pisos SET comida_local = MIN(100, comida_local + 25), estado = 'charla'")
        db.execute("UPDATE agentes SET energia = MIN(100, energia + 20), hambre = MAX(0, hambre - 20)")
        piso_log = 1
        desc = "✨ MILAGRO DEL PROFETA: La energía global y las reservas se restauraron súbitamente."
        tipo_rumor = "fe"

    else:
        db.close()
        return jsonify({"ok": False, "error": "Tipo de evento no válido"}), 400

    db.execute(
        "UPDATE estado_silo SET electricidad_total = ?, comida_total = ?, orden_politico = ? WHERE id = 1",
        (elec, comida, orden)
    )
    db.execute(
        "INSERT INTO mensajes (piso, agente_nombre, accion, contenido, dia, hora) VALUES (?, ?, ?, ?, ?, ?)",
        (piso_log, "PROFETA / SISTEMA", "alerta", desc, dia, hora)
    )
    db.execute(
        """INSERT INTO rumores (texto, piso_origen, creado_por, dia, hora, visible_desde_hora, tipo_efecto, efecto_aplicado)
           VALUES (?, ?, ?, ?, ?, ?, ?, 1)""",
        (desc, piso_log, "Profeta Perdido", dia, hora, hora_abs, tipo_rumor)
    )
    registrar_accion_web(db, tipo.upper(), desc, dia, hora)

    db.commit()
    db.close()

    enviar_notificacion(
        f"🛠 ACCIÓN WEB — CONTROL FÍSICO | Día {dia} · {hora:02d}:00\n"
        f"{desc}\n"
        f"Global -> ⚡ {elec}% | 🍲 {comida}% | ⚖️ Orden {orden}%"
    )

    return jsonify({"ok": True, "descripcion": desc, "elec": elec, "comida": comida, "orden": orden})


@app.route("/tick", methods=["POST", "GET"])
def tick():
    if CRON_SECRET:
        token = request.args.get("key") or request.headers.get("X-Cron-Key")
        if token != CRON_SECRET:
            return jsonify({"ok": False, "error": "No autorizado"}), 401

    db = DB()
    silo = db.query_one("SELECT * FROM estado_silo WHERE id = 1")

    nueva_hora = silo["hora"] + 1
    nuevo_dia = silo["dia"]
    if nueva_hora >= 24:
        nueva_hora = 0
        nuevo_dia += 1

    elec = max(0, min(100, silo["electricidad_total"] - random.randint(0, 2)))
    comida = max(0, min(100, silo["comida_total"] - random.randint(0, 2)))
    orden = silo.get("orden_politico", 70)
    hora_abs_actual = nuevo_dia * 24 + nueva_hora

    db.execute("UPDATE agentes SET hambre = MIN(100, hambre + 1), energia = MAX(0, energia - 1) WHERE piso_actual <= 50")
    db.execute("UPDATE agentes SET hambre = MIN(100, hambre + 2), energia = MAX(0, energia - 3) WHERE piso_actual BETWEEN 51 AND 100")
    db.execute("UPDATE agentes SET hambre = MIN(100, hambre + 4), energia = MAX(0, energia - 5) WHERE piso_actual > 100")

    rumor_espontaneo = ""
    if random.random() < 0.20:
        rumor_espontaneo = random.choice(RUMORES_ALEATORIOS)
        piso_r = random.randint(1, TOTAL_PISOS)
        db.execute(
            """INSERT INTO rumores (texto, piso_origen, creado_por, dia, hora, visible_desde_hora, tipo_efecto, efecto_aplicado)
               VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
            (rumor_espontaneo, piso_r, "Susurro Anónimo", nuevo_dia, nueva_hora, hora_abs_actual, clasificar_efecto_rumor(rumor_espontaneo))
        )

    rumores_por_aplicar = db.query_all(
        "SELECT id, texto, tipo_efecto FROM rumores WHERE COALESCE(visible_desde_hora, 0) <= ? AND COALESCE(efecto_aplicado, 0) = 0",
        (hora_abs_actual,)
    )
    efectos_aplicados = []
    for r in rumores_por_aplicar:
        ef = r.get("tipo_efecto") or clasificar_efecto_rumor(r["texto"])
        elec, comida, orden, desc = aplicar_efecto_global_rumor(db, ef, elec, comida, orden)
        db.execute("UPDATE rumores SET efecto_aplicado = 1 WHERE id = ?", (r["id"],))
        efectos_aplicados.append(f"• {desc}")

    agente = db.query_one("SELECT * FROM agentes ORDER BY RANDOM() LIMIT 1")
    piso = db.query_one("SELECT * FROM pisos WHERE numero = ?", (agente["piso_actual"],))
    companero = db.query_one(
        "SELECT * FROM agentes WHERE piso_actual = ? AND id != ? ORDER BY RANDOM() LIMIT 1",
        (piso["numero"], agente["id"])
    )

    historial = db.query_all(
        "SELECT agente_nombre, contenido FROM mensajes WHERE piso = ? ORDER BY id DESC LIMIT 3",
        (piso["numero"],)
    )
    contexto_chat = " | ".join([f"{h['agente_nombre']}: {h['contenido']}" for h in reversed(historial)]) or "Silencio en el pasillo."

    rumores_activos = db.query_all(
        "SELECT id, texto FROM rumores WHERE COALESCE(visible_desde_hora, 0) <= ? ORDER BY RANDOM() LIMIT 3",
        (hora_abs_actual,)
    )
    contexto_rumores = " | ".join([r["texto"] for r in rumores_activos]) if rumores_activos else "Solo antiguas escrituras del Profeta Perdido."

    try:
        decision = pensar_agente(agente, piso, {
            "dia": nuevo_dia,
            "hora": nueva_hora,
            "electricidad_total": elec,
            "comida_total": comida,
            "orden_politico": orden,
        }, contexto_chat, contexto_rumores, companero=companero)
    except Exception as e:
        db.close()
        return jsonify({"ok": False, "error": str(e)}), 500

    accion = decision["accion"]
    mensaje = decision["mensaje"]
    respuesta_companero = decision.get("respuesta_companero", "")
    nuevo_rumor = decision.get("nuevo_rumor", "")

    c_local = piso["comida_local"]
    nuevo_estado_piso = "charla" if accion in ("hablar", "rezar", "conspirar") else "normal"

    if accion == "reparar":
        elec = min(100, elec + 6)
        comida = max(0, comida - 2)
        c_local = max(0, c_local - 2)
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 6), hambre = MIN(100, hambre + 5) WHERE id = ?", (agente["id"],))
    elif accion == "cocinar":
        elec = max(0, elec - 2)
        comida = min(100, comida + 6)
        c_local = min(100, c_local + 10)
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 3), hambre = MAX(0, hambre - 25) WHERE id = ?", (agente["id"],))
    elif accion == "descansar":
        elec = max(0, elec - 1)
        comida = max(0, comida - 2)
        c_local = max(0, c_local - 2)
        db.execute("UPDATE agentes SET energia = MIN(100, energia + 30), hambre = MIN(100, hambre + 4) WHERE id = ?", (agente["id"],))
    elif accion == "rezar":
        elec = min(100, elec + 1)
        comida = min(100, comida + 1)
        orden = min(100, orden + 3)
        c_local = min(100, c_local + 2)
        db.execute("UPDATE agentes SET energia = MIN(100, energia + 10), hambre = MAX(0, hambre - 2) WHERE id = ?", (agente["id"],))
    elif accion == "conspirar":
        elec = max(0, elec - 1)
        comida = max(0, comida - 1)
        orden = max(0, orden - 5)
        nuevo_estado_piso = "alerta"
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 5) WHERE id = ?", (agente["id"],))
    else:
        elec = max(0, elec - 1)
        comida = max(0, comida - 1)
        c_local = max(0, c_local - 1)
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 4), hambre = MIN(100, hambre + 3) WHERE id = ?", (agente["id"],))

    sincronizar_energia_pisos(db, elec)
    e_local_actualizado = calcular_energia_desde_global(piso["numero"], elec)

    if elec < 25 or comida < 25 or e_local_actualizado < 25 or c_local < 25:
        nuevo_estado_piso = "alerta"

    if nuevo_rumor:
        db.execute(
            """INSERT INTO rumores (texto, piso_origen, creado_por, dia, hora, visible_desde_hora, tipo_efecto, efecto_aplicado)
               VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
            (nuevo_rumor, piso["numero"], agente["nombre"], nuevo_dia, nueva_hora, hora_abs_actual + 1, clasificar_efecto_rumor(nuevo_rumor)),
        )
    elif rumores_activos and accion in ("hablar", "rezar", "conspirar"):
        rumor_propagar = random.choice(rumores_activos)
        db.execute("UPDATE rumores SET menciones = menciones + 1 WHERE id = ?", (rumor_propagar["id"],))

    db.execute(
        "UPDATE estado_silo SET dia = ?, hora = ?, electricidad_total = ?, comida_total = ?, orden_politico = ? WHERE id = 1",
        (nuevo_dia, nueva_hora, elec, comida, orden),
    )
    db.execute(
        "UPDATE pisos SET estado = ?, comida_local = ? WHERE numero = ?",
        (nuevo_estado_piso, c_local, piso["numero"])
    )
    db.execute(
        "INSERT INTO mensajes (piso, agente_nombre, accion, contenido, dia, hora) VALUES (?, ?, ?, ?, ?, ?)",
        (piso["numero"], agente["nombre"], accion, mensaje, nuevo_dia, nueva_hora),
    )
    if companero and respuesta_companero:
        db.execute(
            "INSERT INTO mensajes (piso, agente_nombre, accion, contenido, dia, hora) VALUES (?, ?, ?, ?, ?, ?)",
            (piso["numero"], companero["nombre"], "hablar", respuesta_companero, nuevo_dia, nueva_hora),
        )

    ultimas_web = db.query_all("SELECT tipo, descripcion, dia, hora FROM acciones_web ORDER BY id DESC LIMIT 2")
    db.commit()
    db.close()

    texto_notif = (
        f"🏢 SILO 150 | Día {nuevo_dia} · {nueva_hora:02d}:00\n"
        f"📍 Piso {piso['numero']} ({piso['tipo']} · {piso.get('estrato', estrato_de_piso(piso['numero']))})\n"
        f"👤 {agente['nombre']} [{agente.get('rango', '')} · {accion.upper()}]\n"
        f"💬 {mensaje}"
    )
    if companero and respuesta_companero:
        texto_notif += f"\n↩️ {companero['nombre']}: {respuesta_companero}"
    if rumor_espontaneo:
        texto_notif += f"\n\n🎲 Rumor aleatorio: {rumor_espontaneo}"
    if nuevo_rumor:
        texto_notif += f"\n\n🗣 Nuevo rumor: {nuevo_rumor}"
    if efectos_aplicados:
        texto_notif += "\n\n🌍 Efecto en el Silo:\n" + "\n".join(efectos_aplicados)
    if ultimas_web:
        lineas_web = [f"• [{w['tipo']}] {w['descripcion']}" for w in ultimas_web]
        texto_notif += "\n\n🕸 Acciones recientes web:\n" + "\n".join(lineas_web)
    texto_notif += f"\n\n⚡ Global {elec}% (Local {e_local_actualizado}%) | 🍲 {comida}% | ⚖️ Orden {orden}%"
    enviar_notificacion(texto_notif)

    return jsonify({
        "ok": True,
        "piso": piso["numero"],
        "agente": agente["nombre"],
        "accion": accion,
        "mensaje": mensaje,
        "respuesta_companero": respuesta_companero,
        "nuevo_rumor": nuevo_rumor,
        "rumor_espontaneo": rumor_espontaneo,
        "efectos_aplicados": efectos_aplicados
    })


if __name__ == "__main__":
    app.run(debug=True, port=5000)