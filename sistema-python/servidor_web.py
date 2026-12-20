"""
servidor_web.py — Conecta la página web de Quesos de Altura con la base de datos del sistema Python.

    python servidor_web.py                 → http://127.0.0.1:8765/portal/  (solo esta computadora)
    python servidor_web.py --red           → también desde otros equipos de la misma red (Wi-Fi/LAN)
    python servidor_web.py --puerto 9000   → otro puerto

Qué ofrece (solo biblioteca estándar de Python: no hay que instalar nada):
    * API JSON que usa la página web (repositorio GitHub «quesos-de-altura») y el portal:
        GET  /api/salud · /api/empresa · /api/catalogo
        POST /api/clientes/registro · /api/login · /api/logout          GET /api/yo
        POST /api/pedidos (con cuenta o como invitado con DNI/RUC)
        GET  /api/mis-pedidos       POST /api/mis-pedidos/<id>/cancelar
        GET  /api/comprobantes/<id>.pdf   (el cliente solo los suyos; el personal todos)
        GET  /api/personal/resumen · /api/personal/pedidos?estado=PENDIENTE
        POST /api/personal/pedidos/<id>/confirmar · /api/personal/pedidos/<id>/rechazar
        GET  /api/personal/opciones · ventas · caja/cajas · caja/movimientos · caja/turnos · caja/turnos/<id> · cajeros
             · cierre · inventario
        POST /api/personal/caja/abrir {id_caja, id_responsable, monto} · caja/turnos/<id>/egreso · caja/turnos/<id>/cerrar
             bitacora · personal (gerente) · correo
        GET  /api/personal/reportes/<tipo>.(pdf|xlsx)?desde=&hasta=&id_usuario=&id_tienda=&id_turno=&periodo=
        POST /api/personal/reportes/enviar  {tipo, formatos, params, para, mensaje}
        POST /api/personal/personal/<id>/(activar|desactivar|codigo)   (solo gerente)
        POST /api/comprobantes/<id>/enviar  {para}  (cliente: los suyos; personal: todos)
      Alcance por cargo: el cajero ve solo sus ventas y turnos, el encargado su local; gerente, administrador
      y contador ven toda la empresa. Toda acción del portal queda en la bitácora con origen WEB.
    * Portal web en /portal/: inicio de sesión para clientes y para el personal (mismos usuarios y
      claves/códigos del sistema de escritorio; la cuenta de prueba entra en solo lectura).

Seguridad básica: contraseñas con SHA-256 + sal, sesiones con token aleatorio que vence a las 8 horas,
límite de intentos fallidos de inicio de sesión, CORS solo para los sitios de config.WEB["origenes"],
cuerpo máximo de 64 KB y, por defecto, escucha solo en 127.0.0.1.
"""
from __future__ import annotations

import argparse
import json
import os
import mimetypes
import re
import threading
import time
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import bitacora
import config
import database as db
import servicios_web as sw
import services as sv
from database import ErrorNegocio

MAX_CUERPO = 64 * 1024
_fallos: dict[str, list[float]] = {}
_candado = threading.Lock()


class ErrorHTTP(Exception):
    def __init__(self, estado: int, mensaje: str):
        super().__init__(mensaje)
        self.estado, self.mensaje = estado, mensaje


def _origen_permitido(origen: str) -> bool:
    if not origen:
        return False
    for o in config.WEB["origenes"]:
        if origen == o or (o.startswith("http://localhost") and origen.startswith("http://localhost:")) \
                or (o.startswith("http://127.0.0.1") and origen.startswith("http://127.0.0.1:")):
            return True
    return False


def _registrar_fallo(ip: str) -> None:
    with _candado:
        _fallos.setdefault(ip, []).append(time.time())


def _bloqueado(ip: str) -> bool:
    with _candado:
        recientes = [t for t in _fallos.get(ip, []) if time.time() - t < 600]
        _fallos[ip] = recientes
        return len(recientes) >= config.WEB["intentos_login"]


