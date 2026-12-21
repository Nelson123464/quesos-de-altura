# Sistema Integral de Ventas — Quesos de Altura S.A.C.

**Informática Empresarial (ECO303) · Semana 15 · FIE – UNA Puno · Dr. Fortunato Escobar Mamani**

Adaptación del caso guía *Altasita S.A.C.* (`PYTHON EMPRESA/`) a la empresa del proyecto (`PROYECTO DE IE/`):
ERP/POS de escritorio con automatización de hojas de cálculo y conexión con archivos externos (Excel, CSV y DTA)
para una quesería artesanal del altiplano. Los datos del negocio siguen el proyecto empresarial
(*Quesos_de_Altura*, Tablas 1 a 11) y el modelo financiero.

Quesos de Altura S.A.C. · RUC 20601847352 · Altiplano de Puno, a 3,800 m s. n. m.

## El negocio en el sistema

| Elemento | Cómo se modela (fuente) |
|---|---|
| Productos | Queso Paria (prensado, 4–8 meses), Paria Gourmet (blando, 1–2 meses) — **línea base**; Queso Azul de Altura (2–3 meses) — **línea azul** (Tablas 5 y 9) |
| Presentaciones (SKU) | Cuña/porción al vacío de 250 g (Paria y Gourmet: S/ 16.88), cuñas de 150 g y 250 g del azul (S/ 12.75 y S/ 21.25) y pieza de 1 kg para mayorista, restaurantes y exportación — 7 SKU (Tabla 7) |
| Precios por kg | Mayorista S/ 47.25 y S/ 65.00 · venta directa S/ 67.50 y S/ 85.00 (Tabla 6) |
| Costos | Costo estándar S/ 30.875 y S/ 38.375 por kg; 12.5 L de leche por kg; ~6,750 L de suero al mes devueltos a ganaderos (hoja 6.Costos, 3.4.4) |
| Insumos | Leche, cuajo y cultivos, sal, esporas de *P. roqueforti*, bolsas al vacío, etiquetas y gas (Tabla 8) |
| Locales | `PUN` planta y tienda de planta (recibe insumos, produce, vende y despacha B2B) · `FER` ferias y degustaciones (fines de semana, Candelaria, Fiestas Patrias, Semana de Puno) |
| Clientes | Segmentos de la Tabla 4: retail moderno premium, restaurantes de autor, tiendas de especialidad, mercados internacionales (lotes ≤ 30 kg) y consumidores finales |
| Personal | Tabla 11: gerente-administrador, maestra quesera, responsable comercial y de exportación, operario de planta (caja), cajera de ferias, contabilidad externa |
| Periodo simulado | 2 de enero – 28 de noviembre de 2026 (~S/ 36,400 y ~614 kg al mes frente al plan de S/ 35,000 y 600 kg) |

## Cómo se usa

