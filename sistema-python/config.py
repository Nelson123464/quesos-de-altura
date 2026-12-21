"""
config.py — Parámetros generales del Sistema Integral de Ventas de Quesos de Altura S.A.C.

Curso  : Informática Empresarial (ECO303) — Semana 15
Docente: Dr. Fortunato Escobar Mamani — FIE, UNA Puno

Adaptación del caso guía (Altasita S.A.C.) a la empresa del proyecto: Quesos de Altura S.A.C.,
quesería artesanal del altiplano con dos líneas de producto (línea base: Queso Paria y Paria
Gourmet; línea azul: Queso Azul de Altura) y dos canales (mayorista y venta directa).

Todo dato "de negocio" que pueda cambiar (tasa de IGV, precios por canal, costo estándar por kg,
receta de producción, datos de la empresa, rutas) vive aquí y no disperso en el código.
Los parámetros técnicos y de precios vienen del modelo financiero del proyecto
(hojas 6.Costos y 8. Ingreso del libro Quesos_de_Altura_Sistema_Gestion).
"""
from __future__ import annotations

import math
import os
from datetime import date
from pathlib import Path

# ---------------------------------------------------------------------------
# Rutas del proyecto (pathlib: funciona igual en Windows, macOS y Linux)
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
ENTRADA_DIR = BASE_DIR / "entrada"          # archivos que llegan para importar
PROCESADOS_DIR = BASE_DIR / "procesados"    # archivos importados con éxito
ERRORES_DIR = BASE_DIR / "errores"          # archivos y reportes de rechazo
REPORTES_DIR = BASE_DIR / "reportes"        # libros Excel y paneles DTA
COMPROBANTES_DIR = BASE_DIR / "comprobantes"  # representación impresa y XML
LOGS_DIR = BASE_DIR / "logs"

DB_PATH = DATA_DIR / "quesos_altura.db"


def _url_base_nube() -> str | None:
    """
    Base de datos en la nube (PostgreSQL). Si está configurada, el panel y el portal la usan en lugar del archivo
    SQLite local, y ya no hace falta que una computadora quede encendida.
    Se lee, en este orden, de la variable de entorno QUESOS_DB_URL o del archivo data/base_nube.txt (una línea:
    postgresql://usuario:clave@servidor:5432/base). data/ no se sube a GitHub: la contraseña nunca queda en el código.
    """
    url, fuente = os.environ.get("QUESOS_DB_URL", ""), "la variable QUESOS_DB_URL"
    if not url.strip():
        archivo = DATA_DIR / "base_nube.txt"
        url, fuente = (archivo.read_text(encoding="utf-8") if archivo.exists() else ""), "el archivo data/base_nube.txt"
    url = _limpiar_url(url)
    if url and not url.startswith(("postgres://", "postgresql://")):
        # Nunca se muestra el valor (lleva la contraseña): solo cómo empieza.
        raise SystemExit(f"La dirección de la base en la nube no es válida ({fuente} empieza con «{url[:4]}…»). "
                         "Debe empezar exactamente con postgresql:// (cópiela de nuevo, sin comillas ni texto delante).")
    return url or None


def _limpiar_url(texto: str) -> str:
    """Acepta la dirección tal como suele copiarse: con comillas, con «psql» delante (como la muestra Neon) o con
    «NOMBRE=» delante (como queda en un archivo .env)."""
    url = texto.strip()
    for _ in range(3):
        if url.lower().startswith("psql "):
            url = url[5:].strip()
        if "=" in url.split("://")[0] and not url.startswith(("postgres://", "postgresql://")):
            url = url.split("=", 1)[1].strip()          # QUESOS_DB_URL=… o DATABASE_URL=…
        url = url.strip().strip("'\"").strip()
    return url


DATABASE_URL = _url_base_nube()


def base_existe() -> bool:
    """Hay una base con la que trabajar: la de la nube (si está configurada) o el archivo local."""
    return bool(DATABASE_URL) or DB_PATH.exists()


def descripcion_base() -> str:
    """Texto para la barra de estado (nunca muestra la dirección: lleva la contraseña)."""
    return "nube (PostgreSQL)" if DATABASE_URL else DB_PATH.name


def asegurar_carpetas() -> None:
    """Crea las carpetas de trabajo si no existen."""
    for carpeta in (DATA_DIR, ENTRADA_DIR, PROCESADOS_DIR, ERRORES_DIR,
                    REPORTES_DIR, COMPROBANTES_DIR, LOGS_DIR):
        carpeta.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# Datos de la empresa (proyecto empresarial — caso simulado)
