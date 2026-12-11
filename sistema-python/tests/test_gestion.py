"""
tests/test_gestion.py — Bitácora por usuario, reportes PDF/Excel, envío por correo, copia a USB y portal del personal.

    * Cada operación queda a nombre de quien la hizo (sesión del escritorio o del portal) y no se puede borrar.
    * Los reportes salen en PDF (vectorial, con encabezado) y Excel, e identifican al cajero.
    * El correo se envía con los adjuntos (servidor SMTP simulado); sin cuenta, queda un borrador .eml.
    * La copia a USB (aquí, una carpeta temporal) se verifica archivo por archivo.
    * Portal web: el cajero solo ve lo suyo, la gerencia ve todo, la cuenta de prueba no genera ni envía.
"""
from __future__ import annotations

import email
import io
import shutil
import smtplib
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bitacora  # noqa: E402
import config  # noqa: E402
import database as db  # noqa: E402
import envios  # noqa: E402
import reportes as rp  # noqa: E402
import services as sv  # noqa: E402
from test_sistema import BaseTemporal  # noqa: E402
from test_web import BaseWeb  # noqa: E402


class SMTPFalso:
    """Reemplaza al servidor de correo: guarda lo que se «envía»."""
    enviados: list = []
    ultimo_login = None

    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self, **k):
        pass

    def login(self, usuario, clave):
        SMTPFalso.ultimo_login = (usuario, clave)
        if clave == "mala":
            raise smtplib.SMTPAuthenticationError(535, b"auth")

    def send_message(self, msg):
        SMTPFalso.enviados.append(msg)


class ConCarpetas(BaseTemporal):
    """Reportes, correo y borradores en carpetas temporales (nunca en las reales)."""

    def setUp(self):
        super().setUp()
        self._orig = (config.REPORTES_DIR, envios.ARCHIVO_CORREO, envios.CARPETA_BORRADORES, config.COMPROBANTES_DIR)
        config.REPORTES_DIR = self.dir / "reportes"
        config.COMPROBANTES_DIR = self.dir / "comprobantes"
        config.COMPROBANTES_DIR.mkdir()
        envios.ARCHIVO_CORREO = self.dir / "correo.json"
        envios.CARPETA_BORRADORES = self.dir / "borradores"
        SMTPFalso.enviados = []
        self._ssl = smtplib.SMTP_SSL
        smtplib.SMTP_SSL = SMTPFalso

    def tearDown(self):
        smtplib.SMTP_SSL = self._ssl
        config.REPORTES_DIR, envios.ARCHIVO_CORREO, envios.CARPETA_BORRADORES, config.COMPROBANTES_DIR = self._orig
        super().tearDown()

    def vender(self, cantidad=1, pagos=None):
        return sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                                  items=[{"id_variante": 1, "cantidad": cantidad}],
                                  pagos=pagos or {"EFECTIVO": 67.5 * cantidad})


class TestBitacora(ConCarpetas):
    def test_operaciones_quedan_a_nombre_de_quien_las_hace(self):
        cajero = dict(self.conn.execute("SELECT u.*, r.nombre AS rol FROM usuario u JOIN rol r ON r.id = u.id_rol "
                                        "WHERE u.id = ?", (self.u,)).fetchone())
        bitacora.fijar_sesion(self.conn, cajero, self.t, "ESCRITORIO")
        self.vender()
        sv.registrar_egreso(self.conn, self.turno, "Movilidad", 5.0)
        ev = self.conn.execute("SELECT usuario, accion, detalle, origen FROM bitacora WHERE accion IN "
                               "('VENTA','EGRESO_CAJA') ORDER BY id").fetchall()
        self.assertEqual([e["accion"] for e in ev], ["VENTA", "EGRESO_CAJA"])
        self.assertTrue(all(e["usuario"] == "cajero" and e["origen"] == "ESCRITORIO" for e in ev))
        self.assertIn("B001-00000001", ev[0]["detalle"])

    def test_no_se_puede_modificar_ni_borrar(self):
        bitacora.registrar(self.conn, "Prueba", "REPORTE", "algo")
        with self.assertRaises(sqlite3.DatabaseError):
            self.conn.execute("DELETE FROM bitacora")
        with self.assertRaises(sqlite3.DatabaseError):
            self.conn.execute("UPDATE bitacora SET detalle = 'cambiado'")

    def test_cierre_de_caja_identifica_cajero_y_resultado(self):
        self.vender()
        sv.cerrar_turno(self.conn, self.turno, sv.desglosar_efectivo(100.0), "Faltó el vuelto", id_usuario=self.u)
        e = self.conn.execute("SELECT usuario, detalle FROM bitacora WHERE accion = 'CIERRE_CAJA'").fetchone()
        self.assertEqual(e["usuario"], "cajero")
        self.assertIn("faltante", e["detalle"].lower())


