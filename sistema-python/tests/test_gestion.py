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
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM bitacora WHERE accion = 'REPORTE'").fetchone()[0], 2 * len(rp.REPORTES))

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
        import pypdfium2 as pdfium          # ya está en requirements.txt (vista previa de PDF)
        doc = pdfium.PdfDocument(rp.pdf_turno(self.conn, self.turno))
        texto = "".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))
        doc.close()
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


class TestCajas(ConCarpetas):
    """Varias cajas por local, apertura a nombre de un cajero, quién abrió/cerró y reporte de movimientos."""

    def setUp(self):
        super().setUp()
        self.jefe = self.conn.execute("SELECT id FROM usuario WHERE username='jefe'").fetchone()[0]
        self.vend = self.conn.execute("SELECT id FROM usuario WHERE username='vend'").fetchone()[0]
        bitacora.fijar_sesion(self.conn, {"id": self.jefe, "username": "jefe", "nombre": "Gerente Prueba",
                                          "rol": "GERENTE", "id_tienda": self.t}, self.t, "ESCRITORIO")

    def tearDown(self):
        bitacora.fijar_sesion(self.conn, None)
        super().tearDown()

    def test_cada_local_tiene_sus_cajas(self):
        cajas = sv.cajas(self.conn, self.t)
        self.assertEqual([c["nombre"] for c in cajas], config.CAJAS["PUN"])
        self.assertEqual(sum(c["abierta"] for c in cajas), 1, "la base de pruebas abre una caja")

    def test_gerente_abre_caja_a_nombre_de_otra_persona(self):
        caja2 = sv.cajas(self.conn, self.t)[1]["id"]
        id_t = sv.abrir_turno(self.conn, self.t, self.vend, 150.0, id_caja=caja2)
        t = self.conn.execute("SELECT * FROM turno_caja WHERE id = ?", (id_t,)).fetchone()
        self.assertEqual((t["id_usuario"], t["id_abierto_por"], t["id_caja"]), (self.vend, self.jefe, caja2))
        ev = self.conn.execute("SELECT usuario, detalle FROM bitacora WHERE accion = 'APERTURA_CAJA' "
                               "ORDER BY id DESC").fetchone()
        self.assertEqual(ev["usuario"], "jefe")
        self.assertIn("Vendedora Prueba", ev["detalle"])
        # dos cajas abiertas a la vez en el mismo local; cada venta entra a la caja de quien cobra
        r1 = sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                                items=[{"id_variante": 1, "cantidad": 1}], pagos={"EFECTIVO": 67.5})
        r2 = sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.vend, id_vendedor=self.v,
                                items=[{"id_variante": 1, "cantidad": 1}], pagos={"EFECTIVO": 67.5})
        turno_de = lambda r: self.conn.execute("SELECT id_turno FROM venta WHERE id = ?", (r["id_venta"],)).fetchone()[0]
        self.assertEqual((turno_de(r1), turno_de(r2)), (self.turno, id_t))

    def test_no_se_abre_dos_veces_ni_dos_cajas_a_la_misma_persona(self):
        caja1, caja2 = (c["id"] for c in sv.cajas(self.conn, self.t))
        with self.assertRaises(sv.ErrorNegocio):
            sv.abrir_turno(self.conn, self.t, self.vend, 0.0, id_caja=caja1)      # ya abierta
        with self.assertRaises(sv.ErrorNegocio):
            sv.abrir_turno(self.conn, self.t, self.u, 0.0, id_caja=caja2)         # el cajero ya tiene una
        with self.assertRaises(sv.ErrorNegocio):
            sv.abrir_turno(self.conn, self.t, self.u, 0.0, id_caja=sv.cajas(self.conn, self.t_jul)[0]["id"])

    def test_el_cajero_no_abre_ni_cierra_cajas_ajenas(self):
        caja2 = sv.cajas(self.conn, self.t)[1]["id"]
        with self.assertRaises(sv.ErrorNegocio):
            sv.abrir_turno(self.conn, self.t, self.vend, 0.0, id_caja=caja2, abierto_por=self.u)
        with self.assertRaises(sv.ErrorNegocio):
            sv.registrar_egreso(self.conn, self.turno, "Taxi", 5.0, id_usuario=self.vend)
        with self.assertRaises(sv.ErrorNegocio):
            sv.cerrar_turno(self.conn, self.turno, sv.desglosar_efectivo(100.0), id_usuario=self.vend)

    def test_cajero_sin_caja_propia_no_cobra_en_la_ajena(self):
        with self.assertRaises(sv.ErrorNegocio) as ctx:
            sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.vend, id_vendedor=self.v,
                               items=[{"id_variante": 1, "cantidad": 1}], pagos={"EFECTIVO": 67.5})
        self.assertIn("Caja cerrada", str(ctx.exception))
        # el supervisor sí puede cobrar si solo hay una caja abierta en el local
        sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.jefe, id_vendedor=self.v,
                           items=[{"id_variante": 1, "cantidad": 1}], pagos={"EFECTIVO": 67.5})

    def test_reporte_de_movimientos_dice_quien_hizo_cada_cosa(self):
        caja2 = sv.cajas(self.conn, self.t)[1]["id"]
        id_t = sv.abrir_turno(self.conn, self.t, self.vend, 80.0, id_caja=caja2)
        sv.registrar_egreso(self.conn, id_t, "Bolsas", 12.0, id_usuario=self.vend)
        sv.cerrar_turno(self.conn, id_t, sv.desglosar_efectivo(60.0), "Faltan S/ 8", id_usuario=self.jefe)
        movs = [m for m in rp.movimientos(self.conn, id_caja=caja2)]
        tipos = {m["tipo"]: m for m in movs}
        self.assertEqual(set(tipos), {"APERTURA", "EGRESO", "CIERRE"})
        self.assertEqual(tipos["APERTURA"]["registro"], "Gerente Prueba")
        self.assertEqual(tipos["APERTURA"]["responsable"], "Vendedora Prueba")
        self.assertEqual(tipos["EGRESO"]["registro"], "Vendedora Prueba")
        self.assertIn("FALTANTE", tipos["CIERRE"]["detalle"])
        self.assertEqual(self.conn.execute("SELECT id_cerrado_por FROM turno_caja WHERE id = ?", (id_t,)).fetchone()[0],
                         self.jefe)
        for f in ("pdf", "xlsx"):
            nombre, datos = rp.generar(self.conn, "movimientos", f, {"id_caja": caja2}, "Gerente Prueba")
            self.assertTrue(datos[:4] in (b"%PDF", b"PK\x03\x04"), nombre)
        # el reporte del turno indica quién abrió y quién cerró
        d = rp.detalle_turno(self.conn, id_t)
        self.assertEqual((d["turno"]["abierto_por"], d["turno"]["cerrado_por"]), ("Gerente Prueba", "Gerente Prueba"))

    @unittest.skipIf(db._pg_pruebas(), "migración de archivos SQLite antiguos (no aplica a PostgreSQL)")
    def test_base_antigua_se_actualiza_sola(self):
        """Una base creada antes de las cajas (sin columnas nuevas) se migra al abrirla."""
        ruta = self.dir / "antigua.db"
        c = sqlite3.connect(ruta)
        c.executescript("""CREATE TABLE turno_caja (id INTEGER PRIMARY KEY, id_tienda INTEGER NOT NULL,
            id_usuario INTEGER NOT NULL, fecha_apertura TEXT NOT NULL, monto_apertura REAL NOT NULL,
            fecha_cierre TEXT, efectivo_teorico REAL, efectivo_contado REAL, diferencia REAL, justificacion TEXT,
            estado TEXT NOT NULL DEFAULT 'ABIERTO');
            CREATE UNIQUE INDEX ux_turno_abierto ON turno_caja(id_tienda) WHERE estado = 'ABIERTO';
            CREATE TABLE movimiento_caja (id INTEGER PRIMARY KEY, id_turno INTEGER NOT NULL, fecha TEXT NOT NULL,
            tipo TEXT NOT NULL, forma_pago TEXT NOT NULL DEFAULT 'EFECTIVO', concepto TEXT NOT NULL,
            monto REAL NOT NULL, id_venta INTEGER);""")
        c.close()
        nueva = db.inicializar(ruta)
        try:
            cols = {f[1] for f in nueva.execute("PRAGMA table_info(turno_caja)")}
            self.assertTrue({"id_caja", "id_abierto_por", "id_cerrado_por"} <= cols)
            self.assertIsNone(nueva.execute("SELECT 1 FROM sqlite_master WHERE name = 'ux_turno_abierto'").fetchone())
        finally:
            nueva.close()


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
        self.assertEqual({r["tipo"] for r in d["reportes"]}, {"turno", "ventas", "movimientos"})

    def test_cajas_desde_el_portal(self):
        g = self.entrar("gerente", "Real#Prueba26")
        cajera = self.entrar("cajera.web", self.cajera["codigo"])
        prueba = self.entrar("gerente", "gerente123")
        st, d, _ = self.llamar("/api/personal/caja/cajas", token=g)
        self.assertEqual(st, 200, d)
        self.assertEqual(len(d["cajas"]), len(config.CAJAS["PUN"]))
        libre = next(c for c in d["cajas"] if not c["abierta"])
        id_cajera = next(r["id"] for r in d["responsables"] if r["username"] == "cajera.web")
        # la cuenta de prueba no abre; la cajera no abre a nombre de otra persona
        self.assertEqual(self.llamar("/api/personal/caja/abrir", {"id_caja": libre["id"], "id_responsable": id_cajera,
                                                                  "monto": 50}, prueba)[0], 403)
        st, r, _ = self.llamar("/api/personal/caja/abrir", {"id_caja": libre["id"], "id_responsable": self.u,
                                                            "monto": 50}, cajera)
        self.assertEqual(st, 422, r)
        # el gerente se la abre a la cajera
        st, r, _ = self.llamar("/api/personal/caja/abrir", {"id_caja": libre["id"], "id_responsable": id_cajera,
                                                            "monto": 50}, g)
        self.assertEqual(st, 200, r)
        id_t = r["id_turno"]
        st, d, _ = self.llamar("/api/personal/caja/cajas", token=cajera)
        self.assertEqual([c["id"] for c in d["cajas"] if c["abierta"]], [libre["id"]], "la cajera solo ve su caja abierta")
        self.assertEqual(self.llamar(f"/api/personal/caja/turnos/{self.turno}/egreso",
                                     {"concepto": "Taxi", "monto": 5}, cajera)[0], 403, "no opera la caja ajena")
        st, r, _ = self.llamar(f"/api/personal/caja/turnos/{id_t}/egreso", {"concepto": "Bolsas", "monto": 10}, cajera)
        self.assertEqual(st, 200, r)
        st, r, _ = self.llamar(f"/api/personal/caja/turnos/{id_t}/cerrar",
                               {"conteo": {"20": 2}, "justificacion": ""}, cajera)
        self.assertEqual(st, 200, r)
        st, d, _ = self.llamar("/api/personal/caja/movimientos", token=g)
        mios = [m for m in d["movimientos"] if m["turno"] == id_t]
        self.assertEqual([(m["tipo"], m["registro"]) for m in mios],
                         [("APERTURA", "Gerente Real"), ("EGRESO", "Cajera Web Prueba"), ("CIERRE", "Cajera Web Prueba")])
        st, datos, _ = self.llamar("/api/personal/reportes/movimientos.pdf", token=cajera)
        self.assertTrue(datos.startswith(b"%PDF"))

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


