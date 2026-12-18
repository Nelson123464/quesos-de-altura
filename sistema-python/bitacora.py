"""
bitacora.py — Registro de actividades: QUIÉN hizo QUÉ, CUÁNDO y DESDE DÓNDE.

En una empresa real cada operación queda a nombre de una persona: la apertura y el cierre de la caja, cada venta,
anulación, compra, ingreso de producción, cambio de personal, reporte generado y envío por correo o USB.

    import bitacora
    bitacora.fijar_sesion(conn, usuario, id_tienda, "ESCRITORIO")   # al iniciar sesión
    bitacora.registrar(conn, "Caja", "APERTURA_CAJA", "Turno 15 · fondo S/ 200.00")

La sesión se guarda en la propia conexión (database.Conexion), así cada ventana del escritorio y cada petición
del portal web registra a su usuario sin pasarlo de función en función. Si una función de negocio recibe el
id del usuario (por ejemplo registrar_venta), se usa ese id. Sin sesión, el evento queda como «sistema».

La tabla `bitacora` no admite UPDATE ni DELETE (triggers): es un registro inalterable para auditoría.
"""
from __future__ import annotations

import sqlite3

from database import ahora

ORIGENES = ("ESCRITORIO", "WEB", "SISTEMA")


def fijar_sesion(conn: sqlite3.Connection, usuario: dict | None, id_tienda: int | None = None,
                 origen: str = "ESCRITORIO") -> None:
    """Asocia a la conexión el usuario que está operando (None la limpia)."""
    if usuario is None:
        sesion = None
    else:
        sesion = {"id_usuario": usuario.get("id") or usuario.get("id_usuario"), "usuario": usuario.get("username"),
                  "nombre": usuario.get("nombre"), "rol": usuario.get("rol"),
                  "id_tienda": id_tienda if id_tienda is not None else usuario.get("id_tienda"),
                  "origen": origen if origen in ORIGENES else "ESCRITORIO",
                  "solo_lectura": bool(usuario.get("solo_lectura"))}
    try:
        conn.sesion = sesion        # database.Conexion admite atributos
    except AttributeError:          # conexión sqlite3 común (pruebas o scripts): sin sesión
        pass


def sesion(conn: sqlite3.Connection) -> dict | None:
    return getattr(conn, "sesion", None)


def _datos_usuario(conn: sqlite3.Connection, id_usuario: int) -> dict | None:
    f = conn.execute("""SELECT u.id, u.username, u.nombre, r.nombre AS rol, u.id_tienda FROM usuario u
                        JOIN rol r ON r.id = u.id_rol WHERE u.id = ?""", (id_usuario,)).fetchone()
    return dict(f) if f else None


def registrar(conn: sqlite3.Connection, modulo: str, accion: str, detalle: str = "", *,
              id_usuario: int | None = None, fecha: str | None = None, origen: str | None = None,
              id_tienda: int | None = None) -> None:
    """
    Agrega un evento a la bitácora. Nunca interrumpe la operación de negocio: si no se puede escribir
    (por ejemplo, la cuenta de prueba en solo lectura), el evento se escribe por una conexión aparte.
    """
    s = sesion(conn) or {}
    quien = None
    if id_usuario is not None and id_usuario != s.get("id_usuario"):
        quien = _datos_usuario(conn, id_usuario)
    if quien:
        datos = {"id_usuario": quien["id"], "usuario": quien["username"], "nombre": quien["nombre"],
                 "rol": quien["rol"], "id_tienda": quien["id_tienda"]}
    elif s:
        datos = {k: s.get(k) for k in ("id_usuario", "usuario", "nombre", "rol", "id_tienda")}
    else:
        datos = {"id_usuario": None, "usuario": "sistema", "nombre": "Proceso automático", "rol": None,
                 "id_tienda": None}
    if s.get("solo_lectura"):
        datos["nombre"] = f"{datos['nombre']} (cuenta de prueba)"
    fila = (fecha or ahora(), datos["id_usuario"], datos["usuario"] or "sistema", datos["nombre"], datos["rol"],
            id_tienda if id_tienda is not None else datos["id_tienda"], modulo, accion, (detalle or "")[:500],
            origen or s.get("origen") or "SISTEMA")
    sql = ("INSERT INTO bitacora (fecha, id_usuario, usuario, nombre, rol, id_tienda, modulo, accion, detalle, origen) "
           "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)")
    try:
        if conn.execute("PRAGMA query_only").fetchone()[0]:
            import database
            if database.es_pg(conn) or database._pg_pruebas():
                aparte = database.conectar(database.origen(conn))     # conexión aparte con escritura
            else:
                ruta = conn.execute("PRAGMA database_list").fetchone()[2]
                aparte = sqlite3.connect(ruta, timeout=5) if ruta else None
            if aparte is not None:
                try:
                    aparte.execute(sql, fila)
                    aparte.commit()
                finally:
                    aparte.close()
            return
        conn.execute(sql, fila)
    except sqlite3.Error:
        pass   # la bitácora nunca debe impedir una venta o un cierre de caja


