CREATE TABLE IF NOT EXISTS estado_silo (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    dia INTEGER DEFAULT 1,
    hora INTEGER DEFAULT 8,
    electricidad_total INTEGER DEFAULT 100,
    comida_total INTEGER DEFAULT 100
);

CREATE TABLE IF NOT EXISTS pisos (
    numero INTEGER PRIMARY KEY,
    tipo TEXT NOT NULL, -- 'Generador', 'Hidroponia', 'Cocina', 'Vivienda'
    estado TEXT DEFAULT 'normal', -- 'normal', 'charla', 'alerta'
    energia_local INTEGER DEFAULT 100,
    comida_local INTEGER DEFAULT 100
);

CREATE TABLE IF NOT EXISTS agentes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre TEXT NOT NULL,
    rol TEXT NOT NULL, -- 'Tecnico', 'Cocinero', 'Agronomo'
    piso_actual INTEGER NOT NULL,
    hambre INTEGER DEFAULT 20,   -- 0 = lleno, 100 = critico
    energia INTEGER DEFAULT 80,  -- 0 = agotado, 100 = descansado
    rasgo TEXT NOT NULL,
    FOREIGN KEY (piso_actual) REFERENCES pisos(numero)
);

CREATE TABLE IF NOT EXISTS mensajes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    piso INTEGER NOT NULL,
    agente_nombre TEXT NOT NULL,
    accion TEXT NOT NULL, -- 'hablar', 'cocinar', 'reparar', 'descansar'
    contenido TEXT NOT NULL,
    dia INTEGER NOT NULL,
    hora INTEGER NOT NULL,
    creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

INSERT OR IGNORE INTO estado_silo (id) VALUES (1);