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
_SCHEMA_MIGRADO = False

NOMBRES = [
    "Juliette", "Bernard", "Robert", "Allison", "Holston", "Martha", "Lukas", "Shirley",
    "Knox", "Walker", "Paul", "Simms", "Gloria", "Patrick", "Carla", "Jahns",
    "Marnes", "Mateo", "Elena", "Lucas", "Sofía", "Tomás", "Valeria", "Clara",
    "Nadia", "Martín", "Irene", "Samuel", "Andrés", "Lina", "Gabriel", "Daniel"
]
RASGOS = [
    "metódico y reservado", "curioso pero prudente", "desconfiado de los espejos",
    "temeroso de Judicial", "fiel a El Pacto", "directo y con grasa en las manos",
    "obsesionado con las reliquias", "sereno en la escalera", "vigilante del descansillo"
]
ROLES = ["Mecanico", "Ingeniero TI", "Judicial", "Sheriff", "Agronomo", "Medico", "Cocinero", "Clerigo"]
FACCIONES = [
    "Alcaldía y El Pacto",
    "Judicial",
    "TI (Sistemas)",
    "Mecánica",
    "La Llama del Profeta"
]
SECTAS = [
    "Ortodoxos del Pacto",
    "Devotos de la Pantalla",
    "Buscadores de Reliquias",
    "Reformistas de la Profundidad",
    "Escépticos"
]

RELIQUIAS_CATALOGO = [
    ("Disco duro antiguo", "Un disco metálico sellado con miles de archivos prohibidos anteriores al Silo.", 3),
    ("Revista de papel", "Hojas a todo color que muestran cosas que nadie en la escalera sabe nombrar.", 2),
    ("Cámara de reloj rota", "Un mecanismo diminuto de bronce que hace tic-tac sin baterías.", 1),
    ("Lente de vidrio", "Una lente pulida; parece haber pertenecido a un sensor viejo de la Esclusa.", 3),
    ("Cinta magnética", "Carrete polvoriento con un susurro grabado que menciona 'otra torre'.", 3),
    ("Libro ilustrado", "Páginas prohibidas con mapas geométricos y una estructura subterránea circular.", 3),
    ("Llave numerada", "Llave de acero con la inscripción 'S-18' y marcas de óxido antiguo.", 2),
    ("Cuerda de juguete", "Un pequeño ave de latón con cuerda; nadie recuerda haber visto algo igual.", 1),
    ("Insignia borrada", "Placa de metal raspada cuyo número de Silo fue lijado a propósito.", 2),
    ("Plano arrugado", "Un corte vertical del Silo donde aparece una puerta sellada bajo el nivel 150.", 3),
]

ULTIMAS_PALABRAS_LIMPIEZA = [
    "No es lo que nos muestran en la Cafetería.",
    "La Pantalla miente. Sigan buscando bajo el generador.",
    "Prometí que no limpiaría... y aun así me tiemblan las manos.",
    "El Pacto fue escrito para mantenernos quietos, no a salvo.",
    "Si ven el lente limpio, pregúntense qué cambió allá fuera.",
    "Recuerden lo que oculta TI detrás del muro de servidores."
]

