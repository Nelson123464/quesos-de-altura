"""
envios.py — Entregar documentos fuera del sistema: por correo electrónico o copiándolos a una memoria USB.

Correo
    * El gerente configura UNA cuenta de envío (Gestión del gerente → «Correo de envío»): servidor SMTP, puerto,
      usuario y contraseña de aplicación. Se guarda en data/correo.json (fuera del ZIP); en Windows la contraseña
      se cifra con DPAPI, así solo esta cuenta de Windows puede leerla.
    * enviar_correo(...) manda el mensaje con los PDF/Excel adjuntos (SSL o STARTTLS).
    * Sin cuenta configurada, crear_borrador(...) arma el correo con los adjuntos (.eml) y lo abre en el programa de
      correo de Windows (Outlook, Correo) listo para pulsar «Enviar». Nada queda sin poder enviarse.

USB
    * unidades_extraibles() lista las memorias USB y discos externos conectados (Windows: tipo de unidad extraíble).
    * copiar_a_unidad(archivos, "E:\\") copia a E:\\QuesosDeAltura\\<fecha>\\ y verifica cada copia (tamaño y SHA-256).

Todo envío y copia queda en la bitácora.
"""
from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
import platform
import re
import shutil
import smtplib
import ssl
import string
from datetime import datetime
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path

import bitacora
import config
from database import ErrorNegocio

ARCHIVO_CORREO = config.DATA_DIR / "correo.json"
CARPETA_BORRADORES = config.DATA_DIR / "borradores"
PATRON_CORREO = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
PROVEEDORES = {   # valores típicos para que el gerente solo escriba su correo y la contraseña de aplicación
    "gmail.com": ("smtp.gmail.com", 465, "SSL"),
    "outlook.com": ("smtp-mail.outlook.com", 587, "STARTTLS"),
    "hotmail.com": ("smtp-mail.outlook.com", 587, "STARTTLS"),
    "live.com": ("smtp-mail.outlook.com", 587, "STARTTLS"),
    "yahoo.com": ("smtp.mail.yahoo.com", 465, "SSL"),
    "icloud.com": ("smtp.mail.me.com", 587, "STARTTLS"),
}


# ===========================================================================
# Cifrado de la contraseña (DPAPI en Windows)
# ===========================================================================
def _dpapi(datos: bytes, cifrar: bool) -> bytes | None:
    if platform.system() != "Windows":
        return None
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    entrada = BLOB(len(datos), ctypes.cast(ctypes.create_string_buffer(datos, len(datos)), ctypes.POINTER(ctypes.c_char)))
    salida = BLOB()
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    funcion = crypt32.CryptProtectData if cifrar else crypt32.CryptUnprotectData
    ok = funcion(ctypes.byref(entrada), None, None, None, None, 0, ctypes.byref(salida))
    if not ok:
        return None
    try:
        return ctypes.string_at(salida.pbData, salida.cbData)
    finally:
        kernel32.LocalFree(salida.pbData)


def _ocultar(clave: str) -> str:
    cifrada = _dpapi(clave.encode("utf-8"), True)
    return ("dpapi:" + base64.b64encode(cifrada).decode()) if cifrada else ("b64:" + base64.b64encode(
        clave.encode("utf-8")).decode())


def _revelar(valor: str) -> str:
    if valor.startswith("dpapi:"):
        plano = _dpapi(base64.b64decode(valor[6:]), False)
        if plano is None:
            raise ErrorNegocio("No se pudo leer la contraseña del correo en esta computadora: vuelva a configurarla.")
        return plano.decode("utf-8")
    if valor.startswith("b64:"):
        return base64.b64decode(valor[4:]).decode("utf-8")
    return valor


# ===========================================================================
# Configuración
# ===========================================================================
def sugerir_servidor(correo: str) -> tuple[str, int, str]:
    dominio = correo.split("@")[-1].lower().strip()
    return PROVEEDORES.get(dominio, (f"smtp.{dominio}" if dominio else "", 587, "STARTTLS"))


