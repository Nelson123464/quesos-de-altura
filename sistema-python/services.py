"""
services.py — Reglas de negocio de Quesos de Altura S.A.C.

Aquí vive la "regla de oro" del documento de especificación:
    UNA venta en el POS descuenta stock, escribe el kardex, registra el ingreso en caja,
    emite el comprobante con IGV y calcula la comisión del vendedor EN UNA SOLA TRANSACCIÓN.

Y su equivalente en la planta (adaptación al negocio quesero):
    UN ingreso de producción suma las piezas de queso al almacén, descuenta la leche
    (12.5 L por kg) y los demás insumos de la receta, y escribe todo en el kardex EN UNA SOLA
    TRANSACCIÓN. Si falta leche, no se registra nada.

La interfaz gráfica (ui/) y la automatización Excel (excel_automation.py) llaman a estas
funciones; ninguna de ellas escribe SQL de negocio por su cuenta. Si una regla cambia,
se cambia aquí y se aplica en todas partes.
"""
from __future__ import annotations

import sqlite3
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

import bitacora
import config
from database import ErrorNegocio as db_ErrorNegocio
from database import (ahora, calcular_igv, hash_clave, registrar_auditoria, transaccion,
                      validar_dni, validar_ruc)


ErrorNegocio = db_ErrorNegocio   # definido en database.py (también lo usa el modo solo lectura)


def _quien(conn: sqlite3.Connection, id_usuario: int | None, responsable: int | None) -> int | None:
    """Usuario a registrar: el indicado; si no, el de la sesión; sin sesión, el responsable del documento."""
    if id_usuario is not None:
        return id_usuario
    return None if bitacora.sesion(conn) else responsable


def _evento(conn: sqlite3.Connection, modulo: str, accion: str, detalle: str = "", id_usuario: int | None = None,
            fecha: str | None = None, id_tienda: int | None = None) -> None:
    """Deja constancia en la bitácora de quién hizo la operación (ver bitacora.py)."""
    bitacora.registrar(conn, modulo, accion, detalle, id_usuario=id_usuario, fecha=fecha, id_tienda=id_tienda)


