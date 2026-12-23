import os
import json
import time
import random
import sqlite3
import threading
import urllib.request
import urllib.error
from flask import Flask, jsonify, render_template, request
from simulation import pensar_agente

app = Flask(__name__)
DB_PATH = os.environ.get("DB_PATH", "silo.db")
TURSO_URL = os.environ.get("TURSO_DATABASE_URL")
TURSO_TOKEN = os.environ.get("TURSO_AUTH_TOKEN")
CRON_SECRET = os.environ.get("CRON_SECRET")
TELEGRAM_BOT_TOKEN = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
TELEGRAM_CHAT_ID = (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
TOTAL_PISOS = 150

# Caché ligero en memoria para /api/estado (15 segundos)
_CACHE_ESTADO = {"data": None, "ts": 0.0}
CACHE_TTL_SEG = 15.0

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
SECTAS = [
    "Ortodoxos del Profeta",
    "Reformistas del Ducto",
    "Culto Apocalíptico",
    "Escépticos"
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
    """Capa unificada compatible con Turso (/v2/pipeline directo) y SQLite local."""
    def __init__(self):
        self.es_turso = bool(TURSO_URL and TURSO_TOKEN)
        if self.es_turso:
            self.url = TURSO_URL.replace("libsql://", "https://").rstrip("/") + "/v2/pipeline"
            self.conn = None
        else:
            self.conn = sqlite3.connect(DB_PATH)
            self.conn.row_factory = sqlite3.Row

    @staticmethod
    def _encode_arg(val):
        if val is None:
            return {"type": "null"}
        if isinstance(val, bool):
            return {"type": "integer", "value": "1" if val else "0"}
        if isinstance(val, int):
            return {"type": "integer", "value": str(val)}
        if isinstance(val, float):
            return {"type": "float", "value": val}
        return {"type": "text", "value": str(val)}

    @staticmethod
    def _decode_val(cell):
        t = cell.get("type")
        if t == "null":
            return None
        if t == "integer":
            return int(cell["value"])
        if t == "float":
            return float(cell["value"])
        return cell.get("value")

    def _turso_exec(self, sql, params=()):
        stmt = {"sql": sql}
        if params:
            stmt["args"] = [self._encode_arg(p) for p in params]

        body = json.dumps({
            "requests": [
                {"type": "execute", "stmt": stmt},
                {"type": "close"}
            ]
        }).encode("utf-8")

        req = urllib.request.Request(
            self.url,
            data=body,
            headers={
                "Authorization": f"Bearer {TURSO_TOKEN}",
                "Content-Type": "application/json"
            }
        )
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read().decode("utf-8"))

        res = data["results"][0]
        if res.get("type") == "error":
            err_msg = res.get("error", {}).get("message", "Error SQL en Turso")
            raise RuntimeError(err_msg)
        return res["response"]["result"]

    def query_all(self, sql, params=()):
        if self.es_turso:
            result = self._turso_exec(sql, params)
            cols = [c["name"] for c in result.get("cols", [])]
            return [
                {cols[i]: self._decode_val(cell) for i, cell in enumerate(row)}
                for row in result.get("rows", [])
            ]
        rows = self.conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def query_one(self, sql, params=()):
        rows = self.query_all(sql, params)
        return rows[0] if rows else None

    def execute(self, sql, params=()):
        if self.es_turso:
            self._turso_exec(sql, params)
        else:
            self.conn.execute(sql, params)

    def commit(self):
        if not self.es_turso and self.conn:
            self.conn.commit()

    def close(self):
        if not self.es_turso and self.conn:
            self.conn.close()


def invalidar_cache():
    _CACHE_ESTADO["data"] = None
    _CACHE_ESTADO["ts"] = 0.0


def autorizar() -> bool:
    if not CRON_SECRET:
        return True
    token = request.args.get("key") or request.headers.get("X-Cron-Key")
    return token == CRON_SECRET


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
    ratio = (numero - 1) / (TOTAL_PISOS - 1)
    factor = 1.0 - (ratio * 0.65)
    return max(0, min(100, int(round(elec_global * factor))))


def calcular_comida_base(numero: int) -> int:
    ratio = (numero - 1) / (TOTAL_PISOS - 1)
    return max(10, min(100, int(round(98 - ratio * 75))))


def sincronizar_energia_pisos(db, elec_global: int):
    db.execute(
        """UPDATE pisos
           SET energia_local = MIN(100, MAX(0, CAST(ROUND(
               ? * (1.0 - ((numero - 1.0) / ?) * 0.65)
           ) AS INTEGER)))""",
        (elec_global, TOTAL_PISOS - 1)
    )


def clasificar_relacion(afinidad: int) -> str:
    if afinidad >= 70:
        return "Vínculo profundo / Pareja o hermano"
    if afinidad >= 35:
        return "Amigo / Aliado"
    if afinidad >= 10:
        return "Simpatía"
    if afinidad <= -60:
        return "Enemigo jurado"
    if afinidad <= -25:
        return "Rival"
    if afinidad <= -10:
        return "Desconfianza"
    return "Conocido"


def obtener_relacion(db, id1: int, id2: int) -> dict:
    a, b = (id1, id2) if id1 < id2 else (id2, id1)
    row = db.query_one("SELECT * FROM relaciones WHERE agente_a = ? AND agente_b = ?", (a, b))
    return row or {"agente_a": a, "agente_b": b, "afinidad": 0, "tipo": "Conocido", "recuerdo": ""}


def actualizar_relacion(db, id1: int, id2: int, delta: int, recuerdo: str) -> dict:
    a, b = (id1, id2) if id1 < id2 else (id2, id1)
    actual = obtener_relacion(db, a, b)
    nueva_af = max(-100, min(100, actual["afinidad"] + delta))
    nuevo_tipo = clasificar_relacion(nueva_af)
    nuevo_rec = (recuerdo or actual["recuerdo"] or "").strip()[:120]
    existe = db.query_one("SELECT 1 FROM relaciones WHERE agente_a = ? AND agente_b = ?", (a, b))
    if existe:
        db.execute(
            "UPDATE relaciones SET afinidad = ?, tipo = ?, recuerdo = ?, actualizado_en = CURRENT_TIMESTAMP WHERE agente_a = ? AND agente_b = ?",
            (nueva_af, nuevo_tipo, nuevo_rec, a, b)
        )
    else:
        db.execute(
            "INSERT INTO relaciones (agente_a, agente_b, afinidad, tipo, recuerdo) VALUES (?, ?, ?, ?, ?)",
            (a, b, nueva_af, nuevo_tipo, nuevo_rec)
        )
    return {"afinidad": nueva_af, "tipo": nuevo_tipo, "recuerdo": nuevo_rec}


def clasificar_efecto_rumor(texto: str) -> str:
    bajo = (texto or "").lower()
    if any(p in bajo for p in ("apagón", "apagon", "luz", "eléctric", "electric", "generador", "turbina", "corte")):
        return "energia"
    if any(p in bajo for p in ("comida", "agua", "hambre", "ración", "racion", "hidropon", "sequía", "cocina")):
        return "comida"
    if any(p in bajo for p in ("profeta", "milagro", "fe", "salvación", "bendición", "cántico", "sacerdote", "paz")):
        return "fe"
    if any(p in bajo for p in ("revuelta", "consejo", "poder", "hermandad", "conspir", "ley", "polític")):
        return "politica"
    if any(p in bajo for p in ("muerte", "peligro", "fuego", "colapso", "falla", "pánico", "ataque")):
        return "panico"
    return "tension"


def aplicar_efecto_global_rumor(db, tipo_efecto: str, elec: int, comida: int, orden: int, fe: int):
    if tipo_efecto == "energia":
        elec = max(5, elec - 6)
        sincronizar_energia_pisos(db, elec)
        db.execute("UPDATE pisos SET estado = 'alerta' WHERE numero > 80")
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 5) WHERE COALESCE(vivo, 1) = 1")
        resumen = "⚡ Cae la energía global y arrastra los 150 pisos."
    elif tipo_efecto == "comida":
        comida = max(5, comida - 6)
        db.execute("UPDATE pisos SET comida_local = MAX(5, comida_local - 5), estado = 'alerta'")
        db.execute("UPDATE agentes SET hambre = MIN(100, hambre + 6) WHERE COALESCE(vivo, 1) = 1")
        resumen = "🍲 Racionamiento de comida en todos los pisos."
    elif tipo_efecto == "fe":
        elec = min(100, elec + 2)
        comida = min(100, comida + 2)
        orden = min(100, orden + 5)
        fe = min(100, fe + 6)
        sincronizar_energia_pisos(db, elec)
        db.execute("UPDATE pisos SET comida_local = MIN(100, comida_local + 3), estado = 'charla'")
        db.execute("UPDATE agentes SET energia = MIN(100, energia + 10), devocion = MIN(100, devocion + 4) WHERE COALESCE(vivo, 1) = 1")
        resumen = "✨ La fe en el Profeta Perdido calma y fortalece el Silo."
    elif tipo_efecto == "politica":
        orden = max(0, orden - 8)
        db.execute("UPDATE pisos SET estado = 'charla'")
        resumen = "⚖️ Tensión política entre el Consejo y los estratos bajos."
    elif tipo_efecto == "panico":
        elec = max(5, elec - 3)
        orden = max(0, orden - 5)
        fe = max(0, fe - 4)
        sincronizar_energia_pisos(db, elec)
        db.execute("UPDATE pisos SET estado = 'alerta'")
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 8) WHERE COALESCE(vivo, 1) = 1")
        resumen = "🚨 El pánico sacude los 150 pisos."
    else:
        db.execute("UPDATE pisos SET estado = 'charla'")
        resumen = "💬 Murmullos recorren todos los sectores."
    return elec, comida, orden, fe, resumen


