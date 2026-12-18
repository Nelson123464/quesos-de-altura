"""
ui/tema.py — Identidad visual de Quesos de Altura S.A.C. en el panel de escritorio.

Los colores salen del logo de la empresa (assets/logo.png): la corteza del queso madurado, el dorado de la pasta,
la crema de la etiqueta, el verde del pasto del altiplano y el azul del lago Titicaca. Se registra un tema propio
de ttkbootstrap («quesos») para que TODOS los botones, pestañas, tablas y campos usen la paleta de la marca.
"""
from __future__ import annotations

import tkinter as tk

import config

# ---- Paleta de la marca ----------------------------------------------------------------------
CAFE_OSCURO = "#2E2117"      # barra lateral (corteza tostada)
CAFE = "#4A3527"             # franja de identificación, ítem del menú al pasar el mouse
CORTEZA = "#7A4A22"          # acciones principales (botón primario)
CARAMELO = "#9C6A2F"
DORADO = "#C9A24A"           # ítem activo del menú, filetes
DORADO_CLARO = "#E9D8B2"
CREMA = "#FAF6EC"            # fondos suaves, filas alternas
PAPEL = "#FFFDF8"            # fondo general
TINTA = "#2B2118"            # texto
GRIS_PIEDRA = "#7A6F62"      # texto secundario
PASTO = "#4E7D3A"            # notas de resultado
LAGO = "#2E6E95"             # notas informativas
QUESO = "#D9A21B"
# ---- Botones: todos en la gama de la marca (corteza, café, oliva del altiplano, caramelo, ocre, terracota)
BTN_PRIMARIO = CORTEZA       # acción principal de cada pantalla
BTN_SECUNDARIO = "#5C4636"   # acciones de apoyo (filtrar, transferir, activar…)
BTN_EXITO = "#5A7330"        # crear, registrar, exportar (verde oliva del pasto del logo)
BTN_INFO = CARAMELO          # importar, abrir, copiar
BTN_AVISO = "#A8741A"        # ajustar, regenerar (ocre de la pasta madura; contraste suficiente con texto blanco)
TERRACOTA = "#B3402A"        # acciones destructivas (anular, rechazar, cerrar caja)

LOGO = config.BASE_DIR / "assets" / "logo.png"
FAVICON = config.BASE_DIR / "assets" / "favicon.png"

TEMA = {
    "type": "light",
    "colors": {
        "primary": BTN_PRIMARIO, "secondary": BTN_SECUNDARIO, "success": BTN_EXITO, "info": BTN_INFO,
        "warning": BTN_AVISO, "danger": TERRACOTA, "light": DORADO_CLARO, "dark": CAFE_OSCURO, "bg": PAPEL, "fg": TINTA,
        "selectbg": CARAMELO, "selectfg": "#ffffff", "border": "#DCCFB6", "inputfg": TINTA,
        "inputbg": "#ffffff", "active": "#F1E7D3",
    },
}


def registrar_tema(estilo) -> bool:
    """Registra el tema «quesos» en ttkbootstrap (una sola vez) y lo activa."""
    try:
        from ttkbootstrap.style import ThemeDefinition
        if "quesos" not in estilo.theme_names():
            estilo.register_theme(ThemeDefinition("quesos", TEMA["colors"], TEMA["type"]))
        estilo.theme_use("quesos")
        _fuentes(estilo)
        return True
    except Exception:  # noqa: BLE001 — si la versión de ttkbootstrap no lo permite, queda el tema por defecto
        return False


FUENTE = "Segoe UI"          # una sola familia en todo el panel (antes se mezclaban Segoe UI y Arial)


def _fuentes(estilo) -> None:
    """Fuente base del panel: Segoe UI 10 en tablas, campos y botones; filas de tabla con alto suficiente."""
    import tkinter.font as tkfont
    for nombre in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
        try:
            tkfont.nametofont(nombre).configure(family=FUENTE, size=10)
        except tk.TclError:
            pass
    try:
        estilo.configure("Treeview", rowheight=24, font=(FUENTE, 10))
        estilo.configure("Treeview.Heading", font=(FUENTE, 10, "bold"))
        estilo.configure("TNotebook.Tab", font=(FUENTE, 10), padding=(10, 4))
        estilo.configure("TButton", font=(FUENTE, 10, "bold"))       # botones visibles: texto en negrita
    except tk.TclError:
        pass


_cache: dict = {}


def imagen_logo(lado: int):
    """PhotoImage del logo a lado×lado píxeles (se guarda en caché para que Tk no la libere)."""
    if lado in _cache:
        return _cache[lado]
    try:
        from PIL import Image, ImageTk
        im = Image.open(LOGO).convert("RGBA")
        im.thumbnail((lado, lado), Image.LANCZOS)
        _cache[lado] = ImageTk.PhotoImage(im)
    except Exception:  # noqa: BLE001
        _cache[lado] = None
    return _cache[lado]


def icono_ventana(root: tk.Misc) -> None:
    """Pone el logo de la empresa como ícono de la ventana y de la barra de tareas."""
    try:
        from PIL import Image, ImageTk
        im = Image.open(FAVICON if FAVICON.exists() else LOGO)
        im.thumbnail((64, 64))
        _cache["icono"] = ImageTk.PhotoImage(im)
        root.iconphoto(True, _cache["icono"])
    except Exception:  # noqa: BLE001
        pass
