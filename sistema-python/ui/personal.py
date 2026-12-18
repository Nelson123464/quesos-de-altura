"""
ui/personal.py — Personal y accesos (solo el gerente).

Jerarquía del sistema:
    GERENTE    → todo: personal, reportes, automatización, compras, producción, ventas.
    ENCARGADO  → supervisa su local: POS, caja, inventario y producción, clientes, comprobantes;
                 autoriza descuentos mayores al 30 %.
    CAJERO     → vende y cobra en su local; abre y cierra caja.
    VENDEDOR / CONTADOR → sus módulos propios.

El gerente crea al personal y el sistema genera un CÓDIGO DE ACCESO de 6 dígitos. El trabajador ingresa con su
usuario y ese código; el gerente lo ve en esta ventana, puede generar uno nuevo (el anterior deja de servir)
o desactivar al trabajador (su historial de ventas se conserva).
"""
from __future__ import annotations

import tkinter as tk
import unicodedata
from tkinter import ttk

import config
import services as sv
from ui.comun import Tabla, boton, error, info, preguntar, titulo_vista

ETIQUETA_ROL = {"GERENTE": "Gerente", "ADMINISTRADOR": "Administrador", "ENCARGADO": "Encargado",
                "CAJERO": "Cajero", "VENDEDOR": "Vendedor", "CONTADOR": "Contador"}


def sugerir_usuario(rol: str, nombre: str) -> str:
    """'CAJERO', 'María Quispe' → 'cajero.maria'."""
    primero = (nombre or "").strip().split(" ")[0].lower()
    primero = unicodedata.normalize("NFKD", primero).encode("ascii", "ignore").decode()
    return f"{rol.lower()}.{primero}" if primero else ""


