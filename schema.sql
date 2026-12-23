CREATE TABLE IF NOT EXISTS estado_silo (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    dia INTEGER DEFAULT 1,
    hora INTEGER DEFAULT 8,
    electricidad_total INTEGER DEFAULT 100,
    comida_total INTEGER DEFAULT 100,
    orden_politico INTEGER DEFAULT 70,
    fe_global INTEGER DEFAULT 65,
    bajas INTEGER DEFAULT 0,
    sensor_claridad INTEGER DEFAULT 72,
    limpiezas_total INTEGER DEFAULT 0,
    vigilancia_judicial INTEGER DEFAULT 45
);

CREATE TABLE IF NOT EXISTS pisos (
    numero INTEGER PRIMARY KEY,
    tipo TEXT NOT NULL,
    sector TEXT DEFAULT '',
    estado TEXT DEFAULT 'normal',
    energia_local INTEGER DEFAULT 100,
    comida_local INTEGER DEFAULT 100,
    estrato TEXT DEFAULT 'Medio'
);

CREATE TABLE IF NOT EXISTS agentes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre TEXT NOT NULL,
    rol TEXT NOT NULL,
    rango TEXT DEFAULT 'Ciudadano',
    faccion TEXT DEFAULT 'Alcaldía y El Pacto',
    secta TEXT DEFAULT 'Ortodoxos del Pacto',
    devocion INTEGER DEFAULT 60,
    piso_actual INTEGER NOT NULL,
    hambre INTEGER DEFAULT 20,
    energia INTEGER DEFAULT 80,
    rasgo TEXT NOT NULL,
    vivo INTEGER DEFAULT 1,
    salud INTEGER DEFAULT 100,
    sospecha INTEGER DEFAULT 0,
    sindrome INTEGER DEFAULT 0,
    en_limpieza INTEGER DEFAULT 0,
    FOREIGN KEY (piso_actual) REFERENCES pisos(numero)
);

CREATE TABLE IF NOT EXISTS relaciones (
    agente_a INTEGER NOT NULL,
    agente_b INTEGER NOT NULL,
    afinidad INTEGER DEFAULT 0,
    tipo TEXT DEFAULT 'Conocido',
    recuerdo TEXT DEFAULT '',
    actualizado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (agente_a, agente_b)
);

CREATE TABLE IF NOT EXISTS mensajes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    piso INTEGER NOT NULL,
    agente_nombre TEXT NOT NULL,
    accion TEXT NOT NULL,
    contenido TEXT NOT NULL,
    dia INTEGER NOT NULL,
    hora INTEGER NOT NULL,
    creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS rumores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    texto TEXT NOT NULL,
    piso_origen INTEGER NOT NULL,
    creado_por TEXT NOT NULL,
    menciones INTEGER DEFAULT 1,
    dia INTEGER NOT NULL,
    hora INTEGER NOT NULL,
    visible_desde_hora INTEGER DEFAULT 0,
    tipo_efecto TEXT DEFAULT 'tension',
    efecto_aplicado INTEGER DEFAULT 0,
    creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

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
);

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
);

CREATE TABLE IF NOT EXISTS acciones_web (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tipo TEXT NOT NULL,
    descripcion TEXT NOT NULL,
    dia INTEGER NOT NULL,
    hora INTEGER NOT NULL,
    creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

INSERT OR IGNORE INTO estado_silo (id) VALUES (1);