class Manejador(BaseHTTPRequestHandler):
    server_version = "QuesosDeAltura/1.0"

    # ----------------------------------------------------------- respuesta
    def _cabeceras_cors(self) -> None:
        origen = self.headers.get("Origin", "")
        if _origen_permitido(origen):
            self.send_header("Access-Control-Allow-Origin", origen)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            # Chrome pide este permiso cuando una página pública (https) llama a un servidor local
            self.send_header("Access-Control-Allow-Private-Network", "true")

    def _json(self, datos, estado: int = 200) -> None:
        cuerpo = json.dumps(datos, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(estado)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.send_header("Cache-Control", "no-store")
        self._cabeceras_cors()
        self.end_headers()
        if not getattr(self, "_solo_cabeceras", False):
            self.wfile.write(cuerpo)

    def _archivo(self, ruta: Path, tipo: str | None = None, descarga: str | None = None, datos: bytes | None = None):
        contenido = datos if datos is not None else ruta.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", tipo or mimetypes.guess_type(str(ruta))[0] or "application/octet-stream")
        self.send_header("Content-Length", str(len(contenido)))
        if descarga:
            self.send_header("Content-Disposition", f'inline; filename="{descarga}"')
            self.send_header("Access-Control-Expose-Headers", "Content-Disposition")
            self.send_header("Cache-Control", "no-store")
        self._cabeceras_cors()
        self.end_headers()
        if not getattr(self, "_solo_cabeceras", False):
            self.wfile.write(contenido)

    def log_message(self, formato, *args):   # registro breve en consola
        print(f"[{self.log_date_time_string()}] {self.address_string()} {formato % args}", flush=True)

    # ------------------------------------------------------------ entrada
    def _cuerpo(self) -> dict:
        largo = int(self.headers.get("Content-Length") or 0)
        if largo > MAX_CUERPO:
            raise ErrorHTTP(413, "La solicitud es demasiado grande.")
        if not largo:
            return {}
        try:
            datos = json.loads(self.rfile.read(largo).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ErrorHTTP(400, "El cuerpo debe ser JSON válido.") from None
        if not isinstance(datos, dict):
            raise ErrorHTTP(400, "El cuerpo debe ser un objeto JSON.")
        return datos

    def _token(self) -> str:
        a = self.headers.get("Authorization", "")
        return a[7:].strip() if a.startswith("Bearer ") else ""

    def _sesion(self, conn, requerida: str | None = None) -> dict | None:
        s = sw.leer_sesion(conn, self._token())
        if requerida and (not s or s["tipo"] != requerida):
            raise ErrorHTTP(401, "Inicie sesión para continuar." if not s else "No tiene acceso a esta sección.")
        if s and s.get("solo_lectura"):
            db.modo_solo_lectura(conn, True)      # la cuenta de prueba no puede escribir nada
        if s and s["tipo"] == "PERSONAL":          # lo que haga en esta petición queda a su nombre (origen WEB)
            bitacora.fijar_sesion(conn, {"id": s["id_usuario"], "username": s["usuario"], "nombre": s["nombre"],
                                         "rol": s["rol"], "id_tienda": s.get("id_tienda"),
                                         "solo_lectura": s["solo_lectura"]}, s.get("id_tienda"), "WEB")
        return s

    # ------------------------------------------------------------ métodos
    def do_OPTIONS(self):
        self.send_response(204)
        self._cabeceras_cors()
        self.send_header("Access-Control-Max-Age", "600")
        self.end_headers()

    def do_GET(self):
        self._atender("GET")

    def do_HEAD(self):
        """Como GET pero sin cuerpo: el servicio en la nube lo usa para saber si el portal ya está listo."""
        self._solo_cabeceras = True
        try:
            self._atender("GET")
        finally:
            self._solo_cabeceras = False

    def do_POST(self):
        self._atender("POST")

    def _atender(self, metodo: str):
        url = urlparse(self.path)
        ruta = url.path
        try:
            if metodo == "GET" and (ruta == "/" or ruta == "/portal"):
                self.send_response(302)
                self.send_header("Location", "/portal/")
                self.end_headers()
                return
            if metodo == "GET" and ruta.startswith("/portal/"):
                return self._estatico(ruta[len("/portal/"):] or "index.html")
            if metodo == "GET" and ruta in ("/assets/logo.png", "/assets/favicon.png"):
                return self._archivo(config.BASE_DIR / "assets" / Path(ruta).name)
            if not ruta.startswith("/api/"):
                raise ErrorHTTP(404, "Página no encontrada.")
            reserva = getattr(self.server, "reserva", None) or ReservaConexiones()
            conn, sana = reserva.tomar(), False
            try:
                datos = self._api(conn, metodo, ruta, parse_qs(url.query))
                sana = True
            except (ErrorHTTP, ErrorNegocio):
                sana = True                     # error del usuario: la conexión sigue en buen estado
                raise
            finally:
                reserva.devolver(conn, sana)
            if datos is not None:
                self._json(datos)
        except ErrorHTTP as e:
            self._json({"ok": False, "error": e.mensaje}, e.estado)
        except ErrorNegocio as e:
            self._json({"ok": False, "error": str(e)}, 422)
        except Exception as e:   # error inesperado: se registra y se responde sin detalles internos
            traceback.print_exc()
            self._json({"ok": False, "error": f"Error interno del servidor ({type(e).__name__})."}, 500)

    def _estatico(self, rel: str):
        base = config.WEB_DIR.resolve()
        destino = (base / rel).resolve()
        if base not in destino.parents and destino != base or not destino.is_file():
            raise ErrorHTTP(404, "Archivo no encontrado.")
        self._archivo(destino)

    # ------------------------------------------------------------ API
    def _ip(self) -> str:
        """IP del visitante (en la nube, la que informa el proxy; si no, la de la conexión)."""
        if config.WEB.get("detras_de_proxy"):
            reenviada = self.headers.get("X-Forwarded-For", "").split(",")[0].strip()
            if reenviada:
                return reenviada
        return self.client_address[0]

    def _api(self, conn, metodo: str, ruta: str, query: dict):
        ip = self._ip()
        if metodo == "GET" and ruta == "/api/salud":
            return {"ok": True, "servicio": "Quesos de Altura", "hora": db.ahora()}
        if metodo == "GET" and ruta == "/api/empresa":
            e = config.EMPRESA
            return {"razon_social": e["razon_social"], "ruc": e["ruc"], "lema": e["lema"], "direccion": e["direccion"],
                    "whatsapp": e["whatsapp"], "correo": e["correo"], "web": e.get("web", ""),
                    "formas_pago": sw.FORMAS_PAGO_WEB,
                    "nota": "Ejercicio práctico: Quesos de Altura S.A.C. es un proyecto empresarial en fase de desarrollo."}
        if metodo == "GET" and ruta == "/api/catalogo":
            return {"productos": sw.catalogo(conn)}

        # ---- cuentas y sesiones
        if metodo == "POST" and ruta == "/api/clientes/registro":
            b = self._cuerpo()
            id_cliente = sw.registrar_cliente_web(conn, b.get("doc", ""), b.get("nombre", ""), b.get("clave", ""),
                                                  b.get("telefono", ""), b.get("email", ""), b.get("ciudad", ""))
            token = sw.crear_sesion(conn, "CLIENTE", id_cliente=id_cliente)
            return {"ok": True, "token": token, "perfil": sw.leer_sesion(conn, token)}
        if metodo == "POST" and ruta == "/api/login":
            if _bloqueado(ip):
                raise ErrorHTTP(429, "Demasiados intentos fallidos. Espere 10 minutos e intente de nuevo.")
            b = self._cuerpo()
            if b.get("tipo") != "personal" and not str(b.get("doc", "")).strip().isdigit():
                # Los clientes ingresan con DNI o RUC (solo números): un usuario como «gerente» es del personal.
                b = {"tipo": "personal", "usuario": b.get("doc", ""), "clave": b.get("clave", "")}
            if b.get("tipo") == "personal":
                u = sv.autenticar(conn, b.get("usuario", ""), b.get("clave", ""))
                token = sw.crear_sesion(conn, "PERSONAL", id_usuario=u["id"]) if u else None
                if u:
                    bitacora.registrar(conn, "Sesión", "INICIO_SESION", f"Portal web · {ip}", id_usuario=u["id"],
                                       origen="WEB")
                else:
                    bitacora.registrar(conn, "Sesión", "LOGIN_FALLIDO",
                                       f"Usuario «{str(b.get('usuario', ''))[:40]}» en el portal web · {ip}",
                                       origen="WEB")
            else:
                c = sw.autenticar_cliente_web(conn, b.get("doc", ""), b.get("clave", ""))
                token = sw.crear_sesion(conn, "CLIENTE", id_cliente=c["id"]) if c else None
            if not token:
                _registrar_fallo(ip)
                raise ErrorHTTP(401, "Usuario o contraseña incorrectos.")
            return {"ok": True, "token": token, "perfil": sw.leer_sesion(conn, token)}
        if metodo == "POST" and ruta == "/api/logout":
            s = self._sesion(conn)
            if s and s["tipo"] == "PERSONAL":
                bitacora.registrar(conn, "Sesión", "CIERRE_SESION", "Portal web")
                db.modo_solo_lectura(conn, False)
            sw.cerrar_sesion(conn, self._token())
            return {"ok": True}
        if metodo == "GET" and ruta == "/api/yo":
            s = self._sesion(conn)
            if not s:
                raise ErrorHTTP(401, "Sesión vencida o inexistente.")
            return {"ok": True, "perfil": s}

        # ---- pedidos (cliente o invitado)
        if metodo == "POST" and ruta == "/api/pedidos":
            b = self._cuerpo()
            s = self._sesion(conn)
            if s and s["tipo"] == "PERSONAL":
                raise ErrorHTTP(403, "El personal registra ventas en el sistema; los pedidos web son de clientes.")
            if s:
                r = sw.crear_pedido_web(conn, s["id_cliente"], b.get("items", []), b.get("tipo_pedido", ""),
                                        b.get("ciudad", ""), b.get("direccion", ""),
                                        b.get("forma_pago", "TRANSFERENCIA"), b.get("comprobante", "BOLETA"),
                                        b.get("comentario", ""))
            else:
                r = sw.crear_pedido_invitado(conn, b.get("cliente", {}) | {k: b.get(k, "") for k in (
                    "tipo_pedido", "ciudad", "direccion", "forma_pago", "comentario") if b.get(k)}, b.get("items", []))
            return {"ok": True, "pedido": r,
                    "mensaje": f"Pedido {r['codigo']} registrado. Le confirmaremos disponibilidad, precio y envío."}
        if metodo == "GET" and ruta == "/api/mis-pedidos":
            s = self._sesion(conn, "CLIENTE")
            return {"pedidos": sw.listar_pedidos(conn, id_cliente=s["id_cliente"])}
        m = re.fullmatch(r"/api/mis-pedidos/(\d+)/cancelar", ruta)
        if metodo == "POST" and m:
            s = self._sesion(conn, "CLIENTE")
            p = conn.execute("SELECT id_cliente FROM pedido_web WHERE id = ?", (int(m.group(1)),)).fetchone()
            if not p or p["id_cliente"] != s["id_cliente"]:
                raise ErrorHTTP(404, "Pedido no encontrado.")
            sw.rechazar_pedido_web(conn, int(m.group(1)), None, self._cuerpo().get("motivo") or "Cancelado por el cliente",
                                   por_cliente=True)
            return {"ok": True}

        # ---- comprobante en PDF con el logo
        m = re.fullmatch(r"/api/comprobantes/(\d+)\.pdf", ruta)
        if metodo == "GET" and m:
            s = self._sesion(conn)
            if not s:
                raise ErrorHTTP(401, "Inicie sesión para descargar el comprobante.")
            id_comp = int(m.group(1))
            fila = conn.execute("""SELECT c.serie, c.numero, v.id_cliente FROM comprobante c JOIN venta v
                                   ON v.id = c.id_venta WHERE c.id = ?""", (id_comp,)).fetchone()
            if not fila or (s["tipo"] == "CLIENTE" and fila["id_cliente"] != s["id_cliente"]):
                raise ErrorHTTP(404, "Comprobante no encontrado.")
            import comprobante_pdf as cp
            self._archivo(Path("x.pdf"), "application/pdf", f"{fila['serie']}-{fila['numero']:08d}.pdf",
                          cp.pdf_bytes(conn, id_comp))
            return None

        # ---- enviar el comprobante por correo (PDF adjunto)
        m = re.fullmatch(r"/api/comprobantes/(\d+)/enviar", ruta)
        if metodo == "POST" and m:
            s = self._sesion(conn)
            if not s:
                raise ErrorHTTP(401, "Inicie sesión para enviar el comprobante.")
            id_comp = int(m.group(1))
            fila = conn.execute("""SELECT c.serie, c.numero, c.nombre_receptor, v.id_cliente FROM comprobante c
                                   JOIN venta v ON v.id = c.id_venta WHERE c.id = ?""", (id_comp,)).fetchone()
            if not fila or (s["tipo"] == "CLIENTE" and fila["id_cliente"] != s["id_cliente"]):
                raise ErrorHTTP(404, "Comprobante no encontrado.")
            if s.get("solo_lectura"):
                raise ErrorHTTP(403, db.MENSAJE_SOLO_LECTURA)
            import comprobante_pdf as cp
            import envios
            nombre = f"{fila['serie']}-{fila['numero']:08d}"
            r = envios.enviar_correo(self._cuerpo().get("para", ""), f"Comprobante {nombre} — {config.EMPRESA['razon_social']}",
                                     f"Estimado(a) {fila['nombre_receptor']}:\n\nAdjuntamos su comprobante electrónico.\n\n"
                                     f"{sv.resumen_comprobante(conn, id_comp)}\n\nGracias por su compra.",
                                     [(f"{nombre}.pdf", cp.pdf_bytes(conn, id_comp))], conn)
            return {"ok": True, "mensaje": f"Comprobante enviado a {', '.join(r['destinatarios'])}."}

        # ---- personal de la empresa
        if ruta.startswith("/api/personal/"):
            s = self._sesion(conn, "PERSONAL")
            r = self._api_gestion(conn, metodo, ruta, query, s)
            if r is not False:
                return r
            if metodo == "GET" and ruta == "/api/personal/resumen":
                return {"perfil": s, "resumen": sw.resumen_personal(conn)}
            if metodo == "GET" and ruta == "/api/personal/pedidos":
                estado = (query.get("estado") or [None])[0]
                return {"pedidos": sw.listar_pedidos(conn, estado=estado or None)}
            m = re.fullmatch(r"/api/personal/pedidos/(\d+)/(confirmar|rechazar)", ruta)
            if metodo == "POST" and m:
                if s["solo_lectura"]:
                    raise ErrorHTTP(403, db.MENSAJE_SOLO_LECTURA)
                if s["rol"] not in config.ROLES_PEDIDOS_WEB:
                    raise ErrorHTTP(403, "Su cargo no atiende pedidos web.")
                if m.group(2) == "confirmar":
                    r = sw.atender_pedido_web(conn, int(m.group(1)), s["id_usuario"], s["id_empleado"])
                    return {"ok": True, "venta": {k: r[k] for k in ("comprobante", "total", "id_comprobante",
                                                                    "estado_sunat", "pedido")}}
                sw.rechazar_pedido_web(conn, int(m.group(1)), s["id_usuario"], self._cuerpo().get("motivo", ""))
                return {"ok": True}
        raise ErrorHTTP(404, "Ruta de la API no encontrada.")

    # ------------------------------------------------------------ gestión (mismas funciones que el escritorio)
    @staticmethod
    def _alcance(s: dict, q: dict) -> dict:
        """Parámetros de consulta con el alcance del cargo: cajero = lo suyo, encargado = su local."""
        def uno(k):
            v = (q.get(k) or [""])[0]
            return v.strip() if isinstance(v, str) else v
        p = {k: uno(k) for k in ("desde", "hasta", "id_usuario", "id_tienda", "id_turno", "id_caja", "periodo",
                                 "modulo", "texto")}
        for k in ("id_usuario", "id_tienda", "id_turno", "id_caja"):
            p[k] = int(p[k]) if p[k] and str(p[k]).isdigit() else None
        if s["rol"] in ("CAJERO", "VENDEDOR"):
            p["id_usuario"] = s["id_usuario"]
        elif s["rol"] == "ENCARGADO":
            p["id_tienda"] = s.get("id_tienda")
        return p

    @staticmethod
    def _exigir(s: dict, roles: tuple, accion: str = "consultar esta sección") -> None:
        if s["rol"] not in roles:
            raise ErrorHTTP(403, f"Su cargo ({s['rol'].title()}) no puede {accion}.")

    def _turno_visible(self, conn, s: dict, id_turno: int) -> None:
        t = conn.execute("SELECT id_usuario, id_tienda FROM turno_caja WHERE id = ?", (id_turno,)).fetchone()
        if not t:
            raise ErrorHTTP(404, "Turno no encontrado.")
        if s["rol"] in ("CAJERO", "VENDEDOR") and t["id_usuario"] != s["id_usuario"]:
            raise ErrorHTTP(403, "Solo puede ver sus propios turnos.")
        if s["rol"] == "ENCARGADO" and t["id_tienda"] != s.get("id_tienda"):
            raise ErrorHTTP(403, "Solo puede ver los turnos de su local.")

    def _api_gestion(self, conn, metodo: str, ruta: str, q: dict, s: dict):
        import reportes as rp
        todos = ("GERENTE", "ADMINISTRADOR", "CONTADOR")
        if metodo == "GET" and ruta == "/api/personal/opciones":
            propio = s["rol"] in ("CAJERO", "VENDEDOR")
            cajeros = conn.execute("""SELECT u.id, u.nombre, u.username FROM usuario u WHERE u.solo_lectura = 0
                                      AND u.id IN (SELECT id_usuario FROM venta UNION SELECT id_usuario FROM turno_caja)
                                      ORDER BY u.nombre""").fetchall()
            ultima = conn.execute("SELECT MAX(substr(fecha, 1, 10)) FROM venta").fetchone()[0]
            import envios
            return {"reportes": [{"tipo": k, "nombre": v} for k, v in rp.REPORTES.items() if s["rol"] in rp.ROLES_REPORTE[k]],
                    "cajeros": [] if propio else [dict(c) for c in cajeros],
                    "locales": [dict(r) for r in conn.execute("SELECT id, nombre FROM tienda ORDER BY id")]
                    if s["rol"] in todos + ("GERENTE",) else [],
                    "modulos": bitacora.modulos(conn) if s["rol"] in ("GERENTE", "ADMINISTRADOR") else [],
                    "ultima_fecha": ultima, "correo_configurado": envios.correo_configurado(),
                    "alcance": "propio" if propio else ("local" if s["rol"] == "ENCARGADO" else "empresa"),
                    "puede_bitacora": s["rol"] in ("GERENTE", "ADMINISTRADOR"),
                    "puede_personal": s["rol"] == "GERENTE" and not s["solo_lectura"]}
        if metodo == "GET" and ruta == "/api/personal/ventas":
            p = self._alcance(s, q)
            filas = rp.ventas(conn, p["desde"], p["hasta"], p["id_usuario"], p["id_tienda"], p["texto"] or "",
                              limite=1000)
            emit = [f for f in filas if f["estado"] == "EMITIDA"]
            return {"ventas": filas, "total": round(sum(f["total"] for f in emit), 2), "n": len(filas),
                    "anuladas": len(filas) - len(emit)}
        if metodo == "GET" and ruta == "/api/personal/caja/turnos":
            p = self._alcance(s, q)
            return {"turnos": rp.turnos(conn, p["desde"] or "2000-01-01", p["hasta"], p["id_usuario"], p["id_tienda"], 200)}
        m = re.fullmatch(r"/api/personal/caja/turnos/(\d+)", ruta)
        if metodo == "GET" and m:
            self._turno_visible(conn, s, int(m.group(1)))
            d = rp.detalle_turno(conn, int(m.group(1)))
            d["resumen"] = dict(d["resumen"])
            return d
        r = self._api_cajas(conn, metodo, ruta, q, s)
        if r is not None:
            return r
        if metodo == "GET" and ruta == "/api/personal/cajeros":
            self._exigir(s, rp.ROLES_REPORTE["cajeros"])
            p = self._alcance(s, q)
            return {"cajeros": rp.resumen_cajeros(conn, p["desde"], p["hasta"], p["id_tienda"])}
        if metodo == "GET" and ruta == "/api/personal/cierre":
            self._exigir(s, rp.ROLES_REPORTE["cierre"])
            periodo = (q.get("periodo") or [""])[0][:7] or None
            if not periodo:
                periodo = (conn.execute("SELECT MAX(substr(fecha, 1, 7)) FROM venta").fetchone()[0] or db.ahora()[:7])
            return {"cierre": sv.cierre_mensual(conn, periodo)}
        if metodo == "GET" and ruta == "/api/personal/inventario":
            self._exigir(s, rp.ROLES_REPORTE["inventario"])
            p = self._alcance(s, q)
            return {"inventario": rp.inventario(conn, p["id_tienda"])}
        if metodo == "GET" and ruta == "/api/personal/bitacora":
            self._exigir(s, rp.ROLES_REPORTE["bitacora"])
            p = self._alcance(s, q)
            return {"eventos": bitacora.consultar(conn, p["desde"], p["hasta"], p["id_usuario"], p["modulo"],
                                                  p["texto"] or "", limite=1000)}
        if metodo == "POST" and ruta == "/api/personal/registro-copia":
            nombre = str(self._cuerpo().get("archivo", ""))[:120]
            bitacora.registrar(conn, "Envíos", "COPIA_USB", f"Portal web: guardó «{nombre}» en la unidad que eligió")
            return {"ok": True}
        if metodo == "GET" and ruta == "/api/personal/correo":
            import envios
            c = envios.leer_config()
            return {"configurado": bool(c), "remitente": c["remitente"] if c else ""}

        # ---- reportes PDF / Excel: descargar o enviar por correo
        m = re.fullmatch(r"/api/personal/reportes/(\w+)\.(pdf|xlsx)", ruta)
        if metodo == "GET" and m:
            tipo, formato = m.groups()
            datos_rep = self._reporte(conn, s, tipo, formato, self._alcance(s, q))
            tipo_mime = ("application/pdf" if formato == "pdf" else
                         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            self._archivo(Path("x"), tipo_mime, datos_rep[0], datos_rep[1])
            return None
        if metodo == "POST" and ruta == "/api/personal/reportes/enviar":
            import envios
            b = self._cuerpo()
            q2 = {k: [str(v)] for k, v in (b.get("params") or {}).items() if v not in (None, "")}
            p = self._alcance(s, q2)
            formatos = [f for f in (b.get("formatos") or ["pdf"]) if f in ("pdf", "xlsx")] or ["pdf"]
            adjuntos = [self._reporte(conn, s, b.get("tipo", ""), f, p) for f in formatos]
            titulo = rp.REPORTES[b["tipo"]]
            cuerpo = (str(b.get("mensaje") or "").strip()[:2000] or
                      f"Adjuntamos el documento «{titulo}» generado en el Sistema Integral de Ventas.")
            r = envios.enviar_correo(b.get("para", ""), f"{titulo} — {config.EMPRESA['razon_social']}",
                                     f"{cuerpo}\n\nEnviado por {s['nombre']} ({s['cargo']}) desde el portal web.",
                                     adjuntos, conn)
            return {"ok": True, "mensaje": f"Enviado a {', '.join(r['destinatarios'])} con "
                                           f"{', '.join(n for n, _ in adjuntos)}."}

        # ---- personal y códigos de acceso (solo gerente)
        if metodo == "GET" and ruta == "/api/personal/personal":
            self._exigir(s, ("GERENTE", "ADMINISTRADOR"))
            filas = conn.execute("""SELECT u.id, u.username, u.nombre, r.nombre AS rol, COALESCE(e.cargo, r.nombre) AS cargo,
                                    t.nombre AS local, u.activo, u.solo_lectura,
                                    (SELECT MAX(b.fecha) FROM bitacora b WHERE b.id_usuario = u.id
                                     AND b.accion = 'INICIO_SESION') AS ultimo_ingreso
                                    FROM usuario u JOIN rol r ON r.id = u.id_rol LEFT JOIN empleado e ON e.id_usuario = u.id
                                    LEFT JOIN tienda t ON t.id = u.id_tienda ORDER BY u.activo DESC, r.id, u.nombre""")
            return {"personal": [dict(f) for f in filas]}
        m = re.fullmatch(r"/api/personal/personal/(\d+)/(activar|desactivar|codigo)", ruta)
        if metodo == "POST" and m:
            self._exigir(s, ("GERENTE",), "administrar al personal")
            if s["solo_lectura"]:
                raise ErrorHTTP(403, db.MENSAJE_SOLO_LECTURA)
            uid, accion = int(m.group(1)), m.group(2)
            objetivo = conn.execute("SELECT solo_lectura, username FROM usuario WHERE id = ?", (uid,)).fetchone()
            if not objetivo:
                raise ErrorHTTP(404, "Trabajador no encontrado.")
            if uid == s["id_usuario"] and accion == "desactivar":
                raise ErrorHTTP(422, "No puede desactivar su propia cuenta.")
            if objetivo["solo_lectura"]:
                raise ErrorHTTP(422, "La cuenta de prueba no se modifica desde el portal.")
            if accion == "codigo":
                codigo = sv.regenerar_codigo(conn, uid)
                return {"ok": True, "codigo": codigo,
                        "mensaje": f"Nuevo código de acceso de {objetivo['username']}: entrégueselo en persona."}
            sv.cambiar_estado_usuario(conn, uid, accion == "activar")
            return {"ok": True}
        return False

    # ------------------------------------------------------------ cajas: abrir, egresos, cierre y movimientos
    ROLES_OPERAN_CAJA = ("GERENTE", "ADMINISTRADOR", "ENCARGADO", "CAJERO")

    def _local_caja(self, conn, s: dict, q: dict) -> int:
        """Local cuyas cajas se ven: el propio (cajero, encargado) o el elegido (gerencia)."""
        if s["rol"] in ("CAJERO", "VENDEDOR", "ENCARGADO") and s.get("id_tienda"):
            return s["id_tienda"]
        v = (q.get("id_tienda") or [""])[0]
        if str(v).isdigit():
            return int(v)
        return s.get("id_tienda") or conn.execute("SELECT MIN(id) FROM tienda").fetchone()[0]

    def _turno_operable(self, conn, s: dict, id_turno: int) -> sqlite3.Row:
        if s["solo_lectura"]:
            raise ErrorHTTP(403, db.MENSAJE_SOLO_LECTURA)
        self._exigir(s, self.ROLES_OPERAN_CAJA, "operar la caja")
        self._turno_visible(conn, s, id_turno)
        t = conn.execute("SELECT * FROM turno_caja WHERE id = ?", (id_turno,)).fetchone()
        if t["estado"] != "ABIERTO":
            raise ErrorHTTP(422, "Esa caja ya está cerrada.")
        if not sv.puede_operar_turno(conn, id_turno, s["id_usuario"]):
            raise ErrorHTTP(403, "Solo el responsable de la caja o un supervisor pueden operarla.")
        return t

    def _api_cajas(self, conn, metodo: str, ruta: str, q: dict, s: dict):
        import reportes as rp
        if metodo == "GET" and ruta == "/api/personal/caja/cajas":
            id_tienda = self._local_caja(conn, s, q)
            propio = s["rol"] in ("CAJERO", "VENDEDOR")
            cajas = sv.cajas(conn, id_tienda)
            if propio:
                cajas = [c for c in cajas if not c["abierta"] or c["id_responsable"] == s["id_usuario"]]
            supervisa = s["rol"] in config.ROLES_SUPERVISAN_CAJA and not s["solo_lectura"]
            resp = sv.responsables_posibles(conn, id_tienda)
            if not supervisa:
                resp = [r for r in resp if r["id"] == s["id_usuario"]]
            return {"id_tienda": id_tienda, "cajas": cajas, "responsables": resp, "supervisa": supervisa,
                    "puede_operar": s["rol"] in self.ROLES_OPERAN_CAJA and not s["solo_lectura"],
                    "denominaciones": list(config.DENOMINACIONES)}
        if metodo == "POST" and ruta == "/api/personal/caja/abrir":
            if s["solo_lectura"]:
                raise ErrorHTTP(403, db.MENSAJE_SOLO_LECTURA)
            self._exigir(s, self.ROLES_OPERAN_CAJA, "abrir cajas")
            b = self._cuerpo()
            id_tienda = self._local_caja(conn, s, {"id_tienda": [str(b.get("id_tienda") or "")]})
            try:
                id_resp = int(b.get("id_responsable") or s["id_usuario"])
                monto = float(b.get("monto", 0))
                id_caja = int(b["id_caja"]) if b.get("id_caja") else None
            except (TypeError, ValueError):
                raise ErrorHTTP(422, "Datos de apertura inválidos.")
            id_turno = sv.abrir_turno(conn, id_tienda, id_resp, monto, id_caja=id_caja, abierto_por=s["id_usuario"])
            return {"ok": True, "id_turno": id_turno}
        m = re.fullmatch(r"/api/personal/caja/turnos/(\d+)/(egreso|cerrar)", ruta)
        if metodo == "POST" and m:
            id_turno = int(m.group(1))
            self._turno_operable(conn, s, id_turno)
            b = self._cuerpo()
            if m.group(2) == "egreso":
                try:
                    monto = float(b.get("monto", 0))
                except (TypeError, ValueError):
                    raise ErrorHTTP(422, "Monto inválido.")
                sv.registrar_egreso(conn, id_turno, str(b.get("concepto", "")), monto, id_usuario=s["id_usuario"])
                return {"ok": True}
            try:
                conteo = {float(k): int(v or 0) for k, v in (b.get("conteo") or {}).items()}
            except (TypeError, ValueError):
                raise ErrorHTTP(422, "Conteo de billetes y monedas inválido.")
            if any(v < 0 for v in conteo.values()) or any(k not in config.DENOMINACIONES for k in conteo):
                raise ErrorHTTP(422, "Conteo de billetes y monedas inválido.")
            res = sv.cerrar_turno(conn, id_turno, conteo, str(b.get("justificacion", "")), id_usuario=s["id_usuario"])
            return {"ok": True, "resultado": res}
        if metodo == "GET" and ruta == "/api/personal/caja/movimientos":
            p = self._alcance(s, q)
            if s["rol"] in ("CAJERO", "VENDEDOR"):
                p["id_tienda"] = None
            filas = rp.movimientos(conn, p["desde"], p["hasta"], p["id_usuario"], p["id_tienda"], p["id_caja"], 2000)
            for f in filas:
                f["tipo_txt"] = rp.TIPO_MOV[f["tipo"]]
            return {"movimientos": filas}
        return None

    def _reporte(self, conn, s: dict, tipo: str, formato: str, p: dict) -> tuple[str, bytes]:
        import reportes as rp
        if tipo not in rp.REPORTES:
            raise ErrorHTTP(404, "Reporte desconocido.")
        self._exigir(s, rp.ROLES_REPORTE[tipo], "generar este reporte")
        if s["solo_lectura"]:
            raise ErrorHTTP(403, "La cuenta de prueba solo consulta: no genera ni envía reportes.")
        if tipo == "turno":
            if not p["id_turno"]:
                raise ErrorHTTP(422, "Indique el turno.")
            self._turno_visible(conn, s, p["id_turno"])
        if tipo == "bitacora":
            p["id_tienda"] = None
        return rp.generar(conn, tipo, formato, p, f"{s['nombre']} ({s['usuario']}) · portal web")


class ReservaConexiones:
    """
    Conexiones a la base en la nube que se reutilizan entre peticiones.

    Abrir una conexión a PostgreSQL (Neon) cuesta más de 1 s; antes se abría una en cada clic del portal.
    Ahora la conexión vuelve aquí al terminar la petición y la siguiente la reutiliza. Con SQLite (portal en la
    laptop) abrir es instantáneo y cada petición sigue usando su propia conexión.
    """
    MAXIMO = 4          # conexiones guardadas a la vez
    VIDA = 240          # s sin uso: Neon se suspende a los 5 min y cortaría las conexiones más viejas

    def __init__(self):
        self._libres: list[tuple[object, object, float]] = []     # (origen, conexión, último uso)
        self._candado = threading.Lock()

    def tomar(self):
        origen, ahora = db.origen_por_defecto(), time.monotonic()
        with self._candado:
            while self._libres:
                o, conn, uso = self._libres.pop()
                if o == origen and ahora - uso < self.VIDA and not conn._pg.closed:
                    return conn
                self._cerrar(conn)
        return db.conectar()

    def devolver(self, conn, sana: bool) -> None:
        if not db.es_pg(conn) or not sana:
            return self._cerrar(conn)
        try:
            import psycopg
            if conn._pg.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
                return self._cerrar(conn)           # quedó una transacción a medias: no se reutiliza
            bitacora.fijar_sesion(conn, None)        # la próxima petición no hereda al usuario anterior
            if conn._solo_lectura:
                db.modo_solo_lectura(conn, False)    # ni el modo de solo lectura de la cuenta de prueba
        except Exception:  # noqa: BLE001
            return self._cerrar(conn)
        with self._candado:
            if len(self._libres) < self.MAXIMO:
                self._libres.append((db.origen_por_defecto(), conn, time.monotonic()))
                return
        self._cerrar(conn)

    def cerrar_todas(self) -> None:
        with self._candado:
            libres, self._libres = self._libres, []
        for _o, conn, _u in libres:
            self._cerrar(conn)

    @staticmethod
    def _cerrar(conn) -> None:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


class ServidorExclusivo(ThreadingHTTPServer):
    """Servidor que no comparte su puerto con otro proceso (si el puerto está ocupado, avisa)."""
    allow_reuse_address = False

    def server_close(self):
        super().server_close()
        reserva = getattr(self, "reserva", None)
        if reserva:
            reserva.cerrar_todas()


def crear_servidor(puerto: int | None = None, red: bool = False) -> ThreadingHTTPServer:
    config.asegurar_carpetas()
    db.inicializar().close()            # crea las tablas nuevas si la base es anterior
    # puerto=0 → el sistema elige uno libre (pruebas). Sin reutilizar direcciones: en Windows eso permitiría que dos
    # servidores compartan el mismo puerto y las peticiones lleguen al equivocado.
    ServidorExclusivo.allow_reuse_address = False
    servidor = ServidorExclusivo(("0.0.0.0" if red else "127.0.0.1",
                                  config.WEB["puerto"] if puerto is None else puerto), Manejador)
    servidor.daemon_threads = True
    servidor.reserva = ReservaConexiones()
    return servidor


def main() -> None:
    p = argparse.ArgumentParser(description="Servidor web de Quesos de Altura (API + portal)")
    p.add_argument("--puerto", type=int, default=config.WEB["puerto"])
    p.add_argument("--red", action="store_true", help="aceptar conexiones de otros equipos de la red local")
    a = p.parse_args()
    if os.environ.get("PORT"):          # en la nube: escuchar en todas las interfaces, en el puerto asignado
        a.red = True
        if not config.DATABASE_URL:
            # Sin base en la nube el portal abriría una base vacía y temporal (el servicio la borra al reiniciarse).
            raise SystemExit("Falta la variable QUESOS_DB_URL con la dirección postgresql:// de la base: "
                             "el portal no arranca sin ella.")
    s = crear_servidor(a.puerto, a.red)
    print(f"Servidor de Quesos de Altura en http://127.0.0.1:{a.puerto}/portal/  (Ctrl + C para detener)")
    if a.red:
        print("Modo red: otros equipos de su red pueden entrar con la IP de esta computadora.")
    try:
        s.serve_forever()
    except KeyboardInterrupt:
        print("\nServidor detenido.")
    finally:
        s.server_close()


if __name__ == "__main__":
    main()
