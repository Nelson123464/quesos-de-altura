"""
tests/test_sistema.py — Pruebas automáticas del Sistema Integral de Ventas de Quesos de Altura S.A.C.

Ejecutar desde la carpeta del proyecto:
    python -m unittest discover -s tests -v

Cada prueba trabaja sobre una base de datos TEMPORAL creada desde cero (nunca toca data/quesos_altura.db).
"""
from __future__ import annotations

import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from openpyxl import load_workbook  # noqa: E402

import config  # noqa: E402
import database as db  # noqa: E402
import excel_automation as ea  # noqa: E402
import services as sv  # noqa: E402

PRECIO = 67.50          # Queso Paria 1 kg y 500 g en la prueba (precio de lista con IGV)
INSUMOS = [("INS-LECHE", "LITRO", 1.20, 3000), ("INS-CUAJO", "LOTE", 45.0, 10), ("INS-SAL", "KG", 1.50, 50),
           ("INS-ESPORAS", "SOBRE", 30.0, 5), ("INS-BOLSA", "UNIDAD", 0.35, 100), ("INS-ETIQUETA", "UNIDAD", 0.12, 100),
           ("INS-GAS", "BALON", 48.0, 5)]


class BaseTemporal(unittest.TestCase):
    """
    BD mínima: Queso Paria en 2 presentaciones + 7 insumos, 1 proveedor, vendedor, cajero y gerente.
    Compra los insumos, produce 10 piezas de 1 kg y 1 pieza de 500 g en la planta y abre caja.
    """

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self._errores_original = config.ERRORES_DIR
        config.ERRORES_DIR = self.dir            # los reportes de rechazo de las pruebas van a la carpeta temporal
        self.conn = db.inicializar(self.dir / "prueba.db")
        sv.crear_usuario(self.conn, "cajero", "Cajero Prueba", "x", "CAJERO", "PUN", cargo="Cajero")
        sv.crear_usuario(self.conn, "vend", "Vendedora Prueba", "x", "VENDEDOR", "PUN", cargo="Vendedora", meta=100)
        sv.crear_usuario(self.conn, "jefe", "Gerente Prueba", "clave", "GERENTE", "PUN", cargo="Gerente")
        self.u = self.conn.execute("SELECT id FROM usuario WHERE username='cajero'").fetchone()[0]
        self.v = self.conn.execute("SELECT e.id FROM empleado e JOIN usuario u ON u.id=e.id_usuario "
                                   "WHERE u.username='vend'").fetchone()[0]
        self.t = self.conn.execute("SELECT id FROM tienda WHERE codigo='PUN'").fetchone()[0]
        self.t_jul = self.conn.execute("SELECT id FROM tienda WHERE codigo='FER'").fetchone()[0]
        self.ruc_prov = db.completar_ruc("2060145872")
        with db.transaccion(self.conn):
            self.conn.execute("INSERT INTO categoria (nombre, linea) VALUES ('Quesos prensados','Base')")
            self.conn.execute("INSERT INTO categoria (nombre, linea) VALUES ('Insumos de producción','Insumos')")
            self.conn.execute("INSERT INTO producto (codigo, nombre, id_categoria) VALUES ('QPA001','Queso Paria',1)")
            self.conn.execute("INSERT INTO variante (id_producto, sku, presentacion, variedad, precio_venta, stock_minimo) "
                              "VALUES (1,'QPA001-1KG-CLASICO','1KG','Clásico',?,2)", (PRECIO,))
            self.conn.execute("INSERT INTO variante (id_producto, sku, presentacion, variedad, precio_venta, stock_minimo) "
                              "VALUES (1,'QPA001-500G-CLASICO','500G','Clásico',?,2)", (PRECIO,))
            for i, (sku, unidad, costo, _q) in enumerate(INSUMOS, 2):
                self.conn.execute("INSERT INTO producto (codigo, nombre, id_categoria) VALUES (?, ?, 2)",
                                  (f"INS{i:03d}", sku))
                self.conn.execute("INSERT INTO variante (id_producto, sku, presentacion, variedad, precio_venta, "
                                  "stock_minimo) VALUES (?, ?, ?, 'Estándar', ?, 1)", (i, sku, unidad, costo))
            self.conn.execute("INSERT INTO proveedor (ruc, razon_social) VALUES (?, 'Cooperativa Prueba')",
                              (self.ruc_prov,))
        sv.registrar_compra(self.conn, 1, self.t, "F001-1",
                            [{"id_variante": self.id_sku(s), "cantidad": q, "costo_unit": c} for s, _u, c, q in INSUMOS])
        sv.registrar_produccion(self.conn, 1, 10)       # 10 kg → 125 L de leche
        sv.registrar_produccion(self.conn, 2, 1)        # 0.5 kg → 6.25 L (se redondea a 7)
        self.turno = sv.abrir_turno(self.conn, self.t, self.u, 100.0)

    def tearDown(self):
        config.ERRORES_DIR = self._errores_original
        self.conn.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def id_sku(self, sku: str) -> int:
        return self.conn.execute("SELECT id FROM variante WHERE sku = ?", (sku,)).fetchone()[0]

    def contar(self, tabla: str) -> int:
        return self.conn.execute(f"SELECT COUNT(*) FROM {tabla}").fetchone()[0]

    def stock(self, id_var: int, id_tienda: int | None = None) -> int:
        f = self.conn.execute("SELECT cantidad FROM stock WHERE id_variante=? AND id_tienda=?",
                              (id_var, id_tienda or self.t)).fetchone()
        return f[0] if f else 0


