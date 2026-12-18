"""
ml_pdf.py — Informe PDF «Analítica predictiva» con los resultados del Machine Learning (Semana 16).

Reúne en un documento descargable lo que muestra la vista del panel: auditoría de datos, los tres escenarios con
sus gráficos, las notas de interpretación, las variables usadas por cada modelo y el HISTORIAL de entrenamientos.
Quesos de Altura es un proyecto en desarrollo: el informe documenta con qué datos y variables se obtuvo cada resultado
para comparar las versiones del modelo a medida que se registren más meses y se agreguen variables.
Usa la misma plantilla (reportes.Documento) que los demás reportes de la empresa.
"""
from __future__ import annotations

from pathlib import Path

import config
import ml_quesos as ml
import reportes as rp

COLOR_AVISO = {"info": ("#EEF4F8", "#2E6E95"), "ojo": ("#FBEDE8", "#B3402A"), "ok": ("#EDF4E8", "#4E7D3A"),
               "dato": ("#FAF6EC", "#B78E3E")}
TITULO_AVISO = {"info": "Cómo leerlo", "ojo": "Ojo", "ok": "Resultado", "dato": "Para el futuro"}


def _aviso(doc, texto: str, tipo: str = "info"):
    """Recuadro de nota con borde de color a la izquierda (información, advertencia, resultado o mejora futura)."""
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, Table, TableStyle
    fondo, borde = COLOR_AVISO[tipo]
    e = ParagraphStyle("av", fontName=doc.fn, fontSize=8.4, leading=11, textColor=doc.c.HexColor("#2B2118"))
    t = Table([[Paragraph(f"<font name='{doc.fb}' color='{borde}'>{TITULO_AVISO[tipo]}:</font> {texto}", e)]],
              colWidths=[doc.tamano[0] - 72])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), doc.c.HexColor(fondo)),
                           ("LINEBEFORE", (0, 0), (0, -1), 3, doc.c.HexColor(borde)),
                           ("LEFTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 4),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    doc.bloques.append(t)
    doc.espacio(5)


def _imagen(doc, ruta, ancho_max: float | None = None, alto_max: float = 330):
    """Inserta un gráfico PNG escalado al ancho útil de la página."""
    if not ruta or not Path(ruta).exists():
        return
    from reportlab.lib.utils import ImageReader
    from reportlab.platypus import Image
    w, h = ImageReader(str(ruta)).getSize()
    ancho = min(ancho_max or (doc.tamano[0] - 72), doc.tamano[0] - 72)
    alto = ancho * h / w
    if alto > alto_max:
        alto, ancho = alto_max, alto_max * w / h
    doc.bloques.append(Image(str(ruta), width=ancho, height=alto))
    doc.espacio(4)


def _juntos(doc, desde: int):
    """Agrupa los bloques agregados desde «desde» para que un título nunca quede solo al pie de una página."""
    from reportlab.platypus import KeepTogether
    grupo = doc.bloques[desde:]
    del doc.bloques[desde:]
    doc.bloques.append(KeepTogether(grupo))


def _salto(doc):
    from reportlab.platypus import PageBreak
    doc.bloques.append(PageBreak())


def _f(x) -> str:
    """Fecha date/str → dd/mm/aaaa."""
    s = str(x)[:10]
    return f"{s[8:10]}/{s[5:7]}/{s[:4]}"


def _variables(doc, titulo: str, variables: list[str]):
    i = len(doc.bloques)
    doc.texto(f"<b>{titulo}</b> ({len(variables)} variables)", "p")
    doc.tabla(["Variable", "Qué mide"], [[v, ml.DESCRIPCION_VARIABLES.get(v, "— (describa la variable nueva en "
                                                                         "ml_quesos.DESCRIPCION_VARIABLES)")]
                                        for v in variables], [1.3, 4.7], chica=True)
    _juntos(doc, i)


def informe_pdf(r: dict, historial: list[dict] | None = None, generado_por: str = "") -> bytes:
    """Devuelve los bytes del informe PDF a partir del resultado de ml_quesos.ejecutar_todo()."""
    aud, dem, seg, rec, val, pr = r["auditoria"], r["demanda"], r["segmentos"], r["recompra"], r["valor"], r["pronostico"]
    c = aud["cifras"]
    m = dem.metricas.set_index("Modelo")
    mejor = ml.mejor_modelo(dem)
    mejora = float(m.loc[mejor, "Mejora_vs_base_%"]) if mejor != ml.BASE else 0.0
    auc = rec["metricas"].set_index("Modelo")
    litros = pr.groupby("semana")["litros_leche"].sum()
    historial = historial if historial is not None else [ml.resumen_corrida(r)]
    ent, pru = dem.metricas.attrs["periodo_entrenamiento"], dem.metricas.attrs["periodo_prueba"]

    doc = rp.Documento("ANALÍTICA PREDICTIVA", f"Datos del {_f(c['fecha_min'])} al {_f(c['fecha_max'])} · "
                                               f"modelo {ml.VERSION_MODELO}", generado_por)
    doc.pares([("Datos", f"{c['ventas']:,} ventas · {c['kg_vendidos']:,.0f} kg · {c['meses_de_historia']} meses"),
               ("Versión", ml.VERSION_MODELO),
               ("Clientes", f"{c['clientes_identificados']} ({c['clientes_empresa']} empresas con RUC)"),
               ("Producción", f"{c['ordenes_produccion']} órdenes · {c['litros_leche_procesados']:,.0f} L de leche"),
               ("Entrenamiento", f"{_f(ent[0])} al {_f(ent[1])} (demanda)"),
               ("Prueba", f"{_f(pru[0])} al {_f(pru[1])} (demanda)")])
    doc.kpis([("Mejor modelo de demanda", mejor), ("Mejora vs. línea base", f"{mejora:.1f} %"),
              ("Leche a acopiar", f"{litros.mean():,.0f} L/sem"), ("Segmentos bien agrupados", f"{seg['aciertos']}/{seg['total']}"),
              ("AUC recompra", f"{auc.loc[ml.LOGISTICA, 'AUC']:.3f}")], {1: rp.VERDE if mejora > 0 else rp.ROJO})

    doc.seccion("Resumen ejecutivo")
    for t in [
        f"<b>Producción y leche.</b> El modelo {mejor} se equivoca {mejora:.0f} % menos que el promedio de los últimos 28 "
        f"días al pronosticar los kilos diarios. Para las próximas 4 semanas sugiere acopiar en promedio "
        f"<b>{litros.mean():,.0f} litros de leche por semana</b> ({pr['kg_pronosticados'].sum() / 4:,.0f} kg de queso).",
        f"<b>Clientes.</b> Sin conocer el segmento de nadie, k-means separó a los clientes en {len(seg['perfil'])} grupos "
        f"que coinciden con los registrados en {seg['aciertos']} de {seg['total']} casos: cada grupo pide una estrategia "
        "comercial distinta (tabla de la sección 2).",
        f"<b>Recompra.</b> La regresión logística ordena a los clientes según su probabilidad de comprar en 30 días "
        f"(AUC {auc.loc[ml.LOGISTICA, 'AUC']:.2f}); la regla simple de «compras en 90 días» logra "
        f"{auc.loc[ml.REGLA, 'AUC']:.2f}. El modelo agrega poco sobre la regla: conviene usar la regla y el modelo juntos.",
        "<b>Siguiente paso.</b> Los resultados se recalculan solos con cada mes nuevo de ventas. Registrar los datos que "
        "faltan (sección «Lo que el sistema no registra») es lo que más mejoraría los modelos.",
    ]:
        doc.texto("• " + t)
    _aviso(doc, "Datos de demostración generados con semilla fija (semilla.py). Con datos reales los errores serán "
                "mayores. Ninguna predicción modifica ventas, stock, producción ni caja: los modelos solo leen la base.", "ojo")

    # ---------------- Auditoría
    doc.seccion("Fase A · ¿Sirven los datos del sistema para entrenar modelos?")
    doc.texto(f"<b>Veredicto:</b> {aud['veredicto']}")
    doc.tabla(["Módulo", "Tablas", "Registra", "Aptitud", "Justificación"],
              [[x[0], x[1], x[3], x[4], x[5]] for x in aud["modulos"]], [1.5, 2.0, 0.95, 0.95, 4.2],
              resaltar=lambda f: {"APTO": "#EDF4E8", "PARCIAL": "#FBF0D2", "NO APTO": "#FBEDE8"}[f[3]], chica=True)
    i = len(doc.bloques)
    doc.texto("<b>Lo que el sistema no registra (y cómo remediarlo)</b>")
    doc.tabla(["Dato faltante", "Situación actual", "Remediación propuesta"], [list(x) for x in aud["faltantes"]],
              [1.4, 3.0, 3.6], chica=True)
    _juntos(doc, i)

    # ---------------- Escenario 1
    _salto(doc)
    doc.seccion("1 · Pronóstico de kilos de queso y litros de leche")
    doc.texto(f"Los modelos predicen los kg vendidos cada día por local y canal (público y empresas) y se evalúan con "
              f"{dem.metricas.attrs['dias_prueba']} días que NO vieron al entrenar ({_f(pru[0])} al {_f(pru[1])}).")
    doc.tabla(["Modelo", "MAE kg/día", "RMSE", "WAPE", "Sesgo", "Mejora vs. base", "MAE kg/semana"],
              [[x["Modelo"], f"{x['MAE']:.2f}", f"{x['RMSE']:.2f}", f"{x['WAPE_%']:.1f} %", f"{x['Sesgo_%']:+.1f} %",
                f"{x['Mejora_vs_base_%']:.1f} %", f"{x['MAE_semanal']:.1f}"] for _, x in dem.metricas.iterrows()],
              [2.6, 1, 0.9, 0.9, 0.9, 1.2, 1.2], {1, 2, 3, 4, 5, 6},
              resaltar=lambda f: "#EDF4E8" if f[0] == mejor else None)
    ps = dem.metricas.attrs["por_serie"]
    doc.tabla(["Serie", "kg por día", "MAE línea base", "MAE bosque", "MAE red neuronal", "Mejora red"],
              [[x.Serie, f"{x.Kg_dia:.2f}", f"{x.MAE_base:.2f}", f"{x.MAE_bosque:.2f}", f"{x.MAE_red:.2f}",
                f"{x._6:.1f} %"] for x in ps.itertuples()], [2.4, 1, 1.1, 1, 1.2, 1], {1, 2, 3, 4, 5}, chica=True)
    _imagen(doc, dem.figuras.get("real_vs_predicho"), alto_max=380)
    _aviso(doc, "MAE = error promedio en kg (más bajo, mejor). La línea base es el promedio de los últimos 28 días: no sabe "
                "que el stand de ferias solo abre fines de semana y en fiestas, ni que la planta vende menos los domingos. "
                "Por eso en ferias el modelo mejora mucho más.", "info")
    _aviso(doc, "Los pedidos de empresas (facturas) son grandes y llegan casi al azar: ningún modelo baja mucho ese error. "
                "Es variación propia del negocio; conviene acordar pedidos programados con los clientes empresariales.", "ojo")
    i = len(doc.bloques)
    doc.texto(f"<b>Pronóstico de las próximas 4 semanas</b> (modelo: {pr['modelo'].iloc[0]}, reentrenado con toda la historia)")
    doc.tabla(["Semana", "Del", "Al", "Serie", "kg total", "kg línea base", "kg azul", "Leche (L)"],
              [[x.semana, _f(x.desde), _f(x.hasta), x.serie, f"{x.kg_pronosticados:.1f}", f"{x.kg_base:.1f}",
                f"{x.kg_azul:.1f}", f"{x.litros_leche:,.0f}"] for x in pr.itertuples()],
              [0.7, 1, 1, 2.3, 0.9, 1, 0.8, 0.9], {0, 4, 5, 6, 7}, chica=True,
              total=["", "", "", "TOTAL 4 semanas", f"{pr['kg_pronosticados'].sum():.1f}", f"{pr['kg_base'].sum():.1f}",
                     f"{pr['kg_azul'].sum():.1f}", f"{pr['litros_leche'].sum():,.0f}"])
    _juntos(doc, i)
    _aviso(doc, "Diciembre no tiene historia (la campaña navideña aún no está en los datos): el pronóstico no anticipa ese "
                "pico. Agregue un colchón de seguridad al acopio de leche (en el libro Excel es un supuesto editable).", "ojo")
    e = dem.estacionalidad
    _aviso(doc, f"El análisis recupera la estacionalidad que puso el simulador: correlación "
                f"{e['Base_estimado'].corr(e['Base_verdadero']):.2f} en la línea base y "
                f"{e['Azul_estimado'].corr(e['Azul_verdadero']):.2f} en el queso azul (1 = idéntica).", "ok")

    # ---------------- Escenario 2
    _salto(doc)
    doc.seccion("2 · Segmentos de clientes descubiertos por k-means")
    doc.texto(f"k-means agrupa a los {seg['total']} clientes identificados según cómo compran, sin conocer su segmento. "
              f"Coincidencia con el segmento registrado: índice de Rand ajustado = {seg['ari']:.3f} "
              f"({seg['aciertos']} de {seg['total']}).")
    doc.tabla(["Segmento", "Clientes", "Compras/mes", "kg/compra", "Ticket", "% piezas 1 kg", "Acción sugerida"],
              [[x.segmento_descubierto, x.clientes, f"{x.compras_por_mes:.1f}", f"{x.kg_por_compra:.1f}",
                rp.soles(x.ticket_promedio), f"{100 * x.pct_piezas_1kg:.0f} %", x.accion] for x in seg["perfil"].itertuples()],
              [1.5, 0.7, 0.8, 0.8, 0.9, 0.9, 3.6], {1, 2, 3, 4, 5}, chica=True)
    _imagen(doc, seg.get("fig_segmentos"), alto_max=300)
    _aviso(doc, f"Más variables no siempre es mejor: si se agregan la frecuencia de compra y el % de queso azul, el índice "
                f"baja a {seg['ari_todas_las_variables']:.2f} porque mezcla consumidores frecuentes con restaurantes.", "info")
    mal = seg["clientes"][seg["clientes"]["segmento_descubierto"] != seg["clientes"]["segmento_registrado"]]
    if len(mal):
        doc.tabla(["Cliente", "Segmento descubierto", "Segmento registrado"],
                  [[x.nombre, x.segmento_descubierto, x.segmento_registrado] for x in mal.itertuples()], [3, 2, 2], chica=True)
        _aviso(doc, "Estos clientes compran distinto a su segmento registrado: revise su ficha o su trato comercial.", "ojo")

    # ---------------- Escenario 3
    _salto(doc)
    doc.seccion("3 · ¿Qué clientes comprarán en los próximos 30 días?")
    doc.texto(f"Entrenamiento: {rec['n_train']} observaciones cliente-mes (cortes del {_f(rec['periodo_entrenamiento'][0])} "
              f"al {_f(rec['periodo_entrenamiento'][1])}) · prueba: {rec['n_test']} (cortes del "
              f"{_f(rec['periodo_prueba'][0])} al {_f(rec['periodo_prueba'][1])}).")
    doc.tabla(["Modelo", "AUC", "IC 95 %", "Tasa base", "Tasa top 20 %", "Lift top 20 %"],
              [[x["Modelo"], f"{x['AUC']:.3f}", f"{x['AUC_IC95_inf']:.2f} – {x['AUC_IC95_sup']:.2f}",
                f"{x['Tasa_base_%']:.1f} %", f"{x['Tasa_top20_%']:.1f} %", f"{x['Lift_top20']:.2f}"]
               for _, x in rec["metricas"].iterrows()], [2.4, 0.8, 1.2, 1, 1.1, 1.1], {1, 4, 5})
    _imagen(doc, rec.get("fig_ganancia"), ancho_max=360, alto_max=220)
    _aviso(doc, "AUC = probabilidad de que el modelo ponga antes a un cliente que sí compra que a uno que no (0.5 = azar, "
                "1 = perfecto). La curva de ganancia muestra cuántos compradores se alcanzan contactando a una parte de los "
                "clientes.", "info")
    i = len(doc.bloques)
    doc.texto(f"<b>Campaña sugerida</b> · corte {_f(val['corte'])} · 20 % de clientes con mayor probabilidad")
    doc.tabla(["Cliente", "Segmento", "Celular", "Probabilidad"],
              [[x.nombre, x.segmento or "", x.telefono or "", f"{x[-1]:.1f} %"] for x in r["campana"].itertuples()],
              [3.2, 2, 1.2, 1], {3}, chica=True)
    _juntos(doc, i)
    sup = val["supuestos"]
    doc.tabla(["Concepto", "Valor"],
              [["Clientes contactados", val["clientes_contactados"]],
               ["Compradores esperados (suma de probabilidades)", f"{val['compradores_esperados']:.2f}"],
               ["Efecto incremental supuesto (uplift)", f"{100 * sup['uplift']:.0f} %"],
               ["Margen bruto promedio por compra", rp.soles(sup["margen_compra"])],
               ["Costo por mensaje", rp.soles(sup["costo_contacto"])],
               ["Beneficio neto estimado", rp.soles(val["beneficio_neto"])]], [4, 1.5], {1})
    _aviso(doc, "La propensión dice quién probablemente compra, NO a quién la campaña hace comprar. Los clientes con 100 % "
                "comprarían igual sin el mensaje. Solo un experimento A/B (enviar el mensaje a la mitad del grupo, elegida "
                "al azar, y comparar) mide el efecto real; el uplift de esta tabla es un supuesto.", "ojo")

    # ---------------- Variables e historial
    _salto(doc)
    doc.seccion("Variables que usa cada modelo")
    doc.texto("El sistema se ajustará con el tiempo: cuando se registren datos nuevos (por ejemplo demanda perdida, "
              "promociones o merma por lote) se agregarán variables. Esta lista documenta exactamente con qué se obtuvo "
              "cada resultado de este informe.")
    _variables(doc, "Escenario 1 · Kilos y leche", ml.VARIABLES_DEMANDA)
    _variables(doc, "Escenario 2 · Segmentos (entran a k-means)", ml.VARIABLES_SEGMENTO)
    _variables(doc, "Escenario 3 · Recompra", ml.VARIABLES_RECOMPRA)

    i = len(doc.bloques)
    doc.seccion("Historial de entrenamientos")
    doc.texto("Cada vez que se entrenan los modelos desde el panel se guarda una fila. Compare versiones: si al agregar una "
              "variable o un mes de datos el error baja (MAE) o el AUC sube, el cambio mejoró el modelo.")
    doc.tabla(["Fecha", "Versión", "Datos hasta", "Ventas", "Var. dem/seg/rec", "Mejor modelo", "MAE", "Mejora", "Rand",
               "AUC", "Leche L/sem"],
              [[h["fecha"], h["version"], _f(h["datos_hasta"]), f"{h['ventas']:,}",
                f"{h['variables_demanda']}/{h['variables_segmentos']}/{h['variables_recompra']}", h["mejor_modelo"],
                f"{h['mae_mejor']:.2f}", f"{h['mejora_pct']:.1f} %", f"{h['ari_segmentos']:.2f}", f"{h['auc_recompra']:.3f}",
                f"{h['litros_semana']:,.0f}"] for h in historial[-25:]],
              [1.45, 0.75, 1.05, 0.7, 0.9, 1.4, 0.6, 0.7, 0.55, 0.6, 0.8], {3, 6, 7, 8, 9, 10}, chica=True)
    _juntos(doc, i)

    i = len(doc.bloques)
    doc.seccion("Cómo ajustar el sistema a medida que crece")
    for t in [
        "<b>Más meses de datos:</b> no hay que cambiar nada. La partición se recalcula sola (los últimos "
        f"{ml.MESES_PRUEBA_DEMANDA} meses se usan para evaluar) y el historial muestra si los modelos mejoran.",
        "<b>Variable nueva:</b> calcúlela en ml_quesos.py, agréguela a la lista del escenario (VARIABLES_DEMANDA, "
        "VARIABLES_SEGMENTO o VARIABLES_RECOMPRA), descríbala en DESCRIPCION_VARIABLES y suba VERSION_MODELO. Entrene y "
        "compare en el historial: si no mejora frente a la versión anterior, no la deje.",
        "<b>Regla de oro:</b> una variable solo puede usar información anterior al día que se predice. El calendario de "
        "ferias y fiestas sí se conoce de antemano.",
        "<b>Con un año completo de datos</b> el modelo podrá aprender diciembre y la estacionalidad anual; con datos de "
        "demanda perdida podrá corregir los días en que hubo quiebre de stock.",
    ]:
        doc.texto("• " + t)
    _aviso(doc, "Herramienta de apoyo a la decisión: la gerencia valida cada pronóstico con su conocimiento del negocio "
                "(pedidos confirmados, clima, ferias nuevas) antes de comprar leche o lanzar una campaña.", "dato")
    _juntos(doc, i)
    return doc.bytes()


def guardar_informe(r: dict, historial: list[dict] | None = None, generado_por: str = "",
                    carpeta: Path | None = None) -> Path:
    """Guarda el informe en reportes/ con nombre fechado y devuelve la ruta."""
    from datetime import datetime
    carpeta = Path(carpeta) if carpeta else config.REPORTES_DIR
    carpeta.mkdir(parents=True, exist_ok=True)
    ruta = carpeta / f"Analitica_predictiva_{datetime.now():%Y%m%d_%H%M}.pdf"
    ruta.write_bytes(informe_pdf(r, historial, generado_por))
    return ruta
