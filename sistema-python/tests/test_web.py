"""
tests/test_web.py — Pruebas del servidor web (API + portal) y de los comprobantes con logo.

Levanta el servidor real en un puerto libre contra una base TEMPORAL (la de test_sistema.BaseTemporal):
cuenta de cliente, inicio de sesión del personal con las mismas claves/códigos, pedido web, confirmación que
crea la venta con comprobante, descarga del PDF, cuenta de prueba en solo lectura y CORS.
"""
from __future__ import annotations

import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import comprobante_pdf as cp  # noqa: E402
import config  # noqa: E402
import database as db  # noqa: E402
import servicios_web as sw  # noqa: E402
import services as sv  # noqa: E402
from servidor_web import crear_servidor  # noqa: E402
from test_sistema import BaseTemporal  # noqa: E402


class BaseWeb(BaseTemporal):
    def setUp(self):
        super().setUp()
        self._db_original = config.DB_PATH
        config.DB_PATH = self.dir / "prueba.db"
        # cuentas del personal: gerente real, cuenta de prueba y una cajera con código de acceso
        sv.crear_usuario(self.conn, "gerente", "Gerente Real", "Real#Prueba26", "GERENTE", "PUN", cargo="Gerente-administrador")
        sv.crear_usuario(self.conn, "gerente", "Gerente Prueba", "gerente123", "GERENTE", "PUN", solo_lectura=True)
        self.cajera = sv.crear_personal(self.conn, "cajera.web", "Cajera Web Prueba", "CAJERO", "PUN")
        self.srv = crear_servidor(0)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        assert self.srv.server_address[1] != config.WEB["puerto"], "las pruebas nunca usan el puerto del servidor real"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        config.DB_PATH = self._db_original
        super().tearDown()

    def llamar(self, ruta, cuerpo=None, token=None, metodo=None, cabeceras=None):
        datos = json.dumps(cuerpo).encode() if cuerpo is not None else None
        req = urllib.request.Request(self.base + ruta, data=datos, method=metodo or ("POST" if datos else "GET"))
        req.add_header("Content-Type", "application/json")
        if token:
            req.add_header("Authorization", "Bearer " + token)
        for k, v in (cabeceras or {}).items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                cuerpo = r.read()
                return r.status, (json.loads(cuerpo) if r.headers.get_content_type() == "application/json" else cuerpo), r.headers
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read() or b"{}"), e.headers


