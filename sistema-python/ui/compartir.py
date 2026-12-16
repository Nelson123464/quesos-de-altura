"""
ui/compartir.py — Entrega de documentos: vista previa, imprimir, enviar por correo y copiar a USB.

    PanelEntrega      Acciones para uno o varios archivos (PDF/Excel): abrir, imprimir, correo, USB y carpeta.
    VentanaDocumento  Vista previa de la primera página del PDF + PanelEntrega (reportes, cierres de caja).
    VentanaCorreo     Configuración de la cuenta de envío (solo gerente) con prueba de envío.
    VentanaReportes   Generador de reportes de gestión con filtros (fechas, cajero, local, turno, periodo).

El correo se envía con adjuntos reales (no mailto). Sin cuenta configurada, se arma un borrador con los
adjuntos que se abre en Outlook o Correo de Windows. La copia a USB verifica cada archivo copiado.
"""
from __future__ import annotations

import os
import platform
import tkinter as tk
from datetime import date
from pathlib import Path
from tkinter import ttk

import config
import envios
import reportes as rp
from ui.comun import AZUL, ROJO, VERDE, Dialogo, abrir_archivo, boton, error, info


def _texto_usuario(app) -> str:
    return f"{app.usuario['nombre']} ({app.usuario['username']})" if app and app.usuario else ""


class PanelEntrega(ttk.Frame):
    """
    Acciones de entrega para archivos ya generados.
    archivos: lista de Path; asunto/cuerpo: texto del correo; correo: destinatario sugerido.
    """

    def __init__(self, padre, app, archivos: list[Path], asunto: str, cuerpo: str, correo: str = "",
                 imprimir_png: Path | None = None):
        super().__init__(padre)
        self.app, self.conn = app, app.conn
        self.archivos, self.asunto, self.cuerpo, self.png = archivos, asunto, cuerpo, imprimir_png
        nombres = ", ".join(a.name for a in archivos)
        ttk.Label(self, text="Archivos", font=("Helvetica", 9, "bold"), foreground="#7A6F62").pack(anchor="w")
        ttk.Label(self, text=nombres, wraplength=260, font=("Helvetica", 9)).pack(anchor="w", pady=(0, 6))
        f = ttk.Frame(self)
        f.pack(fill="x")
        boton(f, "Abrir", self.abrir, "secondary").pack(side="left", expand=True, fill="x", padx=(0, 2))
        boton(f, "Imprimir", self.imprimir, "primary").pack(side="left", expand=True, fill="x", padx=2)
        boton(f, "Carpeta", self.carpeta, "secondary-outline").pack(side="left", expand=True, fill="x", padx=(2, 0))

        # ---- Correo
        ttk.Separator(self).pack(fill="x", pady=8)
        ttk.Label(self, text="✉  Enviar por correo", font=("Helvetica", 10, "bold"), foreground=AZUL).pack(anchor="w")
        self.para = tk.StringVar(value=correo)
        ttk.Label(self, text="Para (separe varios con coma)", font=("Helvetica", 8)).pack(anchor="w")
        ttk.Entry(self, textvariable=self.para).pack(fill="x")
        cfg = envios.leer_config()
        ttk.Label(self, text=(f"Se envía desde {cfg['remitente']}" if cfg else
                              "Sin cuenta de envío: se abrirá un borrador con los adjuntos en su programa de correo."),
                  wraplength=260, font=("Helvetica", 8), foreground="#7A6F62").pack(anchor="w")
        boton(self, "Enviar con adjuntos", self.enviar, "info").pack(fill="x", pady=(4, 0), ipady=2)

        # ---- USB
        ttk.Separator(self).pack(fill="x", pady=8)
        ttk.Label(self, text="💾  Copiar a memoria USB", font=("Helvetica", 10, "bold"), foreground=AZUL).pack(anchor="w")
        fu = ttk.Frame(self)
        fu.pack(fill="x")
        self.cb_usb = ttk.Combobox(fu, state="readonly")
        self.cb_usb.pack(side="left", fill="x", expand=True)
        boton(fu, "↻", self.buscar_usb, "secondary-outline", width=3).pack(side="left", padx=(3, 0))
        boton(self, "Copiar a la USB", self.copiar_usb, "success").pack(fill="x", pady=(4, 0), ipady=2)
        self.lbl = ttk.Label(self, text="", foreground=VERDE, wraplength=260, font=("Helvetica", 9))
        self.lbl.pack(anchor="w", pady=6)
        self.buscar_usb()

    def _aviso(self, texto: str, mal: bool = False):
        self.lbl.config(text=texto, foreground=ROJO if mal else VERDE)

    def abrir(self):
        for a in self.archivos:
            abrir_archivo(a)

    def carpeta(self):
        abrir_archivo(self.archivos[0].parent)

    def imprimir(self):
        if platform.system() != "Windows":
            error("Imprimir", "La impresión directa está disponible en Windows. Abra el archivo e imprímalo.")
            return
        enviados = []
        for a in self.archivos:
            try:
                os.startfile(str(a), "print")        # type: ignore[attr-defined]
                enviados.append(a.name)
            except OSError:
                if self.png and a.suffix.lower() == ".pdf":
                    try:
                        os.startfile(str(self.png), "print")   # type: ignore[attr-defined]
                        enviados.append(self.png.name)
                        continue
                    except OSError:
                        pass
                error("Imprimir", f"No hay un programa que imprima {a.suffix} en esta PC. Use «Abrir» e imprima "
                                  "desde allí.")
        if enviados:
            import bitacora
            bitacora.registrar(self.conn, "Envíos", "IMPRESION", ", ".join(enviados))
            self._aviso("Enviado a la impresora predeterminada.")

    def enviar(self):
        try:
            if envios.correo_configurado():
                destinos = envios.validar_destinatarios(self.para.get())
                self.app.root.config(cursor="watch")
                self.update_idletasks()
                try:
                    envios.enviar_correo(destinos, self.asunto, self.cuerpo, self.archivos, self.conn)
                finally:
                    self.app.root.config(cursor="")
                self._aviso(f"Correo enviado a {', '.join(destinos)} con {len(self.archivos)} adjunto(s).")
            else:
                ruta = envios.crear_borrador(self.para.get(), self.asunto, self.cuerpo, self.archivos, self.conn)
                abrir_archivo(ruta)
                self._aviso("Borrador abierto en su programa de correo con los adjuntos: revise y pulse «Enviar».")
        except envios.ErrorNegocio as exc:
            self._aviso(str(exc), True)

    def buscar_usb(self):
        self.unidades = envios.unidades_extraibles()
        valores = [f"{u['ruta']}  {u['etiqueta']}  ({u['libre_gb']} GB libres)" for u in self.unidades]
        self.cb_usb.config(values=valores or ["No hay memorias USB conectadas"])
        self.cb_usb.current(0)

    def copiar_usb(self):
        if not self.unidades:
            self.buscar_usb()
            if not self.unidades:
                self._aviso("Conecte una memoria USB y pulse ↻.", True)
                return
        destino = self.unidades[self.cb_usb.current()]["ruta"]
        try:
            copias = envios.copiar_a_unidad(self.archivos, destino, self.conn)
        except envios.ErrorNegocio as exc:
            self._aviso(str(exc), True)
            return
        self._aviso(f"Copiado y verificado en {copias[0].parent}. Retire la USB con «Expulsar» de Windows.")