RUMORES_ALEATORIOS = [
    "Un operario de TI vio la imagen de la Pantalla congelarse durante tres segundos.",
    "Dicen que detrás de los espejos de los dormitorios hay cámaras de Judicial.",
    "En la Profundidad juran que la bomba principal late sobre una cámara sellada.",
    "Alguien encontró un disco duro antiguo escondido en un ducto de ventilación.",
    "Dos guardias bajaron cuarenta pisos sin decir palabra tras revisar el archivo de TI.",
    "Se escuchan murmullos en la escalera: alguien escribió '18' con tiza junto al mamparo.",
    "Dicen que el sensor de la Cafetería no se ensucia solo por el polvo.",
    "Un residente de Los Medios empezó a temblar con el Síndrome tras leer un papel viejo.",
    "Mecánica advierte que un corte más del Generador dejará a oscuras a Los Altos.",
    "En el descansillo del P1 se halló un mensaje rayado: 'NO LIMPIES'."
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

        results = data.get("results") or []
        if not results:
            raise RuntimeError(f"Turso sin resultados para SQL [{sql[:70]}]: {str(data)[:220]}")

        res = results[0]
        if res.get("type") == "error":
            err_msg = res.get("error", {}).get("message", "Error SQL en Turso")
            raise RuntimeError(err_msg)
        resp = res.get("response") or {}
        return resp.get("result") or {"cols": [], "rows": []}

    def query_all(self, sql, params=()):
        if self.es_turso:
            result = self._turso_exec(sql, params)
            cols = [c.get("name", f"col_{i}") for i, c in enumerate(result.get("cols") or [])]
            rows = result.get("rows") or []
            if rows and len(cols) < len(rows[0]):
                raise RuntimeError(
                    f"Desajuste de columnas en Turso para SQL [{sql[:70]}]: cols={cols}, len_row={len(rows[0])}"
                )
            return [
                {col: self._decode_val(cell) for col, cell in zip(cols, row)}
                for row in rows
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

    def execute_batch(self, statements, chunk_size=40):
        """Ejecuta múltiples (sql, params) en lotes para no saturar Turso HTTP."""
        if not statements:
            return
        if self.es_turso:
            for i in range(0, len(statements), chunk_size):
                chunk = statements[i:i + chunk_size]
                reqs = []
                for sql, params in chunk:
                    stmt = {"sql": sql}
                    if params:
                        stmt["args"] = [self._encode_arg(p) for p in params]
                    reqs.append({"type": "execute", "stmt": stmt})
                reqs.append({"type": "close"})
                req = urllib.request.Request(
                    self.url,
                    data=json.dumps({"requests": reqs}).encode("utf-8"),
                    headers={
                        "Authorization": f"Bearer {TURSO_TOKEN}",
                        "Content-Type": "application/json"
                    }
                )
                with urllib.request.urlopen(req, timeout=25) as r:
                    data = json.loads(r.read().decode("utf-8"))
                for res in (data.get("results") or []):
                    if res.get("type") == "error":
                        raise RuntimeError(res.get("error", {}).get("message", "Error SQL en lote Turso"))
        else:
            for sql, params in statements:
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
    if numero <= 35:
        return "Los Altos"
    if numero <= 100:
        return "Los Medios"
    return "La Profundidad"


def sector_de_piso(numero: int, tipo: str = "") -> str:
    """Asigna nombres icónicos del universo Silo a cada nivel."""
    especiales = {
        1: "Esclusa / Cafetería y Pantalla",
        2: "Jardín del Alcalde",
        3: "Oficina de Judicial",
        4: "Servidores TI (Clasificado)",
        5: "Alcaldía y Archivo del Pacto",
        6: "Estación del Sheriff Superior",
        10: "Granja Hidropónica Norte",
        20: "Clínica Médica Alta",
        35: "Límite de Los Altos",
        45: "Puesto del Sheriff Medio",
        60: "Archivo y Biblioteca del Pacto",
        75: "Talleres y Mercado de Los Medios",
        90: "Clínica de la Escalera",
        100: "Límite de Los Medios",
        115: "Fundición y Reciclaje",
        125: "Bomba de Agua Principal",
        135: "Control de Presión y Vapor",
        140: "Entrada a Mecánica",
        145: "Turbinas del Generador",
        148: "Taller Central de Mecánica",
        150: "Generador Principal · Cimiento",
    }
    if numero in especiales:
        return especiales[numero]
    if numero >= 140:
        return "Mecánica — Turbinas"
    if tipo == "Hidroponia":
        return "Granja Hidropónica"
    if tipo == "Cocina":
        return "Comedor y Raciones"
    if tipo == "Generador":
        return "Mecánica y Vapor"
    if numero <= 35:
        return "Vivienda · Los Altos"
    if numero <= 100:
        return "Vivienda · Los Medios"
    return "Vivienda · La Profundidad"


def tipo_de_piso(numero: int) -> str:
    if numero == 1:
        return "Cafeteria"
    if numero in (2, 5):
        return "Alcaldia"
    if numero in (3, 4):
        return "Judicial"
    if numero in (6, 45):
        return "Sheriff"
    if numero in (20, 90):
        return "Clinica"
    if numero >= 140:
        return "Generador"
    if numero % 10 == 0:
        return "Hidroponia"
    if numero % 5 == 0:
        return "Cocina"
    return "Vivienda"


def rango_por_estrato(numero: int) -> str:
    if numero <= 6:
        return random.choice(["Alcalde Adjunto", "Director de TI", "Agente de Judicial", "Archivista del Pacto"])
    if numero <= 35:
        return random.choice(["Delegado del Pacto", "Inspector de Judicial", "Oficial de TI", "Supervisor de Cafetería"])
    if numero <= 100:
        return random.choice(["Ayudante del Sheriff", "Capataz de Granja", "Médico de Turno", "Escriba de Los Medios"])
    return random.choice(["Ingeniero de Mecánica", "Operario de Turbina", "Sombra de la Profundidad", "Técnico de Bombas"])


def ejecutar_limpieza(db, agente: dict, motivo: str, dia: int, hora: int) -> dict:
    """Envía a un residente por la Esclusa (Nivel 1) a limpiar el sensor exterior."""
    ultimas = random.choice(ULTIMAS_PALABRAS_LIMPIEZA)
    db.execute(
        "UPDATE agentes SET vivo = 0, en_limpieza = 1, sospecha = 100 WHERE id = ?",
        (agente["id"],)
    )
    db.execute(
        """INSERT INTO limpiezas (agente_nombre, piso_origen, rango, motivo, limpio_sensor, ultimas_palabras, dia, hora)
           VALUES (?, ?, ?, ?, 1, ?, ?, ?)""",
        (agente["nombre"], agente["piso_actual"], agente.get("rango", ""), motivo, ultimas, dia, hora)
    )
    db.execute(
        "UPDATE reliquias SET estado = 'confiscada', portador_id = NULL, portador_nombre = 'Archivo de Judicial' WHERE portador_id = ? AND estado = 'oculta'",
        (agente["id"],)
    )
    desc = (
        f"🧹 LA LIMPIEZA (Esclusa P1): {agente['nombre']} (P{agente['piso_actual']} · {agente.get('rango', '')}) "
        f"salió a limpiar el sensor. Motivo: {motivo}. Últimas palabras: \"{ultimas}\""
    )
    db.execute(
        "INSERT INTO mensajes (piso, agente_nombre, accion, contenido, dia, hora) VALUES (?, ?, ?, ?, ?, ?)",
        (1, "ESCLUSA / JUDICIAL", "salir", desc, dia, hora)
    )
    db.execute(
        """INSERT INTO rumores (texto, piso_origen, creado_por, dia, hora, visible_desde_hora, tipo_efecto, efecto_aplicado)
           VALUES (?, 1, 'La Pantalla', ?, ?, ?, 'politica', 1)""",
        (f"{agente['nombre']} limpió el sensor en P1 y desapareció más allá de la colina.", dia, hora, dia * 24 + hora)
    )
    return {"nombre": agente["nombre"], "piso": agente["piso_actual"], "ultimas_palabras": ultimas, "descripcion": desc}


def calcular_energia_desde_global(numero: int, elec_global: int) -> int:
    ratio = (numero - 1) / (TOTAL_PISOS - 1)
    factor = 1.0 - (ratio * 0.65)
    return max(0, min(100, int(round(elec_global * factor))))


def calcular_comida_base(numero: int) -> int:
    ratio = (numero - 1) / (TOTAL_PISOS - 1)
    return max(60, min(100, int(round(100 - ratio * 40))))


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


def asegurar_esquema(db, forzar: bool = False):
    """Asegura tablas y columnas nuevas incluso si Turso aún no ejecutó /admin/init."""
    global _SCHEMA_MIGRADO
    if _SCHEMA_MIGRADO and not forzar:
        return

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
    db.execute("""
        CREATE TABLE IF NOT EXISTS reliquias (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nombre TEXT NOT NULL,
            descripcion TEXT NOT NULL,
            piso_actual INTEGER NOT NULL,
            portador_id INTEGER,
            portador_nombre TEXT DEFAULT 'Sin portador',
            nivel_peligro INTEGER DEFAULT 1,
            estado TEXT DEFAULT 'oculta',
            hallada_dia INTEGER DEFAULT 1,
            hallada_hora INTEGER DEFAULT 8,
            creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS limpiezas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            agente_nombre TEXT NOT NULL,
            piso_origen INTEGER NOT NULL,
            rango TEXT DEFAULT '',
            motivo TEXT NOT NULL,
            limpio_sensor INTEGER DEFAULT 1,
            ultimas_palabras TEXT DEFAULT '',
            dia INTEGER NOT NULL,
            hora INTEGER NOT NULL,
            creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    migraciones = [
        "ALTER TABLE estado_silo ADD COLUMN orden_politico INTEGER DEFAULT 70",
        "ALTER TABLE estado_silo ADD COLUMN fe_global INTEGER DEFAULT 65",
        "ALTER TABLE estado_silo ADD COLUMN bajas INTEGER DEFAULT 0",
        "ALTER TABLE estado_silo ADD COLUMN sensor_claridad INTEGER DEFAULT 72",
        "ALTER TABLE estado_silo ADD COLUMN limpiezas_total INTEGER DEFAULT 0",
        "ALTER TABLE estado_silo ADD COLUMN vigilancia_judicial INTEGER DEFAULT 45",
        "ALTER TABLE pisos ADD COLUMN estrato TEXT DEFAULT 'Los Medios'",
        "ALTER TABLE pisos ADD COLUMN sector TEXT DEFAULT ''",
        "ALTER TABLE agentes ADD COLUMN rango TEXT DEFAULT 'Ciudadano'",
        "ALTER TABLE agentes ADD COLUMN faccion TEXT DEFAULT 'Alcaldía y El Pacto'",
        "ALTER TABLE agentes ADD COLUMN secta TEXT DEFAULT 'Ortodoxos del Pacto'",
        "ALTER TABLE agentes ADD COLUMN devocion INTEGER DEFAULT 60",
        "ALTER TABLE agentes ADD COLUMN vivo INTEGER DEFAULT 1",
        "ALTER TABLE agentes ADD COLUMN salud INTEGER DEFAULT 100",
        "ALTER TABLE agentes ADD COLUMN sospecha INTEGER DEFAULT 0",
        "ALTER TABLE agentes ADD COLUMN sindrome INTEGER DEFAULT 0",
        "ALTER TABLE agentes ADD COLUMN en_limpieza INTEGER DEFAULT 0",
        "ALTER TABLE rumores ADD COLUMN visible_desde_hora INTEGER DEFAULT 0",
        "ALTER TABLE rumores ADD COLUMN tipo_efecto TEXT DEFAULT 'tension'",
        "ALTER TABLE rumores ADD COLUMN efecto_aplicado INTEGER DEFAULT 0",
    ]
    for sql in migraciones:
        try:
            db.execute(sql)
        except Exception:
            pass

    _SCHEMA_MIGRADO = True


def init_db():
    db = DB()
    schema_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.sql")
    if os.path.exists(schema_path):
        with open(schema_path, "r", encoding="utf-8") as f:
            for sql in (s.strip() for s in f.read().split(";") if s.strip()):
                db.execute(sql)

    asegurar_esquema(db, forzar=True)

    silo = db.query_one("SELECT * FROM estado_silo WHERE id = 1")
    elec_global = silo["electricidad_total"] if silo else 100

    existe = db.query_one("SELECT COUNT(*) AS total FROM pisos")["total"]
    if existe == 0:
        pisos_stmts = []
        for n in range(1, TOTAL_PISOS + 1):
            tipo = tipo_de_piso(n)
            pisos_stmts.append((
                """INSERT INTO pisos (numero, tipo, sector, estado, energia_local, comida_local, estrato)
                   VALUES (?, ?, ?, 'normal', ?, ?, ?)""",
                (n, tipo, sector_de_piso(n, tipo), calcular_energia_desde_global(n, elec_global), calcular_comida_base(n), estrato_de_piso(n))
            ))
        db.execute_batch(pisos_stmts)
    else:
        db.execute("""
            UPDATE pisos SET
                estrato = CASE
                    WHEN numero <= 35 THEN 'Los Altos'
                    WHEN numero <= 100 THEN 'Los Medios'
                    ELSE 'La Profundidad'
                END,
                tipo = CASE
                    WHEN numero = 1 THEN 'Cafeteria'
                    WHEN numero IN (2, 5) THEN 'Alcaldia'
                    WHEN numero IN (3, 4) THEN 'Judicial'
                    WHEN numero IN (6, 45) THEN 'Sheriff'
                    WHEN numero IN (20, 90) THEN 'Clinica'
                    ELSE tipo
                END
        """)

    total_agentes = db.query_one("SELECT COUNT(*) AS total FROM agentes")["total"]
    if total_agentes == 0:
        agentes_stmts = []
        for n in range(1, TOTAL_PISOS + 1):
            objetivo = 2 if (n <= 6 or n >= 145 or n % 25 == 0) else 1
            for i in range(objetivo):
                rol = (
                    "Judicial" if n == 3 else
                    "Ingeniero TI" if n == 4 else
                    "Sheriff" if n in (6, 45) else
                    "Medico" if n in (20, 90) else
                    "Mecanico" if n >= 140 else
                    random.choice(ROLES)
                )
                faccion = (
                    "Judicial" if rol == "Judicial" else
                    "TI (Sistemas)" if rol == "Ingeniero TI" else
                    "Mecánica" if rol == "Mecanico" else
                    random.choice(FACCIONES)
                )
                agentes_stmts.append((
                    """INSERT INTO agentes (nombre, rol, rango, faccion, secta, devocion, piso_actual, hambre, energia, salud, vivo, sospecha, sindrome, en_limpieza, rasgo)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 100, 1, ?, 0, 0, ?)""",
                    (
                        f"{random.choice(NOMBRES)}-{n}{'' if i == 0 else 'B'}",
                        rol,
                        rango_por_estrato(n),
                        faccion,
                        random.choice(SECTAS),
                        random.randint(35, 90),
                        n,
                        random.randint(5, 18),
                        random.randint(80, 98),
                        random.randint(0, 22),
                        random.choice(RASGOS),
                    ),
                ))
        db.execute_batch(agentes_stmts)
    else:
        # Rellenar datos faltantes en agentes migrados desde versiones anteriores
        db.execute("UPDATE agentes SET faccion = 'Alcaldía y El Pacto' WHERE faccion IS NULL OR faccion = ''")
        db.execute("UPDATE agentes SET secta = 'Ortodoxos del Pacto' WHERE secta IS NULL OR secta = ''")
        db.execute("UPDATE agentes SET hambre = 15 WHERE hambre IS NULL")
        db.execute("UPDATE agentes SET energia = 85 WHERE energia IS NULL")
        db.execute("UPDATE agentes SET salud = 100 WHERE salud IS NULL")
        db.execute("UPDATE agentes SET devocion = 60 WHERE devocion IS NULL")
        db.execute("UPDATE pisos SET comida_local = 65 WHERE comida_local IS NULL")
        db.execute("UPDATE pisos SET energia_local = 70 WHERE energia_local IS NULL")

    # Sembrar reliquias iniciales si el archivo aún está vacío
    total_reliquias = db.query_one("SELECT COUNT(*) AS total FROM reliquias")["total"]
    if total_reliquias == 0:
        muestra_reliquias = random.sample(RELIQUIAS_CATALOGO, min(6, len(RELIQUIAS_CATALOGO)))
        candidatos = db.query_all("SELECT id, nombre, piso_actual FROM agentes WHERE COALESCE(vivo, 1) = 1 ORDER BY RANDOM() LIMIT 6")
        for idx, (nom_r, desc_r, pel_r) in enumerate(muestra_reliquias):
            cand = candidatos[idx] if idx < len(candidatos) else None
            p_num = cand["piso_actual"] if cand else random.randint(25, 148)
            db.execute(
                """INSERT INTO reliquias (nombre, descripcion, piso_actual, portador_id, portador_nombre, nivel_peligro, estado, hallada_dia, hallada_hora)
                   VALUES (?, ?, ?, ?, ?, ?, 'oculta', 1, 8)""",
                (nom_r, desc_r, p_num, cand["id"] if cand else None, cand["nombre"] if cand else "Escondida en ducto", pel_r)
            )
            if cand:
                db.execute("UPDATE agentes SET sospecha = MIN(100, sospecha + ?) WHERE id = ?", (pel_r * 10, cand["id"]))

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


@app.route("/admin/reset", methods=["POST", "GET"])
def admin_reset():
    """Reinicia el Silo 150 desde cero (Día 1, 150 niveles, residentes y reliquias nuevas)."""
    if not autorizar():
        return jsonify({"ok": False, "error": "No autorizado"}), 401
    db = DB()
    try:
        for tabla in ("limpiezas", "reliquias", "relaciones", "mensajes", "rumores", "acciones_web", "agentes", "pisos", "estado_silo"):
            try:
                db.execute(f"DROP TABLE IF EXISTS {tabla}")
            except Exception:
                pass
        db.commit()
        db.close()
        global _SCHEMA_MIGRADO
        _SCHEMA_MIGRADO = False
        init_db()
        return jsonify({"ok": True, "msg": "Silo 150 reiniciado desde Día 1 con todos los pisos y residentes."})
    except Exception as e:
        db.close()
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
    try:
        asegurar_esquema(db)
        silo = db.query_one("SELECT * FROM estado_silo WHERE id = 1")
        pisos = db.query_all("SELECT * FROM pisos ORDER BY numero ASC")
        for p in pisos:
            if p["numero"] in (1, 2, 3, 4, 5, 6, 20, 45, 90):
                p["tipo"] = tipo_de_piso(p["numero"])
            p["sector"] = p.get("sector") or sector_de_piso(p["numero"], p.get("tipo", ""))
        ultimos = db.query_all("SELECT * FROM mensajes ORDER BY id DESC LIMIT 18")
        rumores = db.query_all("SELECT * FROM rumores ORDER BY id DESC LIMIT 15")
        try:
            reliquias = db.query_all("SELECT * FROM reliquias ORDER BY id DESC LIMIT 20")
        except Exception:
            reliquias = []
        try:
            limpiezas = db.query_all("SELECT * FROM limpiezas ORDER BY id DESC LIMIT 15")
        except Exception:
            limpiezas = []
        try:
            sospechosos = db.query_all(
                """SELECT id, nombre, piso_actual, rol, rango, COALESCE(sospecha, 0) AS sospecha, COALESCE(sindrome, 0) AS sindrome
                   FROM agentes WHERE COALESCE(vivo, 1) = 1 AND COALESCE(sospecha, 0) > 0
                   ORDER BY COALESCE(sospecha, 0) DESC LIMIT 6"""
            )
        except Exception:
            sospechosos = []
        conteo_rows = db.query_all(
            "SELECT piso_actual, COUNT(*) AS total FROM agentes WHERE COALESCE(vivo, 1) = 1 GROUP BY piso_actual"
        )
        agentes_por_piso = {r["piso_actual"]: r["total"] for r in conteo_rows}
        db.commit()
    except Exception as e:
        import traceback
        tb = traceback.extract_tb(e.__traceback__)
        where = f" ({os.path.basename(tb[-1].filename)}:{tb[-1].lineno})" if tb else ""
        db.close()
        return jsonify({"ok": False, "error": f"Error leyendo estado del Silo: {e}{where}"}), 500
    db.close()

    if not silo or not pisos:
        return jsonify({"ok": False, "error": "La base de datos está vacía. Ejecuta /admin/init?key=TU_CRON_SECRET para poblar los 150 pisos."}), 500

    payload = {
        "silo": silo,
        "hora_abs": silo["dia"] * 24 + silo["hora"],
        "pisos": pisos,
        "ultimos": ultimos,
        "rumores": rumores,
        "reliquias": reliquias,
        "limpiezas": limpiezas,
        "sospechosos": sospechosos,
        "agentes_por_piso": agentes_por_piso
    }
    _CACHE_ESTADO["data"] = payload
    _CACHE_ESTADO["ts"] = ahora
    return jsonify(payload)


@app.route("/api/piso/<int:numero>")
def api_piso(numero):
    db = DB()
    try:
        asegurar_esquema(db)
        piso = db.query_one("SELECT * FROM pisos WHERE numero = ?", (numero,))
        if not piso:
            db.close()
            return jsonify({"error": "Piso no encontrado"}), 404
        if piso["numero"] in (1, 2, 3, 4, 5, 6, 20, 45, 90):
            piso["tipo"] = tipo_de_piso(piso["numero"])
        piso["sector"] = piso.get("sector") or sector_de_piso(piso["numero"], piso.get("tipo", ""))

        agentes = db.query_all(
            "SELECT * FROM agentes WHERE piso_actual = ? AND COALESCE(vivo, 1) = 1", (numero,)
        )
        for a in agentes:
            a["faccion"] = a.get("faccion") or "Alcaldía y El Pacto"
            a["secta"] = a.get("secta") or "Ortodoxos del Pacto"
            a["devocion"] = a["devocion"] if a.get("devocion") is not None else 60
            a["hambre"] = a["hambre"] if a.get("hambre") is not None else 15
            a["energia"] = a["energia"] if a.get("energia") is not None else 85
            a["salud"] = a["salud"] if a.get("salud") is not None else 100
            a["sospecha"] = a["sospecha"] if a.get("sospecha") is not None else 0
            a["sindrome"] = a["sindrome"] if a.get("sindrome") is not None else 0
        piso["comida_local"] = piso["comida_local"] if piso.get("comida_local") is not None else 65
        piso["energia_local"] = piso["energia_local"] if piso.get("energia_local") is not None else 70
        mensajes = db.query_all(
            "SELECT * FROM mensajes WHERE piso = ? ORDER BY id DESC LIMIT 30", (numero,)
        )
        try:
            reliquias = db.query_all(
                "SELECT * FROM reliquias WHERE piso_actual = ? ORDER BY id DESC", (numero,)
            )
        except Exception:
            reliquias = []

        relaciones = []
        if len(agentes) >= 2:
            for i in range(len(agentes)):
                for j in range(i + 1, len(agentes)):
                    rel = obtener_relacion(db, agentes[i]["id"], agentes[j]["id"])
                    if rel["afinidad"] != 0 or rel["recuerdo"]:
                        relaciones.append({"a": agentes[i]["nombre"], "b": agentes[j]["nombre"], **rel})
    except Exception as e:
        db.close()
        return jsonify({"error": f"Error leyendo piso {numero}: {e}"}), 500

    db.close()
    return jsonify({"piso": piso, "agentes": agentes, "mensajes": mensajes, "relaciones": relaciones, "reliquias": reliquias})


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
    asegurar_esquema(db)
    silo = db.query_one("SELECT * FROM estado_silo WHERE id = 1")
    dia, hora = silo["dia"], silo["hora"]
    hora_abs = dia * 24 + hora
    elec, comida = silo["electricidad_total"], silo["comida_total"]
    orden = silo.get("orden_politico", 70)
    fe = silo.get("fe_global", 65)
    sensor = silo.get("sensor_claridad", 72)
    vigilancia = silo.get("vigilancia_judicial", 45)
    limpiezas_total = silo.get("limpiezas_total", 0)
    bajas = silo.get("bajas", 0)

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
        desc = "💥 SABOTAJE EN MECÁNICA (140–150): La turbina principal sufrió daños y se requieren reparaciones."
    elif tipo == "cortar_piso":
        db.execute("UPDATE pisos SET comida_local = 5, estado = 'alerta' WHERE numero = ?", (piso_num,))
        db.execute(
            "UPDATE agentes SET energia = MAX(0, energia - 20), hambre = MIN(100, hambre + 15), sospecha = MIN(100, COALESCE(sospecha, 0) + 12) WHERE piso_actual = ? AND COALESCE(vivo, 1) = 1",
            (piso_num,)
        )
        piso_log, tipo_rumor = piso_num, "politica"
        desc = f"🔒 AISLAMIENTO DEL PACTO: Judicial cortó suministros y selló el Piso {piso_num}."
    elif tipo == "bendicion":
        elec = min(100, elec + 25)
        comida = min(100, comida + 25)
        orden = min(100, orden + 12)
        fe = min(100, fe + 10)
        sincronizar_energia_pisos(db, elec)
        db.execute("UPDATE pisos SET comida_local = MIN(100, comida_local + 25), estado = 'charla'")
        db.execute("UPDATE agentes SET energia = MIN(100, energia + 20), hambre = MAX(0, hambre - 20), salud = MIN(100, salud + 15) WHERE COALESCE(vivo, 1) = 1")
        piso_log, tipo_rumor = 1, "fe"
        desc = "✨ BENDICIÓN DEL SILO: El Generador se estabilizó y las raciones se recuperaron."
    elif tipo == "limpieza":
        objetivo = db.query_one(
            "SELECT * FROM agentes WHERE piso_actual = ? AND COALESCE(vivo, 1) = 1 ORDER BY COALESCE(sospecha, 0) DESC LIMIT 1",
            (piso_num,)
        )
        if not objetivo:
            objetivo = db.query_one(
                "SELECT * FROM agentes WHERE COALESCE(vivo, 1) = 1 ORDER BY COALESCE(sospecha, 0) DESC LIMIT 1"
            )
        if not objetivo:
            db.close()
            return jsonify({"ok": False, "error": "No hay residentes vivos para enviar a limpiar."}), 400
        info_l = ejecutar_limpieza(db, objetivo, "Orden directa de Judicial / La Esclusa", dia, hora)
        sensor = 100
        limpiezas_total += 1
        bajas += 1
        orden = min(100, orden + 8)
        vigilancia = min(100, vigilancia + 10)
        fe = max(0, fe - 3)
        piso_log, tipo_rumor = 1, "politica"
        desc = info_l["descripcion"]
    elif tipo == "redada_judicial":
        confiscadas = db.query_all(
            "SELECT id, nombre FROM reliquias WHERE piso_actual = ? AND estado = 'oculta'",
            (piso_num,)
        )
        if confiscadas:
            db.execute(
                "UPDATE reliquias SET estado = 'confiscada', portador_id = NULL, portador_nombre = 'Archivo de Judicial' WHERE piso_actual = ? AND estado = 'oculta'",
                (piso_num,)
            )
        db.execute(
            "UPDATE agentes SET sospecha = MIN(100, COALESCE(sospecha, 0) + 18), sindrome = CASE WHEN COALESCE(sospecha, 0) + 18 >= 55 THEN 1 ELSE COALESCE(sindrome, 0) END WHERE piso_actual = ? AND COALESCE(vivo, 1) = 1",
            (piso_num,)
        )
        db.execute("UPDATE pisos SET estado = 'alerta' WHERE numero = ?", (piso_num,))
        orden = min(100, orden + 6)
        vigilancia = min(100, vigilancia + 12)
        piso_log, tipo_rumor = piso_num, "politica"
        desc = (
            f"🕵️ REDADA DE JUDICIAL en P{piso_num}: se registraron viviendas y ductos."
            + (f" Confiscadas {len(confiscadas)} reliquia(s): {', '.join(c['nombre'] for c in confiscadas)}." if confiscadas else " Sin reliquias halladas.")
        )
    elif tipo == "lectura_pacto":
        orden = min(100, orden + 12)
        fe = min(100, fe + 8)
        vigilancia = max(0, vigilancia - 6)
        db.execute("UPDATE agentes SET sospecha = MAX(0, COALESCE(sospecha, 0) - 8), devocion = MIN(100, devocion + 6) WHERE COALESCE(vivo, 1) = 1")
        piso_log, tipo_rumor = 5, "fe"
        desc = "📜 LECTURA DEL PACTO: La voz del Alcalde resuena por toda la escalera de caracol."
    elif tipo == "fallo_pantalla":
        sensor = max(10, sensor - 38)
        orden = max(0, orden - 10)
        fe = max(0, fe - 6)
        db.execute("UPDATE pisos SET estado = 'alerta' WHERE numero <= 5")
        piso_log, tipo_rumor = 1, "panico"
        desc = "📺 FALLO EN LA PANTALLA (P1): La imagen de la colina parpadeó y mostró estática antes de oscurecerse."
    elif tipo == "mantenimiento_gen":
        elec = min(100, elec + 22)
        sincronizar_energia_pisos(db, elec)
        db.execute("UPDATE pisos SET estado = 'normal' WHERE numero >= 140")
        orden = min(100, orden + 4)
        piso_log, tipo_rumor = 150, "energia"
        desc = "🔧 MANTENIMIENTO EN LA PROFUNDIDAD: Mecánica purgó el vapor y restauró la turbina principal."
    else:
        db.close()
        return jsonify({"ok": False, "error": "Tipo de evento no válido"}), 400

    db.execute(
        "UPDATE estado_silo SET electricidad_total = ?, comida_total = ?, orden_politico = ?, fe_global = ?, sensor_claridad = ?, vigilancia_judicial = ?, limpiezas_total = ?, bajas = ? WHERE id = 1",
        (elec, comida, orden, fe, sensor, vigilancia, limpiezas_total, bajas)
    )
    db.execute(
        "INSERT INTO mensajes (piso, agente_nombre, accion, contenido, dia, hora) VALUES (?, ?, ?, ?, ?, ?)",
        (piso_log, "PROFETA / SISTEMA", "alerta", desc, dia, hora)
    )
    db.execute(
        """INSERT INTO rumores (texto, piso_origen, creado_por, dia, hora, visible_desde_hora, tipo_efecto, efecto_aplicado)
           VALUES (?, ?, ?, ?, ?, ?, ?, 1)""",
        (desc, piso_log, "Control del Silo", dia, hora, hora_abs, tipo_rumor)
    )
    registrar_accion_web(db, tipo.upper(), desc, dia, hora)
    db.commit()
    db.close()
    invalidar_cache()

    enviar_notificacion(
        f"🛠 ACCIÓN WEB — CONTROL DEL SILO | Día {dia} · {hora:02d}:00\n"
        f"{desc}\n"
        f"Global -> ⚡ {elec}% | 🍲 {comida}% | 📜 Pacto {orden}% | 📺 Sensor {sensor}%"
    )
    return jsonify({
        "ok": True, "descripcion": desc, "elec": elec, "comida": comida,
        "orden": orden, "fe": fe, "sensor": sensor, "limpiezas_total": limpiezas_total
    })


@app.route("/tick", methods=["POST", "GET"])
def tick():
    if not autorizar():
        return jsonify({"ok": False, "error": "No autorizado"}), 401

    db = DB()
    asegurar_esquema(db)
    silo = db.query_one("SELECT * FROM estado_silo WHERE id = 1")

    nueva_hora = silo["hora"] + 1
    nuevo_dia = silo["dia"]
    if nueva_hora >= 24:
        nueva_hora = 0
        nuevo_dia += 1

    # Desgaste gradual y sostenible (evita extinción masiva en pocos ticks)
    if nueva_hora % 3 == 0:
        elec = max(5, min(100, silo["electricidad_total"] - random.randint(0, 1)))
        comida = max(5, min(100, silo["comida_total"] - random.randint(0, 1)))
    else:
        elec = max(5, min(100, silo["electricidad_total"]))
        comida = max(5, min(100, silo["comida_total"]))
    orden = silo.get("orden_politico", 70)
    fe = silo.get("fe_global", 65)
    bajas_total = silo.get("bajas", 0)
    sensor = silo.get("sensor_claridad", 72)
    vigilancia = silo.get("vigilancia_judicial", 45)
    limpiezas_total = silo.get("limpiezas_total", 0)
    hora_abs_actual = nuevo_dia * 24 + nueva_hora

    # El polvo se acumula lentamente sobre el sensor de la Cafetería (P1)
    if nueva_hora % 4 == 0:
        sensor = max(8, sensor - 1)
    vigilancia = max(10, min(100, vigilancia + (1 if orden < 55 else -1)))

    # Ciclo de descanso nocturno (00:00–05:00) recupera energía
    es_noche = 0 <= nueva_hora <= 5
    delta_energia_noche = 10 if es_noche else 0

    db.execute("""
        UPDATE agentes SET
            hambre = MIN(100, MAX(0, hambre + CASE
                WHEN piso_actual IN (SELECT numero FROM pisos WHERE comida_local <= 10) THEN 3
                WHEN ? = 0 THEN 1
                ELSE 0 END)),
            energia = MIN(100, MAX(0, energia + ? - CASE
                WHEN piso_actual <= 35 THEN 1
                WHEN piso_actual <= 100 THEN 1
                ELSE 2 END)),
            salud = MIN(100, MAX(0, salud + CASE
                WHEN (hambre >= 95 OR energia <= 0) THEN -4
                WHEN piso_actual IN (SELECT numero FROM pisos WHERE energia_local <= 10 AND comida_local <= 10) THEN -3
                WHEN piso_actual IN (SELECT numero FROM pisos WHERE energia_local >= 30 AND comida_local >= 25) THEN 2
                ELSE 0 END)),
            sindrome = CASE
                WHEN (COALESCE(sospecha, 0) >= 60 OR (salud <= 45 AND energia <= 25)) THEN 1
                WHEN (COALESCE(sospecha, 0) <= 25 AND salud >= 70 AND energia >= 50) THEN 0
                ELSE COALESCE(sindrome, 0) END
        WHERE COALESCE(vivo, 1) = 1
    """, (nueva_hora % 2, delta_energia_noche))

    # La comida local baja suavemente y las Granjas/Cocinas la reponen
    if nueva_hora % 4 == 0:
        db.execute("UPDATE pisos SET comida_local = MAX(10, comida_local - 1) WHERE tipo NOT IN ('Hidroponia', 'Cocina')")
    if nueva_hora % 6 == 0:
        db.execute("UPDATE pisos SET comida_local = MIN(100, comida_local + 3) WHERE tipo IN ('Hidroponia', 'Cocina') AND energia_local >= 20")

    muertos = db.query_all("""
        SELECT id, nombre, piso_actual, rango FROM agentes
        WHERE COALESCE(vivo, 1) = 1 AND salud <= 0
    """)
    bajas_tick = []
    for m in muertos:
        db.execute("UPDATE agentes SET vivo = 0 WHERE id = ?", (m["id"],))
        bajas_total += 1
        desc_muerte = f"💀 {m['nombre']} ({m.get('rango', '')}) ha muerto en el Piso {m['piso_actual']}."
        bajas_tick.append(desc_muerte)
        db.execute(
            "INSERT INTO mensajes (piso, agente_nombre, accion, contenido, dia, hora) VALUES (?, ?, ?, ?, ?, ?)",
            (m["piso_actual"], "SISTEMA SILO", "alerta", desc_muerte, nuevo_dia, nueva_hora)
        )

    # Lotería de Nacimientos / Reemplazos de El Pacto (evita que el Silo quede vacío)
    vivos_row = db.query_one("SELECT COUNT(*) AS total FROM agentes WHERE COALESCE(vivo, 1) = 1")
    vivos_total = vivos_row["total"] if vivos_row else 0
    if vivos_total < 140 and comida >= 30 and (nueva_hora == 12 or vivos_total < 20):
        piso_vacio = db.query_one("""
            SELECT numero FROM pisos p
            WHERE NOT EXISTS (SELECT 1 FROM agentes a WHERE a.piso_actual = p.numero AND COALESCE(a.vivo, 1) = 1)
            ORDER BY RANDOM() LIMIT 1
        """)
        if piso_vacio:
            np = piso_vacio["numero"]
            nuevo_nombre = f"{random.choice(NOMBRES)}-{np}R"
            nuevo_rol = (
                "Judicial" if np == 3 else
                "Ingeniero TI" if np == 4 else
                "Sheriff" if np in (6, 45) else
                "Medico" if np in (20, 90) else
                "Mecanico" if np >= 140 else
                random.choice(ROLES)
            )
            db.execute(
                """INSERT INTO agentes (nombre, rol, rango, faccion, secta, devocion, piso_actual, hambre, energia, salud, vivo, sospecha, sindrome, en_limpieza, rasgo)
                   VALUES (?, ?, ?, ?, ?, 60, ?, 12, 88, 100, 1, 0, 0, 0, ?)""",
                (
                    nuevo_nombre,
                    nuevo_rol,
                    rango_por_estrato(np),
                    "Judicial" if nuevo_rol == "Judicial" else ("TI (Sistemas)" if nuevo_rol == "Ingeniero TI" else ("Mecánica" if nuevo_rol == "Mecanico" else random.choice(FACCIONES))),
                    random.choice(SECTAS),
                    np,
                    random.choice(RASGOS)
                )
            )
            db.execute(
                "INSERT INTO mensajes (piso, agente_nombre, accion, contenido, dia, hora) VALUES (?, ?, ?, ?, ?, ?)",
                (np, "EL PACTO", "hablar", f"📜 Lotería del Pacto: {nuevo_nombre} ({nuevo_rol}) fue asignado al Nivel {np}.", nuevo_dia, nueva_hora)
            )

    rumor_espontaneo = ""
    if random.random() < 0.22:
        rumor_espontaneo = random.choice(RUMORES_ALEATORIOS)
        piso_r = random.randint(1, TOTAL_PISOS)
        db.execute(
            """INSERT INTO rumores (texto, piso_origen, creado_por, dia, hora, visible_desde_hora, tipo_efecto, efecto_aplicado)
               VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
            (rumor_espontaneo, piso_r, "Susurro en la Escalera", nuevo_dia, nueva_hora, hora_abs_actual, clasificar_efecto_rumor(rumor_espontaneo))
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
        return jsonify({"ok": False, "error": "Todos los residentes han muerto. Usa Reiniciar Silo en la pestaña Control o visita /admin/reset."}), 400

    piso = db.query_one("SELECT * FROM pisos WHERE numero = ?", (agente["piso_actual"],))
    piso["sector"] = piso.get("sector") or sector_de_piso(piso["numero"], piso.get("tipo", ""))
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
    contexto_rumores = " | ".join([r["texto"][:80] for r in rumores_activos]) if rumores_activos else "Solo las cláusulas de El Pacto."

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
            "sensor_claridad": sensor,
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
    nuevo_estado_piso = "charla" if accion in ("hablar", "rezar", "predicar", "conspirar", "herejia", "investigar", "vigilar") else "normal"
    eventos_cooperacion = []
    eventos_silo = []
    sospecha_delta = decision.get("cambio_sospecha", 0)

    # 1. Bonus de trabajo en equipo si hay aliado (afinidad >= 35)
    es_equipo = bool(companero and relacion and relacion.get("afinidad", 0) >= 35)
    delta_extra_afinidad = 0

    if accion == "reparar":
        bonus_elec = 5 if es_equipo else 0
        elec = min(100, elec + 9 + bonus_elec)
        comida = max(0, comida - 2)
        c_local = max(0, c_local - 2)
        sospecha_delta -= 2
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
        sospecha_delta -= 1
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
        sospecha_delta -= 4
        db.execute("UPDATE agentes SET energia = MIN(100, energia + 10), hambre = MAX(0, hambre - 2), devocion = MAX(0, MIN(100, devocion + ?)) WHERE id = ?", (decision.get("cambio_devocion", 0), agente["id"]))
    elif accion == "predicar":
        elec = max(0, elec - 1)
        orden = min(100, orden + 2)
        fe = min(100, fe + 5)
        sospecha_delta -= 5
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 3), devocion = MAX(0, MIN(100, devocion + 6 + ?)) WHERE id = ?", (decision.get("cambio_devocion", 0), agente["id"]))
    elif accion == "herejia":
        orden = max(0, orden - 4)
        fe = max(0, fe - 6)
        sospecha_delta += 14
        vigilancia = min(100, vigilancia + 3)
        nuevo_estado_piso = "alerta"
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 3), devocion = MAX(0, MIN(100, devocion - 8 + ?)) WHERE id = ?", (decision.get("cambio_devocion", 0), agente["id"]))
    elif accion == "conspirar":
        elec = max(0, elec - 1)
        comida = max(0, comida - 1)
        orden = max(0, orden - 5)
        sospecha_delta += 16
        vigilancia = min(100, vigilancia + 4)
        nuevo_estado_piso = "alerta"
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 5), devocion = MAX(0, MIN(100, devocion + ?)) WHERE id = ?", (decision.get("cambio_devocion", 0), agente["id"]))
    elif accion == "investigar":
        sospecha_delta += 10
        vigilancia = min(100, vigilancia + 2)
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 4), devocion = MAX(0, MIN(100, devocion - 3 + ?)) WHERE id = ?", (decision.get("cambio_devocion", 0), agente["id"]))
        if random.random() < 0.35:
            nom_r, desc_r, pel_r = random.choice(RELIQUIAS_CATALOGO)
            db.execute(
                """INSERT INTO reliquias (nombre, descripcion, piso_actual, portador_id, portador_nombre, nivel_peligro, estado, hallada_dia, hallada_hora)
                   VALUES (?, ?, ?, ?, ?, ?, 'oculta', ?, ?)""",
                (nom_r, desc_r, piso["numero"], agente["id"], agente["nombre"], pel_r, nuevo_dia, nueva_hora)
            )
            sospecha_delta += pel_r * 5
            desc_rel = f"🔎 RELIQUIA PROHIBIDA: {agente['nombre']} halló '{nom_r}' en el Piso {piso['numero']}."
            eventos_silo.append(desc_rel)
            db.execute("INSERT INTO mensajes (piso, agente_nombre, accion, contenido, dia, hora) VALUES (?, ?, ?, ?, ?, ?)", (piso["numero"], "ARCHIVO", "investigar", desc_rel, nuevo_dia, nueva_hora))
    elif accion == "vigilar":
        orden = min(100, orden + 3)
        vigilancia = min(100, vigilancia + 4)
        sospecha_delta -= 6
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 3) WHERE id = ?", (agente["id"],))
        reliquia_local = db.query_one("SELECT * FROM reliquias WHERE piso_actual = ? AND estado = 'oculta' LIMIT 1", (piso["numero"],))
        if reliquia_local:
            db.execute(
                "UPDATE reliquias SET estado = 'confiscada', portador_id = NULL, portador_nombre = 'Archivo de Judicial' WHERE id = ?",
                (reliquia_local["id"],)
            )
            desc_conf = f"🕵️ CONFISCACIÓN: {agente['nombre']} incautó la reliquia '{reliquia_local['nombre']}' en P{piso['numero']}."
            eventos_silo.append(desc_conf)
            db.execute("INSERT INTO mensajes (piso, agente_nombre, accion, contenido, dia, hora) VALUES (?, ?, ?, ?, ?, ?)", (piso["numero"], "JUDICIAL", "vigilar", desc_conf, nuevo_dia, nueva_hora))
            if reliquia_local.get("portador_id"):
                db.execute("UPDATE agentes SET sospecha = MIN(100, COALESCE(sospecha, 0) + 25) WHERE id = ?", (reliquia_local["portador_id"],))
    elif accion == "salir":
        orden = max(0, orden - 6)
        fe = max(0, fe - 4)
        sospecha_delta += 28
        vigilancia = min(100, vigilancia + 6)
        nuevo_estado_piso = "alerta"
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 4), sindrome = 1 WHERE id = ?", (agente["id"],))
    else:
        elec = max(0, elec - 1)
        comida = max(0, comida - 1)
        c_local = max(0, c_local - 1)
        db.execute("UPDATE agentes SET energia = MAX(0, energia - 4), hambre = MIN(100, hambre + 3), devocion = MAX(0, MIN(100, devocion + ?)) WHERE id = ?", (decision.get("cambio_devocion", 0), agente["id"]))

    # Aplicar sospecha y verificar si Judicial lo envía automáticamente a La Limpieza
    nueva_sospecha = max(0, min(100, (agente.get("sospecha") or 0) + sospecha_delta))
    db.execute(
        "UPDATE agentes SET sospecha = ?, sindrome = CASE WHEN ? >= 55 THEN 1 ELSE COALESCE(sindrome, 0) END WHERE id = ?",
        (nueva_sospecha, nueva_sospecha, agente["id"])
    )
    if nueva_sospecha >= 95 and agente.get("vivo", 1) == 1:
        info_l = ejecutar_limpieza(
            db, agente,
            "Pidió salir / Sospecha crítica ante Judicial" if accion == "salir" else "Sospecha crítica y posesión prohibida",
            nuevo_dia, nueva_hora
        )
        sensor = 100
        limpiezas_total += 1
        bajas_total += 1
        orden = min(100, orden + 7)
        eventos_silo.append(info_l["descripcion"])
        bajas_tick.append(info_l["descripcion"])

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
        if agente.get("secta") != companero.get("secta") and accion in ("predicar", "herejia", "salir"):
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
    if nueva_sospecha < 95 and companero and c_local >= 40 and piso["energia_local"] >= 30 and random.random() < 0.35:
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
            desc_mig = f"🚶 {agente['nombre']} subió/bajó por la escalera del P{piso['numero']} al P{destino['numero']} para auxiliar el sector."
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
    elif rumores_activos and accion in ("hablar", "rezar", "predicar", "conspirar", "herejia", "investigar", "salir"):
        rumor_propagar = random.choice(rumores_activos)
        db.execute("UPDATE rumores SET menciones = menciones + 1 WHERE id = ?", (rumor_propagar["id"],))

    db.execute(
        "UPDATE estado_silo SET dia = ?, hora = ?, electricidad_total = ?, comida_total = ?, orden_politico = ?, fe_global = ?, bajas = ?, sensor_claridad = ?, vigilancia_judicial = ?, limpiezas_total = ? WHERE id = 1",
        (nuevo_dia, nueva_hora, elec, comida, orden, fe, bajas_total, sensor, vigilancia, limpiezas_total),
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
    salud_row = db.query_one("SELECT salud FROM agentes WHERE id = ?", (agente["id"],))
    salud_actual = salud_row["salud"] if salud_row else 0
    db.commit()
    db.close()
    invalidar_cache()

    texto_notif = (
        f"🏢 SILO 150 | Día {nuevo_dia} · {nueva_hora:02d}:00\n"
        f"📍 Piso {piso['numero']} ({piso['sector']} · {piso.get('estrato', estrato_de_piso(piso['numero']))})\n"
        f"👤 {agente['nombre']} [{agente.get('rango', '')} · {accion.upper()}]\n"
        f"🎭 {agente.get('faccion', '')} | Sospecha: {nueva_sospecha}%\n"
        f"💬 {mensaje}"
    )
    if companero and respuesta_companero:
        texto_notif += f"\n↩️ {companero['nombre']}: {respuesta_companero}"
    if rel_actualizada:
        texto_notif += f"\n🤝 Relación {agente['nombre']} ↔ {companero['nombre']}: {rel_actualizada['tipo']} ({rel_actualizada['afinidad']})"
    if eventos_silo:
        texto_notif += "\n\n📂 Eventos del Silo:\n" + "\n".join(f"• {e}" for e in eventos_silo)
    if eventos_cooperacion:
        texto_notif += "\n\n🤲 Cooperación:\n" + "\n".join(f"• {e}" for e in eventos_cooperacion)
    if rumor_espontaneo:
        texto_notif += f"\n\n🎲 Rumor en la escalera: {rumor_espontaneo}"
    if nuevo_rumor:
        texto_notif += f"\n\n🗣 Nuevo rumor: {nuevo_rumor}"
    if efectos_aplicados:
        texto_notif += "\n\n🌍 Efecto en el Silo:\n" + "\n".join(efectos_aplicados)
    if bajas_tick:
        texto_notif += "\n\n" + "\n".join(bajas_tick)
    if ultimas_web:
        texto_notif += "\n\n🕸 Acciones recientes web:\n" + "\n".join(f"• [{w['tipo']}] {w['descripcion']}" for w in ultimas_web)
    texto_notif += (
        f"\n\n⚡ Red {elec}% (Local {e_local_actualizado}%) | 🍲 {comida}% | 📜 Pacto {orden}% | 📺 Sensor {sensor}%"
        f"\n❤️ Salud {agente['nombre']}: {salud_actual}/100 | 🧹 Limpiezas: {limpiezas_total} | 💀 Bajas: {bajas_total}"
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
        "eventos_silo": eventos_silo,
        "nuevo_rumor": nuevo_rumor,
        "rumor_espontaneo": rumor_espontaneo,
        "efectos_aplicados": efectos_aplicados,
        "bajas": bajas_tick,
        "sensor_claridad": sensor,
        "sospecha": nueva_sospecha
    })


if __name__ == "__main__":
    app.run(debug=True, port=5000)