# ===========================================================================
# 1. USUARIOS, JERARQUÍA Y CÓDIGOS DE ACCESO
# ===========================================================================
def crear_usuario(conn: sqlite3.Connection, username: str, nombre: str, clave: str, rol: str,
                  codigo_tienda: str | None, dni: str = "", cargo: str | None = None,
                  sueldo: float = 0, meta: float = 0, solo_lectura: bool = False,
                  codigo_acceso: str | None = None) -> int:
    """
    Crea un usuario (y su ficha de empleado si se indica cargo). Devuelve el id de usuario.
    * solo_lectura=True → cuenta de prueba (mismo usuario, otra clave, no modifica nada).
    * codigo_acceso     → para encargados y cajeros: la clave ES el código, y el gerente puede verlo.
    """
    if codigo_acceso:
        clave = codigo_acceso
    h, sal = hash_clave(clave)
    with transaccion(conn):
        id_rol = conn.execute("SELECT id FROM rol WHERE nombre = ?", (rol,)).fetchone()["id"]
        id_tienda = None
        if codigo_tienda:
            id_tienda = conn.execute("SELECT id FROM tienda WHERE codigo = ?", (codigo_tienda,)).fetchone()["id"]
        cur = conn.execute("INSERT INTO usuario (id_tienda, id_rol, username, nombre, dni, clave_hash, sal, "
                           "solo_lectura, codigo_acceso) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                           (id_tienda, id_rol, username, nombre, dni, h, sal, int(solo_lectura), codigo_acceso))
        if cargo:
            conn.execute("INSERT INTO empleado (id_usuario, id_tienda, cargo, sueldo_base, meta_mensual) "
                         "VALUES (?, ?, ?, ?, ?)", (cur.lastrowid, id_tienda, cargo, sueldo, meta))
        return cur.lastrowid


def autenticar(conn: sqlite3.Connection, username: str, clave: str) -> dict | None:
    """
    Verifica usuario y clave (o código de acceso). Devuelve los datos del usuario o None.
    Un mismo usuario puede tener dos cuentas: la real y la de prueba (solo lectura); la clave decide cuál.
    """
    filas = conn.execute("""SELECT u.*, r.nombre AS rol, t.codigo AS tienda_codigo, t.nombre AS tienda_nombre
                            FROM usuario u JOIN rol r ON r.id = u.id_rol
                            LEFT JOIN tienda t ON t.id = u.id_tienda
                            WHERE lower(u.username) = lower(?) AND u.activo = 1
                            ORDER BY u.solo_lectura""", ((username or "").strip(),)).fetchall()
    for u in filas:
        h, _ = hash_clave((clave or "").strip(), u["sal"])
        if h == u["clave_hash"]:
            return dict(u)
    return None


def es_supervisor(conn: sqlite3.Connection, username: str, clave: str) -> bool:
    """True si las credenciales son de gerente, administrador o encargado real (autorizan descuentos)."""
    u = autenticar(conn, username, clave)
    return bool(u and u["rol"] in config.ROLES_SUPERVISOR and not u["solo_lectura"])


def generar_codigo_acceso(conn: sqlite3.Connection, rng=None) -> str:
    """Código numérico de 6 dígitos, distinto de los ya asignados."""
    import secrets
    usados = {r[0] for r in conn.execute("SELECT codigo_acceso FROM usuario WHERE codigo_acceso IS NOT NULL")}
    while True:
        cod = str(rng.randint(100000, 999999)) if rng else str(100000 + secrets.randbelow(900000))
        if cod not in usados:
            return cod


def crear_personal(conn: sqlite3.Connection, username: str, nombre: str, rol: str, codigo_tienda: str,
                   cargo: str | None = None, meta: float = 0, rng=None) -> dict:
    """
    Alta de personal por el gerente (módulo Personal): encargado, cajero, vendedor o contador.
    El sistema genera el código de acceso; el trabajador ingresa con su usuario y ese código.
    """
    username = (username or "").strip().lower()
    if rol not in config.ROLES_CON_CODIGO:
        raise ErrorNegocio("Solo se crean encargados, cajeros, vendedores, contadores o administradores.")
    if len(username) < 3 or " " in username:
        raise ErrorNegocio("El usuario debe tener al menos 3 caracteres y sin espacios (p. ej. cajera.maria).")
    if len((nombre or "").strip()) < 5:
        raise ErrorNegocio("Escriba el nombre completo del trabajador.")
    if conn.execute("SELECT 1 FROM usuario WHERE lower(username) = ?", (username,)).fetchone():
        raise ErrorNegocio(f"El usuario «{username}» ya existe.")
    codigo = generar_codigo_acceso(conn, rng)
    cargos = {"ENCARGADO": "Encargado de local", "CAJERO": "Cajero", "VENDEDOR": "Vendedor",
              "CONTADOR": "Contador", "ADMINISTRADOR": "Administrador"}
    id_u = crear_usuario(conn, username, nombre.strip(), "", rol, codigo_tienda, cargo=cargo or cargos[rol],
                         sueldo=1300 if rol == "CAJERO" else 1600, meta=meta, codigo_acceso=codigo)
    _evento(conn, "Personal", "ALTA_PERSONAL", f"{nombre.strip()} ({username}) · {rol} · local {codigo_tienda}")
    return {"id": id_u, "username": username, "codigo": codigo}


def regenerar_codigo(conn: sqlite3.Connection, id_usuario: int) -> str:
    """Asigna un código de acceso nuevo (por ejemplo, si el anterior se divulgó). El anterior deja de servir."""
    u = conn.execute("SELECT u.codigo_acceso, r.nombre AS rol FROM usuario u JOIN rol r ON r.id = u.id_rol "
                     "WHERE u.id = ?", (id_usuario,)).fetchone()
    if not u or u["rol"] not in config.ROLES_CON_CODIGO:
        raise ErrorNegocio("Solo el personal con código de acceso puede recibir un código nuevo.")
    codigo = generar_codigo_acceso(conn)
    h, sal = hash_clave(codigo)
    with transaccion(conn):
        conn.execute("UPDATE usuario SET codigo_acceso = ?, clave_hash = ?, sal = ? WHERE id = ?",
                     (codigo, h, sal, id_usuario))
        registrar_auditoria(conn, "usuario", "NUEVO_CODIGO", id_usuario, None, None)
        nom = conn.execute("SELECT username FROM usuario WHERE id = ?", (id_usuario,)).fetchone()[0]
        _evento(conn, "Personal", "NUEVO_CODIGO", f"Código de acceso nuevo para {nom} (el anterior quedó anulado)")
    return codigo


def cambiar_estado_usuario(conn: sqlite3.Connection, id_usuario: int, activo: bool) -> None:
    """Activa o desactiva a un trabajador (no se borra: sus ventas e historial se conservan)."""
    u = conn.execute("SELECT r.nombre AS rol FROM usuario u JOIN rol r ON r.id = u.id_rol WHERE u.id = ?",
                     (id_usuario,)).fetchone()
    if not u or u["rol"] == "GERENTE":
        raise ErrorNegocio("La cuenta del gerente no se desactiva desde aquí.")
    with transaccion(conn):
        conn.execute("UPDATE usuario SET activo = ? WHERE id = ?", (int(activo), id_usuario))
        registrar_auditoria(conn, "usuario", "ACTIVAR" if activo else "DESACTIVAR", id_usuario, None, None)
        nom = conn.execute("SELECT username FROM usuario WHERE id = ?", (id_usuario,)).fetchone()[0]
        _evento(conn, "Personal", "ACTIVAR" if activo else "DESACTIVAR", nom)


# ===========================================================================
# 2. INVENTARIO Y KARDEX
# ===========================================================================
def mover_stock(conn: sqlite3.Connection, id_variante: int, id_tienda: int, cantidad: int, tipo: str,
                costo_unit: float | None, fecha: str, documento: str, motivo: str = "",
                id_usuario: int | None = None) -> None:
    """
    Único punto del sistema que cambia el stock. Siempre deja huella en el kardex.

    * cantidad > 0 → entrada; cantidad < 0 → salida.
    * En las ENTRADAS con costo (compras de insumos e ingresos de producción) se recalcula el
      costo promedio ponderado:
          nuevo_costo = (stock_total × costo_actual + cantidad × costo_compra) / (stock_total + cantidad)
    * En las SALIDAS se valoriza al costo promedio vigente.
    * Si el stock quedaría negativo, el CHECK de la tabla stock aborta la transacción.

    Reemplaza: la tarjeta de kardex que se llena a mano en una hoja de Excel.
    """
    var = conn.execute("SELECT costo_promedio FROM variante WHERE id = ?", (id_variante,)).fetchone()
    costo_actual = var["costo_promedio"]
    stock_total = conn.execute("SELECT COALESCE(SUM(cantidad), 0) FROM stock WHERE id_variante = ?",
                               (id_variante,)).fetchone()[0]
    if cantidad > 0 and costo_unit is not None and tipo in ("ENTRADA_COMPRA", "INGRESO_PRODUCCION", "SALDO_INICIAL"):
        nuevo_costo = round((stock_total * costo_actual + cantidad * costo_unit) / (stock_total + cantidad), 4)
        conn.execute("UPDATE variante SET costo_promedio = ? WHERE id = ?", (nuevo_costo, id_variante))
        costo_mov = costo_unit
    else:
        nuevo_costo = costo_actual
        costo_mov = costo_actual if costo_unit is None else costo_unit

    conn.execute("INSERT INTO stock (id_variante, id_tienda, cantidad) VALUES (?, ?, 0) "
                 "ON CONFLICT(id_variante, id_tienda) DO NOTHING", (id_variante, id_tienda))
    try:
        conn.execute("UPDATE stock SET cantidad = cantidad + ? WHERE id_variante = ? AND id_tienda = ?",
                     (cantidad, id_variante, id_tienda))
    except sqlite3.IntegrityError as exc:
        sku = conn.execute("SELECT sku FROM variante WHERE id = ?", (id_variante,)).fetchone()["sku"]
        raise ErrorNegocio(f"Stock insuficiente para {sku}") from exc
    saldo = conn.execute("SELECT cantidad FROM stock WHERE id_variante = ? AND id_tienda = ?",
                         (id_variante, id_tienda)).fetchone()["cantidad"]
    conn.execute("""INSERT INTO movimiento_inv (fecha, id_variante, id_tienda, tipo, cantidad, costo_unit,
                    saldo_cantidad, costo_promedio, documento, motivo, id_usuario)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                 (fecha, id_variante, id_tienda, tipo, cantidad, round(costo_mov, 4), saldo,
                  nuevo_costo, documento, motivo, id_usuario))


def linea_de_variante(conn: sqlite3.Connection, id_variante: int) -> str:
    """Línea de la variante: 'Base', 'Azul' o 'Insumos'."""
    f = conn.execute("""SELECT c.linea FROM variante v JOIN producto p ON p.id = v.id_producto
                        JOIN categoria c ON c.id = p.id_categoria WHERE v.id = ?""", (id_variante,)).fetchone()
    if not f:
        raise ErrorNegocio("Variante inexistente en el catálogo.")
    return f["linea"]


def id_planta(conn: sqlite3.Connection) -> int:
    """Id de la tienda que funciona como planta (recibe insumos y produce)."""
    return conn.execute("SELECT id FROM tienda WHERE codigo = ?", (config.TIENDA_PLANTA,)).fetchone()["id"]


def registrar_compra(conn: sqlite3.Connection, id_proveedor: int, id_tienda: int, documento_prov: str,
                     items: list[dict], fecha: str | None = None, id_usuario: int | None = None,
                     id_lote: int | None = None) -> int:
    """
    Registra una compra de INSUMOS recibida en la planta: orden_compra + detalle + ENTRADA_COMPRA en el kardex.
    items: [{"id_variante": int, "cantidad": int, "costo_unit": float}, ...]

    Reglas del negocio quesero (las mismas del sistema VBA):
        * Solo se compran insumos; los quesos ingresan por producción (registrar_produccion).
        * Los insumos se reciben únicamente en la planta (tienda PUN).
    """
    if not items:
        raise ErrorNegocio("La compra no tiene ítems.")
    if id_tienda != id_planta(conn):
        raise ErrorNegocio("Los insumos solo se reciben en la planta (PUN).")
    for it in items:
        if linea_de_variante(conn, it["id_variante"]) != config.LINEA_INSUMOS:
            raise ErrorNegocio("Los quesos no se compran: ingresan al almacén por orden de producción.")
    fecha = fecha or ahora()
    with transaccion(conn):
        total = round(sum(i["cantidad"] * i["costo_unit"] for i in items), 2)
        cur = conn.execute("INSERT INTO orden_compra (id_proveedor, id_tienda, fecha, documento_prov, estado, total, id_lote) "
                           "VALUES (?, ?, ?, ?, 'RECIBIDA', ?, ?)",
                           (id_proveedor, id_tienda, fecha, documento_prov, total, id_lote))
        id_oc = cur.lastrowid
        doc = f"OC-{id_oc:06d}"
        for it in items:
            if it["cantidad"] <= 0 or it["costo_unit"] < 0:
                raise ErrorNegocio("Cantidad y costo de compra deben ser positivos.")
            conn.execute("INSERT INTO oc_detalle (id_orden_compra, id_variante, cantidad, costo_unit, subtotal) "
                         "VALUES (?, ?, ?, ?, ?)", (id_oc, it["id_variante"], it["cantidad"], it["costo_unit"],
                                                    round(it["cantidad"] * it["costo_unit"], 2)))
            mover_stock(conn, it["id_variante"], id_tienda, int(it["cantidad"]), "ENTRADA_COMPRA",
                        float(it["costo_unit"]), fecha, doc, f"Factura proveedor {documento_prov}", id_usuario)
        prov = conn.execute("SELECT razon_social FROM proveedor WHERE id = ?", (id_proveedor,)).fetchone()
        _evento(conn, "Compras", "COMPRA", f"{doc} · {prov[0] if prov else 'proveedor'} · doc. {documento_prov} · "
                f"{config.soles(total)}", id_usuario, fecha, id_tienda)
        return id_oc


def ajustar_stock(conn: sqlite3.Connection, id_variante: int, id_tienda: int, cantidad: int, motivo: str,
                  observacion: str = "", id_usuario: int | None = None, fecha: str | None = None) -> None:
    """Ajuste de inventario con motivo obligatorio (devolución, dañado, error, muestra, faltante)."""
    if motivo not in config.MOTIVOS_AJUSTE:
        raise ErrorNegocio("Seleccione un motivo de ajuste válido.")
    if cantidad == 0:
        raise ErrorNegocio("La cantidad del ajuste no puede ser cero.")
    with transaccion(conn):
        n = conn.execute("SELECT COUNT(*) FROM movimiento_inv WHERE tipo LIKE 'AJUSTE%'").fetchone()[0] + 1
        tipo = "AJUSTE_ENTRADA" if cantidad > 0 else "AJUSTE_SALIDA"
        mover_stock(conn, id_variante, id_tienda, cantidad, tipo, None, fecha or ahora(), f"AJ-{n:06d}",
                    f"{motivo}. {observacion}".strip(), id_usuario)
        sku = conn.execute("SELECT sku FROM variante WHERE id = ?", (id_variante,)).fetchone()[0]
        _evento(conn, "Inventario", "AJUSTE_STOCK", f"AJ-{n:06d} · {sku} · {cantidad:+d} · {motivo}", id_usuario,
                fecha, id_tienda)


def transferir_stock(conn: sqlite3.Connection, id_variante: int, id_origen: int, id_destino: int,
                     cantidad: int, id_usuario: int | None = None, fecha: str | None = None) -> None:
    """Transferencia entre locales (planta → ferias): una salida y una entrada en la misma transacción."""
    if cantidad <= 0 or id_origen == id_destino:
        raise ErrorNegocio("Transferencia inválida.")
    if linea_de_variante(conn, id_variante) == config.LINEA_INSUMOS:
        raise ErrorNegocio("Los insumos se quedan en la planta: no se transfieren a las tiendas.")
    with transaccion(conn):
        n = conn.execute("SELECT COUNT(*) FROM movimiento_inv WHERE tipo = 'TRANSFERENCIA_SALIDA'").fetchone()[0] + 1
        doc, f = f"TR-{n:06d}", fecha or ahora()
        mover_stock(conn, id_variante, id_origen, -cantidad, "TRANSFERENCIA_SALIDA", None, f, doc, "", id_usuario)
        mover_stock(conn, id_variante, id_destino, cantidad, "TRANSFERENCIA_ENTRADA", None, f, doc, "", id_usuario)
        sku = conn.execute("SELECT sku FROM variante WHERE id = ?", (id_variante,)).fetchone()[0]
        _evento(conn, "Inventario", "TRANSFERENCIA", f"{doc} · {cantidad} × {sku}", id_usuario, f, id_origen)


def consumo_receta(conn: sqlite3.Connection, id_variante: int, cantidad: int) -> tuple[float, str, dict[str, int]]:
    """
    Calcula qué insumos consume producir 'cantidad' piezas de la variante.
    Devuelve (kg producidos, línea, {sku_insumo: cantidad}).
        Ej.: 20 piezas de 1 kg de Queso Paria → 20 kg → 250 L de leche, 20 bolsas, 20 etiquetas,
             1 lote de cuajo, 2 kg de sal y 1 balón de gas.
    """
    v = conn.execute("SELECT presentacion FROM variante WHERE id = ?", (id_variante,)).fetchone()
    linea = linea_de_variante(conn, id_variante)
    if linea == config.LINEA_INSUMOS:
        raise ErrorNegocio("Solo se producen quesos (productos terminados), no insumos.")
    kg = round(cantidad * config.kg_por_unidad(v["presentacion"]), 3)
    consumo = {sku: config.cantidad_receta(por_kg, kg)
               for sku, (por_kg, lineas) in config.RECETA.items() if linea in lineas}
    for sku in config.INSUMOS_POR_PIEZA:
        consumo[sku] = int(cantidad)
    return kg, linea, consumo


def registrar_produccion(conn: sqlite3.Connection, id_variante: int, cantidad: int, fecha: str | None = None,
                         id_usuario: int | None = None) -> dict:
    """
    Ingreso de producción en la planta (equivale al botón «Ingreso de producción» del sistema VBA):
        1. Calcula el consumo de insumos con la receta (12.5 L de leche por kg, empaques, sal…).
        2. Descuenta cada insumo con CONSUMO_PRODUCCION (si falta leche, el CHECK de stock aborta todo).
        3. Suma las piezas de queso con INGRESO_PRODUCCION al costo estándar por kg (hoja 6.Costos).
        4. Guarda la orden de producción OP-000001…
    Todo en UNA transacción: o se registra la producción completa o no se registra nada.
    Reemplaza: el parte de producción en papel y el descuento manual de la leche en la hoja de almacén.
    """
    cantidad = int(cantidad)
    if cantidad <= 0:
        raise ErrorNegocio("La cantidad producida debe ser un entero positivo.")
    kg, linea, consumo = consumo_receta(conn, id_variante, cantidad)
    pres = conn.execute("SELECT presentacion FROM variante WHERE id = ?", (id_variante,)).fetchone()["presentacion"]
    costo_pieza = round(config.COSTO_KG[linea] * config.kg_por_unidad(pres), 4)
    fecha = fecha or ahora()
    planta = id_planta(conn)
    with transaccion(conn):
        n = conn.execute("SELECT COUNT(*) FROM orden_produccion").fetchone()[0] + 1
        doc = f"OP-{n:06d}"
        for sku, q in consumo.items():
            if q <= 0:
                continue
            ins = conn.execute("""SELECT v.id, COALESCE(s.cantidad, 0) AS stock FROM variante v
                                  LEFT JOIN stock s ON s.id_variante = v.id AND s.id_tienda = ?
                                  WHERE v.sku = ?""", (planta, sku)).fetchone()
            if not ins:
                raise ErrorNegocio(f"El insumo {sku} no está registrado en el catálogo.")
            if ins["stock"] < q:
                raise ErrorNegocio(f"Insumo insuficiente: {sku} requiere {q:,} y hay {ins['stock']:,}. "
                                   "No se registró la producción.")
            mover_stock(conn, ins["id"], planta, -q, "CONSUMO_PRODUCCION", None, fecha, doc,
                        f"Producción de {cantidad} piezas ({kg:g} kg)", id_usuario)
        mover_stock(conn, id_variante, planta, cantidad, "INGRESO_PRODUCCION", costo_pieza, fecha, doc,
                    f"Ingreso de queso madurado ({kg:g} kg)", id_usuario)
        conn.execute("""INSERT INTO orden_produccion (fecha, id_tienda, id_variante, cantidad, kg, litros_leche,
                        costo_unit, documento, id_usuario) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (fecha, planta, id_variante, cantidad, kg, consumo.get("INS-LECHE", 0), costo_pieza, doc,
                      id_usuario))
        sku = conn.execute("SELECT sku FROM variante WHERE id = ?", (id_variante,)).fetchone()[0]
        _evento(conn, "Producción", "PRODUCCION", f"{doc} · {cantidad} × {sku} · {kg:g} kg · "
                f"{consumo.get('INS-LECHE', 0):,} L de leche", id_usuario, fecha, planta)
    return {"documento": doc, "kg": kg, "consumo": consumo, "costo_unit": costo_pieza}


def descuento_mayorista(conn: sqlite3.Connection, id_variante: int, cantidad: int,
                        precio_unit: float | None = None) -> float:
    """
    Descuento que convierte el precio de lista (venta directa) en precio mayorista:
        Línea base: S/ 67.50 → S/ 47.25 por kg (30 %) · Línea azul: S/ 85.00 → S/ 65.00 por kg (23.5 %).
    """
    v = conn.execute("SELECT precio_venta FROM variante WHERE id = ?", (id_variante,)).fetchone()
    linea = linea_de_variante(conn, id_variante)
    tasa = config.DESCUENTO_MAYORISTA.get(linea, 0.0)
    return round((precio_unit or v["precio_venta"]) * int(cantidad) * tasa, 2)


def buscar_productos(conn: sqlite3.Connection, texto: str, id_tienda: int) -> list[sqlite3.Row]:
    """Quesos que coinciden con el texto (nombre, código o SKU), con stock total en la tienda (sin insumos)."""
    t = f"%{texto.strip()}%"
    return conn.execute("""
        SELECT p.id, p.codigo, p.nombre, c.nombre AS categoria, MIN(v.precio_venta) AS precio,
               COALESCE(SUM(s.cantidad), 0) AS stock
        FROM producto p JOIN categoria c ON c.id = p.id_categoria
        JOIN variante v ON v.id_producto = p.id AND v.activo = 1
        LEFT JOIN stock s ON s.id_variante = v.id AND s.id_tienda = ?
        WHERE p.activo = 1 AND c.linea <> 'Insumos'
          AND (p.nombre LIKE ? OR p.codigo LIKE ? OR v.sku LIKE ? OR c.nombre LIKE ?)
        GROUP BY p.id, c.nombre ORDER BY p.nombre""", (id_tienda, t, t, t, t)).fetchall()


def variantes_de_producto(conn: sqlite3.Connection, id_producto: int, id_tienda: int) -> list[sqlite3.Row]:
    """Variantes (presentación × variedad) de un queso con su stock en la tienda (para los combos del POS)."""
    return conn.execute("""
        SELECT v.id, v.sku, v.presentacion, v.variedad, v.precio_venta, v.costo_promedio,
               COALESCE(s.cantidad, 0) AS stock
        FROM variante v LEFT JOIN stock s ON s.id_variante = v.id AND s.id_tienda = ?
        WHERE v.id_producto = ? AND v.activo = 1
        ORDER BY v.presentacion, v.variedad""", (id_tienda, id_producto)).fetchall()


def variante_por_sku(conn: sqlite3.Connection, sku: str) -> sqlite3.Row | None:
    """Busca una variante por su SKU (sin distinguir mayúsculas)."""
    return conn.execute("""SELECT v.*, p.nombre AS producto FROM variante v JOIN producto p ON p.id = v.id_producto
                           WHERE v.sku = ?""", (sku.strip().upper(),)).fetchone()


# ===========================================================================
# 3. CLIENTES
# ===========================================================================
def obtener_o_crear_cliente(conn: sqlite3.Connection, nro_doc: str, nombre: str = "",
                            telefono: str = "", email: str = "", segmento: str | None = None,
                            ciudad: str | None = None, canal: str | None = None) -> int:
    """
    Devuelve el id del cliente por DNI/RUC; si no existe y los datos son válidos, lo crea.
    Si existe y el cajero corrigió el nombre, el teléfono u otro dato preseleccionado, se ACTUALIZA la ficha:
    así la próxima vez el autocompletado ya trae el dato correcto (sin volver a escribirlo).
    """
    nro_doc = (nro_doc or "").strip()
    if not nro_doc:
        return conn.execute("SELECT id FROM cliente WHERE tipo_doc = '-'").fetchone()["id"]
    fila = conn.execute("SELECT * FROM cliente WHERE nro_doc = ?", (nro_doc,)).fetchone()
    if fila:
        cambios = {}
        for campo, valor in (("nombre", (nombre or "").strip().upper()), ("telefono", (telefono or "").strip()),
                             ("email", (email or "").strip()), ("segmento", segmento), ("ciudad", ciudad),
                             ("canal", canal)):
            if valor and valor != (fila[campo] or ""):
                cambios[campo] = valor
        if cambios:
            if "canal" in cambios and cambios["canal"] not in config.CANALES:
                raise ErrorNegocio("Canal inválido: elija Venta directa o Mayorista.")
            with transaccion(conn):
                conn.execute(f"UPDATE cliente SET {', '.join(f'{k} = ?' for k in cambios)} WHERE id = ?",
                             (*cambios.values(), fila["id"]))
                registrar_auditoria(conn, "cliente", "UPDATE", fila["id"],
                                    {k: fila[k] for k in cambios}, cambios)
        return fila["id"]
    if validar_dni(nro_doc):
        tipo = "DNI"
    elif validar_ruc(nro_doc):
        tipo = "RUC"
    else:
        raise ErrorNegocio(f"Documento inválido: {nro_doc}. DNI = 8 dígitos; RUC = 11 dígitos con dígito verificador.")
    if not nombre.strip():
        raise ErrorNegocio("Ingrese el nombre o razón social del cliente nuevo.")
    segmento = segmento or ("Consumidor final" if tipo == "DNI" else "Tiendas de especialidad")
    cur = conn.execute("INSERT INTO cliente (tipo_doc, nro_doc, nombre, telefono, email, fecha_registro, segmento, "
                       "ciudad, canal) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (tipo, nro_doc, nombre.strip().upper(), telefono, email, ahora()[:10], segmento,
                        ciudad or "Puno", canal or "Venta directa"))
    return cur.lastrowid