def _vista_previa_pdf(ruta: Path, ancho: int = 520):
    """Primera página del PDF como imagen (pypdfium2). None si no se puede."""
    try:
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(str(ruta))
        pagina = pdf[0]
        escala = ancho / pagina.get_width()
        img = pagina.render(scale=escala).to_pil()
        n = len(pdf)
        pdf.close()
        return img, n
    except Exception:
        return None, 0


class VentanaDocumento(Dialogo):
    """Reporte generado: vista previa a la izquierda y opciones de entrega a la derecha."""

    def __init__(self, padre, app, archivos: list[Path], titulo: str, correo: str = ""):
        horizontal = False
        pdf = next((a for a in archivos if a.suffix.lower() == ".pdf"), None)
        img, paginas = _vista_previa_pdf(pdf) if pdf else (None, 0)
        if img is not None and img.width > img.height:
            horizontal = True
        super().__init__(padre, titulo, 1060 if horizontal else 880, 720)
        cuerpo = ttk.Frame(self.cuerpo)
        cuerpo.pack(fill="both", expand=True)
        marco = ttk.Frame(cuerpo, relief="solid", borderwidth=1)
        marco.pack(side="left", fill="both", expand=True)
        if img is not None:
            from PIL import ImageTk
            ancho = 720 if horizontal else 540
            img = img.resize((ancho, int(img.height * ancho / img.width)))
            lienzo = tk.Canvas(marco, width=ancho, highlightthickness=0, bg="white")
            barra = ttk.Scrollbar(marco, orient="vertical", command=lienzo.yview)
            lienzo.configure(yscrollcommand=barra.set)
            barra.pack(side="right", fill="y")
            lienzo.pack(side="left", fill="both", expand=True)
            self._foto = ImageTk.PhotoImage(img)
            lienzo.create_image(0, 0, image=self._foto, anchor="nw")
            lienzo.configure(scrollregion=(0, 0, img.width, img.height))
            lienzo.bind("<MouseWheel>", lambda e: lienzo.yview_scroll(int(-e.delta / 120), "units"))
            ttk.Label(self.cuerpo, text=f"Vista previa: página 1 de {paginas}. Use «Abrir» para ver el documento "
                                        "completo.", font=("Helvetica", 8), foreground="#7A6F62").pack(anchor="w")
        else:
            ttk.Label(marco, text="\n".join(f"📄 {a.name}" for a in archivos), padding=20,
                      font=("Helvetica", 11)).pack(anchor="nw")
        der = ttk.Frame(cuerpo, padding=(12, 0, 0, 0), width=280)
        der.pack(side="left", fill="y")
        ttk.Label(der, text=titulo, font=("Helvetica", 12, "bold"), foreground=AZUL, wraplength=270).pack(anchor="w")
        cuerpo_correo = (f"Estimados:\n\nAdjuntamos el documento «{titulo}» generado en el Sistema Integral de Ventas "
                         f"de {config.EMPRESA['razon_social']}.\n\nAtentamente,\n{app.usuario['nombre']}\n"
                         f"{getattr(app, 'cargo', '')}")
        PanelEntrega(der, app, archivos, f"{titulo} — {config.EMPRESA['razon_social']}", cuerpo_correo,
                     correo).pack(fill="both", expand=True, pady=(8, 0))
        boton(der, "Cerrar", self.destroy, "light").pack(side="bottom", fill="x")