class TestServidorWeb(BaseWeb):
    def test_personal_entra_aunque_este_marcada_la_pestana_cliente(self):
        # La pestaña «Soy cliente» viene marcada: un usuario del personal (no es DNI/RUC) igual debe entrar
        st, r, _ = self.llamar("/api/login", {"tipo": "cliente", "doc": "gerente", "clave": "Real#Prueba26"})
        self.assertEqual(st, 200, r)
        self.assertEqual((r["perfil"]["tipo"], r["perfil"]["rol"], r["perfil"]["solo_lectura"]), ("PERSONAL", "GERENTE", False))
        st, r, _ = self.llamar("/api/login", {"tipo": "cliente", "doc": "gerente", "clave": "equivocada"})
        self.assertEqual(st, 401)
        n = self.conn.execute("SELECT COUNT(*) FROM bitacora WHERE accion = 'LOGIN_FALLIDO'").fetchone()[0]
        self.assertEqual(n, 1, "el intento fallido del personal queda en la bitácora")

    def test_conexiones_reutilizadas_no_heredan_la_sesion_anterior(self):
        # En la nube el portal reutiliza la conexión de la petición anterior: no debe arrastrar su usuario
        # ni el modo de solo lectura de la cuenta de prueba
        st, r, _ = self.llamar("/api/login", {"tipo": "personal", "usuario": "gerente", "clave": "gerente123"})
        self.assertEqual((st, r["perfil"]["solo_lectura"]), (200, True))
        st, _, _ = self.llamar("/api/personal/pedidos", token=r["token"])
        self.assertEqual(st, 200)
        for i in range(3):                       # escrituras justo después: deben funcionar
            st, r2, _ = self.llamar("/api/clientes/registro", {"doc": f"4567891{i}", "nombre": f"Cliente {i}",
                                                               "clave": "queso123", "telefono": "987654321"})
            self.assertEqual(st, 200, r2)
        if db.es_pg(self.conn):
            self.assertGreaterEqual(len(self.srv.reserva._libres), 1, "las conexiones se guardan para reutilizarse")
        else:
            self.assertEqual(self.srv.reserva._libres, [], "con SQLite cada petición usa su propia conexión")

    def test_head_responde_sin_cuerpo(self):
        # El servicio en la nube consulta con HEAD si el portal ya despertó: debe responder 200, no 501
        for ruta in ("/portal/", "/api/salud"):
            req = urllib.request.Request(self.base + ruta, method="HEAD")
            with urllib.request.urlopen(req, timeout=10) as r:
                self.assertEqual((r.status, r.read()), (200, b""), ruta)

    def test_catalogo_y_portal(self):
        st, datos, _ = self.llamar("/api/catalogo")
        self.assertEqual(st, 200)
        skus = {p["sku"]: p for p in datos["productos"]}
        self.assertIn("QPA001-1KG-CLASICO", skus)
        self.assertNotIn("INS-LECHE", skus, "los insumos no se publican")
        self.assertEqual(skus["QPA001-1KG-CLASICO"]["stock"], 10)
        st, html, _ = self.llamar("/portal/")
        self.assertEqual(st, 200)
        self.assertIn(b"Quesos de Altura", html)
        st, _, _ = self.llamar("/portal/../config.py")
        self.assertEqual(st, 404, "no se sirven archivos fuera del portal")

    def test_flujo_completo_cliente_pedido_confirmacion_y_pdf(self):
        st, r, _ = self.llamar("/api/clientes/registro", {"doc": "45678912", "nombre": "Rosa Quispe", "clave": "queso123",
                                                         "telefono": "987654321", "email": "rosa@correo.pe"})
        self.assertEqual(st, 200, r)
        tok_cli = r["token"]
        st, r, _ = self.llamar("/api/pedidos", {"items": [{"sku": "QPA001-1KG-CLASICO", "cantidad": 2}],
                                                "ciudad": "Puno", "forma_pago": "YAPE_PLIN"}, tok_cli)
        self.assertEqual(st, 200, r)
        self.assertEqual(r["pedido"]["total_estimado"], 135.0)
        id_pedido = r["pedido"]["id"]
        self.assertEqual(self.stock(1), 10, "el stock no se toca hasta confirmar")
        # la cajera entra con su código de acceso (el mismo del sistema de escritorio)
        st, r, _ = self.llamar("/api/login", {"tipo": "personal", "usuario": "cajera.web", "clave": self.cajera["codigo"]})
        self.assertEqual(st, 200, r)
        tok_caj = r["token"]
        self.assertEqual(r["perfil"]["rol"], "CAJERO")
        st, r, _ = self.llamar("/api/personal/pedidos?estado=PENDIENTE", token=tok_caj)
        self.assertEqual([p["id"] for p in r["pedidos"]], [id_pedido])
        st, r, _ = self.llamar(f"/api/personal/pedidos/{id_pedido}/confirmar", {}, tok_caj)
        self.assertEqual(st, 200, r)
        self.assertTrue(r["venta"]["comprobante"].startswith("B001-"))
        self.assertEqual(self.stock(1), 8, "al confirmar se descuenta el stock")
        st, r, _ = self.llamar("/api/mis-pedidos", token=tok_cli)
        p = r["pedidos"][0]
        self.assertEqual((p["estado"], p["numero_comprobante"]), ("CONFIRMADO", self.llamar(
            "/api/mis-pedidos", token=tok_cli)[1]["pedidos"][0]["numero_comprobante"]))
        st, pdf, cab = self.llamar(f"/api/comprobantes/{p['id_comprobante']}.pdf", token=tok_cli)
        self.assertEqual(st, 200)
        self.assertTrue(pdf.startswith(b"%PDF"), "el cliente descarga su comprobante en PDF")
        # otro cliente no puede ver ese comprobante
        st, r, _ = self.llamar("/api/clientes/registro", {"doc": "40404040", "nombre": "Otro Cliente", "clave": "123456"})
        st, _, _ = self.llamar(f"/api/comprobantes/{p['id_comprobante']}.pdf", token=r["token"])
        self.assertEqual(st, 404)

    def test_pedido_invitado_desde_la_pagina(self):
        st, r, _ = self.llamar("/api/pedidos", {"cliente": {"doc": "47474747", "nombre": "Visitante Web",
                                                            "telefono": "911222333", "ciudad": "Juliaca"},
                                                "items": [{"sku": "QPA001-500G-CLASICO", "cantidad": 1}],
                                                "tipo_pedido": "Caja de cata"})
        self.assertEqual(st, 200, r)
        c = self.conn.execute("SELECT nombre, ciudad FROM cliente WHERE nro_doc = '47474747'").fetchone()
        self.assertEqual(tuple(c), ("VISITANTE WEB", "Juliaca"), "el visitante queda registrado como cliente")
        st, r, _ = self.llamar("/api/pedidos", {"cliente": {"doc": "123", "nombre": "X"}, "items": [{"sku": "QPA001-1KG-CLASICO"}]})
        self.assertEqual(st, 422)
        st, r, _ = self.llamar("/api/pedidos", {"cliente": {"doc": "47474747", "nombre": "Visitante"},
                                                "items": [{"sku": "QPA001-1KG-CLASICO", "cantidad": 99}]})
        self.assertEqual(st, 422, "no se aceptan pedidos mayores al stock")

    def test_mismas_claves_y_cuenta_de_prueba_solo_lectura(self):
        st, r, _ = self.llamar("/api/login", {"tipo": "personal", "usuario": "gerente", "clave": "Real#Prueba26"})
        self.assertEqual((st, r["perfil"]["solo_lectura"]), (200, False))
        st, r, _ = self.llamar("/api/login", {"tipo": "personal", "usuario": "gerente", "clave": "gerente123"})
        self.assertTrue(r["perfil"]["solo_lectura"])
        tok_prueba = r["token"]
        id_cli = sv.obtener_o_crear_cliente(self.conn, "45454545", "Cliente Pedido")
        pedido = sw.crear_pedido_web(self.conn, id_cli, [{"sku": "QPA001-1KG-CLASICO", "cantidad": 1}])
        st, r, _ = self.llamar(f"/api/personal/pedidos/{pedido['id']}/confirmar", {}, tok_prueba)
        self.assertEqual(st, 403, "la cuenta de prueba no confirma pedidos")
        st, r, _ = self.llamar("/api/personal/resumen", token=tok_prueba)
        self.assertEqual(st, 200, "pero sí consulta")
        st, r, _ = self.llamar("/api/login", {"tipo": "personal", "usuario": "gerente", "clave": "mala"})
        self.assertEqual(st, 401)

    def test_limite_de_intentos_y_cors(self):
        for _ in range(config.WEB["intentos_login"]):
            self.llamar("/api/login", {"tipo": "cliente", "doc": "99999999", "clave": "x"})
        st, r, _ = self.llamar("/api/login", {"tipo": "cliente", "doc": "99999999", "clave": "x"})
        self.assertEqual(st, 429)
        import servidor_web
        servidor_web._fallos.clear()
        st, _, cab = self.llamar("/api/salud", cabeceras={"Origin": "https://quesos-de-altura.lovable.app"})
        self.assertEqual(cab.get("Access-Control-Allow-Origin"), "https://quesos-de-altura.lovable.app")
        st, _, cab = self.llamar("/api/salud", cabeceras={"Origin": "https://sitio-ajeno.com"})
        self.assertIsNone(cab.get("Access-Control-Allow-Origin"), "otros sitios no pueden usar la API")


class TestComprobanteConLogo(BaseTemporal):
    def test_pdf_y_png_con_logo_y_nota(self):
        res = sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                                 items=[{"id_variante": 1, "cantidad": 2}], pagos={"EFECTIVO": 135.0})
        self._comp = config.COMPROBANTES_DIR
        config.COMPROBANTES_DIR = self.dir
        try:
            r = cp.guardar(self.conn, res["id_comprobante"])
        finally:
            config.COMPROBANTES_DIR = self._comp
        self.assertTrue(r["pdf"].read_bytes().startswith(b"%PDF"))
        self.assertTrue(cp.LOGO.exists(), "el logo de la empresa está en assets/")
        self.assertIn("EJERCICIO PRÁCTICO", cp.NOTA_PRACTICA)
        self.assertEqual(cp.importe_en_letras(135), "CIENTO TREINTA Y CINCO CON 00/100 SOLES")
        self.assertEqual(cp.importe_en_letras(21.25), "VEINTIUNO CON 25/100 SOLES")


if __name__ == "__main__":
    unittest.main(verbosity=2)