def buscar_clientes(conn: sqlite3.Connection, texto: str, limite: int = 8) -> list[dict]:
    """
    Autocompletado del POS: clientes cuyo DNI/RUC o nombre contiene lo escrito, los más frecuentes primero.
    Con 2 caracteres ya sugiere; cada sugerencia trae lo necesario para preseleccionar la venta.
    """
    t = (texto or "").strip()
    if len(t) < 2:
        return []
    filas = conn.execute("""
        SELECT c.*, COUNT(v.id) AS compras, MAX(v.fecha) AS ultima
        FROM cliente c LEFT JOIN venta v ON v.id_cliente = c.id AND v.estado = 'EMITIDA'
        WHERE c.tipo_doc <> '-' AND (c.nro_doc LIKE ? OR c.nombre LIKE ?)
        GROUP BY c.id ORDER BY (c.nro_doc LIKE ?) DESC, compras DESC, c.nombre LIMIT ?""",
                         (f"{t}%", f"%{t.upper()}%", f"{t}%", limite)).fetchall()
    return [dict(f) for f in filas]


def historial_cliente(conn: sqlite3.Connection, id_cliente: int) -> dict:
    """Resumen para la preselección: compras, monto, última compra y su detalle (para «repetir pedido»)."""
    r = conn.execute("""SELECT COUNT(*) AS compras, COALESCE(SUM(total), 0) AS monto, MAX(fecha) AS ultima
                        FROM venta WHERE id_cliente = ? AND estado = 'EMITIDA'""", (id_cliente,)).fetchone()
    ultima = conn.execute("SELECT id, fecha, total FROM venta WHERE id_cliente = ? AND estado = 'EMITIDA' "
                          "ORDER BY fecha DESC, id DESC LIMIT 1", (id_cliente,)).fetchone()
    items = []
    if ultima:
        items = [dict(x) for x in conn.execute("""
            SELECT d.id_variante, v.sku, p.nombre, v.presentacion, v.variedad, d.cantidad, d.precio_unit, d.descuento
            FROM venta_detalle d JOIN variante v ON v.id = d.id_variante JOIN producto p ON p.id = v.id_producto
            WHERE d.id_venta = ?""", (ultima["id"],))]
    return {"compras": r["compras"], "monto": round(r["monto"], 2), "ultima": r["ultima"],
            "ultima_total": ultima["total"] if ultima else 0.0, "ultimo_pedido": items}


# ===========================================================================
# 4. CAJA Y TURNOS
# ===========================================================================
def turno_abierto(conn: sqlite3.Connection, id_tienda: int, id_usuario: int | None = None,
                  id_caja: int | None = None) -> sqlite3.Row | None:
    """
    Turno abierto del local. Con id_caja: el de esa caja. Con id_usuario: el que tiene a esa persona como
    responsable. Sin filtros: el primero abierto del local (para avisos generales: «caja abierta / cerrada»).
    """
    if id_caja:
        return conn.execute("SELECT * FROM turno_caja WHERE id_caja = ? AND estado = 'ABIERTO'", (id_caja,)).fetchone()
    if id_usuario:
        return conn.execute("SELECT * FROM turno_caja WHERE id_tienda = ? AND id_usuario = ? AND estado = 'ABIERTO'",
                            (id_tienda, id_usuario)).fetchone()
    return conn.execute("SELECT * FROM turno_caja WHERE id_tienda = ? AND estado = 'ABIERTO' ORDER BY id",
                        (id_tienda,)).fetchone()


def _rol(conn: sqlite3.Connection, id_usuario: int | None) -> str:
    f = conn.execute("SELECT r.nombre FROM usuario u JOIN rol r ON r.id = u.id_rol WHERE u.id = ?",
                     (id_usuario,)).fetchone() if id_usuario else None
    return f[0] if f else ""


def turno_para_cobrar(conn: sqlite3.Connection, id_tienda: int, id_usuario: int) -> sqlite3.Row | None:
    """
    Caja en la que cobra esta persona: la que tiene a su nombre. Un supervisor (gerente, administrador o
    encargado) sin caja propia puede cobrar en la del local solo si hay UNA abierta (no hay duda de cuál es).
    Un cajero sin caja propia no cobra: así cada venta queda en la caja de quien la cobró.
    """
    propio = turno_abierto(conn, id_tienda, id_usuario=id_usuario)
    if propio:
        return propio
    if _rol(conn, id_usuario) in config.ROLES_SUPERVISAN_CAJA:
        abiertos = conn.execute("SELECT * FROM turno_caja WHERE id_tienda = ? AND estado = 'ABIERTO'",
                                (id_tienda,)).fetchall()
        if len(abiertos) == 1:
            return abiertos[0]
    return None


