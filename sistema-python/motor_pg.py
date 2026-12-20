"""
motor_pg.py — Conexión a PostgreSQL (base en la nube) con la MISMA interfaz que sqlite3.

Por qué existe: el sistema nació sobre SQLite (un archivo en la laptop). Para que el portal web y el panel funcionen
sin depender de un equipo encendido, la base puede vivir en un PostgreSQL administrado en la nube (Supabase, Neon,
Render…). Esta capa permite que services.py, reportes.py, las vistas y el portal sigan escribiendo el SQL de siempre:

    * traduce el SQL propio de SQLite: marcadores «?», INSERT OR IGNORE, LIKE sin distinguir mayúsculas,
      date(?, '+1 day'), printf('%08d', n), GROUP_CONCAT, BEGIN IMMEDIATE, PRAGMA…;
    * devuelve filas que se leen igual que sqlite3.Row: fila["total"], fila[0], dict(fila);
    * entrega cursor.lastrowid tras un INSERT (con RETURNING id);
    * convierte los errores de PostgreSQL a las excepciones de sqlite3 que el código ya maneja;
    * crea el esquema equivalente (identidades, DOUBLE PRECISION, triggers en PL/pgSQL).

Las fechas se siguen guardando como texto ISO «AAAA-MM-DD HH:MM:SS» (igual que en SQLite) y la zona horaria de la
sesión es America/Lima: aunque el servidor esté en otro país, las horas son las de Puno.
La contraseña de la base NUNCA va en el código: se lee de la variable de entorno QUESOS_DB_URL o del archivo
data/base_nube.txt (la carpeta data/ no se sube a GitHub).
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import re
import sqlite3
import warnings

import psycopg
from psycopg import errors as pgerr
from psycopg.adapt import Dumper, Loader
from psycopg.pq import TransactionStatus

ZONA_HORARIA = "America/Lima"

warnings.filterwarnings("ignore", message=".*pandas only supports SQLAlchemy.*")


# ---------------------------------------------------------------------------
# Filas iguales a sqlite3.Row
# ---------------------------------------------------------------------------
class Fila(tuple):
    """Tupla que también se lee por nombre de columna: fila["total"], fila.keys(), dict(fila)."""
    __slots__ = ()
    _columnas: tuple = ()

    def __getitem__(self, clave):
        if isinstance(clave, str):
            try:
                return tuple.__getitem__(self, self._indice[clave])
            except KeyError:
                raise IndexError(f"No item with that key: {clave}") from None
        return tuple.__getitem__(self, clave)

    def keys(self):
        return list(self._columnas)


def _clase_fila(columnas: tuple) -> type:
    return type("Fila", (Fila,), {"__slots__": (), "_columnas": columnas,
                                  "_indice": {c: i for i, c in enumerate(columnas)}})


def _fabrica_filas(cursor):
    desc = cursor.description
    if not desc:
        return lambda valores: valores
    clase = _clase_fila(tuple(d.name for d in desc))
    return lambda valores: clase(valores)


# ---------------------------------------------------------------------------
# Tipos: números como float (no Decimal), fechas y booleanos como en SQLite
# ---------------------------------------------------------------------------
class _NumericComoFloat(Loader):
    def load(self, data):
        return float(bytes(data).decode())


class _BoolComoEntero(Dumper):
    oid = psycopg.adapters.types["int8"].oid

    def dump(self, obj):
        return b"1" if obj else b"0"


class _FechaComoTexto(Dumper):
    oid = 0                                   # «unknown»: PostgreSQL lo compara con columnas de texto

    def dump(self, obj):
        if isinstance(obj, _dt.datetime):
            return obj.strftime("%Y-%m-%d %H:%M:%S").encode()
        return obj.isoformat().encode()


def _configurar_tipos(conn: psycopg.Connection) -> None:
    a = conn.adapters
    a.register_loader("numeric", _NumericComoFloat)
    a.register_dumper(bool, _BoolComoEntero)
    for t in (_dt.date, _dt.datetime):
        a.register_dumper(t, _FechaComoTexto)
    try:                                       # enteros y decimales de numpy (pandas) se envían como números
        import numpy as np
        from psycopg.types.numeric import FloatDumper, IntDumper
        for t in (np.int64, np.int32, np.integer):
            a.register_dumper(t, IntDumper)
        for t in (np.float64, np.float32, np.floating):
            a.register_dumper(t, FloatDumper)
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------------------
# Traducción de SQL (SQLite → PostgreSQL)
# ---------------------------------------------------------------------------
_RE_INSERT_IGNORE = re.compile(r"^\s*INSERT\s+OR\s+IGNORE\s+INTO", re.I)
_RE_INSERT = re.compile(r"^\s*INSERT\s+INTO\s+([A-Za-z_][\w]*)\s*(\(\s*([^)]*)\))?", re.I)
_RE_FUNCIONES = [
    (re.compile(r"(?<![\w.])date\s*\(", re.I), "sq_date("),
    (re.compile(r"(?<![\w.])datetime\s*\(", re.I), "sq_datetime("),
    (re.compile(r"(?<![\w.])strftime\s*\(", re.I), "sq_strftime("),
    (re.compile(r"(?<![\w.])group_concat\s*\(", re.I), "string_agg("),
    (re.compile(r"(?<![\w.])ifnull\s*\(", re.I), "coalesce("),
    (re.compile(r"(?<![\w])NOT\s+LIKE\b", re.I), "NOT ILIKE"),
    (re.compile(r"(?<![\w])(?<!NOT )(?<!I)LIKE\b", re.I), "ILIKE"),
    (re.compile(r"\bAS\s+REAL\b", re.I), "AS DOUBLE PRECISION"),
    (re.compile(r"\bBEGIN\s+(IMMEDIATE|EXCLUSIVE|DEFERRED)\b", re.I), "BEGIN"),
]
# alias con mayúsculas: PostgreSQL los pasaría a minúsculas; se citan para conservar el nombre
_RE_ALIAS = re.compile(r"\bAS\s+((?=[A-Za-z0-9_]*[a-z])(?=[A-Za-z0-9_]*[A-Z])[A-Za-z_][A-Za-z0-9_]*)\b")


def _trozos(sql: str):
    """Divide el SQL en (es_texto_literal, trozo) para no tocar lo que va entre comillas simples."""
    i, n, ini = 0, len(sql), 0
    while i < n:
        if sql[i] == "'":
            if i > ini:
                yield False, sql[ini:i]
            j = i + 1
            while j < n:
                if sql[j] == "'":
                    if j + 1 < n and sql[j + 1] == "'":
                        j += 2
                        continue
                    break
                j += 1
            yield True, sql[i:j + 1]
            i = ini = j + 1
        else:
            i += 1
    if ini < n:
        yield False, sql[ini:]


def traducir(sql: str, con_parametros: bool) -> str:
    """Traduce una sentencia SQLite a PostgreSQL (marcadores, funciones de fecha, LIKE, INSERT OR IGNORE…)."""
    ignorar = bool(_RE_INSERT_IGNORE.match(sql))
    if ignorar:
        sql = _RE_INSERT_IGNORE.sub("INSERT INTO", sql, count=1)
    partes = []
    for literal, t in _trozos(sql):
        if literal:
            partes.append(t.replace("%", "%%") if con_parametros else t)
            continue
        if con_parametros:
            t = t.replace("%", "%%").replace("?", "%s")
        for patron, reemplazo in _RE_FUNCIONES:
            t = patron.sub(reemplazo, t)
        t = _RE_ALIAS.sub(r'AS "\1"', t)
        partes.append(t)
    sql = "".join(partes).rstrip().rstrip(";")
    if ignorar:
        m = re.search(r"\bRETURNING\b", sql, re.I)
        sql = (sql[:m.start()] + "ON CONFLICT DO NOTHING " + sql[m.start():]) if m else sql + " ON CONFLICT DO NOTHING"
    return sql


# ---------------------------------------------------------------------------
# Errores: se convierten a las excepciones de sqlite3 que el sistema ya maneja
# ---------------------------------------------------------------------------
def _convertir_error(exc: Exception) -> Exception:
    msg = getattr(getattr(exc, "diag", None), "message_primary", None) or str(exc)
    if isinstance(exc, (pgerr.IntegrityError, pgerr.RaiseException)):
        return sqlite3.IntegrityError(msg)
    if isinstance(exc, pgerr.ReadOnlySqlTransaction):
        return sqlite3.OperationalError(f"attempt to write a readonly database ({msg})")
    if isinstance(exc, psycopg.OperationalError):
        return sqlite3.OperationalError(msg)
    return sqlite3.OperationalError(msg)


# ---------------------------------------------------------------------------
# Cursor y conexión con la interfaz de sqlite3
# ---------------------------------------------------------------------------
class _CursorFijo:
    """Resultado armado en Python (respuestas a PRAGMA)."""

    def __init__(self, filas, columnas=("valor",)):
        clase = _clase_fila(tuple(columnas))
        self._filas = [clase(f) for f in filas]
        self.description = [(c, None, None, None, None, None, None) for c in columnas]
        self.lastrowid, self.rowcount = None, len(self._filas)

    def fetchone(self):
        return self._filas.pop(0) if self._filas else None

    def fetchall(self):
        filas, self._filas = self._filas, []
        return filas

    def fetchmany(self, n=1):
        filas, self._filas = self._filas[:n], self._filas[n:]
        return filas

    def __iter__(self):
        return iter(self.fetchall())

    def close(self):
        pass


_ES_LECTURA = re.compile(r"\s*(SELECT|WITH|SHOW|BEGIN)\b(?!.*\b(INSERT|UPDATE|DELETE)\b)", re.I | re.S)


class CursorPG:
    def __init__(self, conexion: "ConexionPG"):
        self._cx = conexion
        self._cur = conexion._pg.cursor()
        self.lastrowid = None

    # --- ejecución
    def execute(self, sql: str, parametros=()):
        fijo = self._cx._pragma(sql)
        if fijo is not None:
            self._cur, self.lastrowid = fijo, None
            return self
        if isinstance(parametros, dict):
            sql = re.sub(r":([A-Za-z_]\w*)", r"%(\1)s", sql)
            parametros = dict(parametros)
            con_param = True
        else:
            parametros = tuple(parametros) if parametros is not None else ()
            con_param = bool(parametros) or "?" in sql
        q = traducir(sql, con_param)
        tabla_id, sincronizar = self._cx._insercion(q)
        if tabla_id and not re.search(r"\bRETURNING\b", q, re.I):
            q += " RETURNING id"
        libre = self._cx._pg.info.transaction_status == TransactionStatus.IDLE
        try:
            self._cur.execute(q, parametros if con_param else None)
        except psycopg.OperationalError as exc:
            # Conexión cortada (wifi, laptop suspendida, reinicio de la nube): se vuelve a conectar. Una lectura
            # fuera de una transacción se repite sola; una escritura no (podría haberse guardado), se informa.
            if not (self._cx._pg.closed or self._cx._pg.broken):
                raise _convertir_error(exc) from exc
            self._cx._reconectar()
            self._cur = self._cx._pg.cursor()
            if not (libre and _ES_LECTURA.match(q)):
                raise _convertir_error(exc) from exc
            try:
                self._cur.execute(q, parametros if con_param else None)
            except psycopg.Error as exc2:
                raise _convertir_error(exc2) from exc2
        except psycopg.Error as exc:
            raise _convertir_error(exc) from exc
        self.lastrowid = None
        if tabla_id and self._cur.description:
            fila = self._cur.fetchone()
            self.lastrowid = fila[0] if fila else None
        if sincronizar:
            self._cx._sincronizar_identidad(sincronizar)
        return self

    def executemany(self, sql: str, filas):
        q = traducir(sql, True)
        try:
            self._cur.executemany(q, [tuple(f) for f in filas])
        except psycopg.Error as exc:
            raise _convertir_error(exc) from exc
        return self

    # --- lectura
    def fetchone(self):
        try:
            return self._cur.fetchone()
        except psycopg.ProgrammingError:          # la sentencia no devuelve filas
            return None

    def fetchall(self):
        try:
            return self._cur.fetchall()
        except psycopg.ProgrammingError:
            return []

    def fetchmany(self, n=1):
        try:
            return self._cur.fetchmany(n)
        except psycopg.ProgrammingError:
            return []

    def __iter__(self):
        return iter(self.fetchall())

    @property
    def description(self):
        d = self._cur.description
        if not d:
            return None
        return [(c[0] if isinstance(c, tuple) else c.name, None, None, None, None, None, None) for c in d]

    @property
    def rowcount(self):
        return self._cur.rowcount

    def close(self):
        try:
            self._cur.close()
        except Exception:  # noqa: BLE001
            pass


class ConexionPG:
    """Conexión a PostgreSQL que se usa exactamente como una conexión sqlite3 del sistema."""
    motor = "postgresql"

    def __init__(self, url: str, esquema: str | None = None, solo_lectura: bool = False):
        self.origen = url
        self.esquema = esquema
        self.sesion: dict | None = None          # quién opera (ver bitacora.fijar_sesion)
        self.row_factory = None                  # compatibilidad: las filas ya se leen por nombre
        self._solo_lectura = False
        self._abrir()
        self._tablas_id: set[str] | None = None
        if solo_lectura:
            self.fijar_solo_lectura(True)

    def _abrir(self) -> None:
        """Abre la conexión y fija la zona horaria y el esquema (también al reconectar)."""
        try:
            # keepalives: si la red se cae, la conexión muerta se detecta en ~1 min en vez de quedar colgada
            self._pg = psycopg.connect(self.origen, autocommit=True, row_factory=_fabrica_filas, connect_timeout=15,
                                       keepalives=1, keepalives_idle=30, keepalives_interval=10, keepalives_count=3)
        except psycopg.Error as exc:
            raise sqlite3.OperationalError(f"No se pudo conectar a la base en la nube: {exc}") from exc
        _configurar_tipos(self._pg)
        try:
            self._pg.execute(f"SET TIME ZONE '{ZONA_HORARIA}'")
        except pgerr.InvalidParameterValue:      # servidor sin base de zonas horarias: Perú es UTC−5 todo el año
            self._pg.execute("SET TIME ZONE INTERVAL '-05:00' HOUR TO MINUTE")
        if self.esquema:
            self._pg.execute(f'CREATE SCHEMA IF NOT EXISTS "{self.esquema}"')
            self._pg.execute(f'SET search_path TO "{self.esquema}", public')

    def _reconectar(self) -> None:
        """Vuelve a conectar tras un corte, conservando el modo de solo lectura de la cuenta de prueba."""
        try:
            self._pg.close()
        except Exception:  # noqa: BLE001
            pass
        self._abrir()
        if self._solo_lectura:
            self.fijar_solo_lectura(True)

    # --- interfaz sqlite3
    def cursor(self) -> CursorPG:
        if self._pg.closed:                      # se cortó antes: se reconecta antes de enviar nada
            self._reconectar()
        return CursorPG(self)

    def execute(self, sql: str, parametros=()):
        return self.cursor().execute(sql, parametros)

    def executemany(self, sql: str, filas):
        return self.cursor().executemany(sql, filas)

    def executescript(self, script: str):
        try:
            self._pg.execute(script)
        except psycopg.Error as exc:
            raise _convertir_error(exc) from exc

    @property
    def in_transaction(self) -> bool:
        return self._pg.info.transaction_status != TransactionStatus.IDLE

    def commit(self):
        if self.in_transaction:
            self._pg.execute("COMMIT")

    def rollback(self):
        if self.in_transaction:
            self._pg.execute("ROLLBACK")

    def close(self):
        try:
            self._pg.close()
        except Exception:  # noqa: BLE001
            pass

    def __enter__(self):
        return self

    def __exit__(self, tipo, *_):
        if tipo is None:
            self.commit()
        else:
            self.rollback()
        return False

    # --- solo lectura (cuenta de prueba y modelos de ML)
    def fijar_solo_lectura(self, activo: bool) -> None:
        self._pg.execute(f"SET default_transaction_read_only = {'on' if activo else 'off'}")
        self._solo_lectura = activo

    # --- PRAGMA de SQLite
    def _pragma(self, sql: str):
        s = sql.strip().rstrip(";")
        if not s[:6].upper() == "PRAGMA":
            return None
        m = re.match(r"PRAGMA\s+(\w+)\s*(?:=\s*(\w+)|\((\w+)\))?$", s, re.I)
        nombre, valor, arg = (m.group(1).lower(), m.group(2), m.group(3)) if m else ("", None, None)
        if nombre == "query_only":
            if valor is None:
                return _CursorFijo([(1 if self._solo_lectura else 0,)], ("query_only",))
            self.fijar_solo_lectura(valor.upper() in ("ON", "1", "TRUE"))
            return _CursorFijo([])
        if nombre == "table_info" and arg:
            filas = self._pg.execute(
                "SELECT ordinal_position - 1, column_name, data_type, (is_nullable = 'NO')::int, column_default, 0 "
                "FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = %s "
                "ORDER BY ordinal_position", (arg,)).fetchall()
            return _CursorFijo([tuple(f) for f in filas], ("cid", "name", "type", "notnull", "dflt_value", "pk"))
        if nombre == "database_list":
            return _CursorFijo([(0, "main", self.origen)], ("seq", "name", "file"))
        return _CursorFijo([])                    # foreign_keys, journal_mode, synchronous: no aplican

    # --- identidades (lastrowid)
    def _insercion(self, q: str):
        m = _RE_INSERT.match(q)
        if not m:
            return None, None
        tabla = m.group(1).lower()
        if self._tablas_id is None:
            filas = self._pg.execute(
                "SELECT table_name FROM information_schema.columns WHERE table_schema = current_schema() "
                "AND column_name = 'id' AND is_identity = 'YES'").fetchall()
            self._tablas_id = {f[0] for f in filas}
        tiene_id = tabla in self._tablas_id
        cols = [c.strip().strip('"').lower() for c in (m.group(3) or "").split(",")]
        return (tabla if tiene_id else None), (tabla if tiene_id and "id" in cols else None)

    def _sincronizar_identidad(self, tabla: str) -> None:
        """Si se insertó un id explícito, el contador de la identidad sigue después del mayor id existente."""
        self._pg.execute(f"SELECT setval(pg_get_serial_sequence('{tabla}', 'id'), "
                         f"GREATEST((SELECT COALESCE(MAX(id), 0) FROM {tabla}), 1))")


def conectar(url: str, esquema: str | None = None, solo_lectura: bool = False) -> ConexionPG:
    return ConexionPG(url, esquema, solo_lectura)


def esquema_para(ruta) -> str:
    """Nombre de esquema estable para una ruta de archivo (solo para correr las pruebas sobre PostgreSQL)."""
    return "p_" + hashlib.sha1(str(ruta).encode()).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Esquema en PostgreSQL
# ---------------------------------------------------------------------------
FUNCIONES_COMPATIBLES = r"""
CREATE OR REPLACE FUNCTION public.round(double precision, integer) RETURNS double precision
    LANGUAGE sql IMMUTABLE AS 'SELECT round($1::numeric, $2)::double precision';
