import hashlib
import hmac
import logging
import os
import secrets
import threading
import time
import flet as ft

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# Configuración única de logging estructurado al arranque del servidor (consola / Railway)
logging.basicConfig(
    level=getattr(logging, (os.getenv("LOG_LEVEL") or "INFO").strip().upper(), logging.INFO),
    format="%(asctime)s | %(levelname)-8s | %(name)s (%(module)s:%(lineno)d) | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logging.getLogger("mysql.connector").setLevel(logging.WARNING)
logging.getLogger("flet").setLevel(logging.WARNING)
logging.getLogger("flet_core").setLevel(logging.WARNING)
logging.getLogger("flet_runtime").setLevel(logging.WARNING)

from database import (
    inicializar_tablas,
    obtener_cursor,
    MODO_LOCAL,
    hash_password,
    verify_password,
    es_hash_sha256_legado,
)
from views import DataManager, PosView, InventarioView, ReportesView, CajasView, ConfigView, ComprasView

logger = logging.getLogger("likio.auth")

_session_secret_env = (os.getenv("SESSION_SECRET") or "").strip()
if _session_secret_env:
    _SESSION_SECRET_KEY = _session_secret_env.encode("utf-8")
else:
    _SESSION_SECRET_KEY = secrets.token_hex(32).encode("utf-8")
    logger.warning(
        "[SEGURIDAD] SESSION_SECRET no está definido en las variables de entorno. "
        "Se generó una clave aleatoria temporal para esta instancia (las sesiones se invalidarán al reiniciar)."
    )


def crear_token_sesion(id_usuario: int) -> str:
    """Genera un token de sesión firmado con HMAC-SHA256 conteniendo únicamente id_usuario y firma."""
    payload = str(int(id_usuario))
    firma = hmac.new(_SESSION_SECRET_KEY, payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{firma}"


def verificar_token_sesion(token: str) -> int | None:
    """Valida la firma HMAC-SHA256 del session_token y retorna id_usuario o None si es inválido."""
    if not token or not isinstance(token, str) or "." not in token:
        return None
    partes = token.split(".")
    if len(partes) != 2:
        return None
    id_str, firma_recibida = partes[0].strip(), partes[1].strip()
    if not id_str.isdigit() or not firma_recibida:
        return None
    firma_esperada = hmac.new(_SESSION_SECRET_KEY, id_str.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(firma_recibida, firma_esperada):
        return None
    return int(id_str)


def _limpiar_storage_sesion(page: ft.Page):
    """Elimina session_token y cualquier clave plana heredada del almacenamiento del navegador."""
    for clave in ("session_token", "rol_usuario", "nombre_usuario", "id_usuario"):
        try:
            page.client_storage.remove(clave)
        except Exception:
            pass


def main(page: ft.Page):
    # Configuración base de la página
    page.rol_usuario = None  
    page.nombre_usuario = None
    page.id_usuario = None
    page.fonts = {
        "Inter": "https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap"
    }
    page.theme = ft.Theme(font_family="Inter")
    page.theme_mode = ft.ThemeMode.LIGHT 
    page.padding = 0 
    page.bgcolor = "#F8FAFC"

    # -------------------------------------------------------------
    # 1. DIÁLOGO DE SEGURIDAD (Autorización de Administrador)
    # -------------------------------------------------------------
    accion_guardada = {"fn": None}  
    
    input_pass_seguridad = ft.TextField(    
        label="Contraseña de Administrador", 
        password=True, 
        can_reveal_password=True,
        on_submit=lambda e: confirmar_seguridad(e)
    )
    
    def confirmar_seguridad(e):
        password = input_pass_seguridad.value or ""
        try:
            with obtener_cursor() as cursor:
                cursor.execute(
                    "SELECT id, password_hash FROM usuarios WHERE TRIM(LOWER(rol)) = 'admin'"
                )
                filas_admin = cursor.fetchall()
            es_admin = any(verify_password(password, r[1]) for r in filas_admin if r and r[1])
        except Exception as ex:
            print(f"Error técnico en seguridad: {ex}")
            es_admin = False
    
        if es_admin:
            page.close(dialogo_seguridad)
            input_pass_seguridad.value = ""
            fn_a_ejecutar = accion_guardada["fn"]
            accion_guardada["fn"] = None
            page.update()
            if fn_a_ejecutar:
                fn_a_ejecutar() 
        else:
            page.open(ft.SnackBar(ft.Text("❌ Contraseña incorrecta", color=ft.colors.WHITE), bgcolor=ft.colors.RED))
    
    dialogo_seguridad = ft.AlertDialog(
        title=ft.Text("Verificación de Seguridad", weight=ft.FontWeight.BOLD),
        content=ft.Column([
            ft.Text("Ingresa tu contraseña para autorizar:"),
            input_pass_seguridad
        ], tight=True),
        actions=[
            ft.TextButton("Cancelar", on_click=lambda e: page.close(dialogo_seguridad)),
            ft.ElevatedButton("Verificar", bgcolor=ft.colors.RED, color=ft.colors.WHITE, on_click=confirmar_seguridad)
        ]
    )
    
    def solicitar_password(accion):
        # TODO: TEMPORAL - Seguridad desactivada a petición del cliente
        # accion_guardada["fn"] = accion
        # input_pass_seguridad.value = ""
        # page.open(dialogo_seguridad)
        if accion:
            accion()

    # -------------------------------------------------------------
    # 2. INSTANCIAS DE LAS VISTAS MODULARES
    # -------------------------------------------------------------
    vista_pos = PosView(page)
    nombre_tienda = (DataManager.nombre_negocio or "LIKIO STORE").strip().upper()
    sufijo_modo = " [PRUEBAS LOCAL]" if MODO_LOCAL else ""
    page.title = f"{nombre_tienda} - Sistema de Gestión{sufijo_modo}"

    lbl_nombre_tienda_menu = ft.Text(nombre_tienda, color="#F8FAFC", weight=ft.FontWeight.BOLD, size=20)
    lbl_nombre_tienda_login = ft.Text(nombre_tienda, size=26, weight=ft.FontWeight.W_800, color="#1E293B")

    def actualizar_nombre_negocio_ui(nuevo_nombre: str):
        nom_upper = (nuevo_nombre or "LIKIO STORE").strip().upper()
        lbl_nombre_tienda_menu.value = nom_upper
        lbl_nombre_tienda_login.value = nom_upper
        page.title = f"{nom_upper} - Sistema de Gestión{sufijo_modo}"
        page.update()

    vista_cajas = CajasView(
        page,
        fn_solicitar_password=solicitar_password,
        fn_al_cambiar_estado_caja=lambda: vista_pos.verificar_estado_caja(actualizar_pagina=True),
    )
    vista_inventario = InventarioView(
        page,
        solicitar_password,
        fn_recargar_categorias_pos=lambda: vista_pos.cargar_categorias_dinamicas(forzar_bd=False)
    )
    vista_compras = ComprasView(
        page,
        fn_recargar_inventario=lambda: vista_inventario.cargar_datos_inventario(recargar_bd=True)
    )
    vista_reportes = ReportesView(
        page,
        fn_ver_nota_venta=lambda id_v, cod: vista_pos.ver_nota_venta(id_v, cod),
        fn_solicitar_password=solicitar_password,
        fn_cargar_inventario=lambda: vista_inventario.cargar_datos_inventario(recargar_bd=True),
        fn_cargar_proforma_pos=lambda id_pf: cargar_proforma_en_pos(id_pf)
    )
    vista_config = ConfigView(page, fn_actualizar_nombre_negocio=actualizar_nombre_negocio_ui)

    # Mapa de enrutamiento de vistas
    vistas = {
        "Ventas": vista_pos,
        "Cajas": vista_cajas,
        "Inventario": vista_inventario,
        "Compras / Ingresos": vista_compras,
        "Reportes": vista_reportes,
        "Configuración": vista_config
    }

    def volver_a_ventas():
        for nombre, vista in vistas.items():
            vista.visible = (nombre == "Ventas")
        vista_pos.cargar_categorias_dinamicas(forzar_bd=False)
        vista_pos.verificar_estado_caja(actualizar_pagina=False)
        page.update()

    def ir_a_aperturar_caja():
        DataManager.flush_tc_pendiente()
        for nombre, vista in vistas.items():
            vista.visible = (nombre == "Cajas")
        vista_cajas.ir_a_apertura_directa()
        page.update()

    def cargar_proforma_en_pos(id_pf):
        """Traslada una proforma desde Reportes al POS para editarla y convertirla en Nota de Venta."""
        DataManager.flush_tc_pendiente()
        for nombre, vista in vistas.items():
            vista.visible = (nombre == "Ventas")
        vista_pos.cargar_categorias_dinamicas(forzar_bd=False)
        vista_pos.verificar_estado_caja(actualizar_pagina=False)
        page.update()
        vista_pos.cargar_proforma_en_carrito(id_pf)

    vista_pos.fn_ir_aperturar_caja = ir_a_aperturar_caja
    vista_cajas.fn_volver_pos = volver_a_ventas

    # -------------------------------------------------------------
    # 3. ENRUTADOR Y CONTROL DE NAVEGACIÓN
    # -------------------------------------------------------------
    def cambiar_vista(e):
        DataManager.flush_tc_pendiente()
        nombre_boton = e.control.data
        
        # Iterar sobre las vistas: ocultar todas y encender únicamente la elegida
        for nombre, vista in vistas.items():
            vista.visible = (nombre == nombre_boton)
        
        # Disparar actualización inicial según la vista seleccionada (usando caché en memoria para Ventas e Inventario)
        if nombre_boton == "Ventas":
            vista_pos.cargar_categorias_dinamicas(forzar_bd=False)
            vista_pos.verificar_estado_caja(actualizar_pagina=False)
        elif nombre_boton == "Inventario":
            vista_inventario.cargar_datos_inventario(recargar_bd=False, actualizar_ui=False)
        elif nombre_boton == "Compras / Ingresos":
            vista_compras.iniciar()
        elif nombre_boton == "Reportes":
            vista_reportes.refrescar_datos()
        elif nombre_boton == "Cajas":
            vista_cajas.refrescar_datos()
        elif nombre_boton == "Configuración":
            vista_config.iniciar()
            
        page.update()

    def aplicar_permisos_usuario():
        es_admin = (str(page.rol_usuario).strip().lower() == "admin") if getattr(page, 'rol_usuario', None) else False
        for boton in menu_lateral.content.controls:
            if hasattr(boton, 'data') and boton.data in ["Inventario", "Compras / Ingresos", "Reportes", "Cajas", "Configuración"]:
                boton.visible = es_admin

        if not es_admin:
            for nombre, vista in vistas.items():
                vista.visible = (nombre == "Ventas")
        page.update()

    # -------------------------------------------------------------
    # 4. MENÚ LATERAL Y NAVEGACIÓN
    # -------------------------------------------------------------
    def toggle_menu(e):
        menu_lateral.visible = not menu_lateral.visible
        page.update()

    def crear_boton_menu(texto, icono, funcion_click, es_peligro=False):
        color_icono = ft.colors.RED_400 if es_peligro else "#94A3B8"
        color_texto = ft.colors.RED_400 if es_peligro else "#F8FAFC"

        return ft.Container(
            content=ft.Row(
                controls=[
                    ft.Icon(icono, color=color_icono, size=22),
                    ft.Text(texto, color=color_texto, weight=ft.FontWeight.W_500, size=15),
                ],
                spacing=15,
            ),
            padding=ft.padding.symmetric(horizontal=15, vertical=12), 
            border_radius=10,
            ink=True,       
            data=texto,        
            on_click=funcion_click,
        )

    menu_lateral = ft.Container(
        width=240,
        bgcolor="#1E293B",
        padding=20, 
        border_radius=ft.border_radius.only(top_right=20, bottom_right=20),
        shadow=ft.BoxShadow(blur_radius=15, color=ft.colors.with_opacity(0.1, ft.colors.BLACK), offset=ft.Offset(5, 0)),
        content=ft.Column([
            ft.Container(
                content=ft.Row([
                    ft.Icon(ft.icons.LOCAL_BAR, color="#38BDF8", size=28),
                    lbl_nombre_tienda_menu
                ]),
                margin=ft.margin.only(bottom=10)
            ),
            ft.Divider(color="#334155", height=20),
            
            crear_boton_menu("Ventas", ft.icons.POINT_OF_SALE_ROUNDED, cambiar_vista),
            crear_boton_menu("Cajas", ft.icons.ACCOUNT_BALANCE_WALLET_ROUNDED, cambiar_vista),
            crear_boton_menu("Inventario", ft.icons.INVENTORY_2_ROUNDED, cambiar_vista),
            crear_boton_menu("Compras / Ingresos", ft.icons.LOCAL_SHIPPING, cambiar_vista),
            crear_boton_menu("Reportes", ft.icons.INSERT_CHART_ROUNDED, cambiar_vista),
            crear_boton_menu("Configuración", ft.icons.SETTINGS_ROUNDED, cambiar_vista),
            
            ft.Divider(color="#334155", height=20),
            crear_boton_menu("Cerrar Sesión", ft.icons.EXIT_TO_APP_ROUNDED, lambda e: cerrar_sesion(e), es_peligro=True)
        ], spacing=5)
    )

    boton_hamburguesa = ft.IconButton(icon=ft.icons.MENU, icon_size=30, on_click=toggle_menu)

    # -------------------------------------------------------------
    # 5. LAYOUT PRINCIPAL (DASHBOARD)
    # -------------------------------------------------------------
    area_derecha = ft.Column([
        ft.Row([boton_hamburguesa]),
        vista_pos,
        vista_cajas,
        vista_inventario,
        vista_compras,
        vista_reportes,
        vista_config
    ], expand=True, scroll=ft.ScrollMode.AUTO, spacing=0, tight=True)

    vista_dashboard = ft.Row(
        [menu_lateral, area_derecha],
        visible=False,
        expand=True,
        vertical_alignment=ft.CrossAxisAlignment.START
    )

    # -------------------------------------------------------------
    # 6. GESTIÓN DE SESIÓN Y LOGIN
    # -------------------------------------------------------------
    def cerrar_sesion(e):
        _limpiar_storage_sesion(page)

        page.rol_usuario = None 
        page.nombre_usuario = None
        page.id_usuario = None
        input_usuario.value = ""
        input_password.value = ""
        vista_dashboard.visible = False 
        vista_login.visible = True
        page.update()

    estilo_input_login = {
        "border_color": "#CBD5E1",
        "focused_border_color": "#2563EB",
        "border_radius": 8,
        "width": 320
    }

    input_usuario = ft.TextField(
        label="Correo electrónico",
        prefix_icon=ft.icons.EMAIL_OUTLINED,
        **estilo_input_login
    )
    input_password = ft.TextField(
        label="Contraseña",
        password=True,
        can_reveal_password=True,
        prefix_icon=ft.icons.LOCK_OUTLINE,
        on_submit=lambda e: iniciar_sesion(e),
        **estilo_input_login
    )

    def iniciar_sesion(e):
        btn_login.disabled = True
        btn_login.text = "Iniciando..."
        page.update()

        usuario_email = (input_usuario.value or "").strip()
        password = input_password.value or ""

        try:
            with obtener_cursor() as cursor:
                cursor.execute(
                    "SELECT id, nombre, rol, password_hash FROM usuarios WHERE email = %s",
                    (usuario_email,)
                )
                datos_usuario = cursor.fetchone()
        except Exception as ex:
            logger.exception("Error de conexión a MySQL durante iniciar_sesion: %s", ex)
            page.open(ft.SnackBar(ft.Text(f"Error de conexión a BD: {ex}", color=ft.colors.WHITE), bgcolor=ft.colors.RED))
            btn_login.disabled = False
            btn_login.text = "Iniciar Sesión"
            page.update()
            return

        if not datos_usuario or not verify_password(password, datos_usuario[3]):
            page.open(ft.SnackBar(ft.Text("Credenciales incorrectas", color=ft.colors.WHITE), bgcolor=ft.colors.RED))
            btn_login.disabled = False
            btn_login.text = "Iniciar Sesión"
            page.update()
            return

        # Migración silenciosa de hash legado SHA-256 (64 hex sin '$') a PBKDF2-SHA256
        if es_hash_sha256_legado(datos_usuario[3]):
            try:
                nuevo_hash = hash_password(password)
                with obtener_cursor(commit=True) as cur_mig:
                    cur_mig.execute(
                        "UPDATE usuarios SET password_hash = %s WHERE id = %s",
                        (nuevo_hash, int(datos_usuario[0]))
                    )
                logger.info("Hash de contraseña migrado a PBKDF2-SHA256 para usuario id=%s.", datos_usuario[0])
            except Exception as ex_mig:
                logger.warning("No se pudo migrar hash legado para usuario id=%s: %s", datos_usuario[0], ex_mig)

        page.id_usuario = int(datos_usuario[0])
        page.nombre_usuario = (datos_usuario[1] or "").strip()
        page.rol_usuario = (datos_usuario[2] or "").strip().lower()
        _limpiar_storage_sesion(page)
        page.client_storage.set("session_token", crear_token_sesion(page.id_usuario))
        
        btn_login.disabled = False
        btn_login.text = "Iniciar Sesión"
        vista_login.visible = False
        vista_dashboard.visible = True
        aplicar_permisos_usuario()
        vista_cajas.actualizar_estado_turno_ui(actualizar_pagina=False)
        vista_pos.verificar_estado_caja(actualizar_pagina=True)

    btn_login = ft.ElevatedButton(
        "Iniciar Sesión", 
        icon=ft.icons.LOGIN_ROUNDED,
        style=ft.ButtonStyle(
            bgcolor="#3B82F6",
            color=ft.colors.WHITE, 
            shape=ft.RoundedRectangleBorder(radius=8)
        ), 
        width=320, 
        height=50, 
        on_click=iniciar_sesion
    )

    tarjeta_login = ft.Container(
        padding=ft.padding.only(left=40, right=40, top=45, bottom=45),
        bgcolor=ft.colors.WHITE,
        border_radius=16,
        border=ft.border.all(1, "#E2E8F0"),
        shadow=ft.BoxShadow(
            spread_radius=0,
            blur_radius=30,
            color=ft.colors.with_opacity(0.06, ft.colors.BLACK),
            offset=ft.Offset(0, 15)
        ),
        content=ft.Column([
            ft.Icon(ft.icons.LOCAL_BAR, size=60, color="#38BDF8"),
            lbl_nombre_tienda_login,
            ft.Text("Ingresa tus credenciales para continuar", color="#64748B", size=13),
            ft.Divider(color=ft.colors.TRANSPARENT, height=20),
            input_usuario,
            input_password,
            ft.Divider(color=ft.colors.TRANSPARENT, height=10),
            btn_login
        ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, tight=True)
    )

    vista_login = ft.Container(
        expand=True,
        content=tarjeta_login,
        alignment=ft.Alignment(0, 0),
        bgcolor="#F8FAFC"
    )

    # -------------------------------------------------------------
    # 7. VERIFICACIÓN DE SESIÓN PERSISTENTE (HMAC + BD REAL) Y MONTAJE FINAL
    # -------------------------------------------------------------
    token_guardado = None
    try:
        token_guardado = page.client_storage.get("session_token")
    except Exception:
        token_guardado = None

    id_sesion = verificar_token_sesion(token_guardado) if token_guardado else None
    fila_usuario_bd = None
    if id_sesion is not None:
        try:
            with obtener_cursor() as cursor:
                cursor.execute("SELECT id, nombre, rol FROM usuarios WHERE id = %s", (id_sesion,))
                fila_usuario_bd = cursor.fetchone()
        except Exception as ex_ses:
            logger.exception("Error consultando usuario de sesión en MySQL: %s", ex_ses)
            fila_usuario_bd = None

    if fila_usuario_bd:
        page.id_usuario = int(fila_usuario_bd[0])
        page.nombre_usuario = (fila_usuario_bd[1] or "").strip()
        page.rol_usuario = (fila_usuario_bd[2] or "").strip().lower()
        for _k_ant in ("rol_usuario", "nombre_usuario", "id_usuario"):
            try:
                page.client_storage.remove(_k_ant)
            except Exception:
                pass
        vista_login.visible = False
        vista_dashboard.visible = True
        aplicar_permisos_usuario()
        vista_cajas.actualizar_estado_turno_ui(actualizar_pagina=False)
        vista_pos.verificar_estado_caja(actualizar_pagina=False)
    else:
        _limpiar_storage_sesion(page)
        page.id_usuario = None
        page.nombre_usuario = None
        page.rol_usuario = None
        vista_login.visible = True
        vista_dashboard.visible = False

    # Montaje de las interfaces raíz
    page.add(vista_login, vista_dashboard)


_ARCHIVOS_ASSETS_PROTEGIDOS = {"logolk.png"}
_ASSETS_LOCK = threading.Lock()


def limpiar_assets_antiguos(directorio, max_edad_xlsx_min=30, max_edad_pdf_horas=24):
    """
    Limpia archivos temporales exportados en assets/ preservando siempre recursos base (LogoLK.png, *.otf):
    - Elimina .xlsx con antigüedad > 30 minutos.
    - Elimina .pdf con antigüedad > 24 horas.
    """
    with _ASSETS_LOCK:
        try:
            if not os.path.exists(directorio):
                return
            ahora = time.time()
            ttl_xlsx = max_edad_xlsx_min * 60
            ttl_pdf = max_edad_pdf_horas * 3600

            for archivo in os.listdir(directorio):
                nom_low = archivo.lower()
                if nom_low in _ARCHIVOS_ASSETS_PROTEGIDOS or nom_low.endswith(".otf"):
                    continue
                ruta = os.path.join(directorio, archivo)
                if not os.path.isfile(ruta):
                    continue
                edad_seg = ahora - os.path.getmtime(ruta)
                if nom_low.endswith(".xlsx") and edad_seg > ttl_xlsx:
                    try:
                        os.remove(ruta)
                    except Exception:
                        pass
                elif nom_low.endswith(".pdf") and edad_seg > ttl_pdf:
                    try:
                        os.remove(ruta)
                    except Exception:
                        pass
        except Exception as ex:
            logger.warning("Aviso limpiando assets temporales: %s", ex)


def _iniciar_limpieza_periodica_assets(directorio, intervalo_seg=900):
    """Ejecuta en segundo plano (hilo daemon) la limpieza de assets/ cada 15 minutos."""
    def _loop():
        while True:
            time.sleep(intervalo_seg)
            limpiar_assets_antiguos(directorio)

    hilo = threading.Thread(target=_loop, name="AssetsCleanupDaemon", daemon=True)
    hilo.start()


directorio_base = os.path.dirname(os.path.abspath(__file__))
directorio_assets = os.path.join(directorio_base, "assets")
os.makedirs(directorio_assets, exist_ok=True)
limpiar_assets_antiguos(directorio_assets)
_iniciar_limpieza_periodica_assets(directorio_assets, intervalo_seg=900)

# Inicialización única de tablas y esquemas al arrancar el servidor
inicializar_tablas()

ft.app(
    target=main,
    view=ft.WEB_BROWSER,
    assets_dir=directorio_assets,
    port=int(os.getenv("PORT", 8080))
)