class TestReportes(ConCarpetas):
    def test_todos_los_reportes_en_pdf_y_excel(self):
        self.vender(2)
        self.vender(1, {"YAPE_PLIN": 67.5})
        sv.cerrar_turno(self.conn, self.turno, sv.desglosar_efectivo(100 + 135.0), id_usuario=self.u)
        hoy = db.ahora()[:10]
        p = {"desde": hoy, "hasta": hoy, "id_turno": self.turno, "periodo": hoy[:7]}
        for tipo in rp.REPORTES:
            for fmt in ("pdf", "xlsx"):
                nombre, datos = rp.generar(self.conn, tipo, fmt, p, "Prueba")
                self.assertTrue((config.REPORTES_DIR / nombre).exists(), nombre)
                self.assertTrue(datos.startswith(b"%PDF" if fmt == "pdf" else b"PK"), nombre)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM bitacora WHERE accion = 'REPORTE'").fetchone()[0], 12)

    def test_reporte_de_turno_y_cajeros_identifican_al_cajero(self):
        self.vender(2)
        d = rp.detalle_turno(self.conn, self.turno)
        self.assertEqual(d["turno"]["cajero"], "Cajero Prueba")
        self.assertEqual(d["n_ventas"], 1)
        self.assertEqual(d["cobraron"], ["Cajero Prueba"])
        caj = rp.resumen_cajeros(self.conn, db.ahora()[:10], db.ahora()[:10])
        self.assertEqual(len(caj), 1)
        self.assertEqual(caj[0]["username"], "cajero")
        self.assertEqual(caj[0]["ventas"], 1)
        self.assertAlmostEqual(caj[0]["pago_EFECTIVO"], 135.0)
        import pypdf
        texto = "".join(pg.extract_text() for pg in pypdf.PdfReader(io.BytesIO(rp.pdf_turno(self.conn, self.turno))).pages)
        self.assertIn("Cajero Prueba", texto)
        self.assertIn("CIERRE DE CAJA", texto)

    def test_ventas_filtra_por_cajero(self):
        self.vender()
        hoy = db.ahora()[:10]
        self.assertEqual(len(rp.ventas(self.conn, hoy, hoy, id_usuario=self.u)), 1)
        otro = self.conn.execute("SELECT id FROM usuario WHERE username = 'jefe'").fetchone()[0]
        self.assertEqual(rp.ventas(self.conn, hoy, hoy, id_usuario=otro), [])

    def test_comprobante_ya_no_es_texto(self):
        r = self.vender()
        ruta = sv.generar_representacion_impresa(self.conn, r["id_comprobante"])
        self.assertEqual(ruta.suffix, ".pdf")
        self.assertTrue(ruta.read_bytes().startswith(b"%PDF"))
        self.assertIn("Atendido por: Cajero Prueba", sv.resumen_comprobante(self.conn, r["id_comprobante"]))


