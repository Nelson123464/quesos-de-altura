"""
main.py — Punto de entrada del Sistema Integral de Ventas de Quesos de Altura S.A.C.

    python main.py            → abre la aplicación (crea la base de datos de demostración si no existe)
    python main.py --reset    → recrea la base de datos de demostración y abre la aplicación

Curso: Informática Empresarial (ECO303) — Semana 15 · FIE – UNA Puno · Dr. Fortunato Escobar Mamani
"""
from __future__ import annotations

import argparse

import config


def main() -> None:
    parser = argparse.ArgumentParser(description="Quesos de Altura S.A.C. — Sistema Integral de Ventas")
    parser.add_argument("--reset", action="store_true", help="recrear la base de datos de demostración")
    args = parser.parse_args()
    config.asegurar_carpetas()

    import semilla
    if args.reset and config.DATABASE_URL:
        print("La base está en la nube: no se reinicia con datos de demostración.")
    elif args.reset or not config.base_existe():
        print("Creando base de datos de demostración (unos segundos)...")
        semilla.crear_base_demo(forzar=True, verbose=False).close()

    from ui.app import AppQuesosAltura, crear_ventana
    root = crear_ventana()
    AppQuesosAltura(root)
    root.mainloop()


if __name__ == "__main__":
    main()
