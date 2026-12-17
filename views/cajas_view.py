import flet as ft
import datetime
from database import obtener_cursor, obtener_caja_abierta
from pdf_generator import exportar_recibo_abono_pdf, exportar_cierre_turno_pdf
from time_service import ahora_local, fecha_local, hora_local
from ui_theme import (
    CANVAS_BG, CARD_BG, CARD_BORDER, DARK, ORANGE, PRIMARY, SUCCESS,
    TEXT_MUTED, TEXT_PRIMARY, TEXT_SECONDARY, KPI_PASTEL,
    card_container, kpi_card, section_header, status_pill,
    style_input, style_table, style_tabs,
)
from .pos_view import DataManager

class CajasView(ft.Container):
    def __init__(self, page: ft.Page, fn_solicitar_password=None, fn_al_cambiar_estado_caja=None, fn_volver_pos=None):
        super().__init__()
        self.page = page
        self.fn_solicitar_password = fn_solicitar_password
        self.fn_al_cambiar_estado_caja = fn_al_cambiar_estado_caja
        self.fn_volver_pos = fn_volver_pos
        self.caja_abierta_actual = None
        self.visible = False

        # Contenedor principal sobre lienzo limpio
        self.padding = ft.padding.symmetric(horizontal=24, vertical=20)
        self.bgcolor = CANVAS_BG
        self.border_radius = 0
        self.shadow = None
        self.border = None

        # Variables de estado nativas OOP (reemplazan manejos frágiles [None])
        self.monto_efectivo_ventas = 0.0
        self.monto_cobranzas_efectivo = 0.0
        self.monto_gastos_dia = 0.0
        self.garantias_recibidas_pen = 0.0
        self.garantias_recibidas_usd = 0.0
        self.garantias_devueltas_pen = 0.0
        self.garantias_devueltas_usd = 0.0
        self.datos_credito_seleccionado = None
        self.totales_cierre_actual = {
            "ventas_efectivo": 0.0,
            "ventas_yape": 0.0,
            "ventas_transferencia": 0.0,
            "ventas_tarjeta": 0.0,
            "ventas_dolares": 0.0,
            "abonos_efectivo": 0.0,
            "gastos": 0.0
        }

        self.construir_interfaz()
        self.construir_dialogos()

    def crear_tarjeta_caja(self, titulo, label_valor, color_borde):
        return kpi_card(
            titulo,
            label_valor,
            bg=CARD_BG,
            border_color=color_borde,
            padding=14,
            width=165,
        )

    def construir_interfaz(self):
        # --- TARJETAS RESUMEN DE CAJA ---
        self.lbl_caja_efectivo = ft.Text("S/ 0.00", size=20, weight=ft.FontWeight.BOLD, color=KPI_PASTEL["efectivo"][2])
        self.lbl_caja_cobranzas = ft.Text("S/ 0.00", size=20, weight=ft.FontWeight.BOLD, color=KPI_PASTEL["cobranzas"][2])
        self.lbl_caja_yape = ft.Text("S/ 0.00", size=20, weight=ft.FontWeight.BOLD, color=KPI_PASTEL["yape"][2])
        self.lbl_caja_transferencia = ft.Text("S/ 0.00", size=20, weight=ft.FontWeight.BOLD, color=KPI_PASTEL["transferencia"][2])
        self.lbl_caja_tarjeta = ft.Text("S/ 0.00", size=20, weight=ft.FontWeight.BOLD, color=KPI_PASTEL["tarjeta"][2])
        self.lbl_caja_credito = ft.Text("S/ 0.00", size=20, weight=ft.FontWeight.BOLD, color=KPI_PASTEL["creditos"][2])
        self.lbl_caja_gastos = ft.Text("S/ 0.00", size=20, weight=ft.FontWeight.BOLD, color=KPI_PASTEL["gastos"][2])
        self.lbl_caja_total = ft.Text("S/ 0.00", size=20, weight=ft.FontWeight.BOLD, color=KPI_PASTEL["total"][2])
        self.lbl_caja_dolares = ft.Text("$ 0.00", size=20, weight=ft.FontWeight.BOLD, color=KPI_PASTEL["dolares"][2])

        # --- TAB 1: CONTROL DE CAJA Y ARQUEO ---
        self.date_picker_cajas = ft.DatePicker(
            on_change=self.cambiar_fecha_calendario,
            cancel_text="Cancelar",
            confirm_text="Seleccionar",
            help_text="SELECCIONE UNA FECHA",
            field_hint_text="dd/mm/aaaa",
            field_label_text="Ingrese una fecha",
            error_format_text="Formato inválido",
            error_invalid_text="Fecha fuera de rango"
        )
        self.page.overlay.append(self.date_picker_cajas)

        self.input_fecha_caja = style_input(ft.TextField(
            label="Fecha",
            value=str(fecha_local()),
            read_only=True,
        ))
        self.btn_calendario = ft.IconButton(
            icon=ft.icons.CALENDAR_TODAY_OUTLINED,
            icon_color=TEXT_MUTED,
            icon_size=18,
            tooltip="Seleccionar fecha",
            on_click=lambda _: self.page.open(self.date_picker_cajas),
        )
        fecha_box_cajas = ft.Container(
            content=ft.Row(
                [
                    ft.Container(self.input_fecha_caja, expand=True),
                    self.btn_calendario,
                ],
                spacing=2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            col={"xs": 12, "sm": 6, "md": 3},
        )
        self.btn_buscar_caja = ft.ElevatedButton(
            "Consultar Día",
            icon=ft.icons.SEARCH,
            on_click=self.cargar_datos_cajas,
            bgcolor=PRIMARY,
            color=ft.colors.WHITE,
            col={"xs": 12, "sm": 6, "md": 3},
            height=42,
            style=ft.ButtonStyle(
                elevation=0,
                shape=ft.RoundedRectangleBorder(radius=8),
                padding=ft.padding.symmetric(horizontal=14, vertical=10),
            ),
        )
        self.btn_arqueo = ft.ElevatedButton(
            "Arqueo de Caja",
            icon=ft.icons.ACCOUNT_BALANCE,
            on_click=self.abrir_arqueo,
            bgcolor=SUCCESS,
            color=ft.colors.WHITE,
            col={"xs": 12, "sm": 6, "md": 3},
            height=42,
            style=ft.ButtonStyle(
                elevation=0,
                shape=ft.RoundedRectangleBorder(radius=8),
                padding=ft.padding.symmetric(horizontal=14, vertical=10),
            ),
        )
        self.btn_gasto_tab1 = ft.ElevatedButton(
            "+ Registrar Gasto / Egreso",
            on_click=lambda _: self.abrir_nuevo_gasto(),
            bgcolor=ORANGE,
            color=ft.colors.WHITE,
            col={"xs": 12, "sm": 6, "md": 3},
            height=42,
            style=ft.ButtonStyle(
                elevation=0,
                shape=ft.RoundedRectangleBorder(radius=8),
                padding=ft.padding.symmetric(horizontal=14, vertical=10),
            ),
        )

        self.tabla_cajas = style_table(ft.DataTable(
            columns=[
                ft.DataColumn(ft.Text("Ticket")),
                ft.DataColumn(ft.Text("Hora")),
                ft.DataColumn(ft.Text("Condición")),
                ft.DataColumn(ft.Text("M. Principal")),
                ft.DataColumn(ft.Text("Efectivo")),
                ft.DataColumn(ft.Text("Yape")),
                ft.DataColumn(ft.Text("Transferencia")),
                ft.DataColumn(ft.Text("Tarjeta")),
                ft.DataColumn(ft.Text("Total (S/)")),
                ft.DataColumn(ft.Text("Dólares ($)")),
            ],
            rows=[],
        ))

        kpi_col = {"xs": 10, "sm": 10, "md": 5, "lg": 4}
        grid_kpis = ft.ResponsiveRow(
            [
                kpi_card(
                    "Efectivo Ventas",
                    self.lbl_caja_efectivo,
                    bg=KPI_PASTEL["efectivo"][0],
                    border_color=KPI_PASTEL["efectivo"][1],
                    icon=ft.icons.POINT_OF_SALE,
                    icon_color=KPI_PASTEL["efectivo"][2],
                    col=kpi_col,
                ),
                kpi_card(
                    "Cobranzas Crédito",
                    self.lbl_caja_cobranzas,
                    bg=KPI_PASTEL["cobranzas"][0],
                    border_color=KPI_PASTEL["cobranzas"][1],
                    col=kpi_col,
                ),
                kpi_card(
                    "Yape",
                    self.lbl_caja_yape,
                    bg=KPI_PASTEL["yape"][0],
                    border_color=KPI_PASTEL["yape"][1],
                    col=kpi_col,
                ),
                kpi_card(
                    "Transferencia",
                    self.lbl_caja_transferencia,
                    bg=KPI_PASTEL["transferencia"][0],
                    border_color=KPI_PASTEL["transferencia"][1],
                    col=kpi_col,
                ),
                kpi_card(
                    "Tarjeta",
                    self.lbl_caja_tarjeta,
                    bg=KPI_PASTEL["tarjeta"][0],
                    border_color=KPI_PASTEL["tarjeta"][1],
                    col=kpi_col,
                ),
                kpi_card(
                    "Créditos Emitidos",
                    self.lbl_caja_credito,
                    bg=KPI_PASTEL["creditos"][0],
                    border_color=KPI_PASTEL["creditos"][1],
                    col=kpi_col,
                ),
                kpi_card(
                    "Gastos del Día",
                    self.lbl_caja_gastos,
                    bg=KPI_PASTEL["gastos"][0],
                    border_color=KPI_PASTEL["gastos"][1],
                    col=kpi_col,
                ),
                kpi_card(
                    "TOTAL VENTAS (S/)",
                    self.lbl_caja_total,
                    bg=KPI_PASTEL["total"][0],
                    border_color=KPI_PASTEL["total"][1],
                    col=kpi_col,
                ),
                kpi_card(
                    "DÓLARES",
                    self.lbl_caja_dolares,
                    bg=KPI_PASTEL["dolares"][0],
                    border_color=KPI_PASTEL["dolares"][1],
                    col=kpi_col,
                ),
            ],
            columns=20,
            spacing=12,
            run_spacing=12,
        )

        card_operaciones = card_container(
            ft.Column(
                [
                    section_header("Operaciones del Turno", size=16),
                    ft.Row([self.tabla_cajas], scroll=ft.ScrollMode.AUTO),
                ],
                spacing=12,
            ),
            padding=18,
        )

        self.tab_caja_diaria = ft.Container(
            content=ft.Column([
                ft.ResponsiveRow(
                    [fecha_box_cajas, self.btn_buscar_caja, self.btn_arqueo, self.btn_gasto_tab1],
                    spacing=12,
                    run_spacing=10,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                grid_kpis,
                card_operaciones,
            ], spacing=16),
            visible=True,
        )

        # --- TAB 2: CUENTAS POR COBRAR (CRÉDITOS) ---
        self.lbl_total_por_cobrar = ft.Text("S/ 0.00", size=20, weight=ft.FontWeight.BOLD, color=KPI_PASTEL["gastos"][2])
        self.card_total_por_cobrar = kpi_card(
            "Total Deuda por Cobrar",
            self.lbl_total_por_cobrar,
            bg=KPI_PASTEL["gastos"][0],
            border_color=KPI_PASTEL["gastos"][1],
            icon=ft.icons.ACCOUNT_BALANCE_WALLET,
            icon_color=KPI_PASTEL["gastos"][2],
            width=260,
        )

        self.input_buscar_credito = style_input(ft.TextField(
            label="Buscar Crédito",
            hint_text="Ticket o Cliente...",
            prefix_icon=ft.icons.SEARCH,
            on_change=lambda _: self.cargar_cuentas_cobrar(),
            col={"sm": 12, "md": 5},
        ))
        self.check_solo_pendientes = ft.Checkbox(
            label="Solo créditos pendientes con deuda",
            value=True,
            on_change=lambda _: self.cargar_cuentas_cobrar(),
            col={"sm": 12, "md": 4},
        )
        self.btn_recargar_creditos = ft.ElevatedButton(
            "Actualizar",
            icon=ft.icons.REFRESH,
            on_click=lambda _: self.cargar_cuentas_cobrar(),
            bgcolor=DARK,
            color=ft.colors.WHITE,
            col={"sm": 12, "md": 3},
            height=42,
            style=ft.ButtonStyle(
                elevation=0,
                shape=ft.RoundedRectangleBorder(radius=8),
                padding=ft.padding.symmetric(horizontal=14, vertical=10),
            ),
        )

        self.tabla_creditos = style_table(ft.DataTable(
            columns=[
                ft.DataColumn(ft.Text("Ticket")),
                ft.DataColumn(ft.Text("Fecha")),
                ft.DataColumn(ft.Text("Cliente")),
                ft.DataColumn(ft.Text("DNI/RUC")),
                ft.DataColumn(ft.Text("Total Venta (S/)")),
                ft.DataColumn(ft.Text("Abonado (S/)")),
                ft.DataColumn(ft.Text("Saldo Deuda (S/)")),
                ft.DataColumn(ft.Text("Estado")),
                ft.DataColumn(ft.Text("Acciones")),
            ],
            rows=[],
        ), min_row_height=46, max_row_height=76)

        self.tab_cuentas_cobrar = ft.Container(
            content=ft.Column([
                ft.Row([
                    self.card_total_por_cobrar,
                ], alignment=ft.MainAxisAlignment.START),
                card_container(
                    ft.Column([
                        section_header("Cartera de Créditos y Cobranzas", icon=ft.icons.ACCOUNT_BALANCE_WALLET, size=16),
                        ft.ResponsiveRow(
                            [self.input_buscar_credito, self.check_solo_pendientes, self.btn_recargar_creditos],
                            spacing=12,
                            run_spacing=10,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                        ft.Row([self.tabla_creditos], scroll=ft.ScrollMode.AUTO),
                    ], spacing=14),
                    padding=18,
                ),
            ], spacing=16),
            visible=False,
        )

        # --- TAB 3: GASTOS Y CAJA CHICA ---
        self.lbl_total_gastos_dia = ft.Text("S/ 0.00", size=20, weight=ft.FontWeight.BOLD, color=KPI_PASTEL["gastos"][2])
        self.card_total_gastos = kpi_card(
            "Total Egresos del Día",
            self.lbl_total_gastos_dia,
            bg=KPI_PASTEL["gastos"][0],
            border_color=KPI_PASTEL["gastos"][1],
            icon=ft.icons.MONEY_OFF,
            icon_color=KPI_PASTEL["gastos"][2],
            width=240,
        )

        self.date_picker_gastos = ft.DatePicker(
            on_change=self.cambiar_fecha_gastos,
            cancel_text="Cancelar",
            confirm_text="Seleccionar",
            help_text="SELECCIONE UNA FECHA",
            field_hint_text="dd/mm/aaaa",
            field_label_text="Ingrese una fecha",
            error_format_text="Formato inválido",
            error_invalid_text="Fecha fuera de rango"
        )
        self.page.overlay.append(self.date_picker_gastos)

        self.input_fecha_gastos = style_input(ft.TextField(
            label="Fecha",
            value=str(fecha_local()),
            read_only=True,
        ))
        self.btn_cal_gastos = ft.IconButton(
            icon=ft.icons.CALENDAR_TODAY_OUTLINED,
            icon_color=TEXT_MUTED,
            icon_size=18,
            tooltip="Seleccionar fecha",
            on_click=lambda _: self.page.open(self.date_picker_gastos),
        )
        fecha_box_gastos = ft.Container(
            content=ft.Row(
                [
                    ft.Container(self.input_fecha_gastos, expand=True),
                    self.btn_cal_gastos,
                ],
                spacing=2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            col={"xs": 12, "sm": 6, "md": 4},
        )
        self.btn_buscar_gastos = ft.ElevatedButton(
            "Consultar Día",
            icon=ft.icons.SEARCH,
            on_click=lambda _: self.cargar_gastos_dia(),
            bgcolor=PRIMARY,
            color=ft.colors.WHITE,
            col={"xs": 12, "sm": 6, "md": 4},
            height=42,
            style=ft.ButtonStyle(
                elevation=0,
                shape=ft.RoundedRectangleBorder(radius=8),
                padding=ft.padding.symmetric(horizontal=14, vertical=10),
            ),
        )
        self.btn_nuevo_gasto = ft.ElevatedButton(
            "Registrar Egreso",
            icon=ft.icons.ADD_CARD,
            on_click=lambda _: self.abrir_nuevo_gasto(),
            bgcolor=ORANGE,
            color=ft.colors.WHITE,
            col={"xs": 12, "sm": 12, "md": 4},
            height=42,
            style=ft.ButtonStyle(
                elevation=0,
                shape=ft.RoundedRectangleBorder(radius=8),
                padding=ft.padding.symmetric(horizontal=14, vertical=10),
            ),
        )

        self.tabla_gastos = style_table(ft.DataTable(
            columns=[
                ft.DataColumn(ft.Text("N°")),
                ft.DataColumn(ft.Text("Hora")),
                ft.DataColumn(ft.Text("Concepto / Motivo")),
                ft.DataColumn(ft.Text("Categoría")),
                ft.DataColumn(ft.Text("Monto (S/)")),
                ft.DataColumn(ft.Text("Comprobante")),
                ft.DataColumn(ft.Text("Usuario")),
                ft.DataColumn(ft.Text("Acciones")),
            ],
            rows=[],
        ))

        self.tab_gastos_caja = ft.Container(
            content=ft.Column([
                ft.Row([
                    self.card_total_gastos,
                ], alignment=ft.MainAxisAlignment.START),
                card_container(
                    ft.Column([
                        section_header("Gastos y Salidas de Caja Chica", icon=ft.icons.MONEY_OFF, icon_color=ORANGE, size=16),
                        ft.ResponsiveRow(
                            [fecha_box_gastos, self.btn_buscar_gastos, self.btn_nuevo_gasto],
                            spacing=12,
                            run_spacing=10,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                        ft.Row([self.tabla_gastos], scroll=ft.ScrollMode.AUTO),
                    ], spacing=14),
                    padding=18,
                ),
            ], spacing=16),
            visible=False,
        )

        # --- TAB 4: HISTORIAL DE CIERRES DE TURNO ---
        self.tabla_cierres_caja = style_table(ft.DataTable(
            columns=[
                ft.DataColumn(ft.Text("Turno")),
                ft.DataColumn(ft.Text("Fecha")),
                ft.DataColumn(ft.Text("Hora")),
                ft.DataColumn(ft.Text("Cajero")),
                ft.DataColumn(ft.Text("Apertura (S/)")),
                ft.DataColumn(ft.Text("Esperado (S/)")),
                ft.DataColumn(ft.Text("Físico (S/)")),
                ft.DataColumn(ft.Text("Diferencia (S/)")),
                ft.DataColumn(ft.Text("Estado")),
                ft.DataColumn(ft.Text("Acciones")),
            ],
            rows=[],
        ))

        self.btn_recargar_cierres = ft.ElevatedButton(
            "Actualizar Historial",
            icon=ft.icons.REFRESH,
            on_click=self.cargar_historial_cierres,
            bgcolor=DARK,
            color=ft.colors.WHITE,
            height=40,
            style=ft.ButtonStyle(
                elevation=0,
                shape=ft.RoundedRectangleBorder(radius=8),
                padding=ft.padding.symmetric(horizontal=14, vertical=10),
            ),
        )

        self.tab_historial_cierres = ft.Container(
            content=card_container(
                ft.Column([
                    section_header(
                        "Historial de Cierres de Turno y Cuadres de Caja",
                        icon=ft.icons.HISTORY,
                        trailing=self.btn_recargar_cierres,
                        size=16,
                    ),
                    ft.Row([self.tabla_cierres_caja], scroll=ft.ScrollMode.AUTO),
                ], spacing=14),
                padding=18,
            ),
            visible=False,
        )

        # --- BANNER DE ESTADO DE TURNO DE CAJA (ABIERTO / CERRADO) ---
        self.icono_estado_turno = ft.Icon(ft.icons.LOCK_OUTLINE_ROUNDED, color="#D97706", size=24)
        self.lbl_estado_turno_titulo = ft.Text(
            "CAJA CERRADA — Sin turno activo",
            size=14,
            weight=ft.FontWeight.BOLD,
            color="#92400E"
        )
        self.lbl_estado_turno_detalle = ft.Text(
            "Debe aperturar la caja e ingresar el Tipo de Cambio del día para habilitar las ventas.",
            size=12,
            color="#B45309"
        )
        self.btn_accion_turno_banner = ft.ElevatedButton(
            "Aperturar Caja",
            icon=ft.icons.LOCK_OPEN_ROUNDED,
            bgcolor="#059669",
            color=ft.colors.WHITE,
            height=38,
            on_click=self.abrir_dialogo_apertura,
            style=ft.ButtonStyle(
                elevation=0,
                shape=ft.RoundedRectangleBorder(radius=8),
                padding=ft.padding.symmetric(horizontal=16, vertical=8),
            ),
        )
        self.panel_estado_turno_caja = ft.Container(
            padding=ft.padding.symmetric(horizontal=16, vertical=12),
            bgcolor="#FFFBEB",
            border=ft.border.all(1.2, "#FCD34D"),
            border_radius=12,
            content=ft.Row([
                self.icono_estado_turno,
                ft.Column([
                    self.lbl_estado_turno_titulo,
                    self.lbl_estado_turno_detalle
                ], spacing=2, expand=True, tight=True),
                self.btn_accion_turno_banner
            ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        )

        # --- NAVEGACIÓN POR PESTAÑAS ---
        def _tab_item(texto, icono):
            return ft.Tab(
                tab_content=ft.Row(
                    [ft.Icon(icono, size=17), ft.Text(texto, size=13, weight=ft.FontWeight.W_600)],
                    spacing=6,
                    tight=True,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                )
            )

        self.tabs_cajas = style_tabs(ft.Tabs(
            selected_index=0,
            tabs=[
                _tab_item("Control de Caja y Arqueo", ft.icons.POINT_OF_SALE),
                _tab_item("Cuentas por Cobrar (Créditos)", ft.icons.ACCOUNT_BALANCE_WALLET),
                _tab_item("Gastos y Caja Chica", ft.icons.MONEY_OFF),
                _tab_item("Historial de Cierres de Turno", ft.icons.HISTORY),
            ],
            on_change=self.cambiar_pestana_cajas,
        ))

        # Montaje del contenedor principal
        self.content = ft.Column([
            ft.Text("Gestión Financiera y Cajas", size=22, weight=ft.FontWeight.W_700, color=TEXT_PRIMARY),
            self.panel_estado_turno_caja,
            self.tabs_cajas,
            self.tab_caja_diaria,
            self.tab_cuentas_cobrar,
            self.tab_gastos_caja,
            self.tab_historial_cierres,
        ], spacing=14)

    def construir_dialogos(self):
        # 0. Diálogo de Apertura Obligatoria de Caja con Tipo de Cambio del Día
        self.inp_apertura_monto = style_input(ft.TextField(
            label="Monto Base de Apertura (S/) *",
            value="0.00",
            keyboard_type=ft.KeyboardType.NUMBER,
            prefix_icon=ft.icons.PAYMENTS_OUTLINED,
        ))
        self.inp_apertura_tc = style_input(ft.TextField(
            label="Tipo de Cambio del Día (S/ por $1) *",
            value=DataManager.formatear_tc(DataManager.tc_actual),
            keyboard_type=ft.KeyboardType.NUMBER,
            prefix_icon=ft.icons.CURRENCY_EXCHANGE,
            on_submit=self.confirmar_apertura_caja_bd
        ))
        self.btn_confirmar_apertura = ft.ElevatedButton(
            "Confirmar Apertura de Caja",
            icon=ft.icons.LOCK_OPEN_ROUNDED,
            bgcolor="#059669",
            color=ft.colors.WHITE,
            on_click=self.confirmar_apertura_caja_bd
        )
        self.dialogo_apertura_caja = ft.AlertDialog(
            title=ft.Row([
                ft.Icon(ft.icons.POINT_OF_SALE_ROUNDED, color="#059669", size=24),
                ft.Text("Aperturar Caja y Definir Tipo de Cambio", weight=ft.FontWeight.BOLD, size=17)
            ], spacing=8),
            content=ft.Container(
                width=460,
                content=ft.Column([
                    ft.Text(
                        "Registra el efectivo inicial en gaveta y el Tipo de Cambio vigente para las operaciones del turno:",
                        size=13,
                        color=ft.colors.GREY_700
                    ),
                    ft.Divider(),
                    self.inp_apertura_monto,
                    self.inp_apertura_tc
                ], spacing=12, tight=True)
            ),
            actions=[
                ft.TextButton("Cancelar", on_click=lambda _: self.page.close(self.dialogo_apertura_caja)),
                self.btn_confirmar_apertura
            ]
        )

        # 1. Diálogo Arqueo
        self.inp_base_inicial = style_input(ft.TextField(label="Base Inicial de Apertura (S/)", value="0.00", keyboard_type=ft.KeyboardType.NUMBER, col={"sm": 12, "md": 6}))
        self.inp_gastos_salidas = style_input(ft.TextField(label="Gastos / Salidas de Caja (S/)", value="0.00", read_only=True, helper_text="Calculado automáticamente desde gastos registrados", col={"sm": 12, "md": 6}))
        self.inp_conteo_fisico = style_input(ft.TextField(label="Efectivo Físico Contado en Gaveta (S/)", value="0.00", keyboard_type=ft.KeyboardType.NUMBER, col={"sm": 12}))
        self.inp_obs_cierre = style_input(ft.TextField(label="Observaciones del Cierre de Turno (Opcional)", multiline=True, min_lines=2, max_lines=3, col={"sm": 12}))
        self.lbl_arq_ventas = ft.Text("Efectivo por Ventas del Día: S/ 0.00", size=13, weight=ft.FontWeight.BOLD)
        self.lbl_arq_cobranzas = ft.Text("Cobranzas Crédito en Efectivo: S/ 0.00", size=13, weight=ft.FontWeight.BOLD, color=ft.colors.TEAL_800)
        self.lbl_arq_garantias_rec = ft.Text("Garantías en Custodia Recibidas: S/ 0.00 | $ 0.00", size=12, weight=ft.FontWeight.W_600, color="#1D4ED8")
        self.lbl_arq_garantias_dev = ft.Text("Garantías en Custodia Devueltas: -S/ 0.00 | -$ 0.00", size=12, weight=ft.FontWeight.W_600, color="#B45309")
        self.lbl_arq_esperado = ft.Text("Total Esperado en Caja: S/ 0.00", size=16, weight=ft.FontWeight.BOLD, color=ft.colors.BLUE_900)
        self.lbl_arq_resultado = ft.Text("Diferencia: S/ 0.00 (Cuadrada)", size=18, weight=ft.FontWeight.BOLD, color=ft.colors.GREEN)

        self.inp_base_inicial.on_change = self.recalcular_arqueo
        self.inp_gastos_salidas.on_change = self.recalcular_arqueo
        self.inp_conteo_fisico.on_change = self.recalcular_arqueo

        self.dialogo_arqueo = ft.AlertDialog(
            title=ft.Text("Arqueo y Cuadre de Caja Diario", weight=ft.FontWeight.BOLD),
            content=ft.Container(
                width=520,
                content=ft.Column([
                    ft.Text("Ingresa los montos para verificar si el efectivo físico coincide con el sistema:", size=13, color=ft.colors.GREY_700),
                    ft.Divider(),
                    ft.ResponsiveRow([self.inp_base_inicial, self.inp_gastos_salidas]),
                    self.lbl_arq_ventas,
                    self.lbl_arq_cobranzas,
                    self.lbl_arq_garantias_rec,
                    self.lbl_arq_garantias_dev,
                    ft.Divider(),
                    self.lbl_arq_esperado,
                    ft.Divider(),
                    ft.ResponsiveRow([self.inp_conteo_fisico]),
                    ft.Container(height=5),
                    self.lbl_arq_resultado,
                    ft.Divider(),
                    ft.ResponsiveRow([self.inp_obs_cierre])
                ], tight=True)
            ),
            actions=[
                ft.TextButton("Cerrar", on_click=self.cerrar_arqueo),
                ft.ElevatedButton("💾 Guardar y Cerrar Turno Formal", icon=ft.icons.LOCK_CLOCK, bgcolor=ft.colors.BLUE_800, color=ft.colors.WHITE, on_click=self.guardar_cierre_turno_formal)
            ]
        )

        # 2. Diálogo Abono de Crédito
        self.lbl_info_abono = ft.Text("", size=14)
        self.drop_moneda_deuda_abono = style_input(ft.Dropdown(
            label="Deuda a Abonar",
            options=[
                ft.dropdown.Option(key="PEN", text="Deuda en Soles (S/)"),
                ft.dropdown.Option(key="USD", text="Deuda en Dólares ($)")
            ],
            value="PEN",
            visible=False,
            on_change=self.cambiar_moneda_deuda_abono,
            col={"sm": 12},
        ))
        self.inp_monto_abono = style_input(ft.TextField(label="Monto a Abonar (S/)", keyboard_type=ft.KeyboardType.NUMBER, col={"sm": 12, "md": 6}))
        self.drop_metodo_abono = style_input(ft.Dropdown(
            label="Método de Pago",
            options=[
                ft.dropdown.Option("Efectivo"),
                ft.dropdown.Option("Yape"),
                ft.dropdown.Option("Tarjeta"),
                ft.dropdown.Option("Transferencia"),
                ft.dropdown.Option("Dólares")
            ],
            value="Efectivo", col={"sm": 12, "md": 6},
        ))
        self.inp_obs_abono = style_input(ft.TextField(label="Observación / Nota del Abono (Opcional)", col={"sm": 12}))

        self.dialogo_abono = ft.AlertDialog(
            title=ft.Text("Registrar Cobro / Abono de Crédito", weight=ft.FontWeight.BOLD),
            content=ft.Container(
                width=500,
                content=ft.Column([
                    self.lbl_info_abono,
                    ft.Divider(),
                    ft.ResponsiveRow([self.drop_moneda_deuda_abono]),
                    ft.ResponsiveRow([self.inp_monto_abono, self.drop_metodo_abono]),
                    ft.ResponsiveRow([self.inp_obs_abono])
                ], tight=True)
            ),
            actions=[
                ft.TextButton("Cancelar", on_click=lambda _: self.page.close(self.dialogo_abono)),
                self._crear_boton_guardar_abono()
            ]
        )

        # 3. Diálogo Historial de Abonos
        self.tabla_historial_abonos = style_table(ft.DataTable(
            columns=[
                ft.DataColumn(ft.Text("Fecha")),
                ft.DataColumn(ft.Text("Hora")),
                ft.DataColumn(ft.Text("Monto (S/)")),
                ft.DataColumn(ft.Text("Método")),
                ft.DataColumn(ft.Text("Usuario")),
                ft.DataColumn(ft.Text("Nota")),
                ft.DataColumn(ft.Text("Recibo"))
            ],
            rows=[]
        ))
        self.lbl_historial_titulo = ft.Text("", weight=ft.FontWeight.BOLD, size=14)

        self.dialogo_historial_abonos = ft.AlertDialog(
            title=ft.Text("Historial de Abonos del Crédito", weight=ft.FontWeight.BOLD),
            content=ft.Container(
                width=720,
                content=ft.Column([
                    self.lbl_historial_titulo,
                    ft.Divider(),
                    ft.Container(
                        content=ft.Column(
                            [ft.Row([self.tabla_historial_abonos], scroll=ft.ScrollMode.AUTO)],
                            scroll=ft.ScrollMode.AUTO,
                        ),
                        height=300,
                    )
                ], tight=True)
            ),
            actions=[
                ft.TextButton("Cerrar", on_click=lambda _: self.page.close(self.dialogo_historial_abonos))
            ]
        )

        # 4. Diálogo Nuevo Gasto
        self.inp_gasto_concepto = style_input(ft.TextField(label="Concepto / Detalle del Gasto", col={"sm": 12}))
        self.inp_gasto_monto = style_input(ft.TextField(label="Monto en Soles (S/)", keyboard_type=ft.KeyboardType.NUMBER, col={"sm": 12, "md": 6}))
        self.drop_gasto_cat = style_input(ft.Dropdown(
            label="Categoría",
            options=[
                ft.dropdown.Option("Suministros / Tienda"),
                ft.dropdown.Option("Servicios Básicos"),
                ft.dropdown.Option("Personal / Comida"),
                ft.dropdown.Option("Transporte / Delivery"),
                ft.dropdown.Option("Mantenimiento"),
                ft.dropdown.Option("Otro")
            ],
            value="Suministros / Tienda", col={"sm": 12, "md": 6},
        ))
        self.inp_gasto_comp = style_input(ft.TextField(label="N° Comprobante / Recibo (Opcional)", col={"sm": 12}))

        self.dialogo_nuevo_gasto = ft.AlertDialog(
            title=ft.Text("Registrar Egreso / Gasto de Caja Chica", weight=ft.FontWeight.BOLD),
            content=ft.Container(
                width=500,
                content=ft.Column([
                    ft.Text("Registra una salida de dinero en efectivo de la gaveta:", size=13, color=ft.colors.GREY_700),
                    ft.Divider(),
                    ft.ResponsiveRow([self.inp_gasto_concepto]),
                    ft.ResponsiveRow([self.inp_gasto_monto, self.drop_gasto_cat]),
                    ft.ResponsiveRow([self.inp_gasto_comp])
                ], tight=True)
            ),
            actions=[
                ft.TextButton("Cancelar", on_click=lambda _: self.page.close(self.dialogo_nuevo_gasto)),
                self._crear_boton_guardar_gasto()
            ]
        )

    def _crear_boton_guardar_abono(self):
        self.btn_guardar_abono = ft.ElevatedButton(
            "Guardar Abono",
            bgcolor=ft.colors.GREEN_700,
            color=ft.colors.WHITE,
            on_click=self.guardar_cobro_credito
        )
        return self.btn_guardar_abono

    def _crear_boton_guardar_gasto(self):
        self.btn_guardar_gasto = ft.ElevatedButton(
            "Guardar Egreso",
            bgcolor=ft.colors.RED_700,
            color=ft.colors.WHITE,
            on_click=self.guardar_gasto
        )
        return self.btn_guardar_gasto

    # --- CONTROLADORES DE FECHA Y PESTAÑAS ---
    def cambiar_fecha_calendario(self, e):
        if self.date_picker_cajas.value:
            self.input_fecha_caja.value = self.date_picker_cajas.value.strftime("%Y-%m-%d")
            self.cargar_datos_cajas()

    def cambiar_fecha_gastos(self, e):
        if self.date_picker_gastos.value:
            self.input_fecha_gastos.value = self.date_picker_gastos.value.strftime("%Y-%m-%d")
            self.cargar_gastos_dia()

    def cambiar_pestana_cajas(self, e):
        idx = self.tabs_cajas.selected_index
        self.tab_caja_diaria.visible = (idx == 0)
        self.tab_cuentas_cobrar.visible = (idx == 1)
        self.tab_gastos_caja.visible = (idx == 2)
        self.tab_historial_cierres.visible = (idx == 3)
        if idx == 0:
            self.cargar_datos_cajas()
        elif idx == 1:
            self.cargar_cuentas_cobrar()
        elif idx == 2:
            self.cargar_gastos_dia()
        elif idx == 3:
            self.cargar_historial_cierres()
        self.page.update()

    def refrescar_datos(self):
        hoy_str = str(fecha_local())
        self.input_fecha_caja.value = hoy_str
        self.input_fecha_gastos.value = hoy_str
        self.actualizar_estado_turno_ui(actualizar_pagina=False)
        self.cargar_datos_cajas()
        self.cargar_cuentas_cobrar()
        self.cargar_gastos_dia()

    def actualizar_estado_turno_ui(self, actualizar_pagina: bool = True) -> dict | None:
        caja = obtener_caja_abierta()
        self.caja_abierta_actual = caja
        if caja:
            tc_turno = caja.get("tipo_cambio_apertura") or float(DataManager.tc_actual or 3.75)
            hora_ap = str(caja.get("hora_apertura") or caja.get("hora") or "")[:8]
            self.panel_estado_turno_caja.bgcolor = "#F0FDF4"
            self.panel_estado_turno_caja.border = ft.border.all(1.2, "#86EFAC")
            self.icono_estado_turno.name = ft.icons.CHECK_CIRCLE_ROUNDED
            self.icono_estado_turno.color = "#16A34A"
            self.lbl_estado_turno_titulo.value = f"CAJA ABIERTA — Turno CC-{caja['id_cierre']:05d}"
            self.lbl_estado_turno_titulo.color = "#166534"
            self.lbl_estado_turno_detalle.value = (
                f"Fecha: {caja['fecha']}  |  Apertura: {hora_ap}  |  Base: S/ {caja['monto_apertura']:.2f}  |  "
                f"TC Vigente: S/ {float(DataManager.tc_actual or tc_turno):.3f}  |  Cajero: {str(caja['usuario']).upper()}"
            )
            self.lbl_estado_turno_detalle.color = "#15803D"
            self.btn_accion_turno_banner.text = "Arqueo y Cerrar Caja"
            self.btn_accion_turno_banner.icon = ft.icons.LOCK_OUTLINE
            self.btn_accion_turno_banner.bgcolor = PRIMARY
            self.btn_accion_turno_banner.on_click = self.abrir_arqueo
            self.btn_arqueo.disabled = False
            self.btn_arqueo.bgcolor = SUCCESS
            self.btn_arqueo.tooltip = "Realizar arqueo y cerrar el turno abierto"
        else:
            self.panel_estado_turno_caja.bgcolor = "#FFFBEB"
            self.panel_estado_turno_caja.border = ft.border.all(1.2, "#FCD34D")
            self.icono_estado_turno.name = ft.icons.LOCK_OUTLINE_ROUNDED
            self.icono_estado_turno.color = "#D97706"
            self.lbl_estado_turno_titulo.value = "CAJA CERRADA — Sin turno activo"
            self.lbl_estado_turno_titulo.color = "#92400E"
            self.lbl_estado_turno_detalle.value = (
                "Debe aperturar la caja e ingresar el Tipo de Cambio del día para habilitar las ventas."
            )
            self.lbl_estado_turno_detalle.color = "#B45309"
            self.btn_accion_turno_banner.text = "Aperturar Caja"
            self.btn_accion_turno_banner.icon = ft.icons.LOCK_OPEN_ROUNDED
            self.btn_accion_turno_banner.bgcolor = "#059669"
            self.btn_accion_turno_banner.on_click = self.abrir_dialogo_apertura
            self.btn_arqueo.disabled = True
            self.btn_arqueo.bgcolor = ft.colors.GREY_400
            self.btn_arqueo.tooltip = "Primero debe aperturar un turno de caja"

        if actualizar_pagina and self.page:
            self.page.update()
        return caja

    def ir_a_apertura_directa(self):
        self.tabs_cajas.selected_index = 0
        self.tab_caja_diaria.visible = True
        self.tab_cuentas_cobrar.visible = False
        self.tab_gastos_caja.visible = False
        self.tab_historial_cierres.visible = False
        self.refrescar_datos()
        if not self.caja_abierta_actual:
            self.abrir_dialogo_apertura()

    def abrir_dialogo_apertura(self, e=None):
        existente = self.actualizar_estado_turno_ui(actualizar_pagina=False)
        if existente:
            self.page.open(
                ft.SnackBar(
                    ft.Text(f"ℹ️ Ya existe un turno de caja abierto (CC-{existente['id_cierre']:05d}).", color=ft.colors.WHITE),
                    bgcolor=ft.colors.BLUE_700
                )
            )
            self.page.update()
            return

        DataManager.recargar_configuracion()
        tc_precarga = float(DataManager.tc_actual or 3.75)
        if tc_precarga <= 0:
            tc_precarga = 3.750
        self.inp_apertura_monto.value = "0.00"
        self.inp_apertura_tc.value = f"{tc_precarga:.3f}"
        self.page.open(self.dialogo_apertura_caja)

    def confirmar_apertura_caja_bd(self, e=None):
        if self.btn_confirmar_apertura.disabled:
            return
        self.btn_confirmar_apertura.disabled = True
        self.page.update()

        try:
            raw_base = (self.inp_apertura_monto.value or "").replace(",", ".").strip()
            if raw_base == "":
                raise ValueError("⚠️ Ingrese el Monto Base de Apertura (S/ 0.00 o mayor).")
            try:
                monto_base = round(float(raw_base), 2)
            except ValueError:
                raise ValueError("⚠️ El Monto Base de Apertura debe ser un número válido (>= 0).")
            if monto_base < 0:
                raise ValueError("⚠️ El Monto Base de Apertura no puede ser negativo.")

            raw_tc = (self.inp_apertura_tc.value or "").replace(",", ".").strip()
            try:
                tc_apertura = round(float(raw_tc), 3) if raw_tc else 0.0
            except ValueError:
                raise ValueError("⚠️ Ingrese un Tipo de Cambio numérico válido mayor a 0.")
            if tc_apertura <= 0:
                raise ValueError("⚠️ El Tipo de Cambio del Día es obligatorio y debe ser mayor a 0.")

            DataManager.flush_tc_pendiente()
            ahora_pe = ahora_local()
            hora_ap_str = ahora_pe.strftime("%H:%M:%S")
            usr = (getattr(self.page, "nombre_usuario", None) or "").strip() or "Admin"
            id_usr_ap = int(self.page.id_usuario) if getattr(self.page, "id_usuario", None) else None

            with obtener_cursor(commit=True) as cursor:
                # Serializar aperturas concurrentes bloqueando la fila maestra de configuración
                cursor.execute("SELECT id FROM configuracion ORDER BY id ASC LIMIT 1 FOR UPDATE")
                fila_conf = cursor.fetchone()

                existente = obtener_caja_abierta(cursor=cursor, for_update=True)
                if existente:
                    raise ValueError(
                        f"⚠️ Ya existe una caja abierta (Turno CC-{existente['id_cierre']:05d} por {existente['usuario']})."
                    )

                cursor.execute(
                    """INSERT INTO cierres_caja (
                           fecha, hora, usuario, monto_apertura,
                           estado_cuadre, estado, hora_apertura, tipo_cambio_apertura, id_usuario_apertura
                       ) VALUES (%s, %s, %s, %s, 'EN CURSO', 'ABIERTO', %s, %s, %s)""",
                    (ahora_pe.date(), ahora_pe.time(), usr, monto_base, hora_ap_str, tc_apertura, id_usr_ap)
                )
                id_turno_nuevo = cursor.lastrowid

                if fila_conf and fila_conf[0] is not None:
                    cursor.execute(
                        "UPDATE configuracion SET tipo_cambio = %s WHERE id = %s",
                        (tc_apertura, fila_conf[0])
                    )
                else:
                    cursor.execute(
                        """INSERT INTO configuracion
                           (id, nombre_negocio, ruc, direccion, referencia, telefono, mensaje_ticket, tipo_cambio)
                           VALUES (1, 'LIKIO STORE', '', '', '', '', '¡Gracias por su preferencia!', %s)""",
                        (tc_apertura,)
                    )

            DataManager.establecer_tc_memoria(tc_apertura)
            self.page.close(self.dialogo_apertura_caja)
            self.actualizar_estado_turno_ui(actualizar_pagina=False)
            self.cargar_historial_cierres()
            if callable(self.fn_al_cambiar_estado_caja):
                self.fn_al_cambiar_estado_caja()

            self.page.open(
                ft.SnackBar(
                    ft.Text(
                        f"✅ Caja aperturada (Turno CC-{id_turno_nuevo:05d} | Base: S/ {monto_base:.2f} | TC: S/ {tc_apertura:.3f}).",
                        color=ft.colors.WHITE,
                        weight=ft.FontWeight.BOLD
                    ),
                    bgcolor=ft.colors.GREEN_700
                )
            )
            es_admin = (str(getattr(self.page, "rol_usuario", "") or "").strip().lower() == "admin")
            if not es_admin and callable(self.fn_volver_pos):
                self.fn_volver_pos()
        except ValueError as ve:
            self.page.open(ft.SnackBar(ft.Text(str(ve), color=ft.colors.WHITE, weight=ft.FontWeight.BOLD), bgcolor=ft.colors.RED))
        except Exception as ex:
            print(f"Error aperturando caja: {ex}")
            self.page.open(ft.SnackBar(ft.Text(f"❌ Error al aperturar caja: {ex}", color=ft.colors.WHITE), bgcolor=ft.colors.RED))
        finally:
            self.btn_confirmar_apertura.disabled = False
            self.page.update()

    # --- LÓGICA DE CONTROL DE CAJA Y ARQUEO ---
    def cargar_datos_cajas(self, e=None):
        self.tabla_cajas.rows.clear()
        hoy = fecha_local()
        fecha_val = self.input_fecha_caja.value if self.input_fecha_caja.value else str(hoy)
        try:
            fecha_dt = datetime.datetime.strptime(str(fecha_val), "%Y-%m-%d").date()
            if fecha_dt > hoy:
                self.page.open(ft.SnackBar(ft.Text("⚠️ La fecha seleccionada es futura. Mostrando datos de hoy.", color=ft.colors.WHITE), bgcolor=ft.colors.ORANGE_800))
                self.input_fecha_caja.value = str(hoy)
                fecha_consulta = hoy
            else:
                fecha_consulta = fecha_dt
        except Exception:
            fecha_consulta = hoy

        try:
            with obtener_cursor() as cursor:
                cursor.execute("""
                    SELECT codigo_ticket, hora_emision, metodo_pago, monto_efectivo, monto_yape,
                           (COALESCE(monto_transferencia, 0) + COALESCE(monto_plin, 0)) AS monto_transf,
                           monto_tarjeta, total_pen, total_usd, vuelto, condicion_pago, COALESCE(monto_dolares, 0)
                    FROM ventas WHERE fecha_emision = %s AND estado != 'Anulada' ORDER BY hora_emision DESC
                """, (fecha_consulta,))
                filas = cursor.fetchall()

                tot_ef, tot_ya, tot_tr, tot_ta, tot_cred, tot_cred_usd, tot_gral, tot_usd = 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
                for fila in filas:
                    cod, hora, met, ef, ya, pl, ta, total, t_usd, vuelto, *resto = fila
                    cond = resto[0] if resto and resto[0] else "Contado"
                    m_dl = float(resto[1] or 0.0) if len(resto) > 1 else 0.0
                    ef_neto = float(ef) - float(vuelto) 
                    m_ya = float(ya)
                    m_tr = float(pl)
                    
                    if cond == "Crédito":
                        tot_cred += float(total)
                        tot_cred_usd += float(t_usd)
                        pill_cond = status_pill("Crédito", bg="#DBEAFE", fg="#1E40AF")
                    else:
                        tot_ef += ef_neto
                        tot_ya += m_ya
                        tot_tr += m_tr
                        tot_ta += float(ta)
                        tot_usd += float(t_usd) if float(t_usd) > 0 else m_dl
                        pill_cond = status_pill("Contado", bg="#DCFCE7", fg="#166534")
                        
                    tot_gral += float(total)
                    
                    self.tabla_cajas.rows.append(ft.DataRow(cells=[
                        ft.DataCell(ft.Text(cod)), ft.DataCell(ft.Text(str(hora))),
                        ft.DataCell(pill_cond),
                        ft.DataCell(ft.Text(met)),
                        ft.DataCell(ft.Text(f"{ef_neto:.2f}")), ft.DataCell(ft.Text(f"{m_ya:.2f}")),
                        ft.DataCell(ft.Text(f"{m_tr:.2f}")),
                        ft.DataCell(ft.Text(f"{float(ta):.2f}")), ft.DataCell(ft.Text(f"{float(total):.2f}", weight=ft.FontWeight.BOLD)),
                        ft.DataCell(ft.Text(f"{float(t_usd):.2f}", weight=ft.FontWeight.BOLD, color=KPI_PASTEL["dolares"][2]))
                    ]))

                cursor.execute("SELECT COALESCE(SUM(monto), 0) FROM pagos_credito WHERE fecha = %s AND metodo_pago = 'Efectivo'", (fecha_consulta,))
                row_cob = cursor.fetchone()
                tot_cob_ef = float(row_cob[0]) if row_cob else 0.0

                cursor.execute("SELECT COALESCE(SUM(monto), 0) FROM pagos_credito WHERE fecha = %s AND metodo_pago = 'Dólares'", (fecha_consulta,))
                row_cob_usd = cursor.fetchone()
                tot_cob_usd = float(row_cob_usd[0]) if row_cob_usd else 0.0
                tot_usd += tot_cob_usd

                cursor.execute("SELECT COALESCE(SUM(monto), 0) FROM gastos WHERE fecha = %s", (fecha_consulta,))
                row_gas = cursor.fetchone()
                tot_gas = float(row_gas[0]) if row_gas else 0.0

                gar_rec_pen, gar_rec_usd = 0.0, 0.0
                gar_dev_pen, gar_dev_usd = 0.0, 0.0
                try:
                    cursor.execute("""
                        SELECT COALESCE(garantia_moneda, 'PEN'), COALESCE(SUM(garantia_adelanto), 0)
                        FROM ventas
                        WHERE fecha_emision = %s
                          AND estado != 'Anulada'
                          AND COALESCE(garantia_adelanto, 0) > 0
                          AND COALESCE(garantia_estado, 'NINGUNA') IN ('EN_CUSTODIA', 'DEVUELTA', 'APLICADA')
                        GROUP BY COALESCE(garantia_moneda, 'PEN')
                    """, (fecha_consulta,))
                    for g_mon, g_sum in cursor.fetchall():
                        if str(g_mon or "PEN").upper() == "USD":
                            gar_rec_usd += float(g_sum or 0.0)
                        else:
                            gar_rec_pen += float(g_sum or 0.0)

                    cursor.execute("""
                        SELECT COALESCE(garantia_moneda, 'PEN'), COALESCE(SUM(garantia_adelanto), 0)
                        FROM ventas
                        WHERE DATE(garantia_fecha_devolucion) = %s
                          AND estado != 'Anulada'
                          AND COALESCE(garantia_adelanto, 0) > 0
                          AND COALESCE(garantia_estado, 'NINGUNA') = 'DEVUELTA'
                        GROUP BY COALESCE(garantia_moneda, 'PEN')
                    """, (fecha_consulta,))
                    for g_mon, g_sum in cursor.fetchall():
                        if str(g_mon or "PEN").upper() == "USD":
                            gar_dev_usd += float(g_sum or 0.0)
                        else:
                            gar_dev_pen += float(g_sum or 0.0)
                except Exception:
                    pass

                self.monto_efectivo_ventas = tot_ef
                self.monto_cobranzas_efectivo = tot_cob_ef
                self.monto_gastos_dia = tot_gas
                self.garantias_recibidas_pen = gar_rec_pen
                self.garantias_recibidas_usd = gar_rec_usd
                self.garantias_devueltas_pen = gar_dev_pen
                self.garantias_devueltas_usd = gar_dev_usd

                self.totales_cierre_actual["ventas_efectivo"] = tot_ef
                self.totales_cierre_actual["ventas_yape"] = tot_ya
                self.totales_cierre_actual["ventas_transferencia"] = tot_tr
                self.totales_cierre_actual["ventas_tarjeta"] = tot_ta
                self.totales_cierre_actual["ventas_dolares"] = tot_usd
                self.totales_cierre_actual["abonos_efectivo"] = tot_cob_ef
                self.totales_cierre_actual["gastos"] = tot_gas

                self.lbl_caja_efectivo.value = f"S/ {tot_ef:.2f}"
                self.lbl_caja_cobranzas.value = f"S/ {tot_cob_ef:.2f}"
                self.lbl_caja_yape.value = f"S/ {tot_ya:.2f}"
                self.lbl_caja_transferencia.value = f"S/ {tot_tr:.2f}"
                self.lbl_caja_tarjeta.value = f"S/ {tot_ta:.2f}"
                self.lbl_caja_credito.value = f"S/ {tot_cred:.2f} | $ {tot_cred_usd:.2f}" if tot_cred_usd > 0 else f"S/ {tot_cred:.2f}"
                self.lbl_caja_gastos.value = f"S/ {tot_gas:.2f}"
                self.lbl_caja_total.value = f"S/ {tot_gral:.2f}"
                self.lbl_caja_dolares.value = f"$ {tot_usd:.2f}"
            
            self.page.update()
        except Exception as ex:
            print(f"Error cajas: {ex}")

    def recalcular_arqueo(self, e=None):
        try:
            base = float(self.inp_base_inicial.value.replace(",", ".").strip()) if (self.inp_base_inicial.value and self.inp_base_inicial.value.strip()) else 0.0
            gastos = float(self.inp_gastos_salidas.value.replace(",", ".").strip()) if (self.inp_gastos_salidas.value and self.inp_gastos_salidas.value.strip()) else 0.0
            fisico = float(self.inp_conteo_fisico.value.replace(",", ".").strip()) if (self.inp_conteo_fisico.value and self.inp_conteo_fisico.value.strip()) else 0.0
            ventas_ef = self.monto_efectivo_ventas
            cob_ef = self.monto_cobranzas_efectivo
            gar_rec_pen = self.garantias_recibidas_pen
            gar_rec_usd = self.garantias_recibidas_usd
            gar_dev_pen = self.garantias_devueltas_pen
            gar_dev_usd = self.garantias_devueltas_usd
            
            esperado = base + ventas_ef + cob_ef + gar_rec_pen - gar_dev_pen - gastos
            dif = fisico - esperado
            
            self.lbl_arq_ventas.value = f"Efectivo por Ventas del Día: S/ {ventas_ef:.2f}"
            self.lbl_arq_cobranzas.value = f"Cobranzas Crédito en Efectivo: S/ {cob_ef:.2f}"
            self.lbl_arq_garantias_rec.value = f"Garantías en Custodia Recibidas: +S/ {gar_rec_pen:.2f} | +$ {gar_rec_usd:.2f}"
            self.lbl_arq_garantias_dev.value = f"Garantías en Custodia Devueltas: -S/ {gar_dev_pen:.2f} | -$ {gar_dev_usd:.2f}"
            self.lbl_arq_esperado.value = f"Total Esperado en Caja (S/): S/ {esperado:.2f}"
            
            if abs(dif) < 0.01:
                self.lbl_arq_resultado.value = "✅ Caja Cuadrada Exacta (S/ 0.00)"
                self.lbl_arq_resultado.color = ft.colors.GREEN
            elif dif > 0:
                self.lbl_arq_resultado.value = f"🔵 Sobrante en Caja: +S/ {dif:.2f}"
                self.lbl_arq_resultado.color = ft.colors.BLUE_700
            else:
                self.lbl_arq_resultado.value = f"❌ Faltante en Caja: -S/ {abs(dif):.2f}"
                self.lbl_arq_resultado.color = ft.colors.RED
            self.page.update()
        except ValueError:
            pass

    def cerrar_arqueo(self, e=None):
        self.page.close(self.dialogo_arqueo)

    def abrir_arqueo(self, e=None):
        caja_act = self.actualizar_estado_turno_ui(actualizar_pagina=False)
        if not caja_act:
            self.page.open(
                ft.SnackBar(
                    ft.Text("⚠️ No hay una caja abierta para cerrar. Aperture la caja primero.", color=ft.colors.WHITE),
                    bgcolor=ft.colors.ORANGE_800
                )
            )
            self.page.update()
            return

        fecha_turno_str = str(caja_act["fecha"])
        if self.input_fecha_caja.value != fecha_turno_str:
            self.input_fecha_caja.value = fecha_turno_str
        self.cargar_datos_cajas()

        self.inp_base_inicial.value = f"{float(caja_act['monto_apertura'] or 0.0):.2f}"
        self.inp_base_inicial.read_only = True
        self.inp_gastos_salidas.value = f"{self.monto_gastos_dia:.2f}"
        self.inp_conteo_fisico.value = "0.00"
        self.inp_obs_cierre.value = ""
        self.recalcular_arqueo()
        self.page.open(self.dialogo_arqueo)

    def guardar_cierre_turno_formal(self, e=None):
        boton = e.control if (e and hasattr(e, 'control') and e.control) else None
        if boton and boton.disabled:
            return
        if boton:
            boton.disabled = True
            self.page.update()
        try:
            raw_fis = (self.inp_conteo_fisico.value or "").replace(",", ".").strip()
            try:
                fisico = round(float(raw_fis), 2) if raw_fis != "" else 0.0
            except ValueError:
                raise ValueError("⚠️ Ingrese un monto numérico válido para el Efectivo Físico Contado.")
            if fisico < 0:
                raise ValueError("⚠️ El Efectivo Físico Contado no puede ser negativo.")

            caja_previa = obtener_caja_abierta()
            if not caja_previa:
                raise ValueError("⚠️ No existe un turno de caja abierto para cerrar.")

            fecha_turno_str = str(caja_previa["fecha"])
            if self.input_fecha_caja.value != fecha_turno_str:
                self.input_fecha_caja.value = fecha_turno_str
            self.cargar_datos_cajas()

            gastos = self.totales_cierre_actual.get("gastos", 0.0)
            ventas_ef = self.totales_cierre_actual.get("ventas_efectivo", 0.0)
            cob_ef = self.totales_cierre_actual.get("abonos_efectivo", 0.0)

            ahora_pe = ahora_local()
            hora_cie_str = ahora_pe.strftime("%H:%M:%S")
            usr = (getattr(self.page, "nombre_usuario", None) or "").strip() or "Admin"
            id_usr_cie = int(self.page.id_usuario) if getattr(self.page, "id_usuario", None) else None
            obs = (self.inp_obs_cierre.value or "").strip()

            with obtener_cursor(commit=True) as cursor:
                caja_act = obtener_caja_abierta(cursor=cursor, for_update=True)
                if not caja_act:
                    raise ValueError("⚠️ El turno de caja ya fue cerrado por otra sesión.")

                id_cierre_act = int(caja_act["id_cierre"])
                base = float(caja_act["monto_apertura"] or 0.0)
                esperado = round(
                    base + ventas_ef + cob_ef + self.garantias_recibidas_pen - self.garantias_devueltas_pen - gastos,
                    2
                )
                dif = round(fisico - esperado, 2)
                if abs(dif) < 0.01:
                    estado_cuadre = "CUADRADO"
                elif dif > 0:
                    estado_cuadre = "SOBRANTE"
                else:
                    estado_cuadre = "FALTANTE"

                cursor.execute("""
                    UPDATE cierres_caja
                    SET hora = %s,
                        usuario = %s,
                        monto_apertura = %s,
                        total_ventas_efectivo = %s,
                        total_ventas_yape = %s,
                        total_ventas_transferencia = %s,
                        total_ventas_tarjeta = %s,
                        total_ventas_dolares = %s,
                        total_abonos_cobrados = %s,
                        total_gastos = %s,
                        garantias_recibidas = %s,
                        garantias_devueltas = %s,
                        efectivo_esperado = %s,
                        efectivo_real_conteo = %s,
                        diferencia = %s,
                        estado_cuadre = %s,
                        observaciones = %s,
                        estado = 'CERRADO',
                        hora_cierre = %s,
                        id_usuario_cierre = %s
                    WHERE id_cierre = %s
                """, (
                    ahora_pe.time(),
                    usr,
                    base,
                    ventas_ef,
                    self.totales_cierre_actual.get("ventas_yape", 0.0),
                    self.totales_cierre_actual.get("ventas_transferencia", 0.0),
                    self.totales_cierre_actual.get("ventas_tarjeta", 0.0),
                    self.totales_cierre_actual.get("ventas_dolares", 0.0),
                    cob_ef,
                    gastos,
                    self.garantias_recibidas_pen,
                    self.garantias_devueltas_pen,
                    esperado,
                    fisico,
                    dif,
                    estado_cuadre,
                    obs,
                    hora_cie_str,
                    id_usr_cie,
                    id_cierre_act
                ))

            self.page.close(self.dialogo_arqueo)
            self.actualizar_estado_turno_ui(actualizar_pagina=False)
            self.cargar_historial_cierres()
            if callable(self.fn_al_cambiar_estado_caja):
                self.fn_al_cambiar_estado_caja()
            exportar_cierre_turno_pdf(self.page, id_cierre_act)
        except ValueError as ve:
            self.page.open(ft.SnackBar(ft.Text(str(ve), color=ft.colors.WHITE, weight=ft.FontWeight.BOLD), bgcolor=ft.colors.RED))
        except Exception as ex:
            print(f"Error al guardar cierre de turno: {ex}")
            self.page.open(ft.SnackBar(ft.Text(f"❌ Error al guardar cierre: {ex}", color=ft.colors.WHITE), bgcolor=ft.colors.RED))
        finally:
            if boton:
                boton.disabled = False
                self.page.update()

    # --- LÓGICA DE CUENTAS POR COBRAR (CRÉDITOS) ---
    def _configurar_controles_moneda_abono(self, mon_sel: str, saldo_pen: float, saldo_usd: float):
        es_usd_c = (str(mon_sel or "PEN").upper() == "USD")
        simb_c = "$" if es_usd_c else "S/"
        saldo_objetivo = saldo_usd if es_usd_c else saldo_pen
        self.inp_monto_abono.label = f"Monto a Abonar ({simb_c})"
        self.inp_monto_abono.value = f"{saldo_objetivo:.2f}"
        if es_usd_c:
            self.drop_metodo_abono.options = [ft.dropdown.Option("Dólares")]
            self.drop_metodo_abono.value = "Dólares"
        else:
            self.drop_metodo_abono.options = [
                ft.dropdown.Option("Efectivo"),
                ft.dropdown.Option("Yape"),
                ft.dropdown.Option("Tarjeta"),
                ft.dropdown.Option("Transferencia")
            ]
            self.drop_metodo_abono.value = "Efectivo"

    def cambiar_moneda_deuda_abono(self, e=None):
        info = self.datos_credito_seleccionado
        if not info:
            return
        id_v, cod, cli, _, mon_ant, s_pen, s_usd = info
        nueva_mon = str(self.drop_moneda_deuda_abono.value or "PEN").upper()
        saldo_act = s_usd if nueva_mon == "USD" else s_pen
        self.datos_credito_seleccionado = (id_v, cod, cli, saldo_act, nueva_mon, s_pen, s_usd)
        self._configurar_controles_moneda_abono(nueva_mon, s_pen, s_usd)
        self.page.update()

    def abrir_cobro_credito(self, id_v, cod, cli, saldo, moneda_cred="PEN", saldo_pen=None, saldo_usd=None):
        s_pen = float(saldo_pen) if saldo_pen is not None else (0.0 if str(moneda_cred).upper() == "USD" else float(saldo or 0.0))
        s_usd = float(saldo_usd) if saldo_usd is not None else (float(saldo or 0.0) if str(moneda_cred).upper() == "USD" else 0.0)
        ambos_pendientes = (s_pen > 0.01 and s_usd > 0.01)

        if ambos_pendientes:
            mon_ini = "PEN"
            self.drop_moneda_deuda_abono.options = [
                ft.dropdown.Option(key="PEN", text=f"Abonar a Deuda en Soles (Pendiente: S/ {s_pen:.2f})"),
                ft.dropdown.Option(key="USD", text=f"Abonar a Deuda en Dólares (Pendiente: $ {s_usd:.2f})")
            ]
            self.drop_moneda_deuda_abono.value = mon_ini
            self.drop_moneda_deuda_abono.visible = True
            self.lbl_info_abono.value = f"Ticket: {cod} | Cliente: {cli}\nSaldos pendientes: S/ {s_pen:.2f}  |  $ {s_usd:.2f}"
        else:
            mon_ini = "USD" if (s_usd > 0.01 and s_pen <= 0.01) else "PEN"
            simb_c = "$" if mon_ini == "USD" else "S/"
            s_unico = s_usd if mon_ini == "USD" else s_pen
            self.drop_moneda_deuda_abono.visible = False
            self.lbl_info_abono.value = f"Ticket: {cod} | Cliente: {cli}\nSaldo pendiente actual: {simb_c} {s_unico:.2f}"

        saldo_ini = s_usd if mon_ini == "USD" else s_pen
        self.datos_credito_seleccionado = (id_v, cod, cli, saldo_ini, mon_ini, s_pen, s_usd)
        self._configurar_controles_moneda_abono(mon_ini, s_pen, s_usd)
        self.inp_obs_abono.value = ""
        self.page.open(self.dialogo_abono)

    def guardar_cobro_credito(self, e=None):
        btn = e.control if (e and hasattr(e, "control") and e.control) else getattr(self, "btn_guardar_abono", None)
        if btn and btn.disabled:
            return
        if btn:
            btn.disabled = True
            self.page.update()

        try:
            info = self.datos_credito_seleccionado
            if not info:
                return
            id_v, cod, cli, _ = info[0], info[1], info[2], info[3]
            mon_cred = info[4] if len(info) > 4 else "PEN"
            simb_c = "$" if mon_cred == "USD" else "S/"
            try:
                monto = round(float((self.inp_monto_abono.value or "").replace(",", ".").strip()), 2)
                if monto <= 0:
                    self.page.open(ft.SnackBar(ft.Text("El monto del abono debe ser mayor a 0."), bgcolor=ft.colors.RED))
                    return
            except ValueError:
                self.page.open(ft.SnackBar(ft.Text("Monto inválido."), bgcolor=ft.colors.RED))
                return

            ahora_pe = ahora_local()
            usr = self.page.nombre_usuario if hasattr(self.page, 'nombre_usuario') and self.page.nombre_usuario else "Admin"
            metodo_guardar = "Dólares" if mon_cred == "USD" else (self.drop_metodo_abono.value or "Efectivo")
            obs_abono = (self.inp_obs_abono.value or "").strip()

            with obtener_cursor(commit=True) as cursor:
                cursor.execute(
                    "SELECT total_pen, COALESCE(total_usd, 0), estado FROM ventas WHERE id_venta = %s FOR UPDATE",
                    (id_v,)
                )
                fila_venta = cursor.fetchone()
                if not fila_venta:
                    self.page.open(ft.SnackBar(ft.Text("No se encontró la venta asociada al crédito."), bgcolor=ft.colors.RED))
                    return

                tot_pen_bd = float(fila_venta[0] or 0.0)
                tot_usd_bd = float(fila_venta[1] or 0.0)
                estado_bd = str(fila_venta[2] or "")
                if estado_bd == "Anulada":
                    self.page.open(ft.SnackBar(ft.Text("No se puede registrar abonos sobre una venta anulada."), bgcolor=ft.colors.RED))
                    return

                cursor.execute(
                    """SELECT COALESCE(SUM(CASE WHEN COALESCE(metodo_pago, '') != 'Dólares' THEN monto ELSE 0 END), 0),
                              COALESCE(SUM(CASE WHEN COALESCE(metodo_pago, '') = 'Dólares' THEN monto ELSE 0 END), 0)
                       FROM pagos_credito
                       WHERE id_venta = %s""",
                    (id_v,)
                )
                fila_pagos = cursor.fetchone()
                ab_pen_bd = float(fila_pagos[0] or 0.0) if fila_pagos else 0.0
                ab_usd_bd = float(fila_pagos[1] or 0.0) if fila_pagos else 0.0

                if tot_pen_bd > 0 and tot_usd_bd > 0:
                    saldo_real_pen = max(0.0, round(tot_pen_bd - ab_pen_bd, 2))
                    saldo_real_usd = max(0.0, round(tot_usd_bd - ab_usd_bd, 2))
                elif tot_usd_bd > 0 and tot_pen_bd <= 0:
                    saldo_real_pen = 0.0
                    saldo_real_usd = max(0.0, round(tot_usd_bd - (ab_usd_bd + ab_pen_bd), 2))
                else:
                    saldo_real_pen = max(0.0, round(tot_pen_bd - (ab_pen_bd + ab_usd_bd), 2))
                    saldo_real_usd = 0.0

                saldo_real_objetivo = saldo_real_usd if mon_cred == "USD" else saldo_real_pen
                if saldo_real_objetivo <= 0.009 or monto > (saldo_real_objetivo + 0.01):
                    self.page.open(
                        ft.SnackBar(
                            ft.Text(f"El abono no puede superar la deuda real en {simb_c} ({simb_c} {saldo_real_objetivo:.2f})."),
                            bgcolor=ft.colors.RED
                        )
                    )
                    return

                cursor.execute("""
                    INSERT INTO pagos_credito (id_venta, fecha, hora, monto, metodo_pago, usuario, observaciones)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                """, (id_v, ahora_pe.date(), ahora_pe.time(), monto, metodo_guardar, usr, obs_abono))
                id_nuevo_pago = cursor.lastrowid

                nuevo_s_pen = max(0.0, round(saldo_real_pen - (monto if mon_cred == "PEN" else 0.0), 2))
                nuevo_s_usd = max(0.0, round(saldo_real_usd - (monto if mon_cred == "USD" else 0.0), 2))
                if nuevo_s_pen <= 0.01 and nuevo_s_usd <= 0.01:
                    cursor.execute("UPDATE ventas SET estado = 'Pagada' WHERE id_venta = %s", (id_v,))
                else:
                    cursor.execute("UPDATE ventas SET estado = 'Pendiente' WHERE id_venta = %s AND estado != 'Anulada'", (id_v,))

            self.page.close(self.dialogo_abono)
            DataManager.recargar_alertas_vencimiento()
            if hasattr(self.page, "fn_actualizar_alertas_pos") and callable(self.page.fn_actualizar_alertas_pos):
                self.page.fn_actualizar_alertas_pos(False)
            self.cargar_cuentas_cobrar()
            self.cargar_datos_cajas()

            def imprimir_recibo_accion(ev):
                self.page.close(dialogo_abono_exito)
                exportar_recibo_abono_pdf(self.page, id_nuevo_pago)

            dialogo_abono_exito = ft.AlertDialog(
                title=ft.Row([ft.Icon(ft.icons.CHECK_CIRCLE, color=ft.colors.GREEN), ft.Text("Abono Registrado", weight=ft.FontWeight.BOLD)]),
                content=ft.Text(f"Se registró correctamente el abono de {simb_c} {monto:.2f} para el ticket {cod}.\n\n¿Desea imprimir el recibo de abono en PDF térmico?"),
                actions=[
                    ft.TextButton("No, Cerrar", on_click=lambda _: self.page.close(dialogo_abono_exito)),
                    ft.ElevatedButton("Imprimir Recibo", icon=ft.icons.PRINT, bgcolor=ft.colors.BLUE_700, color=ft.colors.WHITE, on_click=imprimir_recibo_accion)
                ]
            )
            self.page.open(dialogo_abono_exito)
        except Exception as ex:
            print(f"Error registrando abono: {ex}")
            self.page.open(ft.SnackBar(ft.Text(f"❌ Error al registrar abono: {ex}"), bgcolor=ft.colors.RED))
        finally:
            if btn:
                btn.disabled = False
                self.page.update()

    def abrir_historial_credito(self, id_v, cod, cli):
        self.tabla_historial_abonos.rows.clear()
        self.lbl_historial_titulo.value = f"Abonos registrados para Ticket: {cod} ({cli})"
        try:
            with obtener_cursor() as cursor:
                cursor.execute("""
                    SELECT id_pago, fecha, hora, monto, metodo_pago, usuario, observaciones
                    FROM pagos_credito WHERE id_venta = %s ORDER BY fecha DESC, hora DESC
                """, (id_v,))
                filas = cursor.fetchall()
                if filas:
                    for f in filas:
                        id_p_hist = f[0]
                        btn_recibo = ft.IconButton(
                            icon=ft.icons.PRINT, icon_color=ft.colors.BLUE_700, tooltip="Reimprimir Recibo",
                            on_click=lambda ev, ip=id_p_hist: exportar_recibo_abono_pdf(self.page, ip)
                        )
                        self.tabla_historial_abonos.rows.append(ft.DataRow(cells=[
                            ft.DataCell(ft.Text(str(f[1]))),
                            ft.DataCell(ft.Text(str(f[2]))),
                            ft.DataCell(ft.Text(f"{float(f[3]):.2f}", weight=ft.FontWeight.BOLD, color=ft.colors.GREEN_800)),
                            ft.DataCell(ft.Text(str(f[4]))),
                            ft.DataCell(ft.Text(str(f[5]))),
                            ft.DataCell(ft.Text(str(f[6] or "-"))),
                            ft.DataCell(btn_recibo)
                        ]))
                else:
                    self.tabla_historial_abonos.rows.append(ft.DataRow(cells=[
                        ft.DataCell(ft.Text("Sin abonos registrados aún.")),
                        ft.DataCell(ft.Text("")), ft.DataCell(ft.Text("")),
                        ft.DataCell(ft.Text("")), ft.DataCell(ft.Text("")), ft.DataCell(ft.Text("")),
                        ft.DataCell(ft.Text(""))
                    ]))
            self.page.open(self.dialogo_historial_abonos)
        except Exception as ex:
            print(f"Error historial abonos: {ex}")

    def confirmar_devolucion_garantia(self, id_v: int, cod_ticket: str, cliente: str, monto_gar: float, moneda_gar: str):
        simb_g = "$" if str(moneda_gar or "PEN").upper() == "USD" else "S/"

        def ejecutar_devolucion(ev):
            ev.control.disabled = True
            self.page.update()
            try:
                dt_dev = ahora_local()
                with obtener_cursor(commit=True) as cursor:
                    cursor.execute(
                        "SELECT COALESCE(garantia_estado, 'NINGUNA') FROM ventas WHERE id_venta = %s FOR UPDATE",
                        (id_v,)
                    )
                    row_est = cursor.fetchone()
                    if not row_est or row_est[0] != "EN_CUSTODIA":
                        self.page.close(dlg_dev_gar)
                        self.page.open(ft.SnackBar(ft.Text("⚠️ La garantía de este ticket ya fue devuelta."), bgcolor=ft.colors.ORANGE_800))
                        self.cargar_cuentas_cobrar()
                        return

                    cursor.execute("""
                        UPDATE ventas
                        SET garantia_estado = 'DEVUELTA',
                            garantia_fecha_devolucion = %s
                        WHERE id_venta = %s AND garantia_estado = 'EN_CUSTODIA'
                    """, (dt_dev, id_v))

                self.page.close(dlg_dev_gar)
                DataManager.recargar_alertas_vencimiento()
                if hasattr(self.page, "fn_actualizar_alertas_pos") and callable(self.page.fn_actualizar_alertas_pos):
                    self.page.fn_actualizar_alertas_pos(False)
                self.cargar_cuentas_cobrar()
                self.cargar_datos_cajas()
                self.page.open(ft.SnackBar(
                    ft.Text(f"✅ Garantía de {simb_g} {monto_gar:.2f} devuelta a {cliente} ({cod_ticket}). Registrada en Arqueo de Caja.", color=ft.colors.WHITE),
                    bgcolor=ft.colors.GREEN_700
                ))
            except Exception as ex:
                print(f"Error devolviendo garantía: {ex}")
                self.page.open(ft.SnackBar(ft.Text(f"❌ Error al devolver garantía: {ex}", color=ft.colors.WHITE), bgcolor=ft.colors.RED))

        dlg_dev_gar = ft.AlertDialog(
            title=ft.Row([
                ft.Icon(ft.icons.ASSIGNMENT_RETURN_OUTLINED, color="#1D4ED8"),
                ft.Text("Confirmar Devolución de Garantía", weight=ft.FontWeight.BOLD, size=16)
            ], spacing=8),
            content=ft.Text(
                f"¿Confirmas la devolución física de la garantía en custodia al cliente?\n\n"
                f"• Ticket: {cod_ticket}\n"
                f"• Cliente: {cliente}\n"
                f"• Garantía a devolver: {simb_g} {monto_gar:.2f}\n\n"
                f"Esta salida quedará registrada en el Arqueo de Caja del día sin afectar las ventas ni la utilidad."
            ),
            actions=[
                ft.TextButton("Cancelar", on_click=lambda _: self.page.close(dlg_dev_gar)),
                ft.ElevatedButton(
                    "Confirmar Devolución",
                    icon=ft.icons.CHECK_CIRCLE_OUTLINE,
                    bgcolor="#1D4ED8",
                    color=ft.colors.WHITE,
                    on_click=ejecutar_devolucion
                )
            ]
        )
        self.page.open(dlg_dev_gar)

    def cargar_cuentas_cobrar(self, e=None):
        self.tabla_creditos.rows.clear()
        busqueda = (self.input_buscar_credito.value or "").strip().lower()
        solo_pend = self.check_solo_pendientes.value

        try:
            with obtener_cursor() as cursor:
                cursor.execute("""
                    SELECT v.id_venta, v.codigo_ticket, v.fecha_emision, v.cliente_nombre, v.cliente_dni,
                           v.total_pen, v.estado,
                           COALESCE(SUM(CASE WHEN p.id_pago IS NOT NULL AND COALESCE(p.metodo_pago, '') != 'Dólares' THEN p.monto ELSE 0 END), 0) AS abonado_pen,
                           COALESCE(SUM(CASE WHEN p.metodo_pago = 'Dólares' THEN p.monto ELSE 0 END), 0) AS abonado_usd,
                           COALESCE(v.total_usd, 0),
                           v.fecha_vencimiento,
                           COALESCE(v.garantia_adelanto, 0),
                           COALESCE(v.garantia_moneda, 'PEN'),
                           COALESCE(v.garantia_estado, 'NINGUNA')
                    FROM ventas v
                    LEFT JOIN pagos_credito p ON p.id_venta = v.id_venta
                    WHERE v.condicion_pago = 'Crédito'
                      AND v.estado NOT IN ('Pagada', 'Anulada')
                    GROUP BY v.id_venta, v.codigo_ticket, v.fecha_emision, v.hora_emision,
                             v.cliente_nombre, v.cliente_dni, v.total_pen, v.estado,
                             v.total_usd, v.fecha_vencimiento, v.garantia_adelanto,
                             v.garantia_moneda, v.garantia_estado
                    ORDER BY v.fecha_emision DESC, v.hora_emision DESC
                """)
                filas = cursor.fetchall()

            total_deuda_global = 0.0
            total_deuda_usd = 0.0
            for f in filas:
                id_v, cod, fec, cli, dni, total_venta, est, abonado_pen_raw, abonado_usd_raw, total_usd, f_venc, gar_monto, gar_mon, gar_est = f
                tot_pen = float(total_venta or 0.0)
                tot_usd = float(total_usd or 0.0)
                ab_pen_bd = float(abonado_pen_raw or 0.0)
                ab_usd_bd = float(abonado_usd_raw or 0.0)

                es_mixto_cred = (tot_pen > 0 and tot_usd > 0)
                es_usd_cred = (tot_usd > 0 and tot_pen <= 0)

                if es_mixto_cred:
                    ab_pen = ab_pen_bd
                    ab_usd = ab_usd_bd
                    saldo_pen = max(0.0, round(tot_pen - ab_pen, 2))
                    saldo_usd = max(0.0, round(tot_usd - ab_usd, 2))
                elif es_usd_cred:
                    ab_pen = 0.0
                    ab_usd = ab_usd_bd + ab_pen_bd
                    saldo_pen = 0.0
                    saldo_usd = max(0.0, round(tot_usd - ab_usd, 2))
                else:
                    ab_pen = ab_pen_bd + ab_usd_bd
                    ab_usd = 0.0
                    saldo_pen = max(0.0, round(tot_pen - ab_pen, 2))
                    saldo_usd = 0.0

                gar_val = float(gar_monto or 0.0)
                gar_mon_str = str(gar_mon or "PEN").upper()
                gar_est_str = str(gar_est or "NINGUNA").upper()

                cli_str = str(cli or "VARIOS")
                dni_str = str(dni or "-")
                cod_str = str(cod or "")

                if busqueda:
                    if busqueda not in cli_str.lower() and busqueda not in dni_str.lower() and busqueda not in cod_str.lower():
                        continue

                es_liquidado = (saldo_pen <= 0.01 and saldo_usd <= 0.01)
                if solo_pend and es_liquidado and gar_est_str != "EN_CUSTODIA":
                    continue

                if not es_liquidado:
                    total_deuda_global += saldo_pen
                    total_deuda_usd += saldo_usd

                badges_col = [
                    ft.Container(
                        content=ft.Text("LIQUIDADO" if es_liquidado else "PENDIENTE", size=11, weight=ft.FontWeight.BOLD, color=ft.colors.WHITE),
                        bgcolor=ft.colors.GREEN_700 if es_liquidado else ft.colors.ORANGE_800,
                        padding=ft.padding.symmetric(horizontal=8, vertical=4),
                        border_radius=6
                    )
                ]
                if gar_val > 0 and gar_est_str in ("EN_CUSTODIA", "DEVUELTA"):
                    simb_g = "$" if gar_mon_str == "USD" else "S/"
                    en_custodia = (gar_est_str == "EN_CUSTODIA")
                    badges_col.append(
                        ft.Container(
                            content=ft.Text(
                                f"🔒 Garantía: {simb_g} {gar_val:.2f} (En custodia)" if en_custodia else f"🔓 Garantía: {simb_g} {gar_val:.2f} (Devuelta)",
                                size=10,
                                weight=ft.FontWeight.BOLD,
                                color="#1E40AF" if en_custodia else "#475569"
                            ),
                            bgcolor="#DBEAFE" if en_custodia else "#F1F5F9",
                            border=ft.border.all(1, "#3B82F6" if en_custodia else "#CBD5E1"),
                            padding=ft.padding.symmetric(horizontal=6, vertical=2),
                            border_radius=5
                        )
                    )

                mon_def_btn = "USD" if (saldo_usd > 0.01 and saldo_pen <= 0.01) else "PEN"
                saldo_def_btn = saldo_usd if mon_def_btn == "USD" else saldo_pen
                btn_abono = ft.IconButton(
                    icon=ft.icons.PAYMENTS, icon_color=ft.colors.GREEN_700, tooltip="Abonar / Cobrar",
                    disabled=es_liquidado,
                    on_click=lambda ev, iv=id_v, c=cod_str, cl=cli_str, s=saldo_def_btn, mc=mon_def_btn, sp=saldo_pen, su=saldo_usd: self.abrir_cobro_credito(iv, c, cl, s, mc, sp, su)
                )
                btn_hist = ft.IconButton(
                    icon=ft.icons.RECEIPT_LONG, icon_color=ft.colors.BLUE_700, tooltip="Ver Pagos",
                    on_click=lambda ev, iv=id_v, c=cod_str, cl=cli_str: self.abrir_historial_credito(iv, c, cl)
                )
                controles_acciones = [btn_abono, btn_hist]
                if gar_val > 0 and gar_est_str == "EN_CUSTODIA":
                    btn_dev_gar = ft.ElevatedButton(
                        "Devolver Garantía",
                        icon=ft.icons.ASSIGNMENT_RETURN_OUTLINED,
                        bgcolor="#1D4ED8",
                        color=ft.colors.WHITE,
                        height=30,
                        style=ft.ButtonStyle(
                            padding=ft.padding.symmetric(horizontal=8, vertical=2)
                        ),
                        on_click=lambda ev, iv=id_v, c=cod_str, cl=cli_str, gm=gar_val, gmon=gar_mon_str: self.confirmar_devolucion_garantia(iv, c, cl, gm, gmon)
                    )
                    controles_acciones.append(btn_dev_gar)

                fec_str = str(fec)
                if f_venc:
                    try:
                        fv_dt = f_venc.date() if isinstance(f_venc, datetime.datetime) else f_venc
                        fec_str = f"{fec}\nVence: {fv_dt.strftime('%d/%m/%Y')}"
                    except Exception:
                        fec_str = f"{fec}\nVence: {f_venc}"

                if es_mixto_cred:
                    txt_tot_celda = f"S/ {tot_pen:.2f} | $ {tot_usd:.2f}"
                    txt_ab_celda = f"S/ {ab_pen:.2f} | $ {ab_usd:.2f}"
                    partes_s = []
                    if saldo_pen > 0.01:
                        partes_s.append(f"S/ {saldo_pen:.2f}")
                    if saldo_usd > 0.01:
                        partes_s.append(f"$ {saldo_usd:.2f}")
                    txt_saldo_celda = " | ".join(partes_s) if partes_s else "S/ 0.00 | $ 0.00"
                    tiene_saldo = (saldo_pen > 0.01 or saldo_usd > 0.01)
                elif es_usd_cred:
                    txt_tot_celda = f"$ {tot_usd:.2f}"
                    txt_ab_celda = f"$ {ab_usd:.2f}"
                    txt_saldo_celda = f"$ {saldo_usd:.2f}"
                    tiene_saldo = (saldo_usd > 0.01)
                else:
                    txt_tot_celda = f"{tot_pen:.2f}"
                    txt_ab_celda = f"{ab_pen:.2f}"
                    txt_saldo_celda = f"{saldo_pen:.2f}"
                    tiene_saldo = (saldo_pen > 0.01)

                self.tabla_creditos.rows.append(ft.DataRow(cells=[
                    ft.DataCell(ft.Text(cod_str, weight=ft.FontWeight.BOLD)),
                    ft.DataCell(ft.Text(fec_str, size=11)),
                    ft.DataCell(ft.Text(cli_str)),
                    ft.DataCell(ft.Text(dni_str)),
                    ft.DataCell(ft.Text(txt_tot_celda)),
                    ft.DataCell(ft.Text(txt_ab_celda, color=ft.colors.GREEN_800, weight=ft.FontWeight.BOLD)),
                    ft.DataCell(ft.Text(txt_saldo_celda, color=ft.colors.RED_700 if tiene_saldo else ft.colors.BLACK, weight=ft.FontWeight.BOLD)),
                    ft.DataCell(ft.Column(badges_col, spacing=3, tight=True)),
                    ft.DataCell(ft.Row(controles_acciones, spacing=2))
                ]))

            self.lbl_total_por_cobrar.value = (
                f"S/ {total_deuda_global:.2f} | $ {total_deuda_usd:.2f}"
                if total_deuda_usd > 0 else f"S/ {total_deuda_global:.2f}"
            )
            self.page.update()
        except Exception as ex:
            print(f"Error cargando creditos: {ex}")

    # --- LÓGICA DE GASTOS Y CAJA CHICA ---
    def abrir_nuevo_gasto(self, e=None):
        self.inp_gasto_concepto.value = ""
        self.inp_gasto_monto.value = ""
        self.inp_gasto_comp.value = ""
        self.drop_gasto_cat.value = "Suministros / Tienda"
        self.page.open(self.dialogo_nuevo_gasto)

    def guardar_gasto(self, e=None):
        btn = e.control if (e and hasattr(e, "control") and e.control) else getattr(self, "btn_guardar_gasto", None)
        if btn and btn.disabled:
            return
        if btn:
            btn.disabled = True
            self.page.update()

        try:
            con = (self.inp_gasto_concepto.value or "").strip()
            if not con:
                self.page.open(ft.SnackBar(ft.Text("Debe ingresar el concepto o motivo del gasto."), bgcolor=ft.colors.RED))
                return
            try:
                m = float((self.inp_gasto_monto.value or "").replace(",", ".").strip())
                if m <= 0:
                    self.page.open(ft.SnackBar(ft.Text("El monto debe ser mayor a 0."), bgcolor=ft.colors.RED))
                    return
            except ValueError:
                self.page.open(ft.SnackBar(ft.Text("Monto inválido."), bgcolor=ft.colors.RED))
                return

            ahora_pe = ahora_local()
            fecha_g = self.input_fecha_gastos.value if self.input_fecha_gastos.value else ahora_pe.date()
            usr = self.page.nombre_usuario if hasattr(self.page, 'nombre_usuario') and self.page.nombre_usuario else "Admin"

            with obtener_cursor(commit=True) as cursor:
                cursor.execute("""
                    INSERT INTO gastos (fecha, hora, concepto, monto, categoria, usuario, comprobante)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                """, (fecha_g, ahora_pe.time(), con, m, self.drop_gasto_cat.value, usr, (self.inp_gasto_comp.value or "").strip()))

            self.page.close(self.dialogo_nuevo_gasto)
            self.cargar_gastos_dia()
            self.cargar_datos_cajas()
            self.page.open(ft.SnackBar(ft.Text(f"✅ Gasto de S/ {m:.2f} registrado correctamente."), bgcolor=ft.colors.GREEN))
        except Exception as ex:
            print(f"Error guardando gasto: {ex}")
            self.page.open(ft.SnackBar(ft.Text(f"❌ Error al guardar gasto: {ex}"), bgcolor=ft.colors.RED))
        finally:
            if btn:
                btn.disabled = False
                self.page.update()

    def _eliminar_gasto_bd_confirmado(self, id_g):
        if getattr(self.page, "rol_usuario", None) != "admin":
            self.page.open(ft.SnackBar(ft.Text("Acceso denegado: Solo el administrador puede eliminar gastos.", color=ft.colors.WHITE), bgcolor=ft.colors.RED))
            return
        try:
            with obtener_cursor(commit=True) as cursor:
                cursor.execute("DELETE FROM gastos WHERE id_gasto = %s", (id_g,))
            self.cargar_gastos_dia()
            self.cargar_datos_cajas()
            self.page.open(ft.SnackBar(ft.Text("✅ Gasto eliminado correctamente."), bgcolor=ft.colors.GREEN))
        except Exception as ex:
            print(f"Error eliminando gasto: {ex}")
            self.page.open(ft.SnackBar(ft.Text(f"❌ Error al eliminar gasto: {ex}"), bgcolor=ft.colors.RED))

    def eliminar_gasto_bd(self, id_g):
        if self.fn_solicitar_password:
            self.fn_solicitar_password(lambda: self._eliminar_gasto_bd_confirmado(id_g))
        else:
            self._eliminar_gasto_bd_confirmado(id_g)

    def cargar_gastos_dia(self, e=None):
        self.tabla_gastos.rows.clear()
        fecha_g = self.input_fecha_gastos.value if self.input_fecha_gastos.value else fecha_local()

        try:
            with obtener_cursor() as cursor:
                cursor.execute("""
                    SELECT id_gasto, hora, concepto, categoria, monto, comprobante, usuario
                    FROM gastos WHERE fecha = %s ORDER BY hora DESC
                """, (fecha_g,))
                filas = cursor.fetchall()

            total_gas = 0.0
            for idx, f in enumerate(filas, 1):
                id_g, hora, con, cat, mon, comp, usr = f
                m_fl = float(mon or 0.0)
                total_gas += m_fl

                badge_cat = ft.Container(
                    content=ft.Text(str(cat or "General"), size=11, color=ft.colors.BLUE_900),
                    bgcolor=ft.colors.BLUE_50,
                    padding=ft.padding.symmetric(horizontal=8, vertical=4),
                    border_radius=6, border=ft.border.all(1, ft.colors.BLUE_200)
                )

                btn_borrar = ft.IconButton(
                    icon=ft.icons.DELETE_OUTLINE, icon_color=ft.colors.RED_600, tooltip="Eliminar Gasto",
                    on_click=lambda ev, ig=id_g: self.eliminar_gasto_bd(ig)
                )

                self.tabla_gastos.rows.append(ft.DataRow(cells=[
                    ft.DataCell(ft.Text(str(idx))),
                    ft.DataCell(ft.Text(str(hora))),
                    ft.DataCell(ft.Text(str(con))),
                    ft.DataCell(badge_cat),
                    ft.DataCell(ft.Text(f"{m_fl:.2f}", weight=ft.FontWeight.BOLD, color=ft.colors.RED_700)),
                    ft.DataCell(ft.Text(str(comp or "-"))),
                    ft.DataCell(ft.Text(str(usr or "Admin"))),
                    ft.DataCell(btn_borrar)
                ]))

            self.lbl_total_gastos_dia.value = f"S/ {total_gas:.2f}"
            self.page.update()
        except Exception as ex:
            print(f"Error cargando gastos: {ex}")

    # --- LÓGICA DE HISTORIAL DE CIERRES DE TURNO ---
    def cargar_historial_cierres(self, e=None):
        self.tabla_cierres_caja.rows.clear()
        try:
            with obtener_cursor() as cursor:
                cursor.execute("""
                    SELECT id_cierre, fecha, hora, usuario, monto_apertura,
                           efectivo_esperado, efectivo_real_conteo, diferencia, estado_cuadre,
                           COALESCE(estado, 'CERRADO')
                    FROM cierres_caja ORDER BY id_cierre DESC LIMIT 50
                """)
                filas = cursor.fetchall()
                if filas:
                    for f in filas:
                        cid, cfe, cho, cusr, cape, cesp, cfis, cdif, cest, est_turno = f
                        es_abierto_hist = (str(est_turno or "CERRADO").strip().upper() == "ABIERTO")
                        if es_abierto_hist:
                            lbl_badge = "ABIERTO"
                            color_est = "#0D9488"
                        else:
                            lbl_badge = str(cest)
                            color_est = ft.colors.GREEN_700 if cest == "CUADRADO" else (ft.colors.BLUE_700 if cest == "SOBRANTE" else ft.colors.RED_700)
                        badge_est = ft.Container(
                            content=ft.Text(lbl_badge, size=11, weight=ft.FontWeight.BOLD, color=ft.colors.WHITE),
                            bgcolor=color_est,
                            padding=ft.padding.symmetric(horizontal=8, vertical=4),
                            border_radius=6
                        )
                        btn_reimprimir = ft.IconButton(
                            icon=ft.icons.PRINT,
                            icon_color=ft.colors.GREY_400 if es_abierto_hist else ft.colors.BLUE_700,
                            disabled=es_abierto_hist,
                            tooltip="Turno en curso (cierre la caja para imprimir)" if es_abierto_hist else "Reimprimir Ticket de Cierre",
                            on_click=lambda ev, ic=cid: exportar_cierre_turno_pdf(self.page, ic)
                        )
                        self.tabla_cierres_caja.rows.append(ft.DataRow(cells=[
                            ft.DataCell(ft.Text(f"CC-{cid:05d}", weight=ft.FontWeight.BOLD)),
                            ft.DataCell(ft.Text(str(cfe))),
                            ft.DataCell(ft.Text(str(cho)[:8])),
                            ft.DataCell(ft.Text(str(cusr).upper())),
                            ft.DataCell(ft.Text(f"{float(cape):.2f}")),
                            ft.DataCell(ft.Text("-" if es_abierto_hist else f"{float(cesp):.2f}")),
                            ft.DataCell(ft.Text("-" if es_abierto_hist else f"{float(cfis):.2f}", weight=ft.FontWeight.BOLD)),
                            ft.DataCell(ft.Text("-" if es_abierto_hist else f"{float(cdif):+.2f}", weight=ft.FontWeight.BOLD, color=color_est)),
                            ft.DataCell(badge_est),
                            ft.DataCell(btn_reimprimir)
                        ]))
                else:
                    self.tabla_cierres_caja.rows.append(ft.DataRow(cells=[
                        ft.DataCell(ft.Text("No hay cierres de turno registrados aún.")),
                        ft.DataCell(ft.Text("")), ft.DataCell(ft.Text("")), ft.DataCell(ft.Text("")),
                        ft.DataCell(ft.Text("")), ft.DataCell(ft.Text("")), ft.DataCell(ft.Text("")),
                        ft.DataCell(ft.Text("")), ft.DataCell(ft.Text("")), ft.DataCell(ft.Text(""))
                    ]))
            self.page.update()
        except Exception as ex:
            print(f"Error cargando historial cierres: {ex}")