# ---------------------------------------------------------------------------
EMPRESA = {
    "razon_social": "Quesos de Altura S.A.C.",
    "nombre_comercial": "QUESOS DE ALTURA",
    "lema": "Sabor natural del altiplano",
    # RUC del proyecto (Carátula del modelo financiero). El validador de dígito verificador
    # se aplica a clientes y proveedores, no al emisor.
    "ruc": "20601847352",
    # Domicilio de planta según la Tabla 1 del proyecto empresarial
    "direccion": "Altiplano de Puno, a 3,800 m s. n. m. — Puno, Perú",
    "whatsapp": "997988594",          # teléfono del proyecto (9 dígitos, sin +51)
    "correo": "contacto@quesosdealtura.com.pe",
    "web": "www.quesosdealtura.com.pe",
    "regimen": "MYPE Tributario (RMT) · Microempresa",
    "actividad": "Agroindustria láctea: producción artesanal y comercialización de quesos madurados y queso azul",
}

# Nombre del gerente-administrador (cuenta real del gerente en los datos de demostración)
GERENTE_NOMBRE = "Nelson Amell Yana Mamani"

# Cajas (puntos de cobro) de cada local. Cada turno se abre en UNA caja y queda a nombre de un cajero responsable.
CAJAS = {
    "PUN": ["Caja 1 · Tienda de planta", "Caja 2 · Despacho y mayoristas"],
    "FER": ["Caja 1 · Ferias y degustaciones", "Caja 2 · Salón de cata"],
}
# Quién puede abrir o cerrar una caja a nombre de OTRA persona (el cajero solo abre y cierra la suya)
ROLES_SUPERVISAN_CAJA = ("GERENTE", "ADMINISTRADOR", "ENCARGADO")
# Quién puede quedar como responsable de una caja
ROLES_RESPONSABLE_CAJA = ("CAJERO", "ENCARGADO", "GERENTE", "ADMINISTRADOR", "VENDEDOR")

TIENDAS = [
    # codigo, nombre, direccion, serie boleta, serie factura, serie NC boleta, serie NC factura
    # PUN es la planta: recibe la leche y los insumos, produce, vende en la tienda de planta y despacha
    #     a supermercados premium, restaurantes de autor, tiendas de especialidad y exportación.
    # FER es el punto de venta de ferias, salones de cata y degustaciones (Salón del Queso Peruano,
    #     Candelaria, Semana de Puno), abastecido por transferencias desde la planta.
    ("PUN", "Planta y tienda de planta", "Altiplano de Puno, 3,800 m s. n. m.", "B001", "F001", "BC01", "FC01"),
    ("FER", "Ferias y degustaciones", "Punto de venta móvil: ferias, salones de cata y degustaciones",
     "B002", "F002", "BC02", "FC02"),
]
TIENDA_PLANTA = "PUN"   # única tienda que recibe insumos y registra producción
TIENDA_FERIAS = "FER"

# ---------------------------------------------------------------------------
# Cifras del plan de negocio (proyecto empresarial y modelo financiero)
# ---------------------------------------------------------------------------
PLAN = {
    "meta_kg_mes": 600, "meta_ventas_mes": 35000.00,
    "meta_kg": {"Base": 500, "Azul": 100},          # 300 kg Paria + 200 kg Paria Gourmet; 100 kg queso azul
    "costos_operativos_mes": 19275.00,              # hoja 6.Costos (incluye leche, insumos, MOD y GIF)
    "mod_y_gif_mes": 7175.00,                       # mano de obra directa y gastos operativos industriales
    "gastos_adm_ventas_mes": 6650.00,               # Tabla 11
    "cuota_prestamo_mes": 5090.09,                  # préstamo consolidado (TEA 25 %, 36 cuotas)
    "impuesto_mes": 582.41,                         # impuesto a la renta mensual (RMT)
    "capital_trabajo": 103700.00, "inversion_total": 220570.00, "prestamo": 132342.00,
    "van_economico": 145587.36, "tir_economica": 0.334, "van_financiero": 136061.67, "tir_financiera": 0.498,
    "punto_equilibrio_kg": 293.9,
}
# Servidor web (servidor_web.py): API y portal que conectan la página web con esta base de datos
WEB = {
    # En la nube el proveedor asigna el puerto en la variable PORT; en la laptop se usa 8765.
    "puerto": int(os.environ.get("PORT") or 8765),
    # Sitios que pueden llamar a la API desde el navegador (CORS). Agregue aquí el dominio definitivo, o en la nube
    # la variable QUESOS_ORIGENES (separados por comas).
    "origenes": ["https://quesos-de-altura.lovable.app", "https://www.quesosdealtura.com.pe",
                 "https://quesosdealtura.com.pe", "http://localhost", "http://127.0.0.1"]
                + [o.strip() for o in os.environ.get("QUESOS_ORIGENES", "").split(",") if o.strip()],
    "intentos_login": 5,           # intentos fallidos permitidos por IP cada 10 minutos
    # En la nube el servidor está detrás de un proxy: la IP real del visitante llega en X-Forwarded-For.
    "detras_de_proxy": os.environ.get("QUESOS_PROXY") == "1",
}
WEB_DIR = BASE_DIR / "web" / "portal"
# Quién puede confirmar o rechazar pedidos web (la cuenta de prueba solo mira)
ROLES_PEDIDOS_WEB = ("GERENTE", "ADMINISTRADOR", "ENCARGADO", "CAJERO")