class TestIndicadoresPanel(BaseTemporal):
    def test_indicadores_del_panel_de_control(self):
        # Los recuadros del panel de control: deben leerse igual en SQLite y en PostgreSQL
        import panel_control as pc
        sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                           items=[{"id_variante": 1, "cantidad": 2}], pagos={"EFECTIVO": 140.0})
        ruta = self.dir / "prueba.db"
        original = pc._conn
        pc._conn = lambda: db.inicializar(ruta)
        try:
            k = pc.indicadores()
        finally:
            pc._conn = original
        self.assertEqual(k["tickets"], 1)
        self.assertEqual(k["ventas"], 135.0)
        leche = self.conn.execute("SELECT SUM(s.cantidad) FROM stock s JOIN variante v ON v.id = s.id_variante "
                                  "WHERE v.sku = 'INS-LECHE'").fetchone()[0]
        self.assertEqual((k["leche"], k["leche_min"]), (leche, 1), "litros de leche y su mínimo")
        self.assertIsInstance(k["criticos"], list)
        self.assertIn("QPA001-1KG-CLASICO", k["skus"])
        self.assertNotIn("INS-LECHE", k["skus"], "los insumos no se producen ni se transfieren desde el panel")

    def test_flujo_completo_no_carga_datos_de_demostracion_en_la_nube(self):
        # Con la base real en la nube, «Ejecutar TODO el flujo» no reinicia, importa ni procesa el lote de demostración
        import panel_control as pc
        llamadas, mensajes = [], []
        nombres = ("accion_reiniciar_bd", "accion_pruebas", "accion_maestro", "accion_importar", "accion_lote",
                   "accion_reporte", "accion_dta", "accion_plantilla")
        originales = {n: getattr(pc, n) for n in nombres}
        url_original = pc.config.DATABASE_URL
        for n in nombres:
            setattr(pc, n, lambda *a, _n=n: llamadas.append(_n) or "Ran 1 test\nOK")
        pc.config.DATABASE_URL = "postgresql://usuario@servidor.invalido/base"
        try:
            ok = pc.flujo_completo(mensajes.append)
        finally:
            pc.config.DATABASE_URL = url_original
            for n, f in originales.items():
                setattr(pc, n, f)
        self.assertTrue(ok)
        self.assertEqual(llamadas, ["accion_pruebas", "accion_maestro", "accion_reporte", "accion_dta",
                                    "accion_plantilla"])
        self.assertEqual(sum("Omitido" in m for m in mensajes), 3)

    def test_totales_sumados_en_la_base_coinciden_con_el_dashboard(self):
        import analytics as an
        sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                           items=[{"id_variante": 1, "cantidad": 2}, {"id_variante": 2, "cantidad": 1}],
                           pagos={"EFECTIVO": 300.0})
        sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                           items=[{"id_variante": 1, "cantidad": 1}], pagos={"YAPE_PLIN": 67.5})
        fin = an.fecha_maxima(self.conn)
        d, h = fin.replace(day=1), fin
        rapido = an.kpis_periodo(self.conn, d, h)
        v, det = an.df_ventas(self.conn, d, h), an.df_detalle(self.conn, d, h)   # el cálculo fila por fila
        self.assertEqual(rapido["tickets"], len(v))
        self.assertAlmostEqual(rapido["ventas"], round(float(v["total"].sum()), 2), places=2)
        self.assertAlmostEqual(rapido["margen"], round(float(v["subtotal"].sum() - v["costo_total"].sum()), 2), places=2)
        self.assertAlmostEqual(rapido["kg"], float(det["kg"].sum()), delta=0.1)
        self.assertEqual(an.kpis(self.conn, d, h)["actual"], rapido)
        self.assertEqual((rapido["tickets"], rapido["kg"]), (2, 3.5))

    def test_lectura_en_bloque_da_los_mismos_resultados(self):
        # El dashboard descarga la historia una vez y filtra en memoria: debe dar lo mismo que consultar cada vez
        import analytics as an
        import pandas as pd
        sv.registrar_venta(self.conn, id_tienda=self.t, id_usuario=self.u, id_vendedor=self.v,
                           items=[{"id_variante": 1, "cantidad": 2}], pagos={"EFECTIVO": 140.0})
        fin = an.fecha_maxima(self.conn)
        rangos = [(fin.replace(day=1), fin), (fin, fin), (fin.replace(day=1) - pd.DateOffset(months=1), fin)]
        normal = [(an.df_ventas(self.conn, d, h), an.df_detalle(self.conn, d, h),
                   an.serie_temporal(self.conn, d, h, "D")) for d, h in rangos]
        with an.en_bloque(self.conn):
            en_bloque = [(an.df_ventas(self.conn, d, h), an.df_detalle(self.conn, d, h),
                          an.serie_temporal(self.conn, d, h, "D")) for d, h in rangos]
        for a, b in zip(normal, en_bloque):
            for x, y in zip(a, b):
                pd.testing.assert_frame_equal(x.reset_index(drop=True), y.reset_index(drop=True), check_dtype=False)

