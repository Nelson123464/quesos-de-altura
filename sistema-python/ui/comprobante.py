"""
ui/comprobante.py — Panel del comprobante: vista previa y formas de entrega.

Al cobrar (o al pulsar «Ver» en Comprobantes) se abre este panel, nunca un archivo de texto:
    * Vista previa      → la boleta o factura A4 con el logo de la empresa, quién atendió y el turno de caja.
    * Imprimir / Abrir  → el PDF del comprobante (impresora predeterminada de Windows).
    * WhatsApp          → abre WhatsApp con el resumen para el celular del cliente.
    * Correo            → envía el PDF ADJUNTO al correo del cliente (cuenta de envío de la empresa) o abre
                          un borrador con el adjunto en el programa de correo.
    * USB               → copia el PDF (y el XML) a una memoria USB y verifica la copia.
El celular y el correo vienen de la ficha del cliente y se pueden corregir antes de enviar.
"""
from __future__ import annotations

import re
import tkinter as tk
import webbrowser
from tkinter import ttk

import config
import services as sv
from ui.comun import VERDE, Dialogo, boton, error, soles
from ui.compartir import PanelEntrega


class VentanaComprobante(Dialogo):
    """Vista previa del comprobante y opciones para imprimir, enviar o copiar."""

    def __init__(self, padre, conn, id_comprobante: int, res: dict | None = None, telefono: str = "", app=None):
        super().__init__(padre, "Comprobante electrónico", 860, 720)
        self.conn, self.id = conn, id_comprobante
        self.app = app or _buscar_app(padre)
        cab, _det = sv.datos_comprobante(conn, id_comprobante)
        self.nombre = f"{cab['serie']}-{cab['numero']:08d}"
        import comprobante_pdf
        self.archivos = comprobante_pdf.guardar(conn, id_comprobante)
        xml = sv.generar_xml_ubl(conn, id_comprobante)

        if res:   # viene de una venta recién registrada: resumen arriba
            ttk.Label(self.cuerpo, text=f"Venta registrada correctamente — {res['comprobante']}",
                      font=("Helvetica", 13, "bold"), foreground=VERDE).pack(anchor="w")
            ttk.Label(self.cuerpo, text=f"Total {soles(res['total'])} · Vuelto {soles(res['vuelto'])} · SUNAT: "
                                        f"{res['estado_sunat']} · Atendió: {cab['cajero']} (turno {cab['turno']})",
                      foreground="#7A6F62").pack(anchor="w", pady=(0, 6))
        else:
            ttk.Label(self.cuerpo, text=f"{self.nombre} · {cab['nombre_receptor']} · {soles(cab['total'])} · "
                                        f"atendió {cab['cajero']} (turno {cab['turno']}) · SUNAT {cab['estado_sunat']}",
                      foreground="#7A6F62").pack(anchor="w", pady=(0, 6))

        cuerpo = ttk.Frame(self.cuerpo)
        cuerpo.pack(fill="both", expand=True)
        # ---- Vista previa del comprobante con logo (desplazable) ----
        from PIL import Image, ImageTk
        marco = ttk.Frame(cuerpo, relief="solid", borderwidth=1)
        marco.pack(side="left", fill="y")
        lienzo = tk.Canvas(marco, width=470, highlightthickness=0, bg="white")
        barra = ttk.Scrollbar(marco, orient="vertical", command=lienzo.yview)
        lienzo.configure(yscrollcommand=barra.set)
        barra.pack(side="right", fill="y")
        lienzo.pack(side="left", fill="y")
        img = Image.open(self.archivos["png"])
        img = img.resize((470, int(img.height * 470 / img.width)), Image.LANCZOS)
        self._foto = ImageTk.PhotoImage(img)        # se guarda la referencia para que Tk no la borre
        lienzo.create_image(0, 0, image=self._foto, anchor="nw")
        lienzo.configure(scrollregion=(0, 0, img.width, img.height))
        lienzo.bind("<MouseWheel>", lambda e: lienzo.yview_scroll(int(-e.delta / 120), "units"))
        # ---- Acciones ----
        acc = ttk.Frame(cuerpo, padding=(14, 0, 0, 0))
        acc.pack(side="left", fill="both", expand=True)
        ttk.Label(acc, text="Entregar el comprobante", font=("Helvetica", 11, "bold")).pack(anchor="w")
        ttk.Label(acc, text="Celular (WhatsApp)", font=("Helvetica", 8)).pack(anchor="w", pady=(6, 0))
        fw = ttk.Frame(acc)
        fw.pack(fill="x")
        self.tel = tk.StringVar(value=telefono or cab["telefono"] or "")
        ttk.Entry(fw, textvariable=self.tel, width=14).pack(side="left", fill="x", expand=True)
        boton(fw, "💬 WhatsApp", self.whatsapp, "success").pack(side="left", padx=(4, 0))
        cuerpo_correo = (f"Estimado(a) {cab['nombre_receptor']}:\n\nAdjuntamos su comprobante electrónico en PDF.\n\n"
                         f"{sv.resumen_comprobante(conn, id_comprobante)}\n\nGracias por su compra.\n"
                         f"Atentamente,\n{cab['cajero']} — {cab['tienda']}")
        if self.app is not None:
            ttk.Separator(acc).pack(fill="x", pady=8)
            PanelEntrega(acc, self.app, [self.archivos["pdf"], xml],
                         f"Comprobante {self.nombre} — {config.EMPRESA['razon_social']}", cuerpo_correo,
                         cab["email"] or "", imprimir_png=self.archivos["png"]).pack(fill="both", expand=True)
        self.lbl = ttk.Label(acc, text="", foreground=VERDE, wraplength=250, font=("Helvetica", 9))
        self.lbl.pack(anchor="w")
        boton(acc, "Cerrar", self.destroy, "light").pack(side="bottom", fill="x")

    def whatsapp(self):
        tel = re.sub(r"\D", "", self.tel.get())
        if tel and len(tel) not in (9, 11):
            error("WhatsApp", "Escriba un celular de 9 dígitos (o con 51 adelante).")
            return
        webbrowser.open(sv.enlace_whatsapp(self.conn, self.id, tel or None))
        self.lbl.config(text="WhatsApp abierto con el resumen: adjunte el PDF si el cliente lo pide y pulse «Enviar».")


def _buscar_app(widget):
    """Sube por los widgets hasta encontrar la vista que conoce la aplicación (atributo app)."""
    w = widget
    while w is not None:
        if hasattr(w, "app") and getattr(w.app, "usuario", None):
            return w.app
        w = getattr(w, "master", None)
    return None
