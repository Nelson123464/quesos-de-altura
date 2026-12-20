"""
reportes.py — Reportes de gestión en PDF (con logo) y Excel, iguales en el escritorio y en el portal web.

Reportes disponibles (REPORTES):
    movimientos Movimientos de caja: aperturas (qué caja, a nombre de quién y quién la abrió), egresos,
                devoluciones y cierres con su resultado, cada uno con la persona que lo registró.
    turno       Reporte de cierre de caja de un turno: cajero, apertura, ventas por medio de pago, egresos,
                arqueo por denominación, diferencia y comprobantes emitidos (con firmas).
    cajeros     Desempeño por cajero en un periodo: turnos, ventas, ticket promedio, anulaciones, descuentos y
                diferencias de caja.
    ventas      Registro de ventas y comprobantes del periodo con cajero, vendedor, medio de pago y estado.
    cierre      Cierre mensual de caja frente al plan (flujo neto, kg, leche, suero y avance de metas).
    inventario  Stock valorizado por local con estado (OK / REPONER / AGOTADO).
    bitacora    Bitácora de actividades: quién hizo qué, cuándo y desde dónde.

    datos = ventas(conn, "2026-11-01", "2026-11-30", id_usuario=5)
    nombre, contenido = generar(conn, "cajeros", "pdf", {"desde": "2026-11-01", "hasta": "2026-11-30"})

Los PDF son vectoriales (texto seleccionable) y llevan al pie quién los generó, la fecha, el número de página y
la nota de ejercicio práctico. Cada reporte generado queda en la bitácora.
"""
from __future__ import annotations

import io
import sqlite3
from datetime import date, datetime
from pathlib import Path

import pandas as pd

import bitacora
import config
import services as sv
from database import ahora

AZUL = "#1B2A4A"
DORADO = "#B78E3E"
ROJO = "#A6192E"
VERDE = "#15803D"
CREMA = "#FAF6EC"
NOTA_PRACTICA = ("Ejercicio práctico: Quesos de Altura S.A.C. es un proyecto empresarial en fase de desarrollo "
                 "(Informática Empresarial, FIE – UNA Puno). Documento interno de simulación académica.")

REPORTES = {
    "turno": "Reporte de cierre de caja (turno)",
    "movimientos": "Movimientos de caja (aperturas, egresos y cierres)",
    "cajeros": "Desempeño por cajero",
    "ventas": "Registro de ventas y comprobantes",
    "cierre": "Cierre mensual de caja",
    "inventario": "Inventario valorizado",
    "bitacora": "Bitácora de actividades",
}
# Quién puede generar cada reporte (el cajero solo ve lo suyo: el filtro lo aplica quien llama)
ROLES_REPORTE = {
    "turno": ("GERENTE", "ADMINISTRADOR", "ENCARGADO", "CAJERO", "CONTADOR"),
    "movimientos": ("GERENTE", "ADMINISTRADOR", "ENCARGADO", "CAJERO", "CONTADOR"),
    "cajeros": ("GERENTE", "ADMINISTRADOR", "ENCARGADO", "CONTADOR"),
    "ventas": ("GERENTE", "ADMINISTRADOR", "ENCARGADO", "CAJERO", "CONTADOR"),
    "cierre": ("GERENTE", "ADMINISTRADOR", "CONTADOR"),
    "inventario": ("GERENTE", "ADMINISTRADOR", "ENCARGADO", "CONTADOR"),
    "bitacora": ("GERENTE", "ADMINISTRADOR"),
}
ETIQUETA_PAGO = config.MEDIOS_PAGO_ETIQUETA


def soles(x) -> str:
    return config.soles(float(x or 0))


def _rango(desde: str | None, hasta: str | None) -> tuple[str, str]:
    hoy = date.today().isoformat()
    return (desde or hoy[:8] + "01")[:10], (hasta or hoy)[:10]


# ===========================================================================
# 1. DATOS
# ===========================================================================
def ventas(conn: sqlite3.Connection, desde: str | None = None, hasta: str | None = None,
           id_usuario: int | None = None, id_tienda: int | None = None, texto: str = "",
           estado: str | None = None, limite: int = 5000) -> list[dict]:
    """Ventas con su comprobante, cajero (quién cobró), vendedor, local, medios de pago y estado."""
    desde, hasta = _rango(desde, hasta)
    cond, par = ["v.fecha >= ?", "v.fecha < date(?, '+1 day')"], [desde, hasta]
    if id_usuario:
        cond.append("v.id_usuario = ?")
        par.append(id_usuario)
    if id_tienda:
        cond.append("v.id_tienda = ?")
        par.append(id_tienda)
    if estado:
        cond.append("v.estado = ?")
        par.append(estado)
    if texto:
        cond.append("(cl.nombre LIKE ? OR cl.nro_doc LIKE ? OR (c.serie || '-' || printf('%08d', c.numero)) LIKE ?)")
        par += [f"%{texto}%"] * 3
    filas = conn.execute(f"""
        SELECT v.id AS id_venta, v.fecha, c.id AS id_comprobante, c.tipo,
               c.serie || '-' || printf('%08d', c.numero) AS comprobante, cl.nombre AS cliente, cl.nro_doc AS doc,
               t.nombre AS local, uc.nombre AS cajero, uc.username AS usuario_cajero, ue.nombre AS vendedor,
               v.id_turno AS turno, v.subtotal, v.igv, v.descuento, v.total, v.estado, v.origen, c.estado_sunat,
               (SELECT GROUP_CONCAT(p.forma_pago, ', ') FROM pago p WHERE p.id_venta = v.id) AS pagos
        FROM venta v
        JOIN comprobante c ON c.id_venta = v.id AND c.tipo <> 'NOTA_CREDITO'
        JOIN cliente cl ON cl.id = v.id_cliente JOIN tienda t ON t.id = v.id_tienda
        JOIN usuario uc ON uc.id = v.id_usuario
        JOIN empleado e ON e.id = v.id_vendedor JOIN usuario ue ON ue.id = e.id_usuario
        WHERE {' AND '.join(cond)} ORDER BY v.fecha DESC, v.id DESC LIMIT ?""", (*par, limite)).fetchall()
    res = []
    for f in filas:
        d = dict(f)
        d["pagos"] = ", ".join(ETIQUETA_PAGO.get(x.strip(), x.strip()) for x in (d["pagos"] or "").split(",") if x)
        res.append(d)
    return res


def turnos(conn: sqlite3.Connection, desde: str | None = None, hasta: str | None = None,
           id_usuario: int | None = None, id_tienda: int | None = None, limite: int = 500) -> list[dict]:
    """Turnos de caja con su cajero, horario, ventas y resultado del arqueo (abiertos y cerrados)."""
    desde, hasta = _rango(desde, hasta)
    cond, par = ["t.fecha_apertura >= ?", "t.fecha_apertura < date(?, '+1 day')"], [desde, hasta]
    if id_usuario:
        cond.append("t.id_usuario = ?")
        par.append(id_usuario)
    if id_tienda:
        cond.append("t.id_tienda = ?")
        par.append(id_tienda)
    filas = conn.execute(f"""
        SELECT t.id, t.estado, t.fecha_apertura, t.fecha_cierre, t.monto_apertura, t.efectivo_teorico,
               t.efectivo_contado, t.diferencia, t.justificacion, u.nombre AS cajero, u.username AS usuario,
               ti.nombre AS local, COALESCE(c.nombre, 'Caja') AS caja, ua.nombre AS abierto_por,
               uz.nombre AS cerrado_por,
               (SELECT COUNT(*) FROM venta v WHERE v.id_turno = t.id AND v.estado = 'EMITIDA') AS n_ventas,
               (SELECT COALESCE(SUM(v.total), 0) FROM venta v WHERE v.id_turno = t.id AND v.estado = 'EMITIDA')
                   AS total_ventas
        FROM turno_caja t JOIN usuario u ON u.id = t.id_usuario JOIN tienda ti ON ti.id = t.id_tienda
        LEFT JOIN caja c ON c.id = t.id_caja LEFT JOIN usuario ua ON ua.id = t.id_abierto_por
        LEFT JOIN usuario uz ON uz.id = t.id_cerrado_por
        WHERE {' AND '.join(cond)} ORDER BY t.fecha_apertura DESC, t.id DESC LIMIT ?""", (*par, limite)).fetchall()
    return [dict(f) for f in filas]