class TestClaveOriginalEnCopia(BaseTemporal):
    def test_copia_nueva_conserva_la_clave_original_del_gerente(self):
        # Una copia del ZIP no trae data/clave_gerente.txt, pero sí credencial_gerente.json (solo la huella):
        # al crear su base, el gerente debe entrar con la clave ORIGINAL y no se genera una clave nueva.
        import json
        import os
        from datetime import date
        from unittest import mock
        import semilla
        h, sal = db.hash_clave("ClaveOriginal#2026")
        cred, archivo = self.dir / "credencial_gerente.json", self.dir / "sin_data" / "clave_gerente.txt"
        cred.write_text(json.dumps({"sal": sal, "hash": h}), encoding="utf-8")
        entorno = {k: v for k, v in os.environ.items() if k != config.CLAVE_GERENTE_VARIABLE}
        with mock.patch.object(config, "CREDENCIAL_GERENTE_ARCHIVO", cred), \
                mock.patch.object(config, "CLAVE_GERENTE_ARCHIVO", archivo), mock.patch.dict(os.environ, entorno, clear=True):
            conn = semilla.crear_base_demo(forzar=True, ruta=self.dir / "copia.db", fecha_fin=date(2026, 1, 3),
                                           verbose=False)
            try:
                u = sv.autenticar(conn, "gerente", "ClaveOriginal#2026")
                self.assertTrue(u and u["rol"] == "GERENTE" and not u["solo_lectura"], "entra la clave original")
                self.assertIsNone(sv.autenticar(conn, "gerente", "otra-clave"))
                prueba = sv.autenticar(conn, "gerente", config.CLAVE_PRUEBA)
                self.assertTrue(prueba and prueba["solo_lectura"], "la cuenta de prueba sigue funcionando")
            finally:
                conn.close()
            self.assertFalse(archivo.exists(), "no se genera una clave nueva al azar")
            self.assertTrue(config.verificar_clave_gerente("ClaveOriginal#2026"))
            self.assertFalse(config.verificar_clave_gerente("12345678"))
        self.assertNotIn("ClaveOriginal", cred.read_text(encoding="utf-8"), "la clave en texto no viaja")


