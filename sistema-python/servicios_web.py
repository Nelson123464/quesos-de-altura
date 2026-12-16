"""
servicios_web.py — Reglas de negocio de la página web de Quesos de Altura S.A.C.

La página web (repositorio GitHub «quesos-de-altura») y el portal del servidor Python usan estas funciones;
el sistema de escritorio usa las mismas para atender los pedidos. Así hay UNA sola base de datos y una sola regla:

    * Un cliente puede crear su cuenta web con su DNI/RUC (si ya compró, se usa su misma ficha del POS).
    * El personal entra al portal con el MISMO usuario y clave/código que usa en el sistema de escritorio;
      la cuenta de prueba del gerente entra en solo lectura.
    * Un pedido web queda PENDIENTE. Al CONFIRMARLO el personal, se registra como venta con
      services.registrar_venta (stock, kardex, caja, comprobante y comisión en una sola transacción).
      El stock se descuenta recién al confirmar.
"""
from __future__ import annotations

import re
import secrets
import sqlite3
from datetime import datetime, timedelta

import config
import services as sv
from database import ErrorNegocio, ahora, hash_clave, registrar_auditoria, transaccion, validar_dni, validar_ruc

HORAS_SESION = 8
# Los quesos de la página (src/lib/cheeses.ts) → SKU de la cuña de 250 g que va en la «caja de cata»
SKU_PAGINA = {"paria": "QPA001-250G", "gourmet": "QPG001-250G", "azul": "QAZ001-250G"}
FORMAS_PAGO_WEB = {"TRANSFERENCIA": "Transferencia bancaria", "YAPE_PLIN": "Yape / Plin",
                   "EFECTIVO": "Efectivo contra entrega", "TARJETA": "Tarjeta (POS al entregar)"}
MAX_UNIDADES_LINEA = 200


# ===========================================================================
# Catálogo público
# ===========================================================================
def catalogo(conn: sqlite3.Connection) -> list[dict]:
    """Quesos a la venta con precio directo, precio mayorista por unidad y stock disponible en la planta."""
    planta = sv.id_planta(conn)
    filas = conn.execute("""
        SELECT v.id, v.sku, p.codigo, p.nombre, v.presentacion, v.variedad, v.precio_venta, c.linea,
               COALESCE(s.cantidad, 0) AS stock
        FROM variante v JOIN producto p ON p.id = v.id_producto JOIN categoria c ON c.id = p.id_categoria
        LEFT JOIN stock s ON s.id_variante = v.id AND s.id_tienda = ?
        WHERE v.activo = 1 AND p.activo = 1 AND c.linea <> 'Insumos'
        ORDER BY p.codigo, v.precio_venta DESC""", (planta,)).fetchall()
    res = []
    for f in filas:
        tasa = config.DESCUENTO_MAYORISTA.get(f["linea"], 0.0)
        res.append({"id": f["id"], "sku": f["sku"], "codigo": f["codigo"], "nombre": f["nombre"],
                    "nombre_corto": f["nombre"].split(" (")[0], "presentacion": f["presentacion"],
                    "maduracion": f["variedad"], "linea": f["linea"], "precio": round(f["precio_venta"], 2),
                    "precio_mayorista": round(f["precio_venta"] * (1 - tasa), 2),
                    "kg": config.kg_por_unidad(f["presentacion"]), "stock": f["stock"],
                    "disponible": f["stock"] > 0})
    return res


# ===========================================================================
# Cuentas de clientes y sesiones
# ===========================================================================
def _validar_clave(clave: str) -> None:
    if len(clave or "") < 6:
        raise ErrorNegocio("La contraseña debe tener al menos 6 caracteres.")


def registrar_cliente_web(conn: sqlite3.Connection, nro_doc: str, nombre: str, clave: str, telefono: str = "",
                          email: str = "", ciudad: str = "") -> int:
    """
    Crea la cuenta web del cliente. Si el DNI/RUC ya existe en el sistema (compró en tienda o ferias), se usa la
    misma ficha y se actualizan los datos que escriba; si no, se crea el cliente.
    """
    nro_doc = (nro_doc or "").strip()
    if not (validar_dni(nro_doc) or validar_ruc(nro_doc)):
        raise ErrorNegocio("Documento inválido: DNI de 8 dígitos o RUC de 11 dígitos válido.")
    if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email.strip()):
        raise ErrorNegocio("El correo no tiene un formato válido.")
    _validar_clave(clave)
    id_cliente = sv.obtener_o_crear_cliente(conn, nro_doc, nombre, telefono.strip(), email.strip(),
                                            ciudad=ciudad.strip() or None)
    if conn.execute("SELECT 1 FROM cliente_web WHERE id_cliente = ?", (id_cliente,)).fetchone():
        raise ErrorNegocio("Este documento ya tiene una cuenta web: inicie sesión.")
    h, sal = hash_clave(clave)
    with transaccion(conn):
        conn.execute("INSERT INTO cliente_web (id_cliente, clave_hash, sal, fecha_registro) VALUES (?, ?, ?, ?)",
                     (id_cliente, h, sal, ahora()))
        registrar_auditoria(conn, "cliente_web", "ALTA", id_cliente, None, {"doc": nro_doc})
    return id_cliente