MERMA_MADURACION = 0.20        # la masa fresca pierde 20 % de peso al madurar
LIMITE_BULTO_EXPORTA_FACIL_KG = 30   # Exporta Fácil: bultos de hasta 30 kg por envío

# ---------------------------------------------------------------------------
# Parámetros tributarios
# ---------------------------------------------------------------------------
IGV_TASA = 0.18
PRECIOS_INCLUYEN_IGV = True   # el precio de lista de la tienda ya incluye IGV
# Reglamento de Comprobantes de Pago: en boletas cuyo importe supere S/ 700 se debe
# identificar al adquirente (DNI).
LIMITE_BOLETA_SIN_DNI = 700.00
UNIDAD_MEDIDA_DEFECTO = "NIU"   # catálogo SUNAT de unidades: NIU = unidad (pieza envasada)

# Códigos de tipo de comprobante (Tabla 10 SUNAT)
TIPO_CP = {"FACTURA": "01", "BOLETA": "03", "NOTA_CREDITO": "07"}
# Tipo de documento de identidad (Tabla 2 SUNAT): 1 = DNI, 6 = RUC, 0 = sin documento
TIPO_DOC_ID = {"DNI": "1", "RUC": "6", "-": "0"}

# Simulador SUNAT: si es False, los comprobantes quedan PENDIENTES (como si SUNAT/OSE estuviera caído)
SUNAT_DISPONIBLE = True

# ---------------------------------------------------------------------------
# Líneas de producto, canales y precios (hoja 8. Ingreso del modelo financiero)
# ---------------------------------------------------------------------------
LINEA_BASE, LINEA_AZUL, LINEA_INSUMOS = "Base", "Azul", "Insumos"
LINEAS_VENTA = [LINEA_BASE, LINEA_AZUL]
LINEAS = LINEAS_VENTA + [LINEA_INSUMOS]

PRECIO_KG_DIRECTO = {LINEA_BASE: 67.50, LINEA_AZUL: 85.00}     # venta directa / retail (S/ por kg)
PRECIO_KG_MAYORISTA = {LINEA_BASE: 47.25, LINEA_AZUL: 65.00}   # supermercado o distribuidor (S/ por kg)
# Descuento comercial que equivale al precio mayorista: 30 % en la línea base y 23.5 % en la azul.
DESCUENTO_MAYORISTA = {k: round(1 - PRECIO_KG_MAYORISTA[k] / PRECIO_KG_DIRECTO[k], 4) for k in LINEAS_VENTA}
CANALES = ["Venta directa", "Mayorista"]

# ---------------------------------------------------------------------------
# Producción (hoja 6.Costos del modelo financiero)
# ---------------------------------------------------------------------------
LITROS_LECHE_POR_KG = 12.5          # 10 L por kg de masa fresca con 20 % de merma en la maduración
COSTO_KG = {LINEA_BASE: 30.875, LINEA_AZUL: 38.375}   # costo total por kg de queso madurado listo para la venta
# Receta de consumo de insumos por ingreso de producción: SKU del insumo → (cantidad por kg, líneas)
# Las cantidades enteras se redondean hacia arriba por orden de producción.
RECETA = {
    "INS-LECHE":    (LITROS_LECHE_POR_KG, LINEAS_VENTA),   # litros de leche fresca
    "INS-CUAJO":    (1 / 40, LINEAS_VENTA),                 # 1 lote de cuajo y cultivos cada 40 kg
    "INS-SAL":      (0.08, LINEAS_VENTA),                   # kg de sal para salmuera
    "INS-ESPORAS":  (1 / 25, [LINEA_AZUL]),                 # 1 sobre de P. roqueforti cada 25 kg de queso azul
    "INS-GAS":      (1 / 60, LINEAS_VENTA),                 # 1 balón de GLP cada 60 kg
}
# Bolsas al vacío y etiquetas de trazabilidad: una por pieza producida
INSUMOS_POR_PIEZA = ["INS-BOLSA", "INS-ETIQUETA"]


