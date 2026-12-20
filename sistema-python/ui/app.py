"""
ui/app.py — Ventana principal: inicio de sesión, menú lateral por rol y navegación entre módulos.

Estructura de navegación (documento de especificación):
    * Menú lateral fijo, siempre visible, adaptado al rol del usuario.
    * Encabezado con empresa, tienda, usuario y rol.
    * Área de contenido que cambia según el módulo elegido.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import ttkbootstrap as tb

import bitacora
import config
import database as db
import services as sv
from ui.automatizacion import VistaAutomatizacion, VistaReportes
from ui.bitacora_vista import VistaBitacora
from ui.caja import VistaCaja
from ui import tema
from ui.comun import boton, error
from ui.dashboard import VistaDashboard
from ui.gerente import VistaGerente
from ui.gestion import VistaClientes, VistaComisiones, VistaComprobantes
from ui.inventario import VistaCompras, VistaInventario
from ui.pedidos_web import VistaPedidosWeb
from ui.personal import VistaPersonal
from ui.pos import VistaPOS


def VistaPredictiva(master, app):
    """La analítica usa scikit-learn (~1.2 s en cargarse): se importa solo al abrir esa pantalla."""
    from ui.predictiva import VistaPredictiva as Vista
    return Vista(master, app)


VISTAS = {
    "Gestión": VistaGerente, "Dashboard": VistaDashboard, "POS": VistaPOS, "Pedidos web": VistaPedidosWeb, "Inventario": VistaInventario, "Compras": VistaCompras,
    "Clientes": VistaClientes, "Caja": VistaCaja, "Comprobantes": VistaComprobantes,
    "Comisiones": VistaComisiones, "Personal": VistaPersonal, "Automatización Excel": VistaAutomatizacion, "Reportes": VistaReportes,
    "Bitácora": VistaBitacora, "Analítica": VistaPredictiva,
}
ETIQUETAS_MENU = {
    "Gestión": "Gestión del gerente", "Dashboard": "Dashboard", "POS": "Punto de venta", "Pedidos web": "Pedidos web", "Inventario": "Inventario / Producción", "Compras": "Compras de insumos",
    "Clientes": "Clientes", "Caja": "Caja / Arqueo", "Comprobantes": "Comprobantes SUNAT",
    "Comisiones": "Comisiones", "Personal": "Personal y accesos", "Automatización Excel": "Automatización Excel", "Reportes": "Reportes",
    "Bitácora": "Bitácora de actividades", "Analítica": "Analítica predictiva (ML)",
}


def crear_ventana() -> tb.Window:
    try:
        root = tb.Window(themename="cosmo")
    except Exception:
        root = tb.Window()
    tema.registrar_tema(root.style)          # colores de la marca (logo): café, dorado y crema
    tema.icono_ventana(root)
    return root


class AppQuesosAltura:
    """Controlador de la aplicación de escritorio."""

    def __init__(self, root: tb.Window, conn=None):
        self.root = root
        self.conn = conn or db.inicializar()
        self.root.title(f"{config.EMPRESA['razon_social']} — Sistema Integral de Ventas")
        # La ventana se ajusta a la pantalla (en laptops de 1366×768 una ventana de 800 px de alto cortaba los botones
        # de abajo) y se abre maximizada.
        ancho, alto = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.root.geometry(f"{min(1366, ancho)}x{min(800, alto - 80)}+0+0")
        self.root.minsize(min(1100, ancho), min(620, alto - 80))
        try:
            self.root.state("zoomed")
        except tk.TclError:
            pass
        self.root.bind("<F11>", lambda _e: self.root.attributes("-fullscreen",
                                                                not self.root.attributes("-fullscreen")))
        self.root.bind("<Escape>", lambda _e: self.root.attributes("-fullscreen", False))
        self.root.protocol("WM_DELETE_WINDOW", self.salir)
        self.usuario = None
        self.vista_actual = None
        self.mostrar_login()

    # Atajos para que las vistas usen self.app.bind / self.app.config
    def bind(self, *a, **k):
        return self.root.bind(*a, **k)

    def config(self, **k):
        return self.root.config(**k)

    # ------------------------------------------------------------------ login
    def mostrar_login(self):
        for w in self.root.winfo_children():
            w.destroy()
        fondo = tk.Frame(self.root, bg=tema.CAFE_OSCURO)
        fondo.pack(fill="both", expand=True)
        tk.Frame(fondo, bg=tema.DORADO, height=4).pack(fill="x", side="top")
        tk.Label(fondo, text="Sabor natural del altiplano  ·  Puno, Perú", bg=tema.CAFE_OSCURO, fg=tema.DORADO_CLARO,
                 font=("Segoe UI", 9, "italic")).pack(side="bottom", pady=10)
        caja = ttk.Frame(fondo, padding=(34, 20))
        caja.place(relx=0.5, rely=0.5, anchor="center")
        logo = tema.imagen_logo(150)
        if logo:
            ttk.Label(caja, image=logo).pack()
        else:
            ttk.Label(caja, text="QUESOS DE ALTURA", font=("Segoe UI", 24, "bold"), foreground=tema.CORTEZA).pack()
        ttk.Label(caja, text="Sistema Integral de Ventas", font=("Segoe UI", 13, "bold"),
                  foreground=tema.TINTA).pack(pady=(4, 0))
        ttk.Label(caja, text=f"{config.EMPRESA['razon_social']} · RUC {config.EMPRESA['ruc']}",
                  font=("Segoe UI", 9), foreground=tema.GRIS_PIEDRA).pack(pady=(2, 0))
        ttk.Label(caja, text=config.EMPRESA["direccion"], font=("Segoe UI", 9), foreground=tema.GRIS_PIEDRA).pack(pady=(0, 12))
        self.v_user, self.v_clave = tk.StringVar(), tk.StringVar()
        ttk.Label(caja, text="Usuario").pack(anchor="w")
        e = ttk.Entry(caja, textvariable=self.v_user, width=32)
        e.pack(fill="x")
        ttk.Label(caja, text="Clave o código de acceso").pack(anchor="w", pady=(8, 0))
        c = ttk.Entry(caja, textvariable=self.v_clave, show="•", width=32)
        c.pack(fill="x")
        ttk.Label(caja, text="Local (gerencia y administración)").pack(anchor="w", pady=(8, 0))
        self.tiendas = {r["nombre"]: r["id"] for r in self.conn.execute("SELECT id, nombre FROM tienda ORDER BY id")}
        self.cb_tienda = ttk.Combobox(caja, values=list(self.tiendas), state="readonly")
        self.cb_tienda.set(next(iter(self.tiendas)))
        self.cb_tienda.pack(fill="x")
        boton(caja, "INGRESAR", self.ingresar, "primary").pack(fill="x", pady=14, ipady=4)
        ttk.Label(caja, text="Encargados y cajeros: ingrese con su usuario y el código de acceso que le entregó "
                             "el gerente.", font=("Segoe UI", 8), foreground=tema.GRIS_PIEDRA, wraplength=300).pack()
        db.modo_solo_lectura(self.conn, False)
        c.bind("<Return>", lambda _e: self.ingresar())
        e.focus_set()

    def ingresar(self, usuario: str | None = None, clave: str | None = None, tienda: str | None = None):
        u = sv.autenticar(self.conn, usuario or self.v_user.get(), clave or self.v_clave.get())
        if not u:
            bitacora.registrar(self.conn, "Sesión", "LOGIN_FALLIDO",
                               f"Usuario «{(usuario or self.v_user.get()).strip()[:40]}» en el escritorio")
            error("Inicio de sesión", "Usuario o clave incorrectos.")
            return False
        self.usuario = u
        self.solo_lectura = bool(u["solo_lectura"])
        db.modo_solo_lectura(self.conn, self.solo_lectura)   # la cuenta de prueba no puede escribir nada
        self.permisos = config.PERMISOS_PRUEBA if self.solo_lectura else config.PERMISOS[u["rol"]]
        if u["id_tienda"] and u["rol"] not in ("GERENTE", "ADMINISTRADOR", "CONTADOR"):
            self.id_tienda = u["id_tienda"]
        else:
            nombre = tienda or self.cb_tienda.get()
            self.id_tienda = self.tiendas.get(nombre, u["id_tienda"] or 1)
        self.tienda_nombre = self.conn.execute("SELECT nombre FROM tienda WHERE id = ?", (self.id_tienda,)).fetchone()[0]
        emp = self.conn.execute("SELECT id, cargo FROM empleado WHERE id_usuario = ?", (u["id"],)).fetchone()
        self.empleado_id = emp["id"] if emp else None
        self.cargo = ("Cuenta de prueba (solo lectura)" if self.solo_lectura
                      else (emp["cargo"] if emp else u["rol"].title()))
        # Desde aquí cada operación queda a nombre de esta persona (bitácora, ventas, caja)
        bitacora.fijar_sesion(self.conn, u, self.id_tienda, "ESCRITORIO")
        bitacora.registrar(self.conn, "Sesión", "INICIO_SESION", f"Escritorio · {self.tienda_nombre}")
        self.construir_principal()
        inicio = next((m for m in ("Gestión", "Dashboard", "POS") if m in self.permisos), self.permisos[0])
        self.navegar(inicio)
        return True

    # ------------------------------------------------------------- principal
    def construir_principal(self):
        for w in self.root.winfo_children():
            w.destroy()
        # Cabecera con el logo de la empresa sobre fondo crema y un filete dorado
        cab = tk.Frame(self.root, bg=tema.CREMA)
        cab.pack(fill="x")
        logo = tema.imagen_logo(50)
        if logo:
            tk.Label(cab, image=logo, bg=tema.CREMA).pack(side="left", padx=(12, 8), pady=4)
        textos = tk.Frame(cab, bg=tema.CREMA)
        textos.pack(side="left")
        tk.Label(textos, text="QUESOS DE ALTURA", bg=tema.CREMA, fg=tema.CORTEZA,
                 font=("Georgia", 17, "bold")).pack(anchor="w")
        tk.Label(textos, text=f"{config.EMPRESA['razon_social']} · RUC {config.EMPRESA['ruc']} · Sabor natural del altiplano",
                 bg=tema.CREMA, fg=tema.GRIS_PIEDRA, font=("Segoe UI", 9)).pack(anchor="w")
        tk.Label(cab, text=f"{self.tienda_nombre}   ", bg=tema.CREMA, fg=tema.CAFE,
                 font=("Segoe UI", 10, "bold")).pack(side="right")
        tk.Frame(self.root, bg=tema.DORADO, height=3).pack(fill="x")
        # Franja de identificación: nombre y cargo de quien inició sesión (en el gerente, «Panel del gerente»)
        panel = "Panel del gerente" if self.usuario["rol"] == "GERENTE" else f"Panel de {self.usuario['rol'].lower()}"
        tk.Label(self.root, text=f"  {panel}  ·  {self.usuario['nombre']}  ·  {self.cargo}", bg=tema.CAFE,
                 fg=tema.DORADO_CLARO, font=("Segoe UI", 9, "bold"), anchor="w").pack(fill="x")
        if self.solo_lectura:
            tk.Label(self.root, text="  MODO PRUEBA — solo lectura: puede consultar todo, pero no registrar, modificar "
                                     "ni generar reportes. Ingrese con la clave real del gerente para operar.",
                     bg="#FEF3C7", fg="#92400E", font=("Segoe UI", 9, "bold"), anchor="w").pack(fill="x")
        # La barra de estado se empaqueta ANTES que el cuerpo: así nunca queda cortada al pie de la ventana
        self.barra_estado = tk.Label(self.root, text="", anchor="w", font=("Segoe UI", 9), bg=tema.CREMA,
                                     fg=tema.GRIS_PIEDRA, padx=6, pady=2)
        self.barra_estado.pack(fill="x", side="bottom")
        cuerpo = ttk.Frame(self.root)
        cuerpo.pack(fill="both", expand=True)
        menu = tk.Frame(cuerpo, bg=tema.CAFE_OSCURO, width=215)
        menu.pack(side="left", fill="y")
        menu.pack_propagate(False)
        tk.Label(menu, text="MENÚ", bg=tema.CAFE_OSCURO, fg=tema.DORADO, font=("Segoe UI", 9, "bold")).pack(
            anchor="w", padx=16, pady=(8, 2))
        # 15 módulos del gerente deben caber con «Cerrar sesión» en una laptop de 1366×768
        alto_item = 4 if len(self.permisos) > 12 else 7
        # «Cerrar sesión» se empaqueta primero: así nunca queda fuera de la pantalla
        tk.Button(menu, text="  Cerrar sesión", anchor="w", relief="flat", bd=0, bg=tema.CAFE_OSCURO,
                  fg=tema.DORADO_CLARO, activebackground=tema.TERRACOTA, activeforeground="white",
                  font=("Segoe UI", 10), padx=10, pady=8, cursor="hand2",
                  command=self.cerrar_sesion).pack(side="bottom", fill="x", pady=(2, 6))
        tk.Frame(menu, bg=tema.CAFE, height=1).pack(side="bottom", fill="x", padx=12)
        self.botones = {}
        for clave in self.permisos:
            b = tk.Button(menu, text="  " + ETIQUETAS_MENU[clave], anchor="w", relief="flat", bd=0,
                          bg=tema.CAFE_OSCURO, fg="#F3EAD7", activebackground=tema.DORADO,
                          activeforeground=tema.TINTA, font=("Segoe UI", 10), padx=10, pady=alto_item, cursor="hand2",
                          command=lambda k=clave: self.navegar(k))
            b.pack(fill="x")
            b.bind("<Enter>", lambda _e, k=clave: self._resaltar(k, True))
            b.bind("<Leave>", lambda _e, k=clave: self._resaltar(k, False))
            self.botones[clave] = b
        self.contenido = ttk.Frame(cuerpo)
        self.contenido.pack(side="left", fill="both", expand=True)

    def _resaltar(self, clave: str, encima: bool):
        """Efecto al pasar el mouse por el menú (el módulo activo queda siempre en dorado)."""
        if clave == getattr(self, "modulo_actual", None):
            return
        self.botones[clave].configure(bg=tema.CAFE if encima else tema.CAFE_OSCURO)

    def navegar(self, clave: str):
        if clave not in self.permisos:
            return
        self.modulo_actual = clave
        for k, b in self.botones.items():
            activo = k == clave
            b.configure(bg=tema.DORADO if activo else tema.CAFE_OSCURO, fg=tema.TINTA if activo else "#F3EAD7",
                        font=("Segoe UI", 10, "bold" if activo else "normal"))
        if self.vista_actual is not None:
            self.vista_actual.destroy()
        self.root.config(cursor="watch")
        self.root.update_idletasks()
        try:
            self.vista_actual = VISTAS[clave](self.contenido, self)
            self.vista_actual.pack(fill="both", expand=True)
        finally:
            self.root.config(cursor="")
        # barra de estado en una sola consulta (antes 3 en cada cambio de pantalla)
        n_abiertas, id_turno, caja = self.conn.execute("""
            SELECT (SELECT COUNT(*) FROM turno_caja WHERE id_tienda = ? AND estado = 'ABIERTO'),
                   (SELECT t.id FROM turno_caja t WHERE t.id_tienda = ? AND t.id_usuario = ? AND t.estado = 'ABIERTO'
                     ORDER BY t.id LIMIT 1),
                   (SELECT COALESCE(c.nombre, 'Caja') FROM turno_caja t LEFT JOIN caja c ON c.id = t.id_caja
                     WHERE t.id_tienda = ? AND t.id_usuario = ? AND t.estado = 'ABIERTO' ORDER BY t.id LIMIT 1)""",
            (self.id_tienda, self.id_tienda, self.usuario["id"], self.id_tienda, self.usuario["id"])).fetchone()
        mi_caja = f"{caja} a su nombre (turno {id_turno})" if id_turno else "ninguna a su nombre"
        self.barra_estado.config(text=f"  Módulo: {ETIQUETAS_MENU[clave]}  ·  Cajas abiertas en el local: {n_abiertas}"
                                      f" · {mi_caja}  ·  "
                                      f"BD: {config.descripcion_base()}  ·  F11 pantalla completa")

    def _error_no_controlado(self, tipo, valor, tb_):
        """Cualquier intento de escritura en modo prueba termina aquí con un mensaje claro (no un traceback)."""
        texto = str(valor)
        if isinstance(valor, sv.ErrorNegocio) or "readonly" in texto or "query_only" in texto:
            error("Modo prueba" if getattr(self, "solo_lectura", False) else "Sistema",
                  db.MENSAJE_SOLO_LECTURA if getattr(self, "solo_lectura", False) else texto)
        else:
            import traceback
            traceback.print_exception(tipo, valor, tb_)
            error("Error inesperado", texto)

    def refrescar_todo(self):
        if self.vista_actual is not None and hasattr(self.vista_actual, "refrescar"):
            self.vista_actual.refrescar()

    def cerrar_sesion(self):
        self._registrar_salida()
        self.mostrar_login()

    def _registrar_salida(self):
        if getattr(self, "usuario", None):
            bitacora.registrar(self.conn, "Sesión", "CIERRE_SESION", "Escritorio")
            bitacora.fijar_sesion(self.conn, None)
            db.modo_solo_lectura(self.conn, False)
            self.usuario = None

    def salir(self):
        try:
            self._registrar_salida()
        except Exception:
            pass
        try:
            self.conn.close()      # el prototipo usaba root.quit sin cerrar la conexión
        finally:
            self.root.destroy()
