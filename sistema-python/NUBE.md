# Pasar el sistema a la nube (sin depender de una computadora encendida)

Hoy la base de datos es un archivo en la laptop (`data/quesos_altura.db`). Si la laptop se apaga, el portal web deja
de recibir pedidos y nadie más puede usar el panel. Con esta guía:

| Pieza | Dónde queda |
|---|---|
| **Base de datos** | PostgreSQL administrado en la nube, encendido las 24 horas y con copias de respaldo del proveedor |
| **Portal web** (`servidor_web.py`) | Un servicio web en la nube, con dirección https propia |
| **Panel de escritorio** | Cualquier PC de la empresa con internet: todas ven los mismos datos al mismo tiempo |

El código ya funciona con los dos motores: las 86 pruebas automáticas pasan en SQLite y en PostgreSQL, y la copia de la
base actual a PostgreSQL se verificó tabla por tabla (mismo total de ventas, stock y kardex).

> **Importante:** las cuentas en los servicios las crea el dueño de la empresa. La contraseña de la base de datos
> **nunca** se escribe en el código ni se sube a GitHub: va en `data/base_nube.txt` (la carpeta `data/` no se sube) o
> en la configuración privada del servicio web.

---

## 1. Crear la base de datos PostgreSQL

Sirve cualquier PostgreSQL administrado. Dos opciones con plan gratuito para empezar (revise sus condiciones
actuales: los planes gratuitos suelen pausar la base tras un tiempo sin uso o limitar el espacio):

- **Neon** (neon.tech): cree un proyecto y elija la región **AWS São Paulo (sa-east-1)**, la más cercana a Perú.
  En *Connection details* copie la dirección que empieza con `postgresql://` (incluye `sslmode=require`).
- **Supabase** (supabase.com): cree un proyecto en la región **South America (São Paulo)**. En
  *Connect → Session pooler* copie la dirección `postgresql://…` (la conexión directa del plan gratuito solo funciona
  con IPv6; el *session pooler* funciona en cualquier red) y reemplace `[YOUR-PASSWORD]` por la clave del proyecto.

Guarde esa dirección **solo** en un archivo nuevo de la laptop:

```
data/base_nube.txt        ← una sola línea: postgresql://usuario:clave@servidor:5432/base?sslmode=require
```

## 2. Copiar los datos actuales a la nube (una sola vez)

Cierre el panel y el portal (que nadie esté vendiendo) y ejecute en la carpeta del sistema:

```
pip install -r requirements.txt
python migrar_a_nube.py
```

El script crea las tablas, copia las 34 tablas conservando los números de venta y comprobante, y al final compara
local contra nube. Debe terminar con: **«Copia completa y verificada»**. La base local no se modifica.

Desde ese momento la laptop ya trabaja con la nube (porque existe `data/base_nube.txt`): la barra de estado del panel
dice **«BD: nube (PostgreSQL)»**. No vuelva a vender con la base local, o los datos se separarían.

## 3. Publicar el portal web

Ejemplo con **Render** (render.com), plan gratuito o básico:

1. *New → Web Service* y conecte el repositorio `quesos-de-altura` de GitHub.
2. **Root Directory:** `sistema-python`
3. **Build Command:** `pip install -r requirements-web.txt`
4. **Start Command:** `python servidor_web.py`
5. En *Environment* agregue (son privadas, no se ven en GitHub):

   | Variable | Valor |
   |---|---|
   | `QUESOS_DB_URL` | la misma dirección `postgresql://…` del paso 1 |
   | `TZ` | `America/Lima` |
   | `QUESOS_PROXY` | `1` (el servicio está detrás de un proxy: así el límite de intentos de inicio de sesión cuenta por visitante) |
   | `QUESOS_ORIGENES` | la dirección que le dé Render, por ejemplo `https://quesos-de-altura.onrender.com` |

6. Al terminar, el portal queda en `https://<su-servicio>.onrender.com/portal/`. Pruebe `…/api/salud`.

En el plan gratuito de Render el servicio «se duerme» tras unos minutos sin visitas y la primera visita tarda unos
segundos en despertarlo; un plan básico pagado lo mantiene siempre activo.

## 4. Las demás computadoras

En cada PC que use el panel: instale el sistema (`pip install -r requirements.txt`) y copie el mismo
`data/base_nube.txt`. Todas trabajarán sobre la misma base. Entregue ese archivo en persona o por USB, **no** por
correo ni chat: contiene la clave de la base.

## 5. Velocidad: qué esperar

Cada consulta viaja por internet. Medido en el sistema: abrir caja hace 13 consultas y registrar una venta, 29. Con
una base en São Paulo (unos 0.06–0.12 s por consulta desde Perú, según el internet del local) cobrar tarda alrededor de
**2 a 3 segundos** en lugar de ser instantáneo; buscar productos o clientes es 1 consulta. Si el internet del local es
inestable, conviene tener un plan de contingencia (datos móviles). Una mejora futura es que el panel hable con el
servidor web (una sola petición por venta) en lugar de consultar la base directamente.

## 6. Seguridad y respaldo

- Cambie la clave del gerente por una fuerte antes de publicar el portal (el portal queda accesible desde internet).
- Active las copias de respaldo del proveedor de la base (en planes pagados suelen incluir restauración a un punto
  en el tiempo). Una copia manual en cualquier momento: `pg_dump "<dirección>" > respaldo.sql`.
- Si la clave de la base se divulga, cámbiela en el proveedor y actualice `data/base_nube.txt` y la variable
  `QUESOS_DB_URL` del servicio web.

## Volver a trabajar sin nube

Borre o renombre `data/base_nube.txt`: el panel vuelve a usar el archivo local `data/quesos_altura.db` (que tendrá los
datos hasta el día de la migración).

## Para desarrolladores

- `motor_pg.py` da a PostgreSQL la misma interfaz que `sqlite3` (traduce `?`, `INSERT OR IGNORE`, `LIKE`,
  `date(?, '+1 day')`, `printf`, `GROUP_CONCAT`, `PRAGMA`…), por eso `services.py`, `reportes.py` y las vistas no cambian.
- Al escribir SQL nuevo: incluya en `GROUP BY` todas las columnas no agregadas de otras tablas, y use `ORDER BY`
  cuando el orden importe (PostgreSQL no garantiza el orden de las filas sin él).
- Pruebas sobre PostgreSQL: `QUESOS_PG_PRUEBAS=postgresql://…/base_de_prueba python -m unittest discover -s tests`
  (cada archivo `.db` de las pruebas se convierte en un esquema aparte de esa base; **nunca** use la base real).