CREATE OR REPLACE FUNCTION public.printf(fmt text, v double precision) RETURNS text LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE m text[];
BEGIN
    m := regexp_match(fmt, '^%(0?)(\d*)(?:\.(\d+))?([df])$');
    IF m IS NULL THEN RETURN fmt; END IF;
    IF m[4] = 'd' THEN
        IF m[1] = '0' AND m[2] <> '' THEN RETURN lpad(trunc(v)::bigint::text, m[2]::int, '0'); END IF;
        RETURN trunc(v)::bigint::text;
    END IF;
    RETURN trim(to_char(round(v::numeric, coalesce(m[3], '6')::int),
                        'FM999999999999990' || CASE WHEN coalesce(m[3], '6') = '0' THEN '' ELSE
                        '.' || repeat('0', coalesce(m[3], '6')::int) END));
END $$;
CREATE OR REPLACE FUNCTION public.sq_aplicar(t timestamp, mods text[]) RETURNS timestamp LANGUAGE plpgsql STABLE AS $$
DECLARE x text; m text[];
BEGIN
    IF mods IS NULL THEN RETURN t; END IF;
    FOREACH x IN ARRAY mods LOOP
        x := lower(trim(x));
        IF x = 'localtime' OR x = 'utc' THEN CONTINUE; END IF;
        IF x = 'start of month' THEN t := date_trunc('month', t); CONTINUE; END IF;
        IF x = 'start of year' THEN t := date_trunc('year', t); CONTINUE; END IF;
        IF x = 'start of day' THEN t := date_trunc('day', t); CONTINUE; END IF;
        m := regexp_match(x, '^([+-]?\d+(?:\.\d+)?)\s+(day|days|month|months|year|years|hour|hours|minute|minutes|second|seconds)$');
        IF m IS NOT NULL THEN t := t + (m[1] || ' ' || m[2])::interval; END IF;
    END LOOP;
    RETURN t;