def autenticar_cliente_web(conn: sqlite3.Connection, nro_doc: str, clave: str) -> dict | None:
    f = conn.execute("""SELECT c.*, w.clave_hash, w.sal FROM cliente c JOIN cliente_web w ON w.id_cliente = c.id
                        WHERE c.nro_doc = ? AND w.activo = 1""", ((nro_doc or "").strip(),)).fetchone()
    if not f:
        return None
    h, _ = hash_clave(clave or "", f["sal"])
    return dict(f) if h == f["clave_hash"] else None


def crear_sesion(conn: sqlite3.Connection, tipo: str, id_cliente: int | None = None,
                 id_usuario: int | None = None) -> str:
    """Token aleatorio de 32 bytes, válido por HORAS_SESION horas."""
    token = secrets.token_urlsafe(32)
    ahora_dt = datetime.now()
    conn.execute("DELETE FROM sesion_web WHERE expira < ?", (ahora_dt.strftime(config.FMT_FECHA_HORA),))
    conn.execute("INSERT INTO sesion_web (token, tipo, id_cliente, id_usuario, creada, expira) VALUES (?, ?, ?, ?, ?, ?)",
                 (token, tipo, id_cliente, id_usuario, ahora_dt.strftime(config.FMT_FECHA_HORA),
                  (ahora_dt + timedelta(hours=HORAS_SESION)).strftime(config.FMT_FECHA_HORA)))
    return token


def leer_sesion(conn: sqlite3.Connection, token: str) -> dict | None:
    """Devuelve la sesión vigente con los datos de quien la abrió (cliente o trabajador)."""
    if not token:
        return None
    s = conn.execute("SELECT * FROM sesion_web WHERE token = ? AND expira >= ?",
                     (token, ahora())).fetchone()
    if not s:
        return None
    if s["tipo"] == "CLIENTE":
        c = conn.execute("SELECT * FROM cliente WHERE id = ?", (s["id_cliente"],)).fetchone()
        return {"tipo": "CLIENTE", "id_cliente": c["id"], "nombre": c["nombre"], "doc": c["nro_doc"],
                "canal": c["canal"], "segmento": c["segmento"]}
    u = conn.execute("""SELECT u.*, r.nombre AS rol, e.id AS id_empleado, e.cargo, t.codigo AS tienda
                        FROM usuario u JOIN rol r ON r.id = u.id_rol LEFT JOIN empleado e ON e.id_usuario = u.id
                        LEFT JOIN tienda t ON t.id = u.id_tienda WHERE u.id = ? AND u.activo = 1""",
                     (s["id_usuario"],)).fetchone()
    if not u:
        return None
    return {"tipo": "PERSONAL", "id_usuario": u["id"], "usuario": u["username"], "nombre": u["nombre"],
            "rol": u["rol"], "cargo": "Cuenta de prueba (solo lectura)" if u["solo_lectura"] else (u["cargo"] or u["rol"]),
            "solo_lectura": bool(u["solo_lectura"]), "id_empleado": u["id_empleado"], "tienda": u["tienda"],
            "id_tienda": u["id_tienda"],
            "permisos": config.PERMISOS_PRUEBA if u["solo_lectura"] else config.PERMISOS[u["rol"]]}


def cerrar_sesion(conn: sqlite3.Connection, token: str) -> None:
    conn.execute("DELETE FROM sesion_web WHERE token = ?", (token,))