def detalle_turno(conn: sqlite3.Connection, id_turno: int) -> dict:
    """Todo lo de un turno para su reporte de cierre."""
    t = conn.execute("""SELECT t.*, u.nombre AS cajero, u.username AS usuario, ti.nombre AS local,
                        COALESCE(e.cargo, r.nombre) AS cargo, COALESCE(c.nombre, 'Caja') AS caja,
                        ua.nombre AS abierto_por, uz.nombre AS cerrado_por
                        FROM turno_caja t JOIN usuario u ON u.id = t.id_usuario JOIN rol r ON r.id = u.id_rol
                        LEFT JOIN empleado e ON e.id_usuario = u.id JOIN tienda ti ON ti.id = t.id_tienda
                        LEFT JOIN caja c ON c.id = t.id_caja LEFT JOIN usuario ua ON ua.id = t.id_abierto_por
                        LEFT JOIN usuario uz ON uz.id = t.id_cerrado_por
                        WHERE t.id = ?""", (id_turno,)).fetchone()
    if not t:
        raise sv.ErrorNegocio("El turno no existe.")
    r = sv.resumen_turno(conn, id_turno)
    vts = conn.execute("""
        SELECT v.id, v.fecha, c.id AS id_comprobante, c.serie || '-' || printf('%08d', c.numero) AS comprobante,
               cl.nombre AS cliente, v.total, v.descuento, v.estado, u.nombre AS cajero,
               (SELECT GROUP_CONCAT(p.forma_pago || ':' || printf('%.2f', p.monto), ' ')
                  FROM pago p WHERE p.id_venta = v.id) AS pagos
        FROM venta v JOIN comprobante c ON c.id_venta = v.id AND c.tipo <> 'NOTA_CREDITO'
        JOIN cliente cl ON cl.id = v.id_cliente JOIN usuario u ON u.id = v.id_usuario
        WHERE v.id_turno = ? ORDER BY v.fecha, v.id""", (id_turno,)).fetchall()
    egresos = conn.execute("""SELECT m.fecha, m.concepto, m.forma_pago, m.monto, COALESCE(u.nombre, '—') AS registro
                              FROM movimiento_caja m LEFT JOIN usuario u ON u.id = m.id_usuario
                              WHERE m.id_turno = ? AND m.tipo = 'EGRESO' ORDER BY m.fecha""", (id_turno,)).fetchall()
    arqueo = conn.execute("SELECT denominacion, cantidad, subtotal FROM arqueo_detalle WHERE id_turno = ? "
                          "ORDER BY denominacion DESC", (id_turno,)).fetchall()
    emitidas = [v for v in vts if v["estado"] == "EMITIDA"]
    cajeros = sorted({v["cajero"] for v in vts})
    return {"turno": dict(t), "resumen": r, "ventas": [dict(v) for v in vts], "egresos": [dict(e) for e in egresos],
            "arqueo": [dict(a) for a in arqueo], "n_ventas": len(emitidas),
            "n_anuladas": len(vts) - len(emitidas), "total_ventas": round(sum(v["total"] for v in emitidas), 2),
            "descuentos": round(sum(v["descuento"] for v in emitidas), 2),
            "ticket_promedio": round(sum(v["total"] for v in emitidas) / len(emitidas), 2) if emitidas else 0.0,
            "cobraron": cajeros}


def movimientos(conn: sqlite3.Connection, desde: str | None = None, hasta: str | None = None,
                id_usuario: int | None = None, id_tienda: int | None = None, id_caja: int | None = None,
                limite: int = 5000) -> list[dict]:
    """
    Movimientos de caja con responsable y autor: APERTURA (a nombre de quién, quién la abrió y con cuánto),
    EGRESO, DEVOLUCION y CIERRE (resultado del arqueo). Las ventas se resumen por turno en el cierre.
    id_usuario filtra los turnos de los que esa persona es responsable O los movimientos que registró.
    """
    desde, hasta = _rango(desde, hasta)
    cond, par = ["m.fecha >= ?", "m.fecha < date(?, '+1 day')", "m.tipo <> 'INGRESO'"], [desde, hasta]
    if id_usuario:
        cond.append("(t.id_usuario = ? OR m.id_usuario = ? OR t.id_abierto_por = ?)")
        par += [id_usuario] * 3
    if id_tienda:
        cond.append("t.id_tienda = ?")
        par.append(id_tienda)
    if id_caja:
        cond.append("t.id_caja = ?")
        par.append(id_caja)
    filas = conn.execute(f"""
        SELECT m.fecha, m.tipo, m.concepto, m.forma_pago, m.monto, m.id_venta, t.id AS turno, ti.nombre AS local,
               COALESCE(c.nombre, 'Caja') AS caja, ur.nombre AS responsable,
               COALESCE(um.nombre, CASE m.tipo WHEN 'APERTURA' THEN ua.nombre WHEN 'CIERRE' THEN uz.nombre END,
                        ur.nombre) AS registro,
               t.efectivo_teorico, t.efectivo_contado, t.diferencia, t.justificacion, t.estado,
               CASE WHEN m.tipo = 'CIERRE' THEN (SELECT COUNT(*) FROM venta v
                     WHERE v.id_turno = t.id AND v.estado = 'EMITIDA') END AS n_ventas_turno,
               CASE WHEN m.tipo = 'CIERRE' THEN (SELECT COALESCE(SUM(v.total), 0) FROM venta v
                     WHERE v.id_turno = t.id AND v.estado = 'EMITIDA') END AS total_ventas_turno
        FROM movimiento_caja m JOIN turno_caja t ON t.id = m.id_turno JOIN tienda ti ON ti.id = t.id_tienda
        LEFT JOIN caja c ON c.id = t.id_caja JOIN usuario ur ON ur.id = t.id_usuario
        LEFT JOIN usuario um ON um.id = m.id_usuario LEFT JOIN usuario ua ON ua.id = t.id_abierto_por
        LEFT JOIN usuario uz ON uz.id = t.id_cerrado_por
        WHERE {' AND '.join(cond)} ORDER BY m.fecha, m.id LIMIT ?""", (*par, limite)).fetchall()
    res = []
    for f in filas:
        d = dict(f)
        if d["tipo"] == "EGRESO" and d["id_venta"]:
            d["tipo"] = "DEVOLUCION"
        if d["tipo"] == "APERTURA":
            d["detalle"] = f"Fondo inicial · a nombre de {d['responsable']}"
        elif d["tipo"] == "CIERRE":
            dif = d["diferencia"] or 0
            res_txt = "cuadra" if abs(dif) < 0.01 else ("SOBRANTE" if dif > 0 else "FALTANTE")
            ventas = (d.pop("n_ventas_turno"), d.pop("total_ventas_turno"))   # ya vienen en la misma consulta
            d["detalle"] = (f"{ventas[0]} venta(s) por {soles(ventas[1])} · teórico {soles(d['efectivo_teorico'])}"
                            f" · contado {soles(d['efectivo_contado'])} · {res_txt} {soles(dif)}"
                            + (f" · {d['justificacion']}" if d["justificacion"] else ""))
        else:
            d["detalle"] = f"{d['concepto']} ({ETIQUETA_PAGO.get(d['forma_pago'], d['forma_pago'])})"
        res.append(d)
    return res


TIPO_MOV = {"APERTURA": "Apertura", "EGRESO": "Egreso", "DEVOLUCION": "Devolución", "CIERRE": "Cierre y arqueo"}