class TestReglaDeOro(BaseTemporal):
    def test_venta_actualiza_todo_en_una_transaccion(self):
        kardex0, caja0 = self.contar("movimiento_inv"), self.contar("movimiento_caja")
        res = sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                                 items=[{"id_variante": 1, "cantidad": 2}], pagos={"EFECTIVO": 140.0})
        self.assertEqual(self.stock(1), 8, "el stock debe bajar en 2 piezas")
        self.assertEqual(self.contar("movimiento_inv"), kardex0 + 1, "1 salida en el kardex")
        self.assertGreaterEqual(self.contar("movimiento_caja"), caja0 + 1, "al menos 1 ingreso en caja")
        self.assertEqual(res["comprobante"], "B001-00000001", "primer correlativo de la serie B001")
        self.assertEqual(res["total"], 135.0)
        self.assertEqual(res["vuelto"], 5.0)
        self.assertGreater(res["comision_venta"], 0)
        com = self.conn.execute("SELECT total_comision FROM comision_calc WHERE id_empleado=?", (self.v,)).fetchone()[0]
        self.assertGreater(com, 0, "la comisión del periodo se calcula")
        res2 = sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                                  items=[{"id_variante": 1, "cantidad": 1}], pagos={"YAPE_PLIN": PRECIO})
        self.assertEqual(res2["comprobante"], "B001-00000002")

    def test_venta_sin_stock_no_deja_registros_parciales(self):
        antes = {t: self.contar(t) for t in ("venta", "venta_detalle", "pago", "comprobante", "movimiento_inv",
                                             "movimiento_caja")}
        with self.assertRaises(sv.ErrorNegocio):
            sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                               items=[{"id_variante": 1, "cantidad": 1}, {"id_variante": 2, "cantidad": 5}],
                               pagos={"EFECTIVO": 400.0})
        for t, n in antes.items():
            self.assertEqual(self.contar(t), n, f"ROLLBACK: {t} no debe cambiar")
        self.assertEqual(self.stock(1), 10)

    def test_caja_cerrada_bloquea_la_venta(self):
        sv.cerrar_turno(self.conn, self.turno, sv.desglosar_efectivo(100.0))
        with self.assertRaises(sv.ErrorNegocio) as ctx:
            sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                               items=[{"id_variante": 1, "cantidad": 1}], pagos={"EFECTIVO": PRECIO})
        self.assertIn("Caja cerrada", str(ctx.exception))
        self.assertEqual(self.contar("venta"), 0)

    def test_pago_insuficiente_y_tarjeta_excedida(self):
        with self.assertRaises(sv.ErrorNegocio):
            sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                               items=[{"id_variante": 1, "cantidad": 1}], pagos={"EFECTIVO": 50.0})
        with self.assertRaises(sv.ErrorNegocio):
            sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                               items=[{"id_variante": 1, "cantidad": 1}], pagos={"TARJETA": 80.0})

    def test_factura_exige_ruc_valido(self):
        with self.assertRaises(sv.ErrorNegocio):
            sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                               items=[{"id_variante": 1, "cantidad": 1}], pagos={"EFECTIVO": PRECIO},
                               tipo_comprobante="FACTURA")
        ruc = db.completar_ruc("2049999999")
        idc = sv.obtener_o_crear_cliente(self.conn, ruc, "Restaurante Prueba EIRL")
        res = sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                                 items=[{"id_variante": 1, "cantidad": 1}], pagos={"TRANSFERENCIA": PRECIO},
                                 tipo_comprobante="FACTURA", id_cliente=idc)
        self.assertTrue(res["comprobante"].startswith("F001-"))

    def test_descuento_mayor_30_requiere_supervisor(self):
        with self.assertRaises(sv.ErrorNegocio):
            sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                               items=[{"id_variante": 1, "cantidad": 1, "descuento": 30.0}], pagos={"EFECTIVO": PRECIO})
        self.assertTrue(sv.es_supervisor(self.conn, "jefe", "clave"))
        res = sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                                 items=[{"id_variante": 1, "cantidad": 1, "descuento": 30.0}], pagos={"EFECTIVO": 37.5},
                                 autorizado_supervisor=True)
        self.assertEqual(res["total"], 37.5)

    def test_precio_mayorista_no_pide_supervisor(self):
        """Canal mayorista: S/ 67.50 → S/ 47.25 por kg (30 %), sin clave de supervisor."""
        desc = sv.descuento_mayorista(self.conn, 1, 4)
        self.assertEqual(desc, 81.0)
        res = sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                                 items=[{"id_variante": 1, "cantidad": 4, "descuento": desc}],
                                 pagos={"TRANSFERENCIA": 189.0})
        self.assertEqual(res["total"], 189.0)   # 4 kg × S/ 47.25

    def test_insumo_no_se_vende(self):
        with self.assertRaises(sv.ErrorNegocio):
            sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                               items=[{"id_variante": self.id_sku("INS-LECHE"), "cantidad": 1}], pagos={"EFECTIVO": 5.0})

    def test_anulacion_devuelve_stock_y_emite_nota_de_credito(self):
        res = sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                                 items=[{"id_variante": 1, "cantidad": 3}], pagos={"EFECTIVO": 202.5})
        nc = sv.anular_venta(self.conn, res["id_venta"], "Pieza con defecto de maduración")
        self.assertTrue(nc["nota_credito"].startswith("BC01-"))
        self.assertEqual(self.stock(1), 10)
        com = self.conn.execute("SELECT total_comision FROM comision_calc WHERE id_empleado=?", (self.v,)).fetchone()[0]
        self.assertEqual(com, 0, "la comisión se recalcula al anular")