**Requisitos en cada computadora:** Windows 10/11 con **Python 3.10 o superior** (probado en 3.12 y 3.14), instalado
desde [python.org](https://www.python.org/downloads/) con la casilla **«Add python.exe to PATH»** marcada, e internet
la primera vez (para instalar las librerías). No sirve en celulares ni tabletas: el panel es un programa de escritorio.

1. Descomprima el ZIP completo (no lo abra desde dentro del ZIP).
2. Doble clic en **`INICIAR_PANEL.bat`**. La primera vez instala las librerías (unos minutos) y crea la base de
   demostración. El gerente entra con su **clave original**: el paquete trae `credencial_gerente.json`, que guarda
   solo la huella cifrada de esa clave (nunca la clave en texto).
3. Si falta Python, el mismo archivo indica qué instalar.

También puede hacerse a mano:

```bash
pip install -r requirements.txt
python database.py --reset              # crea data/quesos_altura.db (ene–nov 2026, semilla 2026)
python -m unittest discover -s tests -v # 88 pruebas
python main.py                          # abre el sistema (inicio de sesión por rol)
python panel_control.py                 # panel técnico del gerente (base de datos, pruebas, lotes)
```

En Linux puede necesitar el paquete del sistema `python3-tk`.

### Gestión del gerente (dentro del sistema)

Al ingresar, el gerente llega a **Gestión del gerente**: avance del mes frente al plan (ventas, kg, margen, flujo neto,
alertas, SUNAT) y todos sus procesos con un clic, sin comandos ni otros programas:

| Grupo | Procesos |
|---|---|
| Abastecimiento y planta | Registrar compra de insumos (formulario), registrar producción, despachar a ferias, reponer alertas de stock (compra y produce lo sugerido) |
| Ventas y caja | Punto de venta, caja y arqueo, buscar o anular venta (nota de crédito), reenviar comprobantes a SUNAT |
| Control y reportes | Reportes de gestión (PDF/Excel), desempeño por cajero, bitácora de actividades, cierre mensual de caja (tabla + PDF + Excel), correo de envío, calidad de datos, reporte gerencial del mes, libro maestro y panel Stata |
| Personal y clientes | Personal y códigos de acceso, clientes, inventario y kardex, dashboard |

### Punto de venta: clientes con autocompletado

* En **Buscar cliente** basta escribir 2 o más caracteres del DNI, RUC o nombre: aparecen los clientes guardados.
* Al elegir uno se **preseleccionan** sus datos (documento, nombre, celular, ciudad, canal), el comprobante
  (factura si tiene RUC) y el **precio mayorista** si su canal es mayorista. Muestra sus compras y la última.
* **Repetir pedido** carga su último pedido en el carrito (con el stock del local), y todo sigue siendo editable.
* Lo que se corrija (nombre, celular, ciudad, canal) se **guarda en la ficha** al cobrar; un cliente nuevo queda
  registrado y la próxima vez ya aparece en las sugerencias. La ficha también se edita en el módulo **Clientes**.
* Si la caja está cerrada, se abre desde el mismo punto de venta («Abrir caja ahora»).

### Control: quién hizo qué, reportes y entrega de documentos

* **Bitácora de actividades** (menú del gerente y administrador): cada inicio y cierre de sesión, intento fallido,
  venta, anulación, apertura/egreso/cierre de caja, compra, producción, cambio de personal, reporte, envío por correo,
  impresión y copia a USB queda a nombre de quien lo hizo, con fecha, local y origen (escritorio o portal web).
  Los registros **no se pueden modificar ni borrar**. Se filtra por fechas, persona, módulo y texto, y se exporta.
* **Cajero identificado en todas partes**: el POS muestra quién cobra y quién abrió la caja; Caja muestra al cajero
  responsable; Comprobantes y «Buscar venta» tienen la columna *Cobró (cajero)* y el turno; el PDF del comprobante
  indica Vendedor, Cajero y turno de caja. El cajero solo ve sus propios turnos, comprobantes y reportes.
* **Varias cajas por local** (Planta: Caja 1 · Tienda de planta y Caja 2 · Despacho y mayoristas; Ferias: Caja 1 y
  Caja 2 · Salón de cata; se cambian en `config.CAJAS`). En *Caja / Arqueo* las cajas aparecen como **botones**: se
  elige una y se abre **a nombre de un cajero responsable**. El gerente o el encargado pueden abrírsela a otra persona;
  el cajero solo se abre la suya. Queda registrado **quién la abrió, quién registró cada egreso y quién la cerró**.
  Cada venta entra a la caja de quien cobra: un cajero sin caja a su nombre no puede cobrar. Pestañas: caja
  seleccionada, arqueo y cierre, historial de turnos y **movimientos de caja**.
* **Reporte de movimientos de caja** (PDF y Excel): aperturas (a nombre de quién y quién la abrió), egresos,
  devoluciones y cierres con su resultado (cuadra, faltante o sobrante), cada uno con la persona que lo registró.
* **Al cerrar el turno** se genera el **reporte de cierre de caja** (PDF con firmas + Excel): ventas por medio de
  pago, egresos, arqueo por denominación, diferencia con su justificación y todos los comprobantes del turno.
  El historial de turnos permite reabrir el reporte de cualquier turno (doble clic).
* **Reportes de gestión** (`reportes.py`, PDF vectorial con logo, encabezado, número de página y quién lo generó,
  más Excel con filtros): cierre de turno, desempeño por cajero (ventas, ticket, anulaciones, descuentos,
  faltantes y sobrantes), registro de ventas, cierre mensual, inventario valorizado y bitácora.
* **Entregar documentos** (`envios.py`): cada reporte y cada comprobante tiene *Abrir, Imprimir, Enviar por correo
  (con el PDF/Excel ADJUNTO), Copiar a USB* (detecta las memorias conectadas, copia a `USB\QuesosDeAltura\fecha\`
  y verifica cada archivo) y *Abrir carpeta*. El comprobante ya **no es un archivo de texto**: es el PDF con logo.
* **Correo de envío**: el gerente configura una sola vez la cuenta (Gestión → «Correo de envío»; en Gmail use una
  *contraseña de aplicación*). La contraseña se guarda **cifrada** (DPAPI de Windows) en `data/correo.json`.
  Sin cuenta configurada, el sistema abre un borrador con los adjuntos en Outlook/Correo, listo para «Enviar».

## Página web, portal y pedidos en línea

La página de la empresa (repositorio GitHub `Nelson123464/quesos-de-altura`, publicada con Lovable) se conecta con
este sistema mediante **`servidor_web.py`** (solo biblioteca estándar de Python):

```bash
python servidor_web.py           # http://127.0.0.1:8765/portal/  (o doble clic en INICIAR_SERVIDOR_WEB.bat)
python servidor_web.py --red     # también desde otros equipos de la misma red
```

| Pieza | Qué hace |
|---|---|
| Pedido desde la página | El formulario «Pedir una caja de cata» envía DNI/RUC, datos y quesos al servidor: queda como pedido **PENDIENTE** (`pedido_web`) y el cliente se registra o actualiza en la misma ficha del POS. Si el servidor no responde, ofrece WhatsApp. |
| Portal `/portal/` («Mi cuenta») | **Clientes**: crean su cuenta con DNI/RUC, ven el catálogo con precio y disponibilidad reales, arman pedidos, siguen su estado, cancelan los pendientes y descargan su boleta/factura en PDF. **Personal**: entra con el **mismo usuario y clave/código** del sistema de escritorio; ve indicadores del mes, alertas de stock y confirma o rechaza pedidos (gerente, encargado y cajero; la cuenta de prueba solo mira). |
| Módulo «Pedidos web» (escritorio) | Lista los pedidos, muestra el detalle y los confirma con un clic: se registra la venta en la planta (stock, kardex, caja, comprobante, comisión; precio mayorista si el cliente es mayorista) y se abre el panel del comprobante. También inicia el servidor y abre el portal. |
| Comprobantes con logo | `comprobante_pdf.py`: boleta, factura y nota de crédito en A4 con el logo, recuadro de RUC y serie, importe en letras y código de verificación; al pie, la nota **«EJERCICIO PRÁCTICO … proyecto empresarial en fase de desarrollo … sin validez tributaria»**. Se ven en el panel del comprobante, se imprimen y se descargan desde el portal. |

Seguridad básica: contraseñas con SHA-256 y sal, sesiones con token que vence a las 8 horas, máximo 5 intentos
fallidos por IP cada 10 minutos, CORS solo para los sitios de `config.WEB["origenes"]` y escucha solo en 127.0.0.1
salvo `--red`. **Importante:** la página publicada en Lovable es pública, pero el servidor corre en esta computadora:
los pedidos llegan solo si el navegador que usa la página puede alcanzar el servidor (la misma computadora, la red con
`--red`, o un servidor/túnel https publicado e indicado en `VITE_QUESOS_API` y en `config.WEB["origenes"]`).
### Portal del personal: las mismas funciones que el panel

Con usuario y clave/código del sistema, el personal tiene en el navegador: **Panel, Pedidos web, Ventas (con
cajero y turno), Caja (cajas del local como botones: abrir a nombre de un cajero, egresos, arqueo y cierre; historial; movimientos de caja con su reporte), Cajeros, Cierre mensual, Inventario, Bitácora,
Personal (activar, desactivar y código nuevo) y Reportes**. Cada documento tiene **Ver PDF, Descargar PDF/Excel,
Guardar en USB…** (Chrome y Edge dejan elegir la memoria USB como destino; en otros navegadores queda en Descargas)
y **Enviar por correo** con el archivo adjunto. Los comprobantes de la tabla también se pueden ver, guardar o enviar.

Alcance por cargo (lo aplica el servidor, no solo la pantalla): **cajero** = solo sus ventas y turnos;
**encargado** = su local; **gerente, administrador y contador** = toda la empresa. La bitácora y el desempeño
por cajero son de la gerencia. La cuenta de prueba consulta, pero no genera, descarga ni envía documentos.

## Usuarios, jerarquía y accesos (manual)

La pantalla de inicio no muestra claves ni códigos. Este manual solo publica la cuenta de prueba (solo lectura): la clave
real del gerente es personal, no figura en el manual ni en la guía de laboratorio y se entrega en privado.

| Usuario | Clave o código | Cargo | Qué puede hacer |
|---|---|---|---|
| gerente | clave personal del gerente (no se publica; se entrega en privado) | **Gerente-administrador (cuenta real)** | Todo: gestión, ventas, compras, producción, personal y códigos, reportes, automatización |
| gerente | gerente123 | Gerente — **cuenta de prueba** | Solo consulta: no registra, no modifica, no genera reportes (conexión en solo lectura) |
| encargado.planta | código de acceso | Maestra quesera (encargada de planta) | POS, caja, inventario y producción, clientes, comprobantes; autoriza descuentos > 30 % |
| comercial | código de acceso | Responsable comercial y de exportación | Igual que el encargado; atiende los pedidos B2B |
| cajero.planta | código de acceso | Operario de planta (caja de la tienda de planta) | POS, caja, clientes, comprobantes y sus comisiones |
| cajero.ferias | código de acceso | Cajera de ferias y degustaciones | Lo mismo, en el local de ferias |
| contador | código de acceso | Contabilidad externa | Dashboard, comprobantes, compras, reportes |

**Jerarquía: Gerente › Encargado › Cajero.** Encargados, cajeros y demás personal ingresan con su usuario y un
**código de acceso de 6 dígitos** que genera el sistema; el gerente los ve en **Personal y accesos**, donde crea
personal nuevo, genera códigos nuevos (el anterior deja de servir) y activa o desactiva trabajadores. Cada pantalla
muestra el nombre y el cargo de quien inició sesión.

## Automatización Excel (núcleo de la Semana 15)

```bash
python excel_automation.py plantilla                                     # libro de plantillas con validación
python excel_automation.py importar --archivo entrada/compras_diciembre.xlsx
python excel_automation.py lote                                          # procesa todo lo que está en entrada/
python excel_automation.py reporte --desde 2026-11-01 --hasta 2026-11-30 # reporte gerencial, tributario y de producción
python excel_automation.py exportar-dta --desde 2026-01-01               # panel para Stata
python excel_automation.py maestro                                       # libro maestro de la sesión
python panel_control.py --todo                                           # todo lo anterior (pide la clave del gerente)
```

## Analítica predictiva: Machine Learning y redes neuronales (Semana 16)

Menú **Analítica predictiva (ML)** (gerente, administrador y contador; la cuenta de prueba solo mira). Los modelos
**solo leen** la base (conexión en modo solo lectura) y se entrenan en un hilo aparte para que la ventana no se congele.

| Escenario | Pregunta de negocio | Modelos | Resultado con la base de demostración |
|---|---|---|---|
| Auditoría | ¿Qué registra cada módulo y sirve para entrenar? | — | Ventas, producción y clientes APTOS; pedidos web aún sin historia |
| 1. Kilos y leche | ¿Cuántos kg venderá cada local y canal, y cuánta leche acopiar? | Línea base (media 28 días), Ridge, bosque aleatorio, red neuronal 16-8 | Ridge 19 % mejor que la línea base; ferias 59 % mejor (aprende el calendario) |
| 2. Segmentos | ¿Qué tipos de cliente hay, sin decírselo al modelo? | k-means (k = 3) | 50 de 50 clientes en su segmento (índice de Rand 1.0) |
| 3. Recompra | ¿Quién comprará en los próximos 30 días? | Regla RFM, regresión logística, red neuronal | AUC 0.76; lista de campaña y ROI con supuestos editables |

```bash
python ml_quesos.py auditar | demanda | segmentos | recompra | todo   # «todo» genera reportes/QuesosAltura_ML_Semana16.xlsx
```

Botón **Informe PDF**: descarga `reportes/Analitica_predictiva_AAAAMMDD_HHMM.pdf` con resumen ejecutivo, auditoría,
los tres escenarios con gráficos y notas de interpretación, las variables de cada modelo y el **historial de
entrenamientos** (`reportes/ml/historial_ml.json`). El sistema está en desarrollo: las particiones se recalculan
solas con cada mes nuevo de datos, y para agregar una variable basta con sumarla a `VARIABLES_*`, describirla en
`DESCRIPCION_VARIABLES` y subir `VERSION_MODELO`; el historial muestra si mejoró.

Reglas: partición **temporal** (se entrena con ene–jul y se evalúa con ago–nov), variables solo con información
anterior, comparación obligatoria con una línea base y semilla fija 2026. Los pedidos de empresas son grandes y casi
al azar: ahí ningún modelo baja mucho el error, y el sistema lo dice. Diciembre no tiene historia (11 meses de datos).

## Base de datos en la nube (sin depender de una computadora encendida)

El sistema funciona con el archivo local SQLite (`data/quesos_altura.db`) o con **PostgreSQL en la nube**. Si existe
`data/base_nube.txt` (o la variable `QUESOS_DB_URL`) con una dirección `postgresql://…`, el panel y el portal usan esa
base: varias PCs comparten los mismos datos y el portal web puede publicarse en un servicio que está siempre
encendido. `python migrar_a_nube.py` copia la base actual y verifica la copia. Pasos completos, velocidad esperada y
seguridad en **[NUBE.md](NUBE.md)**.

## Estructura

| Archivo | Responsabilidad |
|---|---|
| `panel_control.py` | Panel técnico: base de datos, pruebas, lotes y archivos en una ventana (pide clave del gerente) |
| `config.py` | Datos de la empresa, plan de negocio, precios por canal, costo por kg, receta de producción, roles |
| `database.py` | 28 tablas (incluye `orden_produccion` y ficha comercial del cliente), triggers, transacciones, solo lectura |
| `services.py` | Venta atómica, producción con consumo de leche, compras, transferencias, kardex, caja, SUNAT simulada, comisiones, autocompletado de clientes, reposición, cierre mensual y calidad de datos |
| `excel_automation.py` | Plantillas, importación con rechazos e idempotencia, lote, reporte multi-hoja (+ hoja `Produccion`), DTA |
| `analytics.py` | KPIs (con kg vendidos), series, rotación, ranking, RFM, producción mensual |
| `semilla.py` | Datos de demostración reproducibles según el proyecto empresarial |
| `ui/` | Interfaz por rol: gestión del gerente, POS con autocompletado, inventario y producción, clientes, personal |
| `servidor_web.py` / `servicios_web.py` | API y portal web; cuentas de clientes, sesiones y pedidos web |
| `comprobante_pdf.py` | Boletas y facturas con logo (PNG y PDF), vendedor, cajero y turno, y nota de ejercicio práctico |
| `bitacora.py` | Bitácora de actividades por usuario (escritorio y web), inalterable |
| `reportes.py` | Reportes de gestión en PDF (reportlab) y Excel: turno, cajeros, ventas, cierre, inventario, bitácora |
| `envios.py` | Correo con adjuntos (SMTP, clave cifrada, borrador .eml de respaldo) y copia verificada a USB |
| `web/portal/` | Portal de clientes y personal (HTML, CSS y JavaScript sin dependencias; `gestion.js` = funciones del panel) |
| `motor_pg.py` / `migrar_a_nube.py` | PostgreSQL en la nube con la misma interfaz que SQLite; copia verificada de la base local a la nube |
| `ml_quesos.py` / `ml_excel.py` / `ml_pdf.py` | Machine Learning (Semana 16): auditoría, kilos y leche, segmentos k-means, recompra, historial, libro Excel con fórmulas e informe PDF |
| `ui/tema.py` | Identidad visual del panel: tema «quesos» con los colores del logo, logo en la cabecera y en el inicio de sesión |
| `tests/` | 88 pruebas automáticas (servidor web, comprobantes, bitácora, reportes, correo, USB, permisos del portal y ML); corren igual sobre SQLite y PostgreSQL |

Carpetas de trabajo: `entrada/`, `procesados/`, `errores/` (rechazos con motivo), `reportes/`, `comprobantes/`, `logs/`.

## Antes de usar con datos reales

* La clave real del gerente **no está en el código**: el sistema la lee de la variable de entorno `QA_CLAVE_GERENTE` o
  del archivo privado `data/clave_gerente.txt`. Si no existe ninguna al crear la base, usa la huella de
  `credencial_gerente.json` (la clave original sigue sirviendo); si tampoco está, genera una de 8 dígitos al azar y
  la guarda en ese archivo. No reparta ese archivo ni la carpeta `data/`; genere códigos nuevos para el personal.
* El paquete ZIP **no incluye `data/`**: al abrir el sistema por primera vez se crea la base de demostración con la
  clave original del gerente (tomada de la huella de `credencial_gerente.json`, que no se sube a GitHub). La cuenta de correo (`data/correo.json`) tampoco se reparte.
* El simulador SUNAT y el XML UBL **no tienen validez tributaria**: en producción se integra un PSE/OSE homologado.
