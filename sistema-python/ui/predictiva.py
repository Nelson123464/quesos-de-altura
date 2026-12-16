"""
ui/predictiva.py — Vista «Analítica predictiva» (Semana 16: Machine Learning y redes neuronales).

La vista NO contiene SQL ni lógica de modelos: llama a ml_quesos.py. El entrenamiento corre en un hilo para que la
ventana no se congele; el hilo deja el resultado en una cola y la interfaz la revisa cada 200 ms con after().
Los modelos solo LEEN la base de datos (conexión en modo solo lectura): ninguna predicción modifica ventas, stock,
producción ni caja.
"""
from __future__ import annotations

import gc
import queue
import sqlite3
import tempfile
import threading
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from PIL import Image, ImageTk

import config
import ml_quesos as ml
from ui import tema
from ui.comun import AZUL, ROJO, Tabla, abrir_archivo, bloqueado_en_prueba, boton, error, info, soles, titulo_vista

GRIS = tema.GRIS_PIEDRA


class Imagen(ttk.Label):
    """Muestra un PNG generado por matplotlib, escalado al ancho disponible."""

    def __init__(self, padre, ancho=760, alto=1000):
        super().__init__(padre)
        self.ancho, self.alto, self._foto = ancho, alto, None

    def mostrar(self, ruta):
        im = Image.open(ruta)
        im.thumbnail((self.ancho, self.alto))
        self._foto = ImageTk.PhotoImage(im)
        self.configure(image=self._foto)


def _ruta_bd(conn) -> str:
    """Archivo de la base que usa la sesión (el hilo abre su propia conexión de solo lectura a ese archivo)."""
    for fila in conn.execute("PRAGMA database_list"):
        if fila[1] == "main" and fila[2]:
            return fila[2]
    return str(config.DB_PATH)


def _rotulo(padre, texto):
    ttk.Label(padre, text=texto, font=("Helvetica", 11, "bold"), foreground=AZUL).pack(anchor="w", pady=(4, 2))


def _nota(padre, texto, ancho=520, color=GRIS):
    ttk.Label(padre, text=texto, wraplength=ancho, foreground=color, font=("Helvetica", 9)).pack(anchor="w", pady=4)