# ===========================================================================
# Pedidos web
# ===========================================================================
def _items_desde_entrada(conn: sqlite3.Connection, items: list[dict]) -> list[dict]:
    """Acepta [{'sku': 'QPA001-250G', 'cantidad': 2}] o [{'producto': 'paria', 'cantidad': 1}] (página web)."""
    resultado: dict[int, dict] = {}
    for it in items or []:
        sku = (it.get("sku") or SKU_PAGINA.get(str(it.get("producto", "")).lower()) or "").strip().upper()
        try:
            cant = int(it.get("cantidad", 1))
        except (TypeError, ValueError):
            raise ErrorNegocio("Cantidad inválida.") from None
        if cant <= 0 or cant > MAX_UNIDADES_LINEA:
            raise ErrorNegocio(f"La cantidad debe estar entre 1 y {MAX_UNIDADES_LINEA}.")
        v = conn.execute("""SELECT v.id, v.sku, v.precio_venta, c.linea, p.nombre FROM variante v
                            JOIN producto p ON p.id = v.id_producto JOIN categoria c ON c.id = p.id_categoria
                            WHERE v.sku = ? AND v.activo = 1""", (sku,)).fetchone()
        if not v or v["linea"] == config.LINEA_INSUMOS:
            raise ErrorNegocio(f"Producto no disponible: {sku or it}")
        if v["id"] in resultado:
            resultado[v["id"]]["cantidad"] += cant
        else:
            resultado[v["id"]] = {"id_variante": v["id"], "sku": v["sku"], "nombre": v["nombre"],
                                  "cantidad": cant, "precio": v["precio_venta"], "linea": v["linea"]}
    if not resultado:
        raise ErrorNegocio("Elija al menos un queso.")
    return list(resultado.values())