def suero_litros(kg_madurado: float, litros_leche: float) -> float:
    """
    Suero de leche generado (estudio técnico 3.4.4): leche − masa fresca, con masa fresca = kg / (1 − merma).
    7,500 L para 600 kg → 7,500 − 750 = 6,750 L (cerca de 7,000 L al mes). Se devuelve a los ganaderos.
    """
    return round(litros_leche - kg_madurado / (1 - MERMA_MADURACION), 1)


def kg_por_unidad(presentacion: str) -> float:
    """'1KG' → 1.0 · '500G' → 0.5 · '250G' → 0.25 (peso neto de la pieza envasada)."""
    p = str(presentacion).upper().replace(" ", "")
    if p.endswith("KG"):
        return float(p[:-2].replace(",", "."))
    if p.endswith("G"):
        return float(p[:-1]) / 1000
    return 1.0


def cantidad_receta(por_kg: float, kg: float) -> int:
    """Cantidad entera de insumo para producir 'kg' kilos (redondeo hacia arriba)."""
    return int(math.ceil(round(por_kg * kg, 6)))


# ---------------------------------------------------------------------------
# Reglas de negocio
# ---------------------------------------------------------------------------
COMISION_PORCENTAJE = 0.03         # 3 % sobre ventas netas (sin IGV)
COMISION_BONO_PORCENTAJE = 0.01    # +1 % si el vendedor supera su meta mensual
# El precio mayorista equivale a 30 % de descuento: hasta ese límite no se pide clave de supervisor.
DESCUENTO_MAX_SIN_SUPERVISOR = 0.30
MEDIOS_PAGO = ["EFECTIVO", "YAPE_PLIN", "TARJETA", "TRANSFERENCIA"]
MEDIOS_PAGO_ETIQUETA = {"EFECTIVO": "Efectivo", "YAPE_PLIN": "Yape/Plin",
                        "TARJETA": "Tarjeta", "TRANSFERENCIA": "Transferencia"}
DENOMINACIONES = [200, 100, 50, 20, 10, 5, 2, 1, 0.50, 0.20, 0.10]  # billetes y monedas (S/)
DIAS_SIN_MOVIMIENTO_ALERTA = (30, 60)
MOTIVOS_AJUSTE = ["Devolución de cliente", "Merma por maduración", "Producto vencido o deteriorado",
                  "Error de inventario", "Muestra / degustación", "Robo o faltante"]
# Un queso madurado se consume dentro de su vida útil: más días sin movimiento es una alerta seria.
VIDA_UTIL_DIAS = {LINEA_BASE: 90, LINEA_AZUL: 60}

ROLES = ["ADMINISTRADOR", "GERENTE", "ENCARGADO", "CAJERO", "VENDEDOR", "CONTADOR"]
# Jerarquía (mayor número = más autoridad). El gerente crea al personal y ve sus códigos de acceso;
# el encargado supervisa su local (autoriza descuentos, produce, abre y cierra caja); el cajero vende y cobra.
JERARQUIA = {"GERENTE": 5, "ADMINISTRADOR": 4, "ENCARGADO": 3, "CONTADOR": 2, "CAJERO": 1, "VENDEDOR": 1}
ROLES_SUPERVISOR = ("GERENTE", "ADMINISTRADOR", "ENCARGADO")      # pueden autorizar descuentos > 30 %
ROLES_CON_CODIGO = ("ENCARGADO", "CAJERO", "VENDEDOR", "CONTADOR", "ADMINISTRADOR")   # ingresan con código
# Qué módulos ve cada rol (navegación adaptada al rol, según el documento de especificación)
PERMISOS = {
    "GERENTE": ["Gestión", "Dashboard", "POS", "Pedidos web", "Inventario", "Compras", "Clientes", "Caja", "Comprobantes",
                "Comisiones", "Personal", "Automatización Excel", "Reportes", "Analítica", "Bitácora"],
    "ADMINISTRADOR": ["Dashboard", "POS", "Pedidos web", "Inventario", "Compras", "Clientes", "Caja",
                      "Comprobantes", "Comisiones", "Automatización Excel", "Reportes", "Analítica", "Bitácora"],
    "ENCARGADO": ["Dashboard", "POS", "Pedidos web", "Inventario", "Clientes", "Caja", "Comprobantes", "Comisiones",
                  "Reportes"],
    "CAJERO": ["POS", "Pedidos web", "Caja", "Clientes", "Comprobantes", "Comisiones", "Reportes"],
    "VENDEDOR": ["POS", "Clientes", "Comisiones"],
    "CONTADOR": ["Dashboard", "Comprobantes", "Compras", "Automatización Excel", "Reportes", "Analítica"],
}
# Cuenta de prueba (usuario «gerente» con la clave de demostración): solo puede MIRAR.
# No registra, modifica ni elimina datos (la conexión se abre en solo lectura) y no genera reportes.
CLAVE_PRUEBA = "gerente123"                 # cuenta de prueba (usuario «gerente», solo lectura)
# La clave REAL del gerente no se escribe en el código ni en los manuales: se lee de la variable de entorno
# QA_CLAVE_GERENTE o del archivo privado data/clave_gerente.txt (no se reparte con el sistema).
CLAVE_GERENTE_VARIABLE = "QA_CLAVE_GERENTE"
CLAVE_GERENTE_ARCHIVO = DATA_DIR / "clave_gerente.txt"
# Huella cifrada (SHA-256 + sal) de la clave original del gerente, sin la clave en texto. Viaja en el ZIP para que
# una copia nueva, al crear su base, conserve la misma clave del gerente. No se sube a GitHub.
CREDENCIAL_GERENTE_ARCHIVO = BASE_DIR / "credencial_gerente.json"


