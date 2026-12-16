"""
ui/caja.py — Tesorería por CAJA: cada local tiene varias cajas (Caja 1, Caja 2…). Cada caja se abre a nombre
de un cajero responsable; el gerente o el encargado pueden abrirla para otra persona y queda registrado quién
lo hizo. Pestañas: la caja elegida (apertura, resumen y egresos), arqueo y cierre, historial de turnos y
movimientos de caja (aperturas, egresos, devoluciones y cierres con la persona que los registró).
"""
from __future__ import annotations

import tkinter as tk
from datetime import date, timedelta
from tkinter import ttk

import ttkbootstrap as tb

import config
import reportes as rp
import services as sv
from ui.compartir import mostrar_reporte
from ui.comun import AZUL, ROJO, VERDE, Tabla, boton, error, preguntar, soles, titulo_vista


class VistaCaja(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=(12, 8))
        self.app, self.conn = app, app.conn
        rol = app.usuario["rol"]
        self.supervisa = rol in config.ROLES_SUPERVISAN_CAJA      # abre/cierra cajas de otras personas
        self.propio = not self.supervisa                         # cajero/vendedor: solo su caja
        self.id_caja = None
        titulo_vista(self, "Caja y arqueo",
                     f"{app.tienda_nombre} · Elija una caja. Cada caja se abre a nombre de un cajero responsable; "
                     "sin caja abierta a su nombre, el cajero no puede cobrar.")

        # ---- Cajas del local como botones grandes --------------------------------
        self.marco_cajas = ttk.Frame(self)
        self.marco_cajas.pack(fill="x", pady=(2, 6))
        self.botones_caja: dict[int, tb.Button] = {}

        self.estado = ttk.Label(self, font=("Helvetica", 12, "bold"), wraplength=1080, justify="left")
        self.estado.pack(anchor="w", pady=(0, 4))

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True)
        self._pestana_caja()
        self._pestana_arqueo()
        self._pestana_historial()
        self._pestana_movimientos()
        self.refrescar()

    # ------------------------------------------------------------------ pestañas
    def _pestana_caja(self):
        tab = ttk.Frame(self.nb, padding=10)
        self.nb.add(tab, text="  Caja seleccionada  ")
        tab.columnconfigure(0, weight=1)
        tab.columnconfigure(1, weight=1)

        izq = ttk.Labelframe(tab, text=" Resumen del sistema ", padding=10)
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
        self.lbl_info = ttk.Label(izq, foreground="#555", wraplength=420, justify="left")
        self.lbl_info.pack(anchor="w", pady=(8, 0))

        der = ttk.Frame(tab)
        der.grid(row=0, column=1, sticky="nsew")

        # Apertura: a nombre de quién y con cuánto
        self.f_abrir = ttk.Labelframe(der, text=" Abrir esta caja ", padding=10)
        self.f_abrir.pack(fill="x")
        self.f_abrir.columnconfigure(1, weight=1)
        ttk.Label(self.f_abrir, text="Cajero(a) responsable").grid(row=0, column=0, sticky="w", pady=3)
        self.cb_resp = ttk.Combobox(self.f_abrir, state="readonly", width=38)
        self.cb_resp.grid(row=0, column=1, sticky="we", padx=6)
        ttk.Label(self.f_abrir, text="Fondo inicial (S/)").grid(row=1, column=0, sticky="w", pady=3)
        self.apertura = tk.StringVar(value="200.00")
        ttk.Entry(self.f_abrir, textvariable=self.apertura, width=12).grid(row=1, column=1, sticky="w", padx=6)
        self.btn_abrir = boton(self.f_abrir, "Abrir caja", self.abrir, "success")
        self.btn_abrir.grid(row=2, column=0, columnspan=2, sticky="we", pady=(8, 0), ipady=3)
        self.lbl_abrir = ttk.Label(self.f_abrir, foreground="#555", wraplength=380, justify="left")
        self.lbl_abrir.grid(row=3, column=0, columnspan=2, sticky="w", pady=(6, 0))

        # Egresos de la caja abierta
        self.f_egreso = ttk.Labelframe(der, text=" Egreso de efectivo de esta caja ", padding=10)
        self.f_egreso.pack(fill="x", pady=(10, 0))
        self.f_egreso.columnconfigure(1, weight=1)
        ttk.Label(self.f_egreso, text="Concepto").grid(row=0, column=0, sticky="w", pady=3)
        self.concepto = tk.StringVar(value="Movilidad")
        ttk.Entry(self.f_egreso, textvariable=self.concepto).grid(row=0, column=1, sticky="we", padx=6)
        ttk.Label(self.f_egreso, text="Monto (S/)").grid(row=1, column=0, sticky="w", pady=3)
        self.monto_eg = tk.StringVar(value="0.00")
        ttk.Entry(self.f_egreso, textvariable=self.monto_eg, width=12).grid(row=1, column=1, sticky="w", padx=6)
        self.btn_egreso = boton(self.f_egreso, "Registrar egreso", self.egreso, "warning")
        self.btn_egreso.grid(row=2, column=0, columnspan=2, sticky="we", pady=(8, 0), ipady=3)

        self.f_acc = acc = ttk.Frame(der)
        acc.pack(fill="x", pady=(10, 0))
        self.btn_parcial = boton(acc, "Reporte parcial de esta caja", self.reporte_actual, "info")
        self.btn_parcial.pack(fill="x", ipady=3)

    def _pestana_arqueo(self):
        tab = ttk.Frame(self.nb, padding=10)
        self.nb.add(tab, text="  Arqueo y cierre  ")
        der = ttk.Labelframe(tab, text=" Cuente billetes y monedas de la caja seleccionada ", padding=10)
        der.pack(side="left", fill="y")
        self.cant = {}
        for i, d in enumerate(config.DENOMINACIONES):
            tipo = "Billete" if d >= 10 else "Moneda"
            fila, col = i % 6, (i // 6) * 3
            ttk.Label(der, text=f"{tipo} S/ {d:,.2f}", width=15).grid(row=fila, column=col, sticky="w", padx=(0 if col == 0 else 18, 0))
            v = tk.StringVar(value="0")
            v.trace_add("write", lambda *_: self.recalcular())
            ttk.Spinbox(der, from_=0, to=999, textvariable=v, width=6).grid(row=fila, column=col + 1, pady=2)
            lbl = ttk.Label(der, text="S/ 0.00", width=11, anchor="e")
            lbl.grid(row=fila, column=col + 2)
            self.cant[d] = (v, lbl)

        lado = ttk.Frame(tab, padding=(16, 0, 0, 0))
        lado.pack(side="left", fill="both", expand=True)
        self.lbl_caja_arqueo = ttk.Label(lado, font=("Helvetica", 11, "bold"), foreground=AZUL)
        self.lbl_caja_arqueo.pack(anchor="w")
        self.lbl_teorico = ttk.Label(lado, font=("Helvetica", 11))
        self.lbl_teorico.pack(anchor="w", pady=(6, 0))
        self.lbl_contado = ttk.Label(lado, text="TOTAL CONTADO: S/ 0.00", font=("Helvetica", 12, "bold"))
        self.lbl_contado.pack(anchor="w", pady=(4, 0))
        self.lbl_dif = ttk.Label(lado, font=("Helvetica", 12, "bold"))
        self.lbl_dif.pack(anchor="w")
        ttk.Label(lado, text="Justificación (obligatoria si hay diferencia)").pack(anchor="w", pady=(10, 0))
        self.just = tk.StringVar()
        ttk.Entry(lado, textvariable=self.just).pack(fill="x")
        self.btn_cerrar = boton(lado, "Cerrar caja y registrar arqueo", self.cerrar, "danger")
        self.btn_cerrar.pack(fill="x", pady=10, ipady=4)

    def _pestana_historial(self):
        tab = ttk.Frame(self.nb, padding=8)
        self.nb.add(tab, text="  Historial de turnos  ")
        cab = ttk.Frame(tab)
        cab.pack(fill="x", pady=(0, 6))
        ttk.Label(cab, text=("Mis turnos" if self.propio else "Turnos del local") + " · doble clic: reporte del turno",
                  font=("Helvetica", 10, "bold")).pack(side="left")
        boton(cab, "Reporte del turno seleccionado", self.reporte_sel, "primary").pack(side="right")
        self.hist = Tabla(tab, [("Turno", 50, "center"), ("Caja", 170, "w"), ("Responsable", 150, "w"),
                                ("Abrió", 130, "w"), ("Apertura", 110, "w"), ("Cerró", 130, "w"),
                                ("Cierre", 110, "w"), ("Ventas", 55, "center"), ("Total vendido", 90, "e"),
                                ("Contado", 80, "e"), ("Diferencia", 80, "e"), ("Justificación", 200, "w")], alto=12)
        self.hist.pack(fill="both", expand=True)
        self.hist.tree.bind("<Double-1>", lambda _e: self.reporte_sel())

    def _pestana_movimientos(self):
        tab = ttk.Frame(self.nb, padding=8)
        self.nb.add(tab, text="  Movimientos de caja  ")
        f = ttk.Frame(tab)
        f.pack(fill="x", pady=(0, 6))
        ttk.Label(f, text="Desde").pack(side="left")
        self.mv_desde = tk.StringVar(value=(date.today() - timedelta(days=30)).isoformat())
        ttk.Entry(f, textvariable=self.mv_desde, width=11).pack(side="left", padx=4)
        ttk.Label(f, text="Hasta").pack(side="left")
        self.mv_hasta = tk.StringVar(value=date.today().isoformat())
        ttk.Entry(f, textvariable=self.mv_hasta, width=11).pack(side="left", padx=4)
        ttk.Label(f, text="Caja").pack(side="left", padx=(8, 0))
        self.cb_mv_caja = ttk.Combobox(f, state="readonly", width=30)
        self.cb_mv_caja.pack(side="left", padx=4)
        boton(f, "Buscar", self.cargar_movimientos, "primary").pack(side="left", padx=4)
        boton(f, "Reporte PDF y Excel", self.reporte_movimientos, "primary").pack(side="right")
        ttk.Label(tab, text="Cada fila muestra a nombre de quién estaba la caja (Responsable) y quién hizo el "
                            "movimiento (Registró). Las ventas se resumen en el cierre.",
                  foreground="#555").pack(anchor="w", pady=(0, 4))
        self.mov = Tabla(tab, [("Fecha y hora", 120, "w"), ("Caja", 170, "w"), ("Turno", 50, "center"),
                               ("Movimiento", 105, "w"), ("Detalle", 380, "w"), ("Responsable", 140, "w"),
                               ("Registró", 140, "w"), ("Monto", 85, "e")], alto=12)
        self.mov.pack(fill="both", expand=True)

    # ------------------------------------------------------------------ datos
    def _cajas(self) -> list[dict]:
        cajas = sv.cajas(self.conn, self.app.id_tienda)
        if self.propio:     # el cajero ve su caja abierta y las libres (para abrirse una), no las ajenas
            cajas = [c for c in cajas if not c["abierta"] or c["id_responsable"] == self.app.usuario["id"]]
        return cajas

    def _pintar_cajas(self):
        for w in self.marco_cajas.winfo_children():
            w.destroy()
        self.botones_caja.clear()
        self.cajas = {c["id"]: c for c in self._cajas()}
        if self.id_caja not in self.cajas:
            mia = next((c for c in self.cajas.values() if c["id_responsable"] == self.app.usuario["id"]), None)
            abierta = next((c for c in self.cajas.values() if c["abierta"]), None)
            primera = next(iter(self.cajas.values()), None)
            self.id_caja = (mia or abierta or primera or {}).get("id")
        for i, c in enumerate(self.cajas.values()):
            if c["abierta"]:
                texto = (f"{c['nombre']}\n● ABIERTA · {c['responsable']}\n"
                         f"desde {c['fecha_apertura'][11:16]} · {c['n_ventas']} venta(s) · efectivo {soles(c['efectivo_teorico'])}")
                estilo = "success"
            else:
                texto = f"{c['nombre']}\n○ CERRADA\nClic para abrirla a nombre de un cajero"
                estilo = "secondary"
            if c["id"] != self.id_caja:
                estilo += "-outline"
            b = tb.Button(self.marco_cajas, text=texto, bootstyle=estilo, command=lambda k=c["id"]: self.elegir(k))
            b.grid(row=0, column=i, sticky="nsew", padx=(0, 8), ipady=4)
            self.marco_cajas.columnconfigure(i, weight=1, uniform="caja")
            self.botones_caja[c["id"]] = b
        if not self.cajas:
            ttk.Label(self.marco_cajas, text="Este local no tiene cajas registradas.", foreground=ROJO).grid(row=0, column=0)

    def elegir(self, id_caja: int):
        self.id_caja = id_caja
        self.refrescar()

    def refrescar(self):
        self._pintar_cajas()
        c = self.cajas.get(self.id_caja)
        self.turno = sv.turno_abierto(self.conn, self.app.id_tienda, id_caja=self.id_caja) if c else None
        mi_id = self.app.usuario["id"]
        if self.turno:
            abrio = sv._nombre_usuario(self.conn, self.turno["id_abierto_por"])
            self.estado.config(text=f"● {c['nombre']} ABIERTA · turno N.° {self.turno['id']} · responsable: "
                                    f"{c['responsable']} ({c['usuario']})\n   abierta por {abrio} el "
                                    f"{self.turno['fecha_apertura'][:16]}", foreground=VERDE)
            r = sv.resumen_turno(self.conn, self.turno["id"])
            self.lbl_info.config(text=f"Las ventas que cobre {c['responsable']} entran a esta caja. "
                                      "Solo esa persona o un supervisor pueden registrar egresos y cerrarla.")
        else:
            nombre = c["nombre"] if c else "Caja"
            self.estado.config(text=f"○ {nombre} CERRADA — elija al cajero responsable y ábrala", foreground=ROJO)
            r = {k: 0 for k in self.lbls}
            self.lbl_info.config(text="Caja cerrada: nadie puede cobrar en ella hasta que se abra.")
        self.res = r
        for k, l in self.lbls.items():
            l.config(text=soles(r.get(k, 0)))

        # Apertura: el supervisor elige a quién; el cajero solo se la abre a sí mismo
        self.responsables = {}
        for p in sv.responsables_posibles(self.conn, self.app.id_tienda):
            if self.propio and p["id"] != mi_id:
                continue
            ocupado = f" — ya tiene {p['caja_abierta']}" if p["caja_abierta"] else ""
            self.responsables[f"{p['nombre']} · {p['rol'].title()} ({p['username']}){ocupado}"] = p
        self.cb_resp.config(values=list(self.responsables))
        if self.cb_resp.get() not in self.responsables:
            libre = next((k for k, p in self.responsables.items() if not p["caja_abierta"]), "")
            self.cb_resp.set(libre)
        self.cb_resp.config(state="readonly" if self.supervisa else "disabled")
        abierta = bool(self.turno)
        puede_operar = abierta and (self.supervisa or self.turno["id_usuario"] == mi_id)
        self.btn_abrir.config(state="disabled" if abierta or not c else "normal",
                              text=f"Abrir {c['nombre']}" if c else "Abrir caja")
        self.lbl_abrir.config(text="Esta caja ya está abierta. Para cambiar de responsable, ciérrela con su arqueo y "
                                   "ábrala de nuevo." if abierta else
                              ("Usted abre la caja a nombre de la persona elegida y queda registrado que la abrió."
                               if self.supervisa else "La caja quedará a su nombre."))
        # Caja cerrada: solo el formulario de apertura. Caja abierta: egresos y reporte parcial.
        for w in (self.f_abrir, self.f_egreso, self.f_acc):
            w.pack_forget()
        if abierta:
            self.f_egreso.pack(fill="x")
            self.f_acc.pack(fill="x", pady=(10, 0))
        else:
            self.f_abrir.pack(fill="x")
        for w in (self.btn_egreso, self.btn_cerrar):
            w.config(state="normal" if puede_operar else "disabled")
        self.btn_parcial.config(state="normal" if abierta else "disabled")
        self.lbl_caja_arqueo.config(text=(f"{c['nombre']} · turno N.° {self.turno['id']} · responsable {c['responsable']}"
                                          if abierta else "Seleccione una caja abierta para hacer el arqueo"))
        self.lbl_teorico.config(text=f"Saldo teórico en efectivo: {soles(r.get('efectivo_teorico', 0))}")
        self.recalcular()
        self._cargar_historial()
        self.cb_mv_caja.config(values=["Todas las cajas"] + [c["nombre"] for c in self.cajas.values()])
        if not self.cb_mv_caja.get():
            self.cb_mv_caja.set("Todas las cajas")
        self.cargar_movimientos()

    def _cargar_historial(self):
        filas = rp.turnos(self.conn, "2000-01-01", "2999-12-31", self.app.usuario["id"] if self.propio else None,
                          self.app.id_tienda, 60)
        self.hist.cargar([(f["id"], f["caja"], f["cajero"], f["abierto_por"] or f["cajero"], f["fecha_apertura"][:16],
                           f["cerrado_por"] or "—", (f["fecha_cierre"] or "ABIERTO")[:16], f["n_ventas"],
                           soles(f["total_ventas"]),
                           soles(f["efectivo_contado"]) if f["estado"] == "CERRADO" else "—",
                           soles(f["diferencia"]) if f["estado"] == "CERRADO" else "—", f["justificacion"] or "")
                          for f in filas],
                         etiquetas=lambda f: "alerta" if f[10] not in ("S/ 0.00", "S/ -0.00", "—") else None)

    def _filtro_movimientos(self) -> dict:
        nombre = self.cb_mv_caja.get()
        id_caja = next((k for k, c in self.cajas.items() if c["nombre"] == nombre), None)
        return {"desde": self.mv_desde.get().strip(), "hasta": self.mv_hasta.get().strip(),
                "id_usuario": self.app.usuario["id"] if self.propio else None,
                "id_tienda": self.app.id_tienda, "id_caja": id_caja}

    def cargar_movimientos(self):
        p = self._filtro_movimientos()
        try:
            filas = rp.movimientos(self.conn, p["desde"], p["hasta"], p["id_usuario"], p["id_tienda"], p["id_caja"], 2000)
        except Exception as exc:  # fechas mal escritas
            error("Movimientos de caja", f"Revise las fechas (AAAA-MM-DD): {exc}")
            return
        self.mov.cargar([(f["fecha"][:16], f["caja"], f["turno"], rp.TIPO_MOV[f["tipo"]], f["detalle"],
                          f["responsable"], f["registro"], soles(f["monto"])) for f in reversed(filas)],
                        etiquetas=lambda f: "alerta" if "FALTANTE" in f[4] else None)

    # ------------------------------------------------------------------ acciones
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
        if not getattr(self, "turno", None):
            self.lbl_dif.config(text="", foreground=AZUL)
            return
        dif = round(total - self.res.get("efectivo_teorico", 0), 2)
        txt = "CUADRA" if abs(dif) < 0.01 else ("SOBRANTE" if dif > 0 else "FALTANTE")
        self.lbl_dif.config(text=f"DIFERENCIA: {soles(dif)}  {txt}",
                            foreground=VERDE if txt == "CUADRA" else (AZUL if dif > 0 else ROJO))

    def abrir(self):
        p = self.responsables.get(self.cb_resp.get())
        if not p:
            error("Abrir caja", "Elija al cajero(a) responsable de la caja.")
            return
        c = self.cajas[self.id_caja]
        try:
            monto = float(self.apertura.get())
        except ValueError:
            error("Abrir caja", "Escriba el fondo inicial con números (por ejemplo 200.00).")
            return
        if p["id"] != self.app.usuario["id"] and not preguntar(
                "Abrir caja", f"¿Abrir {c['nombre']} a nombre de {p['nombre']} con un fondo de {soles(monto)}?\n\n"
                              f"Quedará registrado que usted ({self.app.usuario['nombre']}) la abrió."):
            return
        try:
            sv.abrir_turno(self.conn, self.app.id_tienda, p["id"], monto, id_caja=self.id_caja,
                           abierto_por=self.app.usuario["id"])
        except sv.ErrorNegocio as exc:
            error("Abrir caja", str(exc))
            return
        self.refrescar()

    def egreso(self):
        if not self.turno:
            error("Caja", "La caja seleccionada no está abierta.")
            return
        try:
            sv.registrar_egreso(self.conn, self.turno["id"], self.concepto.get(), float(self.monto_eg.get()),
                                id_usuario=self.app.usuario["id"])
        except (sv.ErrorNegocio, ValueError) as exc:
            error("Caja", str(exc))
            return
        self.monto_eg.set("0.00")
        self.refrescar()

    def cerrar(self):
        if not self.turno:
            error("Caja", "La caja seleccionada no está abierta.")
            return
        c = self.cajas[self.id_caja]
        if not preguntar("Cierre de caja", f"¿Cerrar {c['nombre']} (responsable: {c['responsable']}) con el arqueo "
                                           "ingresado?"):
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
            error("Reporte de turno", "La caja seleccionada no está abierta.")
            return
        mostrar_reporte(self, self.app, "turno", id_turno=self.turno["id"])

    def reporte_movimientos(self):
        p = self._filtro_movimientos()
        mostrar_reporte(self, self.app, "movimientos", **p)