def crear_pedido_web(conn: sqlite3.Connection, id_cliente: int, items: list[dict], tipo_pedido: str = "",
                     ciudad: str = "", direccion: str = "", forma_pago: str = "TRANSFERENCIA",
                     comprobante: str = "BOLETA", comentario: str = "") -> dict:
    """Registra el pedido PENDIENTE con su total estimado (precio mayorista si el cliente es mayorista)."""
    cliente = conn.execute("SELECT * FROM cliente WHERE id = ?", (id_cliente,)).fetchone()
    if not cliente or cliente["tipo_doc"] == "-":
        raise ErrorNegocio("Identifique al cliente con su DNI o RUC.")
    forma_pago = (forma_pago or "TRANSFERENCIA").upper()
    if forma_pago not in FORMAS_PAGO_WEB:
        raise ErrorNegocio("Forma de pago no reconocida.")
    comprobante = (comprobante or "BOLETA").upper()
    if comprobante == "FACTURA" and cliente["tipo_doc"] != "RUC":
        raise ErrorNegocio("La factura requiere RUC. Use boleta o registre su RUC.")
    lineas = _items_desde_entrada(conn, items)
    planta = sv.id_planta(conn)
    for l in lineas:
        stock = conn.execute("SELECT COALESCE(cantidad, 0) FROM stock WHERE id_variante = ? AND id_tienda = ?",
                             (l["id_variante"], planta)).fetchone()
        disp = stock[0] if stock else 0
        if l["cantidad"] > disp:
            raise ErrorNegocio(f"Solo hay {disp} unidades de {l['sku']} disponibles.")
    mayorista = cliente["canal"] == "Mayorista"
    total = 0.0
    for l in lineas:
        bruto = l["precio"] * l["cantidad"]
        total += bruto * (1 - config.DESCUENTO_MAYORISTA.get(l["linea"], 0.0)) if mayorista else bruto
    with transaccion(conn):
        cur = conn.execute("""INSERT INTO pedido_web (fecha, id_cliente, tipo_pedido, ciudad, direccion, forma_pago,
                              comprobante, comentario, total_estimado) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                           (ahora(), id_cliente, (tipo_pedido or "")[:80], (ciudad or cliente["ciudad"] or "")[:60],
                            (direccion or "")[:160], forma_pago, comprobante, (comentario or "")[:500],
                            round(total, 2)))
        id_pedido = cur.lastrowid
        for l in lineas:
            conn.execute("INSERT INTO pedido_web_detalle (id_pedido, id_variante, cantidad, precio_unit) "
                         "VALUES (?, ?, ?, ?)", (id_pedido, l["id_variante"], l["cantidad"], l["precio"]))
    return {"id": id_pedido, "codigo": f"PW-{id_pedido:06d}", "total_estimado": round(total, 2),
            "mayorista": mayorista, "estado": "PENDIENTE"}


def crear_pedido_invitado(conn: sqlite3.Connection, datos: dict, items: list[dict]) -> dict:
    """Pedido sin cuenta (formulario de la página): identifica o crea al cliente con su DNI/RUC."""
    doc = (datos.get("doc") or "").strip()
    if not (validar_dni(doc) or validar_ruc(doc)):
        raise ErrorNegocio("Escriba su DNI (8 dígitos) o RUC (11 dígitos) para registrar el pedido.")
    if len((datos.get("nombre") or "").strip()) < 3:
        raise ErrorNegocio("Escriba su nombre.")
    email = (datos.get("email") or "").strip()
    if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise ErrorNegocio("El correo no tiene un formato válido.")
    id_cliente = sv.obtener_o_crear_cliente(conn, doc, datos.get("nombre", ""), (datos.get("telefono") or "").strip(),
                                            email, ciudad=(datos.get("ciudad") or "").strip() or None)
    return crear_pedido_web(conn, id_cliente, items, datos.get("tipo_pedido", ""), datos.get("ciudad", ""),
                            datos.get("direccion", ""), datos.get("forma_pago", "TRANSFERENCIA"),
                            "FACTURA" if validar_ruc(doc) else "BOLETA", datos.get("comentario", ""))


def detalle_pedido(conn: sqlite3.Connection, id_pedido: int) -> list[dict]:
    return [dict(r) for r in conn.execute("""
        SELECT d.id_variante, v.sku, p.nombre, v.presentacion, d.cantidad, d.precio_unit,
               ROUND(d.cantidad * d.precio_unit, 2) AS importe
        FROM pedido_web_detalle d JOIN variante v ON v.id = d.id_variante JOIN producto p ON p.id = v.id_producto
        WHERE d.id_pedido = ?""", (id_pedido,))]


def listar_pedidos(conn: sqlite3.Connection, estado: str | None = None, id_cliente: int | None = None,
                   limite: int = 200) -> list[dict]:
    """Pedidos con cliente, estado y, si se confirmaron, su comprobante."""
    cond, params = [], []
    if estado:
        cond.append("p.estado = ?")
        params.append(estado)
    if id_cliente:
        cond.append("p.id_cliente = ?")
        params.append(id_cliente)
    filas = conn.execute(f"""
        SELECT p.*, c.nombre AS cliente, c.nro_doc, c.telefono, c.email, c.canal, c.segmento,
               cp.id AS id_comprobante, cp.serie || '-' || printf('%08d', cp.numero) AS numero_comprobante,
               u.nombre AS atendido_por
        FROM pedido_web p JOIN cliente c ON c.id = p.id_cliente
        LEFT JOIN comprobante cp ON cp.id_venta = p.id_venta AND cp.tipo <> 'NOTA_CREDITO'
        LEFT JOIN usuario u ON u.id = p.id_usuario_atiende
        {'WHERE ' + ' AND '.join(cond) if cond else ''}
        ORDER BY p.estado <> 'PENDIENTE', p.fecha DESC LIMIT ?""", (*params, limite)).fetchall()
    res = []
    for f in filas:
        d = dict(f)
        d["codigo"] = f"PW-{f['id']:06d}"
        d["detalle"] = detalle_pedido(conn, f["id"])
        res.append(d)
    return res


def atender_pedido_web(conn: sqlite3.Connection, id_pedido: int, id_usuario: int,
                       id_empleado: int | None = None) -> dict:
    """
    Confirma el pedido: lo registra como venta en la planta (stock, kardex, caja, comprobante y comisión).
    Si la caja de la planta está cerrada, se abre sola con fondo S/ 0 (los pedidos web se pagan por
    transferencia, Yape o al entregar): el personal no tiene que «activar» nada para atender.
    """
    p = conn.execute("SELECT * FROM pedido_web WHERE id = ?", (id_pedido,)).fetchone()
    if not p:
        raise ErrorNegocio("El pedido no existe.")
    if p["estado"] != "PENDIENTE":
        raise ErrorNegocio(f"El pedido ya está {p['estado'].lower()}.")
    cliente = conn.execute("SELECT * FROM cliente WHERE id = ?", (p["id_cliente"],)).fetchone()
    planta = sv.id_planta(conn)
    if not id_empleado:
        e = conn.execute("SELECT id FROM empleado WHERE id_usuario = ?", (id_usuario,)).fetchone()
        id_empleado = e["id"] if e else conn.execute(
            """SELECT e.id FROM empleado e JOIN usuario u ON u.id = e.id_usuario JOIN rol r ON r.id = u.id_rol
               WHERE r.nombre = 'GERENTE' AND u.solo_lectura = 0 LIMIT 1""").fetchone()["id"]
    mayorista = cliente["canal"] == "Mayorista"
    items = []
    for d in detalle_pedido(conn, id_pedido):
        desc = sv.descuento_mayorista(conn, d["id_variante"], d["cantidad"], d["precio_unit"]) if mayorista else 0.0
        items.append({"id_variante": d["id_variante"], "cantidad": d["cantidad"], "precio_unit": d["precio_unit"],
                      "descuento": desc})
    total = round(sum(i["precio_unit"] * i["cantidad"] - i["descuento"] for i in items), 2)
    # Los pedidos web se cobran en la caja de quien confirma; si no tiene, en la caja abierta de la planta;
    # si la planta no tiene ninguna, se le abre una a su nombre (fondo 0: los pagos web no son en efectivo).
    turno = sv.turno_abierto(conn, planta, id_usuario=id_usuario) or sv.turno_abierto(conn, planta)
    id_turno = turno["id"] if turno else sv.abrir_turno(conn, planta, id_usuario, 0.0, abierto_por=id_usuario)
    tipo = p["comprobante"] if not (p["comprobante"] == "FACTURA" and cliente["tipo_doc"] != "RUC") else "BOLETA"
    res = sv.registrar_venta(conn, id_tienda=planta, id_usuario=id_usuario, id_vendedor=id_empleado, items=items,
                             pagos={p["forma_pago"]: total}, tipo_comprobante=tipo, id_cliente=cliente["id"],
                             autorizado_supervisor=True, id_turno=id_turno)
    with transaccion(conn):
        conn.execute("""UPDATE pedido_web SET estado = 'CONFIRMADO', id_venta = ?, id_usuario_atiende = ?,
                        fecha_atencion = ? WHERE id = ?""", (res["id_venta"], id_usuario, ahora(), id_pedido))
        sv._evento(conn, "Pedidos web", "PEDIDO_CONFIRMADO", f"PW-{id_pedido:06d} → {res['comprobante']} · "
                   f"{cliente['nombre']} · {config.soles(res['total'])}", id_usuario, id_tienda=planta)
    res["pedido"] = f"PW-{id_pedido:06d}"
    return res


def rechazar_pedido_web(conn: sqlite3.Connection, id_pedido: int, id_usuario: int | None, motivo: str,
                        por_cliente: bool = False) -> None:
    """Rechazo del personal (con motivo) o cancelación del propio cliente; solo si sigue PENDIENTE."""
    p = conn.execute("SELECT estado FROM pedido_web WHERE id = ?", (id_pedido,)).fetchone()
    if not p:
        raise ErrorNegocio("El pedido no existe.")
    if p["estado"] != "PENDIENTE":
        raise ErrorNegocio(f"El pedido ya está {p['estado'].lower()}.")
    if not (motivo or "").strip():
        raise ErrorNegocio("Indique el motivo.")
    with transaccion(conn):
        conn.execute("""UPDATE pedido_web SET estado = ?, motivo_rechazo = ?, id_usuario_atiende = ?,
                        fecha_atencion = ? WHERE id = ?""",
                     ("CANCELADO" if por_cliente else "RECHAZADO", motivo.strip()[:200], id_usuario, ahora(),
                      id_pedido))
        if not por_cliente:
            sv._evento(conn, "Pedidos web", "PEDIDO_RECHAZADO", f"PW-{id_pedido:06d} · motivo: {motivo.strip()[:200]}",
                       id_usuario)


def resumen_personal(conn: sqlite3.Connection) -> dict:
    """Indicadores que el personal ve al entrar al portal (mismos números que la Gestión del gerente)."""
    import analytics as an
    fin = an.fecha_maxima(conn)
    k = an.kpis(conn, fin.replace(day=1), fin)["actual"]
    pend = conn.execute("SELECT COUNT(*), COALESCE(SUM(total_estimado), 0) FROM pedido_web "
                        "WHERE estado = 'PENDIENTE'").fetchone()
    alertas = sv.sugerencias_reposicion(conn)
    return {"mes": fin.strftime("%m/%Y"), "ventas": k["ventas"], "kg": k["kg"], "tickets": k["tickets"],
            "margen_pct": k["margen_pct"], "meta_ventas": config.PLAN["meta_ventas_mes"],
            "meta_kg": config.PLAN["meta_kg_mes"], "pedidos_pendientes": pend[0],
            "monto_pendiente": round(pend[1], 2),
            "alertas": [{"sku": a["sku"], "nombre": a["nombre"], "stock": a["stock"], "minimo": a["minimo"],
                         "estado": a["estado"]} for a in alertas]}
