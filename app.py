import os
import random
import sqlite3
from flask import Flask, jsonify, render_template, request
from simulation import pensar_agente

app = Flask(__name__)
DB_PATH = os.environ.get("DB_PATH", "silo.db")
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


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    with open("schema.sql", "r", encoding="utf-8") as f:
        conn.executescript(f.read())

    # Sembrar pisos y agentes solo si está vacío
    existe = conn.execute("SELECT COUNT(*) FROM pisos").fetchone()[0]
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
            conn.execute(
                "INSERT INTO pisos (numero, tipo, estado) VALUES (?, ?, 'normal')",
                (n, tipo)
            )

        # Empezamos con 30 agentes distribuidos (puedes subirlo a 150+)
        pisos_iniciales = list(range(1, 15)) + list(range(140, 151)) + [20, 45, 75, 100, 120]
        for p in pisos_iniciales:
            conn.execute(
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
    conn.commit()
    conn.close()


init_db()


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/estado")
def api_estado():
    conn = get_db()
    silo = dict(conn.execute("SELECT * FROM estado_silo WHERE id = 1").fetchone())
    pisos = [dict(r) for r in conn.execute("SELECT * FROM pisos ORDER BY numero ASC").fetchall()]
    ultimos = [dict(r) for r in conn.execute(
        "SELECT * FROM mensajes ORDER BY id DESC LIMIT 10"
    ).fetchall()]
    conn.close()
    return jsonify({"silo": silo, "pisos": pisos, "ultimos": ultimos})


@app.route("/api/piso/<int:numero>")
def api_piso(numero):
    conn = get_db()
    piso = conn.execute("SELECT * FROM pisos WHERE numero = ?", (numero,)).fetchone()
    if not piso:
        conn.close()
        return jsonify({"error": "Piso no encontrado"}), 404

    agentes = [dict(r) for r in conn.execute(
        "SELECT * FROM agentes WHERE piso_actual = ?", (numero,)
    ).fetchall()]
    mensajes = [dict(r) for r in conn.execute(
        "SELECT * FROM mensajes WHERE piso = ? ORDER BY id DESC LIMIT 30", (numero,)
    ).fetchall()]
    conn.close()
    return jsonify({"piso": dict(piso), "agentes": agentes, "mensajes": mensajes})


@app.route("/tick", methods=["POST", "GET"])
def tick():
    """Avanza 1 hora en el silo y activa 1 agente con Gemini Flash."""
    conn = get_db()
    silo = dict(conn.execute("SELECT * FROM estado_silo WHERE id = 1").fetchone())

    # 1. Lógica determinista (sin gastar IA)
    nueva_hora = silo["hora"] + 1
    nuevo_dia = silo["dia"]
    if nueva_hora >= 24:
        nueva_hora = 0
        nuevo_dia += 1

    elec = max(0, min(100, silo["electricidad_total"] - random.randint(0, 2)))
    comida = max(0, min(100, silo["comida_total"] - random.randint(0, 2)))

    conn.execute("UPDATE agentes SET hambre = MIN(100, hambre + 2), energia = MAX(0, energia - 3)")

    # 2. Elegir un agente al azar para pensar/hablar
    agente = dict(conn.execute("SELECT * FROM agentes ORDER BY RANDOM() LIMIT 1").fetchone())
    piso = dict(conn.execute("SELECT * FROM pisos WHERE numero = ?", (agente["piso_actual"],)).fetchone())

    ultimo = conn.execute(
        "SELECT contenido FROM mensajes WHERE piso = ? ORDER BY id DESC LIMIT 1",
        (piso["numero"],)
    ).fetchone()
    ultimo_msg = ultimo["contenido"] if ultimo else "Todo está tranquilo en el pasillo."

    # Llamada a Gemini Flash
    try:
        decision = pensar_agente(agente, piso, {
            "dia": nuevo_dia,
            "hora": nueva_hora,
            "electricidad_total": elec,
            "comida_total": comida,
        }, ultimo_msg)
    except Exception as e:
        conn.close()
        return jsonify({"ok": False, "error": str(e)}), 500

    accion = decision.get("accion", "hablar")
    mensaje = decision.get("mensaje", "Revisando el sector.")

    # 3. Aplicar efectos de la acción
    nuevo_estado_piso = "charla" if accion == "hablar" else "normal"
    if accion == "reparar":
        elec = min(100, elec + 5)
    elif accion == "cocinar":
        comida = min(100, comida + 5)
        conn.execute("UPDATE agentes SET hambre = MAX(0, hambre - 25) WHERE id = ?", (agente["id"],))
    elif accion == "descansar":
        conn.execute("UPDATE agentes SET energia = MIN(100, energia + 30) WHERE id = ?", (agente["id"],))

    if elec < 25 or comida < 25:
        nuevo_estado_piso = "alerta"

    conn.execute(
        "UPDATE estado_silo SET dia = ?, hora = ?, electricidad_total = ?, comida_total = ? WHERE id = 1",
        (nuevo_dia, nueva_hora, elec, comida),
    )
    conn.execute("UPDATE pisos SET estado = ? WHERE numero = ?", (nuevo_estado_piso, piso["numero"]))
    conn.execute(
        """INSERT INTO mensajes (piso, agente_nombre, accion, contenido, dia, hora)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (piso["numero"], agente["nombre"], accion, mensaje, nuevo_dia, nueva_hora),
    )

    conn.commit()
    conn.close()

    return jsonify({
        "ok": True,
        "piso": piso["numero"],
        "agente": agente["nombre"],
        "accion": accion,
        "mensaje": mensaje
    })


if __name__ == "__main__":
    app.run(debug=True, port=5000)