class TestEnvios(ConCarpetas):
    def test_correo_con_adjuntos(self):
        envios.guardar_config("smtp.gmail.com", 465, "SSL", "empresa@gmail.com", "clave-app", conn=self.conn)
        self.assertNotIn("clave-app", envios.ARCHIVO_CORREO.read_text(encoding="utf-8"), "la clave no queda a la vista")
        nombre, datos = rp.generar(self.conn, "inventario", "pdf", {})
        r = envios.enviar_correo("cliente@correo.com, otro@correo.pe", "Inventario", "Adjunto.",
                                 [(nombre, datos)], self.conn)
        self.assertEqual(r["destinatarios"], ["cliente@correo.com", "otro@correo.pe"])
        self.assertEqual(SMTPFalso.ultimo_login, ("empresa@gmail.com", "clave-app"))
        msg = SMTPFalso.enviados[-1]
        adj = [p for p in msg.iter_attachments()]
        self.assertEqual(adj[0].get_filename(), nombre)
        self.assertEqual(adj[0].get_payload(decode=True), datos)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM bitacora WHERE accion = 'ENVIO_CORREO'").fetchone()[0], 1)

    def test_validaciones_y_errores_claros(self):
        with self.assertRaises(sv.ErrorNegocio):
            envios.enviar_correo("x@y.com", "A", "B")                      # sin cuenta configurada
        envios.guardar_config("smtp.gmail.com", 465, "SSL", "empresa@gmail.com", "mala")
        with self.assertRaises(sv.ErrorNegocio):
            envios.validar_destinatarios("no-es-correo")
        with self.assertRaises(sv.ErrorNegocio) as e:
            envios.enviar_correo("x@y.com", "A", "B")
        self.assertIn("contraseña de aplicación", str(e.exception))

    def test_borrador_eml_sin_cuenta(self):
        ruta = envios.crear_borrador("cliente@correo.com", "Boleta B001", "Hola", [("b.pdf", b"%PDF-1.4 x")], self.conn)
        msg = email.message_from_bytes(ruta.read_bytes())
        self.assertEqual(msg["X-Unsent"], "1")
        self.assertEqual(msg["To"], "cliente@correo.com")
        self.assertEqual([p.get_filename() for p in msg.walk() if p.get_filename()], ["b.pdf"])

    def test_copia_a_usb_verificada(self):
        usb = Path(tempfile.mkdtemp())
        try:
            nombre, datos = rp.generar(self.conn, "inventario", "xlsx", {})
            copias = envios.copiar_a_unidad([config.REPORTES_DIR / nombre], usb, self.conn)
            self.assertEqual(copias[0].read_bytes(), datos)
            self.assertEqual(copias[0].parent.parent.name, "QuesosDeAltura")
            otra = envios.copiar_a_unidad([config.REPORTES_DIR / nombre], usb)          # no sobrescribe
            self.assertNotEqual(otra[0], copias[0])
            with self.assertRaises(sv.ErrorNegocio):
                envios.copiar_a_unidad([config.REPORTES_DIR / nombre], usb / "no-existe" / "Z")
            self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM bitacora WHERE accion = 'COPIA_USB'").fetchone()[0], 1)
        finally:
            shutil.rmtree(usb, ignore_errors=True)

    def test_unidades_extraibles_devuelve_lista(self):
        self.assertIsInstance(envios.unidades_extraibles(), list)


