"""
excel_automation.py — Automatización de hojas de cálculo y conexión con archivos externos
==========================================================================================
NÚCLEO DE LA SEMANA 15 — Informática Empresarial (ECO303), FIE – UNA Puno

Este módulo conecta el mundo de las hojas de cálculo con la base de datos relacional:

    (a) PLANTILLAS     : genera libros .xlsx de carga con validación de datos (listas, enteros, decimales).
    (b) IMPORTACIÓN    : Excel / CSV → limpieza → validación → SQLite (transacción) → kardex → reporte de rechazos.
    (c) LOTES          : procesa todo lo que llega a la carpeta entrada/ sin abrir el programa (línea de comandos).
    (d) REPORTE        : SQLite → libro Excel multi-hoja con fórmulas vivas, formatos, filtros y gráficos nativos.
    (e) DTA (Stata)    : exporta e importa un panel mensual para análisis econométrico.
    (f) LIBRO MAESTRO  : reúne plantillas, un caso con errores intencionales y el reporte completo.

Uso por línea de comandos (también puede programarse en el Programador de tareas de Windows):
    python excel_automation.py plantilla
    python excel_automation.py importar --archivo entrada/compras_diciembre.xlsx
    python excel_automation.py lote
    python excel_automation.py reporte --desde 2026-01-01 --hasta 2026-11-28
    python excel_automation.py exportar-dta --desde 2026-01-01
    python excel_automation.py maestro

Adaptación a Quesos de Altura S.A.C.: las compras que llegan de proveedores son de INSUMOS
(leche, cuajo, sal, esporas, empaques, gas) y se reciben solo en la planta (PUN); los quesos
ingresan por orden de producción. El reporte incluye la hoja Produccion (kg, litros de leche y
control de 12.5 L por kg) y el panel DTA trae kilos y variables de temporada del negocio quesero.

Regla técnica: las fórmulas se escriben con el nombre canónico en inglés (SUM, SUMIF, SUBTOTAL, IF…).
Excel guarda internamente ese nombre y lo muestra traducido (SUMA, SUMAR.SI, SUBTOTALES, SI…) según
el idioma del usuario. Escribir "=SUMA(...)" con openpyxl produce #¿NOMBRE?.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import logging
import re
import shutil
import sqlite3
import unicodedata
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd
from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, LineChart, PieChart, Reference
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

import analytics as an
import config
import database as db
import services as sv

# ---------------------------------------------------------------------------
# Registro de actividad (log): deja constancia de cada proceso automático
# ---------------------------------------------------------------------------
config.asegurar_carpetas()
log = logging.getLogger("quesos_altura.excel")
if not log.handlers:
    _h = logging.FileHandler(config.LOGS_DIR / "automatizacion.log", encoding="utf-8")
    _h.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(message)s"))
    log.addHandler(_h)
    log.setLevel(logging.INFO)

# ===========================================================================
# 0. ESTILOS CORPORATIVOS
# ===========================================================================
AZUL = "1B2A4A"
AZUL_OSCURO = "13203A"
ROJO = "A6192E"
GRIS_CLARO = "F5F7FA"
AMBAR = "FFF4E5"
VERDE_CLARO = "E8F5E9"
ROJO_CLARO = "FDEBEE"

FMT_SOLES = '"S/ "#,##0.00'
FMT_PCT = "0.0%"
FMT_ENTERO = "#,##0"
FMT_FECHA = "dd/mm/yyyy"
FMT_FECHA_HORA = "dd/mm/yyyy hh:mm"

_borde = Side(style="thin", color="C9CED6")
BORDE = Border(left=_borde, right=_borde, top=_borde, bottom=_borde)
F_TITULO = Font(name="Calibri", size=16, bold=True, color="FFFFFF")
F_SUBTITULO = Font(name="Calibri", size=10, italic=True, color="FFFFFF")
F_CABECERA = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
F_TOTAL = Font(name="Calibri", size=10, bold=True, color=AZUL)
F_NORMAL = Font(name="Calibri", size=10)
RELLENO_TITULO = PatternFill("solid", fgColor=AZUL)
RELLENO_CABECERA = PatternFill("solid", fgColor=ROJO)
RELLENO_TOTAL = PatternFill("solid", fgColor="E3E8F0")
RELLENO_CEBRA = PatternFill("solid", fgColor=GRIS_CLARO)
RELLENO_AMBAR = PatternFill("solid", fgColor=AMBAR)
RELLENO_ROJO = PatternFill("solid", fgColor=ROJO_CLARO)
RELLENO_VERDE = PatternFill("solid", fgColor=VERDE_CLARO)
CENTRO = Alignment(horizontal="center", vertical="center", wrap_text=True)

FILA_CABECERA = 6     # en todas las hojas de reporte la tabla empieza en la fila 6


def encabezado(ws, titulo: str, subtitulo: str, n_cols: int) -> None:
    """Banda corporativa: razón social, RUC, título del reporte y periodo (filas 1–4)."""
    e = config.EMPRESA
    ult = get_column_letter(max(n_cols, 6))
    for fila in range(1, 5):
        for col in range(1, max(n_cols, 6) + 1):
            ws.cell(fila, col).fill = RELLENO_TITULO
    ws["A1"] = f"{e['razon_social']}  ·  RUC {e['ruc']}  ·  {e['direccion']}"
    ws["A1"].font = Font(name="Calibri", size=9, color="C9D3E6")
    ws["A2"] = titulo
    ws["A2"].font = F_TITULO
    ws["A3"] = subtitulo
    ws["A3"].font = F_SUBTITULO
    ws["A4"] = f"Generado automáticamente por excel_automation.py el {datetime.now():%d/%m/%Y %H:%M}"
    ws["A4"].font = Font(name="Calibri", size=8, italic=True, color="9FB0CC")
    ws.merge_cells(f"A2:{ult}2")
    ws.row_dimensions[2].height = 24
    ws.sheet_view.showGridLines = False


def escribir_tabla(ws, df: pd.DataFrame, fila: int = FILA_CABECERA, formatos: dict | None = None,
                   anchos: dict | None = None, filtro: bool = True, cebra: bool = True) -> tuple[int, int]:
    """
    Escribe un DataFrame como tabla con estilo corporativo.
    Devuelve (primera_fila_datos, ultima_fila_datos). Si una celda contiene texto que empieza
    con "=", se escribe como fórmula viva.
    """
    formatos = formatos or {}
    for j, col in enumerate(df.columns, 1):
        c = ws.cell(fila, j, col)
        c.font, c.fill, c.alignment, c.border = F_CABECERA, RELLENO_CABECERA, CENTRO, BORDE
    ws.row_dimensions[fila].height = 30
    for i, registro in enumerate(df.itertuples(index=False), fila + 1):
        for j, valor in enumerate(registro, 1):
            if isinstance(valor, (np.integer,)):
                valor = int(valor)
            elif isinstance(valor, (np.floating,)):
                valor = None if np.isnan(valor) else float(valor)
            elif isinstance(valor, pd.Timestamp):
                valor = valor.to_pydatetime()
            c = ws.cell(i, j, valor)
            c.font, c.border = F_NORMAL, BORDE
            fmt = formatos.get(df.columns[j - 1])
            if fmt:
                c.number_format = fmt
            if cebra and (i - fila) % 2 == 0:
                c.fill = RELLENO_CEBRA
    ultima = fila + len(df)
    if filtro and len(df):
        ws.auto_filter.ref = f"A{fila}:{get_column_letter(len(df.columns))}{ultima}"
    ws.freeze_panes = ws.cell(fila + 1, 1)
    for j, col in enumerate(df.columns, 1):
        letra = get_column_letter(j)
        if anchos and col in anchos:
            ws.column_dimensions[letra].width = anchos[col]
        else:
            muestra = [len(str(col))] + [len(str(v)) for v in df.iloc[:200, j - 1].tolist()]
            ws.column_dimensions[letra].width = min(max(10, max(muestra) * 0.95 + 2), 42)
    return fila + 1, ultima


def fila_total(ws, fila: int, etiqueta: str, n_cols: int, formulas: dict[int, str], formatos: dict[int, str]) -> None:
    """Fila de totales con fórmulas (SUM / SUBTOTAL) y estilo de cierre."""
    ws.cell(fila, 1, etiqueta)
    for j in range(1, n_cols + 1):
        c = ws.cell(fila, j)
        c.font, c.fill, c.border = F_TOTAL, RELLENO_TOTAL, BORDE
    for j, f in formulas.items():
        c = ws.cell(fila, j, f)
        if j in formatos:
            c.number_format = formatos[j]


def pulir_grafico(ch) -> None:
    """Ajustes para que Excel dibuje bien el gráfico: sin esquinas redondeadas, leyenda fuera del área y ejes visibles."""
    ch.roundedCorners = False
    if ch.legend is not None:
        ch.legend.overlay = False
    if not isinstance(ch, PieChart):
        ch.x_axis.delete = False
        ch.y_axis.delete = False


def _cf(ws, ini: int, fin: int, rango: str, regla) -> None:
    """Formato condicional solo si la tabla tiene filas (un rango vacío corrompe el libro)."""
    if fin >= ini:
        ws.conditional_formatting.add(rango, regla)


def configurar_impresion(ws) -> None:
    """Configura impresión A4 horizontal, ajuste a una página de ancho y títulos repetidos."""
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = f"{FILA_CABECERA}:{FILA_CABECERA}"
    ws.oddFooter.center.text = f"{config.EMPRESA['razon_social']} — Página &P de &N"


# ===========================================================================
# 1. LECTURA Y LIMPIEZA DE ARCHIVOS EXTERNOS
# ===========================================================================
def hash_archivo(ruta: Path) -> str:
    """Huella SHA-256 del archivo: si el mismo archivo llega dos veces, se detecta."""
    return hashlib.sha256(Path(ruta).read_bytes()).hexdigest()


def normalizar_columna(nombre: str) -> str:
    """'Costo Unitario (S/)' → 'costo_unitario_s'. Quita tildes, espacios y símbolos."""
    s = unicodedata.normalize("NFKD", str(nombre)).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")
    return s


def leer_archivo(ruta: Path | str, hoja: str | None = None) -> pd.DataFrame:
    """
    Lee un .xlsx o .csv como TEXTO (dtype=str) para no perder ceros a la izquierda
    (un DNI 04512345 leído como número se convierte en 4512345).

    Para CSV detecta la codificación (UTF-8 con BOM o Latin-1, frecuente en Excel peruano)
    y el separador (coma o punto y coma).
    Reemplaza: abrir cada archivo, revisar columnas y copiar/pegar a la hoja maestra.
    """
    ruta = Path(ruta)
    if ruta.suffix.lower() in (".xlsx", ".xlsm"):
        df = pd.read_excel(ruta, sheet_name=hoja or 0, dtype=str, engine="openpyxl")
    elif ruta.suffix.lower() in (".csv", ".txt"):
        crudo = ruta.read_bytes()
        for cod in ("utf-8-sig", "latin-1"):
            try:
                texto = crudo.decode(cod)
                break
            except UnicodeDecodeError:
                continue
        try:
            sep = csv.Sniffer().sniff(texto[:4096], delimiters=",;\t").delimiter
        except csv.Error:
            sep = ";" if texto.count(";") > texto.count(",") else ","
        df = pd.read_csv(io.StringIO(texto), sep=sep, dtype=str)
    else:
        raise ValueError(f"Formato no soportado: {ruta.suffix}")
    df.columns = [normalizar_columna(c) for c in df.columns]
    df = df.dropna(how="all")                               # filas totalmente vacías
    df = df.apply(lambda s: s.str.strip() if s.dtype == object else s)
    df["fila_origen"] = df.index + 2                        # fila real en Excel (1 = cabecera)
    return df.reset_index(drop=True)


def a_numero(valor) -> float | None:
    """
    Convierte texto a número tolerando formatos reales de usuarios:
        'S/ 1,234.50' → 1234.5   ·   '45,50' → 45.5   ·   '1.234,50' → 1234.5
    Devuelve None si no es convertible.
    Reemplaza: corregir a mano las comas decimales que llegan de otros equipos.
    """
    if valor is None or (isinstance(valor, float) and np.isnan(valor)):
        return None
    s = str(valor).replace("S/", "").replace("s/", "").replace(" ", "").strip()
    if not s or s.lower() == "nan":
        return None
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def a_fecha(valor) -> str | None:
    """Acepta 2026-12-01, 01/12/2026 o fecha de Excel; devuelve 'YYYY-MM-DD HH:MM:SS'."""
    if valor is None or str(valor).strip() in ("", "nan", "NaT"):
        return None
    s = str(valor).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d/%m/%Y", "%d/%m/%Y %H:%M", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, fmt).strftime(config.FMT_FECHA_HORA)
        except ValueError:
            continue
    try:
        return pd.Timestamp(s).strftime(config.FMT_FECHA_HORA)
    except (ValueError, TypeError):
        return None


def exportar_rechazos(rechazos: pd.DataFrame, ruta_origen: Path) -> Path | None:
    """Guarda las filas rechazadas con su motivo en errores/<archivo>_errores.xlsx (motivo en rojo)."""
    if rechazos.empty:
        return None
    sufijo = "" if Path(ruta_origen).suffix.lower() == ".xlsx" else "_" + Path(ruta_origen).suffix.lower().strip(".")
    destino = config.ERRORES_DIR / f"{Path(ruta_origen).stem}{sufijo}_errores.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "Rechazos"
    encabezado(ws, "Reporte de filas rechazadas", f"Archivo de origen: {Path(ruta_origen).name}",
               len(rechazos.columns))
    cols = ["fila_origen", "motivo_rechazo"] + [c for c in rechazos.columns if c not in ("fila_origen", "motivo_rechazo")]
    ini, fin = escribir_tabla(ws, rechazos[cols], anchos={"motivo_rechazo": 48})
    for f in range(ini, fin + 1):
        ws.cell(f, 2).fill = RELLENO_ROJO
        ws.cell(f, 2).font = Font(name="Calibri", size=10, bold=True, color=ROJO)
    wb.save(destino)
    return destino


def _registrar_lote(conn, ruta: Path, tipo: str, h: str) -> int:
    return conn.execute("INSERT INTO lote_importacion (fecha, archivo, tipo, hash_sha256) VALUES (?, ?, ?, ?)",
                        (db.ahora(), Path(ruta).name, tipo, h)).lastrowid


def _lote_existente(conn, h: str):
    return conn.execute("SELECT * FROM lote_importacion WHERE hash_sha256 = ?", (h,)).fetchone()


def _faltan_columnas(df: pd.DataFrame, requeridas: list[str]) -> list[str]:
    return [c for c in requeridas if c not in df.columns]


# ===========================================================================
# 2. IMPORTACIÓN: COMPRAS DE PROVEEDORES  (Excel/CSV → SQLite + kardex)
# ===========================================================================
COLUMNAS_COMPRAS = ["fecha", "ruc_proveedor", "documento", "tienda", "sku", "cantidad", "costo_unitario"]


def importar_compras(conn: sqlite3.Connection, ruta: Path | str, hoja: str | None = None,
                     id_usuario: int | None = None) -> dict:
    """
    Importa compras de insumos recibidas de proveedores (cooperativa de leche, insumos lácteos,
    empaques, cultivos y gas).

    Flujo: leer → normalizar → limpiar → validar fila por fila → cargar las válidas en UNA
    transacción (cada documento del proveedor = una orden de compra con ENTRADA_COMPRA en el
    kardex y recálculo del costo promedio) → exportar rechazos → registrar el lote.

    Reglas propias del negocio quesero (además de las de forma):
        * Solo se compran insumos: un queso en la factura se rechaza (ingresa por producción).
        * Los insumos se reciben solo en la planta (PUN).
        * Un costo mayor a 1.5 veces el costo de referencia se rechaza (típico error de digitación:
          S/ 12.00 en lugar de S/ 1.20 por litro de leche).

    Reemplaza: digitar la factura del proveedor en la hoja de almacén y actualizar el kardex a mano.
    """
    ruta = Path(ruta)
    h = hash_archivo(ruta) + (f":{hoja}" if hoja else "")
    previo = _lote_existente(conn, h)
    if previo:
        log.warning("Compras: %s ya fue importado el %s (lote %s)", ruta.name, previo["fecha"], previo["id"])
        return {"archivo": ruta.name, "duplicado": True, "lote": previo["id"], "leidas": 0, "insertadas": 0,
                "actualizadas": 0, "rechazadas": 0,
                "mensaje": f"El archivo ya fue importado el {previo['fecha']} (lote {previo['id']}). No se duplicó."}
    df = leer_archivo(ruta, hoja)
    faltan = _faltan_columnas(df, COLUMNAS_COMPRAS)
    if faltan:
        raise sv.ErrorNegocio(f"Faltan columnas obligatorias: {', '.join(faltan)}")

    proveedores = {r["ruc"]: r["id"] for r in conn.execute("SELECT id, ruc FROM proveedor")}
    tiendas = {r["codigo"]: r["id"] for r in conn.execute("SELECT id, codigo FROM tienda")}
    variantes = {r["sku"]: dict(r) for r in conn.execute(
        """SELECT v.id, v.sku, v.precio_venta, c.linea FROM variante v JOIN producto p ON p.id = v.id_producto
           JOIN categoria c ON c.id = p.id_categoria""")}
    documentos_bd = {(r["id_proveedor"], r["documento_prov"], r["id_tienda"])
                     for r in conn.execute("SELECT id_proveedor, documento_prov, id_tienda FROM orden_compra")}

    validas, rechazos, vistos = [], [], set()
    for _, fila in df.iterrows():
        motivo = []
        fecha = a_fecha(fila.get("fecha"))
        ruc = str(fila.get("ruc_proveedor") or "").strip()
        doc = str(fila.get("documento") or "").strip().upper()
        tienda = str(fila.get("tienda") or "").strip().upper()
        sku = str(fila.get("sku") or "").strip().upper()
        cant = a_numero(fila.get("cantidad"))
        costo = a_numero(fila.get("costo_unitario"))
        for campo, valor in (("fecha", fecha), ("ruc_proveedor", ruc), ("documento", doc), ("tienda", tienda),
                             ("sku", sku), ("cantidad", cant), ("costo_unitario", costo)):
            if valor in (None, "", "NAN"):
                motivo.append(f"'{campo}' vacío o inválido")
        if ruc and not db.validar_ruc(ruc):
            motivo.append("RUC del proveedor inválido (dígito verificador)")
        elif ruc and ruc not in proveedores:
            motivo.append("Proveedor no registrado en el maestro")
        if tienda and tienda not in tiendas:
            motivo.append(f"Tienda '{tienda}' no existe")
        elif tienda and tienda != config.TIENDA_PLANTA:
            motivo.append(f"Los insumos solo se reciben en la planta ({config.TIENDA_PLANTA}), no en {tienda}")
        if sku and sku not in variantes:
            motivo.append(f"SKU '{sku}' no existe en el catálogo")
        elif sku and variantes[sku]["linea"] != config.LINEA_INSUMOS:
            motivo.append("Los quesos no se compran: ingresan por orden de producción")
        if cant is not None and (cant <= 0 or cant != int(cant)):
            motivo.append("Cantidad debe ser entero positivo")
        if costo is not None and costo <= 0:
            motivo.append("Costo debe ser mayor que cero")
        if (costo and sku in variantes and variantes[sku]["linea"] == config.LINEA_INSUMOS
                and costo > 1.5 * variantes[sku]["precio_venta"]):
            motivo.append(f"Costo {costo:.2f} supera 1.5 veces el costo de referencia "
                          f"{variantes[sku]['precio_venta']:.2f} (¿error de digitación?)")
        clave = (ruc, doc, tienda, sku)
        if not motivo and clave in vistos:
            motivo.append("Fila duplicada en el archivo (mismo documento, tienda y SKU)")
        if not motivo and (proveedores[ruc], doc, tiendas[tienda]) in documentos_bd:
            motivo.append("Documento del proveedor ya registrado en la base de datos")
        if motivo:
            r = fila.to_dict()
            r["motivo_rechazo"] = "; ".join(motivo)
            rechazos.append(r)
            continue
        vistos.add(clave)
        validas.append({"fecha": fecha, "id_proveedor": proveedores[ruc], "documento": doc,
                        "id_tienda": tiendas[tienda], "id_variante": variantes[sku]["id"],
                        "cantidad": int(cant), "costo_unit": round(costo, 4)})

    df_rech = pd.DataFrame(rechazos)
    with db.transaccion(conn):
        id_lote = _registrar_lote(conn, ruta, "COMPRAS", h)
        grupos: dict[tuple, list] = {}
        for v in validas:
            grupos.setdefault((v["id_proveedor"], v["documento"], v["id_tienda"], v["fecha"]), []).append(v)
        for (id_prov, doc, id_t, fecha), items in grupos.items():
            sv.registrar_compra(conn, id_prov, id_t, doc, items, fecha, id_usuario, id_lote)
        ruta_err = exportar_rechazos(df_rech, ruta)
        conn.execute("UPDATE lote_importacion SET filas_leidas = ?, insertadas = ?, rechazadas = ?, archivo_errores = ? "
                     "WHERE id = ?", (len(df), len(validas), len(df_rech), str(ruta_err or ""), id_lote))
    res = {"archivo": ruta.name, "duplicado": False, "lote": id_lote, "leidas": len(df), "insertadas": len(validas),
           "actualizadas": 0, "rechazadas": len(df_rech), "ordenes": len(grupos),
           "archivo_errores": str(ruta_err) if ruta_err else None}
    res["mensaje"] = (f"{ruta.name}: {res['leidas']} filas leídas, {res['insertadas']} cargadas en "
                      f"{res['ordenes']} órdenes de compra, {res['rechazadas']} rechazadas.")
    log.info("Compras | %s", res["mensaje"])
    return res


# ===========================================================================
# 3. IMPORTACIÓN: CATÁLOGO DE QUESOS (E INSUMOS) CON VARIANTES
# ===========================================================================
COLUMNAS_CATALOGO = ["codigo_producto", "nombre", "categoria", "linea", "sku", "presentacion", "variedad",
                     "precio_venta", "stock_minimo"]
LINEAS = config.LINEAS   # Base, Azul, Insumos


def importar_catalogo(conn: sqlite3.Connection, ruta: Path | str, hoja: str | None = None) -> dict:
    """
    Alta o actualización masiva de productos y variantes (presentacion × variedad).
    * Variante nueva     → se inserta (stock 0: el stock solo entra por compras, para que el kardex cuadre).
    * Variante existente → se actualiza precio y stock mínimo (el trigger deja huella en log_auditoria).
    * En los insumos, precio_venta es el costo de referencia (no se venden).
    Reemplaza: mantener a mano la lista de precios por presentación en varias hojas sueltas.
    """
    ruta = Path(ruta)
    h = hash_archivo(ruta) + (f":{hoja}" if hoja else "")
    previo = _lote_existente(conn, h)
    if previo:
        return {"archivo": ruta.name, "duplicado": True, "lote": previo["id"], "leidas": 0, "insertadas": 0,
                "actualizadas": 0, "rechazadas": 0, "mensaje": f"El archivo ya fue importado (lote {previo['id']})."}
    df = leer_archivo(ruta, hoja)
    faltan = _faltan_columnas(df, COLUMNAS_CATALOGO)
    if faltan:
        raise sv.ErrorNegocio(f"Faltan columnas obligatorias: {', '.join(faltan)}")
    existentes = {r["sku"] for r in conn.execute("SELECT sku FROM variante")}
    validas, rechazos, vistos = [], [], set()
    for _, f in df.iterrows():
        motivo = []
        sku = str(f.get("sku") or "").strip().upper()
        precio = a_numero(f.get("precio_venta"))
        costo = a_numero(f.get("costo_referencial")) if "costo_referencial" in df.columns else None
        minimo = a_numero(f.get("stock_minimo"))
        linea = str(f.get("linea") or "").strip().capitalize()
        for c in ("codigo_producto", "nombre", "categoria", "presentacion", "variedad"):
            if not str(f.get(c) or "").strip() or str(f.get(c)).lower() == "nan":
                motivo.append(f"'{c}' vacío")
        if not sku:
            motivo.append("'sku' vacío")
        if precio is None or precio <= 0:
            motivo.append("Precio de venta inválido")
        if costo is not None and precio and costo >= precio:
            motivo.append("Costo referencial ≥ precio de venta")
        if minimo is None or minimo < 0 or minimo != int(minimo):
            motivo.append("Stock mínimo debe ser entero ≥ 0")
        if linea not in LINEAS:
            motivo.append(f"Línea debe ser una de: {', '.join(LINEAS)}")
        if sku in vistos:
            motivo.append("SKU duplicado en el archivo")
        if motivo:
            r = f.to_dict()
            r["motivo_rechazo"] = "; ".join(motivo)
            rechazos.append(r)
            continue
        vistos.add(sku)
        validas.append(dict(codigo=str(f["codigo_producto"]).strip().upper(), nombre=str(f["nombre"]).strip(),
                            categoria=str(f["categoria"]).strip(), linea=linea, sku=sku,
                            presentacion=str(f["presentacion"]).strip().upper(), variedad=str(f["variedad"]).strip().capitalize(),
                            precio=round(precio, 2), minimo=int(minimo),
                            marca=str(f.get("marca") or "Quesos de Altura").strip(),
                            codigo_sunat=str(f.get("codigo_sunat") or "50131800").strip(),
                            unidad=str(f.get("unidad") or config.UNIDAD_MEDIDA_DEFECTO).strip().upper()))
    insertadas = actualizadas = 0
    df_rech = pd.DataFrame(rechazos)
    with db.transaccion(conn):
        id_lote = _registrar_lote(conn, ruta, "CATALOGO", h)
        for v in validas:
            conn.execute("INSERT OR IGNORE INTO categoria (nombre, linea) VALUES (?, ?)", (v["categoria"], v["linea"]))
            id_cat = conn.execute("SELECT id FROM categoria WHERE nombre = ?", (v["categoria"],)).fetchone()["id"]
            prod = conn.execute("SELECT id FROM producto WHERE codigo = ?", (v["codigo"],)).fetchone()
            if prod:
                id_prod = prod["id"]
            else:
                id_prod = conn.execute("INSERT INTO producto (codigo, nombre, id_categoria, marca, codigo_sunat, unidad_medida) "
                                       "VALUES (?, ?, ?, ?, ?, ?)", (v["codigo"], v["nombre"], id_cat, v["marca"],
                                                                     v["codigo_sunat"], v["unidad"])).lastrowid
            if v["sku"] in existentes:
                conn.execute("UPDATE variante SET precio_venta = ?, stock_minimo = ? WHERE sku = ?",
                             (v["precio"], v["minimo"], v["sku"]))
                actualizadas += 1
            else:
                conn.execute("INSERT INTO variante (id_producto, sku, presentacion, variedad, precio_venta, stock_minimo) "
                             "VALUES (?, ?, ?, ?, ?, ?)", (id_prod, v["sku"], v["presentacion"], v["variedad"], v["precio"], v["minimo"]))
                insertadas += 1
        ruta_err = exportar_rechazos(df_rech, ruta)
        conn.execute("UPDATE lote_importacion SET filas_leidas = ?, insertadas = ?, actualizadas = ?, rechazadas = ?, "
                     "archivo_errores = ? WHERE id = ?",
                     (len(df), insertadas, actualizadas, len(df_rech), str(ruta_err or ""), id_lote))
    res = {"archivo": ruta.name, "duplicado": False, "lote": id_lote, "leidas": len(df), "insertadas": insertadas,
           "actualizadas": actualizadas, "rechazadas": len(df_rech),
           "archivo_errores": str(ruta_err) if ruta_err else None}
    res["mensaje"] = (f"{ruta.name}: {len(df)} filas, {insertadas} variantes nuevas, {actualizadas} actualizadas, "
                      f"{len(df_rech)} rechazadas.")
    log.info("Catálogo | %s", res["mensaje"])
    return res


# ===========================================================================
# 4. IMPORTACIÓN: VENTAS EXTERNAS (ferias, ventas por catálogo, otra caja)
# ===========================================================================
COLUMNAS_VENTAS = ["ticket", "fecha", "tienda", "sku", "cantidad", "precio_unitario", "forma_pago",
                   "doc_cliente", "vendedor"]


def importar_ventas_externas(conn: sqlite3.Connection, ruta: Path | str, hoja: str | None = None,
                             id_usuario: int | None = None) -> dict:
    """
    Registra ventas hechas fuera del POS (p. ej., una feria) aplicando la MISMA regla de oro:
    cada ticket descuenta stock, emite comprobante, ingresa a caja y suma comisión.
    Se abre un "turno técnico de importación" por tienda que se cierra al terminar.
    Cada ticket es atómico: si uno falla (p. ej., sin stock) se rechaza solo ese ticket.
    """
    ruta = Path(ruta)
    h = hash_archivo(ruta) + (f":{hoja}" if hoja else "")
    previo = _lote_existente(conn, h)
    if previo:
        return {"archivo": ruta.name, "duplicado": True, "lote": previo["id"], "leidas": 0, "insertadas": 0,
                "actualizadas": 0, "rechazadas": 0, "mensaje": f"El archivo ya fue importado (lote {previo['id']})."}
    df = leer_archivo(ruta, hoja)
    faltan = _faltan_columnas(df, COLUMNAS_VENTAS)
    if faltan:
        raise sv.ErrorNegocio(f"Faltan columnas obligatorias: {', '.join(faltan)}")
    tiendas = {r["codigo"]: r["id"] for r in conn.execute("SELECT id, codigo FROM tienda")}
    for cod in df["tienda"].str.upper().unique():
        if cod in tiendas and sv.turno_abierto(conn, tiendas[cod]):
            raise sv.ErrorNegocio(f"La tienda {cod} tiene un turno abierto: ciérrelo antes de importar ventas externas.")
    vendedores = {r["username"]: r["id"] for r in conn.execute(
        "SELECT e.id, u.username FROM empleado e JOIN usuario u ON u.id = e.id_usuario")}
    id_usuario = id_usuario or conn.execute("SELECT id FROM usuario WHERE username = 'admin'").fetchone()["id"]
    with db.transaccion(conn):
        id_lote = _registrar_lote(conn, ruta, "VENTAS_EXTERNAS", h)
    rechazos, ok, turnos = [], 0, {}
    for ticket, g in df.groupby("ticket", sort=False):
        f0 = g.iloc[0]
        try:
            cod = str(f0["tienda"]).upper()
            if cod not in tiendas:
                raise sv.ErrorNegocio(f"Tienda '{cod}' no existe")
            vend = str(f0["vendedor"]).strip().lower()
            if vend not in vendedores:
                raise sv.ErrorNegocio(f"Vendedor '{vend}' no existe")
            fecha = a_fecha(f0["fecha"])
            if not fecha:
                raise sv.ErrorNegocio("Fecha inválida")
            forma = str(f0["forma_pago"]).strip().upper().replace("/", "_").replace(" ", "_")
            forma = {"YAPE": "YAPE_PLIN", "PLIN": "YAPE_PLIN"}.get(forma, forma)
            items = []
            for _, f in g.iterrows():
                var = sv.variante_por_sku(conn, str(f["sku"]))
                if not var:
                    raise sv.ErrorNegocio(f"SKU '{f['sku']}' no existe")
                cant, precio = a_numero(f["cantidad"]), a_numero(f["precio_unitario"])
                if not cant or cant <= 0 or precio is None or precio <= 0:
                    raise sv.ErrorNegocio("Cantidad o precio inválidos")
                items.append({"id_variante": var["id"], "cantidad": int(cant), "precio_unit": precio})
            doc = str(f0.get("doc_cliente") or "").strip()
            doc = "" if doc.lower() == "nan" else doc
            id_cliente = sv.obtener_o_crear_cliente(conn, doc, nombre=f"CLIENTE {doc}") if doc else None
            tipo = "FACTURA" if db.validar_ruc(doc) else "BOLETA"
            total = round(sum(i["cantidad"] * i["precio_unit"] for i in items), 2)
            if cod not in turnos:
                turnos[cod] = sv.abrir_turno(conn, tiendas[cod], id_usuario, 0.0, fecha)
            sv.registrar_venta(conn, id_tienda=tiendas[cod], id_usuario=id_usuario, id_vendedor=vendedores[vend],
                               items=items, pagos={forma: total}, tipo_comprobante=tipo, id_cliente=id_cliente,
                               fecha=fecha, origen="IMPORTACION")
            ok += 1
        except (sv.ErrorNegocio, sqlite3.Error, KeyError) as exc:
            for _, f in g.iterrows():
                r = f.to_dict()
                r["motivo_rechazo"] = f"Ticket {ticket}: {exc}"
                rechazos.append(r)
    for cod, id_turno in turnos.items():
        res_t = sv.resumen_turno(conn, id_turno)
        sv.cerrar_turno(conn, id_turno, sv.desglosar_efectivo(res_t["efectivo_teorico"]),
                        "Turno técnico de importación (efectivo declarado en el archivo)")
    df_rech = pd.DataFrame(rechazos)
    ruta_err = exportar_rechazos(df_rech, ruta)
    with db.transaccion(conn):
        conn.execute("UPDATE lote_importacion SET filas_leidas = ?, insertadas = ?, rechazadas = ?, archivo_errores = ? "
                     "WHERE id = ?", (len(df), ok, len(df_rech), str(ruta_err or ""), id_lote))
    res = {"archivo": ruta.name, "duplicado": False, "lote": id_lote, "leidas": len(df), "insertadas": ok,
           "actualizadas": 0, "rechazadas": len(df_rech), "archivo_errores": str(ruta_err) if ruta_err else None}
    res["mensaje"] = f"{ruta.name}: {ok} tickets registrados, {len(df_rech)} filas rechazadas."
    log.info("Ventas externas | %s", res["mensaje"])
    return res


def detectar_tipo(ruta: Path) -> str:
    """Decide el tipo de importación por el nombre del archivo o por sus columnas."""
    n = ruta.stem.lower()
    for clave, tipo in (("catalogo", "CATALOGO"), ("compra", "COMPRAS"), ("venta", "VENTAS")):
        if clave in n:
            return tipo
    cols = set(leer_archivo(ruta).columns)
    if set(COLUMNAS_COMPRAS) <= cols:
        return "COMPRAS"
    if set(COLUMNAS_CATALOGO) <= cols:
        return "CATALOGO"
    if set(COLUMNAS_VENTAS) <= cols:
        return "VENTAS"
    raise sv.ErrorNegocio(f"No se reconoce el tipo de archivo: {ruta.name}")


def importar(conn: sqlite3.Connection, ruta: Path | str, tipo: str | None = None, hoja: str | None = None,
             id_usuario: int | None = None) -> dict:
    """Punto de entrada único de importación."""
    ruta = Path(ruta)
    tipo = (tipo or detectar_tipo(ruta)).upper()
    if tipo == "COMPRAS":
        return importar_compras(conn, ruta, hoja, id_usuario)
    if tipo == "CATALOGO":
        return importar_catalogo(conn, ruta, hoja)
    if tipo == "VENTAS":
        return importar_ventas_externas(conn, ruta, hoja, id_usuario)
    raise sv.ErrorNegocio(f"Tipo de importación desconocido: {tipo}")


def procesar_carpeta_entrada(conn: sqlite3.Connection) -> list[dict]:
    """
    Procesamiento por lotes SIN intervención manual:
        entrada/*.xlsx|*.csv → importar → mover a procesados/ (o a errores/ si falla) con marca de tiempo.
    Pensado para ejecutarse cada noche con el Programador de tareas de Windows:
        Acción: python  |  Argumentos: excel_automation.py lote  |  Iniciar en: carpeta del proyecto
    Reemplaza: abrir uno por uno los archivos que envían tiendas y proveedores.
    """
    resultados = []
    archivos = sorted([p for p in config.ENTRADA_DIR.iterdir() if p.suffix.lower() in (".xlsx", ".csv")])
    for ruta in archivos:
        marca = datetime.now().strftime("%Y%m%d_%H%M%S")
        try:
            res = importar(conn, ruta)
            destino = config.PROCESADOS_DIR / f"{marca}_{ruta.name}"
        except Exception as exc:  # cualquier fallo: el archivo va a errores/ y el lote continúa
            res = {"archivo": ruta.name, "error": str(exc), "mensaje": f"{ruta.name}: ERROR — {exc}"}
            destino = config.ERRORES_DIR / f"{marca}_{ruta.name}"
            log.error("Lote | %s", res["mensaje"])
        shutil.move(str(ruta), destino)
        res["movido_a"] = str(destino)
        resultados.append(res)
    if not archivos:
        log.info("Lote | carpeta entrada/ vacía")
    return resultados


# ===========================================================================
# 5. PLANTILLAS DE CARGA CON VALIDACIÓN DE DATOS
# ===========================================================================
def _cabecera_plantilla(ws, columnas: list[str], anchos: list[int], notas: list[str]) -> None:
    for j, (col, ancho, nota) in enumerate(zip(columnas, anchos, notas), 1):
        c = ws.cell(1, j, col)
        c.font, c.fill, c.alignment, c.border = F_CABECERA, RELLENO_TITULO, CENTRO, BORDE
        ws.column_dimensions[get_column_letter(j)].width = ancho
        n = ws.cell(2, j, nota)
        n.font = Font(name="Calibri", size=8, italic=True, color="6B7280")
        n.alignment = CENTRO
    ws.row_dimensions[1].height = 28
    ws.row_dimensions[2].height = 30
    ws.freeze_panes = "A3"


def hoja_plantilla_compras(wb: Workbook, conn: sqlite3.Connection, titulo: str = "Plantilla_Compras",
                           filas: list[list] | None = None):
    """
    Hoja de carga de compras con validación de datos (Semana 7 aplicada):
        tienda → lista desplegable · cantidad → entero > 0 · costo → decimal > 0 · fecha → fecha válida.
    La fila 2 tiene ayudas; los datos empiezan en la fila 3 (el importador ignora filas de ayuda inválidas).
    """
    ws = wb.create_sheet(titulo)
    cols = COLUMNAS_COMPRAS
    _cabecera_plantilla(ws, cols, [13, 15, 15, 9, 22, 10, 15],
                        ["AAAA-MM-DD", "11 dígitos", "Serie-número", "PUN (planta)", "Insumo del catálogo",
                         "Entero > 0", "Sin IGV, S/"])
    ws.delete_rows(2)   # la ayuda va como comentario de validación; datos desde la fila 2
    ws.freeze_panes = "A2"
    tiendas = ",".join(r["codigo"] for r in conn.execute("SELECT codigo FROM tienda"))
    dv_t = DataValidation(type="list", formula1=f'"{tiendas}"', allow_blank=False, showErrorMessage=True,
                          errorTitle="Tienda", error="Elija una tienda de la lista")
    dv_c = DataValidation(type="whole", operator="greaterThan", formula1="0", showErrorMessage=True,
                          errorTitle="Cantidad", error="La cantidad debe ser un entero mayor que 0")
    dv_p = DataValidation(type="decimal", operator="greaterThan", formula1="0", showErrorMessage=True,
                          errorTitle="Costo", error="El costo debe ser un número mayor que 0")
    dv_f = DataValidation(type="date", operator="greaterThan", formula1="DATE(2024,1,1)", showErrorMessage=True,
                          errorTitle="Fecha", error="Ingrese una fecha válida")
    dv_r = DataValidation(type="textLength", operator="equal", formula1="11", showErrorMessage=True,
                          errorTitle="RUC", error="El RUC tiene 11 dígitos")
    for dv, rango in ((dv_t, "D2:D500"), (dv_c, "F2:F500"), (dv_p, "G2:G500"), (dv_f, "A2:A500"), (dv_r, "B2:B500")):
        dv.promptTitle, dv.prompt = "Quesos de Altura", "Ingrese un valor válido"
        ws.add_data_validation(dv)
        dv.add(rango)
    for i, fila in enumerate(filas or [], 2):
        for j, v in enumerate(fila, 1):
            if j == 1 and isinstance(v, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
                v = datetime.strptime(v, "%Y-%m-%d")
            c = ws.cell(i, j, v)
            c.border, c.font = BORDE, F_NORMAL
            if j == 1:
                c.number_format = FMT_FECHA
    return ws


def hoja_plantilla_catalogo(wb: Workbook, titulo: str = "Plantilla_Catalogo", filas: list[list] | None = None):
    """Hoja de carga del catálogo (producto, presentacion, variedad, precio) con validación de datos."""
    ws = wb.create_sheet(titulo)
    cols = COLUMNAS_CATALOGO + ["costo_referencial", "marca", "codigo_sunat", "unidad"]
    _cabecera_plantilla(ws, cols, [16, 28, 20, 12, 22, 8, 12, 13, 12, 15, 12, 14, 9], [""] * len(cols))
    ws.delete_rows(2)
    ws.row_dimensions[2].height = 18
    ws.freeze_panes = "A2"
    dv_l = DataValidation(type="list", formula1=f'"{",".join(LINEAS)}"', showErrorMessage=True,
                          errorTitle="Línea", error="Elija Base, Azul o Insumos")
    dv_p = DataValidation(type="decimal", operator="greaterThan", formula1="0", showErrorMessage=True,
                          errorTitle="Precio", error="Precio mayor que 0 (incluye IGV)")
    dv_m = DataValidation(type="whole", operator="greaterThanOrEqual", formula1="0", showErrorMessage=True,
                          errorTitle="Stock mínimo", error="Entero mayor o igual a 0")
    dv_u = DataValidation(type="list", formula1='"NIU,PR"', showErrorMessage=True)
    for dv, rango in ((dv_l, "D2:D1000"), (dv_p, "H2:H1000"), (dv_m, "I2:I1000"), (dv_u, "M2:M1000")):
        ws.add_data_validation(dv)
        dv.add(rango)
    for i, fila in enumerate(filas or [], 2):
        for j, v in enumerate(fila, 1):
            ws.cell(i, j, v).border = BORDE
    return ws


def hoja_plantilla_ventas(wb: Workbook, titulo: str = "Plantilla_Ventas_Externas", filas: list[list] | None = None):
    """Hoja de carga de ventas hechas fuera del POS (ferias, catálogo) con lista de medios de pago."""
    ws = wb.create_sheet(titulo)
    _cabecera_plantilla(ws, COLUMNAS_VENTAS, [10, 18, 9, 22, 10, 15, 16, 14, 16], [""] * len(COLUMNAS_VENTAS))
    ws.delete_rows(2)
    ws.row_dimensions[2].height = 18
    ws.freeze_panes = "A2"
    dv = DataValidation(type="list", formula1='"EFECTIVO,YAPE_PLIN,TARJETA,TRANSFERENCIA"', showErrorMessage=True)
    ws.add_data_validation(dv)
    dv.add("G2:G1000")
    for i, fila in enumerate(filas or [], 2):
        for j, v in enumerate(fila, 1):
            ws.cell(i, j, v).border = BORDE
    return ws


def generar_plantilla_importacion(conn: sqlite3.Connection, ruta: Path | None = None) -> Path:
    """Libro de plantillas en blanco para que tiendas y proveedores envíen sus datos."""
    ruta = ruta or (config.REPORTES_DIR / "Plantillas_Importacion_QuesosDeAltura.xlsx")
    wb = Workbook()
    ws = wb.active
    ws.title = "Instrucciones"
    encabezado(ws, "Plantillas de importación", "Complete una hoja, guárdela y colóquela en la carpeta entrada/", 8)
    pasos = ["1. No cambie los nombres de las columnas (fila 1).",
             "2. Una fila por ítem. Las listas desplegables y validaciones evitan errores de digitación.",
             "3. Los precios de venta INCLUYEN IGV; los costos de compra NO incluyen IGV.",
             "   Las compras son solo de insumos (leche, cuajo, sal, esporas, empaques, gas) y se reciben en la planta (PUN).",
             "4. Guarde el archivo con un nombre que empiece por catalogo_, compras_ o ventas_.",
             "5. Copie el archivo en la carpeta entrada/ y ejecute: python excel_automation.py lote",
             "6. Las filas con problemas aparecerán en errores/<archivo>_errores.xlsx con el motivo."]
    for i, p in enumerate(pasos, 7):
        ws.cell(i, 1, p).font = Font(name="Calibri", size=11)
    ws.column_dimensions["A"].width = 110
    hoja_plantilla_catalogo(wb)
    hoja_plantilla_compras(wb, conn)
    hoja_plantilla_ventas(wb)
    wb.save(ruta)
    return ruta


# ===========================================================================
# 6. REPORTE GERENCIAL Y TRIBUTARIO MULTI-HOJA
# ===========================================================================
def _hoja_serie(wb, conn, nombre: str, titulo: str, desde, hasta, nivel: str, grafico: str) -> dict:
    """Consolidado (Diario / Mensual / Anual) con fórmulas de margen, totales y gráfico nativo."""
    ws = wb.create_sheet(nombre)
    s = an.serie_temporal(conn, desde, hasta, nivel)
    df = pd.DataFrame({
        "Periodo": s["periodo"], "Tickets": s["tickets"], "Ventas (con IGV)": s["ventas"],
        "Base imponible": s["base"], "IGV": s["igv"], "Costo de ventas": s["costo"],
        "Margen bruto": "", "Margen %": "", "Ticket promedio": ""})
    if nivel == "A":
        df["Variación ventas"] = ""
    encabezado(ws, titulo, f"Periodo: {pd.Timestamp(desde):%d/%m/%Y} al {pd.Timestamp(hasta):%d/%m/%Y} · "
                           "Ventas emitidas (sin anuladas)", len(df.columns))
    fmt = {"Ventas (con IGV)": FMT_SOLES, "Base imponible": FMT_SOLES, "IGV": FMT_SOLES, "Costo de ventas": FMT_SOLES,
           "Margen bruto": FMT_SOLES, "Margen %": FMT_PCT, "Ticket promedio": FMT_SOLES, "Tickets": FMT_ENTERO,
           "Variación ventas": FMT_PCT}
    ini, fin = escribir_tabla(ws, df, formatos=fmt, anchos={"Periodo": 12})
    for r in range(ini, fin + 1):
        ws[f"G{r}"] = f"=D{r}-F{r}"                         # margen bruto = base − costo
        ws[f"H{r}"] = f"=IF(D{r}=0,0,G{r}/D{r})"            # margen %
        ws[f"I{r}"] = f"=IF(B{r}=0,0,C{r}/B{r})"            # ticket promedio
        if nivel == "A":
            ws[f"J{r}"] = "" if r == ini else f"=IF(C{r - 1}=0,\"\",C{r}/C{r - 1}-1)"
    tot = fin + 1
    fila_total(ws, tot, "TOTAL", len(df.columns),
               {2: f"=SUM(B{ini}:B{fin})", 3: f"=SUM(C{ini}:C{fin})", 4: f"=SUM(D{ini}:D{fin})",
                5: f"=SUM(E{ini}:E{fin})", 6: f"=SUM(F{ini}:F{fin})", 7: f"=D{tot}-F{tot}",
                8: f"=IF(D{tot}=0,0,G{tot}/D{tot})", 9: f"=IF(B{tot}=0,0,C{tot}/B{tot})"},
               {2: FMT_ENTERO, 3: FMT_SOLES, 4: FMT_SOLES, 5: FMT_SOLES, 6: FMT_SOLES, 7: FMT_SOLES,
                8: FMT_PCT, 9: FMT_SOLES})
    ws.cell(tot + 1, 1, f"Nota: el último periodo llega hasta el {pd.Timestamp(hasta):%d/%m/%Y} y puede estar incompleto.").font = \
        Font(name="Calibri", size=8, italic=True, color="6B7280")
    ch = LineChart() if grafico == "linea" else BarChart()
    ch.title = f"Ventas con IGV — {nombre.lower()}"
    ch.y_axis.title, ch.x_axis.title = "S/", "Periodo"
    ch.height, ch.width = 8.5, 24 if nivel == "D" else 18
    ch.add_data(Reference(ws, min_col=3, min_row=ini - 1, max_row=fin), titles_from_data=True)
    if grafico != "linea":
        ch.add_data(Reference(ws, min_col=7, min_row=ini - 1, max_row=fin), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=1, min_row=ini, max_row=fin))
    ch.legend.position = "b"
    pulir_grafico(ch)
    ws.add_chart(ch, f"{get_column_letter(len(df.columns) + 2)}{FILA_CABECERA}")
    configurar_impresion(ws)
    return {"ini": ini, "fin": fin, "tot": tot}


def _hoja_registro_ventas(wb, conn, desde, hasta) -> dict:
    """
    Registro de Ventas e Ingresos (columnas principales del Formato 14.1 SUNAT).
    Notas de crédito en negativo. Totales con SUBTOTAL(9, …): al filtrar por serie o tipo,
    el total se recalcula solo con las filas visibles (útil para cuadrar por tienda).
    """
    ws = wb.create_sheet("Registro_Ventas")
    d, h = an._rango(desde, hasta)
    df = pd.read_sql("""
        SELECT c.fecha, c.tipo, c.serie, c.numero, c.tipo_doc_receptor, c.doc_receptor, c.nombre_receptor,
               c.base_imponible, c.igv, c.total, c.estado_sunat,
               r.serie || '-' || printf('%08d', r.numero) AS referencia
        FROM comprobante c LEFT JOIN comprobante r ON r.id = c.id_comprobante_ref
        WHERE c.fecha >= ? AND c.fecha < ? ORDER BY c.fecha, c.serie, c.numero""", conn, params=(d, h))
    signo = np.where(df["tipo"] == "NOTA_CREDITO", -1, 1)
    out = pd.DataFrame({
        "N°": range(1, len(df) + 1),
        "Fecha emisión": pd.to_datetime(df["fecha"]).dt.normalize(),
        "Tipo CP": df["tipo"].map(config.TIPO_CP),
        "Serie": df["serie"], "Número": df["numero"],
        "Tipo doc.": df["tipo_doc_receptor"], "N° documento": df["doc_receptor"],
        "Apellidos y nombres / Razón social": df["nombre_receptor"],
        "Base imponible": df["base_imponible"] * signo, "IGV": df["igv"] * signo, "Importe total": df["total"] * signo,
        "Comprobante modificado": df["referencia"].fillna(""), "Estado SUNAT": df["estado_sunat"],
        "Control (base+IGV−total)": ""})
    encabezado(ws, "Registro de Ventas e Ingresos — Formato 14.1 (columnas principales)",
               f"Periodo: {pd.Timestamp(desde):%d/%m/%Y} al {pd.Timestamp(hasta):%d/%m/%Y} · Tipo CP: 01 Factura, "
               "03 Boleta, 07 Nota de crédito · Tipo doc.: 1 DNI, 6 RUC, 0 Sin documento", len(out.columns))
    ini, fin = escribir_tabla(ws, out, formatos={"Fecha emisión": FMT_FECHA, "Base imponible": FMT_SOLES,
                                                  "IGV": FMT_SOLES, "Importe total": FMT_SOLES},
                              anchos={"Apellidos y nombres / Razón social": 36, "Fecha emisión": 12}, cebra=False)
    for r in range(ini, fin + 1):
        ws[f"N{r}"] = f"=ROUND(I{r}+J{r}-K{r},2)"
    tot = fin + 1
    fila_total(ws, tot, "TOTALES (filas visibles)", len(out.columns),
               {9: f"=SUBTOTAL(9,I{ini}:I{fin})", 10: f"=SUBTOTAL(9,J{ini}:J{fin})",
                11: f"=SUBTOTAL(9,K{ini}:K{fin})", 14: f"=SUBTOTAL(9,N{ini}:N{fin})"},
               {9: FMT_SOLES, 10: FMT_SOLES, 11: FMT_SOLES, 14: FMT_SOLES})
    _cf(ws, ini, fin, f"A{ini}:N{fin}", FormulaRule(formula=[f'$C{ini}="07"'], fill=RELLENO_ROJO))
    configurar_impresion(ws)
    return {"ini": ini, "fin": fin, "tot": tot, "n": len(out)}


def _hoja_kardex(wb, conn, desde, hasta) -> dict:
    """Kardex valorizado (costo promedio ponderado) de todos los SKU en el periodo."""
    ws = wb.create_sheet("Kardex")
    d, h = an._rango(desde, hasta)
    df = pd.read_sql("""
        SELECT m.fecha, t.codigo AS tienda, v.sku, p.nombre AS producto, v.presentacion, v.variedad, m.tipo, m.documento,
               m.cantidad, m.saldo_cantidad, m.costo_unit, m.costo_promedio
        FROM movimiento_inv m JOIN variante v ON v.id = m.id_variante JOIN producto p ON p.id = v.id_producto
        JOIN tienda t ON t.id = m.id_tienda WHERE m.fecha >= ? AND m.fecha < ?
        ORDER BY v.sku, t.codigo, m.fecha, m.id""", conn, params=(d, h))
    out = pd.DataFrame({
        "Fecha": pd.to_datetime(df["fecha"]), "Tienda": df["tienda"], "SKU": df["sku"], "Producto": df["producto"],
        "Presentación": df["presentacion"], "Variedad": df["variedad"], "Tipo de movimiento": df["tipo"], "Documento": df["documento"],
        "Entrada": df["cantidad"].clip(lower=0), "Salida": (-df["cantidad"]).clip(lower=0),
        "Saldo (unid.)": df["saldo_cantidad"], "Costo unitario": df["costo_unit"],
        "Costo promedio": df["costo_promedio"], "Valor del movimiento": "", "Saldo valorizado": ""})
    encabezado(ws, "Kardex valorizado — método del costo promedio ponderado",
               f"Periodo: {pd.Timestamp(desde):%d/%m/%Y} al {pd.Timestamp(hasta):%d/%m/%Y} · Movimientos inmutables "
               "(los errores se corrigen con ajustes)", len(out.columns))
    ini, fin = escribir_tabla(ws, out, formatos={"Fecha": FMT_FECHA_HORA, "Costo unitario": FMT_SOLES,
                                                  "Costo promedio": FMT_SOLES, "Valor del movimiento": FMT_SOLES,
                                                  "Saldo valorizado": FMT_SOLES},
                              anchos={"Fecha": 16, "Producto": 26, "Tipo de movimiento": 20}, cebra=False)
    for r in range(ini, fin + 1):
        ws[f"N{r}"] = f"=(I{r}-J{r})*L{r}"
        ws[f"O{r}"] = f"=K{r}*M{r}"
    _cf(ws, ini, fin, f"I{ini}:I{fin}", FormulaRule(formula=[f"I{ini}>0"], fill=RELLENO_VERDE))
    _cf(ws, ini, fin, f"J{ini}:J{fin}", FormulaRule(formula=[f"J{ini}>0"], fill=RELLENO_ROJO))
    configurar_impresion(ws)
    return {"ini": ini, "fin": fin, "n": len(out)}


def _hoja_stock_critico(wb, conn) -> dict:
    ws = wb.create_sheet("Stock_Critico")
    sc = an.stock_critico(conn)
    sc = sc[(sc["critico"]) | (sc["dias_sin_mov"] > config.DIAS_SIN_MOVIMIENTO_ALERTA[0])]
    out = pd.DataFrame({"Tienda": sc["tienda"], "SKU": sc["sku"], "Producto": sc["producto"], "Presentación": sc["presentacion"],
                        "Variedad": sc["variedad"], "Stock actual": sc["stock"], "Stock mínimo": sc["stock_minimo"],
                        "Faltante para mínimo": "", "Días sin movimiento": sc["dias_sin_mov"], "Estado": ""})
    encabezado(ws, "Alertas de inventario: quesos e insumos en stock crítico o sin movimiento",
               f"Corte al {an.fecha_maxima(conn):%d/%m/%Y} · CRÍTICO: stock ≤ mínimo · SIN MOV: más de 30/60 días sin "
               "entradas ni salidas", len(out.columns))
    ini, fin = escribir_tabla(ws, out, anchos={"Producto": 28, "Estado": 16}, cebra=False)
    for r in range(ini, fin + 1):
        ws[f"H{r}"] = f"=MAX(0,G{r}-F{r})"
        ws[f"J{r}"] = f'=IF(F{r}<=G{r},"CRÍTICO",IF(I{r}>60,"SIN MOV >60",IF(I{r}>30,"SIN MOV >30","OK")))'
    _cf(ws, ini, fin, f"A{ini}:J{fin}", FormulaRule(formula=[f'$F{ini}<=$G{ini}'], fill=RELLENO_ROJO))
    _cf(ws, ini, fin, f"A{ini}:J{fin}", FormulaRule(formula=[f'$I{ini}>60'], fill=RELLENO_AMBAR))
    tot = fin + 2
    ws[f"A{tot}"] = "Variantes en estado CRÍTICO:"
    ws[f"C{tot}"] = f'=COUNTIF(J{ini}:J{fin},"CRÍTICO")'
    ws[f"A{tot + 1}"] = "Variantes SIN MOVIMIENTO > 60 días:"
    ws[f"C{tot + 1}"] = f'=COUNTIF(J{ini}:J{fin},"SIN MOV >60")'
    for c in (f"A{tot}", f"A{tot + 1}", f"C{tot}", f"C{tot + 1}"):
        ws[c].font = F_TOTAL
    configurar_impresion(ws)
    return {"ini": ini, "fin": fin, "celda_criticos": f"C{tot}", "celda_sinmov": f"C{tot + 1}"}


def _hoja_rotacion(wb, conn, desde, hasta) -> dict:
    ws = wb.create_sheet("Rotacion")
    r = an.rotacion(conn, desde, hasta)
    dias = (pd.Timestamp(hasta) - pd.Timestamp(desde)).days + 1
    out = pd.DataFrame({"SKU": r["sku"], "Producto": r["producto"], "Categoría": r["categoria"], "Presentación": r["presentacion"],
                        "Variedad": r["variedad"], "Unidades vendidas": r["unidades"], "Stock actual": r["stock"],
                        "Venta diaria": "", "Cobertura (días)": "", "Días sin venta": r["dias_sin_venta"].where(
                            r["dias_sin_venta"] < 9999, None), "Clase de rotación": r["clase"],
                        "¿Liquidar?": "", "Valor del stock": r["valor_stock"]})
    encabezado(ws, "Rotación de quesos por SKU — alta y baja rotación (candidatos a promoción antes de su vida útil)",
               f"Periodo de análisis: {dias} días ({pd.Timestamp(desde):%d/%m/%Y} al {pd.Timestamp(hasta):%d/%m/%Y}) · "
               "Clase por terciles de unidades vendidas", len(out.columns))
    ws["P2"], ws["Q2"] = "Días del periodo:", dias
    ws["P2"].font = ws["Q2"].font = Font(name="Calibri", bold=True, color="FFFFFF")
    ini, fin = escribir_tabla(ws, out, formatos={"Venta diaria": "0.00", "Cobertura (días)": "#,##0",
                                                  "Valor del stock": FMT_SOLES},
                              anchos={"Producto": 28, "Categoría": 20})
    for i in range(ini, fin + 1):
        ws[f"H{i}"] = f"=F{i}/$Q$2"
        ws[f"I{i}"] = f'=IF(H{i}=0,"Sin ventas",G{i}/H{i})'
        ws[f"L{i}"] = f'=IF(AND(K{i}="Baja",G{i}>0,OR(J{i}="",J{i}>60)),"SÍ","NO")'
    _cf(ws, ini, fin, f"A{ini}:M{fin}", FormulaRule(formula=[f'$L{ini}="SÍ"'], fill=RELLENO_AMBAR))
    _cf(ws, ini, fin, f"K{ini}:K{fin}", FormulaRule(formula=[f'$K{ini}="Alta"'], fill=RELLENO_VERDE))
    # Resúmenes por presentacion y por variedad con SUMIF sobre la tabla (sin copiar datos)
    col0 = 16
    fila = FILA_CABECERA + 2
    bloques = []
    for titulo, letra, valores in (("Unidades por presentacion", "D", sorted(r["presentacion"].unique(), key=str)),
                                   ("Unidades por variedad", "E", sorted(r["variedad"].unique()))):
        ws.cell(fila, col0, titulo).font = F_TOTAL
        ws.cell(fila + 1, col0, "Valor").font = F_CABECERA
        ws.cell(fila + 1, col0 + 1, "Unidades").font = F_CABECERA
        ws.cell(fila + 1, col0).fill = ws.cell(fila + 1, col0 + 1).fill = RELLENO_CABECERA
        inicio = fila + 2
        for k, val in enumerate(valores):
            ws.cell(inicio + k, col0, val).border = BORDE
            c = ws.cell(inicio + k, col0 + 1, f'=SUMIF(${letra}${ini}:${letra}${fin},{get_column_letter(col0)}{inicio + k},$F${ini}:$F${fin})')
            c.border, c.number_format = BORDE, FMT_ENTERO
        bloques.append((inicio, inicio + len(valores) - 1, titulo))
        fila = inicio + len(valores) + 2
    ws.column_dimensions[get_column_letter(col0)].width = 16
    ws.column_dimensions[get_column_letter(col0 + 1)].width = 12
    i0, i1, t = bloques[0]
    ch = BarChart()
    ch.title, ch.height, ch.width = "Unidades vendidas por presentacion", 8, 14
    ch.add_data(Reference(ws, min_col=col0 + 1, min_row=i0 - 1, max_row=i1), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=col0, min_row=i0, max_row=i1))
    ch.legend = None
    pulir_grafico(ch)
    ws.add_chart(ch, f"{get_column_letter(col0 + 3)}{FILA_CABECERA + 1}")
    configurar_impresion(ws)
    return {"ini": ini, "fin": fin, "liquidar": int(r["liquidar"].sum())}


def _hoja_vendedores(wb, conn, desde, hasta) -> dict:
    ws = wb.create_sheet("Vendedores")
    rk = an.ranking_vendedores(conn, desde, hasta)
    out = pd.DataFrame({"Puesto": range(1, len(rk) + 1), "Vendedor": rk["vendedor"], "Tienda": rk["tienda"],
                        "Tickets": rk["tickets"], "Ventas (con IGV)": rk["ventas"], "Ventas netas": rk["ventas_netas"],
                        "Margen aportado": rk["margen"], "Ticket promedio": "", "Comisión 3%": "",
                        "Bono por meta (1%)": rk["bono"], "Comisión total": "", "Meses con bono": rk["meses_con_bono"]})
    encabezado(ws, "Ranking de vendedores y comisiones",
               f"Periodo: {pd.Timestamp(desde):%d/%m/%Y} al {pd.Timestamp(hasta):%d/%m/%Y} · Regla: 3 % de ventas "
               "netas + 1 % de bono en los meses en que se supera la meta", len(out.columns))
    ws["N2"], ws["O2"] = "Tasa de comisión:", config.COMISION_PORCENTAJE
    ws["O2"].number_format = "0%"
    ws["N2"].font = ws["O2"].font = Font(name="Calibri", bold=True, color="FFFFFF")
    fm = {c: FMT_SOLES for c in ["Ventas (con IGV)", "Ventas netas", "Margen aportado", "Ticket promedio",
                                 "Comisión 3%", "Bono por meta (1%)", "Comisión total"]}
    ini, fin = escribir_tabla(ws, out, formatos=fm, anchos={"Vendedor": 24, "Tienda": 16})
    for r in range(ini, fin + 1):
        ws[f"H{r}"] = f"=IF(D{r}=0,0,E{r}/D{r})"
        ws[f"I{r}"] = f"=ROUND(F{r}*$O$2,2)"
        ws[f"K{r}"] = f"=I{r}+J{r}"
    tot = fin + 1
    fila_total(ws, tot, "TOTAL", len(out.columns),
               {4: f"=SUM(D{ini}:D{fin})", 5: f"=SUM(E{ini}:E{fin})", 6: f"=SUM(F{ini}:F{fin})",
                7: f"=SUM(G{ini}:G{fin})", 8: f"=IF(D{tot}=0,0,E{tot}/D{tot})", 9: f"=SUM(I{ini}:I{fin})",
                10: f"=SUM(J{ini}:J{fin})", 11: f"=SUM(K{ini}:K{fin})"},
               {4: FMT_ENTERO, 5: FMT_SOLES, 6: FMT_SOLES, 7: FMT_SOLES, 8: FMT_SOLES, 9: FMT_SOLES,
                10: FMT_SOLES, 11: FMT_SOLES})
    ch = BarChart()
    ch.type = "bar"
    ch.title, ch.height, ch.width = "Ventas netas y margen por vendedor", 8, 18
    ch.add_data(Reference(ws, min_col=6, min_row=ini - 1, max_row=fin), titles_from_data=True)
    ch.add_data(Reference(ws, min_col=7, min_row=ini - 1, max_row=fin), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=2, min_row=ini, max_row=fin))
    ch.legend.position = "b"
    pulir_grafico(ch)
    ws.add_chart(ch, f"A{tot + 3}")
    configurar_impresion(ws)
    return {"ini": ini, "fin": fin, "tot": tot}


def _hoja_rfm(wb, conn, fecha_ref) -> dict:
    ws = wb.create_sheet("Clientes_RFM")
    r = an.rfm(conn, fecha_ref)
    out = pd.DataFrame({"Cliente": r["cliente"], "Tipo doc.": r["tipo_doc"], "N° documento": r["nro_doc"],
                        "Última compra": r["ultima_compra"].dt.normalize(), "Recencia (días)": r["recencia"],
                        "Frecuencia (compras)": r["frecuencia"], "Monto (S/)": r["monto"], "R": r["R"],
                        "F": r["F"], "M": r["M"], "Puntaje RFM": "", "Segmento": r["segmento"],
                        "Acción de marketing sugerida": r["accion"]})
    encabezado(ws, "Segmentación RFM de clientes frecuentes (Recencia · Frecuencia · Monto)",
               f"Corte al {pd.Timestamp(fecha_ref):%d/%m/%Y} · Puntajes 1–5 por quintiles · Solo clientes identificados "
               "con DNI/RUC", len(out.columns))
    ini, fin = escribir_tabla(ws, out, formatos={"Última compra": FMT_FECHA, "Monto (S/)": FMT_SOLES},
                              anchos={"Cliente": 34, "Acción de marketing sugerida": 70}, cebra=False)
    for i in range(ini, fin + 1):
        ws[f"K{i}"] = f"=H{i}&I{i}&J{i}"           # concatena R, F y M → p. ej. "545"
    colores = {"Campeones": "D1FAE5", "Leales": "DBEAFE", "Potenciales": "FEF9C3", "En riesgo": "FFEDD5",
               "Perdidos": "FDEBEE"}
    for seg, col in colores.items():
        _cf(ws, ini, fin, f"L{ini}:L{fin}", FormulaRule(formula=[f'$L{ini}="{seg}"'],
                                                                   fill=PatternFill("solid", fgColor=col)))
    # resumen por segmento con COUNTIF / SUMIF
    f0 = fin + 3
    for j, t in enumerate(["Segmento", "Clientes", "Monto total", "% del monto"], 1):
        c = ws.cell(f0, j, t)
        c.font, c.fill, c.border = F_CABECERA, RELLENO_TITULO, BORDE
    for k, seg in enumerate(colores, f0 + 1):
        ws.cell(k, 1, seg).border = BORDE
        ws.cell(k, 2, f'=COUNTIF($L${ini}:$L${fin},A{k})').border = BORDE
        c = ws.cell(k, 3, f'=SUMIF($L${ini}:$L${fin},A{k},$G${ini}:$G${fin})')
        c.number_format, c.border = FMT_SOLES, BORDE
        c = ws.cell(k, 4, f"=IF(SUM($G${ini}:$G${fin})=0,0,C{k}/SUM($G${ini}:$G${fin}))")
        c.number_format, c.border = FMT_PCT, BORDE
    pie = PieChart()
    pie.title, pie.height, pie.width = "Participación en el monto por segmento", 8, 12
    pie.add_data(Reference(ws, min_col=3, min_row=f0, max_row=f0 + 5), titles_from_data=True)
    pie.set_categories(Reference(ws, min_col=1, min_row=f0 + 1, max_row=f0 + 5))
    pulir_grafico(pie)
    ws.add_chart(pie, f"F{f0}")
    configurar_impresion(ws)
    return {"ini": ini, "fin": fin, "resumen": f0}


def _hoja_produccion(wb, conn, desde, hasta) -> dict:
    """
    Producción por mes y línea con el control técnico del modelo financiero:
        Litros por kg = litros de leche / kg producidos  → debe ser 12.5 (hoja 6.Costos).
        Costo por kg  = costo estándar / kg              → S/ 30.875 (base) y S/ 38.375 (azul).
    Reemplaza: el parte de producción en papel y la hoja de consumo de leche llenada a mano.
    """
    ws = wb.create_sheet("Produccion")
    p = an.produccion_mensual(conn, desde, hasta)
    out = pd.DataFrame({"Periodo": p["periodo"], "Línea": p["linea"], "Órdenes": p["ordenes"],
                        "Piezas": p["piezas"], "Kg producidos": p["kg"], "Litros de leche": p["litros_leche"],
                        "Costo estándar": p["costo"], "Litros por kg": "", "Costo por kg": "", "Control 12.5 L/kg": ""})
    encabezado(ws, "Producción de queso madurado y consumo de leche",
               f"Periodo: {pd.Timestamp(desde):%d/%m/%Y} al {pd.Timestamp(hasta):%d/%m/%Y} · Parámetro técnico: "
               f"{config.LITROS_LECHE_POR_KG} L de leche por kg (10 L por kg fresco y 20 % de merma)", len(out.columns))
    ini, fin = escribir_tabla(ws, out, formatos={"Costo estándar": FMT_SOLES, "Kg producidos": "#,##0.0",
                                                  "Litros de leche": FMT_ENTERO, "Litros por kg": "0.00",
                                                  "Costo por kg": FMT_SOLES, "Piezas": FMT_ENTERO})
    for r in range(ini, fin + 1):
        ws[f"H{r}"] = f"=IF(E{r}=0,0,F{r}/E{r})"
        ws[f"I{r}"] = f"=IF(E{r}=0,0,G{r}/E{r})"
        ws[f"J{r}"] = f'=IF(ABS(H{r}-{config.LITROS_LECHE_POR_KG})<=0.5,"OK","REVISAR")'
    tot = fin + 1
    fila_total(ws, tot, "TOTAL", len(out.columns),
               {3: f"=SUM(C{ini}:C{fin})", 4: f"=SUM(D{ini}:D{fin})", 5: f"=SUM(E{ini}:E{fin})",
                6: f"=SUM(F{ini}:F{fin})", 7: f"=SUM(G{ini}:G{fin})", 8: f"=IF(E{tot}=0,0,F{tot}/E{tot})",
                9: f"=IF(E{tot}=0,0,G{tot}/E{tot})"},
               {3: FMT_ENTERO, 4: FMT_ENTERO, 5: "#,##0.0", 6: FMT_ENTERO, 7: FMT_SOLES, 8: "0.00", 9: FMT_SOLES})
    _cf(ws, ini, fin, f"J{ini}:J{fin}", FormulaRule(formula=[f'$J{ini}="REVISAR"'], fill=RELLENO_ROJO))
    if fin >= ini:
        ch = BarChart()
        ch.title, ch.height, ch.width = "Kg producidos por mes y línea", 8, 18
        ch.add_data(Reference(ws, min_col=5, min_row=ini - 1, max_row=fin), titles_from_data=True)
        ch.set_categories(Reference(ws, min_col=1, min_row=ini, max_row=fin))
        ch.legend = None
        pulir_grafico(ch)
        ws.add_chart(ch, f"L{FILA_CABECERA}")
    configurar_impresion(ws)
    return {"ini": ini, "fin": fin, "tot": tot}


def _hoja_resumen(wb, conn, desde, hasta, ref: dict) -> None:
    """Tablero de KPIs: TODAS las cifras son fórmulas que apuntan a las otras hojas (trazabilidad)."""
    ws = wb["Resumen"]
    k = an.kpis(conn, desde, hasta)
    encabezado(ws, "Resumen gerencial de ventas — Quesos de Altura S.A.C.",
               f"Periodo: {pd.Timestamp(desde):%d/%m/%Y} al {pd.Timestamp(hasta):%d/%m/%Y} · Cifras enlazadas por "
               "fórmula a las hojas de detalle", 8)
    m, rv, sc, vd = ref["Mensual"], ref["Registro_Ventas"], ref["Stock_Critico"], ref["Vendedores"]
    filas = [
        ("Ventas totales (con IGV)", f"=Mensual!C{m['tot']}", FMT_SOLES, k["anterior"]["ventas"]),
        ("Base imponible (ventas netas)", f"=Mensual!D{m['tot']}", FMT_SOLES, k["anterior"]["base"]),
        ("IGV de las ventas", f"=Mensual!E{m['tot']}", FMT_SOLES, k["anterior"]["igv"]),
        ("Costo de ventas", f"=Mensual!F{m['tot']}", FMT_SOLES, None),
        ("Margen bruto", f"=Mensual!G{m['tot']}", FMT_SOLES, k["anterior"]["margen"]),
        ("Margen bruto %", f"=Mensual!H{m['tot']}", FMT_PCT, k["anterior"]["margen_pct"] / 100),
        ("Número de tickets", f"=Mensual!B{m['tot']}", FMT_ENTERO, k["anterior"]["tickets"]),
        ("Ticket promedio", f"=Mensual!I{m['tot']}", FMT_SOLES, k["anterior"]["ticket_promedio"]),
        ("IGV según Registro de Ventas (neto de NC)", f"=Registro_Ventas!J{rv['tot']}", FMT_SOLES, None),
        ("Control: Registro − Consolidado (debe ser 0)",
         f"=ROUND(C{FILA_CABECERA + 9}-C{FILA_CABECERA + 3},2)", FMT_SOLES, None),
        ("Variantes con stock crítico", f"=Stock_Critico!{sc['celda_criticos']}", FMT_ENTERO, None),
        ("Variantes sin movimiento > 60 días", f"=Stock_Critico!{sc['celda_sinmov']}", FMT_ENTERO, None),
        ("Comisiones del periodo", f"=Vendedores!K{vd['tot']}", FMT_SOLES, None),
        ("Kg de queso producidos", f"=Produccion!E{ref['Produccion']['tot']}", "#,##0.0", None),
        ("Litros de leche por kg (plan: 12.5)", f"=Produccion!H{ref['Produccion']['tot']}", "0.00", None),
    ]
    for j, t in enumerate(["Indicador", "", "Periodo actual", "Periodo anterior", "Variación"], 1):
        c = ws.cell(FILA_CABECERA, j, t)
        c.font, c.fill, c.alignment, c.border = F_CABECERA, RELLENO_CABECERA, CENTRO, BORDE
    ws.merge_cells(start_row=FILA_CABECERA, start_column=1, end_row=FILA_CABECERA, end_column=2)
    for i, (nombre, formula, fmt, anterior) in enumerate(filas, FILA_CABECERA + 1):
        ws.cell(i, 1, nombre).font = Font(name="Calibri", size=11, bold=True, color=AZUL)
        ws.merge_cells(start_row=i, start_column=1, end_row=i, end_column=2)
        c = ws.cell(i, 3, formula)
        c.number_format, c.font = fmt, Font(name="Calibri", size=12, bold=True)
        if anterior is not None and k["anterior"]["tickets"] > 0:
            ws.cell(i, 4, anterior).number_format = fmt
            v = ws.cell(i, 5, f"=IF(D{i}=0,\"\",C{i}/D{i}-1)")
            v.number_format = FMT_PCT
        for j in range(1, 6):
            ws.cell(i, j).border = BORDE
            if i % 2 == 0:
                ws.cell(i, j).fill = RELLENO_CEBRA
    ultima = FILA_CABECERA + len(filas)
    ws.conditional_formatting.add(f"E{FILA_CABECERA + 1}:E{ultima}",
                                  FormulaRule(formula=[f"AND(ISNUMBER(E{FILA_CABECERA + 1}),E{FILA_CABECERA + 1}<0)"],
                                              font=Font(color=ROJO, bold=True)))
    ws.conditional_formatting.add(f"E{FILA_CABECERA + 1}:E{ultima}",
                                  FormulaRule(formula=[f"AND(ISNUMBER(E{FILA_CABECERA + 1}),E{FILA_CABECERA + 1}>0)"],
                                              font=Font(color="15803D", bold=True)))
    ws.cell(ultima + 2, 1, "Sin ventas en el periodo anterior: no se calcula variación." if k["anterior"]["tickets"] == 0 else
            f"Periodo anterior de igual duración: {k['periodo_anterior'][0]:%d/%m/%Y} al "
                           f"{k['periodo_anterior'][1]:%d/%m/%Y} (valores de referencia calculados con pandas).").font = \
        Font(name="Calibri", size=9, italic=True, color="6B7280")
    for col, w in zip("ABCDE", (34, 14, 18, 18, 12)):
        ws.column_dimensions[col].width = w
    ch = BarChart()
    ch.title, ch.height, ch.width = "Ventas mensuales y margen bruto", 9, 20
    ch.add_data(Reference(wb["Mensual"], min_col=3, min_row=m["ini"] - 1, max_row=m["fin"]), titles_from_data=True)
    ch.add_data(Reference(wb["Mensual"], min_col=7, min_row=m["ini"] - 1, max_row=m["fin"]), titles_from_data=True)
    ch.set_categories(Reference(wb["Mensual"], min_col=1, min_row=m["ini"], max_row=m["fin"]))
    ch.legend.position = "b"
    pulir_grafico(ch)
    ws.add_chart(ch, "G6")
    configurar_impresion(ws)


def construir_reporte(wb: Workbook, conn: sqlite3.Connection, desde, hasta) -> dict:
    """Agrega al libro las hojas del reporte gerencial y tributario. Devuelve referencias de filas."""
    wb.create_sheet("Resumen")
    ref = {
        "Diario": _hoja_serie(wb, conn, "Diario", "Consolidado diario de ventas y margen", desde, hasta, "D", "linea"),
        "Mensual": _hoja_serie(wb, conn, "Mensual", "Consolidado mensual de ventas y margen", desde, hasta, "M", "barras"),
        "Anual": _hoja_serie(wb, conn, "Anual", "Consolidado anual de ventas y margen", desde, hasta, "A", "barras"),
        "Registro_Ventas": _hoja_registro_ventas(wb, conn, desde, hasta),
        "Kardex": _hoja_kardex(wb, conn, desde, hasta),
        "Stock_Critico": _hoja_stock_critico(wb, conn),
        "Rotacion": _hoja_rotacion(wb, conn, desde, hasta),
        "Vendedores": _hoja_vendedores(wb, conn, desde, hasta),
        "Clientes_RFM": _hoja_rfm(wb, conn, hasta),
        "Produccion": _hoja_produccion(wb, conn, desde, hasta),
    }
    _hoja_resumen(wb, conn, desde, hasta, ref)
    for nombre, color in (("Resumen", ROJO), ("Registro_Ventas", AZUL), ("Kardex", AZUL)):
        wb[nombre].sheet_properties.tabColor = color
    return ref


def generar_reporte_gerencial(conn: sqlite3.Connection, desde, hasta, ruta: Path | None = None) -> Path:
    """
    Reporte gerencial y tributario completo en un solo libro Excel.
    Reemplaza: armar cada mes el consolidado, el registro de ventas para el contador,
    el kardex y el ranking de vendedores copiando y pegando desde varias hojas.
    """
    ruta = ruta or config.REPORTES_DIR / f"QuesosDeAltura_Reporte_{pd.Timestamp(desde):%Y%m%d}_{pd.Timestamp(hasta):%Y%m%d}.xlsx"
    wb = Workbook()
    wb.remove(wb.active)
    construir_reporte(wb, conn, desde, hasta)
    wb.move_sheet("Resumen", offset=-(len(wb.sheetnames) - 1))
    wb.active = 0
    wb.calculation.fullCalcOnLoad = True      # Excel recalcula todas las fórmulas al abrir el libro
    wb.save(ruta)
    log.info("Reporte | %s", ruta.name)
    return ruta


# ===========================================================================
# 7. CONEXIÓN CON STATA (.dta)
# ===========================================================================
def panel_mensual(conn: sqlite3.Connection, desde, hasta) -> pd.DataFrame:
    """Panel mensual producto × tienda para econometría (ventas, precio promedio, margen, estacionalidad)."""
    d = an.df_detalle(conn, desde, hasta)
    d["periodo"] = d["fecha"].dt.to_period("M")
    g = d.groupby(["periodo", "codigo", "producto", "categoria", "linea", "tienda"]).agg(
        unidades=("cantidad", "sum"), kg=("kg", "sum"), ventas_netas=("valor_venta", "sum"),
        costo=("costo", "sum")).reset_index()
    g["kg"] = g["kg"].round(2)
    g["precio_kg"] = (g["ventas_netas"] / g["kg"]).round(2)
    g["margen"] = (g["ventas_netas"] - g["costo"]).round(2)
    g["fecha_mes"] = g["periodo"].dt.to_timestamp()
    g["anio"] = g["fecha_mes"].dt.year.astype("int16")
    g["mes"] = g["fecha_mes"].dt.month.astype("int8")
    g["azul"] = (g["linea"] == config.LINEA_AZUL).astype("int8")
    g["turismo"] = g["mes"].isin([6, 7, 8]).astype("int8")
    g["fiestas"] = g["mes"].isin([2, 11, 12]).astype("int8")
    g["semana_santa"] = (g["mes"] == 4).astype("int8")
    g["id_panel"] = (g["codigo"] + "_" + g["tienda"]).astype("category").cat.codes.astype("int16")
    g["periodo"] = g["periodo"].astype(str)
    return g[["id_panel", "periodo", "fecha_mes", "anio", "mes", "codigo", "producto", "categoria", "linea", "tienda",
              "unidades", "kg", "ventas_netas", "costo", "margen", "precio_kg", "azul", "turismo", "fiestas",
              "semana_santa"]]


ETIQUETAS_DTA = {
    "id_panel": "Identificador producto-tienda", "periodo": "Periodo AAAA-MM", "fecha_mes": "Mes (fecha Stata %tm)",
    "anio": "Año", "mes": "Mes (1-12)", "codigo": "Código de producto", "producto": "Producto",
    "categoria": "Categoría", "linea": "Línea (Base = Paria y Gourmet; Azul = Queso Azul)", "tienda": "Tienda",
    "unidades": "Piezas vendidas", "kg": "Kilogramos vendidos", "ventas_netas": "Ventas netas sin IGV (S/)",
    "costo": "Costo de ventas (S/)", "margen": "Margen bruto (S/)", "precio_kg": "Precio promedio por kg sin IGV (S/)",
    "azul": "1 = línea azul (Queso Azul de Altura)", "turismo": "1 = temporada turística (jun-ago)",
    "fiestas": "1 = Candelaria (feb), Semana de Puno (nov) o Navidad (dic)", "semana_santa": "1 = Semana Santa (abr)",
}


def exportar_dataset_dta(conn: sqlite3.Connection, desde, hasta, ruta: Path | None = None) -> Path:
    """
    Exporta el panel a Stata (.dta versión 118, admite tildes) con etiquetas de variables.
    En Stata:  use quesos_altura_panel_mensual.dta, clear  →  xtset id_panel fecha_mes
               →  gen ln_kg = ln(kg)  →  xtreg ln_kg turismo fiestas semana_santa, fe
    """
    ruta = ruta or config.REPORTES_DIR / "quesos_altura_panel_mensual.dta"
    df = panel_mensual(conn, desde, hasta)
    df.to_stata(ruta, write_index=False, version=118, convert_dates={"fecha_mes": "tm"},
                variable_labels=ETIQUETAS_DTA,
                data_label="Quesos de Altura SAC - panel mensual producto x tienda")
    log.info("DTA | %s (%s filas)", ruta.name, len(df))
    return ruta


def leer_dta(ruta: Path | str) -> tuple[pd.DataFrame, dict]:
    """Lee un .dta y devuelve (datos, etiquetas de variables): el camino de vuelta Stata → Python."""
    with pd.io.stata.StataReader(ruta) as lector:
        datos = lector.read()
        etiquetas = lector.variable_labels()
    return datos, etiquetas


# ===========================================================================
# 8. LIBRO MAESTRO DE LA SESIÓN
# ===========================================================================
FILAS_COMPRAS_DICIEMBRE = [
    # fecha, ruc, documento, tienda, sku, cantidad, costo  → comentario pedagógico
    ["2026-12-01", "20601458722", "F001-004521", "PUN", "INS-LECHE", 1800, 1.20],           # válida (cooperativa de leche)
    ["2026-12-01", "20458712361", "F002-000873", "PUN", "INS-CUAJO", 10, "45,50"],          # coma decimal → se limpia
    ["2026-12-01", "20458712361", "F002-000873", "PUN", "INS-SAL", 50, 1.50],               # válida
    ["2026-12-01", "20458712361", "F002-000873", "PUN", "INS-SAL", 50, 1.50],               # duplicada → rechazo
    ["2026-12-01", "20458712361", "F002-000873", "PUN", "INS-CULTIVO-B", 4, 38.00],         # SKU inexistente → rechazo
    ["2026-12-02", "20608745212", "F003-001245", "PUN", "INS-BOLSA", None, 0.35],           # cantidad vacía → rechazo
    ["2026-12-02", "20608745212", "F003-001245", "PUN", "INS-ETIQUETA", 1000, "S/ 0.12"],   # símbolo S/ → se limpia
    ["2026-12-02", "20608745212", "F003-001245", "PUN", "INS-BOLSA", 1000, 0.35],           # válida
    ["2026-12-02", "20608745213", "F003-001246", "PUN", "INS-ETIQUETA", 500, 0.12],         # RUC inválido → rechazo
    ["2026-12-03", "20606224185", "F004-000310", "FER", "INS-GAS", 4, 48.00],               # insumo enviado a ferias → rechazo
    ["2026-12-03", "20606224185", "F004-000310", "PUN", "INS-GAS", 4, 48.00],               # válida
    ["2026-12-03", "20601458722", "F001-004522", "PUN", "QPA001-1KG-CLASICO", 20, 30.88],   # queso comprado → rechazo
    ["2026-12-03", "20601458722", "F001-004522", "PUN", "INS-LECHE", 1500, 12.00],          # costo 10 veces mayor → rechazo
    ["2026-12-03", "20603589743", "F005-000088", "PUN", "INS-ESPORAS", -3, 30.00],          # negativa → rechazo
    ["2026-12-03", "20603589743", "F005-000088", "PUN", "INS-ESPORAS", 4, "30"],            # válida
    ["2026-12-04", "20601458722", "F001-004523", "PUN", "INS-LECHE", 1500, 1.22],           # válida
]


def generar_libro_maestro(conn: sqlite3.Connection, ruta: Path | None = None, desde=None, hasta=None) -> Path:
    """
    QuesosDeAltura_Maestro_S15.xlsx: insumo y producto de la clase.
        Portada · Guia_Practica · Plantilla_Catalogo · Plantilla_Compras · Plantilla_Ventas_Externas ·
        Compras_Diciembre (con errores intencionales) · Resumen · Diario · Mensual · Anual · Registro_Ventas ·
        Kardex · Stock_Critico · Rotacion · Vendedores · Clientes_RFM · Produccion
    También deja en entrada/ el archivo compras_diciembre.xlsx y su versión .csv para practicar el lote.
    """
    ruta = ruta or config.REPORTES_DIR / "QuesosDeAltura_Maestro_S15.xlsx"
    desde = desde or config.SEMILLA_FECHA_INICIO
    hasta = hasta or an.fecha_maxima(conn)
    wb = Workbook()
    ws = wb.active
    ws.title = "Portada"
    encabezado(ws, "Libro maestro — Semana 15: automatización de hojas de cálculo con Python",
               "Informática Empresarial (ECO303) · FIE – UNA Puno · Dr. Fortunato Escobar Mamani", 10)
    e = config.EMPRESA
    datos = [("Empresa", e["razon_social"]), ("RUC", e["ruc"]), ("Domicilio fiscal", e["direccion"]),
             ("WhatsApp", e["whatsapp"]), ("Régimen", e["regimen"]), ("Lema", e["lema"]),
             ("Periodo del reporte", f"{pd.Timestamp(desde):%d/%m/%Y} al {pd.Timestamp(hasta):%d/%m/%Y}"),
             ("Generado por", "excel_automation.generar_libro_maestro()")]
    for i, (k, v) in enumerate(datos, 7):
        ws.cell(i, 1, k).font = Font(name="Calibri", bold=True, color=AZUL)
        ws.cell(i, 2, v)
    ws.cell(16, 1, "Contenido del libro").font = Font(name="Calibri", size=13, bold=True, color=ROJO)
    indice = [("Guia_Practica", "Ejercicio de laboratorio paso a paso"),
              ("Plantilla_Catalogo", "ENTRADA · alta de quesos con presentación y variedad (validación de datos)"),
              ("Plantilla_Compras", "ENTRADA · compras de insumos a proveedores (validación de datos)"),
              ("Plantilla_Ventas_Externas", "ENTRADA · ventas fuera del POS (ferias gastronómicas, pedidos)"),
              ("Compras_Diciembre", "ENTRADA · caso real con 16 filas y 8 errores intencionales"),
              ("Resumen", "SALIDA · KPIs enlazados por fórmula"),
              ("Diario / Mensual / Anual", "SALIDA · consolidados con margen bruto y gráficos"),
              ("Registro_Ventas", "SALIDA · Formato 14.1 SUNAT (columnas principales)"),
              ("Kardex", "SALIDA · kardex valorizado al costo promedio (quesos e insumos)"),
              ("Stock_Critico", "SALIDA · alertas de reposición de quesos e insumos"),
              ("Rotacion", "SALIDA · alta/baja rotación y candidatos a promoción"),
              ("Vendedores", "SALIDA · ranking y comisiones"),
              ("Clientes_RFM", "SALIDA · segmentación de clientes y acciones de marketing"),
              ("Produccion", "SALIDA · kg producidos, leche consumida y control de 12.5 L por kg")]
    for i, (h, d) in enumerate(indice, 17):
        c = ws.cell(i, 1, h)
        if "/" not in h:
            c.hyperlink = f"#'{h}'!A1"
        c.font = Font(name="Calibri", color="1D4ED8", underline="single")
        ws.cell(i, 2, d)
    ws.column_dimensions["A"].width = 28
    ws.column_dimensions["B"].width = 80

    # Guía práctica
    g = wb.create_sheet("Guia_Practica")
    encabezado(g, "Guía práctica de laboratorio — 6 pasos", "Del archivo del proveedor al reporte tributario, sin copiar y pegar", 6)
    pasos = [
        ("1", "Revisar la hoja Compras_Diciembre", "Identifique a simple vista los 8 errores (duplicado, SKU, vacío, RUC, "
                                                   "insumo enviado a ferias, queso comprado, costo de leche, negativo)."),
        ("2", "Importar", "En el sistema: Automatización Excel → Importar archivo → entrada/compras_diciembre.xlsx. "
                          "O en consola: python excel_automation.py importar --archivo entrada/compras_diciembre.xlsx"),
        ("3", "Leer el reporte de rechazos", "Abra errores/compras_diciembre_errores.xlsx: cada fila trae su motivo_rechazo."),
        ("4", "Comprobar el kardex", "Inventario → doble clic en INS-CUAJO: debe aparecer la ENTRADA_COMPRA de 10 lotes a "
                                     "S/ 45.50 (la coma decimal se limpió)."),
        ("5", "Reintentar el mismo archivo", "Importe otra vez: el sistema detecta la huella SHA-256 y NO duplica la compra."),
        ("6", "Producir, vender y reportar", "Registre una orden de producción (Inventario → Registrar producción), "
                                             "abra caja, venda en el POS y genere el reporte: ubique su comprobante en "
                                             "Registro_Ventas, la salida en Kardex y la leche consumida en Produccion."),
    ]
    for j, t in enumerate(["Paso", "Acción", "Qué hacer / qué observar"], 1):
        c = g.cell(FILA_CABECERA, j, t)
        c.font, c.fill, c.border = F_CABECERA, RELLENO_CABECERA, BORDE
    for i, p in enumerate(pasos, FILA_CABECERA + 1):
        for j, v in enumerate(p, 1):
            c = g.cell(i, j, v)
            c.border, c.alignment = BORDE, Alignment(wrap_text=True, vertical="top")
        g.row_dimensions[i].height = 42
    g.column_dimensions["A"].width = 6
    g.column_dimensions["B"].width = 30
    g.column_dimensions["C"].width = 100
    pregunta = FILA_CABECERA + len(pasos) + 2
    g.cell(pregunta, 2, "Pregunta de reflexión").font = Font(bold=True, color=ROJO)
    g.cell(pregunta, 3, "¿Cuántas horas al mes ahorra Quesos de Altura si la planta recibe 25 facturas de insumos "
                        "(8 de leche) y digitar cada una toma 15 minutos?")

    # Plantillas
    hoja_plantilla_catalogo(wb, filas=[["QPA002", "Queso Paria con orégano de altura", "Quesos prensados", "Base",
                                        "QPA002-1KG-OREGANO", "1KG", "Orégano", 72.50, 5, 30.88, "Quesos de Altura",
                                        "50131800", "NIU"]])
    hoja_plantilla_compras(wb, conn)
    hoja_plantilla_ventas(wb, filas=[["T-001", "2026-12-05", "PUN", "QPA001-500G-CLASICO", 2, 34.40, "YAPE_PLIN",
                                      "", "luis.mamani"]])
    cd = hoja_plantilla_compras(wb, conn, "Compras_Diciembre", FILAS_COMPRAS_DICIEMBRE)
    cd.sheet_properties.tabColor = "F59E0B"

    # Reporte completo
    construir_reporte(wb, conn, desde, hasta)
    wb.active = 0
    wb.calculation.fullCalcOnLoad = True
    wb.save(ruta)

    # Archivos de práctica para la carpeta entrada/
    practica = Workbook()
    practica.remove(practica.active)
    hoja_plantilla_compras(practica, conn, "Compras", FILAS_COMPRAS_DICIEMBRE)
    practica.save(config.ENTRADA_DIR / "compras_diciembre.xlsx")
    ejemplos = config.BASE_DIR / "ejemplos"
    ejemplos.mkdir(exist_ok=True)
    # Versión CSV con punto y coma y codificación Latin-1 (como la exporta Excel en Windows en español)
    pd.DataFrame(FILAS_COMPRAS_DICIEMBRE, columns=COLUMNAS_COMPRAS).to_csv(
        ejemplos / "compras_diciembre.csv", sep=";", index=False, encoding="latin-1")
    log.info("Libro maestro | %s", ruta.name)
    return ruta


# ===========================================================================
# 9. LÍNEA DE COMANDOS
# ===========================================================================
def main() -> None:
    """Línea de comandos: plantilla, importar, lote, reporte, exportar-dta y maestro."""
    p = argparse.ArgumentParser(description="Automatización Excel/CSV/DTA — Quesos de Altura S.A.C.")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("plantilla", help="genera el libro de plantillas de importación")
    i = sub.add_parser("importar", help="importa un archivo Excel o CSV")
    i.add_argument("--archivo", required=True)
    i.add_argument("--tipo", choices=["COMPRAS", "CATALOGO", "VENTAS"])
    i.add_argument("--hoja")
    sub.add_parser("lote", help="procesa todos los archivos de la carpeta entrada/")
    r = sub.add_parser("reporte", help="genera el reporte gerencial y tributario")
    r.add_argument("--desde", default=None)
    r.add_argument("--hasta", default=None)
    d = sub.add_parser("exportar-dta", help="exporta el panel mensual a Stata")
    d.add_argument("--desde", default="2026-01-01")
    d.add_argument("--hasta", default=None)
    sub.add_parser("maestro", help="genera el libro maestro de la sesión")
    a = p.parse_args()

    conn = db.inicializar()
    fin = an.fecha_maxima(conn)
    if a.cmd == "plantilla":
        print("Plantilla:", generar_plantilla_importacion(conn))
    elif a.cmd == "importar":
        print(importar(conn, a.archivo, a.tipo, a.hoja)["mensaje"])
    elif a.cmd == "lote":
        res = procesar_carpeta_entrada(conn)
        print("\n".join(x["mensaje"] for x in res) or "La carpeta entrada/ está vacía.")
    elif a.cmd == "reporte":
        desde = a.desde or fin.replace(day=1).isoformat()
        print("Reporte:", generar_reporte_gerencial(conn, desde, a.hasta or fin.isoformat()))
    elif a.cmd == "exportar-dta":
        ruta = exportar_dataset_dta(conn, a.desde, a.hasta or fin.isoformat())
        datos, etiquetas = leer_dta(ruta)
        print(f"DTA: {ruta}  ({len(datos):,} filas, {len(datos.columns)} variables)")
        for k, v in list(etiquetas.items())[:6]:
            print(f"   {k:<14} {v}")
    elif a.cmd == "maestro":
        print("Libro maestro:", generar_libro_maestro(conn))
    conn.close()


if __name__ == "__main__":
    main()
