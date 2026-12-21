"""
semilla.py — Datos de demostración realistas para Quesos de Altura S.A.C.

Genera la operación de enero a noviembre de 2026 (el mismo periodo del caso simulado del sistema
VBA) usando LAS MISMAS funciones de negocio que usa el sistema (services.registrar_venta,
registrar_compra, registrar_produccion, transferir_stock, abrir/cerrar_turno). Así los datos
cumplen todas las reglas: el kardex cuadra con el stock, la leche consumida cuadra con los kg
producidos (12.5 L por kg), la caja cuadra con las ventas y las comisiones con lo vendido.

random.seed(2026) → todos los estudiantes obtienen exactamente las mismas cifras.

Parámetros tomados del modelo financiero del proyecto:
    * Precios por kg: venta directa S/ 67.50 (base) y S/ 85.00 (azul); mayorista S/ 47.25 y S/ 65.00.
    * Costo por kg: S/ 30.875 (base) y S/ 38.375 (azul) · 12.5 L de leche por kg · leche a ~S/ 1.20 por litro.
    * Plan: 600 kg al mes (500 kg línea base y 100 kg línea azul); clientes y segmentos de QA_Clientes.

Estacionalidad modelada para Puno:
    * Febrero: Festividad de la Virgen de la Candelaria · Abril: Semana Santa (platos con queso)
    * Julio: Fiestas Patrias y temporada turística (el queso azul se dispara)
    * Noviembre: Semana de Puno · Diciembre: campaña navideña (tablas de quesos)
    * Precio de la leche: más barata en lluvias (ene–mar), más cara en estiaje (jul–oct).
"""
from __future__ import annotations

import math
import random
import secrets
from datetime import date, datetime, timedelta

import config
import database as db
import services as sv

B, A, I = config.LINEA_BASE, config.LINEA_AZUL, config.LINEA_INSUMOS

# ---------------------------------------------------------------------------
# Catálogo de quesos según el proyecto empresarial (Tablas 5, 6, 7 y 9):
#   código, nombre, categoría, línea, maduración, perfil, [(presentación, peso de demanda)]
#   * Cuñas y porciones al vacío para venta directa y retail: 250 g (Paria y Gourmet) y 150 g / 250 g (azul).
#   * Pieza de 1 kg para el canal mayorista, restaurantes de autor y lotes de exportación (precio por kg).
# perfil: P = Queso Paria, G = Paria Gourmet, Z = Queso Azul
# ---------------------------------------------------------------------------
CATALOGO = [
    ("QPA001", "Queso Paria (prensado madurado)", "Quesos prensados", B, "Madurado 4 a 8 meses", "P",
     [("1KG", 3.0), ("250G", 3.0)]),
    ("QPG001", "Paria Gourmet (blando madurado)", "Quesos blandos", B, "Madurado 1 a 2 meses", "G",
     [("1KG", 2.0), ("250G", 2.0)]),
    ("QAZ001", "Queso Azul de Altura", "Quesos azules", A, "Madurado 2 a 3 meses", "Z",
     [("1KG", 1.0), ("250G", 0.7), ("150G", 0.6)]),
]
MINIMOS = {"QPA001-1KG": 10, "QPA001-250G": 20, "QPG001-1KG": 8, "QPG001-250G": 16,
           "QAZ001-1KG": 5, "QAZ001-250G": 8, "QAZ001-150G": 8}


# Insumos de la planta (QA_Productos del sistema VBA): sku, nombre, unidad, costo de referencia, mínimo, objetivo
INSUMOS = [
    ("INS001", "INS-LECHE", "Leche fresca", "LITRO", 1.20, 800, 3600),
    ("INS002", "INS-CUAJO", "Cuajo y cultivos lácticos", "LOTE", 45.00, 5, 14),
    ("INS003", "INS-SAL", "Sal para salmuera", "KG", 1.50, 40, 90),
    ("INS004", "INS-ESPORAS", "Esporas de moho noble (P. roqueforti)", "SOBRE", 30.00, 2, 8),
    ("INS005", "INS-BOLSA", "Bolsas de empaque al vacío", "UNIDAD", 0.35, 300, 900),
    ("INS006", "INS-ETIQUETA", "Etiquetas con trazabilidad por lote", "UNIDAD", 0.12, 300, 900),
    ("INS007", "INS-GAS", "Gas GLP (balón de 10 kg)", "BALON", 48.00, 3, 8),
]

