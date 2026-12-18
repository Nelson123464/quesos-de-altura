"""
ui/bitacora_vista.py — Bitácora de actividades: quién hizo qué, cuándo y desde dónde (escritorio o portal web).

Filtros por fechas, persona, módulo y texto; exporta a PDF y Excel (para imprimir, enviar por correo o copiar a USB).
Los registros no se pueden modificar ni borrar (la base lo impide con triggers).
"""
from __future__ import annotations

import tkinter as tk
from datetime import date
from tkinter import ttk

import bitacora
from ui.compartir import mostrar_reporte
from ui.comun import Tabla, boton, titulo_vista


class VistaBitacora(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app, self.conn = app, app.conn
        titulo_vista(self, "Bitácora de actividades",
                     "Cada inicio de sesión, venta, cierre de caja, compra, reporte, envío y copia a USB queda a nombre "
                     "de quien lo hizo. Estos registros no se pueden modificar ni borrar.")
        f = ttk.Frame(self)
        f.pack(fill="x", pady=(0, 6))
        hoy = date.today().isoformat()
        self.v = {"desde": tk.StringVar(value=hoy[:8] + "01"), "hasta": tk.StringVar(value=hoy),
                  "texto": tk.StringVar()}
        for t, k, w in (("Desde", "desde", 11), ("Hasta", "hasta", 11)):
            ttk.Label(f, text=t).pack(side="left")
            ttk.Entry(f, textvariable=self.v[k], width=w).pack(side="left", padx=(2, 8))
        self.personas = {"Todas": None}
        for r in self.conn.execute("SELECT id, nombre, username FROM usuario ORDER BY nombre"):
            self.personas[f"{r['nombre']} ({r['username']})"] = r["id"]
        ttk.Label(f, text="Persona").pack(side="left")
        self.cb_p = ttk.Combobox(f, values=list(self.personas), state="readonly", width=24)
        self.cb_p.set("Todas")
        self.cb_p.pack(side="left", padx=(2, 8))
        ttk.Label(f, text="Módulo").pack(side="left")
        self.cb_m = ttk.Combobox(f, values=["Todos"] + bitacora.modulos(self.conn), state="readonly", width=14)
        self.cb_m.set("Todos")
        self.cb_m.pack(side="left", padx=(2, 8))
        ttk.Label(f, text="Buscar").pack(side="left")
        e = ttk.Entry(f, textvariable=self.v["texto"], width=14)
        e.pack(side="left", padx=(2, 8))
        e.bind("<Return>", lambda _e: self.refrescar())
        for cb in (self.cb_p, self.cb_m):
            cb.bind("<<ComboboxSelected>>", lambda _e: self.refrescar())
        boton(f, "Filtrar", self.refrescar, "secondary").pack(side="left")
        fila = ttk.Frame(self)                          # «PDF y Excel» va junto al conteo: en la fila de filtros se cortaba
        fila.pack(fill="x", pady=(4, 4))
        self.lbl = ttk.Label(fila, font=("Segoe UI", 10, "bold"))
        self.lbl.pack(side="left")
        boton(fila, "PDF y Excel", self.exportar, "primary").pack(side="right")
        self.t = Tabla(self, [("Fecha y hora", 135, "w"), ("Persona", 170, "w"), ("Rol", 85, "w"), ("Local", 140, "w"),
                              ("Módulo", 95, "w"), ("Acción", 170, "w"), ("Detalle", 420, "w"), ("Origen", 85, "center")],
                       alto=22)
        self.t.pack(fill="both", expand=True)
        self.refrescar()

    def _params(self) -> dict:
        return {"desde": self.v["desde"].get(), "hasta": self.v["hasta"].get(),
                "id_usuario": self.personas.get(self.cb_p.get()),
                "modulo": None if self.cb_m.get() == "Todos" else self.cb_m.get(), "texto": self.v["texto"].get()}

    def refrescar(self):
        p = self._params()
        filas = bitacora.consultar(self.conn, p["desde"], p["hasta"], p["id_usuario"], p["modulo"], p["texto"])
        self.t.cargar([(f["fecha"][:19], f["nombre"] or f["usuario"], (f["rol"] or "").title(), f["local"] or "—",
                        f["modulo"], bitacora.etiqueta(f["accion"]), f["detalle"] or "", f["origen"].title())
                       for f in filas],
                      etiquetas=lambda f: "critico" if f[5] in ("Intento de acceso fallido", "Anuló una venta")
                      else ("alerta" if f[5].startswith("Cerró la caja") and "FALTANTE" in f[6] else None))
        self.lbl.config(text=f"{len(filas):,} evento(s)" + (" (máximo 2,000 en pantalla; el PDF/Excel incluye más)"
                                                             if len(filas) >= 2000 else ""))

    def exportar(self):
        mostrar_reporte(self, self.app, "bitacora", **self._params())
