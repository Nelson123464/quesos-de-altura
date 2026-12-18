"""
tests/test_ml.py — Pruebas del módulo de Machine Learning (Semana 16).

Garantizan las reglas de oro del módulo: partición temporal sin fuga de información, reproducibilidad, comparación
contra la línea base, recuperación de patrones conocidos y SOLO LECTURA de la base de datos.
Trabajan sobre una base de demostración TEMPORAL (semilla 2026), nunca sobre data/quesos_altura.db.
"""
from __future__ import annotations

import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402
import ml_quesos as ml  # noqa: E402
import semilla  # noqa: E402


class TestML(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp())
        ruta = cls.dir / "demo.db"
        semilla.crear_base_demo(forzar=True, ruta=ruta, verbose=False).close()
        # conexión de SOLO LECTURA: si algún código del módulo intentara escribir, SQLite lanzaría un error
        cls.conn = sqlite3.connect(f"file:{ruta}?mode=ro", uri=True)
        cls.conn.row_factory = sqlite3.Row
        ml.CARPETA_FIGURAS = cls.dir / "graficos"
        cls.reportes_antes, config.REPORTES_DIR = config.REPORTES_DIR, cls.dir / "reportes"
        cls.panel = ml.dataset_demanda(cls.conn)
        cls.dem = ml.entrenar_demanda(cls.conn, graficos=False)
        cls.seg = ml.segmentar_clientes(cls.conn, graficos=False)
        cls.rec = ml.entrenar_recompra(cls.conn, graficos=False)

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()
        ml.CARPETA_FIGURAS = None
        config.REPORTES_DIR = cls.reportes_antes
        shutil.rmtree(cls.dir, ignore_errors=True)

    # ---------------------------------------------------------------- auditoría
    def test_auditoria_cifras_de_la_base(self):
        a = ml.auditar_datos(self.conn)
        self.assertEqual(a["cifras"]["ventas"], self.conn.execute("SELECT COUNT(*) FROM venta").fetchone()[0])
        self.assertEqual({m[4] for m in a["modulos"]}, {"APTO", "PARCIAL", "NO APTO"})

    def test_kilos_por_presentacion(self):
        self.assertEqual(ml._kg("1KG"), 1.0)
        self.assertEqual(ml._kg("250G"), 0.25)
        self.assertEqual(ml._kg("150G"), 0.15)

    # ---------------------------------------------------------------- escenario 1
    def test_panel_sin_vacios_y_con_3_series(self):
        self.assertFalse(self.panel[ml.VARIABLES_DEMANDA].isna().any().any())
        self.assertEqual(self.panel.groupby(["tienda", "canal"]).ngroups, 3)

    def test_rezagos_usan_solo_el_pasado(self):
        """El rezago_7 de cada día es exactamente la venta de 7 días antes en la misma serie (sin fuga)."""
        s = self.panel[(self.panel.tienda == "PUN") & (self.panel.canal == "Empresas")].sort_values("dia")
        self.assertTrue((s["rezago_7"].iloc[7:].values == s["kg"].iloc[:-7].values).all())
        mm = s["kg"].shift(1).rolling(28).mean()
        self.assertAlmostEqual(float(s["media_28"].iloc[40]), float(mm.iloc[40]))

    def test_particion_temporal(self):
        dias = self.dem.predicciones["dia"]
        corte = self.dem.metricas.attrs["corte"]
        self.assertTrue((dias >= corte).all())
        self.assertEqual(corte, ml.pd.Timestamp("2026-08-01"))         # demo ene–nov: se evalúa ago–nov
        self.assertEqual(self.dem.metricas.attrs["dias_prueba"], dias.nunique())

    def test_mejor_modelo_supera_linea_base(self):
        m = self.dem.metricas.set_index("Modelo")["MAE"]
        self.assertLess(min(m.drop(ml.BASE)), m[ml.BASE])
        self.assertNotEqual(ml.mejor_modelo(self.dem), ml.BASE)

    def test_reproducible(self):
        otra = ml.entrenar_demanda(self.conn, graficos=False)
        for k in (1, 2, 3):
            self.assertEqual(round(otra.metricas.loc[k, "MAE"], 6), round(self.dem.metricas.loc[k, "MAE"], 6))

    def test_estacionalidad_recuperada(self):
        e = self.dem.estacionalidad
        self.assertGreater(e["Base_estimado"].corr(e["Base_verdadero"]), 0.6)
        self.assertGreater(e["Azul_estimado"].corr(e["Azul_verdadero"]), 0.6)

    def test_pronostico_y_litros_de_leche(self):
        p = ml.pronosticar(self.conn, 2, ml.mejor_modelo(self.dem))
        self.assertEqual(len(p), 2 * len(ml.SERIES))
        self.assertTrue((p["kg_pronosticados"] >= 0).all())
        for x in p.itertuples():
            self.assertAlmostEqual(x.litros_leche, round(x.kg_pronosticados * ml.LITROS_POR_KG), delta=7)
            self.assertAlmostEqual(x.kg_base + x.kg_azul, x.kg_pronosticados, delta=0.11)

    # ---------------------------------------------------------------- escenario 2
    def test_kmeans_recupera_los_segmentos(self):
        self.assertGreaterEqual(self.seg["ari"], 0.9)
        self.assertEqual(self.seg["aciertos"], self.seg["total"])
        self.assertLess(self.seg["ari_todas_las_variables"], self.seg["ari"])   # más variables no siempre es mejor

    # ---------------------------------------------------------------- escenario 3
    def test_recompra_sin_fuga(self):
        d = self.rec["dataset"]
        self.assertTrue((d["recencia_dias"] >= 1).all())       # la última compra siempre es ANTERIOR al corte
        self.assertTrue(set(d["compra_proximos_30d"]) <= {0, 1})
        ultima = ml.pd.Timestamp(self.conn.execute("SELECT MAX(fecha) FROM venta").fetchone()[0][:10])
        # la ventana de 30 días de todo corte cabe completa dentro de los datos observados
        self.assertLessEqual(d["corte"].max() + ml.pd.Timedelta(days=ml.VENTANA_RECOMPRA), ultima + ml.pd.Timedelta(days=1))

    def test_logistica_mejor_que_azar(self):
        auc = self.rec["metricas"].set_index("Modelo").loc[ml.LOGISTICA, "AUC"]
        self.assertGreater(auc, 0.6)

    def test_valor_campana_coherente(self):
        v = ml.valor_campana(self.rec, costo_contacto=1.0, uplift=0.0, margen_compra=90)
        self.assertEqual(v["margen_incremental"], 0)
        self.assertLess(v["beneficio_neto"], 0)                # sin efecto incremental, la campaña solo cuesta

    def test_cortes_se_recalculan_con_datos_nuevos(self):
        """Si llegan meses nuevos, la ventana de prueba se corre sola: no hay fechas fijas en el código."""
        self.assertEqual(ml.corte_demanda(ml.pd.Timestamp("2027-03-15")), ml.pd.Timestamp("2026-12-01"))
        self.assertEqual(self.rec["cortes_test"], ml.CORTES_PRUEBA_RECOMPRA)

    def test_todas_las_variables_estan_descritas(self):
        for v in ml.VARIABLES_DEMANDA + ml.VARIABLES_SEGMENTO + ml.VARIABLES_RECOMPRA:
            self.assertIn(v, ml.DESCRIPCION_VARIABLES)

    # ---------------------------------------------------------------- integración
    def test_informe_pdf_e_historial(self):
        import ml_pdf
        r = ml.ejecutar_todo(self.conn)                               # con gráficos (van a la carpeta temporal)
        h1 = ml.registrar_corrida(r)
        h2 = ml.registrar_corrida(r)                                  # la misma corrida no se duplica
        self.assertEqual(len(h1), 1)
        self.assertEqual(len(h2), 1)
        self.assertEqual(h2[0]["variables_demanda"], len(ml.VARIABLES_DEMANDA))
        ruta = ml_pdf.guardar_informe(r, h2, "Prueba", self.dir)
        datos = ruta.read_bytes()
        self.assertTrue(datos.startswith(b"%PDF"))
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(str(ruta))
        texto = " ".join(pdf[i].get_textpage().get_text_range() for i in range(len(pdf)))
        for frase in ("Resumen ejecutivo", "litros de leche", "Historial de entrenamientos", "Ojo:", "Variables que usa"):
            self.assertIn(frase, texto)

    def test_libro_excel_con_formulas(self):
        import ml_excel
        from openpyxl import load_workbook
        r = ml.ejecutar_todo(self.conn, graficos=False)
        ruta = ml_excel.exportar_excel(r, self.dir)
        wb = load_workbook(ruta)
        self.assertIn("Leche_4_Semanas", wb.sheetnames)
        self.assertTrue(str(wb["Metricas_Demanda"]["B7"].value).startswith("=AVERAGE("))
        self.assertTrue(str(wb["Valor_Economico"]["B15"].value).startswith("="))


if __name__ == "__main__":
    unittest.main(verbosity=2)