END $$;
CREATE OR REPLACE FUNCTION public.sq_base(v text) RETURNS timestamp LANGUAGE sql STABLE AS $$
    SELECT CASE WHEN v IS NULL THEN NULL WHEN lower(v) = 'now' THEN localtimestamp(0)
                ELSE replace(substr(v, 1, 19), 'T', ' ')::timestamp END $$;
CREATE OR REPLACE FUNCTION public.sq_date(v text, VARIADIC mods text[] DEFAULT NULL) RETURNS text
    LANGUAGE sql STABLE AS $$ SELECT to_char(public.sq_aplicar(public.sq_base(v), mods), 'YYYY-MM-DD') $$;
CREATE OR REPLACE FUNCTION public.sq_datetime(v text, VARIADIC mods text[] DEFAULT NULL) RETURNS text
    LANGUAGE sql STABLE AS $$ SELECT to_char(public.sq_aplicar(public.sq_base(v), mods), 'YYYY-MM-DD HH24:MI:SS') $$;
CREATE OR REPLACE FUNCTION public.sq_strftime(fmt text, v text, VARIADIC mods text[] DEFAULT NULL) RETURNS text
    LANGUAGE sql STABLE AS $$
    SELECT to_char(public.sq_aplicar(public.sq_base(v), mods),
           replace(replace(replace(replace(replace(replace(replace(fmt, '%Y', 'YYYY'), '%m', 'MM'), '%d', 'DD'),
                   '%H', 'HH24'), '%M', 'MI'), '%S', 'SS'), '%w', 'D')) $$;