class VistaPersonal(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app, self.conn = app, app.conn
        titulo_vista(self, "Personal y accesos",
                     "Jerarquía: Gerente › Encargado › Cajero. El gerente crea al personal y entrega a cada uno su "
                     "código de acceso; con su usuario y ese código ingresan al sistema.")
        cuerpo = ttk.Frame(self)
        cuerpo.pack(fill="both", expand=True)
        cuerpo.columnconfigure(0, weight=1)
        cuerpo.rowconfigure(0, weight=1)

        izq = ttk.Frame(cuerpo, width=420)
        izq.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        izq.pack_propagate(False)        # la tabla se adapta al espacio: el formulario de la derecha nunca se corta
        self.tabla = Tabla(izq, [("ID", 40, "center"), ("Usuario", 140, "w"), ("Nombre", 200, "w"),
                                 ("Rol", 95, "w"), ("Local", 130, "w"), ("Código de acceso", 120, "center"),
                                 ("Estado", 80, "center")], alto=18)
        # botones y aviso se empaquetan ANTES que la tabla (abajo): así siempre quedan visibles
        self.lbl = ttk.Label(izq, foreground="#7A6F62")
        self.lbl.pack(side="bottom", anchor="w")
        acciones = ttk.Frame(izq)
        acciones.pack(side="bottom", fill="x", pady=6)
        self.tabla.pack(fill="both", expand=True)
        boton(acciones, "Generar código nuevo", self.regenerar, "warning").pack(side="left")
        boton(acciones, "Activar / desactivar", self.cambiar_estado, "secondary").pack(side="left", padx=6)
        boton(acciones, "Copiar código", self.copiar, "info").pack(side="left")

        der = ttk.Labelframe(cuerpo, text=" Nuevo encargado o cajero ", padding=10)
        der.grid(row=0, column=1, sticky="n")
        ttk.Label(der, text="Rol").grid(row=0, column=0, sticky="w")
        self.cb_rol = ttk.Combobox(der, state="readonly", width=26,
                                   values=["ENCARGADO", "CAJERO", "VENDEDOR", "CONTADOR"])
        self.cb_rol.set("CAJERO")
        self.cb_rol.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        self.cb_rol.bind("<<ComboboxSelected>>", lambda _e: self._sugerir())
        ttk.Label(der, text="Nombre completo").grid(row=2, column=0, sticky="w")
        self.nombre = tk.StringVar()
        self.nombre.trace_add("write", lambda *_: self._sugerir())
        ttk.Entry(der, textvariable=self.nombre, width=28).grid(row=3, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(der, text="Usuario (con el que ingresará)").grid(row=4, column=0, sticky="w")
        self.usuario = tk.StringVar()
        ttk.Entry(der, textvariable=self.usuario, width=28).grid(row=5, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(der, text="Local").grid(row=6, column=0, sticky="w")
        self.locales = {r["nombre"]: r["codigo"] for r in self.conn.execute("SELECT codigo, nombre FROM tienda")}
        self.cb_local = ttk.Combobox(der, state="readonly", values=list(self.locales), width=26)
        self.cb_local.set(next(iter(self.locales)))
        self.cb_local.grid(row=7, column=0, sticky="ew", pady=(0, 10))
        boton(der, "Crear y generar código", self.crear, "success").grid(row=8, column=0, sticky="ew")
        ttk.Label(der, text="El código de 6 dígitos se genera automáticamente y solo lo ve el gerente. "
                            "Entréguelo en persona al trabajador.", wraplength=230, foreground="#7A6F62",
                  font=("Segoe UI", 8)).grid(row=9, column=0, sticky="w", pady=(8, 0))
        jer = ttk.Labelframe(der, text=" Qué puede hacer cada rol ", padding=8)
        jer.grid(row=10, column=0, sticky="ew", pady=(12, 0))
        for rol in ("GERENTE", "ENCARGADO", "CAJERO", "VENDEDOR", "CONTADOR"):
            mods = ", ".join(config.PERMISOS[rol]).replace("Automatización Excel", "Automatización")
            ttk.Label(jer, text=f"{ETIQUETA_ROL[rol]}: {mods}", wraplength=230,
                      font=("Segoe UI", 8)).pack(anchor="w", pady=1)
        self.refrescar()

    def _sugerir(self):
        self.usuario.set(sugerir_usuario(self.cb_rol.get(), self.nombre.get()))

    def refrescar(self):
        filas = self.conn.execute("""
            SELECT u.id, u.username, u.nombre, r.nombre AS rol, COALESCE(t.nombre, '—') AS local, u.codigo_acceso,
                   u.activo, u.solo_lectura
            FROM usuario u JOIN rol r ON r.id = u.id_rol LEFT JOIN tienda t ON t.id = u.id_tienda""").fetchall()
        filas = sorted(filas, key=lambda f: (-config.JERARQUIA.get(f["rol"], 0), f["solo_lectura"], f["username"]))
        datos = []
        for f in filas:
            if f["rol"] == "GERENTE":
                codigo = "solo lectura" if f["solo_lectura"] else "clave propia"
            else:
                codigo = f["codigo_acceso"] or "—"
            rol = ETIQUETA_ROL.get(f["rol"], f["rol"]) + (" (prueba)" if f["solo_lectura"] else "")
            datos.append((f["id"], f["username"], f["nombre"], rol, f["local"], codigo,
                          "Activo" if f["activo"] else "Inactivo"))
        self.tabla.cargar(datos, etiquetas=lambda d: "critico" if d[6] == "Inactivo" else None)
        n_enc = sum(1 for f in filas if f["rol"] == "ENCARGADO" and f["activo"])
        n_caj = sum(1 for f in filas if f["rol"] == "CAJERO" and f["activo"])
        self.lbl.config(text=f"{n_enc} encargados y {n_caj} cajeros activos · Los códigos son personales: "
                             "genere uno nuevo si un código se divulgó.")

    def _seleccion(self):
        f = self.tabla.seleccion()
        if not f:
            error("Personal", "Seleccione a un trabajador de la lista.")
        return f

    def crear(self):
        try:
            res = sv.crear_personal(self.conn, self.usuario.get(), self.nombre.get(), self.cb_rol.get(),
                                    self.locales[self.cb_local.get()])
        except sv.ErrorNegocio as exc:
            error("Personal", str(exc))
            return
        info("Personal creado", f"{ETIQUETA_ROL[self.cb_rol.get()]}: {self.nombre.get().strip()}\n\n"
                                f"Usuario: {res['username']}\nCódigo de acceso: {res['codigo']}\n\n"
                                "Entregue estos datos al trabajador.")
        self.nombre.set("")
        self.refrescar()

    def regenerar(self):
        f = self._seleccion()
        if not f:
            return
        if not preguntar("Código nuevo", f"¿Generar un código nuevo para {f[2]}? El código actual dejará de servir."):
            return
        try:
            codigo = sv.regenerar_codigo(self.conn, int(f[0]))
        except sv.ErrorNegocio as exc:
            error("Personal", str(exc))
            return
        info("Código nuevo", f"{f[2]} ({f[1]})\nNuevo código de acceso: {codigo}")
        self.refrescar()

    def cambiar_estado(self):
        f = self._seleccion()
        if not f:
            return
        activar = f[6] == "Inactivo"
        try:
            sv.cambiar_estado_usuario(self.conn, int(f[0]), activar)
        except sv.ErrorNegocio as exc:
            error("Personal", str(exc))
            return
        self.refrescar()

    def copiar(self):
        f = self._seleccion()
        if f and str(f[5]).isdigit():
            self.clipboard_clear()
            self.clipboard_append(str(f[5]))
            info("Personal", f"Código de {f[1]} copiado al portapapeles.")
