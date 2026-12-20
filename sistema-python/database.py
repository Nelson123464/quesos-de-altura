"""
database.py — Capa de datos del Sistema Integral de Ventas de Quesos de Altura S.A.C.

Responsabilidades:
    * Abrir la conexión SQLite con integridad referencial activada.
    * Crear el modelo relacional completo (28 tablas), índices y triggers.
    * Ofrecer utilidades comunes: transacciones, validación de DNI/RUC, cálculo de IGV.

Adaptación al negocio quesero:
    * La variante (SKU) es producto × presentación (1 kg, 500 g, 250 g) × variedad (Clásico, Ahumado…).
    * Los insumos (leche, cuajo, sal, esporas, empaques, gas) también son variantes del catálogo,
      en la línea 'Insumos': entran por compra y salen por CONSUMO_PRODUCCION, nunca por venta.
    * Los quesos entran al almacén por INGRESO_PRODUCCION (orden de producción), no por compra.

Uso por línea de comandos:
    python database.py --reset      # borra y vuelve a crear la BD con datos semilla

Principio de diseño: la integridad se protege EN LA BASE DE DATOS (CHECK, UNIQUE,
FOREIGN KEY, TRIGGER), no solo en Python. Así, aunque alguien escriba SQL a mano,
no puede dejar stock negativo ni borrar un movimiento del kardex.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator

import config

# ---------------------------------------------------------------------------
# Esquema relacional
# ---------------------------------------------------------------------------
ESQUEMA_SQL = """
-- ===================== MAESTROS =====================
CREATE TABLE IF NOT EXISTS empresa (
    id              INTEGER PRIMARY KEY,
    ruc             TEXT NOT NULL UNIQUE,
    razon_social    TEXT NOT NULL,
    direccion       TEXT,
    whatsapp        TEXT,
    regimen         TEXT
);
CREATE TABLE IF NOT EXISTS tienda (
    id          INTEGER PRIMARY KEY,
    id_empresa  INTEGER NOT NULL REFERENCES empresa(id),
    codigo      TEXT NOT NULL UNIQUE,
    nombre      TEXT NOT NULL,
    direccion   TEXT
);
CREATE TABLE IF NOT EXISTS rol (
    id      INTEGER PRIMARY KEY,
    nombre  TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS usuario (
    id          INTEGER PRIMARY KEY,
    id_tienda   INTEGER REFERENCES tienda(id),
    id_rol      INTEGER NOT NULL REFERENCES rol(id),
    username    TEXT NOT NULL,
    nombre      TEXT NOT NULL,
    dni         TEXT,
    clave_hash  TEXT NOT NULL,
    sal         TEXT NOT NULL,
    activo      INTEGER NOT NULL DEFAULT 1 CHECK (activo IN (0, 1)),
    -- 1 = cuenta de prueba: entra con el mismo usuario pero en SOLO LECTURA (no modifica ni genera reportes)
    solo_lectura INTEGER NOT NULL DEFAULT 0 CHECK (solo_lectura IN (0, 1)),
    -- código de acceso de encargados, cajeros y demás personal: lo genera y lo ve el gerente (módulo Personal)
    codigo_acceso TEXT,
    UNIQUE (username, solo_lectura)
);
CREATE TABLE IF NOT EXISTS empleado (
    id              INTEGER PRIMARY KEY,
    id_usuario      INTEGER NOT NULL UNIQUE REFERENCES usuario(id),
    id_tienda       INTEGER NOT NULL REFERENCES tienda(id),
    cargo           TEXT NOT NULL,
    sueldo_base     REAL NOT NULL DEFAULT 0 CHECK (sueldo_base >= 0),
    meta_mensual    REAL NOT NULL DEFAULT 0 CHECK (meta_mensual >= 0)
);

-- ===================== CATÁLOGO =====================
CREATE TABLE IF NOT EXISTS categoria (
    id      INTEGER PRIMARY KEY,
    nombre  TEXT NOT NULL UNIQUE,
    linea   TEXT NOT NULL DEFAULT 'Base' CHECK (linea IN ('Base','Azul','Insumos'))
);
CREATE TABLE IF NOT EXISTS producto (
    id              INTEGER PRIMARY KEY,
    codigo          TEXT NOT NULL UNIQUE,
    nombre          TEXT NOT NULL,
    id_categoria    INTEGER NOT NULL REFERENCES categoria(id),
    marca           TEXT DEFAULT 'Quesos de Altura',
    codigo_sunat    TEXT,
    unidad_medida   TEXT NOT NULL DEFAULT 'NIU',
    activo          INTEGER NOT NULL DEFAULT 1
);
-- La variante (producto-presentación-variedad) es donde vive el stock real: el SKU.
-- En los insumos, precio_venta guarda el COSTO DE REFERENCIA (no se venden).
CREATE TABLE IF NOT EXISTS variante (
    id              INTEGER PRIMARY KEY,
    id_producto     INTEGER NOT NULL REFERENCES producto(id),
    sku             TEXT NOT NULL UNIQUE,
    presentacion    TEXT NOT NULL,         -- 1KG, 500G, 250G (en insumos: LITRO, LOTE, KG...)
    variedad        TEXT NOT NULL,         -- Clásico, Ahumado, Finas hierbas, Reserva...
    costo_promedio  REAL NOT NULL DEFAULT 0 CHECK (costo_promedio >= 0),
    precio_venta    REAL NOT NULL CHECK (precio_venta > 0),
    stock_minimo    INTEGER NOT NULL DEFAULT 3 CHECK (stock_minimo >= 0),
    activo          INTEGER NOT NULL DEFAULT 1,
    UNIQUE (id_producto, presentacion, variedad)
);
CREATE TABLE IF NOT EXISTS stock (
    id_variante INTEGER NOT NULL REFERENCES variante(id),
    id_tienda   INTEGER NOT NULL REFERENCES tienda(id),
    cantidad    INTEGER NOT NULL DEFAULT 0 CHECK (cantidad >= 0),  -- nunca negativo
    PRIMARY KEY (id_variante, id_tienda)
);

-- ===================== INVENTARIO (KARDEX) =====================
CREATE TABLE IF NOT EXISTS movimiento_inv (
    id              INTEGER PRIMARY KEY,
    fecha           TEXT NOT NULL,
    id_variante     INTEGER NOT NULL REFERENCES variante(id),
    id_tienda       INTEGER NOT NULL REFERENCES tienda(id),
    tipo            TEXT NOT NULL CHECK (tipo IN ('ENTRADA_COMPRA','SALIDA_VENTA','DEVOLUCION',
                                                  'AJUSTE_ENTRADA','AJUSTE_SALIDA',
                                                  'TRANSFERENCIA_ENTRADA','TRANSFERENCIA_SALIDA',
                                                  'INGRESO_PRODUCCION','CONSUMO_PRODUCCION',
                                                  'SALDO_INICIAL')),
    cantidad        INTEGER NOT NULL CHECK (cantidad <> 0),   -- + entra, - sale
    costo_unit      REAL NOT NULL CHECK (costo_unit >= 0),
    saldo_cantidad  INTEGER NOT NULL,      -- saldo de la variante en esa tienda tras el movimiento
    costo_promedio  REAL NOT NULL,         -- costo promedio ponderado vigente tras el movimiento
    documento       TEXT,                  -- B001-00000123, OC-000045, OP-000012, AJ-000003...
    motivo          TEXT,
    id_usuario      INTEGER REFERENCES usuario(id)
);

-- ===================== COMPRAS =====================
CREATE TABLE IF NOT EXISTS proveedor (
    id                  INTEGER PRIMARY KEY,
    ruc                 TEXT NOT NULL UNIQUE CHECK (length(ruc) = 11),
    razon_social        TEXT NOT NULL,
    telefono            TEXT,
    condiciones_pago    TEXT DEFAULT 'Contado'
);
CREATE TABLE IF NOT EXISTS orden_compra (
    id              INTEGER PRIMARY KEY,
    id_proveedor    INTEGER NOT NULL REFERENCES proveedor(id),
    id_tienda       INTEGER NOT NULL REFERENCES tienda(id),
    fecha           TEXT NOT NULL,
    documento_prov  TEXT,                -- factura del proveedor
    estado          TEXT NOT NULL DEFAULT 'RECIBIDA' CHECK (estado IN ('EMITIDA','RECIBIDA','ANULADA')),
    total           REAL NOT NULL DEFAULT 0,
    id_lote         INTEGER REFERENCES lote_importacion(id),
    UNIQUE (id_proveedor, documento_prov, id_tienda)
);
CREATE TABLE IF NOT EXISTS oc_detalle (
    id              INTEGER PRIMARY KEY,
    id_orden_compra INTEGER NOT NULL REFERENCES orden_compra(id),
    id_variante     INTEGER NOT NULL REFERENCES variante(id),
    cantidad        INTEGER NOT NULL CHECK (cantidad > 0),
    costo_unit      REAL NOT NULL CHECK (costo_unit >= 0),
    subtotal        REAL NOT NULL
);

-- ===================== PRODUCCIÓN =====================
-- Orden de producción: ingreso de queso madurado al almacén de la planta. Consume insumos
-- según la receta de config.RECETA (12.5 L de leche por kg, empaques, sal, cuajo, esporas, gas).
CREATE TABLE IF NOT EXISTS orden_produccion (
    id              INTEGER PRIMARY KEY,
    fecha           TEXT NOT NULL,
    id_tienda       INTEGER NOT NULL REFERENCES tienda(id),
    id_variante     INTEGER NOT NULL REFERENCES variante(id),
    cantidad        INTEGER NOT NULL CHECK (cantidad > 0),      -- piezas producidas
    kg              REAL NOT NULL CHECK (kg > 0),
    litros_leche    INTEGER NOT NULL CHECK (litros_leche >= 0),
    costo_unit      REAL NOT NULL CHECK (costo_unit >= 0),       -- costo estándar por pieza
    documento       TEXT NOT NULL UNIQUE,                        -- OP-000001
    id_usuario      INTEGER REFERENCES usuario(id)
);

-- ===================== CLIENTES =====================
CREATE TABLE IF NOT EXISTS cliente (
    id              INTEGER PRIMARY KEY,
    tipo_doc        TEXT NOT NULL CHECK (tipo_doc IN ('DNI','RUC','-')),
    nro_doc         TEXT NOT NULL UNIQUE,
    nombre          TEXT NOT NULL,
    telefono        TEXT,
    email           TEXT,
    fecha_registro  TEXT,
    -- datos comerciales (Tabla 4 del proyecto): permiten preseleccionar canal y comprobante en el POS
    segmento        TEXT DEFAULT 'Consumidor final',   -- Retail moderno premium, Restaurantes de autor...
    ciudad          TEXT DEFAULT 'Puno',
    canal           TEXT DEFAULT 'Venta directa' CHECK (canal IN ('Venta directa','Mayorista')),
    direccion       TEXT
);

-- ===================== VENTAS =====================
CREATE TABLE IF NOT EXISTS venta (
    id                  INTEGER PRIMARY KEY,
    fecha               TEXT NOT NULL,
    id_tienda           INTEGER NOT NULL REFERENCES tienda(id),
    id_cliente          INTEGER NOT NULL REFERENCES cliente(id),
    id_vendedor         INTEGER NOT NULL REFERENCES empleado(id),
    id_usuario          INTEGER NOT NULL REFERENCES usuario(id),
    id_turno            INTEGER NOT NULL REFERENCES turno_caja(id),
    tipo_comprobante    TEXT NOT NULL CHECK (tipo_comprobante IN ('BOLETA','FACTURA')),
    subtotal            REAL NOT NULL,   -- base imponible (valor de venta sin IGV)
    igv                 REAL NOT NULL,
    descuento           REAL NOT NULL DEFAULT 0,
    total               REAL NOT NULL CHECK (total >= 0),
    costo_total         REAL NOT NULL DEFAULT 0,
    estado              TEXT NOT NULL DEFAULT 'EMITIDA' CHECK (estado IN ('EMITIDA','ANULADA')),
    origen              TEXT NOT NULL DEFAULT 'POS' CHECK (origen IN ('POS','IMPORTACION','HISTORICO','MIGRACION'))
);
CREATE TABLE IF NOT EXISTS venta_detalle (
    id              INTEGER PRIMARY KEY,
    id_venta        INTEGER NOT NULL REFERENCES venta(id),
    id_variante     INTEGER NOT NULL REFERENCES variante(id),
    cantidad        INTEGER NOT NULL CHECK (cantidad > 0),
    precio_unit     REAL NOT NULL CHECK (precio_unit >= 0),  -- precio de etiqueta (incluye IGV)
    descuento       REAL NOT NULL DEFAULT 0,
    valor_venta     REAL NOT NULL,     -- base imponible de la línea
    igv             REAL NOT NULL,
    importe         REAL NOT NULL,     -- total de la línea (con IGV)
    costo_unit      REAL NOT NULL      -- costo promedio vigente al vender (para el margen)
);
CREATE TABLE IF NOT EXISTS pago (
    id          INTEGER PRIMARY KEY,
    id_venta    INTEGER NOT NULL REFERENCES venta(id),
    forma_pago  TEXT NOT NULL CHECK (forma_pago IN ('EFECTIVO','YAPE_PLIN','TARJETA','TRANSFERENCIA')),
    monto       REAL NOT NULL CHECK (monto > 0)
);

-- ===================== COMPROBANTES (SUNAT) =====================
CREATE TABLE IF NOT EXISTS serie_correlativo (
    serie           TEXT PRIMARY KEY,
    id_tienda       INTEGER NOT NULL REFERENCES tienda(id),
    tipo            TEXT NOT NULL CHECK (tipo IN ('BOLETA','FACTURA','NOTA_CREDITO')),
    ultimo_numero   INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS comprobante (
    id                  INTEGER PRIMARY KEY,
    id_venta            INTEGER NOT NULL REFERENCES venta(id),
    tipo                TEXT NOT NULL CHECK (tipo IN ('BOLETA','FACTURA','NOTA_CREDITO')),
    serie               TEXT NOT NULL,
    numero              INTEGER NOT NULL,
    fecha               TEXT NOT NULL,
    tipo_doc_receptor   TEXT NOT NULL,
    doc_receptor        TEXT NOT NULL,
    nombre_receptor     TEXT NOT NULL,
    base_imponible      REAL NOT NULL,
    igv                 REAL NOT NULL,
    total               REAL NOT NULL,
    estado_sunat        TEXT NOT NULL DEFAULT 'PENDIENTE'
                        CHECK (estado_sunat IN ('PENDIENTE','ACEPTADO','RECHAZADO','ANULADO')),
    codigo_respuesta    TEXT,
    mensaje_sunat       TEXT,
    id_comprobante_ref  INTEGER REFERENCES comprobante(id),   -- para notas de crédito
    UNIQUE (serie, numero),
    CHECK (abs(base_imponible + igv - total) < 0.005)          -- base + IGV = total, siempre
);
CREATE TABLE IF NOT EXISTS nota_credito (
    id                      INTEGER PRIMARY KEY,
    id_comprobante_origen   INTEGER NOT NULL REFERENCES comprobante(id),
    id_comprobante_nc       INTEGER NOT NULL REFERENCES comprobante(id),
    motivo                  TEXT NOT NULL,
    monto                   REAL NOT NULL,
    fecha                   TEXT NOT NULL
);

-- ===================== CAJA / TESORERÍA =====================
CREATE TABLE IF NOT EXISTS caja (
    id          INTEGER PRIMARY KEY,
    id_tienda   INTEGER NOT NULL REFERENCES tienda(id),
    nombre      TEXT NOT NULL,
    activa      INTEGER NOT NULL DEFAULT 1 CHECK (activa IN (0, 1)),
    UNIQUE (id_tienda, nombre)
);

-- id_usuario = cajero RESPONSABLE de la caja en ese turno; id_abierto_por / id_cerrado_por = quién lo hizo
CREATE TABLE IF NOT EXISTS turno_caja (
    id                  INTEGER PRIMARY KEY,
    id_tienda           INTEGER NOT NULL REFERENCES tienda(id),
    id_usuario          INTEGER NOT NULL REFERENCES usuario(id),
    id_caja             INTEGER REFERENCES caja(id),
    id_abierto_por      INTEGER REFERENCES usuario(id),
    id_cerrado_por      INTEGER REFERENCES usuario(id),
    fecha_apertura      TEXT NOT NULL,
    monto_apertura      REAL NOT NULL CHECK (monto_apertura >= 0),
    fecha_cierre        TEXT,
    efectivo_teorico    REAL,
    efectivo_contado    REAL,
    diferencia          REAL,
    justificacion       TEXT,
    estado              TEXT NOT NULL DEFAULT 'ABIERTO' CHECK (estado IN ('ABIERTO','CERRADO'))
);
-- Una tienda solo puede tener un turno abierto a la vez
CREATE TABLE IF NOT EXISTS movimiento_caja (
    id          INTEGER PRIMARY KEY,
    id_turno    INTEGER NOT NULL REFERENCES turno_caja(id),
    fecha       TEXT NOT NULL,
    tipo        TEXT NOT NULL CHECK (tipo IN ('APERTURA','INGRESO','EGRESO','CIERRE')),
    forma_pago  TEXT NOT NULL DEFAULT 'EFECTIVO',
    concepto    TEXT NOT NULL,
    monto       REAL NOT NULL CHECK (monto >= 0),
    id_venta    INTEGER REFERENCES venta(id)
);
CREATE TABLE IF NOT EXISTS arqueo_detalle (
    id              INTEGER PRIMARY KEY,
    id_turno        INTEGER NOT NULL REFERENCES turno_caja(id),
    denominacion    REAL NOT NULL,
    cantidad        INTEGER NOT NULL CHECK (cantidad >= 0),
    subtotal        REAL NOT NULL
);

-- ===================== PERSONAL / COMISIONES =====================
CREATE TABLE IF NOT EXISTS regla_comision (
    id                  INTEGER PRIMARY KEY,
    nombre              TEXT NOT NULL,
    porcentaje          REAL NOT NULL CHECK (porcentaje BETWEEN 0 AND 1),
    bono_porcentaje     REAL NOT NULL DEFAULT 0 CHECK (bono_porcentaje BETWEEN 0 AND 1),
    vigente_desde       TEXT NOT NULL,
    activa              INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS comision_calc (
    id                  INTEGER PRIMARY KEY,
    id_empleado         INTEGER NOT NULL REFERENCES empleado(id),
    periodo             TEXT NOT NULL,           -- YYYY-MM
    ventas_netas        REAL NOT NULL DEFAULT 0,
    meta                REAL NOT NULL DEFAULT 0,
    comision_base       REAL NOT NULL DEFAULT 0,
    bono                REAL NOT NULL DEFAULT 0,
    total_comision      REAL NOT NULL DEFAULT 0,
    UNIQUE (id_empleado, periodo)
);

-- ===================== PÁGINA WEB: CUENTAS, SESIONES Y PEDIDOS =====================
-- Cuenta web del cliente (entra con su DNI/RUC y una contraseña que él elige; la ficha es la misma del POS)
CREATE TABLE IF NOT EXISTS cliente_web (
    id_cliente      INTEGER PRIMARY KEY REFERENCES cliente(id),
    clave_hash      TEXT NOT NULL,
    sal             TEXT NOT NULL,
    fecha_registro  TEXT NOT NULL,
    activo          INTEGER NOT NULL DEFAULT 1 CHECK (activo IN (0, 1))
);
-- Sesión del portal (token aleatorio con vencimiento): de un cliente o de un trabajador
CREATE TABLE IF NOT EXISTS sesion_web (
    token           TEXT PRIMARY KEY,
    tipo            TEXT NOT NULL CHECK (tipo IN ('CLIENTE','PERSONAL')),
    id_cliente      INTEGER REFERENCES cliente(id),
    id_usuario      INTEGER REFERENCES usuario(id),
    creada          TEXT NOT NULL,
    expira          TEXT NOT NULL
);
-- Pedido hecho desde la página web: queda PENDIENTE hasta que el personal lo confirma (se vuelve venta con
-- comprobante) o lo rechaza. El stock se descuenta recién al confirmar (regla de oro de la venta).
CREATE TABLE IF NOT EXISTS pedido_web (
    id              INTEGER PRIMARY KEY,
    fecha           TEXT NOT NULL,
    id_cliente      INTEGER NOT NULL REFERENCES cliente(id),
    estado          TEXT NOT NULL DEFAULT 'PENDIENTE'
                    CHECK (estado IN ('PENDIENTE','CONFIRMADO','RECHAZADO','CANCELADO')),
    tipo_pedido     TEXT,                           -- Consumo personal, Restaurante, Tienda, Regalo...
    ciudad          TEXT,
    direccion       TEXT,
    forma_pago      TEXT NOT NULL DEFAULT 'TRANSFERENCIA',
    comprobante     TEXT NOT NULL DEFAULT 'BOLETA' CHECK (comprobante IN ('BOLETA','FACTURA')),
    comentario      TEXT,
    total_estimado  REAL NOT NULL DEFAULT 0,
    id_venta        INTEGER REFERENCES venta(id),   -- venta creada al confirmar
    id_usuario_atiende INTEGER REFERENCES usuario(id),
    fecha_atencion  TEXT,
    motivo_rechazo  TEXT
);
CREATE TABLE IF NOT EXISTS pedido_web_detalle (
    id              INTEGER PRIMARY KEY,
    id_pedido       INTEGER NOT NULL REFERENCES pedido_web(id),
    id_variante     INTEGER NOT NULL REFERENCES variante(id),
    cantidad        INTEGER NOT NULL CHECK (cantidad > 0),
    precio_unit     REAL NOT NULL CHECK (precio_unit >= 0)
);
CREATE INDEX IF NOT EXISTS ix_pedido_web_estado ON pedido_web(estado, fecha);

-- ===================== IMPORTACIONES Y AUDITORÍA =====================
CREATE TABLE IF NOT EXISTS lote_importacion (
    id              INTEGER PRIMARY KEY,
    fecha           TEXT NOT NULL,
    archivo         TEXT NOT NULL,
    tipo            TEXT NOT NULL,
    hash_sha256     TEXT NOT NULL UNIQUE,      -- impide importar dos veces el mismo archivo
    filas_leidas    INTEGER NOT NULL DEFAULT 0,
    insertadas      INTEGER NOT NULL DEFAULT 0,
    actualizadas    INTEGER NOT NULL DEFAULT 0,
    rechazadas      INTEGER NOT NULL DEFAULT 0,
    archivo_errores TEXT
);
CREATE TABLE IF NOT EXISTS log_auditoria (
    id              INTEGER PRIMARY KEY,
    fecha           TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    tabla           TEXT NOT NULL,
    accion          TEXT NOT NULL,
    id_registro     INTEGER,
    datos_antes     TEXT,
    datos_despues   TEXT
);

-- ===================== ÍNDICES (velocidad del dashboard) =====================
CREATE INDEX IF NOT EXISTS ix_venta_fecha      ON venta(fecha);
CREATE INDEX IF NOT EXISTS ix_venta_vendedor   ON venta(id_vendedor, fecha);
CREATE INDEX IF NOT EXISTS ix_venta_cliente    ON venta(id_cliente);
CREATE INDEX IF NOT EXISTS ix_vdet_venta       ON venta_detalle(id_venta);
CREATE INDEX IF NOT EXISTS ix_vdet_variante    ON venta_detalle(id_variante);
CREATE INDEX IF NOT EXISTS ix_mov_variante     ON movimiento_inv(id_variante, id_tienda, fecha);
CREATE INDEX IF NOT EXISTS ix_mov_fecha        ON movimiento_inv(fecha);
CREATE INDEX IF NOT EXISTS ix_comp_fecha       ON comprobante(fecha);
CREATE INDEX IF NOT EXISTS ix_movcaja_turno    ON movimiento_caja(id_turno);
CREATE INDEX IF NOT EXISTS ix_pago_venta       ON pago(id_venta);
CREATE INDEX IF NOT EXISTS ix_op_fecha         ON orden_produccion(fecha);

-- ===================== TRIGGERS =====================
-- 1) Kardex inmutable: un movimiento registrado no se edita ni se borra.
CREATE TRIGGER IF NOT EXISTS trg_kardex_no_update
BEFORE UPDATE ON movimiento_inv
BEGIN
    SELECT RAISE(ABORT, 'El kardex es inmutable: registre un movimiento de ajuste');
END;
CREATE TRIGGER IF NOT EXISTS trg_kardex_no_delete
BEFORE DELETE ON movimiento_inv
BEGIN
    SELECT RAISE(ABORT, 'El kardex es inmutable: registre un movimiento de ajuste');
END;

-- 2) Auditoría de cambios de precio o costo
-- Bitácora de actividades: QUIÉN hizo QUÉ, CUÁNDO y DESDE DÓNDE (escritorio o portal web).
-- Registra inicios de sesión, aperturas y cierres de caja, ventas, anulaciones, compras, producción, cambios de
-- personal, reportes generados y envíos por correo o USB. Solo se agregan filas: no se modifican ni se borran.
CREATE TABLE IF NOT EXISTS bitacora (
    id          INTEGER PRIMARY KEY,
    fecha       TEXT NOT NULL,
    id_usuario  INTEGER REFERENCES usuario(id),
    usuario     TEXT NOT NULL,                 -- usuario de acceso (gerente, cajero.planta...) o «sistema»
    nombre      TEXT,                          -- nombre de la persona
    rol         TEXT,
    id_tienda   INTEGER REFERENCES tienda(id),
    modulo      TEXT NOT NULL,                 -- Acceso, Caja, Ventas, Compras, Producción, Personal, Reportes...
    accion      TEXT NOT NULL,                 -- INICIO_SESION, APERTURA_CAJA, VENTA, ANULACION, ENVIO_CORREO...
    detalle     TEXT,
    origen      TEXT NOT NULL DEFAULT 'ESCRITORIO' CHECK (origen IN ('ESCRITORIO','WEB','SISTEMA'))
);
CREATE INDEX IF NOT EXISTS ix_bitacora_fecha   ON bitacora(fecha);
CREATE INDEX IF NOT EXISTS ix_bitacora_usuario ON bitacora(id_usuario, fecha);
CREATE INDEX IF NOT EXISTS ix_venta_usuario    ON venta(id_usuario, fecha);
CREATE INDEX IF NOT EXISTS ix_venta_turno      ON venta(id_turno);
CREATE TRIGGER IF NOT EXISTS trg_bitacora_no_update
BEFORE UPDATE ON bitacora
BEGIN
    SELECT RAISE(ABORT, 'La bitácora no se modifica');
END;
CREATE TRIGGER IF NOT EXISTS trg_bitacora_no_delete
BEFORE DELETE ON bitacora
BEGIN
    SELECT RAISE(ABORT, 'La bitácora no se borra');
END;

CREATE TRIGGER IF NOT EXISTS trg_audit_precio
AFTER UPDATE OF precio_venta, stock_minimo ON variante
WHEN OLD.precio_venta <> NEW.precio_venta OR OLD.stock_minimo <> NEW.stock_minimo
BEGIN
    INSERT INTO log_auditoria (tabla, accion, id_registro, datos_antes, datos_despues)
    VALUES ('variante', 'UPDATE', NEW.id,
            json_object('sku', OLD.sku, 'precio_venta', OLD.precio_venta, 'stock_minimo', OLD.stock_minimo),
            json_object('sku', NEW.sku, 'precio_venta', NEW.precio_venta, 'stock_minimo', NEW.stock_minimo));
END;

-- 3) Auditoría de cierre de caja
CREATE TRIGGER IF NOT EXISTS trg_audit_cierre_caja
AFTER UPDATE OF estado ON turno_caja
WHEN NEW.estado = 'CERRADO' AND OLD.estado = 'ABIERTO'
BEGIN
    INSERT INTO log_auditoria (tabla, accion, id_registro, datos_antes, datos_despues)
    VALUES ('turno_caja', 'CIERRE', NEW.id,
            json_object('estado', OLD.estado),
            json_object('estado', NEW.estado, 'teorico', NEW.efectivo_teorico,
                        'contado', NEW.efectivo_contado, 'diferencia', NEW.diferencia,
                        'justificacion', NEW.justificacion));
