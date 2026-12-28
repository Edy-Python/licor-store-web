import logging
import os
import secrets
import flet as ft
import pandas as pd
from database import obtener_cursor, asegurar_columnas_calculadora_productos
from time_service import ahora_local
import ui_theme as ui
from .pos_view import DataManager

logger = logging.getLogger("likio.inventario")


def _calcular_utilidad_margen(precio: float, costo_total: float) -> tuple[float, float, str] | None:
    """
    Calcula utilidad (`precio - costo_total`) y margen (`(utilidad / costo_total) * 100`)
    en precisión completa en memoria, redondeando a 2 decimales y 1 decimal en `%`
    únicamente al formatear el texto final.
    """
    precio_f = float(precio or 0.0)
    costo_f = float(costo_total or 0.0)
    if precio_f <= 0.0 or costo_f <= 0.0:
        return None
    utilidad = precio_f - costo_f
    margen_pct = (utilidad / costo_f) * 100.0
    util_fmt = 0.0 if abs(utilidad) < 1e-9 else utilidad
    marg_fmt = 0.0 if abs(margen_pct) < 1e-9 else margen_pct
    sig_u = "+" if util_fmt >= 0.0 else ""
    sig_m = "+" if marg_fmt >= 0.0 else ""
    texto = f"{sig_u}{util_fmt:.2f} ({sig_m}{marg_fmt:.1f}%)"
    return utilidad, margen_pct, texto


