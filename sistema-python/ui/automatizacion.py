"""
ui/automatizacion.py — Módulo "Automatización Excel" y módulo "Reportes".
La interfaz solo llama a excel_automation.py: el mismo código que se ejecuta desde la línea de comandos.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, ttk

import analytics as an
import config
import excel_automation as ea
from ui.comun import Tabla, abrir_archivo, boton, error, info, titulo_vista


class VistaAutomatizacion(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app, self.conn = app, app.conn
        titulo_vista(self, "Automatización Excel / CSV / DTA",
                     "Semana 15: archivos externos → validación → base de datos → kardex, sin copiar y pegar.")
        pasos = ttk.Frame(self)
        pasos.pack(fill="x", pady=4)
        tarjetas = [
            ("1. Plantilla", "Libro .xlsx con listas desplegables y validación de datos.", "Descargar plantilla",
             self.plantilla, "info"),
            ("2. Importar archivo", "Catálogo, compras o ventas externas (.xlsx o .csv). Rechazos con motivo.",
             "Importar archivo…", self.importar, "primary"),
            ("3. Procesar lote", f"Todo lo que esté en la carpeta entrada/ ({config.ENTRADA_DIR.name}).",
             "Procesar carpeta", self.lote, "success"),
            ("4. Libro maestro", "Plantillas + caso con errores + reporte gerencial completo.", "Generar libro maestro",
             self.maestro, "danger"),
        ]
        for i, (t, d, b, cmd, est) in enumerate(tarjetas):
            f = ttk.Labelframe(pasos, text=f" {t} ", padding=10)
            f.grid(row=0, column=i, sticky="nsew", padx=4)
            pasos.columnconfigure(i, weight=1)
            ttk.Label(f, text=d, wraplength=230, foreground="#5B6475").pack(anchor="w", pady=(0, 8))
            boton(f, b, cmd, est).pack(fill="x")
        ttk.Label(self, text="Historial de importaciones (lote_importacion)", font=("Helvetica", 11, "bold")).pack(
            anchor="w", pady=(10, 2))
        self.tabla = Tabla(self, [("Lote", 50, "center"), ("Fecha", 135, "w"), ("Archivo", 220, "w"),
                                  ("Tipo", 120, "w"), ("Leídas", 60, "center"), ("Insertadas", 75, "center"),
                                  ("Actualizadas", 85, "center"), ("Rechazadas", 80, "center"),
                                  ("Huella SHA-256", 180, "w")], alto=8)
        self.tabla.pack(fill="x")
        ttk.Label(self, text="Bitácora (logs/automatizacion.log)", font=("Helvetica", 11, "bold")).pack(anchor="w",
                                                                                                       pady=(10, 2))
        self.txt = tk.Text(self, height=9, font=("Courier", 9), bg="#13203A", fg="#9FE8B0")
        self.txt.pack(fill="both", expand=True)
        self.refrescar()

    def refrescar(self):
        filas = self.conn.execute("""SELECT id, fecha, archivo, tipo, filas_leidas, insertadas, actualizadas,
                                     rechazadas, substr(hash_sha256, 1, 20) || '…' FROM lote_importacion
                                     ORDER BY id DESC""").fetchall()
        self.tabla.cargar([tuple(f) for f in filas], etiquetas=lambda f: "alerta" if int(f[7]) > 0 else None)
        log = config.LOGS_DIR / "automatizacion.log"
        self.txt.delete("1.0", "end")
        if log.exists():
            self.txt.insert("end", "\n".join(log.read_text(encoding="utf-8").splitlines()[-40:]))
            self.txt.see("end")

    def plantilla(self):
        abrir_archivo(ea.generar_plantilla_importacion(self.conn))
        self.refrescar()

    def importar(self):
        ruta = filedialog.askopenfilename(title="Archivo a importar", initialdir=config.ENTRADA_DIR,
                                          filetypes=[("Excel o CSV", "*.xlsx *.csv")])
        if not ruta:
            return
        try:
            res = ea.importar(self.conn, ruta, id_usuario=self.app.usuario["id"])
        except Exception as exc:
            error("Importación", str(exc))
            return
        info("Importación", res["mensaje"])
        if res.get("archivo_errores"):
            abrir_archivo(res["archivo_errores"])
        self.refrescar()
        self.app.refrescar_todo()

    def lote(self):
        res = ea.procesar_carpeta_entrada(self.conn)
        info("Lote", "\n".join(r["mensaje"] for r in res) or "La carpeta entrada/ está vacía.")
        self.refrescar()
        self.app.refrescar_todo()

    def maestro(self):
        self.app.config(cursor="watch")
        self.update()
        try:
            ruta = ea.generar_libro_maestro(self.conn)
        finally:
            self.app.config(cursor="")
        info("Libro maestro", f"Generado: {ruta}")
        abrir_archivo(ruta)
        self.refrescar()


class VistaReportes(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app, self.conn = app, app.conn
        titulo_vista(self, "Reportes",
                     "Reportes de gestión en PDF y Excel para imprimir, enviar por correo o copiar a USB.")
        import reportes as rp
        from ui.compartir import VentanaReportes
        rol = app.usuario["rol"]
        g = ttk.Labelframe(self, text=" Reportes de gestión " + ("(solo sus ventas y turnos) " if rol == "CAJERO"
                                                               else ""), padding=10)
        g.pack(fill="x", pady=(4, 10))
        for i, (k, nombre) in enumerate((k, v) for k, v in rp.REPORTES.items() if rol in rp.ROLES_REPORTE[k]):
            boton(g, nombre, lambda k=k: VentanaReportes(self, self.app, k), "primary" if i else "danger").grid(
                row=i // 3, column=i % 3, sticky="we", padx=3, pady=3, ipady=3)
        for c in range(3):
            g.columnconfigure(c, weight=1)
        self.lbl = ttk.Label(self, font=("Helvetica", 10, "bold"))
        if rol not in ("GERENTE", "ADMINISTRADOR", "CONTADOR"):
            return
        ttk.Label(self, text="Libros de análisis", font=("Helvetica", 11, "bold")).pack(anchor="w")
        fin = an.fecha_maxima(self.conn)
        f = ttk.Frame(self)
        f.pack(anchor="w", pady=8)
        ttk.Label(f, text="Desde (AAAA-MM-DD)").grid(row=0, column=0, sticky="w")
        self.desde = tk.StringVar(value=fin.replace(day=1).isoformat())
        ttk.Entry(f, textvariable=self.desde, width=12).grid(row=0, column=1, padx=6)
        ttk.Label(f, text="Hasta").grid(row=0, column=2, sticky="w")
        self.hasta = tk.StringVar(value=fin.isoformat())
        ttk.Entry(f, textvariable=self.hasta, width=12).grid(row=0, column=3, padx=6)
        b = ttk.Frame(self)
        b.pack(anchor="w", pady=6)
        boton(b, "Reporte gerencial y tributario (Excel)", self.reporte, "success").pack(side="left", padx=(0, 6))
        boton(b, "Panel mensual para Stata (.dta)", self.dta, "info").pack(side="left", padx=6)
        boton(b, "Abrir carpeta de reportes", lambda: abrir_archivo(config.REPORTES_DIR), "secondary").pack(side="left")
        hojas = ("Resumen · Diario · Mensual · Anual · Registro_Ventas (Formato 14.1) · Kardex · Stock_Critico · "
                 "Rotacion · Vendedores · Clientes_RFM")
        ttk.Label(self, text=f"Hojas del reporte: {hojas}", wraplength=900, foreground="#5B6475").pack(anchor="w", pady=8)
        self.lbl.pack(anchor="w")

    def refrescar(self):
        pass

    def reporte(self):
        self.app.config(cursor="watch")
        self.update()
        try:
            ruta = ea.generar_reporte_gerencial(self.conn, self.desde.get(), self.hasta.get())
        except Exception as exc:
            error("Reporte", str(exc))
            return
        finally:
            self.app.config(cursor="")
        self.lbl.config(text=f"Generado: {ruta}")
        abrir_archivo(ruta)

    def dta(self):
        ruta = ea.exportar_dataset_dta(self.conn, self.desde.get(), self.hasta.get())
        datos, _ = ea.leer_dta(ruta)
        self.lbl.config(text=f"Generado: {ruta} ({len(datos):,} filas × {len(datos.columns)} variables)")