def leer_config() -> dict | None:
    if not ARCHIVO_CORREO.exists():
        return None
    try:
        datos = json.loads(ARCHIVO_CORREO.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return datos if datos.get("servidor") and datos.get("usuario") else None


def correo_configurado() -> bool:
    return leer_config() is not None


def guardar_config(servidor: str, puerto: int, seguridad: str, usuario: str, clave: str,
                   remitente: str = "", nombre: str = "", conn=None) -> None:
    usuario, remitente = usuario.strip(), (remitente or usuario).strip()
    if not servidor.strip() or not usuario:
        raise ErrorNegocio("Indique el servidor SMTP y el usuario (correo) de la cuenta de envío.")
    if not PATRON_CORREO.match(remitente):
        raise ErrorNegocio("El correo remitente no es válido.")
    if seguridad not in ("SSL", "STARTTLS", "NINGUNA"):
        raise ErrorNegocio("Seguridad: SSL, STARTTLS o NINGUNA.")
    anterior = leer_config() or {}
    datos = {"servidor": servidor.strip(), "puerto": int(puerto), "seguridad": seguridad, "usuario": usuario,
             "clave": _ocultar(clave) if clave else anterior.get("clave", ""), "remitente": remitente,
             "nombre": (nombre or config.EMPRESA["razon_social"]).strip(), "actualizado": datetime.now().isoformat(" ", "seconds")}
    if not datos["clave"]:
        raise ErrorNegocio("Escriba la contraseña (o contraseña de aplicación) de la cuenta de envío.")
    ARCHIVO_CORREO.parent.mkdir(parents=True, exist_ok=True)
    ARCHIVO_CORREO.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
    if conn is not None:
        bitacora.registrar(conn, "Configuración", "CONFIG_CORREO", f"Cuenta de envío {remitente} ({servidor}:{puerto})")


def borrar_config() -> None:
    if ARCHIVO_CORREO.exists():
        ARCHIVO_CORREO.unlink()


# ===========================================================================
# Correo
# ===========================================================================
def validar_destinatarios(texto: str) -> list[str]:
    lista = [d.strip() for d in re.split(r"[;,\s]+", texto or "") if d.strip()]
    if not lista:
        raise ErrorNegocio("Escriba al menos un correo de destino.")
    malos = [d for d in lista if not PATRON_CORREO.match(d)]
    if malos:
        raise ErrorNegocio(f"Correo no válido: {', '.join(malos)}")
    if len(lista) > 20:
        raise ErrorNegocio("Máximo 20 destinatarios por envío.")
    return lista


def _mensaje(destinatarios: list[str], asunto: str, cuerpo: str, adjuntos: list[tuple[str, bytes]],
             remitente: str, nombre: str) -> EmailMessage:
    m = EmailMessage()
    m["From"] = formataddr((nombre, remitente)) if remitente else nombre
    m["To"] = ", ".join(destinatarios)
    m["Subject"] = asunto
    m["Message-ID"] = make_msgid(domain=(remitente.split("@")[-1] if "@" in remitente else "quesosdealtura.local"))
    pie = (f"\n\n--\n{config.EMPRESA['razon_social']} · RUC {config.EMPRESA['ruc']}\n{config.EMPRESA['direccion']}\n"
           f"WhatsApp +51 {config.EMPRESA['whatsapp']} · {config.EMPRESA['correo']}\n\n"
           "Ejercicio práctico: Quesos de Altura S.A.C. es un proyecto empresarial en fase de desarrollo. "
           "Los documentos adjuntos son simulaciones académicas sin validez tributaria.")
    m.set_content(cuerpo.strip() + pie)
    for nombre_arch, datos in adjuntos:
        tipo = mimetypes.guess_type(nombre_arch)[0] or "application/octet-stream"
        principal, secundario = tipo.split("/", 1)
        m.add_attachment(datos, maintype=principal, subtype=secundario, filename=nombre_arch)
    return m


def _adjuntos(archivos) -> list[tuple[str, bytes]]:
    res, total = [], 0
    for a in archivos or []:
        if isinstance(a, tuple):
            nombre, datos = a
        else:
            ruta = Path(a)
            if not ruta.is_file():
                raise ErrorNegocio(f"No existe el archivo {ruta.name}.")
            nombre, datos = ruta.name, ruta.read_bytes()
        total += len(datos)
        res.append((nombre, datos))
    if total > 20 * 1024 * 1024:
        raise ErrorNegocio("Los adjuntos superan 20 MB: envíelos en partes o cópielos a una USB.")
    return res


def enviar_correo(destinatarios: str | list[str], asunto: str, cuerpo: str, archivos=None, conn=None,
                  smtp_factory=None) -> dict:
    """
    Envía el correo con la cuenta configurada. archivos: rutas o tuplas (nombre, bytes).
    smtp_factory: solo para pruebas (reemplaza smtplib.SMTP/SMTP_SSL).
    """
    cfg = leer_config()
    if not cfg:
        raise ErrorNegocio("Falta configurar la cuenta de correo de envío (Gestión del gerente → Correo de envío).")
    dest = destinatarios if isinstance(destinatarios, list) else validar_destinatarios(destinatarios)
    adj = _adjuntos(archivos)
    msg = _mensaje(dest, asunto, cuerpo, adj, cfg["remitente"], cfg.get("nombre") or config.EMPRESA["razon_social"])
    clave = _revelar(cfg["clave"])
    try:
        if smtp_factory:
            servidor = smtp_factory(cfg)
        elif cfg["seguridad"] == "SSL":
            servidor = smtplib.SMTP_SSL(cfg["servidor"], cfg["puerto"], timeout=25,
                                        context=ssl.create_default_context())
        else:
            servidor = smtplib.SMTP(cfg["servidor"], cfg["puerto"], timeout=25)
        with servidor as s:
            if cfg["seguridad"] == "STARTTLS" and not smtp_factory:
                s.starttls(context=ssl.create_default_context())
            if clave:
                s.login(cfg["usuario"], clave)
            s.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        raise ErrorNegocio("El servidor de correo rechazó el usuario o la contraseña. En Gmail use una "
                           "«contraseña de aplicación» (Cuenta de Google → Seguridad → Verificación en 2 pasos).") from None
    except (smtplib.SMTPException, OSError) as exc:
        raise ErrorNegocio(f"No se pudo enviar el correo: {exc}") from None
    if conn is not None:
        bitacora.registrar(conn, "Envíos", "ENVIO_CORREO", f"A {', '.join(dest)} · «{asunto}» · "
                           f"{', '.join(n for n, _ in adj) or 'sin adjuntos'}")
    return {"ok": True, "destinatarios": dest, "adjuntos": [n for n, _ in adj]}


def crear_borrador(destinatarios: str, asunto: str, cuerpo: str, archivos=None, conn=None) -> Path:
    """
    Sin cuenta configurada: guarda el correo con sus adjuntos como .eml marcado como borrador (X-Unsent: 1).
    Al abrirlo, Outlook o la app Correo lo muestran listo para revisar y pulsar «Enviar».
    """
    dest = [d.strip() for d in re.split(r"[;,\s]+", destinatarios or "") if d.strip()]
    malos = [d for d in dest if not PATRON_CORREO.match(d)]
    if malos:
        raise ErrorNegocio(f"Correo no válido: {', '.join(malos)}")
    adj = _adjuntos(archivos)
    msg = _mensaje(dest, asunto, cuerpo, adj, "", config.EMPRESA["razon_social"])
    del msg["From"]
    msg["X-Unsent"] = "1"
    CARPETA_BORRADORES.mkdir(parents=True, exist_ok=True)
    seguro = re.sub(r"[^\w\-]+", "_", asunto)[:60]
    ruta = CARPETA_BORRADORES / f"{datetime.now():%Y%m%d_%H%M%S}_{seguro}.eml"
    ruta.write_bytes(bytes(msg))
    if conn is not None:
        bitacora.registrar(conn, "Envíos", "ENVIO_CORREO", f"Borrador para {', '.join(dest) or '(sin destinatario)'} · "
                           f"«{asunto}» · {', '.join(n for n, _ in adj)}")
    return ruta


# ===========================================================================
# USB y discos externos
# ===========================================================================
def unidades_extraibles() -> list[dict]:
    """Memorias USB y discos externos conectados: [{"ruta": "E:\\", "etiqueta": "KINGSTON", "libre_gb": 12.3}]."""
    res = []
    if platform.system() == "Windows":
        import ctypes
        k32 = ctypes.windll.kernel32
        mascara = k32.GetLogicalDrives()
        for i, letra in enumerate(string.ascii_uppercase):
            if not mascara & (1 << i) or letra in "AB":
                continue
            raiz = f"{letra}:\\"
            if k32.GetDriveTypeW(ctypes.c_wchar_p(raiz)) != 2:       # 2 = DRIVE_REMOVABLE
                continue
            etiqueta = ctypes.create_unicode_buffer(261)
            if not k32.GetVolumeInformationW(ctypes.c_wchar_p(raiz), etiqueta, 261, None, None, None, None, 0):
                continue                                              # lector sin tarjeta
            try:
                libre = shutil.disk_usage(raiz).free / 1024 ** 3
            except OSError:
                continue
            res.append({"ruta": raiz, "etiqueta": etiqueta.value or "Unidad extraíble", "libre_gb": round(libre, 1)})
    else:
        for base in (Path("/media"), Path("/Volumes"), Path("/run/media")):
            if base.exists():
                for p in base.rglob("*"):
                    if p.is_dir() and os.path.ismount(p):
                        res.append({"ruta": str(p), "etiqueta": p.name,
                                    "libre_gb": round(shutil.disk_usage(p).free / 1024 ** 3, 1)})
    return res


def _sha(ruta: Path) -> str:
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        for bloque in iter(lambda: f.read(1 << 20), b""):
            h.update(bloque)
    return h.hexdigest()


def copiar_a_unidad(archivos, destino: str | Path, conn=None, subcarpeta: str | None = None) -> list[Path]:
    """
    Copia los archivos a <destino>\\QuesosDeAltura\\<AAAA-MM-DD>\\ y verifica cada copia (tamaño y SHA-256).
    archivos: rutas o tuplas (nombre, bytes). Devuelve las rutas copiadas.
    """
    base = Path(destino)
    if not base.exists():
        raise ErrorNegocio(f"La unidad {destino} no está disponible: conecte la memoria USB y vuelva a intentar.")
    carpeta = base / "QuesosDeAltura" / (subcarpeta or datetime.now().strftime("%Y-%m-%d"))
    try:
        carpeta.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ErrorNegocio(f"No se puede escribir en {destino}: {exc}") from None
    copiados = []
    for nombre, datos in _adjuntos(archivos):
        final = carpeta / nombre
        if final.exists():
            final = carpeta / f"{final.stem}_{datetime.now():%H%M%S}{final.suffix}"
        try:
            final.write_bytes(datos)
            os.sync() if hasattr(os, "sync") else None
        except OSError as exc:
            raise ErrorNegocio(f"No se pudo copiar {nombre}: {exc}") from None
        if final.stat().st_size != len(datos) or _sha(final) != hashlib.sha256(datos).hexdigest():
            raise ErrorNegocio(f"La copia de {nombre} no coincide con el original: revise la memoria USB.")
        copiados.append(final)
    if conn is not None:
        bitacora.registrar(conn, "Envíos", "COPIA_USB", f"{len(copiados)} archivo(s) a {carpeta}: "
                           f"{', '.join(p.name for p in copiados)}")
    return copiados
