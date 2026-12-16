"""
ui/gerente.py — Gestión del gerente: todos los procesos de los que es responsable, con un clic.

El gerente-administrador (Tabla 11 del proyecto: administración, calidad e inocuidad) no necesita abrir otro
programa ni escribir comandos: desde esta vista ve el avance del mes frente al plan y ejecuta cada proceso.

    Abastecimiento y planta : compra de insumos, ingreso de producción, despacho a ferias, reposición de alertas
    Ventas y caja           : punto de venta, caja y arqueo, búsqueda y anulación de ventas, reenvío a SUNAT
    Control y reportes      : cierre mensual, calidad de datos, reporte gerencial, libro maestro, panel Stata
    Personal                : altas, códigos de acceso y jerarquía

Los procesos largos (reportes y libro maestro) corren en segundo plano con su propia conexión: la ventana no se
congela mientras se generan.
"""
from __future__ import annotations

import threading
import tkinter as tk
from datetime import date
from tkinter import simpledialog, ttk

import pandas as pd

import analytics as an
import config
import database as db
import excel_automation as ea
import services as sv
from ui.comun import (AZUL, ROJO, VERDE, Dialogo, Tabla, abrir_archivo, boton, error, info, preguntar, soles,
                      titulo_vista)
from ui.inventario import VentanaProduccion