# Presentación que deja de producirse a fines de octubre (aparece en stock crítico para practicar la reposición)
DESCONTINUADOS = {"QAZ001-150G"}
# Presentación con demanda muy baja desde julio (aparece en rotación baja)
SIN_DEMANDA: set[str] = set()

# Proveedores de la Tabla 8 del informe (razones sociales y RUC ficticios del caso)
PROVEEDORES = [
    ("2060145872", "Cooperativa Agraria Lechera del Altiplano", "051-367245", "Crédito 15 días", {"INS-LECHE"}),
    ("2045871236", "Insumos Lácteos del Sur S.A.C.", "054-281734", "Crédito 30 días", {"INS-CUAJO", "INS-SAL"}),
    ("2060874521", "Empaques y Etiquetas Andinas E.I.R.L.", "054-226198", "Contado", {"INS-BOLSA", "INS-ETIQUETA"}),
    ("2060358974", "Cultivos y Mohos Nobles S.R.L.", "01-4729915", "Contado", {"INS-ESPORAS"}),
    ("2060622418", "Gas y Energía Collao S.A.C.", "051-352210", "Contado", {"INS-GAS"}),
]

# Clientes empresariales de QA_Clientes: nombre, segmento, ciudad, canal, compras al año (aprox.), tienda que atiende
CLIENTES_B2B = [
    ("Supermercado Gourmet Altiplano S.A.C.", "Retail moderno premium", "Juliaca", "Mayorista", 40, "PUN"),
    ("Delicatessen del Sur S.A.C.", "Retail moderno premium", "Arequipa", "Mayorista", 33, "PUN"),
    ("Mercado Selecto Imperial S.A.C.", "Retail moderno premium", "Cusco", "Mayorista", 20, "PUN"),
    ("Distribuidora Lácteos Premium Lima S.A.C.", "Retail moderno premium", "Lima", "Mayorista", 27, "PUN"),
    ("Restaurante Mirador del Lago E.I.R.L.", "Restaurantes de autor", "Puno", "Venta directa", 58, "PUN"),
    ("Cocina de Autor Wayra S.A.C.", "Restaurantes de autor", "Cusco", "Venta directa", 42, "PUN"),
    ("Bistró Volcán Blanco E.I.R.L.", "Restaurantes de autor", "Arequipa", "Venta directa", 39, "PUN"),
    ("Tienda Gourmet La Quesería S.A.C.", "Tiendas de especialidad", "Lima", "Venta directa", 48, "PUN"),
    ("Boutique Sabores del Titicaca E.I.R.L.", "Tiendas de especialidad", "Puno", "Venta directa", 29, "PUN"),
    ("Andean Fine Foods S.A.C. (lote de prueba exportación)", "Mercados internacionales", "Exportación",
     "Mayorista", 10, "PUN"),
]

NOMBRES = ["María", "José", "Rosa", "Juan", "Carmen", "Luis", "Ana", "Jorge", "Elena", "Pedro", "Sonia", "Víctor",
           "Gladys", "Edwin", "Ruth", "Wilber", "Yeny", "Fredy", "Nancy", "Hugo", "Lourdes", "Ronald", "Maribel", "Abel"]
APELLIDOS = ["Quispe", "Mamani", "Condori", "Apaza", "Huanca", "Choque", "Ticona", "Flores", "Pari", "Vilca",
             "Cutipa", "Calla", "Ccama", "Yapura", "Coaquira", "Ramos", "Chura", "Larico", "Machaca", "Turpo"]

ESTACION_GENERAL = {1: 0.90, 2: 1.20, 3: 0.90, 4: 1.15, 5: 0.95, 6: 1.00, 7: 1.20, 8: 1.05,
                    9: 0.95, 10: 0.95, 11: 1.15, 12: 1.40}
