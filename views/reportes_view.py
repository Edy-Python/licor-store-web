import flet as ft
import datetime
import pandas as pd
import os
import secrets
from database import obtener_cursor
from pdf_generator import exportar_ticket_pdf, exportar_proforma_pdf
from time_service import ahora_local, fecha_local
from .pos_view import DataManager
import ui_theme as ui

_MESES_CORTO = ("Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic")

class ReportesView(ft.Container):
    def __init__(self, page: ft.Page, fn_ver_nota_venta=None, fn_solicitar_password=None, fn_cargar_inventario=None,
                 fn_cargar_proforma_pos=None):
        super().__init__()
        self.page = page
        self.fn_ver_nota_venta = fn_ver_nota_venta
        self.fn_solicitar_password = fn_solicitar_password
        self.fn_cargar_inventario = fn_cargar_inventario
        self.fn_cargar_proforma_pos = fn_cargar_proforma_pos
        self.visible = False
        self._resumen_diario_chart = []

        # Contenedor principal sobre canvas limpio para resaltar tarjetas blancas
        self.padding = 8
        self.bgcolor = ui.CANVAS_BG
        self.border_radius = 0
        self.shadow = None
        self.border = None

        self.construir_interfaz()

    def construir_interfaz(self):
        # 1. Filtros de Fecha (DatePickers)
        self.dp_inicio = ft.DatePicker(on_change=self.cambiar_fecha_inicio, cancel_text="Cancelar", confirm_text="Seleccionar")
        self.dp_fin = ft.DatePicker(on_change=self.cambiar_fecha_fin, cancel_text="Cancelar", confirm_text="Seleccionar")
        self.page.overlay.extend([self.dp_inicio, self.dp_fin])

        self.filtro_rango_rep = ui.style_input(ft.Dropdown(
            label="Rango de Fechas",
            options=[
                ft.dropdown.Option("Hoy"),
                ft.dropdown.Option("Ayer"),
                ft.dropdown.Option("Personalizado")
            ],
            value="Hoy", col={"xs": 12, "sm": 12, "md": 3, "lg": 3, "xl": 3},
            on_change=self.cambiar_filtro_reportes
        ))

        self.input_fecha_inicio = ui.style_input(ft.TextField(
            label="Inicio", hint_text="YYYY-MM-DD", read_only=True, visible=False,
            col={"xs": 10, "sm": 10, "md": 3}
        ))
        self.btn_cal_inicio = ft.IconButton(
            icon=ft.icons.CALENDAR_MONTH, icon_color=ui.PRIMARY, tooltip="Elegir fecha inicio",
            on_click=lambda _: self.page.open(self.dp_inicio), visible=False, col={"xs": 2, "sm": 2, "md": 1}
        )

        self.input_fecha_fin = ui.style_input(ft.TextField(
            label="Fin", hint_text="YYYY-MM-DD", read_only=True, visible=False,
            col={"xs": 10, "sm": 10, "md": 3}
        ))
        self.btn_cal_fin = ft.IconButton(
            icon=ft.icons.CALENDAR_MONTH, icon_color=ui.PRIMARY, tooltip="Elegir fecha fin",
            on_click=lambda _: self.page.open(self.dp_fin), visible=False, col={"xs": 2, "sm": 2, "md": 1}
        )

        self.btn_aplicar_fechas = ui.primary_btn(
            "Aplicar Rango", icon=ft.icons.CHECK,
            on_click=lambda _: self.cargar_ventas_diarias(),
            col={"xs": 12, "sm": 12, "md": 4}, visible=False
        )

        # 2. Búsqueda y Resultados en Reportes
        self.lista_resultados_reporte = ft.ListView(spacing=2, padding=5, visible=False, height=150)
        self.input_buscar_reporte = ui.style_input(ft.TextField(
            label="Buscar producto en el historial de ventas...",
            prefix_icon=ft.icons.SEARCH,
            suffix=ft.IconButton(ft.icons.CLEAR, icon_size=18, on_click=self.limpiar_busqueda_reporte),
            on_change=self.buscar_dinamico_reporte,
            on_submit=lambda _: self.cargar_ventas_diarias(),
            col={"xs": 12, "sm": 12, "md": 6, "lg": 6, "xl": 7},
        ))

        self.fila_fechas_personalizadas = ft.ResponsiveRow(
            [self.input_fecha_inicio, self.btn_cal_inicio, self.input_fecha_fin, self.btn_cal_fin, self.btn_aplicar_fechas],
            spacing=8, run_spacing=8,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            visible=False,
        )

        barra_filtros = ui.card_container(
            padding=14,
            content=ft.Column([
                ft.ResponsiveRow([
                    self.filtro_rango_rep,
                    self.input_buscar_reporte,
                    ui.success_btn(
                        "Exportar Excel",
                        icon=ft.icons.FILE_DOWNLOAD,
                        on_click=self.exportar_reporte_ventas_excel,
                        col={"xs": 12, "sm": 12, "md": 3, "lg": 3, "xl": 2},
                    ),
                ], spacing=10, run_spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                self.fila_fechas_personalizadas,
                self.lista_resultados_reporte,
            ], spacing=10, tight=True),
        )

        # 2b. 4 Tarjetas KPI Superiores (calculadas en Python sobre filas ya consultadas)
        self.lbl_kpi_ventas_val = ft.Text("S/ 0.00", size=22, weight=ft.FontWeight.BOLD, color=ui.TEXT_PRIMARY)
        self.lbl_kpi_ventas_sub = ft.Text("Rango: Hoy", size=12, color=ui.TEXT_MUTED)

        self.lbl_kpi_utilidad_val = ft.Text("S/ 0.00", size=22, weight=ft.FontWeight.BOLD, color=ui.TEXT_PRIMARY)
        self.lbl_kpi_margen = ft.Text("Margen: 0.0%", size=11, weight=ft.FontWeight.BOLD, color="#15803D", no_wrap=True)
        pill_margen = ft.Row([
            ft.Container(
                content=self.lbl_kpi_margen,
                bgcolor="#DCFCE7",
                border_radius=20,
                padding=ft.padding.symmetric(horizontal=10, vertical=3),
            )
        ], tight=True)

        self.lbl_kpi_transacciones_val = ft.Text("0 Tickets", size=22, weight=ft.FontWeight.BOLD, color=ui.TEXT_PRIMARY)
        self.lbl_kpi_ticket_prom = ft.Text("Ticket Promedio: S/ 0.00", size=12, color=ui.TEXT_MUTED)

        self.lbl_kpi_dolares_val = ft.Text("$ 0.00", size=22, weight=ft.FontWeight.BOLD, color=ui.TEXT_PRIMARY)
        self.lbl_kpi_dolares_sub = ft.Text("Utilidad: $ 0.00", size=12, color=ui.TEXT_MUTED)

        fila_kpis = ft.ResponsiveRow(
            [
                ui.kpi_card(
                    "Ventas Totales (S/)",
                    self.lbl_kpi_ventas_val,
                    self.lbl_kpi_ventas_sub,
                    icon=ft.icons.TRENDING_UP,
                    icon_color=ui.SUCCESS,
                    padding=16,
                    col={"xs": 12, "sm": 6, "md": 6, "lg": 3},
                ),
                ui.kpi_card(
                    "Utilidad Neta (S/)",
                    self.lbl_kpi_utilidad_val,
                    pill_margen,
                    icon=ft.icons.PAYMENTS,
                    icon_color=ui.SUCCESS_DARK,
                    padding=16,
                    col={"xs": 12, "sm": 6, "md": 6, "lg": 3},
                ),
                ui.kpi_card(
                    "Transacciones",
                    self.lbl_kpi_transacciones_val,
                    self.lbl_kpi_ticket_prom,
                    icon=ft.icons.RECEIPT_LONG,
                    icon_color=ui.PRIMARY,
                    padding=16,
                    col={"xs": 12, "sm": 6, "md": 6, "lg": 3},
                ),
                ui.kpi_card(
                    "Total Dólares ($)",
                    self.lbl_kpi_dolares_val,
                    self.lbl_kpi_dolares_sub,
                    icon=ft.icons.ATTACH_MONEY,
                    icon_color=ui.TEAL,
                    padding=16,
                    col={"xs": 12, "sm": 6, "md": 6, "lg": 3},
                ),
            ],
            spacing=14,
            run_spacing=14,
        )

        # 3. Gráfico de Barras y Top 5 Productos más Vendidos (Fila Analítica lg=7 + lg=5)
        self.grafico_rotacion = ft.BarChart(
            bar_groups=[],
            min_y=0,
            left_axis=ft.ChartAxis(labels_size=48),
            bottom_axis=ft.ChartAxis(labels=[], labels_size=36),
            border=ft.border.only(bottom=ft.BorderSide(1, ui.CARD_BORDER)),
            horizontal_grid_lines=ft.ChartGridLines(color=ui.CARD_BORDER, width=1, dash_pattern=[4, 4]),
            tooltip_bgcolor=ui.SIDEBAR_BG,
            interactive=True,
            expand=True,
        )

        leyenda_grafico = ft.Row(
            [
                ft.Row([
                    ft.Container(width=10, height=10, bgcolor=ui.PRIMARY, border_radius=3),
                    ft.Text("Ventas (S/)", size=12, color=ui.TEXT_SECONDARY, weight=ft.FontWeight.W_500),
                ], spacing=6, tight=True),
                ft.Row([
                    ft.Container(width=10, height=10, bgcolor=ui.SUCCESS, border_radius=3),
                    ft.Text("Utilidad (S/)", size=12, color=ui.TEXT_SECONDARY, weight=ft.FontWeight.W_500),
                ], spacing=6, tight=True),
            ],
            spacing=14,
            tight=True,
        )

        self.contenedor_grafico = ui.card_container(
            padding=18,
            col={"xs": 12, "lg": 7},
            content=ft.Column([
                ui.section_header("Ventas y Utilidades Diarias", icon=ft.icons.BAR_CHART, icon_color=ui.PRIMARY, trailing=leyenda_grafico),
                ft.Container(content=self.grafico_rotacion, height=250, padding=ft.padding.only(top=10, right=8)),
            ], spacing=10, tight=True),
        )

        self.col_top_productos = ft.Column(spacing=14, scroll=ft.ScrollMode.AUTO)
        self.contenedor_top_productos = ui.card_container(
            padding=18,
            col={"xs": 12, "lg": 5},
            content=ft.Column([
                ui.section_header("Top 5 Productos más Vendidos", icon=ft.icons.TRENDING_UP, icon_color=ui.PRIMARY),
                ft.Container(content=self.col_top_productos, height=250, padding=ft.padding.only(top=6)),
            ], spacing=10, tight=True),
        )

        fila_analitica = ft.ResponsiveRow(
            [self.contenedor_grafico, self.contenedor_top_productos],
            spacing=14,
            run_spacing=14,
        )

        # 4. Tabla de Ventas Diarias
        self.tabla_ventas_diarias = ui.style_table(ft.DataTable(
            column_spacing=24,
            columns=[
                ft.DataColumn(ft.Text("Ticket")),
                ft.DataColumn(ft.Text("Fecha y Hora")),
                ft.DataColumn(ft.Text("Cliente / Estado")),
                ft.DataColumn(ft.Text("Total (S/)"), numeric=True),
                ft.DataColumn(ft.Text("Util (S/)", color=ui.SUCCESS_DARK), numeric=True),
                ft.DataColumn(ft.Text("Total ($)"), numeric=True),
                ft.DataColumn(ft.Text("Util ($)", color=ui.SUCCESS_DARK), numeric=True),
                ft.DataColumn(ft.Text("Acciones")),
            ],
            rows=[]
        ))

        tarjeta_historial = ui.card_container(
            padding=18,
            content=ft.Column([
                ui.section_header("Historial Detallado de Ventas Recientes", icon=ft.icons.HISTORY, icon_color=ui.PRIMARY),
                ft.Row([self.tabla_ventas_diarias], scroll=ft.ScrollMode.AUTO),
            ], spacing=12, tight=True),
        )

        # 5. Tab Gráficos
        self.tab_graficos = ft.Container(
            padding=ft.padding.only(top=14),
            visible=True,
            content=ft.Column([
                barra_filtros,
                fila_kpis,
                fila_analitica,
                tarjeta_historial,
            ], spacing=14)
        )

        # 6. Tab Auditoría y Utilidades
        self.tabla_auditoria = ui.style_table(ft.DataTable(
            column_spacing=24,
            columns=[
                ft.DataColumn(ft.Text("Fecha/Hora")),
                ft.DataColumn(ft.Text("Tipo")),
                ft.DataColumn(ft.Text("Ticket/Prod")),
                ft.DataColumn(ft.Text("Comentario/Justificación")),
            ],
            rows=[]
        ))
        self.lbl_utilidad_neta = ft.Text("S/ 0.00", size=24, weight=ft.FontWeight.BOLD, color=ui.SUCCESS_DARK)

        self.tab_auditoria = ft.Container(
            padding=ft.padding.only(top=14),
            visible=False,
            content=ft.Column([
                ft.ResponsiveRow([
                    ui.kpi_card(
                        "Utilidad Neta del Día",
                        self.lbl_utilidad_neta,
                        ft.Text("Resumen acumulado de ventas válidas hoy", size=12, color=ui.TEXT_MUTED),
                        icon=ft.icons.TRENDING_UP,
                        icon_color=ui.SUCCESS,
                        padding=16,
                        col={"xs": 12, "sm": 8, "md": 5, "lg": 4},
                    )
                ], spacing=14, run_spacing=14),
                ui.card_container(
                    padding=18,
                    content=ft.Column([
                        ui.section_header("Registro de Comentarios y Justificaciones", icon=ft.icons.ASSESSMENT, icon_color=ui.PRIMARY),
                        ft.Row([self.tabla_auditoria], scroll=ft.ScrollMode.AUTO),
                    ], spacing=12, tight=True),
                ),
            ], spacing=14)
        )

        # 6b. Tab Proformas Activas
        self.tab_proformas = self._construir_tab_proformas()

        # 7. Tabs de navegación de Reportes (solo las 3 pestañas reales, con íconos en línea e indicador #2563EB)
        self.tabs_reportes = ui.style_tabs(ft.Tabs(
            selected_index=0,
            on_change=self.cambiar_pestana_reportes,
            tabs=[
                ft.Tab(tab_content=ft.Row([
                    ft.Icon(ft.icons.SHOW_CHART, size=18),
                    ft.Text("Historial y Gráficos", size=13, weight=ft.FontWeight.W_600),
                ], spacing=6, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)),
                ft.Tab(tab_content=ft.Row([
                    ft.Icon(ft.icons.ASSESSMENT, size=18),
                    ft.Text("Auditoría y Utilidades", size=13, weight=ft.FontWeight.W_600),
                ], spacing=6, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)),
                ft.Tab(tab_content=ft.Row([
                    ft.Icon(ft.icons.DESCRIPTION, size=18),
                    ft.Text("Proformas Activas", size=13, weight=ft.FontWeight.W_600),
                ], spacing=6, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)),
            ]
        ))

        encabezado_reportes = ui.card_container(
            padding=ft.padding.only(left=20, right=20, top=16, bottom=0),
            content=ft.Column([
                ft.Text("Centro de Reportes y Analítica", size=20, weight=ft.FontWeight.W_700, color=ui.TEXT_PRIMARY),
                self.tabs_reportes,
            ], spacing=6, tight=True),
        )

        # Montaje del contenedor
        self.content = ft.Column([
            encabezado_reportes,
            self.tab_graficos,
            self.tab_auditoria,
            self.tab_proformas
        ], spacing=0)

    # --- CONTROLADORES DE FECHA Y FILTROS ---
    def cambiar_fecha_inicio(self, e):
        if self.dp_inicio.value:
            self.input_fecha_inicio.value = self.dp_inicio.value.strftime("%Y-%m-%d")
            self.page.update()

    def cambiar_fecha_fin(self, e):
        if self.dp_fin.value:
            self.input_fecha_fin.value = self.dp_fin.value.strftime("%Y-%m-%d")
            self.page.update()

    def cambiar_filtro_reportes(self, e):
        es_personalizado = (self.filtro_rango_rep.value == "Personalizado")
        self.input_fecha_inicio.visible = es_personalizado
        self.btn_cal_inicio.visible = es_personalizado
        self.input_fecha_fin.visible = es_personalizado
        self.btn_cal_fin.visible = es_personalizado
        self.btn_aplicar_fechas.visible = es_personalizado
        self.fila_fechas_personalizadas.visible = es_personalizado
        self.page.update()
        if not es_personalizado:
            self.cargar_ventas_diarias()

    def cambiar_pestana_reportes(self, e):
        idx = e.control.selected_index
        self.tab_graficos.visible = (idx == 0)
        self.tab_auditoria.visible = (idx == 1)
        self.tab_proformas.visible = (idx == 2)
        if idx == 2:
            self.cargar_proformas(actualizar_pagina=False)
        self.page.update()

    def refrescar_datos(self):
        self.cargar_ventas_diarias()
        self.cargar_auditoria_y_utilidad()
        if getattr(self, "tab_proformas", None) is not None and self.tab_proformas.visible:
            self.cargar_proformas(actualizar_pagina=False)

    # --- PESTAÑA: PROFORMAS ACTIVAS ---
    def _construir_tab_proformas(self):
        self.filtro_estado_pf = ft.SegmentedButton(
            selected={"Activas"},
            allow_multiple_selection=False,
            on_change=self._cambiar_filtro_pf,
            segments=[
                ft.Segment(value="Activas", label=ft.Text("Activas")),
                ft.Segment(value="Vencidas", label=ft.Text("Vencidas")),
                ft.Segment(value="Convertidas", label=ft.Text("Convertidas")),
                ft.Segment(value="Todas", label=ft.Text("Todas")),
            ]
        )
        self.input_buscar_pf = ui.style_input(ft.TextField(
            label="Buscar por código, cliente o DNI...", prefix_icon=ft.icons.SEARCH,
            on_submit=lambda e: self.cargar_proformas(),
            expand=True
        ))
        self.lbl_resumen_pf = ft.Text("", size=12, color=ui.TEXT_MUTED, weight=ft.FontWeight.W_500)
        self.tabla_proformas = ui.style_table(ft.DataTable(
            column_spacing=20,
            columns=[
                ft.DataColumn(ft.Text("Código")),
                ft.DataColumn(ft.Text("Emisión")),
                ft.DataColumn(ft.Text("Vence")),
                ft.DataColumn(ft.Text("Cliente")),
                ft.DataColumn(ft.Text("Total (S/)"), numeric=True),
                ft.DataColumn(ft.Text("Total ($)"), numeric=True),
                ft.DataColumn(ft.Text("Ítems"), numeric=True),
                ft.DataColumn(ft.Text("Estado")),
                ft.DataColumn(ft.Text("Acciones")),
            ],
            rows=[]
        ))
        return ft.Container(
            padding=ft.padding.only(top=14),
            visible=False,
            content=ft.Column([
                ui.card_container(
                    padding=16,
                    content=ft.Column([
                        ft.Row([
                            self.filtro_estado_pf,
                            ui.outline_btn("Actualizar", icon=ft.icons.REFRESH, height=40, on_click=lambda e: self.cargar_proformas()),
                        ], wrap=True, spacing=12, run_spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                        ft.Row([self.input_buscar_pf]),
                    ], spacing=12, tight=True),
                ),
                ui.card_container(
                    padding=18,
                    content=ft.Column([
                        ui.section_header("Listado de Proformas", icon=ft.icons.DESCRIPTION, icon_color=ui.PRIMARY, trailing=self.lbl_resumen_pf),
                        ft.Row([self.tabla_proformas], scroll=ft.ScrollMode.AUTO),
                    ], spacing=12, tight=True),
                ),
            ], spacing=14)
        )

    def _cambiar_filtro_pf(self, e):
        # Flet 0.23: e.data llega como lista JSON con el segmento seleccionado
        try:
            import json
            sel = json.loads(e.data) if e.data else []
            if sel:
                self.filtro_estado_pf.selected = {str(sel[0])}
        except Exception:
            pass
        self.cargar_proformas()

    @staticmethod
    def _badge_pf(texto: str, fondo: str, color: str) -> ft.Container:
        return ft.Container(
            padding=ft.padding.symmetric(horizontal=8, vertical=2),
            bgcolor=fondo, border_radius=10,
            content=ft.Text(texto, size=11, color=color, weight=ft.FontWeight.BOLD)
        )

    def cargar_proformas(self, actualizar_pagina: bool = True):
        if not hasattr(self, "tabla_proformas"):
            return
        filtro = next(iter(self.filtro_estado_pf.selected or {"Activas"}), "Activas")
        busq = (self.input_buscar_pf.value or "").strip().lower()
        hoy = fecha_local()
        self.tabla_proformas.rows.clear()
        try:
            with obtener_cursor() as cursor:
                cursor.execute("""
                    SELECT pr.id, pr.fecha_emision, pr.fecha_vencimiento, COALESCE(pr.dias_vigencia, 7),
                           COALESCE(NULLIF(TRIM(pr.estado), ''), 'Activa'),
                           COALESCE(NULLIF(TRIM(pr.cliente_nombre), ''), NULLIF(c.nombre_razon_social, ''), c.nombre, ''),
                           COALESCE(NULLIF(TRIM(pr.cliente_dni), ''), NULLIF(c.numero_documento, ''), ''),
                           pr.total, pr.total_pen, pr.total_usd, COALESCE(pr.moneda, 'PEN'),
                           (SELECT COUNT(*) FROM detalle_proformas dp WHERE dp.id_proforma = pr.id),
                           pr.id_venta_convertida
                    FROM proformas pr
                    LEFT JOIN clientes c ON CAST(pr.id_cliente AS CHAR) COLLATE utf8mb4_general_ci = c.dni COLLATE utf8mb4_general_ci
                    ORDER BY pr.id DESC
                    LIMIT 500
                """)
                filas = cursor.fetchall()
        except Exception as ex:
            self.lbl_resumen_pf.value = f"Error cargando proformas: {ex}"
            if actualizar_pagina:
                self.page.update()
            return

        es_admin = getattr(self.page, "rol_usuario", None) == "admin"
        mostrados = 0
        for f in filas:
            id_pf, f_emi, f_venc, dias, estado, cli, dni, total, t_pen, t_usd, moneda, n_items, id_vta = f
            if f_venc is None and f_emi is not None:
                try:
                    f_venc = f_emi + datetime.timedelta(days=int(dias or 7))
                except Exception:
                    f_venc = None
            if isinstance(f_venc, datetime.datetime):
                f_venc = f_venc.date()
            estado_ef = estado
            if estado == "Pendiente":
                estado_ef = "Activa"
            if estado_ef == "Activa" and f_venc is not None and f_venc < hoy:
                estado_ef = "Vencida"

            if filtro == "Activas" and estado_ef != "Activa":
                continue
            if filtro == "Vencidas" and estado_ef != "Vencida":
                continue
            if filtro == "Convertidas" and estado_ef != "Convertida":
                continue

            codigo = f"PF-{int(id_pf):08d}"
            cli_txt = str(cli or "").strip()
            if not cli_txt or cli_txt.upper() == "VARIOS":
                cli_txt = "Sin especificar"
            if busq and busq not in f"{codigo.lower()} {cli_txt.lower()} {str(dni or '').lower()}":
                continue

            # Totales PEN/USD (compatibilidad con proformas antiguas que solo tienen 'total')
            tot_pen = float(t_pen) if t_pen is not None else None
            tot_usd = float(t_usd) if t_usd is not None else None
            if tot_pen is None and tot_usd is None:
                if str(moneda).upper() == "USD":
                    tot_pen, tot_usd = 0.0, float(total or 0.0)
                else:
                    tot_pen, tot_usd = float(total or 0.0), 0.0
            tot_pen = tot_pen or 0.0
            tot_usd = tot_usd or 0.0

            if estado_ef == "Activa":
                restantes = (f_venc - hoy).days if f_venc else None
                txt_b = "Activa" if restantes is None else (
                    "Activa · vence hoy" if restantes == 0 else f"Activa · {restantes} día(s)"
                )
                badge = self._badge_pf(txt_b, "#DCFCE7", "#166534")
            elif estado_ef == "Vencida":
                badge = self._badge_pf("Vencida", "#FEE2E2", "#991B1B")
            elif estado_ef == "Convertida":
                badge = self._badge_pf(f"Convertida (Venta #{id_vta})" if id_vta else "Convertida", "#DBEAFE", "#1E40AF")
            else:
                badge = self._badge_pf(estado_ef, "#E2E8F0", "#334155")

            acciones = [
                ft.IconButton(
                    ft.icons.PICTURE_AS_PDF, icon_color=ft.colors.RED_700, tooltip="Ver / Reimprimir PDF",
                    data=(int(id_pf), codigo), on_click=self._click_pdf_proforma
                )
            ]
            if estado_ef in ("Activa", "Vencida"):
                acciones.append(ft.IconButton(
                    ft.icons.SHOPPING_CART_CHECKOUT, icon_color=ft.colors.GREEN_700,
                    tooltip="Cargar en POS / Convertir a Venta",
                    data=(int(id_pf), codigo, estado_ef), on_click=self._click_cargar_pos_proforma
                ))
                if es_admin:
                    acciones.append(ft.IconButton(
                        ft.icons.BLOCK, icon_color=ft.colors.GREY_700, tooltip="Anular proforma (solo admin)",
                        data=(int(id_pf), codigo), on_click=lambda e: self.anular_proforma(*e.control.data)
                    ))

            self.tabla_proformas.rows.append(ft.DataRow(cells=[
                ft.DataCell(ft.Text(codigo, weight=ft.FontWeight.BOLD)),
                ft.DataCell(ft.Text(f_emi.strftime("%d/%m/%Y") if f_emi else "-")),
                ft.DataCell(ft.Text(f_venc.strftime("%d/%m/%Y") if f_venc else "-",
                                    color="#991B1B" if estado_ef == "Vencida" else None)),
                ft.DataCell(ft.Text(cli_txt, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS,
                                    italic=(cli_txt == "Sin especificar"))),
                ft.DataCell(ft.Text(f"S/ {tot_pen:.2f}")),
                ft.DataCell(ft.Text(f"$ {tot_usd:.2f}")),
                ft.DataCell(ft.Text(str(int(n_items or 0)))),
                ft.DataCell(badge),
                ft.DataCell(ft.Row(acciones, spacing=0)),
            ]))
            mostrados += 1

        self.lbl_resumen_pf.value = f"{mostrados} proforma(s) — filtro: {filtro}"
        if actualizar_pagina:
            self.page.update()

    def _click_pdf_proforma(self, e):
        id_pf, codigo = e.control.data
        try:
            exportar_proforma_pdf(self.page, id_pf, codigo)
        except Exception as ex:
            self.page.open(ft.SnackBar(ft.Text(f"❌ Error al generar el PDF: {ex}", color=ft.colors.WHITE), bgcolor=ft.colors.RED))
            self.page.update()

    def _click_cargar_pos_proforma(self, e):
        id_pf, codigo, estado_ef = e.control.data
        if not callable(self.fn_cargar_proforma_pos):
            self.page.open(ft.SnackBar(ft.Text("⛔ La terminal de ventas no está disponible.", color=ft.colors.WHITE), bgcolor=ft.colors.RED))
            self.page.update()
            return
        if estado_ef != "Vencida":
            self.fn_cargar_proforma_pos(id_pf)
            return

        def continuar(ev):
            self.page.close(dlg)
            self.fn_cargar_proforma_pos(id_pf)

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text("Proforma vencida", color="#B45309", weight=ft.FontWeight.BOLD),
            content=ft.Text(
                f"La proforma {codigo} ya superó su fecha de vigencia.\n"
                "Los precios o el tipo de cambio pueden haber cambiado. "
                "Puedes cargarla igualmente y usar 'Actualizar a precios actuales' en el POS.\n\n¿Deseas continuar?"
            ),
            actions=[
                ft.TextButton("Cancelar", on_click=lambda ev: self.page.close(dlg)),
                ft.ElevatedButton("Cargar en POS", icon=ft.icons.SHOPPING_CART_CHECKOUT,
                                  bgcolor="#B45309", color=ft.colors.WHITE, on_click=continuar)
            ],
            actions_alignment=ft.MainAxisAlignment.END
        )
        self.page.open(dlg)

    def anular_proforma(self, id_pf, codigo):
        if getattr(self.page, "rol_usuario", None) != "admin":
            self.page.open(ft.SnackBar(ft.Text("⛔ Solo un administrador puede anular proformas.", color=ft.colors.WHITE), bgcolor=ft.colors.RED))
            self.page.update()
            return

        def confirmar(ev):
            if getattr(self.page, "rol_usuario", None) != "admin":
                self.page.close(dlg)
                return
            try:
                with obtener_cursor(commit=True) as cursor:
                    cursor.execute("SELECT COALESCE(estado, 'Activa') FROM proformas WHERE id = %s FOR UPDATE", (id_pf,))
                    r = cursor.fetchone()
                    if not r:
                        raise ValueError("La proforma no existe.")
                    if str(r[0]) == "Convertida":
                        raise ValueError("No se puede anular una proforma ya convertida en venta.")
                    cursor.execute("UPDATE proformas SET estado = 'Anulada' WHERE id = %s", (id_pf,))
                self.page.close(dlg)
                self.page.open(ft.SnackBar(ft.Text(f"Proforma {codigo} anulada.", color=ft.colors.WHITE), bgcolor=ft.colors.GREEN_700))
                self.cargar_proformas(actualizar_pagina=False)
            except Exception as ex:
                self.page.close(dlg)
                self.page.open(ft.SnackBar(ft.Text(f"❌ {ex}", color=ft.colors.WHITE), bgcolor=ft.colors.RED))
            self.page.update()

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text("Anular proforma", weight=ft.FontWeight.BOLD),
            content=ft.Text(f"¿Confirmas anular la proforma {codigo}? Esta acción no afecta el inventario."),
            actions=[
                ft.TextButton("Cancelar", on_click=lambda ev: self.page.close(dlg)),
                ft.ElevatedButton("Anular", bgcolor=ft.colors.RED_700, color=ft.colors.WHITE, on_click=confirmar)
            ],
            actions_alignment=ft.MainAxisAlignment.END
        )
        self.page.open(dlg)

    # --- BÚSQUEDA DINÁMICA DE REPORTES EN MEMORIA (0 CONSULTAS SQL) ---
    def seleccionar_auto_reporte(self, nombre):
        self.input_buscar_reporte.value = nombre
        self.lista_resultados_reporte.visible = False
        self.cargar_ventas_diarias()

    def ejecutar_buscar_reporte(self, busqueda: str):
        try:
            coincidencias = DataManager.buscar_productos(busqueda=busqueda, limite=20)
            self.lista_resultados_reporte.controls.clear()
            vistos = set()
            for prod in coincidencias:
                n = str(prod.get("nombre", "")).strip()
                if n and n.lower() not in vistos:
                    vistos.add(n.lower())
                    self.lista_resultados_reporte.controls.append(
                        ft.ListTile(
                            title=ft.Text(n, size=13),
                            on_click=lambda e, nom=n: self.seleccionar_auto_reporte(nom)
                        )
                    )
            self.lista_resultados_reporte.visible = len(self.lista_resultados_reporte.controls) > 0
            self.page.update()
        except Exception:
            pass

    def buscar_dinamico_reporte(self, e):
        busqueda = (self.input_buscar_reporte.value or "").strip()
        if len(busqueda) < 2:
            self.lista_resultados_reporte.controls.clear()
            self.lista_resultados_reporte.visible = False
            self.cargar_ventas_diarias()
            return
        self.ejecutar_buscar_reporte(busqueda)

    def limpiar_busqueda_reporte(self, e):
        self.input_buscar_reporte.value = ""
        self.lista_resultados_reporte.controls.clear()
        self.lista_resultados_reporte.visible = False
        self.cargar_ventas_diarias()

    def _construir_condicion_fecha(self, columna="fecha_emision"):
        rango = self.filtro_rango_rep.value
        fecha_hoy = fecha_local()
        clausula = ""
        params = []
        if rango == "Hoy":
            clausula = f" AND {columna} = %s"
            params.append(fecha_hoy)
        elif rango == "Ayer":
            clausula = f" AND {columna} = %s"
            params.append(fecha_hoy - datetime.timedelta(days=1))
        elif rango == "Personalizado" and self.input_fecha_inicio.value and self.input_fecha_fin.value:
            clausula = f" AND {columna} BETWEEN %s AND %s"
            params.extend([self.input_fecha_inicio.value, self.input_fecha_fin.value])
        return clausula, params

    # --- LÓGICA DE VENTAS Y AUDITORÍA ---
    def cargar_ventas_diarias(self):
        self.tabla_ventas_diarias.rows.clear()

        def clic_ver(e):
            id_v, cod = e.control.data
            if self.fn_ver_nota_venta:
                self.fn_ver_nota_venta(id_v, cod)

        def clic_pdf(e):
            id_v, cod = e.control.data
            exportar_ticket_pdf(self.page, id_v, cod)

        def clic_anular(e):
            id_v, cod = e.control.data
            if self.fn_solicitar_password:
                self.fn_solicitar_password(lambda: self.anular_venta(id_v, cod))
            else:
                self.anular_venta(id_v, cod)

        try:
            busqueda_prod = self.input_buscar_reporte.value.strip()

            query = (
                "SELECT DISTINCT v.id_venta, v.codigo_ticket, v.fecha_emision, v.hora_emision, "
                "v.cliente_nombre, v.total_pen, v.utilidad_pen, v.total_usd, v.utilidad_usd, v.estado, v.condicion_pago, "
                "COALESCE(v.garantia_adelanto, 0), COALESCE(v.garantia_moneda, 'PEN'), COALESCE(v.garantia_estado, 'NINGUNA') "
                "FROM ventas v"
            )

            if busqueda_prod:
                query += " JOIN detalles_venta d ON v.id_venta = d.id_venta JOIN productos p ON d.id_producto = p.id_producto"

            query += " WHERE 1=1"
            cond_fecha, params = self._construir_condicion_fecha("v.fecha_emision")
            query += cond_fecha

            if busqueda_prod:
                query += " AND p.nombre LIKE %s"
                params.append(f"%{busqueda_prod}%")

            query += " ORDER BY v.id_venta DESC"

            mapa_tc_por_venta: dict[int, list[str]] = {}
            with obtener_cursor() as cursor:
                cursor.execute(query, tuple(params))
                filas = cursor.fetchall()

                if filas:
                    ids_ventas = [int(f[0]) for f in filas]
                    placeholders = ",".join(["%s"] * len(ids_ventas))
                    try:
                        cursor.execute(
                            f"""SELECT d.id_venta, p.nombre, d.tipo_cambio_aplicado
                                FROM detalles_venta d
                                JOIN productos p ON d.id_producto = p.id_producto
                                WHERE d.id_venta IN ({placeholders})
                                  AND d.tipo_cambio_aplicado IS NOT NULL
                                  AND d.tipo_cambio_aplicado > 0""",
                            tuple(ids_ventas)
                        )
                        for id_v_det, nom_p_det, tc_det in cursor.fetchall():
                            id_v_int = int(id_v_det)
                            tc_val = float(tc_det or 0.0)
                            if tc_val > 0:
                                mapa_tc_por_venta.setdefault(id_v_int, []).append(f"{nom_p_det}: TC {tc_val:.3f}")
                    except Exception:
                        pass

            total_ventas_pen = 0.0
            total_util_pen = 0.0
            total_ventas_usd = 0.0
            total_util_usd = 0.0
            cant_tickets_validos = 0
            cant_anuladas = 0
            resumen_diario: dict = {}

            for fila in filas:
                id_v, cod, fecha, hora, cliente, t_pen, u_pen, t_usd, u_usd, estado, cond_pago, gar_monto, gar_mon, gar_est = fila
                es_anulada = (estado == "Anulada")
                if not es_anulada:
                    val_tp = float(t_pen or 0.0)
                    val_up = float(u_pen or 0.0)
                    val_tu = float(t_usd or 0.0)
                    val_uu = float(u_usd or 0.0)
                    total_ventas_pen += val_tp
                    total_util_pen += val_up
                    total_ventas_usd += val_tu
                    total_util_usd += val_uu
                    cant_tickets_validos += 1

                    if isinstance(fecha, datetime.datetime):
                        f_key = fecha.date()
                    elif isinstance(fecha, datetime.date):
                        f_key = fecha
                    else:
                        f_str = str(fecha or "")[:10]
                        try:
                            f_key = datetime.date.fromisoformat(f_str)
                        except Exception:
                            f_key = f_str
                    if f_key not in resumen_diario:
                        resumen_diario[f_key] = [0.0, 0.0]
                    resumen_diario[f_key][0] += val_tp
                    resumen_diario[f_key][1] += val_up
                else:
                    cant_anuladas += 1

                color_texto = ui.DANGER if es_anulada else ui.TEXT_PRIMARY
                texto_cliente = f"{cliente} (ANULADO)" if es_anulada else f"{cliente if cliente else 'VARIOS'} - {cond_pago}"
                fecha_hora_str = f"{fecha}  {hora}"

                controles_cliente = [
                    ft.Text(texto_cliente, color=color_texto, weight=ft.FontWeight.BOLD if es_anulada else ft.FontWeight.NORMAL)
                ]

                lista_tc_items = mapa_tc_por_venta.get(int(id_v), [])
                if lista_tc_items:
                    controles_cliente.append(
                        ft.Text(
                            ", ".join(lista_tc_items),
                            size=10,
                            color="#1D4ED8",
                            weight=ft.FontWeight.W_600
                        )
                    )

                gar_val = float(gar_monto or 0.0)
                gar_est_str = str(gar_est or "NINGUNA").upper()
                if gar_val > 0 and gar_est_str in ("EN_CUSTODIA", "DEVUELTA"):
                    simb_g = "$" if str(gar_mon or "PEN").upper() == "USD" else "S/"
                    lbl_est_gar = "En custodia" if gar_est_str == "EN_CUSTODIA" else "Devuelta"
                    controles_cliente.append(
                        ft.Text(
                            f"Garantía: {simb_g} {gar_val:.2f} ({lbl_est_gar})",
                            size=10,
                            color="#1E40AF" if gar_est_str == "EN_CUSTODIA" else "#475569",
                            weight=ft.FontWeight.BOLD
                        )
                    )

                btn_ver = ft.IconButton(ft.icons.VISIBILITY, icon_size=18, icon_color=ui.PRIMARY, tooltip="Ver Ticket", data=(id_v, cod), on_click=clic_ver)
                btn_pdf = ft.IconButton(ft.icons.PICTURE_AS_PDF, icon_size=18, icon_color=ui.DANGER, tooltip="Exportar / Imprimir PDF", data=(id_v, cod), on_click=clic_pdf)
                btn_anular = ft.IconButton(ft.icons.CANCEL, icon_size=18, icon_color=ui.TEXT_MUTED if es_anulada else ui.DANGER, tooltip="Anular Venta", disabled=es_anulada, data=(id_v, cod), on_click=clic_anular)

                acciones = ft.Row([btn_ver, btn_pdf, btn_anular], spacing=0)

                self.tabla_ventas_diarias.rows.append(ft.DataRow(cells=[
                    ft.DataCell(ft.Text(cod, color=color_texto, weight=ft.FontWeight.W_600)),
                    ft.DataCell(ft.Text(fecha_hora_str, color=ui.DANGER if es_anulada else ui.TEXT_SECONDARY)),
                    ft.DataCell(ft.Column(controles_cliente, spacing=2, tight=True) if len(controles_cliente) > 1 else controles_cliente[0]),
                    ft.DataCell(ft.Text(f"S/ {t_pen:.2f}", color=color_texto)),
                    ft.DataCell(ft.Text(f"S/ {u_pen:.2f}", color=ui.DANGER if es_anulada else ui.SUCCESS_DARK, weight=ft.FontWeight.BOLD)),
                    ft.DataCell(ft.Text(f"$ {t_usd:.2f}", color=color_texto)),
                    ft.DataCell(ft.Text(f"$ {u_usd:.2f}", color=ui.DANGER if es_anulada else ui.SUCCESS_DARK, weight=ft.FontWeight.BOLD)),
                    ft.DataCell(acciones)
                ]))

            # Actualizar KPIs superiores en Python (0 SQL extra)
            margen_pct = (total_util_pen / total_ventas_pen * 100.0) if total_ventas_pen > 0 else 0.0
            ticket_prom = (total_ventas_pen / cant_tickets_validos) if cant_tickets_validos > 0 else 0.0
            rango_lbl = self.filtro_rango_rep.value or "Hoy"
            if rango_lbl == "Personalizado" and self.input_fecha_inicio.value and self.input_fecha_fin.value:
                rango_txt = f"{self.input_fecha_inicio.value} a {self.input_fecha_fin.value}"
            else:
                rango_txt = f"Rango: {rango_lbl}"
            if cant_anuladas > 0:
                rango_txt = f"{rango_txt} · {cant_anuladas} anulada(s)"

            self.lbl_kpi_ventas_val.value = f"S/ {total_ventas_pen:,.2f}"
            self.lbl_kpi_ventas_sub.value = rango_txt
            self.lbl_kpi_utilidad_val.value = f"S/ {total_util_pen:,.2f}"
            self.lbl_kpi_margen.value = f"Margen: {margen_pct:.1f}%"
            self.lbl_kpi_transacciones_val.value = f"{cant_tickets_validos} {'Ticket' if cant_tickets_validos == 1 else 'Tickets'}"
            self.lbl_kpi_ticket_prom.value = f"Ticket Promedio: S/ {ticket_prom:,.2f}"
            self.lbl_kpi_dolares_val.value = f"$ {total_ventas_usd:,.2f}"
            self.lbl_kpi_dolares_sub.value = f"Utilidad: $ {total_util_usd:,.2f}"

            self._resumen_diario_chart = [
                (f_k, vals[0], vals[1])
                for f_k, vals in sorted(resumen_diario.items(), key=lambda item: str(item[0]))
            ]

            self.tabla_ventas_diarias.update()
            self.actualizar_grafico_barras()
            self.page.update()
        except Exception as e:
            print(f"Error cargando ventas: {e}")
            self.page.open(ft.SnackBar(ft.Text("No se pudieron cargar las ventas.", color=ft.colors.WHITE), bgcolor=ft.colors.RED))

    def _resolver_factor_empaque(self, id_p: int, emp_str: str) -> int:
        """
        Determina la cantidad real de unidades contenidas en el tipo_empaque vendido,
        soportando empaques dinámicos '(xN)', registros de producto_empaques en DataManager y escalas clásicas.
        """
        emp_limpio = str(emp_str or "Unidad").strip()
        if emp_limpio.startswith("Mix "):
            return 1

        if "(x" in emp_limpio and emp_limpio.endswith(")"):
            try:
                factor_extraido = int(emp_limpio.split("(x")[-1].rstrip(")"))
                if factor_extraido > 0:
                    return factor_extraido
            except ValueError:
                pass

        prod_mem = DataManager.productos_por_id.get(int(id_p))
        if prod_mem:
            for pe in prod_mem.get("empaques", []):
                if str(pe.get("nombre_empaque", "")).strip().upper() == emp_limpio.upper():
                    return max(1, int(pe.get("unidades_contenidas", 1)))
            if emp_limpio.upper() == "EMPAQUE":
                unids_c = int(prod_mem.get("unidades_por_caja", 1) or 1)
                if unids_c > 1:
                    return unids_c

        multiplicadores_clasicos = {
            "UNIDAD": 1,
            "PACK-4": 4,
            "SIX-PACK": 6,
            "CAJA": 12,
            "PACK-15": 15,
            "PLANCHA": 24
        }
        return multiplicadores_clasicos.get(emp_limpio.upper(), 1)

    def anular_venta(self, id_v, cod_ticket):
        if getattr(self.page, "rol_usuario", None) != "admin":
            self.page.open(ft.SnackBar(ft.Text("Acceso denegado: Solo el administrador puede anular ventas.", color=ft.colors.WHITE), bgcolor=ft.colors.RED))
            return

        def confirmar_anulacion(e):
            if getattr(self.page, "rol_usuario", None) != "admin":
                self.page.open(ft.SnackBar(ft.Text("Acceso denegado: Solo el administrador puede anular ventas.", color=ft.colors.WHITE), bgcolor=ft.colors.RED))
                return
            e.control.disabled = True
            self.page.update()
            try:
                with obtener_cursor(commit=True) as cursor:
                    cursor.execute("SELECT estado FROM ventas WHERE id_venta = %s FOR UPDATE", (id_v,))
                    fila_v = cursor.fetchone()
                    if not fila_v or fila_v[0] == "Anulada":
                        self.page.close(dialogo_anular)
                        self.page.open(ft.SnackBar(ft.Text(f"El ticket {cod_ticket} ya se encuentra anulado.", color=ft.colors.WHITE), bgcolor=ft.colors.AMBER))
                        return

                    cursor.execute("UPDATE ventas SET estado = 'Anulada' WHERE id_venta = %s AND estado != 'Anulada'", (id_v,))

                    cursor.execute(
                        "SELECT id_producto, cantidad, tipo_empaque, unidades_contenidas FROM detalles_venta WHERE id_venta = %s",
                        (id_v,)
                    )
                    detalles = cursor.fetchall()

                    devoluciones_por_id: dict[int, int] = {}
                    for det in detalles:
                        id_p = int(det[0])
                        cant = int(det[1] or 0)
                        emp = str(det[2] or "Unidad")
                        try:
                            unids_hist = int(det[3]) if det[3] is not None else 0
                        except (TypeError, ValueError):
                            unids_hist = 0
                        factor = unids_hist if unids_hist > 0 else self._resolver_factor_empaque(id_p, emp)
                        devoluciones_por_id[id_p] = devoluciones_por_id.get(id_p, 0) + (cant * factor)

                    for id_p in sorted(devoluciones_por_id.keys()):
                        cursor.execute(
                            "UPDATE productos SET stock = stock + %s WHERE id_producto = %s",
                            (devoluciones_por_id[id_p], id_p)
                        )

                # Sincronizar inmediatamente DataManager y las vistas por almacén / sucursal
                DataManager.recargar_productos()
                DataManager.recargar_alertas_vencimiento()
                fn = getattr(self.page, "fn_actualizar_alertas_pos", None)
                if callable(fn):
                    fn(False)
                self.page.close(dialogo_anular)
                self.cargar_ventas_diarias()
                self.cargar_auditoria_y_utilidad()
                if self.fn_cargar_inventario:
                    self.fn_cargar_inventario()
                self.page.open(ft.SnackBar(ft.Text(f"Ticket {cod_ticket} anulado y stock devuelto.", color=ft.colors.WHITE, weight=ft.FontWeight.BOLD), bgcolor=ft.colors.ORANGE))
            except Exception as ex:
                print(f"Error anulando: {ex}")
                self.page.open(ft.SnackBar(ft.Text("Error al procesar la anulación.", color=ft.colors.WHITE), bgcolor=ft.colors.RED))

        dialogo_anular = ft.AlertDialog(
            title=ft.Text("Confirmar Anulación", color=ft.colors.RED, weight=ft.FontWeight.BOLD),
            content=ft.Text(f"¿Estás seguro de anular la venta {cod_ticket}?\n\nEl stock de estos productos se devolverá automáticamente a tu inventario."),
            actions=[
                ft.TextButton("Cancelar", on_click=lambda e: self.page.close(dialogo_anular)),
                ft.ElevatedButton("Anular Venta", bgcolor=ft.colors.RED, color=ft.colors.WHITE, on_click=confirmar_anulacion)
            ]
        )

        self.page.open(dialogo_anular)

    def cuadrar_caja_diaria(self, e):
        try:
            query = "SELECT SUM(total_pen), SUM(total_usd), COUNT(id_venta) FROM ventas WHERE estado != 'Anulada'"
            cond_fecha, params = self._construir_condicion_fecha("fecha_emision")
            query += cond_fecha

            with obtener_cursor() as cursor:
                cursor.execute(query, tuple(params))
                resultado = cursor.fetchone()

            total_pen = resultado[0] if resultado[0] else 0.00
            total_usd = resultado[1] if resultado[1] else 0.00
            cantidad_tickets = resultado[2] if resultado[2] else 0

            def cerrar_cuadre(ev):
                self.page.close(dialogo_cuadre)

            dialogo_cuadre = ft.AlertDialog(
                title=ft.Text("Cuadre de Caja Diaria", weight=ft.FontWeight.BOLD, color="#F39C12"),
                content=ft.Column([
                    ft.Text(f"Tickets Válidos Emitidos: {cantidad_tickets}", size=16),
                    ft.Divider(),
                    ft.Text(f"Total Ingresos (S/): {total_pen:.2f}", size=22, weight=ft.FontWeight.BOLD, color=ft.colors.GREEN),
                    ft.Text(f"Total Ingresos ($): {total_usd:.2f}", size=22, weight=ft.FontWeight.BOLD, color=ft.colors.BLUE),
                ], tight=True),
                actions=[ft.ElevatedButton("Aceptar", bgcolor=ft.colors.BLACK, color=ft.colors.WHITE, on_click=cerrar_cuadre)]
            )
            self.page.open(dialogo_cuadre)
        except Exception as ex:
            print(f"Error al cuadrar caja: {ex}")
            self.page.open(ft.SnackBar(ft.Text("No se pudo calcular el cuadre de caja.", color=ft.colors.WHITE), bgcolor=ft.colors.RED))

    def exportar_reporte_ventas_excel(self, e):
        try:
            query = """
                SELECT codigo_ticket, fecha_emision, hora_emision, vendedor, cliente_nombre, cliente_dni, 
                       condicion_pago, metodo_pago, monto_efectivo, monto_yape,
                       (COALESCE(monto_transferencia, 0) + COALESCE(monto_plin, 0)) AS monto_transf,
                       monto_tarjeta, vuelto, 
                       total_pen, total_usd, utilidad_pen, estado, observaciones
                FROM ventas 
                WHERE 1=1
            """
            cond_fecha, params = self._construir_condicion_fecha("fecha_emision")
            query += cond_fecha
            query += " ORDER BY fecha_emision DESC, hora_emision DESC"

            with obtener_cursor() as cursor:
                cursor.execute(query, tuple(params))
                filas = cursor.fetchall()

            if not filas:
                self.page.open(ft.SnackBar(ft.Text("⚠️ No hay ventas registradas en el rango seleccionado."), bgcolor=ft.colors.ORANGE_800))
                return

            columnas_sql = [
                "Ticket", "Fecha", "Hora", "Vendedor", "Cliente", "DNI/RUC",
                "Condición", "Método Pago", "Efectivo (S/)", "Yape (S/)", "Transferencia (S/)", "Tarjeta (S/)", "Vuelto (S/)",
                "Total (S/)", "Total ($)", "Utilidad Neta (S/)", "Estado", "Observaciones"
            ]

            df = pd.DataFrame(filas, columns=columnas_sql)

            dir_assets = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")
            os.makedirs(dir_assets, exist_ok=True)
            timestamp = ahora_local().strftime("%Y%m%d_%H%M%S")
            nombre_archivo = f"Reporte_Ventas_{timestamp}_{secrets.token_urlsafe(8)}.xlsx"
            ruta_archivo = os.path.join(dir_assets, nombre_archivo)
            df.to_excel(ruta_archivo, index=False)

            self.page.launch_url(f"/{nombre_archivo}", web_window_name="_blank")
            self.page.open(ft.SnackBar(ft.Text(f"✅ Reporte de ventas exportado exitosamente ({nombre_archivo}).", color=ft.colors.WHITE), bgcolor=ft.colors.GREEN))
        except Exception as ex:
            print(f"Error exportando ventas a Excel: {ex}")
            self.page.open(ft.SnackBar(ft.Text(f"❌ Error al exportar: {ex}", color=ft.colors.WHITE), bgcolor=ft.colors.RED))

    def actualizar_grafico_barras(self):
        try:
            query = """
                SELECT d.id_producto, p.nombre, d.tipo_empaque, d.cantidad
                FROM detalles_venta d
                JOIN ventas v ON d.id_venta = v.id_venta
                JOIN productos p ON d.id_producto = p.id_producto
                WHERE v.estado != 'Anulada'
            """
            cond_fecha, params = self._construir_condicion_fecha("v.fecha_emision")
            query += cond_fecha

            with obtener_cursor() as cursor:
                cursor.execute(query, tuple(params))
                filas_det = cursor.fetchall()

            acumulado_prod: dict[int, dict] = {}
            for id_p, nom_p, emp_p, cant_p in filas_det:
                id_p_int = int(id_p)
                factor = self._resolver_factor_empaque(id_p_int, str(emp_p or "Unidad"))
                unids_reales = float(int(cant_p or 0) * factor)
                if id_p_int not in acumulado_prod:
                    acumulado_prod[id_p_int] = {"nombre": str(nom_p), "unidades": 0.0}
                acumulado_prod[id_p_int]["unidades"] += unids_reales

            resultados = sorted(
                [(info["nombre"], info["unidades"]) for info in acumulado_prod.values()],
                key=lambda x: x[1],
                reverse=True
            )[:5]

            # 1. Actualizar Top 5 Productos más Vendidos con ft.ProgressBar
            self.col_top_productos.controls.clear()
            if resultados:
                max_unid = max((float(r[1]) for r in resultados), default=1.0) or 1.0
                for nombre_prod, unidades in resultados:
                    unid_val = float(unidades or 0.0)
                    proporcion = min(1.0, max(0.0, unid_val / max_unid)) if max_unid > 0 else 0.0
                    self.col_top_productos.controls.append(
                        ft.Column([
                            ft.Row([
                                ft.Text(
                                    str(nombre_prod),
                                    size=12,
                                    weight=ft.FontWeight.W_600,
                                    color=ui.TEXT_PRIMARY,
                                    max_lines=1,
                                    overflow=ft.TextOverflow.ELLIPSIS,
                                    expand=True,
                                ),
                                ft.Text(
                                    f"{unid_val:.0f} uds",
                                    size=12,
                                    weight=ft.FontWeight.W_600,
                                    color=ui.TEXT_SECONDARY,
                                    no_wrap=True,
                                ),
                            ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                            ft.ProgressBar(
                                value=proporcion,
                                color="#2563EB",
                                bgcolor="#E2E8F0",
                                height=8,
                                border_radius=4,
                            ),
                        ], spacing=6, tight=True)
                    )
            else:
                self.col_top_productos.controls.append(
                    ft.Container(
                        padding=ft.padding.symmetric(vertical=40),
                        alignment=ft.alignment.center,
                        content=ft.Text("Sin datos de productos en este rango.", size=13, color=ui.TEXT_MUTED),
                    )
                )

            # 2. Actualizar Gráfico de Barras estilizado (#2563EB Ventas y #10B981 Utilidad)
            self.grafico_rotacion.bar_groups.clear()
            self.grafico_rotacion.bottom_axis.labels.clear()

            dias_chart = self._resumen_diario_chart[-7:] if self._resumen_diario_chart else []
            max_y = 0.0

            if dias_chart:
                ancho_barra = 28 if len(dias_chart) <= 3 else 20
                for i, (f_key, v_pen, u_pen) in enumerate(dias_chart):
                    etiqueta_fecha = (
                        f"{f_key.day:02d} {_MESES_CORTO[f_key.month - 1]}"
                        if isinstance(f_key, datetime.date)
                        else str(f_key)[-5:]
                    )
                    val_v = max(0.0, float(v_pen))
                    val_u = max(0.0, float(u_pen))
                    if val_v > max_y:
                        max_y = val_v
                    if val_u > max_y:
                        max_y = val_u
                    self.grafico_rotacion.bar_groups.append(
                        ft.BarChartGroup(
                            x=i,
                            bars_space=4,
                            bar_rods=[
                                ft.BarChartRod(
                                    from_y=0,
                                    to_y=val_v,
                                    width=ancho_barra,
                                    color="#2563EB",
                                    border_radius=ft.border_radius.only(top_left=6, top_right=6),
                                    tooltip=f"Ventas: S/ {float(v_pen):,.2f}",
                                ),
                                ft.BarChartRod(
                                    from_y=0,
                                    to_y=val_u,
                                    width=ancho_barra,
                                    color="#10B981",
                                    border_radius=ft.border_radius.only(top_left=6, top_right=6),
                                    tooltip=f"Utilidad: S/ {float(u_pen):,.2f}",
                                ),
                            ],
                        )
                    )
                    self.grafico_rotacion.bottom_axis.labels.append(
                        ft.ChartAxisLabel(
                            value=i,
                            label=ft.Container(
                                padding=ft.padding.only(top=6),
                                content=ft.Text(etiqueta_fecha, size=11, weight=ft.FontWeight.W_600, color=ui.TEXT_SECONDARY),
                            ),
                        )
                    )
            else:
                self.grafico_rotacion.bar_groups.append(
                    ft.BarChartGroup(
                        x=0,
                        bar_rods=[
                            ft.BarChartRod(
                                from_y=0,
                                to_y=0,
                                width=28,
                                color=ui.CARD_BORDER,
                                border_radius=ft.border_radius.only(top_left=6, top_right=6),
                            )
                        ],
                    )
                )
                self.grafico_rotacion.bottom_axis.labels.append(
                    ft.ChartAxisLabel(
                        value=0,
                        label=ft.Container(
                            padding=ft.padding.only(top=6),
                            content=ft.Text("Sin datos", size=11, color=ui.TEXT_MUTED),
                        ),
                    )
                )

            self.grafico_rotacion.max_y = max_y * 1.18 if max_y > 0 else 10
            self.page.update()

        except Exception as e:
            print(f"Error al cargar gráfico de rotación: {e}")

    def cargar_auditoria_y_utilidad(self):
        self.tabla_auditoria.rows.clear()
        fecha_hoy = fecha_local()
        try:
            with obtener_cursor() as cursor:
                cursor.execute("SELECT fecha_emision, hora_emision, codigo_ticket, observaciones FROM ventas WHERE fecha_emision = %s AND observaciones != ''", (fecha_hoy,))
                for v in cursor.fetchall():
                    self.tabla_auditoria.rows.append(ft.DataRow(cells=[
                        ft.DataCell(ft.Text(f"{v[0]} {v[1]}", color=ui.TEXT_SECONDARY)),
                        ft.DataCell(ui.status_pill("Venta", "#DBEAFE", "#1D4ED8")),
                        ft.DataCell(ft.Text(v[2], weight=ft.FontWeight.W_600, color=ui.TEXT_PRIMARY)),
                        ft.DataCell(ft.Text(v[3], color=ui.TEXT_PRIMARY)),
                    ]))

                cursor.execute("SELECT fecha_ingreso, p.nombre, comentarios FROM historial_ingresos h JOIN productos p ON h.id_producto = p.id_producto WHERE DATE(fecha_ingreso) = %s AND comentarios != ''", (fecha_hoy,))
                for i in cursor.fetchall():
                    self.tabla_auditoria.rows.append(ft.DataRow(cells=[
                        ft.DataCell(ft.Text(str(i[0])[:16], color=ui.TEXT_SECONDARY)),
                        ft.DataCell(ui.status_pill("Ingreso Inv.", "#FFEDD5", "#C2410C")),
                        ft.DataCell(ft.Text(i[1], weight=ft.FontWeight.W_600, color=ui.TEXT_PRIMARY)),
                        ft.DataCell(ft.Text(i[2], color=ui.TEXT_PRIMARY)),
                    ]))

                cursor.execute("""
                    SELECT SUM(total_pen), SUM(utilidad_pen) 
                    FROM ventas 
                    WHERE fecha_emision = %s AND estado != 'Anulada'
                """, (fecha_hoy,))
                resultado = cursor.fetchone()
                utilidad = float(resultado[1]) if resultado and resultado[1] else 0.00
                self.lbl_utilidad_neta.value = f"S/ {utilidad:,.2f}"
            self.page.update()
        except Exception as e:
            print(e)