class TestProduccion(BaseTemporal):
    def test_produccion_descuenta_leche_e_insumos(self):
        leche, bolsas = self.stock(self.id_sku("INS-LECHE")), self.stock(self.id_sku("INS-BOLSA"))
        res = sv.registrar_produccion(self.conn, 1, 8)          # 8 kg
        self.assertEqual(res["consumo"]["INS-LECHE"], 100, "12.5 L por kg")
        self.assertEqual(self.stock(self.id_sku("INS-LECHE")), leche - 100)
        self.assertEqual(self.stock(self.id_sku("INS-BOLSA")), bolsas - 8, "una bolsa por pieza")
        self.assertEqual(self.stock(1), 18)
        cp = self.conn.execute("SELECT costo_promedio FROM variante WHERE id = 1").fetchone()[0]
        self.assertAlmostEqual(cp, config.COSTO_KG["Base"], places=3)
        self.assertNotIn("INS-ESPORAS", res["consumo"], "las esporas solo se usan en el queso azul")

    def test_leche_insuficiente_no_registra_nada(self):
        antes = {t: self.contar(t) for t in ("orden_produccion", "movimiento_inv")}
        with self.assertRaises(sv.ErrorNegocio) as ctx:
            sv.registrar_produccion(self.conn, 1, 500)          # 6,250 L: no hay tanta leche
        self.assertIn("INS-LECHE", str(ctx.exception))
        for t, n in antes.items():
            self.assertEqual(self.contar(t), n, f"ROLLBACK: {t} no debe cambiar")
        self.assertEqual(self.stock(1), 10)

    def test_reglas_de_compra_y_transferencia(self):
        with self.assertRaises(sv.ErrorNegocio):      # los quesos no se compran
            sv.registrar_compra(self.conn, 1, self.t, "F001-9", [{"id_variante": 1, "cantidad": 5, "costo_unit": 30}])
        with self.assertRaises(sv.ErrorNegocio):      # los insumos solo se reciben en la planta
            sv.registrar_compra(self.conn, 1, self.t_jul, "F001-9",
                                [{"id_variante": self.id_sku("INS-GAS"), "cantidad": 1, "costo_unit": 48}])
        sv.transferir_stock(self.conn, 1, self.t, self.t_jul, 4)
        self.assertEqual((self.stock(1), self.stock(1, self.t_jul)), (6, 4))


