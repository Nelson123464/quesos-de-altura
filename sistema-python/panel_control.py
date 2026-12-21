"""
panel_control.py — Centro de control del Sistema Integral de Ventas de Quesos de Altura S.A.C.

UN SOLO ARCHIVO que reúne todas las funciones del proyecto para trabajar sin escribir comandos:

    python panel_control.py            → abre el panel de control (ventana)
    python panel_control.py --todo     → (clave del gerente) ejecuta todo el flujo en consola, de principio a fin:
                                         base de datos → pruebas → libro maestro → importación →
                                         lote → reporte → panel Stata → plantillas
    python panel_control.py --ayuda    → lista las acciones disponibles

Qué compila el panel (cada botón llama a la MISMA función que usa el resto del sistema):
    * Base de datos ........ database.py / semilla.py   (crear, reiniciar, conteo de tablas)
    * Sistema ERP/POS ...... main.py / ui/               (abre la aplicación con inicio de sesión por rol)
    * Producción ........... services.registrar_produccion / transferir_stock
    * Automatización Excel . excel_automation.py         (plantillas, importar, lote, reporte, DTA, maestro)
    * Indicadores .......... analytics.py                (ventas, kg, margen, stock crítico, leche)
    * Calidad .............. tests/test_sistema.py       (31 pruebas automáticas)

Las tareas largas corren en un hilo aparte y su avance aparece en la consola del panel: la ventana
nunca se congela. Cada tarea abre su propia conexión a SQLite (una conexión no se comparte entre hilos).

Curso: Informática Empresarial (ECO303) — Semana 15 · FIE – UNA Puno · Dr. Fortunato Escobar Mamani
"""
from __future__ import annotations

import argparse
import contextlib
import io
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from datetime import date, datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

BASE = Path(__file__).resolve().parent
os.chdir(BASE)
sys.path.insert(0, str(BASE))

import config  # noqa: E402

config.asegurar_carpetas()

AZUL, ROJO, VERDE, AMBAR, GRIS = "#1B2A4A", "#A6192E", "#15803D", "#B45309", "#5B6475"


# ===========================================================================
# 1. ACCIONES (funciones puras: se usan desde la ventana y desde la consola)
# ===========================================================================
def _conn():
    import database as db
    return db.inicializar()


def accion_reiniciar_bd() -> str:
    """Borra y vuelve a crear la base de datos de demostración (enero–noviembre de 2026)."""
    import semilla
    semilla.crear_base_demo(forzar=True, verbose=True).close()
    return accion_conteo_tablas()


def accion_conteo_tablas() -> str:
    import database as db
    conn = _conn()
    # una sola consulta para todas las tablas (antes una por tabla: ~35 viajes a la nube)
    fila = conn.execute("SELECT " + ", ".join(f"(SELECT COUNT(*) FROM {t})" for t in db.TABLAS)).fetchone()
    lineas = [f"{t:<20}{n:>10,}" for t, n in zip(db.TABLAS, fila)]
    conn.close()
    return "Filas por tabla:\n" + "\n".join(lineas)


def accion_pruebas() -> str:
    """Ejecuta las pruebas automáticas en un proceso aparte (no toca la base real)."""
    r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"], cwd=BASE,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return (r.stdout + r.stderr).strip()


def accion_maestro() -> str:
    import excel_automation as ea
    conn = _conn()
    ruta = ea.generar_libro_maestro(conn)
    conn.close()
    return f"Libro maestro: {ruta}\nArchivos de práctica: entrada/compras_diciembre.xlsx y ejemplos/compras_diciembre.csv"


def accion_plantilla() -> str:
    import excel_automation as ea
    conn = _conn()
    ruta = ea.generar_plantilla_importacion(conn)
    conn.close()
    return f"Plantillas: {ruta}"


def accion_importar(ruta: str) -> str:
    import excel_automation as ea
    conn = _conn()
    try:
        res = ea.importar(conn, ruta)
    finally:
        conn.close()
    extra = f"\nRechazos con motivo: {res['archivo_errores']}" if res.get("archivo_errores") else ""
    return res["mensaje"] + extra


def accion_lote() -> str:
    import excel_automation as ea
    conn = _conn()
    res = ea.procesar_carpeta_entrada(conn)
    conn.close()
    return "\n".join(x["mensaje"] for x in res) or "La carpeta entrada/ está vacía."