class TestHuellaEsquema(BaseTemporal):
    def test_estructura_se_revisa_solo_si_cambia(self):
        # En la nube revisar la estructura son ~100 consultas (>12 s): solo se hace si cambió la versión
        from unittest import mock
        ruta = self.dir / "prueba.db"
        db.inicializar(ruta).close()                     # deja guardada la huella
        with mock.patch.object(db, "crear_esquema", wraps=db.crear_esquema) as revisar:
            db.inicializar(ruta).close()
            self.assertEqual(revisar.call_count, 0, "misma versión: no se revisa")
            with mock.patch.object(db, "huella_esquema", return_value="version-nueva"):
                db.inicializar(ruta).close()
            self.assertEqual(revisar.call_count, 1, "versión distinta: se revisa")
            db.inicializar(ruta).close()
            self.assertEqual(revisar.call_count, 2)
            db.inicializar(ruta).close()
            self.assertEqual(revisar.call_count, 2)


class TestReconexion(BaseTemporal):
    def test_conexion_cortada_se_recupera_sola(self):
        # Si la red se corta (wifi, laptop suspendida), el sistema vuelve a conectar sin reiniciarlo
        if not db.es_pg(self.conn):
            self.skipTest("solo aplica a la base en la nube (PostgreSQL)")
        conn = db.conectar(self.dir / "prueba.db")
        try:
            conn._pg.close()                                                   # simula el corte
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM variante").fetchone()[0], 9, "la lectura se repite")
            self.assertFalse(conn._pg.closed, "quedó una conexión nueva")
            conn._pg.close()
            conn.execute("UPDATE variante SET stock_minimo = 3 WHERE id = 1")   # escribir después del corte funciona
            self.assertEqual(conn.execute("SELECT stock_minimo FROM variante WHERE id = 1").fetchone()[0], 3)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
