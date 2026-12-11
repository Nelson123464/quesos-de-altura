"""
comprobante_pdf.py — Representación impresa de boletas, facturas y notas de crédito con el logo de la empresa.

Diseño de comprobante electrónico peruano (A4): logo y datos del emisor, recuadro con RUC, tipo y serie-número,
datos del adquirente, detalle, totales con IGV, importe en letras, forma de pago y código de verificación.
Al pie, una nota visible: es un EJERCICIO PRÁCTICO de una empresa en fase de desarrollo, sin validez tributaria.

Se genera con Pillow (ya viene con el proyecto): PNG para la vista previa del panel y PDF para imprimir,
guardar o enviar. Lo usan el sistema de escritorio (panel del comprobante) y el portal web.
"""
from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import config
import services as sv

ANCHO, ALTO = 1240, 1754          # A4 a 150 ppp
MARGEN = 70
AZUL = (27, 42, 74)
DORADO = (183, 142, 62)
CREMA = (250, 246, 236)
GRIS = (96, 104, 120)
GRIS_LINEA = (205, 210, 218)
ROJO = (166, 25, 46)
LOGO = config.BASE_DIR / "assets" / "logo.png"
NOTA_PRACTICA = ("EJERCICIO PRÁCTICO — Quesos de Altura S.A.C. es un proyecto empresarial en fase de desarrollo "
                 "(Informática Empresarial, FIE – UNA Puno). Este comprobante es una simulación académica y no "
                 "tiene validez tributaria.")
TITULOS = {"BOLETA": "BOLETA DE VENTA ELECTRÓNICA", "FACTURA": "FACTURA ELECTRÓNICA",
           "NOTA_CREDITO": "NOTA DE CRÉDITO ELECTRÓNICA"}