class VistaGerente(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app, self.conn = app, app.conn
        titulo_vista(self, "Gestión del gerente",
                     "Avance del mes frente al plan del proyecto y todos los procesos de gestión, con un clic.")
        self.kpi = ttk.Frame(self)
        self.kpi.pack(fill="x")
        self.tarjetas = {}
        for i, (k, t) in enumerate((("ventas", "Ventas del mes"), ("kg", "Kg vendidos"), ("margen", "Margen bruto"),
                                    ("flujo", "Flujo neto del mes"), ("alertas", "Alertas de stock"),
                                    ("sunat", "SUNAT pendientes"))):
            f = ttk.Frame(self.kpi, padding=8, relief="ridge", borderwidth=1)
            f.grid(row=0, column=i, sticky="nsew", padx=3)
            self.kpi.columnconfigure(i, weight=1)
            ttk.Label(f, text=t.upper(), font=("Helvetica", 8, "bold"), foreground="#7A6F62").pack(anchor="w")
            v = ttk.Label(f, text="—", font=("Helvetica", 16, "bold"), foreground=AZUL)
            v.pack(anchor="w")
            s = ttk.Label(f, text="", font=("Helvetica", 8), foreground="#7A6F62")
            s.pack(anchor="w")
            self.tarjetas[k] = (v, s)

        cuerpo = ttk.Frame(self)
        cuerpo.pack(fill="both", expand=True, pady=(10, 0))
        grupos = [
            ("Abastecimiento y planta", [
                ("Registrar compra de insumos", self.compra, "success"),
                ("Registrar producción", self.produccion, "success"),
                ("Despachar a ferias", self.despacho, "info"),
                ("Reponer alertas de stock", self.reponer, "warning")]),
            ("Ventas y caja", [
                ("Punto de venta", lambda: self.app.navegar("POS"), "primary"),
                ("Pedidos web (página y portal)", lambda: self.app.navegar("Pedidos web"), "warning"),
                ("Caja y arqueo", lambda: self.app.navegar("Caja"), "primary"),
                ("Buscar o anular venta", self.buscar_venta, "primary"),
                ("Reenviar comprobantes a SUNAT", self.reenviar_sunat, "secondary")]),
            ("Control y reportes", [
                ("Reportes de gestión (PDF/Excel)", self.reportes, "primary"),
                ("Desempeño por cajero", lambda: self.reportes("cajeros"), "primary"),
                ("Bitácora de actividades", lambda: self.app.navegar("Bitácora"), "primary"),
                ("Cierre mensual de caja", self.cierre, "primary"),
                ("Correo de envío", self.correo, "secondary"),
                ("Calidad de datos", self.calidad, "warning"),
                ("Reporte gerencial del mes (Excel)", self.reporte_mes, "success"),
                ("Libro maestro y panel Stata", self.maestro, "secondary")]),
            ("Personal y clientes", [
                ("Personal y códigos de acceso", lambda: self.app.navegar("Personal"), "primary"),
                ("Clientes", lambda: self.app.navegar("Clientes"), "secondary"),
                ("Inventario y kardex", lambda: self.app.navegar("Inventario"), "secondary"),
                ("Dashboard de ventas", lambda: self.app.navegar("Dashboard"), "secondary")]),
        ]
        for j, (titulo, botones) in enumerate(grupos):
            g = ttk.Labelframe(cuerpo, text=f" {titulo} ", padding=8)
            g.grid(row=0, column=j, sticky="nsew", padx=4)
            cuerpo.columnconfigure(j, weight=1)
            for texto, cmd, estilo in botones:
                boton(g, texto, cmd, estilo).pack(fill="x", pady=3, ipady=3)

        abajo = ttk.Frame(self)
        abajo.pack(fill="both", expand=True, pady=(10, 0))
        abajo.columnconfigure(0, weight=3)
        abajo.columnconfigure(1, weight=2)
        al = ttk.Labelframe(abajo, text=" Alertas de stock (REPONER = ≤ mínimo · BAJO = hasta 20 % sobre el mínimo) ",
                            padding=6)
        al.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self.t_alertas = Tabla(al, [("SKU", 150, "w"), ("Producto", 220, "w"), ("Stock", 60, "center"),
                                    ("Mínimo", 60, "center"), ("Estado", 80, "center"), ("Acción sugerida", 160, "w")],
                               alto=7)
        self.t_alertas.pack(fill="both", expand=True)
        pl = ttk.Labelframe(abajo, text=" Indicadores del proyecto (plan de negocio) ", padding=8)
        pl.grid(row=0, column=1, sticky="nsew")
        p = config.PLAN
        for k, v in (("Inversión total", soles(p["inversion_total"])), ("Préstamo (60 %)", soles(p["prestamo"])),
                     ("Cuota mensual", soles(p["cuota_prestamo_mes"])),
                     ("VAN económico", soles(p["van_economico"])), ("TIR económica", f"{p['tir_economica']:.1%}"),
                     ("VAN financiero", soles(p["van_financiero"])), ("TIR financiera", f"{p['tir_financiera']:.1%}"),
                     ("Punto de equilibrio", f"{p['punto_equilibrio_kg']:.0f} kg al mes"),
                     ("Meta mensual", f"{p['meta_kg_mes']} kg · {soles(p['meta_ventas_mes'])}")):
            f = ttk.Frame(pl)
            f.pack(fill="x")
            ttk.Label(f, text=k, foreground="#7A6F62").pack(side="left")
            ttk.Label(f, text=v, font=("Helvetica", 10, "bold")).pack(side="right")
        self.lbl_equilibrio = ttk.Label(pl, font=("Helvetica", 9, "bold"))
        self.lbl_equilibrio.pack(anchor="w", pady=(6, 0))
        self.refrescar()

    # ------------------------------------------------------------------ datos
    def refrescar(self):
        fin = an.fecha_maxima(self.conn)
        periodo = fin.strftime("%Y-%m")
        k = an.kpis(self.conn, fin.replace(day=1), fin)["actual"]
        c = sv.cierre_mensual(self.conn, periodo)
        alertas = sv.sugerencias_reposicion(self.conn)
        pend = self.conn.execute("SELECT COUNT(*) FROM comprobante WHERE estado_sunat IN ('PENDIENTE','RECHAZADO')"
                                 ).fetchone()[0]
        meta_v = config.PLAN["meta_ventas_mes"] * c["prorrateo"]
        meta_kg = config.PLAN["meta_kg_mes"] * c["prorrateo"]
        t = self.tarjetas
        t["ventas"][0].config(text=soles(k["ventas"]), foreground=VERDE if k["ventas"] >= meta_v else AZUL)
        t["ventas"][1].config(text=f"{k['ventas'] / meta_v * 100:.0f}% de la meta al {fin:%d/%m}" if meta_v else "")
        t["kg"][0].config(text=f"{k['kg']:,.1f}", foreground=VERDE if k["kg"] >= meta_kg else AZUL)
        t["kg"][1].config(text=f"{k['kg'] / meta_kg * 100:.0f}% de {meta_kg:,.0f} kg" if meta_kg else "")
        t["margen"][0].config(text=f"{k['margen_pct']:.1f}%")
        t["margen"][1].config(text=f"{k['tickets']:,} ventas en {fin:%m/%Y}")
        t["flujo"][0].config(text=soles(c["flujo_neto"]), foreground=VERDE if c["flujo_neto"] >= 0 else ROJO)
        t["flujo"][1].config(text="ventas cobradas − egresos del plan")
        n_rep = sum(1 for a in alertas if a["estado"] == "REPONER")
        t["alertas"][0].config(text=str(len(alertas)), foreground=ROJO if n_rep else VERDE)
        t["alertas"][1].config(text=f"{n_rep} por reponer")
        t["sunat"][0].config(text=str(pend), foreground=ROJO if pend else VERDE)
        t["sunat"][1].config(text="comprobantes por reenviar")
        self.t_alertas.cargar([(a["sku"], a["nombre"], a["stock"], a["minimo"], a["estado"],
                                f"{'Comprar' if a['accion'] == 'COMPRA' else 'Producir'} {a['sugerido']:,}")
                               for a in alertas], etiquetas=lambda f: "critico" if f[4] == "REPONER" else "alerta")
        equil = config.PLAN["punto_equilibrio_kg"] * c["prorrateo"]
        self.lbl_equilibrio.config(text=f"Mes en curso: {c['kg_vendidos']:,.0f} kg vendidos "
                                        f"({'sobre' if c['kg_vendidos'] >= equil else 'bajo'} el punto de equilibrio "
                                        f"de {equil:,.0f} kg a la fecha)",
                                   foreground=VERDE if c["kg_vendidos"] >= equil else ROJO)

    # -------------------------------------------------------------- utilidades
    def _segundo_plano(self, nombre: str, funcion, al_terminar=None):
        """Ejecuta funcion(conn) en otro hilo con su propia conexión; avisa al terminar."""
        self.app.root.config(cursor="watch")
        self.app.barra_estado.config(text=f"  Generando: {nombre}… (puede seguir trabajando)")

        def trabajo():
            try:
                conn = db.inicializar()
                res, err = funcion(conn), None
                conn.close()
            except Exception as exc:  # se informa en la ventana
                res, err = None, exc
            self.app.root.after(0, lambda: fin(res, err))

        def fin(res, err):
            self.app.root.config(cursor="")
            self.app.barra_estado.config(text=f"  {nombre}: {'listo' if not err else 'error'}")
            if err:
                error(nombre, str(err))
            elif al_terminar:
                al_terminar(res)

        threading.Thread(target=trabajo, daemon=True).start()

    # ---------------------------------------------------------------- procesos
    def compra(self):
        VentanaCompra(self)

    def produccion(self):
        VentanaProduccion(self, None)

    def despacho(self):
        VentanaDespacho(self)

    def reponer(self):
        VentanaReposicion(self)

    def buscar_venta(self):
        VentanaBuscarVenta(self)

    def reenviar_sunat(self):
        n = sv.reenviar_pendientes(self.conn)
        info("SUNAT", f"Comprobantes aceptados en el reenvío: {n}.")
        self.refrescar()

    def cierre(self):
        VentanaCierreMensual(self)

    def reportes(self, tipo: str | None = None):
        from ui.compartir import VentanaReportes
        VentanaReportes(self, self.app, tipo)

    def correo(self):
        if self.app.solo_lectura:
            error("Modo prueba", "La cuenta de prueba no puede configurar el correo.")
            return
        from ui.compartir import VentanaCorreo
        VentanaCorreo(self, self.app)

    def calidad(self):
        VentanaCalidad(self)

    def reporte_mes(self):
        fin = an.fecha_maxima(self.conn)
        d, h = fin.replace(day=1).isoformat(), fin.isoformat()
        self._segundo_plano("Reporte gerencial del mes", lambda c: ea.generar_reporte_gerencial(c, d, h),
                            lambda ruta: abrir_archivo(ruta))

    def maestro(self):
        def tarea(c):
            ruta = ea.generar_libro_maestro(c)
            dta = ea.exportar_dataset_dta(c, config.SEMILLA_FECHA_INICIO.isoformat(), an.fecha_maxima(c).isoformat())
            return ruta, dta
        self._segundo_plano("Libro maestro y panel Stata", tarea,
                            lambda r: info("Archivos generados", f"Libro maestro:\n{r[0]}\n\nPanel Stata:\n{r[1]}"))


# ===========================================================================
# Ventanas de los procesos
# ===========================================================================
class VentanaCompra(Dialogo):
    """Compra de insumos a proveedor, digitada en el sistema (sin plantilla Excel). Se recibe en la planta."""

    def __init__(self, padre: VistaGerente):
        super().__init__(padre, "Registrar compra de insumos", 640, 520)
        self.padre, self.conn = padre, padre.conn
        self.provs = {f"{r['razon_social']} ({r['ruc']})": r["id"] for r in self.conn.execute(
            "SELECT id, ruc, razon_social FROM proveedor ORDER BY razon_social")}
        self.insumos = {f"{r['sku']} — {r['nombre']} ({r['presentacion']})": dict(r) for r in self.conn.execute(
            """SELECT v.id, v.sku, p.nombre, v.presentacion, v.costo_promedio, v.precio_venta FROM variante v
               JOIN producto p ON p.id = v.id_producto JOIN categoria c ON c.id = p.id_categoria
               WHERE c.linea = 'Insumos' AND v.activo = 1 ORDER BY v.sku""")}
        c = self.cuerpo
        f = ttk.Frame(c)
        f.pack(fill="x")
        ttk.Label(f, text="Proveedor").grid(row=0, column=0, sticky="w")
        self.cb_prov = ttk.Combobox(f, values=list(self.provs), state="readonly", width=56)
        self.cb_prov.grid(row=0, column=1, sticky="ew", pady=2)
        ttk.Label(f, text="Factura del proveedor").grid(row=1, column=0, sticky="w")
        self.doc = tk.StringVar()
        ttk.Entry(f, textvariable=self.doc, width=20).grid(row=1, column=1, sticky="w", pady=2)
        ttk.Label(f, text="Insumo").grid(row=2, column=0, sticky="w")
        self.cb_ins = ttk.Combobox(f, values=list(self.insumos), state="readonly", width=56)
        self.cb_ins.grid(row=2, column=1, sticky="ew", pady=2)
        self.cb_ins.bind("<<ComboboxSelected>>", self._costo_sugerido)
        ttk.Label(f, text="Cantidad").grid(row=3, column=0, sticky="w")
        self.cant = tk.StringVar(value="1")
        ttk.Entry(f, textvariable=self.cant, width=12).grid(row=3, column=1, sticky="w", pady=2)
        ttk.Label(f, text="Costo unitario sin IGV (S/)").grid(row=4, column=0, sticky="w")
        self.costo = tk.StringVar()
        ttk.Entry(f, textvariable=self.costo, width=12).grid(row=4, column=1, sticky="w", pady=2)
        boton(c, "Agregar línea", self.agregar, "info").pack(anchor="w", pady=6)
        self.lineas: list[dict] = []
        self.tabla = Tabla(c, [("Insumo", 260, "w"), ("Cantidad", 80, "center"), ("Costo", 80, "e"),
                               ("Subtotal", 90, "e")], alto=7)
        self.tabla.pack(fill="both", expand=True)
        self.lbl = ttk.Label(c, font=("Helvetica", 11, "bold"))
        self.lbl.pack(anchor="e", pady=4)
        boton(c, "Registrar compra (entra al kardex de la planta)", self.guardar, "success").pack(fill="x")

    def _costo_sugerido(self, _e=None):
        i = self.insumos.get(self.cb_ins.get())
        if i:
            self.costo.set(f"{(i['costo_promedio'] or i['precio_venta']):.2f}")

    def agregar(self):
        i = self.insumos.get(self.cb_ins.get())
        try:
            cant, costo = int(self.cant.get()), float(self.costo.get().replace(",", "."))
        except ValueError:
            error("Compra", "Cantidad entera y costo numérico.")
            return
        if not i or cant <= 0 or costo <= 0:
            error("Compra", "Elija el insumo e ingrese cantidad y costo mayores que cero.")
            return
        self.lineas.append({"id_variante": i["id"], "cantidad": cant, "costo_unit": costo, "sku": i["sku"]})
        self.tabla.cargar([(l["sku"], l["cantidad"], f"{l['costo_unit']:.2f}", soles(l["cantidad"] * l["costo_unit"]))
                           for l in self.lineas])
        self.lbl.config(text=f"Total sin IGV: {soles(sum(l['cantidad'] * l['costo_unit'] for l in self.lineas))}")

    def guardar(self):
        if not self.provs.get(self.cb_prov.get()) or not self.doc.get().strip() or not self.lineas:
            error("Compra", "Elija el proveedor, escriba el número de factura y agregue al menos una línea.")
            return
        try:
            id_oc = sv.registrar_compra(self.conn, self.provs[self.cb_prov.get()], sv.id_planta(self.conn),
                                        self.doc.get().strip().upper(), self.lineas,
                                        id_usuario=self.padre.app.usuario["id"])
        except (sv.ErrorNegocio, Exception) as exc:
            error("Compra", str(exc))
            return
        info("Compra", f"Orden de compra OC-{id_oc:06d} registrada: {len(self.lineas)} línea(s).")
        self.padre.refrescar()
        self.destroy()


class VentanaDespacho(Dialogo):
    """Despacho de quesos de la planta al punto de ferias y degustaciones."""

    def __init__(self, padre: VistaGerente):
        super().__init__(padre, "Despachar a ferias y degustaciones", 520, 300)
        self.padre, self.conn = padre, padre.conn
        planta = sv.id_planta(self.conn)
        self.skus = {f"{r['sku']} — {r['nombre']} (planta: {r['stock']})": r["id"] for r in self.conn.execute(
            """SELECT v.id, v.sku, p.nombre, COALESCE(s.cantidad, 0) AS stock FROM variante v
               JOIN producto p ON p.id = v.id_producto JOIN categoria c ON c.id = p.id_categoria
               LEFT JOIN stock s ON s.id_variante = v.id AND s.id_tienda = ?
               WHERE c.linea <> 'Insumos' AND v.activo = 1 ORDER BY v.sku""", (planta,))}
        ttk.Label(self.cuerpo, text="Queso").pack(anchor="w")
        self.cb = ttk.Combobox(self.cuerpo, values=list(self.skus), state="readonly", width=60)
        self.cb.pack(fill="x")
        ttk.Label(self.cuerpo, text="Piezas a despachar").pack(anchor="w", pady=(8, 0))
        self.sp = ttk.Spinbox(self.cuerpo, from_=1, to=500, width=8)
        self.sp.set(10)
        self.sp.pack(anchor="w")
        boton(self.cuerpo, "Despachar", self.guardar, "info").pack(pady=14)

    def guardar(self):
        try:
            t = {r["codigo"]: r["id"] for r in self.conn.execute("SELECT id, codigo FROM tienda")}
            sv.transferir_stock(self.conn, self.skus[self.cb.get()], t[config.TIENDA_PLANTA], t[config.TIENDA_FERIAS],
                                int(self.sp.get()), self.padre.app.usuario["id"])
        except (sv.ErrorNegocio, KeyError, ValueError) as exc:
            error("Despacho", str(exc) if not isinstance(exc, KeyError) else "Elija un queso.")
            return
        info("Despacho", "Despacho registrado: salida en planta y entrada en ferias (kardex).")
        self.padre.refrescar()
        self.destroy()


class VentanaReposicion(Dialogo):
    """Muestra las reposiciones sugeridas y las ejecuta todas con un clic (compras y producción)."""

    def __init__(self, padre: VistaGerente):
        super().__init__(padre, "Reponer alertas de stock", 720, 440)
        self.padre, self.conn = padre, padre.conn
        sug = sv.sugerencias_reposicion(self.conn)
        ttk.Label(self.cuerpo, text="Se lleva cada ítem al DOBLE de su stock mínimo: los insumos se compran al último "
                                    "proveedor y los quesos se producen en la planta (descontando la leche).",
                  wraplength=680, foreground="#7A6F62").pack(anchor="w")
        t = Tabla(self.cuerpo, [("SKU", 150, "w"), ("Producto", 230, "w"), ("Stock", 60, "center"),
                                ("Mínimo", 60, "center"), ("Acción", 100, "center"), ("Cantidad", 80, "center")],
                  alto=11)
        t.pack(fill="both", expand=True, pady=6)
        t.cargar([(s["sku"], s["nombre"], s["stock"], s["minimo"],
                   "Comprar" if s["accion"] == "COMPRA" else "Producir", s["sugerido"]) for s in sug])
        boton(self.cuerpo, f"Ejecutar las {len(sug)} reposiciones", self.ejecutar, "warning").pack(fill="x")
        self.sug = sug

    def ejecutar(self):
        if not self.sug:
            info("Reposición", "No hay alertas de stock.")
            return
        try:
            r = sv.reponer_alertas(self.conn, self.padre.app.usuario["id"])
        except sv.ErrorNegocio as exc:
            error("Reposición", str(exc))
            return
        texto = (f"Órdenes de compra: {r['ordenes_compra']}\nÓrdenes de producción: {r['ordenes_produccion']}")
        if r["errores"]:
            texto += "\n\nNo se pudo reponer:\n" + "\n".join(r["errores"])
        info("Reposición", texto)
        self.padre.refrescar()
        self.destroy()


class VentanaBuscarVenta(Dialogo):
    """Busca ventas por comprobante, cliente o DNI/RUC y permite anularlas con nota de crédito."""

    def __init__(self, padre: VistaGerente):
        super().__init__(padre, "Buscar o anular venta", 1100, 480)
        self.padre, self.conn = padre, padre.conn
        f = ttk.Frame(self.cuerpo)
        f.pack(fill="x")
        self.txt = tk.StringVar()
        e = ttk.Entry(f, textvariable=self.txt, width=40)
        e.pack(side="left")
        e.bind("<Return>", lambda _e: self.buscar())
        boton(f, "Buscar", self.buscar, "primary").pack(side="left", padx=4)
        boton(f, "Anular venta seleccionada", self.anular, "danger").pack(side="right")
        self.t = Tabla(self.cuerpo, [("ID", 50, "center"), ("Fecha", 120, "w"), ("Comprobante", 115, "w"),
                                     ("Cliente", 220, "w"), ("Doc.", 90, "w"), ("Local", 130, "w"),
                                     ("Cobró (cajero)", 140, "w"), ("Turno", 50, "center"),
                                     ("Total", 85, "e"), ("Estado", 75, "center")], alto=15)
        self.t.pack(fill="both", expand=True, pady=6)
        e.focus_set()
        self.buscar()

    def buscar(self):
        filas = sv.buscar_ventas(self.conn, self.txt.get())
        self.t.cargar([(r["id"], r["fecha"][:16], r["comprobante"], r["cliente"], r["nro_doc"], r["local"], r["cajero"],
                        r["turno"] or "—", soles(r["total"]), r["estado"]) for r in filas],
                      etiquetas=lambda f: "critico" if f[9] == "ANULADA" else None)

    def anular(self):
        f = self.t.seleccion()
        if not f:
            error("Anular", "Seleccione una venta.")
            return
        if str(f[9]) != "EMITIDA":
            error("Anular", "La venta ya está anulada.")
            return
        motivo = simpledialog.askstring("Anular venta", "Motivo de la anulación:", parent=self)
        if not motivo:
            return
        try:
            r = sv.anular_venta(self.conn, int(f[0]), motivo, self.padre.app.usuario["id"])
        except sv.ErrorNegocio as exc:
            error("Anular", str(exc))
            return
        info("Anulación", f"Nota de crédito {r['nota_credito']} por {soles(r['monto'])}. El stock volvió al almacén.")
        self.buscar()
        self.padre.refrescar()


class VentanaCierreMensual(Dialogo):
    """Cierre de caja del mes frente a los egresos del plan, en tabla, con PDF y Excel para enviar o copiar."""

    def __init__(self, padre: VistaGerente):
        super().__init__(padre, "Cierre mensual de caja", 700, 620)
        self.padre, self.conn = padre, padre.conn
        meses = [r[0] for r in self.conn.execute("SELECT DISTINCT substr(fecha, 1, 7) FROM venta ORDER BY 1 DESC")]
        f = ttk.Frame(self.cuerpo)
        f.pack(fill="x")
        ttk.Label(f, text="Mes").pack(side="left")
        self.cb = ttk.Combobox(f, values=meses, state="readonly", width=10)
        self.cb.set(meses[0] if meses else date.today().strftime("%Y-%m"))
        self.cb.pack(side="left", padx=6)
        self.cb.bind("<<ComboboxSelected>>", lambda _e: self.calcular())
        boton(f, "PDF y Excel (imprimir, correo, USB)", self.exportar, "primary").pack(side="right")
        self.lbl = ttk.Label(self.cuerpo, font=("Helvetica", 11, "bold"))
        self.lbl.pack(anchor="w", pady=(8, 2))
        self.t = Tabla(self.cuerpo, [("Concepto", 420, "w"), ("Importe / valor", 170, "e")], alto=20)
        self.t.pack(fill="both", expand=True)
        self.calcular()

    def calcular(self):
        self.c = c = sv.cierre_mensual(self.conn, self.cb.get())
        self.lbl.config(text=f"Cierre de caja {c['periodo']}" + (
            f"  ·  al día {c['dias']} de {c['dias_mes']} (egresos prorrateados {c['prorrateo']:.0%})"
            if c["prorrateo"] < 1 else ""), foreground=AZUL)
        filas = [("Ventas cobradas (todos los medios de pago)", soles(c["ventas_cobradas"]))]
        filas += [(f"(−) {k}", soles(-v)) for k, v in c["egresos"].items()]
        filas += [("FLUJO NETO DEL PERIODO", soles(c["flujo_neto"])), ("", ""),
                  ("Kg vendidos", f"{c['kg_vendidos']:,.1f}"), ("Avance de la meta de kg", f"{c['avance_kg']:.1f} %"),
                  ("Avance de la meta de ventas", f"{c['avance_ventas']:.1f} %"),
                  ("Kg producidos", f"{c['kg_producidos']:,.1f}"), ("Leche procesada (L)", f"{c['litros_leche']:,}"),
                  ("Suero devuelto a ganaderos (L)", f"{c['suero_litros']:,.0f}")]
        self.t.cargar(filas, etiquetas=lambda f: ("ok" if c["flujo_neto"] >= 0 else "critico")
                      if f[0].startswith("FLUJO") else None)

    def exportar(self):
        from ui.compartir import mostrar_reporte
        mostrar_reporte(self, self.padre.app, "cierre", periodo=self.cb.get())


class VentanaCalidad(Dialogo):
    """Controles de calidad de datos con su estado (OK / REVISAR)."""

    def __init__(self, padre: VistaGerente):
        super().__init__(padre, "Calidad de datos", 820, 420)
        res = sv.calidad_datos(padre.conn)
        t = Tabla(self.cuerpo, [("Control", 250, "w"), ("Observaciones", 100, "center"), ("Estado", 80, "center"),
                                ("Detalle", 360, "w")], alto=12)
        t.pack(fill="both", expand=True)
        t.cargar([(r["control"], r["observaciones"], r["estado"], r["detalle"]) for r in res],
                 etiquetas=lambda f: "ok" if f[2] == "OK" else "critico")
        malos = sum(1 for r in res if r["estado"] != "OK")
        ttk.Label(self.cuerpo, text="Todos los controles están en OK." if not malos else
                  f"{malos} control(es) por revisar.", font=("Helvetica", 11, "bold"),
                  foreground=VERDE if not malos else ROJO).pack(anchor="w", pady=6)
