# Quesos De Altura

genera una pagina web interactiva para mi empresa con toda esta información, y usa las imágenes de estos documentos y también agrega el logo de la empresa e imágenes relacionadas con ente rubro, has que el cliente se sienta traído

This project was built with [Lovable](https://lovable.dev).

**Live app**: https://quesos-de-altura.lovable.app

## Build with Lovable

Continue developing this project in the [Lovable editor](https://lovable.dev/projects/0dcea5f4-642f-45f6-b5d8-b283a3a3d796).

- **Ship faster**: describe what you want to build and Lovable handles the code.
- **Stay in sync**: every change made in Lovable is committed straight to this repository.
- **Full ownership**: this code is yours. Push to `main` on GitHub and your changes sync back into Lovable, ready for your next prompt.

## Conexión con el sistema de ventas (Python)

El formulario «Pedir una caja de cata» envía el pedido al sistema de la empresa (`servidor_web.py` del proyecto
`quesos_altura`), que lo guarda en la misma base de datos del punto de venta; el personal lo confirma y se emite la
boleta o factura, que el cliente descarga en **Mi cuenta** (portal `/portal/` del servidor). Si el servidor no
responde, el formulario ofrece WhatsApp como antes.

* Dirección del servidor: variable `VITE_QUESOS_API` al compilar (por defecto `http://127.0.0.1:8765`).
* Para que funcione desde internet, el servidor debe estar publicado con una dirección https y esa dirección debe
  figurar en `VITE_QUESOS_API` y en `config.WEB["origenes"]` del proyecto Python.
* Ejercicio práctico: Quesos de Altura S.A.C. es un proyecto empresarial en fase de desarrollo.

## Sistema de ventas y portal del personal (carpeta `sistema-python/`)

El código del sistema Python está en [`sistema-python/`](sistema-python/README.md): punto de venta, caja y arqueo,
inventario y producción, comprobantes en PDF con logo, **bitácora de actividades por usuario**, **reportes en PDF y
Excel** (cierre de turno, desempeño por cajero, ventas, cierre mensual, inventario y bitácora), **envío por correo con
adjuntos y copia a memoria USB**, y el **portal web del personal** con las mismas funciones del panel (cajero = lo suyo,
encargado = su local, gerencia = todo). No incluye `data/` (base de datos, clave del gerente ni cuenta de correo):
al ejecutarlo por primera vez se crea una base de demostración.

```bash
cd sistema-python
pip install -r requirements.txt
python main.py            # sistema de escritorio
python servidor_web.py    # API y portal en http://127.0.0.1:8765/portal/
```

## Development

Prefer working locally? You need Node.js and npm — [install with nvm](https://github.com/nvm-sh/nvm#installing-and-updating).

```sh
git clone <this-repository-url>
cd <repository-name>
npm i
npm run dev
```
