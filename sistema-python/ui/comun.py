"""
ui/comun.py — Componentes y utilidades compartidas por todas las vistas de la interfaz.
"""
from __future__ import annotations

import os
import platform
import subprocess
import tkinter as tk
from tkinter import messagebox, ttk

import pandas as pd
import ttkbootstrap as tb

import config

# Colores de la marca (ver ui/tema.py). AZUL conserva su nombre por compatibilidad con todas las vistas, pero ahora
# es el café de la corteza del queso: títulos y cifras principales.
AZUL = "#5B3A1E"
ROJO = "#B3402A"        # terracota: errores, faltantes, acciones destructivas
GRIS = "#FAF6EC"        # crema
VERDE = "#3F7A2E"       # verde pasto


EXTENSIONES_EXCEL = {".xlsx", ".xlsm", ".xls", ".csv"}


def ruta_excel() -> str | None:
    """
    Ubica EXCEL.EXE en Windows (registro «App Paths» o rutas habituales de Office).
    Se usa para abrir los reportes siempre con Excel: si .xlsx no tiene programa predeterminado fijo,
    Windows elige el último programa usado (por ejemplo EViews o Stata) y el reporte se abre mal.
    """
    if platform.system() != "Windows":
        return None
    try:
        import winreg
        for raiz in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(raiz, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\excel.exe") as k:
                    valor = winreg.QueryValueEx(k, "")[0]
                    if valor and os.path.exists(valor):
                        return valor
            except OSError:
                continue
    except ImportError:
        pass
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
        for version in ("Office16", "Office15", "Office14"):
            candidato = os.path.join(base, "Microsoft Office", "root", version, "EXCEL.EXE")
            if os.path.exists(candidato):
                return candidato
    return None


def abrir_archivo(ruta) -> None:
    """Abre un archivo: los libros Excel y CSV con Excel; lo demás con la aplicación predeterminada."""
    try:
        if platform.system() == "Windows":
            excel = ruta_excel() if os.path.splitext(str(ruta))[1].lower() in EXTENSIONES_EXCEL else None
            if excel:
                subprocess.Popen([excel, str(ruta)])
            else:
                os.startfile(str(ruta))  # type: ignore[attr-defined]
        elif platform.system() == "Darwin":
            subprocess.Popen(["open", str(ruta)])
        else:
            subprocess.Popen(["xdg-open", str(ruta)])
    except Exception:
        pass


def info(titulo: str, texto: str) -> None:
    messagebox.showinfo(titulo, texto)


def error(titulo: str, texto: str) -> None:
    messagebox.showerror(titulo, texto)


def preguntar(titulo: str, texto: str) -> bool:
    return messagebox.askyesno(titulo, texto)


def titulo_vista(padre, texto: str, subtitulo: str = "") -> ttk.Frame:
    """Encabezado de cada módulo: título grande y una línea descriptiva."""
    f = ttk.Frame(padre)
    f.pack(fill="x", pady=(0, 8))
    ttk.Label(f, text=texto, font=("Segoe UI", 17, "bold"), foreground=AZUL).pack(anchor="w")
    if subtitulo:
        ttk.Label(f, text=subtitulo, font=("Segoe UI", 10), foreground="#7A6F62").pack(anchor="w")
    return f


class Tabla(ttk.Frame):
    """Treeview con barras de desplazamiento, cabeceras y filas alternadas."""

    def __init__(self, padre, columnas: list[tuple[str, int, str]], alto: int = 12, seleccion: str = "browse"):
        super().__init__(padre)
        ids = [c[0] for c in columnas]
        self.tree = ttk.Treeview(self, columns=ids, show="headings", height=alto, selectmode=seleccion)
        for nombre, ancho, anclaje in columnas:
            self.tree.heading(nombre, text=nombre)
            self.tree.column(nombre, width=ancho, anchor=anclaje, stretch=True)
        sy = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        sx = ttk.Scrollbar(self, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        sy.grid(row=0, column=1, sticky="ns")
        sx.grid(row=1, column=0, sticky="ew")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.tree.tag_configure("par", background="#FFFFFF")
        self.tree.tag_configure("impar", background="#FAF6EC")
        self.tree.tag_configure("critico", background="#F9E3DC", foreground=ROJO)
        self.tree.tag_configure("alerta", background="#FBF0D2")
        self.tree.tag_configure("ok", background="#E7F0DF")

    def limpiar(self) -> None:
        self.tree.delete(*self.tree.get_children())

    def cargar(self, filas, etiquetas=None) -> None:
        """Carga filas (lista de tuplas o DataFrame). etiquetas: función fila → tag opcional."""
        self.limpiar()
        if isinstance(filas, pd.DataFrame):
            filas = list(filas.itertuples(index=False, name=None))
        for i, f in enumerate(filas):
            tag = etiquetas(f) if etiquetas else None
            self.tree.insert("", "end", iid=str(i), values=f, tags=(tag or ("par" if i % 2 == 0 else "impar"),))

    def seleccion(self):
        sel = self.tree.selection()
        return self.tree.item(sel[0], "values") if sel else None


class TarjetaKPI(ttk.Frame):
    """Tarjeta de indicador: título, valor grande y variación (verde/rojo)."""

    def __init__(self, padre, titulo: str, tamano: int = 18):
        super().__init__(padre, padding=10, relief="ridge", borderwidth=1)
        ttk.Label(self, text=titulo.upper(), font=("Segoe UI", 8, "bold"), foreground="#7A6F62").pack(anchor="w")
        self.valor = ttk.Label(self, text="—", font=("Segoe UI", tamano, "bold"), foreground=AZUL)
        self.valor.pack(anchor="w")
        self.var = ttk.Label(self, text="", font=("Segoe UI", 8 if tamano < 18 else 9),
                             wraplength=125 if tamano < 18 else 0)
        self.var.pack(anchor="w")

    def actualizar(self, valor: str, variacion: float | None = None, texto_extra: str = "vs. periodo anterior") -> None:
        self.valor.config(text=valor)
        if variacion is None:
            self.var.config(text=texto_extra if texto_extra != "vs. periodo anterior" else "", foreground="#7A6F62")
        else:
            signo = "▲" if variacion >= 0 else "▼"
            self.var.config(text=f"{signo} {abs(variacion):.1f}% {texto_extra}",
                            foreground=VERDE if variacion >= 0 else ROJO)


def soles(x) -> str:
    try:
        return config.soles(float(x))
    except (TypeError, ValueError):
        return str(x)


def boton(padre, texto: str, comando, estilo: str = "primary", **kw):
    """Botón con relleno de color de la marca. Los estilos «-outline» (solo borde) casi no se notaban sobre el fondo
    claro, así que todos los botones de acción se dibujan rellenos; «light» queda para «Cerrar»."""
    estilo = estilo.replace("-outline", "")
    kw.setdefault("cursor", "hand2")
    return tb.Button(padre, text=texto, command=comando, bootstyle=estilo, padding=(12, 6), **kw)


class Dialogo(tk.Toplevel):
    """Ventana modal básica con área de contenido y foco."""

    def __init__(self, padre, titulo: str, ancho: int = 520, alto: int = 420):
        super().__init__(padre)
        self.title(titulo)
        self.geometry(f"{ancho}x{alto}")
        self.transient(padre.winfo_toplevel())
        self.cuerpo = ttk.Frame(self, padding=14)
        self.cuerpo.pack(fill="both", expand=True)
        self.after(50, self._modal)

    def _modal(self):
        try:
            self.grab_set()
            self.focus_set()
        except tk.TclError:
            pass


def bloqueado_en_prueba(app) -> bool:
    """True (y avisa) si la sesión es la cuenta de prueba: no genera archivos ni reportes."""
    if getattr(app, "solo_lectura", False):
        error("Modo prueba", "La cuenta de prueba solo consulta: no genera reportes ni archivos. "
                             "Ingrese con la clave real del gerente.")
        return True
    return False


def pedir_supervisor(padre, conn) -> bool:
    """Solicita usuario y clave/código de un supervisor: gerente o encargado (descuentos mayores a 30 %)."""
    import services as sv
    d = Dialogo(padre, "Autorización de supervisor", 360, 220)
    ttk.Label(d.cuerpo, text="Descuento mayor a 30 %: autorice con el usuario y la clave o código de un encargado o del gerente.",
              wraplength=320).pack(anchor="w", pady=(0, 8))
    u, c = tk.StringVar(), tk.StringVar()
    ttk.Label(d.cuerpo, text="Usuario").pack(anchor="w")
    ttk.Entry(d.cuerpo, textvariable=u).pack(fill="x")
    ttk.Label(d.cuerpo, text="Clave o código").pack(anchor="w")
    ttk.Entry(d.cuerpo, textvariable=c, show="•").pack(fill="x")
    resultado = {"ok": False}

    def validar():
        resultado["ok"] = sv.es_supervisor(conn, u.get(), c.get())
        if not resultado["ok"]:
            error("Autorización", "Credenciales inválidas o sin permiso de supervisor.")
            return
        d.destroy()

    boton(d.cuerpo, "Autorizar", validar, "success").pack(pady=10)
    padre.wait_window(d)
    return resultado["ok"]