def accion_reporte(desde: str | None = None, hasta: str | None = None) -> str:
    import analytics as an
    import excel_automation as ea
    conn = _conn()
    fin = an.fecha_maxima(conn)
    desde = desde or fin.replace(day=1).isoformat()
    hasta = hasta or fin.isoformat()
    ruta = ea.generar_reporte_gerencial(conn, desde, hasta)
    conn.close()
    return f"Reporte gerencial ({desde} al {hasta}): {ruta}"


def accion_dta(desde: str = "2026-01-01", hasta: str | None = None) -> str:
    import analytics as an
    import excel_automation as ea
    conn = _conn()
    ruta = ea.exportar_dataset_dta(conn, desde, hasta or an.fecha_maxima(conn).isoformat())
    conn.close()
    datos, _ = ea.leer_dta(ruta)
    return f"Panel Stata: {ruta} ({len(datos):,} filas, {len(datos.columns)} variables)"


def accion_produccion(sku: str, piezas: int) -> str:
    import services as sv
    conn = _conn()
    try:
        v = sv.variante_por_sku(conn, sku)
        if not v:
            raise sv.ErrorNegocio(f"No existe el SKU {sku}.")
        res = sv.registrar_produccion(conn, v["id"], int(piezas))
    finally:
        conn.close()
    consumo = ", ".join(f"{k} {q:,}" for k, q in res["consumo"].items())
    return f"Orden {res['documento']}: {piezas} piezas de {sku} = {res['kg']:g} kg.\nConsumo: {consumo}"


def accion_transferir(sku: str, piezas: int) -> str:
    import services as sv
    conn = _conn()
    try:
        v = sv.variante_por_sku(conn, sku)
        t = {r["codigo"]: r["id"] for r in conn.execute("SELECT id, codigo FROM tienda")}
        sv.transferir_stock(conn, v["id"], t["PUN"], t["FER"], int(piezas))
    finally:
        conn.close()
    return f"Transferidas {piezas} piezas de {sku} de la planta (Puno) al punto de ferias y degustaciones."


def indicadores() -> dict:
    """
    KPIs del mes en curso y alertas. Los totales de ventas salen de analytics.kpis_periodo (mismas reglas que el
    dashboard). Pensado para la nube: cada consulta es un viaje de ~0.15 s, así que se piden pocas y agrupadas.
    """
    import analytics as an
    conn = _conn()
    try:
        # un solo viaje para los conteos sueltos (válido en SQLite y en PostgreSQL)
        n_ventas, f_max, leche, leche_min, pendientes, abiertos = conn.execute("""
            SELECT (SELECT COUNT(*) FROM venta), (SELECT MAX(fecha) FROM venta),
                   COALESCE((SELECT SUM(s.cantidad) FROM stock s JOIN variante v ON v.id = s.id_variante
                             WHERE v.sku = 'INS-LECHE'), 0),
                   COALESCE((SELECT stock_minimo FROM variante WHERE sku = 'INS-LECHE'), 0),
                   (SELECT COUNT(*) FROM comprobante WHERE estado_sunat <> 'ACEPTADO' AND tipo <> 'NOTA_CREDITO'),
                   (SELECT COUNT(*) FROM turno_caja WHERE estado = 'ABIERTO')""").fetchone()
        if not n_ventas:
            return {}
        fin = datetime.strptime(str(f_max)[:10], "%Y-%m-%d").date()
        k = an.kpis_periodo(conn, fin.replace(day=1), fin)
        criticos = conn.execute("""
            SELECT v.sku, t.codigo, s.cantidad, v.stock_minimo FROM stock s JOIN variante v ON v.id = s.id_variante
            JOIN tienda t ON t.id = s.id_tienda WHERE v.activo = 1 AND s.cantidad <= v.stock_minimo
            ORDER BY s.cantidad""").fetchall()
        prod = conn.execute("SELECT COALESCE(SUM(kg), 0) FROM orden_produccion WHERE substr(fecha, 1, 7) = ?",
                            (fin.strftime("%Y-%m"),)).fetchone()[0]
        # lista de quesos para producción/transferencia: en la misma conexión (cada conexión a la nube cuesta ~1 s)
        skus = [r[0] for r in conn.execute("""SELECT v.sku FROM variante v JOIN producto p ON p.id = v.id_producto
                                              JOIN categoria c ON c.id = p.id_categoria
                                              WHERE v.activo = 1 AND c.linea <> 'Insumos' ORDER BY v.sku""")]
        return {"mes": fin.strftime("%m/%Y"), "corte": fin.strftime("%d/%m/%Y"), "ventas": k["ventas"], "kg": k["kg"],
                "tickets": k["tickets"], "margen": k["margen_pct"], "leche": leche, "leche_min": leche_min,
                "criticos": [dict(r) for r in criticos], "pendientes": pendientes, "abiertos": abiertos,
                "producido": prod, "meta_kg": 600, "meta_ventas": 35000, "skus": skus}
    finally:
        conn.close()