def resumen_cajeros(conn: sqlite3.Connection, desde: str | None = None, hasta: str | None = None,
                    id_tienda: int | None = None, id_usuario: int | None = None) -> list[dict]:
    """Indicadores por persona que cobra en caja (ventas a su nombre y turnos que abrió)."""
    desde, hasta = _rango(desde, hasta)
    cond_t = "AND v.id_tienda = ?" if id_tienda else ""
    cond_u = "AND u.id = ?" if id_usuario else ""
    par_t = [id_tienda] if id_tienda else []
    par_u = [id_usuario] if id_usuario else []
    filas = conn.execute(f"""
        SELECT u.id, u.nombre, u.username, r.nombre AS rol, COALESCE(e.cargo, r.nombre) AS cargo,
               COALESCE(ti.nombre, '—') AS local,
               SUM(CASE WHEN v.estado = 'EMITIDA' THEN 1 ELSE 0 END) AS ventas,
               COALESCE(SUM(CASE WHEN v.estado = 'EMITIDA' THEN v.total END), 0) AS total,
               COALESCE(SUM(CASE WHEN v.estado = 'EMITIDA' THEN v.descuento END), 0) AS descuentos,
               SUM(CASE WHEN v.estado = 'ANULADA' THEN 1 ELSE 0 END) AS anuladas,
               COALESCE(SUM(CASE WHEN v.estado = 'ANULADA' THEN v.total END), 0) AS monto_anulado
        FROM venta v JOIN usuario u ON u.id = v.id_usuario JOIN rol r ON r.id = u.id_rol
        LEFT JOIN empleado e ON e.id_usuario = u.id LEFT JOIN tienda ti ON ti.id = u.id_tienda
        WHERE v.fecha >= ? AND v.fecha < date(?, '+1 day') {cond_t} {cond_u}
        GROUP BY u.id, r.nombre, e.cargo, ti.nombre ORDER BY total DESC""", (desde, hasta, *par_t, *par_u)).fetchall()
    res = []
    for f in filas:
        d = dict(f)
        t = conn.execute(f"""SELECT COUNT(*) AS n, COALESCE(SUM(CASE WHEN diferencia < -0.005 THEN diferencia END), 0)
                             AS faltantes, COALESCE(SUM(CASE WHEN diferencia > 0.005 THEN diferencia END), 0) AS sobrantes,
                             SUM(CASE WHEN estado = 'CERRADO' AND abs(diferencia) >= 0.10 THEN 1 ELSE 0 END) AS descuadres
                             FROM turno_caja WHERE id_usuario = ? AND fecha_apertura >= ?
                             AND fecha_apertura < date(?, '+1 day') {'AND id_tienda = ?' if id_tienda else ''}""",
                         (d["id"], desde, hasta, *par_t)).fetchone()
        pagos = conn.execute(f"""SELECT p.forma_pago, SUM(p.monto) FROM pago p JOIN venta v ON v.id = p.id_venta
                                 WHERE v.id_usuario = ? AND v.estado = 'EMITIDA' AND v.fecha >= ?
                                 AND v.fecha < date(?, '+1 day') {cond_t} GROUP BY p.forma_pago""",
                             (d["id"], desde, hasta, *par_t)).fetchall()
        d.update(turnos=t["n"], faltantes=round(t["faltantes"], 2), sobrantes=round(t["sobrantes"], 2),
                 descuadres=t["descuadres"] or 0, ticket=round(d["total"] / d["ventas"], 2) if d["ventas"] else 0.0,
                 **{f"pago_{fp}": 0.0 for fp in config.MEDIOS_PAGO})
        for fp, m in pagos:
            d[f"pago_{fp}"] = round(m, 2)
        for k in ("total", "descuentos", "monto_anulado"):
            d[k] = round(d[k], 2)
        res.append(d)
    return res


def inventario(conn: sqlite3.Connection, id_tienda: int | None = None, solo_quesos: bool = False) -> list[dict]:
    """Stock por local y SKU, valorizado al costo promedio, con estado frente al mínimo."""
    cond, par = ["v.activo = 1"], []
    if id_tienda:
        cond.append("s.id_tienda = ?")
        par.append(id_tienda)
    if solo_quesos:
        cond.append("ca.linea <> 'Insumos'")
    filas = conn.execute(f"""
        SELECT t.nombre AS local, ca.linea, v.sku, p.nombre AS producto, v.presentacion, v.variedad,
               s.cantidad AS stock, v.stock_minimo AS minimo, v.costo_promedio AS costo, v.precio_venta AS precio,
               ROUND(s.cantidad * v.costo_promedio, 2) AS valor
        FROM stock s JOIN variante v ON v.id = s.id_variante JOIN producto p ON p.id = v.id_producto
        JOIN categoria ca ON ca.id = p.id_categoria JOIN tienda t ON t.id = s.id_tienda
        WHERE {' AND '.join(cond)} ORDER BY t.id, ca.linea, v.sku""", par).fetchall()
    res = []
    for f in filas:
        d = dict(f)
        d["estado"] = "AGOTADO" if d["stock"] <= 0 else ("REPONER" if d["stock"] <= d["minimo"] else "OK")
        res.append(d)
    return res


# ===========================================================================
# 2. PDF (reportlab: vectorial, con encabezado, pie y número de página)
# ===========================================================================
def _fuentes() -> tuple[str, str]:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    if "QA" in pdfmetrics.getRegisteredFontNames():
        return "QA", "QA-B"
    for normal, negrita in (("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
                            ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                             "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")):
        if Path(normal).exists() and Path(negrita).exists():
            pdfmetrics.registerFont(TTFont("QA", normal))
            pdfmetrics.registerFont(TTFont("QA-B", negrita))
            return "QA", "QA-B"
    return "Helvetica", "Helvetica-Bold"


_LOGO_CACHE: dict = {}


def _logo_chico():
    """Logo reducido (200 px, fondo blanco) para que cada PDF pese poco."""
    if "img" not in _LOGO_CACHE:
        ruta = config.BASE_DIR / "assets" / "logo.png"
        img = None
        if ruta.exists():
            from PIL import Image
            original = Image.open(ruta).convert("RGBA")
            fondo = Image.new("RGB", original.size, "white")
            fondo.paste(original, mask=original.split()[3])
            img = fondo.resize((200, 200), Image.LANCZOS)
        _LOGO_CACHE["img"] = img
    return _LOGO_CACHE["img"]


