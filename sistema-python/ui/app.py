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
from ui.comun import AZUL, boton, error
from ui.dashboard import VistaDashboard
from ui.gerente import VistaGerente
from ui.gestion import VistaClientes, VistaComisiones, VistaComprobantes
from ui.inventario import VistaCompras, VistaInventario
from ui.pedidos_web import VistaPedidosWeb
from ui.personal import VistaPersonal
from ui.pos import VistaPOS

VISTAS = {
    "Gestión": VistaGerente, "Dashboard": VistaDashboard, "POS": VistaPOS, "Pedidos web": VistaPedidosWeb, "Inventario": VistaInventario, "Compras": VistaCompras,
    "Clientes": VistaClientes, "Caja": VistaCaja, "Comprobantes": VistaComprobantes,
    "Comisiones": VistaComisiones, "Personal": VistaPersonal, "Automatización Excel": VistaAutomatizacion, "Reportes": VistaReportes,
    "Bitácora": VistaBitacora,
}
ETIQUETAS_MENU = {
    "Gestión": "Gestión del gerente", "Dashboard": "Dashboard", "POS": "Punto de venta", "Pedidos web": "Pedidos web", "Inventario": "Inventario / Producción", "Compras": "Compras de insumos",
    "Clientes": "Clientes", "Caja": "Caja / Arqueo", "Comprobantes": "Comprobantes SUNAT",
    "Comisiones": "Comisiones", "Personal": "Personal y accesos", "Automatización Excel": "Automatización Excel", "Reportes": "Reportes",
    "Bitácora": "Bitácora de actividades",
}


def crear_ventana() -> tb.Window:
    try:
        return tb.Window(themename="cosmo")
    except Exception:
        return tb.Window()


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
        fondo = tk.Frame(self.root, bg=AZUL)
        fondo.pack(fill="both", expand=True)
        caja = ttk.Frame(fondo, padding=30)
        caja.place(relx=0.5, rely=0.5, anchor="center")
        ttk.Label(caja, text="QUESOS DE ALTURA", font=("Helvetica", 26, "bold"), foreground="#A6192E").pack()
        ttk.Label(caja, text="Sabor natural del altiplano", font=("Helvetica", 10, "italic"), foreground="#5B6475").pack()
        ttk.Label(caja, text=f"{config.EMPRESA['razon_social']} · RUC {config.EMPRESA['ruc']}",
                  font=("Helvetica", 9)).pack(pady=(4, 0))
        ttk.Label(caja, text=config.EMPRESA["direccion"], font=("Helvetica", 9), foreground="#5B6475").pack(pady=(0, 16))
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
        boton(caja, "INGRESAR", self.ingresar, "danger").pack(fill="x", pady=16, ipady=4)
        ttk.Label(caja, text="Encargados y cajeros: ingrese con su usuario y el código de acceso que le entregó "
                             "el gerente.", font=("Helvetica", 8), foreground="#5B6475", wraplength=300).pack()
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
        cab = tk.Frame(self.root, bg=AZUL, height=52)
        cab.pack(fill="x")
        tk.Label(cab, text="  QUESOS DE ALTURA", bg=AZUL, fg="white", font=("Helvetica", 16, "bold")).pack(side="left")
        tk.Label(cab, text=f"   {config.EMPRESA['razon_social']} · RUC {config.EMPRESA['ruc']}", bg=AZUL,
                 fg="#C9D3E6", font=("Helvetica", 9)).pack(side="left")
        tk.Label(cab, text=f"{self.tienda_nombre}   ", bg=AZUL, fg="#C9D3E6",
                 font=("Helvetica", 9)).pack(side="right")
        # Franja de identificación: nombre y cargo de quien inició sesión (en el gerente, «Panel del gerente»)
        panel = "Panel del gerente" if self.usuario["rol"] == "GERENTE" else f"Panel de {self.usuario['rol'].lower()}"
        tk.Label(self.root, text=f"  {panel}  ·  {self.usuario['nombre']}  ·  {self.cargo}", bg="#13203A",
                 fg="#FBBF24", font=("Helvetica", 9, "bold"), anchor="w").pack(fill="x")
        if self.solo_lectura:
            tk.Label(self.root, text="  MODO PRUEBA — solo lectura: puede consultar todo, pero no registrar, modificar "
                                     "ni generar reportes. Ingrese con la clave real del gerente para operar.",
                     bg="#FEF3C7", fg="#92400E", font=("Helvetica", 9, "bold"), anchor="w").pack(fill="x")
        cuerpo = ttk.Frame(self.root)
        cuerpo.pack(fill="both", expand=True)
        menu = tk.Frame(cuerpo, bg="#13203A", width=210)
        menu.pack(side="left", fill="y")
        menu.pack_propagate(False)
        tk.Label(menu, text="MENÚ", bg="#13203A", fg="#9FB0CC", font=("Helvetica", 9, "bold")).pack(anchor="w",
                                                                                                   padx=16, pady=(14, 6))
        self.botones = {}
        for clave in self.permisos:
            b = tk.Button(menu, text="  " + ETIQUETAS_MENU[clave], anchor="w", relief="flat", bd=0,
                          bg="#13203A", fg="white", activebackground="#A6192E", activeforeground="white",
                          font=("Helvetica", 11), padx=10, pady=8, cursor="hand2",
                          command=lambda k=clave: self.navegar(k))
            b.pack(fill="x")
            self.botones[clave] = b
        tk.Button(menu, text="  Cerrar sesión", anchor="w", relief="flat", bd=0, bg="#13203A", fg="#F4A6B1",
                  font=("Helvetica", 10), padx=10, pady=8, command=self.cerrar_sesion).pack(side="bottom", fill="x",
                                                                                             pady=10)
        self.contenido = ttk.Frame(cuerpo)
        self.contenido.pack(side="left", fill="both", expand=True)
        self.barra_estado = ttk.Label(self.root, text="", anchor="w", font=("Helvetica", 8), foreground="#5B6475")
        self.barra_estado.pack(fill="x", side="bottom")

    def navegar(self, clave: str):
        if clave not in self.permisos:
            return
        for k, b in self.botones.items():
            b.configure(bg="#A6192E" if k == clave else "#13203A")
        if self.vista_actual is not None:
            self.vista_actual.destroy()
        self.root.config(cursor="watch")
        self.root.update_idletasks()
        try:
            self.vista_actual = VISTAS[clave](self.contenido, self)
            self.vista_actual.pack(fill="both", expand=True)
        finally:
            self.root.config(cursor="")
        turno = sv.turno_abierto(self.conn, self.id_tienda, id_usuario=self.usuario["id"])
        n_abiertas = self.conn.execute("SELECT COUNT(*) FROM turno_caja WHERE id_tienda = ? AND estado = 'ABIERTO'",
                                       (self.id_tienda,)).fetchone()[0]
        mi_caja = (f"{sv.nombre_caja(self.conn, turno['id_caja'])} a su nombre (turno {turno['id']})" if turno
                   else "ninguna a su nombre")
        self.barra_estado.config(text=f"  Módulo: {ETIQUETAS_MENU[clave]}  ·  Cajas abiertas en el local: {n_abiertas}"
                                      f" · {mi_caja}  ·  "
                                      f"BD: {config.DB_PATH.name}  ·  F11 pantalla completa")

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
