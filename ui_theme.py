"""
Sistema de Diseño Global para LIKIO STORE (Flet 0.23.2 / Flutter Web).
Provee tokens de color, estilos de inputs/tablas/pestañas y constructores
reutilizables para mantener coherencia visual absoluta en las 6 vistas.
"""

import flet as ft


# ---------------------------------------------------------------------
# 1. PALETA DE COLORES GLOBAL
# ---------------------------------------------------------------------
SIDEBAR_BG = "#0F172A"
SIDEBAR_ACTIVE = "#2563EB"
SIDEBAR_INACTIVE = "#94A3B8"
SIDEBAR_HOVER = "#1E293B"
SIDEBAR_LOGOUT = "#F87171"

CANVAS_BG = "#F1F5F9"
CARD_BG = "#FFFFFF"
CARD_BORDER = "#E2E8F0"
INPUT_BORDER = "#CBD5E1"
TABLE_HEADER_BG = "#F8FAFC"
TABLE_ROW_DIVIDER = "#F1F5F9"

TEXT_PRIMARY = "#0F172A"
TEXT_SECONDARY = "#475569"
TEXT_MUTED = "#64748B"

PRIMARY = "#2563EB"
PRIMARY_DARK = "#1D4ED8"
SUCCESS = "#10B981"
SUCCESS_DARK = "#059669"
WARNING = "#F59E0B"
ORANGE = "#F97316"
DANGER = "#EF4444"
DANGER_DARK = "#DC2626"
DARK = "#1E293B"
TEAL = "#0D9488"
SKY_ACCENT = "#38BDF8"

# Mapa pastel KPI: clave -> (fondo, borde, texto)
KPI_PASTEL = {
    "efectivo": ("#F0FDF4", "#86EFAC", "#047857"),
    "cobranzas": ("#F0FDFA", "#5EEAD4", "#0F766E"),
    "yape": ("#FAF5FF", "#D8B4FE", "#7E22CE"),
    "transferencia": ("#F0F9FF", "#7DD3FC", "#0369A1"),
    "tarjeta": ("#FFFBEB", "#FCD34D", "#B45309"),
    "creditos": ("#EEF2FF", "#A5B4FC", "#3730A3"),
    "gastos": ("#FEF2F2", "#FCA5A5", "#B91C1C"),
    "total": ("#FFFFFF", "#CBD5E1", "#0F172A"),
    "dolares": ("#F0FDF4", "#86EFAC", "#047857"),
}

# Parámetros estándar para desempaquetar en TextField / Dropdown
INPUT_STYLE = {
    "border_radius": 8,
    "border_color": INPUT_BORDER,
    "focused_border_color": PRIMARY,
    "bgcolor": CARD_BG,
    "dense": True,
    "height": 42,
    "text_size": 13,
    "content_padding": ft.padding.symmetric(horizontal=12, vertical=10),
}


def card_shadow() -> ft.BoxShadow:
    return ft.BoxShadow(
        spread_radius=0,
        blur_radius=12,
        color=ft.colors.with_opacity(0.04, "#0F172A"),
        offset=ft.Offset(0, 4),
    )


# ---------------------------------------------------------------------
# 2. CONSTRUCTORES REUTILIZABLES
# ---------------------------------------------------------------------
def card_container(
    content,
    padding=18,
    bgcolor=CARD_BG,
    border_color=CARD_BORDER,
    radius=12,
    **kwargs,
) -> ft.Container:
    """Contenedor tarjeta estándar con borde fino y sombra sutil."""
    return ft.Container(
        content=content,
        padding=padding,
        bgcolor=bgcolor,
        border=ft.border.all(1, border_color),
        border_radius=radius,
        shadow=card_shadow(),
        **kwargs,
    )