class Documento:
    """Arma un PDF A4 con bloques: KPIs, tablas, texto, pares clave-valor y firmas."""

    def __init__(self, titulo: str, subtitulo: str = "", generado_por: str = "", horizontal: bool = False):
        from reportlab.lib.pagesizes import A4, landscape
        self.titulo, self.subtitulo, self.generado_por = titulo, subtitulo, generado_por
        self.tamano = landscape(A4) if horizontal else A4
        self.fn, self.fb = _fuentes()
        self.bloques: list = []
        self._estilos()

    def _estilos(self):
        from reportlab.lib import colors
        from reportlab.lib.styles import ParagraphStyle
        self.c = colors
        self.st = {
            "h": ParagraphStyle("h", fontName=self.fb, fontSize=11.5, textColor=colors.HexColor(AZUL), spaceBefore=8,
                                spaceAfter=4),
            "p": ParagraphStyle("p", fontName=self.fn, fontSize=8.8, leading=11.5),
            "pc": ParagraphStyle("pc", fontName=self.fn, fontSize=7.8, leading=9.6),
            "pb": ParagraphStyle("pb", fontName=self.fb, fontSize=8.8, leading=11.5),
            "nota": ParagraphStyle("nota", fontName=self.fn, fontSize=8, leading=10.5,
                                   textColor=colors.HexColor("#5B6475")),
        }

    # ---------------------------------------------------------------- bloques
    def seccion(self, texto: str):
        from reportlab.platypus import Paragraph
        self.bloques.append(Paragraph(texto, self.st["h"]))

    def texto(self, texto: str, estilo: str = "p"):
        from reportlab.platypus import Paragraph
        self.bloques.append(Paragraph(texto, self.st[estilo]))

    def espacio(self, alto: float = 6):
        from reportlab.platypus import Spacer
        self.bloques.append(Spacer(1, alto))

    def kpis(self, pares: list[tuple[str, str]], colores: dict[int, str] | None = None):
        """Fila de indicadores: [(título, valor), ...]"""
        from reportlab.platypus import Paragraph, Table, TableStyle
        from reportlab.lib.styles import ParagraphStyle
        colores = colores or {}
        celdas = []
        for i, (t, v) in enumerate(pares):
            ev = ParagraphStyle("kv", fontName=self.fb, fontSize=13, leading=15,
                                textColor=self.c.HexColor(colores.get(i, AZUL)))
            et = ParagraphStyle("kt", fontName=self.fb, fontSize=6.8, leading=8.5, textColor=self.c.HexColor("#5B6475"))
            celdas.append([Paragraph(t.upper(), et), Paragraph(v, ev)])
        ancho = (self.tamano[0] - 72) / max(1, len(pares))
        tabla = Table([[c for c in celdas]], colWidths=[ancho] * len(pares))
        tabla.setStyle(TableStyle([
            ("BOX", (0, 0), (-1, -1), 0.6, self.c.HexColor("#D5D9E0")),
            ("INNERGRID", (0, 0), (-1, -1), 0.6, self.c.HexColor("#D5D9E0")),
            ("BACKGROUND", (0, 0), (-1, -1), self.c.HexColor("#F7F8FB")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
        self.bloques.append(tabla)
        self.espacio(6)

    def pares(self, filas: list[tuple[str, str]], columnas: int = 2):
        """Datos de cabecera en dos columnas: «Cajero: Miguel Choque», «Local: Planta»..."""
        from reportlab.platypus import Paragraph, Table, TableStyle
        celdas, fila = [], []
        for k, v in filas:
            fila += [Paragraph(f"<b>{k}</b>", self.st["p"]), Paragraph(str(v), self.st["p"])]
            if len(fila) == columnas * 2:
                celdas.append(fila)
                fila = []
        if fila:
            celdas.append(fila + [""] * (columnas * 2 - len(fila)))
        ancho = self.tamano[0] - 72
        tabla = Table(celdas, colWidths=[ancho * 0.14, ancho * 0.36] * columnas)
        tabla.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), self.c.HexColor(CREMA)),
                                   ("BOX", (0, 0), (-1, -1), 0.6, self.c.HexColor("#E3DFD3")),
                                   ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5)]))
        self.bloques.append(tabla)
        self.espacio(6)

    def tabla(self, columnas: list[str], filas: list[list], anchos: list[float] | None = None,
              derecha: set[int] | None = None, total: list | None = None, resaltar=None, chica: bool = False):
        """Tabla con cabecera azul, filas alternadas y fila de totales opcional.
        resaltar: función fila → color de fondo (hex) o None."""
        from reportlab.platypus import Paragraph, Table, TableStyle
        derecha = derecha or set()
        est = self.st["pc" if chica or len(columnas) > 8 else "p"]
        from reportlab.lib.styles import ParagraphStyle
        est_d = ParagraphStyle("der", parent=est, alignment=2)
        est_h = ParagraphStyle("cab", parent=est, fontName=self.fb, textColor=self.c.white)
        est_hd = ParagraphStyle("cabd", parent=est_h, alignment=2)
        est_t = ParagraphStyle("tot", parent=est, fontName=self.fb)
        est_td = ParagraphStyle("totd", parent=est_t, alignment=2)

        def celda(v, i, e, ed):
            return Paragraph("" if v is None else str(v), ed if i in derecha else e)

        datos = [[celda(c, i, est_h, est_hd) for i, c in enumerate(columnas)]]
        datos += [[celda(v, i, est, est_d) for i, v in enumerate(f)] for f in filas]
        if total:
            datos.append([celda(v, i, est_t, est_td) for i, v in enumerate(total)])
        ancho = self.tamano[0] - 72
        if anchos:
            s = sum(anchos)
            anchos = [ancho * a / s for a in anchos]
        t = Table(datos, colWidths=anchos, repeatRows=1)
        estilo = [("BACKGROUND", (0, 0), (-1, 0), self.c.HexColor(AZUL)),
                  ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                  ("LINEBELOW", (0, 0), (-1, -1), 0.3, self.c.HexColor("#D5D9E0")),
                  ("TOPPADDING", (0, 0), (-1, -1), 2.2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.2)]
        for i in range(1, len(filas) + 1):
            color = resaltar(filas[i - 1]) if resaltar else None
            if color:
                estilo.append(("BACKGROUND", (0, i), (-1, i), self.c.HexColor(color)))
            elif i % 2 == 0:
                estilo.append(("BACKGROUND", (0, i), (-1, i), self.c.HexColor("#F4F6FA")))
        if total:
            estilo += [("BACKGROUND", (0, -1), (-1, -1), self.c.HexColor("#E9D8B2")),
                       ("LINEABOVE", (0, -1), (-1, -1), 0.8, self.c.HexColor(AZUL))]
        if not filas:
            datos.append([Paragraph("Sin registros en el periodo.", est)] + [""] * (len(columnas) - 1))
            estilo.append(("SPAN", (0, len(datos) - 1), (-1, len(datos) - 1)))
            t = Table(datos, colWidths=anchos, repeatRows=1)
        t.setStyle(estilo)
        self.bloques.append(t)
        self.espacio(6)

    def firmas(self, nombres: list[tuple[str, str]]):
        """Líneas de firma: [(nombre, cargo), ...]"""
        from reportlab.platypus import Paragraph, Table, TableStyle
        from reportlab.lib.styles import ParagraphStyle
        e = ParagraphStyle("f", fontName=self.fn, fontSize=8.5, leading=11, alignment=1)
        celdas = [Paragraph(f"________________________________<br/><b>{n}</b><br/>{c}", e) for n, c in nombres]
        t = Table([celdas], colWidths=[(self.tamano[0] - 72) / len(nombres)] * len(nombres))
        t.setStyle(TableStyle([("TOPPADDING", (0, 0), (-1, -1), 34)]))
        self.bloques.append(t)

    # ---------------------------------------------------------------- salida
    def _pagina(self, canv, doc):
        from reportlab.lib.utils import ImageReader
        w, h = self.tamano
        canv.saveState()
        canv.setFillColor(self.c.HexColor(AZUL))
        canv.rect(0, h - 10, w, 10, fill=1, stroke=0)
        canv.setFillColor(self.c.HexColor(DORADO))
        canv.rect(0, h - 13, w, 3, fill=1, stroke=0)
        logo = _logo_chico()
        if logo is not None:
            canv.drawImage(ImageReader(logo), 36, h - 72, 50, 50)
        e = config.EMPRESA
        canv.setFillColor(self.c.HexColor(AZUL))
        canv.setFont(self.fb, 12.5)
        canv.drawString(94, h - 36, e["razon_social"].upper())
        canv.setFont(self.fn, 7.8)
        canv.setFillColor(self.c.HexColor("#5B6475"))
        canv.drawString(94, h - 48, f"RUC {e['ruc']}  ·  {e['direccion']}")
        tel = e["whatsapp"]
        canv.drawString(94, h - 58, f"Tel. +51 {tel[:3]} {tel[3:6]} {tel[6:]}  ·  {e['correo']}")
        canv.setFillColor(self.c.HexColor(ROJO))
        canv.setFont(self.fb, 12)
        canv.drawRightString(w - 36, h - 36, self.titulo)
        canv.setFont(self.fn, 8)
        canv.setFillColor(self.c.HexColor("#5B6475"))
        canv.drawRightString(w - 36, h - 48, self.subtitulo)
        canv.setStrokeColor(self.c.HexColor("#D5D9E0"))
        canv.line(36, h - 78, w - 36, h - 78)
        # pie
        canv.line(36, 44, w - 36, 44)
        canv.setFont(self.fn, 7)
        canv.drawString(36, 34, f"Generado el {datetime.now():%d/%m/%Y %H:%M}"
                                + (f" por {self.generado_por}" if self.generado_por else "")
                                + "  ·  Sistema Integral de Ventas Quesos de Altura")
        canv.drawRightString(w - 36, 34, f"Página {doc.page}")
        canv.setFillColor(self.c.HexColor("#92400E"))
        tam = 7
        while tam > 5 and canv.stringWidth(NOTA_PRACTICA, self.fn, tam) > w - 72:
            tam -= 0.25
        canv.setFont(self.fn, tam)
        canv.drawCentredString(w / 2, 22, NOTA_PRACTICA)
        canv.restoreState()

    def bytes(self) -> bytes:
        from reportlab.platypus import SimpleDocTemplate
        buf = io.BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=self.tamano, leftMargin=36, rightMargin=36, topMargin=88,
                                bottomMargin=56, title=self.titulo, author=config.EMPRESA["razon_social"],
                                subject=self.subtitulo, creator="Sistema Integral de Ventas Quesos de Altura")
        doc.build(self.bloques or [], onFirstPage=self._pagina, onLaterPages=self._pagina)
        return buf.getvalue()


def _fecha(f: str | None) -> str:
    if not f:
        return "—"
    return f"{f[8:10]}/{f[5:7]}/{f[:4]}" + (f" {f[11:16]}" if len(f) > 10 else "")


def _periodo_txt(desde: str, hasta: str) -> str:
    return f"Del {_fecha(desde)} al {_fecha(hasta)}"


