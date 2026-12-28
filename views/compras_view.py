import datetime
import re
import flet as ft
from database import obtener_cursor, asegurar_esquema_compras_credito
from pdf_generator import generar_ticket_proforma_compra
from time_service import ahora_local
import ui_theme
from .pos_view import DataManager


class ComprasView(ft.Container):
    def __init__(self, page: ft.Page, fn_recargar_inventario=None):
        super().__init__()
        self.page = page
        self.fn_recargar_inventario = fn_recargar_inventario
        self.visible = False
        self.padding = 20

        # Estado en memoria (Buscador manual sin Dropdown de productos + Lista de compra)
        self.producto_seleccionado = None  # dict: {"id": int, "nombre": str, "pres": str, "stock": int}
        self.items_borrador = []           # Lista de ítems acumulados para compra o borrador/proforma
        self.ref_ultima_compra = None      # Último costo registrado en lotes_ingreso o catálogo productos
        self._esquema_compras_verificado = False
        self._cache_cxp_comprobantes = []
        self._cache_cxp_productos = []

        self.opciones_cat_default = [
            "WHISKY", "WHISKEY", "RON", "HIELO", "CIGARRO", "GOLOSINA", "PISCO",
            "VINO", "LICOR", "TEQUILA", "CREMA", "GIN", "VODKA", "VERMOUTH",
            "BRANDY", "COGNAC", "ESPUMANTE", "CHAMPAGNE", "MEZCAL", "CERVEZA",
            "RTD", "AGUA", "GASEOSA", "ENERGIZANTE", "AGUA TÓNICA", "GINGER ALE", "JUGO"
        ]
        self.opciones_cat = list(DataManager.categorias) if DataManager.categorias else list(self.opciones_cat_default)

        # Estilos visuales homogéneos con el resto del sistema
        self.estilo_tarjeta = {
            "padding": 25,
            "bgcolor": ft.colors.WHITE,
            "border_radius": 16,
            "shadow": ft.BoxShadow(
                spread_radius=0,
                blur_radius=25,
                color=ft.colors.with_opacity(0.04, ft.colors.BLACK),
                offset=ft.Offset(0, 8)
            ),
            "border": ft.border.all(1, "#E2E8F0")
        }
        self.estilo_input = {
            "border_color": "#CBD5E1",
            "focused_border_color": "#2563EB",
            "border_radius": 8,
            "dense": True,
            "height": 42,
            "text_size": 13,
            "content_padding": ft.padding.symmetric(horizontal=12, vertical=10)
        }

        self.snackbar = ft.SnackBar(
            content=ft.Text("", color=ft.colors.WHITE, weight=ft.FontWeight.BOLD),
            bgcolor=ft.colors.BLUE_700,
            duration=4000
        )
        if self.snackbar not in self.page.overlay:
            self.page.overlay.append(self.snackbar)

        if not DataManager._inicializado:
            DataManager.cargar_todo()
        self.construir_interfaz()

    def mostrar_mensaje(self, texto: str, bgcolor=ft.colors.BLUE_700, actualizar: bool = True):
        self.snackbar.content = ft.Text(texto, color=ft.colors.WHITE, weight=ft.FontWeight.BOLD)
        self.snackbar.bgcolor = bgcolor
        self.snackbar.open = True
        if actualizar:
            self.page.update()

    def _badge_moneda_item(self, moneda: str) -> ft.Container:
        mon = str(moneda or "PEN").strip().upper()
        if mon == "USD":
            return ui_theme.status_pill("USD", bg="#DCFCE7", fg="#047857", border_color="#86EFAC", size=11)
        if mon == "MIXTO":
            return ui_theme.status_pill("MIXTO", bg="#F3E8FF", fg="#7E22CE", border_color="#D8B4FE", size=11)
        return ui_theme.status_pill("PEN", bg="#DBEAFE", fg="#1D4ED8", border_color="#93C5FD", size=11)

    def _badge_tipo_credito(self, tipo: str) -> ft.Container:
        t = str(tipo or "CREDITO").strip().upper()
        if t == "PRESTADO":
            return ui_theme.status_pill("PRESTADO", bg="#FFFBEB", fg="#B45309", border_color="#FCD34D", size=11)
        return ui_theme.status_pill("CREDITO", bg="#EEF2FF", fg="#3730A3", border_color="#A5B4FC", size=11)

    def _badge_estado_cxp(self, estado: str) -> ft.Container:
        e = str(estado or "CREDITO").strip().upper()
        if e == "PAGADO":
            return ui_theme.status_pill("Pagado", bg="#DCFCE7", fg="#047857", border_color="#86EFAC", size=11)
        if e == "PARCIAL":
            return ui_theme.status_pill("Parcial", bg="#FEF3C7", fg="#B45309", border_color="#FCD34D", size=11)
        return ui_theme.status_pill("Pendiente", bg="#FEE2E2", fg="#B91C1C", border_color="#FCA5A5", size=11)

    def construir_interfaz(self):
        # ── 1. Datos de Cabecera (Proveedor, Comprobante, Estado de Pago y Multimoneda) ──
        self.dropdown_proveedor = ft.Dropdown(
            label="Proveedor",
            hint_text="Selecciona un proveedor...",
            options=[],
            on_change=self.al_cambiar_proveedor,
            col={"xs": 12, "sm": 12, "md": 6, "lg": 4},
            **self.estilo_input
        )

        self.dropdown_tipo_comp = ft.Dropdown(
            label="Tipo de Comprobante",
            options=[
                ft.dropdown.Option("Factura"),
                ft.dropdown.Option("Boleta"),
                ft.dropdown.Option("Guía de Remisión"),
                ft.dropdown.Option("Nota de Compra")
            ],
            value="Factura",
            col={"xs": 12, "sm": 6, "md": 3, "lg": 2},
            **self.estilo_input
        )

        self.input_num_comp = ft.TextField(
            label="Número de Comprobante *",
            hint_text="Ej: F001-0001",
            col={"xs": 12, "sm": 6, "md": 3, "lg": 3},
            **self.estilo_input
        )

        self.dropdown_almacen_compra = ft.Dropdown(
            label="Almacén Destino",
            options=[],
            col={"xs": 12, "sm": 12, "md": 6, "lg": 3},
            **self.estilo_input
        )

        self.dropdown_estado_pago = ft.Dropdown(
            label="Estado de Pago",
            options=[
                ft.dropdown.Option(key="PAGADO", text="PAGADO"),
                ft.dropdown.Option(key="CREDITO", text="CREDITO"),
                ft.dropdown.Option(key="PRESTADO", text="PRESTADO"),
            ],
            value="PAGADO",
            col={"xs": 12, "sm": 6, "md": 3, "lg": 3},
            **self.estilo_input
        )

        self.input_tc_compra = ft.TextField(
            label="Tipo Cambio (S/)",
            value=DataManager.formatear_tc(DataManager.tc_actual),
            keyboard_type=ft.KeyboardType.NUMBER,
            text_align=ft.TextAlign.RIGHT,
            on_change=self.al_cambiar_tc_compra_memoria,
            on_blur=self.persistir_tc_compra,
            on_submit=self.persistir_tc_compra,
            col={"xs": 12, "sm": 6, "md": 3, "lg": 2},
            **self.estilo_input
        )

        self.radio_moneda = ft.RadioGroup(
            value="USD",
            on_change=self.cambiar_moneda_compra,
            content=ft.Row([
                ft.Radio(value="PEN", label="Soles (S/)", fill_color="#059669"),
                ft.Radio(value="USD", label="Dólares ($)", fill_color="#2563EB"),
                ft.Radio(value="MIXTO", label="Mixto (S/ + $)", fill_color="#7C3AED"),
            ], spacing=8, run_spacing=2, wrap=True, tight=True)
        )

        self.contenedor_moneda = ft.Container(
            content=ft.Row([
                ft.Icon(ft.icons.CURRENCY_EXCHANGE, size=18, color="#2563EB"),
                ft.Text("Moneda:", size=12, weight=ft.FontWeight.BOLD, color="#334155"),
                self.radio_moneda
            ], spacing=6, run_spacing=4, wrap=True, alignment=ft.MainAxisAlignment.START, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            padding=ft.padding.symmetric(horizontal=10, vertical=6),
            border=ft.border.all(1, "#CBD5E1"),
            border_radius=8,
            bgcolor="#F8FAFC",
            col={"xs": 12, "sm": 12, "md": 12, "lg": 7}
        )

        # ── 2. Buscador Manual de Productos (CERO Dropdowns para productos) ──
        self.btn_limpiar_prod = ft.IconButton(
            icon=ft.icons.CLEAR,
            icon_size=16,
            width=26,
            height=26,
            style=ft.ButtonStyle(padding=0),
            tooltip="Limpiar selección de producto",
            on_click=self.limpiar_busqueda_producto
        )

        self.input_buscar_producto = ft.TextField(
            label="Buscar Producto (Nombre, Código o Código de Barras)",
            hint_text="Escribe al menos 2 letras para filtrar productos en tiempo real...",
            prefix_icon=ft.icons.SEARCH,
            suffix=self.btn_limpiar_prod,
            on_change=self.buscar_producto_dinamico,
            col={"xs": 12, "sm": 12, "md": 7, "lg": 7},
            **self.estilo_input
        )

        self.badge_producto_sel = ft.Container(
            content=ft.Row([
                ft.Icon(ft.icons.INVENTORY_2_OUTLINED, size=18, color="#64748B"),
                ft.Text(
                    "Ningún producto seleccionado",
                    size=12,
                    weight=ft.FontWeight.BOLD,
                    color="#64748B",
                    max_lines=1,
                    overflow=ft.TextOverflow.ELLIPSIS,
                    expand=True
                )
            ], spacing=8),
            padding=ft.padding.symmetric(horizontal=12, vertical=8),
            border_radius=8,
            bgcolor="#F1F5F9",
            border=ft.border.all(1, "#CBD5E1"),
            height=42,
            alignment=ft.alignment.center_left,
            col={"xs": 12, "sm": 12, "md": 5, "lg": 5}
        )

        self.lista_resultados_prod = ft.ListView(
            spacing=2,
            padding=5,
            visible=False,
            height=150
        )

        # ── 2B. Indicador de Última Compra Referencial + Calculadora / Conversor PEN ↔ USD en Vivo ──
        self.icono_ref_compra = ft.Icon(ft.icons.HISTORY_ROUNDED, size=18, color="#64748B")
        self.lbl_ref_ultima_compra = ft.Text(
            "Selecciona un producto para consultar su última compra referencial.",
            size=12,
            weight=ft.FontWeight.W_600,
            color="#475569",
            expand=True
        )

        self.in_calc_costo_base = ft.TextField(
            label="Costo Unit. Ref. / Calc.",
            hint_text="0.00",
            keyboard_type=ft.KeyboardType.NUMBER,
            text_align=ft.TextAlign.RIGHT,
            on_change=self.actualizar_conversor_compra_en_vivo,
            col={"xs": 12, "sm": 6, "md": 4, "lg": 2},
            **self.estilo_input
        )
        self.dd_calc_moneda_base = ft.Dropdown(
            label="Moneda Origen",
            options=[
                ft.dropdown.Option(key="USD", text="Dólares ($)"),
                ft.dropdown.Option(key="PEN", text="Soles (S/)")
            ],
            value="USD",
            on_change=self.actualizar_conversor_compra_en_vivo,
            col={"xs": 6, "sm": 6, "md": 4, "lg": 2},
            **self.estilo_input
        )
        self.dd_calc_moneda_destino = ft.Dropdown(
            label="Visualizar / Convertir a",
            options=[
                ft.dropdown.Option(key="PEN", text="Soles (S/)"),
                ft.dropdown.Option(key="USD", text="Dólares ($)")
            ],
            value="USD",
            on_change=self.actualizar_conversor_compra_en_vivo,
            col={"xs": 6, "sm": 6, "md": 4, "lg": 2},
            **self.estilo_input
        )
        self.lbl_calc_conversion = ft.Text(
            "En Dólares: $ 0.00  •  Equiv. ref.: S/ 0.00",
            size=12,
            weight=ft.FontWeight.BOLD,
            color="#1E3A8A",
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS
        )
        self.badge_calc_conversion = ft.Container(
            content=self.lbl_calc_conversion,
            padding=ft.padding.symmetric(horizontal=10, vertical=8),
            bgcolor="#EFF6FF",
            border=ft.border.all(1, "#BFDBFE"),
            border_radius=8,
            height=42,
            alignment=ft.alignment.center_left,
            col={"xs": 12, "sm": 12, "md": 8, "lg": 4}
        )
        self.btn_aplicar_calc_compra = ft.ElevatedButton(
            "Aplicar Costo Unit.",
            icon=ft.icons.CHECK_CIRCLE_OUTLINE,
            style=ft.ButtonStyle(
                bgcolor="#0D9488",
                color=ft.colors.WHITE,
                shape=ft.RoundedRectangleBorder(radius=8)
            ),
            height=42,
            tooltip="Aplicar el costo unitario calculado al formulario del ítem",
            col={"xs": 12, "sm": 12, "md": 4, "lg": 2},
            on_click=self.aplicar_costo_conversor_a_item
        )

        self.panel_referencia_y_conversor = ft.Container(
            padding=ft.padding.symmetric(horizontal=12, vertical=10),
            bgcolor="#F8FAFC",
            border_radius=10,
            border=ft.border.all(1, "#CBD5E1"),
            content=ft.Column([
                ft.Row([
                    self.icono_ref_compra,
                    self.lbl_ref_ultima_compra
                ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ft.ResponsiveRow([
                    self.in_calc_costo_base,
                    self.dd_calc_moneda_base,
                    self.dd_calc_moneda_destino,
                    self.badge_calc_conversion,
                    self.btn_aplicar_calc_compra
                ], spacing=10, run_spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER)
            ], spacing=8, tight=True)
        )

        # ── 3. Selector de Modalidad, Moneda del Ítem y Campos Matemáticos ──
        self.dd_modalidad_ingreso = ft.Dropdown(
            label="Modalidad de Ingreso",
            options=[
                ft.dropdown.Option(key="Por Empaque", text="📦 Por Empaque"),
                ft.dropdown.Option(key="Por Unidad", text="🍾 Por Unidad")
            ],
            value="Por Empaque",
            on_change=self.cambiar_modalidad_ingreso_compra,
            col={"xs": 12, "sm": 6, "md": 4, "lg": 2},
            **self.estilo_input
        )

        self.dd_moneda_item = ft.Dropdown(
            label="Moneda del Ítem",
            options=[
                ft.dropdown.Option(key="PEN", text="Soles (S/)"),
                ft.dropdown.Option(key="USD", text="Dólares ($)")
            ],
            value="USD",
            on_change=self.cambiar_moneda_item,
            col={"xs": 12, "sm": 6, "md": 4, "lg": 2},
            **self.estilo_input
        )

        self.input_cant_cajas = ft.TextField(
            label="Cant. Empaques",
            value="1",
            keyboard_type=ft.KeyboardType.NUMBER,
            input_filter=ft.NumbersOnlyInputFilter(),
            text_align=ft.TextAlign.CENTER,
            on_change=self.calcular_costeo_tiempo_real,
            col={"xs": 6, "sm": 6, "md": 4, "lg": 2},
            **self.estilo_input
        )

        self.input_unid_por_caja = ft.TextField(
            label="Unid. x Empaque",
            value="12",
            keyboard_type=ft.KeyboardType.NUMBER,
            input_filter=ft.NumbersOnlyInputFilter(),
            text_align=ft.TextAlign.CENTER,
            on_change=self.calcular_costeo_tiempo_real,
            col={"xs": 6, "sm": 6, "md": 4, "lg": 2},
            **self.estilo_input
        )

        self.input_precio_caja = ft.TextField(
            label="Costo Empaque ($)",
            hint_text="0.00",
            keyboard_type=ft.KeyboardType.NUMBER,
            text_align=ft.TextAlign.RIGHT,
            on_change=self.calcular_costeo_tiempo_real,
            col={"xs": 12, "sm": 6, "md": 4, "lg": 2},
            **self.estilo_input
        )

        self.btn_agregar_item_lista = ft.ElevatedButton(
            "Añadir a Lista",
            icon=ft.icons.ADD_SHOPPING_CART,
            style=ft.ButtonStyle(
                bgcolor="#2563EB",
                color=ft.colors.WHITE,
                shape=ft.RoundedRectangleBorder(radius=8)
            ),
            height=42,
            col={"xs": 12, "sm": 6, "md": 4, "lg": 2},
            on_click=self.agregar_item_a_lista
        )

        self.input_total_unidades = ft.TextField(
            label="Total Unidades a Ingresar",
            value="12",
            read_only=True,
            text_align=ft.TextAlign.CENTER,
            bgcolor="#F8FAFC",
            col={"xs": 6, "sm": 6, "md": 3, "lg": 3},
            **self.estilo_input
        )

        self.input_costo_unitario = ft.TextField(
            label="Costo Unitario Exacto ($)",
            value="0.0000",
            read_only=True,
            text_align=ft.TextAlign.RIGHT,
            bgcolor="#ECFDF5",
            col={"xs": 6, "sm": 6, "md": 3, "lg": 3},
            **self.estilo_input
        )

        self.input_total_compra = ft.TextField(
            label="Total del Lote ($)",
            value="0.00",
            read_only=True,
            text_align=ft.TextAlign.RIGHT,
            bgcolor="#EFF6FF",
            col={"xs": 6, "sm": 6, "md": 3, "lg": 3},
            **self.estilo_input
        )

        self.lbl_utilidad_uni_compra = ft.Text(
            "Util. Unid: S/ 0.00 (0.0%)",
            size=12,
            weight=ft.FontWeight.BOLD,
            color="#475569",
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS
        )
        self.badge_utilidad_uni_compra = ft.Container(
            content=self.lbl_utilidad_uni_compra,
            padding=ft.padding.symmetric(horizontal=10, vertical=8),
            bgcolor="#F1F5F9",
            border=ft.border.all(1, "#CBD5E1"),
            border_radius=8,
            height=42,
            alignment=ft.alignment.center,
            col={"xs": 12, "sm": 6, "md": 3, "lg": 3}
        )

        # ── 4. Tabla de Ítems en Lista de Compra / Borrador Actual ──
        self.tabla_borrador = ui_theme.style_table(
            ft.DataTable(
                column_spacing=16,
                columns=[
                    ft.DataColumn(ft.Text("ID")),
                    ft.DataColumn(ft.Text("Producto")),
                    ft.DataColumn(ft.Text("Moneda")),
                    ft.DataColumn(ft.Text("Cajas x Unid.")),
                    ft.DataColumn(ft.Text("Total Unid.")),
                    ft.DataColumn(ft.Text("Precio Caja")),
                    ft.DataColumn(ft.Text("Costo Unit.")),
                    ft.DataColumn(ft.Text("Subtotal")),
                    ft.DataColumn(ft.Text("Quitar")),
                ],
                rows=[]
            ),
            min_row_height=38,
            max_row_height=46
        )

        self.contenedor_borrador = ft.Container(
            visible=False,
            padding=12,
            bgcolor="#F8FAFC",
            border_radius=10,
            border=ft.border.all(1, "#CBD5E1"),
            content=ft.Column([
                ft.Row([
                    ft.Icon(ft.icons.LIST_ALT_ROUNDED, color="#2563EB", size=18),
                    ft.Text("Lista de Compra Actual (Ítems por ingresar o cotizar):", size=12, weight=ft.FontWeight.BOLD, color="#1E293B")
                ], spacing=6),
                ui_theme.table_scroll_container(self.tabla_borrador)
            ], spacing=8)
        )

        # Totales del pie en tiempo real (PEN + USD + Equivalente S/)
        self.lbl_total_soles_compra = ft.Text("Total Soles: S/ 0.00", size=13, weight=ft.FontWeight.BOLD, color="#1D4ED8")
        self.lbl_total_dolares_compra = ft.Text("Total Dólares: $ 0.00", size=13, weight=ft.FontWeight.BOLD, color="#047857")
        self.lbl_total_general_eq_pen = ft.Text("Total General Eq. (S/): S/ 0.00", size=13, weight=ft.FontWeight.BOLD, color="#0F172A")

        self.contenedor_totales_compra = ft.ResponsiveRow([
            ft.Container(
                content=ft.Row([
                    ft.Icon(ft.icons.PAYMENTS_OUTLINED, size=18, color="#1D4ED8"),
                    self.lbl_total_soles_compra
                ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                padding=ft.padding.symmetric(horizontal=14, vertical=10),
                bgcolor="#EFF6FF",
                border=ft.border.all(1, "#BFDBFE"),
                border_radius=10,
                col={"xs": 12, "sm": 4, "md": 4, "lg": 4}
            ),
            ft.Container(
                content=ft.Row([
                    ft.Icon(ft.icons.ATTACH_MONEY_ROUNDED, size=18, color="#047857"),
                    self.lbl_total_dolares_compra
                ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                padding=ft.padding.symmetric(horizontal=14, vertical=10),
                bgcolor="#F0FDF4",
                border=ft.border.all(1, "#86EFAC"),
                border_radius=10,
                col={"xs": 12, "sm": 4, "md": 4, "lg": 4}
            ),
            ft.Container(
                content=ft.Row([
                    ft.Icon(ft.icons.CALCULATE_OUTLINED, size=18, color="#0F172A"),
                    self.lbl_total_general_eq_pen
                ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                padding=ft.padding.symmetric(horizontal=14, vertical=10),
                bgcolor="#F8FAFC",
                border=ft.border.all(1, "#CBD5E1"),
                border_radius=10,
                col={"xs": 12, "sm": 4, "md": 4, "lg": 4}
            ),
        ], spacing=10, run_spacing=10)

        # ── 5. Botones de Acción Principal y Cabecera ──
        self.btn_guardar_borrador = ft.OutlinedButton(
            "Guardar como Borrador / Proforma",
            icon=ft.icons.DESCRIPTION_OUTLINED,
            style=ft.ButtonStyle(
                color="#1E293B",
                side=ft.BorderSide(1.5, "#334155"),
                shape=ft.RoundedRectangleBorder(radius=10)
            ),
            height=46,
            on_click=self.abrir_proforma_compra
        )

        self.btn_registrar_compra = ft.ElevatedButton(
            "Registrar Compra e Ingresar Stock",
            icon=ft.icons.SAVE_ROUNDED,
            style=ft.ButtonStyle(
                bgcolor="#10B981",
                color=ft.colors.WHITE,
                shape=ft.RoundedRectangleBorder(radius=10)
            ),
            height=46,
            on_click=self.registrar_compra
        )

        self.btn_nuevo_producto = ft.ElevatedButton(
            "+ Nuevo Producto",
            icon=ft.icons.ADD_BOX_ROUNDED,
            style=ft.ButtonStyle(
                bgcolor="#059669",
                color=ft.colors.WHITE,
                shape=ft.RoundedRectangleBorder(radius=10)
            ),
            height=40,
            on_click=lambda _: self.abrir_modal_nuevo_producto()
        )

        self.btn_nuevo_proveedor = ft.OutlinedButton(
            "Nuevo Proveedor",
            icon=ft.icons.BUSINESS_ROUNDED,
            style=ft.ButtonStyle(
                color="#1E293B",
                shape=ft.RoundedRectangleBorder(radius=10)
            ),
            height=40,
            on_click=self.abrir_modal_proveedor
        )

        self.btn_refrescar = ft.IconButton(
            icon=ft.icons.REFRESH,
            tooltip="Actualizar proveedores e historial",
            icon_color="#2563EB",
            on_click=lambda _: self.iniciar()
        )

        # ── 6. Modal rápido para crear Proveedor ──
        self.in_prov_ruc = ft.TextField(
            label="RUC del Proveedor",
            input_filter=ft.InputFilter(allow=True, regex_string=r"^[0-9]{0,11}$", replacement_string=""),
            **self.estilo_input
        )
        self.in_prov_razon = ft.TextField(
            label="Razón Social",
            **self.estilo_input
        )
        self.dialogo_proveedor = ft.AlertDialog(
            title=ft.Text("Registrar Nuevo Proveedor", weight=ft.FontWeight.BOLD),
            content=ft.Container(
                width=420,
                content=ft.Column([
                    self.in_prov_ruc,
                    self.in_prov_razon
                ], tight=True, spacing=12)
            ),
            actions=[
                ft.TextButton("Cancelar", on_click=self.cerrar_modal_proveedor),
                ft.ElevatedButton("Guardar Proveedor", bgcolor=ft.colors.GREEN, color=ft.colors.WHITE, on_click=self.guardar_nuevo_proveedor)
            ]
        )
        if self.dialogo_proveedor not in self.page.overlay:
            self.page.overlay.append(self.dialogo_proveedor)

        # ── 7. MODAL INTELIGENTE: "Nuevo Producto + Ingreso Inicial" (3 Bloques) ──
        self._construir_modal_nuevo_producto()

        # ── 8. Tabla de Historial Agrupado de Compras (1 fila por operación) + Modal Ver Detalle ──
        self.tabla_lotes_recientes = ui_theme.style_table(
            ft.DataTable(
                column_spacing=18,
                columns=[
                    ft.DataColumn(ft.Text("Fecha")),
                    ft.DataColumn(ft.Text("Comprobante")),
                    ft.DataColumn(ft.Text("Proveedor")),
                    ft.DataColumn(ft.Text("Almacén")),
                    ft.DataColumn(ft.Text("Cant. Ítems")),
                    ft.DataColumn(ft.Text("Moneda")),
                    ft.DataColumn(ft.Text("Total")),
                    ft.DataColumn(ft.Text("Estado")),
                    ft.DataColumn(ft.Text("Acciones")),
                ],
                rows=[]
            ),
            min_row_height=42,
            max_row_height=54
        )

        self.lbl_resumen_detalle_compra = ft.Text("", size=12, weight=ft.FontWeight.BOLD, color="#1E293B")
        self.tabla_items_detalle_compra = ui_theme.style_table(
            ft.DataTable(
                column_spacing=14,
                columns=[
                    ft.DataColumn(ft.Text("Producto")),
                    ft.DataColumn(ft.Text("Presentación")),
                    ft.DataColumn(ft.Text("Modalidad / Cant.")),
                    ft.DataColumn(ft.Text("Total Uds.")),
                    ft.DataColumn(ft.Text("Moneda")),
                    ft.DataColumn(ft.Text("Costo Unit.")),
                    ft.DataColumn(ft.Text("Subtotal")),
                ],
                rows=[]
            ),
            min_row_height=38,
            max_row_height=48
        )
        self.dialogo_detalle_compra = ft.AlertDialog(
            title=ft.Row([
                ft.Icon(ft.icons.RECEIPT_LONG_ROUNDED, color="#2563EB", size=24),
                ft.Text("Detalle de Productos de la Compra", weight=ft.FontWeight.BOLD, size=17)
            ], spacing=8),
            content=ft.Container(
                width=820,
                content=ft.Column([
                    ft.Container(
                        padding=10,
                        bgcolor="#F8FAFC",
                        border_radius=8,
                        border=ft.border.all(1, "#CBD5E1"),
                        content=self.lbl_resumen_detalle_compra
                    ),
                    ui_theme.table_scroll_container(self.tabla_items_detalle_compra, height=320)
                ], spacing=10, tight=True)
            ),
            actions=[
                ft.TextButton("Cerrar", on_click=lambda _: self.cerrar_detalle_compra())
            ]
        )

        # ── 9. Estructura Visual Principal con Tabs (Pestaña 1: Registro | Pestaña 2: Crédito / Prestados) ──
        self.card_formulario = ft.Container(
            padding=ft.padding.only(left=22, right=22, top=24, bottom=22),
            bgcolor=ft.colors.WHITE,
            border_radius=14,
            shadow=ui_theme.card_shadow(),
            border=ft.border.all(1, ui_theme.CARD_BORDER),
            content=ft.Column([
                ft.Container(
                    padding=ft.padding.only(top=2, bottom=2),
                    content=ft.Row([
                        ft.Row([
                            ft.Icon(ft.icons.LOCAL_SHIPPING_ROUNDED, color="#2563EB", size=24),
                            ft.Text("Compras / Ingresos de Mercadería", size=18, weight=ft.FontWeight.W_700, color="#1E293B")
                        ], spacing=10, tight=True),
                        ft.Row([self.btn_nuevo_producto, self.btn_nuevo_proveedor, self.btn_refrescar], spacing=8, run_spacing=8, wrap=True)
                    ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN, run_spacing=8, wrap=True)
                ),
                ft.Divider(color="#E2E8F0", height=16),
                ft.Text("1. Datos del Comprobante, Proveedor, Almacén y Moneda:", size=12, weight=ft.FontWeight.BOLD, color="#475569"),
                ft.ResponsiveRow([
                    self.dropdown_proveedor,
                    self.dropdown_tipo_comp,
                    self.input_num_comp,
                    self.dropdown_almacen_compra,
                    self.dropdown_estado_pago,
                    self.input_tc_compra,
                    self.contenedor_moneda,
                ], spacing=10, run_spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ft.Divider(color="#E2E8F0", height=12),
                ft.Text("2. Buscador Manual de Producto y Modalidad de Ingreso (Por Empaque o Por Unidad):", size=12, weight=ft.FontWeight.BOLD, color="#475569"),
                ft.ResponsiveRow([
                    self.input_buscar_producto,
                    self.badge_producto_sel
                ], spacing=10, run_spacing=10),
                self.lista_resultados_prod,
                self.panel_referencia_y_conversor,
                ft.ResponsiveRow([
                    self.dd_modalidad_ingreso,
                    self.dd_moneda_item,
                    self.input_cant_cajas,
                    self.input_unid_por_caja,
                    self.input_precio_caja,
                    self.btn_agregar_item_lista
                ], spacing=10, run_spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ft.ResponsiveRow([
                    self.input_total_unidades,
                    self.input_costo_unitario,
                    self.input_total_compra,
                    self.badge_utilidad_uni_compra
                ], spacing=10, run_spacing=10),
                self.contenedor_borrador,
                self.contenedor_totales_compra,
                ft.Row([
                    ft.Text(
                        "💡 Usa 'Guardar como Borrador / Proforma' para previsualizar e imprimir sin afectar el stock, o 'Registrar Compra' para ingresar el lote.",
                        size=12, color="#64748B", italic=True
                    ),
                    ft.Row([
                        self.btn_guardar_borrador,
                        self.btn_registrar_compra
                    ], spacing=10, run_spacing=8, wrap=True)
                ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN, run_spacing=10, wrap=True)
            ], spacing=12)
        )

        self.card_historial = ui_theme.card_container(
            padding=22,
            radius=14,
            content=ft.Column([
                ui_theme.section_header(
                    "Historial de Compras e Ingresos Registrados",
                    icon=ft.icons.RECEIPT_LONG_ROUNDED,
                    icon_color="#059669",
                    size=16
                ),
                ft.Divider(color="#E2E8F0", height=14),
                ui_theme.table_scroll_container(self.tabla_lotes_recientes)
            ], spacing=10)
        )

        self.panel_tab_registro = ft.Column([
            self.card_formulario,
            ft.Container(height=14),
            self.card_historial
        ], spacing=0, visible=True)

        self.panel_tab_creditos = self._construir_tab_creditos()
        self.panel_tab_creditos.visible = False

        self.tabs_compras = ui_theme.style_tabs(
            ft.Tabs(
                selected_index=0,
                height=48,
                on_change=self._al_cambiar_tab_compras,
                tabs=[
                    ft.Tab(text="Registrar Compra / Ingreso", icon=ft.icons.ADD_SHOPPING_CART_ROUNDED),
                    ft.Tab(text="Compras a Crédito / Prestados", icon=ft.icons.ACCOUNT_BALANCE_WALLET_ROUNDED),
                ],
            )
        )

        self.content = ft.Column([
            ft.Container(
                content=self.tabs_compras,
                bgcolor=ui_theme.CARD_BG,
                border=ft.border.all(1, ui_theme.CARD_BORDER),
                border_radius=12,
                padding=ft.padding.symmetric(horizontal=8),
                shadow=ui_theme.card_shadow(),
            ),
            ft.Container(height=12),
            self.panel_tab_registro,
            self.panel_tab_creditos,
        ], spacing=0)

    def _construir_tab_creditos(self) -> ft.Column:
        """Construye la Pestaña 2: Cuentas por Pagar (Compras a Crédito / Prestados)."""
        # a) 4 tarjetas KPI pastel (ui_theme.py)
        bg_g, bd_g, tx_g = ui_theme.KPI_PASTEL["gastos"]
        bg_d, bd_d, tx_d = ui_theme.KPI_PASTEL["dolares"]
        bg_c, bd_c, tx_c = ui_theme.KPI_PASTEL["creditos"]
        bg_t, bd_t, tx_t = ui_theme.KPI_PASTEL["tarjeta"]

        self.lbl_kpi_cxp_pen = ft.Text("S/ 0.00", size=22, weight=ft.FontWeight.W_800, color=tx_g)
        self.lbl_kpi_cxp_usd = ft.Text("$ 0.00", size=22, weight=ft.FontWeight.W_800, color=tx_d)
        self.lbl_kpi_cxp_comp = ft.Text("0", size=22, weight=ft.FontWeight.W_800, color=tx_c)
        self.lbl_kpi_cxp_unid = ft.Text("0 uds", size=22, weight=ft.FontWeight.W_800, color=tx_t)

        fila_kpis_cxp = ft.ResponsiveRow([
            ui_theme.kpi_card(
                "Por Pagar (S/)",
                self.lbl_kpi_cxp_pen,
                ft.Text("Saldo pendiente en soles", size=11, color=ui_theme.TEXT_MUTED),
                bg=bg_g, border_color=bd_g,
                icon=ft.icons.PAYMENTS_OUTLINED, icon_color=tx_g,
                col={"xs": 12, "sm": 6, "md": 6, "lg": 3}
            ),
            ui_theme.kpi_card(
                "Por Pagar ($)",
                self.lbl_kpi_cxp_usd,
                ft.Text("Saldo pendiente en dólares", size=11, color=ui_theme.TEXT_MUTED),
                bg=bg_d, border_color=bd_d,
                icon=ft.icons.ATTACH_MONEY_ROUNDED, icon_color=tx_d,
                col={"xs": 12, "sm": 6, "md": 6, "lg": 3}
            ),
            ui_theme.kpi_card(
                "Comprobantes Pendientes",
                self.lbl_kpi_cxp_comp,
                ft.Text("Crédito / Prestado activos", size=11, color=ui_theme.TEXT_MUTED),
                bg=bg_c, border_color=bd_c,
                icon=ft.icons.RECEIPT_LONG_OUTLINED, icon_color=tx_c,
                col={"xs": 12, "sm": 6, "md": 6, "lg": 3}
            ),
            ui_theme.kpi_card(
                "Unidades Pendientes de Pago",
                self.lbl_kpi_cxp_unid,
                ft.Text("Mercadería pendiente de cancelar", size=11, color=ui_theme.TEXT_MUTED),
                bg=bg_t, border_color=bd_t,
                icon=ft.icons.INVENTORY_2_OUTLINED, icon_color=tx_t,
                col={"xs": 12, "sm": 6, "md": 6, "lg": 3}
            ),
        ], spacing=12, run_spacing=12)

        # b) Filtros
        self.in_filtro_cxp_buscar = ft.TextField(
            label="Buscar por Proveedor o Comprobante",
            hint_text="Escribe proveedor, RUC o N° de comprobante...",
            prefix_icon=ft.icons.SEARCH,
            on_change=lambda _: self._renderizar_tablas_cxp(),
            col={"xs": 12, "sm": 12, "md": 6, "lg": 6},
            **self.estilo_input
        )
        self.dd_filtro_cxp_estado = ft.Dropdown(
            label="Filtrar por Estado",
            options=[
                ft.dropdown.Option(key="PENDIENTES", text="Pendientes (Crédito/Prestado)"),
                ft.dropdown.Option(key="CREDITO", text="Solo Crédito"),
                ft.dropdown.Option(key="PRESTADO", text="Solo Prestado"),
                ft.dropdown.Option(key="PAGADOS", text="Pagados"),
                ft.dropdown.Option(key="TODOS", text="Todos"),
            ],
            value="PENDIENTES",
            on_change=lambda _: self.cargar_cuentas_por_pagar(),
            col={"xs": 12, "sm": 8, "md": 4, "lg": 4},
            **self.estilo_input
        )
        btn_refrescar_cxp = ui_theme.outline_btn(
            "Actualizar",
            icon=ft.icons.REFRESH,
            on_click=lambda _: self.cargar_cuentas_por_pagar(),
            col={"xs": 12, "sm": 4, "md": 2, "lg": 2}
        )

        card_filtros_cxp = ui_theme.card_container(
            padding=16,
            radius=14,
            content=ft.ResponsiveRow([
                self.in_filtro_cxp_buscar,
                self.dd_filtro_cxp_estado,
                btn_refrescar_cxp,
            ], spacing=10, run_spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        )

        # c) Tarjeta 1 — Comprobantes a Crédito / Prestados
        self.tabla_cxp_comprobantes = ui_theme.style_table(
            ft.DataTable(
                column_spacing=16,
                columns=[
                    ft.DataColumn(ft.Text("Proveedor")),
                    ft.DataColumn(ft.Text("Comprobante")),
                    ft.DataColumn(ft.Text("Fecha")),
                    ft.DataColumn(ft.Text("Tipo")),
                    ft.DataColumn(ft.Text("Total S/")),
                    ft.DataColumn(ft.Text("Total $")),
                    ft.DataColumn(ft.Text("Saldo Pendiente S/")),
                    ft.DataColumn(ft.Text("Saldo Pendiente $")),
                    ft.DataColumn(ft.Text("Estado")),
                    ft.DataColumn(ft.Text("Acciones")),
                ],
                rows=[]
            ),
            min_row_height=44,
            max_row_height=56
        )
        self.lbl_vacio_cxp_comp = ft.Text(
            "No hay comprobantes que coincidan con el filtro seleccionado.",
            size=12, color=ui_theme.TEXT_MUTED, italic=True, visible=False
        )
        card_cxp_comprobantes = ui_theme.card_container(
            padding=20,
            radius=14,
            content=ft.Column([
                ui_theme.section_header(
                    "Comprobantes a Crédito / Prestados",
                    icon=ft.icons.RECEIPT_LONG_ROUNDED,
                    icon_color=ui_theme.PRIMARY,
                    size=15
                ),
                ft.Divider(color=ui_theme.CARD_BORDER, height=12),
                ui_theme.table_scroll_container(self.tabla_cxp_comprobantes),
                self.lbl_vacio_cxp_comp,
            ], spacing=10)
        )

        # d) Tarjeta 2 — Recuento de Productos Adquiridos a Crédito / Prestados (Pendientes)
        self.tabla_cxp_productos = ui_theme.style_table(
            ft.DataTable(
                column_spacing=18,
                columns=[
                    ft.DataColumn(ft.Text("Producto")),
                    ft.DataColumn(ft.Text("Proveedor(es)")),
                    ft.DataColumn(ft.Text("Total Unidades Pendientes")),
                    ft.DataColumn(ft.Text("Monto Ref. (S/)")),
                    ft.DataColumn(ft.Text("Monto Ref. ($)")),
                ],
                rows=[]
            ),
            min_row_height=42,
            max_row_height=54
        )
        self.lbl_vacio_cxp_prod = ft.Text(
            "No hay productos pendientes de pago por compras a crédito o prestadas.",
            size=12, color=ui_theme.TEXT_MUTED, italic=True, visible=False
        )
        card_cxp_productos = ui_theme.card_container(
            padding=20,
            radius=14,
            content=ft.Column([
                ui_theme.section_header(
                    "Recuento de Productos Adquiridos a Crédito / Prestados (Pendientes)",
                    icon=ft.icons.INVENTORY_2_ROUNDED,
                    icon_color=ui_theme.ORANGE,
                    size=15
                ),
                ft.Divider(color=ui_theme.CARD_BORDER, height=12),
                ui_theme.table_scroll_container(self.tabla_cxp_productos),
                self.lbl_vacio_cxp_prod,
            ], spacing=10)
        )

        return ft.Column([
            fila_kpis_cxp,
            card_filtros_cxp,
            card_cxp_comprobantes,
            card_cxp_productos,
        ], spacing=14)

    def _al_cambiar_tab_compras(self, e=None):
        idx = int(getattr(self.tabs_compras, "selected_index", 0) or 0)
        self.panel_tab_registro.visible = (idx == 0)
        self.panel_tab_creditos.visible = (idx == 1)
        if idx == 1:
            self.cargar_cuentas_por_pagar(actualizar_pagina=False)
        if self.page:
            self.page.update()

    # ── CONSTRUCCIÓN Y LÓGICA DEL MODAL INTELIGENTE: "NUEVO PRODUCTO + INGRESO INICIAL" ──
    def _construir_modal_nuevo_producto(self):
        # Bloque A — Identidad del Producto
        self.in_np_nombre = ft.TextField(
            label="Nombre del Producto *",
            hint_text="Ej: Cerveza Corona Extra",
            col={"sm": 12, "md": 5},
            **self.estilo_input
        )
        self.in_np_codigo = ft.TextField(
            label="Código de Barras / SKU (Opcional)",
            hint_text="Escanea o escribe código...",
            col={"sm": 12, "md": 4},
            **self.estilo_input
        )
        self.in_np_presentacion = ft.TextField(
            label="Presentación",
            value="355 ML",
            hint_text="Ej: 355 ML, 750 ML, UNIDAD",
            col={"sm": 12, "md": 3},
            **self.estilo_input
        )

        self.dd_np_categoria = ft.Dropdown(
            label="Categoría",
            options=[ft.dropdown.Option(c) for c in self.opciones_cat],
            value=self.opciones_cat[0] if self.opciones_cat else "LICOR",
            expand=True,
            **self.estilo_input
        )
        self.in_np_nueva_cat = ft.TextField(
            label="Nueva Categoría",
            hint_text="Ej: ESPUMANTE",
            expand=True,
            on_submit=lambda _: self.agregar_categoria_modal_np(),
            **self.estilo_input
        )
        self.fila_np_nueva_cat = ft.Container(
            visible=False,
            padding=ft.padding.only(top=4),
            content=ft.Row([
                self.in_np_nueva_cat,
                ft.ElevatedButton(
                    "Añadir",
                    icon=ft.icons.CHECK,
                    bgcolor="#2563EB",
                    color=ft.colors.WHITE,
                    height=38,
                    on_click=lambda _: self.agregar_categoria_modal_np()
                )
            ], spacing=6)
        )

        self.bloque_np_categoria = ft.Column([
            ft.Row([
                self.dd_np_categoria,
                ft.IconButton(
                    icon=ft.icons.ADD_CIRCLE_OUTLINE,
                    icon_color="#2563EB",
                    tooltip="Crear nueva categoría",
                    on_click=self.toggle_nueva_cat_modal_np
                ),
                ft.IconButton(
                    icon=ft.icons.DELETE_OUTLINE,
                    icon_color=ft.colors.RED_600,
                    tooltip="Eliminar categoría seleccionada",
                    on_click=lambda _: self.eliminar_categoria_modal_np()
                )
            ], spacing=4),
            self.fila_np_nueva_cat
        ], spacing=2, col={"sm": 12, "md": 4}, tight=True)

        self.in_np_grupo_surtido = ft.TextField(
            label="Grupo Surtido (Opcional)",
            hint_text="Escribir o elegir...",
            expand=True,
            **self.estilo_input
        )
        self.dd_np_grupos_existentes = ft.Dropdown(
            label="Grupos Existentes",
            options=[ft.dropdown.Option(key="__NINGUNO__", text="-- Sin Grupo --")],
            value="__NINGUNO__",
            width=155,
            on_change=self.seleccionar_grupo_existente_np,
            **self.estilo_input
        )
        self.bloque_np_grupo_surtido = ft.Row(
            [self.in_np_grupo_surtido, self.dd_np_grupos_existentes],
            spacing=6,
            col={"sm": 12, "md": 4}
        )

        self.dd_np_almacen = ft.Dropdown(
            label="Almacén Destino",
            options=[],
            col={"sm": 6, "md": 2},
            **self.estilo_input
        )

        self.in_np_num_comp = ft.TextField(
            label="N° Comprobante *",
            hint_text="Ej: F001-0001",
            col={"sm": 6, "md": 2},
            **self.estilo_input
        )

        # Bloque B — Modalidad de Compra y Cálculo Automático de Costos
        self.radio_np_moneda = ft.RadioGroup(
            value="USD",
            on_change=self.cambiar_moneda_o_modalidad_np,
            content=ft.Row([
                ft.Radio(value="PEN", label="Soles (S/)", fill_color="#059669"),
                ft.Radio(value="USD", label="Dólares ($)", fill_color="#2563EB")
            ], spacing=10, tight=True)
        )
        self.contenedor_np_moneda = ft.Container(
            content=ft.Row([
                ft.Icon(ft.icons.CURRENCY_EXCHANGE, size=18, color="#2563EB"),
                ft.Text("Moneda Compra:", size=12, weight=ft.FontWeight.BOLD, color="#334155"),
                self.radio_np_moneda
            ], spacing=6),
            padding=ft.padding.symmetric(horizontal=10, vertical=2),
            border=ft.border.all(1, "#CBD5E1"),
            border_radius=8,
            bgcolor="#F8FAFC",
            height=42,
            col={"sm": 12, "md": 5}
        )

        self.dd_np_modalidad = ft.Dropdown(
            label="Modalidad de Ingreso",
            options=[
                ft.dropdown.Option(key="Por Empaque", text="📦 Por Empaque (Caja, Six Pack, Plancha...)"),
                ft.dropdown.Option(key="Por Unidad", text="🍾 Por Unidad Suelta")
            ],
            value="Por Empaque",
            on_change=self.cambiar_moneda_o_modalidad_np,
            col={"sm": 8, "md": 4},
            **self.estilo_input
        )

        self.in_np_tc = ft.TextField(
            label="Tipo Cambio (S/)",
            value=DataManager.formatear_tc(DataManager.tc_actual),
            keyboard_type=ft.KeyboardType.NUMBER,
            text_align=ft.TextAlign.RIGHT,
            on_change=self.al_cambiar_tc_modal_np_memoria,
            on_blur=self.persistir_tc_modal_np,
            on_submit=self.persistir_tc_modal_np,
            col={"sm": 4, "md": 3},
            **self.estilo_input
        )

        # Controles para modalidad "Por Empaque"
        self.in_np_nom_empaque = ft.TextField(
            label="Nombre del Empaque",
            value="Caja",
            hint_text="Ej: Caja, Six Pack, Plancha",
            on_change=self.calcular_costos_nuevo_producto,
            col={"sm": 12, "md": 3},
            **self.estilo_input
        )
        self.in_np_cant_empaques = ft.TextField(
            label="Cant. Empaques Comprados",
            value="1",
            keyboard_type=ft.KeyboardType.NUMBER,
            input_filter=ft.NumbersOnlyInputFilter(),
            text_align=ft.TextAlign.CENTER,
            on_change=self.calcular_costos_nuevo_producto,
            col={"sm": 12, "md": 3},
            **self.estilo_input
        )
        self.in_np_unid_empaque = ft.TextField(
            label="Unidades por Empaque",
            value="12",
            keyboard_type=ft.KeyboardType.NUMBER,
            input_filter=ft.NumbersOnlyInputFilter(),
            text_align=ft.TextAlign.CENTER,
            on_change=self.calcular_costos_nuevo_producto,
            col={"sm": 12, "md": 3},
            **self.estilo_input
        )
        self.in_np_costo_empaque = ft.TextField(
            label="Costo por Empaque (S/)",
            value="0.00",
            keyboard_type=ft.KeyboardType.NUMBER,
            text_align=ft.TextAlign.RIGHT,
            on_change=self.calcular_costos_nuevo_producto,
            col={"sm": 12, "md": 3},
            **self.estilo_input
        )
        self.fila_np_empaque = ft.ResponsiveRow([
            self.in_np_nom_empaque,
            self.in_np_cant_empaques,
            self.in_np_unid_empaque,
            self.in_np_costo_empaque
        ], visible=True)

        # Controles para modalidad "Por Unidad"
        self.in_np_cant_unidades = ft.TextField(
            label="Cant. Unidades Compradas",
            value="1",
            keyboard_type=ft.KeyboardType.NUMBER,
            input_filter=ft.NumbersOnlyInputFilter(),
            text_align=ft.TextAlign.CENTER,
            on_change=self.calcular_costos_nuevo_producto,
            col={"sm": 12, "md": 6},
            **self.estilo_input
        )
        self.in_np_costo_unidad = ft.TextField(
            label="Costo por Unidad (S/)",
            value="0.00",
            keyboard_type=ft.KeyboardType.NUMBER,
            text_align=ft.TextAlign.RIGHT,
            on_change=self.calcular_costos_nuevo_producto,
            col={"sm": 12, "md": 6},
            **self.estilo_input
        )
        self.fila_np_unidad = ft.ResponsiveRow([
            self.in_np_cant_unidades,
            self.in_np_costo_unidad
        ], visible=False)

        # Indicadores calculados en tiempo real (Solo lectura)
        self.ro_np_costo_uni_calc = ft.TextField(
            label="Costo Unitario Calculado (S/)",
            value="0.00",
            read_only=True,
            text_align=ft.TextAlign.RIGHT,
            bgcolor="#ECFDF5",
            col={"sm": 12, "md": 4},
            **self.estilo_input
        )
        self.ro_np_total_unidades = ft.TextField(
            label="Total Unidades a Ingresar (Stock)",
            value="12",
            read_only=True,
            text_align=ft.TextAlign.CENTER,
            bgcolor="#F8FAFC",
            col={"sm": 12, "md": 4},
            **self.estilo_input
        )
        self.ro_np_inversion_total = ft.TextField(
            label="Inversión Total de Compra (S/)",
            value="0.00",
            read_only=True,
            text_align=ft.TextAlign.RIGHT,
            bgcolor="#EFF6FF",
            col={"sm": 12, "md": 4},
            **self.estilo_input
        )

        # Bloque C — Precios de Venta (Esquema Simplificado + Margen % en Tiempo Real)
        self.in_np_pventa_uni = ft.TextField(
            label="Precio Venta Unidad (S/)",
            value="0.00",
            keyboard_type=ft.KeyboardType.NUMBER,
            text_align=ft.TextAlign.RIGHT,
            on_change=self.calcular_margenes_nuevo_producto,
            col={"sm": 7, "md": 3},
            **self.estilo_input
        )
        self.lbl_np_margen_uni = ft.Text("Margen Unid: 0.0%", size=12, weight=ft.FontWeight.BOLD, color="#475569")
        self.badge_np_margen_uni = ft.Container(
            content=self.lbl_np_margen_uni,
            padding=ft.padding.symmetric(horizontal=10, vertical=8),
            bgcolor="#F1F5F9",
            border=ft.border.all(1, "#CBD5E1"),
            border_radius=8,
            height=42,
            alignment=ft.alignment.center,
            col={"sm": 5, "md": 3}
        )

        self.in_np_pventa_emp = ft.TextField(
            label="Precio Venta Empaque (S/)",
            value="0.00",
            keyboard_type=ft.KeyboardType.NUMBER,
            text_align=ft.TextAlign.RIGHT,
            on_change=self.calcular_margenes_nuevo_producto,
            col={"sm": 7, "md": 3},
            **self.estilo_input
        )
        self.lbl_np_margen_emp = ft.Text("Margen Emp: 0.0%", size=12, weight=ft.FontWeight.BOLD, color="#475569")
        self.badge_np_margen_emp = ft.Container(
            content=self.lbl_np_margen_emp,
            padding=ft.padding.symmetric(horizontal=10, vertical=8),
            bgcolor="#F1F5F9",
            border=ft.border.all(1, "#CBD5E1"),
            border_radius=8,
            height=42,
            alignment=ft.alignment.center,
            col={"sm": 5, "md": 3}
        )

        self.btn_guardar_np = ft.ElevatedButton(
            "Guardar Producto y Registrar Ingreso",
            icon=ft.icons.SAVE_ROUNDED,
            bgcolor="#059669",
            color=ft.colors.WHITE,
            on_click=self.guardar_nuevo_producto_e_ingreso
        )

        self.dialogo_nuevo_producto = ft.AlertDialog(
            title=ft.Row([
                ft.Icon(ft.icons.ADD_BOX_ROUNDED, color="#059669", size=26),
                ft.Text("Nuevo Producto + Ingreso Inicial", weight=ft.FontWeight.BOLD, size=18)
            ], spacing=8),
            content=ft.Container(
                width=860,
                content=ft.Column([
                    # Bloque A
                    ft.Container(
                        padding=12,
                        bgcolor="#F8FAFC",
                        border_radius=10,
                        border=ft.border.all(1, "#E2E8F0"),
                        content=ft.Column([
                            ft.Text("Bloque A — Identidad del Producto, Almacén y Comprobante", size=13, weight=ft.FontWeight.BOLD, color="#1E293B"),
                            ft.ResponsiveRow([self.in_np_nombre, self.in_np_codigo, self.in_np_presentacion]),
                            ft.ResponsiveRow([self.bloque_np_categoria, self.bloque_np_grupo_surtido, self.dd_np_almacen, self.in_np_num_comp])
                        ], spacing=10, tight=True)
                    ),
                    # Bloque B
                    ft.Container(
                        padding=12,
                        bgcolor="#F8FAFC",
                        border_radius=10,
                        border=ft.border.all(1, "#E2E8F0"),
                        content=ft.Column([
                            ft.Text("Bloque B — Modalidad de Compra y Cálculo Automático de Costos", size=13, weight=ft.FontWeight.BOLD, color="#1E293B"),
                            ft.ResponsiveRow([self.contenedor_np_moneda, self.dd_np_modalidad, self.in_np_tc]),
                            self.fila_np_empaque,
                            self.fila_np_unidad,
                            ft.ResponsiveRow([
                                self.ro_np_costo_uni_calc,
                                self.ro_np_total_unidades,
                                self.ro_np_inversion_total
                            ])
                        ], spacing=10, tight=True)
                    ),
                    # Bloque C
                    ft.Container(
                        padding=12,
                        bgcolor="#F0FDF4",
                        border_radius=10,
                        border=ft.border.all(1, "#BBF7D0"),
                        content=ft.Column([
                            ft.Text("Bloque C — Precios de Venta y Margen de Ganancia Estimado (%)", size=13, weight=ft.FontWeight.BOLD, color="#065F46"),
                            ft.ResponsiveRow([
                                self.in_np_pventa_uni,
                                self.badge_np_margen_uni,
                                self.in_np_pventa_emp,
                                self.badge_np_margen_emp
                            ])
                        ], spacing=10, tight=True)
                    )
                ], scroll=ft.ScrollMode.AUTO, spacing=12, tight=True)
            ),
            actions=[
                ft.TextButton("Cancelar", on_click=self.cerrar_modal_nuevo_producto),
                self.btn_guardar_np
            ]
        )
        if self.dialogo_nuevo_producto not in self.page.overlay:
            self.page.overlay.append(self.dialogo_nuevo_producto)

    def _sincronizar_categorias_y_almacenes_modal_np(self):
        """Carga las categorías y almacenes en los selectores del modal de Nuevo Producto."""
        DataManager.recargar_categorias()
        DataManager.recargar_almacenes()

        if DataManager.categorias:
            self.opciones_cat = [c.upper() for c in DataManager.categorias]
        else:
            self.opciones_cat = list(self.opciones_cat_default)

        self.dd_np_categoria.options = [ft.dropdown.Option(c) for c in self.opciones_cat]
        if not self.dd_np_categoria.value or self.dd_np_categoria.value not in self.opciones_cat:
            self.dd_np_categoria.value = self.opciones_cat[0] if self.opciones_cat else "LICOR"

        almacenes = DataManager.almacenes
        if not almacenes:
            try:
                with obtener_cursor(commit=True) as cursor:
                    cursor.execute("SELECT id, nombre, direccion, tipo FROM almacenes ORDER BY id ASC")
                    filas_alm = cursor.fetchall()
                    if not filas_alm:
                        cursor.execute("INSERT INTO almacenes (nombre, direccion, tipo) VALUES ('Almacén Principal', 'Tacna', 'Principal')")
                        cursor.execute("INSERT INTO almacenes (nombre, direccion, tipo) VALUES ('Tienda Polvos Rosados', 'Tacna', 'Sucursal')")
                DataManager.recargar_almacenes()
                almacenes = DataManager.almacenes
            except Exception:
                pass

        self.dd_np_almacen.options = [
            ft.dropdown.Option(key=str(a["id"]), text=a["nombre"])
            for a in almacenes
        ]
        id_def = None
        for a in almacenes:
            if "principal" in a["nombre"].lower():
                id_def = str(a["id"])
                break
        if not id_def and almacenes:
            id_def = str(almacenes[0]["id"])
        self.dd_np_almacen.value = id_def

        grupos_mem = DataManager.obtener_grupos_surtido()
        self.dd_np_grupos_existentes.options = [
            ft.dropdown.Option(key="__NINGUNO__", text="-- Sin Grupo --")
        ] + [ft.dropdown.Option(key=g, text=g) for g in grupos_mem]
        self.dd_np_grupos_existentes.value = "__NINGUNO__"

    def seleccionar_grupo_existente_np(self, e):
        val = (self.dd_np_grupos_existentes.value or "").strip()
        self.in_np_grupo_surtido.value = "" if val == "__NINGUNO__" else val
        self.page.update()

    def abrir_modal_nuevo_producto(self, nombre_inicial: str = ""):
        self._sincronizar_categorias_y_almacenes_modal_np()

        self.in_np_nombre.value = (nombre_inicial or "").strip()
        self.in_np_codigo.value = ""
        self.in_np_presentacion.value = "355 ML"
        self.in_np_grupo_surtido.value = ""
        self.in_np_nueva_cat.value = ""
        self.fila_np_nueva_cat.visible = False

        self.radio_np_moneda.value = self.moneda_item_activa()
        self.in_np_tc.value = DataManager.formatear_tc(DataManager.tc_actual)
        comp_actual = (self.input_num_comp.value or "").strip()
        if not comp_actual and self.dropdown_proveedor.value:
            comp_actual = self._obtener_siguiente_comprobante_proveedor(self.dropdown_proveedor.value)
        self.in_np_num_comp.value = comp_actual
        self.dd_np_modalidad.value = "Por Empaque"
        self.in_np_nom_empaque.value = "Caja"
        self.in_np_cant_empaques.value = "1"
        self.in_np_unid_empaque.value = "12"
        self.in_np_costo_empaque.value = "0.00"
        self.in_np_cant_unidades.value = "1"
        self.in_np_costo_unidad.value = "0.00"

        self.in_np_pventa_uni.value = "0.00"
        self.in_np_pventa_emp.value = "0.00"

        self.cambiar_moneda_o_modalidad_np(actualizar_pagina=False)
        self.dialogo_nuevo_producto.open = True
        self.page.update()

    def cerrar_modal_nuevo_producto(self, e=None):
        self.dialogo_nuevo_producto.open = False
        self.page.update()

    def toggle_nueva_cat_modal_np(self, e=None):
        self.fila_np_nueva_cat.visible = not self.fila_np_nueva_cat.visible
        self.page.update()

    def agregar_categoria_modal_np(self):
        nom_nueva = (self.in_np_nueva_cat.value or "").strip().upper()
        if not nom_nueva:
            self.mostrar_mensaje("⚠️ Escribe el nombre de la nueva categoría.", ft.colors.RED)
            return
        try:
            with obtener_cursor(commit=True) as cursor:
                cursor.execute("INSERT IGNORE INTO categorias (nombre, color_hex) VALUES (%s, %s)", (nom_nueva, "#64748B"))
            DataManager.recargar_categorias()
            if nom_nueva not in self.opciones_cat:
                self.opciones_cat.append(nom_nueva)
                self.opciones_cat.sort()
            self.dd_np_categoria.options = [ft.dropdown.Option(c) for c in self.opciones_cat]
            self.dd_np_categoria.value = nom_nueva
            self.in_np_nueva_cat.value = ""
            self.fila_np_nueva_cat.visible = False
            if self.fn_recargar_inventario:
                self.fn_recargar_inventario()
            self.mostrar_mensaje(f"✅ Categoría '{nom_nueva}' creada.", ft.colors.GREEN)
        except Exception as ex:
            self.mostrar_mensaje(f"❌ Error al crear categoría: {ex}", ft.colors.RED)

    def eliminar_categoria_modal_np(self):
        cat_sel = (self.dd_np_categoria.value or "").strip().upper()
        if not cat_sel:
            return
        try:
            with obtener_cursor(commit=True) as cursor:
                cursor.execute("DELETE FROM categorias WHERE UPPER(TRIM(nombre)) = %s", (cat_sel,))
            DataManager.recargar_categorias()
            if cat_sel in self.opciones_cat:
                self.opciones_cat.remove(cat_sel)
            self.dd_np_categoria.options = [ft.dropdown.Option(c) for c in self.opciones_cat]
            self.dd_np_categoria.value = self.opciones_cat[0] if self.opciones_cat else None
            if self.fn_recargar_inventario:
                self.fn_recargar_inventario()
            self.mostrar_mensaje(f"🗑️ Categoría '{cat_sel}' eliminada.", ft.colors.ORANGE_800)
        except Exception as ex:
            self.mostrar_mensaje(f"❌ Error al eliminar categoría: {ex}", ft.colors.RED)

    def _parse_float_seguro(self, texto: str) -> float:
        try:
            t = str(texto or "").replace(",", ".").strip()
            return max(0.0, float(t)) if t else 0.0
        except ValueError:
            return 0.0

    def _parse_int_seguro(self, texto: str) -> int:
        try:
            t = (texto or "").strip()
            return max(0, int(t)) if t and t.isdigit() else 0
        except ValueError:
            return 0

    def cambiar_moneda_o_modalidad_np(self, e=None, actualizar_pagina: bool = True):
        es_usd = (self.radio_np_moneda.value == "USD")
        simb = "$" if es_usd else "S/"
        es_por_empaque = (self.dd_np_modalidad.value == "Por Empaque")

        self.fila_np_empaque.visible = es_por_empaque
        self.fila_np_unidad.visible = not es_por_empaque

        self.in_np_costo_empaque.label = f"Costo por Empaque ({simb})"
        self.in_np_costo_unidad.label = f"Costo por Unidad ({simb})"
        self.ro_np_costo_uni_calc.label = f"Costo Unitario Calculado ({simb})"
        self.ro_np_inversion_total.label = f"Inversión Total de Compra ({simb})"
        self.in_np_pventa_uni.label = "Precio Venta Unidad (S/)"
        self.in_np_pventa_emp.label = f"Precio Venta Empaque ({simb})"

        self.calcular_costos_nuevo_producto(actualizar_pagina=actualizar_pagina)

    def calcular_costos_nuevo_producto(self, e=None, actualizar_pagina: bool = True):
        """
        Calcula en tiempo real Costo Unitario, Total Unidades e Inversión Total,
        protegido contra texto vacío y división por cero.
        """
        es_por_empaque = (self.dd_np_modalidad.value == "Por Empaque")

        if es_por_empaque:
            cant_emp = self._parse_int_seguro(self.in_np_cant_empaques.value)
            unids_emp = self._parse_int_seguro(self.in_np_unid_empaque.value)
            costo_emp = self._parse_float_seguro(self.in_np_costo_empaque.value)

            self._costo_uni_exacto_np = (costo_emp / unids_emp) if unids_emp > 0 else 0.0
            costo_uni_calc = round(self._costo_uni_exacto_np, 2)
            total_unidades = cant_emp * unids_emp
            inversion_total = round(cant_emp * costo_emp, 2)
        else:
            cant_uni = self._parse_int_seguro(self.in_np_cant_unidades.value)
            costo_uni = self._parse_float_seguro(self.in_np_costo_unidad.value)

            self._costo_uni_exacto_np = costo_uni
            costo_uni_calc = round(costo_uni, 2)
            total_unidades = cant_uni
            inversion_total = round(cant_uni * costo_uni, 2)

        self.ro_np_costo_uni_calc.value = f"{costo_uni_calc:.2f}"
        self.ro_np_total_unidades.value = str(total_unidades)
        self.ro_np_inversion_total.value = f"{inversion_total:.2f}"

        self.calcular_margenes_nuevo_producto(actualizar_pagina=False)
        if actualizar_pagina:
            self.page.update()

    def calcular_margenes_nuevo_producto(self, e=None, actualizar_pagina: bool = True):
        """Calcula la utilidad y margen (%) de Unidad siempre en Soles (aplicando TC si compra en USD) y de Empaque en su moneda."""
        es_usd = (self.radio_np_moneda.value == "USD")
        es_por_empaque = (self.dd_np_modalidad.value == "Por Empaque")
        costo_uni_base = getattr(self, "_costo_uni_exacto_np", None)
        if costo_uni_base is None:
            costo_uni_base = self._parse_float_seguro(self.ro_np_costo_uni_calc.value)

        if es_usd:
            tc_np_mem = DataManager.parsear_tc_valido(self.in_np_tc.value)
            if tc_np_mem is not None:
                DataManager.tc_actual = tc_np_mem
                tc_np = tc_np_mem
            else:
                tc_np = float(getattr(DataManager, "tc_actual", 3.75) or 3.75)
            costo_uni_pen = round(costo_uni_base * tc_np, 4)
        else:
            costo_uni_pen = costo_uni_base

        if es_por_empaque:
            costo_emp_ref = self._parse_float_seguro(self.in_np_costo_empaque.value)
        else:
            unids_ref = max(1, self._parse_int_seguro(self.in_np_unid_empaque.value) or 1)
            costo_emp_ref = costo_uni_base * unids_ref

        pv_uni_pen = self._parse_float_seguro(self.in_np_pventa_uni.value)
        pv_emp = self._parse_float_seguro(self.in_np_pventa_emp.value)

        # Utilidad y Margen Unidad (Siempre en Soles S/)
        if costo_uni_pen > 0 and pv_uni_pen > 0:
            utilidad_u_pen = pv_uni_pen - costo_uni_pen
            margen_u = (utilidad_u_pen / costo_uni_pen) * 100.0
            signo_u = "+" if margen_u >= 0 else ""
            self.lbl_np_margen_uni.value = f"S/ {utilidad_u_pen:.2f} ({signo_u}{margen_u:.1f}%)"
            if utilidad_u_pen >= 0:
                self.lbl_np_margen_uni.color = "#065F46"
                self.badge_np_margen_uni.bgcolor = "#DCFCE7"
                self.badge_np_margen_uni.border = ft.border.all(1, "#10B981")
            else:
                self.lbl_np_margen_uni.color = ft.colors.RED_700
                self.badge_np_margen_uni.bgcolor = "#FEE2E2"
                self.badge_np_margen_uni.border = ft.border.all(1, ft.colors.RED_400)
        else:
            self.lbl_np_margen_uni.value = "Util Unid: S/ 0.00 (0.0%)"
            self.lbl_np_margen_uni.color = "#475569"
            self.badge_np_margen_uni.bgcolor = "#F1F5F9"
            self.badge_np_margen_uni.border = ft.border.all(1, "#CBD5E1")

        # Margen Empaque
        if costo_emp_ref > 0 and pv_emp > 0:
            margen_e = ((pv_emp - costo_emp_ref) / costo_emp_ref) * 100.0
            signo_e = "+" if margen_e >= 0 else ""
            self.lbl_np_margen_emp.value = f"Margen: {signo_e}{margen_e:.1f}%"
            if margen_e >= 0:
                self.lbl_np_margen_emp.color = "#065F46"
                self.badge_np_margen_emp.bgcolor = "#DCFCE7"
                self.badge_np_margen_emp.border = ft.border.all(1, "#10B981")
            else:
                self.lbl_np_margen_emp.color = ft.colors.RED_700
                self.badge_np_margen_emp.bgcolor = "#FEE2E2"
                self.badge_np_margen_emp.border = ft.border.all(1, ft.colors.RED_400)
        else:
            self.lbl_np_margen_emp.value = "Margen Emp: 0.0%"
            self.lbl_np_margen_emp.color = "#475569"
            self.badge_np_margen_emp.bgcolor = "#F1F5F9"
            self.badge_np_margen_emp.border = ft.border.all(1, "#CBD5E1")

        if actualizar_pagina:
            self.page.update()

    def guardar_nuevo_producto_e_ingreso(self, e):
        """
        Transacción Atómica en MySQL:
        1. Inserta el nuevo producto en `productos` (guardando costos en la moneda elegida y 0.00 en la otra).
        2. Si la modalidad es 'Por Empaque' con nombre y unidades > 0, registra el empaque en `producto_empaques`.
        3. Si la cantidad comprada > 0, registra la compra/lote y asigna el stock al almacén seleccionado.
        4. Invalida y refresca el caché en memoria (`DataManager`) para POS, Inventario y Compras.
        """
        nombre = (self.in_np_nombre.value or "").strip()
        if not nombre:
            self.mostrar_mensaje("⚠️ El nombre del producto es obligatorio.", ft.colors.RED)
            return

        codigo = (self.in_np_codigo.value or "").strip()
        presentacion = (self.in_np_presentacion.value or "").strip() or "UNIDAD"
        categoria = (self.dd_np_categoria.value or "LICOR").strip().upper()
        grupo_surtido = (self.in_np_grupo_surtido.value or "").strip().upper()
        id_almacen_sel = int(self.dd_np_almacen.value) if (self.dd_np_almacen.value and str(self.dd_np_almacen.value).isdigit()) else 1

        es_usd = (self.radio_np_moneda.value == "USD")
        simb = "$" if es_usd else "S/"
        es_por_empaque = (self.dd_np_modalidad.value == "Por Empaque")

        if es_por_empaque:
            nom_empaque = (self.in_np_nom_empaque.value or "").strip() or "Caja"
            cant_empaques = self._parse_int_seguro(self.in_np_cant_empaques.value)
            unids_por_empaque = self._parse_int_seguro(self.in_np_unid_empaque.value)
            if unids_por_empaque <= 0:
                self.mostrar_mensaje("⚠️ Las Unidades por Empaque deben ser mayores a 0.", ft.colors.RED)
                return
            costo_empaque = round(self._parse_float_seguro(self.in_np_costo_empaque.value), 2)
            costo_unitario = round(costo_empaque / unids_por_empaque, 2)
            total_unidades = cant_empaques * unids_por_empaque
            inversion_total = round(cant_empaques * costo_empaque, 2)
        else:
            nom_empaque = ""
            cant_empaques = 1
            unids_por_empaque = self._parse_int_seguro(self.in_np_cant_unidades.value)
            costo_unitario = round(self._parse_float_seguro(self.in_np_costo_unidad.value), 2)
            costo_empaque = 0.00
            total_unidades = unids_por_empaque
            inversion_total = round(total_unidades * costo_unitario, 2)

        pventa_uni = round(self._parse_float_seguro(self.in_np_pventa_uni.value), 2)
        pventa_emp = round(self._parse_float_seguro(self.in_np_pventa_emp.value), 2)

        # Regla multimoneda: guardar costo en la moneda elegida y 0.00 en la otra
        c_uni_pen = 0.00 if es_usd else costo_unitario
        c_uni_usd = costo_unitario if es_usd else 0.00
        c_caja_pen = 0.00 if es_usd else costo_empaque
        c_caja_usd = costo_empaque if es_usd else 0.00

        p_uni_pen = pventa_uni
        p_uni_usd = 0.00
        p_caja_pen = 0.00 if es_usd else pventa_emp
        p_caja_usd = pventa_emp if es_usd else 0.00

        if total_unidades > 0:
            num_comp_np_val = (self.in_np_num_comp.value or self.input_num_comp.value or "").strip()
            if not num_comp_np_val:
                self.mostrar_mensaje("⚠️ El Número de Comprobante es obligatorio para registrar el ingreso inicial.", ft.colors.RED)
                try:
                    self.in_np_num_comp.focus()
                    self.page.update()
                except Exception:
                    pass
                return

        self.btn_guardar_np.disabled = True
        self.btn_guardar_np.text = "Guardando..."
        self.page.update()

        try:
            dt_now = ahora_local()
            nom_almacen_sel = "Almacén Principal"
            id_alm_principal = 1
            for a in DataManager.almacenes:
                if "principal" in a["nombre"].lower():
                    id_alm_principal = a["id"]
                if a["id"] == id_almacen_sel:
                    nom_almacen_sel = a["nombre"]

            with obtener_cursor(commit=True) as cursor:
                cursor.execute("SELECT COALESCE(MAX(orden), 0) + 1 FROM productos")
                siguiente_orden = cursor.fetchone()[0]

                # 1. Insertar producto en `productos`
                cursor.execute("""
                    INSERT INTO productos (
                        nombre, presentacion, categoria, grupo_surtido, stock,
                        codigo_barras, codigo_producto, orden,
                        costo_uni_pen, costo_uni_usd, costo_caja_pen, costo_caja_usd,
                        precio_uni_pen, precio_uni_usd, precio_caja_pen, precio_caja_usd
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """, (
                    nombre, presentacion, categoria, grupo_surtido, total_unidades,
                    codigo, codigo, siguiente_orden,
                    c_uni_pen, c_uni_usd, c_caja_pen, c_caja_usd,
                    p_uni_pen, p_uni_usd, p_caja_pen, p_caja_usd
                ))
                id_nuevo_prod = cursor.lastrowid

                # 2. Si fue Por Empaque, registrar en `producto_empaques` para disponibilidad inmediata en POS
                if es_por_empaque and nom_empaque and unids_por_empaque > 0:
                    cursor.execute("""
                        INSERT INTO producto_empaques
                        (id_producto, nombre_empaque, unidades_contenidas, precio_venta_soles, precio_venta_dolares)
                        VALUES (%s, %s, %s, %s, %s)
                    """, (id_nuevo_prod, nom_empaque, unids_por_empaque, p_caja_pen, p_caja_usd))

                # 3. Si la cantidad comprada > 0, registrar movimiento en compras / lotes_ingreso / historial_ingresos
                if total_unidades > 0:
                    id_prov = int(self.dropdown_proveedor.value) if (self.dropdown_proveedor.value and str(self.dropdown_proveedor.value).isdigit()) else None
                    if not id_prov:
                        cursor.execute("SELECT id FROM proveedores ORDER BY id ASC LIMIT 1")
                        f_prov = cursor.fetchone()
                        if f_prov:
                            id_prov = int(f_prov[0])
                        else:
                            cursor.execute(
                                "INSERT INTO proveedores (ruc, razon_social) VALUES (%s, %s)",
                                ("00000000000", "PROVEEDOR GENERAL")
                            )
                            id_prov = cursor.lastrowid

                    tipo_comp = self.dropdown_tipo_comp.value or "Nota de Compra"
                    num_comp = (self.in_np_num_comp.value or self.input_num_comp.value or "").strip()
                    est_pago = (self.dropdown_estado_pago.value or "PAGADO").strip().upper()
                    if est_pago not in ("PAGADO", "CREDITO", "PRESTADO"):
                        est_pago = "PAGADO"
                    moneda_np = "USD" if es_usd else "PEN"
                    tot_pen_np = 0.00 if es_usd else inversion_total
                    tot_usd_np = inversion_total if es_usd else 0.00
                    pag_pen_np = tot_pen_np if est_pago == "PAGADO" else 0.00
                    pag_usd_np = tot_usd_np if est_pago == "PAGADO" else 0.00

                    cursor.execute("""
                        INSERT INTO compras
                        (id_proveedor, fecha_compra, tipo_comprobante, numero_comprobante,
                         estado_pago, condicion_inicial, total_compra, total_pen, total_usd,
                         monto_pagado_pen, monto_pagado_usd, moneda, almacen_destino)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """, (
                        id_prov, dt_now, tipo_comp, num_comp,
                        est_pago, est_pago, inversion_total, tot_pen_np, tot_usd_np,
                        pag_pen_np, pag_usd_np, moneda_np, nom_almacen_sel
                    ))
                    id_compra = cursor.lastrowid

                    cajas_lote = cant_empaques if es_por_empaque else total_unidades
                    unids_x_caja_lote = unids_por_empaque if es_por_empaque else 1
                    precio_caja_lote = costo_empaque if es_por_empaque else costo_unitario

                    cursor.execute("""
                        INSERT INTO lotes_ingreso
                        (id_compra, id_producto, cantidad_cajas, unidades_por_caja,
                         cantidad_total_unidades, stock_restante, precio_compra_caja, costo_unitario, moneda)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """, (
                        id_compra, id_nuevo_prod, cajas_lote, unids_x_caja_lote,
                        total_unidades, total_unidades, precio_caja_lote, costo_unitario, moneda_np
                    ))

                    cursor.execute("""
                        INSERT INTO historial_ingresos
                        (id_producto, cantidad, destino, comentarios, fecha_ingreso)
                        VALUES (%s, %s, %s, %s, %s)
                    """, (
                        id_nuevo_prod, total_unidades, nom_almacen_sel,
                        f"Ingreso inicial de producto nuevo ({self.dd_np_modalidad.value})", dt_now
                    ))

                    # Si el almacén destino elegido es una sede secundaria, asignar su stock mediante registro RECIBIDO
                    if id_almacen_sel != id_alm_principal:
                        cursor.execute("""
                            INSERT INTO traslados
                            (codigo_lote, id_producto, id_almacen_origen, id_almacen_destino, cantidad, estado, observacion, fecha_salida, fecha_recepcion)
                            VALUES (%s, %s, %s, %s, %s, 'RECIBIDO', %s, %s, %s)
                        """, (
                            f"INI-{id_nuevo_prod}", id_nuevo_prod, 0, id_almacen_sel,
                            total_unidades, f"Stock inicial directo en {nom_almacen_sel}", dt_now, dt_now
                        ))

            # 4. Cerrar modal de forma segura y refrescar Caché en Memoria (DataManager)
            self.dialogo_nuevo_producto.open = False
            DataManager.recargar_productos()
            DataManager.recargar_categorias()

            self.cargar_catalogos()
            if total_unidades > 0:
                self.input_num_comp.value = self._obtener_siguiente_comprobante_proveedor(self.dropdown_proveedor.value)
            self.cargar_lotes_recientes()
            self.cargar_cuentas_por_pagar(actualizar_pagina=False)
            if self.fn_recargar_inventario:
                self.fn_recargar_inventario()

            # Preseleccionar el producto recién creado en el formulario de Compras
            prod_mem = DataManager.productos_por_id.get(id_nuevo_prod)
            if prod_mem:
                self.seleccionar_producto_buscado({
                    "id": id_nuevo_prod,
                    "nombre": prod_mem["nombre"],
                    "pres": prod_mem["presentacion"],
                    "stock": prod_mem["stock"],
                    "c_caja_pen": prod_mem["costo_caja_pen"],
                    "c_caja_usd": prod_mem["costo_caja_usd"],
                    "c_uni_pen": prod_mem["costo_uni_pen"],
                    "c_uni_usd": prod_mem["costo_uni_usd"]
                })

            if total_unidades > 0:
                self.mostrar_mensaje(
                    f"✅ Producto '{nombre}' creado con +{total_unidades} uds en {nom_almacen_sel} ({simb} {inversion_total:.2f}).",
                    ft.colors.GREEN_700,
                    actualizar=False
                )
            else:
                self.mostrar_mensaje(
                    f"✅ Producto '{nombre}' creado en catálogo (sin ingreso inicial de compra).",
                    ft.colors.GREEN_700,
                    actualizar=False
                )
        except Exception as ex:
            print(f"Error guardando nuevo producto e ingreso: {ex}")
            self.mostrar_mensaje(f"❌ Error en transacción: {ex}", ft.colors.RED, actualizar=False)
        finally:
            self.btn_guardar_np.disabled = False
            self.btn_guardar_np.text = "Guardar Producto y Registrar Ingreso"
            self.page.update()

    # ── CAMBIO DE MONEDA, TIPO DE CAMBIO Y MODALIDAD (POR EMPAQUE VS POR UNIDAD) ──
    def moneda_item_activa(self) -> str:
        val = (getattr(self, "dd_moneda_item", None) and self.dd_moneda_item.value) or ""
        val_up = str(val).strip().upper()
        if val_up in ("PEN", "USD"):
            return val_up
        rad = str(getattr(self.radio_moneda, "value", "USD") or "USD").strip().upper()
        return "PEN" if rad == "PEN" else "USD"

    def simbolo_moneda_item(self) -> str:
        return "$" if self.moneda_item_activa() == "USD" else "S/"

    def simbolo_moneda(self) -> str:
        return self.simbolo_moneda_item()

    def al_cambiar_tc_compra_memoria(self, e=None):
        """En on_change: actualiza DataManager.tc_actual al instante y programa guardado con debounce (~0.6 s)."""
        tc_val = DataManager.programar_guardado_tc(self.input_tc_compra.value)
        if tc_val is not None:
            self.in_np_tc.value = DataManager.formatear_tc(tc_val)
        self._actualizar_indicador_referencia_compra()
        self.actualizar_conversor_compra_en_vivo(actualizar_pagina=False)
        self.calcular_costeo_tiempo_real()

    def al_cambiar_tc_modal_np_memoria(self, e=None):
        """En on_change del modal Nuevo Producto: actualiza DataManager.tc_actual y programa guardado con debounce (~0.6 s)."""
        tc_val = DataManager.programar_guardado_tc(self.in_np_tc.value)
        if tc_val is not None:
            self.input_tc_compra.value = DataManager.formatear_tc(tc_val)
        self.calcular_costos_nuevo_producto()

    def persistir_tc_compra(self, e=None):
        """Persiste de inmediato en MySQL en on_blur / on_submit cancelando cualquier timer pendiente."""
        guardado = DataManager.guardar_tipo_cambio(self.input_tc_compra.value)
        tc_final = guardado if guardado is not None else float(DataManager.tc_actual)
        tc_str = DataManager.formatear_tc(tc_final)
        self.input_tc_compra.value = tc_str
        self.in_np_tc.value = tc_str
        self._actualizar_indicador_referencia_compra()
        self.actualizar_conversor_compra_en_vivo(actualizar_pagina=False)
        self.calcular_costeo_tiempo_real()

    def persistir_tc_modal_np(self, e=None):
        """Persiste de inmediato en MySQL desde Nuevo Producto en on_blur / on_submit cancelando timer pendiente."""
        guardado = DataManager.guardar_tipo_cambio(self.in_np_tc.value)
        tc_final = guardado if guardado is not None else float(DataManager.tc_actual)
        tc_str = DataManager.formatear_tc(tc_final)
        self.in_np_tc.value = tc_str
        self.input_tc_compra.value = tc_str
        self.calcular_costos_nuevo_producto()

    def cambiar_modalidad_ingreso_compra(self, e=None, actualizar_pagina: bool = True):
        es_por_unidad = (self.dd_modalidad_ingreso.value == "Por Unidad")
        simb = self.simbolo_moneda_item()
        self.input_unid_por_caja.visible = not es_por_unidad
        if es_por_unidad:
            self.input_cant_cajas.label = "Cant. Unidades"
            self.input_precio_caja.label = f"Costo Unidad ({simb})"
            self.dd_modalidad_ingreso.col = {"xs": 12, "sm": 6, "md": 4, "lg": 3}
            self.dd_moneda_item.col = {"xs": 12, "sm": 6, "md": 4, "lg": 2}
            self.input_cant_cajas.col = {"xs": 6, "sm": 6, "md": 4, "lg": 2}
            self.input_precio_caja.col = {"xs": 6, "sm": 6, "md": 6, "lg": 3}
            self.btn_agregar_item_lista.col = {"xs": 12, "sm": 12, "md": 6, "lg": 2}
        else:
            self.input_cant_cajas.label = "Cant. Empaques"
            self.input_precio_caja.label = f"Costo Empaque ({simb})"
            self.dd_modalidad_ingreso.col = {"xs": 12, "sm": 6, "md": 4, "lg": 2}
            self.dd_moneda_item.col = {"xs": 12, "sm": 6, "md": 4, "lg": 2}
            self.input_cant_cajas.col = {"xs": 6, "sm": 6, "md": 4, "lg": 2}
            self.input_unid_por_caja.col = {"xs": 6, "sm": 6, "md": 4, "lg": 2}
            self.input_precio_caja.col = {"xs": 12, "sm": 6, "md": 4, "lg": 2}
            self.btn_agregar_item_lista.col = {"xs": 12, "sm": 6, "md": 4, "lg": 2}
        if self.producto_seleccionado:
            es_usd = (self.moneda_item_activa() == "USD")
            if es_por_unidad:
                sug_u = self.producto_seleccionado.get("c_uni_usd", 0.0) if es_usd else self.producto_seleccionado.get("c_uni_pen", 0.0)
                self.input_precio_caja.value = f"{sug_u:.2f}" if sug_u > 0 else ""
            else:
                sug_c = self.producto_seleccionado.get("c_caja_usd", 0.0) if es_usd else self.producto_seleccionado.get("c_caja_pen", 0.0)
                self.input_precio_caja.value = f"{sug_c:.2f}" if sug_c > 0 else ""
        self.calcular_costeo_tiempo_real(actualizar_pagina=actualizar_pagina)

    def cambiar_moneda_compra(self, e=None, actualizar_pagina: bool = True):
        """
        Actualiza la moneda por defecto para el siguiente ítem sin alterar ni borrar
        la moneda original de los productos ya agregados a `Lista de Compra Actual`.
        """
        val_gen = str(self.radio_moneda.value or "USD").strip().upper()
        if val_gen in ("PEN", "USD"):
            self.dd_moneda_item.value = val_gen
        elif self.dd_moneda_item.value not in ("PEN", "USD"):
            self.dd_moneda_item.value = "PEN"
        self.cambiar_moneda_item(actualizar_pagina=actualizar_pagina)

    def cambiar_moneda_item(self, e=None, actualizar_pagina: bool = True):
        """Cambia la moneda únicamente del ítem en edición (sección 2), sin tocar la lista actual."""
        mon_it = self.moneda_item_activa()
        simb = "$" if mon_it == "USD" else "S/"
        es_por_unidad = (self.dd_modalidad_ingreso.value == "Por Unidad")
        self.input_precio_caja.label = f"Costo Unidad ({simb})" if es_por_unidad else f"Costo Empaque ({simb})"
        self.input_costo_unitario.label = f"Costo Unitario Exacto ({simb})"
        self.input_total_compra.label = f"Total del Lote ({simb})"
        if hasattr(self, "dd_calc_moneda_destino"):
            self.dd_calc_moneda_destino.value = mon_it
            self.actualizar_conversor_compra_en_vivo(actualizar_pagina=False)
        if self.producto_seleccionado and not (self.input_precio_caja.value or "").strip():
            es_usd = (mon_it == "USD")
            if es_por_unidad:
                sug = self.producto_seleccionado.get("c_uni_usd", 0.0) if es_usd else self.producto_seleccionado.get("c_uni_pen", 0.0)
            else:
                sug = self.producto_seleccionado.get("c_caja_usd", 0.0) if es_usd else self.producto_seleccionado.get("c_caja_pen", 0.0)
            if sug > 0:
                self.input_precio_caja.value = f"{sug:.2f}"
        self.calcular_costeo_tiempo_real(actualizar_pagina=actualizar_pagina)

    def actualizar_resumen_totales_compra(self):
        """Calcula en tiempo real Total Soles, Total Dólares y Total General Eq. (S/)."""
        if not hasattr(self, "lbl_total_soles_compra"):
            return
        if self.items_borrador:
            tot_pen = sum(float(it.get("subtotal", 0.0) or 0.0) for it in self.items_borrador if str(it.get("moneda", "PEN")).upper() != "USD")
            tot_usd = sum(float(it.get("subtotal", 0.0) or 0.0) for it in self.items_borrador if str(it.get("moneda", "PEN")).upper() == "USD")
        else:
            tot_lote = self._parse_float_seguro(getattr(self.input_total_compra, "value", "0"))
            if self.moneda_item_activa() == "USD":
                tot_pen = 0.0
                tot_usd = tot_lote
            else:
                tot_pen = tot_lote
                tot_usd = 0.0
        tc = self._obtener_tc_vigente_compra()
        tot_eq_pen = tot_pen + (tot_usd * tc)
        self.lbl_total_soles_compra.value = f"Total Soles: S/ {tot_pen:.2f}"
        self.lbl_total_dolares_compra.value = f"Total Dólares: $ {tot_usd:.2f}"
        self.lbl_total_general_eq_pen.value = f"Total General Eq. (S/): S/ {tot_eq_pen:.2f}"

    def _obtener_tc_vigente_compra(self) -> float:
        tc_inp = DataManager.parsear_tc_valido(self.input_tc_compra.value) if hasattr(self, "input_tc_compra") else None
        if tc_inp is not None and tc_inp > 0.5:
            return tc_inp
        tc_mem = float(getattr(DataManager, "tc_actual", 3.75) or 3.75)
        return tc_mem if tc_mem > 0.5 else 3.75

    def _consultar_referencia_ultima_compra(self, id_producto: int, prod_dict: dict | None = None) -> dict:
        ref = {
            "tiene_historial": False,
            "costo_unitario": 0.0,
            "precio_caja": 0.0,
            "unidades_por_caja": 1,
            "moneda": "PEN",
            "fecha_str": "",
            "tiene_costo_catalogo": False,
        }
        fila_prod = None
        try:
            with obtener_cursor() as cursor:
                cursor.execute(
                    """SELECT l.costo_unitario,
                              l.precio_compra_caja,
                              l.unidades_por_caja,
                              COALESCE(NULLIF(TRIM(l.moneda), ''), NULLIF(TRIM(c.moneda), ''), 'USD') AS moneda_compra,
                              c.fecha_compra
                       FROM lotes_ingreso l
                       LEFT JOIN compras c ON l.id_compra = c.id
                       WHERE l.id_producto = %s
                       ORDER BY COALESCE(c.fecha_compra, '1970-01-01 00:00:00') DESC, l.id DESC
                       LIMIT 1""",
                    (int(id_producto),)
                )
                fila_lote = cursor.fetchone()
                if fila_lote:
                    c_uni_db = float(fila_lote[0] or 0.0)
                    p_caja_db = float(fila_lote[1] or 0.0)
                    u_caja_db = max(1, int(fila_lote[2] or 1))
                    mon_raw = str(fila_lote[3] or "USD").strip().upper()
                    mon_norm = "USD" if mon_raw in ("USD", "$", "DOLARES", "DÓLARES") else "PEN"
                    if c_uni_db <= 0 and p_caja_db > 0 and u_caja_db > 0:
                        c_uni_db = p_caja_db / u_caja_db
                    if c_uni_db > 0:
                        ref["tiene_historial"] = True
                        ref["costo_unitario"] = c_uni_db
                        ref["precio_caja"] = p_caja_db
                        ref["unidades_por_caja"] = u_caja_db
                        ref["moneda"] = mon_norm
                        ref["fecha_str"] = self._formatear_fecha_compra_dmy(fila_lote[4])
                        return ref

                cursor.execute(
                    """SELECT COALESCE(costo_uni_pen, 0),
                              COALESCE(costo_uni_usd, 0),
                              COALESCE(costo_caja_pen, 0),
                              COALESCE(costo_caja_usd, 0)
                       FROM productos
                       WHERE id_producto = %s""",
                    (int(id_producto),)
                )
                fila_prod = cursor.fetchone()
        except Exception as ex:
            print(f"Aviso consultando última compra referencial: {ex}")

        prod_mem = DataManager.obtener_producto_por_id(int(id_producto), {}) or {}
        unids_ref = max(1, int(prod_mem.get("unidades_por_caja", 1) or 1))
        if fila_prod:
            cu_pen = float(fila_prod[0] or 0.0)
            cu_usd = float(fila_prod[1] or 0.0)
            cc_pen = float(fila_prod[2] or 0.0)
            cc_usd = float(fila_prod[3] or 0.0)
        else:
            src = prod_dict or prod_mem
            cu_pen = float(src.get("c_uni_pen", src.get("costo_uni_pen", 0.0)) or 0.0)
            cu_usd = float(src.get("c_uni_usd", src.get("costo_uni_usd", 0.0)) or 0.0)
            cc_pen = float(src.get("c_caja_pen", src.get("costo_caja_pen", 0.0)) or 0.0)
            cc_usd = float(src.get("c_caja_usd", src.get("costo_caja_usd", 0.0)) or 0.0)

        if cu_usd > 0:
            ref.update({"costo_unitario": cu_usd, "precio_caja": cc_usd, "unidades_por_caja": unids_ref, "moneda": "USD", "tiene_costo_catalogo": True})
        elif cu_pen > 0:
            ref.update({"costo_unitario": cu_pen, "precio_caja": cc_pen, "unidades_por_caja": unids_ref, "moneda": "PEN", "tiene_costo_catalogo": True})
        elif cc_usd > 0:
            ref.update({"costo_unitario": cc_usd / unids_ref, "precio_caja": cc_usd, "unidades_por_caja": unids_ref, "moneda": "USD", "tiene_costo_catalogo": True})
        elif cc_pen > 0:
            ref.update({"costo_unitario": cc_pen / unids_ref, "precio_caja": cc_pen, "unidades_por_caja": unids_ref, "moneda": "PEN", "tiene_costo_catalogo": True})
        return ref

    def _actualizar_indicador_referencia_compra(self):
        if not hasattr(self, "lbl_ref_ultima_compra"):
            return
        if not self.producto_seleccionado or not self.ref_ultima_compra:
            self.icono_ref_compra.color = "#64748B"
            self.lbl_ref_ultima_compra.value = "Selecciona un producto para consultar su última compra referencial."
            self.lbl_ref_ultima_compra.color = "#475569"
            return

        ref = self.ref_ultima_compra
        tc = self._obtener_tc_vigente_compra()
        c_u = float(ref.get("costo_unitario", 0.0) or 0.0)
        fmt_cu = f"{c_u:.2f}" if abs(c_u - round(c_u, 2)) < 0.005 else f"{c_u:.4f}"

        if ref.get("tiene_historial"):
            self.icono_ref_compra.color = "#2563EB"
            self.lbl_ref_ultima_compra.color = "#1E3A8A"
            if ref.get("moneda") == "USD":
                eq_pen = c_u * tc
                txt = f"Última compra ref.: $ {fmt_cu} (equiv. S/ {eq_pen:.2f}) — {ref.get('fecha_str') or '-'}"
            else:
                eq_usd = (c_u / tc) if tc > 0 else 0.0
                txt = f"Última compra ref.: S/ {fmt_cu} (equiv. $ {eq_usd:.2f}) — {ref.get('fecha_str') or '-'}"
            u_caja = int(ref.get("unidades_por_caja", 1) or 1)
            p_caja = float(ref.get("precio_caja", 0.0) or 0.0)
            if u_caja > 1 and p_caja > 0:
                simb_r = "$" if ref.get("moneda") == "USD" else "S/"
                txt += f"  •  Empaque x{u_caja}: {simb_r} {p_caja:.2f}"
            self.lbl_ref_ultima_compra.value = txt
        else:
            self.icono_ref_compra.color = "#D97706"
            self.lbl_ref_ultima_compra.color = "#92400E"
            if ref.get("tiene_costo_catalogo") and c_u > 0:
                if ref.get("moneda") == "USD":
                    eq_pen = c_u * tc
                    self.lbl_ref_ultima_compra.value = (
                        f"Sin compras previas (Costo catálogo: $ {fmt_cu} | equiv. S/ {eq_pen:.2f})"
                    )
                else:
                    eq_usd = (c_u / tc) if tc > 0 else 0.0
                    self.lbl_ref_ultima_compra.value = (
                        f"Sin compras previas (Costo catálogo: S/ {fmt_cu} | equiv. $ {eq_usd:.2f})"
                    )
            else:
                self.lbl_ref_ultima_compra.value = "Sin compras previas (Costo catálogo: S/ 0.00)"

    def _calcular_valores_conversor_compra(self) -> tuple[float, float, float, float]:
        tc = self._obtener_tc_vigente_compra()
        raw = str(self.in_calc_costo_base.value or "").replace(",", ".").strip()
        try:
            monto_base = float(raw) if raw else 0.0
            if monto_base < 0:
                monto_base = 0.0
        except ValueError:
            monto_base = 0.0

        mon_orig = (self.dd_calc_moneda_base.value or "USD").upper()
        if mon_orig == "USD":
            monto_usd = monto_base
            monto_pen = monto_base * tc
        else:
            monto_pen = monto_base
            monto_usd = (monto_base / tc) if tc > 0 else 0.0
        return monto_base, monto_pen, monto_usd, tc

    def actualizar_conversor_compra_en_vivo(self, e=None, actualizar_pagina: bool = True):
        if not hasattr(self, "lbl_calc_conversion"):
            return
        monto_base, monto_pen, monto_usd, tc = self._calcular_valores_conversor_compra()
        mon_vista = (self.dd_calc_moneda_destino.value or "USD").upper()

        if mon_vista == "PEN":
            if monto_base > 0:
                self.lbl_calc_conversion.value = f"En Soles: S/ {monto_pen:.2f} (exacto: S/ {monto_pen:.4f} • TC {tc:.3f})"
            else:
                self.lbl_calc_conversion.value = f"En Soles: S/ 0.00 (TC {tc:.3f})"
            self.lbl_calc_conversion.color = "#065F46"
            self.badge_calc_conversion.bgcolor = "#ECFDF5"
            self.badge_calc_conversion.border = ft.border.all(1, "#A7F3D0")
        else:
            if monto_base > 0:
                fmt_usd = f"{monto_usd:.2f}" if abs(monto_usd - round(monto_usd, 2)) < 0.005 else f"{monto_usd:.4f}"
                self.lbl_calc_conversion.value = (
                    f"En Dólares: $ {fmt_usd}  •  Equiv. ref.: S/ {monto_pen:.2f} (TC {tc:.3f})"
                )
            else:
                self.lbl_calc_conversion.value = f"En Dólares: $ 0.00  •  Equiv. ref.: S/ 0.00 (TC {tc:.3f})"
            self.lbl_calc_conversion.color = "#1E3A8A"
            self.badge_calc_conversion.bgcolor = "#EFF6FF"
            self.badge_calc_conversion.border = ft.border.all(1, "#BFDBFE")

        if actualizar_pagina and self.page:
            self.page.update()

    def aplicar_costo_conversor_a_item(self, e=None):
        monto_base, monto_pen, monto_usd, _ = self._calcular_valores_conversor_compra()
        if monto_base <= 0:
            self.mostrar_mensaje("⚠️ Ingresa un monto válido mayor a 0 en el conversor.", ft.colors.RED)
            return

        mon_elegida = (self.dd_calc_moneda_destino.value or "USD").upper()
        if mon_elegida not in ("PEN", "USD"):
            mon_elegida = "USD"
        if self.dd_moneda_item.value != mon_elegida:
            self.dd_moneda_item.value = mon_elegida
            self.cambiar_moneda_item(actualizar_pagina=False)

        mon_compra_activa = self.moneda_item_activa()
        costo_uni_aplicar = monto_usd if mon_compra_activa == "USD" else monto_pen
        simb_act = "$" if mon_compra_activa == "USD" else "S/"

        es_por_unidad = (self.dd_modalidad_ingreso.value == "Por Unidad")
        if es_por_unidad:
            fmt_val = f"{costo_uni_aplicar:.2f}" if abs(costo_uni_aplicar - round(costo_uni_aplicar, 2)) < 0.0005 else f"{costo_uni_aplicar:.4f}"
            self.input_precio_caja.value = fmt_val
        else:
            unid_str = (self.input_unid_por_caja.value or "").strip()
            unids_emp = int(unid_str) if (unid_str.isdigit() and int(unid_str) > 0) else 1
            if not unid_str.isdigit() or int(unid_str) <= 0:
                self.input_unid_por_caja.value = "1"
            costo_empaque_aplicar = round(costo_uni_aplicar * unids_emp, 2)
            self.input_precio_caja.value = f"{costo_empaque_aplicar:.2f}"

        self.calcular_costeo_tiempo_real(actualizar_pagina=False)
        self.mostrar_mensaje(
            f"✅ Costo unitario aplicado: {simb_act} {costo_uni_aplicar:.4f} ({simb_act} {costo_uni_aplicar:.2f}).",
            ft.colors.GREEN_700
        )

    def calcular_costeo_tiempo_real(self, e=None, actualizar_pagina: bool = True):
        try:
            es_por_unidad = (self.dd_modalidad_ingreso.value == "Por Unidad")
            cant_str = self.input_cant_cajas.value.strip() if self.input_cant_cajas.value else "0"
            unid_str = self.input_unid_por_caja.value.strip() if self.input_unid_por_caja.value else "0"
            precio_str = self.input_precio_caja.value.replace(",", ".").strip() if self.input_precio_caja.value else "0"

            cantidad_base = int(cant_str) if cant_str.isdigit() else 0
            unidades_x_caja = 1 if es_por_unidad else (int(unid_str) if unid_str.isdigit() else 0)
            try:
                precio_ingresado = float(precio_str) if precio_str else 0.0
            except ValueError:
                precio_ingresado = 0.0

            if es_por_unidad:
                total_unidades = cantidad_base
                costo_unitario = precio_ingresado
                total_lote = cantidad_base * precio_ingresado
            else:
                total_unidades = cantidad_base * unidades_x_caja
                costo_unitario = (precio_ingresado / unidades_x_caja) if unidades_x_caja > 0 else 0.0
                total_lote = cantidad_base * precio_ingresado

            self.input_total_unidades.value = str(total_unidades)
            self.input_costo_unitario.value = f"{costo_unitario:.4f}"
            self.input_total_compra.value = f"{total_lote:.2f}"

            # Utilidad unitaria en tiempo real en Soles (S/) usando TC en caché cuando el ítem está en USD
            tc_uso = DataManager.parsear_tc_valido(self.input_tc_compra.value) or float(getattr(DataManager, "tc_actual", 3.75) or 3.75)
            costo_uni_pen = round(costo_unitario * tc_uso, 4) if (self.moneda_item_activa() == "USD") else costo_unitario
            pv_uni_pen = 0.0
            if self.producto_seleccionado:
                prod_mem = DataManager.productos_por_id.get(int(self.producto_seleccionado["id"]), {})
                pv_uni_pen = float(prod_mem.get("precio_uni_pen", 0.0) or 0.0)
                if pv_uni_pen <= 0 and float(prod_mem.get("precio_uni_usd", 0.0) or 0.0) > 0:
                    pv_uni_pen = round(float(prod_mem["precio_uni_usd"]) * tc_uso, 2)

            if costo_uni_pen > 0 and pv_uni_pen > 0:
                util_u_s = pv_uni_pen - costo_uni_pen
                margen_u_s = (util_u_s / costo_uni_pen) * 100.0
                sig_u = "+" if util_u_s >= 0 else ""
                sig_m = "+" if margen_u_s >= 0 else ""
                self.lbl_utilidad_uni_compra.value = f"Util. Unid: S/ {sig_u}{util_u_s:.2f} ({sig_m}{margen_u_s:.1f}%)"
                if util_u_s >= 0:
                    self.lbl_utilidad_uni_compra.color = "#065F46"
                    self.badge_utilidad_uni_compra.bgcolor = "#DCFCE7"
                    self.badge_utilidad_uni_compra.border = ft.border.all(1, "#10B981")
                else:
                    self.lbl_utilidad_uni_compra.color = ft.colors.RED_700
                    self.badge_utilidad_uni_compra.bgcolor = "#FEE2E2"
                    self.badge_utilidad_uni_compra.border = ft.border.all(1, ft.colors.RED_400)
            elif costo_uni_pen > 0:
                self.lbl_utilidad_uni_compra.value = f"Costo S/: {costo_uni_pen:.2f} (Sin P. Venta)"
                self.lbl_utilidad_uni_compra.color = "#475569"
                self.badge_utilidad_uni_compra.bgcolor = "#F1F5F9"
                self.badge_utilidad_uni_compra.border = ft.border.all(1, "#CBD5E1")
            else:
                self.lbl_utilidad_uni_compra.value = "Util. Unid: S/ 0.00 (0.0%)"
                self.lbl_utilidad_uni_compra.color = "#475569"
                self.badge_utilidad_uni_compra.bgcolor = "#F1F5F9"
                self.badge_utilidad_uni_compra.border = ft.border.all(1, "#CBD5E1")

            self.actualizar_resumen_totales_compra()
            if actualizar_pagina and self.page:
                self.page.update()
        except Exception as ex:
            print(f"Error en cálculo de costeo: {ex}")

    # ── BUSCADOR MANUAL DE PRODUCTOS EN TIEMPO REAL + BOTÓN "¿NO EXISTE? CREAR NUEVO PRODUCTO" ──
    def limpiar_busqueda_producto(self, e=None):
        self.input_buscar_producto.value = ""
        self.producto_seleccionado = None
        self.ref_ultima_compra = None
        self.lista_resultados_prod.controls.clear()
        self.lista_resultados_prod.visible = False
        self.badge_producto_sel.bgcolor = "#F1F5F9"
        self.badge_producto_sel.border = ft.border.all(1, "#CBD5E1")
        self.badge_producto_sel.content = ft.Row([
            ft.Icon(ft.icons.INVENTORY_2_OUTLINED, size=18, color="#64748B"),
            ft.Text(
                "Ningún producto seleccionado",
                size=12,
                weight=ft.FontWeight.BOLD,
                color="#64748B",
                max_lines=1,
                overflow=ft.TextOverflow.ELLIPSIS,
                expand=True
            )
        ], spacing=8)
        self._actualizar_indicador_referencia_compra()
        self.calcular_costeo_tiempo_real(actualizar_pagina=False)
        self.page.update()

    def buscar_producto_dinamico(self, e):
        texto = (self.input_buscar_producto.value or "").strip()
        if len(texto) < 2:
            if self.lista_resultados_prod.visible:
                self.lista_resultados_prod.controls.clear()
                self.lista_resultados_prod.visible = False
                self.page.update()
            return
        self.ejecutar_busqueda_producto(texto)

    def ejecutar_busqueda_producto(self, texto: str):
        try:
            resultados = DataManager.buscar_productos(busqueda=texto, limite=20)
            self.lista_resultados_prod.controls.clear()
            self.lista_resultados_prod.visible = True

            if resultados:
                for p in resultados:
                    id_p = p["id_producto"]
                    st_val = p["stock"]
                    c_pen = p["costo_caja_pen"]
                    c_usd = p["costo_caja_usd"]
                    prod_dict = {
                        "id": id_p,
                        "nombre": p["nombre"],
                        "pres": p["presentacion"],
                        "stock": st_val,
                        "c_caja_pen": c_pen,
                        "c_caja_usd": c_usd,
                        "c_uni_pen": p["costo_uni_pen"],
                        "c_uni_usd": p["costo_uni_usd"]
                    }
                    self.lista_resultados_prod.controls.append(
                        ft.ListTile(
                            leading=ft.Icon(ft.icons.LOCAL_BAR, color="#2563EB", size=20),
                            title=ft.Text(f"{prod_dict['nombre']} ({prod_dict['pres']})", size=13, weight=ft.FontWeight.BOLD),
                            subtitle=ft.Text(
                                f"ID: #{id_p} | Stock actual: {st_val} uds | C. Caja: S/ {c_pen:.2f} / $ {c_usd:.2f}",
                                size=11, color="#64748B"
                            ),
                            on_click=lambda _, pd=prod_dict: self.seleccionar_producto_buscado(pd)
                        )
                    )
            else:
                # Plus UX: Si no hay coincidencias, mostrar botón compacto "¿No existe? Crear nuevo producto"
                self.lista_resultados_prod.controls.append(
                    ft.Container(
                        padding=ft.padding.symmetric(horizontal=14, vertical=10),
                        bgcolor="#F8FAFC",
                        border=ft.border.all(1, "#CBD5E1"),
                        border_radius=8,
                        content=ft.Row([
                            ft.Row([
                                ft.Icon(ft.icons.SEARCH_OFF_ROUNDED, color="#64748B", size=20),
                                ft.Text(f"No se encontró '{texto}' en el catálogo.", size=12, color="#475569")
                            ], spacing=8),
                            ft.ElevatedButton(
                                "¿No existe? Crear nuevo producto",
                                icon=ft.icons.ADD_BOX_ROUNDED,
                                style=ft.ButtonStyle(
                                    bgcolor="#059669",
                                    color=ft.colors.WHITE,
                                    shape=ft.RoundedRectangleBorder(radius=8),
                                    padding=ft.padding.symmetric(horizontal=12, vertical=6)
                                ),
                                height=34,
                                on_click=lambda _, nom=texto: self.abrir_modal_nuevo_producto(nombre_inicial=nom)
                            )
                        ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN, wrap=True)
                    )
                )
            self.page.update()
        except Exception as ex:
            print(f"Error en búsqueda manual de compras: {ex}")

    def seleccionar_producto_buscado(self, prod_dict: dict):
        self.producto_seleccionado = prod_dict
        self.input_buscar_producto.value = f"{prod_dict['nombre']} ({prod_dict['pres']})"
        self.lista_resultados_prod.visible = False

        self.badge_producto_sel.bgcolor = "#ECFDF5"
        self.badge_producto_sel.border = ft.border.all(1.5, "#10B981")
        self.badge_producto_sel.content = ft.Row([
            ft.Icon(ft.icons.CHECK_CIRCLE, size=18, color="#059669"),
            ft.Text(
                f"Seleccionado: #{prod_dict['id']} {prod_dict['nombre']} (Stock: {prod_dict['stock']})",
                size=12,
                weight=ft.FontWeight.BOLD,
                color="#065F46",
                max_lines=1,
                overflow=ft.TextOverflow.ELLIPSIS,
                expand=True
            )
        ], spacing=8)

        self.ref_ultima_compra = self._consultar_referencia_ultima_compra(prod_dict["id"], prod_dict)
        self._actualizar_indicador_referencia_compra()
        c_ref_u = float(self.ref_ultima_compra.get("costo_unitario", 0.0) or 0.0)
        if c_ref_u > 0:
            self.dd_calc_moneda_base.value = self.ref_ultima_compra.get("moneda") or "USD"
            self.in_calc_costo_base.value = f"{c_ref_u:.2f}" if abs(c_ref_u - round(c_ref_u, 2)) < 0.0005 else f"{c_ref_u:.4f}"
        else:
            self.in_calc_costo_base.value = ""
        self.dd_calc_moneda_destino.value = self.moneda_item_activa()
        self.actualizar_conversor_compra_en_vivo(actualizar_pagina=False)

        if not self.input_precio_caja.value:
            es_usd = (self.moneda_item_activa() == "USD")
            if self.dd_modalidad_ingreso.value == "Por Unidad":
                sug = prod_dict.get("c_uni_usd", 0.0) if es_usd else prod_dict.get("c_uni_pen", 0.0)
            else:
                sug = prod_dict.get("c_caja_usd", 0.0) if es_usd else prod_dict.get("c_caja_pen", 0.0)
            if sug > 0:
                self.input_precio_caja.value = f"{sug:.2f}"
        self.calcular_costeo_tiempo_real(actualizar_pagina=False)

        self.page.update()

    # ── GESTIÓN DE LA LISTA DE COMPRA / BORRADOR ──
    def _construir_item_actual_formulario(self):
        if not self.producto_seleccionado:
            self.mostrar_mensaje("⚠️ Busca y selecciona un producto primero.", ft.colors.RED)
            return None

        es_por_unidad = (self.dd_modalidad_ingreso.value == "Por Unidad")
        cant_str = self.input_cant_cajas.value.strip() if self.input_cant_cajas.value else "0"
        unid_str = self.input_unid_por_caja.value.strip() if self.input_unid_por_caja.value else "0"
        precio_str = self.input_precio_caja.value.replace(",", ".").strip() if self.input_precio_caja.value else ""

        if not cant_str.isdigit() or int(cant_str) <= 0:
            lbl_err = "unidades" if es_por_unidad else "empaques"
            self.mostrar_mensaje(f"⚠️ La cantidad de {lbl_err} debe ser mayor a 0.", ft.colors.RED)
            return None
        if not es_por_unidad and (not unid_str.isdigit() or int(unid_str) <= 0):
            self.mostrar_mensaje("⚠️ Las unidades por empaque deben ser mayores a 0.", ft.colors.RED)
            return None

        try:
            precio_ingresado = float(precio_str)
            if precio_ingresado <= 0:
                raise ValueError()
        except ValueError:
            lbl_p = "Costo por Unidad" if es_por_unidad else "Costo por Empaque"
            self.mostrar_mensaje(f"⚠️ Ingresa un {lbl_p} válido mayor a 0.", ft.colors.RED)
            return None

        id_prod_sel = int(self.producto_seleccionado["id"])
        prod_mem = DataManager.productos_por_id.get(id_prod_sel, {})

        if es_por_unidad:
            cant_unidades = int(cant_str)
            cajas = cant_unidades
            unid_x_caja = 1
            total_unidades = cant_unidades
            costo_unitario = precio_ingresado
            precio_caja_ref = precio_ingresado
            subtotal = cant_unidades * costo_unitario
            empaque_exacto = "Unidad"
            modalidad_item = "Por Unidad"
        else:
            cajas = int(cant_str)
            unid_x_caja = int(unid_str)
            total_unidades = cajas * unid_x_caja
            costo_unitario = precio_ingresado / unid_x_caja
            precio_caja_ref = precio_ingresado
            subtotal = cajas * precio_ingresado
            empaque_exacto = ""
            for pe in prod_mem.get("empaques", []):
                if int(pe.get("unidades_contenidas", 0)) == unid_x_caja:
                    empaque_exacto = f"{pe['nombre_empaque']} x{unid_x_caja}"
                    break
            if not empaque_exacto:
                empaque_exacto = "Unidad" if unid_x_caja == 1 else f"Caja x{unid_x_caja}"
            modalidad_item = "Por Empaque"

        return {
            "id_producto": id_prod_sel,
            "nombre": self.producto_seleccionado["nombre"],
            "pres": self.producto_seleccionado["pres"],
            "moneda": self.moneda_item_activa(),
            "modalidad": modalidad_item,
            "empaque": empaque_exacto,
            "cantidad_cajas": cajas,
            "unidades_por_caja": unid_x_caja,
            "cantidad_total_unidades": total_unidades,
            "precio_compra_caja": precio_caja_ref,
            "costo_unitario": costo_unitario,
            "subtotal": subtotal
        }

    def agregar_item_a_lista(self, e=None):
        nuevo = self._construir_item_actual_formulario()
        if not nuevo:
            return

        existente = next(
            (
                it for it in self.items_borrador
                if it["id_producto"] == nuevo["id_producto"]
                and str(it.get("moneda", "PEN")).upper() == nuevo["moneda"]
            ),
            None
        )
        if existente:
            existente.update(nuevo)
        else:
            self.items_borrador.append(nuevo)

        self.limpiar_busqueda_producto()
        self.input_cant_cajas.value = "1"
        self.input_precio_caja.value = ""
        self.calcular_costeo_tiempo_real(actualizar_pagina=False)
        self.renderizar_tabla_borrador()
        self.page.update()

    def quitar_item_borrador(self, id_prod: int, moneda: str = None):
        if moneda is not None:
            mon_up = str(moneda).upper()
            self.items_borrador = [
                it for it in self.items_borrador
                if not (it["id_producto"] == id_prod and str(it.get("moneda", "PEN")).upper() == mon_up)
            ]
        else:
            self.items_borrador = [it for it in self.items_borrador if it["id_producto"] != id_prod]
        self.renderizar_tabla_borrador()
        self.page.update()

    def renderizar_tabla_borrador(self):
        self.contenedor_borrador.visible = len(self.items_borrador) > 0
        nuevas_filas = []
        for it in self.items_borrador:
            mon_it = str(it.get("moneda") or "PEN").strip().upper()
            simb_it = "$" if mon_it == "USD" else "S/"
            btn_del = ft.IconButton(
                icon=ft.icons.DELETE_OUTLINE,
                icon_size=18,
                icon_color=ft.colors.RED_600,
                tooltip="Quitar de la lista",
                on_click=lambda _, pid=it["id_producto"], m=mon_it: self.quitar_item_borrador(pid, m)
            )
            nuevas_filas.append(
                ft.DataRow(cells=[
                    ft.DataCell(ft.Text(f"#{it['id_producto']}", weight=ft.FontWeight.BOLD)),
                    ft.DataCell(ft.Text(f"{it['nombre']} ({it['pres']})", size=12)),
                    ft.DataCell(self._badge_moneda_item(mon_it)),
                    ft.DataCell(ft.Text(f"{it['cantidad_total_unidades']} Unid." if it.get("modalidad") == "Por Unidad" else f"{it['cantidad_cajas']} x {it['unidades_por_caja']}", size=12)),
                    ft.DataCell(ft.Text(f"{it['cantidad_total_unidades']} uds", size=12, weight=ft.FontWeight.BOLD, color="#2563EB")),
                    ft.DataCell(ft.Text(f"{simb_it} {it['precio_compra_caja']:.2f}", size=12)),
                    ft.DataCell(ft.Text(f"{simb_it} {it['costo_unitario']:.4f}", size=12, weight=ft.FontWeight.BOLD)),
                    ft.DataCell(ft.Text(f"{simb_it} {it['subtotal']:.2f}", size=12, weight=ft.FontWeight.BOLD, color="#059669")),
                    ft.DataCell(btn_del)
                ])
            )
        self.tabla_borrador.rows = nuevas_filas
        self.actualizar_resumen_totales_compra()

    def _obtener_items_para_operacion(self):
        if self.items_borrador:
            return list(self.items_borrador)
        unico = self._construir_item_actual_formulario()
        return [unico] if unico else []

    # ── PROFORMA / BORRADOR DE COMPRA (TICKET TÉRMICO 80MM, SIN AFECTAR STOCK NI MYSQL) ──
    def _obtener_usuario_sesion_activa(self) -> str:
        """Obtiene el nombre del usuario autenticado con sesión activa."""
        usuario_actual = ""
        if hasattr(self.page, "nombre_usuario") and self.page.nombre_usuario:
            nom_limpio = str(self.page.nombre_usuario).strip()
            if nom_limpio.upper() not in ("", "USUARIO"):
                usuario_actual = nom_limpio.upper()

        if not usuario_actual and hasattr(self.page, "id_usuario") and self.page.id_usuario:
            try:
                with obtener_cursor() as cursor:
                    cursor.execute("SELECT nombre FROM usuarios WHERE id = %s", (self.page.id_usuario,))
                    fila_u = cursor.fetchone()
                    if fila_u and fila_u[0]:
                        usuario_actual = str(fila_u[0]).strip().upper()
                        self.page.nombre_usuario = fila_u[0].strip()
            except Exception:
                pass

        return usuario_actual or "ADMIN"

    def abrir_proforma_compra(self, e):
        """
        Invoca generar_ticket_proforma_compra(...) pasando los ítems actuales, el empaque registrado,
        la moneda elegida (PEN o USD) y el nombre del usuario autenticado, sin sumar stock ni registrar en MySQL.
        """
        items = self._obtener_items_para_operacion()
        if not items:
            return

        monedas_items = {str(it.get("moneda") or self.moneda_item_activa()).upper() for it in items}
        moneda_elegida = next(iter(monedas_items)) if len(monedas_items) == 1 else "PEN"
        usuario_actual = self._obtener_usuario_sesion_activa()
        generar_ticket_proforma_compra(
            self.page,
            items=items,
            moneda=moneda_elegida,
            usuario_actual=usuario_actual
        )

    # ── CORRELATIVO +1 POR PROVEEDOR, CARGA DE PROVEEDORES E HISTORIAL AGRUPADO ──
    def _obtener_siguiente_comprobante_proveedor(self, id_prov) -> str:
        """
        Obtiene el último comprobante del proveedor ordenando por PK descendente (ORDER BY id DESC LIMIT 1).
        Si termina en dígitos, suma +1 preservando prefijo y ceros a la izquierda; si no, retorna ''.
        """
        if not id_prov or not str(id_prov).isdigit():
            return ""
        try:
            with obtener_cursor() as cursor:
                cursor.execute(
                    "SELECT numero_comprobante FROM compras WHERE id_proveedor = %s ORDER BY id DESC LIMIT 1",
                    (int(id_prov),)
                )
                fila = cursor.fetchone()
            if not fila or not fila[0]:
                return ""
            ult = str(fila[0]).strip()
            m = re.match(r"^(.*?)(\d+)$", ult)
            if not m:
                return ""
            prefijo, digitos = m.group(1), m.group(2)
            return f"{prefijo}{str(int(digitos) + 1).zfill(len(digitos))}"
        except Exception:
            return ""

    def al_cambiar_proveedor(self, e=None):
        self.input_num_comp.value = self._obtener_siguiente_comprobante_proveedor(self.dropdown_proveedor.value)
        if self.page:
            self.page.update()

    def iniciar(self):
        if not self._esquema_compras_verificado:
            asegurar_esquema_compras_credito()
            self._esquema_compras_verificado = True
        DataManager.flush_tc_pendiente()
        tc_str = DataManager.formatear_tc(DataManager.tc_actual)
        self.input_tc_compra.value = tc_str
        self.in_np_tc.value = tc_str
        if not self.radio_moneda.value:
            self.radio_moneda.value = "USD"
        self.cargar_catalogos()
        self.cargar_lotes_recientes()
        self.cargar_cuentas_por_pagar(actualizar_pagina=False)
        self.cambiar_moneda_compra(actualizar_pagina=False)
        self.page.update()

    def cargar_catalogos(self):
        try:
            with obtener_cursor() as cursor:
                cursor.execute("SELECT id, ruc, razon_social FROM proveedores ORDER BY razon_social ASC")
                proveedores_db = cursor.fetchall()

            self.dropdown_proveedor.options = [
                ft.dropdown.Option(
                    key=str(pr[0]),
                    text=f"{pr[2]} (RUC: {pr[1]})"
                )
                for pr in proveedores_db
            ]
            if proveedores_db and not self.dropdown_proveedor.value:
                self.dropdown_proveedor.value = str(proveedores_db[0][0])
                self.input_num_comp.value = self._obtener_siguiente_comprobante_proveedor(self.dropdown_proveedor.value)
            elif not proveedores_db:
                self.input_num_comp.value = ""

            DataManager.recargar_almacenes()
            almacenes = DataManager.almacenes
            self.dropdown_almacen_compra.options = [
                ft.dropdown.Option(key=str(a["id"]), text=a["nombre"])
                for a in almacenes
            ]
            if almacenes and not self.dropdown_almacen_compra.value:
                id_def = next((str(a["id"]) for a in almacenes if "principal" in a["nombre"].lower()), str(almacenes[0]["id"]))
                self.dropdown_almacen_compra.value = id_def
        except Exception as ex:
            print(f"Error cargando proveedores: {ex}")

    def _formatear_fecha_compra_dmy(self, val_fecha) -> str:
        if isinstance(val_fecha, datetime.datetime):
            return val_fecha.strftime("%d/%m/%Y")
        if isinstance(val_fecha, datetime.date):
            return val_fecha.strftime("%d/%m/%Y")
        s = str(val_fecha or "").strip()
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                return datetime.datetime.strptime(s[:19] if " " in fmt else s[:10], fmt).strftime("%d/%m/%Y")
            except Exception:
                pass
        return s[:10] if s else "-"

    def cerrar_detalle_compra(self):
        self.page.close(self.dialogo_detalle_compra)

    def abrir_detalle_compra(self, id_compra: int):
        try:
            with obtener_cursor() as cursor:
                cursor.execute("""
                    SELECT c.id,
                           c.fecha_compra,
                           c.tipo_comprobante,
                           c.numero_comprobante,
                           COALESCE(pr.razon_social, 'Proveedor'),
                           COALESCE(NULLIF(c.almacen_destino, ''), 'Almacén Principal'),
                           COALESCE(NULLIF(c.moneda, ''), 'USD'),
                           COALESCE(c.total_compra, 0),
                           COALESCE(c.total_pen, 0),
                           COALESCE(c.total_usd, 0),
                           COALESCE(c.monto_pagado_pen, 0),
                           COALESCE(c.monto_pagado_usd, 0),
                           COALESCE(NULLIF(c.estado_pago, ''), 'PAGADO')
                    FROM compras c
                    LEFT JOIN proveedores pr ON c.id_proveedor = pr.id
                    WHERE c.id = %s
                """, (int(id_compra),))
                cab = cursor.fetchone()
                if not cab:
                    return

                cursor.execute("""
                    SELECT p.nombre,
                           p.presentacion,
                           l.cantidad_cajas,
                           l.unidades_por_caja,
                           l.cantidad_total_unidades,
                           l.precio_compra_caja,
                           l.costo_unitario,
                           COALESCE(NULLIF(TRIM(l.moneda), ''), NULLIF(TRIM(c.moneda), ''), 'PEN') AS moneda_item
                    FROM lotes_ingreso l
                    JOIN compras c ON l.id_compra = c.id
                    JOIN productos p ON l.id_producto = p.id_producto
                    WHERE l.id_compra = %s
                    ORDER BY l.id ASC
                """, (int(id_compra),))
                detalles = cursor.fetchall()

            (
                _, f_comp, t_comp, n_comp, nom_prov, alm_dest, mon_c,
                tot_comp, tot_pen, tot_usd, pag_pen, pag_usd, est_pago
            ) = cab
            mon_up = str(mon_c or "USD").strip().upper()
            tot_pen_f = float(tot_pen or 0.0)
            tot_usd_f = float(tot_usd or 0.0)
            tot_comp_f = float(tot_comp or 0.0)
            if tot_pen_f == 0 and tot_usd_f == 0 and tot_comp_f > 0:
                if mon_up == "USD":
                    tot_usd_f = tot_comp_f
                else:
                    tot_pen_f = tot_comp_f
            saldo_pen_f = max(0.0, tot_pen_f - float(pag_pen or 0.0))
            saldo_usd_f = max(0.0, tot_usd_f - float(pag_usd or 0.0))
            fecha_dmy = self._formatear_fecha_compra_dmy(f_comp)

            partes_tot = []
            if tot_pen_f > 0:
                partes_tot.append(f"S/ {tot_pen_f:.2f}")
            if tot_usd_f > 0:
                partes_tot.append(f"$ {tot_usd_f:.2f}")
            txt_total = " + ".join(partes_tot) if partes_tot else f"S/ {tot_comp_f:.2f}"
            if mon_up == "MIXTO":
                txt_total += f" (Eq. S/ {tot_comp_f:.2f})"

            linea_saldo = ""
            if str(est_pago).upper() != "PAGADO" and (saldo_pen_f > 0.01 or saldo_usd_f > 0.01):
                linea_saldo = f"  |  Saldo Pend.: S/ {saldo_pen_f:.2f} / $ {saldo_usd_f:.2f}"

            self.lbl_resumen_detalle_compra.value = (
                f"Fecha: {fecha_dmy}  |  {t_comp}: {n_comp or '-'}  |  Proveedor: {nom_prov}\n"
                f"Almacén: {alm_dest}  |  Moneda: {mon_up}  |  Estado: {est_pago}  |  Total: {txt_total}{linea_saldo}"
            )

            filas_det = []
            for d in detalles:
                nom_p, pres_p, c_cajas, u_caja, tot_u, p_caja, c_unit, mon_item = d
                c_cajas_i = int(c_cajas or 0)
                u_caja_i = int(u_caja or 1)
                tot_u_i = int(tot_u or 0)
                p_caja_f = float(p_caja or 0.0)
                c_unit_f = float(c_unit or 0.0)
                mon_it_up = "USD" if str(mon_item or "PEN").strip().upper() == "USD" else "PEN"
                simb_it = "$" if mon_it_up == "USD" else "S/"
                sub_f = round(c_cajas_i * p_caja_f, 2) if p_caja_f > 0 else round(tot_u_i * c_unit_f, 2)
                desc_mod = f"{tot_u_i} Unidad(es)" if u_caja_i <= 1 else f"{c_cajas_i} Emp. x {u_caja_i} uds"

                filas_det.append(
                    ft.DataRow(cells=[
                        ft.DataCell(ft.Text(str(nom_p or ""), size=12, weight=ft.FontWeight.W_600)),
                        ft.DataCell(ft.Text(str(pres_p or "-"), size=12, color="#475569")),
                        ft.DataCell(ft.Text(desc_mod, size=12)),
                        ft.DataCell(ft.Text(f"{tot_u_i} uds", size=12, weight=ft.FontWeight.BOLD, color="#2563EB")),
                        ft.DataCell(self._badge_moneda_item(mon_it_up)),
                        ft.DataCell(ft.Text(f"{simb_it} {c_unit_f:.4f}", size=12, weight=ft.FontWeight.BOLD)),
                        ft.DataCell(ft.Text(f"{simb_it} {sub_f:.2f}", size=12, weight=ft.FontWeight.BOLD, color="#059669")),
                    ])
                )
            self.tabla_items_detalle_compra.rows = filas_det
            self.page.open(self.dialogo_detalle_compra)
        except Exception as ex:
            self.mostrar_mensaje(f"❌ Error abriendo detalle de compra: {ex}", ft.colors.RED)

    def cargar_lotes_recientes(self):
        try:
            with obtener_cursor() as cursor:
                cursor.execute("""
                    SELECT c.id,
                           c.fecha_compra,
                           c.tipo_comprobante,
                           c.numero_comprobante,
                           COALESCE(pr.razon_social, 'Proveedor') AS proveedor,
                           COALESCE(NULLIF(c.almacen_destino, ''), 'Almacén Principal') AS almacen,
                           COUNT(l.id) AS cant_items,
                           COALESCE(SUM(l.cantidad_total_unidades), 0) AS total_unidades,
                           COALESCE(NULLIF(c.moneda, ''), 'USD') AS moneda,
                           COALESCE(c.total_compra, 0) AS total_compra,
                           COALESCE(c.total_pen, 0) AS total_pen,
                           COALESCE(c.total_usd, 0) AS total_usd,
                           COALESCE(NULLIF(c.estado_pago, ''), 'PAGADO') AS estado_pago
                    FROM compras c
                    LEFT JOIN proveedores pr ON c.id_proveedor = pr.id
                    LEFT JOIN lotes_ingreso l ON l.id_compra = c.id
                    GROUP BY c.id, c.fecha_compra, c.tipo_comprobante, c.numero_comprobante,
                             pr.razon_social, c.almacen_destino, c.moneda, c.total_compra,
                             c.total_pen, c.total_usd, c.estado_pago
                    ORDER BY c.id DESC
                    LIMIT 30
                """)
                filas = cursor.fetchall()

            nuevas_filas = []
            for f in filas:
                (
                    id_comp, f_comp, t_comp, n_comp, nom_prov, alm_dest,
                    cant_items, tot_unids, mon_comp, tot_comp, tot_pen, tot_usd, est_pago
                ) = f

                mon_up = str(mon_comp or "USD").strip().upper()
                tot_pen_f = float(tot_pen or 0.0)
                tot_usd_f = float(tot_usd or 0.0)
                tot_comp_f = float(tot_comp or 0.0)
                if mon_up == "MIXTO":
                    txt_total = f"S/ {tot_pen_f:.2f} + $ {tot_usd_f:.2f}"
                elif mon_up == "USD":
                    val_usd = tot_usd_f if tot_usd_f > 0 else tot_comp_f
                    txt_total = f"$ {val_usd:.2f}"
                else:
                    val_pen = tot_pen_f if tot_pen_f > 0 else tot_comp_f
                    txt_total = f"S/ {val_pen:.2f}"

                fecha_dmy = self._formatear_fecha_compra_dmy(f_comp)
                btn_detalle = ft.OutlinedButton(
                    content=ft.Row([
                        ft.Icon(ft.icons.VISIBILITY_OUTLINED, size=15, color="#2563EB"),
                        ft.Text("Ver Detalle", size=12, weight=ft.FontWeight.W_600, color="#2563EB")
                    ], spacing=4, tight=True),
                    height=32,
                    style=ft.ButtonStyle(
                        side=ft.BorderSide(1, "#93C5FD"),
                        shape=ft.RoundedRectangleBorder(radius=6),
                        padding=ft.padding.symmetric(horizontal=10, vertical=4)
                    ),
                    on_click=lambda _, ic=int(id_comp): self.abrir_detalle_compra(ic)
                )

                nuevas_filas.append(
                    ft.DataRow(cells=[
                        ft.DataCell(ft.Text(fecha_dmy, size=12, weight=ft.FontWeight.W_600)),
                        ft.DataCell(ft.Text(f"{t_comp}: {n_comp or '-'}", size=12, weight=ft.FontWeight.BOLD)),
                        ft.DataCell(ft.Text(str(nom_prov), size=12)),
                        ft.DataCell(ft.Text(str(alm_dest), size=12)),
                        ft.DataCell(ft.Text(f"{int(cant_items or 0)} ítem(s) ({int(tot_unids or 0)} uds)", size=12, color="#2563EB", weight=ft.FontWeight.W_600)),
                        ft.DataCell(self._badge_moneda_item(mon_up)),
                        ft.DataCell(ft.Text(txt_total, size=12, weight=ft.FontWeight.BOLD, color="#059669")),
                        ft.DataCell(self._badge_estado_cxp(est_pago)),
                        ft.DataCell(btn_detalle)
                    ])
                )
            self.tabla_lotes_recientes.rows = nuevas_filas
        except Exception as ex:
            print(f"Error cargando historial agrupado de compras: {ex}")

    # ── REGISTRO TRANSACCIONAL DE COMPRA, LOTE Y STOCK (POR EMPAQUE O POR UNIDAD, MIXTO S/ + $) ──
    def registrar_compra(self, e):
        if getattr(self.page, "rol_usuario", None) != "admin":
            self.mostrar_mensaje("Acceso denegado: Solo el administrador puede registrar compras.", ft.colors.RED)
            return
        if not self.dropdown_proveedor.value:
            self.mostrar_mensaje("⚠️ Selecciona un proveedor.", ft.colors.RED)
            return

        numero_comprobante = (self.input_num_comp.value or "").strip()
        if not numero_comprobante:
            self.mostrar_mensaje("⚠️ El Número de Comprobante es obligatorio para registrar el ingreso.", ft.colors.RED)
            try:
                self.input_num_comp.focus()
                self.page.update()
            except Exception:
                pass
            return

        items_a_registrar = self._obtener_items_para_operacion()
        if not items_a_registrar:
            return

        id_proveedor = int(self.dropdown_proveedor.value)
        tipo_comprobante = self.dropdown_tipo_comp.value or "Factura"
        estado_pago = (self.dropdown_estado_pago.value or "PAGADO").strip().upper()
        if estado_pago not in ("PAGADO", "CREDITO", "PRESTADO"):
            estado_pago = "PAGADO"
        condicion_inicial = estado_pago

        tc_compra = self._obtener_tc_vigente_compra()
        total_pen = round(
            sum(float(it["subtotal"]) for it in items_a_registrar if str(it.get("moneda", "PEN")).upper() != "USD"),
            2
        )
        total_usd = round(
            sum(float(it["subtotal"]) for it in items_a_registrar if str(it.get("moneda", "PEN")).upper() == "USD"),
            2
        )
        tiene_pen = any(str(it.get("moneda", "PEN")).upper() != "USD" for it in items_a_registrar)
        tiene_usd = any(str(it.get("moneda", "PEN")).upper() == "USD" for it in items_a_registrar)

        if tiene_pen and tiene_usd:
            moneda_compra = "MIXTO"
            total_compra = round(total_pen + (total_usd * tc_compra), 2)
            resumen_tot_msg = f"S/ {total_pen:.2f} + $ {total_usd:.2f}"
        elif tiene_usd:
            moneda_compra = "USD"
            total_compra = total_usd
            resumen_tot_msg = f"$ {total_usd:.2f}"
        else:
            moneda_compra = "PEN"
            total_compra = total_pen
            resumen_tot_msg = f"S/ {total_pen:.2f}"

        if estado_pago == "PAGADO":
            monto_pagado_pen = total_pen
            monto_pagado_usd = total_usd
        else:
            monto_pagado_pen = 0.00
            monto_pagado_usd = 0.00

        total_unidades_global = sum(it["cantidad_total_unidades"] for it in items_a_registrar)
        dt_compra = ahora_local()

        id_almacen_sel = int(self.dropdown_almacen_compra.value) if (self.dropdown_almacen_compra.value and str(self.dropdown_almacen_compra.value).isdigit()) else 1
        nom_almacen_sel = "Almacén Principal"
        id_alm_principal = 1
        for a in DataManager.almacenes:
            if "principal" in a["nombre"].lower():
                id_alm_principal = a["id"]
            if a["id"] == id_almacen_sel:
                nom_almacen_sel = a["nombre"]

        self.btn_registrar_compra.disabled = True
        self.btn_registrar_compra.text = "Registrando..."
        self.page.update()

        try:
            with obtener_cursor(commit=True) as cursor:
                cursor.execute(
                    """INSERT INTO compras
                       (id_proveedor, fecha_compra, tipo_comprobante, numero_comprobante,
                        estado_pago, condicion_inicial, total_compra, total_pen, total_usd,
                        monto_pagado_pen, monto_pagado_usd, moneda, almacen_destino)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (
                        id_proveedor, dt_compra, tipo_comprobante, numero_comprobante,
                        estado_pago, condicion_inicial, total_compra, total_pen, total_usd,
                        monto_pagado_pen, monto_pagado_usd, moneda_compra, nom_almacen_sel
                    )
                )
                id_compra = cursor.lastrowid

                for it in items_a_registrar:
                    mon_it = "USD" if str(it.get("moneda", "PEN")).strip().upper() == "USD" else "PEN"
                    cursor.execute(
                        """INSERT INTO lotes_ingreso
                           (id_compra, id_producto, cantidad_cajas, unidades_por_caja,
                            cantidad_total_unidades, stock_restante, precio_compra_caja, costo_unitario, moneda)
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                        (
                            id_compra,
                            it["id_producto"],
                            it["cantidad_cajas"],
                            it["unidades_por_caja"],
                            it["cantidad_total_unidades"],
                            it["cantidad_total_unidades"],
                            it["precio_compra_caja"],
                            it["costo_unitario"],
                            mon_it
                        )
                    )

                    # Actualizar costos unitarios y de empaque en AMBAS monedas usando el TC del comprobante
                    c_uni_orig = float(it["costo_unitario"] or 0.0)
                    c_caja_orig = float(it["precio_compra_caja"] or 0.0)
                    if mon_it == "USD":
                        c_uni_usd = round(c_uni_orig, 4)
                        c_uni_pen = round(c_uni_orig * tc_compra, 4)
                        c_caja_usd = round(c_caja_orig, 4)
                        c_caja_pen = round(c_caja_orig * tc_compra, 4)
                    else:
                        c_uni_pen = round(c_uni_orig, 4)
                        c_uni_usd = round(c_uni_orig / tc_compra, 4) if tc_compra > 0 else 0.0000
                        c_caja_pen = round(c_caja_orig, 4)
                        c_caja_usd = round(c_caja_orig / tc_compra, 4) if tc_compra > 0 else 0.0000

                    es_item_unidad = (it.get("modalidad") == "Por Unidad" or (int(it["unidades_por_caja"]) == 1 and it.get("empaque") == "Unidad"))
                    if es_item_unidad:
                        cursor.execute(
                            """UPDATE productos
                               SET stock = stock + %s,
                                   costo_uni_pen = %s,
                                   costo_uni_usd = %s
                               WHERE id_producto = %s""",
                            (it["cantidad_total_unidades"], c_uni_pen, c_uni_usd, it["id_producto"])
                        )
                    else:
                        cursor.execute(
                            """UPDATE productos
                               SET stock = stock + %s,
                                   costo_uni_pen = %s,
                                   costo_uni_usd = %s,
                                   costo_caja_pen = %s,
                                   costo_caja_usd = %s
                               WHERE id_producto = %s""",
                            (it["cantidad_total_unidades"], c_uni_pen, c_uni_usd, c_caja_pen, c_caja_usd, it["id_producto"])
                        )

                    cursor.execute(
                        """INSERT INTO historial_ingresos
                           (id_producto, cantidad, destino, comentarios, fecha_ingreso)
                           VALUES (%s, %s, %s, %s, %s)""",
                        (
                            it["id_producto"],
                            it["cantidad_total_unidades"],
                            nom_almacen_sel,
                            f"{tipo_comprobante} {numero_comprobante} ({it.get('modalidad', 'Por Empaque')} - {mon_it})",
                            dt_compra
                        )
                    )

                    if id_almacen_sel != id_alm_principal:
                        cursor.execute(
                            """INSERT INTO traslados
                               (codigo_lote, id_producto, id_almacen_origen, id_almacen_destino, cantidad, estado, observacion, fecha_salida, fecha_recepcion)
                               VALUES (%s, %s, %s, %s, %s, 'RECIBIDO', %s, %s, %s)""",
                            (
                                f"COMP-{id_compra}",
                                it["id_producto"],
                                0,
                                id_almacen_sel,
                                it["cantidad_total_unidades"],
                                f"Ingreso por compra {numero_comprobante} en {nom_almacen_sel}",
                                dt_compra,
                                dt_compra
                            )
                        )

            DataManager.recargar_productos()

            self.items_borrador.clear()
            self.renderizar_tabla_borrador()
            self.limpiar_busqueda_producto()
            self.input_num_comp.value = self._obtener_siguiente_comprobante_proveedor(id_proveedor)
            self.dropdown_estado_pago.value = "PAGADO"
            self.radio_moneda.value = "USD"
            self.dd_moneda_item.value = "USD"
            self.dd_modalidad_ingreso.value = "Por Empaque"
            self.input_cant_cajas.value = "1"
            self.input_precio_caja.value = ""
            self.cambiar_modalidad_ingreso_compra(actualizar_pagina=False)
            self.cambiar_moneda_compra(actualizar_pagina=False)
            self.cargar_lotes_recientes()
            self.cargar_cuentas_por_pagar(actualizar_pagina=False)
            if self.fn_recargar_inventario:
                self.fn_recargar_inventario()

            tag_est = f" [{estado_pago}]" if estado_pago != "PAGADO" else ""
            self.mostrar_mensaje(
                f"✅ Compra registrada{tag_est} ({resumen_tot_msg}): +{total_unidades_global} unidades sumadas en {nom_almacen_sel}.",
                ft.colors.GREEN_700,
                actualizar=False
            )
        except Exception as ex:
            print(f"Error registrando compra: {ex}")
            self.mostrar_mensaje(f"❌ Error transaccional (Rollback aplicado): {ex}", ft.colors.RED, actualizar=False)
        finally:
            self.btn_registrar_compra.disabled = False
            self.btn_registrar_compra.text = "Registrar Compra e Ingresar Stock"
            self.page.update()

    # ── PESTAÑA 2: CUENTAS POR PAGAR (COMPRAS A CRÉDITO / PRESTADOS + ABONOS) ──
    def cargar_cuentas_por_pagar(self, actualizar_pagina: bool = True):
        if not hasattr(self, "tabla_cxp_comprobantes"):
            return
        try:
            filtro_est = (self.dd_filtro_cxp_estado.value or "PENDIENTES").strip().upper()
            with obtener_cursor() as cursor:
                # 1. KPIs globales de cuentas pendientes
                cursor.execute("""
                    SELECT
                        COALESCE(SUM(GREATEST(0,
                            (CASE WHEN COALESCE(c.total_pen, 0) = 0 AND COALESCE(c.total_usd, 0) = 0 AND COALESCE(c.total_compra, 0) > 0 AND UPPER(TRIM(COALESCE(c.moneda, 'USD'))) <> 'USD'
                                  THEN c.total_compra ELSE COALESCE(c.total_pen, 0) END)
                            - COALESCE(c.monto_pagado_pen, 0)
                        )), 0) AS por_pagar_pen,
                        COALESCE(SUM(GREATEST(0,
                            (CASE WHEN COALESCE(c.total_pen, 0) = 0 AND COALESCE(c.total_usd, 0) = 0 AND COALESCE(c.total_compra, 0) > 0 AND UPPER(TRIM(COALESCE(c.moneda, 'USD'))) = 'USD'
                                  THEN c.total_compra ELSE COALESCE(c.total_usd, 0) END)
                            - COALESCE(c.monto_pagado_usd, 0)
                        )), 0) AS por_pagar_usd,
                        COUNT(*) AS cant_pendientes
                    FROM compras c
                    WHERE UPPER(TRIM(COALESCE(c.estado_pago, 'PAGADO'))) NOT IN ('PAGADO', 'BORRADOR')
                """)
                kpi_row = cursor.fetchone() or (0, 0, 0)

                cursor.execute("""
                    SELECT COALESCE(SUM(l.cantidad_total_unidades), 0)
                    FROM lotes_ingreso l
                    JOIN compras c ON l.id_compra = c.id
                    WHERE UPPER(TRIM(COALESCE(c.estado_pago, 'PAGADO'))) NOT IN ('PAGADO', 'BORRADOR')
                """)
                unid_pend_row = cursor.fetchone() or (0,)

                # 2. Comprobantes a Crédito / Prestados
                cursor.execute("""
                    SELECT c.id,
                           COALESCE(pr.razon_social, 'Proveedor') AS proveedor,
                           COALESCE(pr.ruc, '') AS ruc,
                           c.tipo_comprobante,
                           c.numero_comprobante,
                           c.fecha_compra,
                           CASE
                               WHEN UPPER(TRIM(COALESCE(c.condicion_inicial, ''))) IN ('CREDITO', 'PRESTADO')
                                   THEN UPPER(TRIM(c.condicion_inicial))
                               WHEN UPPER(TRIM(COALESCE(c.estado_pago, ''))) IN ('CREDITO', 'PRESTADO')
                                   THEN UPPER(TRIM(c.estado_pago))
                               ELSE 'CREDITO'
                           END AS tipo_cond,
                           CASE
                               WHEN COALESCE(c.total_pen, 0) = 0 AND COALESCE(c.total_usd, 0) = 0 AND COALESCE(c.total_compra, 0) > 0
                                    AND UPPER(TRIM(COALESCE(c.moneda, 'USD'))) <> 'USD'
                               THEN c.total_compra
                               ELSE COALESCE(c.total_pen, 0)
                           END AS tot_pen,
                           CASE
                               WHEN COALESCE(c.total_pen, 0) = 0 AND COALESCE(c.total_usd, 0) = 0 AND COALESCE(c.total_compra, 0) > 0
                                    AND UPPER(TRIM(COALESCE(c.moneda, 'USD'))) = 'USD'
                               THEN c.total_compra
                               ELSE COALESCE(c.total_usd, 0)
                           END AS tot_usd,
                           COALESCE(c.monto_pagado_pen, 0) AS pag_pen,
                           COALESCE(c.monto_pagado_usd, 0) AS pag_usd,
                           UPPER(TRIM(COALESCE(c.estado_pago, 'PAGADO'))) AS est_pago
                    FROM compras c
                    LEFT JOIN proveedores pr ON c.id_proveedor = pr.id
                    WHERE UPPER(TRIM(COALESCE(c.estado_pago, 'PAGADO'))) <> 'BORRADOR'
                      AND (
                          UPPER(TRIM(COALESCE(c.condicion_inicial, ''))) IN ('CREDITO', 'PRESTADO')
                          OR UPPER(TRIM(COALESCE(c.estado_pago, 'PAGADO'))) IN ('CREDITO', 'PRESTADO', 'PARCIAL')
                          OR EXISTS (SELECT 1 FROM pagos_compras pc WHERE pc.compra_id = c.id)
                      )
                    ORDER BY
                        CASE WHEN UPPER(TRIM(COALESCE(c.estado_pago, 'PAGADO'))) = 'PAGADO' THEN 1 ELSE 0 END ASC,
                        c.fecha_compra DESC,
                        c.id DESC
                """)
                filas_comp = cursor.fetchall()

                # 3. Productos adquiridos a Crédito / Prestados pendientes de pago (agrupados por producto)
                where_tipo_prod = ""
                if filtro_est == "CREDITO":
                    where_tipo_prod = " AND (UPPER(TRIM(COALESCE(c.condicion_inicial, ''))) = 'CREDITO' OR (COALESCE(TRIM(c.condicion_inicial), '') = '' AND UPPER(TRIM(COALESCE(c.estado_pago, ''))) <> 'PRESTADO'))"
                elif filtro_est == "PRESTADO":
                    where_tipo_prod = " AND (UPPER(TRIM(COALESCE(c.condicion_inicial, ''))) = 'PRESTADO' OR UPPER(TRIM(COALESCE(c.estado_pago, ''))) = 'PRESTADO')"

                cursor.execute(f"""
                    SELECT p.id_producto,
                           p.nombre,
                           COALESCE(p.presentacion, '') AS presentacion,
                           GROUP_CONCAT(DISTINCT COALESCE(pr.razon_social, 'Proveedor') ORDER BY pr.razon_social SEPARATOR ', ') AS proveedores,
                           GROUP_CONCAT(DISTINCT COALESCE(c.numero_comprobante, '') SEPARATOR ' ') AS comprobantes,
                           COALESCE(SUM(l.cantidad_total_unidades), 0) AS total_unidades_pendientes,
                           COALESCE(SUM(
                               CASE
                                   WHEN UPPER(TRIM(COALESCE(NULLIF(l.moneda, ''), NULLIF(c.moneda, ''), 'PEN'))) <> 'USD'
                                   THEN CASE
                                            WHEN COALESCE(l.precio_compra_caja, 0) > 0 THEN COALESCE(l.cantidad_cajas, 0) * COALESCE(l.precio_compra_caja, 0)
                                            ELSE COALESCE(l.cantidad_total_unidades, 0) * COALESCE(l.costo_unitario, 0)
                                        END
                                   ELSE 0
                               END
                           ), 0) AS monto_ref_pen,
                           COALESCE(SUM(
                               CASE
                                   WHEN UPPER(TRIM(COALESCE(NULLIF(l.moneda, ''), NULLIF(c.moneda, ''), 'PEN'))) = 'USD'
                                   THEN CASE
                                            WHEN COALESCE(l.precio_compra_caja, 0) > 0 THEN COALESCE(l.cantidad_cajas, 0) * COALESCE(l.precio_compra_caja, 0)
                                            ELSE COALESCE(l.cantidad_total_unidades, 0) * COALESCE(l.costo_unitario, 0)
                                        END
                                   ELSE 0
                               END
                           ), 0) AS monto_ref_usd
                    FROM lotes_ingreso l
                    JOIN compras c ON l.id_compra = c.id
                    JOIN productos p ON l.id_producto = p.id_producto
                    LEFT JOIN proveedores pr ON c.id_proveedor = pr.id
                    WHERE UPPER(TRIM(COALESCE(c.estado_pago, 'PAGADO'))) NOT IN ('PAGADO', 'BORRADOR')
                    {where_tipo_prod}
                    GROUP BY p.id_producto, p.nombre, p.presentacion
                    ORDER BY total_unidades_pendientes DESC, p.nombre ASC
                """)
                filas_prod = cursor.fetchall()

            # Actualizar KPIs
            self.lbl_kpi_cxp_pen.value = f"S/ {float(kpi_row[0] or 0.0):.2f}"
            self.lbl_kpi_cxp_usd.value = f"$ {float(kpi_row[1] or 0.0):.2f}"
            self.lbl_kpi_cxp_comp.value = str(int(kpi_row[2] or 0))
            self.lbl_kpi_cxp_unid.value = f"{int(unid_pend_row[0] or 0)} uds"

            # Filtrar por estado seleccionado en caché de comprobantes
            cache_comp = []
            for r in filas_comp:
                (id_c, prov, ruc, t_comp, n_comp, f_comp, tipo_c, tot_p, tot_u, pag_p, pag_u, est_p) = r
                tot_pf = float(tot_p or 0.0)
                tot_uf = float(tot_u or 0.0)
                pag_pf = float(pag_p or 0.0)
                pag_uf = float(pag_u or 0.0)
                sal_pf = max(0.0, round(tot_pf - pag_pf, 2))
                sal_uf = max(0.0, round(tot_uf - pag_uf, 2))
                if est_p == "PAGADO":
                    sal_pf = 0.0
                    sal_uf = 0.0

                if filtro_est == "PENDIENTES" and est_p == "PAGADO":
                    continue
                if filtro_est == "CREDITO" and not (tipo_c == "CREDITO" and est_p != "PAGADO"):
                    continue
                if filtro_est == "PRESTADO" and not (tipo_c == "PRESTADO" and est_p != "PAGADO"):
                    continue
                if filtro_est == "PAGADOS" and est_p != "PAGADO":
                    continue

                cache_comp.append({
                    "id": int(id_c),
                    "proveedor": str(prov or "Proveedor"),
                    "ruc": str(ruc or ""),
                    "comprobante": f"{t_comp or 'Comp.'}: {n_comp or '-'}",
                    "num_comp": str(n_comp or ""),
                    "fecha": self._formatear_fecha_compra_dmy(f_comp),
                    "tipo": str(tipo_c or "CREDITO"),
                    "total_pen": tot_pf,
                    "total_usd": tot_uf,
                    "pagado_pen": pag_pf,
                    "pagado_usd": pag_uf,
                    "saldo_pen": sal_pf,
                    "saldo_usd": sal_uf,
                    "estado": str(est_p or "CREDITO"),
                })

            self._cache_cxp_comprobantes = cache_comp
            self._cache_cxp_productos = [
                {
                    "id_producto": int(p[0]),
                    "producto": f"{p[1]} ({p[2]})" if p[2] else str(p[1]),
                    "proveedores": str(p[3] or "-"),
                    "comprobantes": str(p[4] or ""),
                    "unidades": int(p[5] or 0),
                    "monto_pen": float(p[6] or 0.0),
                    "monto_usd": float(p[7] or 0.0),
                }
                for p in filas_prod
            ]

            self._renderizar_tablas_cxp(actualizar_pagina=actualizar_pagina)
        except Exception as ex:
            print(f"Error cargando cuentas por pagar: {ex}")

    def _renderizar_tablas_cxp(self, actualizar_pagina: bool = True):
        if not hasattr(self, "tabla_cxp_comprobantes"):
            return
        q = (self.in_filtro_cxp_buscar.value or "").strip().lower()

        filas_comp_ui = []
        for item in self._cache_cxp_comprobantes:
            if q:
                blob = f"{item['proveedor']} {item['ruc']} {item['comprobante']} {item['num_comp']}".lower()
                if q not in blob:
                    continue

            tiene_saldo = (item["saldo_pen"] > 0.01 or item["saldo_usd"] > 0.01) and item["estado"] != "PAGADO"
            acciones = [
                ft.IconButton(
                    icon=ft.icons.VISIBILITY_OUTLINED,
                    icon_size=18,
                    icon_color="#2563EB",
                    tooltip="Ver Productos",
                    on_click=lambda _, ic=item["id"]: self.abrir_detalle_compra(ic)
                )
            ]
            if tiene_saldo:
                acciones.append(
                    ft.IconButton(
                        icon=ft.icons.PAYMENTS_ROUNDED,
                        icon_size=18,
                        icon_color="#059669",
                        tooltip="Abonar / Pagar",
                        on_click=lambda _, ic=item["id"]: self.abrir_modal_abonar_compra(ic)
                    )
                )

            filas_comp_ui.append(
                ft.DataRow(cells=[
                    ft.DataCell(ft.Text(item["proveedor"], size=12, weight=ft.FontWeight.W_600)),
                    ft.DataCell(ft.Text(item["comprobante"], size=12, weight=ft.FontWeight.BOLD)),
                    ft.DataCell(ft.Text(item["fecha"], size=12)),
                    ft.DataCell(self._badge_tipo_credito(item["tipo"])),
                    ft.DataCell(ft.Text(f"S/ {item['total_pen']:.2f}", size=12)),
                    ft.DataCell(ft.Text(f"$ {item['total_usd']:.2f}", size=12)),
                    ft.DataCell(ft.Text(
                        f"S/ {item['saldo_pen']:.2f}",
                        size=12,
                        weight=ft.FontWeight.BOLD,
                        color="#B91C1C" if item["saldo_pen"] > 0.01 else "#64748B"
                    )),
                    ft.DataCell(ft.Text(
                        f"$ {item['saldo_usd']:.2f}",
                        size=12,
                        weight=ft.FontWeight.BOLD,
                        color="#B91C1C" if item["saldo_usd"] > 0.01 else "#64748B"
                    )),
                    ft.DataCell(self._badge_estado_cxp(item["estado"])),
                    ft.DataCell(ft.Row(acciones, spacing=2, tight=True)),
                ])
            )

        self.tabla_cxp_comprobantes.rows = filas_comp_ui
        self.lbl_vacio_cxp_comp.visible = (len(filas_comp_ui) == 0)

        filas_prod_ui = []
        for pr in self._cache_cxp_productos:
            if q:
                blob_p = f"{pr['producto']} {pr['proveedores']} {pr['comprobantes']}".lower()
                if q not in blob_p:
                    continue
            filas_prod_ui.append(
                ft.DataRow(cells=[
                    ft.DataCell(ft.Text(pr["producto"], size=12, weight=ft.FontWeight.W_600)),
                    ft.DataCell(ft.Text(pr["proveedores"], size=12, color="#475569")),
                    ft.DataCell(ui_theme.status_pill(f"{pr['unidades']} uds", bg="#EFF6FF", fg="#1D4ED8", border_color="#93C5FD", size=11)),
                    ft.DataCell(ft.Text(f"S/ {pr['monto_pen']:.2f}", size=12, weight=ft.FontWeight.BOLD, color="#1D4ED8" if pr["monto_pen"] > 0 else "#64748B")),
                    ft.DataCell(ft.Text(f"$ {pr['monto_usd']:.2f}", size=12, weight=ft.FontWeight.BOLD, color="#047857" if pr["monto_usd"] > 0 else "#64748B")),
                ])
            )

        self.tabla_cxp_productos.rows = filas_prod_ui
        self.lbl_vacio_cxp_prod.visible = (len(filas_prod_ui) == 0)

        if actualizar_pagina and self.page:
            self.page.update()

    def abrir_modal_abonar_compra(self, id_compra: int):
        """Abre modal para registrar abonos/pagos parciales o totales a una compra a crédito o prestada."""
        try:
            with obtener_cursor() as cursor:
                cursor.execute("""
                    SELECT c.id,
                           COALESCE(pr.razon_social, 'Proveedor'),
                           c.tipo_comprobante,
                           c.numero_comprobante,
                           c.fecha_compra,
                           CASE
                               WHEN UPPER(TRIM(COALESCE(c.condicion_inicial, ''))) IN ('CREDITO', 'PRESTADO')
                                   THEN UPPER(TRIM(c.condicion_inicial))
                               WHEN UPPER(TRIM(COALESCE(c.estado_pago, ''))) IN ('CREDITO', 'PRESTADO')
                                   THEN UPPER(TRIM(c.estado_pago))
                               ELSE 'CREDITO'
                           END AS tipo_cond,
                           CASE
                               WHEN COALESCE(c.total_pen, 0) = 0 AND COALESCE(c.total_usd, 0) = 0 AND COALESCE(c.total_compra, 0) > 0
                                    AND UPPER(TRIM(COALESCE(c.moneda, 'USD'))) <> 'USD'
                               THEN c.total_compra
                               ELSE COALESCE(c.total_pen, 0)
                           END AS tot_pen,
                           CASE
                               WHEN COALESCE(c.total_pen, 0) = 0 AND COALESCE(c.total_usd, 0) = 0 AND COALESCE(c.total_compra, 0) > 0
                                    AND UPPER(TRIM(COALESCE(c.moneda, 'USD'))) = 'USD'
                               THEN c.total_compra
                               ELSE COALESCE(c.total_usd, 0)
                           END AS tot_usd,
                           COALESCE(c.monto_pagado_pen, 0),
                           COALESCE(c.monto_pagado_usd, 0),
                           UPPER(TRIM(COALESCE(c.estado_pago, 'CREDITO')))
                    FROM compras c
                    LEFT JOIN proveedores pr ON c.id_proveedor = pr.id
                    WHERE c.id = %s
                """, (int(id_compra),))
                cab = cursor.fetchone()
                if not cab:
                    self.mostrar_mensaje("⚠️ Compra no encontrada.", ft.colors.RED)
                    return

                cursor.execute("""
                    SELECT fecha, moneda, monto, COALESCE(metodo_pago, '-'), COALESCE(nota, ''), COALESCE(usuario, '-')
                    FROM pagos_compras
                    WHERE compra_id = %s
                    ORDER BY fecha DESC, id DESC
                """, (int(id_compra),))
                abonos_previos = cursor.fetchall()
        except Exception as ex:
            self.mostrar_mensaje(f"❌ Error consultando saldo de compra: {ex}", ft.colors.RED)
            return

        _, nom_prov, t_comp, n_comp, f_comp, tipo_cond, tot_pen, tot_usd, pag_pen, pag_usd, est_actual = cab
        tot_pen_f = float(tot_pen or 0.0)
        tot_usd_f = float(tot_usd or 0.0)
        pag_pen_f = float(pag_pen or 0.0)
        pag_usd_f = float(pag_usd or 0.0)
        saldo_pen = max(0.0, round(tot_pen_f - pag_pen_f, 2))
        saldo_usd = max(0.0, round(tot_usd_f - pag_usd_f, 2))

        if saldo_pen <= 0.01 and saldo_usd <= 0.01:
            self.mostrar_mensaje("ℹ️ Esta compra ya no tiene saldo pendiente.", ft.colors.BLUE_700)
            return

        mon_default = "PEN" if saldo_pen > 0.01 else "USD"
        dd_moneda_pago = ft.Dropdown(
            label="Moneda del Abono",
            options=[
                ft.dropdown.Option(key="PEN", text="Soles (S/)"),
                ft.dropdown.Option(key="USD", text="Dólares ($)"),
            ],
            value=mon_default,
            col={"xs": 12, "sm": 6, "md": 6},
            **self.estilo_input
        )
        in_monto_abono = ft.TextField(
            label="Monto a Abonar (S/)" if mon_default == "PEN" else "Monto a Abonar ($)",
            hint_text="0.00",
            keyboard_type=ft.KeyboardType.NUMBER,
            text_align=ft.TextAlign.RIGHT,
            col={"xs": 12, "sm": 6, "md": 6},
            **self.estilo_input
        )
        dd_metodo_abono = ft.Dropdown(
            label="Método de Pago",
            options=[
                ft.dropdown.Option("Efectivo"),
                ft.dropdown.Option("Transferencia"),
                ft.dropdown.Option("Yape"),
                ft.dropdown.Option("Otro"),
            ],
            value="Efectivo",
            col={"xs": 12, "sm": 5, "md": 5},
            **self.estilo_input
        )
        in_nota_abono = ft.TextField(
            label="Nota / Referencia (Opcional)",
            hint_text="Ej: N° operación, adelanto...",
            col={"xs": 12, "sm": 7, "md": 7},
            **self.estilo_input
        )
        lbl_err_abono = ft.Text("", size=12, color=ft.colors.RED_700, weight=ft.FontWeight.W_600, visible=False)

        def _al_cambiar_moneda_abono(ev=None):
            es_u = (dd_moneda_pago.value == "USD")
            in_monto_abono.label = "Monto a Abonar ($)" if es_u else "Monto a Abonar (S/)"
            lbl_err_abono.visible = False
            self.page.update()

        def _pagar_saldo_total(ev=None):
            es_u = (dd_moneda_pago.value == "USD")
            sal = saldo_usd if es_u else saldo_pen
            in_monto_abono.value = f"{sal:.2f}"
            lbl_err_abono.visible = False
            self.page.update()

        dd_moneda_pago.on_change = _al_cambiar_moneda_abono

        btn_saldo_total = ui_theme.outline_btn(
            "Pagar Saldo Total",
            icon=ft.icons.DONE_ALL_ROUNDED,
            color="#047857",
            border_color="#86EFAC",
            bgcolor="#F0FDF4",
            height=36,
            on_click=_pagar_saldo_total
        )

        # Mini-historial de abonos previos
        if abonos_previos:
            filas_hist = []
            for ab in abonos_previos:
                f_ab, m_ab, mto_ab, met_ab, nota_ab, usr_ab = ab
                m_up = str(m_ab or "PEN").upper()
                simb_ab = "$" if m_up == "USD" else "S/"
                if isinstance(f_ab, datetime.datetime):
                    f_str = f_ab.strftime("%d/%m/%Y %H:%M")
                else:
                    f_str = str(f_ab or "-")[:16]
                filas_hist.append(
                    ft.DataRow(cells=[
                        ft.DataCell(ft.Text(f_str, size=11)),
                        ft.DataCell(self._badge_moneda_item(m_up)),
                        ft.DataCell(ft.Text(f"{simb_ab} {float(mto_ab or 0):.2f}", size=11, weight=ft.FontWeight.BOLD, color="#047857")),
                        ft.DataCell(ft.Text(str(met_ab), size=11)),
                        ft.DataCell(ft.Text(str(nota_ab or "-"), size=11, color="#475569")),
                        ft.DataCell(ft.Text(str(usr_ab), size=11, color="#64748B")),
                    ])
                )
            dt_hist_abonos = ui_theme.style_table(
                ft.DataTable(
                    column_spacing=12,
                    columns=[
                        ft.DataColumn(ft.Text("Fecha")),
                        ft.DataColumn(ft.Text("Mon.")),
                        ft.DataColumn(ft.Text("Monto")),
                        ft.DataColumn(ft.Text("Método")),
                        ft.DataColumn(ft.Text("Nota")),
                        ft.DataColumn(ft.Text("Usuario")),
                    ],
                    rows=filas_hist
                ),
                min_row_height=34,
                max_row_height=42
            )
            bloque_historial = ui_theme.table_scroll_container(dt_hist_abonos, height=150)
        else:
            bloque_historial = ft.Container(
                padding=10,
                bgcolor="#F8FAFC",
                border=ft.border.all(1, "#E2E8F0"),
                border_radius=8,
                content=ft.Text("Sin abonos previos registrados para esta compra.", size=12, color="#64748B", italic=True)
            )

        btn_guardar_abono = ui_theme.success_btn(
            "Registrar Abono",
            icon=ft.icons.PAYMENTS_ROUNDED,
            bgcolor="#059669",
            height=40
        )

        dlg_abono = ft.AlertDialog(
            title=ft.Row([
                ft.Icon(ft.icons.PAYMENTS_ROUNDED, color="#059669", size=24),
                ft.Text("Abonar / Pagar Compra", weight=ft.FontWeight.BOLD, size=17)
            ], spacing=8),
            content=ft.Container(
                width=640,
                content=ft.Column([
                    ft.Container(
                        padding=12,
                        bgcolor="#F8FAFC",
                        border=ft.border.all(1, "#CBD5E1"),
                        border_radius=10,
                        content=ft.Column([
                            ft.Row([
                                ft.Text(f"{nom_prov}  •  {t_comp}: {n_comp or '-'}", size=13, weight=ft.FontWeight.BOLD, color="#0F172A"),
                                self._badge_tipo_credito(tipo_cond)
                            ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN, wrap=True),
                            ft.Text(f"Fecha compra: {self._formatear_fecha_compra_dmy(f_comp)}  |  Estado actual: {est_actual}", size=11, color="#475569"),
                            ft.ResponsiveRow([
                                ft.Container(
                                    padding=ft.padding.symmetric(horizontal=10, vertical=8),
                                    bgcolor="#FEF2F2" if saldo_pen > 0.01 else "#F1F5F9",
                                    border=ft.border.all(1, "#FCA5A5" if saldo_pen > 0.01 else "#CBD5E1"),
                                    border_radius=8,
                                    col={"xs": 12, "sm": 6},
                                    content=ft.Column([
                                        ft.Text("Saldo Restante Soles", size=11, color="#475569"),
                                        ft.Text(f"S/ {saldo_pen:.2f}", size=16, weight=ft.FontWeight.W_800, color="#B91C1C" if saldo_pen > 0.01 else "#64748B")
                                    ], spacing=2, tight=True)
                                ),
                                ft.Container(
                                    padding=ft.padding.symmetric(horizontal=10, vertical=8),
                                    bgcolor="#F0FDF4" if saldo_usd > 0.01 else "#F1F5F9",
                                    border=ft.border.all(1, "#86EFAC" if saldo_usd > 0.01 else "#CBD5E1"),
                                    border_radius=8,
                                    col={"xs": 12, "sm": 6},
                                    content=ft.Column([
                                        ft.Text("Saldo Restante Dólares", size=11, color="#475569"),
                                        ft.Text(f"$ {saldo_usd:.2f}", size=16, weight=ft.FontWeight.W_800, color="#047857" if saldo_usd > 0.01 else "#64748B")
                                    ], spacing=2, tight=True)
                                ),
                            ], spacing=8, run_spacing=8),
                        ], spacing=6, tight=True)
                    ),
                    ft.ResponsiveRow([dd_moneda_pago, in_monto_abono], spacing=10, run_spacing=10),
                    ft.Row([btn_saldo_total], alignment=ft.MainAxisAlignment.END),
                    ft.ResponsiveRow([dd_metodo_abono, in_nota_abono], spacing=10, run_spacing=10),
                    lbl_err_abono,
                    ft.Divider(color="#E2E8F0", height=8),
                    ft.Text("Historial de Abonos Previos:", size=12, weight=ft.FontWeight.BOLD, color="#334155"),
                    bloque_historial,
                ], spacing=10, tight=True, scroll=ft.ScrollMode.AUTO)
            ),
            actions=[
                ft.TextButton("Cancelar", on_click=lambda _: self.page.close(dlg_abono)),
                btn_guardar_abono
            ]
        )

        def _confirmar_abono(ev=None):
            mon_sel = "USD" if dd_moneda_pago.value == "USD" else "PEN"
            simb_sel = "$" if mon_sel == "USD" else "S/"
            monto_val = round(self._parse_float_seguro(in_monto_abono.value), 2)
            if monto_val <= 0:
                lbl_err_abono.value = "⚠️ Ingresa un monto válido mayor a 0."
                lbl_err_abono.visible = True
                self.page.update()
                return

            metodo_sel = (dd_metodo_abono.value or "Efectivo").strip()[:40]
            nota_sel = (in_nota_abono.value or "").strip()[:255] or None
            usuario_sel = self._obtener_usuario_sesion_activa()[:80]
            dt_pago = ahora_local()

            btn_guardar_abono.disabled = True
            self.page.update()

            try:
                with obtener_cursor(commit=True) as cursor:
                    cursor.execute("""
                        SELECT
                            CASE
                                WHEN COALESCE(total_pen, 0) = 0 AND COALESCE(total_usd, 0) = 0 AND COALESCE(total_compra, 0) > 0
                                     AND UPPER(TRIM(COALESCE(moneda, 'USD'))) <> 'USD'
                                THEN total_compra ELSE COALESCE(total_pen, 0)
                            END,
                            CASE
                                WHEN COALESCE(total_pen, 0) = 0 AND COALESCE(total_usd, 0) = 0 AND COALESCE(total_compra, 0) > 0
                                     AND UPPER(TRIM(COALESCE(moneda, 'USD'))) = 'USD'
                                THEN total_compra ELSE COALESCE(total_usd, 0)
                            END,
                            COALESCE(monto_pagado_pen, 0),
                            COALESCE(monto_pagado_usd, 0)
                        FROM compras
                        WHERE id = %s
                        FOR UPDATE
                    """, (int(id_compra),))
                    row_lock = cursor.fetchone()
                    if not row_lock:
                        raise ValueError("Compra no encontrada en base de datos.")

                    t_pen_db = float(row_lock[0] or 0.0)
                    t_usd_db = float(row_lock[1] or 0.0)
                    p_pen_db = float(row_lock[2] or 0.0)
                    p_usd_db = float(row_lock[3] or 0.0)

                    s_pen_db = max(0.0, round(t_pen_db - p_pen_db, 2))
                    s_usd_db = max(0.0, round(t_usd_db - p_usd_db, 2))
                    saldo_mon_db = s_usd_db if mon_sel == "USD" else s_pen_db

                    if saldo_mon_db <= 0.01:
                        lbl_err_abono.value = f"⚠️ No hay saldo pendiente en {'Dólares ($)' if mon_sel == 'USD' else 'Soles (S/)'}."
                        lbl_err_abono.visible = True
                        btn_guardar_abono.disabled = False
                        self.page.update()
                        return

                    if monto_val > saldo_mon_db + 0.01:
                        lbl_err_abono.value = f"⚠️ El abono excede el saldo pendiente ({simb_sel} {saldo_mon_db:.2f})."
                        lbl_err_abono.visible = True
                        btn_guardar_abono.disabled = False
                        self.page.update()
                        return

                    monto_aplicar = min(monto_val, saldo_mon_db)
                    cursor.execute("""
                        INSERT INTO pagos_compras (compra_id, fecha, moneda, monto, metodo_pago, nota, usuario)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """, (int(id_compra), dt_pago, mon_sel, monto_aplicar, metodo_sel, nota_sel, usuario_sel))

                    nuevo_pag_pen = round(p_pen_db + (monto_aplicar if mon_sel == "PEN" else 0.0), 2)
                    nuevo_pag_usd = round(p_usd_db + (monto_aplicar if mon_sel == "USD" else 0.0), 2)
                    rem_pen = max(0.0, round(t_pen_db - nuevo_pag_pen, 2))
                    rem_usd = max(0.0, round(t_usd_db - nuevo_pag_usd, 2))

                    if rem_pen <= 0.01 and rem_usd <= 0.01:
                        nuevo_estado = "PAGADO"
                        nuevo_pag_pen = round(t_pen_db, 2)
                        nuevo_pag_usd = round(t_usd_db, 2)
                    else:
                        nuevo_estado = "PARCIAL"

                    cursor.execute("""
                        UPDATE compras
                        SET total_pen = %s,
                            total_usd = %s,
                            monto_pagado_pen = %s,
                            monto_pagado_usd = %s,
                            estado_pago = %s
                        WHERE id = %s
                    """, (t_pen_db, t_usd_db, nuevo_pag_pen, nuevo_pag_usd, nuevo_estado, int(id_compra)))

                self.page.close(dlg_abono)
                self.cargar_cuentas_por_pagar(actualizar_pagina=False)
                self.cargar_lotes_recientes()
                self.mostrar_mensaje(
                    f"✅ Abono registrado ({simb_sel} {monto_aplicar:.2f} - {metodo_sel}). Estado: {nuevo_estado}.",
                    ft.colors.GREEN_700
                )
            except Exception as ex_ab:
                lbl_err_abono.value = f"❌ Error registrando abono: {ex_ab}"
                lbl_err_abono.visible = True
                btn_guardar_abono.disabled = False
                self.page.update()

        btn_guardar_abono.on_click = _confirmar_abono
        self.page.open(dlg_abono)

    # ── AUXILIAR: CREACIÓN RÁPIDA DE PROVEEDOR ──
    def abrir_modal_proveedor(self, e):
        self.in_prov_ruc.value = ""
        self.in_prov_razon.value = ""
        self.dialogo_proveedor.open = True
        self.page.update()

    def cerrar_modal_proveedor(self, e=None):
        self.dialogo_proveedor.open = False
        self.page.update()

    def guardar_nuevo_proveedor(self, e):
        ruc = self.in_prov_ruc.value.strip() if self.in_prov_ruc.value else ""
        razon = self.in_prov_razon.value.strip() if self.in_prov_razon.value else ""
        if not ruc or not razon:
            self.mostrar_mensaje("⚠️ Ingresa RUC y Razón Social del proveedor.", ft.colors.RED)
            return
        try:
            with obtener_cursor(commit=True) as cursor:
                cursor.execute(
                    "INSERT INTO proveedores (ruc, razon_social) VALUES (%s, %s)",
                    (ruc, razon)
                )
                nuevo_id = cursor.lastrowid
            self.dialogo_proveedor.open = False
            self.cargar_catalogos()
            self.dropdown_proveedor.value = str(nuevo_id)
            self.input_num_comp.value = ""
            self.mostrar_mensaje(f"✅ Proveedor '{razon}' registrado.", ft.colors.GREEN, actualizar=False)
            self.page.update()
        except Exception as ex:
            self.mostrar_mensaje(f"❌ Error al registrar proveedor: {ex}", ft.colors.RED)