class VistaPredictiva(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app, self.conn, self.r = app, app.conn, None
        self.prueba = bool(getattr(app, "solo_lectura", False))
        titulo_vista(self, "Analítica predictiva",
                     "Machine Learning y redes neuronales sobre los datos del sistema · solo lectura · "
                     "datos de demostración con semilla fija 2026")
        barra = ttk.Frame(self)
        barra.pack(fill="x", pady=(0, 6))
        self.btn = boton(barra, "Entrenar y evaluar modelos", self.entrenar, "primary")
        self.btn.pack(side="left")
        boton(barra, "Exportar libro Excel", self.exportar, "success").pack(side="left", padx=6)
        boton(barra, "Carpeta de gráficos", self.carpeta, "secondary").pack(side="left")
        self.estado = ttk.Label(barra, text="Pulse «Entrenar y evaluar modelos» (≈ 15 s).", foreground=GRIS)
        self.estado.pack(side="left", padx=12)
        self.barra_prog = ttk.Progressbar(barra, mode="indeterminate", length=160)
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True)
        self.tabs = {}
        for t in ("Auditoría de datos", "Kilos y leche", "Segmentos de clientes", "Recompra y campaña"):
            f = ttk.Frame(self.nb, padding=6)
            self.nb.add(f, text=f"  {t}  ")
            self.tabs[t] = f
        for t in ("Kilos y leche", "Segmentos de clientes", "Recompra y campaña"):
            ttk.Label(self.tabs[t], text="Pulse «Entrenar y evaluar modelos» para ver este escenario.",
                      foreground=GRIS, font=("Helvetica", 11)).pack(pady=40)
        self._auditoria()

    # ------------------------------------------------------------------ auditoría (instantánea)
    def _auditoria(self):
        f = self.tabs["Auditoría de datos"]
        a = ml.auditar_datos(self.conn)
        ttk.Label(f, text="VEREDICTO: " + a["veredicto"], foreground=tema.CORTEZA, font=("Helvetica", 10, "bold"),
                  wraplength=1050).pack(anchor="w", pady=(0, 6))
        t = Tabla(f, [("Módulo", 160, "w"), ("Tablas", 230, "w"), ("Registra", 75, "center"), ("Aptitud", 75, "center"),
                      ("Justificación", 560, "w")], alto=9)
        t.pack(fill="x")
        t.cargar([(m[0], m[1], m[3], m[4], m[5]) for m in a["modulos"]],
                 etiquetas=lambda x: {"APTO": "ok", "PARCIAL": "alerta", "NO APTO": "critico"}[x[3]])
        _rotulo(f, "Lo que el sistema NO registra (remediación)")
        t2 = Tabla(f, [("Dato faltante", 160, "w"), ("Situación actual", 380, "w"), ("Remediación propuesta", 560, "w")], alto=5)
        t2.pack(fill="x")
        t2.cargar(a["faltantes"])
        c = a["cifras"]
        _nota(f, f"{c['ventas']:,} ventas ({c['fecha_min']} a {c['fecha_max']}, {c['meses_de_historia']} meses) · "
                 f"{c['kg_vendidos']:,.0f} kg de queso vendidos · {c['ordenes_produccion']} órdenes de producción con "
                 f"{c['litros_leche_procesados']:,.0f} L de leche · {c['pct_ventas_identificadas']} % de ventas con cliente "
                 f"identificado · {c['precios_distintos_por_sku']} precio por SKU · {c['pct_semanas_sku_agotadas']} % de "
                 "semanas-SKU terminaron sin stock", 1050)

    # ------------------------------------------------------------------ entrenamiento en hilo
    def entrenar(self):
        self.btn.configure(state="disabled")
        self.estado.config(text="Entrenando: línea base, Ridge, bosque aleatorio, red neuronal, k-means, logística…")
        self.barra_prog.pack(side="left")
        self.barra_prog.start(12)
        ruta_bd = _ruta_bd(self.conn)
        # La cuenta de prueba no genera archivos en la carpeta de reportes: sus gráficos van a una carpeta temporal
        ml.CARPETA_FIGURAS = Path(tempfile.gettempdir()) / "quesos_ml_prueba" if self.prueba else None
        cola: queue.Queue = queue.Queue()

        def trabajo():                                   # corre en un hilo: NO toca la interfaz
            try:
                conn = sqlite3.connect(f"file:{ruta_bd}?mode=ro", uri=True)   # conexión propia y de SOLO LECTURA
                conn.row_factory = sqlite3.Row
                r = ml.ejecutar_todo(conn)
                conn.close()
                cola.put(("ok", r))
            except Exception as exc:  # noqa: BLE001
                cola.put(("error", exc))

        def revisar():                                   # corre en el hilo de la interfaz cada 200 ms
            if not self.winfo_exists():
                return
            try:
                estado, dato = cola.get_nowait()
            except queue.Empty:
                self.after(200, revisar)
                return
            self._mostrar(dato) if estado == "ok" else self._fallo(dato)
        gc.collect()                                     # libera imágenes Tk en el hilo principal antes de lanzar el hilo
        threading.Thread(target=trabajo, daemon=True).start()
        self.after(200, revisar)

    def _fallo(self, exc):
        self.barra_prog.stop()
        self.barra_prog.pack_forget()
        self.btn.configure(state="normal")
        self.estado.config(text="No se pudo entrenar.")
        error("Analítica predictiva", str(exc))

    @staticmethod
    def _limpiar(f):
        for w in f.winfo_children():
            w.destroy()

    def _mostrar(self, r):
        self.r = r
        self.barra_prog.stop()
        self.barra_prog.pack_forget()
        self.btn.configure(state="normal")
        dem, seg, rec = r["demanda"], r["segmentos"], r["recompra"]
        mejor = dem.metricas.iloc[1:].sort_values("MAE").iloc[0]
        auc = rec["metricas"].set_index("Modelo").loc[ml.LOGISTICA, "AUC"]
        self.estado.config(text=f"Listo · demanda: {mejor['Modelo']} {mejor['Mejora_vs_base_%']:.1f} % mejor que la línea "
                                f"base · segmentos {seg['aciertos']}/{seg['total']} bien agrupados · AUC recompra {auc:.3f}")
        self._kilos(r)
        self._segmentos(seg)
        self._recompra(r)
        self.nb.select(1)

    # ------------------------------------------------------------------ escenario 1
    def _kilos(self, r):
        dem = r["demanda"]
        f = self.tabs["Kilos y leche"]
        self._limpiar(f)
        izq, der = ttk.Frame(f), ttk.Frame(f)
        izq.pack(side="left", fill="both", expand=True)
        der.pack(side="left", fill="both", padx=(8, 0))
        im = Imagen(izq, 640, 445)
        im.pack(anchor="w")
        im.mostrar(dem.figuras["real_vs_predicho"])
        _rotulo(der, f"Error en {dem.metricas.attrs['dias_prueba']} días de prueba (ago–nov)")
        t = Tabla(der, [("Modelo", 165, "w"), ("MAE kg/día", 75, "e"), ("Mejora %", 65, "e"), ("MAE kg/sem", 75, "e")], alto=4)
        t.pack(fill="x")
        t.cargar([(x["Modelo"], f"{x['MAE']:.2f}", f"{x['Mejora_vs_base_%']:.1f}", f"{x['MAE_semanal']:.1f}")
                  for _, x in dem.metricas.iterrows()],
                 etiquetas=lambda x: "ok" if x[0] == ml.mejor_modelo(dem) else None)
        _nota(der, f"Red neuronal: {dem.arquitectura_red}. El modelo aprende el calendario (el stand de ferias solo abre "
                   "fines de semana y en fiestas; la planta vende menos los domingos); la línea base no.", 390)
        pr = r["pronostico"]
        _rotulo(der, f"Próximas 4 semanas · {pr['modelo'].iloc[0]}")
        t2 = Tabla(der, [("Sem.", 40, "center"), ("Desde", 80, "w"), ("Serie", 150, "w"), ("Kg", 55, "e"),
                         ("Leche (L)", 70, "e")], alto=8)
        t2.pack(fill="both", expand=True)
        t2.cargar([(x.semana, x.desde.strftime("%d/%m"), x.serie, f"{x.kg_pronosticados:.1f}", f"{x.litros_leche:,.0f}")
                   for x in pr.itertuples()])
        litros = pr.groupby("semana")["litros_leche"].sum()
        ttk.Label(der, text=f"Leche a acopiar: {litros.mean():,.0f} L por semana (12.5 L por kg)", foreground=tema.CORTEZA,
                  font=("Helvetica", 10, "bold")).pack(anchor="w", pady=(4, 0))
        _nota(der, "Diciembre no tiene historia (la campaña navideña no está en los datos): use un colchón de seguridad.",
              390, ROJO)

    # ------------------------------------------------------------------ escenario 2
    def _segmentos(self, seg):
        f = self.tabs["Segmentos de clientes"]
        self._limpiar(f)
        arriba = ttk.Frame(f)
        arriba.pack(fill="x")
        im = Imagen(arriba, 620, 300)
        im.pack(side="left", anchor="n")
        d = ttk.Frame(arriba)
        d.pack(side="left", fill="both", expand=True, padx=(10, 0))
        ttk.Label(d, text=f"k-means con k = 3 · índice de Rand ajustado = {seg['ari']:.3f} · {seg['aciertos']} de "
                          f"{seg['total']} clientes en su segmento registrado", foreground=tema.CORTEZA,
                  font=("Helvetica", 10, "bold"), wraplength=430).pack(anchor="w")
        _nota(d, "El modelo NO conoce el segmento de cada cliente: agrupa por cómo compra (kg por compra, ticket y % de "
                 f"piezas de 1 kg). Si además se le da la frecuencia y el % de queso azul, el índice baja a "
                 f"{seg['ari_todas_las_variables']:.2f}: más variables no siempre es mejor.", 430)
        tp = Tabla(d, [("Segmento", 140, "w"), ("Clientes", 60, "e"), ("Compras/mes", 80, "e"), ("Kg/compra", 70, "e"),
                       ("Ticket", 80, "e")], alto=3)
        tp.pack(fill="x", pady=4)
        tp.cargar([(x.segmento_descubierto, x.clientes, f"{x.compras_por_mes:.1f}", f"{x.kg_por_compra:.1f}",
                    soles(x.ticket_promedio)) for x in seg["perfil"].itertuples()])
        for x in seg["perfil"].itertuples():
            _nota(d, f"• {x.segmento_descubierto}: {x.accion}.", 430, tema.TINTA)
        im.mostrar(seg["fig_segmentos"])
        t = Tabla(f, [("Cliente", 280, "w"), ("Doc.", 50, "center"), ("Ciudad", 100, "w"), ("Compras/mes", 85, "e"),
                      ("Kg/compra", 75, "e"), ("Segmento descubierto", 160, "w"), ("Segmento registrado", 160, "w")], alto=6)
        t.pack(fill="both", expand=True, pady=(6, 0))
        t.cargar([(x.nombre, x.tipo_doc, x.ciudad or "", f"{x.compras_por_mes:.2f}", f"{x.kg_por_compra:.2f}",
                   x.segmento_descubierto, x.segmento_registrado) for x in seg["clientes"].itertuples()],
                 etiquetas=lambda x: None if x[5] == x[6] else "critico")

    # ------------------------------------------------------------------ escenario 3
    def _recompra(self, r):
        rec, val = r["recompra"], r["valor"]
        f = self.tabs["Recompra y campaña"]
        self._limpiar(f)
        izq, der = ttk.Frame(f), ttk.Frame(f)
        izq.pack(side="left", fill="both", expand=True)
        der.pack(side="left", fill="both", expand=True, padx=(8, 0))
        _rotulo(izq, "¿Comprará el cliente en los próximos 30 días?")
        t = Tabla(izq, [("Modelo", 180, "w"), ("AUC", 55, "e"), ("IC 95 %", 95, "center"), ("Lift top 20 %", 85, "e")], alto=3)
        t.pack(fill="x")
        t.cargar([(x["Modelo"], f"{x['AUC']:.3f}", f"{x['AUC_IC95_inf']:.2f} – {x['AUC_IC95_sup']:.2f}", f"{x['Lift_top20']:.2f}")
                  for _, x in rec["metricas"].iterrows()])
        im = Imagen(izq, 520, 300)
        im.pack(anchor="w", pady=6)
        im.mostrar(rec["fig_ganancia"])
        _nota(izq, f"Entrenamiento: {rec['n_train']} observaciones cliente-mes · prueba: {rec['n_test']}. La regla simple "
                   "(cuántas compras hizo en 90 días) ya ordena bien: el modelo solo agrega un poco. Eso también es un "
                   "resultado.", 520)
        _rotulo(der, f"Campaña sugerida · corte {val['corte']} · top 20 %")
        t2 = Tabla(der, [("Cliente", 230, "w"), ("Segmento", 140, "w"), ("Celular", 85, "w"), ("Prob. %", 60, "e")], alto=10)
        t2.pack(fill="x")
        t2.cargar([(x.nombre, x.segmento or "", x.telefono or "", f"{x[-1]:.1f}") for x in r["campana"].itertuples()])
        _nota(der, f"Con un efecto incremental supuesto de {100 * val['supuestos']['uplift']:.0f} %, un margen de "
                   f"{soles(val['supuestos']['margen_compra'])} por compra y {soles(val['supuestos']['costo_contacto'])} por "
                   f"mensaje: beneficio neto {soles(val['beneficio_neto'])}.", 480, tema.TINTA)
        _nota(der, "Ojo: la propensión dice quién probablemente compra, no a quién la campaña HACE comprar. Los clientes "
                   "con 100 % comprarían igual; solo un experimento A/B mide el efecto real.", 480, ROJO)

    # ------------------------------------------------------------------ archivos
    def exportar(self):
        if bloqueado_en_prueba(self.app):
            return
        if not self.r:
            error("Exportar", "Primero entrene y evalúe los modelos.")
            return
        import ml_excel
        ruta = ml_excel.exportar_excel(self.r)
        info("Exportar", f"Libro generado:\n{ruta}")
        abrir_archivo(ruta)

    def carpeta(self):
        if bloqueado_en_prueba(self.app):
            return
        abrir_archivo(ml._carpeta())