# ---------------------------------------------------------------------------
# 2.1 Reporte de turno
# ---------------------------------------------------------------------------
def pdf_turno(conn: sqlite3.Connection, id_turno: int, generado_por: str = "") -> bytes:
    d = detalle_turno(conn, id_turno)
    t, r = d["turno"], d["resumen"]
    estado = t["estado"]
    doc = Documento(f"CIERRE DE CAJA — TURNO N.° {id_turno}",
                    f"{t['local']} · {'Turno abierto (parcial)' if estado == 'ABIERTO' else 'Turno cerrado'}",
                    generado_por)
    doc.pares([("Caja", t["caja"]), ("Estado", estado),
               ("Responsable", f"{t['cajero']} ({t['usuario']})"), ("Cargo", t["cargo"]),
               ("Abrió la caja", t["abierto_por"] or t["cajero"]), ("Cerró la caja", t["cerrado_por"] or "—"),
               ("Apertura", _fecha(t["fecha_apertura"])), ("Cierre", _fecha(t["fecha_cierre"])),
               ("Fondo inicial", soles(t["monto_apertura"])),
               ("Cobró en el turno", ", ".join(d["cobraron"]) or "—")])
    dif = t["diferencia"] if estado == "CERRADO" else None
    color_dif = VERDE if dif is not None and abs(dif) < 0.01 else (ROJO if dif and dif < 0 else AZUL)
    doc.kpis([("Ventas emitidas", str(d["n_ventas"])), ("Total vendido", soles(d["total_ventas"])),
              ("Ticket promedio", soles(d["ticket_promedio"])), ("Anuladas", str(d["n_anuladas"])),
              ("Diferencia de caja", soles(dif) if dif is not None else "Pendiente")], {4: color_dif})
    doc.seccion("1. Movimiento de caja por medio de pago")
    filas = [["Fondo de apertura", soles(r["apertura"]), "", ""]]
    for fp in config.MEDIOS_PAGO:
        filas.append([f"Ventas en {ETIQUETA_PAGO[fp].lower()}", soles(r[f"ingreso_{fp}"]),
                      soles(r[f"egreso_{fp}"]), soles(r[f"ingreso_{fp}"] - r[f"egreso_{fp}"])])
    doc.tabla(["Concepto", "Ingresos", "Egresos / devoluciones", "Neto"], filas, [3, 1.4, 1.6, 1.4], {1, 2, 3},
              total=["Efectivo que debe haber en caja", "", "", soles(r["efectivo_teorico"])])
    doc.seccion("2. Arqueo físico")
    if d["arqueo"]:
        doc.tabla(["Denominación", "Tipo", "Cantidad", "Subtotal"],
                  [[f"S/ {a['denominacion']:,.2f}", "Billete" if a["denominacion"] >= 10 else "Moneda",
                    a["cantidad"], soles(a["subtotal"])] for a in d["arqueo"]], [2, 1.5, 1.2, 1.6], {2, 3},
                  total=["Total contado", "", "", soles(t["efectivo_contado"])])
        txt = ("CUADRA" if abs(dif) < 0.01 else ("SOBRANTE" if dif > 0 else "FALTANTE"))
        doc.texto(f"<b>Resultado:</b> teórico {soles(t['efectivo_teorico'])} · contado {soles(t['efectivo_contado'])}"
                  f" · diferencia <font color='{color_dif}'><b>{soles(dif)} ({txt})</b></font>"
                  + (f" · Justificación: {t['justificacion']}" if t["justificacion"] else ""))
    else:
        doc.texto("El turno sigue abierto: el arqueo se registra al cerrar la caja.", "nota")
    if d["egresos"]:
        doc.seccion("3. Egresos y devoluciones")
        doc.tabla(["Hora", "Concepto", "Medio", "Registró", "Monto"],
                  [[e["fecha"][11:16], e["concepto"], ETIQUETA_PAGO.get(e["forma_pago"], e["forma_pago"]),
                    e["registro"], soles(e["monto"])] for e in d["egresos"]], [1, 3.6, 1.4, 2, 1.3], {4},
                  total=["", "Total", "", "", soles(sum(e["monto"] for e in d["egresos"]))])
    doc.seccion(f"{4 if d['egresos'] else 3}. Comprobantes emitidos en el turno")
    doc.tabla(["Hora", "Comprobante", "Cliente", "Cobró", "Medio de pago", "Total", "Estado"],
              [[v["fecha"][11:16], v["comprobante"], v["cliente"][:34], v["cajero"].split()[0],
                ", ".join(ETIQUETA_PAGO.get(p.split(":")[0], p) for p in (v["pagos"] or "").split()),
                soles(v["total"]), v["estado"]] for v in d["ventas"]],
              [0.8, 1.7, 3.2, 1.2, 1.7, 1.3, 1.1], {5},
              total=["", "", f"{d['n_ventas']} emitidas · {d['n_anuladas']} anuladas", "", "",
                     soles(d["total_ventas"]), ""],
              resaltar=lambda f: "#FDEBEE" if f[6] == "ANULADA" else None, chica=True)
    doc.firmas([(t["cajero"], "Cajero(a) responsable del turno"), ("", "Encargado(a) / Gerencia — revisión")])
    return doc.bytes()


# ---------------------------------------------------------------------------
# 2.1b Movimientos de caja
# ---------------------------------------------------------------------------
def pdf_movimientos(conn, desde=None, hasta=None, id_usuario=None, id_tienda=None, id_caja=None,
                    generado_por="") -> bytes:
    desde, hasta = _rango(desde, hasta)
    filas = movimientos(conn, desde, hasta, id_usuario, id_tienda, id_caja)
    filtro = ""
    if id_usuario:
        filtro += " · " + (conn.execute("SELECT nombre FROM usuario WHERE id = ?", (id_usuario,)).fetchone() or ["—"])[0]
    if id_caja:
        filtro += " · " + sv.nombre_caja(conn, id_caja)
    doc = Documento("MOVIMIENTOS DE CAJA", _periodo_txt(desde, hasta) + filtro, generado_por, horizontal=True)
    cierres = [f for f in filas if f["tipo"] == "CIERRE"]
    doc.kpis([("Aperturas", str(sum(1 for f in filas if f["tipo"] == "APERTURA"))),
              ("Egresos", soles(sum(f["monto"] for f in filas if f["tipo"] == "EGRESO"))),
              ("Devoluciones", soles(sum(f["monto"] for f in filas if f["tipo"] == "DEVOLUCION"))),
              ("Cierres", str(len(cierres))),
              ("Faltantes", soles(sum(f["diferencia"] for f in cierres if (f["diferencia"] or 0) < -0.005))),
              ("Sobrantes", soles(sum(f["diferencia"] for f in cierres if (f["diferencia"] or 0) > 0.005)))],
             {4: ROJO})
    doc.tabla(["Fecha y hora", "Caja", "Turno", "Movimiento", "Detalle", "Responsable", "Registró", "Monto"],
              [[_fecha(f["fecha"]), f["caja"], f["turno"], TIPO_MOV[f["tipo"]], f["detalle"],
                f["responsable"], f["registro"], soles(f["monto"])] for f in filas],
              [1.5, 2.6, 0.7, 1.3, 4.6, 1.8, 1.8, 1.1], {2, 7},
              resaltar=lambda f: ("#FDEBEE" if "FALTANTE" in f[4] else "#FFF4E5" if f[3] in ("Egreso", "Devolución")
                                  else "#E8F5E9" if f[3] == "Apertura" else None), chica=True)
    doc.texto("Responsable = persona a cuyo nombre está la caja en ese turno. Registró = quien hizo el movimiento "
              "(por ejemplo, el encargado que abrió la caja para un cajero). Las ventas se resumen en el cierre.", "nota")
    return doc.bytes()


def excel_movimientos(conn, desde=None, hasta=None, id_usuario=None, id_tienda=None, id_caja=None) -> bytes:
    desde, hasta = _rango(desde, hasta)
    df = pd.DataFrame([{"Fecha": f["fecha"], "Local": f["local"], "Caja": f["caja"], "Turno": f["turno"],
                        "Movimiento": TIPO_MOV[f["tipo"]], "Detalle": f["detalle"], "Responsable": f["responsable"],
                        "Registró": f["registro"], "Monto": f["monto"], "Diferencia": f["diferencia"]
                        if f["tipo"] == "CIERRE" else None}
                       for f in movimientos(conn, desde, hasta, id_usuario, id_tienda, id_caja, 50000)])
    return _excel({"Movimientos de caja": df}, _periodo_txt(desde, hasta))


