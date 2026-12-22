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
    "Hugo", "Nadia", "Martín", "Irene", "Samuel", "Paula", "Andrés", "Lina"
]
RASGOS = [
    "metódico y reservado", "curioso pero prudente", "optimista práctico",
    "desconfiado con las fallas", "amable y conversador", "directo y trabajador"
]
ROLES = ["Tecnico", "Cocinero", "Agronomo"]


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


def calcular_servicios_base(numero: int) -> tuple[int, int]:
    """Piso 1 tiene ~98-100% de servicios; Piso 150 cae a ~18-25%."""
    ratio = (numero - 1) / (TOTAL_PISOS - 1)
    energia = int(round(100 - ratio * 75))
    comida = int(round(98 - ratio * 80))
    return max(10, min(100, energia)), max(10, min(100, comida))


def clasificar_efecto_rumor(texto: str) -> str:
    bajo = (texto or "").lower()
    if any(p in bajo for p in ["apagón", "apagon", "luz", "eléctric", "electric", "generador", "turbina", "corte", "cable"]):
        return "energia"
    if any(p in bajo for p in ["comida", "agua", "hambre", "ración", "racion", "hidropon", "sequía", "sequia", "veneno", "cocina"]):
        return "comida"
    if any(p in bajo for p in ["profeta", "milagro", "fe", "salvación", "salvacion", "esperanza", "bendición", "bendicion", "paz"]):
        return "fe"
    if any(p in bajo for p in ["muerte", "peligro", "fuego", "colapso", "falla", "pánico", "panico", "ataque", "sangre", "grito"]):
        return "panico"
    return "tension"


def aplicar_efecto_global_rumor(db, tipo_efecto: str) -> tuple[int, int, str]:
    """Aplica el impacto del rumor a los 150 pisos y todos los habitantes."""
    d_elec, d_com = 0, 0
    if tipo_efecto == "energia":
        d_elec = -6
        db.execute("UPDATE pisos SET energia_local = MAX(5, energia_local - 5), estado = 'alerta'")
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 5)")
        resumen = "⚡ Todos los pisos pierden energía y entran en alerta."
    elif tipo_efecto == "comida":
        d_com = -6
        db.execute("UPDATE pisos SET comida_local = MAX(5, comida_local - 5), estado = 'alerta'")
        db.execute("UPDATE agentes SET hambre = MIN(100, hambre + 6)")
        resumen = "🍲 Todos los pisos sufren racionamiento y aumenta el hambre."
    elif tipo_efecto == "fe":
        d_elec, d_com = 2, 2
        db.execute("UPDATE pisos SET energia_local = MIN(100, energia_local + 3), comida_local = MIN(100, comida_local + 3), estado = 'charla'")
        db.execute("UPDATE agentes SET energia = MIN(100, energia + 12), hambre = MAX(0, hambre - 4)")
        resumen = "✨ La fe en el Profeta Perdido sube la moral y estabiliza los 150 pisos."
    elif tipo_efecto == "panico":
        d_elec = -3
        db.execute("UPDATE pisos SET estado = 'alerta'")
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 8), hambre = MIN(100, hambre + 4)")
        resumen = "🚨 El pánico recorre los 150 pisos y agota a los habitantes."
    else:
        db.execute("UPDATE pisos SET estado = 'charla'")
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 2)")
        resumen = "💬 Todos los pisos murmuran y se agitan por el rumor."
    return d_elec, d_com, resumen


def enviar_notificacion(texto: str):
    """Envía una notificación por Telegram si están configuradas las variables."""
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


