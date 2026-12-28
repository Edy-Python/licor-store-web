import hashlib
import hmac
import logging
import os
import secrets
import threading
import time
from datetime import date, datetime, timedelta, timezone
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
    obtener_caja_abierta,
    obtener_control_suscripcion,
    MODO_LOCAL,
    hash_password,
    verify_password,
    es_hash_sha256_legado,
)
from time_service import ahora_local
import ui_theme as theme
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


TZ_PERU = timezone(timedelta(hours=-5))


def _ahora_pe() -> datetime:
    return datetime.now(TZ_PERU)


def _limpiar_storage_sesion(page: ft.Page):
    """Elimina session_token, fecha_login_pe y cualquier clave plana heredada del almacenamiento del navegador."""
    for clave in ("session_token", "fecha_login_pe", "rol_usuario", "nombre_usuario", "id_usuario"):
        try:
            page.client_storage.remove(clave)
        except Exception:
            pass


def mostrar_aviso_suscripcion(page: ft.Page, forzar_preview: bool = False):
    """Muestra el modal elegante de recordatorio de pago mensual según control_suscripcion."""
    if not forzar_preview:
        try:
            if page.session.get("aviso_suscripcion_mostrado"):
                return
        except Exception:
            pass

    try:
        ctrl = obtener_control_suscripcion()
    except Exception as ex_sub:
        logger.warning("No se pudo consultar control_suscripcion: %s", ex_sub)
        return

    if not ctrl:
        return

    activo = int(ctrl.get("activo") or 0)
    cuotas_pagadas = int(ctrl.get("cuotas_pagadas") or 0)
    total_cuotas = max(1, int(ctrl.get("total_cuotas") or 12))
    dias_aviso = int(ctrl.get("dias_aviso") if ctrl.get("dias_aviso") is not None else 3)
    monto_mensual = float(ctrl.get("monto_mensual") or 0.0)
    moneda = (str(ctrl.get("moneda") or "S/").strip() or "S/")[:5]
    datos_pago = str(ctrl.get("datos_pago") or "Coordinar pago con su proveedor de sistema.").strip()

    prox_raw = ctrl.get("proximo_vencimiento")
    if isinstance(prox_raw, datetime):
        prox_venc = prox_raw.date()
    elif isinstance(prox_raw, date):
        prox_venc = prox_raw
    else:
        try:
            prox_venc = datetime.strptime(str(prox_raw)[:10], "%Y-%m-%d").date()
        except Exception:
            return

    hoy_pe = _ahora_pe().date()
    dias_restantes = (prox_venc - hoy_pe).days

    if not forzar_preview:
        if activo != 1 or cuotas_pagadas >= total_cuotas or dias_restantes > dias_aviso:
            return
        try:
            page.session.set("aviso_suscripcion_mostrado", True)
        except Exception:
            pass

    venc_str = prox_venc.strftime("%d/%m/%Y")
    if dias_restantes > 0:
        pill_bg, pill_fg, pill_border = "#EFF6FF", "#1D4ED8", "#BFDBFE"
        pill_txt = "Vence en 1 día" if dias_restantes == 1 else f"Vence en {dias_restantes} días"
        ico_bg, ico_color = "#EFF6FF", "#2563EB"
    else:
        pill_bg, pill_fg, pill_border = "#FFFBEB", "#B45309", "#FCD34D"
        pill_txt = f"Vencimiento: {venc_str}" if dias_restantes == 0 else "Pago mensual pendiente"
        ico_bg, ico_color = "#FFFBEB", "#B45309"

    progreso = min(max(cuotas_pagadas / total_cuotas, 0.0), 1.0)
    porcentaje = int(round(progreso * 100))
    if cuotas_pagadas < total_cuotas:
        cuota_txt = f"Cuota {cuotas_pagadas + 1} de {total_cuotas}"
    else:
        cuota_txt = f"Plan completado ({cuotas_pagadas} de {total_cuotas})"

    def _fila_dato(etiqueta: str, valor: str, bold_valor: bool = True) -> ft.Row:
        return ft.Row(
            [
                ft.Text(etiqueta, size=12, color=theme.TEXT_SECONDARY),
                ft.Text(
                    valor,
                    size=13,
                    weight=ft.FontWeight.W_700 if bold_valor else ft.FontWeight.W_500,
                    color=theme.TEXT_PRIMARY,
                ),
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

    filas_resumen = [
        _fila_dato("Fecha de vencimiento", venc_str),
        _fila_dato("Cuota correspondiente", cuota_txt),
    ]
    if monto_mensual > 0:
        filas_resumen.append(_fila_dato("Monto mensual", f"{moneda} {monto_mensual:.2f}"))

    filas_resumen.extend([
        ft.Divider(height=8, color="#E2E8F0"),
        ft.Row(
            [
                ft.Text(
                    f"{cuotas_pagadas}/{total_cuotas} meses completados",
                    size=12,
                    weight=ft.FontWeight.W_600,
                    color=theme.TEXT_SECONDARY,
                ),
                ft.Text(
                    f"{porcentaje}%",
                    size=12,
                    weight=ft.FontWeight.W_700,
                    color="#2563EB",
                ),
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        ),
        ft.Container(
            height=8,
            border_radius=6,
            clip_behavior=ft.ClipBehavior.HARD_EDGE,
            content=ft.ProgressBar(
                value=progreso,
                color="#2563EB",
                bgcolor="#E2E8F0",
            ),
        ),
    ])

    dlg_aviso = ft.AlertDialog(
        modal=True,
        bgcolor="#FFFFFF",
        shape=ft.RoundedRectangleBorder(radius=16),
        content_padding=ft.padding.only(left=24, right=24, top=22, bottom=14),
        actions_padding=ft.padding.only(left=24, right=24, bottom=20, top=4),
        content=ft.Container(
            width=460,
            content=ft.Column(
                [
                    ft.Row(
                        [
                            ft.Container(
                                width=40,
                                height=40,
                                border_radius=12,
                                bgcolor=ico_bg,
                                alignment=ft.alignment.center,
                                content=ft.Icon(ft.icons.EVENT_AVAILABLE, size=22, color=ico_color),
                            ),
                            ft.Column(
                                [
                                    ft.Text(
                                        "Recordatorio de Suscripción Mensual",
                                        size=16,
                                        weight=ft.FontWeight.W_700,
                                        color=theme.TEXT_PRIMARY,
                                    ),
                                    theme.status_pill(
                                        pill_txt,
                                        bg=pill_bg,
                                        fg=pill_fg,
                                        border_color=pill_border,
                                    ),
                                ],
                                spacing=5,
                                tight=True,
                                expand=True,
                            ),
                        ],
                        spacing=12,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Container(
                        bgcolor="#F8FAFC",
                        border=ft.border.all(1, "#E2E8F0"),
                        border_radius=12,
                        padding=14,
                        content=ft.Column(filas_resumen, spacing=8, tight=True),
                    ),
                    ft.Container(
                        bgcolor="#FFFFFF",
                        border=ft.border.all(1, "#E2E8F0"),
                        border_radius=10,
                        padding=12,
                        content=ft.Column(
                            [
                                ft.Row(
                                    [
                                        ft.Icon(
                                            ft.icons.ACCOUNT_BALANCE_WALLET_ROUNDED,
                                            size=15,
                                            color=theme.TEXT_MUTED,
                                        ),
                                        ft.Text(
                                            "Instrucciones de Pago",
                                            size=12,
                                            weight=ft.FontWeight.W_600,
                                            color=theme.TEXT_SECONDARY,
                                        ),
                                    ],
                                    spacing=6,
                                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                ),
                                ft.Text(
                                    datos_pago,
                                    size=13,
                                    color=theme.TEXT_PRIMARY,
                                    selectable=True,
                                ),
                            ],
                            spacing=6,
                            tight=True,
                        ),
                    ),
                    ft.Text(
                        "Una vez confirmado el abono con tu proveedor, este aviso dejará de mostrarse hasta el próximo mes.",
                        size=12,
                        color=theme.TEXT_MUTED,
                    ),
                ],
                spacing=14,
                tight=True,
            ),
        ),
        actions_alignment=ft.MainAxisAlignment.END,
        actions=[
            ft.ElevatedButton(
                "Entendido, continuar",
                icon=ft.icons.CHECK,
                height=42,
                style=ft.ButtonStyle(
                    bgcolor="#2563EB",
                    color=ft.colors.WHITE,
                    elevation=0,
                    padding=ft.padding.symmetric(horizontal=18, vertical=10),
                    shape=ft.RoundedRectangleBorder(radius=8),
                ),
                on_click=lambda e: page.close(dlg_aviso),
            )
        ],
    )
    page.open(dlg_aviso)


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
    page.bgcolor = theme.CANVAS_BG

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
        if os.getenv("MODO_LOCAL") == "1":
            if accion:
                accion()
            return
        accion_guardada["fn"] = accion
        input_pass_seguridad.value = ""
        page.open(dialogo_seguridad)

    # -------------------------------------------------------------
    # 2. INSTANCIAS DE LAS VISTAS MODULARES
    # -------------------------------------------------------------
    vista_pos = PosView(page)
    nombre_tienda = (DataManager.nombre_negocio or "LIKIO STORE").strip().upper()
    sufijo_modo = " [PRUEBAS LOCAL]" if MODO_LOCAL else ""
    page.title = f"{nombre_tienda} - Sistema de Gestión{sufijo_modo}"

    lbl_nombre_tienda_menu = ft.Text(
        nombre_tienda,
        color=ft.colors.WHITE,
        weight=ft.FontWeight.BOLD,
        size=18,
        expand=True,
        max_lines=1,
        overflow=ft.TextOverflow.ELLIPSIS,
    )
    lbl_nombre_tienda_login = ft.Text(nombre_tienda, size=26, weight=ft.FontWeight.W_800, color=theme.TEXT_PRIMARY)

    TITULOS_MODULOS = {
        "Ventas": "Terminal de Ventas",
        "Cajas": "Gestión Financiera y Cajas",
        "Inventario": "Gestión de Inventario y Logística",
        "Compras / Ingresos": "Compras / Ingresos de Mercadería",
        "Reportes": "Centro de Reportes y Analítica",
        "Configuración": "Configuración del Sistema",
    }
    estado_nav = {"vista_actual": "Ventas"}

    # Controles dinámicos de la barra superior global
    lbl_titulo_modulo = ft.Text(
        TITULOS_MODULOS["Ventas"],
        size=20,
        weight=ft.FontWeight.BOLD,
        color=theme.TEXT_PRIMARY,
        max_lines=1,
        overflow=ft.TextOverflow.ELLIPSIS,
    )
    lbl_pill_tc = ft.Text(
        f"Tipo de Cambio (TC): {DataManager.formatear_tc(DataManager.tc_actual)}",
        size=12,
        weight=ft.FontWeight.W_600,
        color=theme.TEXT_PRIMARY,
        no_wrap=True,
    )
    lbl_pill_cajero = ft.Text(
        "Cajero: -",
        size=12,
        weight=ft.FontWeight.W_600,
        color=theme.TEXT_PRIMARY,
        no_wrap=True,
    )
    ico_pill_caja = ft.Icon(ft.icons.LOCK_CLOCK, size=14, color="#B45309")
    lbl_pill_caja = ft.Text(
        "Caja Cerrada",
        size=12,
        weight=ft.FontWeight.BOLD,
        color="#B45309",
        no_wrap=True,
    )
    pill_caja = ft.Container(
        content=ft.Row(
            [ico_pill_caja, lbl_pill_caja],
            spacing=5,
            tight=True,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        bgcolor="#FEF3C7",
        border=ft.border.all(1, "#FCD34D"),
        border_radius=20,
        padding=ft.padding.symmetric(horizontal=10, vertical=5),
    )
    lbl_pill_hora = ft.Text(
        ahora_local().strftime("%d/%m/%Y %H:%M"),
        size=12,
        weight=ft.FontWeight.W_500,
        color=theme.TEXT_SECONDARY,
        no_wrap=True,
    )

    def _pill_neutral(icono, lbl_ctrl):
        return ft.Container(
            content=ft.Row(
                [ft.Icon(icono, size=14, color=theme.TEXT_MUTED), lbl_ctrl],
                spacing=6,
                tight=True,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            bgcolor="#F8FAFC",
            border=ft.border.all(1, theme.CARD_BORDER),
            border_radius=20,
            padding=ft.padding.symmetric(horizontal=10, vertical=5),
        )

    pill_tc = _pill_neutral(ft.icons.CURRENCY_EXCHANGE, lbl_pill_tc)
    pill_cajero = _pill_neutral(ft.icons.PERSON_OUTLINE, lbl_pill_cajero)
    pill_hora = _pill_neutral(ft.icons.SCHEDULE, lbl_pill_hora)

    def actualizar_topbar(nombre_modulo=None, consultar_caja=True, actualizar_pagina=False):
        if nombre_modulo:
            estado_nav["vista_actual"] = nombre_modulo
            lbl_titulo_modulo.value = TITULOS_MODULOS.get(nombre_modulo, nombre_modulo)

        lbl_pill_tc.value = f"Tipo de Cambio (TC): {DataManager.formatear_tc(DataManager.tc_actual)}"
        cajero_nom = (getattr(page, "nombre_usuario", None) or "-").strip().upper()
        lbl_pill_cajero.value = f"Cajero: {cajero_nom}"
        lbl_pill_hora.value = ahora_local().strftime("%d/%m/%Y %H:%M")

        caja_info = None
        if consultar_caja:
            try:
                caja_info = obtener_caja_abierta()
            except Exception:
                caja_info = getattr(vista_pos, "caja_abierta_actual", None)
        else:
            caja_info = getattr(vista_pos, "caja_abierta_actual", None)

        if caja_info:
            id_c = int(caja_info.get("id_cierre", 0) or 0)
            lbl_pill_caja.value = f"Turno CC-{id_c:05d} (Abierta)" if id_c else "Caja Abierta"
            lbl_pill_caja.color = "#047857"
            ico_pill_caja.name = ft.icons.CHECK_CIRCLE_OUTLINE
            ico_pill_caja.color = "#047857"
            pill_caja.bgcolor = "#DCFCE7"
            pill_caja.border = ft.border.all(1, "#86EFAC")
        else:
            lbl_pill_caja.value = "Caja Cerrada"
            lbl_pill_caja.color = "#B45309"
            ico_pill_caja.name = ft.icons.LOCK_CLOCK
            ico_pill_caja.color = "#B45309"
            pill_caja.bgcolor = "#FEF3C7"
            pill_caja.border = ft.border.all(1, "#FCD34D")

        if actualizar_pagina:
            page.update()

    page.fn_actualizar_topbar = actualizar_topbar

    def actualizar_nombre_negocio_ui(nuevo_nombre: str):
        nom_upper = (nuevo_nombre or "LIKIO STORE").strip().upper()
        lbl_nombre_tienda_menu.value = nom_upper
        lbl_nombre_tienda_login.value = nom_upper
        page.title = f"{nom_upper} - Sistema de Gestión{sufijo_modo}"
        actualizar_topbar(consultar_caja=False, actualizar_pagina=False)
        page.update()

    def _al_cambiar_estado_caja():
        vista_pos.verificar_estado_caja(actualizar_pagina=False)
        actualizar_topbar(consultar_caja=False, actualizar_pagina=True)

    vista_cajas = CajasView(
        page,
        fn_solicitar_password=solicitar_password,
        fn_al_cambiar_estado_caja=_al_cambiar_estado_caja,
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
    page.fn_mostrar_aviso_suscripcion = mostrar_aviso_suscripcion
    vista_config = ConfigView(
        page,
        fn_actualizar_nombre_negocio=actualizar_nombre_negocio_ui,
        fn_preview_aviso=lambda: mostrar_aviso_suscripcion(page, forzar_preview=True),
    )

    # Mapa de enrutamiento de vistas
    vistas = {
        "Ventas": vista_pos,
        "Cajas": vista_cajas,
        "Inventario": vista_inventario,
        "Compras / Ingresos": vista_compras,
        "Reportes": vista_reportes,
        "Configuración": vista_config
    }

    botones_menu = {}

    def actualizar_sidebar_activo(nombre_activo: str):
        estado_nav["vista_actual"] = nombre_activo
        for nom_item, ctrl_item in botones_menu.items():
            activo = (nom_item == nombre_activo)
            ctrl_item.bgcolor = theme.SIDEBAR_ACTIVE if activo else ft.colors.TRANSPARENT
            icono_ctrl = ctrl_item.content.controls[0]
            texto_ctrl = ctrl_item.content.controls[1]
            icono_ctrl.color = ft.colors.WHITE if activo else theme.SIDEBAR_INACTIVE
            texto_ctrl.color = ft.colors.WHITE if activo else theme.SIDEBAR_INACTIVE
            texto_ctrl.weight = ft.FontWeight.W_600 if activo else ft.FontWeight.W_500

    def volver_a_ventas():
        for nombre, vista in vistas.items():
            vista.visible = (nombre == "Ventas")
        actualizar_sidebar_activo("Ventas")
        vista_pos.cargar_categorias_dinamicas(forzar_bd=False)
        vista_pos.verificar_estado_caja(actualizar_pagina=False)
        actualizar_topbar("Ventas", consultar_caja=False, actualizar_pagina=False)
        page.update()

    def ir_a_aperturar_caja():
        DataManager.flush_tc_pendiente()
        for nombre, vista in vistas.items():
            vista.visible = (nombre == "Cajas")
        actualizar_sidebar_activo("Cajas")
        actualizar_topbar("Cajas", consultar_caja=True, actualizar_pagina=False)
        vista_cajas.ir_a_apertura_directa()
        page.update()

    def cargar_proforma_en_pos(id_pf):
        """Traslada una proforma desde Reportes al POS para editarla y convertirla en Nota de Venta."""
        DataManager.flush_tc_pendiente()
        for nombre, vista in vistas.items():
            vista.visible = (nombre == "Ventas")
        actualizar_sidebar_activo("Ventas")
        vista_pos.cargar_categorias_dinamicas(forzar_bd=False)
        vista_pos.verificar_estado_caja(actualizar_pagina=False)
        actualizar_topbar("Ventas", consultar_caja=False, actualizar_pagina=False)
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
        actualizar_sidebar_activo(nombre_boton)
        
        # Disparar actualización inicial según la vista seleccionada (usando caché en memoria para Ventas e Inventario)
        if nombre_boton == "Ventas":
            vista_pos.cargar_categorias_dinamicas(forzar_bd=False)
            vista_pos.verificar_estado_caja(actualizar_pagina=False)
            actualizar_topbar(nombre_boton, consultar_caja=False, actualizar_pagina=False)
        elif nombre_boton == "Inventario":
            vista_inventario.cargar_datos_inventario(recargar_bd=False, actualizar_ui=False)
            actualizar_topbar(nombre_boton, consultar_caja=True, actualizar_pagina=False)
        elif nombre_boton == "Compras / Ingresos":
            vista_compras.iniciar()
            actualizar_topbar(nombre_boton, consultar_caja=True, actualizar_pagina=False)
        elif nombre_boton == "Reportes":
            vista_reportes.refrescar_datos()
            actualizar_topbar(nombre_boton, consultar_caja=True, actualizar_pagina=False)
        elif nombre_boton == "Cajas":
            vista_cajas.refrescar_datos()
            actualizar_topbar(nombre_boton, consultar_caja=True, actualizar_pagina=False)
        elif nombre_boton == "Configuración":
            vista_config.iniciar()
            actualizar_topbar(nombre_boton, consultar_caja=True, actualizar_pagina=False)
        else:
            actualizar_topbar(nombre_boton, consultar_caja=True, actualizar_pagina=False)
            
        page.update()

    def aplicar_permisos_usuario():
        es_admin = (str(page.rol_usuario).strip().lower() == "admin") if getattr(page, 'rol_usuario', None) else False
        for boton in menu_lateral.content.controls:
            if hasattr(boton, 'data') and boton.data in ["Inventario", "Compras / Ingresos", "Reportes", "Cajas", "Configuración"]:
                boton.visible = es_admin

        if not es_admin:
            for nombre, vista in vistas.items():
                vista.visible = (nombre == "Ventas")
            actualizar_sidebar_activo("Ventas")
            actualizar_topbar("Ventas", consultar_caja=False, actualizar_pagina=False)
        else:
            actualizar_sidebar_activo(estado_nav["vista_actual"])
        page.update()

    # -------------------------------------------------------------
    # 4. MENÚ LATERAL Y NAVEGACIÓN
    # -------------------------------------------------------------
    def toggle_menu(e):
        menu_lateral.visible = not menu_lateral.visible
        page.update()

    def _on_hover_menu(e):
        nombre_item = e.control.data
        es_peligro = (nombre_item == "Cerrar Sesión")
        if not es_peligro and nombre_item == estado_nav["vista_actual"]:
            return
        e.control.bgcolor = theme.SIDEBAR_HOVER if e.data == "true" else ft.colors.TRANSPARENT
        try:
            e.control.update()
        except Exception:
            pass

    def crear_boton_menu(texto, icono, funcion_click, es_peligro=False):
        activo_ini = (not es_peligro and texto == estado_nav["vista_actual"])
        color_icono = theme.SIDEBAR_LOGOUT if es_peligro else (ft.colors.WHITE if activo_ini else theme.SIDEBAR_INACTIVE)
        color_texto = theme.SIDEBAR_LOGOUT if es_peligro else (ft.colors.WHITE if activo_ini else theme.SIDEBAR_INACTIVE)

        ctrl_btn = ft.Container(
            content=ft.Row(
                controls=[
                    ft.Icon(icono, color=color_icono, size=20),
                    ft.Text(
                        texto,
                        color=color_texto,
                        weight=ft.FontWeight.W_600 if activo_ini else ft.FontWeight.W_500,
                        size=14,
                        max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS,
                        expand=True,
                    ),
                ],
                spacing=12,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            padding=ft.padding.symmetric(horizontal=14, vertical=11),
            bgcolor=theme.SIDEBAR_ACTIVE if activo_ini else ft.colors.TRANSPARENT,
            border_radius=10,
            ink=True,
            data=texto,
            on_click=funcion_click,
            on_hover=_on_hover_menu,
        )
        if not es_peligro:
            botones_menu[texto] = ctrl_btn
        return ctrl_btn

    menu_lateral = ft.Container(
        width=220,
        bgcolor=theme.SIDEBAR_BG,
        padding=ft.padding.symmetric(horizontal=14, vertical=18),
        content=ft.Column([
            ft.Container(
                content=ft.Row([
                    ft.Icon(ft.icons.LOCAL_BAR, color=theme.SKY_ACCENT, size=26),
                    lbl_nombre_tienda_menu
                ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                padding=ft.padding.symmetric(horizontal=6, vertical=6),
                margin=ft.margin.only(bottom=8)
            ),
            ft.Divider(color="#1E293B", height=14),
            
            crear_boton_menu("Ventas", ft.icons.POINT_OF_SALE_ROUNDED, cambiar_vista),
            crear_boton_menu("Cajas", ft.icons.ACCOUNT_BALANCE_WALLET_ROUNDED, cambiar_vista),
            crear_boton_menu("Inventario", ft.icons.INVENTORY_2_ROUNDED, cambiar_vista),
            crear_boton_menu("Compras / Ingresos", ft.icons.LOCAL_SHIPPING_OUTLINED, cambiar_vista),
            crear_boton_menu("Reportes", ft.icons.INSERT_CHART_OUTLINED, cambiar_vista),
            crear_boton_menu("Configuración", ft.icons.SETTINGS_OUTLINED, cambiar_vista),
            
            ft.Container(expand=True),
            ft.Divider(color="#1E293B", height=14),
            crear_boton_menu("Cerrar Sesión", ft.icons.EXIT_TO_APP_ROUNDED, lambda e: cerrar_sesion(e), es_peligro=True)
        ], spacing=4)
    )

    boton_hamburguesa = ft.IconButton(
        icon=ft.icons.MENU_ROUNDED,
        icon_size=22,
        icon_color=theme.TEXT_SECONDARY,
        tooltip="Mostrar / ocultar menú lateral",
        on_click=toggle_menu,
    )

    topbar_global = ft.Container(
        height=58,
        bgcolor=theme.CARD_BG,
        padding=ft.padding.symmetric(horizontal=24, vertical=0),
        border=ft.border.only(bottom=ft.border.BorderSide(1, theme.CARD_BORDER)),
        content=ft.Row([
            ft.Row([
                boton_hamburguesa,
                lbl_titulo_modulo,
            ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.Container(expand=True),
            ft.Row(
                [pill_tc, pill_cajero, pill_caja, pill_hora],
                spacing=8,
                scroll=ft.ScrollMode.AUTO,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        ], vertical_alignment=ft.CrossAxisAlignment.CENTER),
    )

    # -------------------------------------------------------------
    # 5. LAYOUT PRINCIPAL (DASHBOARD)
    # -------------------------------------------------------------
    contenedor_vistas = ft.Container(
        expand=True,
        bgcolor=theme.CANVAS_BG,
        padding=ft.padding.symmetric(horizontal=20, vertical=16),
        content=ft.Column([
            vista_pos,
            vista_cajas,
            vista_inventario,
            vista_compras,
            vista_reportes,
            vista_config
        ], expand=True, scroll=ft.ScrollMode.AUTO, spacing=0, tight=True),
    )

    area_derecha = ft.Column([
        topbar_global,
        contenedor_vistas,
    ], expand=True, spacing=0)

    vista_dashboard = ft.Row(
        [menu_lateral, area_derecha],
        visible=False,
        expand=True,
        spacing=0,
        vertical_alignment=ft.CrossAxisAlignment.STRETCH
    )

    # -------------------------------------------------------------
    # 6. GESTIÓN DE SESIÓN Y LOGIN
    # -------------------------------------------------------------
    def cerrar_sesion(e=None, mensaje_snackbar: str | None = None):
        _limpiar_storage_sesion(page)
        for _k_ses in ("fecha_login_pe", "aviso_suscripcion_mostrado"):
            try:
                page.session.remove(_k_ses)
            except Exception:
                pass
        try:
            for ctrl_ov in list(page.overlay):
                if isinstance(ctrl_ov, ft.AlertDialog) and getattr(ctrl_ov, "open", False):
                    page.close(ctrl_ov)
        except Exception:
            pass

        page.rol_usuario = None
        page.nombre_usuario = None
        page.id_usuario = None
        input_usuario.value = ""
        input_password.value = ""
        vista_dashboard.visible = False
        vista_login.visible = True
        page.update()
        if mensaje_snackbar:
            page.open(
                ft.SnackBar(
                    ft.Text(mensaje_snackbar, color=ft.colors.WHITE),
                    bgcolor=theme.DARK,
                    duration=6000,
                )
            )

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

        ahora_pe = _ahora_pe()
        fecha_login_pe = ahora_pe.strftime("%Y-%m-%d")
        page.id_usuario = int(datos_usuario[0])
        page.nombre_usuario = (datos_usuario[1] or "").strip()
        page.rol_usuario = (datos_usuario[2] or "").strip().lower()
        _limpiar_storage_sesion(page)
        page.client_storage.set("session_token", crear_token_sesion(page.id_usuario))
        page.client_storage.set("fecha_login_pe", fecha_login_pe)
        try:
            page.session.set("fecha_login_pe", fecha_login_pe)
            page.session.set("aviso_suscripcion_mostrado", False)
        except Exception:
            pass

        btn_login.disabled = False
        btn_login.text = "Iniciar Sesión"
        vista_login.visible = False
        vista_dashboard.visible = True
        aplicar_permisos_usuario()
        vista_cajas.actualizar_estado_turno_ui(actualizar_pagina=False)
        vista_pos.verificar_estado_caja(actualizar_pagina=False)
        actualizar_topbar(estado_nav["vista_actual"], consultar_caja=False, actualizar_pagina=True)
        mostrar_aviso_suscripcion(page, forzar_preview=False)

    btn_login = ft.ElevatedButton(
        "Iniciar Sesión",
        icon=ft.icons.LOGIN_ROUNDED,
        style=ft.ButtonStyle(
            bgcolor=theme.PRIMARY,
            color=ft.colors.WHITE,
            elevation=0,
            shape=ft.RoundedRectangleBorder(radius=8)
        ),
        width=320,
        height=48,
        on_click=iniciar_sesion
    )

    tarjeta_login = ft.Container(
        padding=ft.padding.only(left=40, right=40, top=42, bottom=42),
        bgcolor=theme.CARD_BG,
        border_radius=16,
        border=ft.border.all(1, theme.CARD_BORDER),
        shadow=theme.card_shadow(),
        content=ft.Column([
            ft.Icon(ft.icons.LOCAL_BAR, size=56, color=theme.SKY_ACCENT),
            lbl_nombre_tienda_login,
            ft.Text("Ingresa tus credenciales para continuar", color=theme.TEXT_MUTED, size=13),
            ft.Divider(color=ft.colors.TRANSPARENT, height=18),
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
        bgcolor=theme.CANVAS_BG
    )

    # -------------------------------------------------------------
    # 7. VERIFICACIÓN DE SESIÓN PERSISTENTE (HMAC + BD REAL) Y MONTAJE FINAL
    # -------------------------------------------------------------
    token_guardado = None
    fecha_login_storage = None
    try:
        token_guardado = page.client_storage.get("session_token")
        fecha_login_storage = page.client_storage.get("fecha_login_pe")
    except Exception:
        token_guardado = None
        fecha_login_storage = None

    hoy_pe_str = _ahora_pe().strftime("%Y-%m-%d")
    id_sesion = verificar_token_sesion(token_guardado) if token_guardado else None
    sesion_expirada_jornada = False
    if id_sesion is not None and fecha_login_storage != hoy_pe_str:
        sesion_expirada_jornada = True
        id_sesion = None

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
        try:
            page.session.set("fecha_login_pe", hoy_pe_str)
        except Exception:
            pass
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
        actualizar_topbar(estado_nav["vista_actual"], consultar_caja=False, actualizar_pagina=False)
    else:
        _limpiar_storage_sesion(page)
        page.id_usuario = None
        page.nombre_usuario = None
        page.rol_usuario = None
        vista_login.visible = True
        vista_dashboard.visible = False

    # Montaje de las interfaces raíz
    page.add(vista_login, vista_dashboard)

    if sesion_expirada_jornada:
        page.open(
            ft.SnackBar(
                ft.Text(
                    "La jornada diaria finalizó (00:00). Por favor, inicia sesión nuevamente.",
                    color=ft.colors.WHITE,
                ),
                bgcolor=theme.DARK,
                duration=6000,
            )
        )

    # Vigilante liviano cada 60s para cierre automático al cambio de día 00:00 UTC-5
    ev_fin_pagina = threading.Event()
    _prev_on_disconnect = page.on_disconnect

    def _al_desconectar_pagina(ev):
        ev_fin_pagina.set()
        if callable(_prev_on_disconnect):
            try:
                _prev_on_disconnect(ev)
            except Exception:
                pass

    page.on_disconnect = _al_desconectar_pagina

    def _vigilar_jornada_diaria():
        errores_seguidos = 0
        while not ev_fin_pagina.wait(60):
            try:
                if getattr(page, "id_usuario", None) is None or not vista_dashboard.visible:
                    errores_seguidos = 0
                    continue
                ahora_pe = _ahora_pe()
                hoy_pe = ahora_pe.strftime("%Y-%m-%d")
                fecha_sesion = None
                try:
                    fecha_sesion = page.session.get("fecha_login_pe")
                except Exception:
                    fecha_sesion = None
                if fecha_sesion and hoy_pe != fecha_sesion:
                    cerrar_sesion(
                        None,
                        mensaje_snackbar="La jornada diaria finalizó (00:00). Por favor, inicia sesión nuevamente.",
                    )
                else:
                    lbl_pill_hora.value = ahora_pe.strftime("%d/%m/%Y %H:%M")
                    page.update()
                errores_seguidos = 0
            except Exception:
                errores_seguidos += 1
                if errores_seguidos >= 3:
                    break

    threading.Thread(
        target=_vigilar_jornada_diaria,
        name="JornadaDiariaMonitor",
        daemon=True,
    ).start()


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