class TestAccesos(BaseTemporal):
    """Jerarquía, códigos de acceso y cuenta de prueba de solo lectura."""

    def test_gerente_real_y_cuenta_de_prueba_con_el_mismo_usuario(self):
        sv.crear_usuario(self.conn, "gerente", "Gerente Real", "Real#Prueba26", "GERENTE", "PUN", cargo="Gerente")
        sv.crear_usuario(self.conn, "gerente", "Gerente Prueba", "gerente123", "GERENTE", "PUN", solo_lectura=True)
        real = sv.autenticar(self.conn, "gerente", "Real#Prueba26")
        prueba = sv.autenticar(self.conn, "gerente", "gerente123")
        self.assertEqual((real["solo_lectura"], prueba["solo_lectura"]), (0, 1))
        self.assertIsNone(sv.autenticar(self.conn, "gerente", "otra"))
        self.assertFalse(sv.es_supervisor(self.conn, "gerente", "gerente123"), "la prueba no autoriza descuentos")

    def test_cuenta_de_prueba_no_puede_modificar(self):
        db.modo_solo_lectura(self.conn, True)
        with self.assertRaises(sv.ErrorNegocio):
            sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                               items=[{"id_variante": 1, "cantidad": 1}], pagos={"EFECTIVO": PRECIO})
        with self.assertRaises(sv.ErrorNegocio):
            sv.registrar_produccion(self.conn, 1, 1)
        with self.assertRaises(sqlite3.OperationalError):
            self.conn.execute("UPDATE variante SET precio_venta = 1 WHERE id = 1")
        db.modo_solo_lectura(self.conn, False)
        self.assertEqual(self.stock(1), 10)

    def test_personal_con_codigo_de_acceso(self):
        res = sv.crear_personal(self.conn, "cajera.maria", "María Quispe Flores", "CAJERO", "PUN")
        self.assertRegex(res["codigo"], r"^\d{6}$")
        u = sv.autenticar(self.conn, "cajera.maria", res["codigo"])
        self.assertEqual(u["rol"], "CAJERO")
        nuevo = sv.regenerar_codigo(self.conn, res["id"])
        self.assertIsNone(sv.autenticar(self.conn, "cajera.maria", res["codigo"]), "el código anterior deja de servir")
        self.assertIsNotNone(sv.autenticar(self.conn, "cajera.maria", nuevo))
        sv.cambiar_estado_usuario(self.conn, res["id"], False)
        self.assertIsNone(sv.autenticar(self.conn, "cajera.maria", nuevo), "un usuario inactivo no ingresa")
        with self.assertRaises(sv.ErrorNegocio):
            sv.crear_personal(self.conn, "cajera.maria", "Otra Persona", "CAJERO", "PUN")

    def test_encargado_autoriza_y_cajero_no(self):
        enc = sv.crear_personal(self.conn, "encargado.ana", "Ana Ticona Ramos", "ENCARGADO", "PUN")
        caj = sv.crear_personal(self.conn, "cajero.luis", "Luis Apaza Coaquira", "CAJERO", "PUN")
        self.assertTrue(sv.es_supervisor(self.conn, "encargado.ana", enc["codigo"]))
        self.assertFalse(sv.es_supervisor(self.conn, "cajero.luis", caj["codigo"]))
        self.assertGreater(config.JERARQUIA["GERENTE"], config.JERARQUIA["ENCARGADO"])
        self.assertGreater(config.JERARQUIA["ENCARGADO"], config.JERARQUIA["CAJERO"])
        self.assertIn("Personal", config.PERMISOS["GERENTE"])
        self.assertNotIn("Personal", config.PERMISOS["ENCARGADO"])
        self.assertNotIn("Reportes", config.PERMISOS_PRUEBA)