def nombre_caja(conn: sqlite3.Connection, id_caja: int | None) -> str:
    f = conn.execute("SELECT nombre FROM caja WHERE id = ?", (id_caja,)).fetchone() if id_caja else None
    return f[0] if f else "Caja"


def cajas(conn: sqlite3.Connection, id_tienda: int | None = None) -> list[dict]:
    """Cajas de un local (o de todos) con su estado: abierta/cerrada, responsable, quién la abrió y saldo."""
    filas = conn.execute(f"""
        SELECT c.id, c.nombre, c.id_tienda, ti.nombre AS local, t.id AS id_turno, t.fecha_apertura,
               t.monto_apertura, t.id_usuario AS id_responsable, ur.nombre AS responsable, ur.username AS usuario,
               ua.nombre AS abierto_por
        FROM caja c JOIN tienda ti ON ti.id = c.id_tienda
        LEFT JOIN turno_caja t ON t.id_caja = c.id AND t.estado = 'ABIERTO'
        LEFT JOIN usuario ur ON ur.id = t.id_usuario LEFT JOIN usuario ua ON ua.id = t.id_abierto_por
        WHERE c.activa = 1 {'AND c.id_tienda = ?' if id_tienda else ''} ORDER BY c.id_tienda, c.id""",
        (id_tienda,) if id_tienda else ()).fetchall()
    turnos = [f["id_turno"] for f in filas if f["id_turno"] is not None]
    movs: dict[int, list] = {t: [] for t in turnos}
    n_ventas: dict[int, int] = {}
    if turnos:                                   # todas las cajas abiertas en 2 consultas (antes 2 por caja)
        marcas = ",".join("?" * len(turnos))
        for f in conn.execute(f"SELECT id_turno, tipo, forma_pago, SUM(monto) AS m FROM movimiento_caja "
                              f"WHERE id_turno IN ({marcas}) GROUP BY id_turno, tipo, forma_pago", turnos):
            movs[f["id_turno"]].append(f)
        n_ventas = {f[0]: f[1] for f in conn.execute(
            f"SELECT id_turno, COUNT(*) FROM venta WHERE id_turno IN ({marcas}) AND estado = 'EMITIDA' "
            f"GROUP BY id_turno", turnos)}
    res = []
    for f in filas:
        d = dict(f)
        d["abierta"] = d["id_turno"] is not None
        if d["abierta"]:
            r = _resumen_de_movimientos(movs[d["id_turno"]])
            d["efectivo_teorico"], d["total_ventas"] = r["efectivo_teorico"], r["total_ventas"]
            d["n_ventas"] = n_ventas.get(d["id_turno"], 0)
        res.append(d)
    return res


def responsables_posibles(conn: sqlite3.Connection, id_tienda: int) -> list[dict]:
    """Personas activas a las que se les puede abrir una caja en el local (y si ya tienen una abierta)."""
    marcas = ",".join("?" * len(config.ROLES_RESPONSABLE_CAJA))
    filas = conn.execute(f"""
        SELECT u.id, u.nombre, u.username, r.nombre AS rol,
               (SELECT c.nombre FROM turno_caja t JOIN caja c ON c.id = t.id_caja
                 WHERE t.id_usuario = u.id AND t.estado = 'ABIERTO') AS caja_abierta
        FROM usuario u JOIN rol r ON r.id = u.id_rol
        WHERE u.activo = 1 AND u.solo_lectura = 0 AND r.nombre IN ({marcas})
          AND (u.id_tienda = ? OR r.nombre IN ('GERENTE','ADMINISTRADOR'))
        ORDER BY CASE r.nombre WHEN 'CAJERO' THEN 0 WHEN 'VENDEDOR' THEN 1 WHEN 'ENCARGADO' THEN 2 ELSE 3 END, u.nombre""",
        (*config.ROLES_RESPONSABLE_CAJA, id_tienda)).fetchall()
    return [dict(f) for f in filas]


def abrir_turno(conn: sqlite3.Connection, id_tienda: int, id_usuario: int, monto_apertura: float,
                fecha: str | None = None, id_caja: int | None = None, abierto_por: int | None = None,
                tecnico: bool = False) -> int:
    """
    Abre una caja del local a nombre de un cajero RESPONSABLE (id_usuario). id_caja: qué caja (por defecto la
    primera libre). abierto_por: quién la abre (por defecto la persona en sesión). Solo un supervisor puede
    abrir una caja a nombre de otra persona. Sin caja abierta, el POS está bloqueado.
    """
    if monto_apertura is None or monto_apertura < 0:
        raise ErrorNegocio("El fondo de apertura no puede ser negativo.")
    s = bitacora.sesion(conn)
    abierto_por = abierto_por or (s["id_usuario"] if s else None) or id_usuario
    if abierto_por != id_usuario and _rol(conn, abierto_por) not in config.ROLES_SUPERVISAN_CAJA:
        raise ErrorNegocio("Solo el gerente o el encargado pueden abrir una caja a nombre de otra persona.")
    resp = conn.execute("""SELECT u.nombre, u.activo, u.solo_lectura, r.nombre AS rol FROM usuario u
                           JOIN rol r ON r.id = u.id_rol WHERE u.id = ?""", (id_usuario,)).fetchone()
    if not resp or not resp["activo"] or resp["solo_lectura"] or resp["rol"] not in config.ROLES_RESPONSABLE_CAJA:
        raise ErrorNegocio("La persona elegida no puede ser responsable de una caja.")
    ya = conn.execute("""SELECT c.nombre FROM turno_caja t JOIN caja c ON c.id = t.id_caja
                         WHERE t.id_usuario = ? AND t.estado = 'ABIERTO'""", (id_usuario,)).fetchone()
    if ya and not tecnico:      # tecnico: turno de importación que se cierra en el mismo proceso
        raise ErrorNegocio(f"{resp['nombre']} ya es responsable de «{ya[0]}»: ciérrela antes de abrirle otra.")
    if id_caja:
        c = conn.execute("SELECT id_tienda, nombre, activa FROM caja WHERE id = ?", (id_caja,)).fetchone()
        if not c or c["id_tienda"] != id_tienda or not c["activa"]:
            raise ErrorNegocio("La caja no pertenece a este local.")
        if turno_abierto(conn, id_tienda, id_caja=id_caja):
            raise ErrorNegocio(f"«{c['nombre']}» ya está abierta.")
    else:
        libre = conn.execute("""SELECT id FROM caja c WHERE c.id_tienda = ? AND c.activa = 1 AND NOT EXISTS
                                (SELECT 1 FROM turno_caja t WHERE t.id_caja = c.id AND t.estado = 'ABIERTO')
                                ORDER BY id""", (id_tienda,)).fetchone()
        if not libre:
            raise ErrorNegocio("Todas las cajas de este local están abiertas.")
        id_caja = libre[0]
    fecha = fecha or ahora()
    caja_txt = nombre_caja(conn, id_caja)
    with transaccion(conn):
        cur = conn.execute("""INSERT INTO turno_caja (id_tienda, id_usuario, id_caja, id_abierto_por, fecha_apertura,
                              monto_apertura) VALUES (?, ?, ?, ?, ?, ?)""",
                           (id_tienda, id_usuario, id_caja, abierto_por, fecha, monto_apertura))
        conn.execute("INSERT INTO movimiento_caja (id_turno, fecha, tipo, concepto, monto, id_usuario) "
                     "VALUES (?, ?, 'APERTURA', 'Fondo de caja', ?, ?)", (cur.lastrowid, fecha, monto_apertura,
                                                                           abierto_por))
        quien = "" if abierto_por == id_usuario else f" · abierta por {_nombre_usuario(conn, abierto_por)}"
        _evento(conn, "Caja", "APERTURA_CAJA", f"{caja_txt} · turno {cur.lastrowid} · responsable "
                f"{resp['nombre']}{quien} · fondo {config.soles(monto_apertura)}", abierto_por, fecha, id_tienda)
        return cur.lastrowid


def _nombre_usuario(conn: sqlite3.Connection, id_usuario: int | None) -> str:
    f = conn.execute("SELECT nombre FROM usuario WHERE id = ?", (id_usuario,)).fetchone() if id_usuario else None
    return f[0] if f else "—"


def puede_operar_turno(conn: sqlite3.Connection, id_turno: int, id_usuario: int | None) -> bool:
    """El responsable opera su caja; un supervisor puede operar cualquiera del local."""
    t = conn.execute("SELECT id_usuario FROM turno_caja WHERE id = ?", (id_turno,)).fetchone()
    return bool(t) and (id_usuario is None or t["id_usuario"] == id_usuario
                        or _rol(conn, id_usuario) in config.ROLES_SUPERVISAN_CAJA)


def registrar_egreso(conn: sqlite3.Connection, id_turno: int, concepto: str, monto: float,
                     fecha: str | None = None, id_usuario: int | None = None) -> None:
    """Registra un egreso de efectivo (movilidad, útiles, etc.) en el turno abierto."""
    if monto <= 0:
        raise ErrorNegocio("El egreso debe ser mayor que cero.")
    if not (concepto or "").strip():
        raise ErrorNegocio("Indique el concepto del egreso.")
    t = conn.execute("SELECT estado, id_tienda, id_usuario FROM turno_caja WHERE id = ?", (id_turno,)).fetchone()
    if not t or t["estado"] != "ABIERTO":
        raise ErrorNegocio("El turno no está abierto.")
    quien = _quien(conn, id_usuario, t["id_usuario"])
    if not puede_operar_turno(conn, id_turno, quien):
        raise ErrorNegocio("Solo el responsable de la caja o un supervisor pueden registrar egresos en ella.")
    efectivo = resumen_turno(conn, id_turno)["efectivo_teorico"]
    if monto > efectivo + 0.001:
        raise ErrorNegocio(f"No hay suficiente efectivo en la caja ({config.soles(efectivo)}).")
    with transaccion(conn):
        conn.execute("INSERT INTO movimiento_caja (id_turno, fecha, tipo, concepto, monto, id_usuario) "
                     "VALUES (?, ?, 'EGRESO', ?, ?, ?)", (id_turno, fecha or ahora(), concepto.strip(), monto, quien))
        _evento(conn, "Caja", "EGRESO_CAJA", f"{nombre_caja(conn, _caja_de(conn, id_turno))} · turno {id_turno} · "
                f"{concepto.strip()} · {config.soles(monto)}", quien, fecha, t["id_tienda"])


def _caja_de(conn: sqlite3.Connection, id_turno: int) -> int | None:
    f = conn.execute("SELECT id_caja FROM turno_caja WHERE id = ?", (id_turno,)).fetchone()
    return f[0] if f else None


def resumen_turno(conn: sqlite3.Connection, id_turno: int) -> dict:
    """Saldo teórico del turno: apertura + ingresos (por medio de pago) − egresos."""
    filas = conn.execute("SELECT tipo, forma_pago, SUM(monto) AS m FROM movimiento_caja WHERE id_turno = ? "
                         "GROUP BY tipo, forma_pago", (id_turno,)).fetchall()
    return _resumen_de_movimientos(filas)