"""

TRIGGERS_PG = r"""
CREATE OR REPLACE FUNCTION f_bloquear() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION '%', TG_ARGV[0]; END $$;
DROP TRIGGER IF EXISTS trg_kardex_no_update ON movimiento_inv;
CREATE TRIGGER trg_kardex_no_update BEFORE UPDATE ON movimiento_inv FOR EACH ROW
    EXECUTE FUNCTION f_bloquear('El kardex es inmutable: registre un movimiento de ajuste');
DROP TRIGGER IF EXISTS trg_kardex_no_delete ON movimiento_inv;
CREATE TRIGGER trg_kardex_no_delete BEFORE DELETE ON movimiento_inv FOR EACH ROW
    EXECUTE FUNCTION f_bloquear('El kardex es inmutable: registre un movimiento de ajuste');
DROP TRIGGER IF EXISTS trg_bitacora_no_update ON bitacora;
CREATE TRIGGER trg_bitacora_no_update BEFORE UPDATE ON bitacora FOR EACH ROW
    EXECUTE FUNCTION f_bloquear('La bitácora no se modifica');
DROP TRIGGER IF EXISTS trg_bitacora_no_delete ON bitacora;
CREATE TRIGGER trg_bitacora_no_delete BEFORE DELETE ON bitacora FOR EACH ROW
    EXECUTE FUNCTION f_bloquear('La bitácora no se borra');