def mostrar_reporte(padre, app, tipo: str, formatos: tuple[str, ...] = ("pdf", "xlsx"), **p) -> None:
    """Genera el reporte (PDF y Excel) y abre la ventana de entrega."""
    if getattr(app, "solo_lectura", False):
        error("Modo prueba", "La cuenta de prueba solo consulta: no genera reportes ni archivos.")
        return
    app.root.config(cursor="watch")
    app.root.update_idletasks()
    try:
        rutas = []
        for f in formatos:
            nombre, datos = rp.generar(app.conn, tipo, f, p, _texto_usuario(app))
            rutas.append(config.REPORTES_DIR / nombre)
    except rp.sv.ErrorNegocio as exc:
        error("Reporte", str(exc))
        return
    finally:
        app.root.config(cursor="")
    VentanaDocumento(padre, app, rutas, rp.REPORTES[tipo])


class VentanaCorreo(Dialogo):
    """Cuenta de correo desde la que el sistema envía comprobantes y reportes."""

    def __init__(self, padre, app):
        super().__init__(padre, "Correo de envío", 520, 520)
        self.app = app
        cfg = envios.leer_config() or {}
        ttk.Label(self.cuerpo, text="Cuenta desde la que se envían comprobantes y reportes",
                  font=("Helvetica", 12, "bold"), foreground=AZUL).pack(anchor="w")
        ttk.Label(self.cuerpo, text="Gmail: active la verificación en 2 pasos y cree una «contraseña de aplicación» "
                                    "(Cuenta de Google → Seguridad). Escriba esa clave de 16 letras, no su contraseña "
                                    "normal. La clave se guarda cifrada solo en esta computadora.",
                  wraplength=480, foreground="#7A6F62", font=("Helvetica", 9)).pack(anchor="w", pady=(2, 8))
        self.v = {k: tk.StringVar(value=str(cfg.get(k, ""))) for k in ("usuario", "servidor", "puerto", "nombre")}
        self.v["seguridad"] = tk.StringVar(value=cfg.get("seguridad", "SSL"))
        self.v["clave"] = tk.StringVar()
        if not cfg:
            self.v["nombre"].set(config.EMPRESA["razon_social"])
        g = ttk.Frame(self.cuerpo)
        g.pack(fill="x")
        filas = [("Correo de la cuenta", "usuario", {}), ("Contraseña de aplicación", "clave", {"show": "•"}),
                 ("Nombre que verá el cliente", "nombre", {}), ("Servidor SMTP", "servidor", {}),
                 ("Puerto", "puerto", {})]
        for i, (t, k, kw) in enumerate(filas):
            ttk.Label(g, text=t).grid(row=i, column=0, sticky="w", pady=3)
            e = ttk.Entry(g, textvariable=self.v[k], width=34, **kw)
            e.grid(row=i, column=1, sticky="we", pady=3)
            if k == "usuario":
                e.bind("<FocusOut>", lambda _e: self.sugerir())
        ttk.Label(g, text="Seguridad").grid(row=len(filas), column=0, sticky="w")
        ttk.Combobox(g, textvariable=self.v["seguridad"], values=["SSL", "STARTTLS", "NINGUNA"], state="readonly",
                     width=12).grid(row=len(filas), column=1, sticky="w")
        if cfg:
            ttk.Label(self.cuerpo, text="Deje la contraseña en blanco para conservar la guardada.",
                      font=("Helvetica", 8), foreground="#7A6F62").pack(anchor="w", pady=(4, 0))
        f = ttk.Frame(self.cuerpo)
        f.pack(fill="x", pady=10)
        boton(f, "Guardar", self.guardar, "success").pack(side="left", expand=True, fill="x", padx=(0, 3))
        boton(f, "Guardar y enviar prueba", self.probar, "info").pack(side="left", expand=True, fill="x", padx=3)
        boton(f, "Quitar cuenta", self.quitar, "danger-outline").pack(side="left", padx=(3, 0))
        self.lbl = ttk.Label(self.cuerpo, text="", wraplength=480)
        self.lbl.pack(anchor="w")

    def sugerir(self):
        if "@" in self.v["usuario"].get() and not self.v["servidor"].get():
            s, p, seg = envios.sugerir_servidor(self.v["usuario"].get())
            self.v["servidor"].set(s)
            self.v["puerto"].set(str(p))
            self.v["seguridad"].set(seg)

    def guardar(self) -> bool:
        self.sugerir()
        try:
            envios.guardar_config(self.v["servidor"].get(), int(self.v["puerto"].get() or 0), self.v["seguridad"].get(),
                                  self.v["usuario"].get(), self.v["clave"].get(), self.v["usuario"].get(),
                                  self.v["nombre"].get(), self.app.conn)
        except (envios.ErrorNegocio, ValueError) as exc:
            self.lbl.config(text=str(exc), foreground=ROJO)
            return False
        self.lbl.config(text="Cuenta guardada.", foreground=VERDE)
        return True

    def probar(self):
        if not self.guardar():
            return
        self.config(cursor="watch")
        self.update_idletasks()
        try:
            envios.enviar_correo(self.v["usuario"].get(), "Prueba de envío — Sistema Quesos de Altura",
                                 "Este es un correo de prueba: la cuenta de envío del sistema funciona.", [],
                                 self.app.conn)
            self.lbl.config(text=f"Correo de prueba enviado a {self.v['usuario'].get()}.", foreground=VERDE)
        except envios.ErrorNegocio as exc:
            self.lbl.config(text=str(exc), foreground=ROJO)
        finally:
            self.config(cursor="")

    def quitar(self):
        envios.borrar_config()
        self.lbl.config(text="Cuenta quitada: los envíos se harán como borrador en su programa de correo.",
                        foreground=AZUL)