def _resumen_de_movimientos(filas) -> dict:
    r = {"apertura": 0.0, **{f"ingreso_{m}": 0.0 for m in config.MEDIOS_PAGO},
         **{f"egreso_{m}": 0.0 for m in config.MEDIOS_PAGO}}
    for f in filas:
        if f["tipo"] == "APERTURA":
            r["apertura"] += f["m"]
        elif f["tipo"] == "INGRESO":
            r[f"ingreso_{f['forma_pago']}"] += f["m"]
        elif f["tipo"] == "EGRESO":
            r[f"egreso_{f['forma_pago']}"] += f["m"]
    r = {k: round(v, 2) for k, v in r.items()}
    r["egresos"] = r["egreso_EFECTIVO"]          # solo los egresos en efectivo salen del cajón
    r["efectivo_teorico"] = round(r["apertura"] + r["ingreso_EFECTIVO"] - r["egreso_EFECTIVO"], 2)
    r["total_ventas"] = round(sum(r[f"ingreso_{m}"] - r[f"egreso_{m}"] for m in config.MEDIOS_PAGO), 2)
    return r


def cerrar_turno(conn: sqlite3.Connection, id_turno: int, conteo: dict[float, int], justificacion: str = "",
                 fecha: str | None = None, id_usuario: int | None = None) -> dict:
    """
    Cierre con arqueo físico: el cajero cuenta billetes y monedas por denominación.
    Si hay diferencia (sobrante o faltante), la justificación es obligatoria.
    Reemplaza: la hoja de arqueo que se llena a mano al final del día.
    """
    turno = conn.execute("SELECT * FROM turno_caja WHERE id = ?", (id_turno,)).fetchone()
    if not turno or turno["estado"] != "ABIERTO":
        raise ErrorNegocio("El turno no está abierto.")
    res = resumen_turno(conn, id_turno)
    contado = round(sum(float(d) * int(q) for d, q in conteo.items()), 2)
    diferencia = round(contado - res["efectivo_teorico"], 2)
    # La moneda más pequeña en circulación es S/ 0.10: diferencias menores son redondeo, no faltantes.
    if 0 < abs(diferencia) < 0.10 and not justificacion.strip():
        justificacion = "Redondeo de céntimos (moneda mínima S/ 0.10)"
    if abs(diferencia) >= 0.01 and not justificacion.strip():
        raise ErrorNegocio(f"Diferencia de {config.soles(diferencia)}: ingrese una justificación.")
    fecha = fecha or ahora()
    quien = _quien(conn, id_usuario, turno["id_usuario"])
    if not puede_operar_turno(conn, id_turno, quien):
        raise ErrorNegocio("Solo el responsable de la caja o un supervisor pueden cerrarla.")
    with transaccion(conn):
        for d, q in conteo.items():
            if int(q) > 0:
                conn.execute("INSERT INTO arqueo_detalle (id_turno, denominacion, cantidad, subtotal) VALUES (?, ?, ?, ?)",
                             (id_turno, float(d), int(q), round(float(d) * int(q), 2)))
        conn.execute("INSERT INTO movimiento_caja (id_turno, fecha, tipo, concepto, monto, id_usuario) "
                     "VALUES (?, ?, 'CIERRE', 'Efectivo contado al cierre', ?, ?)", (id_turno, fecha, contado, quien))
        conn.execute("""UPDATE turno_caja SET fecha_cierre = ?, efectivo_teorico = ?, efectivo_contado = ?,
                        diferencia = ?, justificacion = ?, estado = 'CERRADO', id_cerrado_por = ? WHERE id = ?""",
                     (fecha, res["efectivo_teorico"], contado, diferencia, justificacion.strip(), quien, id_turno))
        estado = "cuadra" if abs(diferencia) < 0.01 else ("sobrante" if diferencia > 0 else "faltante")
        resp = "" if quien == turno["id_usuario"] else f" · responsable {_nombre_usuario(conn, turno['id_usuario'])}"
        _evento(conn, "Caja", "CIERRE_CAJA", f"{nombre_caja(conn, turno['id_caja'])} · turno {id_turno}{resp} · teórico {config.soles(res['efectivo_teorico'])} · "
                f"contado {config.soles(contado)} · {estado} {config.soles(diferencia)}"
                + (f" · {justificacion.strip()}" if justificacion.strip() else ""),
                quien, fecha, turno["id_tienda"])
    res.update(efectivo_contado=contado, diferencia=diferencia)
    return res