END;

-- 4) Auditoría de anulación de ventas
CREATE TRIGGER IF NOT EXISTS trg_audit_anulacion
AFTER UPDATE OF estado ON venta
WHEN NEW.estado = 'ANULADA'
BEGIN
    INSERT INTO log_auditoria (tabla, accion, id_registro, datos_antes, datos_despues)
    VALUES ('venta', 'ANULACION', NEW.id,
            json_object('estado', OLD.estado, 'total', OLD.total),
            json_object('estado', NEW.estado));
END;

-- 5) Un comprobante emitido no se borra (se anula con nota de crédito)
CREATE TRIGGER IF NOT EXISTS trg_comprobante_no_delete
BEFORE DELETE ON comprobante
BEGIN
    SELECT RAISE(ABORT, 'Un comprobante no se elimina: emita una nota de crédito');
END;
"""

TABLAS = [
    "empresa", "tienda", "rol", "usuario", "empleado", "categoria", "producto", "variante",
    "stock", "movimiento_inv", "proveedor", "orden_compra", "oc_detalle", "orden_produccion", "cliente", "venta",
    "venta_detalle", "pago", "serie_correlativo", "comprobante", "nota_credito", "caja", "turno_caja",
    "movimiento_caja", "arqueo_detalle", "regla_comision", "comision_calc", "lote_importacion",
    "log_auditoria", "bitacora", "cliente_web", "sesion_web", "pedido_web", "pedido_web_detalle",
]


# ---------------------------------------------------------------------------
# Conexión y transacciones
# ---------------------------------------------------------------------------
class ErrorNegocio(Exception):
    """Error de regla de negocio (mensaje legible para el usuario final). services lo re-exporta."""


MENSAJE_SOLO_LECTURA = ("Cuenta de prueba (solo lectura): puede consultar, pero no registrar, modificar ni eliminar "
                        "datos. Ingrese con la cuenta real del gerente para operar.")


def modo_solo_lectura(conn: sqlite3.Connection, activo: bool) -> None:
    """
    Activa o desactiva el modo de solo lectura de la conexión (PRAGMA query_only).
    Con query_only = ON, SQLite rechaza cualquier INSERT, UPDATE o DELETE: la cuenta de prueba
    no puede modificar nada aunque un botón quede habilitado por error. En PostgreSQL equivale a
    default_transaction_read_only (motor_pg lo traduce).
    """
    conn.execute(f"PRAGMA query_only = {'ON' if activo else 'OFF'}")


# ---------------------------------------------------------------------------
# Motor: archivo SQLite local o PostgreSQL en la nube
# ---------------------------------------------------------------------------
def es_postgres(origen) -> bool:
    return str(origen or "").startswith(("postgres://", "postgresql://"))


def es_pg(conn) -> bool:
    """True si la conexión es a PostgreSQL (base en la nube)."""
    return getattr(conn, "motor", "sqlite") == "postgresql"


def _pg_pruebas() -> str | None:
    """Solo para verificar el sistema: QUESOS_PG_PRUEBAS hace que cada archivo .db de las pruebas sea un esquema de
    un PostgreSQL de prueba (así las mismas pruebas automáticas corren sobre los dos motores)."""
    return os.environ.get("QUESOS_PG_PRUEBAS") or None


def origen_por_defecto():
    return config.DATABASE_URL or config.DB_PATH


def origen(conn) -> str:
    """Dirección de la base que usa una conexión (ruta del archivo o URL de PostgreSQL)."""
    if es_pg(conn):
        return conn.origen if not conn.esquema else f"{conn.origen}#{conn.esquema}"
    for fila in conn.execute("PRAGMA database_list"):
        if fila[1] == "main" and fila[2]:
            return fila[2]
    return str(config.DB_PATH)


def _abrir_pg(origen_bd, solo_lectura=False):
    import motor_pg
    texto = str(origen_bd)
    if es_postgres(texto):
        url, _, esquema = texto.partition("#")
        return motor_pg.conectar(url, esquema or None, solo_lectura)
    return motor_pg.conectar(_pg_pruebas(), motor_pg.esquema_para(Path(texto).resolve()), solo_lectura)


def conectar_lectura(origen_bd=None):
    """Conexión de SOLO LECTURA (modelos de Machine Learning, bitácora de la cuenta de prueba)."""
    origen_bd = origen_bd or origen_por_defecto()
    if es_postgres(origen_bd) or _pg_pruebas():
        return _abrir_pg(origen_bd, solo_lectura=True)
    conn = sqlite3.connect(f"file:{origen_bd}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def borrar_base(origen_bd=None) -> None:
    """Elimina la base (reinicio de la demostración). En una base real de la nube exige QUESOS_PERMITIR_BORRAR=1."""
    origen_bd = origen_bd or origen_por_defecto()
    import motor_pg
    if es_postgres(origen_bd):
        if os.environ.get("QUESOS_PERMITIR_BORRAR") != "1":
            raise ErrorNegocio("Por seguridad no se borra la base de la nube (defina QUESOS_PERMITIR_BORRAR=1).")
        conn = motor_pg.conectar(str(origen_bd).partition("#")[0])
        tablas = [f[0] for f in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = current_schema()")]
        if tablas:
            conn.execute("DROP TABLE IF EXISTS " + ", ".join(tablas) + " CASCADE")
        conn.close()
        return
    if _pg_pruebas():
        motor_pg.borrar_esquema(_pg_pruebas(), motor_pg.esquema_para(Path(str(origen_bd)).resolve()))
        return
    for suf in ("", "-wal", "-shm"):
        p = Path(str(origen_bd) + suf)
        if p.exists():
            p.unlink()


class Conexion(sqlite3.Connection):
    """Conexión SQLite que además recuerda quién está operando (ver bitacora.fijar_sesion)."""
    sesion: dict | None = None


def conectar(ruta: Path | str | None = None) -> sqlite3.Connection:
    """
    Abre la base de datos.

    * isolation_level=None  → nosotros controlamos BEGIN/COMMIT (transacciones explícitas).
    * foreign_keys = ON     → SQLite NO valida claves foráneas si no se activa.
    * row_factory = Row     → las filas se leen como diccionarios: fila["total"].
    * Las fechas se guardan como texto ISO (YYYY-MM-DD HH:MM:SS); no se usa
      PARSE_DECLTYPES, cuyos adaptadores están obsoletos desde Python 3.12.
    """
    ruta = ruta or origen_por_defecto()
    if es_postgres(ruta) or _pg_pruebas():
        return _abrir_pg(ruta)
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(ruta, isolation_level=None, factory=Conexion)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


_nivel_savepoint = 0


@contextmanager
def transaccion(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """
    Ejecuta un bloque como UNA transacción atómica (todo o nada).

        with transaccion(conn):
            ...varias operaciones...

    Si cualquier instrucción falla, se hace ROLLBACK y no queda ningún registro parcial.
    BEGIN IMMEDIATE reserva la escritura desde el inicio (evita choques entre dos cajas).
    Si ya hay una transacción abierta (llamada anidada), se usa un SAVEPOINT: si el bloque interno falla, solo se
    deshace lo suyo y la transacción exterior puede continuar (igual en SQLite y en PostgreSQL).
    """
    if conn.in_transaction:
        global _nivel_savepoint
        _nivel_savepoint += 1
        nombre = f"sp_{_nivel_savepoint}"
        conn.execute(f"SAVEPOINT {nombre}")
        try:
            yield conn
            conn.execute(f"RELEASE SAVEPOINT {nombre}")
        except Exception:
            conn.execute(f"ROLLBACK TO SAVEPOINT {nombre}")
            conn.execute(f"RELEASE SAVEPOINT {nombre}")
            raise
        return
    if conn.execute("PRAGMA query_only").fetchone()[0]:
        raise ErrorNegocio(MENSAJE_SOLO_LECTURA)
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def crear_esquema(conn: sqlite3.Connection) -> None:
    """Crea todas las tablas, índices y triggers (idempotente)."""
    if es_pg(conn):
        import motor_pg
        motor_pg.crear_esquema(conn, ESQUEMA_SQL)
    else:
        conn.executescript(ESQUEMA_SQL)
    _migrar(conn)


def _columnas(conn: sqlite3.Connection, tabla: str) -> set[str]:
    return {f[1] for f in conn.execute(f"PRAGMA table_info({tabla})")}       # motor_pg responde este PRAGMA


def _migrar(conn: sqlite3.Connection) -> None:
    """Actualiza bases creadas con versiones anteriores (cajas por local y quién abrió/cerró/registró)."""
    cols = _columnas(conn, "turno_caja")
    for col in ("id_caja", "id_abierto_por", "id_cerrado_por"):
        if col not in cols:
            ref = "caja(id)" if col == "id_caja" else "usuario(id)"
            conn.execute(f"ALTER TABLE turno_caja ADD COLUMN {col} INTEGER REFERENCES {ref}")
    if "id_usuario" not in _columnas(conn, "movimiento_caja"):
        conn.execute("ALTER TABLE movimiento_caja ADD COLUMN id_usuario INTEGER REFERENCES usuario(id)")
    conn.execute("DROP INDEX IF EXISTS ux_turno_abierto")       # antes: una sola caja abierta por local
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_turno_caja_abierta ON turno_caja(id_caja) "
                 "WHERE estado = 'ABIERTO'")                    # una caja no se abre dos veces
    conn.execute("CREATE INDEX IF NOT EXISTS ix_movcaja_turno ON movimiento_caja(id_turno, tipo)")


def ahora() -> str:
    """Fecha y hora actual en formato ISO de texto."""
    return datetime.now().strftime(config.FMT_FECHA_HORA)


# ---------------------------------------------------------------------------
# Utilidades de negocio compartidas
# ---------------------------------------------------------------------------
def calcular_igv(importe_con_igv: float, tasa: float = config.IGV_TASA) -> tuple[float, float]:
    """
    Desglosa un importe que YA incluye IGV en (valor_venta, igv).

        valor_venta = importe / (1 + tasa)     → base imponible
        igv         = importe - valor_venta    → se calcula por diferencia

    Calcular el IGV por diferencia garantiza que base + IGV = total sin descuadres
    de un céntimo por redondeo. Es la ÚNICA función del sistema que hace este cálculo.
    """
    importe = round(importe_con_igv, 2)
    valor_venta = round(importe / (1 + tasa), 2)
    igv = round(importe - valor_venta, 2)
    return valor_venta, igv


def validar_dni(dni: str) -> bool:
    """DNI peruano: exactamente 8 dígitos."""
    dni = str(dni or "").strip()
    return dni.isdigit() and len(dni) == 8


def digito_verificador_ruc(ruc10: str) -> int:
    """Calcula el dígito verificador (módulo 11) de los 10 primeros dígitos de un RUC."""
    pesos = [5, 4, 3, 2, 7, 6, 5, 4, 3, 2]
    suma = sum(int(d) * p for d, p in zip(ruc10, pesos))
    resto = 11 - (suma % 11)
    return {10: 0, 11: 1}.get(resto, resto)


def validar_ruc(ruc: str) -> bool:
    """
    RUC peruano: 11 dígitos, prefijo válido (10, 15, 17, 20) y dígito verificador correcto.
    """
    ruc = str(ruc or "").strip()
    if not (ruc.isdigit() and len(ruc) == 11 and ruc[:2] in ("10", "15", "17", "20")):
        return False
    return digito_verificador_ruc(ruc[:10]) == int(ruc[10])


def completar_ruc(ruc10: str) -> str:
    """Devuelve un RUC de 11 dígitos válido a partir de sus 10 primeros dígitos."""
    return ruc10 + str(digito_verificador_ruc(ruc10))


def hash_clave(clave: str, sal: str | None = None) -> tuple[str, str]:
    """Genera (hash, sal) de una contraseña con SHA-256 + sal aleatoria."""
    sal = sal or secrets.token_hex(8)
    return hashlib.sha256((sal + clave).encode("utf-8")).hexdigest(), sal


def registrar_auditoria(conn: sqlite3.Connection, tabla: str, accion: str,
                        id_registro: int | None, antes: dict | None, despues: dict | None) -> None:
    """Escribe un evento en log_auditoria desde Python (para eventos no cubiertos por triggers)."""
    conn.execute(
        "INSERT INTO log_auditoria (fecha, tabla, accion, id_registro, datos_antes, datos_despues) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (ahora(), tabla, accion, id_registro,
         json.dumps(antes, ensure_ascii=False) if antes else None,
         json.dumps(despues, ensure_ascii=False) if despues else None))


def inicializar_maestros(conn: sqlite3.Connection) -> None:
    """Inserta empresa, tiendas, roles, series y la regla de comisión (si no existen)."""
    with transaccion(conn):
        e = config.EMPRESA
        conn.execute("INSERT OR IGNORE INTO empresa (id, ruc, razon_social, direccion, whatsapp, regimen) "
                     "VALUES (1, ?, ?, ?, ?, ?)",
                     (e["ruc"], e["razon_social"], e["direccion"], e["whatsapp"], e["regimen"]))
        for codigo, nombre, direccion, sb, sf, snb, snf in config.TIENDAS:
            conn.execute("INSERT OR IGNORE INTO tienda (id_empresa, codigo, nombre, direccion) VALUES (1, ?, ?, ?)",
                         (codigo, nombre, direccion))
            id_tienda = conn.execute("SELECT id FROM tienda WHERE codigo = ?", (codigo,)).fetchone()["id"]
            for serie, tipo in ((sb, "BOLETA"), (sf, "FACTURA"), (snb, "NOTA_CREDITO"), (snf, "NOTA_CREDITO")):
                conn.execute("INSERT OR IGNORE INTO serie_correlativo (serie, id_tienda, tipo) VALUES (?, ?, ?)",
                             (serie, id_tienda, tipo))
        for r in config.ROLES:
            conn.execute("INSERT OR IGNORE INTO rol (nombre) VALUES (?)", (r,))
        for codigo, nombres in config.CAJAS.items():
            t = conn.execute("SELECT id FROM tienda WHERE codigo = ?", (codigo,)).fetchone()
            for nombre in nombres if t else []:
                conn.execute("INSERT OR IGNORE INTO caja (id_tienda, nombre) VALUES (?, ?)", (t["id"], nombre))
        # turnos anteriores a las cajas: quedan en la primera caja de su local y abiertos por su responsable
        conn.execute("""UPDATE turno_caja SET id_caja = (SELECT MIN(c.id) FROM caja c WHERE c.id_tienda = turno_caja.id_tienda)
                        WHERE id_caja IS NULL""")
        conn.execute("UPDATE turno_caja SET id_abierto_por = id_usuario WHERE id_abierto_por IS NULL")
        conn.execute("UPDATE turno_caja SET id_cerrado_por = id_usuario WHERE id_cerrado_por IS NULL "
                     "AND estado = 'CERRADO'")
        if not conn.execute("SELECT 1 FROM regla_comision").fetchone():
            conn.execute("INSERT INTO regla_comision (nombre, porcentaje, bono_porcentaje, vigente_desde) "
                         "VALUES ('3% ventas netas + 1% bono por meta', ?, ?, '2025-01-01')",
                         (config.COMISION_PORCENTAJE, config.COMISION_BONO_PORCENTAJE))
        # cliente genérico para boletas sin identificar
        conn.execute("INSERT OR IGNORE INTO cliente (tipo_doc, nro_doc, nombre, fecha_registro) "
                     "VALUES ('-', '00000000', 'CLIENTES VARIOS', '2025-01-01')")


def huella_esquema() -> str:
    """
    Huella de todo lo que define la estructura de la base: tablas, migraciones, maestros y su configuración.
    Si cambia algo de eso (una versión nueva del sistema), la huella cambia y la estructura se revisa de nuevo.
    """
    import inspect
    import motor_pg
    partes = [ESQUEMA_SQL, inspect.getsource(_migrar), inspect.getsource(inicializar_maestros),
              motor_pg.FUNCIONES_COMPATIBLES, motor_pg.TRIGGERS_PG, inspect.getsource(motor_pg.esquema_pg),
              repr((config.EMPRESA, config.TIENDAS, config.ROLES, config.CAJAS,
                    config.COMISION_PORCENTAJE, config.COMISION_BONO_PORCENTAJE))]
    texto = "\n".join(partes).replace("\r\n", "\n")
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()[:20]


def _esquema_al_dia(conn) -> bool:
    try:
        fila = conn.execute("SELECT valor FROM version_esquema WHERE clave = 'huella'").fetchone()
    except Exception:  # noqa: BLE001  — base nueva o anterior a esta tabla
        return False
    return bool(fila) and fila[0] == huella_esquema()


def inicializar(ruta: Path | str | None = None) -> sqlite3.Connection:
    """
    Abre la BD y, solo si hace falta, crea el esquema y los maestros. Devuelve la conexión.

    Revisar la estructura completa son ~100 consultas: en la nube (~0.13 s cada una) eso tomaba más de 12 s
    cada vez. Ahora se guarda la huella de la estructura y, si coincide, basta una sola consulta.
    """
    conn = conectar(ruta)
    if _esquema_al_dia(conn):
        return conn
    crear_esquema(conn)
    inicializar_maestros(conn)
    conn.execute("CREATE TABLE IF NOT EXISTS version_esquema (clave TEXT PRIMARY KEY, valor TEXT NOT NULL, fecha TEXT)")
    with transaccion(conn):
        conn.execute("DELETE FROM version_esquema WHERE clave = 'huella'")
        conn.execute("INSERT INTO version_esquema (clave, valor, fecha) VALUES ('huella', ?, ?)",
                     (huella_esquema(), ahora()))
    return conn



# ---------------------------------------------------------------------------
# Línea de comandos
# ---------------------------------------------------------------------------
def main() -> None:
    """Línea de comandos: --reset recrea la BD de demostración y muestra el conteo de filas por tabla."""
    parser = argparse.ArgumentParser(description="Base de datos de Quesos de Altura S.A.C.")
    parser.add_argument("--reset", action="store_true", help="borra y recrea la BD con datos semilla")
    args = parser.parse_args()
    config.asegurar_carpetas()
    if args.reset:
        import semilla  # import diferido: semilla usa services, que usa database
        semilla.crear_base_demo(forzar=True)
    conn = inicializar()
    for t in TABLAS:
        n = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        print(f"{t:<20} {n:>8,}")
    conn.close()


if __name__ == "__main__":
    main()