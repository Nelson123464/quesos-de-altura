"""
ui/dashboard.py — Dashboard gerencial (KPIs + gráficos matplotlib embebidos).

Evolución del "Control de Ventas" del prototipo: ahora compara día/mes/año contra el periodo
anterior, muestra margen bruto real (con costo promedio), rotación, ranking de vendedores,
medios de pago y segmentos RFM. Todos los cálculos vienen de analytics.py.
"""
from __future__ import annotations

import tkinter as tk
from datetime import timedelta
from tkinter import ttk

import pandas as pd
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

import analytics as an
from ui.comun import TarjetaKPI, boton, error, soles, titulo_vista

# Paleta de la marca (logo): corteza, queso, piedra, lago, pasto
AZUL, ROJO, GRIS, AMBAR, VERDE = "#7A4A22", "#D9A21B", "#B9AE9C", "#2E6E95", "#4E7D3A"


class VistaDashboard(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app, self.conn = app, app.conn
        titulo_vista(self, "Dashboard gerencial", "Indicadores para la toma de decisiones · cifras ancladas a la última "
                                                  "fecha con ventas")
        barra = ttk.Frame(self)
        barra.pack(fill="x", pady=(0, 8))
        self.fin = an.fecha_maxima(self.conn)
        for txt, modo in (("Día", "D"), ("Semana", "S"), ("Mes", "M"), ("Año", "A")):
            boton(barra, txt, lambda m=modo: self.rango(m), "secondary-outline").pack(side="left", padx=2)
        ttk.Label(barra, text="Desde").pack(side="left", padx=(12, 2))
        self.desde = tk.StringVar()
        ttk.Entry(barra, textvariable=self.desde, width=11).pack(side="left")
        ttk.Label(barra, text="Hasta").pack(side="left", padx=(6, 2))
        self.hasta = tk.StringVar()
        ttk.Entry(barra, textvariable=self.hasta, width=11).pack(side="left")
        boton(barra, "Aplicar", self.refrescar, "primary").pack(side="left", padx=6)
        self.lbl_periodo = ttk.Label(barra, foreground="#7A6F62")
        self.lbl_periodo.pack(side="right")

        tarjetas = ttk.Frame(self)
        tarjetas.pack(fill="x")
        self.kpi = {}
        for i, (k, t) in enumerate((("ventas", "Ventas (con IGV)"), ("kg", "Kg vendidos"), ("tickets", "Tickets"),
                                    ("ticket_promedio", "Ticket promedio"), ("margen_pct", "Margen bruto"),
                                    ("igv", "IGV del periodo"), ("stock", "Stock crítico"))):
            c = TarjetaKPI(tarjetas, t, 14)          # 7 tarjetas: cifra un poco menor para que no se corte
            c.grid(row=0, column=i, sticky="nsew", padx=3)
            tarjetas.columnconfigure(i, weight=1, uniform="kpi")
            self.kpi[k] = c

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, pady=8)
        self.figs = {}
        for nombre in ("Ventas", "Rotación", "Vendedores", "Pagos y categorías", "Clientes RFM"):
            f = ttk.Frame(self.nb)
            self.nb.add(f, text=f"  {nombre}  ")
            fig = Figure(figsize=(11, 4.2), dpi=90)
            canvas = FigureCanvasTkAgg(fig, master=f)
            canvas.get_tk_widget().pack(fill="both", expand=True)
            self.figs[nombre] = (fig, canvas)
        self.rango("M")

    def rango(self, modo: str):
        fin = self.fin
        ini = {"D": fin, "S": fin - timedelta(days=6), "M": fin.replace(day=1), "A": fin.replace(month=1, day=1)}[modo]
        self.desde.set(ini.isoformat())
        self.hasta.set(fin.isoformat())
        self.refrescar()

    def refrescar(self):
        try:
            d, h = pd.Timestamp(self.desde.get()), pd.Timestamp(self.hasta.get())
        except ValueError:
            error("Fechas", "Use el formato AAAA-MM-DD.")
            return
        with an.en_bloque(self.conn):           # la historia se descarga una vez para todos los gráficos
            self._pintar(d, h)

    def _pintar(self, d, h):
        k = an.kpis(self.conn, d, h)
        a, v = k["actual"], k["variacion"]
        self.lbl_periodo.config(text=f"Comparado con {k['periodo_anterior'][0]:%d/%m/%Y} – {k['periodo_anterior'][1]:%d/%m/%Y}")
        self.kpi["ventas"].actualizar(soles(a["ventas"]), v["ventas"])
        self.kpi["kg"].actualizar(f"{a['kg']:,.1f} kg", v["kg"])
        self.kpi["tickets"].actualizar(f"{a['tickets']:,}", v["tickets"])
        self.kpi["ticket_promedio"].actualizar(soles(a["ticket_promedio"]), v["ticket_promedio"])
        self.kpi["margen_pct"].actualizar(f"{a['margen_pct']:.1f}%", None, soles(a["margen"]))
        self.kpi["igv"].actualizar(soles(a["igv"]), None, "por declarar (Form. 621)")
        self.kpi["stock"].actualizar(str(k["stock_critico"]), None, "quesos e insumos ≤ mínimo")
        self._g_ventas(d, h)
        self._g_rotacion(d, h)
        self._g_vendedores(d, h)
        self._g_pagos(d, h)
        self._g_rfm()

    @staticmethod
    def _limpio(ax):
        ax.spines[["top", "right"]].set_visible(False)
        ax.tick_params(labelsize=8)

    def _g_ventas(self, d, h):
        fig, canvas = self.figs["Ventas"]
        fig.clear()
        ax = fig.add_subplot(121)
        dias = (h - d).days
        nivel = "D" if dias <= 62 else "M"
        s = an.serie_temporal(self.conn, d, h, nivel)
        s_ant = an.serie_temporal(self.conn, d - pd.DateOffset(years=1), h - pd.DateOffset(years=1), nivel)
        ax.plot(range(len(s)), s["ventas"], color=AZUL, marker="o", ms=3, lw=2, label="Periodo actual")
        if len(s_ant):
            ax.plot(range(len(s_ant)), s_ant["ventas"], color=GRIS, lw=1.5, ls="--", label="Mismo periodo año anterior")
        paso = max(1, len(s) // 8)
        ax.set_xticks(range(0, len(s), paso), [p[-5:] if nivel == "D" else p for p in s["periodo"]][::paso], rotation=30)
        ax.set_title("Ventas con IGV vs. año anterior", fontsize=10)
        ax.legend(fontsize=7, frameon=False)
        self._limpio(ax)
        ax2 = fig.add_subplot(122)
        comp = an.comparativo_anual_mensual(self.conn)
        meses = ["E", "F", "M", "A", "M", "J", "J", "A", "S", "O", "N", "D"]
        ancho = 0.8 / max(len(comp.columns), 1)
        for i, (anio, col) in enumerate(zip(comp.columns, (GRIS, ROJO, AZUL)[-len(comp.columns):])):
            ax2.bar([m + i * ancho for m in range(12)], comp[anio].reindex(range(1, 13)).fillna(0), width=ancho,
                    color=col, label=str(anio))
        ax2.set_xticks([m + ancho / 2 for m in range(12)], meses)
        ax2.set_title("Comparativo mensual por año (estacionalidad)", fontsize=10)
        ax2.legend(fontsize=7, frameon=False)
        self._limpio(ax2)
        fig.tight_layout()
        canvas.draw()

    def _g_rotacion(self, d, h):
        fig, canvas = self.figs["Rotación"]
        fig.clear()
        r = an.rotacion(self.conn, d - pd.Timedelta(days=89) if (h - d).days < 89 else d, h)
        top = r.head(10).iloc[::-1]
        baja = r[r["stock"] > 0].sort_values(["unidades", "dias_sin_venta"], ascending=[True, False]).head(10).iloc[::-1]
        ax = fig.add_subplot(121)
        ax.barh(top["sku"], top["unidades"], color=AZUL)
        ax.set_title("Top 10 — alta rotación (unidades, últimos 90 días o rango)", fontsize=9)
        self._limpio(ax)
        ax2 = fig.add_subplot(122)
        ax2.barh(baja["sku"], baja["stock"], color=AMBAR)
        ax2.set_title("Baja rotación con stock (candidatos a promoción)", fontsize=9)
        ax2.set_xlabel("Unidades en stock", fontsize=8)
        self._limpio(ax2)
        fig.tight_layout()
        canvas.draw()

    def _g_vendedores(self, d, h):
        fig, canvas = self.figs["Vendedores"]
        fig.clear()
        rk = an.ranking_vendedores(self.conn, d, h)
        ax = fig.add_subplot(111)
        if len(rk):
            x = range(len(rk))
            nombres = [n.split()[0] + " " + n.split()[1] for n in rk["vendedor"]]
            ax.bar([i - 0.27 for i in x], rk["ventas_netas"], 0.27, color=AZUL, label="Ventas netas")
            ax.bar(list(x), rk["margen"], 0.27, color=VERDE, label="Margen aportado")
            ax.bar([i + 0.27 for i in x], rk["comision"] * 10, 0.27, color=ROJO, label="Comisión ×10")
            ax.set_xticks(list(x), nombres)
            ax.legend(fontsize=8, frameon=False)
        ax.set_title("Ranking de vendedores: volumen, margen aportado y comisión", fontsize=10)
        self._limpio(ax)
        fig.tight_layout()
        canvas.draw()

    def _g_pagos(self, d, h):
        fig, canvas = self.figs["Pagos y categorías"]
        fig.clear()
        mp = an.medios_pago(self.conn, d, h)
        ax = fig.add_subplot(121)
        if len(mp):
            ax.pie(mp["monto"], labels=mp["forma_pago"].str.replace("_", "/").str.title(), autopct="%1.0f%%",
                   colors=[AZUL, ROJO, AMBAR, GRIS][:len(mp)], textprops={"fontsize": 8},
                   wedgeprops={"width": 0.45})
        ax.set_title("Participación por medio de pago", fontsize=10)
        cat = an.ventas_por(self.conn, d, h, "categoria").head(8).iloc[::-1]
        ax2 = fig.add_subplot(122)
        ax2.barh(cat["categoria"], cat["ventas"], color=AZUL)
        for i, (vt, mg) in enumerate(zip(cat["ventas"], cat["margen_pct"])):
            ax2.text(vt, i, f" {mg:.0f}%", va="center", fontsize=7, color=ROJO)
        ax2.set_title("Ventas por categoría (rojo = margen %)", fontsize=10)
        self._limpio(ax2)
        fig.tight_layout()
        canvas.draw()

    def _g_rfm(self):
        fig, canvas = self.figs["Clientes RFM"]
        fig.clear()
        r = an.rfm(self.conn)
        g = r.groupby("segmento").agg(clientes=("id_cliente", "count"), monto=("monto", "sum"))
        orden = [s for s in an.SEGMENTOS if s in g.index]
        g = g.loc[orden]
        ax = fig.add_subplot(121)
        ax.bar(g.index, g["clientes"], color=[VERDE, AZUL, AMBAR, "#E07B39", ROJO][:len(g)])
        ax.set_title("Clientes por segmento RFM", fontsize=10)
        self._limpio(ax)
        ax2 = fig.add_subplot(122)
        ax2.scatter(r["frecuencia"], r["monto"], c=r["R"], cmap="RdYlGn", s=40, edgecolor="#333", lw=0.3)
        ax2.set_xlabel("Frecuencia (compras)", fontsize=8)
        ax2.set_ylabel("Monto (S/)", fontsize=8)
        ax2.set_title("Frecuencia vs. monto (color = recencia R)", fontsize=10)
        self._limpio(ax2)
        fig.tight_layout()
        canvas.draw()