DROP TRIGGER IF EXISTS trg_comprobante_no_delete ON comprobante;
CREATE TRIGGER trg_comprobante_no_delete BEFORE DELETE ON comprobante FOR EACH ROW
    EXECUTE FUNCTION f_bloquear('Un comprobante no se elimina: emita una nota de crédito');

CREATE OR REPLACE FUNCTION f_audit_precio() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.precio_venta <> NEW.precio_venta OR OLD.stock_minimo <> NEW.stock_minimo THEN
        INSERT INTO log_auditoria (tabla, accion, id_registro, datos_antes, datos_despues)
        VALUES ('variante', 'UPDATE', NEW.id,
                json_build_object('sku', OLD.sku, 'precio_venta', OLD.precio_venta, 'stock_minimo', OLD.stock_minimo)::text,
                json_build_object('sku', NEW.sku, 'precio_venta', NEW.precio_venta, 'stock_minimo', NEW.stock_minimo)::text);
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS trg_audit_precio ON variante;
CREATE TRIGGER trg_audit_precio AFTER UPDATE OF precio_venta, stock_minimo ON variante FOR EACH ROW
    EXECUTE FUNCTION f_audit_precio();

CREATE OR REPLACE FUNCTION f_audit_cierre_caja() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.estado = 'CERRADO' AND OLD.estado = 'ABIERTO' THEN
        INSERT INTO log_auditoria (tabla, accion, id_registro, datos_antes, datos_despues)
        VALUES ('turno_caja', 'CIERRE', NEW.id, json_build_object('estado', OLD.estado)::text,
                json_build_object('estado', NEW.estado, 'teorico', NEW.efectivo_teorico, 'contado', NEW.efectivo_contado,
                                  'diferencia', NEW.diferencia, 'justificacion', NEW.justificacion)::text);
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS trg_audit_cierre_caja ON turno_caja;
CREATE TRIGGER trg_audit_cierre_caja AFTER UPDATE OF estado ON turno_caja FOR EACH ROW
    EXECUTE FUNCTION f_audit_cierre_caja();

