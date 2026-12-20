"""
analytics.py — Inteligencia de negocios de Quesos de Altura S.A.C. (pandas)

Cada función responde UNA pregunta del gerente y devuelve un DataFrame o un diccionario.
La interfaz (dashboard) y el reporte Excel consumen estas mismas funciones: una sola
fuente de verdad para los indicadores.

Equivalencias con lo visto en Excel (Semanas 1–5):
    pd.merge()        ≈ BUSCARV / BUSCARX
    df.groupby().agg  ≈ SUMAR.SI.CONJUNTO / CONTAR.SI.CONJUNTO
    pd.pivot_table()  ≈ tabla dinámica
    pd.qcut()         ≈ percentiles para segmentar (RFM)
"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

import config


def _rango(desde: str | date, hasta: str | date) -> tuple[str, str]:
    """Convierte el rango [desde, hasta] (inclusive) a límites de texto ISO: fecha >= d AND fecha < h+1."""
    d = pd.Timestamp(desde).strftime("%Y-%m-%d")
    h = (pd.Timestamp(hasta) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    return d, h


def fecha_maxima(conn: sqlite3.Connection) -> date:
    """Última fecha con ventas (el dashboard se ancla aquí y no en el reloj del sistema)."""
    f = conn.execute("SELECT MAX(fecha) FROM venta").fetchone()[0]
    return datetime.strptime(f[:10], "%Y-%m-%d").date() if f else date.today()


def df_ventas(conn: sqlite3.Connection, desde, hasta, incluir_anuladas: bool = False) -> pd.DataFrame:
    """Una fila por venta (ticket) con tienda, vendedor, cliente y margen."""
    d, h = _rango(desde, hasta)
    filtro = "" if incluir_anuladas else "AND v.estado = 'EMITIDA'"
    df = pd.read_sql(f"""
        SELECT v.id, v.fecha, t.nombre AS tienda, u.nombre AS vendedor, v.id_vendedor,
               c.id AS id_cliente, c.nombre AS cliente, c.tipo_doc, c.nro_doc,
               v.tipo_comprobante, v.subtotal, v.igv, v.descuento, v.total, v.costo_total, v.estado
        FROM venta v JOIN tienda t ON t.id = v.id_tienda
        JOIN empleado e ON e.id = v.id_vendedor JOIN usuario u ON u.id = e.id_usuario
        JOIN cliente c ON c.id = v.id_cliente
        WHERE v.fecha >= ? AND v.fecha < ? {filtro} ORDER BY v.id""", conn, params=(d, h))
    df["fecha"] = pd.to_datetime(df["fecha"])
    df["margen"] = df["subtotal"] - df["costo_total"]
    return df


def df_detalle(conn: sqlite3.Connection, desde, hasta) -> pd.DataFrame:
    """Una fila por línea vendida con producto, categoría, presentación, variedad, kilos y margen."""
    d, h = _rango(desde, hasta)
    df = pd.read_sql("""
        SELECT v.fecha, t.nombre AS tienda, p.codigo, p.nombre AS producto, c.nombre AS categoria, c.linea,
               va.sku, va.presentacion, va.variedad, d.cantidad, d.valor_venta, d.igv, d.importe,
               d.cantidad * d.costo_unit AS costo
        FROM venta_detalle d JOIN venta v ON v.id = d.id_venta
        JOIN tienda t ON t.id = v.id_tienda JOIN variante va ON va.id = d.id_variante
        JOIN producto p ON p.id = va.id_producto JOIN categoria c ON c.id = p.id_categoria
        WHERE v.estado = 'EMITIDA' AND v.fecha >= ? AND v.fecha < ? ORDER BY v.id, d.id""", conn, params=(d, h))
    df["fecha"] = pd.to_datetime(df["fecha"])
    df["kg"] = df["cantidad"] * df["presentacion"].map(config.kg_por_unidad)
    df["margen"] = df["valor_venta"] - df["costo"]
    return df


def kpis(conn: sqlite3.Connection, desde, hasta) -> dict:
    """Indicadores del periodo y su variación frente al periodo anterior de igual duración."""
    d0, h0 = pd.Timestamp(desde), pd.Timestamp(hasta)
    dias = (h0 - d0).days + 1
    prev_h = d0 - pd.Timedelta(days=1)
    prev_d = prev_h - pd.Timedelta(days=dias - 1)

    def calc(a, b):
        v = df_ventas(conn, a, b)
        ventas, base, costo = v["total"].sum(), v["subtotal"].sum(), v["costo_total"].sum()
        kg = df_detalle(conn, a, b)["kg"].sum()
        return {"ventas": round(float(ventas), 2), "base": round(float(base), 2), "igv": round(float(v["igv"].sum()), 2),
                "kg": round(float(kg), 1),
                "tickets": int(len(v)), "ticket_promedio": round(float(ventas) / len(v), 2) if len(v) else 0.0,
                "margen": round(float(base - costo), 2),
                "margen_pct": round(float((base - costo) / base * 100), 1) if base else 0.0}

    act, ant = calc(d0, h0), calc(prev_d, prev_h)
    var = {k: (round((act[k] - ant[k]) / ant[k] * 100, 1) if ant[k] else None) for k in act}
    stock_critico = conn.execute("""SELECT COUNT(*) FROM stock s JOIN variante v ON v.id = s.id_variante
                                    WHERE v.activo = 1 AND s.cantidad <= v.stock_minimo""").fetchone()[0]
    return {"actual": act, "anterior": ant, "variacion": var, "stock_critico": stock_critico,
            "periodo": (d0.date(), h0.date()), "periodo_anterior": (prev_d.date(), prev_h.date())}


def kpis_periodo(conn: sqlite3.Connection, desde, hasta) -> dict:
    """
    Los mismos indicadores que kpis()["actual"], pero sumados en la base: solo viajan los totales.

    Con la base en la nube cada fila descargada cuesta: kpis() trae todas las ventas de dos periodos para sumarlas
    en la PC. Aquí la base devuelve dos filas pequeñas. Mismas tablas, uniones y filtros que df_ventas/df_detalle.
    """
    d, h = _rango(desde, hasta)
    n, ventas, base, costo, igv = conn.execute("""
        SELECT COUNT(*), COALESCE(SUM(v.total), 0), COALESCE(SUM(v.subtotal), 0), COALESCE(SUM(v.costo_total), 0),
               COALESCE(SUM(v.igv), 0)
        FROM venta v JOIN tienda t ON t.id = v.id_tienda
        JOIN empleado e ON e.id = v.id_vendedor JOIN usuario u ON u.id = e.id_usuario
        JOIN cliente c ON c.id = v.id_cliente
        WHERE v.fecha >= ? AND v.fecha < ? AND v.estado = 'EMITIDA'""", (d, h)).fetchone()
    from decimal import ROUND_HALF_UP, Decimal
    kg = sum(Decimal(str(q or 0)) * Decimal(str(config.kg_por_unidad(pres))) for pres, q in conn.execute("""
        SELECT va.presentacion, SUM(d.cantidad)
        FROM venta_detalle d JOIN venta v ON v.id = d.id_venta
        JOIN tienda t ON t.id = v.id_tienda JOIN variante va ON va.id = d.id_variante
        JOIN producto p ON p.id = va.id_producto JOIN categoria c ON c.id = p.id_categoria
        WHERE v.estado = 'EMITIDA' AND v.fecha >= ? AND v.fecha < ? GROUP BY va.presentacion""", (d, h)))
    ventas, base, costo = float(ventas), float(base), float(costo)
    kg = float(Decimal(kg).quantize(Decimal("0.1"), ROUND_HALF_UP))    # exacto: sin el ruido de sumar decimales
    return {"ventas": round(ventas, 2), "base": round(base, 2), "igv": round(float(igv), 2), "kg": kg,
            "tickets": int(n), "ticket_promedio": round(ventas / n, 2) if n else 0.0,
            "margen": round(base - costo, 2), "margen_pct": round((base - costo) / base * 100, 1) if base else 0.0}


def serie_temporal(conn: sqlite3.Connection, desde, hasta, nivel: str = "D") -> pd.DataFrame:
    """Ventas agregadas por día (D), mes (M) o año (A), con margen bruto."""
    v = df_ventas(conn, desde, hasta)
    clave = {"D": v["fecha"].dt.strftime("%Y-%m-%d"), "M": v["fecha"].dt.strftime("%Y-%m"),
             "A": v["fecha"].dt.strftime("%Y")}[nivel]
    g = v.groupby(clave).agg(tickets=("id", "count"), ventas=("total", "sum"), base=("subtotal", "sum"),
                             igv=("igv", "sum"), costo=("costo_total", "sum")).reset_index()
    g = g.rename(columns={g.columns[0]: "periodo"})
    g["margen"] = g["base"] - g["costo"]
    g["margen_pct"] = np.where(g["base"] > 0, g["margen"] / g["base"] * 100, 0)
    return g.round(2)


def comparativo_anual_mensual(conn: sqlite3.Connection) -> pd.DataFrame:
    """Tabla mes × año (ventas totales): la comparación interanual que pide el gerente."""
    v = df_ventas(conn, "2000-01-01", "2100-12-31")
    v["anio"], v["mes"] = v["fecha"].dt.year, v["fecha"].dt.month
    return v.pivot_table(index="mes", columns="anio", values="total", aggfunc="sum").round(2)


def ventas_por(conn: sqlite3.Connection, desde, hasta, campo: str) -> pd.DataFrame:
    """Ventas, unidades y margen agrupados por categoría, línea, presentacion, variedad, tienda o producto."""
    d = df_detalle(conn, desde, hasta)
    g = d.groupby(campo).agg(unidades=("cantidad", "sum"), ventas=("importe", "sum"),
                             base=("valor_venta", "sum"), margen=("margen", "sum")).reset_index()
    g["margen_pct"] = np.where(g["base"] > 0, g["margen"] / g["base"] * 100, 0)
    return g.sort_values("ventas", ascending=False).round(2)


def medios_pago(conn: sqlite3.Connection, desde, hasta) -> pd.DataFrame:
    """Monto, número de ventas y participación por medio de pago (efectivo, Yape/Plin, tarjeta, transferencia)."""
    d, h = _rango(desde, hasta)
    df = pd.read_sql("""SELECT p.forma_pago, SUM(p.monto) AS monto, COUNT(DISTINCT p.id_venta) AS ventas
                        FROM pago p JOIN venta v ON v.id = p.id_venta
                        WHERE v.estado = 'EMITIDA' AND v.fecha >= ? AND v.fecha < ?
                        GROUP BY p.forma_pago ORDER BY monto DESC""", conn, params=(d, h))
    df["participacion"] = (df["monto"] / df["monto"].sum() * 100).round(1) if len(df) else 0
    return df.round(2)


def rotacion(conn: sqlite3.Connection, desde, hasta) -> pd.DataFrame:
    """
    Rotación por variante (SKU): unidades vendidas, stock actual, días de cobertura y clase.
        cobertura (días) = stock actual / venta diaria promedio
        Alta  rotación → tercio superior de unidades vendidas
        Baja  rotación → tercio inferior o sin ventas → candidatas a promoción antes de su vida útil
    """
    d0, h0 = pd.Timestamp(desde), pd.Timestamp(hasta)
    dias = max((h0 - d0).days + 1, 1)
    det = df_detalle(conn, desde, hasta).groupby("sku")["cantidad"].sum()
    base = pd.read_sql("""
        SELECT va.sku, p.nombre AS producto, c.nombre AS categoria, va.presentacion, va.variedad, va.precio_venta,
               va.costo_promedio, COALESCE(SUM(s.cantidad), 0) AS stock,
               (SELECT MAX(m.fecha) FROM movimiento_inv m WHERE m.id_variante = va.id AND m.tipo = 'SALIDA_VENTA') AS ultima_venta
        FROM variante va JOIN producto p ON p.id = va.id_producto JOIN categoria c ON c.id = p.id_categoria
        LEFT JOIN stock s ON s.id_variante = va.id
        WHERE va.activo = 1 AND c.linea <> 'Insumos' GROUP BY va.id, p.nombre, c.nombre""", conn)
    base["unidades"] = base["sku"].map(det).fillna(0).astype(int)
    base["venta_diaria"] = base["unidades"] / dias
    base["cobertura_dias"] = np.where(base["venta_diaria"] > 0, base["stock"] / base["venta_diaria"], np.inf)
    ref = h0
    base["dias_sin_venta"] = (ref - pd.to_datetime(base["ultima_venta"]).dt.normalize()).dt.days
    base["dias_sin_venta"] = base["dias_sin_venta"].fillna(9999).astype(int)
    q1, q2 = base["unidades"].quantile([1 / 3, 2 / 3])
    base["clase"] = np.select([base["unidades"] >= q2, base["unidades"] > q1], ["Alta", "Media"], "Baja")
    base["liquidar"] = (base["clase"] == "Baja") & (base["stock"] > 0) & (base["dias_sin_venta"] > 60)
    base["valor_stock"] = (base["stock"] * base["costo_promedio"]).round(2)
    return base.sort_values("unidades", ascending=False).reset_index(drop=True)


def stock_critico(conn: sqlite3.Connection) -> pd.DataFrame:
    """Variantes por tienda con stock ≤ mínimo, y días desde su último movimiento."""
    df = pd.read_sql("""
        SELECT t.nombre AS tienda, va.sku, p.nombre AS producto, va.presentacion, va.variedad, s.cantidad AS stock,
               va.stock_minimo, (SELECT MAX(m.fecha) FROM movimiento_inv m
                                 WHERE m.id_variante = va.id AND m.id_tienda = s.id_tienda) AS ultimo_mov
        FROM stock s JOIN variante va ON va.id = s.id_variante JOIN producto p ON p.id = va.id_producto
        JOIN tienda t ON t.id = s.id_tienda
        WHERE va.activo = 1 ORDER BY s.cantidad - va.stock_minimo, va.sku""", conn)
    ref = pd.Timestamp(fecha_maxima(conn))
    df["dias_sin_mov"] = (ref - pd.to_datetime(df["ultimo_mov"]).dt.normalize()).dt.days.fillna(9999).astype(int)
    df["critico"] = df["stock"] <= df["stock_minimo"]
    return df


def ranking_vendedores(conn: sqlite3.Connection, desde, hasta) -> pd.DataFrame:
    """Ranking por ventas, margen aportado, ticket promedio y comisión (regla 3 % + 1 %)."""
    v = df_ventas(conn, desde, hasta)
    g = v.groupby(["id_vendedor", "vendedor", "tienda"]).agg(
        tickets=("id", "count"), ventas=("total", "sum"), ventas_netas=("subtotal", "sum"),
        margen=("margen", "sum")).reset_index()
    g["ticket_promedio"] = g["ventas"] / g["tickets"]
    # La comisión se calcula por mes completo: se toman los meses que toca el rango.
    p_d, p_h = pd.Timestamp(desde).strftime("%Y-%m"), pd.Timestamp(hasta).strftime("%Y-%m")
    com = pd.read_sql("""SELECT id_empleado AS id_vendedor, SUM(total_comision) AS comision, SUM(bono) AS bono,
                         SUM(CASE WHEN bono > 0 THEN 1 ELSE 0 END) AS meses_con_bono FROM comision_calc
                         WHERE periodo BETWEEN ? AND ? GROUP BY id_empleado""", conn, params=(p_d, p_h))
    g = g.merge(com, on="id_vendedor", how="left").fillna(0)
    return g.sort_values("ventas", ascending=False).reset_index(drop=True).round(2)


SEGMENTOS = {
    "Campeones": "Programa VIP: reserva anticipada del Queso Azul Reserva y atención personalizada por WhatsApp",
    "Leales": "Precio escalonado por volumen y aviso de nuevas variedades (ahumado, finas hierbas) de sus quesos favoritos",
    "Potenciales": "Degustación gratuita y cupón para la segunda compra en 30 días; sugerir tablas de quesos",
    "En riesgo": "Mensaje de reactivación con oferta de temporada (Candelaria, Semana Santa, Navidad)",
    "Perdidos": "Encuesta de satisfacción y muestra de cortesía; evaluar si vale la pena el costo de contacto",
}


def produccion_mensual(conn: sqlite3.Connection, desde, hasta) -> pd.DataFrame:
    """
    Producción por mes y línea: piezas, kg, litros de leche y costo estándar.
    Permite verificar la regla técnica del modelo: litros / kg ≈ 12.5 (merma de maduración incluida).
    """
    d, h = _rango(desde, hasta)
    df = pd.read_sql("""
        SELECT substr(o.fecha, 1, 7) AS periodo, c.linea, SUM(o.cantidad) AS piezas, SUM(o.kg) AS kg,
               SUM(o.litros_leche) AS litros_leche, SUM(o.cantidad * o.costo_unit) AS costo, COUNT(*) AS ordenes
        FROM orden_produccion o JOIN variante v ON v.id = o.id_variante JOIN producto p ON p.id = v.id_producto
        JOIN categoria c ON c.id = p.id_categoria
        WHERE o.fecha >= ? AND o.fecha < ? GROUP BY 1, 2 ORDER BY 1, 2""", conn, params=(d, h))
    return df.round(2)


def rfm(conn: sqlite3.Connection, fecha_ref: date | None = None) -> pd.DataFrame:
    """
    Segmentación RFM de clientes identificados (DNI/RUC):
        R = días desde la última compra (menos es mejor)
        F = número de compras
        M = monto total comprado
    Cada dimensión se puntúa de 1 a 5 por quintiles; el segmento combina R y F.
    """
    fecha_ref = pd.Timestamp(fecha_ref or fecha_maxima(conn))
    v = df_ventas(conn, "2000-01-01", fecha_ref)
    v = v[v["tipo_doc"] != "-"]
    g = v.groupby(["id_cliente", "cliente", "tipo_doc", "nro_doc"]).agg(
        ultima_compra=("fecha", "max"), frecuencia=("id", "count"), monto=("total", "sum")).reset_index()
    g["recencia"] = (fecha_ref - g["ultima_compra"].dt.normalize()).dt.days
    if g.empty:
        for c in ("recencia", "R", "F", "M", "RFM", "segmento", "accion"):
            g[c] = pd.Series(dtype="object")
        return g
    # Puntaje 1–5 por quintiles del ranking (funciona aunque haya pocos clientes o valores repetidos)
    puntuar = lambda s, asc: np.ceil(s.rank(method="first", ascending=asc, pct=True) * 5).clip(1, 5).astype(int)
    g["R"] = puntuar(g["recencia"], False)
    g["F"] = puntuar(g["frecuencia"], True)
    g["M"] = puntuar(g["monto"], True)
    g["RFM"] = g["R"].astype(str) + g["F"].astype(str) + g["M"].astype(str)
    g["segmento"] = np.select(
        [(g["R"] >= 4) & (g["F"] >= 4), (g["R"] >= 3) & (g["F"] >= 3), (g["R"] >= 3),
         (g["R"] <= 2) & (g["F"] >= 3)],
        ["Campeones", "Leales", "Potenciales", "En riesgo"], "Perdidos")
    g["accion"] = g["segmento"].map(SEGMENTOS)
    g["monto"] = g["monto"].round(2)
    return g.sort_values(["R", "F", "M"], ascending=False).reset_index(drop=True)
