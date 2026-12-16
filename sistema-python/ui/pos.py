"""
ui/pos.py — Punto de Venta (POS) y ventana de cobro mixto.

Evolución de PuntoVentaDashboard del prototipo:
    * El producto se elige del catálogo (ya no se escribe a mano) → no se venden productos inexistentes.
    * Presentación (1 kg, 500 g, 250 g) y variedad son combos dependientes con el stock real de la tienda.
    * Vendedor obligatorio, cliente por DNI/RUC, Boleta o Factura, desglose de IGV.
    * "Cobrar" abre la ventana de pago mixto y llama a services.registrar_venta (transacción atómica).
"""
from __future__ import annotations

import tkinter as tk
import webbrowser
from tkinter import ttk

import config
import services as sv
from database import calcular_igv, validar_dni, validar_ruc
from ui.comprobante import VentanaComprobante
from ui.comun import (AZUL, ROJO, VERDE, Dialogo, Tabla, abrir_archivo, boton, error, info,
                      pedir_supervisor, soles, titulo_vista)


class VistaPOS(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app, self.conn = app, app.conn
        self.carrito: list[dict] = []
        self.variantes = []
        self.autorizado = False
        titulo_vista(self, "Punto de Venta", f"{app.tienda_nombre} · {app.usuario['nombre']} · "
                                             f"{getattr(app, 'cargo', app.usuario['rol'].title())}")
        barra_caja = ttk.Frame(self)
        barra_caja.pack(fill="x", pady=(0, 6))
        self.lbl_caja = ttk.Label(barra_caja, font=("Helvetica", 10, "bold"))
        self.lbl_caja.pack(side="left")
        # Abrir la caja desde aquí mismo: no hace falta ir al módulo Caja para empezar a vender
        self.btn_abrir = boton(barra_caja, "Abrir caja ahora", self.abrir_caja, "success")

        cuerpo = ttk.Frame(self)
        cuerpo.pack(fill="both", expand=True)
        cuerpo.columnconfigure(0, weight=4, uniform="pos")
        cuerpo.columnconfigure(1, weight=6, uniform="pos")
        cuerpo.rowconfigure(0, weight=1)

        # ---------------- Panel izquierdo: catálogo ----------------
        izq = ttk.Labelframe(cuerpo, text=" 1. Buscar queso ", padding=8)
        izq.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        fb = ttk.Frame(izq)
        fb.pack(fill="x")
        self.txt_buscar = tk.StringVar()
        e = ttk.Entry(fb, textvariable=self.txt_buscar)
        e.pack(side="left", fill="x", expand=True)
        e.bind("<Return>", lambda _e: self.buscar())
        e.bind("<KeyRelease>", lambda _e: self.buscar())          # filtra mientras se escribe
        boton(fb, "Buscar", self.buscar, "secondary").pack(side="left", padx=4)
        self.tabla_prod = Tabla(izq, [("Código", 62, "center"), ("Producto", 190, "w"), ("Desde", 72, "e"),
                                      ("Stock", 50, "center")], alto=5)
        self.tabla_prod.pack(fill="both", expand=True, pady=6)
        self.tabla_prod.tree.bind("<<TreeviewSelect>>", lambda _e: self.elegir_producto())

        sel = ttk.Labelframe(izq, text=" 2. Presentación, variedad y cantidad ", padding=8)
        sel.pack(fill="x")
        self.lbl_prod = ttk.Label(sel, text="Seleccione un producto", font=("Helvetica", 10, "bold"))
        self.lbl_prod.grid(row=0, column=0, columnspan=6, sticky="w")
        ttk.Label(sel, text="Presentación").grid(row=1, column=0, sticky="w")
        self.cb_presentacion = ttk.Combobox(sel, state="readonly", width=8)
        self.cb_presentacion.grid(row=1, column=1, padx=4, pady=4)
        self.cb_presentacion.bind("<<ComboboxSelected>>", lambda _e: self.actualizar_variedades())
        ttk.Label(sel, text="Variedad").grid(row=1, column=2, sticky="w")
        self.cb_variedad = ttk.Combobox(sel, state="readonly", width=14)
        self.cb_variedad.grid(row=1, column=3, padx=4)
        self.cb_variedad.bind("<<ComboboxSelected>>", lambda _e: self.mostrar_variante())
        ttk.Label(sel, text="Cant.").grid(row=2, column=0, sticky="w")
        self.sp_cant = ttk.Spinbox(sel, from_=1, to=99, width=6)
        self.sp_cant.set(1)
        self.sp_cant.grid(row=2, column=1, padx=4, pady=4)
        ttk.Label(sel, text="Desc. %").grid(row=2, column=2, sticky="w")
        self.sp_desc = ttk.Spinbox(sel, from_=0, to=100, width=6)
        self.sp_desc.set(0)
        self.sp_desc.grid(row=2, column=3, padx=4, sticky="w")
        self.mayorista = tk.BooleanVar(value=False)
        ttk.Checkbutton(sel, text="Mayorista",
                        variable=self.mayorista).grid(row=2, column=4, columnspan=2, sticky="w", padx=6)
        self.mayorista.trace_add("write", lambda *_: self.recalcular_carrito())
        self.lbl_var = ttk.Label(sel, text="", foreground="#7A6F62", wraplength=420)
        self.lbl_var.grid(row=3, column=0, columnspan=4, sticky="w")
        boton(sel, "Agregar al carrito", self.agregar, "success").grid(row=4, column=0, columnspan=4, sticky="we", pady=(6, 0))

        # ---------------- Panel derecho: carrito y comprobante ----------------
        der = ttk.Labelframe(cuerpo, text=" 3. Carrito y comprobante ", padding=8)
        der.grid(row=0, column=1, sticky="nsew")
        # Totales y botón COBRAR se reservan PRIMERO al pie del panel: así siempre se ven completos aunque la
        # pantalla sea baja (1366 × 768); el carrito es el que se achica.
        pie = ttk.Frame(der)
        pie.pack(side="bottom", fill="x")
        tot = ttk.Frame(pie, padding=(0, 4))
        tot.pack(fill="x")
        desglose = ttk.Frame(tot)
        desglose.pack(side="left")
        self.lbl_base = ttk.Label(desglose, text="Op. gravada: S/ 0.00", font=("Helvetica", 9))
        self.lbl_igv = ttk.Label(desglose, text="IGV 18%: S/ 0.00", font=("Helvetica", 9))
        self.lbl_base.pack(anchor="w")
        self.lbl_igv.pack(anchor="w")
        self.lbl_total = ttk.Label(tot, text="TOTAL S/ 0.00", font=("Helvetica", 18, "bold"), foreground=AZUL)
        self.lbl_total.pack(side="right")
        boton(pie, "COBRAR  (F9)", self.cobrar, "primary").pack(fill="x", ipady=6)
        self.tabla_car = Tabla(der, [("SKU", 145, "w"), ("Descripción", 175, "w"), ("Cant.", 42, "center"),
                                     ("P. unit.", 72, "e"), ("Desc.", 62, "e"), ("Importe", 80, "e")], alto=4)
        self.tabla_car.pack(fill="both", expand=True)
        fbtn = ttk.Frame(der)
        fbtn.pack(fill="x", pady=4)
        boton(fbtn, "Quitar ítem", self.quitar, "warning-outline").pack(side="left")
        boton(fbtn, "Vaciar carrito", self.vaciar, "secondary-outline").pack(side="left", padx=4)

        datos = ttk.Frame(der)
        datos.pack(fill="x", pady=4)
        ttk.Label(datos, text="Vendedor *").grid(row=0, column=0, sticky="w")
        self.cb_vend = ttk.Combobox(datos, state="readonly", width=20)
        self.cb_vend.grid(row=0, column=1, sticky="w", padx=4, pady=2)
        self.tipo = tk.StringVar(value="BOLETA")
        fr = ttk.Frame(datos)
        fr.grid(row=0, column=2, sticky="w", padx=(10, 0))
        ttk.Label(fr, text="Comprobante:").pack(side="left")
        ttk.Radiobutton(fr, text="Boleta", value="BOLETA", variable=self.tipo).pack(side="left", padx=4)
        ttk.Radiobutton(fr, text="Factura", value="FACTURA", variable=self.tipo).pack(side="left")
        # ---- Cliente: búsqueda con autocompletado y preselección editable ----
        ttk.Label(datos, text="Buscar cliente", font=("Helvetica", 9, "bold")).grid(row=1, column=0, sticky="w")
        self.txt_bcli = tk.StringVar()
        eb = ttk.Entry(datos, textvariable=self.txt_bcli, width=30)
        eb.grid(row=1, column=1, columnspan=2, sticky="we", padx=4, pady=2)
        eb.bind("<KeyRelease>", self._tecla_busqueda)
        eb.bind("<Down>", lambda _e: self._enfocar_sugerencias())
        eb.bind("<Return>", lambda _e: self.elegir_sugerencia(0))
        self.lst = tk.Listbox(datos, height=5, width=48, activestyle="dotbox", font=("Helvetica", 9))
        self.lst.grid(row=2, column=1, columnspan=2, sticky="we", padx=4)
        self.lst.grid_remove()
        self.lst.bind("<Double-1>", lambda _e: self.elegir_sugerencia())
        self.lst.bind("<Return>", lambda _e: self.elegir_sugerencia())
        self.lst.bind("<Escape>", lambda _e: self.lst.grid_remove())
        self.sugerencias: list[dict] = []
        ttk.Label(datos, text="DNI / RUC").grid(row=3, column=0, sticky="w")
        self.txt_doc = tk.StringVar()
        ed = ttk.Entry(datos, textvariable=self.txt_doc, width=16)
        ed.grid(row=3, column=1, sticky="w", padx=4, pady=2)
        ed.bind("<FocusOut>", lambda _e: self.buscar_cliente())
        ed.bind("<Return>", lambda _e: self.buscar_cliente())
        fc = ttk.Frame(datos)
        fc.grid(row=3, column=2, sticky="w")
        ttk.Label(fc, text="Canal").pack(side="left")
        self.cb_canal = ttk.Combobox(fc, values=config.CANALES, state="readonly", width=12)
        self.cb_canal.set("Venta directa")
        self.cb_canal.pack(side="left", padx=4)
        self.cb_canal.bind("<<ComboboxSelected>>", lambda _e: self.mayorista.set(self.cb_canal.get() == "Mayorista"))
        ttk.Label(datos, text="Nombre / Razón social").grid(row=4, column=0, sticky="w")
        self.txt_nombre = tk.StringVar()
        ttk.Entry(datos, textvariable=self.txt_nombre, width=30).grid(row=4, column=1, columnspan=2, sticky="we", padx=4)
        ttk.Label(datos, text="Celular (WhatsApp)").grid(row=5, column=0, sticky="w")
        self.txt_tel = tk.StringVar()
        ttk.Entry(datos, textvariable=self.txt_tel, width=16).grid(row=5, column=1, sticky="w", padx=4, pady=2)
        fci = ttk.Frame(datos)
        fci.grid(row=5, column=2, sticky="w")
        ttk.Label(fci, text="Ciudad").pack(side="left")
        self.txt_ciudad = tk.StringVar(value="Puno")
        ttk.Entry(fci, textvariable=self.txt_ciudad, width=12).pack(side="left", padx=4)
        fh = ttk.Frame(datos)
        fh.grid(row=6, column=0, columnspan=3, sticky="we", pady=(2, 0))
        self.lbl_cli = ttk.Label(fh, text="Escriba DNI, RUC o nombre: el sistema sugiere clientes guardados.", wraplength=330,
                                 foreground="#7A6F62", font=("Helvetica", 8))
        self.lbl_cli.pack(side="left")
        boton(fh, "Limpiar", self.limpiar_cliente, "secondary-outline").pack(side="right")
        self.btn_repetir = boton(fh, "Repetir pedido", self.repetir_pedido, "info-outline")
        self.btn_repetir.pack(side="right", padx=4)
        self.btn_repetir.configure(state="disabled")
        self.historial: dict = {}

        self.app.bind("<F9>", lambda _e: self.cobrar())
        self.refrescar()

    # ------------------------------------------------------------------
    def refrescar(self):
        t = sv.turno_para_cobrar(self.conn, self.app.id_tienda, self.app.usuario["id"])
        if t:
            resp = sv._nombre_usuario(self.conn, t["id_usuario"])
            abrio = sv._nombre_usuario(self.conn, t["id_abierto_por"])
            propia = "" if t["id_usuario"] == self.app.usuario["id"] else f" (responsable {resp})"
            self.lbl_caja.config(text=f"● Cobra: {self.app.usuario['nombre']}  ·  {sv.nombre_caja(self.conn, t['id_caja'])}"
                                      f"{propia} ABIERTA — turno N.° {t['id']}, abierta por {abrio} a las "
                                      f"{t['fecha_apertura'][11:16]}", foreground=VERDE)
            self.btn_abrir.pack_forget()
        else:
            self.lbl_caja.config(text="● No tiene una caja abierta a su nombre — ábrala aquí o pida al encargado que "
                                      "se la abra (menú Caja / Arqueo)", foreground=ROJO)
            self.btn_abrir.pack(side="left", padx=10)
        # Quien atiende: cajeros, encargados y vendedores del local (y el gerente); por defecto, quien inició sesión
        vend = self.conn.execute("""SELECT e.id, u.nombre, e.cargo FROM empleado e JOIN usuario u ON u.id = e.id_usuario
                                    JOIN rol r ON r.id = u.id_rol
                                    WHERE u.activo = 1 AND r.nombre IN ('VENDEDOR','CAJERO','ENCARGADO','GERENTE')
                                      AND (e.id_tienda = ? OR r.nombre IN ('GERENTE','ENCARGADO'))
                                    ORDER BY r.nombre = 'GERENTE', u.nombre""", (self.app.id_tienda,)).fetchall()
        self.vendedores = {f"{v['nombre']}": v["id"] for v in vend}
        self.cb_vend["values"] = list(self.vendedores)
        if self.app.empleado_id in self.vendedores.values():
            self.cb_vend.set(next(k for k, v in self.vendedores.items() if v == self.app.empleado_id))
        elif self.vendedores and not self.cb_vend.get():
            self.cb_vend.set(next(iter(self.vendedores)))
        self.buscar()

    def abrir_caja(self):
        from tkinter import simpledialog
        monto = simpledialog.askfloat("Abrir caja", "Se abrirá la primera caja libre del local a su nombre.\n"
                                      "Fondo inicial de caja (S/):", initialvalue=200.0, minvalue=0, parent=self)
        if monto is None:
            return
        try:
            sv.abrir_turno(self.conn, self.app.id_tienda, self.app.usuario["id"], float(monto))
        except sv.ErrorNegocio as exc:
            error("Caja", str(exc))
            return
        self.refrescar()

    # ------------------------------------------------ clientes: autocompletado
    def _tecla_busqueda(self, evento):
        if evento.keysym in ("Down", "Return", "Escape"):
            if evento.keysym == "Escape":
                self.lst.grid_remove()
            return
        self.sugerencias = sv.buscar_clientes(self.conn, self.txt_bcli.get())
        self.lst.delete(0, "end")
        for c in self.sugerencias:
            extra = f" · {c['compras']} compras" if c["compras"] else ""
            self.lst.insert("end", f"{c['nro_doc']} — {c['nombre']} · {c['segmento'] or ''} · {c['ciudad'] or ''}{extra}")
        if self.sugerencias:
            self.lst.grid()
        else:
            self.lst.grid_remove()

    def _enfocar_sugerencias(self):
        if self.sugerencias:
            self.lst.focus_set()
            self.lst.selection_clear(0, "end")
            self.lst.selection_set(0)
            self.lst.activate(0)

    def elegir_sugerencia(self, indice: int | None = None):
        if indice is None:
            sel = self.lst.curselection()
            indice = sel[0] if sel else 0
        if not self.sugerencias or indice >= len(self.sugerencias):
            return
        self.cargar_cliente(self.sugerencias[indice])
        self.lst.grid_remove()

    def cargar_cliente(self, c: dict):
        """Preselección: llena los datos guardados y ajusta comprobante y canal. Todo queda editable."""
        self.txt_doc.set(c["nro_doc"])
        self.txt_nombre.set(c["nombre"])
        self.txt_tel.set(c.get("telefono") or "")
        self.txt_ciudad.set(c.get("ciudad") or "Puno")
        self.cb_canal.set(c.get("canal") or "Venta directa")
        self.tipo.set("FACTURA" if c["tipo_doc"] == "RUC" else "BOLETA")
        self.mayorista.set((c.get("canal") or "") == "Mayorista")
        self.txt_bcli.set(c["nombre"])
        self.historial = sv.historial_cliente(self.conn, c["id"])
        h = self.historial
        if h["compras"]:
            self.lbl_cli.config(text=f"Cliente frecuente: {h['compras']} compras · {soles(h['monto'])} · última "
                                     f"{h['ultima'][:10]} ({soles(h['ultima_total'])}) · {c.get('segmento') or ''}",
                                foreground=VERDE)
            self.btn_repetir.configure(state="normal")
        else:
            self.lbl_cli.config(text=f"Cliente registrado sin compras · {c.get('segmento') or ''}", foreground="#7A6F62")
            self.btn_repetir.configure(state="disabled")

    def limpiar_cliente(self):
        for v in (self.txt_bcli, self.txt_doc, self.txt_nombre, self.txt_tel):
            v.set("")
        self.txt_ciudad.set("Puno")
        self.cb_canal.set("Venta directa")
        self.tipo.set("BOLETA")
        self.mayorista.set(False)
        self.historial = {}
        self.btn_repetir.configure(state="disabled")
        self.lst.grid_remove()
        self.lbl_cli.config(text="Escriba DNI, RUC o nombre: el sistema sugiere clientes guardados.",
                            foreground="#7A6F62")

    def repetir_pedido(self):
        """Carga en el carrito el último pedido del cliente (con el stock de este local); luego se puede modificar."""
        pedido = self.historial.get("ultimo_pedido") or []
        if not pedido:
            return
        stock = {v["id"]: v["stock"] for p in sv.buscar_productos(self.conn, "", self.app.id_tienda)
                 for v in sv.variantes_de_producto(self.conn, p["id"], self.app.id_tienda)}
        faltan = []
        for it in pedido:
            disp = stock.get(it["id_variante"], 0) - sum(i["cantidad"] for i in self.carrito
                                                        if i["id_variante"] == it["id_variante"])
            cant = min(it["cantidad"], disp)
            if cant <= 0:
                faltan.append(it["sku"])
                continue
            if cant < it["cantidad"]:
                faltan.append(f"{it['sku']} (solo {cant})")
            self._agregar_item(it["id_variante"], it["sku"], cant, it["precio_unit"], 0.0,
                               f"{it['nombre']} {it['presentacion']}")
        self.pintar_carrito()
        if faltan:
            info("Repetir pedido", "Sin stock suficiente en este local para: " + ", ".join(faltan))

    def _agregar_item(self, id_var, sku, cant, precio, pct, desc_txt):
        bruto = round(precio * cant, 2)
        desc = round(bruto * pct / 100, 2)
        if self.mayorista.get():
            desc = max(desc, sv.descuento_mayorista(self.conn, id_var, cant, precio))
        self.carrito.append({"id_variante": id_var, "sku": sku, "cantidad": cant, "precio": precio, "pct": pct,
                             "descuento": desc, "importe": round(bruto - desc, 2), "desc": desc_txt})

    def recalcular_carrito(self):
        """Al marcar o desmarcar «Precio mayorista», se recalculan los descuentos del carrito."""
        for i in self.carrito:
            bruto = round(i["precio"] * i["cantidad"], 2)
            desc = round(bruto * i.get("pct", 0) / 100, 2)
            if self.mayorista.get():
                desc = max(desc, sv.descuento_mayorista(self.conn, i["id_variante"], i["cantidad"], i["precio"]))
            i["descuento"], i["importe"] = desc, round(bruto - desc, 2)
        self.pintar_carrito()

    def buscar(self):
        filas = sv.buscar_productos(self.conn, self.txt_buscar.get(), self.app.id_tienda)
        self.productos = {str(i): f for i, f in enumerate(filas)}
        self.tabla_prod.cargar([(f["codigo"], f["nombre"], soles(f["precio"]), f["stock"]) for f in filas],
                               etiquetas=lambda r: "critico" if int(r[3]) == 0 else None)

    def elegir_producto(self):
        sel = self.tabla_prod.tree.selection()
        if not sel:
            return
        p = self.productos[sel[0]]
        self.producto = p
        self.variantes = sv.variantes_de_producto(self.conn, p["id"], self.app.id_tienda)
        self.lbl_prod.config(text=f"{p['nombre']} ({p['codigo']})")
        presentaciones = []
        for v in self.variantes:
            if v["presentacion"] not in presentaciones:
                presentaciones.append(v["presentacion"])
        self.cb_presentacion["values"] = presentaciones
        self.cb_presentacion.set(presentaciones[0] if presentaciones else "")
        self.actualizar_variedades()

    def actualizar_variedades(self):
        variedades = [f"{v['variedad']} ({v['stock']})" for v in self.variantes if v["presentacion"] == self.cb_presentacion.get()]
        self.cb_variedad["values"] = variedades
        disponibles = [c for c in variedades if not c.endswith("(0)")]
        self.cb_variedad.set(disponibles[0] if disponibles else (variedades[0] if variedades else ""))
        self.mostrar_variante()

    def variante_actual(self):
        variedad = self.cb_variedad.get().rsplit(" (", 1)[0]
        for v in self.variantes:
            if v["presentacion"] == self.cb_presentacion.get() and v["variedad"] == variedad:
                return v
        return None

    def mostrar_variante(self):
        v = self.variante_actual()
        if v:
            self.lbl_var.config(text=f"SKU {v['sku']} · Precio {soles(v['precio_venta'])} (incluye IGV) · "
                                     f"Stock en tienda: {v['stock']}",
                                foreground=ROJO if v["stock"] == 0 else "#7A6F62")

    def agregar(self):
        v = self.variante_actual()
        if not v:
            error("POS", "Seleccione queso, presentación y variedad.")
            return
        try:
            cant = int(self.sp_cant.get())
            pct = float(self.sp_desc.get() or 0)
        except ValueError:
            error("POS", "Cantidad y descuento deben ser números.")
            return
        en_carrito = sum(i["cantidad"] for i in self.carrito if i["id_variante"] == v["id"])
        if v["stock"] == 0:
            error("Stock", f"{v['sku']} no tiene stock en esta tienda: no se puede vender.")
            return
        if cant <= 0 or cant + en_carrito > v["stock"]:
            error("Stock", f"Stock disponible de {v['sku']}: {v['stock'] - en_carrito} unidades.")
            return
        if not 0 <= pct <= 100:
            error("Descuento", "El descuento debe estar entre 0 y 100 %.")
            return
        if pct / 100 > config.DESCUENTO_MAX_SIN_SUPERVISOR and not self.autorizado:
            if not pedir_supervisor(self, self.conn):
                return
            self.autorizado = True
        # canal mayorista: el descuento lleva el precio de lista al precio mayorista (dentro de _agregar_item)
        self._agregar_item(v["id"], v["sku"], cant, v["precio_venta"], pct,
                           f"{self.producto['nombre']} {v['presentacion']}")
        self.sp_cant.set(1)
        self.sp_desc.set(0)
        self.pintar_carrito()

    def pintar_carrito(self):
        self.tabla_car.cargar([(i["sku"], i["desc"], i["cantidad"], soles(i["precio"]), soles(i["descuento"]),
                                soles(i["importe"])) for i in self.carrito])
        total = round(sum(i["importe"] for i in self.carrito), 2)
        base = round(sum(calcular_igv(i["importe"])[0] for i in self.carrito), 2)
        self.total = total
        self.lbl_base.config(text=f"Op. gravada: {soles(base)}")
        self.lbl_igv.config(text=f"IGV 18%: {soles(total - base)}")
        self.lbl_total.config(text=f"TOTAL {soles(total)}")

    def quitar(self):
        sel = self.tabla_car.tree.selection()
        if sel:
            self.carrito.pop(int(sel[0]))
            self.pintar_carrito()

    def vaciar(self):
        self.carrito.clear()
        self.autorizado = False
        self.pintar_carrito()

    def buscar_cliente(self):
        doc = self.txt_doc.get().strip()
        if not doc:
            return
        c = self.conn.execute("SELECT * FROM cliente WHERE nro_doc = ?", (doc,)).fetchone()
        if c and c["nombre"] != self.txt_nombre.get():
            self.cargar_cliente(dict(c))       # el DNI/RUC escrito a mano también preselecciona al cliente
            return
        if validar_ruc(doc):
            self.tipo.set("FACTURA")
        elif validar_dni(doc):
            self.tipo.set("BOLETA")

    def cobrar(self):
        if not self.carrito:
            error("POS", "El carrito está vacío.")
            return
        if not sv.turno_para_cobrar(self.conn, self.app.id_tienda, self.app.usuario["id"]):
            error("Caja cerrada", "No tiene una caja abierta a su nombre. Ábrala o pida al encargado que se la abra.")
            return
        if self.cb_vend.get() not in self.vendedores:
            error("Vendedor", "Seleccione el vendedor que atendió la venta.")
            return
        doc = self.txt_doc.get().strip()
        if self.tipo.get() == "FACTURA" and not validar_ruc(doc):
            error("Factura", "No se puede emitir factura sin RUC válido (11 dígitos con dígito verificador).")
            return
        if doc and not (validar_dni(doc) or validar_ruc(doc)):
            error("Cliente", "DNI debe tener 8 dígitos; RUC 11 dígitos válidos.")
            return
        if self.tipo.get() == "BOLETA" and self.total > config.LIMITE_BOLETA_SIN_DNI and not validar_dni(doc):
            error("Boleta", "Boleta mayor a S/ 700: ingrese el DNI del cliente.")
            return
        VentanaCobro(self, self.total, self._confirmar)

    def _confirmar(self, pagos: dict) -> dict | None:
        try:
            id_cliente = None
            doc = self.txt_doc.get().strip()
            if doc:
                # crea al cliente nuevo o guarda las correcciones hechas sobre la preselección
                id_cliente = sv.obtener_o_crear_cliente(self.conn, doc, self.txt_nombre.get(), self.txt_tel.get(),
                                                        ciudad=self.txt_ciudad.get().strip() or None,
                                                        canal=self.cb_canal.get())
            res = sv.registrar_venta(
                self.conn, id_tienda=self.app.id_tienda, id_usuario=self.app.usuario["id"],
                id_vendedor=self.vendedores[self.cb_vend.get()],
                items=[{"id_variante": i["id_variante"], "cantidad": i["cantidad"], "descuento": i["descuento"]}
                       for i in self.carrito],
                pagos=pagos, tipo_comprobante=self.tipo.get(), id_cliente=id_cliente,
                autorizado_supervisor=self.autorizado)
        except sv.ErrorNegocio as exc:
            error("Venta no registrada", str(exc))
            return None
        tel = self.txt_tel.get()
        self.vaciar()
        self.limpiar_cliente()
        self.buscar()
        # Panel del comprobante: vista previa + imprimir, PDF, WhatsApp o correo (sin abrir el Bloc de notas)
        VentanaComprobante(self, self.conn, res["id_comprobante"], res, tel)
        return res


class VentanaCobro(Dialogo):
    """Cobro mixto: Efectivo, Yape/Plin, Tarjeta y Transferencia con vuelto en vivo."""

    def __init__(self, pos: VistaPOS, total: float, al_confirmar):
        super().__init__(pos, "Cobrar venta", 460, 430)
        self.total, self.al_confirmar = total, al_confirmar
        ttk.Label(self.cuerpo, text="TOTAL A PAGAR", font=("Helvetica", 10, "bold")).pack(anchor="w")
        ttk.Label(self.cuerpo, text=soles(total), font=("Helvetica", 24, "bold"), foreground=AZUL).pack(anchor="w")
        ttk.Separator(self.cuerpo).pack(fill="x", pady=8)
        ttk.Label(self.cuerpo, text="Forma de pago (puede ser mixta)", font=("Helvetica", 10, "bold")).pack(anchor="w")
        grid = ttk.Frame(self.cuerpo)
        grid.pack(fill="x", pady=4)
        self.vars = {}
        for i, m in enumerate(config.MEDIOS_PAGO):
            ttk.Label(grid, text=config.MEDIOS_PAGO_ETIQUETA[m], width=16).grid(row=i, column=0, sticky="w", pady=3)
            v = tk.StringVar(value=f"{total:.2f}" if m == "EFECTIVO" else "0.00")
            v.trace_add("write", lambda *_: self.recalcular())
            ttk.Entry(grid, textvariable=v, width=14, justify="right").grid(row=i, column=1, padx=6)
            self.vars[m] = v
        self.lbl_estado = ttk.Label(self.cuerpo, font=("Helvetica", 13, "bold"))
        self.lbl_estado.pack(anchor="w", pady=8)
        f = ttk.Frame(self.cuerpo)
        f.pack(fill="x", side="bottom")
        boton(f, "Cancelar", self.destroy, "secondary").pack(side="left")
        self.btn = boton(f, "CONFIRMAR PAGO", self.confirmar, "success")
        self.btn.pack(side="right")
        self.recalcular()

    def pagos(self) -> dict:
        r = {}
        for m, v in self.vars.items():
            try:
                r[m] = round(float(v.get().replace(",", ".") or 0), 2)
            except ValueError:
                r[m] = 0.0
        return r

    def recalcular(self):
        p = self.pagos()
        pagado = round(sum(p.values()), 2)
        no_efectivo = pagado - p["EFECTIVO"]
        if pagado + 0.001 < self.total:
            self.lbl_estado.config(text=f"Falta {soles(self.total - pagado)}", foreground=ROJO)
            self.btn.configure(state="disabled")
        elif no_efectivo - self.total > 0.001:
            self.lbl_estado.config(text="Tarjeta/Yape/transferencia exceden el total", foreground=ROJO)
            self.btn.configure(state="disabled")
        else:
            self.lbl_estado.config(text=f"Vuelto: {soles(pagado - self.total)}", foreground=VERDE)
            self.btn.configure(state="normal")

    def confirmar(self):
        if self.al_confirmar(self.pagos()):
            self.destroy()


class VentanaResultado(Dialogo):
    """Resultado de la venta: comprobante emitido, estado SUNAT y envío por WhatsApp."""

    def __init__(self, pos: VistaPOS, res: dict, telefono: str):
        super().__init__(pos, "Venta registrada", 580, 340)
        self.conn, self.res, self.tel = pos.conn, res, telefono
        ttk.Label(self.cuerpo, text="Venta registrada correctamente", font=("Helvetica", 14, "bold"),
                  foreground=VERDE).pack(anchor="w")
        lineas = [f"Comprobante: {res['comprobante']}", f"Estado SUNAT: {res['estado_sunat']}",
                  f"Op. gravada: {soles(res['subtotal'])}   IGV: {soles(res['igv'])}",
                  f"Total: {soles(res['total'])}", f"Vuelto: {soles(res['vuelto'])}",
                  f"Comisión del vendedor por esta venta: {soles(res['comision_venta'])}"]
        for l in lineas:
            ttk.Label(self.cuerpo, text=l, font=("Helvetica", 11)).pack(anchor="w", pady=1)
        ttk.Label(self.cuerpo, text="Stock, kardex, caja, comprobante y comisión se actualizaron en una sola transacción.",
                  wraplength=420, foreground="#7A6F62").pack(anchor="w", pady=6)
        f = ttk.Frame(self.cuerpo)
        f.pack(fill="x", side="bottom")
        boton(f, "Ver comprobante", self.ver, "primary").pack(side="left")
        boton(f, "XML UBL", self.xml, "secondary").pack(side="left", padx=4)
        boton(f, "Enviar por WhatsApp", self.whatsapp, "success").pack(side="left")
        boton(f, "Cerrar", self.destroy, "light").pack(side="right")

    def ver(self):
        VentanaComprobante(self, self.conn, self.res["id_comprobante"], None, self.tel)

    def xml(self):
        ruta = sv.generar_xml_ubl(self.conn, self.res["id_comprobante"])
        info("XML generado", f"Archivo: {ruta}\n(Simulación didáctica, sin firma digital)")

    def whatsapp(self):
        webbrowser.open(sv.enlace_whatsapp(self.conn, self.res["id_comprobante"], self.tel))
