import flet as ft
import hmac
import pandas as pd
import logging
import os
import secrets
from datetime import datetime, timedelta
from database import (
    obtener_cursor,
    hash_password,
    verify_password,
    obtener_control_suscripcion,
    actualizar_control_suscripcion,
    registrar_pago_cuota_suscripcion,
)
from time_service import ahora_local
from ui_theme import (
    CANVAS_BG,
    CARD_BG,
    CARD_BORDER,
    DANGER,
    PRIMARY,
    TABLE_HEADER_BG,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    card_container,
    outline_btn,
    primary_btn,
    section_header,
    status_pill,
    style_input,
    style_table,
    style_tabs,
    table_scroll_container,
)
from .pos_view import DataManager

logger = logging.getLogger("likio.config")

class ConfigView(ft.Container):
    def __init__(self, page: ft.Page, fn_actualizar_nombre_negocio=None, fn_preview_aviso=None):
        super().__init__()
        self.page = page
        self.fn_actualizar_nombre_negocio = fn_actualizar_nombre_negocio
        self.fn_preview_aviso = fn_preview_aviso
        self.visible = False
        
        self.padding = 20
        self.bgcolor = CANVAS_BG
        self.border_radius = 0
        self.border = None
        self.shadow = None
        
        self.construir_interfaz()

    def tiene_permiso(self):    
        if getattr(self.page, 'rol_usuario', None) != "admin": 
            self.page.open(ft.SnackBar(ft.Text("Acceso denegado: Solo el administrador puede modificar.", color=ft.colors.WHITE), bgcolor=ft.colors.RED))
            return False
        return True

    def cargar_datos_negocio(self):
        DataManager.flush_tc_pendiente()
        try:
            with obtener_cursor() as cursor:
                try:
                    cursor.execute("SELECT nombre_negocio, ruc, direccion, telefono, mensaje_ticket, COALESCE(referencia, ''), tipo_cambio FROM configuracion ORDER BY id ASC LIMIT 1")
                    datos = cursor.fetchone()
                except Exception:
                    cursor.execute("SELECT nombre_negocio, ruc, direccion, telefono, mensaje_ticket, COALESCE(referencia, '') FROM configuracion ORDER BY id ASC LIMIT 1")
                    datos = cursor.fetchone()
                if datos:
                    self.input_conf_nombre.value = datos[0] or ""
                    self.input_conf_ruc.value = datos[1] or ""
                    self.input_conf_dir.value = datos[2] or ""
                    self.input_conf_tel.value = datos[3] or ""
                    self.input_conf_msg.value = datos[4] or ""
                    self.input_conf_ref.value = datos[5] or ""
                    if len(datos) > 6 and datos[6] is not None:
                        tc_v = DataManager.parsear_tc_valido(datos[6])
                        if tc_v is not None:
                            DataManager.tc_actual = tc_v
                self.input_conf_tc.value = DataManager.formatear_tc(DataManager.tc_actual)
            self.page.update()
        except Exception as ex: print(ex)

    def al_cambiar_tc_config_memoria(self, e=None):
        if getattr(self.page, 'rol_usuario', None) != "admin":
            return
        DataManager.programar_guardado_tc(self.input_conf_tc.value)

    def persistir_tc_config_rapido(self, e=None):
        if getattr(self.page, 'rol_usuario', None) != "admin":
            return
        guardado = DataManager.guardar_tipo_cambio(self.input_conf_tc.value)
        tc_final = guardado if guardado is not None else float(DataManager.tc_actual)
        self.input_conf_tc.value = DataManager.formatear_tc(tc_final)
        self.page.update()

    def guardar_datos_negocio(self, e):
        if not self.tiene_permiso():
            return
        tc_val = DataManager.guardar_tipo_cambio(self.input_conf_tc.value)
        if tc_val is None:
            self.page.open(ft.SnackBar(ft.Text("⚠️ Ingresa un Tipo de Cambio numérico válido mayor a 0.5.", color=ft.colors.WHITE), bgcolor=ft.colors.RED))
            try:
                self.input_conf_tc.focus()
                self.page.update()
            except Exception:
                pass
            return
        try:
            with obtener_cursor(commit=True) as cursor:
                cursor.execute("SELECT id FROM configuracion ORDER BY id ASC LIMIT 1")
                fila_conf = cursor.fetchone()
                if fila_conf and fila_conf[0] is not None:
                    cursor.execute("""
                        UPDATE configuracion 
                        SET nombre_negocio=%s, ruc=%s, direccion=%s, referencia=%s, telefono=%s, mensaje_ticket=%s, tipo_cambio=%s
                        WHERE id=%s
                    """, (
                        self.input_conf_nombre.value,
                        self.input_conf_ruc.value,
                        self.input_conf_dir.value,
                        self.input_conf_ref.value,
                        self.input_conf_tel.value,
                        self.input_conf_msg.value,
                        tc_val,
                        fila_conf[0]
                    ))
                else:
                    cursor.execute("""
                        INSERT INTO configuracion
                        (id, nombre_negocio, ruc, direccion, referencia, telefono, mensaje_ticket, tipo_cambio)
                        VALUES (1, %s, %s, %s, %s, %s, %s, %s)
                    """, (
                        self.input_conf_nombre.value or "",
                        self.input_conf_ruc.value or "",
                        self.input_conf_dir.value or "",
                        self.input_conf_ref.value or "",
                        self.input_conf_tel.value or "",
                        self.input_conf_msg.value or "",
                        tc_val
                    ))
            DataManager.recargar_configuracion()
            self.input_conf_tc.value = DataManager.formatear_tc(DataManager.tc_actual)
            self.page.title = f"{DataManager.nombre_negocio} - Sistema de Gestión"
            if self.fn_actualizar_nombre_negocio:
                self.fn_actualizar_nombre_negocio(DataManager.nombre_negocio)
            self.page.open(ft.SnackBar(ft.Text("✅ Datos actualizados", color=ft.colors.WHITE), bgcolor=ft.colors.GREEN))
            self.page.update()
        except Exception as ex:
            self.page.open(ft.SnackBar(ft.Text(f"❌ Error al guardar: {ex}", color=ft.colors.WHITE), bgcolor=ft.colors.RED))

    def cargar_usuarios(self):
        self.tabla_usuarios.rows.clear()
        try:
            with obtener_cursor() as cursor:
                cursor.execute("SELECT id, nombre, email, rol FROM usuarios")
                for fila in cursor.fetchall():
                    id_u, nom, email, rol = fila
                    btn_borrar = ft.IconButton(
                        ft.icons.DELETE_OUTLINE,
                        icon_color=DANGER,
                        icon_size=18,
                        tooltip="Eliminar usuario",
                        on_click=lambda e, i=id_u: self.borrar_usuario(i),
                    )
                    if rol == "admin": btn_borrar.disabled = True
                    rol_pill = (
                        status_pill(rol.upper(), bg="#EFF6FF", fg=PRIMARY, border_color="#BFDBFE")
                        if rol == "admin"
                        else status_pill(rol.upper(), bg="#F1F5F9", fg=TEXT_SECONDARY, border_color=CARD_BORDER)
                    )
                    self.tabla_usuarios.rows.append(ft.DataRow(cells=[
                        ft.DataCell(ft.Text(nom, weight=ft.FontWeight.W_600, color=TEXT_PRIMARY, size=12)),
                        ft.DataCell(ft.Text(email, color=TEXT_SECONDARY, size=12)),
                        ft.DataCell(rol_pill),
                        ft.DataCell(btn_borrar),
                    ]))
            self.page.update()
        except Exception as ex: print(ex)

    def guardar_usuario(self, e):
        if not self.tiene_permiso():
            return
        if not self.input_usr_nom.value or not self.input_usr_email.value or not self.input_usr_pass.value:
            self.page.open(ft.SnackBar(ft.Text("Campos obligatorios", color=ft.colors.WHITE), bgcolor=ft.colors.RED)); return
        try:
            hash_pass = hash_password(self.input_usr_pass.value)
            with obtener_cursor(commit=True) as cursor:
                cursor.execute("INSERT INTO usuarios (nombre, email, password_hash, rol) VALUES (%s, %s, %s, %s)", 
                               (self.input_usr_nom.value.strip(), self.input_usr_email.value.strip(), hash_pass, self.drop_usr_rol.value))
            self.page.open(ft.SnackBar(ft.Text("✅ Usuario registrado", color=ft.colors.WHITE), bgcolor=ft.colors.GREEN))
            self.input_usr_nom.value = ""; self.input_usr_email.value = ""; self.input_usr_pass.value = ""
            self.cargar_usuarios()
        except Exception as ex:
            self.page.open(ft.SnackBar(ft.Text("❌ Error", color=ft.colors.WHITE), bgcolor=ft.colors.RED))

    def borrar_usuario(self, id_u):
        if getattr(self.page, "rol_usuario", None) != "admin":
            self.page.open(ft.SnackBar(ft.Text("Acceso denegado: Solo el administrador puede eliminar usuarios.", color=ft.colors.WHITE), bgcolor=ft.colors.RED))
            return
        try:
            with obtener_cursor(commit=True) as cursor:
                cursor.execute("DELETE FROM usuarios WHERE id=%s", (id_u,))
            self.page.open(ft.SnackBar(ft.Text("✅ Usuario eliminado", color=ft.colors.WHITE), bgcolor=ft.colors.GREEN))
            self.cargar_usuarios()
        except Exception as ex:
            logging.exception("Error eliminando usuario id=%s", id_u)
            self.page.open(ft.SnackBar(ft.Text(f"❌ Error al eliminar usuario: {ex}", color=ft.colors.WHITE), bgcolor=ft.colors.RED))

    def cambiar_password_personal(self, e):
        if not self.input_pass_actual.value or not self.input_pass_nueva.value:
            self.page.open(ft.SnackBar(ft.Text("Rellene ambos campos", color=ft.colors.WHITE), bgcolor=ft.colors.RED))
            return
        try:
            with obtener_cursor(commit=True) as cursor:
                id_usr = getattr(self.page, 'id_usuario', None)
                if not id_usr:
                    self.page.open(ft.SnackBar(ft.Text("⚠️ Sesión no identificada. Cierre sesión e ingrese nuevamente.", color=ft.colors.WHITE), bgcolor=ft.colors.ORANGE_800))
                    return

                cursor.execute("SELECT password_hash FROM usuarios WHERE id = %s", (id_usr,))
                fila_pw = cursor.fetchone()
                if fila_pw and verify_password(self.input_pass_actual.value, fila_pw[0]):
                    hash_nueva = hash_password(self.input_pass_nueva.value)
                    cursor.execute("UPDATE usuarios SET password_hash = %s WHERE id = %s", (hash_nueva, id_usr))
                    self.page.open(ft.SnackBar(ft.Text("✅ Contraseña actualizada correctamente", color=ft.colors.WHITE), bgcolor=ft.colors.GREEN))
                    self.input_pass_actual.value = ""
                    self.input_pass_nueva.value = ""
                else:
                    self.page.open(ft.SnackBar(ft.Text("❌ Contraseña actual incorrecta", color=ft.colors.WHITE), bgcolor=ft.colors.RED))
            self.page.update()
        except Exception as ex: print(ex)

    def generar_backup_completo(self, e):
        if getattr(self.page, "rol_usuario", None) != "admin":
            self.page.open(ft.SnackBar(ft.Text("Acceso denegado: Solo el administrador puede generar copias de seguridad.", color=ft.colors.WHITE), bgcolor=ft.colors.RED))
            return
        try:
            self.page.open(ft.SnackBar(ft.Text("⏳ Generando respaldo completo...", color=ft.colors.BLACK), bgcolor=ft.colors.YELLOW))
            tablas_a_respaldar = [
                (
                    "productos",
                    """SELECT id_producto, nombre, presentacion, categoria, grupo_surtido, stock,
                              codigo_barras, codigo_producto, orden,
                              costo_uni_pen, costo_uni_usd, costo_caja_pen, costo_caja_usd,
                              precio_uni_pen, precio_uni_usd, precio_caja_pen, precio_caja_usd
                       FROM productos ORDER BY id_producto ASC"""
                ),
                ("producto_empaques", "SELECT id, id_producto, nombre_empaque, unidades_contenidas, precio_venta_soles, precio_venta_dolares FROM producto_empaques ORDER BY id_producto ASC, unidades_contenidas ASC"),
                ("categorias", "SELECT id, nombre, color_hex FROM categorias ORDER BY nombre ASC"),
                ("clientes", "SELECT dni AS id, COALESCE(tipo_documento, 'DNI') AS tipo_documento, COALESCE(NULLIF(numero_documento, ''), dni) AS numero_documento, COALESCE(NULLIF(nombre_razon_social, ''), nombre) AS nombre_razon_social, COALESCE(celular, '') AS celular, COALESCE(direccion, 'Tacna') AS direccion FROM clientes ORDER BY dni DESC"),
                ("almacenes", "SELECT id, nombre, direccion, tipo FROM almacenes ORDER BY id ASC"),
                ("traslados", "SELECT id, codigo_lote, id_producto, id_almacen_origen, id_almacen_destino, cantidad, estado, observacion, fecha_salida, fecha_recepcion FROM traslados ORDER BY id DESC"),
                ("traslados_cabecera", "SELECT id, codigo_lote, id_almacen_origen, id_almacen_destino, total_items, total_unidades, estado, observaciones, fecha_salida, fecha_recepcion FROM traslados_cabecera ORDER BY id DESC"),
                ("proveedores", "SELECT id, ruc, razon_social, telefono, direccion FROM proveedores ORDER BY id ASC"),
                (
                    "compras",
                    """SELECT id, id_proveedor, fecha_compra, tipo_comprobante, numero_comprobante,
                              estado_pago, total_compra,
                              COALESCE(moneda, 'USD') AS moneda,
                              COALESCE(almacen_destino, 'Almacén Principal') AS almacen_destino
                       FROM compras ORDER BY id DESC"""
                ),
                ("lotes_ingreso", "SELECT id, id_compra, id_producto, cantidad_cajas, unidades_por_caja, cantidad_total_unidades, stock_restante, precio_compra_caja, costo_unitario FROM lotes_ingreso ORDER BY id DESC"),
                ("ventas", "SELECT * FROM ventas ORDER BY id_venta DESC"),
                ("detalles_venta", "SELECT * FROM detalles_venta ORDER BY id_detalle DESC"),
                ("proformas", "SELECT * FROM proformas ORDER BY id DESC"),
                ("detalle_proformas", "SELECT * FROM detalle_proformas ORDER BY id DESC"),
                ("historial_ingresos", "SELECT * FROM historial_ingresos ORDER BY id_ingreso DESC"),
                ("gastos", "SELECT * FROM gastos ORDER BY id_gasto DESC"),
                ("pagos_credito", "SELECT * FROM pagos_credito ORDER BY id_pago DESC"),
                ("cierres_caja", "SELECT * FROM cierres_caja ORDER BY id_cierre DESC"),
                ("configuracion", "SELECT * FROM configuracion"),
                ("usuarios", "SELECT id, nombre, email, rol FROM usuarios")
            ]
            dir_assets = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")
            os.makedirs(dir_assets, exist_ok=True)
            timestamp = ahora_local().strftime("%Y%m%d_%H%M%S")
            nombre_archivo = f"Backup_LicorStore_{timestamp}_{secrets.token_urlsafe(8)}.xlsx"
            ruta_archivo = os.path.join(dir_assets, nombre_archivo)
            tablas_fallidas = []
            hojas_escritas = 0
            with pd.ExcelWriter(ruta_archivo, engine='openpyxl') as writer:
                with obtener_cursor() as cursor:
                    for nombre_tabla, query in tablas_a_respaldar:
                        try:
                            cursor.execute(query)
                            cols = [c[0] for c in cursor.description]
                            filas = cursor.fetchall()
                            df = pd.DataFrame(filas, columns=cols)
                            df.to_excel(writer, sheet_name=nombre_tabla[:31], index=False)
                            hojas_escritas += 1
                        except Exception:
                            logging.exception("Error respaldando la tabla '%s' en generar_backup_completo", nombre_tabla)
                            tablas_fallidas.append(nombre_tabla)
                if hojas_escritas == 0:
                    pd.DataFrame(
                        [{"estado": "ERROR", "tablas_fallidas": ", ".join(tablas_fallidas)}]
                    ).to_excel(writer, sheet_name="errores_backup", index=False)

            if hojas_escritas == 0:
                raise RuntimeError(f"No se pudo respaldar ninguna hoja ({', '.join(tablas_fallidas)}).")

            self.page.launch_url(f"/{nombre_archivo}", web_window_name="_blank")
            if tablas_fallidas:
                faltantes_txt = ", ".join(tablas_fallidas)
                self.page.open(
                    ft.SnackBar(
                        ft.Text(
                            f"⚠️ Respaldo parcial ({nombre_archivo}). Faltaron las hojas: {faltantes_txt}",
                            color=ft.colors.WHITE,
                            weight=ft.FontWeight.BOLD
                        ),
                        bgcolor=ft.colors.ORANGE_900,
                        duration=9000
                    )
                )
            else:
                self.page.open(ft.SnackBar(ft.Text(f"✅ ¡Copia descargada ({nombre_archivo})!", color=ft.colors.WHITE), bgcolor=ft.colors.GREEN, duration=6000))
        except Exception as ex:
            logging.exception("Error general al generar backup completo")
            self.page.open(ft.SnackBar(ft.Text(f"❌ Error al generar backup: {ex}", color=ft.colors.WHITE), bgcolor=ft.colors.RED))

    def cambiar_pestana_config(self, e):
        idx = self.tabs_config.selected_index
        self.tab_negocio.visible = (idx == 0)
        self.tab_usuarios.visible = (idx == 1)
        self.tab_backup.visible = (idx == 2)
        self.tab_perfil.visible = (idx == 3)
        self.page.update()

    def construir_interfaz(self):
        def _campo(etiqueta: str, control: ft.Control, col=None) -> ft.Column:
            return ft.Column(
                [
                    ft.Text(
                        etiqueta,
                        size=12,
                        weight=ft.FontWeight.W_500,
                        color=TEXT_SECONDARY,
                    ),
                    control,
                ],
                spacing=6,
                tight=True,
                col=col,
            )

        def _item_info(icono, texto: str) -> ft.Row:
            return ft.Row(
                [
                    ft.Container(
                        content=ft.Icon(icono, size=16, color=TEXT_MUTED),
                        width=30,
                        height=30,
                        bgcolor=TABLE_HEADER_BG,
                        border=ft.border.all(1, CARD_BORDER),
                        border_radius=8,
                        alignment=ft.alignment.center,
                    ),
                    ft.Text(
                        texto,
                        size=12,
                        color=TEXT_SECONDARY,
                        expand=True,
                    ),
                ],
                spacing=10,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )

        def _tab_item(icono, titulo: str) -> ft.Tab:
            return ft.Tab(
                tab_content=ft.Row(
                    [
                        ft.Icon(icono, size=16),
                        ft.Text(titulo, size=13, weight=ft.FontWeight.W_600),
                    ],
                    spacing=6,
                    tight=True,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                )
            )

        # Campos de configuración del negocio
        self.input_conf_nombre = style_input(ft.TextField(hint_text="Nombre comercial del negocio"))
        self.input_conf_ruc = style_input(ft.TextField(hint_text="Ej: 20601234567"))
        self.input_conf_dir = style_input(ft.TextField(hint_text="Dirección principal"))
        self.input_conf_ref = style_input(
            ft.TextField(
                hint_text="Ej: Frente a la plaza / Costado del Banco",
            )
        )
        self.input_conf_tel = style_input(ft.TextField(hint_text="Ej: +51 999 999 999"))
        self.input_conf_msg = style_input(ft.TextField(hint_text="Ej: ¡Gracias por su preferencia!"))
        self.input_conf_tc = style_input(
            ft.TextField(
                value=DataManager.formatear_tc(DataManager.tc_actual),
                hint_text="Ej: 3.750",
                keyboard_type=ft.KeyboardType.NUMBER,
                on_change=self.al_cambiar_tc_config_memoria,
                on_blur=self.persistir_tc_config_rapido,
                on_submit=self.persistir_tc_config_rapido,
            )
        )

        card_identidad = card_container(
            col={"xs": 12, "md": 6},
            content=ft.Column(
                [
                    section_header(
                        "Datos Generales del Negocio",
                        icon=ft.icons.STORE_OUTLINED,
                        icon_color=TEXT_MUTED,
                    ),
                    ft.Divider(height=1, color=CARD_BORDER),
                    ft.ResponsiveRow(
                        [
                            _campo("Nombre Comercial", self.input_conf_nombre, col={"xs": 12, "sm": 6}),
                            _campo("RUC", self.input_conf_ruc, col={"xs": 12, "sm": 6}),
                            _campo("Dirección Principal", self.input_conf_dir, col={"xs": 12, "sm": 6}),
                            _campo("Teléfono", self.input_conf_tel, col={"xs": 12, "sm": 6}),
                            _campo("Referencia (Ubicación)", self.input_conf_ref, col={"xs": 12}),
                        ],
                        spacing=12,
                        run_spacing=12,
                    ),
                ],
                spacing=14,
            ),
        )

        card_contacto_tc = card_container(
            col={"xs": 12, "md": 6},
            content=ft.Column(
                [
                    section_header(
                        "Ticket y Tipo de Cambio",
                        icon=ft.icons.RECEIPT_LONG_OUTLINED,
                        icon_color=TEXT_MUTED,
                    ),
                    ft.Divider(height=1, color=CARD_BORDER),
                    _campo("Tipo de Cambio (TC) Vigente (S/)", self.input_conf_tc),
                    _campo("Texto al Pie del Ticket", self.input_conf_msg),
                    ft.Container(
                        bgcolor=TABLE_HEADER_BG,
                        border=ft.border.all(1, CARD_BORDER),
                        border_radius=8,
                        padding=12,
                        content=ft.Row(
                            [
                                ft.Icon(ft.icons.INFO_OUTLINE, size=16, color=TEXT_MUTED),
                                ft.Text(
                                    "Estos datos se imprimen en comprobantes y definen el tipo de cambio vigente.",
                                    size=12,
                                    color=TEXT_MUTED,
                                    expand=True,
                                ),
                            ],
                            spacing=8,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                    ),
                ],
                spacing=14,
            ),
        )

        barra_guardar_negocio = card_container(
            padding=ft.padding.symmetric(horizontal=18, vertical=12),
            content=ft.Row(
                [
                    ft.Text(
                        "Los cambios se aplican de inmediato en comprobantes y en todo el sistema.",
                        size=12,
                        color=TEXT_MUTED,
                    ),
                    primary_btn(
                        "Guardar Cambios",
                        icon=ft.icons.CHECK,
                        on_click=self.guardar_datos_negocio,
                    ),
                ],
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                wrap=True,
                run_spacing=10,
            ),
        )

        self.tab_negocio = ft.Container(
            padding=ft.padding.only(top=2),
            visible=True,
            content=ft.Column(
                [
                    ft.ResponsiveRow(
                        [card_identidad, card_contacto_tc],
                        spacing=16,
                        run_spacing=16,
                    ),
                    barra_guardar_negocio,
                ],
                spacing=16,
            ),
        )

        self.tabla_usuarios = style_table(
            ft.DataTable(
                columns=[
                    ft.DataColumn(ft.Text("Nombre")),
                    ft.DataColumn(ft.Text("Correo")),
                    ft.DataColumn(ft.Text("Rol")),
                    ft.DataColumn(ft.Text("Acciones")),
                ],
                rows=[],
            )
        )
        self.input_usr_nom = style_input(ft.TextField(hint_text="Nombre completo"))
        self.input_usr_email = style_input(ft.TextField(hint_text="correo@ejemplo.com"))
        self.input_usr_pass = style_input(
            ft.TextField(hint_text="••••••••", password=True, can_reveal_password=True)
        )
        self.drop_usr_rol = style_input(
            ft.Dropdown(
                options=[
                    ft.dropdown.Option(key="admin", text="Administrador"),
                    ft.dropdown.Option(key="vendedor", text="Vendedor"),
                ],
                value="vendedor",
            )
        )

        card_nuevo_usuario = card_container(
            col={"xs": 12, "md": 6},
            content=ft.Column(
                [
                    section_header(
                        "Registrar Nuevo Cajero / Admin",
                        icon=ft.icons.PERSON_ADD,
                        icon_color=TEXT_MUTED,
                    ),
                    ft.Divider(height=1, color=CARD_BORDER),
                    ft.ResponsiveRow(
                        [
                            _campo("Nombre", self.input_usr_nom, col={"xs": 12, "sm": 6}),
                            _campo("Correo Electrónico", self.input_usr_email, col={"xs": 12, "sm": 6}),
                            _campo("Contraseña", self.input_usr_pass, col={"xs": 12, "sm": 6}),
                            _campo("Rol", self.drop_usr_rol, col={"xs": 12, "sm": 6}),
                        ],
                        spacing=12,
                        run_spacing=12,
                    ),
                    ft.Row(
                        [
                            primary_btn(
                                "Crear Usuario",
                                icon=ft.icons.PERSON_ADD,
                                on_click=self.guardar_usuario,
                            )
                        ],
                        alignment=ft.MainAxisAlignment.END,
                    ),
                ],
                spacing=14,
            ),
        )

        card_lista_usuarios = card_container(
            col={"xs": 12, "md": 6},
            content=ft.Column(
                [
                    section_header(
                        "Usuarios Activos",
                        icon=ft.icons.PEOPLE_OUTLINE,
                        icon_color=TEXT_MUTED,
                    ),
                    ft.Divider(height=1, color=CARD_BORDER),
                    table_scroll_container(self.tabla_usuarios),
                ],
                spacing=14,
            ),
        )

        self.tab_usuarios = ft.Container(
            padding=ft.padding.only(top=2),
            visible=False,
            content=ft.ResponsiveRow(
                [card_nuevo_usuario, card_lista_usuarios],
                spacing=16,
                run_spacing=16,
            ),
        )

        card_backup_accion = card_container(
            col={"xs": 12, "md": 6},
            content=ft.Column(
                [
                    section_header(
                        "Respaldo y Seguridad de Datos",
                        icon=ft.icons.CLOUD_DOWNLOAD,
                        icon_color=TEXT_MUTED,
                    ),
                    ft.Divider(height=1, color=CARD_BORDER),
                    ft.Text(
                        "Descarga una copia completa de la base de datos en Excel (.xlsx).",
                        size=13,
                        color=TEXT_SECONDARY,
                    ),
                    ft.Container(
                        bgcolor=TABLE_HEADER_BG,
                        border=ft.border.all(1, CARD_BORDER),
                        border_radius=8,
                        padding=12,
                        content=ft.Text(
                            "Exporta productos, empaques, categorías, clientes, almacenes, traslados, proveedores, compras, ventas, proformas, gastos, cierres de caja, configuración y usuarios.",
                            size=12,
                            color=TEXT_MUTED,
                        ),
                    ),
                    ft.Row(
                        [
                            primary_btn(
                                "Descargar Copia de Seguridad",
                                icon=ft.icons.CLOUD_DOWNLOAD,
                                on_click=self.generar_backup_completo,
                            )
                        ],
                        alignment=ft.MainAxisAlignment.START,
                    ),
                ],
                spacing=14,
            ),
        )

        card_backup_info = card_container(
            col={"xs": 12, "md": 6},
            content=ft.Column(
                [
                    section_header(
                        "Recomendaciones de Respaldo",
                        icon=ft.icons.VERIFIED_USER_OUTLINED,
                        icon_color=TEXT_MUTED,
                    ),
                    ft.Divider(height=1, color=CARD_BORDER),
                    _item_info(
                        ft.icons.INFO_OUTLINE,
                        "Solo el administrador tiene permiso para generar respaldos completos.",
                    ),
                    _item_info(
                        ft.icons.DESCRIPTION_OUTLINED,
                        "Cada tabla se guarda en una hoja independiente dentro del archivo Excel.",
                    ),
                    _item_info(
                        ft.icons.SCHEDULE,
                        "Realiza copias periódicas y consérvalas en un almacenamiento externo seguro.",
                    ),
                ],
                spacing=12,
            ),
        )

        self.tab_backup = ft.Container(
            padding=ft.padding.only(top=2),
            visible=False,
            content=ft.ResponsiveRow(
                [card_backup_accion, card_backup_info],
                spacing=16,
                run_spacing=16,
            ),
        )

        self.input_pass_actual = style_input(
            ft.TextField(hint_text="Ingresa tu contraseña actual", password=True, can_reveal_password=True)
        )
        self.input_pass_nueva = style_input(
            ft.TextField(hint_text="Ingresa tu nueva contraseña", password=True, can_reveal_password=True)
        )

        card_cambiar_pass = card_container(
            col={"xs": 12, "md": 6},
            content=ft.Column(
                [
                    section_header(
                        "Cambiar mi Contraseña",
                        icon=ft.icons.LOCK_OUTLINE,
                        icon_color=TEXT_MUTED,
                    ),
                    ft.Divider(height=1, color=CARD_BORDER),
                    _campo("Contraseña Actual", self.input_pass_actual),
                    _campo("Nueva Contraseña", self.input_pass_nueva),
                    ft.Row(
                        [
                            primary_btn(
                                "Actualizar Seguridad",
                                icon=ft.icons.LOCK_OUTLINE,
                                on_click=self.cambiar_password_personal,
                            )
                        ],
                        alignment=ft.MainAxisAlignment.END,
                    ),
                ],
                spacing=14,
            ),
        )

        card_seguridad_info = card_container(
            col={"xs": 12, "md": 6},
            content=ft.Column(
                [
                    section_header(
                        "Seguridad de la Cuenta",
                        icon=ft.icons.SHIELD_OUTLINED,
                        icon_color=TEXT_MUTED,
                    ),
                    ft.Divider(height=1, color=CARD_BORDER),
                    _item_info(
                        ft.icons.INFO_OUTLINE,
                        "El cambio de contraseña se aplica únicamente al usuario con sesión activa.",
                    ),
                    _item_info(
                        ft.icons.VERIFIED_USER_OUTLINED,
                        "Utiliza una clave privada y evita compartir credenciales entre cajeros.",
                    ),
                ],
                spacing=12,
            ),
        )

        self.tab_perfil = ft.Container(
            padding=ft.padding.only(top=2),
            visible=False,
            content=ft.ResponsiveRow(
                [card_cambiar_pass, card_seguridad_info],
                spacing=16,
                run_spacing=16,
            ),
        )

        self.tabs_config = style_tabs(
            ft.Tabs(
                selected_index=0,
                animation_duration=200,
                tabs=[
                    _tab_item(ft.icons.STORE_OUTLINED, "Datos del Negocio"),
                    _tab_item(ft.icons.PEOPLE_OUTLINE, "Gestión de Usuarios"),
                    _tab_item(ft.icons.CLOUD_DOWNLOAD, "Copia de Seguridad"),
                    _tab_item(ft.icons.LOCK_OUTLINE, "Mi Perfil"),
                ],
                on_change=self.cambiar_pestana_config,
            )
        )

        header_card = card_container(
            padding=ft.padding.only(left=20, right=20, top=16, bottom=0),
            content=ft.Column(
                [
                    ft.Row(
                        [
                            ft.Icon(ft.icons.SETTINGS_OUTLINED, size=22, color=TEXT_MUTED),
                            ft.Text(
                                "Configuración del Sistema",
                                size=20,
                                weight=ft.FontWeight.W_700,
                                color=TEXT_PRIMARY,
                            ),
                        ],
                        spacing=10,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    self.tabs_config,
                ],
                spacing=6,
            ),
        )

        self.content = ft.Column(
            [
                header_card,
                self.tab_negocio,
                self.tab_usuarios,
                self.tab_backup,
                self.tab_perfil,
                ft.Container(
                    padding=ft.padding.only(top=8),
                    content=ft.Row(
                        [
                            ft.TextButton(
                                "Licencia y Soporte del Sistema",
                                icon=ft.icons.ADMIN_PANEL_SETTINGS,
                                style=ft.ButtonStyle(color=TEXT_MUTED),
                                on_click=self.abrir_acceso_proveedor,
                            )
                        ],
                        alignment=ft.MainAxisAlignment.END,
                    ),
                ),
            ],
            spacing=16,
        )

    def _obtener_pin_proveedor(self) -> str:
        return os.getenv("PROVEEDOR_PIN", "").strip()

    def abrir_acceso_proveedor(self, e=None):
        pin_configurado = bool(self._obtener_pin_proveedor())
        lbl_error = ft.Text(
            "" if pin_configurado else "PROVEEDOR_PIN no configurado en el servidor",
            size=12,
            color=DANGER,
            visible=not pin_configurado,
        )

        def _validar_pin(ev=None):
            pin_esperado = os.getenv("PROVEEDOR_PIN", "").strip()
            if not pin_esperado:
                input_pin.value = ""
                lbl_error.value = "PROVEEDOR_PIN no configurado en el servidor"
                lbl_error.visible = True
                self.page.update()
                return
            ingresado = input_pin.value or ""
            if ingresado and hmac.compare_digest(ingresado, pin_esperado):
                input_pin.value = ""
                self.page.close(dlg_pin)
                self.abrir_modal_proveedor()
            else:
                input_pin.value = ""
                lbl_error.value = "Clave maestra incorrecta."
                lbl_error.visible = True
                self.page.update()

        input_pin = style_input(
            ft.TextField(
                label="Clave Maestra de Proveedor",
                password=True,
                can_reveal_password=True,
                autofocus=True,
                on_submit=_validar_pin,
            )
        )

        dlg_pin = ft.AlertDialog(
            modal=True,
            bgcolor=CARD_BG,
            shape=ft.RoundedRectangleBorder(radius=14),
            title=ft.Row(
                [
                    ft.Icon(ft.icons.ADMIN_PANEL_SETTINGS, size=20, color=PRIMARY),
                    ft.Text("Acceso de Proveedor", size=16, weight=ft.FontWeight.W_700, color=TEXT_PRIMARY),
                ],
                spacing=8,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            content=ft.Container(
                width=360,
                content=ft.Column(
                    [
                        ft.Text(
                            "Ingresa la clave maestra para gestionar la suscripción del sistema.",
                            size=12,
                            color=TEXT_SECONDARY,
                        ),
                        input_pin,
                        lbl_error,
                    ],
                    spacing=10,
                    tight=True,
                ),
            ),
            actions_alignment=ft.MainAxisAlignment.END,
            actions=[
                ft.TextButton("Cancelar", on_click=lambda ev: self.page.close(dlg_pin)),
                primary_btn("Ingresar", icon=ft.icons.LOCK_OPEN, on_click=_validar_pin, height=38),
            ],
        )
        self.page.open(dlg_pin)

    def abrir_modal_proveedor(self):
        try:
            datos_init = obtener_control_suscripcion()
        except Exception as ex:
            logger.warning("Error abriendo panel de proveedor: %s", ex)
            self.page.open(
                ft.SnackBar(
                    ft.Text("No se pudo cargar el control de suscripción.", color=ft.colors.WHITE),
                    bgcolor=ft.colors.RED,
                )
            )
            return

        contenedor_estado_pill = ft.Container()
        lbl_resumen_cuotas = ft.Text("", size=13, weight=ft.FontWeight.W_600, color=TEXT_PRIMARY)
        lbl_resumen_venc = ft.Text("", size=13, weight=ft.FontWeight.W_600, color=TEXT_PRIMARY)

        sw_activo = ft.Switch(label="Recordatorios activos", value=True, active_color=PRIMARY)
        inp_venc = style_input(ft.TextField(hint_text="YYYY-MM-DD"))
        inp_cuotas = style_input(ft.TextField(keyboard_type=ft.KeyboardType.NUMBER))
        inp_total = style_input(ft.TextField(keyboard_type=ft.KeyboardType.NUMBER))
        inp_dias = style_input(ft.TextField(keyboard_type=ft.KeyboardType.NUMBER))
        inp_monto = style_input(ft.TextField(keyboard_type=ft.KeyboardType.NUMBER))
        inp_moneda = style_input(ft.TextField(hint_text="S/ o $"))
        inp_datos_pago = style_input(
            ft.TextField(
                multiline=True,
                min_lines=2,
                max_lines=3,
                hint_text="Yape, Plin, cuenta bancaria o número de contacto...",
            )
        )

        def _campo_modal(titulo: str, ctrl: ft.Control, expand: bool = False) -> ft.Column:
            return ft.Column(
                [
                    ft.Text(titulo, size=11, weight=ft.FontWeight.W_600, color=TEXT_SECONDARY),
                    ctrl,
                ],
                spacing=4,
                tight=True,
                expand=expand,
            )

        def _cargar_en_ui(d: dict):
            activo = int(d.get("activo") or 0)
            cuotas = int(d.get("cuotas_pagadas") or 0)
            total = max(1, int(d.get("total_cuotas") or 12))
            prox = d.get("proximo_vencimiento")
            prox_iso = prox.strftime("%Y-%m-%d") if hasattr(prox, "strftime") else str(prox)[:10]
            prox_fmt = prox.strftime("%d/%m/%Y") if hasattr(prox, "strftime") else prox_iso

            if activo == 1 and cuotas < total:
                contenedor_estado_pill.content = status_pill(
                    "Activo", bg="#DCFCE7", fg="#15803D", border_color="#86EFAC"
                )
            else:
                contenedor_estado_pill.content = status_pill(
                    "Finalizado", bg="#F1F5F9", fg=TEXT_SECONDARY, border_color=CARD_BORDER
                )

            lbl_resumen_cuotas.value = f"Cuotas pagadas: {cuotas} / {total}"
            lbl_resumen_venc.value = f"Próximo vencimiento: {prox_fmt}"

            sw_activo.value = bool(activo)
            inp_venc.value = prox_iso
            inp_cuotas.value = str(cuotas)
            inp_total.value = str(total)
            inp_dias.value = str(int(d.get("dias_aviso") if d.get("dias_aviso") is not None else 3))
            inp_monto.value = f"{float(d.get('monto_mensual') or 0.0):.2f}"
            inp_moneda.value = str(d.get("moneda") or "S/")
            inp_datos_pago.value = str(d.get("datos_pago") or "")

        def _confirmar_pago_mes(ev):
            try:
                nuevo = registrar_pago_cuota_suscripcion()
                _cargar_en_ui(nuevo)
                cuotas_n = int(nuevo.get("cuotas_pagadas") or 0)
                total_n = max(1, int(nuevo.get("total_cuotas") or 12))
                prox_n = nuevo.get("proximo_vencimiento")
                dias_av = int(nuevo.get("dias_aviso") if nuevo.get("dias_aviso") is not None else 3)
                prox_fmt = prox_n.strftime("%d/%m/%Y") if hasattr(prox_n, "strftime") else str(prox_n)
                if int(nuevo.get("activo") or 0) == 0 or cuotas_n >= total_n:
                    msg = f"✅ Cuota {cuotas_n}/{total_n} confirmada. Plan completado; recordatorios finalizados."
                else:
                    hasta_dt = prox_n - timedelta(days=dias_av) if hasattr(prox_n, "strftime") else None
                    hasta_txt = hasta_dt.strftime("%d/%m/%Y") if hasta_dt else prox_fmt
                    msg = (
                        f"✅ Pago del mes confirmado ({cuotas_n}/{total_n}). "
                        f"Aviso silenciado hasta {hasta_txt} (próximo vencimiento: {prox_fmt})."
                    )
                self.page.open(ft.SnackBar(ft.Text(msg, color=ft.colors.WHITE), bgcolor="#16A34A", duration=6000))
                self.page.update()
            except Exception as ex:
                logger.warning("Error registrando pago de cuota: %s", ex)
                self.page.open(
                    ft.SnackBar(ft.Text(f"❌ Error al confirmar pago: {ex}", color=ft.colors.WHITE), bgcolor=ft.colors.RED)
                )

        def _guardar_cambios_suscripcion(ev):
            try:
                fecha_txt = (inp_venc.value or "").strip()
                fecha_valida = datetime.strptime(fecha_txt, "%Y-%m-%d").date()
                cuotas_val = int((inp_cuotas.value or "0").strip())
                total_val = int((inp_total.value or "12").strip())
                dias_val = int((inp_dias.value or "3").strip())
                monto_val = float((inp_monto.value or "0").strip().replace(",", "."))
                moneda_val = ((inp_moneda.value or "S/").strip() or "S/")[:5]
                datos_val = (inp_datos_pago.value or "").strip()[:255]
                if cuotas_val < 0 or total_val < 1 or dias_val < 0 or monto_val < 0:
                    raise ValueError("Los valores numéricos no pueden ser negativos (total cuotas >= 1).")
            except Exception as ex_val:
                self.page.open(
                    ft.SnackBar(
                        ft.Text(f"⚠️ Revisa los campos (fecha YYYY-MM-DD y números válidos): {ex_val}", color=ft.colors.WHITE),
                        bgcolor=ft.colors.RED,
                    )
                )
                return

            try:
                actualizado = actualizar_control_suscripcion(
                    {
                        "activo": 1 if sw_activo.value else 0,
                        "proximo_vencimiento": fecha_valida,
                        "cuotas_pagadas": cuotas_val,
                        "total_cuotas": total_val,
                        "dias_aviso": dias_val,
                        "monto_mensual": monto_val,
                        "moneda": moneda_val,
                        "datos_pago": datos_val,
                    }
                )
                _cargar_en_ui(actualizado)
                self.page.open(
                    ft.SnackBar(
                        ft.Text("✅ Configuración de suscripción guardada.", color=ft.colors.WHITE),
                        bgcolor="#16A34A",
                    )
                )
                self.page.update()
            except Exception as ex_db:
                logger.warning("Error guardando control_suscripcion: %s", ex_db)
                self.page.open(
                    ft.SnackBar(ft.Text(f"❌ Error al guardar: {ex_db}", color=ft.colors.WHITE), bgcolor=ft.colors.RED)
                )

        def _vista_previa_aviso(ev):
            if self.fn_preview_aviso:
                self.fn_preview_aviso()
            else:
                fn_global = getattr(self.page, "fn_mostrar_aviso_suscripcion", None)
                if callable(fn_global):
                    fn_global(self.page, forzar_preview=True)

        _cargar_en_ui(datos_init)

        resumen_box = ft.Container(
            bgcolor=TABLE_HEADER_BG,
            border=ft.border.all(1, CARD_BORDER),
            border_radius=10,
            padding=12,
            content=ft.Column(
                [
                    ft.Row(
                        [
                            ft.Text("Estado de Suscripción", size=12, weight=ft.FontWeight.W_600, color=TEXT_SECONDARY),
                            contenedor_estado_pill,
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Row(
                        [lbl_resumen_cuotas, lbl_resumen_venc],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                ],
                spacing=6,
                tight=True,
            ),
        )

        btn_confirmar_mes = ft.ElevatedButton(
            "Confirmar Pago del Mes (+1 cuota y pasar al sig. mes)",
            icon=ft.icons.CHECK_CIRCLE_OUTLINE,
            height=42,
            expand=True,
            style=ft.ButtonStyle(
                bgcolor="#16A34A",
                color=ft.colors.WHITE,
                elevation=0,
                shape=ft.RoundedRectangleBorder(radius=8),
            ),
            on_click=_confirmar_pago_mes,
        )

        dlg_proveedor = ft.AlertDialog(
            modal=True,
            bgcolor=CARD_BG,
            shape=ft.RoundedRectangleBorder(radius=16),
            title=ft.Row(
                [
                    ft.Icon(ft.icons.ADMIN_PANEL_SETTINGS, size=22, color=PRIMARY),
                    ft.Text(
                        "Gestión de Suscripción (Proveedor)",
                        size=17,
                        weight=ft.FontWeight.W_700,
                        color=TEXT_PRIMARY,
                    ),
                ],
                spacing=8,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            content=ft.Container(
                width=520,
                content=ft.Column(
                    [
                        resumen_box,
                        ft.Row([btn_confirmar_mes]),
                        sw_activo,
                        ft.Row(
                            [
                                _campo_modal("Próximo vencimiento (YYYY-MM-DD)", inp_venc, expand=True),
                                _campo_modal("Días de aviso previo (3)", inp_dias, expand=True),
                            ],
                            spacing=10,
                        ),
                        ft.Row(
                            [
                                _campo_modal("Cuotas pagadas", inp_cuotas, expand=True),
                                _campo_modal("Total cuotas (12)", inp_total, expand=True),
                            ],
                            spacing=10,
                        ),
                        ft.Row(
                            [
                                _campo_modal("Monto mensual", inp_monto, expand=True),
                                _campo_modal("Moneda (S/ o $)", inp_moneda, expand=True),
                            ],
                            spacing=10,
                        ),
                        _campo_modal("Datos / Instrucciones de pago", inp_datos_pago),
                    ],
                    spacing=10,
                    tight=True,
                    scroll=ft.ScrollMode.AUTO,
                ),
            ),
            actions_alignment=ft.MainAxisAlignment.END,
            actions=[
                outline_btn(
                    "Vista Previa del Aviso",
                    icon=ft.icons.VISIBILITY,
                    on_click=_vista_previa_aviso,
                    height=40,
                ),
                ft.TextButton("Cerrar", on_click=lambda ev: self.page.close(dlg_proveedor)),
                primary_btn(
                    "Guardar Cambios",
                    icon=ft.icons.CHECK,
                    on_click=_guardar_cambios_suscripcion,
                    height=40,
                ),
            ],
        )
        self.page.open(dlg_proveedor)
        
    def iniciar(self):
        self.cargar_datos_negocio()
        self.cargar_usuarios()
        self.page.update()