def _fuente(nombre: str, tam: int) -> ImageFont.FreeTypeFont:
    for ruta in (Path("C:/Windows/Fonts") / nombre, Path("/usr/share/fonts/truetype/dejavu") / "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(str(ruta), tam)
        except OSError:
            continue
    return ImageFont.load_default(tam)


F = {"titulo": _fuente("georgiab.ttf", 40), "razon": _fuente("georgiab.ttf", 34), "h": _fuente("arialbd.ttf", 22),
     "n": _fuente("arial.ttf", 21), "p": _fuente("arial.ttf", 18), "pb": _fuente("arialbd.ttf", 18),
     "caja": _fuente("arialbd.ttf", 28), "total": _fuente("arialbd.ttf", 30), "nota": _fuente("arialbd.ttf", 19)}

# ---------------------------------------------------------------------------
# Importe en letras (como exige la representación impresa)
# ---------------------------------------------------------------------------
_U = ["", "UNO", "DOS", "TRES", "CUATRO", "CINCO", "SEIS", "SIETE", "OCHO", "NUEVE", "DIEZ", "ONCE", "DOCE", "TRECE",
      "CATORCE", "QUINCE", "DIECISÉIS", "DIECISIETE", "DIECIOCHO", "DIECINUEVE", "VEINTE", "VEINTIUNO", "VEINTIDÓS",
      "VEINTITRÉS", "VEINTICUATRO", "VEINTICINCO", "VEINTISÉIS", "VEINTISIETE", "VEINTIOCHO", "VEINTINUEVE"]
_D = ["", "", "", "TREINTA", "CUARENTA", "CINCUENTA", "SESENTA", "SETENTA", "OCHENTA", "NOVENTA"]
_C = ["", "CIENTO", "DOSCIENTOS", "TRESCIENTOS", "CUATROCIENTOS", "QUINIENTOS", "SEISCIENTOS", "SETECIENTOS",
      "OCHOCIENTOS", "NOVECIENTOS"]


def _cientos(n: int) -> str:
    if n == 100:
        return "CIEN"
    c, r = divmod(n, 100)
    if r < 30:
        resto = _U[r]
    else:
        d, u = divmod(r, 10)
        resto = _D[d] + (f" Y {_U[u]}" if u else "")
    return " ".join(x for x in (_C[c], resto) if x)


def importe_en_letras(monto: float) -> str:
    """67.50 → 'SESENTA Y SIETE CON 50/100 SOLES'."""
    entero = int(round(monto, 2))
    if round(monto, 2) < entero:
        entero -= 1
    cent = int(round((monto - entero) * 100))
    if cent == 100:
        entero, cent = entero + 1, 0
    millones, resto = divmod(entero, 1_000_000)
    miles, unidades = divmod(resto, 1000)
    partes = []
    if millones:
        partes.append("UN MILLÓN" if millones == 1 else f"{_cientos(millones)} MILLONES")
    if miles:
        partes.append("MIL" if miles == 1 else f"{_cientos(miles)} MIL")
    if unidades:
        partes.append(_cientos(unidades))
    texto = " ".join(partes) or "CERO"
    texto = texto.replace("VEINTIUNO MIL", "VEINTIÚN MIL").replace("UNO MIL", "UN MIL")
    return f"{texto} CON {cent:02d}/100 SOLES"


# ---------------------------------------------------------------------------
# Dibujo
# ---------------------------------------------------------------------------
def _ajustar(draw: ImageDraw.ImageDraw, texto: str, fuente, ancho: int) -> list[str]:
    palabras, lineas, actual = texto.split(), [], ""
    for p in palabras:
        prueba = f"{actual} {p}".strip()
        if draw.textlength(prueba, font=fuente) <= ancho:
            actual = prueba
        else:
            lineas.append(actual)
            actual = p
    if actual:
        lineas.append(actual)
    return lineas


def codigo_verificacion(c) -> str:
    base = f"{config.EMPRESA['ruc']}|{config.TIPO_CP[c['tipo']]}|{c['serie']}|{c['numero']}|{c['igv']:.2f}|" \
           f"{c['total']:.2f}|{c['fecha'][:10]}|{c['tipo_doc_receptor']}|{c['doc_receptor']}"
    return hashlib.sha256(base.encode()).hexdigest()[:28].upper()


def generar_imagen(conn: sqlite3.Connection, id_comprobante: int) -> Image.Image:
    c, det = sv.datos_comprobante(conn, id_comprobante)
    pago = conn.execute("SELECT GROUP_CONCAT(forma_pago, ', ') FROM pago WHERE id_venta = ?",
                        (c["id_venta"],)).fetchone()[0] or "—"
    e = config.EMPRESA
    img = Image.new("RGB", (ANCHO, ALTO), "white")
    d = ImageDraw.Draw(img)
    # Franja superior
    d.rectangle([0, 0, ANCHO, 16], fill=AZUL)
    d.rectangle([0, 16, ANCHO, 22], fill=DORADO)
    y0 = 60
    # Logo
    if LOGO.exists():
        logo = Image.open(LOGO).convert("RGB").resize((200, 200), Image.LANCZOS)
        img.paste(logo, (MARGEN, y0))
    x_emisor = MARGEN + 225
    d.text((x_emisor, y0 + 10), e["razon_social"].upper(), font=F["razon"], fill=AZUL)
    d.text((x_emisor, y0 + 56), e["lema"], font=F["p"], fill=DORADO)
    for i, linea in enumerate(["Agroindustria láctea · quesos madurados y queso azul", e["direccion"],
                               f"Tel.: {e['whatsapp'][:3]} {e['whatsapp'][3:6]} {e['whatsapp'][6:]}  ·  {e['correo']}",
                               e.get("web", "")]):
        d.text((x_emisor, y0 + 92 + i * 26), linea, font=F["p"], fill=GRIS)
    # Recuadro RUC / tipo / número
    bx0, bx1 = ANCHO - MARGEN - 360, ANCHO - MARGEN
    d.rounded_rectangle([bx0, y0, bx1, y0 + 190], radius=14, outline=AZUL, width=3)
    d.rectangle([bx0 + 3, y0 + 62, bx1 - 3, y0 + 128], fill=AZUL)
    titulo = TITULOS[c["tipo"]]
    f_titulo = F["h"]
    for tam in range(22, 13, -1):           # el título se achica hasta caber en el recuadro
        f_titulo = _fuente("arialbd.ttf", tam)
        if d.textlength(titulo, font=f_titulo) <= (bx1 - bx0) - 24:
            break
    for txt, yy, fuente, color in ((f"R.U.C. {e['ruc']}", y0 + 16, F["caja"], AZUL),
                                   (titulo, y0 + 82, f_titulo, "white"),
                                   (f"{c['serie']} - {c['numero']:08d}", y0 + 142, F["caja"], AZUL)):
        w = d.textlength(txt, font=fuente)
        d.text(((bx0 + bx1 - w) / 2, yy), txt, font=fuente, fill=color)
    # Datos del adquirente
    y = y0 + 240
    d.rounded_rectangle([MARGEN, y, ANCHO - MARGEN, y + 150], radius=10, fill=CREMA, outline=GRIS_LINEA)
    tipo_doc = {"1": "DNI", "6": "RUC", "0": "DOC."}.get(c["tipo_doc_receptor"], "DOC.")
    filas = [("Fecha de emisión", f"{c['fecha'][8:10]}/{c['fecha'][5:7]}/{c['fecha'][:4]}  {c['fecha'][11:16]}"),
             ("Señor(es)", c["nombre_receptor"]), (tipo_doc, c["doc_receptor"]),
             ("Moneda", "SOLES (PEN)")]
    derecha = [("Local", c["tienda"]), ("Vendedor", c["vendedor"]), ("Cajero", f"{c['cajero']}"),
               ("Pago", f"Contado · {pago.replace('_', '/').title()}")]
    for i, (k, v) in enumerate(filas):
        d.text((MARGEN + 20, y + 16 + i * 32), f"{k}:", font=F["pb"], fill=AZUL)
        d.text((MARGEN + 190, y + 16 + i * 32), str(v)[:44], font=F["p"], fill="black")
    for i, (k, v) in enumerate(derecha):
        d.text((ANCHO / 2 + 90, y + 16 + i * 32), f"{k}:", font=F["pb"], fill=AZUL)
        d.text((ANCHO / 2 + 250, y + 16 + i * 32), str(v)[:26], font=F["p"], fill="black")
    if c["tipo"] == "NOTA_CREDITO" and c["id_comprobante_ref"]:
        ref = conn.execute("SELECT serie, numero FROM comprobante WHERE id = ?", (c["id_comprobante_ref"],)).fetchone()
        d.text((MARGEN + 20, y + 158), f"Comprobante que modifica: {ref['serie']}-{ref['numero']:08d}",
               font=F["pb"], fill=ROJO)
        y += 30
    # Detalle
    y += 180
    cols = [("CANT.", MARGEN + 10, "l"), ("UND.", MARGEN + 95, "l"), ("DESCRIPCIÓN", MARGEN + 180, "l"),
            ("P. UNIT.", ANCHO - MARGEN - 330, "r"), ("DSCTO.", ANCHO - MARGEN - 180, "r"),
            ("IMPORTE", ANCHO - MARGEN - 15, "r")]
    d.rectangle([MARGEN, y, ANCHO - MARGEN, y + 44], fill=AZUL)
    for t, x, al in cols:
        w = d.textlength(t, font=F["pb"])
        d.text((x - w if al == "r" else x, y + 12), t, font=F["pb"], fill="white")
    y += 52
    for i, it in enumerate(det):
        desc = f"{it['nombre']} — {it['presentacion']} ({it['variedad']})"
        lineas = _ajustar(d, desc, F["n"], (ANCHO - MARGEN - 330 - 110) - (MARGEN + 180))
        alto = 14 + 28 * len(lineas)
        if i % 2:
            d.rectangle([MARGEN, y - 6, ANCHO - MARGEN, y - 6 + alto], fill=(246, 248, 251))
        valores = [str(it["cantidad"]), "NIU", None, f"{it['precio_unit']:,.2f}",
                   f"{it['descuento']:,.2f}" if it["descuento"] else "—", f"{it['importe']:,.2f}"]
        for (t, x, al), v in zip(cols, valores):
            if v is None:
                for k, l in enumerate(lineas):
                    d.text((x, y + k * 28), l, font=F["n"], fill="black")
            else:
                w = d.textlength(v, font=F["n"])
                d.text((x - w if al == "r" else x, y), v, font=F["n"], fill="black")
        y += alto
    d.line([MARGEN, y + 4, ANCHO - MARGEN, y + 4], fill=GRIS_LINEA, width=2)
    # Totales
    y += 24
    tx0, tx1 = ANCHO - MARGEN - 420, ANCHO - MARGEN
    descuentos = sum(it["descuento"] for it in det)
    for k, v in (("Op. gravada", c["base_imponible"]), ("Descuentos", descuentos), ("I.G.V. 18 %", c["igv"])):
        d.text((tx0, y), k, font=F["n"], fill=GRIS)
        s = f"S/ {v:,.2f}"
        d.text((tx1 - d.textlength(s, font=F["n"]), y), s, font=F["n"], fill="black")
        y += 32
    d.rounded_rectangle([tx0 - 10, y + 2, tx1, y + 56], radius=8, fill=AZUL)
    d.text((tx0 + 6, y + 13), "IMPORTE TOTAL", font=F["h"], fill="white")
    s = f"S/ {c['total']:,.2f}"
    d.text((tx1 - 16 - d.textlength(s, font=F["total"]), y + 10), s, font=F["total"], fill="white")
    y_letras = y - 64
    for k, l in enumerate(_ajustar(d, f"SON: {importe_en_letras(c['total'])}", F["pb"], tx0 - MARGEN - 40)):
        d.text((MARGEN, y_letras + k * 26), l, font=F["pb"], fill=AZUL)
    y += 100
    # Verificación y estado
    d.text((MARGEN, y), f"Código de verificación: {codigo_verificacion(c)}  ·  Caja: turno N.° {c['turno']}",
           font=F["p"], fill=GRIS)
    d.text((MARGEN, y + 28), f"Estado ante SUNAT (simulado): {c['estado_sunat']}  ·  "
                             f"Representación impresa de la {TITULOS[c['tipo']].lower()}.", font=F["p"], fill=GRIS)
    d.text((MARGEN, y + 70), "Gracias por preferir Quesos de Altura. El sabor de nuestro origen.",
           font=F["pb"], fill=DORADO)
    # Nota de ejercicio práctico al pie
    lineas = _ajustar(d, NOTA_PRACTICA, F["nota"], ANCHO - 2 * MARGEN - 40)
    alto_nota = 30 + 26 * len(lineas)
    yn = ALTO - 70 - alto_nota
    d.rounded_rectangle([MARGEN, yn, ANCHO - MARGEN, yn + alto_nota], radius=10, fill=(255, 244, 229),
                        outline=(214, 158, 46), width=2)
    for k, l in enumerate(lineas):
        w = d.textlength(l, font=F["nota"])
        d.text(((ANCHO - w) / 2, yn + 15 + k * 26), l, font=F["nota"], fill=(146, 64, 14))
    d.rectangle([0, ALTO - 22, ANCHO, ALTO - 16], fill=DORADO)
    d.rectangle([0, ALTO - 16, ANCHO, ALTO], fill=AZUL)
    return img


def guardar(conn: sqlite3.Connection, id_comprobante: int) -> dict[str, Path]:
    """Genera comprobantes/<serie-número>.png y .pdf. Devuelve sus rutas."""
    c, _ = sv.datos_comprobante(conn, id_comprobante)
    nombre = f"{c['serie']}-{c['numero']:08d}"
    carpeta = config.COMPROBANTES_DIR / "pdf"
    carpeta.mkdir(parents=True, exist_ok=True)
    img = generar_imagen(conn, id_comprobante)
    png, pdf = carpeta / f"{nombre}.png", carpeta / f"{nombre}.pdf"
    img.save(png, optimize=True)
    img.save(pdf, "PDF", resolution=150.0)
    return {"png": png, "pdf": pdf, "nombre": nombre}


def pdf_bytes(conn: sqlite3.Connection, id_comprobante: int) -> bytes:
    """PDF en memoria (para descargarlo desde el portal web)."""
    import io
    buf = io.BytesIO()
    generar_imagen(conn, id_comprobante).save(buf, "PDF", resolution=150.0)
    return buf.getvalue()