def credencial_gerente() -> dict | None:
    """{"sal": …, "hash": …} de la clave original del gerente, o None si la copia no trae credencial_gerente.json."""
    import json
    try:
        d = json.loads(CREDENCIAL_GERENTE_ARCHIVO.read_text(encoding="utf-8"))
        return d if d.get("sal") and d.get("hash") else None
    except (OSError, ValueError, AttributeError):
        return None


def verificar_clave_gerente(clave: str) -> bool:
    """True si la clave es la del gerente real (archivo privado, variable de entorno o huella de credencial_gerente.json)."""
    import hashlib
    import hmac
    clave = (clave or "").strip()
    if not clave:
        return False
    guardada = clave_gerente_inicial(crear=False)
    if guardada:
        return hmac.compare_digest(clave, guardada)
    c = credencial_gerente()
    return bool(c) and hmac.compare_digest(hashlib.sha256((c["sal"] + clave).encode("utf-8")).hexdigest(), c["hash"])
SEMILLA_CODIGOS = 20601847352                # semilla de los códigos de acceso de la demostración (RUC)
PERMISOS_PRUEBA =["Dashboard", "POS", "Inventario", "Compras", "Clientes", "Caja", "Comprobantes", "Comisiones",
                  "Analítica"]

# ---------------------------------------------------------------------------
# Datos semilla: fecha final fija para que toda la clase obtenga las mismas cifras.
# El periodo coincide con el caso simulado del sistema VBA (enero–noviembre de 2026).
# ---------------------------------------------------------------------------
SEMILLA_ALEATORIA = 2026
SEMILLA_FECHA_INICIO = date(2026, 1, 2)
SEMILLA_FECHA_FIN = date(2026, 11, 28)

# Formatos
FMT_FECHA = "%Y-%m-%d"
FMT_FECHA_HORA = "%Y-%m-%d %H:%M:%S"


def clave_gerente_inicial(crear: bool = True) -> str | None:
    """Clave inicial del gerente real, sin escribirla en el código.

    Orden: variable de entorno QA_CLAVE_GERENTE → archivo privado data/clave_gerente.txt. Si no existe ninguna y
    crear=True, genera una clave de 8 dígitos al azar, la guarda en ese archivo (solo en esta computadora) y la
    devuelve. Con crear=False devuelve None cuando no hay clave configurada."""
    import os
    import secrets
    clave = os.environ.get(CLAVE_GERENTE_VARIABLE, "").strip()
    if clave:
        return clave
    if CLAVE_GERENTE_ARCHIVO.exists():
        clave = CLAVE_GERENTE_ARCHIVO.read_text(encoding="utf-8").strip()
        if clave:
            return clave
    if not crear or credencial_gerente():
        return None          # con credencial_gerente.json la copia conserva la clave original (ver semilla.py)
    clave = f"{secrets.randbelow(90_000_000) + 10_000_000}"
    CLAVE_GERENTE_ARCHIVO.parent.mkdir(parents=True, exist_ok=True)
    CLAVE_GERENTE_ARCHIVO.write_text(clave + "\n", encoding="utf-8")
    print(f"Se generó la clave inicial del gerente y se guardó en {CLAVE_GERENTE_ARCHIVO} (entréguela en privado).")
    return clave


def soles(monto: float) -> str:
    """Formatea un monto como 'S/ 1,234.50'."""
    return f"S/ {monto:,.2f}"
