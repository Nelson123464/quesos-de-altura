"""
ui/pedidos_web.py — Pedidos que llegan desde la página web (sistema de escritorio).

Los clientes piden en la página o en el portal; el pedido queda PENDIENTE en la base. Aquí el gerente, el
encargado o el cajero lo revisan y con un clic:
    * Confirmar → se registra la venta en la planta (stock, kardex, caja, comprobante y comisión) y se abre el
      panel del comprobante para imprimirlo o enviarlo por WhatsApp/correo.
    * Rechazar  → con un motivo que el cliente ve en su cuenta.
También permite arrancar el servidor web y abrir el portal sin escribir comandos.
"""
from __future__ import annotations

import subprocess
import sys
import tkinter as tk
import urllib.request
import webbrowser
from tkinter import simpledialog, ttk

import config
import servicios_web as sw
import services as sv
from ui.comprobante import VentanaComprobante
from ui.comun import AZUL, ROJO, VERDE, Tabla, boton, error, info, preguntar, soles, titulo_vista


def servidor_activo() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{config.WEB['puerto']}/api/salud", timeout=1) as r:
            return r.status == 200
    except OSError:
        return False


class VistaPedidosWeb(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app, self.conn = app, app.conn
        titulo_vista(self, "Pedidos web",
                     "Pedidos hechos en la página web o en el portal de clientes. Al confirmar, se registran como venta "
                     "con su comprobante; el cliente lo ve y lo descarga en su cuenta.")
        barra = ttk.Frame(self)
        barra.pack(fill="x", pady=(0, 6))
        ttk.Label(barra, text="Estado").pack(side="left")
        self.cb = ttk.Combobox(barra, values=["PENDIENTE", "CONFIRMADO", "RECHAZADO", "CANCELADO", "TODOS"],
                               state="readonly", width=12)
        self.cb.set("PENDIENTE")
        self.cb.pack(side="left", padx=4)
        self.cb.bind("<<ComboboxSelected>>", lambda _e: self.refrescar())
        boton(barra, "Actualizar", self.refrescar, "secondary").pack(side="left", padx=4)
        boton(barra, "Rechazar", self.rechazar, "danger").pack(side="right")
        boton(barra, "Confirmar y emitir comprobante", self.confirmar, "success").pack(side="right", padx=4)
        boton(barra, "Ver comprobante", self.ver_comprobante, "primary-outline").pack(side="right")
        srv = ttk.Frame(self)
        srv.pack(fill="x", pady=(0, 6))
        self.lbl_srv = ttk.Label(srv, font=("Helvetica", 9, "bold"))
        self.lbl_srv.pack(side="left")
        boton(srv, "Abrir portal web", self.abrir_portal, "info-outline").pack(side="right")
        self.btn_srv = boton(srv, "Iniciar servidor web", self.iniciar_servidor, "info")
        self.btn_srv.pack(side="right", padx=4)
        self.tabla = Tabla(self, [("N.°", 50, "center"), ("Pedido", 90, "w"), ("Fecha", 120, "w"), ("Cliente", 220, "w"),
                                  ("Documento", 95, "center"), ("Canal", 85, "w"), ("Entrega", 130, "w"),
                                  ("Pago", 100, "w"), ("Total est.", 90, "e"), ("Estado", 95, "center"),
                                  ("Comprobante", 115, "center")], alto=10)
        self.tabla.pack(fill="both", expand=True)
        self.tabla.tree.bind("<<TreeviewSelect>>", lambda _e: self.detalle())
        self.det = Tabla(self, [("SKU", 140, "w"), ("Producto", 260, "w"), ("Cantidad", 80, "center"),
                                ("P. unit.", 90, "e"), ("Importe", 100, "e")], alto=4)
        self.det.pack(fill="x", pady=(6, 0))
        self.lbl = ttk.Label(self, foreground="#7A6F62")
        self.lbl.pack(anchor="w", pady=4)
        self.refrescar()

    def refrescar(self):
        estado = None if self.cb.get() == "TODOS" else self.cb.get()
        self.pedidos = sw.listar_pedidos(self.conn, estado=estado)
        self.tabla.cargar([(p["id"], p["codigo"], p["fecha"][:16], p["cliente"], p["nro_doc"], p["canal"] or "",
                            p["ciudad"] or "", p["forma_pago"], soles(p["total_estimado"]), p["estado"],
                            p["numero_comprobante"] or "—") for p in self.pedidos],
                          etiquetas=lambda f: {"PENDIENTE": "alerta", "CONFIRMADO": "ok"}.get(f[9], "critico"))
        self.det.cargar([])
        n = sum(1 for p in self.pedidos if p["estado"] == "PENDIENTE")
        self.lbl.config(text=f"{len(self.pedidos)} pedido(s) · {n} pendiente(s) por atender")
        activo = servidor_activo()
        self.lbl_srv.config(text=f"● Servidor web {'ACTIVO' if activo else 'APAGADO'} — portal: "
                                 f"http://127.0.0.1:{config.WEB['puerto']}/portal/",
                            foreground=VERDE if activo else ROJO)
        self.btn_srv.configure(state="disabled" if activo else "normal")

    def _pedido(self):
        f = self.tabla.seleccion()
        if not f:
            error("Pedidos web", "Seleccione un pedido de la lista.")
            return None
        return next(p for p in self.pedidos if p["id"] == int(f[0]))

    def detalle(self):
        f = self.tabla.seleccion()
        if not f:
            return
        p = next(x for x in self.pedidos if x["id"] == int(f[0]))
        self.det.cargar([(d["sku"], d["nombre"], d["cantidad"], soles(d["precio_unit"]), soles(d["importe"]))
                         for d in p["detalle"]])
        extra = f" · Dirección: {p['direccion']}" if p["direccion"] else ""
        extra += f" · Comentario: {p['comentario']}" if p["comentario"] else ""
        extra += f" · Motivo: {p['motivo_rechazo']}" if p["motivo_rechazo"] else ""
        self.lbl.config(text=f"{p['codigo']} · {p['tipo_pedido'] or 'Pedido'} · Tel. {p['telefono'] or '—'}{extra}")

    def confirmar(self):
        p = self._pedido()
        if not p:
            return
        if p["estado"] != "PENDIENTE":
            error("Pedidos web", f"El pedido ya está {p['estado'].lower()}.")
            return
        if not preguntar("Confirmar pedido", f"¿Confirmar {p['codigo']} de {p['cliente']} por "
                                             f"{soles(p['total_estimado'])} y emitir su {p['comprobante'].lower()}?"):
            return
        try:
            r = sw.atender_pedido_web(self.conn, p["id"], self.app.usuario["id"], self.app.empleado_id)
        except sv.ErrorNegocio as exc:
            error("Pedidos web", str(exc))
            return
        self.refrescar()
        VentanaComprobante(self, self.conn, r["id_comprobante"], r, p["telefono"] or "")

    def rechazar(self):
        p = self._pedido()
        if not p:
            return
        motivo = simpledialog.askstring("Rechazar pedido", "Motivo (el cliente lo verá en su cuenta):",
                                        initialvalue="Sin stock suficiente para la fecha pedida", parent=self)
        if not motivo:
            return
        try:
            sw.rechazar_pedido_web(self.conn, p["id"], self.app.usuario["id"], motivo)
        except sv.ErrorNegocio as exc:
            error("Pedidos web", str(exc))
            return
        self.refrescar()

    def ver_comprobante(self):
        p = self._pedido()
        if p and p["id_comprobante"]:
            VentanaComprobante(self, self.conn, p["id_comprobante"], None, p["telefono"] or "")
        elif p:
            info("Pedidos web", "Este pedido todavía no tiene comprobante.")

    def iniciar_servidor(self):
        """Arranca servidor_web.py en segundo plano (en Windows, sin ventana de consola)."""
        opciones = {"creationflags": 0x08000000} if sys.platform == "win32" else {}
        subprocess.Popen([sys.executable, str(config.BASE_DIR / "servidor_web.py")], cwd=config.BASE_DIR, **opciones)
        self.after(1500, self.refrescar)

    def abrir_portal(self):
        if not servidor_activo():
            self.iniciar_servidor()
            self.after(1800, lambda: webbrowser.open(f"http://127.0.0.1:{config.WEB['puerto']}/portal/"))
        else:
            webbrowser.open(f"http://127.0.0.1:{config.WEB['puerto']}/portal/")