# ---------------------------------------------------------------------------
# 2.2 Desempeño por cajero
# ---------------------------------------------------------------------------
def pdf_cajeros(conn, desde=None, hasta=None, id_tienda=None, id_usuario=None, generado_por="") -> bytes:
    desde, hasta = _rango(desde, hasta)
    filas = resumen_cajeros(conn, desde, hasta, id_tienda, id_usuario)
    doc = Documento("DESEMPEÑO POR CAJERO", _periodo_txt(desde, hasta), generado_por, horizontal=True)
    tot = sum(f["total"] for f in filas)
    n = sum(f["ventas"] for f in filas)
    doc.kpis([("Personas que cobraron", str(len(filas))), ("Ventas emitidas", f"{n:,}"),
              ("Total vendido", soles(tot)), ("Ticket promedio", soles(tot / n if n else 0)),
              ("Anulaciones", str(sum(f["anuladas"] for f in filas))),
              ("Faltantes de caja", soles(sum(f["faltantes"] for f in filas)))], {5: ROJO})
    doc.seccion("Indicadores por persona")
    doc.tabla(["Cajero(a)", "Usuario", "Local", "Turnos", "Ventas", "Total vendido", "Ticket prom.", "Descuentos",
               "Anuladas", "Faltantes", "Sobrantes", "Descua­dres"],
              [[f["nombre"], f["username"], f["local"], f["turnos"], f"{f['ventas']:,}", soles(f["total"]),
                soles(f["ticket"]), soles(f["descuentos"]), f"{f['anuladas']} ({soles(f['monto_anulado'])})",
                soles(f["faltantes"]), soles(f["sobrantes"]), f["descuadres"]] for f in filas],
              [2.4, 1.4, 1.8, 0.9, 0.9, 1.4, 1.2, 1.2, 1.5, 1.1, 1.1, 1.2], {3, 4, 5, 6, 7, 9, 10, 11},
              total=["Total", "", "", sum(f["turnos"] for f in filas), f"{n:,}", soles(tot), "",
                     soles(sum(f["descuentos"] for f in filas)), str(sum(f["anuladas"] for f in filas)),
                     soles(sum(f["faltantes"] for f in filas)), soles(sum(f["sobrantes"] for f in filas)),
                     sum(f["descuadres"] for f in filas)],
              resaltar=lambda f: "#FFF4E5" if f[11] else None)
    doc.seccion("Cobros por medio de pago")
    doc.tabla(["Cajero(a)"] + [ETIQUETA_PAGO[fp] for fp in config.MEDIOS_PAGO],
              [[f["nombre"]] + [soles(f[f"pago_{fp}"]) for fp in config.MEDIOS_PAGO] for f in filas],
              [3] + [1.5] * len(config.MEDIOS_PAGO), set(range(1, len(config.MEDIOS_PAGO) + 1)),
              total=["Total"] + [soles(sum(f[f"pago_{fp}"] for f in filas)) for fp in config.MEDIOS_PAGO])
    doc.texto("Faltantes y sobrantes provienen de los arqueos registrados al cerrar cada turno. Un descuadre es un "
              "turno cuya diferencia fue de S/ 0.10 o más; las menores son redondeo de céntimos (moneda mínima S/ 0.10).", "nota")
    return doc.bytes()


# ---------------------------------------------------------------------------
# 2.3 Ventas
# ---------------------------------------------------------------------------
def pdf_ventas(conn, desde=None, hasta=None, id_usuario=None, id_tienda=None, texto="", generado_por="") -> bytes:
    desde, hasta = _rango(desde, hasta)
    filas = ventas(conn, desde, hasta, id_usuario, id_tienda, texto)
    quien = ""
    if id_usuario:
        u = conn.execute("SELECT nombre FROM usuario WHERE id = ?", (id_usuario,)).fetchone()
        quien = f" · Cajero(a): {u[0]}" if u else ""
    doc = Documento("REGISTRO DE VENTAS", _periodo_txt(desde, hasta) + quien, generado_por, horizontal=True)
    emit = [f for f in filas if f["estado"] == "EMITIDA"]
    tot = sum(f["total"] for f in emit)
    doc.kpis([("Comprobantes", f"{len(filas):,}"), ("Emitidos", f"{len(emit):,}"),
              ("Anulados", f"{len(filas) - len(emit):,}"), ("Base imponible", soles(sum(f["subtotal"] for f in emit))),
              ("IGV", soles(sum(f["igv"] for f in emit))), ("Total vendido", soles(tot))])
    doc.tabla(["Fecha", "Comprobante", "Cliente", "Doc.", "Local", "Cobró", "Vendedor", "Medio de pago", "Total",
               "Estado"],
              [[_fecha(f["fecha"]), f["comprobante"], f["cliente"][:30], f["doc"], f["local"][:18],
                f["cajero"], f["vendedor"], f["pagos"], soles(f["total"]), f["estado"]] for f in filas],
              [1.5, 1.6, 2.8, 1.2, 1.6, 1.9, 1.9, 1.6, 1.2, 1], {8},
              total=["", "", f"{len(emit):,} emitidos", "", "", "", "", "", soles(tot), ""],
              resaltar=lambda f: "#FDEBEE" if f[9] == "ANULADA" else None, chica=True)
    return doc.bytes()


# ---------------------------------------------------------------------------
# 2.4 Cierre mensual
# ---------------------------------------------------------------------------
def pdf_cierre(conn, periodo: str, generado_por: str = "") -> bytes:
    c = sv.cierre_mensual(conn, periodo)
    doc = Documento("CIERRE MENSUAL DE CAJA", f"Periodo {periodo[5:7]}/{periodo[:4]}"
                    + (f" · al día {c['dias']} de {c['dias_mes']} (egresos prorrateados {c['prorrateo']:.0%})"
                       if c["prorrateo"] < 1 else ""), generado_por)
    doc.kpis([("Ventas cobradas", soles(c["ventas_cobradas"])), ("Flujo neto", soles(c["flujo_neto"])),
              ("Kg vendidos", f"{c['kg_vendidos']:,.1f}"), ("Avance meta kg", f"{c['avance_kg']:.1f} %"),
              ("Avance meta ventas", f"{c['avance_ventas']:.1f} %")],
             {1: VERDE if c["flujo_neto"] >= 0 else ROJO})
    doc.seccion("Flujo de caja del periodo")
    filas = [["Ventas cobradas (todos los medios de pago)", soles(c["ventas_cobradas"])]]
    filas += [[f"(−) {k}", soles(-v)] for k, v in c["egresos"].items()]
    doc.tabla(["Concepto", "Importe"], filas, [5, 1.6], {1}, total=["FLUJO NETO DEL PERIODO", soles(c["flujo_neto"])])
    doc.seccion("Producción y metas del plan")
    p = config.PLAN
    doc.tabla(["Indicador", "Resultado", "Meta del plan"],
              [["Kg vendidos", f"{c['kg_vendidos']:,.1f}", f"{p['meta_kg_mes']:,} kg/mes"],
               ["Ventas cobradas", soles(c["ventas_cobradas"]), soles(p["meta_ventas_mes"]) + "/mes"],
               ["Kg producidos", f"{c['kg_producidos']:,.1f}", "—"],
               ["Leche procesada (L)", f"{c['litros_leche']:,}", "12.5 L por kg"],
               ["Suero devuelto a ganaderos (L)", f"{c['suero_litros']:,.0f}", "—"]],
              [3, 2, 2], {1, 2})
    doc.seccion("Ventas por cajero en el mes")
    anio, mes = periodo.split("-")
    import calendar
    fin = f"{periodo}-{calendar.monthrange(int(anio), int(mes))[1]:02d}"
    caj = resumen_cajeros(conn, f"{periodo}-01", fin)
    doc.tabla(["Cajero(a)", "Local", "Ventas", "Total", "Faltantes", "Sobrantes"],
              [[f["nombre"], f["local"], f"{f['ventas']:,}", soles(f["total"]), soles(f["faltantes"]),
                soles(f["sobrantes"])] for f in caj], [3, 2, 1, 1.6, 1.3, 1.3], {2, 3, 4, 5})
    doc.texto("Egresos fijos según la hoja 6.Costos, la Tabla 11, la hoja Deuda y el 9. EGYP del modelo financiero.",
              "nota")
    doc.firmas([(config.GERENTE_NOMBRE, "Gerente-administrador"), ("", "Contabilidad")])
    return doc.bytes()