def consultar(conn: sqlite3.Connection, desde: str | None = None, hasta: str | None = None,
              id_usuario: int | None = None, modulo: str | None = None, texto: str = "",
              id_tienda: int | None = None, limite: int = 2000) -> list[dict]:
    """Eventos filtrados por fecha (AAAA-MM-DD), persona, módulo, local o texto; los más recientes primero."""
    cond, par = ["1 = 1"], []
    if desde:
        cond.append("b.fecha >= ?")
        par.append(desde[:10])
    if hasta:
        cond.append("b.fecha < date(?, '+1 day')")
        par.append(hasta[:10])
    if id_usuario:
        cond.append("b.id_usuario = ?")
        par.append(id_usuario)
    if modulo:
        cond.append("b.modulo = ?")
        par.append(modulo)
    if id_tienda:
        cond.append("b.id_tienda = ?")
        par.append(id_tienda)
    if texto:
        cond.append("(b.detalle LIKE ? OR b.usuario LIKE ? OR b.nombre LIKE ? OR b.accion LIKE ?)")
        par += [f"%{texto}%"] * 4
    filas = conn.execute(f"""SELECT b.id, b.fecha, b.usuario, b.nombre, b.rol, t.nombre AS local, b.modulo, b.accion,
                             b.detalle, b.origen FROM bitacora b LEFT JOIN tienda t ON t.id = b.id_tienda
                             WHERE {' AND '.join(cond)} ORDER BY b.fecha DESC, b.id DESC LIMIT ?""",
                         (*par, limite)).fetchall()
    return [dict(f) for f in filas]


def modulos(conn: sqlite3.Connection) -> list[str]:
    return [r[0] for r in conn.execute("SELECT DISTINCT modulo FROM bitacora ORDER BY modulo")]


ETIQUETAS_ACCION = {
    "INICIO_SESION": "Inició sesión", "CIERRE_SESION": "Cerró sesión", "LOGIN_FALLIDO": "Intento de acceso fallido",
    "APERTURA_CAJA": "Abrió la caja", "EGRESO_CAJA": "Registró un egreso", "CIERRE_CAJA": "Cerró la caja (arqueo)",
    "VENTA": "Registró una venta", "ANULACION": "Anuló una venta", "COMPRA": "Registró una compra",
    "PRODUCCION": "Registró producción", "AJUSTE_STOCK": "Ajustó stock", "TRANSFERENCIA": "Transfirió stock",
    "ALTA_PERSONAL": "Dio de alta a un trabajador", "NUEVO_CODIGO": "Generó un código de acceso",
    "ACTIVAR": "Activó a un trabajador", "DESACTIVAR": "Desactivó a un trabajador",
    "PEDIDO_CONFIRMADO": "Confirmó un pedido web", "PEDIDO_RECHAZADO": "Rechazó un pedido web",
    "REPORTE": "Generó un reporte", "ENVIO_CORREO": "Envió por correo", "COPIA_USB": "Copió a USB",
    "IMPRESION": "Envió a imprimir", "CONFIG_CORREO": "Configuró el correo de envío", "DESCARGA": "Descargó un archivo",
}


def etiqueta(accion: str) -> str:
    return ETIQUETAS_ACCION.get(accion, accion.replace("_", " ").capitalize())