def _enviar_telegram_sync(texto: str):
    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID):
        return
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        payload = json.dumps({"chat_id": TELEGRAM_CHAT_ID, "text": texto}).encode("utf-8")
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=8):
            pass
    except Exception as e:
        print(f"Error enviando notificación a Telegram: {e}")


def enviar_notificacion(texto: str):
    """Envía a Telegram en segundo plano para no bloquear HTTP."""
    if TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID:
        threading.Thread(target=_enviar_telegram_sync, args=(texto,), daemon=True).start()


def registrar_accion_web(db, tipo: str, descripcion: str, dia: int, hora: int):
    db.execute(
        "INSERT INTO acciones_web (tipo, descripcion, dia, hora) VALUES (?, ?, ?, ?)",
        (tipo, descripcion, dia, hora)
    )


def init_db():
    db = DB()
    if os.path.exists("schema.sql"):
        with open("schema.sql", "r", encoding="utf-8") as f:
            for sql in (s.strip() for s in f.read().split(";") if s.strip()):
                db.execute(sql)

    db.execute("""
        CREATE TABLE IF NOT EXISTS relaciones (
            agente_a INTEGER NOT NULL,
            agente_b INTEGER NOT NULL,
            afinidad INTEGER DEFAULT 0,
            tipo TEXT DEFAULT 'Conocido',
            recuerdo TEXT DEFAULT '',
            actualizado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (agente_a, agente_b)
        )
    """)

    migraciones = [
        "ALTER TABLE estado_silo ADD COLUMN orden_politico INTEGER DEFAULT 70",
        "ALTER TABLE estado_silo ADD COLUMN fe_global INTEGER DEFAULT 65",
        "ALTER TABLE estado_silo ADD COLUMN bajas INTEGER DEFAULT 0",
        "ALTER TABLE pisos ADD COLUMN estrato TEXT DEFAULT 'Medio'",
        "ALTER TABLE agentes ADD COLUMN rango TEXT DEFAULT 'Ciudadano'",
        "ALTER TABLE agentes ADD COLUMN faccion TEXT DEFAULT 'Iglesia del Profeta Perdido'",
        "ALTER TABLE agentes ADD COLUMN secta TEXT DEFAULT 'Ortodoxos del Profeta'",
        "ALTER TABLE agentes ADD COLUMN devocion INTEGER DEFAULT 60",
        "ALTER TABLE agentes ADD COLUMN vivo INTEGER DEFAULT 1",
        "ALTER TABLE agentes ADD COLUMN salud INTEGER DEFAULT 100",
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
            tipo = "Generador" if n >= 140 else "Hidroponia" if n % 10 == 0 else "Cocina" if n % 5 == 0 else "Vivienda"
            db.execute(
                """INSERT INTO pisos (numero, tipo, estado, energia_local, comida_local, estrato)
                   VALUES (?, ?, 'normal', ?, ?, ?)""",
                (n, tipo, calcular_energia_desde_global(n, elec_global), calcular_comida_base(n), estrato_de_piso(n))
            )
    else:
        db.execute("""
            UPDATE pisos SET estrato = CASE
                WHEN numero <= 50 THEN 'Alto'
                WHEN numero <= 100 THEN 'Medio'
                ELSE 'Marginado'
            END
        """)

    total_agentes = db.query_one("SELECT COUNT(*) AS total FROM agentes")["total"]
    if total_agentes == 0:
        for n in range(1, TOTAL_PISOS + 1):
            objetivo = 2 if (n <= 5 or n >= 145 or n % 25 == 0) else 1
            for i in range(objetivo):
                db.execute(
                    """INSERT INTO agentes (nombre, rol, rango, faccion, secta, devocion, piso_actual, hambre, energia, salud, vivo, rasgo)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 100, 1, ?)""",
                    (
                        f"{random.choice(NOMBRES)}-{n}{'' if i == 0 else 'B'}",
                        random.choice(ROLES),
                        rango_por_estrato(n),
                        random.choice(FACCIONES),
                        random.choice(SECTAS),
                        random.randint(35, 90),
                        n,
                        random.randint(10, 35),
                        random.randint(60, 95),
                        random.choice(RASGOS),
                    ),
                )

    sincronizar_energia_pisos(db, elec_global)
    db.commit()
    db.close()
    invalidar_cache()


# Solo corre init_db() automáticamente si usas SQLite local o si defines AUTO_INIT_DB=1
if not (TURSO_URL and TURSO_TOKEN) or os.environ.get("AUTO_INIT_DB") == "1":
    init_db()


@app.route("/admin/init", methods=["POST", "GET"])
def admin_init():
    if not autorizar():
        return jsonify({"ok": False, "error": "No autorizado"}), 401
    try:
        init_db()
        return jsonify({"ok": True, "msg": "Base de datos inicializada/migrada."})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/admin/check-turso")
def check_turso():
    if not autorizar():
        return jsonify({"ok": False, "error": "No autorizado"}), 401
    if not (TURSO_URL and TURSO_TOKEN):
        return jsonify({"ok": False, "error": "Faltan TURSO_DATABASE_URL o TURSO_AUTH_TOKEN"})
    db = DB()
    try:
        res = db.query_one("SELECT 1 AS ok")
        db.close()
        return jsonify({"ok": True, "result": res})
    except Exception as e:
        db.close()
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/estado")
def api_estado():
    ahora = time.time()
    if _CACHE_ESTADO["data"] is not None and (ahora - _CACHE_ESTADO["ts"]) < CACHE_TTL_SEG:
        return jsonify(_CACHE_ESTADO["data"])

    db = DB()
    silo = db.query_one("SELECT * FROM estado_silo WHERE id = 1")
    pisos = db.query_all("SELECT * FROM pisos ORDER BY numero ASC")
    ultimos = db.query_all("SELECT * FROM mensajes ORDER BY id DESC LIMIT 12")
    rumores = db.query_all("SELECT * FROM rumores ORDER BY id DESC LIMIT 15")
    conteo_rows = db.query_all(
        "SELECT piso_actual, COUNT(*) AS total FROM agentes WHERE COALESCE(vivo, 1) = 1 GROUP BY piso_actual"
    )
    agentes_por_piso = {r["piso_actual"]: r["total"] for r in conteo_rows}
    db.close()

    payload = {
        "silo": silo,
        "hora_abs": silo["dia"] * 24 + silo["hora"],
        "pisos": pisos,
        "ultimos": ultimos,
        "rumores": rumores,
        "agentes_por_piso": agentes_por_piso
    }
    _CACHE_ESTADO["data"] = payload
    _CACHE_ESTADO["ts"] = ahora
    return jsonify(payload)


@app.route("/api/piso/<int:numero>")
def api_piso(numero):
    db = DB()
    piso = db.query_one("SELECT * FROM pisos WHERE numero = ?", (numero,))
    if not piso:
        db.close()
        return jsonify({"error": "Piso no encontrado"}), 404

    agentes = db.query_all(
        "SELECT * FROM agentes WHERE piso_actual = ? AND COALESCE(vivo, 1) = 1", (numero,)
    )
    mensajes = db.query_all(
        "SELECT * FROM mensajes WHERE piso = ? ORDER BY id DESC LIMIT 30", (numero,)
    )

    relaciones = []
    if len(agentes) >= 2:
        for i in range(len(agentes)):
            for j in range(i + 1, len(agentes)):
                rel = obtener_relacion(db, agentes[i]["id"], agentes[j]["id"])
                if rel["afinidad"] != 0 or rel["recuerdo"]:
                    relaciones.append({"a": agentes[i]["nombre"], "b": agentes[j]["nombre"], **rel})

    db.close()
    return jsonify({"piso": piso, "agentes": agentes, "mensajes": mensajes, "relaciones": relaciones})


@app.route("/api/rumor", methods=["POST"])
def crear_rumor_profeta():
    if not autorizar():
        return jsonify({"ok": False, "error": "No autorizado"}), 401

    data = request.get_json(silent=True) or {}
    texto = (data.get("texto") or "").strip()
    if not texto:
        return jsonify({"ok": False, "error": "Escribe un rumor primero"}), 400

    try:
        piso_origen = max(1, min(TOTAL_PISOS, int(data.get("piso_origen", 148))))
    except (ValueError, TypeError):
        piso_origen = 148

    db = DB()
    silo = db.query_one("SELECT * FROM estado_silo WHERE id = 1")
    visible_desde = silo["dia"] * 24 + silo["hora"] + 1
    tipo_efecto = clasificar_efecto_rumor(texto)

    db.execute(
        """INSERT INTO rumores (texto, piso_origen, creado_por, dia, hora, visible_desde_hora, tipo_efecto, efecto_aplicado)
           VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
        (texto, piso_origen, "Profeta Perdido", silo["dia"], silo["hora"], visible_desde, tipo_efecto),
    )
    registrar_accion_web(db, "RUMOR", f'Susurro del Profeta (P{piso_origen}): "{texto}"', silo["dia"], silo["hora"])
    db.commit()
    db.close()
    invalidar_cache()

    enviar_notificacion(
        f"🕸 ACCIÓN WEB — RUMOR | Día {silo['dia']} · {silo['hora']:02d}:00\n"
        f"📍 Piso {piso_origen}\n"
        f"🗣 \"{texto}\"\n"
        f"⏳ Se revelará en la próxima hora."
    )
    return jsonify({"ok": True, "tipo_efecto": tipo_efecto, "visible_desde_hora": visible_desde})


@app.route("/api/evento", methods=["POST"])
def ejecutar_evento_fisico():
    if not autorizar():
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
    fe = silo.get("fe_global", 65)

    if tipo == "apagon":
        elec = max(5, elec - 35)
        sincronizar_energia_pisos(db, elec)
        db.execute("UPDATE pisos SET estado = 'alerta'")
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 15) WHERE COALESCE(vivo, 1) = 1")
        orden = max(0, orden - 10)
        fe = max(0, fe - 4)
        piso_log, tipo_rumor = 145, "energia"
        desc = "⚡ FALLA CRÍTICA: Sobrecarga eléctrica masiva. Todas las plantas dependen de la red caída."
    elif tipo == "podrir_comida":
        comida = max(5, comida - 40)
        db.execute("UPDATE pisos SET comida_local = MAX(5, comida_local - 40), estado = 'alerta'")
        db.execute("UPDATE agentes SET hambre = MIN(100, hambre + 20) WHERE COALESCE(vivo, 1) = 1")
        orden = max(0, orden - 12)
        piso_log, tipo_rumor = 10, "comida"
        desc = "☣️ CONTAMINACIÓN: Las reservas de comida e hidroponía se pudrieron en todo el Silo."
    elif tipo == "sabotear_generadores":
        elec = max(5, elec - 25)
        sincronizar_energia_pisos(db, elec)
        db.execute("UPDATE pisos SET estado = 'alerta' WHERE numero >= 140")
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 20) WHERE piso_actual >= 140 AND COALESCE(vivo, 1) = 1")
        orden = max(0, orden - 8)
        piso_log, tipo_rumor = 145, "energia"
        desc = "💥 SABOTAJE EN GENERADORES (140–150): La producción global cayó y se requieren reparaciones."
    elif tipo == "cortar_piso":
        db.execute("UPDATE pisos SET comida_local = 5, estado = 'alerta' WHERE numero = ?", (piso_num,))
        db.execute(
            "UPDATE agentes SET energia = MAX(0, energia - 20), hambre = MIN(100, hambre + 15) WHERE piso_actual = ? AND COALESCE(vivo, 1) = 1",
            (piso_num,)
        )
        piso_log, tipo_rumor = piso_num, "politica"
        desc = f"🔒 AISLAMIENTO POLÍTICO: El Consejo cortó suministros y aisló el Piso {piso_num}."
    elif tipo == "bendicion":
        elec = min(100, elec + 25)
        comida = min(100, comida + 25)
        orden = min(100, orden + 12)
        fe = min(100, fe + 10)
        sincronizar_energia_pisos(db, elec)
        db.execute("UPDATE pisos SET comida_local = MIN(100, comida_local + 25), estado = 'charla'")
        db.execute("UPDATE agentes SET energia = MIN(100, energia + 20), hambre = MAX(0, hambre - 20), salud = MIN(100, salud + 15) WHERE COALESCE(vivo, 1) = 1")
        piso_log, tipo_rumor = 1, "fe"
        desc = "✨ MILAGRO DEL PROFETA: La energía global y las reservas se restauraron súbitamente."
    else:
        db.close()
        return jsonify({"ok": False, "error": "Tipo de evento no válido"}), 400

    db.execute(
        "UPDATE estado_silo SET electricidad_total = ?, comida_total = ?, orden_politico = ?, fe_global = ? WHERE id = 1",
        (elec, comida, orden, fe)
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
    invalidar_cache()

    enviar_notificacion(
        f"🛠 ACCIÓN WEB — CONTROL FÍSICO | Día {dia} · {hora:02d}:00\n"
        f"{desc}\n"
        f"Global -> ⚡ {elec}% | 🍲 {comida}% | ⚖️ Orden {orden}% | 🙏 Fe {fe}%"
    )
    return jsonify({"ok": True, "descripcion": desc, "elec": elec, "comida": comida, "orden": orden, "fe": fe})


@app.route("/tick", methods=["POST", "GET"])
def tick():
    if not autorizar():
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
    fe = silo.get("fe_global", 65)
    bajas_total = silo.get("bajas", 0)
    hora_abs_actual = nuevo_dia * 24 + nueva_hora

    db.execute("""
        UPDATE agentes SET
            hambre = MIN(100, hambre + CASE
                WHEN piso_actual <= 50 THEN 1
                WHEN piso_actual <= 100 THEN 2
                ELSE 4 END + CASE
                WHEN piso_actual IN (SELECT numero FROM pisos WHERE energia_local <= 15 OR comida_local <= 15) THEN 6
                ELSE 0 END),
            energia = MAX(0, energia - CASE
                WHEN piso_actual <= 50 THEN 1
                WHEN piso_actual <= 100 THEN 3
                ELSE 5 END),
            salud = MIN(100, MAX(0, salud + CASE
                WHEN piso_actual IN (SELECT numero FROM pisos WHERE energia_local <= 15 OR comida_local <= 15) THEN -12
                WHEN (hambre >= 90 OR energia <= 5) THEN -10
                WHEN piso_actual IN (SELECT numero FROM pisos WHERE energia_local >= 50 AND comida_local >= 50) THEN 3
                ELSE 0 END))
        WHERE COALESCE(vivo, 1) = 1
    """)

    db.execute("UPDATE pisos SET comida_local = MAX(0, comida_local - 2)")

    muertos = db.query_all("""
        SELECT id, nombre, piso_actual, rango FROM agentes
        WHERE COALESCE(vivo, 1) = 1 AND (salud <= 0 OR (hambre >= 100 AND energia <= 0))
    """)
    bajas_tick = []
    for m in muertos:
        db.execute("UPDATE agentes SET vivo = 0 WHERE id = ?", (m["id"],))
        bajas_total += 1
        desc_muerte = f"💀 {m['nombre']} ({m.get('rango', '')}) ha muerto/desaparecido en el Piso {m['piso_actual']} por falta de recursos."
        bajas_tick.append(desc_muerte)
        db.execute(
            "INSERT INTO mensajes (piso, agente_nombre, accion, contenido, dia, hora) VALUES (?, ?, ?, ?, ?, ?)",
            (m["piso_actual"], "SISTEMA SILO", "alerta", desc_muerte, nuevo_dia, nueva_hora)
        )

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
        elec, comida, orden, fe, desc = aplicar_efecto_global_rumor(db, ef, elec, comida, orden, fe)
        db.execute("UPDATE rumores SET efecto_aplicado = 1 WHERE id = ?", (r["id"],))
        efectos_aplicados.append(f"• {desc}")

    agente = db.query_one("SELECT * FROM agentes WHERE COALESCE(vivo, 1) = 1 ORDER BY RANDOM() LIMIT 1")
    if not agente:
        db.commit()
        db.close()
        invalidar_cache()
        return jsonify({"ok": False, "error": "Todos los habitantes han muerto."}), 400

    piso = db.query_one("SELECT * FROM pisos WHERE numero = ?", (agente["piso_actual"],))
    companero = db.query_one(
        "SELECT * FROM agentes WHERE piso_actual = ? AND id != ? AND COALESCE(vivo, 1) = 1 ORDER BY RANDOM() LIMIT 1",
        (piso["numero"], agente["id"])
    )
    relacion = obtener_relacion(db, agente["id"], companero["id"]) if companero else None

    historial = db.query_all(
        "SELECT agente_nombre, contenido FROM mensajes WHERE piso = ? ORDER BY id DESC LIMIT 2",
        (piso["numero"],)
    )
    contexto_chat = " | ".join([f"{h['agente_nombre']}: {h['contenido'][:70]}" for h in reversed(historial)]) or "Silencio."

    rumores_activos = db.query_all(
        "SELECT id, texto FROM rumores WHERE COALESCE(visible_desde_hora, 0) <= ? ORDER BY RANDOM() LIMIT 2",
        (hora_abs_actual,)
    )
    contexto_rumores = " | ".join([r["texto"][:80] for r in rumores_activos]) if rumores_activos else "Solo escrituras del Profeta."

    decision = pensar_agente(
        agente,
        piso,
        {
            "dia": nuevo_dia,
            "hora": nueva_hora,
            "electricidad_total": elec,
            "comida_total": comida,
            "orden_politico": orden,
            "fe_global": fe,
        },
        contexto_chat,
        contexto_rumores,
        companero=companero,
        relacion=relacion
    )

    accion = decision["accion"]
    mensaje = decision["mensaje"]
    respuesta_companero = decision.get("respuesta_companero", "")
    nuevo_rumor = decision.get("nuevo_rumor", "")
    c_local = piso["comida_local"]
    nuevo_estado_piso = "charla" if accion in ("hablar", "rezar", "predicar", "conspirar", "herejia") else "normal"
    eventos_cooperacion = []

    # 1. Bonus de trabajo en equipo si hay aliado (afinidad >= 35)
    es_equipo = bool(companero and relacion and relacion.get("afinidad", 0) >= 35)
    delta_extra_afinidad = 0

    if accion == "reparar":
        bonus_elec = 5 if es_equipo else 0
        elec = min(100, elec + 9 + bonus_elec)
        comida = max(0, comida - 2)
        c_local = max(0, c_local - 2)
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 5), hambre = MIN(100, hambre + 4), salud = MIN(100, salud + 5), devocion = MAX(0, MIN(100, devocion + ?)) WHERE id = ?", (decision.get("cambio_devocion", 0), agente["id"]))
        if es_equipo:
            delta_extra_afinidad += 3
            desc_eq = f"🛠️ Trabajo en equipo: {agente['nombre']} y {companero['nombre']} repararon juntos (+{bonus_elec}% red extra)."
            eventos_cooperacion.append(desc_eq)
            db.execute("INSERT INTO mensajes (piso, agente_nombre, accion, contenido, dia, hora) VALUES (?, ?, ?, ?, ?, ?)", (piso["numero"], "COOPERACIÓN", "reparar", desc_eq, nuevo_dia, nueva_hora))
    elif accion == "cocinar":
        bonus_com = 5 if es_equipo else 0
        bonus_local = 10 if es_equipo else 0
        elec = max(0, elec - 2)
        comida = min(100, comida + 9 + bonus_com)
        c_local = min(100, c_local + 18 + bonus_local)
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 2), hambre = MAX(0, hambre - 35), salud = MIN(100, salud + 10), devocion = MAX(0, MIN(100, devocion + ?)) WHERE id = ?", (decision.get("cambio_devocion", 0), agente["id"]))
        if es_equipo:
            delta_extra_afinidad += 3
            desc_eq = f"🍲 Cocina en equipo: {agente['nombre']} y {companero['nombre']} prepararon raciones extra (+{bonus_local}% local)."
            eventos_cooperacion.append(desc_eq)
            db.execute("INSERT INTO mensajes (piso, agente_nombre, accion, contenido, dia, hora) VALUES (?, ?, ?, ?, ?, ?)", (piso["numero"], "COOPERACIÓN", "cocinar", desc_eq, nuevo_dia, nueva_hora))
    elif accion == "descansar":
        elec = max(0, elec - 1)
        comida = max(0, comida - 2)
        c_local = max(0, c_local - 2)
        db.execute("UPDATE agentes SET energia = MIN(100, energia + 30), hambre = MIN(100, hambre + 4), salud = MIN(100, salud + 4), devocion = MAX(0, MIN(100, devocion + ?)) WHERE id = ?", (decision.get("cambio_devocion", 0), agente["id"]))
    elif accion == "rezar":
        elec = min(100, elec + 1)
        comida = min(100, comida + 1)
        orden = min(100, orden + 2)
        fe = min(100, fe + 3)
        c_local = min(100, c_local + 2)
        db.execute("UPDATE agentes SET energia = MIN(100, energia + 10), hambre = MAX(0, hambre - 2), devocion = MAX(0, MIN(100, devocion + ?)) WHERE id = ?", (decision.get("cambio_devocion", 0), agente["id"]))
    elif accion == "predicar":
        elec = max(0, elec - 1)
        orden = min(100, orden + 2)
        fe = min(100, fe + 5)
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 3), devocion = MAX(0, MIN(100, devocion + 6 + ?)) WHERE id = ?", (decision.get("cambio_devocion", 0), agente["id"]))
    elif accion == "herejia":
        orden = max(0, orden - 4)
        fe = max(0, fe - 6)
        nuevo_estado_piso = "alerta"
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 3), devocion = MAX(0, MIN(100, devocion - 8 + ?)) WHERE id = ?", (decision.get("cambio_devocion", 0), agente["id"]))
    elif accion == "conspirar":
        elec = max(0, elec - 1)
        comida = max(0, comida - 1)
        orden = max(0, orden - 5)
        nuevo_estado_piso = "alerta"
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 5), devocion = MAX(0, MIN(100, devocion + ?)) WHERE id = ?", (decision.get("cambio_devocion", 0), agente["id"]))
    else:
        elec = max(0, elec - 1)
        comida = max(0, comida - 1)
        c_local = max(0, c_local - 1)
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 4), hambre = MIN(100, hambre + 3), devocion = MAX(0, MIN(100, devocion + ?)) WHERE id = ?", (decision.get("cambio_devocion", 0), agente["id"]))

    # 2. Compartir comida / apoyo directo si el compañero está en crisis
    if companero and (companero.get("hambre", 0) >= 75 or companero.get("salud", 100) <= 45):
        if agente.get("hambre", 0) <= 55 and agente.get("energia", 0) >= 30:
            db.execute(
                "UPDATE agentes SET hambre = MAX(0, hambre - 25), salud = MIN(100, salud + 8) WHERE id = ?",
                (companero["id"],)
            )
            db.execute(
                "UPDATE agentes SET hambre = MIN(100, hambre + 8), energia = MAX(0, energia - 4) WHERE id = ?",
                (agente["id"],)
            )
            delta_extra_afinidad += 6
            desc_comp = f"🤝 {agente['nombre']} compartió sus raciones con {companero['nombre']}."
            eventos_cooperacion.append(desc_comp)
            db.execute(
                "INSERT INTO mensajes (piso, agente_nombre, accion, contenido, dia, hora) VALUES (?, ?, ?, ?, ?, ?)",
                (piso["numero"], "COOPERACIÓN", "hablar", desc_comp, nuevo_dia, nueva_hora)
            )

    rel_actualizada = None
    if companero:
        delta = decision.get("cambio_afinidad", 0) + delta_extra_afinidad
        if agente.get("secta") != companero.get("secta") and accion in ("predicar", "herejia"):
            delta -= 4
        rel_actualizada = actualizar_relacion(
            db, agente["id"], companero["id"], delta, decision.get("recuerdo_relacion", "")
        )

    # 3. Envío de suministros desde un piso con excedente a uno en hambruna
    if c_local >= 60:
        piso_hambruna = db.query_one(
            "SELECT numero, comida_local FROM pisos WHERE numero != ? AND comida_local <= 15 ORDER BY comida_local ASC LIMIT 1",
            (piso["numero"],)
        )
        if piso_hambruna:
            envio = 15
            c_local = max(0, c_local - envio)
            db.execute(
                "UPDATE pisos SET comida_local = MIN(100, comida_local + ?) WHERE numero = ?",
                (envio, piso_hambruna["numero"])
            )
            desc_envio = f"📦 Convoy de auxilio: Piso {piso['numero']} envió {envio}% de comida al Piso {piso_hambruna['numero']}."
            eventos_cooperacion.append(desc_envio)
            db.execute(
                "INSERT INTO mensajes (piso, agente_nombre, accion, contenido, dia, hora) VALUES (?, ?, ?, ?, ?, ?)",
                (piso_hambruna["numero"], "COOPERACIÓN", "cocinar", desc_envio, nuevo_dia, nueva_hora)
            )

    # 4. Migración / auxilio entre pisos si el actual está estable y sobra gente
    if companero and c_local >= 40 and piso["energia_local"] >= 30 and random.random() < 0.35:
        destino = db.query_one("""
            SELECT p.numero, p.comida_local FROM pisos p
            WHERE p.numero != ?
              AND (
                p.comida_local <= 15
                OR NOT EXISTS (
                    SELECT 1 FROM agentes a WHERE a.piso_actual = p.numero AND COALESCE(a.vivo, 1) = 1
                )
              )
            ORDER BY p.comida_local ASC, RANDOM()
            LIMIT 1
        """, (piso["numero"],))
        if destino:
            db.execute(
                "UPDATE agentes SET piso_actual = ? WHERE id = ?",
                (destino["numero"], agente["id"])
            )
            desc_mig = f"🚶 {agente['nombre']} bajó/subió del Piso {piso['numero']} al Piso {destino['numero']} para auxiliar el sector."
            eventos_cooperacion.append(desc_mig)
            db.execute(
                "INSERT INTO mensajes (piso, agente_nombre, accion, contenido, dia, hora) VALUES (?, ?, ?, ?, ?, ?)",
                (destino["numero"], "COOPERACIÓN", "hablar", desc_mig, nuevo_dia, nueva_hora)
            )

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
    elif rumores_activos and accion in ("hablar", "rezar", "predicar", "conspirar", "herejia"):
        rumor_propagar = random.choice(rumores_activos)
        db.execute("UPDATE rumores SET menciones = menciones + 1 WHERE id = ?", (rumor_propagar["id"],))

    db.execute(
        "UPDATE estado_silo SET dia = ?, hora = ?, electricidad_total = ?, comida_total = ?, orden_politico = ?, fe_global = ?, bajas = ? WHERE id = 1",
        (nuevo_dia, nueva_hora, elec, comida, orden, fe, bajas_total),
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
    salud_actual = db.query_one("SELECT salud FROM agentes WHERE id = ?", (agente["id"],))["salud"]
    db.commit()
    db.close()
    invalidar_cache()

    texto_notif = (
        f"🏢 SILO 150 | Día {nuevo_dia} · {nueva_hora:02d}:00\n"
        f"📍 Piso {piso['numero']} ({piso['tipo']} · {piso.get('estrato', estrato_de_piso(piso['numero']))})\n"
        f"👤 {agente['nombre']} [{agente.get('rango', '')} · {accion.upper()}]\n"
        f"🙏 Secta: {agente.get('secta', 'Ortodoxos del Profeta')}\n"
        f"💬 {mensaje}"
    )
    if companero and respuesta_companero:
        texto_notif += f"\n↩️ {companero['nombre']}: {respuesta_companero}"
    if rel_actualizada:
        texto_notif += f"\n🤝 Relación {agente['nombre']} ↔ {companero['nombre']}: {rel_actualizada['tipo']} ({rel_actualizada['afinidad']})"
    if eventos_cooperacion:
        texto_notif += "\n\n🤲 Cooperación:\n" + "\n".join(f"• {e}" for e in eventos_cooperacion)
    if rumor_espontaneo:
        texto_notif += f"\n\n🎲 Rumor aleatorio: {rumor_espontaneo}"
    if nuevo_rumor:
        texto_notif += f"\n\n🗣 Nuevo rumor: {nuevo_rumor}"
    if efectos_aplicados:
        texto_notif += "\n\n🌍 Efecto en el Silo:\n" + "\n".join(efectos_aplicados)
    if bajas_tick:
        texto_notif += "\n\n" + "\n".join(bajas_tick)
    if ultimas_web:
        texto_notif += "\n\n🕸 Acciones recientes web:\n" + "\n".join(f"• [{w['tipo']}] {w['descripcion']}" for w in ultimas_web)
    texto_notif += (
        f"\n\n⚡ Global {elec}% (Local {e_local_actualizado}%) | 🍲 {comida}% | ⚖️ Orden {orden}% | 🙏 Fe {fe}%"
        f"\n❤️ Salud {agente['nombre']}: {salud_actual}/100 | 💀 Bajas totales: {bajas_total}"
    )
    enviar_notificacion(texto_notif)

    return jsonify({
        "ok": True,
        "piso": piso["numero"],
        "agente": agente["nombre"],
        "accion": accion,
        "mensaje": mensaje,
        "respuesta_companero": respuesta_companero,
        "relacion": rel_actualizada,
        "cooperacion": eventos_cooperacion,
        "nuevo_rumor": nuevo_rumor,
        "rumor_espontaneo": rumor_espontaneo,
        "efectos_aplicados": efectos_aplicados,
        "bajas": bajas_tick
    })


if __name__ == "__main__":
    app.run(debug=True, port=5000)