# ---------------------------------------------------------------------------
# 2.5 Inventario y 2.6 Bitácora
# ---------------------------------------------------------------------------
def pdf_inventario(conn, id_tienda=None, generado_por="") -> bytes:
    filas = inventario(conn, id_tienda)
    local = ""
    if id_tienda:
        local = conn.execute("SELECT nombre FROM tienda WHERE id = ?", (id_tienda,)).fetchone()[0]
    doc = Documento("INVENTARIO VALORIZADO", f"Al {datetime.now():%d/%m/%Y %H:%M}" + (f" · {local}" if local else ""),
                    generado_por)
    doc.kpis([("SKU con stock", str(sum(1 for f in filas if f["stock"] > 0))),
              ("Por reponer", str(sum(1 for f in filas if f["estado"] == "REPONER"))),
              ("Agotados", str(sum(1 for f in filas if f["estado"] == "AGOTADO"))),
              ("Valor del inventario", soles(sum(f["valor"] for f in filas)))], {1: "#B45309", 2: ROJO})
    doc.tabla(["Local", "Línea", "SKU", "Producto", "Stock", "Mínimo", "Costo", "Valor", "Estado"],
              [[f["local"][:20], f["linea"], f["sku"], f"{f['producto'][:30]} {f['presentacion']}", f["stock"],
                f["minimo"], soles(f["costo"]), soles(f["valor"]), f["estado"]] for f in filas],
              [1.8, 0.9, 1.7, 3.2, 0.8, 0.8, 1.1, 1.2, 1], {4, 5, 6, 7},
              total=["", "", "", "Total", sum(f["stock"] for f in filas), "", "", soles(sum(f["valor"] for f in filas)),
                     ""],
              resaltar=lambda f: "#FDEBEE" if f[8] == "AGOTADO" else ("#FFF4E5" if f[8] == "REPONER" else None),
              chica=True)
    return doc.bytes()


def pdf_bitacora(conn, desde=None, hasta=None, id_usuario=None, modulo=None, texto="", generado_por="") -> bytes:
    desde, hasta = _rango(desde, hasta)
    filas = bitacora.consultar(conn, desde, hasta, id_usuario, modulo, texto, limite=3000)
    doc = Documento("BITÁCORA DE ACTIVIDADES", _periodo_txt(desde, hasta) + (f" · {modulo}" if modulo else ""),
                    generado_por, horizontal=True)
    personas = {f["usuario"] for f in filas}
    doc.kpis([("Eventos", f"{len(filas):,}"), ("Personas", str(len(personas))),
              ("Desde el portal web", str(sum(1 for f in filas if f["origen"] == "WEB"))),
              ("Accesos fallidos", str(sum(1 for f in filas if f["accion"] == "LOGIN_FALLIDO")))], {3: ROJO})
    doc.tabla(["Fecha y hora", "Persona", "Usuario", "Rol", "Local", "Módulo", "Acción", "Detalle", "Origen"],
              [[_fecha(f["fecha"]) + f["fecha"][16:19], f["nombre"] or "—", f["usuario"], (f["rol"] or "").title(),
                (f["local"] or "—")[:18], f["modulo"], bitacora.etiqueta(f["accion"]), f["detalle"] or "",
                f["origen"].title()] for f in filas],
              [1.6, 2, 1.3, 1, 1.4, 1.1, 1.6, 4.4, 0.9], set(),
              resaltar=lambda f: "#FDEBEE" if f[6] in ("Intento de acceso fallido", "Anuló una venta") else None,
              chica=True)
    return doc.bytes()


# ===========================================================================
# 3. EXCEL
# ===========================================================================
def _excel(hojas: dict[str, pd.DataFrame], titulo: str) -> bytes:
    """Libro con una hoja por tabla: cabecera azul, columnas ajustadas, filtros y paneles inmovilizados."""
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        for nombre, df in hojas.items():
            df.to_excel(xw, sheet_name=nombre[:31], index=False, startrow=2)
            ws = xw.sheets[nombre[:31]]
            from openpyxl.styles import Alignment, Font, PatternFill
            ws["A1"] = f"{config.EMPRESA['razon_social']} — {titulo} — {nombre}"
            ws["A1"].font = Font(bold=True, size=12, color="1B2A4A")
            ws["A2"] = f"Generado el {datetime.now():%d/%m/%Y %H:%M}. {NOTA_PRACTICA}"
            ws["A2"].font = Font(italic=True, size=8, color="5B6475")
            for c in ws[3]:
                c.font = Font(bold=True, color="FFFFFF")
                c.fill = PatternFill("solid", fgColor="1B2A4A")
                c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            for i, col in enumerate(df.columns, start=1):
                largo = max([len(str(col))] + [len(str(v)) for v in df[col].head(300)])
                ws.column_dimensions[ws.cell(3, i).column_letter].width = min(max(10, largo + 2), 48)
                if pd.api.types.is_float_dtype(df[col]):
                    for fila in ws.iter_rows(min_row=4, min_col=i, max_col=i):
                        for c in fila:
                            c.number_format = '#,##0.00'
            ws.freeze_panes = "A4"
            if len(df):
                ws.auto_filter.ref = f"A3:{ws.cell(3, len(df.columns)).column_letter}{len(df) + 3}"
    return buf.getvalue()


def excel_turno(conn, id_turno: int) -> bytes:
    d = detalle_turno(conn, id_turno)
    t, r = d["turno"], d["resumen"]
    cab = pd.DataFrame([("Turno", id_turno), ("Caja", t["caja"]), ("Responsable", f"{t['cajero']} ({t['usuario']})"),
                        ("Abrió la caja", t["abierto_por"] or t["cajero"]), ("Cerró la caja", t["cerrado_por"] or ""),
                        ("Local", t["local"]),
                        ("Apertura", t["fecha_apertura"]), ("Cierre", t["fecha_cierre"] or "abierto"),
                        ("Fondo inicial", t["monto_apertura"]), ("Efectivo teórico", r["efectivo_teorico"]),
                        ("Efectivo contado", t["efectivo_contado"]), ("Diferencia", t["diferencia"]),
                        ("Justificación", t["justificacion"] or ""), ("Ventas emitidas", d["n_ventas"]),
                        ("Total vendido", d["total_ventas"])], columns=["Concepto", "Valor"])
    vts = pd.DataFrame([{"Fecha": v["fecha"], "Comprobante": v["comprobante"], "Cliente": v["cliente"],
                         "Cobró": v["cajero"], "Pagos": v["pagos"], "Descuento": v["descuento"], "Total": v["total"],
                         "Estado": v["estado"]} for v in d["ventas"]])
    arq = pd.DataFrame([{"Denominación": a["denominacion"], "Cantidad": a["cantidad"], "Subtotal": a["subtotal"]}
                        for a in d["arqueo"]])
    eg = pd.DataFrame([{"Fecha": e["fecha"], "Concepto": e["concepto"], "Medio": e["forma_pago"],
                        "Registró": e["registro"], "Monto": e["monto"]}
                       for e in d["egresos"]])
    return _excel({"Turno": cab, "Comprobantes": vts, "Arqueo": arq, "Egresos": eg}, f"Turno {id_turno}")