class TestClientesYGestion(BaseTemporal):
    """Autocompletado de clientes, preselección editable y procesos del gerente."""

    def test_autocompletado_e_historial_del_cliente(self):
        ruc = db.completar_ruc("2049999999")
        idc = sv.obtener_o_crear_cliente(self.conn, ruc, "Restaurante Mirador del Lago", "951000111",
                                         segmento="Restaurantes de autor", canal="Venta directa")
        sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                           items=[{"id_variante": 1, "cantidad": 2}], pagos={"TRANSFERENCIA": 135.0},
                           tipo_comprobante="FACTURA", id_cliente=idc)
        por_nombre = sv.buscar_clientes(self.conn, "mira")
        por_doc = sv.buscar_clientes(self.conn, ruc[:5])
        self.assertEqual(por_nombre[0]["id"], idc, "sugiere por parte del nombre")
        self.assertEqual(por_doc[0]["id"], idc, "sugiere por el inicio del RUC")
        self.assertEqual(por_nombre[0]["segmento"], "Restaurantes de autor")
        self.assertEqual(sv.buscar_clientes(self.conn, "m"), [], "con 1 letra todavía no sugiere")
        h = sv.historial_cliente(self.conn, idc)
        self.assertEqual((h["compras"], h["ultimo_pedido"][0]["cantidad"]), (1, 2), "último pedido para repetirlo")

    def test_preseleccion_editable_se_guarda(self):
        dni = "45678912"
        idc = sv.obtener_o_crear_cliente(self.conn, dni, "Quispe Rosa", "900000000")
        mismo = sv.obtener_o_crear_cliente(self.conn, dni, "Quispe Mamani Rosa", "987654321", ciudad="Juli",
                                           canal="Mayorista")
        c = self.conn.execute("SELECT * FROM cliente WHERE id = ?", (idc,)).fetchone()
        self.assertEqual(mismo, idc, "no se duplica el cliente")
        self.assertEqual((c["nombre"], c["telefono"], c["ciudad"], c["canal"]),
                         ("QUISPE MAMANI ROSA", "987654321", "Juli", "Mayorista"))

    def test_reposicion_de_alertas_compra_y_produce(self):
        sug = sv.sugerencias_reposicion(self.conn)
        self.assertTrue(any(s["sku"] == "QPA001-500G-CLASICO" and s["accion"] == "PRODUCCION" for s in sug),
                        "1 pieza con mínimo 2 → producir")
        r = sv.reponer_alertas(self.conn)
        self.assertGreaterEqual(r["ordenes_produccion"], 1)
        self.assertGreaterEqual(self.stock(2), 3, "queda en el doble del mínimo o más")

    def test_cierre_mensual_y_calidad_de_datos(self):
        sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                           items=[{"id_variante": 1, "cantidad": 2}], pagos={"EFECTIVO": 135.0})
        periodo = db.ahora()[:7]
        c = sv.cierre_mensual(self.conn, periodo)
        self.assertEqual(c["ventas_cobradas"], 135.0)
        self.assertAlmostEqual(c["flujo_neto"], c["ventas_cobradas"] - sum(c["egresos"].values()), places=2)
        self.assertGreater(c["suero_litros"], 0, "la producción genera suero")
        controles = {x["control"]: x["estado"] for x in sv.calidad_datos(self.conn)}
        self.assertEqual(controles["Kardex = stock"], "OK")
        self.assertEqual(controles["Base + IGV = total"], "OK")