class TestPortalGestion(BaseWeb):
    def setUp(self):
        super().setUp()
        self._orig = (config.REPORTES_DIR, envios.ARCHIVO_CORREO)
        config.REPORTES_DIR = self.dir / "reportes"
        envios.ARCHIVO_CORREO = self.dir / "correo.json"
        sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                           items=[{"id_variante": 1, "cantidad": 1}], pagos={"EFECTIVO": 67.5})

    def tearDown(self):
        config.REPORTES_DIR, envios.ARCHIVO_CORREO = self._orig
        super().tearDown()

    def entrar(self, usuario, clave):
        st, d, _ = self.llamar("/api/login", {"tipo": "personal", "usuario": usuario, "clave": clave})
        self.assertEqual(st, 200, d)
        return d["token"]

    def test_alcance_por_cargo(self):
        hoy = db.ahora()[:10]
        g = self.entrar("gerente", "Real#Prueba26")
        cajero = self.entrar("cajero", "x")
        cajera = self.entrar("cajera.web", self.cajera["codigo"])
        st, d, _ = self.llamar(f"/api/personal/ventas?desde={hoy}&hasta={hoy}", token=g)
        self.assertEqual((st, d["n"]), (200, 1))
        self.assertEqual(d["ventas"][0]["cajero"], "Cajero Prueba")
        st, d, _ = self.llamar(f"/api/personal/ventas?desde={hoy}&hasta={hoy}", token=cajero)
        self.assertEqual(d["n"], 1, "el cajero ve sus ventas")
        st, d, _ = self.llamar(f"/api/personal/ventas?desde={hoy}&hasta={hoy}&id_usuario={self.u}", token=cajera)
        self.assertEqual(d["n"], 0, "otra cajera no ve ventas ajenas aunque lo pida")
        self.assertEqual(self.llamar(f"/api/personal/caja/turnos/{self.turno}", token=cajera)[0], 403)
        self.assertEqual(self.llamar(f"/api/personal/caja/turnos/{self.turno}", token=cajero)[0], 200)
        self.assertEqual(self.llamar("/api/personal/bitacora", token=cajera)[0], 403)
        self.assertEqual(self.llamar("/api/personal/cajeros", token=cajera)[0], 403)
        self.assertEqual(self.llamar("/api/personal/personal", token=cajera)[0], 403)
        st, d, _ = self.llamar("/api/personal/opciones", token=cajera)
        self.assertEqual(d["alcance"], "propio")
        self.assertEqual({r["tipo"] for r in d["reportes"]}, {"turno", "ventas"})

    def test_reportes_descarga_y_permisos(self):
        g = self.entrar("gerente", "Real#Prueba26")
        prueba = self.entrar("gerente", "gerente123")
        st, datos, cab = self.llamar(f"/api/personal/reportes/turno.pdf?id_turno={self.turno}", token=g)
        self.assertEqual(st, 200)
        self.assertTrue(datos.startswith(b"%PDF"))
        self.assertIn("Cierre_caja_turno", cab["Content-Disposition"])
        st, datos, _ = self.llamar("/api/personal/reportes/cajeros.xlsx", token=g)
        self.assertTrue(datos.startswith(b"PK"))
        self.assertEqual(self.llamar("/api/personal/reportes/ventas.pdf", token=prueba)[0], 403,
                         "la cuenta de prueba no genera reportes")
        self.assertEqual(self.llamar("/api/personal/reportes/nada.pdf", token=g)[0], 404)
        st, d, _ = self.llamar("/api/personal/reportes/enviar", {"tipo": "ventas", "para": "a@b.com"}, token=g)
        self.assertEqual(st, 422, "sin cuenta de correo configurada se informa con claridad")
        self.assertIn("configurar", d["error"])

    def test_bitacora_registra_accesos_del_portal(self):
        self.llamar("/api/login", {"tipo": "personal", "usuario": "gerente", "clave": "equivocada"})
        g = self.entrar("gerente", "Real#Prueba26")
        self.llamar("/api/personal/reportes/inventario.pdf", token=g)
        st, d, _ = self.llamar("/api/personal/bitacora", token=g)
        acciones = {(e["accion"], e["origen"]) for e in d["eventos"]}
        self.assertIn(("LOGIN_FALLIDO", "WEB"), acciones)
        self.assertIn(("INICIO_SESION", "WEB"), acciones)
        self.assertIn(("REPORTE", "WEB"), acciones)

    def test_gerente_genera_codigo_nuevo(self):
        g = self.entrar("gerente", "Real#Prueba26")
        st, d, _ = self.llamar(f"/api/personal/personal/{self.cajera['id']}/codigo", {}, token=g)
        self.assertEqual(st, 200, d)
        self.assertNotEqual(d["codigo"], self.cajera["codigo"])
        st, _, _ = self.llamar("/api/login", {"tipo": "personal", "usuario": "cajera.web", "clave": self.cajera["codigo"]})
        self.assertEqual(st, 401, "el código anterior deja de servir")


if __name__ == "__main__":
    unittest.main()