ESTACION_PERFIL = {
    "Z": {6: 1.15, 7: 1.45, 8: 1.25, 12: 1.50},   # queso azul: turismo de invierno y Navidad
    "P": {4: 1.35, 11: 1.15},                     # Queso Paria: Semana Santa y Semana de Puno
}
PRECIO_LECHE = {1: 1.10, 2: 1.10, 3: 1.12, 4: 1.18, 5: 1.20, 6: 1.22, 7: 1.28, 8: 1.30, 9: 1.30,
                10: 1.26, 11: 1.22, 12: 1.20}


def _poisson(lam: float, rng: random.Random) -> int:
    """Número aleatorio con distribución de Poisson (algoritmo de Knuth)."""
    l_, k, p = math.exp(-lam), 0, 1.0
    while True:
        k += 1
        p *= rng.random()
        if p <= l_:
            return k - 1


def _sku(codigo: str, presentacion: str) -> str:
    return f"{codigo}-{presentacion.upper()}"


def precio_lista(linea: str, presentacion: str) -> float:
    """
    Precio de venta directa (con IGV) = precio por kg × peso (Tabla 7 del proyecto):
        Paria y Gourmet 250 g → S/ 16.88 · Azul 150 g → S/ 12.75 · Azul 250 g → S/ 21.25 · 1 kg → S/ 67.50 / 85.00.
    """
    return round(config.kg_por_unidad(presentacion) * config.PRECIO_KG_DIRECTO[linea] + 1e-9, 2)


def dia_de_feria(dia: date) -> bool:
    """El punto de ferias atiende fines de semana y en las fiestas de Puno (Candelaria, Fiestas Patrias, Semana de Puno)."""
    return (dia.weekday() >= 5 or (dia.month == 2 and dia.day <= 15) or (dia.month == 7 and 26 <= dia.day <= 29)
            or (dia.month == 11 and dia.day <= 7))


