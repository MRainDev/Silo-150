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
                "INSERT INTO pisos (numero, tipo, estado) VALUES (?, ?, 'normal')",
                (n, tipo)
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
    rumores = db.query_all("SELECT * FROM rumores ORDER BY menciones DESC, id DESC LIMIT 10")
    db.close()
    return jsonify({"silo": silo, "pisos": pisos, "ultimos": ultimos, "rumores": rumores})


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


@app.route("/tick", methods=["POST", "GET"])
def tick():
    if CRON_SECRET:
        token = request.args.get("key") or request.headers.get("X-Cron-Key")
        if token != CRON_SECRET:
            return jsonify({"ok": False, "error": "No autorizado"}), 401

    db = DB()
    silo = db.query_one("SELECT * FROM estado_silo WHERE id = 1")

    # 1. Lógica determinista
    nueva_hora = silo["hora"] + 1
    nuevo_dia = silo["dia"]
    if nueva_hora >= 24:
        nueva_hora = 0
        nuevo_dia += 1

    elec = max(0, min(100, silo["electricidad_total"] - random.randint(0, 2)))
    comida = max(0, min(100, silo["comida_total"] - random.randint(0, 2)))

    db.execute("UPDATE agentes SET hambre = MIN(100, hambre + 2), energia = MAX(0, energia - 3)")

    # 2. Mover ocasionalmente a un agente 1 piso arriba o abajo
    if random.random() < 0.35:
        mover = db.query_one("SELECT id, piso_actual FROM agentes ORDER BY RANDOM() LIMIT 1")
        if mover:
            nuevo_piso = max(1, min(TOTAL_PISOS, mover["piso_actual"] + random.choice([-1, 1])))
            db.execute("UPDATE agentes SET piso_actual = ? WHERE id = ?", (nuevo_piso, mover["id"]))

    # 3. Elegir un agente y buscar compañeros en el mismo piso
    agente = db.query_one("SELECT * FROM agentes ORDER BY RANDOM() LIMIT 1")
    piso = db.query_one("SELECT * FROM pisos WHERE numero = ?", (agente["piso_actual"],))

    companero = db.query_one(
        "SELECT nombre, rol FROM agentes WHERE piso_actual = ? AND id != ? LIMIT 1",
        (piso["numero"], agente["id"])
    )

    # 4. Memoria corta: últimos 3 mensajes del piso
    historial = db.query_all(
        "SELECT agente_nombre, contenido FROM mensajes WHERE piso = ? ORDER BY id DESC LIMIT 3",
        (piso["numero"],)
    )
    contexto_chat = " | ".join([f"{h['agente_nombre']}: {h['contenido']}" for h in reversed(historial)])
    if not contexto_chat:
        contexto_chat = "Silencio en el pasillo."

    if companero:
        contexto_chat += f" (En este piso también está {companero['nombre']}, {companero['rol']}.)"

    # 5. Rumores activos del Silo
    rumores_activos = db.query_all("SELECT id, texto FROM rumores ORDER BY RANDOM() LIMIT 3")
    if rumores_activos:
        contexto_rumores = " | ".join([r["texto"] for r in rumores_activos])
    else:
        contexto_rumores = "Ninguno aún, solo viejas historias sobre el Profeta Perdido."

    # 6. Llamada a Gemini Flash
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

    # 7. Aplicar efectos de la acción
    nuevo_estado_piso = "charla" if accion in ("hablar", "rezar") else "normal"
    if accion == "reparar":
        elec = min(100, elec + 5)
    elif accion == "cocinar":
        comida = min(100, comida + 5)
        db.execute("UPDATE agentes SET hambre = MAX(0, hambre - 25) WHERE id = ?", (agente["id"],))
    elif accion == "descansar":
        db.execute("UPDATE agentes SET energia = MIN(100, energia + 30) WHERE id = ?", (agente["id"],))
    elif accion == "rezar":
        db.execute("UPDATE agentes SET energia = MIN(100, energia + 10) WHERE id = ?", (agente["id"],))

    if elec < 25 or comida < 25:
        nuevo_estado_piso = "alerta"

    # 8. Guardar o propagar rumores
    if nuevo_rumor:
        db.execute(
            """INSERT INTO rumores (texto, piso_origen, creado_por, dia, hora)
               VALUES (?, ?, ?, ?, ?)""",
            (nuevo_rumor, piso["numero"], agente["nombre"], nuevo_dia, nueva_hora),
        )
    elif rumores_activos and accion in ("hablar", "rezar"):
        rumor_propagar = random.choice(rumores_activos)
        db.execute("UPDATE rumores SET menciones = menciones + 1 WHERE id = ?", (rumor_propagar["id"],))

    db.execute(
        "UPDATE estado_silo SET dia = ?, hora = ?, electricidad_total = ?, comida_total = ? WHERE id = 1",
        (nuevo_dia, nueva_hora, elec, comida),
    )
    db.execute("UPDATE pisos SET estado = ? WHERE numero = ?", (nuevo_estado_piso, piso["numero"]))
    db.execute(
        """INSERT INTO mensajes (piso, agente_nombre, accion, contenido, dia, hora)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (piso["numero"], agente["nombre"], accion, mensaje, nuevo_dia, nueva_hora),
    )

    db.commit()
    db.close()

    # 9. Enviar notificación a Telegram
    texto_notif = (
        f"🏢 SILO 150 | Día {nuevo_dia} · {nueva_hora:02d}:00\n"
        f"📍 Piso {piso['numero']} ({piso['tipo']})\n"
        f"👤 {agente['nombre']} [{accion.upper()}]\n"
        f"💬 {mensaje}"
    )
    if nuevo_rumor:
        texto_notif += f"\n\n🗣 Nuevo rumor: {nuevo_rumor}"
    texto_notif += f"\n⚡ {elec}%  |  🍲 {comida}%"
    enviar_notificacion(texto_notif)

    return jsonify({
        "ok": True,
        "piso": piso["numero"],
        "agente": agente["nombre"],
        "accion": accion,
        "mensaje": mensaje,
        "nuevo_rumor": nuevo_rumor
    })


if __name__ == "__main__":
    app.run(debug=True, port=5000)