def desglosar_efectivo(monto: float) -> dict[float, int]:
    """Descompone un monto en billetes y monedas (algoritmo voraz). Útil para pruebas y datos semilla."""
    restante = round(monto, 2)
    conteo: dict[float, int] = {}
    for d in config.DENOMINACIONES:
        q = int(round(restante, 2) // d)
        if q > 0:
            conteo[d] = q
            restante = round(restante - q * d, 2)
    return conteo


# ===========================================================================
# 5. SUNAT (SIMULADOR)
# ===========================================================================
@dataclass
class RespuestaSunat:
    estado: str
    codigo: str
    mensaje: str


class SunatSimulador:
    """
    SIMPLIFICACIÓN DIDÁCTICA: simula la respuesta de SUNAT/OSE. En producción el comprobante
    se envía en XML UBL 2.1 firmado digitalmente a través de un PSE/OSE homologado y se
    recibe un CDR (constancia de recepción). Aquí solo se aplican validaciones de forma.
    """

    def enviar(self, comp: dict) -> RespuestaSunat:
        if not config.SUNAT_DISPONIBLE:
            return RespuestaSunat("PENDIENTE", "SIM-503", "Servicio no disponible: se reintentará el envío")
        nombre = f"{comp['serie']}-{comp['numero']}"
        if comp["tipo"] == "FACTURA" and not validar_ruc(comp["doc_receptor"]):
            return RespuestaSunat("RECHAZADO", "SIM-R01", "La factura requiere RUC válido del adquirente")
        if comp["tipo"] == "BOLETA" and comp["total"] > config.LIMITE_BOLETA_SIN_DNI and comp["tipo_doc_receptor"] == "0":
            return RespuestaSunat("RECHAZADO", "SIM-R02", "Boleta mayor a S/ 700 sin documento del adquirente")
        tipo_txt = {"BOLETA": "Boleta", "FACTURA": "Factura", "NOTA_CREDITO": "Nota de crédito"}[comp["tipo"]]
        return RespuestaSunat("ACEPTADO", "0", f"La {tipo_txt} número {nombre} ha sido aceptada (simulación)")


SUNAT = SunatSimulador()


def _siguiente_numero(conn: sqlite3.Connection, serie: str) -> int:
    conn.execute("UPDATE serie_correlativo SET ultimo_numero = ultimo_numero + 1 WHERE serie = ?", (serie,))
    return conn.execute("SELECT ultimo_numero FROM serie_correlativo WHERE serie = ?", (serie,)).fetchone()[0]


def _serie(conn: sqlite3.Connection, id_tienda: int, tipo: str, ref_tipo: str | None = None) -> str:
    codigo = conn.execute("SELECT codigo FROM tienda WHERE id = ?", (id_tienda,)).fetchone()["codigo"]
    for c, _n, _d, sb, sf, snb, snf in config.TIENDAS:
        if c == codigo:
            if tipo == "BOLETA":
                return sb
            if tipo == "FACTURA":
                return sf
            return snb if ref_tipo == "BOLETA" else snf
    raise ErrorNegocio("Tienda sin series configuradas.")


def reenviar_pendientes(conn: sqlite3.Connection) -> int:
    """Reenvía al simulador los comprobantes PENDIENTES o RECHAZADOS. Devuelve cuántos se aceptaron."""
    aceptados = 0
    filas = conn.execute("SELECT * FROM comprobante WHERE estado_sunat IN ('PENDIENTE','RECHAZADO')").fetchall()
    with transaccion(conn):
        for c in filas:
            r = SUNAT.enviar(dict(c))
            conn.execute("UPDATE comprobante SET estado_sunat = ?, codigo_respuesta = ?, mensaje_sunat = ? WHERE id = ?",
                         (r.estado, r.codigo, r.mensaje, c["id"]))
            aceptados += r.estado == "ACEPTADO"
    return aceptados


# ===========================================================================
# 6. COMISIONES
# ===========================================================================
def recalcular_comision(conn: sqlite3.Connection, id_empleado: int, periodo: str) -> dict:
    """
    Comisión del periodo (YYYY-MM) según la regla vigente del documento de especificación:
        comisión = 3 % × ventas netas (sin IGV)  +  1 % × ventas netas si se supera la meta.
    Se recalcula completa cada vez (no se acumula), así una anulación la corrige sola.
    """
    regla = conn.execute("SELECT * FROM regla_comision WHERE activa = 1 ORDER BY vigente_desde DESC LIMIT 1").fetchone()
    meta = conn.execute("SELECT meta_mensual FROM empleado WHERE id = ?", (id_empleado,)).fetchone()["meta_mensual"]
    netas = conn.execute("""SELECT COALESCE(SUM(subtotal), 0) FROM venta
                            WHERE id_vendedor = ? AND substr(fecha, 1, 7) = ? AND estado = 'EMITIDA'""",
                         (id_empleado, periodo)).fetchone()[0]
    base = round(netas * regla["porcentaje"], 2)
    bono = round(netas * regla["bono_porcentaje"], 2) if meta and netas > meta else 0.0
    conn.execute("""INSERT INTO comision_calc (id_empleado, periodo, ventas_netas, meta, comision_base, bono, total_comision)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id_empleado, periodo) DO UPDATE SET ventas_netas = excluded.ventas_netas,
                        meta = excluded.meta, comision_base = excluded.comision_base,
                        bono = excluded.bono, total_comision = excluded.total_comision""",
                 (id_empleado, periodo, round(netas, 2), meta, base, bono, round(base + bono, 2)))
    return {"ventas_netas": round(netas, 2), "comision_base": base, "bono": bono, "total": round(base + bono, 2)}


# ===========================================================================
# 7. LA REGLA DE ORO: REGISTRAR UNA VENTA
# ===========================================================================
def registrar_venta(conn: sqlite3.Connection, *, id_tienda: int, id_usuario: int, id_vendedor: int,
                    items: list[dict], pagos: dict[str, float], tipo_comprobante: str = "BOLETA",
                    id_cliente: int | None = None, fecha: str | None = None, origen: str = "POS",
                    autorizado_supervisor: bool = False, id_turno: int | None = None) -> dict:
    """
    Registra una venta completa en UNA transacción atómica.

    items : [{"id_variante": 12, "cantidad": 2, "descuento": 0.0, "precio_unit": opcional}, ...]
            (precio_unit incluye IGV; si se omite se usa el precio de lista)
    pagos : {"EFECTIVO": 100.0, "YAPE_PLIN": 58.0}   ← pago mixto permitido

    Pasos (si cualquiera falla → ROLLBACK, no queda nada a medias):
        1. Verificar turno de caja abierto            → si no, el POS está bloqueado
        2. Validar ítems, stock, descuentos, cliente y pagos
        3. Insertar venta y venta_detalle (con costo para el margen)
        4. Descontar stock y escribir el kardex (SALIDA_VENTA)
        5. Registrar pagos e ingresos en caja (vuelto solo sobre efectivo)
        6. Emitir comprobante con serie-correlativo, base imponible e IGV; enviarlo al simulador SUNAT
        7. Recalcular la comisión del vendedor en el periodo
    Devuelve un diccionario con id_venta, comprobante, total, vuelto y comisión.
    """
    fecha = fecha or ahora()
    tipo_comprobante = tipo_comprobante.upper()
    if tipo_comprobante not in ("BOLETA", "FACTURA"):
        raise ErrorNegocio("Tipo de comprobante inválido.")
    if not items:
        raise ErrorNegocio("El carrito está vacío.")

    with transaccion(conn):
        # ---- 1. Turno de caja ------------------------------------------------
        if id_turno:
            turno = conn.execute("SELECT * FROM turno_caja WHERE id = ? AND estado = 'ABIERTO' AND id_tienda = ?",
                                 (id_turno, id_tienda)).fetchone()
        else:
            turno = turno_para_cobrar(conn, id_tienda, id_usuario)
        if not turno:
            raise ErrorNegocio("Caja cerrada: no tiene una caja abierta a su nombre. Abra una caja (o pida al "
                               "encargado que se la abra) antes de cobrar.")

        # ---- 2. Validaciones ---------------------------------------------------
        cliente = conn.execute("SELECT * FROM cliente WHERE id = ?",
                               (id_cliente,)).fetchone() if id_cliente else \
            conn.execute("SELECT * FROM cliente WHERE tipo_doc = '-'").fetchone()
        if tipo_comprobante == "FACTURA" and not (cliente["tipo_doc"] == "RUC" and validar_ruc(cliente["nro_doc"])):
            raise ErrorNegocio("No se puede emitir factura sin RUC válido del cliente.")
        if not conn.execute("SELECT 1 FROM empleado WHERE id = ?", (id_vendedor,)).fetchone():
            raise ErrorNegocio("Seleccione el vendedor que atendió la venta.")

        lineas = []
        for it in items:
            v = conn.execute("""SELECT v.*, COALESCE(s.cantidad, 0) AS stock FROM variante v
                                LEFT JOIN stock s ON s.id_variante = v.id AND s.id_tienda = ?
                                WHERE v.id = ? AND v.activo = 1""", (id_tienda, it["id_variante"])).fetchone()
            if not v:
                raise ErrorNegocio("Producto inexistente o inactivo en el catálogo.")
            if linea_de_variante(conn, v["id"]) == config.LINEA_INSUMOS:
                raise ErrorNegocio(f"{v['sku']} es un insumo de planta: no se vende en el POS.")
            cantidad = int(it["cantidad"])
            if cantidad <= 0:
                raise ErrorNegocio(f"Cantidad inválida para {v['sku']}.")
            if v["stock"] < cantidad:
                raise ErrorNegocio(f"Stock insuficiente para {v['sku']}: disponible {v['stock']}.")
            precio = round(float(it.get("precio_unit") or v["precio_venta"]), 2)
            bruto = round(precio * cantidad, 2)
            descuento = round(float(it.get("descuento", 0) or 0), 2)
            if descuento < 0 or descuento > bruto:
                raise ErrorNegocio(f"Descuento inválido para {v['sku']}.")
            # tolerancia de medio céntimo por redondeo: el precio mayorista (30 %) no pide clave
            if bruto and descuento - bruto * config.DESCUENTO_MAX_SIN_SUPERVISOR > 0.005 and not autorizado_supervisor:
                raise ErrorNegocio("Descuento mayor a 30 %: requiere autorización del supervisor.")
            importe = round(bruto - descuento, 2)
            valor, igv = calcular_igv(importe)
            lineas.append(dict(v=v, cantidad=cantidad, precio=precio, descuento=descuento,
                               importe=importe, valor=valor, igv=igv))

        total = round(sum(l["importe"] for l in lineas), 2)
        subtotal = round(sum(l["valor"] for l in lineas), 2)
        igv_total = round(total - subtotal, 2)
        descuento_total = round(sum(l["descuento"] for l in lineas), 2)
        costo_total = round(sum(l["cantidad"] * l["v"]["costo_promedio"] for l in lineas), 2)

        if (tipo_comprobante == "BOLETA" and total > config.LIMITE_BOLETA_SIN_DNI
                and cliente["tipo_doc"] == "-"):
            raise ErrorNegocio("Boleta mayor a S/ 700: identifique al cliente con su DNI.")

        pagos = {k: round(float(m), 2) for k, m in pagos.items() if m and float(m) > 0}
        if any(k not in config.MEDIOS_PAGO for k in pagos):
            raise ErrorNegocio("Medio de pago no reconocido.")
        pagado = round(sum(pagos.values()), 2)
        if pagado + 0.001 < total:
            raise ErrorNegocio(f"Falta {config.soles(total - pagado)} para cubrir el total.")
        no_efectivo = round(pagado - pagos.get("EFECTIVO", 0), 2)
        if no_efectivo - total > 0.001:
            raise ErrorNegocio("Tarjeta, Yape/Plin o transferencia no pueden exceder el total (no dan vuelto).")
        vuelto = round(pagado - total, 2)
        if vuelto > 0:
            pagos["EFECTIVO"] = round(pagos["EFECTIVO"] - vuelto, 2)
            if pagos["EFECTIVO"] <= 0:
                pagos.pop("EFECTIVO")

        # ---- 3. Venta y detalle --------------------------------------------------
        cur = conn.execute("""INSERT INTO venta (fecha, id_tienda, id_cliente, id_vendedor, id_usuario, id_turno,
                              tipo_comprobante, subtotal, igv, descuento, total, costo_total, origen)
                              VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                           (fecha, id_tienda, cliente["id"], id_vendedor, id_usuario, turno["id"], tipo_comprobante,
                            subtotal, igv_total, descuento_total, total, costo_total, origen))
        id_venta = cur.lastrowid

        # ---- 6a. Serie y correlativo (se reserva antes para usarlo como documento del kardex)
        serie = _serie(conn, id_tienda, tipo_comprobante)
        numero = _siguiente_numero(conn, serie)
        doc = f"{serie}-{numero:08d}"

        for l in lineas:
            conn.execute("""INSERT INTO venta_detalle (id_venta, id_variante, cantidad, precio_unit, descuento,
                            valor_venta, igv, importe, costo_unit) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (id_venta, l["v"]["id"], l["cantidad"], l["precio"], l["descuento"],
                          l["valor"], l["igv"], l["importe"], l["v"]["costo_promedio"]))
            # ---- 4. Stock y kardex ----------------------------------------------
            mover_stock(conn, l["v"]["id"], id_tienda, -l["cantidad"], "SALIDA_VENTA", None, fecha, doc,
                        "Venta", id_usuario)

        # ---- 5. Pagos y caja -----------------------------------------------------
        for forma, monto in pagos.items():
            conn.execute("INSERT INTO pago (id_venta, forma_pago, monto) VALUES (?, ?, ?)", (id_venta, forma, monto))
            conn.execute("""INSERT INTO movimiento_caja (id_turno, fecha, tipo, forma_pago, concepto, monto, id_venta,
                            id_usuario) VALUES (?, ?, 'INGRESO', ?, ?, ?, ?, ?)""",
                         (turno["id"], fecha, forma, f"Venta {doc}", monto, id_venta, id_usuario))

        # ---- 6b. Comprobante + simulador SUNAT ----------------------------------
        comp = {"tipo": tipo_comprobante, "serie": serie, "numero": numero, "total": total,
                "tipo_doc_receptor": config.TIPO_DOC_ID[cliente["tipo_doc"]],
                "doc_receptor": cliente["nro_doc"] if cliente["tipo_doc"] != "-" else "-",
                "nombre_receptor": cliente["nombre"]}
        resp = SUNAT.enviar(comp)
        cur = conn.execute("""INSERT INTO comprobante (id_venta, tipo, serie, numero, fecha, tipo_doc_receptor,
                              doc_receptor, nombre_receptor, base_imponible, igv, total, estado_sunat,
                              codigo_respuesta, mensaje_sunat) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                           (id_venta, tipo_comprobante, serie, numero, fecha, comp["tipo_doc_receptor"],
                            comp["doc_receptor"], comp["nombre_receptor"], subtotal, igv_total, total,
                            resp.estado, resp.codigo, resp.mensaje))
        id_comprobante = cur.lastrowid

        # ---- 7. Comisión ---------------------------------------------------------
        com = recalcular_comision(conn, id_vendedor, fecha[:7])
        comision_venta = round(subtotal * config.COMISION_PORCENTAJE, 2)
        _evento(conn, "Ventas", "VENTA", f"{doc} · {cliente['nombre']} · {config.soles(total)} · "
                f"{', '.join(f.replace('_', '/').lower() for f in pagos)} · turno {turno['id']}"
                + (f" · origen {origen.lower()}" if origen != "POS" else ""), id_usuario, fecha, id_tienda)

    return {"id_venta": id_venta, "id_comprobante": id_comprobante, "comprobante": doc,
            "estado_sunat": resp.estado, "mensaje_sunat": resp.mensaje, "subtotal": subtotal,
            "igv": igv_total, "total": total, "vuelto": vuelto, "comision_venta": comision_venta,
            "comision_periodo": com["total"]}


def anular_venta(conn: sqlite3.Connection, id_venta: int, motivo: str, id_usuario: int | None = None,
                 fecha: str | None = None) -> dict:
    """
    Anula una venta: emite nota de crédito, devuelve el stock (DEVOLUCION), registra el egreso
    de caja si el turno sigue abierto y recalcula la comisión. Todo en una transacción.
    """
    if not motivo.strip():
        raise ErrorNegocio("Indique el motivo de la anulación.")
    v = conn.execute("SELECT * FROM venta WHERE id = ?", (id_venta,)).fetchone()
    if not v or v["estado"] != "EMITIDA":
        raise ErrorNegocio("La venta no existe o ya fue anulada.")
    origen = conn.execute("SELECT * FROM comprobante WHERE id_venta = ? AND tipo <> 'NOTA_CREDITO'",
                          (id_venta,)).fetchone()
    fecha = fecha or ahora()
    with transaccion(conn):
        serie = _serie(conn, v["id_tienda"], "NOTA_CREDITO", origen["tipo"])
        numero = _siguiente_numero(conn, serie)
        doc = f"{serie}-{numero:08d}"
        for d in conn.execute("SELECT * FROM venta_detalle WHERE id_venta = ?", (id_venta,)).fetchall():
            mover_stock(conn, d["id_variante"], v["id_tienda"], d["cantidad"], "DEVOLUCION", d["costo_unit"],
                        fecha, doc, f"Anulación {origen['serie']}-{origen['numero']:08d}", id_usuario)
        comp = {"tipo": "NOTA_CREDITO", "serie": serie, "numero": numero, "total": v["total"],
                "tipo_doc_receptor": origen["tipo_doc_receptor"], "doc_receptor": origen["doc_receptor"],
                "nombre_receptor": origen["nombre_receptor"]}
        r = SUNAT.enviar(comp)
        cur = conn.execute("""INSERT INTO comprobante (id_venta, tipo, serie, numero, fecha, tipo_doc_receptor,
                              doc_receptor, nombre_receptor, base_imponible, igv, total, estado_sunat,
                              codigo_respuesta, mensaje_sunat, id_comprobante_ref)
                              VALUES (?, 'NOTA_CREDITO', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                           (id_venta, serie, numero, fecha, origen["tipo_doc_receptor"], origen["doc_receptor"],
                            origen["nombre_receptor"], v["subtotal"], v["igv"], v["total"], r.estado, r.codigo,
                            r.mensaje, origen["id"]))
        conn.execute("INSERT INTO nota_credito (id_comprobante_origen, id_comprobante_nc, motivo, monto, fecha) "
                     "VALUES (?, ?, ?, ?, ?)", (origen["id"], cur.lastrowid, motivo, v["total"], fecha))
        conn.execute("UPDATE venta SET estado = 'ANULADA' WHERE id = ?", (id_venta,))
        # la devolución sale de la misma caja si sigue abierta; si no, de la caja de quien anula o de la del local
        turno = (conn.execute("SELECT * FROM turno_caja WHERE id = ? AND estado = 'ABIERTO'", (v["id_turno"],)).fetchone()
                 or (turno_abierto(conn, v["id_tienda"], id_usuario=id_usuario) if id_usuario else None)
                 or turno_abierto(conn, v["id_tienda"]))
        if turno:   # la devolución sale por el mismo medio con que se cobró
            for p in conn.execute("SELECT forma_pago, monto FROM pago WHERE id_venta = ?", (id_venta,)).fetchall():
                conn.execute("INSERT INTO movimiento_caja (id_turno, fecha, tipo, forma_pago, concepto, monto, id_venta, "
                             "id_usuario) VALUES (?, ?, 'EGRESO', ?, ?, ?, ?, ?)",
                             (turno["id"], fecha, p["forma_pago"], f"Devolución {doc}", p["monto"], id_venta,
                              _quien(conn, id_usuario, turno["id_usuario"])))
        recalcular_comision(conn, v["id_vendedor"], v["fecha"][:7])
        _evento(conn, "Ventas", "ANULACION", f"{origen['serie']}-{origen['numero']:08d} anulada con {doc} · "
                f"{config.soles(v['total'])} · motivo: {motivo.strip()}", id_usuario, fecha, v["id_tienda"])
    return {"nota_credito": doc, "monto": v["total"]}


# ===========================================================================
# 8. DOCUMENTOS DE SALIDA: comprobante impreso, XML y WhatsApp
# ===========================================================================
def datos_comprobante(conn: sqlite3.Connection, id_comprobante: int) -> tuple[sqlite3.Row, list[sqlite3.Row]]:
    """Cabecera y detalle de un comprobante para imprimirlo, generar el XML o enviarlo."""
    c = conn.execute("""SELECT c.*, v.fecha AS fecha_venta, t.nombre AS tienda, t.direccion AS tienda_dir,
                        u.nombre AS vendedor, cl.telefono, cl.email, uc.nombre AS cajero, uc.username AS usuario_cajero,
                        v.id_turno AS turno
                        FROM comprobante c JOIN venta v ON v.id = c.id_venta JOIN tienda t ON t.id = v.id_tienda
                        JOIN empleado e ON e.id = v.id_vendedor JOIN usuario u ON u.id = e.id_usuario
                        JOIN usuario uc ON uc.id = v.id_usuario
                        JOIN cliente cl ON cl.id = v.id_cliente WHERE c.id = ?""", (id_comprobante,)).fetchone()
    det = conn.execute("""SELECT d.*, p.nombre, v.sku, v.presentacion, v.variedad FROM venta_detalle d
                          JOIN variante v ON v.id = d.id_variante JOIN producto p ON p.id = v.id_producto
                          WHERE d.id_venta = ?""", (c["id_venta"],)).fetchall()
    return c, det


def generar_representacion_impresa(conn: sqlite3.Connection, id_comprobante: int) -> Path:
    """
    Representación impresa del comprobante: PDF A4 con el logo de la empresa (comprobante_pdf.py).
    Antes era un ticket de texto plano; ahora es el mismo documento que se imprime, se envía y se descarga.
    """
    import comprobante_pdf
    return comprobante_pdf.guardar(conn, id_comprobante)["pdf"]


def resumen_comprobante(conn: sqlite3.Connection, id_comprobante: int) -> str:
    """Resumen breve (para el cuerpo de un correo o un mensaje): número, fecha, cliente, detalle y total."""
    c, det = datos_comprobante(conn, id_comprobante)
    titulo = {"BOLETA": "Boleta de venta electrónica", "FACTURA": "Factura electrónica",
              "NOTA_CREDITO": "Nota de crédito electrónica"}[c["tipo"]]
    lineas = [f"{titulo} {c['serie']}-{c['numero']:08d}", f"Fecha: {c['fecha'][:16]}",
              f"Cliente: {c['nombre_receptor']} ({c['doc_receptor']})", f"Atendido por: {c['cajero']} · {c['tienda']}",
              ""]
    for d in det:
        lineas.append(f"  {d['cantidad']} × {d['nombre'].split(' (')[0]} {d['presentacion']} — {config.soles(d['importe'])}")
    lineas += ["", f"Op. gravada: {config.soles(c['base_imponible'])}", f"IGV 18 %: {config.soles(c['igv'])}",
               f"TOTAL: {config.soles(c['total'])}"]
    return "\n".join(lineas)


def generar_xml_ubl(conn: sqlite3.Connection, id_comprobante: int) -> Path:
    """
    SIMPLIFICACIÓN DIDÁCTICA: XML con la estructura básica de UBL 2.1 (sin firma digital ni
    todos los elementos obligatorios). Sirve para que el estudiante vea qué datos viajan a SUNAT.
    """
    c, det = datos_comprobante(conn, id_comprobante)
    ns = {"": "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2",
          "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
          "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"}
    for p, u in ns.items():
        ET.register_namespace(p, u)
    cbc, cac = "{%s}" % ns["cbc"], "{%s}" % ns["cac"]
    raiz = ET.Element("{%s}Invoice" % ns[""])
    ET.SubElement(raiz, cbc + "UBLVersionID").text = "2.1"
    ET.SubElement(raiz, cbc + "Note").text = "SIMULACION DIDACTICA - SIN VALIDEZ TRIBUTARIA"
    ET.SubElement(raiz, cbc + "ID").text = f"{c['serie']}-{c['numero']:08d}"
    ET.SubElement(raiz, cbc + "IssueDate").text = c["fecha"][:10]
    ET.SubElement(raiz, cbc + "InvoiceTypeCode").text = config.TIPO_CP[c["tipo"]]
    ET.SubElement(raiz, cbc + "DocumentCurrencyCode").text = "PEN"
    emisor = ET.SubElement(ET.SubElement(raiz, cac + "AccountingSupplierParty"), cac + "Party")
    ET.SubElement(emisor, cbc + "ID").text = config.EMPRESA["ruc"]
    ET.SubElement(emisor, cbc + "RegistrationName").text = config.EMPRESA["razon_social"]
    receptor = ET.SubElement(ET.SubElement(raiz, cac + "AccountingCustomerParty"), cac + "Party")
    ET.SubElement(receptor, cbc + "ID", schemeID=c["tipo_doc_receptor"]).text = c["doc_receptor"]
    ET.SubElement(receptor, cbc + "RegistrationName").text = c["nombre_receptor"]
    imp = ET.SubElement(raiz, cac + "TaxTotal")
    ET.SubElement(imp, cbc + "TaxAmount", currencyID="PEN").text = f"{c['igv']:.2f}"
    tot = ET.SubElement(raiz, cac + "LegalMonetaryTotal")
    ET.SubElement(tot, cbc + "LineExtensionAmount", currencyID="PEN").text = f"{c['base_imponible']:.2f}"
    ET.SubElement(tot, cbc + "PayableAmount", currencyID="PEN").text = f"{c['total']:.2f}"
    for i, d in enumerate(det, 1):
        ln = ET.SubElement(raiz, cac + "InvoiceLine")
        ET.SubElement(ln, cbc + "ID").text = str(i)
        ET.SubElement(ln, cbc + "InvoicedQuantity", unitCode="NIU").text = str(d["cantidad"])
        ET.SubElement(ln, cbc + "LineExtensionAmount", currencyID="PEN").text = f"{d['valor_venta']:.2f}"
        item = ET.SubElement(ln, cac + "Item")
        ET.SubElement(item, cbc + "Description").text = f"{d['nombre']} {d['presentacion']} {d['variedad']}"
        ET.SubElement(ET.SubElement(item, cac + "SellersItemIdentification"), cbc + "ID").text = d["sku"]
    ruta = config.COMPROBANTES_DIR / "xml" / f"{config.EMPRESA['ruc']}-{config.TIPO_CP[c['tipo']]}-{c['serie']}-{c['numero']:08d}.xml"
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(raiz).write(ruta, encoding="utf-8", xml_declaration=True)
    return ruta


def enlace_whatsapp(conn: sqlite3.Connection, id_comprobante: int, telefono: str | None = None) -> str:
    """
    Construye un enlace https://wa.me/ con el resumen del comprobante para enviarlo al cliente.
    No usa APIs de pago: el navegador abre WhatsApp con el mensaje listo para enviar.
    """
    c, det = datos_comprobante(conn, id_comprobante)
    tel = "".join(ch for ch in (telefono or c["telefono"] or "") if ch.isdigit())
    if len(tel) == 9:
        tel = "51" + tel
    lineas = [f"*{config.EMPRESA['razon_social']}* - RUC {config.EMPRESA['ruc']}",
              f"Comprobante {c['serie']}-{c['numero']:08d} ({c['fecha'][:10]})"]
    lineas += [f"- {d['nombre'].split(' (')[0]} {d['presentacion']} x{d['cantidad']}: S/ {d['importe']:.2f}" for d in det]
    lineas += [f"Op. gravada: S/ {c['base_imponible']:.2f}", f"IGV 18%: S/ {c['igv']:.2f}",
               f"*TOTAL: S/ {c['total']:.2f}*", "Gracias por su compra. ¡Quesos de Altura!"]
    texto = urllib.parse.quote("\n".join(lineas))
    return f"https://wa.me/{tel}?text={texto}" if tel else f"https://wa.me/?text={texto}"


# ===========================================================================
# 9. PROCESOS DEL GERENTE (panel «Gestión»: todo con un clic, sin comandos)
# ===========================================================================
def sugerencias_reposicion(conn: sqlite3.Connection) -> list[dict]:
    """
    Alertas de stock (como el botón «Alertas de stock» del sistema VBA):
        REPONER = stock ≤ mínimo · BAJO = stock a menos de 20 % por encima del mínimo.
    La cantidad sugerida lleva el stock al DOBLE del mínimo:
        * insumos  → compra al último proveedor y a su costo promedio;
        * quesos   → orden de producción en la planta (el stock se mide en planta + ferias).
    """
    planta = id_planta(conn)
    filas = conn.execute("""
        SELECT v.id, v.sku, p.nombre, c.linea, v.stock_minimo, v.costo_promedio, v.precio_venta,
               COALESCE((SELECT SUM(s.cantidad) FROM stock s WHERE s.id_variante = v.id
                         AND (c.linea <> 'Insumos' OR s.id_tienda = ?)), 0) AS stock,
               (SELECT o.id_proveedor FROM oc_detalle d JOIN orden_compra o ON o.id = d.id_orden_compra
                WHERE d.id_variante = v.id ORDER BY o.fecha DESC LIMIT 1) AS id_proveedor
        FROM variante v JOIN producto p ON p.id = v.id_producto JOIN categoria c ON c.id = p.id_categoria
        WHERE v.activo = 1""", (planta,)).fetchall()
    res = []
    for f in filas:
        minimo, stock = f["stock_minimo"], f["stock"]
        if stock > minimo * 1.2:
            continue
        insumo = f["linea"] == config.LINEA_INSUMOS
        res.append({"id_variante": f["id"], "sku": f["sku"], "nombre": f["nombre"], "stock": stock, "minimo": minimo,
                    "estado": "REPONER" if stock <= minimo else "BAJO", "sugerido": max(1, 2 * minimo - stock),
                    "accion": "COMPRA" if insumo else "PRODUCCION", "id_proveedor": f["id_proveedor"],
                    "costo": f["costo_promedio"] or f["precio_venta"]})
    return sorted(res, key=lambda r: (r["accion"] != "COMPRA", r["estado"] != "REPONER", r["sku"]))


def reponer_alertas(conn: sqlite3.Connection, id_usuario: int | None = None, fecha: str | None = None) -> dict:
    """Ejecuta las reposiciones sugeridas: primero compra los insumos y luego produce los quesos."""
    fecha = fecha or ahora()
    sug = sugerencias_reposicion(conn)
    compras, producciones, errores = 0, 0, []
    por_proveedor: dict[int, list] = {}
    for s in sug:
        if s["accion"] == "COMPRA":
            if not s["id_proveedor"]:
                errores.append(f"{s['sku']}: sin proveedor registrado")
                continue
            por_proveedor.setdefault(s["id_proveedor"], []).append(
                {"id_variante": s["id_variante"], "cantidad": int(s["sugerido"]), "costo_unit": round(s["costo"], 4)})
    planta = id_planta(conn)
    for id_prov, items in por_proveedor.items():
        n = conn.execute("SELECT COUNT(*) FROM orden_compra").fetchone()[0] + 1
        registrar_compra(conn, id_prov, planta, f"REP-{n:06d}", items, fecha, id_usuario)
        compras += 1
    for s in sug:
        if s["accion"] == "PRODUCCION":
            try:
                registrar_produccion(conn, s["id_variante"], int(s["sugerido"]), fecha, id_usuario)
                producciones += 1
            except ErrorNegocio as exc:
                errores.append(f"{s['sku']}: {exc}")
    return {"alertas": len(sug), "ordenes_compra": compras, "ordenes_produccion": producciones, "errores": errores}


def cierre_mensual(conn: sqlite3.Connection, periodo: str) -> dict:
    """
    Cierre de caja del mes (como QA_Caja del sistema VBA), periodo 'AAAA-MM':
        ventas cobradas − compras pagadas − MOD y GIF − gastos adm. y ventas − cuota − impuesto = flujo neto.
    Los egresos fijos salen del plan (hoja 6.Costos, Tabla 11, hoja Deuda y 9. EGYP) y se prorratean por días
    si el mes todavía no termina. Incluye kilos vendidos y producidos, leche, suero y avance de la meta.
    """
    import calendar
    anio, mes = map(int, periodo.split("-"))
    dias_mes = calendar.monthrange(anio, mes)[1]
    # una sola consulta (antes 5): con la base en la nube cada viaje cuesta ~0.15 s
    ultima, ventas, compras, kg_v, prod_kg, prod_leche = conn.execute("""
        SELECT (SELECT MAX(substr(fecha, 1, 10)) FROM venta WHERE substr(fecha, 1, 7) = ?),
               (SELECT COALESCE(SUM(p.monto), 0) FROM pago p JOIN venta v ON v.id = p.id_venta
                 WHERE v.estado = 'EMITIDA' AND substr(v.fecha, 1, 7) = ?),
               (SELECT COALESCE(SUM(total), 0) FROM orden_compra WHERE estado = 'RECIBIDA' AND substr(fecha, 1, 7) = ?),
               (SELECT COALESCE(SUM(d.cantidad * CASE v.presentacion WHEN '1KG' THEN 1.0
                       WHEN '250G' THEN 0.25 WHEN '150G' THEN 0.15 WHEN '500G' THEN 0.5 ELSE 1.0 END), 0)
                  FROM venta_detalle d JOIN venta x ON x.id = d.id_venta JOIN variante v ON v.id = d.id_variante
                 WHERE x.estado = 'EMITIDA' AND substr(x.fecha, 1, 7) = ?),
               (SELECT COALESCE(SUM(kg), 0) FROM orden_produccion WHERE substr(fecha, 1, 7) = ?),
               (SELECT COALESCE(SUM(litros_leche), 0) FROM orden_produccion WHERE substr(fecha, 1, 7) = ?)""",
        (periodo,) * 6).fetchone()
    ventas, compras, kg_v = float(ventas), float(compras), float(kg_v)
    prod = (float(prod_kg), float(prod_leche))
    dias = int(ultima[8:10]) if ultima else 0
    factor = round(dias / dias_mes, 4) if dias < dias_mes else 1.0
    p = config.PLAN
    egresos = {"Compras pagadas (insumos y leche)": round(compras, 2),
               "Mano de obra directa y gastos industriales": round(p["mod_y_gif_mes"] * factor, 2),
               "Gastos administrativos y de ventas": round(p["gastos_adm_ventas_mes"] * factor, 2),
               "Cuota del préstamo": round(p["cuota_prestamo_mes"] * factor, 2),
               "Impuesto a la renta (RMT)": round(p["impuesto_mes"] * factor, 2)}
    flujo = round(ventas - sum(egresos.values()), 2)
    return {"periodo": periodo, "dias": dias, "dias_mes": dias_mes, "prorrateo": factor,
            "ventas_cobradas": round(ventas, 2), "egresos": egresos, "flujo_neto": flujo,
            "kg_vendidos": round(kg_v, 1), "kg_producidos": round(prod[0], 1), "litros_leche": int(prod[1]),
            "suero_litros": config.suero_litros(prod[0], prod[1]) if prod[1] else 0.0,
            "avance_kg": round(kg_v / (p["meta_kg_mes"] * factor) * 100, 1) if factor else 0.0,
            "avance_ventas": round(ventas / (p["meta_ventas_mes"] * factor) * 100, 1) if factor else 0.0}


def calidad_datos(conn: sqlite3.Connection) -> list[dict]:
    """Controles de calidad de la base (como «Calidad de datos» del sistema VBA). Cada control: OK o REVISAR."""
    def ctrl(nombre, n, detalle_ok, detalle_mal):
        return {"control": nombre, "observaciones": n, "estado": "OK" if n == 0 else "REVISAR",
                "detalle": detalle_ok if n == 0 else detalle_mal}
    q = lambda sql, *a: conn.execute(sql, a).fetchone()[0]
    descuadre_kardex = q("""SELECT COUNT(*) FROM stock s WHERE s.cantidad <> COALESCE((SELECT SUM(m.cantidad)
                            FROM movimiento_inv m WHERE m.id_variante = s.id_variante AND m.id_tienda = s.id_tienda), 0)""")
    return [
        ctrl("Stock negativo", q("SELECT COUNT(*) FROM stock WHERE cantidad < 0"),
             "Ningún SKU con stock negativo.", "Hay SKU con stock negativo."),
        ctrl("Kardex = stock", descuadre_kardex, "La suma del kardex coincide con el stock de cada SKU y local.",
             "Hay SKU cuyo stock no coincide con la suma del kardex."),
        ctrl("Base + IGV = total", q("SELECT COUNT(*) FROM comprobante WHERE abs(base_imponible + igv - total) > 0.005"),
             "Todos los comprobantes cuadran.", "Comprobantes con descuadre de IGV."),
        ctrl("Ventas con comprobante", q("""SELECT COUNT(*) FROM venta v WHERE NOT EXISTS (SELECT 1 FROM comprobante c
                                            WHERE c.id_venta = v.id AND c.tipo <> 'NOTA_CREDITO')"""),
             "Cada venta tiene su boleta o factura.", "Ventas sin comprobante."),
        ctrl("Comprobantes aceptados por SUNAT", q("SELECT COUNT(*) FROM comprobante WHERE estado_sunat IN ('PENDIENTE','RECHAZADO')"),
             "Todos aceptados.", "Comprobantes pendientes o rechazados: use «Reenviar a SUNAT»."),
        ctrl("Boletas > S/ 700 identificadas", q("""SELECT COUNT(*) FROM venta v JOIN cliente c ON c.id = v.id_cliente
                                                 WHERE v.tipo_comprobante = 'BOLETA' AND v.total > ? AND c.tipo_doc = '-'""",
                                              config.LIMITE_BOLETA_SIN_DNI),
             "Todas las boletas mayores a S/ 700 tienen DNI.", "Boletas mayores a S/ 700 sin DNI."),
        ctrl("Turnos de caja de días anteriores abiertos", q("""SELECT COUNT(*) FROM turno_caja WHERE estado = 'ABIERTO'
                                                             AND substr(fecha_apertura, 1, 10) < date('now', 'localtime')"""),
             "No quedan cajas abiertas de días anteriores.", "Cierre las cajas pendientes con su arqueo."),
        ctrl("Leche por kg producido (12.5 L)", q("SELECT COUNT(*) FROM orden_produccion WHERE kg > 0 AND "
                                                  "abs(litros_leche * 1.0 / kg - ?) > 1.0", config.LITROS_LECHE_POR_KG),
             "Todas las órdenes cumplen el parámetro técnico.", "Órdenes con consumo de leche fuera de rango."),
        ctrl("Clientes con RUC válido", sum(1 for (d,) in conn.execute("SELECT nro_doc FROM cliente WHERE tipo_doc = 'RUC'")
                                            if not validar_ruc(d)),
             "Todos los RUC tienen dígito verificador correcto.", "Clientes con RUC inválido."),
    ]


def buscar_ventas(conn: sqlite3.Connection, texto: str, limite: int = 200) -> list[sqlite3.Row]:
    """Búsqueda de ventas por número de comprobante (B001-00000123), cliente o DNI/RUC."""
    t = f"%{(texto or '').strip().upper()}%"
    return conn.execute("""
        SELECT v.id, v.fecha, c.serie || '-' || printf('%08d', c.numero) AS comprobante, cl.nombre AS cliente,
               cl.nro_doc, t.nombre AS local, v.total, v.estado, u.nombre AS cajero, v.id_turno AS turno
        FROM venta v JOIN comprobante c ON c.id_venta = v.id AND c.tipo <> 'NOTA_CREDITO'
        JOIN cliente cl ON cl.id = v.id_cliente JOIN tienda t ON t.id = v.id_tienda
        JOIN usuario u ON u.id = v.id_usuario
        WHERE (c.serie || '-' || printf('%08d', c.numero)) LIKE ? OR cl.nombre LIKE ? OR cl.nro_doc LIKE ?
        ORDER BY v.fecha DESC LIMIT ?""", (t, t, t, limite)).fetchall()