def crear_base_demo(forzar: bool = False, ruta=None, fecha_fin: date | None = None, verbose: bool = True):
    """Crea la base de datos de demostración completa. Devuelve la conexión abierta."""
    ruta = ruta or config.DB_PATH
    config.asegurar_carpetas()
    if forzar:
        db.borrar_base(ruta)
    conn = db.inicializar(ruta)
    if conn.execute("SELECT COUNT(*) FROM venta").fetchone()[0] > 0:
        return conn
    rng = random.Random(config.SEMILLA_ALEATORIA)
    fecha_fin = fecha_fin or config.SEMILLA_FECHA_FIN

    # ---- Usuarios y empleados --------------------------------------------------
    # Personal según la Tabla 11 del proyecto (jerarquía Gerente › Encargado › Cajero). El gerente entra con su
    # clave; el resto ingresa con el código de acceso que el sistema genera y que el gerente ve en «Personal».
    rng_cod = random.Random(config.SEMILLA_CODIGOS)   # generador aparte: no altera las cifras de ventas
    # Clave del gerente: la privada de esta computadora; si no hay y la copia trae credencial_gerente.json, se usa
    # la huella de la clave original (la clave en texto nunca viaja en el ZIP).
    clave_gerente = config.clave_gerente_inicial()
    credencial = None if clave_gerente else config.credencial_gerente()
    usuarios = [
        # usuario, nombre, clave (solo gerente), rol, local, cargo, sueldo, meta de ventas netas
        ("gerente", config.GERENTE_NOMBRE, clave_gerente or secrets.token_hex(16), "GERENTE", "PUN",
         "Gerente-administrador (calidad e inocuidad)", 2500, 0),
        ("encargado.planta", "Elena Ticona Ramos", None, "ENCARGADO", "PUN",
         "Maestra quesera (producción y maduración)", 2000, 0),
        ("comercial", "Ana Quispe Mamani", None, "ENCARGADO", "PUN",
         "Responsable comercial y de exportación", 2000, 26000),
        ("cajero.planta", "Miguel Choque Huanca", None, "CAJERO", "PUN",
         "Operario de planta, cava y empaque (caja de la tienda de planta)", 1875, 2100),
        ("cajero.ferias", "Lucía Pari Ccama", None, "CAJERO", "FER",
         "Cajera de ferias y degustaciones", 1130, 1800),
        ("contador", "Raúl Vilca Cutipa", None, "CONTADOR", "PUN", "Contabilidad externa (servicio)", 1350, 0),
    ]
    for u, nombre, clave, rol, tienda, cargo, sueldo, meta in usuarios:
        codigo = None if clave else sv.generar_codigo_acceso(conn, rng_cod)
        sv.crear_usuario(conn, u, nombre, clave or "", rol, tienda, dni=str(rng.randint(40000000, 79999999)),
                         cargo=cargo, sueldo=sueldo, meta=meta, codigo_acceso=codigo)
    if credencial:
        conn.execute("UPDATE usuario SET clave_hash = ?, sal = ? WHERE username = 'gerente' AND solo_lectura = 0",
                     (credencial["hash"], credencial["sal"]))
    # Cuenta de PRUEBA: mismo usuario «gerente», clave de demostración, solo lectura (sin ficha de empleado)
    sv.crear_usuario(conn, "gerente", "Gerente (cuenta de prueba)", config.CLAVE_PRUEBA, "GERENTE", "PUN",
                     solo_lectura=True)
    tiendas = {r["codigo"]: r["id"] for r in conn.execute("SELECT id, codigo FROM tienda ORDER BY codigo")}
    planta, ferias = tiendas[config.TIENDA_PLANTA], tiendas[config.TIENDA_FERIAS]
    uid = {r["username"]: r["id"] for r in conn.execute("SELECT id, username FROM usuario WHERE solo_lectura = 0")}
    emp = {r["username"]: r["id"] for r in conn.execute(
        "SELECT e.id, u.username FROM empleado e JOIN usuario u ON u.id = e.id_usuario")}
    ejecutivo_b2b = "comercial"
    cajero = {"PUN": "cajero.planta", "FER": "cajero.ferias"}

    # ---- Catálogo de quesos e insumos -------------------------------------------------
    info_var: dict[int, dict] = {}
    insumo_id: dict[str, int] = {}
    with db.transaccion(conn):
        for cod, nombre, cat, linea, maduracion, perfil, presentaciones in CATALOGO:
            conn.execute("INSERT OR IGNORE INTO categoria (nombre, linea) VALUES (?, ?)", (cat, linea))
            id_cat = conn.execute("SELECT id FROM categoria WHERE nombre = ?", (cat,)).fetchone()["id"]
            id_prod = conn.execute("INSERT INTO producto (codigo, nombre, id_categoria, marca, codigo_sunat, unidad_medida) "
                                   "VALUES (?, ?, ?, 'Quesos de Altura', '50131800', 'NIU')",
                                   (cod, nombre, id_cat)).lastrowid
            for pres, peso in presentaciones:
                sku = _sku(cod, pres)
                minimo = MINIMOS[sku]
                precio = precio_lista(linea, pres)
                id_var = conn.execute("INSERT INTO variante (id_producto, sku, presentacion, variedad, costo_promedio, "
                                      "precio_venta, stock_minimo) VALUES (?, ?, ?, ?, 0, ?, ?)",
                                      (id_prod, sku, pres, maduracion, precio, minimo)).lastrowid
                info_var[id_var] = dict(sku=sku, pop=peso, perfil=perfil, linea=linea, minimo=minimo, precio=precio,
                                        kg=config.kg_por_unidad(pres))
        conn.execute("INSERT OR IGNORE INTO categoria (nombre, linea) VALUES ('Insumos de producción', ?)", (I,))
        id_cat = conn.execute("SELECT id FROM categoria WHERE nombre = 'Insumos de producción'").fetchone()["id"]
        for cod, sku, nombre, unidad, costo, minimo, _obj in INSUMOS:
            id_prod = conn.execute("INSERT INTO producto (codigo, nombre, id_categoria, marca, codigo_sunat, unidad_medida) "
                                   "VALUES (?, ?, ?, 'Insumo', '50131700', 'NIU')", (cod, nombre, id_cat)).lastrowid
            insumo_id[sku] = conn.execute("INSERT INTO variante (id_producto, sku, presentacion, variedad, costo_promedio, "
                                          "precio_venta, stock_minimo) VALUES (?, ?, ?, 'Estándar', 0, ?, ?)",
                                          (id_prod, sku, unidad, costo, minimo)).lastrowid

    # ---- Proveedores -----------------------------------------------------------------
    prov_insumo = {}
    with db.transaccion(conn):
        for ruc10, razon, tel, cond, skus in PROVEEDORES:
            pid = conn.execute("INSERT INTO proveedor (ruc, razon_social, telefono, condiciones_pago) VALUES (?, ?, ?, ?)",
                               (db.completar_ruc(ruc10), razon, tel, cond)).lastrowid
            for s in skus:
                prov_insumo[s] = pid

    # ---- Clientes ----------------------------------------------------------------------
    clientes_dni = []   # (id, peso)
    clientes_b2b = []   # dict
    with db.transaccion(conn):
        for i in range(40):
            dni = str(rng.randint(40000000, 79999999))
            nombre = f"{rng.choice(APELLIDOS)} {rng.choice(APELLIDOS)}, {rng.choice(NOMBRES)}".upper()
            tel = f"9{rng.randint(10000000, 99999999)}"
            cid = conn.execute("INSERT INTO cliente (tipo_doc, nro_doc, nombre, telefono, email, fecha_registro, "
                               "segmento, ciudad, canal) VALUES ('DNI', ?, ?, ?, '', '2026-01-02', 'Consumidor final', "
                               "'Puno', 'Venta directa')", (dni, nombre, tel)).lastrowid
            clientes_dni.append((cid, 1 / (i + 1) ** 0.75))
        for razon, segmento, ciudad, canal, compras, tienda in CLIENTES_B2B:
            ruc = db.completar_ruc(f"20{rng.randint(44000000, 61999999)}")
            cid = conn.execute("INSERT INTO cliente (tipo_doc, nro_doc, nombre, telefono, email, fecha_registro, "
                               "segmento, ciudad, canal) VALUES ('RUC', ?, ?, ?, ?, '2026-01-02', ?, ?, ?)",
                               (ruc, razon.upper(), f"9{rng.randint(10000000, 99999999)}",
                                f"compras@{segmento.split()[0].lower()}.pe", segmento, ciudad, canal)).lastrowid
            clientes_b2b.append(dict(id=cid, canal=canal, segmento=segmento, prob=compras / 190, tienda=tienda))

    # ---- Abastecimiento: compras de insumos, producción y transferencias ---------------------
    def comprar_insumos(dia: date):
        stock = {r["id_variante"]: r["cantidad"] for r in conn.execute(
            "SELECT id_variante, cantidad FROM stock WHERE id_tienda = ?", (planta,))}
        pedidos: dict[int, list] = {}
        for _cod, sku, _n, _u, costo, _minimo, objetivo in INSUMOS:
            actual = stock.get(insumo_id[sku], 0)
            if actual >= objetivo * 0.6:
                continue
            cant = objetivo - actual
            if sku == "INS-LECHE":
                c = round(PRECIO_LECHE[dia.month] * rng.uniform(0.98, 1.02), 2)
            else:
                c = round(costo * rng.uniform(0.97, 1.05), 2)
            pedidos.setdefault(prov_insumo[sku], []).append({"id_variante": insumo_id[sku], "cantidad": cant,
                                                             "costo_unit": c})
        fecha_txt = f"{dia.isoformat()} 06:{rng.randint(10, 50):02d}:00"
        for id_prov, items in pedidos.items():
            n = conn.execute("SELECT COUNT(*) FROM orden_compra").fetchone()[0] + 1
            sv.registrar_compra(conn, id_prov, planta, f"F{rng.randint(1, 9):03d}-{2000 + n:06d}", items,
                                fecha_txt, uid["gerente"])

    def asegurar_insumos(dia: date, id_var: int, cantidad: int):
        """Si la receta necesita más insumo del que hay, se compra la diferencia (pedido urgente)."""
        _kg, _linea, consumo = sv.consumo_receta(conn, id_var, cantidad)
        stock = {r["id_variante"]: r["cantidad"] for r in conn.execute(
            "SELECT id_variante, cantidad FROM stock WHERE id_tienda = ?", (planta,))}
        for sku, q in consumo.items():
            falta = q - stock.get(insumo_id[sku], 0)
            if falta > 0:
                costo = next(x[4] for x in INSUMOS if x[1] == sku)
                if sku == "INS-LECHE":
                    costo = PRECIO_LECHE[dia.month]
                n = conn.execute("SELECT COUNT(*) FROM orden_compra").fetchone()[0] + 1
                sv.registrar_compra(conn, prov_insumo[sku], planta, f"F{rng.randint(1, 9):03d}-{2000 + n:06d}",
                                    [{"id_variante": insumo_id[sku], "cantidad": falta + 1,
                                      "costo_unit": round(costo * rng.uniform(0.98, 1.04), 2)}],
                                    f"{dia.isoformat()} 07:00:00", uid["gerente"])

    def producir_y_distribuir(dia: date, inicial: bool = False):
        stock = {(r["id_variante"], r["id_tienda"]): r["cantidad"] for r in conn.execute(
            "SELECT id_variante, id_tienda, cantidad FROM stock")}
        hora = f"{dia.isoformat()} 07:30:00"
        for id_var, inf in info_var.items():
            if not inicial and inf["sku"] in DESCONTINUADOS and dia >= date(2026, 10, 20):
                continue
            pun, fer = stock.get((id_var, planta), 0), stock.get((id_var, ferias), 0)
            # ferias: solo cuñas y porciones (venta al consumidor); la pieza de 1 kg se queda en planta (B2B)
            obj_fer = math.ceil(inf["minimo"] * 0.75) + rng.randint(0, 2) if inf["kg"] < 1 else 0
            obj_pun = inf["minimo"] * (4 if inf["kg"] >= 1 else 3) + rng.randint(0, 3)
            if inf["perfil"] == "Z" and dia.month in (6, 7, 8, 12):
                obj_pun = int(obj_pun * 1.4)
            necesita = max(0, obj_pun - pun) + max(0, obj_fer - fer)
            if not inicial and necesita < inf["minimo"]:
                necesita = 0 if pun > inf["minimo"] and (fer >= obj_fer * 0.5) else necesita
            if necesita > 0:
                asegurar_insumos(dia, id_var, necesita)
                sv.registrar_produccion(conn, id_var, necesita, hora, uid["encargado.planta"])
                pun += necesita
            enviar = min(max(0, obj_fer - fer), pun)
            if enviar > 0:
                sv.transferir_stock(conn, id_var, planta, ferias, enviar, uid["encargado.planta"],
                                    f"{dia.isoformat()} 08:00:00")

    inicio = config.SEMILLA_FECHA_INICIO
    vispera = inicio - timedelta(days=1)
    comprar_insumos(vispera)
    producir_y_distribuir(vispera, inicial=True)
    comprar_insumos(vispera)

    # ---- Simulación día por día ------------------------------------------------------
    ids_var = list(info_var)
    dia = inicio
    total_tickets = 0
    while dia <= fecha_fin:
        if dia.weekday() in (0, 3):   # lunes y jueves: compra de leche e insumos, producción y despacho a ferias
            comprar_insumos(dia)
            producir_y_distribuir(dia)
            comprar_insumos(dia)
        elif dia.weekday() == 4 or (dia_de_feria(dia) and dia.weekday() < 5 and
                                    dia.weekday() != 0 and dia.weekday() != 3):
            producir_y_distribuir(dia)       # viernes y días de fiesta: se repone el stand de ferias
        for ct, id_t in tiendas.items():
            if ct == "FER" and not dia_de_feria(dia):
                continue                      # el punto de ferias solo abre fines de semana y en fiestas
            lam = (2.4 if ct == "PUN" else 6.0) * ESTACION_GENERAL[dia.month]
            if ct == "PUN":
                lam *= {5: 1.30, 6: 0.6}.get(dia.weekday(), 1.0)
            if dia.month == 11 and 1 <= dia.day <= 7:
                lam *= 1.35                       # Semana de Puno
            if dia.month == 2 and 1 <= dia.day <= 15:
                lam *= 1.25                       # Candelaria
            n_tickets = _poisson(lam, rng)
            pedidos_b2b = [c for c in clientes_b2b if c["tienda"] == ct and dia.weekday() < 6
                           and rng.random() < c["prob"] * ESTACION_GENERAL[dia.month]]
            id_turno = sv.abrir_turno(conn, id_t, uid[cajero[ct]], 200.0, f"{dia.isoformat()} 09:00:00")
            if rng.random() < 0.18:
                sv.registrar_egreso(conn, id_turno, rng.choice(["Movilidad", "Gel refrigerante y hielo",
                                                                "Útiles de limpieza", "Bolsas para delivery"]),
                                    float(rng.choice([8, 10, 12, 15, 20, 25, 30])), f"{dia.isoformat()} 13:00:00")
            stock = {r["id_variante"]: r["cantidad"] for r in conn.execute(
                "SELECT id_variante, cantidad FROM stock WHERE id_tienda = ?", (id_t,))}
            eventos = [("R", m) for m in rng.sample(range(30, 690), n_tickets)]
            eventos += [("B", rng.randint(30, 400), c) for c in pedidos_b2b]
            eventos.sort(key=lambda e: e[1])
            for ev in eventos:
                m = ev[1]
                hora = (datetime(dia.year, dia.month, dia.day, 9, 0) + timedelta(minutes=m)).strftime("%H:%M:%S")
                pesos = []
                for v in ids_var:
                    inf = info_var[v]
                    p = inf["pop"] * ESTACION_PERFIL.get(inf["perfil"], {}).get(dia.month, 1.0)
                    # el consumidor compra cuñas y porciones; el cliente empresarial compra piezas de 1 kg
                    if ev[0] == "R":
                        p *= 1.0 if inf["kg"] < 1 else 0.10
                    else:
                        p *= 1.0 if inf["kg"] >= 1 else 0.12
                    pesos.append(p if stock.get(v, 0) > 0 else 0)
                if sum(pesos) == 0:
                    continue
                items, elegidos = [], set()
                id_cliente, tipo, vend = None, "BOLETA", None
                if ev[0] == "R":     # venta directa a consumidor final (tienda de planta / ferias y degustaciones)
                    n_lineas = rng.choices([1, 2, 3], [0.60, 0.32, 0.08])[0]
                    for _ in range(n_lineas):
                        v = rng.choices(ids_var, pesos)[0]
                        if v in elegidos:
                            continue
                        elegidos.add(v)
                        cant = min(stock[v], rng.choices([1, 2, 3], [0.70, 0.24, 0.06])[0])
                        desc = 0.0
                        if rng.random() < 0.05:
                            desc = round(info_var[v]["precio"] * cant * 0.10, 2)   # promoción de degustación
                        items.append({"id_variante": v, "cantidad": cant, "descuento": desc})
                    if rng.random() < 0.40:
                        id_cliente = rng.choices([c[0] for c in clientes_dni], [c[1] for c in clientes_dni])[0]
                    vend = cajero[ct] if ct == "FER" or rng.random() < 0.85 else ejecutivo_b2b
                else:                # pedido empresarial (mayorista o restaurante/tienda de especialidad)
                    cli = ev[2]
                    mayorista = cli["canal"] == "Mayorista"
                    n_lineas = rng.choices([1, 2, 3], [0.35, 0.40, 0.25])[0]
                    for _ in range(n_lineas):
                        v = rng.choices(ids_var, pesos)[0]
                        if v in elegidos:
                            continue
                        elegidos.add(v)
                        if cli["segmento"] == "Mercados internacionales":
                            kg_obj = rng.uniform(15, config.LIMITE_BULTO_EXPORTA_FACIL_KG)   # lote de prueba ≤ 30 kg
                        else:
                            kg_obj = rng.uniform(15, 36) if mayorista else rng.uniform(4, 12)
                        cant = min(stock[v], max(1, round(kg_obj / info_var[v]["kg"] / n_lineas)))
                        desc = sv.descuento_mayorista(conn, v, cant) if mayorista else 0.0
                        items.append({"id_variante": v, "cantidad": cant, "descuento": desc})
                    id_cliente, tipo, vend = cli["id"], "FACTURA", ejecutivo_b2b
                if not items:
                    continue
                total = round(sum(info_var[i["id_variante"]]["precio"] * i["cantidad"] - i["descuento"]
                                  for i in items), 2)
                if tipo == "BOLETA" and total > config.LIMITE_BOLETA_SIN_DNI and id_cliente is None:
                    id_cliente = clientes_dni[0][0]
                # medios de pago
                if tipo == "FACTURA":
                    pagos = {"TRANSFERENCIA": total} if rng.random() < 0.8 else {"YAPE_PLIN": total}
                else:
                    r = rng.random()
                    if r < 0.42:
                        if rng.random() < 0.3:
                            entregado = total
                        else:
                            billete = rng.choice([10, 20, 50, 100])
                            entregado = math.ceil(total / billete) * billete
                        pagos = {"EFECTIVO": round(float(entregado), 2)}
                    elif r < 0.80:
                        pagos = {"YAPE_PLIN": total}
                    elif r < 0.94:
                        pagos = {"TARJETA": total}
                    else:
                        mitad = round(total / 2, 2)
                        pagos = {"EFECTIVO": mitad, "YAPE_PLIN": round(total - mitad, 2)}
                if dia == fecha_fin and ct == "FER" and ev is eventos[-1]:
                    config.SUNAT_DISPONIBLE = False   # simula caída de SUNAT al final del día
                try:
                    res = sv.registrar_venta(conn, id_tienda=id_t, id_usuario=uid[cajero[ct]], id_vendedor=emp[vend],
                                             items=items, pagos=pagos, tipo_comprobante=tipo, id_cliente=id_cliente,
                                             fecha=f"{dia.isoformat()} {hora}", origen="HISTORICO",
                                             autorizado_supervisor=True)
                finally:
                    config.SUNAT_DISPONIBLE = True
                for i in items:
                    stock[i["id_variante"]] -= i["cantidad"]
                total_tickets += 1
                if rng.random() < 0.006:
                    sv.anular_venta(conn, res["id_venta"], rng.choice(["Pieza con defecto de maduración",
                                                                       "Error en la emisión", "Pedido duplicado"]),
                                    uid["gerente"], f"{dia.isoformat()} {hora}")
                    for i in items:
                        stock[i["id_variante"]] += i["cantidad"]
            # mermas esporádicas de inventario
            if rng.random() < 0.03:
                cand = [v for v in ids_var if stock.get(v, 0) > 0]
                if cand:
                    v = rng.choice(cand)
                    sv.ajustar_stock(conn, v, id_t, -1, rng.choice(["Merma por maduración",
                                                                    "Producto vencido o deteriorado"]),
                                     "Detectado en control de calidad", uid["gerente"], f"{dia.isoformat()} 20:30:00")
            # cierre de caja con arqueo
            res_t = sv.resumen_turno(conn, id_turno)
            dif, just = 0.0, ""
            u = rng.random()
            if u < 0.05:
                dif, just = -float(rng.choice([1, 2, 5, 10, 20])), "Faltante: error al dar vuelto"
            elif u < 0.08:
                dif, just = float(rng.choice([0.5, 1, 2, 10])), "Sobrante: cliente no esperó su vuelto"
            contado = max(0.0, res_t["efectivo_teorico"] + dif)
            sv.cerrar_turno(conn, id_turno, sv.desglosar_efectivo(contado), just, f"{dia.isoformat()} 21:05:00")
        if verbose and dia.day == 1:
            print(f"  {dia.isoformat()}  tickets acumulados: {total_tickets:,}")
        dia += timedelta(days=1)

    if verbose:
        print(f"Base de datos creada: {total_tickets:,} tickets en {ruta}")
    return conn


if __name__ == "__main__":
    crear_base_demo(forzar=True)
