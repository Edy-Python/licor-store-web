import flet as ft
import pandas as pd
import logging
import os
import secrets
from database import obtener_cursor, hash_password, verify_password
from time_service import ahora_local
from .pos_view import DataManager

logger = logging.getLogger("likio.config")

class ConfigView(ft.Container):
    def __init__(self, page: ft.Page, fn_actualizar_nombre_negocio=None):
        super().__init__()
        self.page = page
        self.fn_actualizar_nombre_negocio = fn_actualizar_nombre_negocio
        self.visible = False
        
        self.padding = 25
        self.bgcolor = ft.colors.WHITE
        self.border_radius = 16
        self.border = ft.border.all(1, "#E2E8F0")
        self.shadow = ft.BoxShadow(spread_radius=0, blur_radius=25, color=ft.colors.with_opacity(0.04, ft.colors.BLACK), offset=ft.Offset(0, 8))
        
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
                    btn_borrar = ft.IconButton(ft.icons.DELETE, icon_color=ft.colors.RED, on_click=lambda e, i=id_u: self.borrar_usuario(i))
                    if rol == "admin": btn_borrar.disabled = True 
                    self.tabla_usuarios.rows.append(ft.DataRow(cells=[
                        ft.DataCell(ft.Text(nom)), ft.DataCell(ft.Text(email)), ft.DataCell(ft.Text(rol.upper())), ft.DataCell(btn_borrar)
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
        # Campos de configuración del negocio
        self.input_conf_nombre = ft.TextField(label="Nombre Comercial", height=42, dense=True, text_size=13, col={"sm": 12, "md": 6})
        self.input_conf_ruc = ft.TextField(label="RUC", height=42, dense=True, text_size=13, col={"sm": 12, "md": 6})
        self.input_conf_dir = ft.TextField(label="Dirección Principal", height=42, dense=True, text_size=13, col={"sm": 12, "md": 6})
        self.input_conf_ref = ft.TextField(label="Referencia (Ubicación)", hint_text="Ej: Frente a la plaza / Costado del Banco", height=42, dense=True, text_size=13, col={"sm": 12, "md": 6})
        self.input_conf_tel = ft.TextField(label="Teléfono", height=42, dense=True, text_size=13, col={"sm": 12, "md": 6})
        self.input_conf_msg = ft.TextField(label="Mensaje final del ticket", height=42, dense=True, text_size=13, col={"sm": 12, "md": 6})
        self.input_conf_tc = ft.TextField(
            label="Tipo de Cambio Vigente (S/)",
            value=DataManager.formatear_tc(DataManager.tc_actual),
            hint_text="Ej: 3.750",
            keyboard_type=ft.KeyboardType.NUMBER,
            height=42,
            dense=True,
            text_size=13,
            col={"sm": 12, "md": 6},
            on_change=self.al_cambiar_tc_config_memoria,
            on_blur=self.persistir_tc_config_rapido,
            on_submit=self.persistir_tc_config_rapido
        )
        
        self.tab_negocio = ft.Container(
            padding=20,
            visible=True,
            content=ft.Column([
                ft.Text("Información para Tickets y Recibos", weight=ft.FontWeight.BOLD, size=16),
                ft.ResponsiveRow([self.input_conf_nombre, self.input_conf_ruc]),
                ft.ResponsiveRow([self.input_conf_dir, self.input_conf_ref]),
                ft.ResponsiveRow([self.input_conf_tel, self.input_conf_msg]),
                ft.ResponsiveRow([self.input_conf_tc]),
                ft.ElevatedButton("Guardar Cambios", bgcolor=ft.colors.GREEN, color=ft.colors.WHITE, on_click=self.guardar_datos_negocio)
            ], spacing=15)
        )

        self.tabla_usuarios = ft.DataTable(
            columns=[ft.DataColumn(ft.Text("Nombre")), ft.DataColumn(ft.Text("Correo")), ft.DataColumn(ft.Text("Rol")), ft.DataColumn(ft.Text("Acciones"))], rows=[]
        )
        self.input_usr_nom = ft.TextField(label="Nombre", height=42, dense=True, text_size=13, col={"sm": 12, "md": 6})
        self.input_usr_email = ft.TextField(label="Correo Electrónico", height=42, dense=True, text_size=13, col={"sm": 12, "md": 6})
        self.input_usr_pass = ft.TextField(label="Contraseña", password=True, can_reveal_password=True, height=42, dense=True, text_size=13, col={"sm": 12, "md": 6})
        self.drop_usr_rol = ft.Dropdown(label="Rol", options=[ft.dropdown.Option("admin"), ft.dropdown.Option("vendedor")], value="vendedor", height=42, dense=True, text_size=13, col={"sm": 12, "md": 6})
        
        self.tab_usuarios = ft.Container(
            padding=20,
            visible=False,
            content=ft.Column([
                ft.Text("Registrar Nuevo Cajero/Admin", weight=ft.FontWeight.BOLD, size=16),
                ft.ResponsiveRow([self.input_usr_nom, self.input_usr_email]),
                ft.ResponsiveRow([self.input_usr_pass, self.drop_usr_rol]),
                ft.ElevatedButton("Crear Usuario", bgcolor=ft.colors.BLUE, color=ft.colors.WHITE, on_click=self.guardar_usuario),
                ft.Divider(),
                ft.Text("Usuarios Activos", weight=ft.FontWeight.BOLD, size=16),
                ft.Container(content=self.tabla_usuarios, border=ft.border.all(1, ft.colors.GREY_200), border_radius=8)
            ], scroll=ft.ScrollMode.AUTO, spacing=15)
        )

        self.tab_backup = ft.Container(
            padding=25,
            visible=False,
            content=ft.Column([
                ft.Text("Respaldo y Seguridad de Datos", weight=ft.FontWeight.BOLD, size=18),
                ft.Text("Descarga una copia completa en Excel (.xlsx).", size=13, color=ft.colors.GREY_700),
                ft.Divider(),
                ft.ElevatedButton("Descargar Copia de Seguridad", icon=ft.icons.CLOUD_DOWNLOAD, bgcolor=ft.colors.BLUE_800, color=ft.colors.WHITE, on_click=self.generar_backup_completo)
            ], tight=True, spacing=15)
        )

        self.input_pass_actual = ft.TextField(label="Contraseña Actual", password=True, can_reveal_password=True, height=42, dense=True, text_size=13, col={"sm": 12, "md": 4})
        self.input_pass_nueva = ft.TextField(label="Nueva Contraseña", password=True, can_reveal_password=True, height=42, dense=True, text_size=13, col={"sm": 12, "md": 4})
        
        self.tab_perfil = ft.Container(
            padding=20,
            visible=False,
            content=ft.Column([
                ft.Text("Cambiar mi contraseña", weight=ft.FontWeight.BOLD, size=16),
                ft.ResponsiveRow([self.input_pass_actual, self.input_pass_nueva]),
                ft.ElevatedButton("Actualizar Seguridad", bgcolor=ft.colors.BLUE_800, color=ft.colors.WHITE, on_click=self.cambiar_password_personal)
            ], spacing=15)
        )

        self.tabs_config = ft.Tabs(
            selected_index=0,
            animation_duration=200,
            tabs=[
                ft.Tab(text="Datos del Negocio", icon=ft.icons.STORE),
                ft.Tab(text="Gestión de Usuarios", icon=ft.icons.PEOPLE),
                ft.Tab(text="Copia de Seguridad", icon=ft.icons.BACKUP),
                ft.Tab(text="Mi Perfil", icon=ft.icons.LOCK_PERSON)
            ],
            on_change=self.cambiar_pestana_config
        )

        self.content = ft.Column([
            ft.Text("Configuración General", size=24, weight=ft.FontWeight.BOLD),
            self.tabs_config,
            self.tab_negocio,
            self.tab_usuarios,
            self.tab_backup,
            self.tab_perfil
        ], spacing=15)
        
    def iniciar(self):
        self.cargar_datos_negocio()
        self.cargar_usuarios()
        self.page.update()