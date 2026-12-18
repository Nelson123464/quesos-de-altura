"""
ui/gestion.py — Clientes (ficha 360°), Comprobantes SUNAT y Comisiones de vendedores.
"""
from __future__ import annotations

import tkinter as tk
import webbrowser
from tkinter import simpledialog, ttk

import pandas as pd
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

import analytics as an
import config
import services as sv
from ui.comun import AZUL, ROJO, Dialogo, Tabla, abrir_archivo, boton, error, info, preguntar, soles, titulo_vista


class VistaClientes(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app, self.conn = app, app.conn
        titulo_vista(self, "Clientes", "Ficha 360°: historial de compras y segmento RFM de cada cliente identificado.")
        barra = ttk.Frame(self)
        barra.pack(fill="x", pady=(0, 6))
        self.filtro = tk.StringVar()
        e = ttk.Entry(barra, textvariable=self.filtro, width=30)
        e.pack(side="left")
        e.bind("<Return>", lambda _e: self.refrescar())
        e.bind("<KeyRelease>", lambda _e: self.refrescar())
        boton(barra, "Buscar", self.refrescar, "secondary").pack(side="left", padx=4)
        boton(barra, "Editar ficha", self.editar, "primary").pack(side="right")
        boton(barra, "Nuevo cliente", lambda: VentanaCliente(self, None), "success").pack(side="right", padx=4)
        self.tabla = Tabla(self, [("Documento", 95, "center"), ("Tipo", 45, "center"), ("Cliente", 250, "w"),
                                  ("Segmento", 150, "w"), ("Ciudad", 85, "w"), ("Canal", 90, "w"),
                                  ("Celular", 90, "center"), ("Compras", 60, "center"), ("Monto", 95, "e"),
                                  ("Última compra", 90, "center"), ("Segmento RFM", 100, "center")], alto=13)
        self.tabla.tree.bind("<Double-1>", lambda _e: self.editar())
        self.tabla.pack(fill="both", expand=True)
        self.tabla.tree.bind("<<TreeviewSelect>>", lambda _e: self.historial())
        self.lbl_acc = ttk.Label(self, foreground=ROJO, font=("Segoe UI", 10, "bold"))
        self.lbl_acc.pack(anchor="w", pady=4)
        self.hist = Tabla(self, [("Fecha", 135, "w"), ("Comprobante", 130, "w"), ("Tienda", 110, "w"),
                                 ("Vendedor", 170, "w"), ("Total", 90, "e"), ("Estado", 80, "center")], alto=7)
        self.hist.pack(fill="x")
        self.refrescar()

    def refrescar(self):
        t = f"%{self.filtro.get().strip()}%"
        df = pd.read_sql("""SELECT c.id, c.nro_doc, c.tipo_doc, c.nombre, c.telefono, c.segmento, c.ciudad, c.canal,
                            COUNT(v.id) n, COALESCE(SUM(v.total), 0) m,
                            MAX(v.fecha) u FROM cliente c LEFT JOIN venta v ON v.id_cliente = c.id AND v.estado='EMITIDA'
                            WHERE c.tipo_doc <> '-' AND (c.nombre LIKE ? OR c.nro_doc LIKE ? OR c.segmento LIKE ?
                                                         OR c.ciudad LIKE ?)
                            GROUP BY c.id ORDER BY m DESC""", self.conn, params=(t.upper(), t, t, t))
        if not hasattr(self, "rfm"):
            self.rfm = an.rfm(self.conn).set_index("id_cliente")
        rfm = self.rfm
        self.ids = df["id"].tolist()
        self.tabla.cargar([(r.nro_doc, r.tipo_doc, r.nombre, r.segmento or "", r.ciudad or "", r.canal or "",
                            r.telefono or "", r.n, soles(r.m or 0), (r.u or "")[:10],
                            rfm["segmento"].get(r.id, "—")) for r in df.itertuples()])

    def editar(self):
        sel = self.tabla.tree.selection()
        if not sel:
            error("Clientes", "Seleccione un cliente de la lista.")
            return
        VentanaCliente(self, self.ids[int(sel[0])])

    def historial(self):
        sel = self.tabla.tree.selection()
        if not sel:
            return
        idc = self.ids[int(sel[0])]
        self.lbl_acc.config(text=f"Acción sugerida: {self.rfm['accion'].get(idc, 'Sin historial suficiente')}")
        filas = self.conn.execute("""SELECT v.fecha, c.serie || '-' || printf('%08d', c.numero), t.nombre, u.nombre,
                                     v.total, v.estado FROM venta v JOIN comprobante c ON c.id_venta = v.id
                                     AND c.tipo <> 'NOTA_CREDITO' JOIN tienda t ON t.id = v.id_tienda
                                     JOIN empleado e ON e.id = v.id_vendedor JOIN usuario u ON u.id = e.id_usuario
                                     WHERE v.id_cliente = ? ORDER BY v.fecha DESC""", (idc,)).fetchall()
        self.hist.cargar([(f[0], f[1], f[2], f[3], soles(f[4]), f[5]) for f in filas])


SEGMENTOS_CLIENTE = ["Consumidor final", "Retail moderno premium", "Restaurantes de autor", "Tiendas de especialidad",
                     "Mercados internacionales"]


class VentanaCliente(Dialogo):
    """Alta o edición de la ficha del cliente (segmentos de la Tabla 4 del proyecto). Lo guardado se autocompleta en el POS."""

    def __init__(self, padre, id_cliente: int | None):
        super().__init__(padre, "Ficha del cliente" if id_cliente else "Nuevo cliente", 460, 470)
        self.padre, self.conn = padre, padre.conn
        c = dict(self.conn.execute("SELECT * FROM cliente WHERE id = ?", (id_cliente,)).fetchone()) if id_cliente else {}
        self.vars = {}
        campos = [("nro_doc", "DNI o RUC"), ("nombre", "Nombre o razón social"), ("telefono", "Celular (WhatsApp)"),
                  ("email", "Correo"), ("ciudad", "Ciudad")]
        for k, t in campos:
            ttk.Label(self.cuerpo, text=t).pack(anchor="w")
            v = tk.StringVar(value=c.get(k) or ("Puno" if k == "ciudad" else ""))
            e = ttk.Entry(self.cuerpo, textvariable=v)
            e.pack(fill="x", pady=(0, 4))
            if k == "nro_doc" and id_cliente:
                e.configure(state="readonly")       # el documento identifica al cliente: no se cambia
            self.vars[k] = v
        ttk.Label(self.cuerpo, text="Segmento").pack(anchor="w")
        self.cb_seg = ttk.Combobox(self.cuerpo, values=SEGMENTOS_CLIENTE, state="readonly")
        self.cb_seg.set(c.get("segmento") or "Consumidor final")
        self.cb_seg.pack(fill="x", pady=(0, 4))
        ttk.Label(self.cuerpo, text="Canal habitual").pack(anchor="w")
        self.cb_canal = ttk.Combobox(self.cuerpo, values=config.CANALES, state="readonly")
        self.cb_canal.set(c.get("canal") or "Venta directa")
        self.cb_canal.pack(fill="x", pady=(0, 8))
        boton(self.cuerpo, "Guardar ficha", self.guardar, "success").pack(fill="x")

    def guardar(self):
        v = {k: x.get().strip() for k, x in self.vars.items()}
        try:
            sv.obtener_o_crear_cliente(self.conn, v["nro_doc"], v["nombre"], v["telefono"], v["email"],
                                       segmento=self.cb_seg.get(), ciudad=v["ciudad"] or None,
                                       canal=self.cb_canal.get())
        except sv.ErrorNegocio as exc:
            error("Cliente", str(exc))
            return
        info("Cliente", "Ficha guardada. El punto de venta la sugerirá al escribir el DNI, RUC o nombre.")
        self.padre.refrescar()
        self.destroy()


class VistaComprobantes(ttk.Frame):
    """Comprobantes con quién cobró, filtros por fecha, cajero, tipo y estado, y reporte PDF/Excel del filtro."""

    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app, self.conn = app, app.conn
        self.propio = app.usuario["rol"] in ("CAJERO", "VENDEDOR")
        titulo_vista(self, "Comprobantes electrónicos (SUNAT simulada)",
                     "Mis comprobantes emitidos" if self.propio else
                     "Boletas, facturas y notas de crédito con el cajero que cobró, base imponible e IGV.")
        ultima = self.conn.execute("SELECT MAX(substr(fecha, 1, 10)) FROM comprobante").fetchone()[0] or ""
        filtros = ttk.Frame(self)
        filtros.pack(fill="x", pady=(0, 4))
        self.v_desde = tk.StringVar(value=ultima[:8] + "01" if ultima else "")
        self.v_hasta = tk.StringVar(value=ultima)
        self.v_texto = tk.StringVar()
        ttk.Label(filtros, text="Desde").pack(side="left")
        ttk.Entry(filtros, textvariable=self.v_desde, width=11).pack(side="left", padx=(2, 6))
        ttk.Label(filtros, text="Hasta").pack(side="left")
        ttk.Entry(filtros, textvariable=self.v_hasta, width=11).pack(side="left", padx=(2, 6))
        self.cajeros = {"Todos": None}
        for r in self.conn.execute("""SELECT id, nombre FROM usuario WHERE id IN (SELECT DISTINCT id_usuario FROM venta)
                                      ORDER BY nombre"""):
            self.cajeros[r["nombre"]] = r["id"]
        ttk.Label(filtros, text="Cajero(a)").pack(side="left")
        self.cb_caj = ttk.Combobox(filtros, values=list(self.cajeros), state="readonly", width=14)
        self.cb_caj.set(app.usuario["nombre"] if self.propio else "Todos")
        if self.propio:
            self.cajeros[app.usuario["nombre"]] = app.usuario["id"]
            self.cb_caj.config(state="disabled")
        self.cb_caj.pack(side="left", padx=(2, 6))
        ttk.Label(filtros, text="Tipo").pack(side="left")
        self.cb_tipo = ttk.Combobox(filtros, values=["TODOS", "BOLETA", "FACTURA", "NOTA_CREDITO"], state="readonly",
                                    width=12)
        self.cb_tipo.set("TODOS")
        self.cb_tipo.pack(side="left", padx=(2, 6))
        ttk.Label(filtros, text="SUNAT").pack(side="left")
        self.cb_estado = ttk.Combobox(filtros, values=["TODOS", "ACEPTADO", "PENDIENTE", "RECHAZADO"], state="readonly",
                                      width=10)
        self.cb_estado.set("TODOS")
        self.cb_estado.pack(side="left", padx=(2, 6))
        ttk.Label(filtros, text="Buscar").pack(side="left")
        e = ttk.Entry(filtros, textvariable=self.v_texto, width=12)
        e.pack(side="left", padx=(2, 6))
        e.bind("<Return>", lambda _e: self.refrescar())
        for cb in (self.cb_caj, self.cb_tipo, self.cb_estado):
            cb.bind("<<ComboboxSelected>>", lambda _e: self.refrescar())
        boton(filtros, "Filtrar", self.refrescar, "secondary").pack(side="left")
        self.lbl_tot = ttk.Label(self, font=("Segoe UI", 10, "bold"))     # total en su línea; botones debajo
        self.lbl_tot.pack(anchor="w", pady=(2, 4))
        barra = ttk.Frame(self)
        barra.pack(fill="x", pady=(0, 6))
        acciones = [("Ver / imprimir / enviar", self.ver, "primary"), ("Reporte PDF y Excel", self.reporte, "info"),
                    ("WhatsApp", self.whatsapp, "success")]
        if not self.propio:
            acciones += [("Anular (nota de crédito)", self.anular, "danger"),
                         ("Reenviar pendientes", self.reenviar, "warning")]
        for i, (txt, cmd, est) in enumerate(acciones):
            boton(barra, txt, cmd, est).pack(side="left", padx=(0 if i == 0 else 6, 0))
        self.tabla = Tabla(self, [("Id", 45, "center"), ("Fecha", 120, "w"), ("Tipo", 95, "w"),
                                  ("Comprobante", 115, "w"), ("Cliente", 210, "w"), ("Cobró (cajero)", 150, "w"),
                                  ("Local", 140, "w"), ("Turno", 55, "center"), ("Total", 85, "e"),
                                  ("SUNAT", 85, "center")], alto=20)
        self.tabla.pack(fill="both", expand=True)
        self.tabla.tree.bind("<Double-1>", lambda _e: self.ver())
        self.refrescar()

    def _filtro(self) -> tuple[str, list]:
        cond, par = ["c.fecha >= ?", "c.fecha < date(?, '+1 day')"], [self.v_desde.get() or "2000-01-01",
                                                                       self.v_hasta.get() or "2999-12-31"]
        u = self.app.usuario["id"] if self.propio else self.cajeros.get(self.cb_caj.get())
        if u:
            cond.append("v.id_usuario = ?")
            par.append(u)
        if self.cb_tipo.get() != "TODOS":
            cond.append("c.tipo = ?")
            par.append(self.cb_tipo.get())
        if self.cb_estado.get() != "TODOS":
            cond.append("c.estado_sunat = ?")
            par.append(self.cb_estado.get())
        if self.v_texto.get().strip():
            cond.append("(c.nombre_receptor LIKE ? OR c.doc_receptor LIKE ? OR "
                        "(c.serie || '-' || printf('%08d', c.numero)) LIKE ?)")
            par += [f"%{self.v_texto.get().strip()}%"] * 3
        return " AND ".join(cond), par

    def refrescar(self):
        where, par = self._filtro()
        filas = self.conn.execute(f"""SELECT c.id, c.fecha, c.tipo, c.serie || '-' || printf('%08d', c.numero),
                                      c.nombre_receptor, u.nombre, t.nombre, v.id_turno, c.total, c.estado_sunat
                                      FROM comprobante c JOIN venta v ON v.id = c.id_venta
                                      JOIN usuario u ON u.id = v.id_usuario JOIN tienda t ON t.id = v.id_tienda
                                      WHERE {where} ORDER BY c.fecha DESC, c.id DESC LIMIT 1000""", par).fetchall()
        self.tabla.cargar([(f[0], f[1][:16], f[2], f[3], f[4], f[5], f[6], f[7] or "—",
                            soles(-f[8] if f[2] == "NOTA_CREDITO" else f[8]), f[9]) for f in filas],
                          etiquetas=lambda f: "critico" if f[9] in ("RECHAZADO",) or f[2] == "NOTA_CREDITO"
                          else ("alerta" if f[9] == "PENDIENTE" else None))
        neto = sum(-f[8] if f[2] == "NOTA_CREDITO" else f[8] for f in filas)
        self.lbl_tot.config(text=f"{len(filas):,} comprobante(s) · neto {soles(neto)}"
                                 + ("  (se muestran los 1,000 más recientes)" if len(filas) == 1000 else ""))

    def reporte(self):
        from ui.compartir import mostrar_reporte
        mostrar_reporte(self, self.app, "ventas", desde=self.v_desde.get(), hasta=self.v_hasta.get(),
                        id_usuario=self.app.usuario["id"] if self.propio else self.cajeros.get(self.cb_caj.get()),
                        texto=self.v_texto.get().strip())

    def _id(self):
        f = self.tabla.seleccion()
        if not f:
            error("Comprobantes", "Seleccione un comprobante.")
        return int(f[0]) if f else None

    def ver(self):
        i = self._id()
        if i:
            from ui.comprobante import VentanaComprobante
            VentanaComprobante(self, self.conn, i)       # vista previa con imprimir, PDF, WhatsApp y correo

    def xml(self):
        i = self._id()
        if i:
            info("XML UBL 2.1 (simplificado)", str(sv.generar_xml_ubl(self.conn, i)))

    def whatsapp(self):
        i = self._id()
        if i:
            webbrowser.open(sv.enlace_whatsapp(self.conn, i))

    def anular(self):
        i = self._id()
        if not i:
            return
        id_venta = self.conn.execute("SELECT id_venta FROM comprobante WHERE id = ?", (i,)).fetchone()[0]
        motivo = simpledialog.askstring("Anulación", "Motivo de la nota de crédito:", parent=self)
        if not motivo or not preguntar("Anulación", "Se emitirá una nota de crédito y se devolverá el stock. ¿Continuar?"):
            return
        try:
            r = sv.anular_venta(self.conn, id_venta, motivo, self.app.usuario["id"])
        except sv.ErrorNegocio as exc:
            error("Anulación", str(exc))
            return
        info("Anulación", f"Nota de crédito {r['nota_credito']} por {soles(r['monto'])}.")
        self.refrescar()

    def reenviar(self):
        n = sv.reenviar_pendientes(self.conn)
        info("SUNAT", f"{n} comprobante(s) aceptado(s) en el reenvío.")
        self.refrescar()


class VistaComisiones(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app, self.conn = app, app.conn
        titulo_vista(self, "Comisiones y ranking de vendedores",
                     "Regla vigente: 3 % sobre ventas netas (sin IGV) + 1 % de bono si se supera la meta mensual.")
        barra = ttk.Frame(self)
        barra.pack(fill="x")
        ttk.Label(barra, text="Periodo").pack(side="left")
        periodos = [r[0] for r in self.conn.execute("SELECT DISTINCT periodo FROM comision_calc ORDER BY periodo DESC")]
        self.cb = ttk.Combobox(barra, values=periodos, state="readonly", width=10)
        self.cb.set(periodos[0] if periodos else "")
        self.cb.pack(side="left", padx=4)
        self.cb.bind("<<ComboboxSelected>>", lambda _e: self.refrescar())
        self.tabla = Tabla(self, [("Puesto", 55, "center"), ("Vendedor", 190, "w"), ("Tienda", 120, "w"),
                                  ("Ventas netas", 110, "e"), ("Meta", 100, "e"), ("Avance", 80, "center"),
                                  ("Comisión 3%", 100, "e"), ("Bono 1%", 90, "e"), ("Total", 100, "e")], alto=7)
        self.tabla.pack(fill="x", pady=6)
        self.fig = Figure(figsize=(9, 3.3), dpi=90)
        self.ax = self.fig.add_subplot(111)
        self.canvas = FigureCanvasTkAgg(self.fig, master=self)
        self.canvas.get_tk_widget().pack(fill="both", expand=True)
        self.refrescar()

    def refrescar(self):
        df = pd.read_sql("""SELECT u.nombre, t.nombre AS tienda, c.ventas_netas, c.meta, c.comision_base, c.bono,
                            c.total_comision FROM comision_calc c JOIN empleado e ON e.id = c.id_empleado
                            JOIN usuario u ON u.id = e.id_usuario JOIN tienda t ON t.id = e.id_tienda
                            WHERE c.periodo = ? ORDER BY c.ventas_netas DESC""", self.conn, params=(self.cb.get(),))
        if self.app.usuario["rol"] in ("VENDEDOR", "CAJERO"):
            df = df[df["nombre"] == self.app.usuario["nombre"]]
        self.tabla.cargar([(i + 1, r.nombre, r.tienda, soles(r.ventas_netas), soles(r.meta),
                            f"{r.ventas_netas / r.meta * 100:.0f}%" if r.meta else "—", soles(r.comision_base),
                            soles(r.bono), soles(r.total_comision)) for i, r in enumerate(df.itertuples())],
                          etiquetas=lambda f: "ok" if f[7] != "S/ 0.00" else None)
        self.ax.clear()
        if len(df):
            y = range(len(df))
            self.ax.barh(list(y), df["ventas_netas"], color="#7A4A22", label="Ventas netas")
            self.ax.scatter(df["meta"], list(y), color="#D9A21B", marker="|", s=900, linewidths=3, label="Meta", zorder=3)
            self.ax.set_yticks(list(y), [n.split()[0] + " " + n.split()[1] for n in df["nombre"]])
            self.ax.invert_yaxis()
            self.ax.set_title(f"Ventas netas vs. meta — {self.cb.get()}", fontsize=10)
            self.ax.legend(loc="lower right", fontsize=8)
            self.ax.spines[["top", "right"]].set_visible(False)
        self.fig.tight_layout()
        self.canvas.draw()