def flujo_completo(escribir=print) -> bool:
    """Ejecuta TODAS las funciones del proyecto en orden. Devuelve True si todo terminó bien."""
    pasos = [
        ("1/8 Base de datos de demostración", accion_reiniciar_bd),
        ("2/8 Pruebas automáticas", accion_pruebas),
        ("3/8 Libro maestro y archivos de práctica", accion_maestro),
        ("4/8 Importar compras de insumos (diciembre)", lambda: accion_importar("entrada/compras_diciembre.xlsx")),
        ("5/8 Procesar lote de la carpeta entrada/", accion_lote),
        ("6/8 Reporte gerencial del último mes", accion_reporte),
        ("7/8 Panel mensual para Stata", accion_dta),
        ("8/8 Plantillas de importación", accion_plantilla),
    ]
    # Con la base en la nube (datos reales) se omiten los pasos que cargarían datos de demostración.
    solo_demo = ("1/8", "4/8", "5/8")
    ok = True
    for nombre, f in pasos:
        escribir(f"\n=== {nombre} ===")
        if config.DATABASE_URL and nombre.startswith(solo_demo):
            escribir("   Omitido: la base está en la nube con los datos reales de la empresa y este paso "
                     "cargaría datos de demostración.")
            continue
        t0 = time.time()
        try:
            salida = f()
            if nombre.startswith("2/8") and "OK" not in salida.splitlines()[-1]:
                ok = False
            escribir(salida.splitlines()[-1] if nombre.startswith("2/8") else salida)
            escribir(f"   ({time.time() - t0:.1f} s)")
        except Exception as exc:  # el flujo sigue y al final informa qué falló
            ok = False
            escribir(f"   ERROR: {exc}")
    escribir("\n" + ("FLUJO COMPLETO SIN ERRORES." if ok else "EL FLUJO TERMINÓ CON ERRORES: revise los mensajes."))
    return ok


# ===========================================================================
# 2. VENTANA DEL PANEL DE CONTROL
# ===========================================================================
class _Escritor(io.TextIOBase):
    """Redirige print() de las tareas a la consola del panel (a través de una cola)."""

    def __init__(self, cola: queue.Queue):
        self.cola = cola

    def write(self, s):
        if s:
            self.cola.put(s)
        return len(s)