def init_db():
    db = DB()
    with open("schema.sql", "r", encoding="utf-8") as f:
        sentencias = [s.strip() for s in f.read().split(";") if s.strip()]
    for sql in sentencias:
        db.execute(sql)

    for col_sql in [
        "ALTER TABLE rumores ADD COLUMN visible_desde_hora INTEGER DEFAULT 0",
        "ALTER TABLE rumores ADD COLUMN tipo_efecto TEXT DEFAULT 'tension'",
        "ALTER TABLE rumores ADD COLUMN efecto_aplicado INTEGER DEFAULT 0",
    ]:
        try:
            db.execute(col_sql)
        except Exception:
            pass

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
            e_local, c_local = calcular_servicios_base(n)
            db.execute(
                "INSERT INTO pisos (numero, tipo, estado, energia_local, comida_local) VALUES (?, ?, 'normal', ?, ?)",
                (n, tipo, e_local, c_local)
            )

        pisos_iniciales = list(range(1, 15)) + list(range(140, 151)) + [20, 45, 75, 100, 120]
        for p in pisos_iniciales:
            db.execute(
                """INSERT INTO agentes (nombre, rol, piso_actual, hambre, energia, rasgo)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    f"{random.choice(NOMBRES)}-{p}",
                    random.choice(ROLES),
                    p,
                    random.randint(10, 40),
                    random.randint(60, 95),
                    random.choice(RASGOS),
                ),
            )
    else:
        planos = db.query_one(
            "SELECT COUNT(*) AS total FROM pisos WHERE energia_local = 100 AND comida_local = 100"
        )["total"]
        if planos == TOTAL_PISOS:
            for n in range(1, TOTAL_PISOS + 1):
                e_local, c_local = calcular_servicios_base(n)
                db.execute(
                    "UPDATE pisos SET energia_local = ?, comida_local = ? WHERE numero = ?",
                    (e_local, c_local, n)
                )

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
    ultimos = db.query_all("SELECT * FROM mensajes ORDER BY id DESC LIMIT 10")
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
    visible_desde = hora_abs_actual + 1  # Se revela 1 hora (1 tick) después
    tipo_efecto = clasificar_efecto_rumor(texto)

    db.execute(
        """INSERT INTO rumores (texto, piso_origen, creado_por, dia, hora, visible_desde_hora, tipo_efecto, efecto_aplicado)
           VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
        (texto, piso_origen, "Profeta Perdido", silo["dia"], silo["hora"], visible_desde, tipo_efecto),
    )
    db.commit()
    db.close()

    return jsonify({
        "ok": True,
        "tipo_efecto": tipo_efecto,
        "visible_desde_hora": visible_desde,
        "visible_dia": visible_desde // 24,
        "visible_hora": visible_desde % 24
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

    if tipo == "apagon":
        elec = max(5, elec - 35)
        db.execute("UPDATE pisos SET energia_local = MAX(5, energia_local - 35), estado = 'alerta'")
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 15)")
        piso_log = 145
        desc = "⚡ FALLA CRÍTICA: El sistema eléctrico sufrió una sobrecarga masiva. Las luces parpadean en todo el Silo."
        tipo_rumor = "energia"

    elif tipo == "podrir_comida":
        comida = max(5, comida - 40)
        db.execute("UPDATE pisos SET comida_local = MAX(5, comida_local - 40), estado = 'alerta'")
        db.execute("UPDATE agentes SET hambre = MIN(100, hambre + 20)")
        piso_log = 10
        desc = "☣️ CONTAMINACIÓN: Las reservas de comida e hidroponía se echaron a perder en todos los niveles."
        tipo_rumor = "comida"

    elif tipo == "sabotear_generadores":
        elec = max(5, elec - 25)
        db.execute("UPDATE pisos SET energia_local = 10, estado = 'alerta' WHERE numero >= 140")
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 20) WHERE piso_actual >= 140")
        piso_log = 145
        desc = "💥 SABOTAJE EN GENERADORES: Los pisos 140–150 quedaron gravemente dañados y requieren reparación urgente."
        tipo_rumor = "energia"

    elif tipo == "cortar_piso":
        db.execute(
            "UPDATE pisos SET energia_local = 5, comida_local = 5, estado = 'alerta' WHERE numero = ?",
            (piso_num,)
        )
        db.execute(
            "UPDATE agentes SET energia = MAX(0, energia - 20), hambre = MIN(100, hambre + 15) WHERE piso_actual = ?",
            (piso_num,)
        )
        piso_log = piso_num
        desc = f"🔒 AISLAMIENTO: Se cortó la energía y el suministro en el Piso {piso_num}."
        tipo_rumor = "panico"

    elif tipo == "bendicion":
        elec = min(100, elec + 25)
        comida = min(100, comida + 25)
        db.execute("UPDATE pisos SET energia_local = MIN(100, energia_local + 25), comida_local = MIN(100, comida_local + 25), estado = 'charla'")
        db.execute("UPDATE agentes SET energia = MIN(100, energia + 20), hambre = MAX(0, hambre - 20)")
        piso_log = 1
        desc = "✨ MILAGRO DEL PROFETA: La energía y los suministros se estabilizaron súbitamente en todo el Silo."
        tipo_rumor = "fe"

    else:
        db.close()
        return jsonify({"ok": False, "error": "Tipo de evento no válido"}), 400

    db.execute(
        "UPDATE estado_silo SET electricidad_total = ?, comida_total = ? WHERE id = 1",
        (elec, comida)
    )
    db.execute(
        """INSERT INTO mensajes (piso, agente_nombre, accion, contenido, dia, hora)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (piso_log, "SISTEMA SILO", "alerta", desc, dia, hora)
    )
    db.execute(
        """INSERT INTO rumores (texto, piso_origen, creado_por, dia, hora, visible_desde_hora, tipo_efecto, efecto_aplicado)
           VALUES (?, ?, ?, ?, ?, ?, ?, 1)""",
        (desc, piso_log, "Profeta Perdido", dia, hora, hora_abs, tipo_rumor)
    )

    db.commit()
    db.close()

    enviar_notificacion(
        f"🛠 INTERVENCIÓN FÍSICA | Día {dia} · {hora:02d}:00\n"
        f"{desc}\n"
        f"Global -> ⚡ {elec}%  |  🍲 {comida}%"
    )

    return jsonify({"ok": True, "descripcion": desc, "elec": elec, "comida": comida})


@app.route("/tick", methods=["POST", "GET"])
def tick():
    if CRON_SECRET:
        token = request.args.get("key") or request.headers.get("X-Cron-Key")
        if token != CRON_SECRET:
            return jsonify({"ok": False, "error": "No autorizado"}), 401

    db = DB()
    silo = db.query_one("SELECT * FROM estado_silo WHERE id = 1")

    # 1. Lógica determinista global
    nueva_hora = silo["hora"] + 1
    nuevo_dia = silo["dia"]
    if nueva_hora >= 24:
        nueva_hora = 0
        nuevo_dia += 1

    elec = max(0, min(100, silo["electricidad_total"] - random.randint(0, 2)))
    comida = max(0, min(100, silo["comida_total"] - random.randint(0, 2)))

    # Desgaste diferenciado por estrato
    db.execute("UPDATE agentes SET hambre = MIN(100, hambre + 1), energia = MAX(0, energia - 1) WHERE piso_actual <= 50")
    db.execute("UPDATE agentes SET hambre = MIN(100, hambre + 2), energia = MAX(0, energia - 3) WHERE piso_actual BETWEEN 51 AND 100")
    db.execute("UPDATE agentes SET hambre = MIN(100, hambre + 4), energia = MAX(0, energia - 5) WHERE piso_actual > 100")

    if random.random() < 0.4:
        piso_bajo = random.randint(101, TOTAL_PISOS)
        db.execute(
            "UPDATE pisos SET energia_local = MAX(5, energia_local - 2), comida_local = MAX(5, comida_local - 2) WHERE numero = ?",
            (piso_bajo,)
        )

    # 2. Aplicar efecto global en los 150 pisos para rumores recién revelados
    hora_abs_actual = nuevo_dia * 24 + nueva_hora
    rumores_por_aplicar = db.query_all(
        "SELECT id, texto, tipo_efecto FROM rumores WHERE COALESCE(visible_desde_hora, 0) <= ? AND COALESCE(efecto_aplicado, 0) = 0",
        (hora_abs_actual,)
    )
    efectos_aplicados = []
    for r in rumores_por_aplicar:
        ef = r.get("tipo_efecto") or clasificar_efecto_rumor(r["texto"])
        d_e, d_c, desc = aplicar_efecto_global_rumor(db, ef)
        elec = max(0, min(100, elec + d_e))
        comida = max(0, min(100, comida + d_c))
        db.execute("UPDATE rumores SET efecto_aplicado = 1 WHERE id = ?", (r["id"],))
        efectos_aplicados.append(f"• {desc}")

    # 3. Mover ocasionalmente a un agente 1 piso arriba o abajo
    if random.random() < 0.35:
        mover = db.query_one("SELECT id, piso_actual FROM agentes ORDER BY RANDOM() LIMIT 1")
        if mover:
            nuevo_piso = max(1, min(TOTAL_PISOS, mover["piso_actual"] + random.choice([-1, 1])))
            db.execute("UPDATE agentes SET piso_actual = ? WHERE id = ?", (nuevo_piso, mover["id"]))

    # 4. Elegir un agente y buscar compañeros en el mismo piso
    agente = db.query_one("SELECT * FROM agentes ORDER BY RANDOM() LIMIT 1")
    piso = db.query_one("SELECT * FROM pisos WHERE numero = ?", (agente["piso_actual"],))

    companero = db.query_one(
        "SELECT nombre, rol FROM agentes WHERE piso_actual = ? AND id != ? LIMIT 1",
        (piso["numero"], agente["id"])
    )

    # 5. Memoria corta: últimos 3 mensajes del piso
    historial = db.query_all(
        "SELECT agente_nombre, contenido FROM mensajes WHERE piso = ? ORDER BY id DESC LIMIT 3",
        (piso["numero"],)
    )
    contexto_chat = " | ".join([f"{h['agente_nombre']}: {h['contenido']}" for h in reversed(historial)])
    if not contexto_chat:
        contexto_chat = "Silencio en el pasillo."

    if companero:
        contexto_chat += f" (En este piso también está {companero['nombre']}, {companero['rol']}.)"

    # 6. Rumores activos del Silo (solo los que ya cumplieron 1 hora)
    rumores_activos = db.query_all(
        "SELECT id, texto FROM rumores WHERE COALESCE(visible_desde_hora, 0) <= ? ORDER BY RANDOM() LIMIT 3",
        (hora_abs_actual,)
    )
    if rumores_activos:
        contexto_rumores = " | ".join([r["texto"] for r in rumores_activos])
    else:
        contexto_rumores = "Ninguno aún, solo viejas historias sobre el Profeta Perdido."

    # 7. Llamada a Gemini
    try:
        decision = pensar_agente(agente, piso, {
            "dia": nuevo_dia,
            "hora": nueva_hora,
            "electricidad_total": elec,
            "comida_total": comida,
        }, contexto_chat, contexto_rumores)
    except Exception as e:
        db.close()
        return jsonify({"ok": False, "error": str(e)}), 500

    accion = decision.get("accion", "hablar")
    mensaje = decision.get("mensaje", "Revisando el sector.")
    nuevo_rumor = decision.get("nuevo_rumor", "")

    # 8. Aplicar efectos de la acción (global + local)
    nuevo_estado_piso = "charla" if accion in ("hablar", "rezar") else "normal"
    e_local = piso["energia_local"]
    c_local = piso["comida_local"]

    if accion == "reparar":
        elec = min(100, elec + 5)
        e_local = min(100, e_local + 8)
    elif accion == "cocinar":
        comida = min(100, comida + 5)
        c_local = min(100, c_local + 8)
        db.execute("UPDATE agentes SET hambre = MAX(0, hambre - 25) WHERE id = ?", (agente["id"],))
    elif accion == "descansar":
        db.execute("UPDATE agentes SET energia = MIN(100, energia + 30) WHERE id = ?", (agente["id"],))
    elif accion == "rezar":
        db.execute("UPDATE agentes SET energia = MIN(100, energia + 10) WHERE id = ?", (agente["id"],))

    if elec < 25 or comida < 25 or e_local < 25 or c_local < 25:
        nuevo_estado_piso = "alerta"

    # 9. Guardar o propagar rumores
    if nuevo_rumor:
        tipo_efecto_nuevo = clasificar_efecto_rumor(nuevo_rumor)
        db.execute(
            """INSERT INTO rumores (texto, piso_origen, creado_por, dia, hora, visible_desde_hora, tipo_efecto, efecto_aplicado)
               VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
            (nuevo_rumor, piso["numero"], agente["nombre"], nuevo_dia, nueva_hora, hora_abs_actual + 1, tipo_efecto_nuevo),
        )
    elif rumores_activos and accion in ("hablar", "rezar"):
        rumor_propagar = random.choice(rumores_activos)
        db.execute("UPDATE rumores SET menciones = menciones + 1 WHERE id = ?", (rumor_propagar["id"],))

    db.execute(
        "UPDATE estado_silo SET dia = ?, hora = ?, electricidad_total = ?, comida_total = ? WHERE id = 1",
        (nuevo_dia, nueva_hora, elec, comida),
    )
    db.execute(
        "UPDATE pisos SET estado = ?, energia_local = ?, comida_local = ? WHERE numero = ?",
        (nuevo_estado_piso, e_local, c_local, piso["numero"])
    )
    db.execute(
        """INSERT INTO mensajes (piso, agente_nombre, accion, contenido, dia, hora)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (piso["numero"], agente["nombre"], accion, mensaje, nuevo_dia, nueva_hora),
    )

    db.commit()
    db.close()

    # 10. Enviar notificación a Telegram
    texto_notif = (
        f"🏢 SILO 150 | Día {nuevo_dia} · {nueva_hora:02d}:00\n"
        f"📍 Piso {piso['numero']} ({piso['tipo']}) · Servicios: ⚡{e_local}% 🍲{c_local}%\n"
        f"👤 {agente['nombre']} [{accion.upper()}]\n"
        f"💬 {mensaje}"
    )
    if nuevo_rumor:
        texto_notif += f"\n\n🗣 Nuevo rumor: {nuevo_rumor}"
    if efectos_aplicados:
        texto_notif += "\n\n🌍 Efecto en todo el Silo:\n" + "\n".join(efectos_aplicados)
    texto_notif += f"\nGlobal -> ⚡ {elec}%  |  🍲 {comida}%"
    enviar_notificacion(texto_notif)

    return jsonify({
        "ok": True,
        "piso": piso["numero"],
        "agente": agente["nombre"],
        "accion": accion,
        "mensaje": mensaje,
        "nuevo_rumor": nuevo_rumor,
        "efectos_aplicados": efectos_aplicados
    })


if __name__ == "__main__":
    app.run(debug=True, port=5000)