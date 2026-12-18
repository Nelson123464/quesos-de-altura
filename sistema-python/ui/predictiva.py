"""
ui/predictiva.py — Vista «Analítica predictiva» (Semana 16: Machine Learning y redes neuronales).

La vista NO contiene SQL ni lógica de modelos: llama a ml_quesos.py (modelos), ml_excel.py (libro Excel) y
ml_pdf.py (informe PDF). El entrenamiento corre en un hilo para que la ventana no se congele; el hilo deja el
resultado en una cola y la interfaz la revisa cada 200 ms con after().
Los modelos solo LEEN la base de datos (conexión en modo solo lectura): ninguna predicción modifica ventas, stock,
producción ni caja. Cada entrenamiento queda en el historial (reportes/ml/historial_ml.json) para comparar versiones.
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
from ui.comun import AZUL, Tabla, abrir_archivo, bloqueado_en_prueba, boton, error, info, soles, titulo_vista

F = tema.FUENTE
GRIS = tema.GRIS_PIEDRA
# Notas con recuadro: (fondo, borde y título, título)
AVISOS = {"info": ("#EEF4F8", tema.LAGO, "Cómo leerlo"), "ojo": ("#FBEDE8", tema.TERRACOTA, "Ojo"),
          "ok": ("#EDF4E8", tema.PASTO, "Resultado"), "dato": ("#FAF6EC", tema.CARAMELO, "Para el futuro")}


class Imagen(ttk.Label):
    """Muestra un PNG generado por matplotlib, escalado al espacio disponible."""

    def __init__(self, padre, ancho=760, alto=1000):
        super().__init__(padre)
        self.ancho, self.alto, self._foto = ancho, alto, None

    def mostrar(self, ruta):
        im = Image.open(ruta)
        im.thumbnail((self.ancho, self.alto), Image.LANCZOS)
        self._foto = ImageTk.PhotoImage(im)
        self.configure(image=self._foto)


def aviso(padre, texto: str, tipo: str = "info", ancho: int = 480):
    """Recuadro de nota con barra de color a la izquierda y título en negrita («Ojo:», «Cómo leerlo:»…)."""
    fondo, borde, titulo = AVISOS[tipo]
    caja = tk.Frame(padre, bg=fondo)
    caja.pack(fill="x", pady=(4, 4))
    tk.Frame(caja, bg=borde, width=4).pack(side="left", fill="y")
    cuerpo = tk.Frame(caja, bg=fondo)
    cuerpo.pack(side="left", fill="both", expand=True, padx=8, pady=5)
    tk.Label(cuerpo, text=titulo, bg=fondo, fg=borde, font=(F, 9, "bold"), anchor="w").pack(anchor="w")
    tk.Label(cuerpo, text=texto, bg=fondo, fg=tema.TINTA, font=(F, 9), justify="left", anchor="w",
             wraplength=ancho).pack(anchor="w")
    return caja


class Desplazable(ttk.Frame):
    """Contenedor con barra de desplazamiento vertical y rueda del mouse: en pantallas pequeñas nada queda cortado."""

    def __init__(self, padre):
        super().__init__(padre)
        self.lienzo = tk.Canvas(self, highlightthickness=0, bd=0, bg=tema.PAPEL)
        barra = ttk.Scrollbar(self, orient="vertical", command=self.lienzo.yview)
        self.interior = ttk.Frame(self.lienzo)
        self._id = self.lienzo.create_window((0, 0), window=self.interior, anchor="nw")
        self.lienzo.configure(yscrollcommand=barra.set)
        self.lienzo.pack(side="left", fill="both", expand=True)
        barra.pack(side="right", fill="y")
        self.interior.bind("<Configure>", lambda _e: self.lienzo.configure(scrollregion=self.lienzo.bbox("all")))
        self.lienzo.bind("<Configure>", lambda e: self.lienzo.itemconfigure(self._id, width=e.width))
        self.bind_all("<MouseWheel>", self._rueda, add="+")

    def _rueda(self, e):
        try:
            w = self.winfo_containing(e.x_root, e.y_root)
        except (tk.TclError, KeyError):
            return
        while w is not None and w is not self:
            w = getattr(w, "master", None)
        if w is self and self.interior.winfo_height() > self.lienzo.winfo_height():
            self.lienzo.yview_scroll(int(-e.delta / 120), "units")


def _ruta_bd(conn) -> str:
    """Archivo de la base que usa la sesión (el hilo abre su propia conexión de solo lectura a ese archivo)."""
    for fila in conn.execute("PRAGMA database_list"):
        if fila[1] == "main" and fila[2]:
            return fila[2]
    return str(config.DB_PATH)


def _rotulo(padre, texto):
    ttk.Label(padre, text=texto, font=(F, 11, "bold"), foreground=AZUL).pack(anchor="w", pady=(4, 2))


def _texto(padre, texto, ancho=520, color=GRIS, negrita=False):
    ttk.Label(padre, text=texto, wraplength=ancho, foreground=color, justify="left",
              font=(F, 9, "bold" if negrita else "normal")).pack(anchor="w", pady=2)


class VistaPredictiva(ttk.Frame):
    PESTANAS = ("Auditoría de datos", "Kilos y leche", "Segmentos de clientes", "Recompra y campaña",
                "Historial y variables")

    def __init__(self, master, app):
        super().__init__(master, padding=(12, 8))
        self.app, self.conn, self.r = app, app.conn, None
        self.prueba = bool(getattr(app, "solo_lectura", False))
        titulo_vista(self, "Analítica predictiva",
                     "Machine Learning y redes neuronales sobre los datos del sistema · solo lectura · "
                     f"modelo {ml.VERSION_MODELO}")
        barra = ttk.Frame(self)
        barra.pack(fill="x")
        self.btn = boton(barra, "Entrenar y evaluar modelos", self.entrenar, "primary")
        self.btn.pack(side="left")
        boton(barra, "Informe PDF", self.informe, "danger").pack(side="left", padx=(6, 0))
        boton(barra, "Libro Excel", self.exportar, "success").pack(side="left", padx=6)
        boton(barra, "Carpeta de resultados", self.carpeta, "secondary").pack(side="left")
        self.barra_prog = ttk.Progressbar(barra, mode="indeterminate", length=160)
        # el estado va en su propia línea: así el texto largo nunca queda cortado
        self.estado = ttk.Label(self, text="Pulse «Entrenar y evaluar modelos» (unos 15 segundos). Después podrá "
                                           "descargar el informe PDF con todos los resultados.",
                                foreground=GRIS, font=(F, 9), wraplength=1050, justify="left")
        self.estado.pack(fill="x", pady=(4, 6))
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True)
        self.tabs = {}
        for t in self.PESTANAS:
            d = Desplazable(self.nb)
            self.nb.add(d, text=f"  {t}  ")
            d.interior.configure(padding=6)
            self.tabs[t] = d.interior
        for t in self.PESTANAS[1:4]:
            ttk.Label(self.tabs[t], text="Pulse «Entrenar y evaluar modelos» para ver este escenario.",
                      foreground=GRIS, font=(F, 11)).pack(pady=40)
        self._auditoria()
        self._historial()

    # ------------------------------------------------------------------ auditoría (instantánea)
    def _auditoria(self):
        f = self.tabs["Auditoría de datos"]
        a = ml.auditar_datos(self.conn)
        _texto(f, "VEREDICTO: " + a["veredicto"], 1080, tema.CORTEZA, True)
        t = Tabla(f, [("Módulo", 160, "w"), ("Tablas", 240, "w"), ("Registra", 80, "center"), ("Aptitud", 80, "center"),
                      ("Justificación", 560, "w")], alto=9)
        t.pack(fill="x")
        t.cargar([(m[0], m[1], m[3], m[4], m[5]) for m in a["modulos"]],
                 etiquetas=lambda x: {"APTO": "ok", "PARCIAL": "alerta", "NO APTO": "critico"}[x[3]])
        _rotulo(f, "Lo que el sistema NO registra (remediación)")
        t2 = Tabla(f, [("Dato faltante", 160, "w"), ("Situación actual", 390, "w"), ("Remediación propuesta", 560, "w")],
                   alto=5)
        t2.pack(fill="x")
        t2.cargar(a["faltantes"])
        c = a["cifras"]
        aviso(f, f"{c['ventas']:,} ventas del {c['fecha_min']} al {c['fecha_max']} ({c['meses_de_historia']} meses) · "
                 f"{c['kg_vendidos']:,.0f} kg de queso · {c['ordenes_produccion']} órdenes de producción con "
                 f"{c['litros_leche_procesados']:,.0f} L de leche · {c['pct_ventas_identificadas']} % de ventas con cliente "
                 f"identificado · {c['pct_semanas_sku_agotadas']} % de semanas-SKU terminaron sin stock.", "info", 1050)

    # ------------------------------------------------------------------ entrenamiento en hilo
    def entrenar(self):
        self.btn.configure(state="disabled")
        self.estado.config(text="Entrenando: línea base, Ridge, bosque aleatorio, red neuronal, k-means y regresión "
                                "logística…")
        self.barra_prog.pack(side="left", padx=12)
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
        if not self.prueba:                              # la cuenta de prueba no escribe archivos
            ml.registrar_corrida(r)
        dem, seg, rec = r["demanda"], r["segmentos"], r["recompra"]
        mejor = ml.mejor_modelo(dem)
        mejora = dem.metricas.set_index("Modelo").loc[mejor, "Mejora_vs_base_%"] if mejor != ml.BASE else 0
        auc = rec["metricas"].set_index("Modelo").loc[ml.LOGISTICA, "AUC"]
        self.estado.config(text=f"Listo · demanda: {mejor}, {mejora:.1f} % mejor que la línea base · segmentos: "
                                f"{seg['aciertos']} de {seg['total']} bien agrupados · recompra: AUC {auc:.3f} · "
                                "use «Informe PDF» para descargar los resultados.")
        self._kilos(r)
        self._segmentos(seg)
        self._recompra(r)
        self._historial()
        self.nb.select(1)

    # ------------------------------------------------------------------ escenario 1
    def _kilos(self, r):
        dem = r["demanda"]
        f = self.tabs["Kilos y leche"]
        self._limpiar(f)
        izq, der = ttk.Frame(f), ttk.Frame(f)
        izq.pack(side="left", fill="y")
        der.pack(side="left", fill="both", expand=True, padx=(10, 0))
        im = Imagen(izq, 600, 430)
        im.pack(anchor="n")
        im.mostrar(dem.figuras["real_vs_predicho"])
        mejor = ml.mejor_modelo(dem)
        a, b = dem.metricas.attrs["periodo_prueba"]
        _rotulo(der, f"Error en {dem.metricas.attrs['dias_prueba']} días de prueba ({a:%d/%m} al {b:%d/%m})")
        t = Tabla(der, [("Modelo", 175, "w"), ("MAE kg/día", 80, "e"), ("Mejora %", 70, "e"), ("MAE kg/sem", 80, "e")],
                  alto=4)
        t.pack(fill="x")
        t.cargar([(x["Modelo"], f"{x['MAE']:.2f}", f"{x['Mejora_vs_base_%']:.1f}", f"{x['MAE_semanal']:.1f}")
                  for _, x in dem.metricas.iterrows()], etiquetas=lambda x: "ok" if x[0] == mejor else None)
        pr = r["pronostico"]
        _rotulo(der, f"Próximas 4 semanas · {pr['modelo'].iloc[0]}")
        t2 = Tabla(der, [("Sem.", 40, "center"), ("Desde", 60, "w"), ("Serie", 170, "w"), ("Kg", 60, "e"),
                         ("Leche (L)", 75, "e")], alto=6)
        t2.pack(fill="x")
        t2.cargar([(x.semana, x.desde.strftime("%d/%m"), x.serie, f"{x.kg_pronosticados:.1f}", f"{x.litros_leche:,.0f}")
                   for x in pr.itertuples()])
        litros = pr.groupby("semana")["litros_leche"].sum()
        aviso(der, f"Acopiar en promedio {litros.mean():,.0f} L de leche por semana (12.5 L por kg). El modelo aprende el "
                   "calendario: el stand de ferias solo abre fines de semana y en fiestas.", "ok", 420)
        aviso(der, "Diciembre aún no tiene historia: el pronóstico no anticipa la campaña navideña. Agregue un colchón de "
                   "seguridad al acopio.", "ojo", 420)

    # ------------------------------------------------------------------ escenario 2
    def _segmentos(self, seg):
        f = self.tabs["Segmentos de clientes"]
        self._limpiar(f)
        arriba = ttk.Frame(f)
        arriba.pack(fill="x")
        im = Imagen(arriba, 560, 270)
        im.pack(side="left", anchor="n")
        im.mostrar(seg["fig_segmentos"])
        d = ttk.Frame(arriba)
        d.pack(side="left", fill="both", expand=True, padx=(10, 0))
        _texto(d, f"k-means (k = 3) · índice de Rand ajustado = {seg['ari']:.3f} · {seg['aciertos']} de {seg['total']} "
                  "clientes en su segmento registrado", 500, tema.CORTEZA, True)
        tp = Tabla(d, [("Segmento", 150, "w"), ("Clientes", 65, "e"), ("Compras/mes", 85, "e"), ("Kg/compra", 75, "e"),
                       ("Ticket", 85, "e")], alto=3)
        tp.pack(fill="x", pady=4)
        tp.cargar([(x.segmento_descubierto, x.clientes, f"{x.compras_por_mes:.1f}", f"{x.kg_por_compra:.1f}",
                    soles(x.ticket_promedio)) for x in seg["perfil"].itertuples()])
        aviso(d, "\n".join(f"• {x.segmento_descubierto}: {x.accion}." for x in seg["perfil"].itertuples()), "ok", 480)
        aviso(d, "El modelo NO conoce el segmento de cada cliente: agrupa por cómo compra. Con la frecuencia y el % de "
                 f"azul el índice baja a {seg['ari_todas_las_variables']:.2f}: más variables no siempre es mejor.", "info", 480)
        t = Tabla(f, [("Cliente", 300, "w"), ("Doc.", 50, "center"), ("Ciudad", 100, "w"), ("Compras/mes", 90, "e"),
                      ("Kg/compra", 80, "e"), ("Segmento descubierto", 170, "w"), ("Segmento registrado", 170, "w")], alto=5)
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
        izq.pack(side="left", fill="y")
        der.pack(side="left", fill="both", expand=True, padx=(10, 0))
        _rotulo(izq, "¿Comprará el cliente en los próximos 30 días?")
        t = Tabla(izq, [("Modelo", 180, "w"), ("AUC", 55, "e"), ("IC 95 %", 95, "center"), ("Lift top 20 %", 90, "e")],
                  alto=3)
        t.pack(fill="x")
        t.cargar([(x["Modelo"], f"{x['AUC']:.3f}", f"{x['AUC_IC95_inf']:.2f} – {x['AUC_IC95_sup']:.2f}",
                   f"{x['Lift_top20']:.2f}") for _, x in rec["metricas"].iterrows()])
        im = Imagen(izq, 440, 250)
        im.pack(anchor="w", pady=6)
        im.mostrar(rec["fig_ganancia"])
        aviso(izq, f"AUC: 0.5 = azar, 1 = perfecto. La regla simple (compras en 90 días) ya ordena bien; el modelo agrega "
                   f"poco. Entrenamiento: {rec['n_train']} casos cliente-mes; prueba: {rec['n_test']}.", "info", 400)
        _rotulo(der, f"Campaña sugerida · corte {val['corte']} · 20 % con mayor probabilidad")
        t2 = Tabla(der, [("Cliente", 290, "w"), ("Segmento", 150, "w"), ("Celular", 90, "w"), ("Prob. %", 65, "e")],
                   alto=8)
        t2.pack(fill="x")
        t2.cargar([(x.nombre, x.segmento or "", x.telefono or "", f"{x[-1]:.1f}") for x in r["campana"].itertuples()])
        aviso(der, f"Con un efecto incremental supuesto de {100 * val['supuestos']['uplift']:.0f} %, un margen de "
                   f"{soles(val['supuestos']['margen_compra'])} por compra y {soles(val['supuestos']['costo_contacto'])} "
                   f"por mensaje, el beneficio neto estimado es {soles(val['beneficio_neto'])}.", "ok", 560)
        aviso(der, "La propensión dice quién probablemente compra, no a quién la campaña HACE comprar. Los clientes con "
                   "100 % comprarían igual; solo un experimento A/B mide el efecto real.", "ojo", 560)

    # ------------------------------------------------------------------ historial y variables
    def _historial(self):
        f = self.tabs["Historial y variables"]
        self._limpiar(f)
        h = ml.leer_historial()
        _rotulo(f, "Historial de entrenamientos")
        t = Tabla(f, [("Fecha", 115, "w"), ("Versión", 75, "w"), ("Datos hasta", 85, "w"), ("Ventas", 60, "e"),
                      ("Variables d/s/r", 95, "center"), ("Mejor modelo", 140, "w"), ("MAE", 55, "e"),
                      ("Mejora %", 65, "e"), ("Rand", 55, "e"), ("AUC", 55, "e"), ("Leche L/sem", 85, "e")], alto=5)
        t.pack(fill="x")
        t.cargar([(x["fecha"], x["version"], x["datos_hasta"], f"{x['ventas']:,}",
                   f"{x['variables_demanda']}/{x['variables_segmentos']}/{x['variables_recompra']}", x["mejor_modelo"],
                   f"{x['mae_mejor']:.2f}", f"{x['mejora_pct']:.1f}", f"{x['ari_segmentos']:.2f}",
                   f"{x['auc_recompra']:.3f}", f"{x['litros_semana']:,.0f}") for x in reversed(h)])
        if not h:
            _texto(f, "Aún no hay entrenamientos registrados.")
        aviso(f, "El sistema está en desarrollo y se ajustará con el tiempo. Con más meses de ventas los modelos se "
                 "reentrenan solos (los últimos 4 meses se usan para evaluar). Al agregar una variable, compare aquí: si "
                 "el MAE baja o el AUC sube, la variable sirve.", "dato", 1050)
        _rotulo(f, "Variables que usa cada modelo")
        tv = Tabla(f, [("Escenario", 150, "w"), ("Variable", 150, "w"), ("Qué mide", 720, "w")], alto=7)
        tv.pack(fill="both", expand=True)
        filas = []
        for esc, vs in (("Kilos y leche", ml.VARIABLES_DEMANDA), ("Segmentos", ml.VARIABLES_SEGMENTO),
                        ("Recompra", ml.VARIABLES_RECOMPRA)):
            filas += [(esc, v, ml.DESCRIPCION_VARIABLES.get(v, "—")) for v in vs]
        tv.cargar(filas)

    # ------------------------------------------------------------------ archivos
    def _listo(self, accion: str) -> bool:
        if bloqueado_en_prueba(self.app):
            return False
        if not self.r:
            error(accion, "Primero pulse «Entrenar y evaluar modelos».")
            return False
        return True

    def informe(self):
        if not self._listo("Informe PDF"):
            return
        import bitacora
        import ml_pdf
        self.app.root.config(cursor="watch")
        self.update_idletasks()
        try:
            ruta = ml_pdf.guardar_informe(self.r, ml.leer_historial(), self.app.usuario["nombre"])
        finally:
            self.app.root.config(cursor="")
        bitacora.registrar(self.conn, "Analítica", "REPORTE", f"Informe de analítica predictiva · {ruta.name}")
        info("Informe PDF", f"Informe generado:\n{ruta}")
        abrir_archivo(ruta)

    def exportar(self):
        if not self._listo("Libro Excel"):
            return
        import ml_excel
        ruta = ml_excel.exportar_excel(self.r)
        info("Libro Excel", f"Libro generado:\n{ruta}")
        abrir_archivo(ruta)

    def carpeta(self):
        if bloqueado_en_prueba(self.app):
            return
        config.REPORTES_DIR.mkdir(parents=True, exist_ok=True)
        abrir_archivo(config.REPORTES_DIR)