class PanelControl:
    def __init__(self):
        import ttkbootstrap as tb
        self.tb = tb
        try:
            self.root = tb.Window(themename="cosmo")
        except Exception:
            self.root = tb.Window()
        self.root.title("Quesos de Altura S.A.C. — Panel de control")
        ancho, alto = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.root.geometry(f"{min(1400, ancho)}x{min(860, alto - 60)}+0+0")
        self.root.minsize(1050, 640)
        try:
            self.root.state("zoomed")      # Windows: abre maximizado
        except tk.TclError:
            pass
        self.cola: queue.Queue = queue.Queue()
        self.ocupado = False
        self.botones: list = []
        self.usuario = self._login()
        if not self.usuario:
            self.root.destroy()
            raise SystemExit(0)
        self.solo_lectura = bool(self.usuario["solo_lectura"])
        self._construir()
        if self.solo_lectura:
            for b in self.botones[2:]:          # «Abrir sistema» y «Servidor web» tienen su propio inicio de sesión
                b.configure(state="disabled")
        self.root.after(100, self._vaciar_cola)
        self.root.after(200, self.refrescar_indicadores)

    def _login(self) -> dict | None:
        """El panel de control es del gerente: pide usuario y clave antes de mostrarse."""
        import services as sv
        self.root.withdraw()
        d = tk.Toplevel(self.root)
        d.title("Panel de control — Inicio de sesión")
        d.geometry("380x330")
        d.resizable(False, False)
        d.grab_set()
        caja = ttk.Frame(d, padding=20)
        caja.pack(fill="both", expand=True)
        ttk.Label(caja, text="QUESOS DE ALTURA", font=("Helvetica", 18, "bold"), foreground=ROJO).pack()
        ttk.Label(caja, text="Panel de control del gerente", foreground=GRIS).pack()
        ttk.Label(caja, text=config.EMPRESA["razon_social"], foreground=GRIS).pack(pady=(0, 12))
        u, c = tk.StringVar(value="gerente"), tk.StringVar()
        ttk.Label(caja, text="Usuario").pack(anchor="w")
        ttk.Entry(caja, textvariable=u).pack(fill="x")
        ttk.Label(caja, text="Clave").pack(anchor="w", pady=(6, 0))
        ec = ttk.Entry(caja, textvariable=c, show="•")
        ec.pack(fill="x")
        ec.focus_set()
        res: dict = {}

        def entrar(_e=None):
            conn = _conn()
            usr = sv.autenticar(conn, u.get(), c.get())
            conn.close()
            if not usr:
                messagebox.showerror("Inicio de sesión", "Usuario o clave incorrectos.", parent=d)
                return
            if usr["rol"] != "GERENTE":
                messagebox.showerror("Acceso", "El panel de control es solo para el gerente. Encargados y cajeros "
                                               "trabajan en el sistema (botón «Abrir sistema»).", parent=d)
                return
            res["u"] = usr
            d.destroy()

        ec.bind("<Return>", entrar)
        self.tb.Button(caja, text="INGRESAR", command=entrar, bootstyle="danger").pack(fill="x", pady=14)
        d.protocol("WM_DELETE_WINDOW", d.destroy)
        self.root.wait_window(d)
        self.root.deiconify()
        return res.get("u")

    def tarea(self, nombre: str, funcion, al_terminar=None):
        if self.solo_lectura:
            messagebox.showwarning("Modo prueba", "La cuenta de prueba solo consulta los indicadores: no ejecuta "
                                                  "tareas ni genera reportes. Ingrese con la clave real del gerente.")
            return
        return self._tarea(nombre, funcion, al_terminar)

    # ---------------------------------------------------------------- interfaz
    def _construir(self):
        tb = self.tb
        cab = tk.Frame(self.root, bg=AZUL)
        cab.pack(fill="x")
        tk.Label(cab, text="  QUESOS DE ALTURA S.A.C. — PANEL DE CONTROL", bg=AZUL, fg="white",
                 font=("Helvetica", 16, "bold")).pack(side="left", pady=10)
        tk.Label(cab, text=f"{self.usuario['nombre']} · RUC {config.EMPRESA['ruc']}   ", bg=AZUL,
                 fg="#C9D3E6", font=("Helvetica", 9)).pack(side="right")
        tk.Label(self.root, text=f"  Panel del gerente  ·  {self.usuario['nombre']}  ·  Gerente-administrador", bg="#13203A", fg="#FBBF24",
                 font=("Helvetica", 9, "bold"), anchor="w").pack(fill="x")
        if self.solo_lectura:
            tk.Label(self.root, text="  MODO PRUEBA — solo lectura: puede ver los indicadores, pero no ejecutar tareas "
                                     "ni generar reportes.", bg="#FEF3C7", fg="#92400E",
                     font=("Helvetica", 9, "bold"), anchor="w").pack(fill="x")

        cuerpo = ttk.Frame(self.root, padding=10)
        cuerpo.pack(fill="both", expand=True)
        cuerpo.columnconfigure(0, weight=0)
        cuerpo.columnconfigure(1, weight=1)
        cuerpo.rowconfigure(1, weight=1)

        # ---- Indicadores (fila superior) ----
        self.kpi_frame = ttk.Frame(cuerpo)
        self.kpi_frame.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        self.kpis = {}
        for i, (k, t) in enumerate((("ventas", "Ventas del mes"), ("kg", "Kg vendidos"), ("margen", "Margen bruto"),
                                    ("producido", "Kg producidos"), ("leche", "Leche en planta"),
                                    ("criticos", "SKU en stock crítico"), ("sunat", "SUNAT pendientes"))):
            f = ttk.Frame(self.kpi_frame, padding=8, relief="ridge", borderwidth=1)
            f.grid(row=0, column=i, sticky="nsew", padx=3)
            self.kpi_frame.columnconfigure(i, weight=1)
            ttk.Label(f, text=t.upper(), font=("Helvetica", 8, "bold"), foreground=GRIS).pack(anchor="w")
            v = ttk.Label(f, text="—", font=("Helvetica", 16, "bold"), foreground=AZUL)
            v.pack(anchor="w")
            s = ttk.Label(f, text="", font=("Helvetica", 8), foreground=GRIS)
            s.pack(anchor="w")
            self.kpis[k] = (v, s)

        # ---- Columna izquierda: acciones ----
        izq = ttk.Frame(cuerpo)
        izq.grid(row=1, column=0, sticky="nsw", padx=(0, 10))
        col_a, col_b = ttk.Frame(izq), ttk.Frame(izq)        # dos columnas: caben en pantallas de 768 px de alto
        col_a.pack(side="left", fill="y", anchor="n")
        col_b.pack(side="left", fill="y", anchor="n", padx=(8, 0))
        destino = {"col": col_a}

        def grupo(titulo):
            g = ttk.Labelframe(destino["col"], text=f" {titulo} ", padding=6)
            g.pack(fill="x", pady=3)
            return g

        def btn(padre, texto, comando, estilo="primary", fila=None, col=0, ancho=1):
            b = tb.Button(padre, text=texto, command=comando, bootstyle=estilo, width=22)
            if fila is None:
                b.pack(fill="x", pady=2)
            else:
                b.grid(row=fila, column=col, columnspan=ancho, sticky="ew", padx=2, pady=2)
            self.botones.append(b)
            return b

        g = grupo("Inicio rápido")
        btn(g, "▶  Abrir sistema (ERP / POS)", self.abrir_sistema, "danger")
        btn(g, "🌐  Servidor web y portal", self.abrir_web, "info")
        btn(g, "⚙  Ejecutar TODO el flujo", lambda: self.tarea("Flujo completo", lambda: flujo_completo()), "success")

        g = grupo("Base de datos")
        btn(g, "Reiniciar BD de demostración", self.reiniciar, "warning")
        btn(g, "Conteo de tablas", lambda: self.tarea("Conteo de tablas", accion_conteo_tablas), "secondary")
        btn(g, "Ejecutar pruebas automáticas", lambda: self.tarea("Pruebas automáticas", accion_pruebas), "secondary")

        g = grupo("Carpetas")
        g.columnconfigure((0, 1), weight=1)
        for i, (txt, ruta) in enumerate((("reportes", config.REPORTES_DIR), ("entrada", config.ENTRADA_DIR),
                                         ("errores", config.ERRORES_DIR), ("comprobantes", config.COMPROBANTES_DIR))):
            b = tb.Button(g, text=txt, command=lambda r=ruta: os.startfile(r), bootstyle="light")
            b.grid(row=i // 2, column=i % 2, sticky="ew", padx=2, pady=2)

        destino["col"] = col_b
        g = grupo("Producción y despacho (planta)")
        g.columnconfigure(1, weight=1)
        ttk.Label(g, text="SKU").grid(row=0, column=0, sticky="w")
        self.cb_sku = ttk.Combobox(g, state="readonly", width=24)
        self.cb_sku.grid(row=0, column=1, sticky="ew", pady=2)
        ttk.Label(g, text="Piezas").grid(row=1, column=0, sticky="w")
        self.sp_piezas = ttk.Spinbox(g, from_=1, to=500, width=8)
        self.sp_piezas.set(10)
        self.sp_piezas.grid(row=1, column=1, sticky="w", pady=2)
        btn(g, "Registrar producción", self.producir, "success", fila=2, ancho=2)
        btn(g, "Transferir a ferias", self.transferir, "info", fila=3, ancho=2)

        g = grupo("Automatización Excel / CSV / Stata")
        g.columnconfigure(1, weight=1)
        ttk.Label(g, text="Desde").grid(row=0, column=0, sticky="w")
        self.desde = tk.StringVar()
        ttk.Entry(g, textvariable=self.desde, width=12).grid(row=0, column=1, sticky="ew", pady=2)
        ttk.Label(g, text="Hasta").grid(row=1, column=0, sticky="w")
        self.hasta = tk.StringVar()
        ttk.Entry(g, textvariable=self.hasta, width=12).grid(row=1, column=1, sticky="ew", pady=2)
        btn(g, "Reporte gerencial (Excel)", self.reporte, "primary", fila=2, ancho=2)
        btn(g, "Panel mensual Stata (.dta)", self.dta, "primary", fila=3, ancho=2)
        btn(g, "Importar archivo…", self.importar, "info", fila=4, ancho=2)
        btn(g, "Procesar lote (entrada/)", lambda: self.tarea("Lote", accion_lote), "info", fila=5, ancho=2)
        btn(g, "Libro maestro S15", lambda: self.tarea("Libro maestro", accion_maestro), "secondary", fila=6, ancho=2)
        btn(g, "Plantillas de importación", lambda: self.tarea("Plantillas", accion_plantilla), "secondary",
            fila=7, ancho=2)

        # ---- Columna derecha: alertas + consola ----
        der = ttk.Frame(cuerpo)
        der.grid(row=1, column=1, sticky="nsew")
        der.rowconfigure(1, weight=1)
        der.columnconfigure(0, weight=1)
        al = ttk.Labelframe(der, text=" Alertas de inventario (stock ≤ mínimo) ", padding=6)
        al.grid(row=0, column=0, sticky="ew")
        self.tabla_alertas = ttk.Treeview(al, columns=("sku", "local", "stock", "min"), show="headings", height=6)
        for c, t, w in (("sku", "SKU", 260), ("local", "Local", 80), ("stock", "Stock", 80), ("min", "Mínimo", 80)):
            self.tabla_alertas.heading(c, text=t)
            self.tabla_alertas.column(c, width=w, anchor="w" if c == "sku" else "center")
        self.tabla_alertas.pack(fill="x")
        self.tabla_alertas.bind("<Double-1>", self._usar_alerta)
        ttk.Label(al, text="Doble clic en un queso: lo selecciona para registrar su producción.",
                  font=("Helvetica", 8), foreground=GRIS).pack(anchor="w")

        con = ttk.Labelframe(der, text=" Consola de tareas ", padding=6)
        con.grid(row=1, column=0, sticky="nsew", pady=(8, 0))
        self.txt = tk.Text(con, font=("Consolas", 9), bg="#0F172A", fg="#E2E8F0", insertbackground="white",
                           wrap="word", relief="flat")
        sb = ttk.Scrollbar(con, command=self.txt.yview)
        self.txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.txt.pack(fill="both", expand=True)
        self.txt.tag_configure("titulo", foreground="#FBBF24", font=("Consolas", 9, "bold"))
        self.txt.tag_configure("ok", foreground="#4ADE80")
        self.txt.tag_configure("error", foreground="#F87171")
        self.lbl_estado = ttk.Label(der, text="Listo.", foreground=GRIS)
        self.lbl_estado.grid(row=2, column=0, sticky="w", pady=(4, 0))
        self.escribir("Panel listo. Use «Abrir sistema» para vender y operar, o «Ejecutar TODO el flujo» para "
                      "generar la base, probar y producir todos los archivos en un solo paso.\n", "ok")

    # ------------------------------------------------------------ consola/hilos
    def escribir(self, texto: str, etiqueta: str | None = None):
        self.txt.insert("end", texto, etiqueta)
        self.txt.see("end")

    def _vaciar_cola(self):
        try:
            while True:
                item = self.cola.get_nowait()
                if isinstance(item, tuple):
                    self.escribir(*item)
                else:
                    self.escribir(item)
        except queue.Empty:
            pass
        self.root.after(100, self._vaciar_cola)

    def _tarea(self, nombre: str, funcion, al_terminar=None):
        """Ejecuta 'funcion' en un hilo; su salida (return y print) va a la consola."""
        if self.ocupado:
            messagebox.showwarning("Panel", "Espere a que termine la tarea en curso.")
            return
        self.ocupado = True
        for b in self.botones:
            b.configure(state="disabled")
        self.lbl_estado.config(text=f"Ejecutando: {nombre}…", foreground=AMBAR)
        self.cola.put((f"\n▶ {nombre}  ({time.strftime('%H:%M:%S')})\n", "titulo"))

        def trabajo():
            t0, ok = time.time(), True
            escritor = _Escritor(self.cola)
            try:
                with contextlib.redirect_stdout(escritor):
                    salida = funcion()
                if salida:
                    self.cola.put(str(salida) + "\n")
                if isinstance(salida, bool) and not salida:
                    ok = False
            except Exception as exc:
                ok = False
                self.cola.put((f"ERROR: {exc}\n", "error"))
            self.cola.put((f"{'✔ Terminado' if ok else '✖ Con errores'} en {time.time() - t0:.1f} s\n",
                           "ok" if ok else "error"))
            self.root.after(0, lambda: self._fin_tarea(ok, al_terminar))

        threading.Thread(target=trabajo, daemon=True).start()

    def _fin_tarea(self, ok: bool, al_terminar):
        self.ocupado = False
        for b in self.botones:
            b.configure(state="normal")
        self.lbl_estado.config(text="Listo." if ok else "La última tarea terminó con errores.",
                               foreground=VERDE if ok else ROJO)
        self.refrescar_indicadores()
        if al_terminar:
            al_terminar()

    # ------------------------------------------------------------ indicadores
    def refrescar_indicadores(self):
        """Lee los indicadores en segundo plano: con la base en la nube la ventana no se congela mientras espera."""
        def leer():
            try:
                k, error = indicadores(), None
            except Exception as exc:  # noqa: BLE001
                k, error = None, exc
            try:
                self.root.after(0, lambda: self._pintar_indicadores(k, error))
            except RuntimeError:                      # la ventana ya se cerró
                pass
        threading.Thread(target=leer, daemon=True).start()

    def _pintar_indicadores(self, k, error=None):
        if error is not None:
            self.escribir(f"No se pudieron leer los indicadores: {error}\n", "error")
            return
        if not k:
            for v, s in self.kpis.values():
                v.config(text="—")
                s.config(text="sin datos: reinicie la BD")
            return
        if not self.desde.get():
            self.hasta.set(date(*map(int, k["corte"].split("/")[::-1])).isoformat())
            self.desde.set(self.hasta.get()[:8] + "01")
        avance = k["kg"] / k["meta_kg"] * 100
        self.kpis["ventas"][0].config(text=config.soles(k["ventas"]))
        self.kpis["ventas"][1].config(text=f"{k['mes']} · {k['ventas'] / k['meta_ventas'] * 100:.0f}% de S/ 35,000")
        self.kpis["kg"][0].config(text=f"{k['kg']:,.1f}", foreground=VERDE if avance >= 100 else AZUL)
        self.kpis["kg"][1].config(text=f"{avance:.0f}% de la meta de 600 kg")
        self.kpis["margen"][0].config(text=f"{k['margen']:.1f}%")
        self.kpis["margen"][1].config(text=f"{k['tickets']:,} tickets · corte {k['corte']}")
        self.kpis["producido"][0].config(text=f"{k['producido']:,.1f}")
        self.kpis["producido"][1].config(text="kg ingresados en el mes")
        self.kpis["leche"][0].config(text=f"{k['leche']:,} L", foreground=ROJO if k["leche"] <= k["leche_min"] else AZUL)
        self.kpis["leche"][1].config(text=f"mínimo {k['leche_min']:,} L")
        n = len(k["criticos"])
        self.kpis["criticos"][0].config(text=str(n), foreground=ROJO if n else VERDE)
        self.kpis["criticos"][1].config(text="quesos e insumos")
        self.kpis["sunat"][0].config(text=str(k["pendientes"]), foreground=ROJO if k["pendientes"] else VERDE)
        self.kpis["sunat"][1].config(text=f"turnos abiertos: {k['abiertos']}")
        self.tabla_alertas.delete(*self.tabla_alertas.get_children())
        for r in k["criticos"]:
            self.tabla_alertas.insert("", "end", values=(r["sku"], r["codigo"], r["cantidad"], r["stock_minimo"]))
        skus = k["skus"]
        self.cb_sku["values"] = skus
        if skus and self.cb_sku.get() not in skus:
            self.cb_sku.set(skus[0])

    def _usar_alerta(self, _e=None):
        sel = self.tabla_alertas.selection()
        if sel:
            sku = self.tabla_alertas.item(sel[0], "values")[0]
            if sku in self.cb_sku["values"]:
                self.cb_sku.set(sku)
                self.escribir(f"Seleccionado {sku} para producción.\n")

    # ------------------------------------------------------------ botones
    def abrir_web(self):
        """Inicia servidor_web.py (API + portal) si no está activo y abre el portal en el navegador."""
        import webbrowser
        from ui.pedidos_web import servidor_activo
        url = f"http://127.0.0.1:{config.WEB['puerto']}/portal/"
        if not servidor_activo():
            opciones = {"creationflags": 0x08000000} if sys.platform == "win32" else {}
            subprocess.Popen([sys.executable, str(BASE / "servidor_web.py")], cwd=BASE, **opciones)
            self.root.after(1500, lambda: webbrowser.open(url))
        else:
            webbrowser.open(url)
        self.escribir(f"Servidor web activo: {url} (la página web envía aquí sus pedidos).\n", "ok")

    def abrir_sistema(self):
        """Abre la aplicación ERP/POS en su propio proceso: el panel sigue disponible al mismo tiempo."""
        if not config.base_existe():
            messagebox.showinfo("Sistema", "Primero cree la base de datos con «Reiniciar BD de demostración».")
            return
        subprocess.Popen([sys.executable, str(BASE / "main.py")], cwd=BASE)
        self.escribir("Sistema ERP/POS abierto en otra ventana: cada usuario ingresa con su clave o código de acceso.\n", "ok")

    def reiniciar(self):
        if config.DATABASE_URL:
            messagebox.showinfo("Reiniciar BD", "La base está en la nube y tiene los datos reales de la empresa: "
                                                "no se reinicia con datos de demostración.")
            return
        if messagebox.askyesno("Reiniciar BD", "Se borrará la base de datos y se volverá a generar la de demostración "
                                               "(enero–noviembre de 2026). ¿Continuar?"):
            self.desde.set("")
            self.tarea("Reiniciar base de datos", accion_reiniciar_bd)

    def producir(self):
        try:
            sku, piezas = self.cb_sku.get(), int(self.sp_piezas.get())
        except ValueError:
            messagebox.showerror("Producción", "Las piezas deben ser un número entero.")
            return
        self.tarea(f"Producción de {sku}", lambda: accion_produccion(sku, piezas))

    def transferir(self):
        try:
            sku, piezas = self.cb_sku.get(), int(self.sp_piezas.get())
        except ValueError:
            messagebox.showerror("Transferencia", "Las piezas deben ser un número entero.")
            return
        self.tarea(f"Transferencia de {sku}", lambda: accion_transferir(sku, piezas))

    def reporte(self):
        d, h = self.desde.get().strip() or None, self.hasta.get().strip() or None
        self.tarea("Reporte gerencial", lambda: accion_reporte(d, h),
                   al_terminar=lambda: os.startfile(config.REPORTES_DIR))

    def dta(self):
        h = self.hasta.get().strip() or None
        self.tarea("Panel Stata", lambda: accion_dta("2026-01-01", h))

    def importar(self):
        ruta = filedialog.askopenfilename(title="Archivo de compras, catálogo o ventas", initialdir=config.ENTRADA_DIR,
                                          filetypes=[("Excel o CSV", "*.xlsx *.csv")])
        if ruta:
            self.tarea(f"Importar {Path(ruta).name}", lambda: accion_importar(ruta))

    def iniciar(self):
        self.root.mainloop()


# ===========================================================================
# 3. LÍNEA DE COMANDOS
# ===========================================================================
def main() -> None:
    p = argparse.ArgumentParser(description="Panel de control — Quesos de Altura S.A.C.")
    p.add_argument("--todo", action="store_true", help="ejecuta todo el flujo en consola")
    p.add_argument("--ayuda", action="store_true", help="lista las acciones del panel")
    p.add_argument("--clave", help="clave del gerente (si no se indica, se pide en la consola)")
    a = p.parse_args()
    if a.ayuda:
        print(__doc__)
        return
    if a.todo:
        import getpass
        import services as sv
        clave = a.clave or getpass.getpass("Clave del gerente: ")
        if config.base_existe():
            conn = _conn()
            u = sv.autenticar(conn, "gerente", clave)
            conn.close()
        else:
            u = {"rol": "GERENTE", "solo_lectura": 0} if config.verificar_clave_gerente(clave) else None
        if not u or u["rol"] != "GERENTE" or u["solo_lectura"]:
            print("Acceso denegado: el flujo completo solo lo ejecuta el gerente (la cuenta de prueba no modifica).")
            sys.exit(2)
        sys.exit(0 if flujo_completo() else 1)
    if not config.base_existe():
        print("Creando base de datos de demostración (unos segundos)...")
        import semilla
        semilla.crear_base_demo(forzar=True, verbose=False).close()
    PanelControl().iniciar()


if __name__ == "__main__":
    main()
