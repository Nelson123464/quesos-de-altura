"""
ml_excel.py — Libro «QuesosAltura_ML_Semana16.xlsx»: resultados de Machine Learning con fórmulas vivas.

El estudiante puede auditar cada métrica en Excel: los errores, el MAE, el WAPE, el RMSE, los litros de leche, las
tasas por decil, la ganancia acumulada y el ROI de la campaña se calculan con fórmulas sobre las predicciones que
exportó Python. Las celdas amarillas son SUPUESTOS editables.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.chart import LineChart, Reference
from openpyxl.chart.series import SeriesLabel
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

import config
import excel_automation as ea
import ml_quesos as ml

AMARILLO = ea.PatternFill("solid", fgColor="FFF2CC")
NOMBRE_LIBRO = "QuesosAltura_ML_Semana16.xlsx"


def _hoja(wb, nombre, titulo, sub, n_cols):
    ws = wb.create_sheet(nombre)
    ea.encabezado(ws, titulo, sub, n_cols)
    ws["A4"] = f"Generado por ml_quesos.py (Semana 16 · Machine Learning) el {datetime.now():%d/%m/%Y %H:%M}"
    ws["A4"].font = Font(name="Calibri", size=8, italic=True, color="9FB0CC")
    return ws


def _nota(ws, celda, texto, color="5B6475"):
    ws[celda] = texto
    ws[celda].font = Font(name="Calibri", size=9, italic=True, color=color)


def exportar_excel(r: dict, carpeta: Path | None = None) -> str:
    wb = Workbook()
    portada = wb.active
    portada.title = "Portada"
    ea.encabezado(portada, f"Machine Learning y redes neuronales · {config.EMPRESA['razon_social']}",
                  "Informática Empresarial (ECO303) · Semana 16 · FIE – UNA Puno", 6)
    hojas = [("Auditoria", "Fase A: qué registra cada módulo del sistema y si sirve para entrenar modelos"),
             ("Pronostico_Prueba", "Escenario 1: kilos reales vs. predichos por semana en el periodo de prueba (errores en fórmulas)"),
             ("Metricas_Demanda", "MAE, RMSE, WAPE y sesgo semanales calculados con fórmulas sobre la hoja anterior"),
             ("Estacionalidad", "¿Recupera el análisis la estacionalidad verdadera del simulador? (CORREL)"),
             ("Leche_4_Semanas", "Pronóstico de kilos y LITROS DE LECHE a comprar, con supuestos editables"),
             ("Segmentos_Kmeans", "Escenario 2: segmentos de clientes descubiertos por k-means"),
             ("Recompra_Deciles", "Escenario 3: tasa de compra, ganancia acumulada y lift por decil"),
             ("Recompra_Metricas", "AUC con intervalo de confianza, matriz de confusión y coeficientes"),
             ("Valor_Economico", "ROI de una campaña por WhatsApp: supuestos amarillos editables")]
    portada["A6"], portada["B6"] = "Hoja", "Contenido"
    for c in ("A6", "B6"):
        portada[c].font, portada[c].fill = ea.F_CABECERA, ea.RELLENO_CABECERA
    for i, (h, d) in enumerate(hojas, 7):
        portada.cell(i, 1, h).hyperlink = f"#'{h}'!A1"
        portada.cell(i, 1).font = Font(name="Calibri", size=10, color="1D4ED8", underline="single")
        portada.cell(i, 2, d).font = ea.F_NORMAL
    portada.column_dimensions["A"].width, portada.column_dimensions["B"].width = 24, 95
    _nota(portada, "A18", "PRECAUCIÓN METODOLÓGICA: los datos son simulados con semilla fija (semilla.py, ene–nov 2026). "
                         "Con datos reales los errores serán mayores. Ninguna celda de este libro modifica la base de datos.",
          ea.ROJO)

    # ---------------- Auditoría
    aud = r["auditoria"]
    ws = _hoja(wb, "Auditoria", "Fase A · Aptitud de los datos para Machine Learning", aud["veredicto"], 6)
    df = pd.DataFrame(aud["modulos"], columns=["Módulo", "Tablas", "Campos clave", "Registra", "Aptitud", "Justificación"])
    i, u = ea.escribir_tabla(ws, df, anchos={"Módulo": 22, "Tablas": 34, "Campos clave": 40, "Registra": 11,
                                             "Aptitud": 11, "Justificación": 80})
    for f in range(i, u + 1):
        c = ws.cell(f, 5)
        c.fill = {"APTO": ea.RELLENO_VERDE, "PARCIAL": ea.RELLENO_AMBAR, "NO APTO": ea.RELLENO_ROJO}[c.value]
        for j in (3, 6):
            ws.cell(f, j).alignment = ea.Alignment(wrap_text=True, vertical="top")
    f0 = u + 2
    ws.cell(f0, 1, "Lo que el sistema NO registra").font = ea.F_TOTAL
    falt = pd.DataFrame(aud["faltantes"], columns=["Dato faltante", "Situación actual", "Remediación propuesta"])
    ea.escribir_tabla(ws, falt, fila=f0 + 1, filtro=False)
    f1 = f0 + len(falt) + 3
    ws.cell(f1, 1, "Cifras de la base auditada").font = ea.F_TOTAL
    for k, (cl, v) in enumerate(aud["cifras"].items(), f1 + 1):
        ws.cell(k, 1, cl).font = ea.F_NORMAL
        ws.cell(k, 2, v).font = ea.F_NORMAL
    ws.freeze_panes = None

    # ---------------- Pronóstico de prueba (semanal) con errores en fórmulas
    dem = r["demanda"]
    cols = [ml.BASE, "Regresión Ridge", "Bosque aleatorio", "Red neuronal (MLP)"]
    sem = dem.metricas.attrs["semanal"].copy()
    sem["serie"] = [ml.NOMBRE_SERIE[(t, c)] for t, c in zip(sem["tienda"], sem["canal"])]
    t = sem[["semana", "serie", "kg", *cols]].sort_values(["serie", "semana"]).reset_index(drop=True)
    t = t.rename(columns={"kg": "kg reales"})
    for c in cols:
        t[c] = t[c].round(2)
    n, ini = len(t), ea.FILA_CABECERA + 1
    for k, c in enumerate(cols):
        col_pred = get_column_letter(4 + k)
        t[f"Error abs · {c.split(' (')[0]}"] = [f"=ABS(C{ini + j}-{col_pred}{ini + j})" for j in range(n)]
    ws = _hoja(wb, "Pronostico_Prueba", "Escenario 1 · Kilos por semana: real vs. predicho (ago–nov 2026)",
               "Los modelos predicen día por día (calendario de ferias, día de la semana, fiestas) y aquí se suman por "
               "semana · Entrenamiento: ene–jul 2026", 11)
    i, u = ea.escribir_tabla(ws, t, formatos={"semana": ea.FMT_FECHA, "kg reales": "0.00", **{c: "0.00" for c in cols},
                                              **{c: "0.00" for c in t.columns if c.startswith("Error")}})
    ch = LineChart()
    ch.title, ch.height, ch.width = "Planta · empresas: kg reales vs. red neuronal", 7.5, 18
    filas = t.index[t["serie"] == ml.NOMBRE_SERIE[("PUN", "Empresas")]]
    a, b = ini + filas.min(), ini + filas.max()
    for col, nombre in ((3, "Real"), (4, "Línea base"), (7, "Red neuronal")):
        ch.add_data(Reference(ws, min_col=col, min_row=a, max_row=b), titles_from_data=False)
        ch.series[-1].tx = SeriesLabel(v=nombre)
    ch.set_categories(Reference(ws, min_col=1, min_row=a, max_row=b))
    ch.y_axis.title = "kg"
    ch.x_axis.number_format = "dd/mm"
    ea.pulir_grafico(ch)
    ws.add_chart(ch, "M6")

    # ---------------- Métricas con fórmulas
    wm = _hoja(wb, "Metricas_Demanda", "Escenario 1 · Métricas de error semanales calculadas con fórmulas",
               "MAE = promedio del error absoluto · RMSE penaliza errores grandes · WAPE = error total / kg totales · "
               "Sesgo = (predicho − real) / real", 7)
    cab = ["Modelo", "MAE semanal", "RMSE", "WAPE", "Sesgo", "Mejora vs. base", "MAE diario (Python)"]
    for j, h in enumerate(cab, 1):
        c = wm.cell(6, j, h)
        c.font, c.fill, c.alignment, c.border = ea.F_CABECERA, ea.RELLENO_CABECERA, ea.CENTRO, ea.BORDE
    P = "Pronostico_Prueba!"
    mt = dem.metricas.set_index("Modelo")
    for k, c in enumerate(cols):
        f = 7 + k
        err = f"{P}{get_column_letter(8 + k)}{i}:{get_column_letter(8 + k)}{u}"
        pred = f"{P}{get_column_letter(4 + k)}{i}:{get_column_letter(4 + k)}{u}"
        real = f"{P}C{i}:C{u}"
        vals = [c, f"=AVERAGE({err})", f"=SQRT(SUMXMY2({real},{pred})/COUNT({real}))", f"=SUM({err})/SUM({real})",
                f"=(SUM({pred})-SUM({real}))/SUM({real})", f"=($B$7-B{f})/$B$7", round(float(mt.loc[c, "MAE"]), 3)]
        for j, v in enumerate(vals, 1):
            cell = wm.cell(f, j, v)
            cell.border, cell.font = ea.BORDE, ea.F_NORMAL
            cell.number_format = {2: "0.00", 3: "0.00", 4: ea.FMT_PCT, 5: ea.FMT_PCT, 6: ea.FMT_PCT, 7: "0.000"}.get(j, "General")
    _nota(wm, "A12", "La línea base es el promedio de los últimos 28 días: no sabe que el stand de ferias solo abre fines de "
                     "semana y en fiestas, ni que la planta vende menos los domingos. Los modelos sí lo aprenden.")
    _nota(wm, "A13", "Los pedidos de empresas son grandes y casi al azar: ahí ningún modelo baja mucho el error. Es ruido "
                     "propio del negocio, no un defecto del modelo.")
    wm.column_dimensions["A"].width = 30
    for col in "BCDEFG":
        wm.column_dimensions[col].width = 16
    wm["A15"] = "Error diario por serie (Python)"
    wm["A15"].font = ea.F_TOTAL
    ps = dem.metricas.attrs["por_serie"].round(3)
    ea.escribir_tabla(wm, ps, fila=16, filtro=False)
    wm.freeze_panes = None

    # ---------------- Estacionalidad
    we = _hoja(wb, "Estacionalidad", "¿El análisis recupera el patrón verdadero del simulador?",
               "Índice mensual 2026 en la tienda de planta (kg por día / promedio) frente al factor que usó semilla.py", 5)
    e = dem.estacionalidad
    i2, u2 = ea.escribir_tabla(we, e, formatos={c: "0.000" for c in e.columns[1:]}, filtro=False)
    we.cell(u2 + 2, 1, "Correlación línea base").font = ea.F_TOTAL
    we.cell(u2 + 2, 2, f"=CORREL(B{i2}:B{u2},C{i2}:C{u2})").number_format = "0.000"
    we.cell(u2 + 3, 1, "Correlación queso azul").font = ea.F_TOTAL
    we.cell(u2 + 3, 2, f"=CORREL(D{i2}:D{u2},E{i2}:E{u2})").number_format = "0.000"
    lc = LineChart()
    lc.title, lc.height, lc.width = "Índice estacional: estimado vs. verdadero", 7.5, 16
    lc.add_data(Reference(we, min_col=2, max_col=5, min_row=i2 - 1, max_row=u2), titles_from_data=True)
    lc.set_categories(Reference(we, min_col=1, min_row=i2, max_row=u2))
    ea.pulir_grafico(lc)
    we.add_chart(lc, "G6")

    # ---------------- Pronóstico 4 semanas + leche a comprar
    wf = _hoja(wb, "Leche_4_Semanas", "Pronóstico de las próximas 4 semanas: kilos de queso y litros de leche",
               f"Modelo ganador de la prueba ({r['pronostico']['modelo'].iloc[0]}) reentrenado con toda la historia · "
               "pronóstico recursivo día por día", 10)
    wf["A6"], wf["B6"] = "Litros de leche por kg", ml.LITROS_POR_KG
    wf["A7"], wf["B7"] = "Colchón de seguridad", 0.15
    wf["A8"], wf["B8"] = "Precio de la leche (S/ por litro)", 1.20
    for c in ("B6", "B7", "B8"):
        wf[c].fill, wf[c].border = AMARILLO, ea.BORDE
    wf["B7"].number_format = ea.FMT_PCT
    wf["B8"].number_format = ea.FMT_SOLES
    _nota(wf, "C6", "Supuestos editables (celdas amarillas): los litros y el costo se recalculan solos.")
    _nota(wf, "C7", "Diciembre no tiene historia (la campaña navideña no está en los datos): el colchón cubre ese riesgo.",
          ea.ROJO)
    fu = r["pronostico"][["semana", "desde", "hasta", "serie", "kg_pronosticados", "kg_base", "kg_azul"]].copy()
    fu["desde"], fu["hasta"] = pd.to_datetime(fu["desde"]), pd.to_datetime(fu["hasta"])
    fu = fu.rename(columns={"kg_pronosticados": "Kg pronosticados", "kg_base": "Kg línea base", "kg_azul": "Kg queso azul"})
    ini_f = 11
    fu["Litros de leche"] = [f"=ROUNDUP(E{ini_f + j}*$B$6*(1+$B$7),0)" for j in range(len(fu))]
    fu["Costo de la leche (S/)"] = [f"=H{ini_f + j}*$B$8" for j in range(len(fu))]
    _, uf = ea.escribir_tabla(wf, fu, fila=10, formatos={"desde": ea.FMT_FECHA, "hasta": ea.FMT_FECHA,
                                                         "Kg pronosticados": "0.0", "Kg línea base": "0.0",
                                                         "Kg queso azul": "0.0", "Litros de leche": ea.FMT_ENTERO,
                                                         "Costo de la leche (S/)": ea.FMT_SOLES})
    ea.fila_total(wf, uf + 1, "TOTAL 4 semanas", 9, {5: f"=SUM(E{ini_f}:E{uf})", 6: f"=SUM(F{ini_f}:F{uf})",
                                                      7: f"=SUM(G{ini_f}:G{uf})", 8: f"=SUM(H{ini_f}:H{uf})",
                                                      9: f"=SUM(I{ini_f}:I{uf})"},
                  {5: "0.0", 6: "0.0", 7: "0.0", 8: ea.FMT_ENTERO, 9: ea.FMT_SOLES})
    wf.freeze_panes = None

    # ---------------- Segmentos
    seg = r["segmentos"]
    wp = _hoja(wb, "Segmentos_Kmeans", f"Escenario 2 · Segmentos de clientes descubiertos por k-means (k = 3)",
               f"Índice de Rand ajustado frente al segmento registrado = {seg['ari']:.3f} · aciertos "
               f"{seg['aciertos']}/{seg['total']} · con las 5 variables = {seg['ari_todas_las_variables']:.3f}", 11)
    h = seg["clientes"][["nombre", "tipo_doc", "ciudad", "compras_por_mes", "kg_por_compra", "ticket_promedio",
                         "pct_piezas_1kg", "pct_azul", "segmento_descubierto", "segmento_registrado"]].copy()
    i3, u3 = ea.escribir_tabla(wp, h, formatos={"compras_por_mes": "0.00", "kg_por_compra": "0.00",
                                                "ticket_promedio": ea.FMT_SOLES, "pct_piezas_1kg": ea.FMT_PCT,
                                                "pct_azul": ea.FMT_PCT})
    wp.cell(u3 + 1, 1, "Coincidencias").font = ea.F_TOTAL
    wp.cell(u3 + 1, 10, f"=SUMPRODUCT(--(I{i3}:I{u3}=J{i3}:J{u3}))").font = ea.F_TOTAL
    c0 = u3 + 3
    wp.cell(c0, 1, "Perfil promedio de cada segmento y acción comercial sugerida").font = ea.F_TOTAL
    ea.escribir_tabla(wp, seg["perfil"].round(3), fila=c0 + 1, filtro=False)
    s0 = c0 + 6
    wp.cell(s0, 1, "Coeficiente de silueta por k").font = ea.F_TOTAL
    for j, (k, v) in enumerate(seg["silueta"].items()):
        wp.cell(s0 + 1, 1 + j, f"k = {k}")
        wp.cell(s0 + 2, 1 + j, round(v, 3))
    wp.freeze_panes = None

    # ---------------- Recompra deciles con fórmulas
    rec = r["recompra"]
    wd = _hoja(wb, "Recompra_Deciles", "Escenario 3 · ¿Comprará el cliente en los próximos 30 días? Ganancia por decil",
               f"Regresión logística · prueba: {rec['cortes_test']} cortes mensuales, {rec['n_test']} observaciones cliente-mes", 8)
    dd = rec["deciles"][["decil", "clientes", "compran", "prob_media"]].copy()
    dd["prob_media"] = dd["prob_media"].round(4)
    f6 = 7
    m_ = len(dd)
    dd["Tasa de compra"] = [f"=C{f6 + j}/B{f6 + j}" for j in range(m_)]
    dd["% compradores captados (acum.)"] = [f"=SUM($C${f6}:C{f6 + j})/SUM($C${f6}:$C${f6 + m_ - 1})" for j in range(m_)]
    dd["% clientes contactados (acum.)"] = [f"=SUM($B${f6}:B{f6 + j})/SUM($B${f6}:$B${f6 + m_ - 1})" for j in range(m_)]
    dd["Lift del decil"] = [f"=E{f6 + j}/(SUM($C${f6}:$C${f6 + m_ - 1})/SUM($B${f6}:$B${f6 + m_ - 1}))" for j in range(m_)]
    _, ud = ea.escribir_tabla(wd, dd, formatos={"prob_media": "0.000", "Tasa de compra": ea.FMT_PCT,
                                                "% compradores captados (acum.)": ea.FMT_PCT,
                                                "% clientes contactados (acum.)": ea.FMT_PCT, "Lift del decil": "0.00"},
                              filtro=False)
    _nota(wd, f"A{ud + 2}", "Lectura: el decil 1 son los clientes con mayor probabilidad. Lift > 1 = compran más que el promedio.")
    _nota(wd, f"A{ud + 3}", "Ojo: propensión no es efecto de la campaña. Los del decil 1 quizá comprarían igual sin mensaje.", ea.ROJO)
    wd.freeze_panes = None

    # ---------------- Recompra métricas
    wr = _hoja(wb, "Recompra_Metricas", "Escenario 3 · Comparación de modelos de clasificación",
               "AUC = probabilidad de que el modelo ordene mejor a un comprador que a un no comprador (0.5 = azar)", 10)
    met = rec["metricas"].copy()
    ea.escribir_tabla(wr, met.round(3), filtro=False)
    c1 = 6 + len(met) + 3
    wr.cell(c1, 1, "Coeficientes estandarizados de la regresión logística").font = ea.F_TOTAL
    ea.escribir_tabla(wr, rec["coeficientes"].round(3), fila=c1 + 1, filtro=False)
    wr.freeze_panes = None

    # ---------------- Valor económico
    v = r["valor"]
    wv = _hoja(wb, "Valor_Economico", "¿Vale la pena una campaña por WhatsApp al 20 % de clientes con mayor propensión?",
               f"Corte {v['corte']} · celdas amarillas = supuestos editables; el resto son fórmulas", 4)
    filas = [("Clientes contactados", v["clientes_contactados"], "#,##0", False),
             ("Suma de probabilidades de compra del grupo (modelo)", v["compradores_esperados"], "0.00", False),
             ("Efecto incremental de la campaña (uplift)", v["supuestos"]["uplift"], ea.FMT_PCT, True),
             ("Margen bruto promedio por compra (S/, base de datos)", v["supuestos"]["margen_compra"], ea.FMT_SOLES, True),
             ("Costo por contacto (S/)", v["supuestos"]["costo_contacto"], ea.FMT_SOLES, True),
             ("Compras incrementales", "=B8*B9", "0.00", False),
             ("Margen incremental (S/)", "=B12*B10", ea.FMT_SOLES, False),
             ("Costo de la campaña (S/)", "=B7*B11", ea.FMT_SOLES, False),
             ("Beneficio neto (S/)", "=B13-B14", ea.FMT_SOLES, False),
             ("ROI", "=B15/B14", ea.FMT_PCT, False),
             ("Uplift de equilibrio (beneficio = 0)", "=B14/(B8*B10)", ea.FMT_PCT, False)]
    for k, (et, val, fmt, edit) in enumerate(filas, 7):
        wv.cell(k, 1, et).font = ea.F_NORMAL
        c = wv.cell(k, 2, val)
        c.number_format, c.border = fmt, ea.BORDE
        if edit:
            c.fill = AMARILLO
        if et.startswith(("Beneficio", "ROI")):
            wv.cell(k, 1).font = ea.F_TOTAL
            c.font = ea.F_TOTAL
    wv.column_dimensions["A"].width, wv.column_dimensions["B"].width = 58, 16
    _nota(wv, "A19", "El uplift solo se conoce con un experimento A/B: enviar el mensaje a la mitad del grupo elegido al azar "
                     "y comparar su tasa de compra con la otra mitad.")
    _nota(wv, "A20", "La fila «Uplift de equilibrio» dice cuánto debe mover la campaña la compra para no perder dinero.")

    for ws_ in wb.worksheets:
        ea.configurar_impresion(ws_)
    carpeta = Path(carpeta) if carpeta else config.REPORTES_DIR
    carpeta.mkdir(parents=True, exist_ok=True)
    ruta = carpeta / NOMBRE_LIBRO
    wb.save(ruta)
    return str(ruta)