class TestIntegridad(BaseTemporal):
    def test_kardex_es_inmutable(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("UPDATE movimiento_inv SET cantidad = 99 WHERE id = 1")
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("DELETE FROM movimiento_inv WHERE id = 1")

    def test_stock_no_puede_ser_negativo(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("UPDATE stock SET cantidad = -1 WHERE id_variante = 1")

    def test_base_mas_igv_igual_total(self):
        for precio in (67.5, 34.4, 42.5, 0.1, 1234.56):
            base, igv = db.calcular_igv(precio)
            self.assertAlmostEqual(base + igv, round(precio, 2), places=2)
        for i in range(1, 6):
            sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                               items=[{"id_variante": 1, "cantidad": 1, "descuento": round(i * 1.37, 2)}],
                               pagos={"EFECTIVO": 100.0})
        malos = self.conn.execute("SELECT COUNT(*) FROM comprobante WHERE abs(base_imponible + igv - total) > 0.005"
                                  ).fetchone()[0]
        self.assertEqual(malos, 0)

    def test_costo_promedio_ponderado(self):
        # Quedan 2,868 L a S/ 1.20 (3,000 − 125 − 7); se compran 2,868 L a S/ 1.30 → promedio S/ 1.25
        leche = self.id_sku("INS-LECHE")
        self.assertEqual(self.stock(leche), 2868)
        sv.registrar_compra(self.conn, 1, self.t, "F001-2", [{"id_variante": leche, "cantidad": 2868, "costo_unit": 1.30}])
        cp = self.conn.execute("SELECT costo_promedio FROM variante WHERE id = ?", (leche,)).fetchone()[0]
        self.assertAlmostEqual(cp, 1.25, places=4)

    def test_validadores_dni_ruc(self):
        self.assertTrue(db.validar_dni("04512345"))
        self.assertFalse(db.validar_dni("4512345"))
        self.assertTrue(db.validar_ruc(db.completar_ruc("2060145872")))
        self.assertFalse(db.validar_ruc("20601458720"))

    def test_arqueo_con_diferencia_exige_justificacion(self):
        with self.assertRaises(sv.ErrorNegocio):
            sv.cerrar_turno(self.conn, self.turno, {100: 1, 10: 1})
        r = sv.cerrar_turno(self.conn, self.turno, {100: 1, 10: 1}, "Sobrante: cliente no esperó vuelto")
        self.assertEqual(r["diferencia"], 10.0)


class TestExcel(BaseTemporal):
    def _archivo_compras(self, nombre: str, filas: list[list]) -> Path:
        from openpyxl import Workbook
        wb = Workbook()
        wb.remove(wb.active)
        ea.hoja_plantilla_compras(wb, self.conn, "Compras", filas)
        ruta = self.dir / nombre
        wb.save(ruta)
        return ruta

    def test_importacion_valida_rechaza_y_no_duplica(self):
        ruc, sal = self.ruc_prov, self.id_sku("INS-SAL")
        sal0 = self.stock(sal)
        ruta = self._archivo_compras("compras_prueba.xlsx", [
            ["2026-12-01", ruc, "F009-1", "PUN", "INS-SAL", 5, "1,50"],             # válida (coma decimal)
            ["2026-12-01", ruc, "F009-1", "PUN", "INS-SAL", 5, 1.5],                # duplicada
            ["2026-12-01", ruc, "F009-1", "PUN", "NO-EXISTE", 5, 1.5],              # SKU inexistente
            ["2026-12-01", ruc, "F009-1", "PUN", "INS-CUAJO", -2, 45],              # cantidad negativa
            ["2026-12-01", "20601458720", "F009-2", "PUN", "INS-GAS", 2, 48],       # RUC inválido
            ["2026-12-01", ruc, "F009-1", "PUN", "QPA001-1KG-CLASICO", 5, 30],      # queso comprado
            ["2026-12-01", ruc, "F009-1", "FER", "INS-GAS", 1, 48],                 # insumo fuera de planta
        ])
        res = ea.importar_compras(self.conn, ruta)
        self.assertEqual((res["leidas"], res["insertadas"], res["rechazadas"]), (7, 1, 6))
        self.assertEqual(self.stock(sal), sal0 + 5)
        self.assertTrue(Path(res["archivo_errores"]).exists())
        n_mov = self.contar("movimiento_inv")
        res2 = ea.importar_compras(self.conn, ruta)
        self.assertTrue(res2["duplicado"], "el mismo archivo no se importa dos veces")
        self.assertEqual(self.contar("movimiento_inv"), n_mov)

    def test_lectura_csv_punto_y_coma_latin1(self):
        gas = self.id_sku("INS-GAS")
        gas0 = self.stock(gas)
        ruta = self.dir / "compras.csv"
        ruta.write_bytes("fecha;ruc_proveedor;documento;tienda;sku;cantidad;costo_unitario\n"
                         f"01/12/2026;{self.ruc_prov};F010-1;PUN;INS-GAS;3;S/ 48,90\n".encode("latin-1"))
        res = ea.importar_compras(self.conn, ruta)
        self.assertEqual(res["insertadas"], 1)
        self.assertEqual(self.stock(gas), gas0 + 3)

    def test_numeros_y_fechas(self):
        self.assertEqual(ea.a_numero("S/ 1,234.50"), 1234.5)
        self.assertEqual(ea.a_numero("45,50"), 45.5)
        self.assertEqual(ea.a_numero("1.234,50"), 1234.5)
        self.assertIsNone(ea.a_numero("abc"))
        self.assertEqual(ea.a_fecha("01/12/2026"), "2026-12-01 00:00:00")

    def test_reporte_tiene_todas_las_hojas_y_formulas(self):
        for _ in range(3):
            sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                               items=[{"id_variante": 1, "cantidad": 1}], pagos={"EFECTIVO": PRECIO})
        hoy = db.ahora()[:10]
        ruta = ea.generar_reporte_gerencial(self.conn, hoy, hoy, self.dir / "reporte.xlsx")
        wb = load_workbook(ruta)
        esperadas = {"Resumen", "Diario", "Mensual", "Anual", "Registro_Ventas", "Kardex", "Stock_Critico",
                     "Rotacion", "Vendedores", "Clientes_RFM", "Produccion"}
        self.assertTrue(esperadas <= set(wb.sheetnames))
        formulas = sum(1 for ws in wb for fila in ws.iter_rows() for c in fila
                       if isinstance(c.value, str) and c.value.startswith("="))
        self.assertGreater(formulas, 20)
        self.assertTrue(str(wb["Registro_Ventas"]["I10"].value or wb["Registro_Ventas"].cell(
            wb["Registro_Ventas"].max_row, 9).value).startswith("="))

    def test_exportacion_dta_ida_y_vuelta(self):
        sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                           items=[{"id_variante": 1, "cantidad": 2}], pagos={"EFECTIVO": 135.0})
        hoy = db.ahora()[:10]
        ruta = ea.exportar_dataset_dta(self.conn, hoy, hoy, self.dir / "panel.dta")
        datos, etiquetas = ea.leer_dta(ruta)
        self.assertEqual(int(datos["unidades"].sum()), 2)
        self.assertAlmostEqual(float(datos["kg"].sum()), 2.0)
        self.assertIn("kg", etiquetas)


if __name__ == "__main__":
    unittest.main(verbosity=2)