class InventarioView(ft.Container):
    def __init__(self, page: ft.Page, fn_solicitar_password, fn_recargar_categorias_pos=None):
        super().__init__()
        self.page = page
        self.fn_solicitar_password = fn_solicitar_password
        self.fn_recargar_categorias_pos = fn_recargar_categorias_pos
        self.visible = False

        # Estilos de contenedor principal
        self.padding = 4
        self.bgcolor = ui.CANVAS_BG
        self.border_radius = 0
        self.border = None
        self.shadow = None

        # Diccionario de estilo unificado para inputs (evita duplicar dense o height)
        self.estilo_input = dict(ui.INPUT_STYLE)

        self.opciones_cat_default = [
            "WHISKY", "WHISKEY", "RON", "HIELO", "CIGARRO", "GOLOSINA", "PISCO",
            "VINO", "LICOR", "TEQUILA", "CREMA", "GIN", "VODKA", "VERMOUTH",
            "BRANDY", "COGNAC", "ESPUMANTE", "CHAMPAGNE", "MEZCAL", "CERVEZA",
            "RTD", "AGUA", "GASEOSA", "ENERGIZANTE", "AGUA TÓNICA", "GINGER ALE", "JUGO"
        ]
        self.opciones_cat = list(self.opciones_cat_default)

        # Estado Multisede Dinámico (hasta 3 almacenes), Pestaña Activa y Traslados Masivos
        self.id_almacen_principal = 1
        self.id_polvos_rosados = 2
        self.lista_almacenes = []
        self.almacen_vista_actual = "GLOBAL"  # "GLOBAL" o str(id_almacen)
        self.catalogo_busqueda_traslado = []
        self.mapa_stock_sedes = {}
        self.producto_traslado_sel = None
        self.prod_desglose_actual = None

        # Carrito para Traslados Masivos y estado para Recepción con Excepciones
        self.carrito_traslado = []
        self.lote_recepcion_actual = None
        self.controles_recepcion_lote = []
        self._almacenes_inicializados = False
        self._sedes_cargadas_bd = False
        self._transito_cargado_bd = False
        self._cache_traslados_sedes = ({}, {}, {})
        self.pagina_actual = 1
        self.items_por_pagina = 45
        self._filtro_stock_rapido = "TODOS"

        self.file_picker_excel = ft.FilePicker(on_result=self.procesar_excel)
        self.page.overlay.append(self.file_picker_excel)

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
        self._cargar_categorias_bd(forzar_bd=False)

    def mostrar_mensaje(self, texto: str, bgcolor=ft.colors.BLUE_700, actualizar: bool = True):
        self.snackbar.content = ft.Text(texto, color=ft.colors.WHITE, weight=ft.FontWeight.BOLD)
        self.snackbar.bgcolor = bgcolor
        self.snackbar.open = True
        if actualizar:
            self.page.update()

    def tiene_permiso(self):
        if getattr(self.page, "rol_usuario", None) != "admin":
            self.mostrar_mensaje("Acceso denegado: Solo el administrador puede modificar.", ft.colors.RED)
            return False
        return True

    def _notificar_actualizacion_cache_pos(self):
        """Refresca el caché en memoria de productos/categorías y sincroniza la vista POS sin duplicar consultas SQL."""
        DataManager.recargar_productos()
        DataManager.recargar_categorias()
        if self.fn_recargar_categorias_pos:
            self.fn_recargar_categorias_pos()

    # ── GESTIÓN DINÁMICA DE CATEGORÍAS EN BASE DE DATOS (`categorias`) ──
    def _cargar_categorias_bd(self, forzar_bd: bool = True):
        """Sincroniza self.opciones_cat con la tabla `categorias` y el caché en memoria."""
        try:
            categorias_mem = DataManager.obtener_categorias()
            if not forzar_bd and categorias_mem:
                cats_limpias = [str(c).strip().upper() for c in categorias_mem if str(c).strip()]
            else:
                with obtener_cursor(commit=True) as cursor:
                    cursor.execute("SELECT nombre FROM categorias ORDER BY nombre ASC")
                    filas = cursor.fetchall()

                    if not filas:
                        for cat_def in self.opciones_cat_default:
                            cursor.execute(
                                "INSERT IGNORE INTO categorias (nombre, color_hex) VALUES (%s, %s)",
                                (cat_def, "#64748B")
                            )
                        cursor.execute("SELECT nombre FROM categorias ORDER BY nombre ASC")
                        filas = cursor.fetchall()

                cats_limpias = []
                for f in filas:
                    nom_c = str(f[0] or "").strip().upper()
                    if nom_c and nom_c not in cats_limpias:
                        cats_limpias.append(nom_c)

            if cats_limpias:
                self.opciones_cat = cats_limpias
                DataManager.establecer_categorias(cats_limpias)

            if hasattr(self, "filtro_cat_inv"):
                val_actual_filtro = self.filtro_cat_inv.value
                opciones_filtro = ["TODAS", "SOLO STOCK BAJO (<= 10)"] + self.opciones_cat
                self.filtro_cat_inv.options = [ft.dropdown.Option(c) for c in opciones_filtro]
                self.filtro_cat_inv.value = val_actual_filtro if val_actual_filtro in opciones_filtro else "TODAS"
        except Exception as ex:
            print(f"Aviso sincronizando categorías desde BD: {ex}")

    def agregar_categoria_bd(self, nombre_nueva: str, dropdown_objetivo: ft.Dropdown, input_nueva: ft.TextField, contenedor_nueva: ft.Container = None):
        if not self.tiene_permiso():
            return
        nom_limpio = (nombre_nueva or "").strip().upper()
        if not nom_limpio:
            self.mostrar_mensaje("⚠️ Escribe el nombre de la nueva categoría.", ft.colors.RED)
            return

        try:
            with obtener_cursor(commit=True) as cursor:
                cursor.execute("SELECT id FROM categorias WHERE UPPER(TRIM(nombre)) = %s", (nom_limpio,))
                existe = cursor.fetchone()
                if existe:
                    self.mostrar_mensaje(f"ℹ️ La categoría '{nom_limpio}' ya existe.", ft.colors.ORANGE_700)
                else:
                    cursor.execute(
                        "INSERT INTO categorias (nombre, color_hex) VALUES (%s, %s)",
                        (nom_limpio, "#64748B")
                    )

            self._cargar_categorias_bd()
            dropdown_objetivo.options = [ft.dropdown.Option(c) for c in self.opciones_cat]
            dropdown_objetivo.value = nom_limpio
            input_nueva.value = ""
            if contenedor_nueva is not None:
                contenedor_nueva.visible = False

            if self.fn_recargar_categorias_pos:
                self.fn_recargar_categorias_pos()

            self.mostrar_mensaje(f"✅ Categoría '{nom_limpio}' guardada en la base de datos.", ft.colors.GREEN)
        except Exception as ex:
            self.mostrar_mensaje(f"❌ Error al agregar categoría: {ex}", ft.colors.RED)

    def eliminar_categoria_bd(self, dropdown_objetivo: ft.Dropdown):
        if not self.tiene_permiso():
            return
        cat_sel = (dropdown_objetivo.value or "").strip().upper()
        if not cat_sel:
            self.mostrar_mensaje("⚠️ Selecciona primero en el desplegable la categoría que deseas eliminar.", ft.colors.RED)
            return

        try:
            with obtener_cursor(commit=True) as cursor:
                cursor.execute("DELETE FROM categorias WHERE UPPER(TRIM(nombre)) = %s", (cat_sel,))

            if cat_sel in self.opciones_cat:
                self.opciones_cat.remove(cat_sel)
            self._cargar_categorias_bd()

            dropdown_objetivo.options = [ft.dropdown.Option(c) for c in self.opciones_cat]
            dropdown_objetivo.value = self.opciones_cat[0] if self.opciones_cat else None

            if self.fn_recargar_categorias_pos:
                self.fn_recargar_categorias_pos()

            self.mostrar_mensaje(f"🗑️ Categoría '{cat_sel}' eliminada de la base de datos.", ft.colors.ORANGE_800)
        except Exception as ex:
            self.mostrar_mensaje(f"❌ Error al eliminar categoría: {ex}", ft.colors.RED)

    # ── GESTIÓN DE SEDES DINÁMICAS, PESTAÑAS POR ALMACÉN Y MIGRACIÓN DE LOTES ──
    def _asegurar_almacenes_base(self, forzar_bd: bool = False):
        try:
            if self._almacenes_inicializados and self.lista_almacenes and not forzar_bd:
                self._construir_selector_almacenes_ui()
                return

            almacenes_mem = DataManager.obtener_almacenes()
            if not forzar_bd and len(almacenes_mem) >= 2:
                almacenes = [
                    (a["id"], a["nombre"], a["direccion"], a["tipo"])
                    for a in almacenes_mem
                ]
            else:
                with obtener_cursor(commit=True) as cursor:
                    cursor.execute("SELECT id, nombre, direccion, tipo FROM almacenes ORDER BY id ASC")
                    almacenes = cursor.fetchall()

                    if not almacenes:
                        cursor.execute(
                            "INSERT INTO almacenes (nombre, direccion, tipo) VALUES (%s, %s, %s)",
                            ("Almacén Principal", "Tacna", "Principal")
                        )
                        cursor.execute(
                            "INSERT INTO almacenes (nombre, direccion, tipo) VALUES (%s, %s, %s)",
                            ("Tienda Polvos Rosados", "Tacna", "Sucursal")
                        )
                        cursor.execute("SELECT id, nombre, direccion, tipo FROM almacenes ORDER BY id ASC")
                        almacenes = cursor.fetchall()
                    elif len(almacenes) == 1:
                        nom_unico = (almacenes[0][1] or "").lower()
                        if "polvos" in nom_unico:
                            cursor.execute(
                                "INSERT INTO almacenes (nombre, direccion, tipo) VALUES (%s, %s, %s)",
                                ("Almacén Principal", "Tacna", "Principal")
                            )
                        else:
                            cursor.execute(
                                "INSERT INTO almacenes (nombre, direccion, tipo) VALUES (%s, %s, %s)",
                                ("Tienda Polvos Rosados", "Tacna", "Sucursal")
                            )
                        cursor.execute("SELECT id, nombre, direccion, tipo FROM almacenes ORDER BY id ASC")
                        almacenes = cursor.fetchall()

            self.lista_almacenes = almacenes[:3]
            DataManager.establecer_almacenes([
                {"id": int(a[0]), "nombre": str(a[1] or ""), "direccion": str(a[2] or ""), "tipo": str(a[3] or "")}
                for a in self.lista_almacenes
            ])
            self._almacenes_inicializados = True

            id_prin = None
            id_polv = None
            for a in self.lista_almacenes:
                nom_low = (a[1] or "").lower()
                if "principal" in nom_low and id_prin is None:
                    id_prin = int(a[0])
                elif ("polvos" in nom_low or "tienda" in nom_low or "rosados" in nom_low) and id_polv is None:
                    id_polv = int(a[0])

            if id_prin is None and len(self.lista_almacenes) >= 1:
                id_prin = int(self.lista_almacenes[0][0])
            if id_polv is None and len(self.lista_almacenes) >= 2:
                for a in self.lista_almacenes:
                    if int(a[0]) != id_prin:
                        id_polv = int(a[0])
                        break

            self.id_almacen_principal = id_prin or 1
            self.id_polvos_rosados = id_polv or 2

            self.dropdown_origen_traslado.options = [
                ft.dropdown.Option(key=str(a[0]), text=str(a[1]))
                for a in self.lista_almacenes
            ]
            self.dropdown_destino_traslado.options = [
                ft.dropdown.Option(key=str(a[0]), text=str(a[1]))
                for a in self.lista_almacenes
            ]
            if not self.dropdown_origen_traslado.value:
                self.dropdown_origen_traslado.value = str(self.id_almacen_principal)
            if not self.dropdown_destino_traslado.value or self.dropdown_destino_traslado.value == self.dropdown_origen_traslado.value:
                self.dropdown_destino_traslado.value = str(self.id_polvos_rosados)

            self._construir_selector_almacenes_ui()
        except Exception as ex:
            print(f"Aviso asegurando almacenes base: {ex}")

    def _estilo_pestana_almacen(self, activo: bool) -> ft.ButtonStyle:
        if activo:
            return ft.ButtonStyle(
                bgcolor=ui.DARK,
                color=ft.colors.WHITE,
                elevation=0,
                side=ft.BorderSide(1, ui.DARK),
                shape=ft.RoundedRectangleBorder(radius=20),
                padding=ft.padding.symmetric(horizontal=14, vertical=8)
            )
        return ft.ButtonStyle(
            bgcolor=ui.CARD_BG,
            color=ui.TEXT_SECONDARY,
            elevation=0,
            side=ft.BorderSide(1, ui.CARD_BORDER),
            shape=ft.RoundedRectangleBorder(radius=20),
            padding=ft.padding.symmetric(horizontal=14, vertical=8)
        )

    def _estilo_pill_stock(self, activo: bool) -> ft.ButtonStyle:
        if activo:
            return ft.ButtonStyle(
                bgcolor=ui.DARK,
                color=ft.colors.WHITE,
                elevation=0,
                side=ft.BorderSide(1, ui.DARK),
                shape=ft.RoundedRectangleBorder(radius=8),
                padding=ft.padding.symmetric(horizontal=11, vertical=8)
            )
        return ft.ButtonStyle(
            bgcolor=ui.CARD_BG,
            color=ui.TEXT_SECONDARY,
            elevation=0,
            side=ft.BorderSide(1, ui.CARD_BORDER),
            shape=ft.RoundedRectangleBorder(radius=8),
            padding=ft.padding.symmetric(horizontal=11, vertical=8)
        )

    def _seleccionar_pill_stock(self, clave_stock: str):
        self._filtro_stock_rapido = clave_stock
        if clave_stock == "TODOS" and hasattr(self, "filtro_cat_inv") and self.filtro_cat_inv.value == "SOLO STOCK BAJO (<= 10)":
            self.filtro_cat_inv.value = "TODAS"
        elif clave_stock in ("AGOTADOS", "CON_STOCK") and hasattr(self, "filtro_cat_inv") and self.filtro_cat_inv.value == "SOLO STOCK BAJO (<= 10)":
            self.filtro_cat_inv.value = "TODAS"
        self.pagina_actual = 1
        self.filtrar_tabla_inventario_memoria(actualizar_ui=True, reiniciar_pagina=False)

    def _actualizar_estilos_pills_stock(self):
        if not hasattr(self, "_pills_stock_btns"):
            return
        cat_val = getattr(self, "filtro_cat_inv", None)
        cat_txt = cat_val.value if cat_val else "TODAS"
        clave_activa = "BAJO" if cat_txt == "SOLO STOCK BAJO (<= 10)" else self._filtro_stock_rapido
        for clave, btn in self._pills_stock_btns.items():
            btn.style = self._estilo_pill_stock(clave == clave_activa)

    def _actualizar_kpis_memoria(self):
        if not hasattr(self, "lbl_kpi_total_prod"):
            return
        productos = DataManager.obtener_productos()
        es_vista_global = (self.almacen_vista_actual == "GLOBAL")
        id_alm_filtro = int(self.almacen_vista_actual) if not es_vista_global and str(self.almacen_vista_actual).isdigit() else None
        tc_act = float(getattr(DataManager, "tc_actual", 3.75) or 3.75)

        total_prod = len(productos)
        bajo_stock = 0
        agotados = 0
        valor_pen = 0.0

        for p in productos:
            if es_vista_global or id_alm_filtro is None:
                st = int(p.get("stock", 0) or 0)
            else:
                desg = self.mapa_stock_sedes.get(p["id_producto"], {})
                info_s = desg.get("por_almacen", {}).get(id_alm_filtro)
                st = int(info_s["stock"]) if info_s else 0

            if st <= 0:
                agotados += 1
            elif st <= 10:
                bajo_stock += 1

            if st > 0:
                c_pen = float(p.get("costo_uni_pen", 0.0) or 0.0)
                c_usd = float(p.get("costo_uni_usd", 0.0) or 0.0)
                costo_eff = c_pen if c_pen > 0 else (c_usd * tc_act if c_usd > 0 else 0.0)
                valor_pen += st * costo_eff

        valor_usd = (valor_pen / tc_act) if tc_act > 0 else 0.0
        self.lbl_kpi_total_prod.value = f"{total_prod:,}"
        self.lbl_kpi_bajo_stock.value = f"{bajo_stock:,}"
        self.lbl_kpi_agotados.value = f"{agotados:,}"
        self.lbl_kpi_valor_pen.value = f"S/ {valor_pen:,.2f}"
        self.lbl_kpi_valor_usd.value = f"($ {valor_usd:,.0f})"

    def _construir_selector_almacenes_ui(self):
        if not hasattr(self, "fila_selector_almacenes"):
            return

        botones = [
            ft.OutlinedButton(
                "Todos los Almacenes (Global)",
                icon=ft.icons.PUBLIC,
                data="GLOBAL",
                height=38,
                style=self._estilo_pestana_almacen(self.almacen_vista_actual == "GLOBAL"),
                on_click=self.cambiar_vista_almacen
            )
        ]

        iconos_sedes = [ft.icons.WAREHOUSE_OUTLINED, ft.icons.STOREFRONT_OUTLINED, ft.icons.DOMAIN_OUTLINED]
        for idx, a in enumerate(self.lista_almacenes[:3]):
            clave_alm = str(a[0])
            nom_alm = str(a[1])
            botones.append(
                ft.OutlinedButton(
                    nom_alm,
                    icon=iconos_sedes[idx % len(iconos_sedes)],
                    data=clave_alm,
                    height=38,
                    style=self._estilo_pestana_almacen(self.almacen_vista_actual == clave_alm),
                    on_click=self.cambiar_vista_almacen
                )
            )

        self.fila_selector_almacenes.controls = botones

    def cambiar_vista_almacen(self, e):
        """Cambia la pestaña de almacén y filtra en memoria sin consultar MySQL."""
        nueva_vista = e.control.data or "GLOBAL"
        self.almacen_vista_actual = nueva_vista

        if nueva_vista == "GLOBAL":
            self.lbl_header_stock.value = "Stock Total"
        else:
            nom_sede = "Stock Sede"
            for a in self.lista_almacenes:
                if str(a[0]) == str(nueva_vista):
                    nom_sede = f"Stock ({a[1]})"
                    break
            self.lbl_header_stock.value = nom_sede

        self._construir_selector_almacenes_ui()
        self.pagina_actual = 1
        self.filtrar_tabla_inventario_memoria(actualizar_ui=True, reiniciar_pagina=False)

    def _calcular_stock_por_sede_memoria(self, consultar_bd: bool = True):
        """
        Calcula el desglose de stock por almacén utilizando DataManager.productos en memoria
        y la agregación de traslados (reutilizando caché cuando consultar_bd=False).
        """
        if not consultar_bd and self._sedes_cargadas_bd:
            recibidos_por_alm, salidos_por_alm, en_transito_por_prod = self._cache_traslados_sedes
        else:
            recibidos_por_alm = {}
            salidos_por_alm = {}
            en_transito_por_prod = {}

            try:
                with obtener_cursor() as cursor:
                    cursor.execute("""
                        SELECT id_producto, id_almacen_origen, id_almacen_destino, estado, SUM(cantidad)
                        FROM traslados
                        GROUP BY id_producto, id_almacen_origen, id_almacen_destino, estado
                    """)
                    for id_p, id_orig, id_dest, est, suma_cant in cursor.fetchall():
                        id_p = int(id_p)
                        id_o = int(id_orig or 0)
                        id_d = int(id_dest or 0)
                        cant_val = int(suma_cant or 0)
                        est_up = str(est or "").strip().upper()

                        if est_up == "RECIBIDO":
                            recibidos_por_alm[(id_p, id_d)] = recibidos_por_alm.get((id_p, id_d), 0) + cant_val
                        if est_up in ("EN TRANSITO", "RECIBIDO", "EXTRAVIADO", "NO LLEGO", "NO LLEGÓ"):
                            salidos_por_alm[(id_p, id_o)] = salidos_por_alm.get((id_p, id_o), 0) + cant_val
                        if est_up == "EN TRANSITO":
                            en_transito_por_prod[id_p] = en_transito_por_prod.get(id_p, 0) + cant_val
                self._cache_traslados_sedes = (recibidos_por_alm, salidos_por_alm, en_transito_por_prod)
                self._sedes_cargadas_bd = True
            except Exception as ex:
                print(f"Aviso calculando desglose de traslados: {ex}")

        almacenes_activos = list(self.lista_almacenes[:3])
        self.mapa_stock_sedes = {}
        self.catalogo_busqueda_traslado = []

        for prod in DataManager.obtener_productos():
            id_p = prod["id_producto"]
            stock_total = max(0, int(prod["stock"]))
            por_almacen = {}
            suma_secundarios = 0
            restante = stock_total

            for a in almacenes_activos:
                id_a = int(a[0])
                if id_a == self.id_almacen_principal:
                    continue
                rec = recibidos_por_alm.get((id_p, id_a), 0)
                sal = salidos_por_alm.get((id_p, id_a), 0)
                neto_a = max(0, rec - sal)
                st_a = min(restante, neto_a)
                restante = max(0, restante - st_a)
                suma_secundarios += st_a
                por_almacen[id_a] = {
                    "id": id_a,
                    "nombre": str(a[1] or f"Almacén #{id_a}"),
                    "direccion": str(a[2] or "Tacna"),
                    "tipo": str(a[3] or "Sucursal"),
                    "stock": st_a
                }

            stock_principal = max(0, stock_total - suma_secundarios)
            nom_prin = "Almacén Principal"
            dir_prin = "Tacna"
            tipo_prin = "Principal"
            for a in almacenes_activos:
                if int(a[0]) == self.id_almacen_principal:
                    nom_prin = str(a[1] or "Almacén Principal")
                    dir_prin = str(a[2] or "Tacna")
                    tipo_prin = str(a[3] or "Principal")
                    break

            por_almacen[self.id_almacen_principal] = {
                "id": self.id_almacen_principal,
                "nombre": nom_prin,
                "direccion": dir_prin,
                "tipo": tipo_prin,
                "stock": stock_principal
            }

            lista_desglose = []
            for a in almacenes_activos:
                id_a = int(a[0])
                if id_a in por_almacen:
                    lista_desglose.append(por_almacen[id_a])

            st_polvos = por_almacen.get(self.id_polvos_rosados, {}).get("stock", 0)
            desglose_obj = {
                "principal": stock_principal,
                "polvos": st_polvos,
                "total": stock_total,
                "en_transito": en_transito_por_prod.get(id_p, 0),
                "por_almacen": por_almacen,
                "lista_almacenes": lista_desglose
            }
            self.mapa_stock_sedes[id_p] = desglose_obj
            self.catalogo_busqueda_traslado.append({
                "id": id_p,
                "nombre": prod["nombre"],
                "presentacion": prod["presentacion"],
                "stock_total": stock_total,
                "stock_principal": stock_principal,
                "stock_polvos": st_polvos,
                "por_almacen": por_almacen,
                "codigo_producto": prod["codigo_producto"],
                "codigo_barras": prod["codigo_barras"],
                "_search_blob": prod["_search_blob"]
            })

    def abrir_desglose_almacenes(self, id_prod: int, nombre_prod: str, pres_prod: str, stock_total: int):
        desglose = self.mapa_stock_sedes.get(id_prod)
        if not desglose:
            desglose = {
                "principal": stock_total,
                "polvos": 0,
                "total": stock_total,
                "en_transito": 0,
                "por_almacen": {},
                "lista_almacenes": [
                    {"id": a[0], "nombre": a[1], "direccion": a[2] or "Tacna", "tipo": a[3] or "Sede", "stock": stock_total if idx == 0 else 0}
                    for idx, a in enumerate(self.lista_almacenes[:3])
                ]
            }

        self.prod_desglose_actual = {
            "id": id_prod,
            "nombre": nombre_prod,
            "presentacion": pres_prod,
            "stock_total": desglose["total"],
            "stock_principal": desglose["principal"],
            "stock_polvos": desglose["polvos"],
            "por_almacen": desglose["por_almacen"]
        }

        self.lbl_titulo_desglose.value = f"{nombre_prod} ({pres_prod})"
        self.lbl_resumen_desglose.value = (
            f"Stock Total Disponible: {desglose['total']} uds"
            + (f"  |  🚚 En Tránsito: {desglose['en_transito']} uds" if desglose.get("en_transito", 0) > 0 else "")
        )

        tarjetas_sedes = []
        lista_sedes = desglose.get("lista_almacenes", [])[:3]
        col_md = 12 // max(1, len(lista_sedes))

        paleta = [
            {"bg": "#EFF6FF", "border": "#BFDBFE", "icon": ft.icons.WAREHOUSE_ROUNDED, "color": "#1D4ED8"},
            {"bg": "#F0FDF4", "border": "#BBF7D0", "icon": ft.icons.STOREFRONT_ROUNDED, "color": "#047857"},
            {"bg": "#FEF3C7", "border": "#FDE68A", "icon": ft.icons.DOMAIN_ROUNDED, "color": "#B45309"},
        ]

        for idx, info_alm in enumerate(lista_sedes):
            est = paleta[idx % len(paleta)]
            st_sede = int(info_alm.get("stock", 0))
            tarjetas_sedes.append(
                ft.Container(
                    col={"sm": 12, "md": col_md},
                    padding=16,
                    bgcolor=est["bg"],
                    border_radius=12,
                    border=ft.border.all(1.5, est["border"]),
                    content=ft.Column([
                        ft.Row([
                            ft.Icon(est["icon"], color=est["color"], size=22),
                            ft.Column([
                                ft.Text(str(info_alm["nombre"]), size=14, weight=ft.FontWeight.BOLD, color="#0F172A"),
                                ft.Text(f"{info_alm.get('tipo', 'Sede')} • {info_alm.get('direccion', 'Tacna')}", size=11, color="#64748B")
                            ], spacing=1, expand=True)
                        ], spacing=8),
                        ft.Divider(height=10, color=est["border"]),
                        ft.Row([
                            ft.Text("Stock disponible:", size=12, color="#475569"),
                            ft.Text(f"{st_sede} uds", size=20, weight=ft.FontWeight.W_800, color=est["color"])
                        ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN)
                    ], spacing=6, tight=True)
                )
            )

        self.fila_tarjetas_desglose.controls = tarjetas_sedes
        self.dialogo_desglose_almacenes.open = True
        self.page.update()

    def cerrar_desglose_almacenes(self, e=None):
        self.dialogo_desglose_almacenes.open = False
        self.page.update()

    def ir_a_traslado_desde_desglose(self, e=None):
        prod_sel = self.prod_desglose_actual
        self.dialogo_desglose_almacenes.open = False
        self.abrir_modal_traslado(prod_sel)

    def limpiar_busqueda_inventario(self, e=None):
        self.filtro_nom_inv.value = ""
        self.pagina_actual = 1
        self.filtrar_tabla_inventario_memoria(actualizar_ui=True, reiniciar_pagina=False)

    def cambiar_pagina_inventario(self, delta: int):
        self.pagina_actual = max(1, self.pagina_actual + delta)
        self.filtrar_tabla_inventario_memoria(actualizar_ui=True, reiniciar_pagina=False)

    def cargar_datos_inventario(self, recargar_bd: bool = False, actualizar_ui: bool = True):
        """
        Sincroniza la vista de inventario con el caché en memoria (DataManager) y recalcula
        el stock por sede. Solo vuelve a consultar MySQL cuando recargar_bd=True
        o cuando el caché aún no ha sido cargado (0 consultas SQL al navegar a la pestaña).
        """
        try:
            self._asegurar_almacenes_base(forzar_bd=recargar_bd)
            if recargar_bd or not DataManager.obtener_productos():
                DataManager.recargar_productos()
            if recargar_bd or not DataManager.obtener_categorias():
                self._cargar_categorias_bd(forzar_bd=True)
            else:
                self._cargar_categorias_bd(forzar_bd=False)

            consultar_sql_traslados = bool(recargar_bd or not self._sedes_cargadas_bd)
            self._calcular_stock_por_sede_memoria(consultar_bd=consultar_sql_traslados)
            if recargar_bd or not self._transito_cargado_bd:
                self.cargar_traslados_en_transito(actualizar_ui=False)
                self._transito_cargado_bd = True
            if recargar_bd and self.fn_recargar_categorias_pos:
                self.fn_recargar_categorias_pos()

            self.filtrar_tabla_inventario_memoria(actualizar_ui=actualizar_ui, reiniciar_pagina=False)
        except Exception as e:
            print(f"Error cargando inventario: {e}")
            self.mostrar_mensaje("Error cargando inventario.", ft.colors.RED)

    def filtrar_tabla_inventario_memoria(self, e=None, actualizar_ui: bool = True, reiniciar_pagina: bool = True):
        """
        Filtra sobre el 100 % del catálogo en memoria y renderiza de forma paginada (45 registros por página)
        para apertura y búsqueda instantáneas (0 consultas SELECT a MySQL).
        """
        if e is not None or reiniciar_pagina:
            self.pagina_actual = 1

        if e is not None and getattr(e, "control", None) is getattr(self, "filtro_cat_inv", None):
            if self.filtro_cat_inv.value == "SOLO STOCK BAJO (<= 10)":
                self._filtro_stock_rapido = "TODOS"

        self._actualizar_kpis_memoria()
        self._actualizar_estilos_pills_stock()

        cat = self.filtro_cat_inv.value
        nom_q = (self.filtro_nom_inv.value or "").strip().lower()
        tokens = nom_q.split() if nom_q else []

        es_vista_global = (self.almacen_vista_actual == "GLOBAL")
        id_alm_filtro = int(self.almacen_vista_actual) if not es_vista_global and str(self.almacen_vista_actual).isdigit() else None

        # Filtrar lista en memoria sobre copia superficial sincronizada (100 % del catálogo)
        productos_filtrados = []
        for p in DataManager.obtener_productos():
            if cat and cat not in ("TODAS", "SOLO STOCK BAJO (<= 10)"):
                if p["categoria"].upper() != cat.upper():
                    continue
            if tokens:
                blob = p["_search_blob"]
                if not all(t in blob for t in tokens):
                    continue
            if es_vista_global or id_alm_filtro is None:
                st_eval = p["stock"]
            else:
                desg_p = self.mapa_stock_sedes.get(p["id_producto"], {})
                info_s = desg_p.get("por_almacen", {}).get(id_alm_filtro)
                st_eval = int(info_s["stock"]) if info_s else 0
            if cat == "SOLO STOCK BAJO (<= 10)":
                if st_eval > 10:
                    continue
            elif self._filtro_stock_rapido == "BAJO":
                if st_eval <= 0 or st_eval > 10:
                    continue
            elif self._filtro_stock_rapido == "AGOTADOS":
                if st_eval > 0:
                    continue
            elif self._filtro_stock_rapido == "CON_STOCK":
                if st_eval <= 0:
                    continue
            productos_filtrados.append(p)

        # Ordenamiento en memoria
        if cat == "SOLO STOCK BAJO (<= 10)":
            productos_filtrados.sort(key=lambda x: (x["stock"], x["orden"], x["id_producto"]))
        else:
            productos_filtrados.sort(key=lambda x: (x["orden"], x["id_producto"]))

        total_filtrados = len(productos_filtrados)
        if total_filtrados == 0:
            self.pagina_actual = 1
            total_paginas = 1
            lote_pagina = []
        else:
            total_paginas = max(1, (total_filtrados + self.items_por_pagina - 1) // self.items_por_pagina)
            if self.pagina_actual > total_paginas:
                self.pagina_actual = total_paginas
            if self.pagina_actual < 1:
                self.pagina_actual = 1
            inicio_idx = (self.pagina_actual - 1) * self.items_por_pagina
            fin_idx = inicio_idx + self.items_por_pagina
            lote_pagina = productos_filtrados[inicio_idx:fin_idx]

        estilo_accion_compacta = ft.ButtonStyle(padding=ft.padding.all(4))
        nuevas_filas = []
        for prod in lote_pagina:
            id_real = prod["id_producto"]
            nombre_prod = prod["nombre"]
            pres_prod = prod["presentacion"]
            sku_prod = str(prod.get("codigo_producto") or "").strip() or "—"
            cat_prod = str(prod.get("categoria") or "").strip() or "—"
            stock_global = prod["stock"]
            costo_pen = prod["costo_uni_pen"]
            costo_usd = prod["costo_uni_usd"]
            p_uni = prod["precio_uni_pen"]
            p_empaque = prod["precio_caja_pen"]
            ord_val = prod["orden"]
            cant_empaques_extra = len(prod.get("empaques", []))

            desglose = self.mapa_stock_sedes.get(
                id_real,
                {"principal": stock_global, "polvos": 0, "total": stock_global, "por_almacen": {}}
            )

            if es_vista_global or id_alm_filtro is None:
                stock_mostrar = stock_global
            else:
                info_sede = desglose.get("por_almacen", {}).get(id_alm_filtro)
                stock_mostrar = int(info_sede["stock"]) if info_sede else 0

            if cat == "SOLO STOCK BAJO (<= 10)" and stock_mostrar > 10:
                continue

            if stock_mostrar <= 0:
                color_stock = ui.DANGER_DARK
                pill_estado = ui.status_pill("Agotado", bg="#FEE2E2", fg="#B91C1C", border_color="#FCA5A5", size=11)
            elif stock_mostrar <= 10:
                color_stock = "#B45309"
                pill_estado = ui.status_pill("Stock Bajo", bg="#FEF3C7", fg="#B45309", border_color="#FCD34D", size=11)
            else:
                color_stock = ui.SUCCESS_DARK
                pill_estado = ui.status_pill("Disponible", bg="#DCFCE7", fg="#15803D", border_color="#86EFAC", size=11)

            celda_stock = ft.Text(
                f"{stock_mostrar} uds",
                color=color_stock,
                weight=ft.FontWeight.BOLD,
                size=12,
                no_wrap=True,
            )

            prod_info = {
                "id": id_real,
                "nombre": nombre_prod,
                "presentacion": pres_prod,
                "stock_total": stock_global,
                "stock_principal": desglose["principal"],
                "stock_polvos": desglose["polvos"],
                "por_almacen": desglose.get("por_almacen", {})
            }

            btn_almacenes = ft.IconButton(
                ft.icons.WAREHOUSE_OUTLINED,
                icon_color=ui.TEAL,
                icon_size=17,
                width=30,
                height=30,
                style=estilo_accion_compacta,
                tooltip="Ver desglose por almacén (Multisede)",
                on_click=lambda e, i=id_real, n=nombre_prod, pr=pres_prod, st=stock_global: self.abrir_desglose_almacenes(i, n, pr, st)
            )
            btn_trasladar = ft.IconButton(
                ft.icons.LOCAL_SHIPPING_OUTLINED,
                icon_color=ui.PRIMARY,
                icon_size=17,
                width=30,
                height=30,
                style=estilo_accion_compacta,
                tooltip="Agregar a Traslado Masivo",
                on_click=lambda e, p=prod_info: self.abrir_modal_traslado(p)
            )
            btn_ver = ft.IconButton(
                ft.icons.VISIBILITY_OUTLINED,
                icon_color=ui.SUCCESS_DARK,
                icon_size=17,
                width=30,
                height=30,
                style=estilo_accion_compacta,
                tooltip="Ver información del producto",
                on_click=lambda e, i=id_real: self.abrir_visualizador(i)
            )
            btn_kardex = ft.IconButton(
                ft.icons.HISTORY_EDU_OUTLINED,
                icon_color="#4F46E5",
                icon_size=17,
                width=30,
                height=30,
                style=estilo_accion_compacta,
                tooltip="Kardex",
                on_click=lambda e, i=id_real, n=nombre_prod: self.abrir_kardex(i, n)
            )
            btn_editar = ft.IconButton(
                ft.icons.EDIT_OUTLINED,
                icon_color=ui.PRIMARY,
                icon_size=17,
                width=30,
                height=30,
                style=estilo_accion_compacta,
                tooltip="Editar producto y empaques",
                on_click=lambda e, i=id_real: self.fn_solicitar_password(lambda: self.abrir_edicion(i))
            )
            btn_borrar = ft.IconButton(
                ft.icons.DELETE_OUTLINE,
                icon_color=ui.DANGER,
                icon_size=17,
                width=30,
                height=30,
                style=estilo_accion_compacta,
                tooltip="Eliminar",
                on_click=lambda e, i=id_real, n=nombre_prod: self.fn_solicitar_password(lambda: self.confirmar_eliminacion(i, n))
            )

            def cambiar_orden(ev, id_p=id_real):
                if not self.tiene_permiso():
                    return
                try:
                    nuevo_ord = int(ev.control.value.strip())
                    if nuevo_ord > 0:
                        self.reordenar_producto(id_p, nuevo_ord)
                        self._notificar_actualizacion_cache_pos()
                        self.filtrar_tabla_inventario_memoria(actualizar_ui=False)
                        self.mostrar_mensaje("✅ Posición actualizada", ft.colors.GREEN)
                except ValueError:
                    pass

            input_posicion = ft.TextField(
                value=str(ord_val),
                width=52,
                height=32,
                text_size=12,
                dense=True,
                border_radius=6,
                border_color=ui.CARD_BORDER,
                focused_border_color=ui.PRIMARY,
                bgcolor=ui.CARD_BG,
                text_align=ft.TextAlign.CENTER,
                content_padding=ft.padding.symmetric(horizontal=4, vertical=4),
                on_submit=cambiar_orden
            )

            txt_empaque_celda = f"S/ {p_empaque:.2f}" + (f" (+{cant_empaques_extra})" if cant_empaques_extra > 0 else "")

            nuevas_filas.append(ft.DataRow(cells=[
                ft.DataCell(ft.Container(width=54, alignment=ft.alignment.center_left, content=input_posicion)),
                ft.DataCell(ft.Container(
                    width=88,
                    content=ft.Text(sku_prod, color=ui.TEXT_MUTED, size=12, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)
                )),
                ft.DataCell(ft.Container(
                    width=195,
                    padding=ft.padding.symmetric(vertical=4, horizontal=2),
                    content=ft.Text(
                        nombre_prod,
                        color=ui.DANGER_DARK if stock_mostrar <= 0 else ui.TEXT_PRIMARY,
                        weight=ft.FontWeight.BOLD if stock_mostrar <= 0 else ft.FontWeight.W_600,
                        size=12,
                        max_lines=2,
                        overflow=ft.TextOverflow.ELLIPSIS
                    )
                )),
                ft.DataCell(ft.Container(
                    width=92,
                    content=ft.Text(cat_prod, color=ui.TEXT_SECONDARY, size=12, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)
                )),
                ft.DataCell(ft.Container(
                    width=88,
                    content=ft.Text(pres_prod, color=ui.TEXT_SECONDARY, size=12, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)
                )),
                ft.DataCell(ft.Container(width=82, alignment=ft.alignment.center_right, content=celda_stock)),
                ft.DataCell(ft.Container(
                    width=78,
                    alignment=ft.alignment.center_right,
                    content=ft.Text(f"S/ {costo_pen:.2f}", color=ui.TEXT_SECONDARY, weight=ft.FontWeight.W_600, size=12, no_wrap=True)
                )),
                ft.DataCell(ft.Container(
                    width=72,
                    alignment=ft.alignment.center_right,
                    content=ft.Text(f"$ {costo_usd:.2f}", color=ui.TEXT_SECONDARY, weight=ft.FontWeight.W_600, size=12, no_wrap=True)
                )),
                ft.DataCell(ft.Container(
                    width=80,
                    alignment=ft.alignment.center_right,
                    content=ft.Text(f"S/ {p_uni:.2f}", color=ui.TEXT_PRIMARY, weight=ft.FontWeight.W_600, size=12, no_wrap=True)
                )),
                ft.DataCell(ft.Container(
                    width=95,
                    alignment=ft.alignment.center_right,
                    content=ft.Text(txt_empaque_celda, color=ui.TEXT_PRIMARY, weight=ft.FontWeight.W_600, size=12, no_wrap=True)
                )),
                ft.DataCell(ft.Container(width=96, alignment=ft.alignment.center, content=pill_estado)),
                ft.DataCell(ft.Container(
                    width=192,
                    alignment=ft.alignment.center,
                    content=ft.Row(
                        [btn_almacenes, btn_trasladar, btn_ver, btn_kardex, btn_editar, btn_borrar],
                        spacing=2,
                        tight=True,
                        alignment=ft.MainAxisAlignment.CENTER
                    )
                ))
            ]))

        self.alerta_no_encontrado.visible = (total_filtrados == 0)
        self.tabla_inventario.rows = nuevas_filas
        if hasattr(self, "lbl_info_paginacion_inv"):
            if total_filtrados == 0:
                self.lbl_info_paginacion_inv.value = "Página 0 de 0 (0 productos)"
                self.btn_pag_anterior.disabled = True
                self.btn_pag_siguiente.disabled = True
            else:
                ini_mostrado = ((self.pagina_actual - 1) * self.items_por_pagina) + 1
                fin_mostrado = min(total_filtrados, self.pagina_actual * self.items_por_pagina)
                self.lbl_info_paginacion_inv.value = (
                    f"Página {self.pagina_actual} de {total_paginas}  •  Mostrando {ini_mostrado}–{fin_mostrado} de {total_filtrados} productos"
                )
                self.btn_pag_anterior.disabled = (self.pagina_actual <= 1)
                self.btn_pag_siguiente.disabled = (self.pagina_actual >= total_paginas)
        if actualizar_ui:
            self.page.update()

    # ── TRASLADOS MASIVOS (CARRITO) Y RECEPCIÓN CON EXCEPCIONES (MERMAS) ──
    def cargar_traslados_en_transito(self, actualizar_ui: bool = True):
        try:
            with obtener_cursor() as cursor:
                cursor.execute("""
                    SELECT t.id,
                           COALESCE(NULLIF(TRIM(t.codigo_lote), ''), CONCAT('IND-', t.id)) AS lote_key,
                           t.id_producto,
                           p.nombre,
                           p.presentacion,
                           t.id_almacen_origen,
                           COALESCE(ao.nombre, CONCAT('Almacén #', t.id_almacen_origen)) AS origen_nombre,
                           t.id_almacen_destino,
                           COALESCE(ad.nombre, CONCAT('Almacén #', t.id_almacen_destino)) AS destino_nombre,
                           t.cantidad,
                           t.estado,
                           t.fecha_salida
                    FROM traslados t
                    JOIN productos p ON t.id_producto = p.id_producto
                    LEFT JOIN almacenes ao ON t.id_almacen_origen = ao.id
                    LEFT JOIN almacenes ad ON t.id_almacen_destino = ad.id
                    WHERE t.estado = 'EN TRANSITO'
                    ORDER BY t.id DESC
                """)
                filas = cursor.fetchall()

            lotes_map = {}
            orden_lotes = []
            for fila in filas:
                (id_t, lote_key, id_prod, nom_prod, pres_prod,
                 id_orig, nom_orig, id_dest, nom_dest,
                 cant, estado, f_salida) = fila

                if lote_key not in lotes_map:
                    orden_lotes.append(lote_key)
                    lotes_map[lote_key] = {
                        "codigo_lote": lote_key,
                        "id_origen": int(id_orig or 0),
                        "origen_nombre": str(nom_orig),
                        "id_destino": int(id_dest or 0),
                        "destino_nombre": str(nom_dest),
                        "fecha_salida": str(f_salida)[:19] if f_salida else "-",
                        "total_unidades": 0,
                        "items": []
                    }

                lotes_map[lote_key]["total_unidades"] += int(cant or 0)
                lotes_map[lote_key]["items"].append({
                    "id_traslado": int(id_t),
                    "id_producto": int(id_prod),
                    "nombre": str(nom_prod),
                    "presentacion": str(pres_prod),
                    "cantidad": int(cant or 0)
                })

            total_lotes = len(orden_lotes)
            self.lbl_sin_transito.visible = (total_lotes == 0)
            self.badge_contador_transito.value = f"{total_lotes} lote(s) en tránsito ({len(filas)} ítem(s))"
            self.badge_contador_transito_container.bgcolor = "#FEF3C7" if total_lotes > 0 else ui.CANVAS_BG
            self.badge_contador_transito.color = "#B45309" if total_lotes > 0 else ui.TEXT_MUTED
            if hasattr(self, "btn_toggle_transito"):
                self.btn_toggle_transito.text = (
                    f"Traslados en Tránsito ({total_lotes})" if total_lotes > 0 else "Traslados en Tránsito"
                )

            nuevas_filas = []
            for lk in orden_lotes:
                lote = lotes_map[lk]
                cant_items = len(lote["items"])
                primeros_nombres = ", ".join(
                    f"{it['nombre']} (x{it['cantidad']})" for it in lote["items"][:2]
                )
                if cant_items > 2:
                    primeros_nombres += f" y {cant_items - 2} más..."

                chip_estado = ui.status_pill(
                    "En Camino",
                    bg="#FEF3C7",
                    fg="#B45309",
                    border_color="#FCD34D",
                    size=11
                )

                btn_revisar = ui.success_btn(
                    "Revisar y Recibir Lote",
                    icon=ft.icons.FACT_CHECK_OUTLINED,
                    height=34,
                    radius=8,
                    bgcolor=ui.SUCCESS_DARK,
                    on_click=lambda e, datos_lote=lote: self.abrir_modal_recepcion_lote(datos_lote)
                )

                nuevas_filas.append(
                    ft.DataRow(cells=[
                        ft.DataCell(ft.Text(lote["codigo_lote"], weight=ft.FontWeight.BOLD, size=12, color=ui.DARK)),
                        ft.DataCell(ft.Column([
                            ft.Text(f"{cant_items} producto(s) • {lote['total_unidades']} uds", size=12, weight=ft.FontWeight.BOLD, color=ui.TEXT_PRIMARY),
                            ft.Text(primeros_nombres, size=11, color=ui.TEXT_MUTED, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)
                        ], spacing=1, alignment=ft.MainAxisAlignment.CENTER)),
                        ft.DataCell(ft.Text(lote["origen_nombre"], size=12, color=ui.TEXT_SECONDARY)),
                        ft.DataCell(ft.Text(lote["destino_nombre"], size=12, weight=ft.FontWeight.W_600, color=ui.PRIMARY)),
                        ft.DataCell(ft.Text(f"{lote['total_unidades']} uds", size=12, weight=ft.FontWeight.BOLD, color=ui.TEXT_PRIMARY)),
                        ft.DataCell(ft.Text(lote["fecha_salida"], size=12, color=ui.TEXT_MUTED)),
                        ft.DataCell(chip_estado),
                        ft.DataCell(btn_revisar)
                    ])
                )

            self.tabla_en_transito.rows = nuevas_filas
            if actualizar_ui:
                self.page.update()
        except Exception as ex:
            print(f"Error cargando traslados en tránsito: {ex}")

    def abrir_modal_traslado(self, prod_preseleccionado=None):
        if not self.tiene_permiso():
            return
        self._asegurar_almacenes_base()
        self.input_cantidad_traslado.value = "1"
        self.lista_resultados_traslado.controls.clear()
        self.contenedor_resultados_traslado.visible = False

        if prod_preseleccionado:
            self.seleccionar_producto_traslado(prod_preseleccionado, actualizar=False)
            self.agregar_item_carrito_traslado(None, actualizar_ui=False)
        else:
            self.producto_traslado_sel = None
            self.input_buscar_prod_traslado.value = ""
            self.lbl_prod_traslado_sel.value = "Ningún producto seleccionado (busca arriba por texto para agregar al carrito)"
            self.lbl_prod_traslado_sel.color = "#64748B"

        self._renderizar_carrito_traslado()
        self.dialogo_traslado.open = True
        self.page.update()

    def cerrar_modal_traslado(self, e=None):
        self.dialogo_traslado.open = False
        self.page.update()

    def limpiar_buscador_traslado(self, e=None):
        self.producto_traslado_sel = None
        self.input_buscar_prod_traslado.value = ""
        self.lbl_prod_traslado_sel.value = "Ningún producto seleccionado (busca arriba por texto para agregar al carrito)"
        self.lbl_prod_traslado_sel.color = "#64748B"
        self.lista_resultados_traslado.controls.clear()
        self.contenedor_resultados_traslado.visible = False
        self.page.update()

    def filtrar_productos_traslado(self, e=None):
        """Filtra productos en memoria para el carrito de traslados."""
        texto = (self.input_buscar_prod_traslado.value or "").strip().lower()
        self.lista_resultados_traslado.controls.clear()

        if not texto:
            self.contenedor_resultados_traslado.visible = False
            self.page.update()
            return

        tokens = texto.split()
        id_orig_sel = int(self.dropdown_origen_traslado.value) if (self.dropdown_origen_traslado.value and str(self.dropdown_origen_traslado.value).isdigit()) else self.id_almacen_principal

        coincidencias = [
            p for p in self.catalogo_busqueda_traslado
            if all(t in p["_search_blob"] for t in tokens)
        ][:25]

        if not coincidencias:
            self.lista_resultados_traslado.controls.append(
                ft.Container(
                    padding=8,
                    content=ft.Text("No se encontraron productos coincidentes.", size=12, color=ft.colors.GREY_600)
                )
            )
        else:
            for prod in coincidencias:
                st_origen = prod.get("por_almacen", {}).get(id_orig_sel, {}).get("stock", prod.get("stock_total", 0))
                self.lista_resultados_traslado.controls.append(
                    ft.Container(
                        padding=ft.padding.symmetric(horizontal=10, vertical=6),
                        border=ft.border.only(bottom=ft.border.BorderSide(1, "#E2E8F0")),
                        ink=True,
                        on_click=lambda ev, p=prod: self.seleccionar_producto_traslado(p),
                        content=ft.Row([
                            ft.Icon(ft.icons.INVENTORY_2_OUTLINED, size=16, color="#2563EB"),
                            ft.Text(
                                f"{prod['nombre']} ({prod['presentacion']})",
                                size=12,
                                weight=ft.FontWeight.BOLD,
                                expand=True
                            ),
                            ft.Text(
                                f"Disp. Origen: {st_origen} uds",
                                size=11,
                                color="#1E3A8A" if st_origen > 0 else ft.colors.RED_700,
                                weight=ft.FontWeight.W_600
                            )
                        ])
                    )
                )

        self.contenedor_resultados_traslado.visible = True
        self.page.update()

    def seleccionar_producto_traslado(self, prod: dict, actualizar: bool = True):
        self.producto_traslado_sel = prod
        self.input_buscar_prod_traslado.value = f"{prod['nombre']} ({prod['presentacion']})"
        desglose = self.mapa_stock_sedes.get(int(prod["id"]), {})
        resumen_sedes = " | ".join(
            f"{a['nombre']}: {a['stock']} uds"
            for a in desglose.get("lista_almacenes", [])[:3]
        )
        if not resumen_sedes:
            resumen_sedes = f"Stock Total: {prod.get('stock_total', 0)} uds"

        self.lbl_prod_traslado_sel.value = (
            f"✅ Seleccionado: {prod['nombre']} ({prod['presentacion']}) — {resumen_sedes}"
        )
        self.lbl_prod_traslado_sel.color = "#047857"
        self.contenedor_resultados_traslado.visible = False
        if actualizar:
            self.page.update()

    def agregar_item_carrito_traslado(self, e=None, actualizar_ui: bool = True):
        if not self.producto_traslado_sel:
            if actualizar_ui:
                self.mostrar_mensaje("⚠️ Primero busca y selecciona un producto.", ft.colors.RED)
            return

        cant_str = (self.input_cantidad_traslado.value or "").strip()
        if not cant_str.isdigit() or int(cant_str) <= 0:
            if actualizar_ui:
                self.mostrar_mensaje("⚠️ Ingresa una cantidad válida mayor a 0.", ft.colors.RED)
            return

        cant_agregar = int(cant_str)
        id_prod = int(self.producto_traslado_sel["id"])
        id_origen = int(self.dropdown_origen_traslado.value) if (self.dropdown_origen_traslado.value and str(self.dropdown_origen_traslado.value).isdigit()) else self.id_almacen_principal

        desglose = self.mapa_stock_sedes.get(id_prod, {})
        por_almacen = desglose.get("por_almacen", {})
        if id_origen in por_almacen:
            disp_origen = int(por_almacen[id_origen]["stock"])
            nom_origen = por_almacen[id_origen]["nombre"]
        else:
            disp_origen = int(self.producto_traslado_sel.get("stock_total", 0))
            nom_origen = "Almacén Origen"

        existente = next((it for it in self.carrito_traslado if it["id_producto"] == id_prod), None)
        nueva_cant_total = (existente["cantidad"] + cant_agregar) if existente else cant_agregar

        if nueva_cant_total > disp_origen:
            if actualizar_ui:
                self.mostrar_mensaje(
                    f"⛔ Stock insuficiente en {nom_origen}. Disponible: {disp_origen} uds, intentando agregar: {nueva_cant_total} uds.",
                    ft.colors.RED
                )
            return

        if existente:
            existente["cantidad"] = nueva_cant_total
            existente["disp_origen"] = disp_origen
        else:
            self.carrito_traslado.append({
                "id_producto": id_prod,
                "nombre": self.producto_traslado_sel["nombre"],
                "presentacion": self.producto_traslado_sel["presentacion"],
                "cantidad": cant_agregar,
                "disp_origen": disp_origen
            })

        self.producto_traslado_sel = None
        self.input_buscar_prod_traslado.value = ""
        self.input_cantidad_traslado.value = "1"
        self.lbl_prod_traslado_sel.value = "Producto añadido al lote. Puedes seguir buscando más productos."
        self.lbl_prod_traslado_sel.color = "#2563EB"
        self._renderizar_carrito_traslado()

        if actualizar_ui:
            self.page.update()

    def quitar_item_carrito_traslado(self, id_prod: int):
        self.carrito_traslado = [it for it in self.carrito_traslado if it["id_producto"] != id_prod]
        self._renderizar_carrito_traslado()
        self.page.update()

    def limpiar_carrito_traslado(self, e=None):
        self.carrito_traslado = []
        self._renderizar_carrito_traslado()
        self.page.update()

    def cambiar_cant_item_carrito(self, id_prod: int, nueva_val: str):
        if not nueva_val or not nueva_val.strip().isdigit():
            return
        cant_n = int(nueva_val.strip())
        if cant_n <= 0:
            return
        for it in self.carrito_traslado:
            if it["id_producto"] == id_prod:
                if cant_n <= it["disp_origen"]:
                    it["cantidad"] = cant_n
                else:
                    self.mostrar_mensaje(f"⚠️ Máximo disponible en origen: {it['disp_origen']} uds.", ft.colors.ORANGE_800)
                break
        self._renderizar_carrito_traslado()
        self.page.update()

    def _renderizar_carrito_traslado(self):
        filas_c = []
        total_uds = 0
        for idx, it in enumerate(self.carrito_traslado, start=1):
            total_uds += int(it["cantidad"])
            id_p = it["id_producto"]

            inp_c = ft.TextField(
                value=str(it["cantidad"]),
                width=65,
                height=32,
                text_size=12,
                dense=True,
                keyboard_type=ft.KeyboardType.NUMBER,
                input_filter=ft.NumbersOnlyInputFilter(),
                text_align=ft.TextAlign.CENTER,
                content_padding=ft.padding.symmetric(horizontal=4, vertical=4),
                on_submit=lambda e, pid=id_p: self.cambiar_cant_item_carrito(pid, e.control.value),
                on_blur=lambda e, pid=id_p: self.cambiar_cant_item_carrito(pid, e.control.value)
            )

            filas_c.append(
                ft.DataRow(cells=[
                    ft.DataCell(ft.Text(str(idx), size=12, weight=ft.FontWeight.BOLD)),
                    ft.DataCell(ft.Text(f"{it['nombre']} ({it['presentacion']})", size=12, weight=ft.FontWeight.W_500)),
                    ft.DataCell(ft.Text(f"{it['disp_origen']} uds", size=12, color="#475569")),
                    ft.DataCell(inp_c),
                    ft.DataCell(
                        ft.IconButton(
                            icon=ft.icons.DELETE_OUTLINE,
                            icon_color=ft.colors.RED_600,
                            icon_size=18,
                            tooltip="Quitar de la lista",
                            on_click=lambda e, pid=id_p: self.quitar_item_carrito_traslado(pid)
                        )
                    )
                ])
            )

        self.tabla_carrito_traslado.rows = filas_c
        self.lbl_resumen_carrito_traslado.value = (
            f"📦 Productos en lista: {len(self.carrito_traslado)}  |  Total Unidades a Enviar: {total_uds} uds"
        )

    def _calcular_stock_origen_bd(self, cursor, id_prod: int, stock_actual: int, id_origen: int) -> tuple[int, str]:
        """
        Calcula el stock real disponible de un producto en la sede de origen directamente desde MySQL
        (usando el productos.stock bloqueado con FOR UPDATE y los movimientos reales de la tabla traslados).
        """
        almacenes_activos = list(self.lista_almacenes[:3])
        if not almacenes_activos:
            cursor.execute("SELECT id, nombre, direccion, tipo FROM almacenes ORDER BY id ASC LIMIT 3")
            almacenes_activos = cursor.fetchall()

        cursor.execute(
            """SELECT id_almacen_origen, id_almacen_destino, UPPER(TRIM(estado)) AS est_norm, COALESCE(SUM(cantidad), 0)
               FROM traslados
               WHERE id_producto = %s
               GROUP BY id_almacen_origen, id_almacen_destino, UPPER(TRIM(estado))""",
            (id_prod,)
        )
        recibidos_por_alm: dict[int, int] = {}
        salidos_por_alm: dict[int, int] = {}
        for id_orig_t, id_dest_t, est_up, suma_cant in cursor.fetchall():
            id_o = int(id_orig_t or 0)
            id_d = int(id_dest_t or 0)
            cant_val = int(suma_cant or 0)
            est_txt = str(est_up or "")
            if est_txt == "RECIBIDO":
                recibidos_por_alm[id_d] = recibidos_por_alm.get(id_d, 0) + cant_val
            if est_txt in ("EN TRANSITO", "RECIBIDO", "EXTRAVIADO", "NO LLEGO", "NO LLEGÓ"):
                salidos_por_alm[id_o] = salidos_por_alm.get(id_o, 0) + cant_val

        stock_total = max(0, int(stock_actual or 0))
        restante = stock_total
        suma_secundarios = 0
        stock_por_almacen: dict[int, int] = {}
        nombre_por_almacen: dict[int, str] = {}

        for a in almacenes_activos:
            id_a = int(a[0])
            nombre_por_almacen[id_a] = str(a[1] or f"Almacén #{id_a}")
            if id_a == self.id_almacen_principal:
                continue
            rec = recibidos_por_alm.get(id_a, 0)
            sal = salidos_por_alm.get(id_a, 0)
            neto_a = max(0, rec - sal)
            st_a = min(restante, neto_a)
            restante = max(0, restante - st_a)
            suma_secundarios += st_a
            stock_por_almacen[id_a] = st_a

        stock_principal = max(0, stock_total - suma_secundarios)
        stock_por_almacen[self.id_almacen_principal] = stock_principal
        if self.id_almacen_principal not in nombre_por_almacen:
            nombre_por_almacen[self.id_almacen_principal] = "Almacén Principal"

        if id_origen in stock_por_almacen:
            return stock_por_almacen[id_origen], nombre_por_almacen.get(id_origen, "Almacén de Origen")

        cursor.execute("SELECT nombre FROM almacenes WHERE id = %s", (id_origen,))
        fila_alm = cursor.fetchone()
        nom_origen_bd = str(fila_alm[0]) if (fila_alm and fila_alm[0]) else "Almacén de Origen"
        neto_origen = max(0, recibidos_por_alm.get(id_origen, 0) - salidos_por_alm.get(id_origen, 0))
        return min(stock_principal, neto_origen), nom_origen_bd

    def enviar_traslado(self, e):
        if not self.carrito_traslado:
            if self.producto_traslado_sel:
                self.agregar_item_carrito_traslado(None, actualizar_ui=False)
            if not self.carrito_traslado:
                self.mostrar_mensaje("⚠️ Agrega al menos un producto a la lista de traslado.", ft.colors.RED)
                return

        if not self.dropdown_origen_traslado.value or not self.dropdown_destino_traslado.value:
            self.mostrar_mensaje("⚠️ Selecciona el almacén de origen y el almacén de destino.", ft.colors.RED)
            return
        if self.dropdown_origen_traslado.value == self.dropdown_destino_traslado.value:
            self.mostrar_mensaje("⛔ El almacén de origen y destino no pueden ser el mismo.", ft.colors.RED)
            return

        id_origen = int(self.dropdown_origen_traslado.value)
        id_destino = int(self.dropdown_destino_traslado.value)
        dt_salida = ahora_local()
        codigo_lote = f"TR-{dt_salida.strftime('%Y%m%d-%H%M%S')}"
        obs_lote = (self.input_obs_traslado.value or "").strip()

        self.btn_confirmar_envio_traslado.disabled = True
        self.page.update()

        try:
            total_unidades_lote = 0
            items_envio = sorted(list(self.carrito_traslado), key=lambda it: int(it["id_producto"]))
            with obtener_cursor(commit=True) as cursor:
                for item in items_envio:
                    id_prod = int(item["id_producto"])
                    cantidad = int(item["cantidad"])
                    total_unidades_lote += cantidad

                    cursor.execute(
                        "SELECT nombre, stock FROM productos WHERE id_producto = %s FOR UPDATE",
                        (id_prod,)
                    )
                    prod_row = cursor.fetchone()
                    if not prod_row:
                        raise ValueError(f"El producto ID #{id_prod} no existe.")

                    nom_prod, stock_actual = prod_row[0], int(prod_row[1] or 0)
                    disp_origen, nombre_origen_val = self._calcular_stock_origen_bd(
                        cursor, id_prod, stock_actual, id_origen
                    )

                    if disp_origen < cantidad or stock_actual < cantidad:
                        raise ValueError(
                            f"⛔ Stock insuficiente en {nombre_origen_val} para '{nom_prod}'. "
                            f"Disponible: {disp_origen}, solicitado: {cantidad}."
                        )

                    cursor.execute(
                        "UPDATE productos SET stock = stock - %s WHERE id_producto = %s",
                        (cantidad, id_prod)
                    )

                    cursor.execute(
                        """INSERT INTO traslados
                           (codigo_lote, id_producto, id_almacen_origen, id_almacen_destino, cantidad, estado, observacion, fecha_salida, fecha_recepcion)
                           VALUES (%s, %s, %s, %s, %s, 'EN TRANSITO', %s, %s, NULL)""",
                        (codigo_lote, id_prod, id_origen, id_destino, cantidad, obs_lote, dt_salida)
                    )

                cursor.execute(
                    """INSERT INTO traslados_cabecera
                       (codigo_lote, id_almacen_origen, id_almacen_destino, total_items, total_unidades, estado, observaciones, fecha_salida)
                       VALUES (%s, %s, %s, %s, %s, 'EN TRANSITO', %s, %s)""",
                    (codigo_lote, id_origen, id_destino, len(items_envio), total_unidades_lote, obs_lote, dt_salida)
                )

            cant_enviados = len(items_envio)
            self.carrito_traslado = []
            self.input_obs_traslado.value = ""
            self.dialogo_traslado.open = False
            self._notificar_actualizacion_cache_pos()
            self.cargar_datos_inventario(recargar_bd=True)
            self.mostrar_mensaje(
                f"🚚 Lote {codigo_lote} enviado: {cant_enviados} producto(s) ({total_unidades_lote} uds) en estado EN TRÁNSITO.",
                ft.colors.BLUE_700,
                actualizar=False
            )
        except ValueError as ve:
            self.mostrar_mensaje(str(ve), ft.colors.RED, actualizar=False)
        except Exception as ex:
            logger.exception("Error enviando traslado masivo: %s", ex)
            self.mostrar_mensaje(f"❌ Error de base de datos: {ex}", ft.colors.RED, actualizar=False)
        finally:
            self.btn_confirmar_envio_traslado.disabled = False
            self.page.update()

    # ── RECEPCIÓN PARCIAL Y MANEJO DE EXCEPCIONES (MERMAS / EXTRAVIADOS) ──
    def abrir_modal_recepcion_lote(self, datos_lote: dict):
        if not self.tiene_permiso():
            return

        self.lote_recepcion_actual = datos_lote
        self.controles_recepcion_lote = []

        self.lbl_info_recepcion_lote.value = (
            f"Lote: {datos_lote['codigo_lote']}  |  "
            f"Origen: {datos_lote['origen_nombre']}  ➔  Destino: {datos_lote['destino_nombre']}  |  "
            f"Salida: {datos_lote['fecha_salida']}"
        )

        filas_det = []
        for idx, item in enumerate(datos_lote["items"], start=1):
            dr_estado = ft.Dropdown(
                options=[
                    ft.dropdown.Option(key="RECIBIDO", text="✅ RECIBIDO (Sumar al Destino)"),
                    ft.dropdown.Option(key="EXTRAVIADO", text="⚠️ EXTRAVIADO (Merma / Pérdida)"),
                    ft.dropdown.Option(key="NO LLEGO", text="❌ NO LLEGÓ (Faltante)")
                ],
                value="RECIBIDO",
                width=240,
                height=38,
                text_size=12,
                dense=True
            )
            in_obs_item = ft.TextField(
                hint_text="Observación / motivo si hubo merma...",
                width=210,
                height=36,
                text_size=12,
                dense=True
            )

            self.controles_recepcion_lote.append({
                "id_traslado": int(item["id_traslado"]),
                "id_producto": int(item["id_producto"]),
                "nombre": item["nombre"],
                "cantidad": int(item["cantidad"]),
                "dropdown_estado": dr_estado,
                "input_obs": in_obs_item
            })

            filas_det.append(
                ft.DataRow(cells=[
                    ft.DataCell(ft.Text(str(idx), size=12, weight=ft.FontWeight.BOLD)),
                    ft.DataCell(ft.Text(f"{item['nombre']} ({item['presentacion']})", size=12, weight=ft.FontWeight.W_600)),
                    ft.DataCell(ft.Text(f"{item['cantidad']} uds", size=13, weight=ft.FontWeight.BOLD, color="#1E3A8A")),
                    ft.DataCell(dr_estado),
                    ft.DataCell(in_obs_item)
                ])
            )

        self.tabla_detalle_recepcion.rows = filas_det
        self.dialogo_recepcion_lote.open = True
        self.page.update()

    def cerrar_modal_recepcion_lote(self, e=None):
        self.dialogo_recepcion_lote.open = False
        self.page.update()

    def confirmar_recepcion_lote_bd(self, e):
        if not self.tiene_permiso() or not self.lote_recepcion_actual:
            return

        self.btn_procesar_recepcion_lote.disabled = True
        self.page.update()

        dt_recepcion = ahora_local()
        codigo_lote = self.lote_recepcion_actual["codigo_lote"]
        recibidos_count = 0
        unidades_sumadas = 0
        excepciones_count = 0
        unidades_merma = 0

        try:
            with obtener_cursor(commit=True) as cursor:
                for ctrl in self.controles_recepcion_lote:
                    id_t = int(ctrl["id_traslado"])
                    estado_elegido = (ctrl["dropdown_estado"].value or "RECIBIDO").strip().upper()
                    obs_linea = (ctrl["input_obs"].value or "").strip()

                    cursor.execute(
                        """SELECT id_producto, id_almacen_destino, cantidad
                           FROM traslados
                           WHERE id = %s AND estado = 'EN TRANSITO'
                           FOR UPDATE""",
                        (id_t,)
                    )
                    fila_t = cursor.fetchone()
                    if not fila_t:
                        continue

                    id_prod, _, cant_enviada = int(fila_t[0]), int(fila_t[1]), int(fila_t[2])

                    cursor.execute(
                        """UPDATE traslados
                           SET estado = %s,
                               observacion = %s,
                               fecha_recepcion = %s
                           WHERE id = %s""",
                        (estado_elegido, obs_linea, dt_recepcion, id_t)
                    )

                    if estado_elegido == "RECIBIDO":
                        cursor.execute(
                            "UPDATE productos SET stock = stock + %s WHERE id_producto = %s",
                            (cant_enviada, id_prod)
                        )
                        recibidos_count += 1
                        unidades_sumadas += cant_enviada
                    else:
                        excepciones_count += 1
                        unidades_merma += cant_enviada

                estado_cabecera = "RECIBIDO" if excepciones_count == 0 else "RECIBIDO CON MERMAS"
                cursor.execute(
                    """UPDATE traslados_cabecera
                       SET estado = %s,
                           fecha_recepcion = %s
                       WHERE codigo_lote = %s""",
                    (estado_cabecera, dt_recepcion, codigo_lote)
                )

            self.dialogo_recepcion_lote.open = False
            self._notificar_actualizacion_cache_pos()
            self.cargar_datos_inventario(recargar_bd=True)

            if excepciones_count == 0:
                self.mostrar_mensaje(
                    f"✅ Lote {codigo_lote} recibido completo: +{unidades_sumadas} uds sumadas al destino.",
                    ft.colors.GREEN_700,
                    actualizar=False
                )
            else:
                self.mostrar_mensaje(
                    f"⚠️ Lote {codigo_lote} procesado: {recibidos_count} ítem(s) RECIBIDOS (+{unidades_sumadas} uds) y "
                    f"{excepciones_count} con excepción/merma ({unidades_merma} uds NO sumadas).",
                    ft.colors.ORANGE_800,
                    actualizar=False
                )
        except Exception as ex:
            print(f"Error procesando recepción de lote: {ex}")
            self.mostrar_mensaje(f"❌ Error al procesar recepción: {ex}", ft.colors.RED, actualizar=False)
        finally:
            self.btn_procesar_recepcion_lote.disabled = False
            self.page.update()

    def alternar_panel_transito(self, e=None):
        self.contenedor_seccion_transito.visible = not self.contenedor_seccion_transito.visible
        self.page.update()

    # --- KARDEX Y VISUALIZADOR (LECTURA DESDE MEMORIA + EMPAQUES DINÁMICOS) ---
    def abrir_visualizador(self, id_prod):
        prod = DataManager.obtener_producto_por_id(int(id_prod))
        if not prod:
            return

        n = prod["nombre"]
        pres = prod["presentacion"]
        cat = prod["categoria"]
        grupo_sur = prod["grupo_surtido"]
        c_u_pen = prod["costo_uni_pen"]
        c_u_usd = prod["costo_uni_usd"]
        c_c_pen = prod["costo_caja_pen"]
        c_c_usd = prod["costo_caja_usd"]
        p_u_pen = prod["precio_uni_pen"]
        p_u_usd = prod["precio_uni_usd"]
        p_c_pen = prod["precio_caja_pen"]
        p_c_usd = prod["precio_caja_usd"]
        stock_act = prod["stock"]
        cod_barras = prod["codigo_barras"]
        empaques_extra = prod.get("empaques", [])

        tiene_costo_pen = (c_u_pen > 0.0 or c_c_pen > 0.0)
        tiene_costo_usd = (c_u_usd > 0.0 or c_c_usd > 0.0)
        vis_pen = True if (tiene_costo_pen or not tiene_costo_usd) else False
        vis_usd = True if (tiene_costo_usd or not tiene_costo_pen) else False
        col_costo_md = 3 if (vis_pen and vis_usd) else 6

        ro_c_u_pen = ft.TextField(label="C. Unid (S/)", value=f"{c_u_pen:.2f}", read_only=True, visible=vis_pen, col={"sm": 6, "md": col_costo_md}, **self.estilo_input)
        ro_c_u_usd = ft.TextField(label="C. Unid ($)", value=f"{c_u_usd:.2f}", read_only=True, visible=vis_usd, col={"sm": 6, "md": col_costo_md}, **self.estilo_input)
        ro_c_c_pen = ft.TextField(label="C. Caja (S/)", value=f"{c_c_pen:.2f}", read_only=True, visible=vis_pen, col={"sm": 6, "md": col_costo_md}, **self.estilo_input)
        ro_c_c_usd = ft.TextField(label="C. Caja ($)", value=f"{c_c_usd:.2f}", read_only=True, visible=vis_usd, col={"sm": 6, "md": col_costo_md}, **self.estilo_input)

        chips_empaques = []
        for pe in empaques_extra:
            chips_empaques.append(
                ft.Container(
                    padding=ft.padding.symmetric(horizontal=10, vertical=6),
                    bgcolor="#ECFDF5",
                    border=ft.border.all(1, "#10B981"),
                    border_radius=8,
                    content=ft.Text(
                        f"📦 {pe['nombre_empaque']} (x{pe['unidades_contenidas']} uds) — S/ {pe['precio_venta_soles']:.2f} | $ {pe['precio_venta_dolares']:.2f}",
                        size=12,
                        weight=ft.FontWeight.W_600,
                        color="#065F46"
                    )
                )
            )
        if not chips_empaques:
            chips_empaques.append(
                ft.Text("Sin empaques personalizados adicionales.", size=12, italic=True, color="#64748B")
            )

        dlg = ft.AlertDialog(
            title=ft.Text(f"Información: {n}", weight=ft.FontWeight.BOLD),
            content=ft.Container(width=820, content=ft.Column([
                ft.ResponsiveRow([
                    ft.TextField(label="Código Barras", value=str(cod_barras), read_only=True, col={"sm": 12, "md": 4}, **self.estilo_input),
                    ft.TextField(label="Nombre", value=str(n), read_only=True, col={"sm": 12, "md": 5}, **self.estilo_input),
                    ft.TextField(label="Presentación", value=str(pres), read_only=True, col={"sm": 6, "md": 3}, **self.estilo_input)
                ]),
                ft.ResponsiveRow([
                    ft.TextField(label="Stock Total Actual", value=str(stock_act), read_only=True, col={"sm": 6, "md": 4}, **self.estilo_input),
                    ft.TextField(label="Categoría", value=str(cat), read_only=True, col={"sm": 6, "md": 4}, **self.estilo_input),
                    ft.TextField(label="Grupo Surtido", value=str(grupo_sur), read_only=True, col={"sm": 6, "md": 4}, **self.estilo_input)
                ]),
                ft.Divider(),
                ft.Text("COSTOS DE COMPRA", weight=ft.FontWeight.BOLD, color=ft.colors.RED_700),
                ft.ResponsiveRow([ro_c_u_pen, ro_c_u_usd, ro_c_c_pen, ro_c_c_usd]),
                ft.Divider(),
                ft.Text("PRECIOS DE VENTA (UNIDAD Y EMPAQUE)", weight=ft.FontWeight.BOLD, color=ft.colors.GREEN_700),
                ft.ResponsiveRow([
                    ft.TextField(label="P. Unidad (S/)", value=f"{p_u_pen:.2f}", read_only=True, col={"sm": 6, "md": 3}, **self.estilo_input),
                    ft.TextField(label="P. Unidad ($)", value=f"{p_u_usd:.2f}", read_only=True, col={"sm": 6, "md": 3}, **self.estilo_input),
                    ft.TextField(label="P. Empaque (S/)", value=f"{p_c_pen:.2f}", read_only=True, col={"sm": 6, "md": 3}, **self.estilo_input),
                    ft.TextField(label="P. Empaque ($)", value=f"{p_c_usd:.2f}", read_only=True, col={"sm": 6, "md": 3}, **self.estilo_input),
                ]),
                ft.Container(
                    padding=10,
                    bgcolor="#F8FAFC",
                    border=ft.border.all(1, "#CBD5E1"),
                    border_radius=8,
                    content=ft.Column([
                        ft.Text("Empaques Adicionales Registrados:", size=12, weight=ft.FontWeight.BOLD, color="#334155"),
                        ft.Row(chips_empaques, wrap=True, spacing=8)
                    ], spacing=6, tight=True)
                )
            ], scroll=ft.ScrollMode.AUTO, tight=True)),
            actions=[ft.ElevatedButton("Cerrar", bgcolor=ft.colors.BLACK, color=ft.colors.WHITE, on_click=lambda e: self.page.close(dlg))]
        )
        self.page.open(dlg)

    def abrir_kardex(self, id_prod, nombre_prod):
        try:
            prod_mem = DataManager.obtener_producto_por_id(int(id_prod), {})
            mapa_unids_emp = {"Unidad": 1, "Empaque": 1}
            for pe in prod_mem.get("empaques", []):
                nom_pe = pe["nombre_empaque"]
                unids_pe = max(1, int(pe["unidades_contenidas"]))
                mapa_unids_emp[nom_pe] = unids_pe
                mapa_unids_emp[f"{nom_pe} (x{unids_pe})"] = unids_pe

            with obtener_cursor() as cursor:
                cursor.execute("SELECT stock, presentacion FROM productos WHERE id_producto = %s", (id_prod,))
                p_info = cursor.fetchone()
                cursor.execute("SELECT fecha_ingreso, cantidad, destino, comentarios FROM historial_ingresos WHERE id_producto = %s ORDER BY fecha_ingreso DESC LIMIT 50", (id_prod,))
                ingresos = cursor.fetchall()
                cursor.execute("SELECT v.fecha_emision, v.hora_emision, v.codigo_ticket, d.cantidad, d.tipo_empaque, v.cliente_nombre FROM detalles_venta d JOIN ventas v ON d.id_venta = v.id_venta WHERE d.id_producto = %s AND v.estado != 'Anulada' ORDER BY v.fecha_emision DESC, v.hora_emision DESC LIMIT 50", (id_prod,))
                ventas = cursor.fetchall()

            movs = [
                {
                    "fecha": str(i[0])[:16],
                    "tipo": "INGRESO",
                    "doc": "Ingreso",
                    "cantidad": int(i[1]),
                    "signo": "+",
                    "color": ft.colors.GREEN_700,
                    "icono": ft.icons.ARROW_DOWNWARD,
                    "detalle": i[3] or ""
                }
                for i in ingresos
            ]
            for v in ventas:
                emp_str = str(v[4] or "Unidad")
                factor = mapa_unids_emp.get(emp_str, 1)
                if factor == 1 and "(x" in emp_str and emp_str.endswith(")"):
                    try:
                        factor = int(emp_str.split("(x")[-1].rstrip(")"))
                    except ValueError:
                        factor = 1
                movs.append({
                    "fecha": f"{v[0]} {str(v[1])[:5]}",
                    "tipo": "VENTA",
                    "doc": f"Ticket {v[2]}",
                    "cantidad": factor * int(v[3]),
                    "signo": "-",
                    "color": ft.colors.RED_700,
                    "icono": ft.icons.ARROW_UPWARD,
                    "detalle": f"Cliente: {v[5] or 'VARIOS'} ({v[3]} {emp_str})"
                })
            movs.sort(key=lambda m: m["fecha"], reverse=True)

            filas_kardex = [
                ft.DataRow(cells=[
                    ft.DataCell(ft.Text(m["fecha"])),
                    ft.DataCell(ft.Row([ft.Icon(m["icono"], color=m["color"], size=16), ft.Text(m["tipo"], color=m["color"], weight=ft.FontWeight.BOLD)])),
                    ft.DataCell(ft.Text(m["doc"])),
                    ft.DataCell(ft.Text(f"{m['signo']}{m['cantidad']} uds", color=m["color"], weight=ft.FontWeight.BOLD)),
                    ft.DataCell(ft.Text(m["detalle"]))
                ])
                for m in movs[:60]
            ]

            dlg = ft.AlertDialog(
                title=ft.Row([ft.Icon(ft.icons.HISTORY_EDU, color=ft.colors.INDIGO_700), ft.Text(f"Kardex: {nombre_prod}", weight=ft.FontWeight.BOLD)]),
                content=ft.Container(width=850, content=ft.Column([
                    ft.Text(f"Stock Total Actual: {p_info[0] if p_info else 0} uds", weight=ft.FontWeight.BOLD, color=ft.colors.BLUE_900),
                    ft.Divider(),
                    ft.Column([
                        ft.Row([
                            ft.DataTable(
                                columns=[
                                    ft.DataColumn(ft.Text("Fecha/Hora")),
                                    ft.DataColumn(ft.Text("Tipo")),
                                    ft.DataColumn(ft.Text("Documento")),
                                    ft.DataColumn(ft.Text("Cant.")),
                                    ft.DataColumn(ft.Text("Detalle"))
                                ],
                                rows=filas_kardex
                            )
                        ], scroll=ft.ScrollMode.AUTO)
                    ], scroll=ft.ScrollMode.AUTO, height=400)
                ], tight=True)),
                actions=[ft.ElevatedButton("Cerrar", bgcolor=ft.colors.BLACK, color=ft.colors.WHITE, on_click=lambda e: self.page.close(dlg))]
            )
            self.page.open(dlg)
        except Exception as ex:
            print(ex)

    def reordenar_producto(self, id_producto, nueva_posicion):
        if nueva_posicion < 1:
            return
        with obtener_cursor(commit=True) as cursor:
            cursor.execute("SELECT orden FROM productos WHERE id_producto = %s", (id_producto,))
            fila = cursor.fetchone()
            if not fila:
                return
            pos_actual = fila[0]
            if pos_actual == nueva_posicion:
                return

            if nueva_posicion < pos_actual:
                cursor.execute("""
                    UPDATE productos
                    SET orden = orden + 1
                    WHERE orden >= %s AND orden < %s AND id_producto != %s
                """, (nueva_posicion, pos_actual, id_producto))
            else:
                cursor.execute("""
                    UPDATE productos
                    SET orden = orden - 1
                    WHERE orden > %s AND orden <= %s AND id_producto != %s
                """, (pos_actual, nueva_posicion, id_producto))

            cursor.execute("UPDATE productos SET orden = %s WHERE id_producto = %s", (nueva_posicion, id_producto))

    # --- EDICIÓN Y ELIMINACIÓN (CON PANEL COMPACTO DE EMPAQUES ADICIONALES) ---
    def abrir_edicion(self, id_prod):
        prod = DataManager.obtener_producto_por_id(int(id_prod))
        if not prod:
            DataManager.recargar_productos()
            prod = DataManager.obtener_producto_por_id(int(id_prod))
            if not prod:
                return

        n = prod["nombre"]
        pres = prod["presentacion"]
        cat = prod["categoria"]
        grupo = prod["grupo_surtido"]
        c_u_pen = prod["costo_uni_pen"]
        c_u_usd = prod["costo_uni_usd"]
        c_c_pen = prod["costo_caja_pen"]
        c_c_usd = prod["costo_caja_usd"]
        p_u_pen = prod["precio_uni_pen"]
        p_u_usd = prod["precio_uni_usd"]
        p_emp_pen = prod["precio_caja_pen"]
        p_emp_usd = prod["precio_caja_usd"]
        cb = prod["codigo_barras"]
        sku = prod["codigo_producto"]
        ord_val = prod["orden"]

        cat_actual = str(cat).strip().upper() if cat else "LICOR"
        if cat_actual and cat_actual not in self.opciones_cat:
            self.opciones_cat.append(cat_actual)

        in_sku = ft.TextField(label="Código Producto (SKU)", value=sku, col={"sm": 12, "md": 4}, **self.estilo_input)
        in_cb = ft.TextField(label="Código de Barras", value=cb, col={"sm": 12, "md": 4}, **self.estilo_input)
        in_orden = ft.TextField(label="Posición (Orden)", value=str(ord_val), col={"sm": 12, "md": 4}, **self.estilo_input)
        in_n = ft.TextField(label="Nombre", value=n, col={"sm": 12, "md": 6}, **self.estilo_input)
        in_p = ft.TextField(label="Presentación", value=pres, col={"sm": 12, "md": 6}, **self.estilo_input)

        dr_c = ft.Dropdown(
            label="Categoría",
            options=[ft.dropdown.Option(c) for c in self.opciones_cat],
            value=cat_actual,
            expand=True,
            **self.estilo_input
        )
        in_nueva_cat_ed = ft.TextField(
            label="Nueva Categoría",
            hint_text="Ej: ESPUMANTE",
            expand=True,
            **self.estilo_input
        )
        fila_nueva_cat_ed = ft.Container(
            visible=False,
            padding=ft.padding.only(top=4),
            content=ft.Row([
                in_nueva_cat_ed,
                ft.ElevatedButton(
                    "Añadir",
                    icon=ft.icons.CHECK,
                    bgcolor="#2563EB",
                    color=ft.colors.WHITE,
                    height=38,
                    on_click=lambda _: self.agregar_categoria_bd(in_nueva_cat_ed.value, dr_c, in_nueva_cat_ed, fila_nueva_cat_ed)
                )
            ], spacing=6)
        )
        in_nueva_cat_ed.on_submit = lambda _: self.agregar_categoria_bd(in_nueva_cat_ed.value, dr_c, in_nueva_cat_ed, fila_nueva_cat_ed)

        def toggle_nueva_cat_ed(e):
            fila_nueva_cat_ed.visible = not fila_nueva_cat_ed.visible
            self.page.update()

        bloque_cat_ed = ft.Column([
            ft.Row([
                dr_c,
                ft.IconButton(
                    icon=ft.icons.ADD_CIRCLE_OUTLINE,
                    icon_color="#2563EB",
                    tooltip="Agregar nueva categoría a la BD",
                    on_click=toggle_nueva_cat_ed
                ),
                ft.IconButton(
                    icon=ft.icons.DELETE_OUTLINE,
                    icon_color=ft.colors.RED_600,
                    tooltip="Eliminar categoría seleccionada de la BD",
                    on_click=lambda _: self.eliminar_categoria_bd(dr_c)
                )
            ], spacing=4),
            fila_nueva_cat_ed
        ], spacing=2, col={"sm": 12, "md": 6}, tight=True)

        grupos_existentes_ed = DataManager.obtener_grupos_surtido()
        grupo_norm_ed = (grupo or "").strip().upper()
        if grupo_norm_ed and grupo_norm_ed not in grupos_existentes_ed:
            grupos_existentes_ed.append(grupo_norm_ed)
            grupos_existentes_ed.sort()

        in_g = ft.TextField(
            label="Grupo Surtido (Escribir o elegir)",
            value=grupo_norm_ed,
            hint_text="Ej: FOUR LOKO, MIKES...",
            expand=True,
            **self.estilo_input
        )

        def elegir_grupo_existente_ed(ev):
            val_sel = (ev.control.value or "").strip()
            in_g.value = "" if val_sel == "__NINGUNO__" else val_sel
            self.page.update()

        dd_grupos_ed = ft.Dropdown(
            label="Grupos Existentes",
            options=[ft.dropdown.Option(key="__NINGUNO__", text="-- Sin Grupo --")] + [
                ft.dropdown.Option(key=g, text=g) for g in grupos_existentes_ed
            ],
            value=grupo_norm_ed if grupo_norm_ed else "__NINGUNO__",
            width=175,
            on_change=elegir_grupo_existente_ed,
            **self.estilo_input
        )

        bloque_grupo_ed = ft.Row(
            [in_g, dd_grupos_ed],
            spacing=6,
            col={"sm": 12, "md": 6}
        )

        def _flt_ed(val_raw) -> float:
            try:
                txt = str(val_raw or "").replace(",", ".").strip()
                return float(txt) if txt else 0.0
            except ValueError:
                return 0.0

        # COSTOS DE COMPRA (4 campos base con visibilidad dinámica)
        tiene_pen = (c_u_pen > 0.0 or c_c_pen > 0.0)
        tiene_usd = (c_u_usd > 0.0 or c_c_usd > 0.0)
        vis_pen = True if (tiene_pen or not tiene_usd) else False
        vis_usd = True if (tiene_usd or not tiene_pen) else False
        col_c_md = 3 if (vis_pen and vis_usd) else 6

        ic_u_pen = ft.TextField(label="C. Unid (S/)", value=f"{float(c_u_pen or 0.0):.4f}", visible=vis_pen, col={"sm": 6, "md": col_c_md}, **self.estilo_input)
        ic_u_usd = ft.TextField(label="C. Unid ($)", value=f"{float(c_u_usd or 0.0):.4f}", visible=vis_usd, col={"sm": 6, "md": col_c_md}, **self.estilo_input)
        ic_c_pen = ft.TextField(label="C. Caja (S/)", value=f"{c_c_pen:.2f}", visible=vis_pen, col={"sm": 6, "md": col_c_md}, **self.estilo_input)
        ic_c_usd = ft.TextField(label="C. Caja ($)", value=f"{c_c_usd:.2f}", visible=vis_usd, col={"sm": 6, "md": col_c_md}, **self.estilo_input)

        # CALCULADORA INTEGRADA DE COSTO POR EMPAQUE -> COSTO UNITARIO (S/ o $)
        def _construir_opciones_calc_empaque_ed():
            prod_ref_calc = DataManager.obtener_producto_por_id(int(id_prod), prod) or prod
            opciones_ce = [ft.dropdown.Option(key="__MANUAL__", text="✏️ Manual (Escribir unids.)")]
            unids_base_ce = max(1, int(prod_ref_calc.get("unidades_por_caja", 1) or 1))
            if unids_base_ce > 1:
                opciones_ce.append(
                    ft.dropdown.Option(
                        key=f"BASE:{unids_base_ce}",
                        text=f"📦 Caja / Empaque Base (x{unids_base_ce} uds)"
                    )
                )
            for pe_c in prod_ref_calc.get("empaques", []):
                pe_id_c = pe_c.get("id", 0)
                u_pe_c = max(1, int(pe_c.get("unidades_contenidas", 1) or 1))
                nom_pe_c = str(pe_c.get("nombre_empaque") or "Empaque").strip()
                opciones_ce.append(
                    ft.dropdown.Option(
                        key=f"PE:{pe_id_c}:{u_pe_c}",
                        text=f"📦 {nom_pe_c} (x{u_pe_c} uds)"
                    )
                )
            if len(opciones_ce) > 1:
                def_key = opciones_ce[1].key
                def_unids = int(def_key.split(":")[-1])
            else:
                def_key = "__MANUAL__"
                def_unids = 12
            return opciones_ce, def_key, def_unids

        def _fmt_calc_costo_ed(val_raw) -> str:
            try:
                num = float(val_raw)
            except (TypeError, ValueError):
                return ""
            if num <= 0:
                return ""
            txt_4 = f"{num:.4f}"
            ent, dec = txt_4.split(".")
            dec_limpio = dec.rstrip("0")
            if len(dec_limpio) < 2:
                dec_limpio = dec[:2]
            return f"{ent}.{dec_limpio}"

        calc_emp_guard = prod.get("calc_empaque")
        calc_uni_guard = prod.get("calc_unidades")
        calc_mon_guard = prod.get("calc_moneda")
        calc_cto_guard = prod.get("calc_costo_empaque")
        if (
            "calc_empaque" not in prod
            or "calc_unidades" not in prod
            or "calc_moneda" not in prod
            or "calc_costo_empaque" not in prod
        ):
            try:
                with obtener_cursor() as cursor:
                    cursor.execute(
                        """SELECT calc_empaque, calc_unidades, calc_moneda, calc_costo_empaque
                           FROM productos
                           WHERE id_producto = %s""",
                        (id_prod,)
                    )
                    fila_calc = cursor.fetchone()
                    if fila_calc:
                        calc_emp_guard, calc_uni_guard, calc_mon_guard, calc_cto_guard = fila_calc
            except Exception as ex_calc_sel:
                if "1054" in str(ex_calc_sel) or "Unknown column" in str(ex_calc_sel):
                    try:
                        asegurar_columnas_calculadora_productos()
                    except Exception:
                        pass
                else:
                    logger.warning("Aviso leyendo datos de calculadora para producto #%s: %s", id_prod, ex_calc_sel)

        ops_ce_ini, key_ce_ini, unids_ce_ini = _construir_opciones_calc_empaque_ed()
        mon_ce_ini = "USD" if (tiene_usd and not tiene_pen) else "PEN"
        costo_emp_ini = (
            f"{c_c_usd:.2f}" if (mon_ce_ini == "USD" and c_c_usd > 0)
            else (f"{c_c_pen:.2f}" if (mon_ce_ini == "PEN" and c_c_pen > 0) else "")
        )

        tenia_calc_guardado = any(
            v is not None and str(v).strip() != ""
            for v in (calc_emp_guard, calc_uni_guard, calc_mon_guard, calc_cto_guard)
        )
        calc_estado_mod = {"modificado": False}

        if tenia_calc_guardado:
            claves_ops_ini = {op.key for op in ops_ce_ini}
            emp_g_str = str(calc_emp_guard or "").strip()
            if emp_g_str:
                if emp_g_str in claves_ops_ini:
                    key_ce_ini = emp_g_str
                else:
                    emp_match = None
                    emp_g_low = emp_g_str.lower()
                    for op_c in ops_ce_ini:
                        if emp_g_low in str(op_c.text or "").lower():
                            emp_match = op_c.key
                            break
                    key_ce_ini = emp_match if emp_match else "__MANUAL__"

            try:
                uni_g_int = int(calc_uni_guard) if calc_uni_guard is not None else 0
            except (TypeError, ValueError):
                uni_g_int = 0
            if uni_g_int > 0:
                unids_ce_ini = uni_g_int
            elif key_ce_ini != "__MANUAL__" and ":" in key_ce_ini:
                part_u = key_ce_ini.split(":")[-1]
                if part_u.isdigit() and int(part_u) > 0:
                    unids_ce_ini = int(part_u)

            mon_g_str = str(calc_mon_guard or "").strip().upper()
            if mon_g_str in ("PEN", "USD"):
                mon_ce_ini = mon_g_str

            if calc_cto_guard is not None:
                costo_emp_ini = _fmt_calc_costo_ed(calc_cto_guard)
            else:
                costo_emp_ini = ""

        dd_calc_empaque_ed = ft.Dropdown(
            label="Empaque Configurado",
            options=ops_ce_ini,
            value=key_ce_ini,
            col={"sm": 12, "md": 4},
            **self.estilo_input
        )
        in_calc_unids_ed = ft.TextField(
            label="Unids. Contenidas",
            value=str(unids_ce_ini),
            keyboard_type=ft.KeyboardType.NUMBER,
            text_align=ft.TextAlign.CENTER,
            col={"sm": 4, "md": 2},
            **self.estilo_input
        )
        dd_calc_moneda_ed = ft.Dropdown(
            label="Moneda",
            options=[
                ft.dropdown.Option(key="PEN", text="Soles (S/)"),
                ft.dropdown.Option(key="USD", text="Dólares ($)")
            ],
            value=mon_ce_ini,
            col={"sm": 4, "md": 2},
            **self.estilo_input
        )
        in_calc_costo_emp_ed = ft.TextField(
            label="Costo del Empaque",
            value=costo_emp_ini,
            hint_text="0.00",
            keyboard_type=ft.KeyboardType.NUMBER,
            text_align=ft.TextAlign.RIGHT,
            col={"sm": 4, "md": 2},
            **self.estilo_input
        )
        lbl_res_calc_emp_ed = ft.Text(
            "Costo Unitario Resultante: — (Ingresa costo del empaque y unidades > 0)",
            size=12,
            weight=ft.FontWeight.BOLD,
            color="#334155"
        )
        badge_res_calc_emp_ed = ft.Container(
            content=lbl_res_calc_emp_ed,
            padding=ft.padding.symmetric(horizontal=10, vertical=6),
            bgcolor="#EFF6FF",
            border=ft.border.all(1, "#BFDBFE"),
            border_radius=6
        )
        btn_aplicar_calc_emp_ed = ft.ElevatedButton(
            "Aplicar a S/" if mon_ce_ini == "PEN" else "Aplicar a $",
            icon=ft.icons.CHECK_CIRCLE_OUTLINE,
            style=ft.ButtonStyle(
                bgcolor="#2563EB",
                color=ft.colors.WHITE,
                shape=ft.RoundedRectangleBorder(radius=8)
            ),
            height=42,
            tooltip="Aplicar el costo unitario calculado al campo C. Unid del producto",
            col={"sm": 12, "md": 2}
        )

        # PRECIOS DE VENTA SIMPLIFICADOS: Únicamente Precio Unidad (S/ y $) y Precio Empaque (S/ y $)
        ip_u_pen = ft.TextField(label="P. Unidad (S/)", value=f"{p_u_pen:.2f}", col={"sm": 6, "md": 6}, **self.estilo_input)
        ip_u_usd = ft.TextField(label="P. Unidad ($)", value=f"{p_u_usd:.2f}", col={"sm": 6, "md": 6}, **self.estilo_input)
        ip_emp_pen = ft.TextField(label="P. Empaque (S/)", value=f"{p_emp_pen:.2f}", col={"sm": 6, "md": 6}, **self.estilo_input)
        ip_emp_usd = ft.TextField(label="P. Empaque ($)", value=f"{p_emp_usd:.2f}", col={"sm": 6, "md": 6}, **self.estilo_input)

        lbl_util_uni_ed = ft.Text("Util Unid: S/ 0.00 (0.0%)", size=11, weight=ft.FontWeight.BOLD, color="#475569")
        badge_util_uni_ed = ft.Container(
            content=lbl_util_uni_ed,
            padding=ft.padding.symmetric(horizontal=8, vertical=5),
            bgcolor="#F1F5F9",
            border=ft.border.all(1, "#CBD5E1"),
            border_radius=6
        )
        lbl_util_emp_base_ed = ft.Text("Util Emp: S/ 0.00 (0.0%)", size=11, weight=ft.FontWeight.BOLD, color="#475569")
        badge_util_emp_base_ed = ft.Container(
            content=lbl_util_emp_base_ed,
            padding=ft.padding.symmetric(horizontal=8, vertical=5),
            bgcolor="#F1F5F9",
            border=ft.border.all(1, "#CBD5E1"),
            border_radius=6
        )

        # PANEL COMPACTO DE EMPAQUES PERSONALIZADOS (al costado de los campos de Precio Base)
        lista_empaques_ed_ui = ft.Column(spacing=4, scroll=ft.ScrollMode.AUTO, height=115)
        in_emp_nom_ed = ft.TextField(label="Nombre Empaque", hint_text="Ej: Six Pack", col={"sm": 12, "md": 4}, **self.estilo_input)
        in_emp_uni_ed = ft.TextField(label="Unids.", value="6", keyboard_type=ft.KeyboardType.NUMBER, input_filter=ft.NumbersOnlyInputFilter(), col={"sm": 4, "md": 2}, **self.estilo_input)
        in_emp_pen_ed = ft.TextField(label="Precio S/", value="0.00", keyboard_type=ft.KeyboardType.NUMBER, col={"sm": 4, "md": 2}, **self.estilo_input)
        in_emp_usd_ed = ft.TextField(label="Precio $", value="0.00", keyboard_type=ft.KeyboardType.NUMBER, col={"sm": 4, "md": 2}, **self.estilo_input)

        lbl_util_nuevo_emp_ed = ft.Text("Nuevo Empaque — Util: S/ 0.00 (0.0%)", size=11, weight=ft.FontWeight.BOLD, color="#475569")
        badge_util_nuevo_emp_ed = ft.Container(
            content=lbl_util_nuevo_emp_ed,
            padding=ft.padding.symmetric(horizontal=8, vertical=4),
            bgcolor="#F1F5F9",
            border=ft.border.all(1, "#CBD5E1"),
            border_radius=6
        )

        def _obtener_resultado_calc_empaque_ed() -> tuple[float, float, float]:
            raw_costo = str(in_calc_costo_emp_ed.value or "").replace(",", ".").strip()
            raw_unids = str(in_calc_unids_ed.value or "").replace(",", ".").strip()
            try:
                costo_emp_v = float(raw_costo) if raw_costo else 0.0
            except ValueError:
                costo_emp_v = 0.0
            try:
                unids_v = float(raw_unids) if raw_unids else 0.0
            except ValueError:
                unids_v = 0.0
            if costo_emp_v <= 0 or unids_v <= 0:
                return 0.0, costo_emp_v, unids_v
            return (costo_emp_v / unids_v), costo_emp_v, unids_v

        def _obtener_costos_unitarios_ed() -> tuple[float, float, float, int]:
            tc_ed = float(getattr(DataManager, "tc_actual", 3.75) or 3.75)
            if tc_ed <= 0:
                tc_ed = 3.75
            prod_ref = DataManager.obtener_producto_por_id(int(id_prod), prod)
            unids_caja_ref = max(1, int(prod_ref.get("unidades_por_caja", 1) or 1))
            cu_s = _flt_ed(ic_u_pen.value)
            cu_d = _flt_ed(ic_u_usd.value)
            cc_s = _flt_ed(ic_c_pen.value)
            cc_d = _flt_ed(ic_c_usd.value)
            if cu_s <= 0 and cc_s > 0 and unids_caja_ref > 1:
                cu_s = cc_s / unids_caja_ref
            if cu_d <= 0 and cc_d > 0 and unids_caja_ref > 1:
                cu_d = cc_d / unids_caja_ref
            costo_u_en_pen = cu_s if cu_s > 0 else ((cu_d * tc_ed) if cu_d > 0 else 0.0)
            costo_u_en_usd = cu_d if cu_d > 0 else ((cu_s / tc_ed) if (cu_s > 0 and tc_ed > 0) else 0.0)
            return costo_u_en_pen, costo_u_en_usd, tc_ed, unids_caja_ref

        def _coincide_razon_unitaria(cu_val: float, costo_emp: float, unids: float, permitir_cu_cero: bool = False) -> bool:
            if costo_emp <= 0 or unids <= 0:
                return False
            if cu_val <= 0:
                return permitir_cu_cero
            ratio = costo_emp / unids
            if abs(cu_val - round(ratio, 4)) <= 0.0001 + 1e-9:
                return True
            if abs(cu_val - round(cu_val, 2)) <= 1e-9 and abs(cu_val - round(ratio, 2)) <= 1e-9:
                return True
            return False

        def _obtener_costos_unitarios_empaque_ed(
            costo_u_pen_ref: float,
            costo_u_usd_ref: float,
            tc_ed: float,
            unids_caja_ref: int
        ) -> tuple[float, float]:
            cu_s = _flt_ed(ic_u_pen.value)
            cu_d = _flt_ed(ic_u_usd.value)
            cc_s = _flt_ed(ic_c_pen.value)
            cc_d = _flt_ed(ic_c_usd.value)
            _, calc_costo_emp, calc_unids = _obtener_resultado_calc_empaque_ed()
            mon_ce = (dd_calc_moneda_ed.value or "PEN").upper()

            exact_pen = None
            exact_usd = None

            if calc_costo_emp > 0 and calc_unids > 0:
                if mon_ce == "PEN":
                    if _coincide_razon_unitaria(cu_s, calc_costo_emp, calc_unids, permitir_cu_cero=True):
                        exact_pen = calc_costo_emp / calc_unids
                        if tc_ed > 0:
                            calc_emp_usd = calc_costo_emp / tc_ed
                            if (
                                cc_d > 0
                                and abs(cc_d - round(calc_emp_usd, 2)) <= 0.01 + 1e-9
                                and _coincide_razon_unitaria(cu_d, calc_emp_usd, calc_unids, permitir_cu_cero=True)
                            ):
                                exact_usd = cc_d / calc_unids
                            elif _coincide_razon_unitaria(cu_d, calc_emp_usd, calc_unids, permitir_cu_cero=True):
                                exact_usd = calc_emp_usd / calc_unids
                elif mon_ce == "USD":
                    if _coincide_razon_unitaria(cu_d, calc_costo_emp, calc_unids, permitir_cu_cero=True):
                        exact_usd = calc_costo_emp / calc_unids
                        calc_emp_pen = calc_costo_emp * tc_ed
                        if (
                            cc_s > 0
                            and abs(cc_s - round(calc_emp_pen, 2)) <= 0.01 + 1e-9
                            and _coincide_razon_unitaria(cu_s, calc_emp_pen, calc_unids, permitir_cu_cero=True)
                        ):
                            exact_pen = cc_s / calc_unids
                        elif _coincide_razon_unitaria(cu_s, calc_emp_pen, calc_unids, permitir_cu_cero=True):
                            exact_pen = calc_emp_pen / calc_unids

            unids_candidatas = []
            if unids_caja_ref > 1:
                unids_candidatas.append((float(unids_caja_ref), True))
            if calc_unids > 1 and float(calc_unids) != float(unids_caja_ref):
                unids_candidatas.append((float(calc_unids), False))
            prod_ref_emp = DataManager.obtener_producto_por_id(int(id_prod), prod) or prod
            for pe_cand in prod_ref_emp.get("empaques", []):
                u_cand = int(pe_cand.get("unidades_contenidas", 0) or 0)
                if u_cand > 1 and all(float(u_cand) != uc[0] for uc in unids_candidatas):
                    unids_candidatas.append((float(u_cand), False))
            uni_nuevo_cand_str = (in_emp_uni_ed.value or "").strip()
            if uni_nuevo_cand_str.isdigit() and int(uni_nuevo_cand_str) > 1:
                u_nuevo_cand = float(int(uni_nuevo_cand_str))
                if all(u_nuevo_cand != uc[0] for uc in unids_candidatas):
                    unids_candidatas.append((u_nuevo_cand, False))

            if exact_pen is None and cc_s > 0:
                for u_base, perm_cero in unids_candidatas:
                    if _coincide_razon_unitaria(cu_s, cc_s, u_base, permitir_cu_cero=perm_cero):
                        exact_pen = cc_s / u_base
                        break

            if exact_usd is None and cc_d > 0:
                for u_base, perm_cero in unids_candidatas:
                    if _coincide_razon_unitaria(cu_d, cc_d, u_base, permitir_cu_cero=perm_cero):
                        exact_usd = cc_d / u_base
                        break

            if exact_pen is not None and exact_usd is None and cu_d <= 0 and tc_ed > 0:
                exact_usd = exact_pen / tc_ed
            if exact_usd is not None and exact_pen is None and cu_s <= 0:
                exact_pen = exact_usd * tc_ed

            return (
                exact_pen if exact_pen is not None else costo_u_pen_ref,
                exact_usd if exact_usd is not None else costo_u_usd_ref,
            )

        def _evaluar_utilidad_margen_ed(pv_s: float, costo_s: float, pv_d: float, costo_d: float, prefijo: str = "") -> tuple[str, str, str, str]:
            partes = []
            hay_perdida = False
            res_s = _calcular_utilidad_margen(pv_s, costo_s)
            if res_s is not None:
                util_s, _, txt_s = res_s
                partes.append(f"S/ {txt_s}")
                if util_s < -1e-9:
                    hay_perdida = True
            res_d = _calcular_utilidad_margen(pv_d, costo_d)
            if res_d is not None:
                util_d, _, txt_d = res_d
                partes.append(f"$ {txt_d}")
                if util_d < -1e-9:
                    hay_perdida = True
            if not partes:
                return f"{prefijo}S/ 0.00 (0.0%)", "#475569", "#F1F5F9", "#CBD5E1"
            txt_final = f"{prefijo}" + " | ".join(partes)
            if hay_perdida:
                return txt_final, ft.colors.RED_700, "#FEE2E2", ft.colors.RED_400
            return txt_final, "#065F46", "#DCFCE7", "#10B981"

        def renderizar_empaques_ed(costos_u_emp: tuple[float, float] | None = None):
            lista_empaques_ed_ui.controls.clear()
            prod_actual = DataManager.obtener_producto_por_id(int(id_prod), {})
            empaques_act = prod_actual.get("empaques", [])
            if not empaques_act:
                lista_empaques_ed_ui.controls.append(
                    ft.Text("Sin empaques adicionales registrados.", size=11, italic=True, color="#64748B")
                )
                return

            if costos_u_emp is not None:
                costo_u_pen_emp, costo_u_usd_emp = costos_u_emp
            else:
                costo_u_pen_emp, costo_u_usd_emp = _obtener_costos_unitarios_empaque_ed(*_obtener_costos_unitarios_ed())
            for pe in empaques_act:
                pe_id = pe["id"]
                unids_pe = max(1, int(pe.get("unidades_contenidas", 1) or 1))
                pv_pe_s = float(pe.get("precio_venta_soles", 0.0) or 0.0)
                pv_pe_d = float(pe.get("precio_venta_dolares", 0.0) or 0.0)
                costo_pe_s = costo_u_pen_emp * unids_pe
                costo_pe_d = costo_u_usd_emp * unids_pe
                txt_m_pe, col_m_pe, bg_m_pe, brd_m_pe = _evaluar_utilidad_margen_ed(
                    pv_pe_s, costo_pe_s, pv_pe_d, costo_pe_d, prefijo="Util: "
                )
                lista_empaques_ed_ui.controls.append(
                    ft.Container(
                        padding=ft.padding.symmetric(horizontal=8, vertical=4),
                        bgcolor=ft.colors.WHITE,
                        border=ft.border.all(1, "#CBD5E1"),
                        border_radius=6,
                        content=ft.Row([
                            ft.Icon(ft.icons.INVENTORY_2_OUTLINED, size=15, color="#059669"),
                            ft.Column([
                                ft.Text(
                                    f"{pe['nombre_empaque']} (x{unids_pe} uds) — S/ {pv_pe_s:.2f} | $ {pv_pe_d:.2f}",
                                    size=11,
                                    weight=ft.FontWeight.BOLD,
                                    color="#0F172A"
                                ),
                                ft.Container(
                                    padding=ft.padding.symmetric(horizontal=6, vertical=2),
                                    bgcolor=bg_m_pe,
                                    border=ft.border.all(1, brd_m_pe),
                                    border_radius=4,
                                    content=ft.Text(txt_m_pe, size=10, weight=ft.FontWeight.BOLD, color=col_m_pe)
                                )
                            ], spacing=2, expand=True, tight=True),
                            ft.IconButton(
                                icon=ft.icons.DELETE_OUTLINE,
                                icon_color=ft.colors.RED_600,
                                icon_size=16,
                                width=26,
                                height=26,
                                style=ft.ButtonStyle(padding=0),
                                tooltip="Eliminar empaque",
                                on_click=lambda ev, eid=pe_id: eliminar_empaque_ed_bd(eid)
                            )
                        ], spacing=6)
                    )
                )

        def recalcular_margenes_edicion(ev=None, actualizar_ui_modal: bool = True):
            costo_u_pen_ref, costo_u_usd_ref, tc_ed, unids_caja_ref = _obtener_costos_unitarios_ed()
            costo_u_pen_emp, costo_u_usd_emp = _obtener_costos_unitarios_empaque_ed(
                costo_u_pen_ref, costo_u_usd_ref, tc_ed, unids_caja_ref
            )

            # 1. Precio por Unidad
            txt_u, col_u, bg_u, brd_u = _evaluar_utilidad_margen_ed(
                _flt_ed(ip_u_pen.value), costo_u_pen_ref,
                _flt_ed(ip_u_usd.value), costo_u_usd_ref,
                prefijo="Util Unid: "
            )
            lbl_util_uni_ed.value = txt_u
            lbl_util_uni_ed.color = col_u
            badge_util_uni_ed.bgcolor = bg_u
            badge_util_uni_ed.border = ft.border.all(1, brd_u)

            # 2. Precio Empaque Base
            cc_s = _flt_ed(ic_c_pen.value)
            cc_d = _flt_ed(ic_c_usd.value)
            costo_emp_s = cc_s if cc_s > 0 else ((cc_d * tc_ed) if cc_d > 0 else (costo_u_pen_emp * unids_caja_ref))
            costo_emp_d = cc_d if cc_d > 0 else ((cc_s / tc_ed) if (cc_s > 0 and tc_ed > 0) else (costo_u_usd_emp * unids_caja_ref))
            txt_eb, col_eb, bg_eb, brd_eb = _evaluar_utilidad_margen_ed(
                _flt_ed(ip_emp_pen.value), costo_emp_s,
                _flt_ed(ip_emp_usd.value), costo_emp_d,
                prefijo="Util Emp: "
            )
            lbl_util_emp_base_ed.value = txt_eb
            lbl_util_emp_base_ed.color = col_eb
            badge_util_emp_base_ed.bgcolor = bg_eb
            badge_util_emp_base_ed.border = ft.border.all(1, brd_eb)

            # 3. Formulario de Nuevo Empaque en este modal (razón exacta o costo_unitario .4f * unidades_contenidas)
            uni_nuevo_str = (in_emp_uni_ed.value or "").strip()
            unids_nuevo = int(uni_nuevo_str) if (uni_nuevo_str.isdigit() and int(uni_nuevo_str) > 0) else 0
            costo_ne_s = costo_u_pen_emp * unids_nuevo if unids_nuevo > 0 else 0.0
            costo_ne_d = costo_u_usd_emp * unids_nuevo if unids_nuevo > 0 else 0.0
            txt_ne, col_ne, bg_ne, brd_ne = _evaluar_utilidad_margen_ed(
                _flt_ed(in_emp_pen_ed.value), costo_ne_s,
                _flt_ed(in_emp_usd_ed.value), costo_ne_d,
                prefijo=f"Nuevo Empaque (x{unids_nuevo}) — Util: " if unids_nuevo > 0 else "Nuevo Empaque — Util: "
            )
            lbl_util_nuevo_emp_ed.value = txt_ne
            lbl_util_nuevo_emp_ed.color = col_ne
            badge_util_nuevo_emp_ed.bgcolor = bg_ne
            badge_util_nuevo_emp_ed.border = ft.border.all(1, brd_ne)

            # 4. Empaques dinámicos existentes en producto_empaques
            renderizar_empaques_ed((costo_u_pen_emp, costo_u_usd_emp))
            if actualizar_ui_modal and self.page:
                self.page.update()

        for ctrl_ed_calc in (
            ic_u_pen, ic_u_usd, ic_c_pen, ic_c_usd,
            ip_u_pen, ip_u_usd, ip_emp_pen, ip_emp_usd,
            in_emp_uni_ed, in_emp_pen_ed, in_emp_usd_ed
        ):
            ctrl_ed_calc.on_change = recalcular_margenes_edicion

        def recalcular_calc_empaque_ed(ev=None, actualizar_ui_modal: bool = True):
            if ev is not None:
                calc_estado_mod["modificado"] = True
            mon_ce = (dd_calc_moneda_ed.value or "PEN").upper()
            simb_ce = "$" if mon_ce == "USD" else "S/"
            btn_aplicar_calc_emp_ed.text = f"Aplicar a {simb_ce}"

            costo_uni_res, _, _ = _obtener_resultado_calc_empaque_ed()
            if costo_uni_res > 0:
                lbl_res_calc_emp_ed.value = (
                    f"Costo Unitario Resultante: {simb_ce} {costo_uni_res:.4f}  "
                    f"(Ref. 2 dec.: {simb_ce} {costo_uni_res:.2f})"
                )
                lbl_res_calc_emp_ed.color = "#1E3A8A"
                badge_res_calc_emp_ed.bgcolor = "#EFF6FF"
                badge_res_calc_emp_ed.border = ft.border.all(1, "#93C5FD")
            else:
                lbl_res_calc_emp_ed.value = "Costo Unitario Resultante: — (Ingresa costo del empaque y unidades > 0)"
                lbl_res_calc_emp_ed.color = "#64748B"
                badge_res_calc_emp_ed.bgcolor = "#F8FAFC"
                badge_res_calc_emp_ed.border = ft.border.all(1, "#CBD5E1")

            if ev is not None:
                recalcular_margenes_edicion(actualizar_ui_modal=False)

            if actualizar_ui_modal and self.page:
                self.page.update()

        def al_cambiar_empaque_calc_ed(ev):
            calc_estado_mod["modificado"] = True
            clave_sel = str(dd_calc_empaque_ed.value or "__MANUAL__")
            if clave_sel != "__MANUAL__" and ":" in clave_sel:
                unids_part = clave_sel.split(":")[-1]
                if unids_part.isdigit() and int(unids_part) > 0:
                    in_calc_unids_ed.value = unids_part
            recalcular_calc_empaque_ed(actualizar_ui_modal=True)

        def al_cambiar_unids_manual_calc_ed(ev):
            calc_estado_mod["modificado"] = True
            clave_sel = str(dd_calc_empaque_ed.value or "__MANUAL__")
            val_txt = (in_calc_unids_ed.value or "").strip()
            if clave_sel != "__MANUAL__" and ":" in clave_sel:
                if clave_sel.split(":")[-1] != val_txt:
                    dd_calc_empaque_ed.value = "__MANUAL__"
            recalcular_calc_empaque_ed(actualizar_ui_modal=True)

        def _refrescar_opciones_calc_empaque_ed():
            nuevas_ops, nueva_key_def, nuevas_unids_def = _construir_opciones_calc_empaque_ed()
            claves_validas = {op.key for op in nuevas_ops}
            dd_calc_empaque_ed.options = nuevas_ops
            if dd_calc_empaque_ed.value not in claves_validas:
                dd_calc_empaque_ed.value = nueva_key_def
                in_calc_unids_ed.value = str(nuevas_unids_def)

        def aplicar_costo_calc_empaque_ed(ev):
            costo_uni_res, costo_emp_v, unids_v = _obtener_resultado_calc_empaque_ed()
            if costo_uni_res <= 0 or costo_emp_v <= 0 or unids_v <= 0:
                self.mostrar_mensaje("⚠️ Ingresa un costo del empaque y cantidad de unidades válidos (> 0).", ft.colors.RED)
                return

            calc_estado_mod["modificado"] = True
            tc_act = float(getattr(DataManager, "tc_actual", 3.75) or 3.75)
            if tc_act <= 0:
                tc_act = 3.75

            mon_ce = (dd_calc_moneda_ed.value or "PEN").upper()
            if mon_ce == "USD":
                costo_u_usd = costo_uni_res
                costo_u_pen = costo_uni_res * tc_act
                costo_c_usd = costo_emp_v
                costo_c_pen = costo_emp_v * tc_act
            else:
                costo_u_pen = costo_uni_res
                costo_u_usd = costo_uni_res / tc_act
                costo_c_pen = costo_emp_v
                costo_c_usd = costo_emp_v / tc_act

            ic_u_pen.visible = True
            ic_u_usd.visible = True
            ic_c_pen.visible = True
            ic_c_usd.visible = True
            ic_u_pen.value = f"{costo_u_pen:.4f}"
            ic_u_usd.value = f"{costo_u_usd:.4f}"
            ic_c_pen.value = f"{costo_c_pen:.2f}"
            ic_c_usd.value = f"{costo_c_usd:.2f}"

            for ctrl_c_vis in (ic_u_pen, ic_u_usd, ic_c_pen, ic_c_usd):
                ctrl_c_vis.col = {"sm": 6, "md": 3}

            recalcular_calc_empaque_ed(actualizar_ui_modal=False)
            recalcular_margenes_edicion(actualizar_ui_modal=False)
            self.mostrar_mensaje(
                f"✅ Aplicado: Unid S/ {costo_u_pen:.4f} | $ {costo_u_usd:.4f} — "
                f"Empaque S/ {costo_c_pen:.2f} | $ {costo_c_usd:.2f} (TC {tc_act:.3f}).",
                ft.colors.GREEN_700
            )

        dd_calc_empaque_ed.on_change = al_cambiar_empaque_calc_ed
        in_calc_unids_ed.on_change = al_cambiar_unids_manual_calc_ed
        dd_calc_moneda_ed.on_change = recalcular_calc_empaque_ed
        in_calc_costo_emp_ed.on_change = recalcular_calc_empaque_ed
        btn_aplicar_calc_emp_ed.on_click = aplicar_costo_calc_empaque_ed

        panel_calc_costo_empaque_ed = ft.Container(
            padding=10,
            bgcolor="#F8FAFC",
            border=ft.border.all(1, "#CBD5E1"),
            border_radius=10,
            content=ft.Column([
                ft.Row([
                    ft.Icon(ft.icons.CALCULATE_OUTLINED, size=17, color="#2563EB"),
                    ft.Text(
                        "Calculadora de Costo Unitario por Empaque",
                        size=12,
                        weight=ft.FontWeight.BOLD,
                        color="#1E293B"
                    )
                ], spacing=6),
                ft.ResponsiveRow([
                    dd_calc_empaque_ed,
                    in_calc_unids_ed,
                    dd_calc_moneda_ed,
                    in_calc_costo_emp_ed,
                    btn_aplicar_calc_emp_ed
                ], vertical_alignment=ft.CrossAxisAlignment.CENTER),
                badge_res_calc_emp_ed
            ], spacing=6, tight=True)
        )

        def agregar_empaque_ed_bd(ev):
            nom_e = (in_emp_nom_ed.value or "").strip()
            uni_str = (in_emp_uni_ed.value or "").strip()
            if not nom_e:
                self.mostrar_mensaje("⚠️ Ingresa el nombre del empaque (ej. Six Pack, Plancha).", ft.colors.RED)
                return
            if not uni_str.isdigit() or int(uni_str) <= 0:
                self.mostrar_mensaje("⚠️ Las unidades contenidas deben ser mayores a 0.", ft.colors.RED)
                return
            try:
                p_s = float(str(in_emp_pen_ed.value or "0").replace(",", ".").strip() or 0.0)
                p_d = float(str(in_emp_usd_ed.value or "0").replace(",", ".").strip() or 0.0)
            except ValueError:
                self.mostrar_mensaje("⚠️ Ingresa precios numéricos válidos.", ft.colors.RED)
                return

            try:
                with obtener_cursor(commit=True) as cursor:
                    cursor.execute(
                        """INSERT INTO producto_empaques
                           (id_producto, nombre_empaque, unidades_contenidas, precio_venta_soles, precio_venta_dolares)
                           VALUES (%s, %s, %s, %s, %s)""",
                        (id_prod, nom_e, int(uni_str), p_s, p_d)
                    )
                in_emp_nom_ed.value = ""
                in_emp_uni_ed.value = "6"
                in_emp_pen_ed.value = "0.00"
                in_emp_usd_ed.value = "0.00"
                self._notificar_actualizacion_cache_pos()
                _refrescar_opciones_calc_empaque_ed()
                recalcular_calc_empaque_ed(actualizar_ui_modal=False)
                recalcular_margenes_edicion(actualizar_ui_modal=False)
                self.filtrar_tabla_inventario_memoria(actualizar_ui=False)
                self.mostrar_mensaje(f"✅ Empaque '{nom_e}' añadido.", ft.colors.GREEN)
            except Exception as ex:
                self.mostrar_mensaje(f"❌ Error al añadir empaque: {ex}", ft.colors.RED)

        def eliminar_empaque_ed_bd(id_empaque: int):
            try:
                with obtener_cursor(commit=True) as cursor:
                    cursor.execute("DELETE FROM producto_empaques WHERE id = %s", (id_empaque,))
                self._notificar_actualizacion_cache_pos()
                _refrescar_opciones_calc_empaque_ed()
                recalcular_calc_empaque_ed(actualizar_ui_modal=False)
                recalcular_margenes_edicion(actualizar_ui_modal=False)
                self.filtrar_tabla_inventario_memoria(actualizar_ui=False)
                self.mostrar_mensaje("🗑️ Empaque eliminado.", ft.colors.ORANGE_800)
            except Exception as ex:
                self.mostrar_mensaje(f"❌ Error al eliminar empaque: {ex}", ft.colors.RED)

        recalcular_calc_empaque_ed(actualizar_ui_modal=False)
        recalcular_margenes_edicion(actualizar_ui_modal=False)

        panel_precios_base_ed = ft.Container(
            col={"sm": 12, "md": 5},
            padding=12,
            bgcolor="#F8FAFC",
            border=ft.border.all(1, "#E2E8F0"),
            border_radius=10,
            content=ft.Column([
                ft.Row([
                    ft.Text("Precios Base (Unidad y Empaque)", size=12, weight=ft.FontWeight.BOLD, color="#0F172A", expand=True),
                    ft.Text(f"TC: {DataManager.formatear_tc(DataManager.tc_actual)}", size=11, weight=ft.FontWeight.W_600, color="#2563EB")
                ]),
                ft.ResponsiveRow([ip_u_pen, ip_u_usd]),
                badge_util_uni_ed,
                ft.ResponsiveRow([ip_emp_pen, ip_emp_usd]),
                badge_util_emp_base_ed
            ], spacing=6, tight=True)
        )

        panel_empaques_extra_ed = ft.Container(
            col={"sm": 12, "md": 7},
            padding=12,
            bgcolor="#F0FDF4",
            border=ft.border.all(1, "#BBF7D0"),
            border_radius=10,
            content=ft.Column([
                ft.Row([
                    ft.Icon(ft.icons.INVENTORY_ROUNDED, size=16, color="#059669"),
                    ft.Text("Empaques Adicionales (Six Pack, Plancha, Caja...)", size=12, weight=ft.FontWeight.BOLD, color="#065F46")
                ], spacing=6),
                ft.Container(
                    padding=ft.padding.only(top=6),
                    content=ft.ResponsiveRow([
                        in_emp_nom_ed,
                        in_emp_uni_ed,
                        in_emp_pen_ed,
                        in_emp_usd_ed,
                        ft.ElevatedButton(
                            "+",
                            bgcolor="#059669",
                            color=ft.colors.WHITE,
                            height=42,
                            tooltip="Añadir empaque",
                            col={"sm": 12, "md": 2},
                            on_click=agregar_empaque_ed_bd
                        )
                    ], spacing=6)
                ),
                badge_util_nuevo_emp_ed,
                lista_empaques_ed_ui
            ], spacing=6, tight=True)
        )

        def guardar_edicion(e):
            try:
                raw_emp_c = str(dd_calc_empaque_ed.value or "").strip()[:80]
                raw_uni_c = str(in_calc_unids_ed.value or "").replace(",", ".").strip()
                raw_mon_c = str(dd_calc_moneda_ed.value or "").strip().upper()[:10]
                raw_cto_c = str(in_calc_costo_emp_ed.value or "").replace(",", ".").strip()

                try:
                    uni_c_num = int(float(raw_uni_c)) if raw_uni_c else None
                    val_calc_uni = uni_c_num if (uni_c_num is not None and uni_c_num > 0) else None
                except ValueError:
                    val_calc_uni = None

                try:
                    cto_c_num = round(float(raw_cto_c), 4) if raw_cto_c else None
                    val_calc_cto = cto_c_num if (cto_c_num is not None and cto_c_num > 0) else None
                except ValueError:
                    val_calc_cto = None

                val_calc_emp = raw_emp_c if raw_emp_c else None
                val_calc_mon = raw_mon_c if raw_mon_c in ("PEN", "USD") else None

                if not tenia_calc_guardado and not calc_estado_mod["modificado"] and val_calc_cto is None:
                    val_calc_emp = None
                    val_calc_uni = None
                    val_calc_mon = None
                    val_calc_cto = None

                def _ejecutar_update_prod():
                    with obtener_cursor(commit=True) as cursor:
                        cursor.execute("""
                            UPDATE productos
                            SET nombre=%s, presentacion=%s, categoria=%s, grupo_surtido=%s,
                                codigo_barras=%s, codigo_producto=%s,
                                costo_uni_pen=%s, costo_uni_usd=%s, costo_caja_pen=%s, costo_caja_usd=%s,
                                precio_uni_pen=%s, precio_uni_usd=%s, precio_caja_pen=%s, precio_caja_usd=%s,
                                calc_empaque=%s, calc_unidades=%s, calc_moneda=%s, calc_costo_empaque=%s
                            WHERE id_producto = %s
                        """, (
                            in_n.value.strip(),
                            in_p.value.strip(),
                            dr_c.value,
                            in_g.value.strip().upper(),
                            in_cb.value.strip(),
                            in_sku.value.strip(),
                            _flt_ed(ic_u_pen.value),
                            _flt_ed(ic_u_usd.value),
                            _flt_ed(ic_c_pen.value),
                            _flt_ed(ic_c_usd.value),
                            _flt_ed(ip_u_pen.value),
                            _flt_ed(ip_u_usd.value),
                            _flt_ed(ip_emp_pen.value),
                            _flt_ed(ip_emp_usd.value),
                            val_calc_emp,
                            val_calc_uni,
                            val_calc_mon,
                            val_calc_cto,
                            id_prod
                        ))

                try:
                    _ejecutar_update_prod()
                except Exception as ex_upd:
                    if "1054" in str(ex_upd) or "Unknown column" in str(ex_upd):
                        asegurar_columnas_calculadora_productos()
                        _ejecutar_update_prod()
                    else:
                        raise

                if in_orden.value and in_orden.value.strip().isdigit():
                    nuevo_ord = int(in_orden.value.strip())
                    if nuevo_ord != ord_val:
                        self.reordenar_producto(id_prod, nuevo_ord)

                self.page.close(dlg)
                self._notificar_actualizacion_cache_pos()
                self._calcular_stock_por_sede_memoria(consultar_bd=False)
                self.filtrar_tabla_inventario_memoria(actualizar_ui=False, reiniciar_pagina=False)
                self.mostrar_mensaje("✅ Producto actualizado", ft.colors.GREEN)
            except Exception as ex:
                self.mostrar_mensaje(f"❌ Error: {ex}", ft.colors.RED)

        dlg = ft.AlertDialog(
            title=ft.Text("Modificar Producto", weight=ft.FontWeight.BOLD),
            content=ft.Container(width=880, content=ft.Column([
                ft.ResponsiveRow([in_sku, in_cb, in_orden]),
                ft.ResponsiveRow([in_n, in_p]),
                ft.ResponsiveRow([bloque_cat_ed, bloque_grupo_ed]),
                ft.Divider(),
                ft.Text("COSTOS DE COMPRA", weight=ft.FontWeight.BOLD, color=ft.colors.RED_700),
                ft.ResponsiveRow([ic_u_pen, ic_u_usd, ic_c_pen, ic_c_usd]),
                panel_calc_costo_empaque_ed,
                ft.Divider(),
                ft.Text("PRECIOS DE VENTA", weight=ft.FontWeight.BOLD, color=ft.colors.GREEN_700),
                ft.ResponsiveRow([panel_precios_base_ed, panel_empaques_extra_ed])
            ], scroll=ft.ScrollMode.AUTO, tight=True)),
            actions=[
                ft.TextButton("Cancelar", on_click=lambda e: self.page.close(dlg)),
                ft.ElevatedButton("Guardar", bgcolor=ft.colors.GREEN, color=ft.colors.WHITE, on_click=guardar_edicion)
            ]
        )
        self.page.open(dlg)

    def confirmar_eliminacion(self, id_prod, nombre_prod):
        def borrar_bd(e):
            try:
                with obtener_cursor(commit=True) as cursor:
                    cursor.execute("DELETE FROM producto_empaques WHERE id_producto = %s", (id_prod,))
                    cursor.execute("DELETE FROM productos WHERE id_producto = %s", (id_prod,))
                self.page.close(dlg)
                self._notificar_actualizacion_cache_pos()
                self._calcular_stock_por_sede_memoria(consultar_bd=False)
                self.filtrar_tabla_inventario_memoria(actualizar_ui=False, reiniciar_pagina=False)
                self.mostrar_mensaje(f"🗑️ '{nombre_prod}' eliminado", ft.colors.RED)
            except Exception as err:
                self.page.close(dlg)
                self.mostrar_mensaje(f"❌ Error DB: {err}", ft.colors.RED)

        dlg = ft.AlertDialog(
            title=ft.Text("Confirmar Eliminación", color=ft.colors.RED, weight=ft.FontWeight.BOLD),
            content=ft.Text(f"¿Estás seguro de eliminar '{nombre_prod}'?"),
            actions=[
                ft.TextButton("Cancelar", on_click=lambda e: self.page.close(dlg)),
                ft.ElevatedButton("Eliminar", bgcolor=ft.colors.RED, color=ft.colors.WHITE, on_click=borrar_bd)
            ]
        )
        self.page.open(dlg)

    # --- EXCEL (SIN CAMPOS OBSOLETOS) ---
    def procesar_excel(self, e: ft.FilePickerResultEvent):
        if not e.files or not self.tiene_permiso():
            return
        try:
            df = pd.read_excel(e.files[0].path)
            df.columns = [str(c).strip().lower() for c in df.columns]
            columnas_presentes = set(df.columns)

            tiene_col_cc_pen = "costo_caja_pen" in columnas_presentes
            tiene_col_cc_usd = "costo_caja_usd" in columnas_presentes
            tiene_col_cod_prod = "codigo_producto" in columnas_presentes
            tiene_col_cod_barras = "codigo_barras" in columnas_presentes

            def to_float(val):
                try:
                    v = float(val)
                    return v if not pd.isna(v) else 0.0
                except (ValueError, TypeError):
                    return 0.0

            def limpiar_codigo(val) -> str:
                if val is None or pd.isna(val):
                    return ""
                if isinstance(val, int):
                    return str(val).strip()
                if isinstance(val, float):
                    return str(int(val)).strip() if val.is_integer() else str(val).strip()
                s = str(val).strip()
                if s.lower() == "nan":
                    return ""
                if s.endswith(".0") and s[:-2].isdigit():
                    return s[:-2]
                return s

            with obtener_cursor(commit=True) as cursor:
                cursor.execute("""
                    SELECT id_producto, nombre, presentacion,
                           COALESCE(costo_caja_pen, 0), COALESCE(costo_caja_usd, 0),
                           COALESCE(codigo_producto, ''), COALESCE(codigo_barras, '')
                    FROM productos
                """)
                productos_existentes = {}
                for row_p in cursor.fetchall():
                    clave_p = (
                        str(row_p[1] or "").strip().lower(),
                        str(row_p[2] or "UNIDAD").strip().lower()
                    )
                    productos_existentes[clave_p] = (
                        int(row_p[0]),
                        float(row_p[3] or 0.0),
                        float(row_p[4] or 0.0),
                        str(row_p[5] or "").strip(),
                        str(row_p[6] or "").strip(),
                    )

                cursor.execute("SELECT COALESCE(MAX(orden), 0) FROM productos")
                siguiente_orden = int(cursor.fetchone()[0] or 0)

                for _, fila in df.iterrows():
                    nombre = str(fila.get("nombre", "")).strip()
                    if not nombre or nombre.lower() == "nan":
                        continue
                    pres = str(fila.get("presentacion", "UNIDAD")).strip()
                    if not pres or pres.lower() == "nan":
                        pres = "UNIDAD"
                    cat = str(fila.get("categoria", "LICOR")).strip().upper()
                    if not cat or cat.lower() == "nan":
                        cat = "LICOR"
                    grupo = str(fila.get("grupo_surtido", "")).strip().upper()
                    if grupo.lower() == "nan":
                        grupo = ""

                    try:
                        val_st = fila.get("stock", 0)
                        st = 0 if pd.isna(val_st) else int(float(val_st))
                    except (ValueError, TypeError):
                        st = 0

                    c_u_pen = to_float(fila.get("costo_uni_pen", 0))
                    c_u_usd = to_float(fila.get("costo_uni_usd", 0))
                    p_u_pen = to_float(fila.get("precio_uni_pen", 0))
                    p_u_usd = to_float(fila.get("precio_uni_usd", 0))
                    p_caja_pen = to_float(fila.get("precio_caja_pen", 0))
                    p_caja_usd = to_float(fila.get("precio_caja_usd", 0))

                    clave_busqueda = (nombre.lower(), pres.lower())
                    existente = productos_existentes.get(clave_busqueda)
                    if existente:
                        id_exist, prev_cc_pen, prev_cc_usd, prev_cod_prod, prev_cod_barras = existente
                        c_caja_pen = to_float(fila.get("costo_caja_pen", 0)) if tiene_col_cc_pen else prev_cc_pen
                        c_caja_usd = to_float(fila.get("costo_caja_usd", 0)) if tiene_col_cc_usd else prev_cc_usd
                        cod_prod = limpiar_codigo(fila.get("codigo_producto", "")) if tiene_col_cod_prod else prev_cod_prod
                        cod_barras = limpiar_codigo(fila.get("codigo_barras", "")) if tiene_col_cod_barras else prev_cod_barras

                        cursor.execute("""
                            UPDATE productos SET stock = %s, categoria = %s, grupo_surtido = %s,
                                   codigo_barras = %s, codigo_producto = %s,
                                   costo_uni_pen = %s, costo_uni_usd = %s,
                                   costo_caja_pen = %s, costo_caja_usd = %s,
                                   precio_uni_pen = %s, precio_uni_usd = %s,
                                   precio_caja_pen = %s, precio_caja_usd = %s
                            WHERE id_producto = %s
                        """, (
                            st, cat, grupo, cod_barras, cod_prod,
                            c_u_pen, c_u_usd, c_caja_pen, c_caja_usd,
                            p_u_pen, p_u_usd, p_caja_pen, p_caja_usd,
                            id_exist
                        ))
                        productos_existentes[clave_busqueda] = (id_exist, c_caja_pen, c_caja_usd, cod_prod, cod_barras)
                    else:
                        siguiente_orden += 1
                        c_caja_pen = to_float(fila.get("costo_caja_pen", 0)) if tiene_col_cc_pen else 0.0
                        c_caja_usd = to_float(fila.get("costo_caja_usd", 0)) if tiene_col_cc_usd else 0.0
                        cod_prod = limpiar_codigo(fila.get("codigo_producto", "")) if tiene_col_cod_prod else ""
                        cod_barras = limpiar_codigo(fila.get("codigo_barras", "")) if tiene_col_cod_barras else ""

                        cursor.execute("""
                            INSERT INTO productos (nombre, presentacion, categoria, grupo_surtido, stock,
                                                   codigo_barras, codigo_producto, orden,
                                                   costo_uni_pen, costo_uni_usd, costo_caja_pen, costo_caja_usd,
                                                   precio_uni_pen, precio_uni_usd, precio_caja_pen, precio_caja_usd)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """, (
                            nombre, pres, cat, grupo, st,
                            cod_barras, cod_prod, siguiente_orden,
                            c_u_pen, c_u_usd, c_caja_pen, c_caja_usd,
                            p_u_pen, p_u_usd, p_caja_pen, p_caja_usd
                        ))
                        nuevo_id_p = int(cursor.lastrowid or 0)
                        productos_existentes[clave_busqueda] = (nuevo_id_p, c_caja_pen, c_caja_usd, cod_prod, cod_barras)

            self._notificar_actualizacion_cache_pos()
            self.cargar_datos_inventario(recargar_bd=True)
            self.mostrar_mensaje("✅ Excel procesado e inventario actualizado.", ft.colors.GREEN)
        except Exception as ex:
            logger.exception("Error procesando importación Excel de inventario: %s", ex)
            self.mostrar_mensaje(f"❌ Error Excel: {ex}", ft.colors.RED)

    def exportar_excel(self, e):
        try:
            with obtener_cursor() as cursor:
                cursor.execute("""
                    SELECT id_producto, nombre, presentacion, categoria, grupo_surtido, stock,
                           COALESCE(codigo_barras, '') AS codigo_barras,
                           COALESCE(codigo_producto, '') AS codigo_producto,
                           costo_uni_pen, costo_uni_usd, costo_caja_pen, costo_caja_usd,
                           precio_uni_pen, precio_uni_usd, precio_caja_pen, precio_caja_usd
                    FROM productos
                    ORDER BY id_producto ASC
                """)
                df = pd.DataFrame(cursor.fetchall(), columns=[col[0] for col in cursor.description])
            dir_assets = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")
            os.makedirs(dir_assets, exist_ok=True)
            timestamp = ahora_local().strftime("%Y%m%d_%H%M%S")
            nombre_archivo = f"Inventario_LicorStore_{timestamp}_{secrets.token_urlsafe(8)}.xlsx"
            ruta = os.path.join(dir_assets, nombre_archivo)
            df.to_excel(ruta, index=False)
            self.page.launch_url(f"/{nombre_archivo}", web_window_name="_blank")
        except Exception as ex:
            logger.exception("Error exportando inventario a Excel: %s", ex)
            self.mostrar_mensaje(f"❌ Error: {ex}", ft.colors.RED)

    # --- UI PRINCIPAL ---
    def construir_interfaz(self):
        # 1. Tabla Principal con Anchos Fijos y Estilo Global
        self.lbl_header_stock = ft.Text("Stock Total", weight=ft.FontWeight.W_600, size=12, color=ui.TEXT_SECONDARY)

        def col_header(texto_o_ctrl, ancho, alineacion=ft.alignment.center_left):
            ctrl = ft.Text(texto_o_ctrl, weight=ft.FontWeight.W_600, size=12, color=ui.TEXT_SECONDARY) if isinstance(texto_o_ctrl, str) else texto_o_ctrl
            return ft.DataColumn(
                ft.Container(
                    width=ancho,
                    alignment=alineacion,
                    content=ctrl
                )
            )

        self.tabla_inventario = ui.style_table(
            ft.DataTable(
                column_spacing=12,
                horizontal_margin=12,
                columns=[
                    col_header("Pos.", 54),
                    col_header("Código / SKU", 88),
                    col_header("Producto", 195),
                    col_header("Categoría", 92),
                    col_header("Presentación", 88),
                    col_header(self.lbl_header_stock, 82, ft.alignment.center_right),
                    col_header("Costo (S/)", 78, ft.alignment.center_right),
                    col_header("Costo ($)", 72, ft.alignment.center_right),
                    col_header("P. Unit (S/)", 80, ft.alignment.center_right),
                    col_header("P. Empaque (S/)", 95, ft.alignment.center_right),
                    col_header("Estado", 96, ft.alignment.center),
                    col_header("Acciones", 192, ft.alignment.center),
                ],
                rows=[]
            ),
            min_row_height=46,
            max_row_height=58,
        )

        # 2. Selector Dinámico de Vistas por Almacén + Filtros (en tarjeta blanca)
        self.fila_selector_almacenes = ft.Row(scroll=ft.ScrollMode.AUTO, spacing=8)
        self.contenedor_selector_almacenes = ft.Container(
            padding=0,
            content=ft.Row([
                ft.Row([
                    ft.Icon(ft.icons.FILTER_ALT_OUTLINED, color=ui.TEXT_SECONDARY, size=17),
                    ft.Text("Vista por Almacén:", size=13, weight=ft.FontWeight.W_600, color=ui.TEXT_SECONDARY),
                ], spacing=6, tight=True),
                ft.Container(content=self.fila_selector_almacenes, expand=True)
            ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        )

        # Buscador Manual por texto en Memoria (0 consultas SQL en on_change)
        self.filtro_cat_inv = ui.style_input(
            ft.Dropdown(
                options=[ft.dropdown.Option(c) for c in ["TODAS", "SOLO STOCK BAJO (<= 10)"] + self.opciones_cat],
                value="TODAS",
                label="Categoría",
                col={"xs": 12, "sm": 4, "lg": 3},
                on_change=self.filtrar_tabla_inventario_memoria,
            )
        )
        self.filtro_nom_inv = ui.style_input(
            ft.TextField(
                hint_text="Buscador Manual de Productos en Memoria (Nombre, Código, SKU o Categoría)...",
                prefix_icon=ft.icons.SEARCH,
                suffix=ft.IconButton(
                    ft.icons.CLEAR,
                    icon_size=16,
                    tooltip="Limpiar búsqueda",
                    on_click=self.limpiar_busqueda_inventario
                ),
                col={"xs": 12, "sm": 8, "lg": 5},
                on_change=self.filtrar_tabla_inventario_memoria,
            )
        )

        self._pills_stock_btns = {
            "TODOS": ft.OutlinedButton(
                "Ver Todo",
                height=40,
                style=self._estilo_pill_stock(True),
                on_click=lambda _: self._seleccionar_pill_stock("TODOS")
            ),
            "BAJO": ft.OutlinedButton(
                "Stock Bajo",
                height=40,
                style=self._estilo_pill_stock(False),
                on_click=lambda _: self._seleccionar_pill_stock("BAJO")
            ),
            "AGOTADOS": ft.OutlinedButton(
                "Agotados",
                height=40,
                style=self._estilo_pill_stock(False),
                on_click=lambda _: self._seleccionar_pill_stock("AGOTADOS")
            ),
            "CON_STOCK": ft.OutlinedButton(
                "Con Stock",
                height=40,
                style=self._estilo_pill_stock(False),
                on_click=lambda _: self._seleccionar_pill_stock("CON_STOCK")
            ),
        }
        fila_pills_stock = ft.Container(
            col={"xs": 12, "lg": 4},
            content=ft.Row(
                list(self._pills_stock_btns.values()),
                scroll=ft.ScrollMode.AUTO,
                spacing=6,
                vertical_alignment=ft.CrossAxisAlignment.CENTER
            )
        )

        tarjeta_filtros = ui.card_container(
            content=ft.Column([
                self.contenedor_selector_almacenes,
                ft.Divider(height=1, color=ui.TABLE_ROW_DIVIDER),
                ft.ResponsiveRow(
                    [self.filtro_cat_inv, self.filtro_nom_inv, fila_pills_stock],
                    spacing=10,
                    run_spacing=10,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER
                )
            ], spacing=12, tight=True),
            padding=16,
        )

        self.alerta_no_encontrado = ft.Container(
            visible=False,
            padding=ft.padding.symmetric(horizontal=12, vertical=10),
            bgcolor="#FEF2F2",
            border=ft.border.all(1, "#FCA5A5"),
            border_radius=8,
            content=ft.Row([
                ft.Icon(ft.icons.SEARCH_OFF, color=ui.DANGER_DARK, size=18),
                ft.Text("No se encontraron productos con los filtros actuales.", color=ui.DANGER_DARK, size=12, weight=ft.FontWeight.W_600)
            ], spacing=8, tight=True)
        )

        # 3. Modal / Vista Detalle de Desglose de Stock por Almacenes
        self.lbl_titulo_desglose = ft.Text("", size=16, weight=ft.FontWeight.BOLD, color="#0F172A")
        self.lbl_resumen_desglose = ft.Text("", size=13, weight=ft.FontWeight.W_600, color="#475569")
        self.fila_tarjetas_desglose = ft.ResponsiveRow([], spacing=12, run_spacing=12)

        self.dialogo_desglose_almacenes = ft.AlertDialog(
            title=ft.Row([
                ft.Icon(ft.icons.WAREHOUSE_ROUNDED, color="#0D9488", size=26),
                ft.Text("Desglose de Stock por Almacén", weight=ft.FontWeight.BOLD)
            ], spacing=8),
            content=ft.Container(
                width=680,
                content=ft.Column([
                    ft.Container(
                        padding=ft.padding.symmetric(horizontal=12, vertical=8),
                        bgcolor="#F8FAFC",
                        border_radius=8,
                        border=ft.border.all(1, "#E2E8F0"),
                        content=ft.Row([
                            ft.Icon(ft.icons.INVENTORY_2_OUTLINED, color="#2563EB", size=20),
                            ft.Column([
                                self.lbl_titulo_desglose,
                                self.lbl_resumen_desglose
                            ], spacing=2, expand=True)
                        ], spacing=10)
                    ),
                    ft.Divider(height=8),
                    self.fila_tarjetas_desglose
                ], tight=True, spacing=10)
            ),
            actions=[
                ft.TextButton("Cerrar", on_click=self.cerrar_desglose_almacenes),
                ft.ElevatedButton(
                    "Trasladar este Producto",
                    icon=ft.icons.LOCAL_SHIPPING,
                    bgcolor="#2563EB",
                    color=ft.colors.WHITE,
                    on_click=self.ir_a_traslado_desde_desglose
                )
            ]
        )
        if self.dialogo_desglose_almacenes not in self.page.overlay:
            self.page.overlay.append(self.dialogo_desglose_almacenes)

        # 4. Sección integrada: "Traslados en Tránsito" agrupados por Lote
        self.badge_contador_transito = ft.Text("0 lote(s) en tránsito", size=11, weight=ft.FontWeight.BOLD, color=ui.TEXT_MUTED)
        self.badge_contador_transito_container = ft.Container(
            padding=ft.padding.symmetric(horizontal=10, vertical=4),
            bgcolor=ui.CANVAS_BG,
            border_radius=12,
            content=self.badge_contador_transito
        )

        self.tabla_en_transito = ui.style_table(
            ft.DataTable(
                column_spacing=18,
                horizontal_margin=12,
                columns=[
                    ft.DataColumn(ft.Text("Código Lote", weight=ft.FontWeight.W_600, size=12, color=ui.TEXT_SECONDARY)),
                    ft.DataColumn(ft.Text("Contenido del Bloque", weight=ft.FontWeight.W_600, size=12, color=ui.TEXT_SECONDARY)),
                    ft.DataColumn(ft.Text("Almacén Origen", weight=ft.FontWeight.W_600, size=12, color=ui.TEXT_SECONDARY)),
                    ft.DataColumn(ft.Text("Almacén Destino", weight=ft.FontWeight.W_600, size=12, color=ui.TEXT_SECONDARY)),
                    ft.DataColumn(ft.Text("Total Uds", weight=ft.FontWeight.W_600, size=12, color=ui.TEXT_SECONDARY)),
                    ft.DataColumn(ft.Text("Fecha Salida", weight=ft.FontWeight.W_600, size=12, color=ui.TEXT_SECONDARY)),
                    ft.DataColumn(ft.Text("Estado", weight=ft.FontWeight.W_600, size=12, color=ui.TEXT_SECONDARY)),
                    ft.DataColumn(ft.Text("Acción (Recepción)", weight=ft.FontWeight.W_600, size=12, color=ui.TEXT_SECONDARY)),
                ],
                rows=[]
            ),
            min_row_height=44,
            max_row_height=56,
        )

        self.lbl_sin_transito = ft.Container(
            content=ft.Text(
                "No hay lotes de mercadería en tránsito pendientes de recepción.",
                size=12,
                italic=True,
                color=ui.TEXT_MUTED
            ),
            padding=12,
            alignment=ft.alignment.center,
            visible=True
        )

        self.contenedor_seccion_transito = ui.card_container(
            padding=16,
            visible=True,
            content=ft.Column([
                ft.Row([
                    ft.Row([
                        ft.Icon(ft.icons.LOCAL_SHIPPING_OUTLINED, color=ui.SUCCESS_DARK, size=20),
                        ft.Text("Traslados en Tránsito (Revisión de Lotes y Mermas)", size=15, weight=ft.FontWeight.W_700, color=ui.TEXT_PRIMARY),
                        self.badge_contador_transito_container
                    ], spacing=10, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                    ft.IconButton(
                        icon=ft.icons.REFRESH,
                        tooltip="Actualizar traslados en tránsito",
                        icon_color=ui.PRIMARY,
                        icon_size=20,
                        on_click=lambda _: self.cargar_datos_inventario(recargar_bd=True)
                    )
                ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN, vertical_alignment=ft.CrossAxisAlignment.CENTER, wrap=True),
                ft.Row([self.tabla_en_transito], scroll=ft.ScrollMode.AUTO),
                self.lbl_sin_transito
            ], spacing=10, tight=True)
        )

        # 5. Modal de "Traslado Masivo (Tipo Carrito de Compras)"
        self.dropdown_origen_traslado = ft.Dropdown(
            label="Almacén de Origen",
            options=[],
            col={"sm": 12, "md": 4},
            on_change=lambda _: self.filtrar_productos_traslado(),
            **self.estilo_input
        )
        self.dropdown_destino_traslado = ft.Dropdown(
            label="Almacén de Destino",
            options=[],
            col={"sm": 12, "md": 4},
            **self.estilo_input
        )
        self.input_obs_traslado = ft.TextField(
            label="Observación / Nota de Envío (Opcional)",
            hint_text="Ej: Envío turno mañana",
            col={"sm": 12, "md": 4},
            **self.estilo_input
        )

        self.input_buscar_prod_traslado = ft.TextField(
            label="Buscador Manual de Productos (Nombre, Código o SKU)",
            hint_text="Escribe para filtrar y agregar varios productos al lote...",
            prefix_icon=ft.icons.SEARCH,
            suffix=ft.IconButton(
                icon=ft.icons.CLEAR,
                icon_size=16,
                tooltip="Limpiar selección",
                on_click=self.limpiar_buscador_traslado
            ),
            col={"sm": 12, "md": 7},
            on_change=self.filtrar_productos_traslado,
            **self.estilo_input
        )
        self.input_cantidad_traslado = ft.TextField(
            label="Cant. a Agregar",
            value="1",
            keyboard_type=ft.KeyboardType.NUMBER,
            input_filter=ft.NumbersOnlyInputFilter(),
            text_align=ft.TextAlign.CENTER,
            col={"sm": 6, "md": 2},
            on_submit=self.agregar_item_carrito_traslado,
            **self.estilo_input
        )
        self.btn_agregar_carrito_traslado = ft.ElevatedButton(
            "Agregar a Lista",
            icon=ft.icons.ADD_SHOPPING_CART,
            bgcolor="#0D9488",
            color=ft.colors.WHITE,
            height=42,
            col={"sm": 6, "md": 3},
            on_click=self.agregar_item_carrito_traslado
        )

        self.lista_resultados_traslado = ft.ListView(spacing=2, padding=4, height=130)
        self.contenedor_resultados_traslado = ft.Container(
            content=self.lista_resultados_traslado,
            border=ft.border.all(1, "#CBD5E1"),
            border_radius=8,
            bgcolor=ft.colors.WHITE,
            visible=False
        )
        self.lbl_prod_traslado_sel = ft.Text(
            "Ningún producto seleccionado (busca arriba por texto para agregar al carrito)",
            size=12,
            weight=ft.FontWeight.BOLD,
            color="#64748B"
        )

        self.tabla_carrito_traslado = ft.DataTable(
            heading_row_color="#F1F5F9",
            heading_row_height=38,
            data_row_min_height=38,
            data_row_max_height=46,
            column_spacing=18,
            border=ft.border.all(1, "#E2E8F0"),
            border_radius=8,
            columns=[
                ft.DataColumn(ft.Text("#", weight=ft.FontWeight.BOLD, size=12)),
                ft.DataColumn(ft.Text("Producto (Presentación)", weight=ft.FontWeight.BOLD, size=12)),
                ft.DataColumn(ft.Text("Disp. Origen", weight=ft.FontWeight.BOLD, size=12)),
                ft.DataColumn(ft.Text("Cant. a Enviar", weight=ft.FontWeight.BOLD, size=12)),
                ft.DataColumn(ft.Text("Quitar", weight=ft.FontWeight.BOLD, size=12)),
            ],
            rows=[]
        )

        self.lbl_resumen_carrito_traslado = ft.Text(
            "📦 Productos en lista: 0  |  Total Unidades a Enviar: 0 uds",
            size=13,
            weight=ft.FontWeight.BOLD,
            color="#0F172A"
        )

        self.btn_confirmar_envio_traslado = ft.ElevatedButton(
            "Confirmar Envío del Lote",
            icon=ft.icons.LOCAL_SHIPPING,
            bgcolor="#2563EB",
            color=ft.colors.WHITE,
            on_click=self.enviar_traslado
        )

        self.dialogo_traslado = ft.AlertDialog(
            title=ft.Row([
                ft.Icon(ft.icons.SWAP_HORIZ_ROUNDED, color="#2563EB", size=26),
                ft.Text("Nuevo Traslado Masivo entre Sedes (Carrito de Envío)", weight=ft.FontWeight.BOLD)
            ], spacing=8),
            content=ft.Container(
                width=820,
                content=ft.Column([
                    ft.ResponsiveRow([
                        self.dropdown_origen_traslado,
                        self.dropdown_destino_traslado,
                        self.input_obs_traslado
                    ]),
                    ft.Divider(height=8),
                    ft.ResponsiveRow([
                        self.input_buscar_prod_traslado,
                        self.input_cantidad_traslado,
                        self.btn_agregar_carrito_traslado
                    ], vertical_alignment=ft.CrossAxisAlignment.CENTER),
                    self.contenedor_resultados_traslado,
                    ft.Container(
                        padding=ft.padding.symmetric(horizontal=10, vertical=6),
                        bgcolor="#F8FAFC",
                        border_radius=8,
                        border=ft.border.all(1, "#E2E8F0"),
                        content=self.lbl_prod_traslado_sel
                    ),
                    ft.Container(
                        height=210,
                        padding=4,
                        border=ft.border.all(1, "#E2E8F0"),
                        border_radius=8,
                        content=ft.Column(
                            [ft.Row([self.tabla_carrito_traslado], scroll=ft.ScrollMode.AUTO)],
                            scroll=ft.ScrollMode.AUTO
                        )
                    ),
                    ft.Row([
                        self.lbl_resumen_carrito_traslado,
                        ft.TextButton("Vaciar Lista", icon=ft.icons.CLEAR_ALL, on_click=self.limpiar_carrito_traslado)
                    ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                    ft.Text(
                        "📌 Al confirmar el envío, todo el bloque viaja junto en estado 'EN TRANSITO' y se descuenta del almacén de origen.",
                        size=12,
                        italic=True,
                        color="#64748B"
                    )
                ], tight=True, spacing=8)
            ),
            actions=[
                ft.TextButton("Cancelar", on_click=self.cerrar_modal_traslado),
                self.btn_confirmar_envio_traslado
            ]
        )
        if self.dialogo_traslado not in self.page.overlay:
            self.page.overlay.append(self.dialogo_traslado)

        # 6. Modal de "Recepción Parcial y Manejo de Excepciones (Mermas)"
        self.lbl_info_recepcion_lote = ft.Text("", size=13, weight=ft.FontWeight.BOLD, color="#1E293B")
        self.tabla_detalle_recepcion = ft.DataTable(
            heading_row_color="#F1F5F9",
            heading_row_height=40,
            data_row_min_height=44,
            data_row_max_height=54,
            column_spacing=16,
            border=ft.border.all(1, "#E2E8F0"),
            border_radius=8,
            columns=[
                ft.DataColumn(ft.Text("#", weight=ft.FontWeight.BOLD, size=12)),
                ft.DataColumn(ft.Text("Producto", weight=ft.FontWeight.BOLD, size=12)),
                ft.DataColumn(ft.Text("Cant. Enviada", weight=ft.FontWeight.BOLD, size=12)),
                ft.DataColumn(ft.Text("Estado de Recepción", weight=ft.FontWeight.BOLD, size=12)),
                ft.DataColumn(ft.Text("Observación / Motivo Merma", weight=ft.FontWeight.BOLD, size=12)),
            ],
            rows=[]
        )

        self.btn_procesar_recepcion_lote = ft.ElevatedButton(
            "Confirmar Recepción del Lote",
            icon=ft.icons.CHECK_CIRCLE_OUTLINE,
            bgcolor="#059669",
            color=ft.colors.WHITE,
            on_click=self.confirmar_recepcion_lote_bd
        )

        self.dialogo_recepcion_lote = ft.AlertDialog(
            title=ft.Row([
                ft.Icon(ft.icons.FACT_CHECK_ROUNDED, color="#059669", size=26),
                ft.Text("Revisión de Lote y Manejo de Excepciones (Mermas)", weight=ft.FontWeight.BOLD)
            ], spacing=8),
            content=ft.Container(
                width=860,
                content=ft.Column([
                    ft.Container(
                        padding=10,
                        bgcolor="#F8FAFC",
                        border_radius=8,
                        border=ft.border.all(1, "#CBD5E1"),
                        content=self.lbl_info_recepcion_lote
                    ),
                    ft.Text(
                        "Revisa cada línea del lote enviado. Si un producto se rompió o no llegó, cámbialo a 'EXTRAVIADO' o 'NO LLEGÓ': "
                        "el sistema solo sumará al almacén destino los productos marcados como 'RECIBIDO'.",
                        size=12,
                        color="#475569"
                    ),
                    ft.Container(
                        height=280,
                        content=ft.Column(
                            [ft.Row([self.tabla_detalle_recepcion], scroll=ft.ScrollMode.AUTO)],
                            scroll=ft.ScrollMode.AUTO
                        )
                    )
                ], tight=True, spacing=10)
            ),
            actions=[
                ft.TextButton("Cancelar", on_click=self.cerrar_modal_recepcion_lote),
                self.btn_procesar_recepcion_lote
            ]
        )
        if self.dialogo_recepcion_lote not in self.page.overlay:
            self.page.overlay.append(self.dialogo_recepcion_lote)

        self.btn_pag_anterior = ui.outline_btn(
            "Anterior",
            icon=ft.icons.CHEVRON_LEFT,
            height=34,
            radius=8,
            color=ui.TEXT_SECONDARY,
            border_color=ui.CARD_BORDER,
            bgcolor=ui.CARD_BG,
            disabled=True,
            on_click=lambda _: self.cambiar_pagina_inventario(-1)
        )
        self.lbl_info_paginacion_inv = ft.Text(
            "Página 1 de 1",
            size=12,
            weight=ft.FontWeight.W_500,
            color=ui.TEXT_MUTED
        )
        self.btn_pag_siguiente = ft.OutlinedButton(
            content=ft.Row(
                [ft.Text("Siguiente", size=12, weight=ft.FontWeight.W_600), ft.Icon(ft.icons.CHEVRON_RIGHT, size=16)],
                spacing=2,
                tight=True,
                vertical_alignment=ft.CrossAxisAlignment.CENTER
            ),
            height=34,
            disabled=True,
            style=ui._flat_style(
                ui.CARD_BG,
                ui.TEXT_SECONDARY,
                radius=8,
                side=ft.BorderSide(1, ui.CARD_BORDER),
                padding=ft.padding.symmetric(horizontal=12, vertical=6),
            ),
            on_click=lambda _: self.cambiar_pagina_inventario(1)
        )
        self.barra_paginacion_inv = ft.Container(
            content=ft.Row(
                [self.btn_pag_anterior, self.lbl_info_paginacion_inv, self.btn_pag_siguiente],
                spacing=10,
                tight=True,
                vertical_alignment=ft.CrossAxisAlignment.CENTER
            )
        )

        # 7. Cabecera (Acciones a la izquierda + 4 Tarjetas KPI a la derecha)
        self.btn_toggle_transito = ui.outline_btn(
            "Traslados en Tránsito",
            icon=ft.icons.MOVE_TO_INBOX_ROUNDED,
            height=38,
            radius=8,
            color=ui.PRIMARY,
            border_color="#93C5FD",
            bgcolor=ui.CARD_BG,
            on_click=self.alternar_panel_transito
        )
        bloque_acciones_cabecera = ft.Column(
            [
                ft.Row(
                    [
                        ui.primary_btn(
                            "Nuevo Traslado",
                            icon=ft.icons.LOCAL_SHIPPING,
                            height=38,
                            radius=8,
                            on_click=lambda _: self.abrir_modal_traslado(None)
                        ),
                        self.btn_toggle_transito,
                    ],
                    spacing=8,
                    wrap=True,
                    run_spacing=8,
                ),
                ft.Row(
                    [
                        ui.success_btn(
                            "Importar Excel",
                            icon=ft.icons.UPLOAD_FILE,
                            height=38,
                            radius=8,
                            bgcolor=ui.TEAL,
                            on_click=lambda _: self.file_picker_excel.pick_files(allowed_extensions=["xlsx", "xls"])
                        ),
                        ui.outline_btn(
                            "Exportar Excel",
                            icon=ft.icons.DOWNLOAD,
                            height=38,
                            radius=8,
                            color=ui.TEAL,
                            border_color=ui.TEAL,
                            bgcolor=ui.CARD_BG,
                            on_click=self.exportar_excel
                        ),
                    ],
                    spacing=8,
                    wrap=True,
                    run_spacing=8,
                ),
            ],
            spacing=8,
            tight=True,
            col={"xs": 12, "lg": 5},
        )

        self.lbl_kpi_total_prod = ft.Text("0", size=20, weight=ft.FontWeight.W_800, color=ui.TEXT_PRIMARY, no_wrap=True)
        self.lbl_kpi_bajo_stock = ft.Text("0", size=20, weight=ft.FontWeight.W_800, color=ui.TEXT_PRIMARY, no_wrap=True)
        self.lbl_kpi_agotados = ft.Text("0", size=20, weight=ft.FontWeight.W_800, color=ui.TEXT_PRIMARY, no_wrap=True)
        self.lbl_kpi_valor_pen = ft.Text("S/ 0.00", size=18, weight=ft.FontWeight.W_800, color=ui.TEXT_PRIMARY, no_wrap=True)
        self.lbl_kpi_valor_usd = ft.Text("($ 0)", size=11, color=ui.TEXT_MUTED, no_wrap=True)

        bloque_kpis_cabecera = ft.Container(
            col={"xs": 12, "lg": 7},
            content=ft.ResponsiveRow(
                [
                    ui.kpi_card(
                        "Total Productos",
                        self.lbl_kpi_total_prod,
                        padding=12,
                        height=92,
                        col={"xs": 6, "sm": 3},
                    ),
                    ui.kpi_card(
                        "Bajo Stock",
                        self.lbl_kpi_bajo_stock,
                        padding=12,
                        height=92,
                        col={"xs": 6, "sm": 3},
                    ),
                    ui.kpi_card(
                        "Agotados",
                        self.lbl_kpi_agotados,
                        padding=12,
                        height=92,
                        col={"xs": 6, "sm": 2},
                    ),
                    ui.kpi_card(
                        "Valor Inventario",
                        self.lbl_kpi_valor_pen,
                        subtitulo_control=self.lbl_kpi_valor_usd,
                        padding=12,
                        height=92,
                        col={"xs": 6, "sm": 4},
                    ),
                ],
                spacing=10,
                run_spacing=10,
            ),
        )

        cabecera_inventario = ft.ResponsiveRow(
            [bloque_acciones_cabecera, bloque_kpis_cabecera],
            spacing=12,
            run_spacing=12,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

        # 8. Tarjeta blanca Catálogo de Inventario
        tarjeta_catalogo = ui.card_container(
            padding=18,
            content=ft.Column([
                ft.Row([
                    ft.Text("Catálogo de Inventario", size=16, weight=ft.FontWeight.W_700, color=ui.TEXT_PRIMARY),
                    self.barra_paginacion_inv,
                ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN, vertical_alignment=ft.CrossAxisAlignment.CENTER, wrap=True, run_spacing=8),
                self.alerta_no_encontrado,
                ft.Row([self.tabla_inventario], scroll=ft.ScrollMode.AUTO),
            ], spacing=12, tight=True)
        )

        # 9. Contenedor Principal del Inventario (Sin botón "+ Agregar Nuevo", reubicado a Compras / Ingresos)
        self.content = ft.Column([
            cabecera_inventario,
            tarjeta_filtros,
            self.contenedor_seccion_transito,
            tarjeta_catalogo,
        ], spacing=14)
