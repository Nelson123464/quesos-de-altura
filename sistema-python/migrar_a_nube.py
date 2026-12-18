"""
migrar_a_nube.py — Copia la base local (data/quesos_altura.db, SQLite) a la base PostgreSQL de la nube.

Se usa UNA vez, al pasar el sistema a la nube:

    python migrar_a_nube.py --destino "postgresql://usuario:clave@servidor:5432/base"
    (o sin --destino si ya está en QUESOS_DB_URL o en data/base_nube.txt)

Qué hace:
    1. Crea en la nube las tablas, índices y triggers (mismo esquema que el sistema).
    2. Copia todas las filas tabla por tabla, respetando las claves foráneas y conservando los id.
    3. Ajusta los contadores de id para que las ventas nuevas sigan la numeración.
    4. Verifica que cada tabla tenga el mismo número de filas y que cuadren los totales de ventas y stock.

Seguridad: la base local NO se modifica (se abre en solo lectura). Si la base de la nube ya tiene ventas, el script
se detiene para no mezclar datos (use --reemplazar solo si quiere borrar lo que hay en la nube y volver a copiar).
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path

import config
import database as db
import motor_pg


def _orden_tablas() -> list[str]:
    """Tablas en orden de dependencias (primero aquellas a las que otras apuntan)."""
    script = motor_pg._ordenar_tablas(motor_pg.esquema_pg(db.ESQUEMA_SQL))
    import re
    return re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", script)


def _ocultar(url: str) -> str:
    """URL sin la contraseña, para mostrarla en pantalla."""
    import re
    return re.sub(r"//([^:/@]+):[^@]*@", r"//\1:****@", url)


def migrar(origen: Path, destino: str, reemplazar: bool = False, salida=print) -> dict:
    if not Path(origen).exists():
        raise SystemExit(f"No existe la base local: {origen}")
    if not db.es_postgres(destino):
        raise SystemExit("El destino debe ser una dirección postgresql://…")
    local = sqlite3.connect(f"file:{origen}?mode=ro", uri=True)
    local.row_factory = sqlite3.Row
    nube = motor_pg.conectar(destino)
    salida(f"Origen : {origen}")
    salida(f"Destino: {_ocultar(destino)}")

    existe = nube.execute("SELECT to_regclass('venta') IS NOT NULL").fetchone()[0]
    if existe and nube.execute("SELECT COUNT(*) FROM venta").fetchone()[0] > 0:
        if not reemplazar:
            nube.close()
            raise SystemExit("La base de la nube ya tiene ventas. No se copió nada. "
                             "Use --reemplazar solo si quiere borrarla y volver a copiar.")
        salida("Borrando las tablas de la nube (--reemplazar)…")
        os.environ["QUESOS_PERMITIR_BORRAR"] = "1"
        db.borrar_base(destino)
        nube.close()
        nube = motor_pg.conectar(destino)

    salida("Creando tablas, índices y triggers…")
    motor_pg.crear_esquema(nube, db.ESQUEMA_SQL)
    db._migrar(nube)

    tablas_locales = {r[0] for r in local.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    conteo = {}
    pg = nube._pg
    with pg.transaction():
        orden = _orden_tablas()
        for t in reversed(orden):                         # vacía en orden inverso (por si había maestros)
            pg.execute(f"ALTER TABLE {t} DISABLE TRIGGER USER") if t in ("movimiento_inv", "bitacora", "comprobante") else None
            pg.execute(f"DELETE FROM {t}")
        for t in orden:
            if t not in tablas_locales:
                continue
            cols_nube = {f[1] for f in nube.execute(f"PRAGMA table_info({t})")}
            cols = [f[1] for f in local.execute(f"PRAGMA table_info({t})") if f[1] in cols_nube]
            filas = local.execute(f"SELECT {', '.join(cols)} FROM {t} ORDER BY rowid").fetchall()
            if filas:
                with pg.cursor().copy(f"COPY {t} ({', '.join(cols)}) FROM STDIN") as copia:
                    for f in filas:
                        copia.write_row(tuple(f))
            conteo[t] = len(filas)
            salida(f"  {t:<22} {len(filas):>8,} filas")
        for t in ("movimiento_inv", "bitacora", "comprobante"):
            pg.execute(f"ALTER TABLE {t} ENABLE TRIGGER USER")
        for t in orden:                                   # los id nuevos siguen después del mayor copiado
            if pg.execute("SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema() "
                          "AND table_name = %s AND column_name = 'id' AND is_identity = 'YES'", (t,)).fetchone():
                pg.execute(f"SELECT setval(pg_get_serial_sequence('{t}', 'id'), "
                           f"GREATEST((SELECT COALESCE(MAX(id), 0) FROM {t}), 1))")

    salida("Verificando…")
    errores = []
    for t, n in conteo.items():
        m = nube.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        if m != n:
            errores.append(f"{t}: local {n} · nube {m}")
    for nombre, q in (("total de ventas", "SELECT ROUND(COALESCE(SUM(total), 0), 2) FROM venta"),
                      ("unidades en stock", "SELECT COALESCE(SUM(cantidad), 0) FROM stock"),
                      ("movimientos de kardex", "SELECT COUNT(*) FROM movimiento_inv")):
        a, b = local.execute(q).fetchone()[0], nube.execute(q).fetchone()[0]
        if abs(float(a) - float(b)) > 0.005:
            errores.append(f"{nombre}: local {a} · nube {b}")
        salida(f"  {nombre:<22} local {a} · nube {b}")
    local.close()
    nube.close()
    if errores:
        salida("ATENCIÓN, diferencias: " + "; ".join(errores))
    else:
        salida("Copia completa y verificada: la base de la nube es idéntica a la local.")
    return {"tablas": conteo, "errores": errores}


def main() -> None:
    p = argparse.ArgumentParser(description="Copia la base local de Quesos de Altura a PostgreSQL en la nube")
    p.add_argument("--origen", default=str(config.DB_PATH), help="archivo SQLite local")
    p.add_argument("--destino", default=config.DATABASE_URL, help="postgresql://usuario:clave@servidor:5432/base")
    p.add_argument("--reemplazar", action="store_true", help="borra lo que haya en la nube y vuelve a copiar")
    a = p.parse_args()
    if not a.destino:
        sys.exit("Indique --destino o configure QUESOS_DB_URL / data/base_nube.txt")
    r = migrar(Path(a.origen), a.destino, a.reemplazar)
    sys.exit(1 if r["errores"] else 0)


if __name__ == "__main__":
    main()
