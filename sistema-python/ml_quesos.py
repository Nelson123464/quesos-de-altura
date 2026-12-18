"""
ml_quesos.py — Machine Learning y redes neuronales sobre los datos del Sistema Integral de Ventas de
Quesos de Altura S.A.C. (Semana 16 · Informática Empresarial · FIE – UNA Puno)

Adaptación del módulo de la guía (Altasita v3.0) a una quesería del altiplano. Tres escenarios, elegidos tras
auditar qué registra cada módulo del sistema:

    1. Pronóstico de KILOS de queso por día, por local y canal (público / empresas) → regresión (Ridge, bosque
       aleatorio, red neuronal), sumado por semana y traducido a LITROS DE LECHE que hay que comprar (12.5 L por kg).
    2. Segmentos de clientes descubiertos sin etiquetas       → aprendizaje no supervisado (k-means)
       (la quesería tiene solo 3 quesos: agrupar productos no tiene sentido; agrupar clientes sí).
    3. Propensión de recompra de clientes                      → clasificación (logística, red neuronal)

Reglas de oro del módulo:
    · Partición TEMPORAL: se entrena con el pasado y se evalúa con el futuro. Nunca al azar.
    · Toda variable usa SOLO información anterior al momento de la predicción (sin fuga). El calendario de
      ferias y fiestas sí se conoce de antemano, por eso puede usarse como variable.
    · Toda métrica se compara con una LÍNEA BASE ingenua; un modelo que no la supera no se usa.
    · random_state = 2026: todos los estudiantes obtienen exactamente las mismas cifras.
    · El módulo SOLO LEE la base de datos: no modifica ventas, stock, producción ni caja.

PRECAUCIÓN METODOLÓGICA: los datos de demostración son SIMULADOS (semilla.py, ene–nov 2026). Eso permite algo
imposible en una empresa real: comparar lo que aprende el modelo con la «verdad» que puso el simulador.
Con datos reales los errores serán mayores. Con solo 11 meses de historia no hay un año completo para comparar.

Uso:
    python ml_quesos.py auditar | demanda | segmentos | recompra | todo
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import warnings
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from sklearn.cluster import KMeans  # noqa: E402
from sklearn.ensemble import RandomForestRegressor  # noqa: E402
from sklearn.exceptions import ConvergenceWarning  # noqa: E402
from sklearn.inspection import permutation_importance  # noqa: E402
from sklearn.linear_model import LogisticRegression, Ridge  # noqa: E402
from sklearn.metrics import (adjusted_rand_score, confusion_matrix, mean_absolute_error,  # noqa: E402
                             mean_squared_error, roc_auc_score, silhouette_score)
from sklearn.neural_network import MLPClassifier, MLPRegressor  # noqa: E402
from sklearn.pipeline import make_pipeline  # noqa: E402
from sklearn.preprocessing import StandardScaler  # noqa: E402

import config  # noqa: E402
import database as db  # noqa: E402

SEMILLA = 2026
# Las particiones NO son fechas fijas: se recalculan con los datos que tenga la base, para que el sistema se ajuste
# solo a medida que se registran más meses. Con la base de demostración (ene–nov 2026) dan: demanda se entrena con
# ene–jul y se evalúa con ago–nov; recompra se entrena con los cortes mar–jun y se evalúa con jul–oct.
MESES_PRUEBA_DEMANDA = 4         # últimos meses que se reservan para evaluar el pronóstico
CORTES_PRUEBA_RECOMPRA = 4       # últimos cortes mensuales que se reservan para evaluar la recompra
MESES_HISTORIA_RECOMPRA = 2      # meses de historia mínima antes del primer corte de recompra
VENTANA_RECOMPRA = 30                           # ¿comprará en los próximos 30 días?
LINEAS = [config.LINEA_BASE, config.LINEA_AZUL]
MESES = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Set", "Oct", "Nov", "Dic"]
LITROS_POR_KG = config.LITROS_LECHE_POR_KG
# Paleta de la marca (logo): corteza, queso, lago, pasto, piedra
CORTEZA, QUESO, LAGO, PASTO, PIEDRA, TINTA = "#8A5A2B", "#D9A21B", "#2E6E95", "#4E7D3A", "#B9AE9C", "#3B2A1E"



def corte_demanda(ultimo_dia: pd.Timestamp) -> pd.Timestamp:
    """Primer día del mes que queda MESES_PRUEBA_DEMANDA − 1 meses antes del último mes con datos."""
    return (pd.Timestamp(ultimo_dia).to_period("M") - (MESES_PRUEBA_DEMANDA - 1)).to_timestamp()


# Diccionario de variables: si se agrega una variable al modelo, se describe aquí y aparece en el informe PDF
DESCRIPCION_VARIABLES = {
    "rezago_7": "kg vendidos el mismo día de la semana anterior",
    "media_7": "promedio de kg de los 7 días anteriores",
    "media_28": "promedio de kg de los 28 días anteriores (es también la línea base)",
    "mismo_dia_4sem": "promedio del mismo día de la semana en las 4 semanas anteriores",
    "sabado": "1 si es sábado", "domingo": "1 si es domingo",
    "dia_feria": "1 si el stand de ferias abre (fines de semana, Candelaria, Fiestas Patrias, Semana de Puno)",
    "fiesta_puno": "1 en Candelaria (1–15 feb), Fiestas Patrias (26–29 jul) y Semana de Puno (1–7 nov)",
    "invierno": "1 en junio, julio y agosto (temporada turística)",
    "local_ferias": "1 si la serie es el punto de ferias", "canal_empresas": "1 si la serie son ventas con factura (RUC)",
    "feria_en_ferias": "día de feria × punto de ferias", "domingo_planta": "domingo × tienda de planta",
    "sabado_planta": "sábado × tienda de planta", "domingo_empresas": "domingo × canal empresas",
    "kg_por_compra": "kg promedio por compra del cliente", "ticket_promedio": "monto promedio por compra (S/)",
    "pct_piezas_1kg": "% de unidades compradas en pieza de 1 kg", "compras_por_mes": "compras promedio por mes",
    "pct_azul": "% de kg comprados de queso azul", "es_empresa": "1 si el cliente tiene RUC",
    "recencia_dias": "días desde la última compra hasta el corte", "antiguedad_dias": "días desde la primera compra",
    "compras_30d": "compras en los 30 días previos al corte", "compras_90d": "compras en los 90 días previos al corte",
    "compras_total": "compras desde que es cliente", "monto_90d": "monto comprado en los 90 días previos (S/)",
    "pct_ferias": "% de sus compras hechas en el punto de ferias",
}

# Carpeta de gráficos (la vista la cambia a una carpeta temporal para la cuenta de prueba, que no genera archivos)
CARPETA_FIGURAS: Path | None = None


def _carpeta() -> Path:
    c = CARPETA_FIGURAS or (config.REPORTES_DIR / "ml")
    c.mkdir(parents=True, exist_ok=True)
    return c


def _estilo(ax, titulo: str):
    ax.set_title(titulo, fontsize=12, color=TINTA, weight="bold", loc="left")
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.grid(axis="y", color="#EDE4D3", lw=0.8)
    ax.set_axisbelow(True)


def _guardar(fig, nombre: str) -> str:
    ruta = _carpeta() / nombre
    fig.savefig(ruta, dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return str(ruta)


def _kg(presentacion: str) -> float:
    """'1KG' → 1.0 · '250G' → 0.25 · '150G' → 0.15"""
    p = (presentacion or "").upper().strip()
    if p.endswith("KG"):
        return float(p[:-2] or 1)
    if p.endswith("G"):
        return float(p[:-1]) / 1000
    return 1.0


def dia_de_feria(dia: date) -> bool:
    """Calendario del punto de ferias (se conoce de antemano): fines de semana, Candelaria, Fiestas Patrias y Semana de Puno."""
    return (dia.weekday() >= 5 or (dia.month == 2 and dia.day <= 15) or (dia.month == 7 and 26 <= dia.day <= 29)
            or (dia.month == 11 and dia.day <= 7))


def _ventas_kg(conn: sqlite3.Connection, hasta: str | None = None) -> pd.DataFrame:
    """Una fila por línea vendida (emitida) con fecha, local, línea, producto y kilos."""
    d = pd.read_sql(f"""SELECT v.fecha, v.id_cliente, t.codigo AS tienda, cat.linea, p.codigo, va.presentacion,
                               vd.cantidad, vd.importe
                        FROM venta_detalle vd JOIN venta v ON v.id = vd.id_venta JOIN tienda t ON t.id = v.id_tienda
                        JOIN variante va ON va.id = vd.id_variante JOIN producto p ON p.id = va.id_producto
                        JOIN categoria cat ON cat.id = p.id_categoria
                        WHERE v.estado = 'EMITIDA' AND cat.linea IN ('{LINEAS[0]}', '{LINEAS[1]}')
                        {"AND v.fecha < ?" if hasta else ""} ORDER BY v.id, vd.id""", conn,
                    params=(hasta,) if hasta else (), parse_dates=["fecha"])
    d["kg"] = d["cantidad"] * d["presentacion"].map(_kg)
    return d


# =============================================================================== FASE A · AUDITORÍA
def auditar_datos(conn: sqlite3.Connection) -> dict:
    """¿Qué registra cada módulo, con qué marca de tiempo y qué falta? Cifras reales de la base y aptitud de cada módulo."""
    q = lambda s, *p: conn.execute(s, p).fetchone()[0]  # noqa: E731
    cifras = {
        "ventas": q("SELECT COUNT(*) FROM venta"),
        "ventas_anuladas": q("SELECT COUNT(*) FROM venta WHERE estado = 'ANULADA'"),
        "lineas_venta": q("SELECT COUNT(*) FROM venta_detalle"),
        "kg_vendidos": round(float(_ventas_kg(conn)["kg"].sum()), 1),
        "movimientos_kardex": q("SELECT COUNT(*) FROM movimiento_inv"),
        "ordenes_produccion": q("SELECT COUNT(*) FROM orden_produccion"),
        "litros_leche_procesados": round(float(q("SELECT COALESCE(SUM(litros_leche), 0) FROM orden_produccion")), 0),
        "turnos_caja": q("SELECT COUNT(*) FROM turno_caja"),
        "comprobantes": q("SELECT COUNT(*) FROM comprobante"),
        "pedidos_web": q("SELECT COUNT(*) FROM pedido_web"),
        "clientes_identificados": q("SELECT COUNT(*) FROM cliente WHERE tipo_doc <> '-'"),
        "clientes_empresa": q("SELECT COUNT(*) FROM cliente WHERE tipo_doc = 'RUC'"),
        "ventas_emitidas": q("SELECT COUNT(*) FROM venta WHERE estado = 'EMITIDA'"),
        "ventas_con_cliente_identificado": q("""SELECT COUNT(*) FROM venta v JOIN cliente c ON c.id = v.id_cliente
                                                WHERE c.tipo_doc <> '-' AND v.estado = 'EMITIDA'"""),
        "skus_queso": q("""SELECT COUNT(*) FROM variante va JOIN producto p ON p.id = va.id_producto
                           JOIN categoria c ON c.id = p.id_categoria WHERE c.linea <> 'Insumos'"""),
        "precios_distintos_por_sku": q("""SELECT ROUND(AVG(n), 2) FROM (SELECT COUNT(DISTINCT precio_unit) n
                                          FROM venta_detalle GROUP BY id_variante)"""),
        "fecha_min": (q("SELECT MIN(fecha) FROM venta") or "")[:10],
        "fecha_max": (q("SELECT MAX(fecha) FROM venta") or "")[:10],
    }
    cifras["pct_ventas_identificadas"] = round(100 * cifras["ventas_con_cliente_identificado"]
                                               / max(cifras["ventas_emitidas"], 1), 1)
    meses = len(pd.period_range(cifras["fecha_min"], cifras["fecha_max"], freq="M")) if cifras["fecha_min"] else 0
    cifras["meses_de_historia"] = meses
    cen = censura_stock(conn)
    cifras.update(cen["resumen"])
    modulos = [
        ("Ventas / POS", "venta, venta_detalle, pago", "fecha y hora, local, cajero, vendedor, cliente, cantidad, "
         "precio, costo, estado", "Proceso", "APTO",
         f"Cada ticket con hora, presentación (kg), costo y estado: base del pronóstico. Ojo: solo {meses} meses."),
        ("Inventario / producción", "movimiento_inv, orden_produccion, stock", "fecha, tipo, saldo, kg, litros de leche",
         "Proceso", "APTO",
         "Kardex inmutable con saldo y producción con litros de leche: detecta quiebres de stock y traduce kg a leche."),
        ("Clientes", "cliente", "documento, segmento, ciudad, canal", "Resultado", "APTO",
         "Tiene segmento y canal: permite validar los segmentos que descubra k-means y medir la recompra."),
        ("Caja", "caja, turno_caja, movimiento_caja, arqueo_detalle", "apertura, cierre, responsable, diferencia",
         "Proceso", "PARCIAL", "Pocos eventos y diferencias de céntimos: útil para alertas, no para entrenar."),
        ("Comprobantes", "comprobante, nota_credito", "fecha, tipo, estado SUNAT, motivo", "Proceso", "PARCIAL",
         f"Solo {cifras['ventas_anuladas']} anulaciones: muy pocas para predecirlas."),
        ("Compras de insumos", "proveedor, orden_compra, oc_detalle", "fecha, cantidad, costo de la leche", "Proceso",
         "PARCIAL", "Sin fecha de pedido ni de entrega prometida: no se puede modelar el tiempo de reposición."),
        ("Pedidos web", "pedido_web, pedido_web_detalle", "fecha, estado, ciudad, forma de pago", "Proceso",
         "NO APTO", f"{cifras['pedidos_web']} pedidos: el canal es nuevo y aún no tiene historia."),
        ("Personal y bitácora", "usuario, bitacora", "accesos y acciones", "Proceso", "NO APTO",
         "Pocas cuentas: su valor es de control y auditoría, no predictivo."),
        ("Dashboard / reportes", "(leen la base)", "agregados por día, mes, cajero", "Resultado", "NO APTO",
         "Agregados que ocultan el proceso; la tubería sí es reutilizable porque lee la base operativa."),
    ]
    faltantes = [
        ("Demanda perdida", "Si el cliente pide un queso agotado no queda registro", "Tabla demanda_perdida (fecha, SKU, local)"),
        ("Variación de precios", f"{cifras['precios_distintos_por_sku']} precios distintos por SKU en el año",
         "Promociones y cambios de precio registrados con fecha"),
        ("Historia corta", f"{meses} meses: no hay un diciembre ni un año completo para comparar",
         "Seguir registrando: con 2 años el modelo aprende la estacionalidad anual"),
        ("Merma por lote", "La producción registra kg y litros, no la merma real de maduración",
         "Peso al salir de la prensa y al salir de la cava, por lote"),
        ("Visitas sin compra", "Solo se registran ventas (ferias y degustaciones)", "Conteo de visitantes y degustaciones por día"),
    ]
    return {"cifras": cifras, "modulos": modulos, "faltantes": faltantes,
            "veredicto": "REQUIERE REMEDIACIÓN PARCIAL: listo para pronóstico de kilos y leche, segmentos y recompra; "
                         "no apto para elasticidad-precio ni demanda perdida.", "censura": cen}


def censura_stock(conn: sqlite3.Connection) -> dict:
    """¿Cuántas semanas-SKU terminan con stock en cero? Sin stock la venta registrada es MENOR que la demanda (censura)."""
    k = pd.read_sql("""SELECT m.fecha, m.id_variante, m.id_tienda, m.saldo_cantidad FROM movimiento_inv m
                       JOIN variante va ON va.id = m.id_variante JOIN producto p ON p.id = va.id_producto
                       JOIN categoria c ON c.id = p.id_categoria
                       WHERE c.linea <> 'Insumos' ORDER BY m.id_tienda, m.id_variante, m.fecha, m.id""",
                    conn, parse_dates=["fecha"])
    if k.empty:
        return {"resumen": {"pct_semanas_sku_agotadas": 0.0, "skus_local_alguna_vez_agotados": 0, "skus_local_total": 0},
                "serie": pd.Series(dtype=float)}
    k["semana"] = k["fecha"].dt.to_period("W-SUN")
    ult = k.groupby(["id_tienda", "id_variante", "semana"])["saldo_cantidad"].last().reset_index()
    sem = pd.period_range(k["semana"].min(), k["semana"].max(), freq="W-SUN")
    piv = ult.pivot_table(index="semana", columns=["id_tienda", "id_variante"], values="saldo_cantidad").reindex(sem).ffill()
    agotado = piv <= 0
    return {"resumen": {"pct_semanas_sku_agotadas": round(100 * float(agotado.values[~np.isnan(piv.values)].mean()), 1),
                        "skus_local_alguna_vez_agotados": int(agotado.any().sum()),
                        "skus_local_total": int(piv.shape[1])},
            "serie": agotado.mean(axis=1)}


# ======================================================================== ESCENARIO 1 · KILOS Y LECHE
SERIES = [("PUN", "Público"), ("PUN", "Empresas"), ("FER", "Público")]
NOMBRE_SERIE = {("PUN", "Público"): "Planta · público", ("PUN", "Empresas"): "Planta · empresas (RUC)",
                ("FER", "Público"): "Ferias y degustaciones"}


def _calendario(dia: pd.Timestamp) -> dict:
    """Variables de calendario de un día. Se conocen con anticipación (no hay fuga de información)."""
    d = dia.date()
    return {"sabado": int(d.weekday() == 5), "domingo": int(d.weekday() == 6),
            "dia_feria": int(dia_de_feria(d)),
            "fiesta_puno": int((d.month == 2 and d.day <= 15) or (d.month == 7 and 26 <= d.day <= 29)
                               or (d.month == 11 and d.day <= 7)),
            "invierno": int(d.month in (6, 7, 8))}


def _ventas_canal(conn: sqlite3.Connection) -> pd.DataFrame:
    d = _ventas_kg(conn)
    cli = pd.read_sql("SELECT id AS id_cliente, tipo_doc FROM cliente ORDER BY id", conn)
    d = d.merge(cli, on="id_cliente", how="left")
    d["canal"] = np.where(d["tipo_doc"].eq("RUC"), "Empresas", "Público")
    d["dia"] = d["fecha"].dt.normalize()
    return d


def _variables_serie(s: pd.Series) -> pd.DataFrame:
    """Rezagos y promedios móviles que usan SOLO días anteriores (shift(1) antes de promediar)."""
    return pd.DataFrame({"rezago_7": s.shift(7).values, "media_7": s.shift(1).rolling(7).mean().values,
                         "media_28": s.shift(1).rolling(28).mean().values,
                         "mismo_dia_4sem": ((s.shift(7) + s.shift(14) + s.shift(21) + s.shift(28)) / 4).values})


def _agregar_calendario(p: pd.DataFrame) -> pd.DataFrame:
    cal = pd.DataFrame([_calendario(x) for x in p["dia"]], index=p.index)
    p = pd.concat([p, cal], axis=1)
    p["local_ferias"] = (p["tienda"] == "FER").astype(int)
    p["canal_empresas"] = (p["canal"] == "Empresas").astype(int)
    p["feria_en_ferias"] = p["dia_feria"] * p["local_ferias"]          # el stand solo abre en días de feria
    p["domingo_planta"] = p["domingo"] * (1 - p["local_ferias"])
    p["sabado_planta"] = p["sabado"] * (1 - p["local_ferias"])
    p["domingo_empresas"] = p["domingo"] * p["canal_empresas"]         # las empresas no piden en domingo
    return p


def dataset_demanda(conn: sqlite3.Connection) -> pd.DataFrame:
    """
    Panel DIARIO: una fila por (día, local, canal) con los KILOS vendidos (target) y variables construidas SOLO con días
    anteriores, más el calendario (día de la semana, días de feria, fiestas de Puno), que se conoce de antemano.
    Canales: «Público» (boletas en planta y ferias) y «Empresas» (facturas a restaurantes, tiendas y mayoristas).
    """
    d = _ventas_canal(conn)
    piv = d.pivot_table(index="dia", columns=["tienda", "canal"], values="kg", aggfunc="sum", fill_value=0)
    dias = pd.date_range(d["dia"].min(), d["dia"].max())
    piv = piv.reindex(dias, fill_value=0)
    filas = []
    for t, c in SERIES:
        s = piv[(t, c)].astype(float) if (t, c) in piv.columns else pd.Series(0.0, index=dias)
        df = pd.DataFrame({"dia": dias, "tienda": t, "canal": c, "kg": s.values})
        filas.append(pd.concat([df, _variables_serie(s)], axis=1))
    p = _agregar_calendario(pd.concat(filas, ignore_index=True))
    return p.dropna().reset_index(drop=True)


VARIABLES_DEMANDA = ["rezago_7", "media_7", "media_28", "mismo_dia_4sem", "sabado", "domingo", "dia_feria",
                     "fiesta_puno", "invierno", "local_ferias", "canal_empresas", "feria_en_ferias", "domingo_planta",
                     "sabado_planta", "domingo_empresas"]
BASE = "Línea base (media 28 días)"


@dataclass
class ResultadoDemanda:
    metricas: pd.DataFrame
    predicciones: pd.DataFrame
    importancia: pd.DataFrame
    curva_red: list
    estacionalidad: pd.DataFrame
    figuras: dict = field(default_factory=dict)
    arquitectura_red: str = ""


def _metricas(y, yhat) -> dict:
    y, yhat = np.asarray(y, float), np.asarray(yhat, float)
    return {"MAE": mean_absolute_error(y, yhat), "RMSE": float(np.sqrt(mean_squared_error(y, yhat))),
            "WAPE_%": 100 * np.abs(y - yhat).sum() / y.sum(), "Sesgo_%": 100 * (yhat.sum() - y.sum()) / y.sum()}


def modelos_demanda() -> dict:
    """Los tres competidores del escenario 1 (la línea base se calcula aparte, sin entrenar)."""
    return {
        "Regresión Ridge": make_pipeline(StandardScaler(), Ridge(alpha=10.0)),
        "Bosque aleatorio": RandomForestRegressor(n_estimators=300, min_samples_leaf=5, random_state=SEMILLA, n_jobs=1),
        "Red neuronal (MLP)": make_pipeline(StandardScaler(), MLPRegressor(
            hidden_layer_sizes=(16, 8), activation="relu", alpha=1.0, learning_rate_init=0.005, max_iter=3000,
            early_stopping=True, validation_fraction=0.15, n_iter_no_change=50, random_state=SEMILLA)),
    }


def entrenar_demanda(conn: sqlite3.Connection, graficos: bool = True) -> ResultadoDemanda:
    p = dataset_demanda(conn)
    corte = corte_demanda(p["dia"].max())
    tr, te = p[p["dia"] < corte], p[p["dia"] >= corte]
    X_tr, y_tr, X_te, y_te = tr[VARIABLES_DEMANDA], tr["kg"], te[VARIABLES_DEMANDA], te["kg"]
    pred = te[["dia", "tienda", "canal", "kg"]].copy()
    # Línea base ingenua: promedio de los últimos 28 días (lo que haría el maestro quesero con su cuaderno)
    pred[BASE] = te["media_28"].values
    filas = [{"Modelo": BASE, **_metricas(y_te, pred[BASE])}]
    modelos = modelos_demanda()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", ConvergenceWarning)
        for nombre, m in modelos.items():
            m.fit(X_tr, y_tr)
            yhat = np.clip(m.predict(X_te), 0, None)
            pred[nombre] = yhat
            filas.append({"Modelo": nombre, **_metricas(y_te, yhat),
                          "MAE_entrenamiento": mean_absolute_error(y_tr, np.clip(m.predict(X_tr), 0, None))})
    met = pd.DataFrame(filas)
    base = met.loc[0, "MAE"]
    met["Mejora_vs_base_%"] = 100 * (base - met["MAE"]) / base
    # Error al sumar por semana (lo que importa para comprar leche)
    pred["semana"] = pred["dia"].dt.to_period("W-SUN").dt.end_time.dt.normalize()
    sem = pred.groupby(["semana", "tienda", "canal"]).agg(dias=("dia", "count"), **{c: (c, "sum") for c in ["kg", BASE, *modelos]})
    sem = sem[sem["dias"] == 7].drop(columns="dias").reset_index()      # solo semanas completas (lunes a domingo)
    met["MAE_semanal"] = [mean_absolute_error(sem["kg"], sem[m]) for m in met["Modelo"]]
    red = modelos["Red neuronal (MLP)"][-1]
    imp = permutation_importance(modelos["Bosque aleatorio"], X_te, y_te, n_repeats=10, random_state=SEMILLA,
                                 scoring="neg_mean_absolute_error")
    importancia = (pd.DataFrame({"Variable": VARIABLES_DEMANDA, "Aumento_MAE": imp.importances_mean})
                   .sort_values("Aumento_MAE", ascending=False).reset_index(drop=True))
    por_serie = pd.DataFrame([{"Serie": NOMBRE_SERIE[(t, c)], "Kg_dia": g["kg"].mean(),
                               "MAE_base": _metricas(g["kg"], g[BASE])["MAE"],
                               "MAE_bosque": _metricas(g["kg"], g["Bosque aleatorio"])["MAE"],
                               "MAE_red": _metricas(g["kg"], g["Red neuronal (MLP)"])["MAE"]}
                              for (t, c), g in pred.groupby(["tienda", "canal"])])
    por_serie["Mejora_red_%"] = 100 * (por_serie["MAE_base"] - por_serie["MAE_red"]) / por_serie["MAE_base"]
    met.attrs["por_serie"] = por_serie
    met.attrs["dias_prueba"] = int(pred["dia"].nunique())
    met.attrs["semanal"] = sem
    met.attrs["corte"] = corte
    met.attrs["periodo_entrenamiento"] = (tr["dia"].min().date(), tr["dia"].max().date())
    met.attrs["periodo_prueba"] = (te["dia"].min().date(), te["dia"].max().date())
    r = ResultadoDemanda(met, pred, importancia, [float(x) for x in red.loss_curve_], estacionalidad_recuperada(conn),
                         arquitectura_red=f"{len(VARIABLES_DEMANDA)} entradas → 16 ReLU → 8 ReLU → 1 salida "
                                          f"({sum(c.size for c in red.coefs_) + sum(b.size for b in red.intercepts_)} "
                                          f"parámetros, {red.n_iter_} épocas)")
    if graficos:
        r.figuras = _figuras_demanda(r, tr)
    return r


def estacionalidad_recuperada(conn: sqlite3.Connection) -> pd.DataFrame:
    """
    ¿Descubre el análisis el patrón que puso el simulador? Índice mensual estimado con la tienda de planta (abre todos
    los días) = kg por día del mes / promedio de los meses, frente al factor verdadero de semilla.py
    (estación general × fiestas × perfil de cada queso). Base = Paria y Gourmet; Azul = queso azul.
    """
    import semilla   # la «verdad» del simulador se usa SOLO para evaluar; nunca como variable del modelo
    d = _ventas_kg(conn)
    d = d[d["tienda"] == "PUN"]
    meses = sorted(d["fecha"].dt.month.unique())
    dias = pd.Series(pd.date_range(d["fecha"].min().normalize(), d["fecha"].max().normalize())).dt.month.value_counts()

    def indice(linea):
        u = d[d["linea"] == linea].groupby(d["fecha"].dt.month)["kg"].sum().reindex(meses, fill_value=0)
        x = u / dias.reindex(meses)
        return (x / x.mean()).values

    fiesta = {2: (15 * 1.25 + 13) / 28, 11: (7 * 1.35 + 23) / 30}
    gen = {m: semilla.ESTACION_GENERAL[m] * fiesta.get(m, 1.0) for m in meses}
    pP, pZ = semilla.ESTACION_PERFIL["P"], semilla.ESTACION_PERFIL["Z"]
    base_v = pd.Series({m: gen[m] * (0.6 * pP.get(m, 1.0) + 0.4) for m in meses})
    azul_v = pd.Series({m: gen[m] * pZ.get(m, 1.0) for m in meses})
    return pd.DataFrame({"Mes": [MESES[m - 1] for m in meses],
                         "Base_estimado": indice(config.LINEA_BASE).round(3), "Base_verdadero": (base_v / base_v.mean()).values.round(3),
                         "Azul_estimado": indice(config.LINEA_AZUL).round(3), "Azul_verdadero": (azul_v / azul_v.mean()).values.round(3)})


def _figuras_demanda(r: ResultadoDemanda, tr) -> dict:
    f = {}
    sem = r.metricas.attrs["semanal"]
    trs = tr.assign(semana=tr["dia"].dt.to_period("W-SUN").dt.end_time.dt.normalize())
    trs = trs.groupby(["semana", "tienda", "canal"]).agg(kg=("kg", "sum"), dias=("dia", "count")).reset_index()
    trs = trs[trs["dias"] == 7]
    fig, axes = plt.subplots(3, 1, figsize=(11, 8.4))
    for ax, (t, c) in zip(axes, SERIES):
        h = trs[(trs.tienda == t) & (trs.canal == c)].tail(16)
        s = sem[(sem.tienda == t) & (sem.canal == c)]
        ax.plot(h["semana"], h["kg"], color=PIEDRA, lw=1.6, label="Historia (entrenamiento)")
        ax.plot(s["semana"], s["kg"], color=TINTA, lw=2.2, marker="o", ms=3.5, label="Real (prueba)")
        ax.plot(s["semana"], s[BASE], color=PIEDRA, lw=1.4, ls="-.", label="Línea base")
        ax.plot(s["semana"], s["Red neuronal (MLP)"], color=QUESO, lw=2.2, ls="--", label="Red neuronal")
        ax.plot(s["semana"], s["Bosque aleatorio"], color=LAGO, lw=1.6, ls=":", label="Bosque aleatorio")
        ax.axvline(r.metricas.attrs["corte"], color="#777", lw=1, ls="--")
        _estilo(ax, f"{NOMBRE_SERIE[(t, c)]}: kg por semana")
        ax.set_ylabel("kg")
    axes[0].legend(ncol=5, fontsize=8, loc="upper left", frameon=False)
    fig.tight_layout()
    f["real_vs_predicho"] = _guardar(fig, "demanda_real_vs_predicho.png")
    fig, ax = plt.subplots(figsize=(9, 3.8))
    m = r.metricas
    b = ax.barh(m["Modelo"][::-1], m["MAE"][::-1], color=[PIEDRA, LAGO, QUESO, PASTO][::-1])
    for rect, v in zip(b, m["MAE"][::-1]):
        ax.text(rect.get_width() + 0.03, rect.get_y() + rect.get_height() / 2, f"{v:.2f}", va="center", fontsize=10)
    _estilo(ax, f"Error absoluto medio en {m.attrs['dias_prueba']} días de prueba (kg por día y serie)")
    ax.grid(axis="x", color="#EDE4D3")
    ax.grid(axis="y", visible=False)
    f["mae_modelos"] = _guardar(fig, "demanda_mae_modelos.png")
    fig, ax = plt.subplots(figsize=(8.5, 4.2))
    im = r.importancia.head(8)[::-1]
    ax.barh(im["Variable"], im["Aumento_MAE"], color=CORTEZA)
    _estilo(ax, "Importancia por permutación (bosque aleatorio): aumento del MAE")
    ax.grid(axis="x", color="#EDE4D3")
    ax.grid(axis="y", visible=False)
    f["importancia"] = _guardar(fig, "demanda_importancia.png")
    e = r.estacionalidad
    fig, axes = plt.subplots(1, 2, figsize=(11, 3.8), sharey=True)
    for ax, ln in zip(axes, ["Base", "Azul"]):
        ax.plot(e["Mes"], e[f"{ln}_verdadero"], color=TINTA, lw=2.4, marker="o", label="Verdadero (simulador)")
        ax.plot(e["Mes"], e[f"{ln}_estimado"], color=QUESO, lw=2, ls="--", marker="s", label="Estimado con los datos")
        _estilo(ax, f"Índice estacional · línea {ln}")
    axes[0].legend(frameon=False, fontsize=9)
    fig.tight_layout()
    f["estacionalidad"] = _guardar(fig, "demanda_estacionalidad.png")
    return f


def mejor_modelo(dem: ResultadoDemanda) -> str:
    """El modelo con menor MAE diario en la prueba (si ninguno supera a la línea base, no se usa ninguno)."""
    m = dem.metricas.iloc[1:].sort_values("MAE").iloc[0]
    return m["Modelo"] if m["Mejora_vs_base_%"] > 0 else BASE


def pronosticar(conn: sqlite3.Connection, semanas: int = 4, modelo: str = "Regresión Ridge") -> pd.DataFrame:
    """
    Pronóstico de las próximas semanas con el modelo ganador de la prueba, reentrenado con TODA la historia (si
    ninguno supera a la línea base se usa el promedio de 28 días). Es recursivo: la
    predicción de un día se usa como rezago de los siguientes. Se suma por semana, se reparte entre línea base y
    azul según la mezcla de las últimas 8 semanas y se traduce a LITROS DE LECHE (12.5 L por kg).
    """
    p = dataset_demanda(conn)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", ConvergenceWarning)
        m = None if modelo == BASE else modelos_demanda()[modelo].fit(p[VARIABLES_DEMANDA], p["kg"])
    d = _ventas_canal(conn)
    ultimo = p["dia"].max()
    reciente = d[d["dia"] > ultimo - pd.Timedelta(days=56)]
    salida = []
    for t, c in SERIES:
        g = p[(p.tienda == t) & (p.canal == c)].sort_values("dia")
        hist = list(g["kg"])
        r_ = reciente[(reciente.tienda == t) & (reciente.canal == c)]
        pct_azul = float(r_.loc[r_["linea"] == config.LINEA_AZUL, "kg"].sum() / max(r_["kg"].sum(), 1e-9))
        for k in range(1, 7 * semanas + 1):
            dia = ultimo + pd.Timedelta(days=k)
            fila = {"dia": dia, "tienda": t, "canal": c, "rezago_7": hist[-7], "media_7": float(np.mean(hist[-7:])),
                    "media_28": float(np.mean(hist[-28:])), "mismo_dia_4sem": float(np.mean([hist[-7], hist[-14], hist[-21], hist[-28]]))}
            x = _agregar_calendario(pd.DataFrame([fila]))
            yhat = fila["media_28"] if m is None else max(0.0, float(m.predict(x[VARIABLES_DEMANDA])[0]))
            hist.append(yhat)
            salida.append({"dia": dia, "tienda": t, "canal": c, "kg": yhat, "pct_azul": pct_azul})
    f = pd.DataFrame(salida)
    f["semana"] = ((f["dia"] - ultimo - pd.Timedelta(days=1)).dt.days // 7 + 1)
    w = f.groupby(["semana", "tienda", "canal"]).agg(desde=("dia", "min"), hasta=("dia", "max"), kg=("kg", "sum"),
                                                     pct_azul=("pct_azul", "first")).reset_index()
    w["serie"] = [NOMBRE_SERIE[(t, c)] for t, c in zip(w["tienda"], w["canal"])]
    w["kg_azul"] = (w["kg"] * w["pct_azul"]).round(1)
    w["kg_base"] = (w["kg"] - w["kg_azul"]).round(1)
    w["kg_pronosticados"] = w["kg"].round(1)
    w["litros_leche"] = (w["kg"] * LITROS_POR_KG).round(0)
    w["desde"], w["hasta"] = w["desde"].dt.date, w["hasta"].dt.date
    w["modelo"] = modelo
    return w[["semana", "desde", "hasta", "tienda", "canal", "serie", "kg_pronosticados", "kg_base", "kg_azul", "litros_leche", "modelo"]]


# ====================================================================== ESCENARIO 2 · SEGMENTOS DE CLIENTES
GRUPO_VERDADERO = {"Retail moderno premium": "Mayoristas", "Mercados internacionales": "Mayoristas",
                   "Restaurantes de autor": "Restaurantes y tiendas", "Tiendas de especialidad": "Restaurantes y tiendas",
                   "Consumidor final": "Consumidores"}
ACCION_SEGMENTO = {
    "Mayoristas": "Contrato de suministro mensual con precio por volumen y despacho programado en cadena de frío",
    "Restaurantes y tiendas": "Visita del ejecutivo, degustación de novedades (azul) y pedido fijo semanal",
    "Consumidores": "Promociones en ferias, tabla de quesos en fiestas y recordatorio por WhatsApp",
}
# k-means agrupa por CÓMO compra cada cliente (tamaño de la compra). La frecuencia y el % de queso azul se muestran en el
# perfil, pero no entran al modelo: probado en clase, agregarlas mezcla a consumidores frecuentes con restaurantes.
VARIABLES_SEGMENTO = ["kg_por_compra", "ticket_promedio", "pct_piezas_1kg"]
VARIABLES_PERFIL = ["compras_por_mes", "kg_por_compra", "ticket_promedio", "pct_piezas_1kg", "pct_azul"]


def segmentar_clientes(conn: sqlite3.Connection, k: int = 3, graficos: bool = True) -> dict:
    """
    Aprendizaje NO supervisado: cada cliente identificado se describe por su forma de comprar (frecuencia, kg y monto por
    compra, % de piezas de 1 kg, % de queso azul). k-means agrupa clientes parecidos SIN conocer su segmento; después se
    comparan los grupos con el segmento registrado (índice de Rand ajustado: 1 = idéntico, 0 = azar).
    """
    d = _ventas_kg(conn)
    d = d[d["id_cliente"].notna()]
    cli = pd.read_sql("SELECT id AS id_cliente, nombre, tipo_doc, segmento, ciudad FROM cliente WHERE tipo_doc <> '-' ORDER BY id", conn)
    d = d[d["id_cliente"].isin(cli["id_cliente"])]
    meses = max(1.0, (d["fecha"].max() - d["fecha"].min()).days / 30.4)
    tickets = d.groupby(["id_cliente", "fecha"]).agg(kg=("kg", "sum"), monto=("importe", "sum")).reset_index()
    g = tickets.groupby("id_cliente").agg(compras=("fecha", "count"), kg_por_compra=("kg", "mean"),
                                          ticket_promedio=("monto", "mean")).reset_index()
    g["compras_por_mes"] = g["compras"] / meses
    g["pct_piezas_1kg"] = g["id_cliente"].map(d.assign(p=d["presentacion"].str.upper().eq("1KG") * d["cantidad"])
                                              .groupby("id_cliente").apply(lambda x: x["p"].sum() / x["cantidad"].sum(),
                                                                           include_groups=False))
    g["pct_azul"] = g["id_cliente"].map(d.assign(a=(d["linea"] == config.LINEA_AZUL) * d["kg"]).groupby("id_cliente")
                                        .apply(lambda x: x["a"].sum() / max(x["kg"].sum(), 1e-9), include_groups=False))
    g = g.merge(cli, on="id_cliente", how="left")
    def matriz(variables):
        X = g[variables].copy()
        for c in ("compras_por_mes", "kg_por_compra", "ticket_promedio"):   # escala log: un mayorista compra 30× más kg
            if c in X:
                X[c] = np.log1p(X[c])
        return StandardScaler().fit_transform(X)

    X = matriz(VARIABLES_SEGMENTO)
    sil = {kk: float(silhouette_score(X, KMeans(kk, n_init=20, random_state=SEMILLA).fit_predict(X)))
           for kk in range(2, min(7, len(g)))}
    km = KMeans(k, n_init=20, random_state=SEMILLA).fit(X)
    reg = g["segmento"].map(GRUPO_VERDADERO).fillna("Consumidores")
    ari_todas = float(adjusted_rand_score(reg, KMeans(k, n_init=20, random_state=SEMILLA).fit_predict(matriz(VARIABLES_PERFIL))))
    g["grupo_kmeans"] = km.labels_
    # Nombrar cada grupo por su perfil: el de mayor kg por compra = «Mayoristas»; el de menor = «Consumidores»
    kg_g = g.groupby("grupo_kmeans")["kg_por_compra"].mean().sort_values()
    nombres = {grp: "Restaurantes y tiendas" for grp in kg_g.index}
    nombres[kg_g.index[0]], nombres[kg_g.index[-1]] = "Consumidores", "Mayoristas"
    g["segmento_descubierto"] = g["grupo_kmeans"].map(nombres)
    g["segmento_registrado"] = reg
    g["accion"] = g["segmento_descubierto"].map(ACCION_SEGMENTO)
    ari = float(adjusted_rand_score(g["segmento_registrado"], g["grupo_kmeans"]))
    aciertos = int((g["segmento_descubierto"] == g["segmento_registrado"]).sum())
    perfil = g.groupby("segmento_descubierto").agg(clientes=("id_cliente", "count"),
                                                   compras_por_mes=("compras_por_mes", "mean"),
                                                   kg_por_compra=("kg_por_compra", "mean"),
                                                   ticket_promedio=("ticket_promedio", "mean"),
                                                   pct_piezas_1kg=("pct_piezas_1kg", "mean"),
                                                   pct_azul=("pct_azul", "mean")).reset_index()
    perfil["accion"] = perfil["segmento_descubierto"].map(ACCION_SEGMENTO)
    for c in ("compras_por_mes", "kg_por_compra", "ticket_promedio", "pct_piezas_1kg", "pct_azul"):
        g[c] = g[c].round(3)
    out = {"clientes": g.sort_values(["segmento_descubierto", "kg_por_compra"], ascending=[True, False]).reset_index(drop=True),
           "perfil": perfil, "silueta": sil, "ari": ari, "aciertos": aciertos, "total": len(g),
           "inercia": float(km.inertia_), "ari_todas_las_variables": ari_todas}
    if graficos:
        col = {"Mayoristas": TINTA, "Restaurantes y tiendas": QUESO, "Consumidores": LAGO}
        fig, ax = plt.subplots(figsize=(9.5, 4.4))
        for seg, gg in g.groupby("segmento_descubierto"):
            ax.scatter(gg["compras_por_mes"], gg["kg_por_compra"], s=40 + gg["ticket_promedio"] / 12, color=col[seg],
                       alpha=0.75, edgecolor="white", label=f"{seg} ({len(gg)})")
        ax.set_xscale("log")
        ax.set_yscale("log")
        ax.set_xlabel("Compras por mes (escala log)")
        ax.set_ylabel("kg por compra (escala log)")
        _estilo(ax, "Segmentos descubiertos por k-means (tamaño = ticket promedio)")
        ax.legend(frameon=False, fontsize=9)
        out["fig_segmentos"] = _guardar(fig, "segmentos_kmeans.png")
        fig, ax = plt.subplots(figsize=(6.5, 3.4))
        ax.plot(list(sil), list(sil.values()), color=CORTEZA, marker="o", lw=2)
        _estilo(ax, "Coeficiente de silueta según k (más alto = grupos más nítidos)")
        ax.set_xlabel("k (número de grupos)")
        out["fig_silueta"] = _guardar(fig, "segmentos_silueta.png")
    return out


# ====================================================================== ESCENARIO 3 · RECOMPRA
def dataset_recompra(conn: sqlite3.Connection) -> pd.DataFrame:
    """
    Panel cliente × fecha de corte (día 1 de cada mes). Para cada corte, variables con las compras ANTERIORES al corte
    y target = 1 si el cliente compra en los VENTANA_RECOMPRA días siguientes.
    """
    d = _ventas_kg(conn)
    cli = pd.read_sql("SELECT id AS id_cliente, tipo_doc FROM cliente WHERE tipo_doc <> '-' ORDER BY id", conn)
    d = d[d["id_cliente"].isin(cli["id_cliente"])]
    v = d.groupby(["id_cliente", "fecha", "tienda"]).agg(total=("importe", "sum"), kg=("kg", "sum"),
                                                         kg_azul=("kg", lambda s: s[d.loc[s.index, "linea"] == config.LINEA_AZUL].sum())
                                                         ).reset_index().merge(cli, on="id_cliente")
    fin = v["fecha"].max().normalize()
    inicio = (v["fecha"].min().to_period("M") + MESES_HISTORIA_RECOMPRA).to_timestamp()
    cortes = pd.date_range(inicio, fin - timedelta(days=VENTANA_RECOMPRA), freq="MS")
    filas = []
    for corte in cortes:
        antes = v[v["fecha"] < corte]
        despues = v[(v["fecha"] >= corte) & (v["fecha"] < corte + timedelta(days=VENTANA_RECOMPRA))]
        compradores = set(despues["id_cliente"])
        for cid, g in antes.groupby("id_cliente"):
            dias = (corte - g["fecha"].dt.normalize()).dt.days
            filas.append({
                "corte": corte, "id_cliente": cid, "es_empresa": int(g["tipo_doc"].iloc[0] == "RUC"),
                "recencia_dias": int(dias.min()), "antiguedad_dias": int(dias.max()),
                "compras_30d": int((dias <= 30).sum()), "compras_90d": int((dias <= 90).sum()),
                "compras_total": int(len(g)), "monto_90d": round(float(g.loc[dias <= 90, "total"].sum()), 2),
                "ticket_promedio": round(float(g["total"].mean()), 2),
                "kg_por_compra": round(float(g["kg"].mean()), 3),
                "pct_azul": round(float(g["kg_azul"].sum() / max(g["kg"].sum(), 1e-9)), 3),
                "pct_ferias": round(float((g["tienda"] == "FER").mean()), 3),
                "compra_proximos_30d": int(cid in compradores)})
    return pd.DataFrame(filas)


VARIABLES_RECOMPRA = ["es_empresa", "recencia_dias", "antiguedad_dias", "compras_30d", "compras_90d", "compras_total",
                      "monto_90d", "ticket_promedio", "kg_por_compra", "pct_azul", "pct_ferias"]
REGLA = "Regla RFM (compras 90 d)"
LOGISTICA = "Regresión logística"


def entrenar_recompra(conn: sqlite3.Connection, graficos: bool = True) -> dict:
    p = dataset_recompra(conn)
    cortes = sorted(p["corte"].unique())
    corte = pd.Timestamp(cortes[-CORTES_PRUEBA_RECOMPRA]) if len(cortes) > CORTES_PRUEBA_RECOMPRA else pd.Timestamp(cortes[-1])
    tr, te = p[p["corte"] < corte], p[p["corte"] >= corte]
    y_tr, y_te = tr["compra_proximos_30d"], te["compra_proximos_30d"]
    puntajes = te[["corte", "id_cliente", "compra_proximos_30d"]].copy()
    puntajes[REGLA] = te["compras_90d"] - te["recencia_dias"] / 1000      # sin entrenar: más compras recientes = más probable
    modelos = {
        LOGISTICA: make_pipeline(StandardScaler(), LogisticRegression(max_iter=2000)),
        "Red neuronal (MLP)": make_pipeline(StandardScaler(), MLPClassifier(
            hidden_layer_sizes=(12, 6), activation="relu", alpha=1.0, learning_rate_init=0.005, max_iter=2000,
            early_stopping=True, validation_fraction=0.2, n_iter_no_change=40, random_state=SEMILLA)),
    }
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", ConvergenceWarning)
        for n, m in modelos.items():
            m.fit(tr[VARIABLES_RECOMPRA], y_tr)
            puntajes[n] = m.predict_proba(te[VARIABLES_RECOMPRA])[:, 1]
    filas = []
    for n in [REGLA, *modelos]:
        s = puntajes[n]
        top = puntajes.sort_values(n, ascending=False).head(max(1, int(round(0.2 * len(puntajes)))))
        fila = {"Modelo": n, "AUC": roc_auc_score(y_te, s), "Tasa_base_%": 100 * y_te.mean(),
                "Tasa_top20_%": 100 * top["compra_proximos_30d"].mean()}
        fila["Lift_top20"] = fila["Tasa_top20_%"] / fila["Tasa_base_%"]
        if n != REGLA:
            pred = (s >= 0.5).astype(int)
            tn, fp, fn, tp = confusion_matrix(y_te, pred, labels=[0, 1]).ravel()
            fila.update({"Exactitud_%": 100 * (tp + tn) / len(pred), "Precision_%": 100 * tp / max(tp + fp, 1),
                         "Sensibilidad_%": 100 * tp / max(tp + fn, 1), "VP": tp, "FP": fp, "FN": fn, "VN": tn})
        filas.append(fila)
    met = pd.DataFrame(filas)
    # Intervalo de confianza del AUC por remuestreo de CLIENTES (bootstrap, 300 repeticiones)
    rng = np.random.default_rng(SEMILLA)
    clientes = puntajes["id_cliente"].unique()
    por_cliente = {c: puntajes[puntajes["id_cliente"] == c] for c in clientes}
    ic = {n: [] for n in met["Modelo"]}
    for _ in range(300):
        b = pd.concat([por_cliente[c] for c in rng.choice(clientes, len(clientes), replace=True)])
        if b["compra_proximos_30d"].nunique() < 2:
            continue
        for n in ic:
            ic[n].append(roc_auc_score(b["compra_proximos_30d"], b[n]))
    met["AUC_IC95_inf"] = [np.percentile(ic[n], 2.5) for n in met["Modelo"]]
    met["AUC_IC95_sup"] = [np.percentile(ic[n], 97.5) for n in met["Modelo"]]
    coef = (pd.DataFrame({"Variable": VARIABLES_RECOMPRA, "Coeficiente_estandarizado": modelos[LOGISTICA][-1].coef_[0]})
            .sort_values("Coeficiente_estandarizado", key=np.abs, ascending=False).reset_index(drop=True))
    dec = puntajes.sort_values(LOGISTICA, ascending=False).reset_index(drop=True)
    dec["decil"] = (np.arange(len(dec)) * 10 // len(dec)) + 1
    deciles = dec.groupby("decil").agg(clientes=("id_cliente", "size"), compran=("compra_proximos_30d", "sum"),
                                       prob_media=(LOGISTICA, "mean")).reset_index()
    out = {"dataset": p, "metricas": met, "coeficientes": coef, "deciles": deciles, "puntajes": puntajes,
           "n_train": len(tr), "n_test": len(te), "cortes_train": tr["corte"].nunique(), "cortes_test": te["corte"].nunique(),
           "periodo_entrenamiento": (tr["corte"].min().date(), tr["corte"].max().date()),
           "periodo_prueba": (te["corte"].min().date(), te["corte"].max().date())}
    if graficos:
        fig, ax = plt.subplots(figsize=(7.5, 4.2))
        acum = deciles["compran"].cumsum() / deciles["compran"].sum() * 100
        ax.plot([0, *deciles["decil"] * 10], [0, *acum], color=CORTEZA, lw=2.4, marker="o", label=LOGISTICA)
        ax.plot([0, 100], [0, 100], color=PIEDRA, ls="--", label="Al azar")
        _estilo(ax, "Curva de ganancia: % de compradores captados contactando al x % de clientes")
        ax.set_xlabel("% de clientes contactados (ordenados por probabilidad)")
        ax.set_ylabel("% de compradores captados")
        ax.legend(frameon=False)
        out["fig_ganancia"] = _guardar(fig, "recompra_ganancia.png")
        fig, ax = plt.subplots(figsize=(8, 3.8))
        c = coef[::-1]
        ax.barh(c["Variable"], c["Coeficiente_estandarizado"],
                color=[CORTEZA if x < 0 else LAGO for x in c["Coeficiente_estandarizado"]])
        ax.axvline(0, color="#555", lw=0.8)
        _estilo(ax, "Regresión logística: efecto de cada variable (estandarizado)")
        ax.grid(axis="x", color="#EDE4D3")
        ax.grid(axis="y", visible=False)
        out["fig_coeficientes"] = _guardar(fig, "recompra_coeficientes.png")
    return out


def valor_campana(rec: dict, costo_contacto: float = 0.80, uplift: float = 0.10, margen_compra: float = 30.0,
                  pct_contactar: float = 0.20) -> dict:
    """
    Lectura económica de una campaña por WhatsApp al top x % de clientes según el modelo. La propensión dice QUIÉN
    probablemente compra, no a quién la campaña HACE comprar: el efecto incremental (uplift) es un supuesto editable
    que solo un experimento A/B puede medir.
    """
    p = rec["puntajes"]
    ultimo = p[p["corte"] == p["corte"].max()].sort_values(LOGISTICA, ascending=False)
    n = max(1, int(round(pct_contactar * len(ultimo))))
    esperados = ultimo.head(n)[LOGISTICA].sum()
    incrementales = esperados * uplift
    ingreso, costo = incrementales * margen_compra, n * costo_contacto
    return {"clientes_contactados": n, "compradores_esperados": round(float(esperados), 2),
            "compras_incrementales": round(float(incrementales), 2), "margen_incremental": round(float(ingreso), 2),
            "costo_campana": round(costo, 2), "beneficio_neto": round(float(ingreso - costo), 2),
            "roi_%": round(float(100 * (ingreso - costo) / costo), 1), "corte": str(ultimo["corte"].max().date()),
            "supuestos": {"costo_contacto": costo_contacto, "uplift": uplift, "margen_compra": margen_compra,
                          "pct_contactar": pct_contactar}}


def lista_campana(conn: sqlite3.Connection, rec: dict, pct: float = 0.20) -> pd.DataFrame:
    """Clientes del último corte ordenados por probabilidad de compra (para la campaña). Solo lectura."""
    p = rec["puntajes"]
    ult = p[p["corte"] == p["corte"].max()].sort_values(LOGISTICA, ascending=False)
    ult = ult.head(max(1, int(round(pct * len(ult)))))
    cli = pd.read_sql("SELECT id AS id_cliente, nombre, nro_doc, telefono, segmento FROM cliente ORDER BY id", conn)
    out = ult.merge(cli, on="id_cliente", how="left")
    out["probabilidad_%"] = (100 * out[LOGISTICA]).round(1)
    return out[["nombre", "nro_doc", "telefono", "segmento", "probabilidad_%"]]


def margen_promedio_cliente(conn: sqlite3.Connection) -> float:
    """Margen bruto promedio por compra de clientes identificados (valor de venta sin IGV − costo)."""
    return float(conn.execute("""SELECT AVG(v.subtotal - v.costo_total) FROM venta v JOIN cliente c ON c.id = v.id_cliente
                                 WHERE v.estado = 'EMITIDA' AND c.tipo_doc <> '-'""").fetchone()[0] or 0)


# =============================================================================== TODO Y EXPORTAR
VERSION_MODELO = "1.0 · S16"      # súbala al cambiar variables o modelos: queda en el historial y en el informe PDF


def resumen_corrida(r: dict) -> dict:
    """Una fila del historial: qué datos se usaron, con cuántas variables y qué tan bien salió cada escenario."""
    dem, seg, rec, c = r["demanda"], r["segmentos"], r["recompra"], r["auditoria"]["cifras"]
    m = dem.metricas.set_index("Modelo")
    mejor = mejor_modelo(dem)
    auc = rec["metricas"].set_index("Modelo")["AUC"]
    return {"fecha": datetime.now().strftime("%Y-%m-%d %H:%M"), "version": VERSION_MODELO,
            "datos_desde": c["fecha_min"], "datos_hasta": c["fecha_max"], "ventas": c["ventas"],
            "clientes": seg["total"], "variables_demanda": len(VARIABLES_DEMANDA),
            "variables_segmentos": len(VARIABLES_SEGMENTO), "variables_recompra": len(VARIABLES_RECOMPRA),
            "mejor_modelo": mejor, "mae_mejor": round(float(m.loc[mejor, "MAE"]), 3),
            "mae_base": round(float(m.loc[BASE, "MAE"]), 3),
            "mejora_pct": round(float(m.loc[mejor, "Mejora_vs_base_%"]), 1) if mejor != BASE else 0.0,
            "ari_segmentos": round(seg["ari"], 3), "auc_recompra": round(float(auc[LOGISTICA]), 3),
            "litros_semana": round(float(r["pronostico"].groupby("semana")["litros_leche"].sum().mean()), 0)}


def _ruta_historial() -> Path:
    return config.REPORTES_DIR / "ml" / "historial_ml.json"


def leer_historial() -> list[dict]:
    ruta = _ruta_historial()
    try:
        return json.loads(ruta.read_text(encoding="utf-8")) if ruta.exists() else []
    except (OSError, ValueError):
        return []


def registrar_corrida(r: dict) -> list[dict]:
    """
    Agrega la corrida al historial (archivo JSON en reportes/ml, NO en la base de datos). Así se ve cómo cambian los
    resultados cuando llegan más meses de datos o se agregan variables. Corridas idénticas no se repiten.
    """
    h = leer_historial()
    fila = resumen_corrida(r)
    clave = lambda x: {k: v for k, v in x.items() if k != "fecha"}  # noqa: E731
    if not h or clave(h[-1]) != clave(fila):
        h.append(fila)
        ruta = _ruta_historial()
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_text(json.dumps(h, ensure_ascii=False, indent=1), encoding="utf-8")
    return h


def ejecutar_todo(conn: sqlite3.Connection, graficos: bool = True) -> dict:
    aud = auditar_datos(conn)
    dem = entrenar_demanda(conn, graficos)
    seg = segmentar_clientes(conn, graficos=graficos)
    rec = entrenar_recompra(conn, graficos)
    margen = margen_promedio_cliente(conn)
    return {"auditoria": aud, "demanda": dem, "segmentos": seg, "recompra": rec,
            "valor": valor_campana(rec, margen_compra=round(margen, 2)),
            "pronostico": pronosticar(conn, 4, mejor_modelo(dem)),
            "margen_promedio": margen, "campana": lista_campana(conn, rec)}


def resumen_json(r: dict) -> dict:
    """Todas las cifras del módulo en un solo archivo verificable."""
    dem, seg, rec = r["demanda"], r["segmentos"], r["recompra"]
    e = dem.estacionalidad
    return {"auditoria": r["auditoria"]["cifras"], "veredicto": r["auditoria"]["veredicto"],
            "demanda": {"metricas": dem.metricas.round(3).to_dict("records"),
                        "por_serie": dem.metricas.attrs["por_serie"].round(2).to_dict("records"),
                        "dias_prueba": dem.metricas.attrs["dias_prueba"],
                        "importancia": dem.importancia.round(3).head(8).to_dict("records"),
                        "arquitectura_red": dem.arquitectura_red, "estacionalidad": e.to_dict("records"),
                        "corr_base": round(float(np.corrcoef(e["Base_estimado"], e["Base_verdadero"])[0, 1]), 3),
                        "corr_azul": round(float(np.corrcoef(e["Azul_estimado"], e["Azul_verdadero"])[0, 1]), 3)},
            "segmentos": {"ari": round(seg["ari"], 3), "ari_todas_las_variables": round(seg["ari_todas_las_variables"], 3), "aciertos": seg["aciertos"], "total": seg["total"],
                          "silueta": {k: round(v, 3) for k, v in seg["silueta"].items()},
                          "perfil": seg["perfil"].round(3).to_dict("records")},
            "recompra": {"metricas": rec["metricas"].round(3).to_dict("records"), "n_train": rec["n_train"],
                         "n_test": rec["n_test"], "coeficientes": rec["coeficientes"].round(3).to_dict("records")},
            "valor_campana": r["valor"], "margen_promedio": round(r["margen_promedio"], 2),
            "pronostico": [{**x, "semana": str(x["semana"])} for x in r["pronostico"].to_dict("records")]}


def main():
    ap = argparse.ArgumentParser(description="Machine Learning sobre Quesos de Altura S.A.C. (Semana 16)")
    ap.add_argument("accion", choices=["auditar", "demanda", "segmentos", "recompra", "todo"])
    a = ap.parse_args()
    import database
    conn = database.conectar_lectura()                                     # solo lectura (SQLite o nube)
    if a.accion == "auditar":
        aud = auditar_datos(conn)
        for k, v in aud["cifras"].items():
            print(f"{k:34s} {v}")
        print("\nVEREDICTO:", aud["veredicto"])
    elif a.accion == "demanda":
        r = entrenar_demanda(conn)
        print(r.metricas.round(3).to_string(index=False))
        print("\nRed neuronal:", r.arquitectura_red)
        print(r.metricas.attrs["por_serie"].round(3).to_string(index=False))
        print(r.estacionalidad.to_string(index=False))
        print("\nPronóstico de las próximas 4 semanas:\n", pronosticar(conn, 4, mejor_modelo(r)).to_string(index=False))
    elif a.accion == "segmentos":
        r = segmentar_clientes(conn)
        print(r["perfil"].round(2).to_string(index=False))
        print(f"\nÍndice de Rand ajustado vs. segmento registrado: {r['ari']:.3f} · aciertos {r['aciertos']}/{r['total']}"
              f" · con las 5 variables: {r['ari_todas_las_variables']:.3f}")
    elif a.accion == "recompra":
        print(entrenar_recompra(conn)["metricas"].round(3).to_string(index=False))
    else:
        import ml_excel
        r = ejecutar_todo(conn)
        ruta_j = config.REPORTES_DIR / "ml_resultados.json"
        ruta_j.write_text(json.dumps(resumen_json(r), ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        print(f"Resultados: {ruta_j}\nLibro Excel: {ml_excel.exportar_excel(r)}\nGráficos: {_carpeta()}")


if __name__ == "__main__":
    main()