def excel_cajeros(conn, desde=None, hasta=None, id_tienda=None, id_usuario=None) -> bytes:
    desde, hasta = _rango(desde, hasta)
    res = pd.DataFrame([{"Cajero(a)": f["nombre"], "Usuario": f["username"], "Cargo": f["cargo"], "Local": f["local"],
                         "Turnos": f["turnos"], "Ventas": f["ventas"], "Total vendido": f["total"],
                         "Ticket promedio": f["ticket"], "Descuentos": f["descuentos"], "Anuladas": f["anuladas"],
                         "Monto anulado": f["monto_anulado"], "Faltantes": f["faltantes"], "Sobrantes": f["sobrantes"],
                         "Turnos con descuadre": f["descuadres"],
                         **{ETIQUETA_PAGO[fp]: f[f"pago_{fp}"] for fp in config.MEDIOS_PAGO}}
                        for f in resumen_cajeros(conn, desde, hasta, id_tienda, id_usuario)])
    tur = pd.DataFrame([{"Turno": t["id"], "Caja": t["caja"], "Cajero(a)": t["cajero"], "Abrió": t["abierto_por"],
                         "Cerró": t["cerrado_por"], "Local": t["local"], "Apertura": t["fecha_apertura"],
                         "Cierre": t["fecha_cierre"], "Estado": t["estado"], "Ventas": t["n_ventas"],
                         "Total": round(t["total_ventas"], 2), "Teórico": t["efectivo_teorico"],
                         "Contado": t["efectivo_contado"], "Diferencia": t["diferencia"],
                         "Justificación": t["justificacion"]}
                        for t in turnos(conn, desde, hasta, id_usuario, id_tienda, 5000)])
    return _excel({"Resumen por cajero": res, "Turnos": tur}, _periodo_txt(desde, hasta))


def excel_ventas(conn, desde=None, hasta=None, id_usuario=None, id_tienda=None, texto="") -> bytes:
    desde, hasta = _rango(desde, hasta)
    df = pd.DataFrame([{"Fecha": f["fecha"], "Comprobante": f["comprobante"], "Tipo": f["tipo"], "Cliente": f["cliente"],
                        "Doc.": f["doc"], "Local": f["local"], "Cobró (cajero)": f["cajero"],
                        "Usuario": f["usuario_cajero"], "Vendedor": f["vendedor"], "Turno": f["turno"],
                        "Medio de pago": f["pagos"], "Base imponible": f["subtotal"], "IGV": f["igv"],
                        "Descuento": f["descuento"], "Total": f["total"], "Estado": f["estado"],
                        "SUNAT": f["estado_sunat"], "Origen": f["origen"]}
                       for f in ventas(conn, desde, hasta, id_usuario, id_tienda, texto, limite=50000)])
    return _excel({"Ventas": df}, _periodo_txt(desde, hasta))


def excel_cierre(conn, periodo: str) -> bytes:
    c = sv.cierre_mensual(conn, periodo)
    filas = [("Ventas cobradas", c["ventas_cobradas"])] + [(f"(−) {k}", -v) for k, v in c["egresos"].items()]
    filas += [("Flujo neto del periodo", c["flujo_neto"]), ("Kg vendidos", c["kg_vendidos"]),
              ("Kg producidos", c["kg_producidos"]), ("Leche procesada (L)", c["litros_leche"]),
              ("Suero generado (L)", c["suero_litros"]), ("Avance meta kg (%)", c["avance_kg"]),
              ("Avance meta ventas (%)", c["avance_ventas"])]
    return _excel({"Cierre": pd.DataFrame(filas, columns=["Concepto", "Valor"])}, f"Cierre {periodo}")


def excel_inventario(conn, id_tienda=None) -> bytes:
    df = pd.DataFrame([{"Local": f["local"], "Línea": f["linea"], "SKU": f["sku"], "Producto": f["producto"],
                        "Presentación": f["presentacion"], "Variedad": f["variedad"], "Stock": f["stock"],
                        "Mínimo": f["minimo"], "Costo promedio": f["costo"], "Valor": f["valor"],
                        "Estado": f["estado"]} for f in inventario(conn, id_tienda)])
    return _excel({"Inventario": df}, "Inventario valorizado")


def excel_bitacora(conn, desde=None, hasta=None, id_usuario=None, modulo=None, texto="") -> bytes:
    desde, hasta = _rango(desde, hasta)
    df = pd.DataFrame([{"Fecha": f["fecha"], "Persona": f["nombre"], "Usuario": f["usuario"], "Rol": f["rol"],
                        "Local": f["local"], "Módulo": f["modulo"], "Acción": bitacora.etiqueta(f["accion"]),
                        "Detalle": f["detalle"], "Origen": f["origen"]}
                       for f in bitacora.consultar(conn, desde, hasta, id_usuario, modulo, texto, limite=50000)])
    return _excel({"Bitácora": df}, _periodo_txt(desde, hasta))


# ===========================================================================
# 4. PUNTO ÚNICO: generar(tipo, formato, parámetros) → (nombre de archivo, contenido)
# ===========================================================================
def _int(x):
    try:
        return int(x) if x not in (None, "", "0") else None
    except (TypeError, ValueError):
        return None


def generar(conn: sqlite3.Connection, tipo: str, formato: str = "pdf", p: dict | None = None,
            generado_por: str = "", guardar: bool = True) -> tuple[str, bytes]:
    """
    Genera un reporte y lo guarda en reportes/. p (parámetros): desde, hasta, id_usuario, id_tienda, id_turno,
    periodo, modulo, texto. Devuelve (nombre_de_archivo, bytes). Queda constancia en la bitácora.
    """
    p = dict(p or {})
    formato = (formato or "pdf").lower()
    if tipo not in REPORTES:
        raise sv.ErrorNegocio("Reporte desconocido.")
    if formato not in ("pdf", "xlsx"):
        raise sv.ErrorNegocio("Formato no válido: use pdf o xlsx.")
    desde, hasta = _rango(p.get("desde"), p.get("hasta"))
    u, t = _int(p.get("id_usuario")), _int(p.get("id_tienda"))
    sello = datetime.now().strftime("%Y%m%d_%H%M")
    if tipo == "turno":
        id_turno = _int(p.get("id_turno"))
        if not id_turno:
            raise sv.ErrorNegocio("Indique el turno.")
        datos = pdf_turno(conn, id_turno, generado_por) if formato == "pdf" else excel_turno(conn, id_turno)
        base = f"Cierre_caja_turno_{id_turno}"
    elif tipo == "movimientos":
        caja = _int(p.get("id_caja"))
        datos = (pdf_movimientos(conn, desde, hasta, u, t, caja, generado_por) if formato == "pdf"
                 else excel_movimientos(conn, desde, hasta, u, t, caja))
        base = f"Movimientos_caja_{desde}_a_{hasta}"
    elif tipo == "cajeros":
        datos = (pdf_cajeros(conn, desde, hasta, t, u, generado_por) if formato == "pdf"
                 else excel_cajeros(conn, desde, hasta, t, u))
        base = f"Desempeno_cajeros_{desde}_a_{hasta}"
    elif tipo == "ventas":
        datos = (pdf_ventas(conn, desde, hasta, u, t, p.get("texto", ""), generado_por) if formato == "pdf"
                 else excel_ventas(conn, desde, hasta, u, t, p.get("texto", "")))
        base = f"Ventas_{desde}_a_{hasta}"
    elif tipo == "cierre":
        periodo = (p.get("periodo") or conn.execute("SELECT MAX(substr(fecha, 1, 7)) FROM venta").fetchone()[0]
                   or date.today().strftime("%Y-%m"))[:7]
        datos = pdf_cierre(conn, periodo, generado_por) if formato == "pdf" else excel_cierre(conn, periodo)
        base = f"Cierre_mensual_{periodo}"
    elif tipo == "inventario":
        datos = pdf_inventario(conn, t, generado_por) if formato == "pdf" else excel_inventario(conn, t)
        base = f"Inventario_{sello}"
    else:
        datos = (pdf_bitacora(conn, desde, hasta, u, p.get("modulo"), p.get("texto", ""), generado_por)
                 if formato == "pdf" else excel_bitacora(conn, desde, hasta, u, p.get("modulo"), p.get("texto", "")))
        base = f"Bitacora_{desde}_a_{hasta}"
    nombre = f"{base}.{formato}"
    if guardar:
        config.REPORTES_DIR.mkdir(parents=True, exist_ok=True)
        (config.REPORTES_DIR / nombre).write_bytes(datos)
    bitacora.registrar(conn, "Reportes", "REPORTE", f"{REPORTES[tipo]} · {nombre}")
    return nombre, datos


def guardar_archivo(nombre: str, datos: bytes) -> Path:
    ruta = config.REPORTES_DIR / nombre
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_bytes(datos)
    return ruta


__all__ = ["REPORTES", "ROLES_REPORTE", "ventas", "turnos", "detalle_turno", "resumen_cajeros", "inventario",
           "generar", "guardar_archivo", "Documento", "ahora"]
