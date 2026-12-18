"""
ui/inventario.py — Inventario por SKU, producción, transferencias, kardex, ajustes y compras de insumos.

Adaptación a Quesos de Altura S.A.C.:
    * «Registrar producción» = ingreso de queso madurado en la planta, con descuento automático de
      12.5 L de leche por kg y del resto de insumos de la receta (services.registrar_producción).
    * «Transferir a ferias» = despacho de la planta al punto de ferias y degustaciones.
    * Los insumos solo tienen stock en la planta: su estado se evalúa solo con el stock de Puno.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, ttk

import pandas as pd

import config
import excel_automation as ea
import services as sv
from ui.comun import Dialogo, Tabla, abrir_archivo, bloqueado_en_prueba, boton, error, info, soles, titulo_vista


class VistaInventario(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app, self.conn = app, app.conn
        titulo_vista(self, "Inventario, producción y kardex",
                     "Stock real por SKU (queso · presentación · variedad, e insumos de planta) y por local. "
                     "Semáforo: rojo = stock ≤ mínimo.")
        barra = ttk.Frame(self)
        barra.pack(fill="x", pady=(0, 6))
        self.filtro = tk.StringVar()
        e = ttk.Entry(barra, textvariable=self.filtro, width=30)
        e.pack(side="left")
        e.bind("<Return>", lambda _e: self.refrescar())
        boton(barra, "Filtrar", self.refrescar, "secondary").pack(side="left", padx=4)
        self.solo_criticos = tk.BooleanVar()
        ttk.Checkbutton(barra, text="Solo stock crítico", variable=self.solo_criticos,
                        command=self.refrescar).pack(side="left", padx=8)
        # acciones en su propia fila: con 6 botones en la misma línea que el filtro, el último quedaba aplastado
        acciones = ttk.Frame(self)
        acciones.pack(fill="x", pady=(0, 8))
        for i, (txt, cmd, est) in enumerate([("Ver kardex", self.kardex, "primary"),
                                             ("Registrar producción", self.producir, "success"),
                                             ("Transferir a ferias", self.transferir, "secondary"),
                                             ("Ajustar stock", self.ajustar, "warning"),
                                             ("Importar Excel/CSV", self.importar, "info"),
                                             ("Descargar plantilla", self.plantilla, "info")]):
            boton(acciones, txt, cmd, est).pack(side="left", padx=(0 if i == 0 else 6, 0))
        self.tabla = Tabla(self, [("SKU", 190, "w"), ("Producto", 230, "w"), ("Present.", 60, "center"),
                                  ("Variedad", 95, "w"), ("Precio / ref.", 85, "e"), ("Costo prom.", 85, "e"),
                                  ("Margen %", 70, "center"), ("Stock Puno", 75, "center"),
                                  ("Stock ferias", 85, "center"), ("Mínimo", 60, "center"), ("Estado", 80, "center")],
                           alto=20)
        self.tabla.pack(fill="both", expand=True)
        self.tabla.tree.bind("<Double-1>", lambda _e: self.kardex())
        self.lbl = ttk.Label(self, foreground="#7A6F62")
        self.lbl.pack(anchor="w", pady=4)
        self.refrescar()

    def refrescar(self):
        t = f"%{self.filtro.get().strip()}%"
        df = pd.read_sql("""
            SELECT v.sku, p.nombre, v.presentacion, v.variedad, v.precio_venta, v.costo_promedio, c.linea,
                   SUM(CASE WHEN t.codigo='PUN' THEN s.cantidad ELSE 0 END) AS pun,
                   SUM(CASE WHEN t.codigo='FER' THEN s.cantidad ELSE 0 END) AS jul, v.stock_minimo
            FROM variante v JOIN producto p ON p.id = v.id_producto JOIN categoria c ON c.id = p.id_categoria
            LEFT JOIN stock s ON s.id_variante = v.id LEFT JOIN tienda t ON t.id = s.id_tienda
            WHERE v.activo = 1 AND (v.sku LIKE ? OR p.nombre LIKE ? OR v.variedad LIKE ?)
            GROUP BY v.id, p.nombre, c.linea ORDER BY c.linea = 'Insumos', v.sku""", self.conn, params=(t, t, t))
        df["margen"] = ((df["precio_venta"] / 1.18 - df["costo_promedio"]) / (df["precio_venta"] / 1.18) * 100).round(1)
        insumo = df["linea"] == config.LINEA_INSUMOS
        df["margen_txt"] = df["margen"].astype(str) + "%"
        df.loc[insumo, "margen_txt"] = "—"
        df["estado"] = df.apply(lambda r: "CRÍTICO" if (r["pun"] if r["linea"] == config.LINEA_INSUMOS
                                                       else r["pun"] + r["jul"]) <= r["stock_minimo"] else "OK", axis=1)
        if self.solo_criticos.get():
            df = df[df["estado"] == "CRÍTICO"]
        filas = [(r.sku, r.nombre, r.presentacion, r.variedad, soles(r.precio_venta), soles(r.costo_promedio),
                  r.margen_txt, r.pun, "—" if r.linea == config.LINEA_INSUMOS else r.jul, r.stock_minimo, r.estado)
                 for r in df.itertuples()]
        self.tabla.cargar(filas, etiquetas=lambda f: "critico" if f[10] == "CRÍTICO" else None)
        self.lbl.config(text=f"{len(df)} SKU · {int((df['estado'] == 'CRÍTICO').sum())} en estado crítico · "
                             f"Valor del inventario: {soles(((df['pun'] + df['jul']) * df['costo_promedio']).sum())} "
                             "(quesos al costo estándar e insumos al costo promedio)")

    def producir(self):
        f = self.tabla.seleccion()
        VentanaProduccion(self, f[0] if f else None)

    def transferir(self):
        sku = self._sku()
        if sku:
            VentanaTransferencia(self, sku)

    def _sku(self):
        f = self.tabla.seleccion()
        if not f:
            error("Inventario", "Seleccione una variante (SKU).")
        return f[0] if f else None

    def kardex(self):
        sku = self._sku()
        if sku:
            VentanaKardex(self, sku)

    def ajustar(self):
        sku = self._sku()
        if sku:
            VentanaAjuste(self, sku)

    def importar(self):
        ruta = filedialog.askopenfilename(title="Archivo de catálogo o compras",
                                          initialdir=config.ENTRADA_DIR,
                                          filetypes=[("Excel o CSV", "*.xlsx *.csv")])
        if not ruta:
            return
        try:
            res = ea.importar(self.conn, ruta, id_usuario=self.app.usuario["id"])
        except Exception as exc:
            error("Importación", str(exc))
            return
        info("Importación", res["mensaje"] + (f"\n\nRechazos: {res['archivo_errores']}" if res.get("archivo_errores") else ""))
        if res.get("archivo_errores"):
            abrir_archivo(res["archivo_errores"])
        self.refrescar()

    def plantilla(self):
        if bloqueado_en_prueba(self.app):
            return
        ruta = ea.generar_plantilla_importacion(self.conn)
        info("Plantilla", f"Plantilla generada en:\n{ruta}")
        abrir_archivo(ruta)


class VentanaKardex(Dialogo):
    def __init__(self, padre, sku: str):
        super().__init__(padre, f"Kardex — {sku}", 1050, 560)
        conn = padre.conn
        v = sv.variante_por_sku(conn, sku)
        ttk.Label(self.cuerpo, text=f"{v['producto']} — Presentación {v['presentacion']} — {v['variedad']}",
                  font=("Segoe UI", 14, "bold")).pack(anchor="w")
        margen = (v["precio_venta"] / 1.18 - v["costo_promedio"]) / (v["precio_venta"] / 1.18) * 100
        ttk.Label(self.cuerpo, text=f"SKU {sku} · Precio {soles(v['precio_venta'])} · Costo promedio "
                                    f"{soles(v['costo_promedio'])} · Margen {margen:.1f}% · Stock mínimo {v['stock_minimo']}",
                  foreground="#7A6F62").pack(anchor="w", pady=(0, 6))
        self.df = pd.read_sql("""SELECT m.fecha, t.codigo AS tienda, m.tipo, m.documento, m.cantidad,
                                 m.saldo_cantidad, m.costo_unit, m.costo_promedio, m.motivo
                                 FROM movimiento_inv m JOIN tienda t ON t.id = m.id_tienda
                                 WHERE m.id_variante = ? ORDER BY m.fecha DESC, m.id DESC""", conn, params=(v["id"],))
        t = Tabla(self.cuerpo, [("Fecha", 135, "w"), ("Tienda", 55, "center"), ("Tipo", 150, "w"),
                                ("Documento", 130, "w"), ("Entrada", 60, "center"), ("Salida", 60, "center"),
                                ("Saldo", 55, "center"), ("Costo unit.", 80, "e"), ("Costo prom.", 85, "e"),
                                ("Motivo", 200, "w")], alto=16)
        t.pack(fill="both", expand=True)
        t.cargar([(r.fecha, r.tienda, r.tipo, r.documento, r.cantidad if r.cantidad > 0 else "",
                   -r.cantidad if r.cantidad < 0 else "", r.saldo_cantidad, f"{r.costo_unit:.2f}",
                   f"{r.costo_promedio:.2f}", r.motivo or "") for r in self.df.itertuples()],
                 etiquetas=lambda f: "ok" if f[4] != "" else None)
        e, s = self.df[self.df.cantidad > 0].cantidad.sum(), -self.df[self.df.cantidad < 0].cantidad.sum()
        f = ttk.Frame(self.cuerpo)
        f.pack(fill="x", pady=6)
        ttk.Label(f, text=f"Entradas: {e}   Salidas: {s}   Saldo: {e - s}   ·   Movimientos inmutables "
                          "(los errores se corrigen con ajustes)").pack(side="left")
        boton(f, "Exportar kardex a Excel", lambda: self.exportar(sku), "success").pack(side="right")

    def exportar(self, sku):
        if bloqueado_en_prueba(self.master.app if hasattr(self.master, "app") else None):
            return
        ruta = config.REPORTES_DIR / f"Kardex_{sku}.xlsx"
        self.df.to_excel(ruta, index=False)
        abrir_archivo(ruta)


class VentanaAjuste(Dialogo):
    def __init__(self, padre, sku: str):
        super().__init__(padre, f"Ajuste de stock — {sku}", 420, 360)
        self.padre, self.conn, self.sku = padre, padre.conn, sku
        self.tiendas = {r["nombre"]: r["id"] for r in self.conn.execute("SELECT id, nombre FROM tienda")}
        c = self.cuerpo
        ttk.Label(c, text="Tienda").pack(anchor="w")
        self.cb_t = ttk.Combobox(c, values=list(self.tiendas), state="readonly")
        self.cb_t.set(padre.app.tienda_nombre)
        self.cb_t.pack(fill="x")
        self.tipo = tk.StringVar(value="SALIDA")
        f = ttk.Frame(c)
        f.pack(anchor="w", pady=6)
        ttk.Radiobutton(f, text="Entrada", value="ENTRADA", variable=self.tipo).pack(side="left")
        ttk.Radiobutton(f, text="Salida", value="SALIDA", variable=self.tipo).pack(side="left", padx=8)
        ttk.Label(c, text="Cantidad").pack(anchor="w")
        self.sp = ttk.Spinbox(c, from_=1, to=999, width=8)
        self.sp.set(1)
        self.sp.pack(anchor="w")
        ttk.Label(c, text="Motivo (obligatorio, para auditoría)").pack(anchor="w", pady=(6, 0))
        self.cb_m = ttk.Combobox(c, values=config.MOTIVOS_AJUSTE, state="readonly")
        self.cb_m.pack(fill="x")
        ttk.Label(c, text="Observación").pack(anchor="w", pady=(6, 0))
        self.obs = tk.StringVar()
        ttk.Entry(c, textvariable=self.obs).pack(fill="x")
        boton(c, "Guardar ajuste", self.guardar, "warning").pack(pady=10)

    def guardar(self):
        try:
            v = sv.variante_por_sku(self.conn, self.sku)
            q = int(self.sp.get()) * (1 if self.tipo.get() == "ENTRADA" else -1)
            sv.ajustar_stock(self.conn, v["id"], self.tiendas[self.cb_t.get()], q, self.cb_m.get(), self.obs.get(),
                             self.padre.app.usuario["id"])
        except (sv.ErrorNegocio, ValueError) as exc:
            error("Ajuste", str(exc))
            return
        info("Ajuste", "Ajuste registrado en el kardex.")
        self.padre.refrescar()
        self.destroy()


class VentanaProduccion(Dialogo):
    """Orden de producción: elige el queso y la cantidad; muestra en vivo la leche y los insumos que consume."""

    def __init__(self, padre, sku: str | None = None):
        super().__init__(padre, "Registrar producción (ingreso de queso madurado)", 560, 470)
        self.padre, self.conn = padre, padre.conn
        filas = self.conn.execute("""SELECT v.sku FROM variante v JOIN producto p ON p.id = v.id_producto
                                     JOIN categoria c ON c.id = p.id_categoria
                                     WHERE v.activo = 1 AND c.linea <> 'Insumos' ORDER BY v.sku""").fetchall()
        skus = [f["sku"] for f in filas]
        c = self.cuerpo
        ttk.Label(c, text="Queso (SKU)").pack(anchor="w")
        self.cb = ttk.Combobox(c, values=skus, state="readonly", width=40)
        self.cb.set(sku if sku in skus else (skus[0] if skus else ""))
        self.cb.pack(fill="x")
        self.cb.bind("<<ComboboxSelected>>", lambda _e: self.calcular())
        ttk.Label(c, text="Piezas producidas").pack(anchor="w", pady=(8, 0))
        self.cant = tk.StringVar(value="10")
        self.cant.trace_add("write", lambda *_: self.calcular())
        ttk.Entry(c, textvariable=self.cant, width=10).pack(anchor="w")
        self.lbl = ttk.Label(c, text="", justify="left", font=("Consolas", 10))
        self.lbl.pack(anchor="w", pady=10)
        ttk.Label(c, text=f"Receta: {config.LITROS_LECHE_POR_KG} L de leche por kg · 1 bolsa y 1 etiqueta por pieza · "
                          "cuajo, sal y gas por lote · esporas solo en queso azul. Si falta un insumo, no se registra nada.",
                  wraplength=500, foreground="#7A6F62").pack(anchor="w")
        boton(c, "Registrar ingreso de producción", self.guardar, "success").pack(pady=10)
        self.calcular()

    def calcular(self):
        try:
            v = sv.variante_por_sku(self.conn, self.cb.get())
            q = int(self.cant.get())
            kg, linea, consumo = sv.consumo_receta(self.conn, v["id"], q)
        except (ValueError, TypeError, sv.ErrorNegocio):
            self.lbl.config(text="Ingrese una cantidad entera positiva.")
            return
        planta = sv.id_planta(self.conn)
        lineas = [f"{q} piezas = {kg:g} kg de queso madurado (línea {linea})",
                  f"Costo estándar: {soles(config.COSTO_KG[linea])} por kg", "", "Consumo de insumos:"]
        for sku, n in consumo.items():
            st = self.conn.execute("""SELECT COALESCE(s.cantidad, 0) FROM variante v LEFT JOIN stock s
                                      ON s.id_variante = v.id AND s.id_tienda = ? WHERE v.sku = ?""",
                                   (planta, sku)).fetchone()
            disp = st[0] if st else 0
            lineas.append(f"  {sku:<14}{n:>8,}   (stock {disp:,}){'  ← INSUFICIENTE' if disp < n else ''}")
        self.lbl.config(text="\n".join(lineas))

    def guardar(self):
        try:
            v = sv.variante_por_sku(self.conn, self.cb.get())
            res = sv.registrar_produccion(self.conn, v["id"], int(self.cant.get()),
                                          id_usuario=self.padre.app.usuario["id"])
        except (sv.ErrorNegocio, ValueError, TypeError) as exc:
            error("Producción", str(exc))
            return
        info("Producción", f"Orden {res['documento']} registrada: {res['kg']:g} kg; "
                           f"leche consumida: {res['consumo'].get('INS-LECHE', 0):,} L.")
        self.padre.refrescar()
        self.destroy()


class VentanaTransferencia(Dialogo):
    """Despacho de quesos de la planta (Puno) al punto de ferias y degustaciones."""

    def __init__(self, padre, sku: str):
        super().__init__(padre, f"Transferir a ferias — {sku}", 420, 240)
        self.padre, self.conn, self.sku = padre, padre.conn, sku
        ttk.Label(self.cuerpo, text=f"{sku}: de la planta → Ferias y degustaciones").pack(anchor="w")
        ttk.Label(self.cuerpo, text="Piezas a transferir").pack(anchor="w", pady=(8, 0))
        self.sp = ttk.Spinbox(self.cuerpo, from_=1, to=500, width=8)
        self.sp.set(5)
        self.sp.pack(anchor="w")
        boton(self.cuerpo, "Transferir", self.guardar, "primary").pack(pady=12)

    def guardar(self):
        try:
            v = sv.variante_por_sku(self.conn, self.sku)
            t = {r["codigo"]: r["id"] for r in self.conn.execute("SELECT id, codigo FROM tienda")}
            sv.transferir_stock(self.conn, v["id"], t["PUN"], t["FER"], int(self.sp.get()),
                                self.padre.app.usuario["id"])
        except (sv.ErrorNegocio, ValueError) as exc:
            error("Transferencia", str(exc))
            return
        info("Transferencia", "Transferencia registrada: salida en la planta y entrada en ferias en el kardex.")
        self.padre.refrescar()
        self.destroy()


class VistaCompras(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app, self.conn = app, app.conn
        titulo_vista(self, "Compras de insumos y proveedores",
                     "Leche, cuajo, sal, esporas, empaques y gas: cada compra recibida en la planta genera "
                     "ENTRADA_COMPRA en el kardex y recalcula el costo promedio ponderado.")
        barra = ttk.Frame(self)
        barra.pack(fill="x", pady=(0, 6))
        boton(barra, "Importar compras (Excel/CSV)", self.importar, "info").pack(side="left")
        boton(barra, "Ver detalle", self.detalle, "primary-outline").pack(side="left", padx=4)
        ttk.Label(self, text="Órdenes de compra recibidas", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        self.tabla = Tabla(self, [("N.° OC", 70, "center"), ("Fecha", 130, "w"), ("Proveedor", 240, "w"),
                                  ("Doc. proveedor", 120, "w"), ("Tienda", 110, "w"), ("Total", 100, "e"),
                                  ("Origen", 120, "w")], alto=14)
        self.tabla.pack(fill="both", expand=True)
        self.tabla.tree.bind("<Double-1>", lambda _e: self.detalle())
        ttk.Label(self, text="Proveedores", font=("Segoe UI", 11, "bold")).pack(anchor="w", pady=(8, 0))
        self.tprov = Tabla(self, [("RUC", 110, "center"), ("Razón social", 280, "w"), ("Teléfono", 100, "w"),
                                  ("Condiciones", 120, "w"), ("Compras", 70, "center"), ("Monto", 110, "e")], alto=4)
        self.tprov.pack(fill="x")
        self.refrescar()

    def refrescar(self):
        filas = self.conn.execute("""SELECT o.id, o.fecha, p.razon_social, o.documento_prov, t.nombre, o.total,
                                     CASE WHEN o.id_lote IS NULL THEN 'Registro manual' ELSE 'Importación lote ' || o.id_lote END
                                     FROM orden_compra o JOIN proveedor p ON p.id = o.id_proveedor
                                     JOIN tienda t ON t.id = o.id_tienda ORDER BY o.fecha DESC LIMIT 500""").fetchall()
        self.tabla.cargar([(f[0], f[1], f[2], f[3], f[4], soles(f[5]), f[6]) for f in filas])
        prov = self.conn.execute("""SELECT p.ruc, p.razon_social, p.telefono, p.condiciones_pago, COUNT(o.id), SUM(o.total)
                                    FROM proveedor p LEFT JOIN orden_compra o ON o.id_proveedor = p.id GROUP BY p.id""").fetchall()
        self.tprov.cargar([(f[0], f[1], f[2], f[3], f[4], soles(f[5] or 0)) for f in prov])

    def detalle(self):
        f = self.tabla.seleccion()
        if not f:
            return
        d = Dialogo(self, f"Orden de compra {f[0]}", 640, 360)
        t = Tabla(d.cuerpo, [("SKU", 180, "w"), ("Producto", 220, "w"), ("Cantidad", 70, "center"),
                             ("Costo unit.", 80, "e"), ("Subtotal", 90, "e")], alto=10)
        t.pack(fill="both", expand=True)
        filas = self.conn.execute("""SELECT v.sku, p.nombre, d.cantidad, d.costo_unit, d.subtotal FROM oc_detalle d
                                     JOIN variante v ON v.id = d.id_variante JOIN producto p ON p.id = v.id_producto
                                     WHERE d.id_orden_compra = ?""", (f[0],)).fetchall()
        t.cargar([(r[0], r[1], r[2], soles(r[3]), soles(r[4])) for r in filas])

    def importar(self):
        ruta = filedialog.askopenfilename(title="Compras de proveedores", initialdir=config.ENTRADA_DIR,
                                          filetypes=[("Excel o CSV", "*.xlsx *.csv")])
        if not ruta:
            return
        try:
            res = ea.importar_compras(self.conn, ruta, id_usuario=self.app.usuario["id"])
        except Exception as exc:
            error("Importación", str(exc))
            return
        info("Importación de compras", res["mensaje"])
        if res.get("archivo_errores"):
            abrir_archivo(res["archivo_errores"])
        self.refrescar()