CREATE OR REPLACE FUNCTION f_audit_anulacion() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.estado = 'ANULADA' THEN
        INSERT INTO log_auditoria (tabla, accion, id_registro, datos_antes, datos_despues)
        VALUES ('venta', 'ANULACION', NEW.id, json_build_object('estado', OLD.estado, 'total', OLD.total)::text,
                json_build_object('estado', NEW.estado)::text);
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS trg_audit_anulacion ON venta;
CREATE TRIGGER trg_audit_anulacion AFTER UPDATE OF estado ON venta FOR EACH ROW EXECUTE FUNCTION f_audit_anulacion();
"""


def esquema_pg(esquema_sqlite: str) -> str:
    """Convierte el esquema de SQLite (database.ESQUEMA_SQL) al equivalente en PostgreSQL."""
    s = re.sub(r"CREATE TRIGGER.*?\nEND;", "", esquema_sqlite, flags=re.S)
    s = re.sub(r"\bINTEGER PRIMARY KEY\b", "INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY", s)
    s = re.sub(r"\bREAL\b", "DOUBLE PRECISION", s)
    s = s.replace("DEFAULT (datetime('now','localtime'))", "DEFAULT (to_char(localtimestamp, 'YYYY-MM-DD HH24:MI:SS'))")
    s = s.replace("json_object(", "json_build_object(")
    return _ordenar_tablas(s)


def _ordenar_tablas(script: str) -> str:
    """PostgreSQL exige crear primero la tabla a la que apunta una clave foránea: ordena los CREATE TABLE."""
    sentencias = [x.strip() for x in re.split(r";\s*\n", script) if x.strip()]
    sentencias = [re.sub(r"^(\s*--[^\n]*\n)+", "", x).strip() for x in sentencias]
    tablas, otras = {}, []
    for x in sentencias:
        m = re.match(r"CREATE TABLE IF NOT EXISTS (\w+)", x, re.I)
        if m:
            tablas[m.group(1)] = x
        elif x and not x.startswith("--"):
            otras.append(x)
    orden, visitadas = [], set()

    def visitar(t, camino=()):
        if t in visitadas or t not in tablas or t in camino:
            return
        for dep in re.findall(r"REFERENCES\s+(\w+)", tablas[t], re.I):
            if dep != t:
                visitar(dep, camino + (t,))
        visitadas.add(t)
        orden.append(tablas[t])
    for t in tablas:
        visitar(t)
    return ";\n".join(orden + otras) + ";"


def crear_esquema(conn: ConexionPG, esquema_sqlite: str) -> None:
    if not conn._pg.execute("SELECT 1 FROM pg_proc WHERE proname = 'sq_date'").fetchone():
        try:
            conn._pg.execute(FUNCIONES_COMPATIBLES)
        except pgerr.UniqueViolation:            # otra conexión las creó al mismo tiempo
            pass
    conn.executescript(esquema_pg(esquema_sqlite))
    conn.executescript(TRIGGERS_PG)
    conn._tablas_id = None


def borrar_esquema(url: str, esquema: str) -> None:
    with psycopg.connect(url, autocommit=True) as c:
        c.execute(f'DROP SCHEMA IF EXISTS "{esquema}" CASCADE')