class VentanaReportes(Dialogo):
    """Elegir un reporte, sus filtros y generarlo en PDF y Excel."""

    def __init__(self, padre, app, tipo: str | None = None):
        super().__init__(padre, "Reportes de gestión", 560, 470)
        self.app, self.conn = app, app.conn
        rol = app.usuario["rol"]
        self.propio = rol in ("CAJERO", "VENDEDOR")
        self.tipos = {k: v for k, v in rp.REPORTES.items() if rol in rp.ROLES_REPORTE[k]}
        ttk.Label(self.cuerpo, text="Reportes de gestión", font=("Helvetica", 14, "bold"), foreground=AZUL).pack(anchor="w")
        if self.propio:
            ttk.Label(self.cuerpo, text="Como cajero(a), los reportes muestran solo sus ventas y turnos.",
                      foreground="#7A6F62").pack(anchor="w")
        g = ttk.Frame(self.cuerpo)
        g.pack(fill="x", pady=8)
        g.columnconfigure(1, weight=1)
        ttk.Label(g, text="Reporte").grid(row=0, column=0, sticky="w", pady=3)
        self.cb_tipo = ttk.Combobox(g, values=list(self.tipos.values()), state="readonly")
        self.cb_tipo.grid(row=0, column=1, sticky="we")
        self.cb_tipo.bind("<<ComboboxSelected>>", lambda _e: self.ajustar())
        hoy = date.today()
        ultima = self.conn.execute("SELECT MAX(substr(fecha, 1, 10)) FROM venta").fetchone()[0] or hoy.isoformat()
        self.v = {"desde": tk.StringVar(value=ultima[:8] + "01"), "hasta": tk.StringVar(value=ultima),
                  "periodo": tk.StringVar(value=ultima[:7]), "texto": tk.StringVar()}
        self.filas = {}

        def fila(clave, texto, widget):
            r = len(self.filas) + 1
            l = ttk.Label(g, text=texto)
            l.grid(row=r, column=0, sticky="w", pady=3)
            widget.grid(row=r, column=1, sticky="we")
            self.filas[clave] = (l, widget)

        fila("desde", "Desde (AAAA-MM-DD)", ttk.Entry(g, textvariable=self.v["desde"]))
        fila("hasta", "Hasta (AAAA-MM-DD)", ttk.Entry(g, textvariable=self.v["hasta"]))
        self.cajeros = {"Todos": None}
        for r in self.conn.execute("""SELECT u.id, u.nombre, u.username FROM usuario u WHERE u.solo_lectura = 0
                                      AND u.id IN (SELECT DISTINCT id_usuario FROM venta
                                                   UNION SELECT id_usuario FROM turno_caja) ORDER BY u.nombre"""):
            self.cajeros[f"{r['nombre']} ({r['username']})"] = r["id"]
        self.cb_caj = ttk.Combobox(g, values=list(self.cajeros), state="readonly")
        self.cb_caj.set("Todos")
        fila("cajero", "Cajero(a)", self.cb_caj)
        self.locales = {"Todos": None} | {r["nombre"]: r["id"] for r in self.conn.execute("SELECT id, nombre FROM tienda")}
        self.cb_local = ttk.Combobox(g, values=list(self.locales), state="readonly")
        self.cb_local.set("Todos")
        fila("local", "Local", self.cb_local)
        self.turnos = {}
        self.cb_turno = ttk.Combobox(g, state="readonly")
        fila("turno", "Turno de caja", self.cb_turno)
        fila("periodo", "Mes (AAAA-MM)", ttk.Entry(g, textvariable=self.v["periodo"]))
        self.cb_mod = ttk.Combobox(g, values=["Todos"] + __import__("bitacora").modulos(self.conn), state="readonly")
        self.cb_mod.set("Todos")
        fila("modulo", "Módulo", self.cb_mod)
        fila("texto", "Buscar texto", ttk.Entry(g, textvariable=self.v["texto"]))
        if self.propio:
            self.cb_caj.set(next((k for k, v in self.cajeros.items() if v == app.usuario["id"]), "Todos"))
            self.cb_caj.config(state="disabled")
        f = ttk.Frame(self.cuerpo)
        f.pack(fill="x", pady=8)
        boton(f, "Generar PDF y Excel", self.generar, "primary").pack(side="left", expand=True, fill="x", ipady=4)
        self.cb_tipo.set(self.tipos.get(tipo or "", next(iter(self.tipos.values()))))
        self.ajustar()

    def _clave(self) -> str:
        return next(k for k, v in self.tipos.items() if v == self.cb_tipo.get())

    def ajustar(self):
        visibles = {"turno": ("turno",), "cajeros": ("desde", "hasta", "local"),
                    "movimientos": ("desde", "hasta", "cajero", "local"),
                    "ventas": ("desde", "hasta", "cajero", "local", "texto"), "cierre": ("periodo",),
                    "inventario": ("local",), "bitacora": ("desde", "hasta", "cajero", "modulo", "texto")}[self._clave()]
        for k, (l, w) in self.filas.items():
            if k in visibles:
                l.grid()
                w.grid()
            else:
                l.grid_remove()
                w.grid_remove()
        if self._clave() == "bitacora":
            self.filas["cajero"][0].config(text="Persona")
        else:
            self.filas["cajero"][0].config(text="Cajero(a)")
        if self._clave() == "turno":
            u = self.app.usuario["id"] if self.propio else None
            filas = rp.turnos(self.conn, "2000-01-01", date.today().isoformat(), u, None, 200)
            self.turnos = {f"N.° {t['id']} · {t['caja']} · {t['fecha_apertura'][:16]} · {t['cajero']} · {t['estado']}":
                           t["id"] for t in filas}
            self.cb_turno.config(values=list(self.turnos))
            if self.turnos:
                self.cb_turno.current(0)

    def generar(self):
        tipo = self._clave()
        p = {"desde": self.v["desde"].get(), "hasta": self.v["hasta"].get(), "periodo": self.v["periodo"].get(),
             "texto": self.v["texto"].get(), "id_usuario": self.cajeros.get(self.cb_caj.get()),
             "id_tienda": self.locales.get(self.cb_local.get()),
             "modulo": None if self.cb_mod.get() == "Todos" else self.cb_mod.get(),
             "id_turno": self.turnos.get(self.cb_turno.get())}
        if self.propio:
            p["id_usuario"] = self.app.usuario["id"]
        mostrar_reporte(self, self.app, tipo, **p)