def status_pill(
    texto: str,
    bg: str,
    fg: str,
    icon=None,
    border_color=None,
    size: int = 11,
) -> ft.Container:
    """Pastilla compacta para badges de estado o información."""
    controls = []
    if icon is not None:
        controls.append(ft.Icon(icon, size=size + 2, color=fg))
    controls.append(
        ft.Text(
            texto,
            size=size,
            weight=ft.FontWeight.BOLD,
            color=fg,
            no_wrap=True,
        )
    )
    return ft.Container(
        content=ft.Row(controls, spacing=5, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        bgcolor=bg,
        border=ft.border.all(1, border_color) if border_color else None,
        border_radius=20,
        padding=ft.padding.symmetric(horizontal=10, vertical=4),
    )


def kpi_card(
    titulo: str,
    valor_control: ft.Control,
    subtitulo_control: ft.Control = None,
    bg: str = CARD_BG,
    border_color: str = CARD_BORDER,
    icon=None,
    icon_color=None,
    padding=14,
    **kwargs,
) -> ft.Container:
    """Tarjeta KPI estilizada compatible con ResponsiveRow (col=...) o ancho fijo."""
    header_controls = [
        ft.Text(
            titulo,
            size=12,
            weight=ft.FontWeight.W_600,
            color=TEXT_SECONDARY,
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
            expand=True,
        )
    ]
    if icon is not None:
        header_controls.append(ft.Icon(icon, size=18, color=icon_color or TEXT_MUTED))

    body = [
        ft.Row(
            header_controls,
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        valor_control,
    ]
    if subtitulo_control is not None:
        body.append(subtitulo_control)

    return ft.Container(
        content=ft.Column(body, spacing=6, tight=True),
        padding=padding,
        bgcolor=bg,
        border=ft.border.all(1, border_color),
        border_radius=12,
        shadow=card_shadow(),
        **kwargs,
    )


def style_input(ctrl, keep_height: bool = False):
    """Aplica estilo visual homogéneo a un TextField o Dropdown existente."""
    ctrl.border_radius = 8
    ctrl.border_color = INPUT_BORDER
    ctrl.focused_border_color = PRIMARY
    if getattr(ctrl, "bgcolor", None) is None:
        ctrl.bgcolor = CARD_BG
    ctrl.dense = True
    ctrl.text_size = 13
    ctrl.content_padding = ft.padding.symmetric(horizontal=12, vertical=10)
    if not keep_height and not getattr(ctrl, "multiline", False):
        ctrl.height = 42
    return ctrl


def style_table(dt: ft.DataTable, min_row_height: int = 42, max_row_height: int = 56) -> ft.DataTable:
    """Aplica estilo limpio de tabla moderna sin bordes pesados (compatible Flet 0.23.2)."""
    dt.heading_row_color = TABLE_HEADER_BG
    dt.heading_row_height = 40
    dt.data_row_min_height = min_row_height
    if dt.data_row_max_height is not None and dt.data_row_max_height < min_row_height:
        dt.data_row_max_height = max(max_row_height, min_row_height + 12)
    elif dt.data_row_max_height is None:
        dt.data_row_max_height = max_row_height
    dt.divider_thickness = 0.8
    dt.horizontal_lines = ft.border.BorderSide(1, TABLE_ROW_DIVIDER)
    dt.vertical_lines = None
    dt.border = None
    dt.border_radius = 8
    dt.heading_text_style = ft.TextStyle(
        size=12,
        weight=ft.FontWeight.W_600,
        color=TEXT_SECONDARY,
    )
    dt.data_text_style = ft.TextStyle(
        size=12,
        color=TEXT_PRIMARY,
    )
    return dt


def style_tabs(tabs_ctrl: ft.Tabs) -> ft.Tabs:
    """Aplica estilo limpio con línea indicadora azul #2563EB a ft.Tabs."""
    tabs_ctrl.animation_duration = 200
    tabs_ctrl.indicator_color = PRIMARY
    tabs_ctrl.label_color = PRIMARY
    tabs_ctrl.unselected_label_color = TEXT_MUTED
    tabs_ctrl.divider_color = CARD_BORDER
    tabs_ctrl.indicator_thickness = 2.5
    return tabs_ctrl


def table_scroll_container(dt: ft.DataTable, height: int = None, border: bool = True) -> ft.Container:
    """
    Envuelve cualquier DataTable ancha con scroll horizontal seguro para iPad y laptops 1366px.
    Si height se especifica, habilita también scroll vertical limpio.
    """
    fila_h = ft.Row([dt], scroll=ft.ScrollMode.AUTO, vertical_alignment=ft.CrossAxisAlignment.START)
    inner = ft.Column([fila_h], scroll=ft.ScrollMode.AUTO, expand=True) if height else fila_h
    return ft.Container(
        content=inner,
        height=height,
        width=float("inf"),
        bgcolor=CARD_BG,
        border=ft.border.all(1, CARD_BORDER) if border else None,
        border_radius=10 if border else 0,
        clip_behavior=ft.ClipBehavior.HARD_EDGE if border else None,
    )


def section_header(texto: str, icon=None, icon_color=PRIMARY, trailing=None, size: int = 15) -> ft.Row:
    """Encabezado de sección o tarjeta con ícono opcional y acciones a la derecha."""
    left = []
    if icon is not None:
        left.append(ft.Icon(icon, size=20, color=icon_color))
    left.append(
        ft.Text(
            texto,
            size=size,
            weight=ft.FontWeight.W_700,
            color=TEXT_PRIMARY,
        )
    )
    controls = [ft.Row(left, spacing=8, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)]
    if trailing is not None:
        controls.append(trailing)
    return ft.Row(
        controls,
        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )


# ---------------------------------------------------------------------
# 3. BOTONES ESTANDARIZADOS (SIN ELEVACIÓN, BORDE REDONDEADO 8px)
# ---------------------------------------------------------------------
def _flat_style(bgcolor, color, radius=8, side=None, padding=None) -> ft.ButtonStyle:
    return ft.ButtonStyle(
        bgcolor=bgcolor,
        color=color,
        elevation=0,
        side=side,
        padding=padding or ft.padding.symmetric(horizontal=14, vertical=10),
        shape=ft.RoundedRectangleBorder(radius=radius),
    )


def primary_btn(text, icon=None, on_click=None, height=42, radius=8, **kwargs) -> ft.ElevatedButton:
    return ft.ElevatedButton(
        text,
        icon=icon,
        on_click=on_click,
        height=height,
        style=_flat_style(PRIMARY, ft.colors.WHITE, radius=radius),
        **kwargs,
    )


def success_btn(text, icon=None, on_click=None, height=42, radius=8, bgcolor=SUCCESS, **kwargs) -> ft.ElevatedButton:
    return ft.ElevatedButton(
        text,
        icon=icon,
        on_click=on_click,
        height=height,
        style=_flat_style(bgcolor, ft.colors.WHITE, radius=radius),
        **kwargs,
    )


def warning_btn(text, icon=None, on_click=None, height=42, radius=8, bgcolor=WARNING, **kwargs) -> ft.ElevatedButton:
    return ft.ElevatedButton(
        text,
        icon=icon,
        on_click=on_click,
        height=height,
        style=_flat_style(bgcolor, ft.colors.WHITE, radius=radius),
        **kwargs,
    )


def dark_btn(text, icon=None, on_click=None, height=42, radius=8, **kwargs) -> ft.ElevatedButton:
    return ft.ElevatedButton(
        text,
        icon=icon,
        on_click=on_click,
        height=height,
        style=_flat_style(DARK, ft.colors.WHITE, radius=radius),
        **kwargs,
    )


def outline_btn(
    text,
    icon=None,
    on_click=None,
    height=42,
    radius=8,
    color=DARK,
    border_color=INPUT_BORDER,
    bgcolor=CARD_BG,
    **kwargs,
) -> ft.OutlinedButton:
    return ft.OutlinedButton(
        text,
        icon=icon,
        on_click=on_click,
        height=height,
        style=_flat_style(
            bgcolor,
            color,
            radius=radius,
            side=ft.BorderSide(1, border_color),
        ),
        **kwargs,
    )
