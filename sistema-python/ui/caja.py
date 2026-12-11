"""
ui/caja.py — Tesorería: apertura de turno, egresos y cierre con arqueo por denominación.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import config
import services as sv
from ui.compartir import mostrar_reporte
from ui.comun import AZUL, ROJO, VERDE, Tabla, boton, error, info, preguntar, soles, titulo_vista


class VistaCaja(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app, self.conn = app, app.conn
        titulo_vista(self, "Caja y arqueo", f"{app.tienda_nombre} · Sin turno abierto el POS queda bloqueado.")
        self.estado = ttk.Label(self, font=("Helvetica", 12, "bold"))
        self.estado.pack(anchor="w")
        cuerpo = ttk.Frame(self)
        cuerpo.pack(fill="both", expand=True, pady=6)
        cuerpo.columnconfigure(0, weight=1)
        cuerpo.columnconfigure(1, weight=1)

        # Resumen del sistema
        izq = ttk.Labelframe(cuerpo, text=" Resumen del sistema ", padding=10)
        izq.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self.lbls = {}
        for k, t in [("apertura", "Apertura de caja"), ("ingreso_EFECTIVO", "(+) Ventas en efectivo"),
                     ("ingreso_TARJETA", "(+) Ventas con tarjeta"), ("ingreso_YAPE_PLIN", "(+) Ventas Yape/Plin"),
                     ("ingreso_TRANSFERENCIA", "(+) Transferencias"), ("egresos", "(−) Egresos en efectivo"),
                     ("efectivo_teorico", "SALDO TEÓRICO EN EFECTIVO")]:
            f = ttk.Frame(izq)
            f.pack(fill="x", pady=2)
            bold = k == "efectivo_teorico"
            ttk.Label(f, text=t, font=("Helvetica", 11, "bold" if bold else "normal")).pack(side="left")
            self.lbls[k] = ttk.Label(f, text="S/ 0.00", font=("Helvetica", 11, "bold" if bold else "normal"))
            self.lbls[k].pack(side="right")
        acc = ttk.Frame(izq)
        acc.pack(fill="x", pady=10)
        ttk.Label(acc, text="Monto de apertura").grid(row=0, column=0, sticky="w")
        self.apertura = tk.StringVar(value="200.00")
        ttk.Entry(acc, textvariable=self.apertura, width=10).grid(row=0, column=1, padx=4)
        boton(acc, "Abrir turno", self.abrir, "success").grid(row=0, column=2, padx=4)
        ttk.Label(acc, text="Egreso: concepto").grid(row=1, column=0, sticky="w", pady=6)
        self.concepto = tk.StringVar(value="Movilidad")
        ttk.Entry(acc, textvariable=self.concepto, width=18).grid(row=1, column=1, padx=4)
        self.monto_eg = tk.StringVar(value="0.00")
        ttk.Entry(acc, textvariable=self.monto_eg, width=8).grid(row=1, column=2, padx=4)
        boton(acc, "Registrar egreso", self.egreso, "warning-outline").grid(row=1, column=3)

        # Arqueo físico
        der = ttk.Labelframe(cuerpo, text=" Arqueo físico (cuente billetes y monedas) ", padding=10)
        der.grid(row=0, column=1, sticky="nsew")
        self.cant = {}
        for i, d in enumerate(config.DENOMINACIONES):
            tipo = "Billete" if d >= 10 else "Moneda"
            ttk.Label(der, text=f"{tipo} S/ {d:,.2f}", width=16).grid(row=i, column=0, sticky="w")
            v = tk.StringVar(value="0")
            v.trace_add("write", lambda *_: self.recalcular())
            ttk.Spinbox(der, from_=0, to=999, textvariable=v, width=6).grid(row=i, column=1, pady=1)
            lbl = ttk.Label(der, text="S/ 0.00", width=12, anchor="e")
            lbl.grid(row=i, column=2)
            self.cant[d] = (v, lbl)
        n = len(config.DENOMINACIONES)
        self.lbl_contado = ttk.Label(der, text="TOTAL CONTADO: S/ 0.00", font=("Helvetica", 12, "bold"))
        self.lbl_contado.grid(row=n, column=0, columnspan=3, sticky="w", pady=(8, 0))
        self.lbl_dif = ttk.Label(der, font=("Helvetica", 12, "bold"))
        self.lbl_dif.grid(row=n + 1, column=0, columnspan=3, sticky="w")
        ttk.Label(der, text="Justificación (obligatoria si hay diferencia)").grid(row=n + 2, column=0, columnspan=3, sticky="w")
        self.just = tk.StringVar()
        ttk.Entry(der, textvariable=self.just, width=40).grid(row=n + 3, column=0, columnspan=3, sticky="we")
        boton(der, "Cerrar turno y registrar arqueo", self.cerrar, "danger").grid(row=n + 4, column=0, columnspan=3,
                                                                                    pady=8, sticky="we")

        cab = ttk.Frame(self)
        cab.pack(fill="x")
        self.propio = app.usuario["rol"] in ("CAJERO", "VENDEDOR")
        ttk.Label(cab, text="Mis turnos" if self.propio else "Turnos del local (doble clic: reporte del turno)",
                  font=("Helvetica", 11, "bold")).pack(side="left")
        boton(cab, "Reporte del turno seleccionado", self.reporte_sel, "primary-outline").pack(side="right")
        boton(cab, "Reporte parcial del turno abierto", self.reporte_actual, "secondary-outline").pack(side="right",
                                                                                                        padx=4)
        self.hist = Tabla(self, [("Turno", 55, "center"), ("Cajero(a)", 160, "w"), ("Apertura", 120, "w"),
                                 ("Cierre", 120, "w"), ("Ventas", 60, "center"), ("Total vendido", 95, "e"),
                                 ("Teórico", 85, "e"), ("Contado", 85, "e"), ("Diferencia", 80, "e"),
                                 ("Justificación", 220, "w")], alto=6)
        self.hist.pack(fill="x")
        self.hist.tree.bind("<Double-1>", lambda _e: self.reporte_sel())
        self.refrescar()

    def refrescar(self):
        self.turno = sv.turno_abierto(self.conn, self.app.id_tienda)
        if self.turno:
            quien = self.conn.execute("SELECT nombre, username FROM usuario WHERE id = ?",
                                      (self.turno["id_usuario"],)).fetchone()
            self.estado.config(text=f"● TURNO ABIERTO N.° {self.turno['id']} · Cajero(a) responsable: {quien[0]} "
                                    f"({quien[1]}) · desde {self.turno['fecha_apertura'][:16]}", foreground=VERDE)
            r = sv.resumen_turno(self.conn, self.turno["id"])
        else:
            self.estado.config(text="● CAJA CERRADA — abra un turno para habilitar el POS", foreground=ROJO)
            r = {k: 0 for k in self.lbls}
        self.res = r
        for k, l in self.lbls.items():
            l.config(text=soles(r.get(k, 0)))
        self.recalcular()
        import reportes as rp
        filas = rp.turnos(self.conn, "2000-01-01", "2999-12-31", self.app.usuario["id"] if self.propio else None,
                          self.app.id_tienda, 40)
        self.hist.cargar([(f["id"], f["cajero"], f["fecha_apertura"][:16], (f["fecha_cierre"] or "ABIERTO")[:16],
                           f["n_ventas"], soles(f["total_ventas"]), soles(f["efectivo_teorico"]),
                           soles(f["efectivo_contado"]) if f["estado"] == "CERRADO" else "—",
                           soles(f["diferencia"]) if f["estado"] == "CERRADO" else "—", f["justificacion"] or "")
                          for f in filas],
                         etiquetas=lambda f: "alerta" if f[8] not in ("S/ 0.00", "S/ -0.00", "—") else None)

    def conteo(self) -> dict:
        r = {}
        for d, (v, _l) in self.cant.items():
            try:
                r[d] = max(0, int(v.get() or 0))
            except ValueError:
                r[d] = 0
        return r

    def recalcular(self):
        c = self.conteo()
        total = 0.0
        for d, (v, l) in self.cant.items():
            sub = round(d * c[d], 2)
            total += sub
            l.config(text=soles(sub))
        total = round(total, 2)
        self.lbl_contado.config(text=f"TOTAL CONTADO: {soles(total)}")
        dif = round(total - self.res.get("efectivo_teorico", 0), 2)
        txt = "CUADRA" if abs(dif) < 0.01 else ("SOBRANTE" if dif > 0 else "FALTANTE")
        self.lbl_dif.config(text=f"DIFERENCIA: {soles(dif)}  {txt}",
                            foreground=VERDE if txt == "CUADRA" else (AZUL if dif > 0 else ROJO))

    def abrir(self):
        try:
            sv.abrir_turno(self.conn, self.app.id_tienda, self.app.usuario["id"], float(self.apertura.get()))
        except (sv.ErrorNegocio, ValueError) as exc:
            error("Caja", str(exc))
            return
        self.refrescar()
        self.app.refrescar_todo()

    def egreso(self):
        if not self.turno:
            error("Caja", "No hay turno abierto.")
            return
        try:
            sv.registrar_egreso(self.conn, self.turno["id"], self.concepto.get(), float(self.monto_eg.get()),
                                id_usuario=self.app.usuario["id"])
        except (sv.ErrorNegocio, ValueError) as exc:
            error("Caja", str(exc))
            return
        self.refrescar()

    def cerrar(self):
        if not self.turno:
            error("Caja", "No hay turno abierto.")
            return
        if not preguntar("Cierre de turno", "¿Cerrar el turno con el arqueo ingresado?"):
            return
        try:
            id_turno = self.turno["id"]
            sv.cerrar_turno(self.conn, id_turno, self.conteo(), self.just.get(), id_usuario=self.app.usuario["id"])
        except sv.ErrorNegocio as exc:
            error("Cierre de caja", str(exc))
            return
        for v, _l in self.cant.values():
            v.set("0")
        self.just.set("")
        self.refrescar()
        self.app.refrescar_todo()
        # Reporte de cierre listo para imprimir, firmar, enviar por correo o copiar a USB
        mostrar_reporte(self, self.app, "turno", id_turno=id_turno)

    def reporte_sel(self):
        sel = self.hist.seleccion()
        if not sel:
            error("Reporte de turno", "Seleccione un turno de la lista.")
            return
        mostrar_reporte(self, self.app, "turno", id_turno=int(sel[0]))

    def reporte_actual(self):
        if not self.turno:
            error("Reporte de turno", "No hay turno abierto en este local.")
            return
        mostrar_reporte(self, self.app, "turno", id_turno=self.turno["id"])
