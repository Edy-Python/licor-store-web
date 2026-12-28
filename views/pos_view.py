import datetime
import logging
import secrets
import threading
import flet as ft
from num2words import num2words
from database import obtener_cursor, obtener_caja_abierta
from pdf_generator import exportar_ticket_pdf, exportar_proforma_pdf, monto_a_letras_moneda
from time_service import ahora_local, fecha_local
import ui_theme as theme

logger = logging.getLogger("likio.pos")

DIAS_ALERTA_VENCIMIENTO = 7


class DataManager:
    """
    Gestor centralizado de Caché en Memoria para Likio Store PRO.
    - Carga en UNA SOLA consulta SQL (LEFT JOIN) todos los Productos junto con sus Empaques (producto_empaques).
    - Mantiene en memoria Categorías, Clientes y Almacenes.
    - Todas las búsquedas y cambios de producto/empaque en POS e Inventario leen exclusivamente de memoria.
    - Solo se invalida/recarga cuando ocurre una escritura real (INSERT, UPDATE, DELETE).
    """
    productos: list[dict] = []
    productos_por_id: dict[int, dict] = {}
    categorias: list[str] = []
    clientes: list[dict] = []
    almacenes: list[dict] = []
    alertas_vencimiento: list[dict] = []
    nombre_negocio: str = "LIKIO STORE"
    tc_actual: float = 3.750
    _lock = threading.RLock()
    _timer_tc: threading.Timer | None = None
    _lock_tc = threading.Lock()
    _tc_pendiente_bd: float | None = None
    _inicializado: bool = False

    @classmethod
    def obtener_productos(cls) -> list[dict]:
        """Retorna una copia superficial thread-safe de la lista de productos."""
        with cls._lock:
            return list(cls.productos)

    @classmethod
    def obtener_producto_por_id(cls, id_producto: int, default=None):
        """Obtiene un producto por ID de forma sincronizada."""
        with cls._lock:
            return cls.productos_por_id.get(int(id_producto), default)

    @classmethod
    def obtener_categorias(cls) -> list[str]:
        """Retorna una copia superficial thread-safe de las categorías."""
        with cls._lock:
            return list(cls.categorias)

    @classmethod
    def establecer_categorias(cls, nuevas_categorias: list[str]):
        """Actualiza de forma sincronizada la lista de categorías con una copia superficial."""
        with cls._lock:
            cls.categorias = list(nuevas_categorias or [])

    @classmethod
    def obtener_clientes(cls) -> list[dict]:
        """Retorna una copia superficial thread-safe del padrón de clientes."""
        with cls._lock:
            return list(cls.clientes)

    @classmethod
    def obtener_almacenes(cls) -> list[dict]:
        """Retorna una copia superficial thread-safe de la lista de almacenes."""
        with cls._lock:
            return list(cls.almacenes)

    @classmethod
    def establecer_almacenes(cls, nuevos_almacenes: list[dict]):
        """Actualiza de forma sincronizada la lista de almacenes con una copia superficial."""
        with cls._lock:
            cls.almacenes = list(nuevos_almacenes or [])

    @classmethod
    def obtener_alertas_vencimiento(cls) -> list[dict]:
        """Retorna una copia superficial thread-safe de las alertas de vencimiento."""
        with cls._lock:
            return list(cls.alertas_vencimiento)

    @classmethod
    def inicializar_esquemas(cls):
        """
        Garantiza que la tabla clientes permita DNI/RUC nulo y que exista la tabla producto_empaques.
        """
        try:
            with obtener_cursor(commit=True) as cursor:
                for sql_cli in (
                    "ALTER TABLE clientes ADD COLUMN dni VARCHAR(20) NULL DEFAULT NULL",
                    "ALTER TABLE clientes ADD COLUMN nombre VARCHAR(255) NULL DEFAULT ''",
                    "ALTER TABLE clientes ADD COLUMN tipo_documento VARCHAR(20) NULL DEFAULT 'DNI'",
                    "ALTER TABLE clientes ADD COLUMN numero_documento VARCHAR(30) NULL DEFAULT NULL",
                    "ALTER TABLE clientes ADD COLUMN nombre_razon_social VARCHAR(200) NULL DEFAULT 'VARIOS'",
                    "ALTER TABLE clientes ADD COLUMN celular VARCHAR(30) DEFAULT ''",
                    "ALTER TABLE clientes ADD COLUMN direccion VARCHAR(255) DEFAULT 'Tacna'",
                    "ALTER TABLE clientes MODIFY COLUMN tipo_documento VARCHAR(20) NULL DEFAULT NULL",
                    "ALTER TABLE clientes MODIFY COLUMN numero_documento VARCHAR(30) NULL DEFAULT NULL",
                ):
                    try:
                        cursor.execute(sql_cli)
                    except Exception:
                        pass
                try:
                    cursor.execute("""
                        UPDATE clientes
                        SET dni = COALESCE(NULLIF(numero_documento, ''), CONCAT('ID-', id)),
                            nombre = COALESCE(NULLIF(nombre, ''), nombre_razon_social)
                        WHERE dni IS NULL OR dni = ''
                    """)
                except Exception:
                    pass
                for sql_ext in (
                    "ALTER TABLE ventas ADD COLUMN fecha_vencimiento DATE DEFAULT NULL",
                    "ALTER TABLE ventas ADD COLUMN cliente_celular VARCHAR(30) DEFAULT ''",
                    "ALTER TABLE ventas ADD COLUMN garantia_moneda VARCHAR(5) DEFAULT 'PEN'",
                    "ALTER TABLE ventas ADD COLUMN garantia_estado VARCHAR(20) DEFAULT 'NINGUNA'",
                    "ALTER TABLE ventas ADD COLUMN garantia_fecha_devolucion DATETIME DEFAULT NULL",
                    "ALTER TABLE detalles_venta ADD COLUMN tipo_cambio_aplicado DECIMAL(10,3) DEFAULT NULL",
                    "ALTER TABLE detalle_ventas ADD COLUMN tipo_cambio_aplicado DECIMAL(10,3) DEFAULT NULL",
                    "ALTER TABLE configuracion ADD COLUMN tipo_cambio DECIMAL(10,3) DEFAULT 3.750",
                    "ALTER TABLE compras ADD COLUMN moneda VARCHAR(10) DEFAULT 'USD'",
                    "ALTER TABLE compras ADD COLUMN almacen_destino VARCHAR(120) DEFAULT 'Almacén Principal'",
                ):
                    try:
                        cursor.execute(sql_ext)
                    except Exception:
                        pass
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS producto_empaques (
                        id INT AUTO_INCREMENT PRIMARY KEY,
                        id_producto INT NOT NULL,
                        nombre_empaque VARCHAR(100) NOT NULL,
                        unidades_contenidas INT NOT NULL DEFAULT 1,
                        precio_venta_soles DECIMAL(10,2) NOT NULL DEFAULT 0.00,
                        precio_venta_dolares DECIMAL(10,2) NOT NULL DEFAULT 0.00,
                        INDEX idx_pe_producto (id_producto)
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                """)
        except Exception as ex:
            print(f"[DataManager] Aviso verificando esquemas: {ex}")

    @classmethod
    def cargar_todo(cls, forzar: bool = False):
        """Carga en memoria todas las entidades maestras al iniciar la aplicación."""
        with cls._lock:
            ya_inicializado = cls._inicializado
        if ya_inicializado and not forzar:
            cls.flush_tc_pendiente()
            cls.recargar_configuracion()
            return
        cls.inicializar_esquemas()
        cls.recargar_configuracion()
        cls.recargar_productos()
        cls.recargar_categorias()
        cls.recargar_clientes()
        cls.recargar_almacenes()
        cls.recargar_alertas_vencimiento()
        with cls._lock:
            cls._inicializado = True

    @classmethod
    def formatear_tc(cls, valor=None) -> str:
        try:
            v = round(float(valor if valor is not None else cls.tc_actual), 3)
            if v <= 0.5:
                v = round(float(cls.tc_actual if cls.tc_actual > 0.5 else 3.750), 3)
        except (ValueError, TypeError):
            v = round(float(cls.tc_actual if cls.tc_actual > 0.5 else 3.750), 3)
        return f"{v:.3f}"

    @staticmethod
    def parsear_tc_valido(texto_raw) -> float | None:
        if texto_raw is None:
            return None
        txt = str(texto_raw).replace(",", ".").strip()
        if not txt or txt.endswith("."):
            return None
        try:
            val = round(float(txt), 3)
            return val if val > 0.5 else None
        except ValueError:
            return None

    @classmethod
    def _persistir_tc_mysql(cls, val: float):
        try:
            with obtener_cursor(commit=True) as cursor:
                cursor.execute("SELECT id FROM configuracion ORDER BY id ASC LIMIT 1")
                fila = cursor.fetchone()
                if fila and fila[0] is not None:
                    cursor.execute("UPDATE configuracion SET tipo_cambio = %s WHERE id = %s", (val, fila[0]))
                else:
                    cursor.execute(
                        """INSERT INTO configuracion
                           (id, nombre_negocio, ruc, direccion, referencia, telefono, mensaje_ticket, tipo_cambio)
                           VALUES (1, 'LIKIO STORE', '', '', '', '', '¡Gracias por su preferencia!', %s)""",
                        (val,)
                    )
        except Exception as ex:
            print(f"[DataManager] Error guardando tipo_cambio: {ex}")

    @classmethod
    def _disparar_guardado_debounce_tc(cls, val: float):
        with cls._lock_tc:
            cls._timer_tc = None
            cls._tc_pendiente_bd = None
        cls._persistir_tc_mysql(val)

    @classmethod
    def programar_guardado_tc(cls, valor_raw, delay: float = 0.6) -> float | None:
        """
        En on_change: actualiza DataManager.tc_actual al instante si el número es válido (> 0.5)
        y programa un guardado con debounce (~0.6 s) hacia MySQL cancelando el timer previo.
        """
        val = cls.parsear_tc_valido(valor_raw)
        with cls._lock_tc:
            if cls._timer_tc is not None:
                cls._timer_tc.cancel()
                cls._timer_tc = None
            if val is None:
                cls._tc_pendiente_bd = None
                return None
            cls.tc_actual = val
            cls._tc_pendiente_bd = val
            timer = threading.Timer(delay, cls._disparar_guardado_debounce_tc, args=(val,))
            timer.daemon = True
            cls._timer_tc = timer
            timer.start()
        return val

    @classmethod
    def flush_tc_pendiente(cls):
        """Vuelca de inmediato a MySQL cualquier cambio de TC pendiente en el timer de debounce."""
        with cls._lock_tc:
            val_pend = cls._tc_pendiente_bd
            if cls._timer_tc is not None:
                cls._timer_tc.cancel()
                cls._timer_tc = None
            cls._tc_pendiente_bd = None
        if val_pend is not None:
            cls._persistir_tc_mysql(val_pend)

    @classmethod
    def guardar_tipo_cambio(cls, valor_raw) -> float | None:
        """
        Valida que el Tipo de Cambio sea numérico y > 0.5 (ignorando textos incompletos como '' o '3.'),
        cancela cualquier timer pendiente, actualiza DataManager.tc_actual y persiste en MySQL con commit=True.
        """
        val = cls.parsear_tc_valido(valor_raw)
        with cls._lock_tc:
            if cls._timer_tc is not None:
                cls._timer_tc.cancel()
                cls._timer_tc = None
            cls._tc_pendiente_bd = None
            if val is None:
                return None
            cls.tc_actual = val
        cls._persistir_tc_mysql(val)
        return val

    @classmethod
    def establecer_tc_memoria(cls, valor_tc: float):
        """Actualiza DataManager.tc_actual en memoria de forma thread-safe cancelando timers pendientes."""
        try:
            val = round(float(valor_tc), 3)
        except (ValueError, TypeError):
            return
        if val <= 0:
            return
        with cls._lock_tc:
            if cls._timer_tc is not None:
                cls._timer_tc.cancel()
                cls._timer_tc = None
            cls._tc_pendiente_bd = None
        with cls._lock:
            cls.tc_actual = val

    @classmethod
    def recargar_configuracion(cls):
        cls.flush_tc_pendiente()
        try:
            with obtener_cursor() as cursor:
                try:
                    cursor.execute("SELECT nombre_negocio, tipo_cambio FROM configuracion ORDER BY id ASC LIMIT 1")
                    row = cursor.fetchone()
                    if row:
                        with cls._lock:
                            if row[0] and str(row[0]).strip():
                                cls.nombre_negocio = str(row[0]).strip().upper()
                            if row[1] is not None:
                                try:
                                    tc_raw = round(float(row[1]), 3)
                                    if tc_raw > 0:
                                        cls.tc_actual = tc_raw
                                except (ValueError, TypeError):
                                    pass
                except Exception:
                    cursor.execute("SELECT nombre_negocio FROM configuracion ORDER BY id ASC LIMIT 1")
                    row = cursor.fetchone()
                    if row and row[0] and str(row[0]).strip():
                        with cls._lock:
                            cls.nombre_negocio = str(row[0]).strip().upper()
        except Exception:
            pass

    @classmethod
    def recargar_productos(cls):
        """
        Carga en memoria todos los productos y sus producto_empaques en UNA SOLA consulta SQL (LEFT JOIN),
        normalizando grupo_surtido (.strip()), unidades_por_caja y precio_caja_s / precio_caja_d.
        """
        try:
            mapa_unids_lote: dict[int, int] = {}
            with obtener_cursor() as cursor:
                try:
                    cursor.execute("""
                        SELECT id_producto, unidades_por_caja
                        FROM lotes_ingreso
                        WHERE unidades_por_caja > 1
                        ORDER BY id ASC
                    """)
                    for r_lote in cursor.fetchall():
                        if r_lote and r_lote[0] is not None and r_lote[1] is not None:
                            mapa_unids_lote[int(r_lote[0])] = int(r_lote[1])
                except Exception:
                    pass

                try:
                    cursor.execute("""
                        SELECT p.id_producto,
                               p.nombre,
                               p.presentacion,
                               p.categoria,
                               COALESCE(p.grupo_surtido, ''),
                               p.stock,
                               COALESCE(p.codigo_barras, ''),
                               COALESCE(p.codigo_producto, ''),
                               COALESCE(p.orden, 0),
                               p.costo_uni_pen,
                               p.costo_uni_usd,
                               p.costo_caja_pen,
                               p.costo_caja_usd,
                               p.precio_uni_pen,
                               p.precio_uni_usd,
                               p.precio_caja_pen,
                               p.precio_caja_usd,
                               pe.id AS pe_id,
                               pe.nombre_empaque,
                               pe.unidades_contenidas,
                               pe.precio_venta_soles,
                               pe.precio_venta_dolares,
                               COALESCE(p.precio_six_pen, 0),
                               COALESCE(p.precio_six_usd, 0),
                               COALESCE(p.precio_plancha_pen, 0),
                               COALESCE(p.precio_plancha_usd, 0),
                               COALESCE(p.precio_pack4_pen, 0),
                               COALESCE(p.precio_pack4_usd, 0),
                               COALESCE(p.precio_pack15_pen, 0),
                               COALESCE(p.precio_pack15_usd, 0)
                        FROM productos p
                        LEFT JOIN producto_empaques pe ON p.id_producto = pe.id_producto
                        ORDER BY (p.stock > 0) DESC, p.orden ASC, p.nombre ASC, pe.unidades_contenidas ASC, pe.id ASC
                    """)
                    filas = cursor.fetchall()
                except Exception:
                    cursor.execute("""
                        SELECT p.id_producto,
                               p.nombre,
                               p.presentacion,
                               p.categoria,
                               COALESCE(p.grupo_surtido, ''),
                               p.stock,
                               COALESCE(p.codigo_barras, ''),
                               COALESCE(p.codigo_producto, ''),
                               COALESCE(p.orden, 0),
                               p.costo_uni_pen,
                               p.costo_uni_usd,
                               p.costo_caja_pen,
                               p.costo_caja_usd,
                               p.precio_uni_pen,
                               p.precio_uni_usd,
                               p.precio_caja_pen,
                               p.precio_caja_usd,
                               pe.id AS pe_id,
                               pe.nombre_empaque,
                               pe.unidades_contenidas,
                               pe.precio_venta_soles,
                               pe.precio_venta_dolares
                        FROM productos p
                        LEFT JOIN producto_empaques pe ON p.id_producto = pe.id_producto
                        ORDER BY (p.stock > 0) DESC, p.orden ASC, p.nombre ASC, pe.unidades_contenidas ASC, pe.id ASC
                    """)
                    filas = cursor.fetchall()

            lista = []
            mapa_id = {}
            for f in filas:
                id_p = int(f[0])
                prod = mapa_id.get(id_p)
                if prod is None:
                    nom = str(f[1] or "").strip()
                    pres = str(f[2] or "UNIDAD").strip()
                    cat = str(f[3] or "").strip()
                    grupo = str(f[4] if f[4] is not None else "").strip()
                    st = int(f[5]) if f[5] is not None else 0
                    cod_barras = str(f[6] or "").strip()
                    cod_prod = str(f[7] or "").strip()
                    orden_val = int(f[8]) if f[8] is not None else 0

                    tiene_cols_legacy = len(f) >= 30
                    prod = {
                        "id_producto": id_p,
                        "nombre": nom,
                        "presentacion": pres,
                        "categoria": cat,
                        "grupo_surtido": grupo,
                        "stock": st,
                        "codigo_barras": cod_barras,
                        "codigo_producto": cod_prod,
                        "orden": orden_val,
                        "costo_uni_pen": float(f[9] or 0.0),
                        "costo_uni_usd": float(f[10] or 0.0),
                        "costo_caja_pen": float(f[11] or 0.0),
                        "costo_caja_usd": float(f[12] or 0.0),
                        "precio_uni_pen": float(f[13] or 0.0),
                        "precio_uni_usd": float(f[14] or 0.0),
                        "precio_caja_pen": float(f[15] or 0.0),
                        "precio_caja_usd": float(f[16] or 0.0),
                        "unidades_por_caja": 1,
                        "precio_caja_s": 0.0,
                        "precio_caja_d": 0.0,
                        "empaques": [],
                        "_legacy_six_s": float(f[22] or 0.0) if tiene_cols_legacy else 0.0,
                        "_legacy_six_d": float(f[23] or 0.0) if tiene_cols_legacy else 0.0,
                        "_legacy_plan_s": float(f[24] or 0.0) if tiene_cols_legacy else 0.0,
                        "_legacy_plan_d": float(f[25] or 0.0) if tiene_cols_legacy else 0.0,
                        "_legacy_pck4_s": float(f[26] or 0.0) if tiene_cols_legacy else 0.0,
                        "_legacy_pck4_d": float(f[27] or 0.0) if tiene_cols_legacy else 0.0,
                        "_legacy_pck15_s": float(f[28] or 0.0) if tiene_cols_legacy else 0.0,
                        "_legacy_pck15_d": float(f[29] or 0.0) if tiene_cols_legacy else 0.0,
                        "_nombre_lower": nom.lower(),
                        "_cod_barras_lower": cod_barras.lower(),
                        "_cod_prod_lower": cod_prod.lower(),
                        "_search_blob": f"{id_p} {nom.lower()} {cod_barras.lower()} {cod_prod.lower()} {pres.lower()} {grupo.lower()}"
                    }
                    mapa_id[id_p] = prod
                    lista.append(prod)

                pe_id = f[17]
                if pe_id is not None:
                    prod["empaques"].append({
                        "id": int(pe_id),
                        "id_producto": id_p,
                        "nombre_empaque": str(f[18] or "").strip(),
                        "unidades_contenidas": max(1, int(f[19] or 1)),
                        "precio_venta_soles": float(f[20] or 0.0),
                        "precio_venta_dolares": float(f[21] or 0.0)
                    })

            # Resolver determinísticamente unidades_por_caja, precio_caja_s y precio_caja_d por producto
            for prod in lista:
                id_p = prod["id_producto"]
                p_uni_s = prod["precio_uni_pen"]
                p_uni_d = prod["precio_uni_usd"]
                p_caja_db_s = prod["precio_caja_pen"]
                p_caja_db_d = prod["precio_caja_usd"]

                empaques_multi = [
                    pe for pe in prod["empaques"]
                    if int(pe.get("unidades_contenidas", 1)) > 1
                    and (float(pe.get("precio_venta_soles", 0.0)) > 0 or float(pe.get("precio_venta_dolares", 0.0)) > 0)
                ]
                empaques_multi.sort(key=lambda x: int(x["unidades_contenidas"]))

                unids_res = 1
                p_caja_s_res = 0.0
                p_caja_d_res = 0.0

                # 1. Prioridad: empaque con unidades > 1 en producto_empaques (priorizando Caja/Empaque o el primer tramo mayorista)
                if empaques_multi:
                    pe_caja = next(
                        (pe for pe in empaques_multi if "CAJA" in pe["nombre_empaque"].upper() or "EMPAQUE" in pe["nombre_empaque"].upper()),
                        empaques_multi[0]
                    )
                    unids_res = max(2, int(pe_caja["unidades_contenidas"]))
                    pv_s = float(pe_caja["precio_venta_soles"] or 0.0)
                    pv_d = float(pe_caja["precio_venta_dolares"] or 0.0)
                    p_caja_s_res = round(pv_s * unids_res, 2) if (0 < pv_s <= p_uni_s * 1.2 and p_uni_s > 0) else pv_s
                    p_caja_d_res = round(pv_d * unids_res, 2) if (0 < pv_d <= p_uni_d * 1.2 and p_uni_d > 0) else pv_d

                # 2. Fallback: precio_caja_pen / precio_caja_usd de la tabla productos
                elif p_caja_db_s > 0 or p_caja_db_d > 0:
                    unids_lote = mapa_unids_lote.get(id_p, 0)
                    if unids_lote > 1:
                        unids_res = unids_lote
                    elif prod["costo_caja_pen"] > 0 and prod["costo_uni_pen"] > 0 and (prod["costo_caja_pen"] / prod["costo_uni_pen"]) > 1.5:
                        unids_res = max(2, int(round(prod["costo_caja_pen"] / prod["costo_uni_pen"])))
                    elif prod["costo_caja_usd"] > 0 and prod["costo_uni_usd"] > 0 and (prod["costo_caja_usd"] / prod["costo_uni_usd"]) > 1.5:
                        unids_res = max(2, int(round(prod["costo_caja_usd"] / prod["costo_uni_usd"])))
                    else:
                        ratio_s = (p_caja_db_s / p_uni_s) if (p_caja_db_s > 0 and p_uni_s > 0) else 0.0
                        ratio_d = (p_caja_db_d / p_uni_d) if (p_caja_db_d > 0 and p_uni_d > 0) else 0.0
                        ratio_ref = max(ratio_s, ratio_d)
                        if ratio_ref >= 18:
                            unids_res = 24
                        elif ratio_ref >= 9:
                            unids_res = 12
                        elif ratio_ref >= 5:
                            unids_res = 6
                        elif ratio_ref >= 3:
                            unids_res = 4
                        elif ratio_ref > 1.3:
                            unids_res = max(2, int(round(ratio_ref)))
                        else:
                            unids_res = 12

                    p_caja_s_res = round(p_caja_db_s * unids_res, 2) if (0 < p_caja_db_s <= p_uni_s * 1.2 and p_uni_s > 0) else p_caja_db_s
                    p_caja_d_res = round(p_caja_db_d * unids_res, 2) if (0 < p_caja_db_d <= p_uni_d * 1.2 and p_uni_d > 0) else p_caja_db_d

                # 3. Fallback: columnas históricas (Six-pack, Plancha, Pack4, Pack15) en productos si existían datos previos
                else:
                    escalas_legacy = [
                        (6, prod.get("_legacy_six_s", 0.0), prod.get("_legacy_six_d", 0.0)),
                        (24, prod.get("_legacy_plan_s", 0.0), prod.get("_legacy_plan_d", 0.0)),
                        (4, prod.get("_legacy_pck4_s", 0.0), prod.get("_legacy_pck4_d", 0.0)),
                        (15, prod.get("_legacy_pck15_s", 0.0), prod.get("_legacy_pck15_d", 0.0)),
                    ]
                    for u_leg, ps_leg, pd_leg in escalas_legacy:
                        if ps_leg > 0 or pd_leg > 0:
                            unids_res = u_leg
                            p_caja_s_res = round(ps_leg * u_leg, 2) if (0 < ps_leg <= p_uni_s * 1.2 and p_uni_s > 0) else ps_leg
                            p_caja_d_res = round(pd_leg * u_leg, 2) if (0 < pd_leg <= p_uni_d * 1.2 and p_uni_d > 0) else pd_leg
                            break

                prod["unidades_por_caja"] = unids_res
                prod["precio_caja_s"] = p_caja_s_res
                prod["precio_caja_d"] = p_caja_d_res

            # 4. Herencia entre hermanos del mismo grupo_surtido (si un sabor tiene el precio/empaque de caja y otro sabor del grupo lo tiene en 0)
            grupos_map: dict[str, list[dict]] = {}
            for prod in lista:
                g_key = (prod.get("grupo_surtido") or "").strip().upper()
                if g_key:
                    grupos_map.setdefault(g_key, []).append(prod)

            for g_key, miembros in grupos_map.items():
                ref_prod = next(
                    (
                        m for m in miembros
                        if m["unidades_por_caja"] > 1 and (m["precio_caja_s"] > 0 or m["precio_caja_d"] > 0)
                    ),
                    None
                )
                if ref_prod:
                    for m in miembros:
                        if m["unidades_por_caja"] <= 1 or (m["precio_caja_s"] <= 0 and m["precio_caja_d"] <= 0):
                            m["unidades_por_caja"] = ref_prod["unidades_por_caja"]
                            m["precio_caja_s"] = ref_prod["precio_caja_s"]
                            m["precio_caja_d"] = ref_prod["precio_caja_d"]
                            if m["precio_caja_pen"] <= 0 and m["precio_caja_usd"] <= 0:
                                m["precio_caja_pen"] = ref_prod["precio_caja_s"]
                                m["precio_caja_usd"] = ref_prod["precio_caja_d"]
                        if not m["empaques"] and ref_prod["empaques"]:
                            m["empaques"] = list(ref_prod["empaques"])
                else:
                    for m in miembros:
                        if m["unidades_por_caja"] <= 1:
                            m["unidades_por_caja"] = mapa_unids_lote.get(m["id_producto"], 12) or 12

            with cls._lock:
                cls.productos = lista
                cls.productos_por_id = mapa_id
            con_grupo = sum(1 for p in lista if p.get("grupo_surtido"))
            print(f"[DataManager] Caché cargado: {len(lista)} productos ({con_grupo} con grupo_surtido activo).")
        except Exception as ex:
            logger.exception("[DataManager] Error recargando productos y empaques: %s", ex)

    @classmethod
    def actualizar_stock_memoria(cls, descuentos_por_id: dict[int, int]):
        """Actualiza el stock en memoria tras una venta y reordena sobre copia sincronizada sin mutar listas en iteración."""
        with cls._lock:
            for id_p, desc in descuentos_por_id.items():
                prod = cls.productos_por_id.get(id_p)
                if prod is not None:
                    prod["stock"] = max(0, prod["stock"] - int(desc))
            productos_ordenados = list(cls.productos)
            productos_ordenados.sort(key=lambda p: (not (p["stock"] > 0), p["orden"], p["_nombre_lower"]))
            cls.productos = productos_ordenados

    @classmethod
    def recargar_categorias(cls):
        """Recarga las categorías de productos en memoria."""
        try:
            with obtener_cursor() as cursor:
                cursor.execute("SELECT nombre FROM categorias ORDER BY nombre ASC")
                filas = cursor.fetchall()
            nuevas_categorias = [str(r[0]).strip() for r in filas if r and r[0] and str(r[0]).strip()]
            with cls._lock:
                cls.categorias = nuevas_categorias
        except Exception as ex:
            logger.exception("[DataManager] Error recargando categorías: %s", ex)

    @classmethod
    def recargar_clientes(cls):
        """Recarga el padrón de clientes en memoria (incluyendo historial de ventas previas)."""
        try:
            lista = []
            vistos_doc = set()
            vistos_nombre = set()

            with obtener_cursor() as cursor:
                cursor.execute("""
                    SELECT dni AS id,
                           COALESCE(tipo_documento, 'DNI') AS tipo_documento,
                           COALESCE(NULLIF(numero_documento, ''), dni) AS numero_documento,
                           COALESCE(NULLIF(nombre_razon_social, ''), nombre) AS nombre_razon_social,
                           COALESCE(celular, '') AS celular,
                           COALESCE(direccion, 'Tacna') AS direccion
                    FROM clientes
                    ORDER BY dni DESC
                """)
                filas_crm = cursor.fetchall()

                for r in filas_crm:
                    c_id = str(r[0] or "").strip() or None
                    t_doc = str(r[1] or "DNI").strip()
                    n_doc = str(r[2] or "").strip()
                    if n_doc == "00000000" or n_doc.startswith("SD-"):
                        n_doc = ""
                    nom = str(r[3] or "").strip()
                    cel = str(r[4] or "").strip()
                    direc = str(r[5] or "Tacna").strip() or "Tacna"

                    if not nom and not n_doc and not cel:
                        continue
                    if nom.upper() == "VARIOS" and not n_doc and not cel:
                        continue

                    if n_doc:
                        vistos_doc.add(n_doc.lower())
                    if nom:
                        vistos_nombre.add(nom.lower())

                    lista.append({
                        "id": c_id,
                        "tipo_documento": t_doc if t_doc in ("DNI", "RUC", "CE", "Pasaporte", "PTP") else "DNI",
                        "numero_documento": n_doc,
                        "nombre_razon_social": nom,
                        "celular": cel,
                        "direccion": direc,
                        "_doc_lower": n_doc.lower(),
                        "_nom_lower": nom.lower(),
                        "_cel_lower": cel.lower(),
                        "_search_blob": f"{n_doc.lower()} {nom.lower()} {cel.lower()}"
                    })

                cursor.execute("""
                    SELECT cliente_dni, cliente_nombre, cliente_direccion
                    FROM ventas
                    WHERE cliente_nombre IS NOT NULL
                      AND cliente_nombre != ''
                      AND UPPER(cliente_nombre) != 'VARIOS'
                    ORDER BY id_venta DESC
                    LIMIT 300
                """)
                for r_v in cursor.fetchall():
                    v_dni = str(r_v[0] or "").strip()
                    if v_dni == "00000000":
                        v_dni = ""
                    v_nom = str(r_v[1] or "").strip()
                    v_dir = str(r_v[2] or "Tacna").strip() or "Tacna"

                    if v_dni and v_dni.lower() in vistos_doc:
                        continue
                    if v_nom and v_nom.lower() in vistos_nombre:
                        continue

                    if v_dni:
                        vistos_doc.add(v_dni.lower())
                    if v_nom:
                        vistos_nombre.add(v_nom.lower())

                    t_inferido = "RUC" if len(v_dni) == 11 else "DNI"
                    lista.append({
                        "id": None,
                        "tipo_documento": t_inferido,
                        "numero_documento": v_dni,
                        "nombre_razon_social": v_nom,
                        "celular": "",
                        "direccion": v_dir,
                        "_doc_lower": v_dni.lower(),
                        "_nom_lower": v_nom.lower(),
                        "_cel_lower": "",
                        "_search_blob": f"{v_dni.lower()} {v_nom.lower()}"
                    })

            with cls._lock:
                cls.clientes = lista
        except Exception as ex:
            logger.exception("[DataManager] Error recargando clientes: %s", ex)

    @classmethod
    def actualizar_o_insertar_cliente_memoria(cls, cliente_data: dict):
        """Actualiza o inserta en memoria un único cliente tras una venta sin recargar toda la tabla."""
        if not isinstance(cliente_data, dict):
            return
        c_id = str(cliente_data.get("id") or "").strip() or None
        t_doc = str(cliente_data.get("tipo_documento") or "DNI").strip()
        n_doc = str(cliente_data.get("numero_documento") or "").strip()
        if n_doc == "00000000" or n_doc.startswith("SD-"):
            n_doc = ""
        nom = str(cliente_data.get("nombre_razon_social") or "").strip()
        cel = str(cliente_data.get("celular") or "").strip()
        direc = str(cliente_data.get("direccion") or "Tacna").strip() or "Tacna"

        if not nom and not n_doc and not cel:
            return
        if nom.upper() == "VARIOS" and not n_doc and not cel:
            return

        t_doc_norm = t_doc if t_doc in ("DNI", "RUC", "CE", "Pasaporte", "PTP") else "DNI"
        n_doc_l = n_doc.lower()
        nom_l = nom.lower()
        cel_l = cel.lower()

        with cls._lock:
            idx_match = None
            if c_id:
                for idx, c in enumerate(cls.clientes):
                    if c.get("id") == c_id:
                        idx_match = idx
                        break
            if idx_match is None and n_doc_l:
                for idx, c in enumerate(cls.clientes):
                    if c.get("_doc_lower") == n_doc_l:
                        idx_match = idx
                        break
            if idx_match is None and not n_doc_l and cel_l:
                for idx, c in enumerate(cls.clientes):
                    if c.get("_cel_lower") == cel_l:
                        idx_match = idx
                        break
            if idx_match is None and not n_doc_l and nom_l and nom.upper() != "VARIOS":
                for idx, c in enumerate(cls.clientes):
                    if c.get("_nom_lower") == nom_l:
                        idx_match = idx
                        break

            if idx_match is not None:
                prev = cls.clientes[idx_match]
                final_id = c_id or prev.get("id")
                final_doc = n_doc or prev.get("numero_documento", "")
                final_tdoc = t_doc_norm if n_doc else (prev.get("tipo_documento") or t_doc_norm)
                final_nom = nom if (nom and nom.upper() != "VARIOS") else (prev.get("nombre_razon_social") or nom)
                final_cel = cel or prev.get("celular", "")
                final_dir = direc or prev.get("direccion") or "Tacna"
                cls.clientes[idx_match] = {
                    "id": final_id,
                    "tipo_documento": final_tdoc,
                    "numero_documento": final_doc,
                    "nombre_razon_social": final_nom,
                    "celular": final_cel,
                    "direccion": final_dir,
                    "_doc_lower": final_doc.lower(),
                    "_nom_lower": final_nom.lower(),
                    "_cel_lower": final_cel.lower(),
                    "_search_blob": f"{final_doc.lower()} {final_nom.lower()} {final_cel.lower()}"
                }
            else:
                cls.clientes.insert(0, {
                    "id": c_id,
                    "tipo_documento": t_doc_norm,
                    "numero_documento": n_doc,
                    "nombre_razon_social": nom,
                    "celular": cel,
                    "direccion": direc,
                    "_doc_lower": n_doc_l,
                    "_nom_lower": nom_l,
                    "_cel_lower": cel_l,
                    "_search_blob": f"{n_doc_l} {nom_l} {cel_l}"
                })

    @classmethod
    def recargar_almacenes(cls):
        """Recarga la lista de almacenes en memoria."""
        try:
            with obtener_cursor() as cursor:
                cursor.execute("SELECT id, nombre, direccion, tipo FROM almacenes ORDER BY id ASC")
                nuevos_almacenes = [
                    {
                        "id": int(r[0]),
                        "nombre": str(r[1] or "").strip(),
                        "direccion": str(r[2] or "").strip(),
                        "tipo": str(r[3] or "").strip()
                    }
                    for r in cursor.fetchall()
                ]
            with cls._lock:
                cls.almacenes = nuevos_almacenes
        except Exception:
            with cls._lock:
                cls.almacenes = []

    @classmethod
    def recargar_alertas_vencimiento(cls):
        """
        Consulta las ventas a crédito con saldo pendiente para el panel de seguimiento y alertas de vencimiento en el POS.
        """
        try:
            hoy = fecha_local()
            lista_alertas = []
            with obtener_cursor() as cursor:
                cursor.execute("""
                    SELECT v.id_venta, v.codigo_ticket, v.cliente_nombre, v.total_pen, v.total_usd, v.fecha_vencimiento,
                           COALESCE(SUM(CASE WHEN p.id_pago IS NOT NULL AND COALESCE(p.metodo_pago, '') != 'Dólares' THEN p.monto ELSE 0 END), 0) AS abonado_pen,
                           COALESCE(SUM(CASE WHEN p.metodo_pago = 'Dólares' THEN p.monto ELSE 0 END), 0) AS abonado_usd
                    FROM ventas v
                    LEFT JOIN pagos_credito p ON p.id_venta = v.id_venta
                    WHERE v.condicion_pago = 'Crédito'
                      AND v.estado NOT IN ('Pagada', 'Anulada')
                    GROUP BY v.id_venta, v.codigo_ticket, v.cliente_nombre,
                             v.total_pen, v.total_usd, v.fecha_vencimiento
                    ORDER BY CASE WHEN v.fecha_vencimiento IS NULL THEN 1 ELSE 0 END, v.fecha_vencimiento ASC, v.id_venta DESC
                """)
                filas = cursor.fetchall()

            for r in filas:
                id_v, cod, cli_nom, t_pen, t_usd, f_venc, ab_pen_raw, ab_usd_raw = r
                tot_pen = float(t_pen or 0.0)
                tot_usd = float(t_usd or 0.0)
                ab_pen = float(ab_pen_raw or 0.0)
                ab_usd = float(ab_usd_raw or 0.0)

                if tot_pen > 0 and tot_usd > 0:
                    saldo_pen = max(0.0, round(tot_pen - ab_pen, 2))
                    saldo_usd = max(0.0, round(tot_usd - ab_usd, 2))
                elif tot_usd > 0 and tot_pen <= 0:
                    saldo_pen = 0.0
                    saldo_usd = max(0.0, round(tot_usd - (ab_usd + ab_pen), 2))
                else:
                    saldo_pen = max(0.0, round(tot_pen - (ab_pen + ab_usd), 2))
                    saldo_usd = 0.0

                if saldo_pen <= 0.01 and saldo_usd <= 0.01:
                    continue

                if saldo_pen > 0.01 and saldo_usd > 0.01:
                    simb = "MIX"
                    saldo_pend = saldo_pen
                    saldo_texto = f"S/ {saldo_pen:.2f} | $ {saldo_usd:.2f}"
                elif saldo_usd > 0.01:
                    simb = "$"
                    saldo_pend = saldo_usd
                    saldo_texto = f"$ {saldo_usd:.2f}"
                else:
                    simb = "S/"
                    saldo_pend = saldo_pen
                    saldo_texto = f"S/ {saldo_pen:.2f}"

                f_venc_date = None
                if isinstance(f_venc, datetime.datetime):
                    f_venc_date = f_venc.date()
                elif isinstance(f_venc, datetime.date):
                    f_venc_date = f_venc
                elif f_venc:
                    for fmt_f in ("%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d"):
                        try:
                            f_venc_date = datetime.datetime.strptime(str(f_venc).strip()[:10], fmt_f).date()
                            break
                        except Exception:
                            pass

                nom_limpio = str(cli_nom or "VARIOS").strip() or "VARIOS"
                if f_venc_date is not None:
                    dias_dif = (f_venc_date - hoy).days
                    if dias_dif > 0:
                        lbl_dias = "1 día" if dias_dif == 1 else f"{dias_dif} días"
                        texto_alerta = f"{nom_limpio} — deuda vence en {lbl_dias}"
                    elif dias_dif == 0:
                        texto_alerta = f"{nom_limpio} — deuda vence HOY"
                    else:
                        d_venc = abs(dias_dif)
                        lbl_venc = "1 día" if d_venc == 1 else f"{d_venc} días"
                        texto_alerta = f"{nom_limpio} — deuda VENCIDA hace {lbl_venc}"
                else:
                    dias_dif = None
                    texto_alerta = f"{nom_limpio} — crédito pendiente"

                lista_alertas.append({
                    "id_venta": int(id_v),
                    "codigo_ticket": str(cod or ""),
                    "cliente": nom_limpio,
                    "dias_restantes": dias_dif,
                    "simbolo": simb,
                    "saldo": saldo_pend,
                    "saldo_texto": saldo_texto,
                    "texto": texto_alerta
                })
            with cls._lock:
                cls.alertas_vencimiento = lista_alertas
        except Exception as ex:
            logger.warning("[DataManager] Aviso recargando alertas de vencimiento: %s", ex)
            with cls._lock:
                cls.alertas_vencimiento = []

    @classmethod
    def buscar_productos(cls, busqueda: str = "", categoria: str = None, limite: int = 30) -> list[dict]:
        """Filtra productos instantáneamente en memoria sobre una copia superficial sincronizada (0 consultas SQL)."""
        q = (busqueda or "").strip().lower()
        tokens = q.split() if q else []
        cat_filtro = categoria.strip() if categoria else None

        with cls._lock:
            productos_snapshot = list(cls.productos)

        resultados = []
        for p in productos_snapshot:
            if cat_filtro and p["categoria"] != cat_filtro:
                continue
            if tokens:
                blob = p["_search_blob"]
                if not all(t in blob for t in tokens):
                    continue
            resultados.append(p)
            if len(resultados) >= limite:
                break
        return list(resultados)

    @classmethod
    def obtener_producto_para_agregar(cls, busqueda: str) -> dict | None:
        """Busca un producto en memoria por ID exacto, código de barras, SKU o nombre de forma sincronizada."""
        q = (busqueda or "").strip()
        if not q:
            return None
        q_lower = q.lower()

        with cls._lock:
            if q.isdigit():
                prod_id = cls.productos_por_id.get(int(q))
                if prod_id:
                    return prod_id
            productos_snapshot = list(cls.productos)

        for p in productos_snapshot:
            if (
                p["_nombre_lower"] == q_lower
                or (p["_cod_barras_lower"] and p["_cod_barras_lower"] == q_lower)
                or (p["_cod_prod_lower"] and p["_cod_prod_lower"] == q_lower)
            ):
                return p

        coincidencias = cls.buscar_productos(q, limite=1)
        return coincidencias[0] if coincidencias else None

    @classmethod
    def obtener_hermanos_surtido(cls, grupo_surtido: str) -> list[dict]:
        """Retorna una nueva lista con todos los productos que comparten el mismo grupo_surtido."""
        if not grupo_surtido:
            return []
        g_norm = grupo_surtido.strip().upper()
        with cls._lock:
            productos_snapshot = list(cls.productos)
        return [p for p in productos_snapshot if (p.get("grupo_surtido") or "").strip().upper() == g_norm]

    @classmethod
    def obtener_grupos_surtido(cls) -> list[str]:
        """Retorna la lista ordenada de todos los nombres de grupo_surtido existentes en memoria."""
        with cls._lock:
            productos_snapshot = list(cls.productos)
        return sorted({
            p["grupo_surtido"].strip().upper()
            for p in productos_snapshot
            if p.get("grupo_surtido") and p["grupo_surtido"].strip()
        })

    @classmethod
    def buscar_clientes(cls, termino: str, limite: int = 8) -> list[dict]:
        """Búsqueda multimodal instantánea en memoria sobre copia superficial sincronizada."""
        q = (termino or "").strip().lower()
        if not q:
            return []
        tokens = q.split()

        with cls._lock:
            clientes_snapshot = list(cls.clientes)

        exactos = []
        parciales = []
        for c in clientes_snapshot:
            blob = c["_search_blob"]
            if not all(t in blob for t in tokens):
                continue
            if c["_doc_lower"] == q or c["_cel_lower"] == q or c["_nom_lower"] == q:
                exactos.append(c)
            else:
                parciales.append(c)
            if len(exactos) + len(parciales) >= limite * 2:
                break

        return list((exactos + parciales)[:limite])


class PosView(ft.Container):
    def __init__(self, page: ft.Page, fn_ir_aperturar_caja=None):
        super().__init__()
        self.page = page
        self.fn_ir_aperturar_caja = fn_ir_aperturar_caja
        self.caja_abierta_actual = None
        self.modo_proforma_activo = False
        self.faltantes_stock_carrito = []
        self.proforma_vinculada_id: int | None = None
        self.proforma_vinculada_codigo = ""
        self.visible = True
        self.padding = 0

        # Estado de la vista POS
        self.condicion_cobro_estado = "Contado"
        self.fecha_vencimiento_credito_date = None
        self.categoria_seleccionada = None
        self.cliente_seleccionado_id = None
        self.producto_pos_actual: dict | None = None
        self.mapa_empaques_pos_actual: dict[str, dict] = {}

        self.surtidor_items = []
        self.surtidor_estado = {
            "requeridas": 0,
            "seleccionadas": 0,
            "precio_u_pen": 0.0,
            "precio_u_usd": 0.0,
            "empaque_base": "",
            "unidades_empaque": 1
        }

        # Estilos visuales unificados con ui_theme
        self.estilo_tarjeta = {
            "padding": 18,
            "bgcolor": theme.CARD_BG,
            "border_radius": 12,
            "shadow": theme.card_shadow(),
            "border": ft.border.all(1, theme.CARD_BORDER)
        }
        self.estilo_input = dict(theme.INPUT_STYLE)

        # Inicializar Caché en Memoria al arrancar
        DataManager.cargar_todo()

        self.construir_interfaz()
        self.verificar_estado_caja(actualizar_pagina=False)

    def construir_interfaz(self):
        # 1. Inputs de Cliente (CRM Flexible Multimodal sin DNI obligatorio)
        self.dropdown_tipo_doc = ft.Dropdown(
            label="Tipo Doc.",
            options=[
                ft.dropdown.Option("DNI"),
                ft.dropdown.Option("RUC"),
                ft.dropdown.Option("CE"),
                ft.dropdown.Option("Pasaporte"),
                ft.dropdown.Option("PTP"),
                ft.dropdown.Option("Sin Doc.")
            ],
            value="DNI",
            col={"sm": 12, "md": 3, "lg": 2},
            on_change=self.cambiar_tipo_documento,
            **self.estilo_input
        )
        self.input_dni = ft.TextField(
            label="N° Documento",
            hint_text="DNI / RUC",
            input_filter=ft.InputFilter(allow=True, regex_string=r"^[0-9]{0,11}$", replacement_string=""),
            col={"sm": 12, "md": 4, "lg": 2},
            on_change=lambda e: self.buscar_cliente_multimodal(e, origen="dni"),
            **self.estilo_input
        )
        self.btn_limpiar_cliente = ft.IconButton(
            icon=ft.icons.CLEAR,
            icon_size=15,
            width=26,
            height=26,
            style=ft.ButtonStyle(padding=0),
            tooltip="Limpiar datos del cliente",
            on_click=self.limpiar_campos_cliente
        )
        self.input_cliente = ft.TextField(
            label="Nombre / Razón Social (o buscar cliente)",
            hint_text="Nombre, DNI o Celular...",
            col={"sm": 12, "md": 5, "lg": 4},
            prefix_icon=ft.icons.PERSON_SEARCH_OUTLINED,
            suffix=self.btn_limpiar_cliente,
            on_change=lambda e: self.buscar_cliente_multimodal(e, origen="nombre"),
            **self.estilo_input
        )
        self.input_celular = ft.TextField(
            label="Celular",
            hint_text="Opcional",
            input_filter=ft.InputFilter(allow=True, regex_string=r"^[0-9]{0,15}$", replacement_string=""),
            col={"sm": 12, "md": 6, "lg": 2},
            on_change=lambda e: self.buscar_cliente_multimodal(e, origen="celular"),
            **self.estilo_input
        )
        self.input_direccion = ft.TextField(
            label="Dirección",
            value="Tacna",
            col={"sm": 12, "md": 6, "lg": 2},
            **self.estilo_input
        )

        self.lista_resultados_cliente = ft.ListView(spacing=2, padding=4, visible=False, height=130)

        # 2. Controles de Producto (Empaque Dinámico desde Memoria)
        self.dropdown_empaque = ft.Dropdown(
            label="Empaque",
            options=[
                ft.dropdown.Option(key="Unidad", text="Unidad"),
                ft.dropdown.Option(key="Empaque", text="Empaque")
            ],
            value="Unidad",
            col={"sm": 6, "md": 3, "lg": 3},
            **self.estilo_input
        )

        self.btn_cant_menos = ft.IconButton(
            icon=ft.icons.REMOVE, icon_size=16, width=28, height=28,
            style=ft.ButtonStyle(padding=0), icon_color=ft.colors.RED_700,
            tooltip="Restar 1", on_click=self.restar_cant
        )
        self.btn_cant_mas = ft.IconButton(
            icon=ft.icons.ADD, icon_size=16, width=28, height=28,
            style=ft.ButtonStyle(padding=0), icon_color=ft.colors.GREEN_700,
            tooltip="Sumar 1", on_click=self.sumar_cant
        )

        self.input_cantidad = ft.TextField(
            label="Cant.", value="1", keyboard_type=ft.KeyboardType.NUMBER, text_align=ft.TextAlign.CENTER,
            prefix=self.btn_cant_menos,
            suffix=self.btn_cant_mas,
            on_submit=self.agregar_producto,
            col={"sm": 6, "md": 3, "lg": 3},
            **self.estilo_input
        )

        self.dropdown_moneda = ft.Dropdown(
            label="Moneda",
            options=[ft.dropdown.Option("PEN"), ft.dropdown.Option("USD")],
            value="PEN",
            on_change=self.cambiar_moneda_selector_pos,
            col={"sm": 6, "md": 3, "lg": 3},
            **self.estilo_input
        )

        self.btn_agregar = theme.success_btn(
            "+ Agregar",
            icon=ft.icons.ADD_SHOPPING_CART,
            height=42,
            radius=8,
            on_click=self.agregar_producto,
            col={"sm": 6, "md": 3, "lg": 3},
        )

        self.input_observacion = ft.TextField(
            label="Comentarios de la venta (Opcional)", col={"sm": 12},
            **self.estilo_input
        )

        # 3. Búsqueda de Productos en Memoria y Tipo de Cambio
        self.btn_limpiar_buscar = ft.IconButton(
            icon=ft.icons.CLEAR, icon_size=16, width=26, height=26,
            style=ft.ButtonStyle(padding=0), tooltip="Limpiar",
            on_click=self.limpiar_busqueda
        )
        self.input_buscar = ft.TextField(
            label="Buscar Producto", hint_text="Nombre, código o ID...",
            on_change=self.buscar_dinamico, on_submit=self.agregar_producto,
            col={"sm": 12, "md": 12, "lg": 12}, prefix_icon=ft.icons.SEARCH,
            suffix=self.btn_limpiar_buscar,
            **self.estilo_input
        )
        self.lista_resultados = ft.ListView(spacing=2, padding=5, visible=False, height=150)

        self.input_tipo_cambio = ft.TextField(
            label="Tipo de Cambio (TC)",
            value=DataManager.formatear_tc(DataManager.tc_actual),
            width=155,
            keyboard_type=ft.KeyboardType.NUMBER,
            text_align=ft.TextAlign.CENTER,
            on_change=self.recalcular_carrito_por_tc,
            on_blur=self.formatear_tipo_cambio,
            on_submit=self.formatear_tipo_cambio,
            **self.estilo_input
        )

        self.switch_precio_caja = ft.Switch(
            label="📦 Forzar Precio por Caja",
            value=False,
            active_color="#2563EB",
            tooltip="Aplica automáticamente el precio unitario de Caja/Empaque sin importar si no se completó la caja",
            on_change=self.cambiar_switch_precio_caja
        )

        self.switch_armar_mix = ft.Switch(
            label="🔀 Armar Mix",
            value=False,
            active_color="#059669",
            tooltip="Actívalo para combinar varios sabores de un mismo grupo surtido en un empaque"
        )

        self.lbl_chip_surtido_pos = ft.Text(
            "",
            size=12,
            weight=ft.FontWeight.BOLD,
            color="#065F46"
        )
        self.chip_grupo_surtido_pos = ft.Container(
            visible=False,
            padding=ft.padding.symmetric(horizontal=10, vertical=5),
            bgcolor="#DCFCE7",
            border=ft.border.all(1, "#10B981"),
            border_radius=8,
            content=ft.Row([
                ft.Icon(ft.icons.SELL_OUTLINED, size=15, color="#059669"),
                self.lbl_chip_surtido_pos
            ], spacing=6, tight=True)
        )

        self.fila_categorias = ft.Row(scroll=ft.ScrollMode.AUTO, spacing=8)

        # 4. Carrito y Totales
        self.lbl_subtotal_pen_resumen = ft.Text("S/ 0.00", size=13, weight=ft.FontWeight.W_600, color=theme.TEXT_PRIMARY)
        self.lbl_total_pen = ft.Text("S/ 0.00", size=28, weight=ft.FontWeight.W_800, color=theme.SUCCESS_DARK)
        self.lbl_total_usd = ft.Text("$ 0.00", size=18, weight=ft.FontWeight.BOLD, color="#334155")

        self.tabla_carrito = theme.style_table(
            ft.DataTable(
                column_spacing=16,
                columns=[
                    ft.DataColumn(ft.Container(ft.Text("ID", color=theme.TEXT_SECONDARY, weight=ft.FontWeight.W_600, size=12), width=30)),
                    ft.DataColumn(ft.Container(ft.Text("Descripción", color=theme.TEXT_SECONDARY, weight=ft.FontWeight.W_600, size=12), width=175)),
                    ft.DataColumn(ft.Text("Pres.", color=theme.TEXT_SECONDARY, weight=ft.FontWeight.W_600, size=12)),
                    ft.DataColumn(ft.Text("Empaque", color=theme.TEXT_SECONDARY, weight=ft.FontWeight.W_600, size=12)),
                    ft.DataColumn(ft.Text("Cant.", color=theme.TEXT_SECONDARY, weight=ft.FontWeight.W_600, size=12)),
                    ft.DataColumn(ft.Text("P. Unit", color=theme.TEXT_SECONDARY, weight=ft.FontWeight.W_600, size=12)),
                    ft.DataColumn(ft.Text("Sub (S/)", color=theme.TEXT_SECONDARY, weight=ft.FontWeight.W_600, size=12)),
                    ft.DataColumn(ft.Text("Sub ($)", color=theme.TEXT_SECONDARY, weight=ft.FontWeight.W_600, size=12)),
                    ft.DataColumn(ft.Container(ft.Text("Acciones", color=theme.TEXT_SECONDARY, weight=ft.FontWeight.W_600, size=12), width=95)),
                ],
                rows=[]
            ),
            min_row_height=42,
            max_row_height=56,
        )

        # 5. Diálogo Surtidor
        self.lbl_contador_surtidor = ft.Text("Seleccionadas: 0 / 0", size=18, weight=ft.FontWeight.BOLD)
        self.lista_surtidor_ui = ft.Column(scroll=ft.ScrollMode.AUTO, height=250)
        self.btn_confirmar_surtidor = ft.ElevatedButton(
            "Confirmar Combo", bgcolor=ft.colors.GREEN, color=ft.colors.WHITE,
            on_click=self.confirmar_surtidor
        )
        self.dialogo_surtidor = ft.AlertDialog(
            title=ft.Text("Armar Combo Surtido", weight=ft.FontWeight.BOLD),
            on_dismiss=self._al_cerrar_dialogo_surtidor,
            content=ft.Container(
                width=450,
                content=ft.Column([
                    ft.Text("Selecciona los sabores para completar el empaque:", size=13, color=ft.colors.GREY_700),
                    self.lbl_contador_surtidor,
                    ft.Divider(),
                    self.lista_surtidor_ui
                ], tight=True)
            ),
            actions=[
                ft.TextButton("Cancelar", on_click=self.cancelar_surtidor),
                self.btn_confirmar_surtidor
            ]
        )

        # 6. Diálogo de Cobro y Métodos de Pago
        self.card_cond_contado = ft.Container(
            content=ft.Row([
                ft.Icon(ft.icons.CHECK_CIRCLE, size=18, color="#059669"),
                ft.Text("VENTA AL CONTADO", weight=ft.FontWeight.BOLD, size=12, color="#065F46")
            ], alignment=ft.MainAxisAlignment.CENTER),
            padding=10, border_radius=8, border=ft.border.all(2, "#10B981"),
            bgcolor="#ECFDF5", ink=True,
            on_click=lambda _: self.seleccionar_condicion("Contado"),
            col={"sm": 6, "md": 6}
        )

        self.card_cond_credito = ft.Container(
            content=ft.Row([
                ft.Icon(ft.icons.CREDIT_SCORE, size=18, color="#64748B"),
                ft.Text("VENTA A CRÉDITO", weight=ft.FontWeight.BOLD, size=12, color="#64748B")
            ], alignment=ft.MainAxisAlignment.CENTER),
            padding=10, border_radius=8, border=ft.border.all(1, "#E2E8F0"),
            bgcolor=ft.colors.WHITE, ink=True,
            on_click=lambda _: self.seleccionar_condicion("Crédito"),
            col={"sm": 6, "md": 6}
        )

        self.lbl_resumen_cobro = ft.Text("Total a cobrar: S/ 0.00", size=18, weight=ft.FontWeight.BOLD, color="#065F46")
        self.lbl_vuelto = ft.Text("Faltante: S/ 0.00", size=16, weight=ft.FontWeight.BOLD, color=ft.colors.RED_700)

        self.input_pago_efectivo = ft.TextField(hint_text="0.00", keyboard_type=ft.KeyboardType.NUMBER)
        self.input_pago_yape = ft.TextField(hint_text="0.00", keyboard_type=ft.KeyboardType.NUMBER)
        self.input_pago_transferencia = ft.TextField(hint_text="0.00", keyboard_type=ft.KeyboardType.NUMBER)
        self.input_pago_tarjeta = ft.TextField(hint_text="0.00", keyboard_type=ft.KeyboardType.NUMBER)
        self.input_pago_dolares = ft.TextField(hint_text="0.00", keyboard_type=ft.KeyboardType.NUMBER)

        self.card_pago_efectivo = self.crear_tarjeta_metodo("Efectivo (S/)", ft.icons.PAYMENTS, "#10B981", "#ECFDF5", self.input_pago_efectivo, col_spec={"sm": 12, "md": 4})
        self.card_pago_yape = self.crear_tarjeta_metodo("Yape (S/)", ft.icons.PHONE_ANDROID, "#8B5CF6", "#F5F3FF", self.input_pago_yape, col_spec={"sm": 12, "md": 4})
        self.card_pago_transferencia = self.crear_tarjeta_metodo("Transferencia (S/)", ft.icons.ACCOUNT_BALANCE, "#2563EB", "#EFF6FF", self.input_pago_transferencia, col_spec={"sm": 12, "md": 4})
        self.card_pago_tarjeta = self.crear_tarjeta_metodo("Tarjeta (S/)", ft.icons.CREDIT_CARD, "#F59E0B", "#FFFBEB", self.input_pago_tarjeta, col_spec={"sm": 12, "md": 6})
        self.card_pago_dolares = self.crear_tarjeta_metodo("Dólares ($)", ft.icons.MONETIZATION_ON, "#0D9488", "#F0FDFA", self.input_pago_dolares, col_spec={"sm": 12, "md": 6}, es_dolares=True)

        self.input_pago_efectivo.on_change = self.calcular_vuelto
        self.input_pago_yape.on_change = self.calcular_vuelto
        self.input_pago_transferencia.on_change = self.calcular_vuelto
        self.input_pago_tarjeta.on_change = self.calcular_vuelto
        self.input_pago_dolares.on_change = self.calcular_vuelto

        self.dropdown_moneda_cobro = ft.Dropdown(
            label="Moneda de Operación",
            options=[
                ft.dropdown.Option("Soles"),
                ft.dropdown.Option("Dólares")
            ],
            value="Soles",
            on_change=self.cambiar_moneda_cobro,
            col={"sm": 12, "md": 12},
            **self.estilo_input
        )
        self.dropdown_moneda_garantia = ft.Dropdown(
            label="Moneda Garantía",
            options=[
                ft.dropdown.Option("PEN"),
                ft.dropdown.Option("USD")
            ],
            value="PEN",
            on_change=self.calcular_vuelto,
            col={"sm": 5, "md": 3},
            **self.estilo_input
        )
        self.input_garantia_adelanto = ft.TextField(
            label="Garantía en Custodia",
            hint_text="0.00",
            keyboard_type=ft.KeyboardType.NUMBER,
            on_change=self.calcular_vuelto,
            col={"sm": 7, "md": 4},
            **self.estilo_input
        )
        self.dp_fecha_pago = ft.DatePicker(
            on_change=self.cambiar_fecha_pago_credito,
            cancel_text="Cancelar",
            confirm_text="Seleccionar",
            help_text="SELECCIONE FECHA DE PAGO"
        )
        if self.dp_fecha_pago not in self.page.overlay:
            self.page.overlay.append(self.dp_fecha_pago)

        self.input_fecha_vencimiento = ft.TextField(
            label="Fecha de Pago (Crédito)",
            hint_text="DD/MM/YYYY",
            read_only=True,
            expand=True,
            **self.estilo_input
        )
        self.btn_cal_vencimiento = ft.IconButton(
            icon=ft.icons.CALENDAR_MONTH,
            icon_color="#2563EB",
            tooltip="Seleccionar fecha de pago",
            on_click=lambda _: self.page.open(self.dp_fecha_pago)
        )
        self.fila_opciones_credito = ft.ResponsiveRow([
            self.dropdown_moneda_garantia,
            self.input_garantia_adelanto,
            ft.Container(
                col={"sm": 12, "md": 5},
                content=ft.Row([self.input_fecha_vencimiento, self.btn_cal_vencimiento], spacing=4)
            )
        ], visible=False)

        self.dialogo_cobro = ft.AlertDialog(
            title=ft.Row([
                ft.Icon(ft.icons.POINT_OF_SALE, color="#1E293B", size=24),
                ft.Text("Procesar Cobro de Venta", weight=ft.FontWeight.BOLD, size=18)
            ], spacing=10),
            content=ft.Container(
                width=620,
                content=ft.Column([
                    ft.Container(
                        content=self.lbl_resumen_cobro,
                        padding=10,
                        bgcolor="#F8FAFC",
                        border=ft.border.all(1, "#E2E8F0"),
                        border_radius=8,
                        alignment=ft.alignment.center
                    ),
                    ft.Divider(height=12),
                    ft.Text("1. Condición y Moneda de Venta:", size=12, weight=ft.FontWeight.BOLD, color=ft.colors.GREY_700),
                    ft.ResponsiveRow([self.card_cond_contado, self.card_cond_credito]),
                    ft.ResponsiveRow([self.dropdown_moneda_cobro]),
                    self.fila_opciones_credito,
                    ft.Divider(height=12),
                    ft.Text("2. Métodos de Pago y Montos Recibidos:", size=12, weight=ft.FontWeight.BOLD, color=ft.colors.GREY_700),
                    ft.ResponsiveRow([self.card_pago_efectivo, self.card_pago_yape, self.card_pago_transferencia]),
                    ft.ResponsiveRow([self.card_pago_tarjeta, self.card_pago_dolares]),
                    ft.Divider(height=12),
                    ft.Container(
                        content=self.lbl_vuelto,
                        padding=10,
                        bgcolor="#F8FAFC",
                        border=ft.border.all(1, "#E2E8F0"),
                        border_radius=8,
                        alignment=ft.alignment.center
                    )
                ], tight=True, scroll=ft.ScrollMode.AUTO)
            ),
            actions=[
                ft.TextButton("Cancelar", on_click=lambda e: self.page.close(self.dialogo_cobro)),
                self._crear_boton_confirmar_venta_modal()
            ]
        )

        # 7. Construcción de Paneles Izquierdo y Derecho
        self.panel_izquierdo = ft.Container(
            **self.estilo_tarjeta,
            content=ft.Column([
                ft.Row([
                    ft.Text("Terminal de Ventas", size=18, weight=ft.FontWeight.W_700, color=theme.TEXT_PRIMARY),
                    ft.Container(expand=True),
                    self.input_tipo_cambio
                ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ft.Divider(color=theme.CARD_BORDER, height=12),
                ft.ResponsiveRow([
                    self.dropdown_tipo_doc,
                    self.input_dni,
                    self.input_cliente,
                    self.input_celular,
                    self.input_direccion
                ], spacing=10, run_spacing=10),
                self.lista_resultados_cliente,
                ft.Divider(color=theme.CARD_BORDER, height=12),
                self.fila_categorias,
                ft.Row([
                    ft.Container(content=self.input_buscar, expand=True),
                    self.switch_precio_caja,
                    self.switch_armar_mix
                ], spacing=12, alignment=ft.MainAxisAlignment.SPACE_BETWEEN, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                self.chip_grupo_surtido_pos,
                self.lista_resultados,
                ft.ResponsiveRow(
                    [self.dropdown_empaque, self.input_cantidad, self.dropdown_moneda, self.btn_agregar],
                    spacing=10,
                    run_spacing=10,
                    alignment=ft.MainAxisAlignment.START,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER
                ),
                theme.table_scroll_container(self.tabla_carrito, height=370),
                ft.ResponsiveRow([self.input_observacion])
            ], spacing=10)
        )

        self.input_dias_vigencia = ft.TextField(
            label="Días de Vigencia",
            value="7",
            keyboard_type=ft.KeyboardType.NUMBER,
            input_filter=ft.NumbersOnlyInputFilter(),
            text_align=ft.TextAlign.CENTER,
            **self.estilo_input
        )

        self.lista_alertas_vencimiento_ui = ft.Column(spacing=4, scroll=ft.ScrollMode.AUTO, tight=True)
        self.panel_alertas_vencimiento = ft.Container(
            visible=False,
            margin=ft.margin.only(top=8),
            padding=12,
            bgcolor="#FFF7ED",
            border=ft.border.all(1, "#FED7AA"),
            border_radius=10,
            content=ft.Column([
                ft.Row([
                    ft.Icon(ft.icons.NOTIFICATION_IMPORTANT_ROUNDED, color="#EA580C", size=16),
                    ft.Text("Alertas de Vencimiento (Créditos)", size=12, weight=ft.FontWeight.BOLD, color="#9A3412")
                ], spacing=6),
                ft.Container(
                    content=self.lista_alertas_vencimiento_ui,
                    height=105
                )
            ], spacing=6, tight=True)
        )

        self.btn_modo_proforma = ft.ElevatedButton(
            "Modo Proforma (Sin límite de stock)",
            icon=ft.icons.TOGGLE_OFF,
            width=float('inf'),
            height=40,
            on_click=self.alternar_modo_proforma
        )
        self._refrescar_estilo_modo_proforma()
        self.txt_alerta_stock_cobro = ft.Text("", size=11, color="#991B1B", weight=ft.FontWeight.BOLD)
        self.alerta_stock_insuf_cobro = ft.Container(
            visible=False,
            padding=8,
            bgcolor="#FEF2F2",
            border=ft.border.all(1, "#FCA5A5"),
            border_radius=8,
            content=self.txt_alerta_stock_cobro
        )

        self.panel_derecho = ft.Container(
            **self.estilo_tarjeta,
            content=ft.Column([
                ft.Text("Resumen", size=16, weight=ft.FontWeight.W_700, color=theme.TEXT_PRIMARY),
                ft.Divider(color=theme.CARD_BORDER, height=10),
                ft.Row([
                    ft.Text("Subtotal (S/):", size=13, color=theme.TEXT_SECONDARY),
                    self.lbl_subtotal_pen_resumen,
                ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                ft.Divider(color=theme.CARD_BORDER, height=12),
                ft.Text("TOTAL:", size=12, weight=ft.FontWeight.W_600, color=theme.TEXT_MUTED),
                self.lbl_total_pen,
                self.lbl_total_usd,
                ft.Container(height=4),
                self.alerta_stock_insuf_cobro,
                self._crear_boton_cobrar_ticket(),
                ft.Divider(color=theme.CARD_BORDER, height=16),
                ft.Text("Cotización / Proforma", size=12, weight=ft.FontWeight.W_600, color=theme.TEXT_MUTED),
                self.btn_modo_proforma,
                self.input_dias_vigencia,
                theme.dark_btn(
                    "Generar Proforma",
                    icon=ft.icons.DESCRIPTION_OUTLINED,
                    height=44,
                    radius=8,
                    width=float('inf'),
                    on_click=self.generar_proforma,
                ),
                self.panel_alertas_vencimiento
            ], spacing=8)
        )

        self.btn_ir_aperturar_caja = ft.ElevatedButton(
            "Ir a Aperturar Caja",
            icon=ft.icons.LOCK_OPEN_ROUNDED,
            style=ft.ButtonStyle(
                bgcolor=theme.DANGER_DARK,
                color=ft.colors.WHITE,
                elevation=0,
                shape=ft.RoundedRectangleBorder(radius=8)
            ),
            height=40,
            on_click=self._ir_a_aperturar_caja_click
        )
        self.banner_caja_cerrada = ft.Container(
            visible=False,
            padding=ft.padding.symmetric(horizontal=16, vertical=12),
            bgcolor="#FEF2F2",
            border=ft.border.all(1, "#FCA5A5"),
            border_radius=12,
            content=ft.Row([
                ft.Icon(ft.icons.LOCK_CLOCK, color=theme.DANGER_DARK, size=24),
                ft.Text(
                    "CAJA CERRADA: Debe aperturar la caja y definir el Tipo de Cambio antes de realizar ventas",
                    size=13,
                    weight=ft.FontWeight.BOLD,
                    color="#991B1B",
                    expand=True
                ),
                self.btn_ir_aperturar_caja
            ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        )

        self.txt_banner_proforma = ft.Text("", size=13, weight=ft.FontWeight.BOLD, color="#1E3A8A", expand=True)
        self.banner_proforma_activa = ft.Container(
            visible=False,
            padding=ft.padding.symmetric(horizontal=16, vertical=10),
            bgcolor="#EFF6FF",
            border=ft.border.all(1, "#93C5FD"),
            border_radius=12,
            content=ft.Row([
                ft.Icon(ft.icons.SWAP_HORIZ_ROUNDED, color=theme.PRIMARY, size=24),
                self.txt_banner_proforma,
                ft.OutlinedButton(
                    "Actualizar a precios actuales", icon=ft.icons.PRICE_CHANGE_OUTLINED,
                    on_click=self.actualizar_carrito_a_precios_actuales
                ),
                ft.TextButton(
                    "Cancelar vinculación", icon=ft.icons.LINK_OFF,
                    style=ft.ButtonStyle(color="#B91C1C"),
                    on_click=self.cancelar_vinculacion_proforma
                )
            ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        )

        self.content = ft.Column([
            self.banner_caja_cerrada,
            self.banner_proforma_activa,
            ft.ResponsiveRow([
                ft.Column([self.panel_izquierdo], col={"sm": 12, "md": 8, "lg": 9}),
                ft.Column([self.panel_derecho], col={"sm": 12, "md": 4, "lg": 3})
            ], spacing=16, run_spacing=16)
        ], spacing=12, tight=True)

        self._renderizar_botones_categorias()
        self.page.fn_actualizar_alertas_pos = self._actualizar_panel_alertas_vencimiento
        self._actualizar_panel_alertas_vencimiento(actualizar_pagina=False)

    def _crear_boton_confirmar_venta_modal(self):
        self.btn_confirmar_venta_modal = ft.ElevatedButton(
            "Confirmar Venta",
            icon=ft.icons.CHECK,
            bgcolor=theme.SUCCESS_DARK,
            color=ft.colors.WHITE,
            style=ft.ButtonStyle(elevation=0, shape=ft.RoundedRectangleBorder(radius=8)),
            on_click=self.confirmar_y_guardar_venta
        )
        return self.btn_confirmar_venta_modal

    def _crear_boton_cobrar_ticket(self):
        self.btn_cobrar_ticket = ft.ElevatedButton(
            "Cobrar Ticket (F10)",
            icon=ft.icons.PAYMENTS_OUTLINED,
            style=ft.ButtonStyle(
                bgcolor=theme.PRIMARY,
                color=ft.colors.WHITE,
                elevation=0,
                shape=ft.RoundedRectangleBorder(radius=10)
            ),
            width=float('inf'),
            height=48,
            on_click=self.procesar_venta
        )
        return self.btn_cobrar_ticket

    def _ir_a_aperturar_caja_click(self, e=None):
        if callable(self.fn_ir_aperturar_caja):
            self.fn_ir_aperturar_caja()

    def verificar_estado_caja(self, actualizar_pagina: bool = True) -> dict | None:
        """
        Consulta obtener_caja_abierta() en MySQL, actualiza el banner superior de CAJA CERRADA,
        habilita/deshabilita los botones de cobro (manteniendo catálogo y proformas operativos)
        y sincroniza el Tipo de Cambio vigente en el POS.
        """
        caja = obtener_caja_abierta()
        self.caja_abierta_actual = caja
        abierta = (caja is not None)

        if hasattr(self, "banner_caja_cerrada"):
            self.banner_caja_cerrada.visible = not abierta
        if hasattr(self, "btn_cobrar_ticket"):
            self.btn_cobrar_ticket.disabled = not abierta
            self.btn_cobrar_ticket.style = ft.ButtonStyle(
                bgcolor=theme.PRIMARY if abierta else "#94A3B8",
                color=ft.colors.WHITE,
                elevation=0,
                shape=ft.RoundedRectangleBorder(radius=10)
            )
            self.btn_cobrar_ticket.tooltip = (
                "Procesar cobro de la venta" if abierta else "Caja cerrada: debe aperturar caja antes de vender"
            )
        if hasattr(self, "btn_confirmar_venta_modal"):
            self.btn_confirmar_venta_modal.disabled = not abierta

        if hasattr(self, "input_tipo_cambio"):
            tc_mem = float(DataManager.tc_actual or 3.75)
            if tc_mem > 0:
                nuevo_tc_str = f"{round(tc_mem, 3):.3f}"
                if self.input_tipo_cambio.value != nuevo_tc_str:
                    self.input_tipo_cambio.value = nuevo_tc_str
                    if self.tabla_carrito.rows or self.producto_pos_actual:
                        self.recalcular_carrito_por_tc(actualizar_pagina=False)

        if actualizar_pagina and self.page:
            self.page.update()
        return caja

    def _actualizar_panel_alertas_vencimiento(self, actualizar_pagina: bool = False):
        """Renderiza desde memoria (0 SQL) el panel compacto de alertas de vencimiento en la esquina inferior derecha."""
        if not hasattr(self, "panel_alertas_vencimiento"):
            return
        alertas = DataManager.obtener_alertas_vencimiento()
        self.lista_alertas_vencimiento_ui.controls.clear()
        if not alertas:
            self.panel_alertas_vencimiento.visible = False
            if actualizar_pagina and self.page:
                self.page.update()
            return

        for al in alertas:
            cli = al.get("cliente", "VARIOS")
            cod = al.get("codigo_ticket", "")
            dias_raw = al.get("dias_restantes")
            simb = al.get("simbolo", "S/")
            saldo = float(al.get("saldo", 0.0))
            monto_str = al.get("saldo_texto") or f"{simb} {saldo:.2f}"

            if dias_raw is None:
                txt_alerta = f"{cli} — crédito pendiente ({cod}: {monto_str})"
                color_txt = "#9A3412"
                bg_item = "#FFEDD5"
            else:
                dias = int(dias_raw)
                if dias < 0:
                    d_abs = abs(dias)
                    txt_alerta = f"{cli} — deuda VENCIDA hace {d_abs} {'día' if d_abs == 1 else 'días'} ({cod}: {monto_str})"
                    color_txt = "#991B1B"
                    bg_item = "#FEE2E2"
                elif dias == 0:
                    txt_alerta = f"{cli} — deuda vence HOY ({cod}: {monto_str})"
                    color_txt = "#B91C1C"
                    bg_item = "#FECACA"
                else:
                    txt_alerta = f"{cli} — deuda vence en {dias} {'día' if dias == 1 else 'días'} ({cod}: {monto_str})"
                    color_txt = "#9A3412"
                    bg_item = "#FFEDD5"

            self.lista_alertas_vencimiento_ui.controls.append(
                ft.Container(
                    padding=ft.padding.symmetric(horizontal=8, vertical=4),
                    bgcolor=bg_item,
                    border_radius=6,
                    content=ft.Text(txt_alerta, size=11, weight=ft.FontWeight.W_600, color=color_txt)
                )
            )

        self.panel_alertas_vencimiento.visible = True
        if actualizar_pagina and self.page:
            self.page.update()

    # --- LÓGICA CONDICIONAL DEL TIPO DE CAMBIO (TC) Y EMPAQUES DINÁMICOS EN MEMORIA (POS) ---
    def _obtener_tc_actual(self) -> float:
        """Retorna de forma segura el Tipo de Cambio actual (> 0.5) conservando hasta 3 decimales, con fallback a caché."""
        val = DataManager.parsear_tc_valido(self.input_tipo_cambio.value)
        if val is not None:
            DataManager.tc_actual = val
            return val
        return float(DataManager.tc_actual or 3.75)

    def _evaluar_precio_con_tc(self, precio_soles: float, precio_dolares: float, moneda: str) -> tuple[float, bool, float]:
        """
        Regla de Decisión Multimoneda al Agregar un Producto al Carrito:
        - Caso 1 (Venta en USD): NO aplica TC. Usa directamente precio_dolares.
        - Caso 2 (Venta en PEN y precio_soles > 0): NO aplica TC. Usa directamente precio_soles nativo.
        - Caso 3 (Venta en PEN, precio_soles <= 0 y precio_dolares > 0):
          SÍ aplica conversión round(precio_dolares * tc_actual, 2) y marca convertido_por_tc = True.
        Retorna: (precio_unitario_final, convertido_por_tc, precio_base_usd)
        """
        p_sol = float(precio_soles or 0.0)
        p_usd = float(precio_dolares or 0.0)

        # Caso 1 — Venta en Dólares (USD)
        if moneda == "USD":
            return round(p_usd, 2), False, p_usd

        # Caso 2 — Venta en Soles (PEN) y el producto/empaque SÍ tiene precio en Soles (> 0)
        if p_sol > 0:
            return round(p_sol, 2), False, p_usd

        # Caso 3 — Venta en Soles (PEN), NO tiene precio en Soles (0 o None), pero SÍ tiene precio en Dólares (> 0)
        if p_usd > 0:
            tc_actual = self._obtener_tc_actual()
            return round(p_usd * tc_actual, 2), True, p_usd

        return 0.00, False, 0.00

    def formatear_tipo_cambio(self, e=None):
        """Persiste de inmediato en on_blur / on_submit cancelando el timer pendiente y formatea a 3 decimales."""
        guardado = DataManager.guardar_tipo_cambio(self.input_tipo_cambio.value)
        tc_final = guardado if guardado is not None else float(DataManager.tc_actual)
        self.input_tipo_cambio.value = DataManager.formatear_tc(tc_final)
        fn_tb = getattr(self.page, "fn_actualizar_topbar", None)
        if callable(fn_tb):
            fn_tb(consultar_caja=False, actualizar_pagina=False)
        self.recalcular_carrito_por_tc()

    def recalcular_carrito_por_tc(self, e=None, actualizar_pagina: bool = True):
        """
        Recálculo reactivo al modificar el Tipo de Cambio (TC):
        - En on_change: actualiza DataManager.tc_actual al instante y programa guardado con debounce (~0.6 s).
        - Recalcula surtidos y filas con convertido_por_tc == True y subtotal_editado_manual == False.
        """
        if e is not None:
            nuevo_tc = DataManager.programar_guardado_tc(self.input_tipo_cambio.value)
        else:
            nuevo_tc = DataManager.parsear_tc_valido(self.input_tipo_cambio.value)
        if nuevo_tc is None:
            return
        DataManager.tc_actual = nuevo_tc
        if e is not None and not self.tabla_carrito.rows and not self.producto_pos_actual:
            return

        if self.producto_pos_actual:
            self._cargar_empaques_producto_pos(self.producto_pos_actual, conservar_seleccion=True, actualizar_pagina=False)

        lotes_combo_tc: dict[str, list[tuple[ft.DataRow, int, dict]]] = {}
        for fila in self.tabla_carrito.rows:
            meta = fila.data if (hasattr(fila, "data") and isinstance(fila.data, dict)) else {}
            es_unidad_simple = (meta.get("nombre_empaque") == "Unidad" and int(meta.get("unidades_contenidas", 1)) == 1)
            if es_unidad_simple:
                continue
            batch_id_tc = meta.get("combo_batch_id")
            if batch_id_tc and meta.get("convertido_por_tc") is True:
                try:
                    cant_b = int(fila.cells[4].content.value)
                except (ValueError, AttributeError):
                    cant_b = 1
                lotes_combo_tc.setdefault(str(batch_id_tc), []).append((fila, cant_b, meta))

            if meta.get("convertido_por_tc") is True and meta.get("subtotal_editado_manual") is False and not meta.get("precio_cotizado_fijo", False):
                precio_base_usd = float(meta.get("precio_base_usd", 0.0))
                try:
                    cant = int(fila.cells[4].content.value)
                except (ValueError, AttributeError):
                    cant = 1

                nuevo_pu = round(precio_base_usd * nuevo_tc, 2)
                nuevo_sub_pen = round(nuevo_pu * cant, 2)
                meta["tc_aplicado"] = nuevo_tc

                fila.cells[5].content.value = f"{nuevo_pu:.2f}"
                fila.cells[5].content.tooltip = f"Convertido de ${precio_base_usd:.2f} × TC ({nuevo_tc:.3f})"
                lbl_badge_tc = meta.get("lbl_badge_tc")
                if lbl_badge_tc is not None:
                    lbl_badge_tc.value = f"TC: {nuevo_tc:.3f} (${precio_base_usd:.2f})"
                fila.cells[6].content.value = f"{nuevo_sub_pen:.2f}"

        for _, filas_lote in lotes_combo_tc.items():
            if not filas_lote or any(m.get("subtotal_editado_manual", False) for _, _, m in filas_lote):
                continue
            m0 = filas_lote[0][2]
            req_lote = int(m0.get("combo_unidades_req", 0) or 0)
            p_emp_usd_lote = float(m0.get("combo_precio_emp_usd", 0.0) or 0.0)
            cant_combos_lote = int(m0.get("combo_cant_combos", 1) or 1)
            if req_lote > 0 and p_emp_usd_lote > 0 and sum(c for _, c, _ in filas_lote) == req_lote:
                total_combo_tc = round(round(p_emp_usd_lote * nuevo_tc, 2) * cant_combos_lote, 2)
                pu_combo_tc = round(total_combo_tc / req_lote, 2)
                acum_lote = 0.0
                ult_idx_lote = len(filas_lote) - 1
                for idx_l, (f_lote, c_lote, _) in enumerate(filas_lote):
                    f_lote.cells[5].content.value = f"{pu_combo_tc:.2f}"
                    if idx_l < ult_idx_lote:
                        sub_l = round(pu_combo_tc * c_lote, 2)
                        acum_lote = round(acum_lote + sub_l, 2)
                    else:
                        sub_l = max(0.0, round(total_combo_tc - acum_lote, 2))
                    f_lote.cells[6].content.value = f"{sub_l:.2f}"

        self.recalcular_surtidos(actualizar_pagina=False)
        self.actualizar_totales(actualizar_pagina=actualizar_pagina)

    def cambiar_switch_precio_caja(self, e=None):
        """Recalcula precios de unidades y grupos surtidos en el carrito al activar/desactivar 'Forzar Precio por Caja'."""
        self.recalcular_surtidos(actualizar_pagina=True)

    def recalcular_surtidos(self, actualizar_pagina: bool = False):
        """
        Función central de agrupación y descuento por Grupo Surtido en el POS:
        1. Agrupa los ítems del carrito en modalidad 'Unidad' que comparten el mismo grupo_surtido (strip().upper()).
        2. Suma el total de unidades del grupo (total_grupo).
        3. Si total_grupo >= unidades_por_caja (con unidades_por_caja > 1) O si el switch 'Forzar Precio por Caja' está activo:
           - Calcula el precio unitario con descuento: precio_caja / unidades_por_caja (aplicando la regla condicional de TC).
           - Actualiza precio_unitario y subtotal de todos los ítems de ese grupo y marca surtido_aplicado = True.
        4. Si total_grupo < unidades_por_caja y el switch está apagado:
           - Restaura automáticamente su precio unitario normal (precio_unitario_normal_s / d) y marca surtido_aplicado = False.
        """
        cantidades_por_grupo: dict[str, int] = {}
        for fila in self.tabla_carrito.rows:
            meta = fila.data if (hasattr(fila, "data") and isinstance(fila.data, dict)) else {}
            if meta.get("nombre_empaque") == "Unidad" and int(meta.get("unidades_contenidas", 1)) == 1:
                id_p = int(meta.get("id_producto", 0) or int(fila.cells[0].content.content.value))
                prod = DataManager.obtener_producto_por_id(id_p)
                grupo_raw = meta.get("grupo_surtido")
                if grupo_raw is None and prod:
                    grupo_raw = prod.get("grupo_surtido")
                grupo = str(grupo_raw or "").strip().upper()
                if grupo:
                    try:
                        c_fila = int(fila.cells[4].content.value)
                    except (ValueError, AttributeError):
                        c_fila = 0
                    cantidades_por_grupo[grupo] = cantidades_por_grupo.get(grupo, 0) + c_fila

        forzar_caja = bool(self.switch_precio_caja.value)
        tc_actual = self._obtener_tc_actual()
        grupos_surtidos_activos: dict[tuple[str, str], list[tuple[ft.DataRow, int, float, int, bool]]] = {}

        for fila in self.tabla_carrito.rows:
            meta = fila.data if (hasattr(fila, "data") and isinstance(fila.data, dict)) else {}
            if meta.get("nombre_empaque") != "Unidad" or int(meta.get("unidades_contenidas", 1)) != 1:
                continue

            id_p = int(meta.get("id_producto", 0) or int(fila.cells[0].content.content.value))
            prod = DataManager.obtener_producto_por_id(id_p)

            try:
                cant_fila = int(fila.cells[4].content.value)
            except (ValueError, AttributeError):
                cant_fila = 1

            moneda_fila = meta.get("moneda_origen")
            if not moneda_fila:
                es_pen_actual = self._leer_monto_celda(fila.cells[6]) > 0 or self._leer_monto_celda(fila.cells[7]) == 0
                moneda_fila = "PEN" if es_pen_actual else "USD"
                meta["moneda_origen"] = moneda_fila

            grupo_raw = meta.get("grupo_surtido")
            if grupo_raw is None and prod:
                grupo_raw = prod.get("grupo_surtido")
            grupo = str(grupo_raw or "").strip().upper()
            meta["grupo_surtido"] = grupo

            unidades_por_caja = int(meta.get("unidades_por_caja", 0) or (prod.get("unidades_por_caja", 1) if prod else 1))
            if unidades_por_caja <= 1 and prod:
                unidades_por_caja = max(1, int(prod.get("unidades_por_caja", 1)))
            meta["unidades_por_caja"] = unidades_por_caja

            p_norm_s = float(meta.get("precio_unitario_normal_s", prod["precio_uni_pen"] if prod else 0.0) or 0.0)
            p_norm_d = float(meta.get("precio_unitario_normal_d", prod["precio_uni_usd"] if prod else 0.0) or 0.0)
            p_caja_s = float(meta.get("precio_caja_s", prod.get("precio_caja_s", 0.0) if prod else 0.0) or 0.0)
            p_caja_d = float(meta.get("precio_caja_d", prod.get("precio_caja_d", 0.0) if prod else 0.0) or 0.0)

            meta["precio_unitario_normal_s"] = p_norm_s
            meta["precio_unitario_normal_d"] = p_norm_d
            meta["precio_caja_s"] = p_caja_s
            meta["precio_caja_d"] = p_caja_d

            total_grupo = cantidades_por_grupo.get(grupo, cant_fila) if grupo else cant_fila
            tiene_precio_caja = (p_caja_s > 0 or p_caja_d > 0) and unidades_por_caja > 1

            # Condición de activación vs reversión
            cumple_surtido_grupo = bool(grupo and unidades_por_caja > 1 and total_grupo >= unidades_por_caja and tiene_precio_caja)
            cumple_forzar_caja = bool(forzar_caja and tiene_precio_caja)
            surtido_aplicado = bool(cumple_surtido_grupo or cumple_forzar_caja)
            meta["surtido_aplicado"] = surtido_aplicado

            if meta.get("precio_cotizado_fijo", False):
                convertido_por_tc = False
                precio_base_usd = 0.0
                meta["surtido_aplicado"] = surtido_aplicado = False
            elif not meta.get("subtotal_editado_manual", False):
                if surtido_aplicado:
                    base_pen = round(p_caja_s / unidades_por_caja, 2) if p_caja_s > 0 else 0.00
                    base_usd = round(p_caja_d / unidades_por_caja, 2) if p_caja_d > 0 else 0.00
                else:
                    base_pen = p_norm_s
                    base_usd = p_norm_d

                precio_final, convertido_por_tc, precio_base_usd = self._evaluar_precio_con_tc(base_pen, base_usd, moneda_fila)
                meta["convertido_por_tc"] = convertido_por_tc
                meta["precio_base_usd"] = precio_base_usd
                meta["tc_aplicado"] = round(tc_actual, 3) if convertido_por_tc else None

                sub_pen = round(precio_final * cant_fila, 2) if moneda_fila == "PEN" else 0.00
                sub_usd = round(precio_final * cant_fila, 2) if moneda_fila == "USD" else 0.00

                fila.cells[5].content.value = f"{precio_final:.2f}"
                fila.cells[6].content.value = f"{sub_pen:.2f}"
                fila.cells[7].content.value = f"{sub_usd:.2f}"
            else:
                convertido_por_tc = bool(meta.get("convertido_por_tc", False))
                precio_base_usd = float(meta.get("precio_base_usd", 0.0) or 0.0)

            tc_badge_val = float(meta.get("tc_aplicado") or tc_actual)

            # Estilo visual del Precio Unitario en la fila del carrito
            if surtido_aplicado:
                fila.cells[5].content.color = "#059669"
                fila.cells[5].content.weight = ft.FontWeight.W_700
                fila.cells[5].content.tooltip = (
                    f"Descuento Surtido '{grupo}' ({total_grupo}/{unidades_por_caja} uds)"
                    if grupo else f"Precio por Caja aplicado (÷{unidades_por_caja} uds)"
                )
            elif convertido_por_tc:
                fila.cells[5].content.color = "#1D4ED8"
                fila.cells[5].content.weight = ft.FontWeight.W_600
                fila.cells[5].content.tooltip = f"Convertido de ${precio_base_usd:.2f} × TC ({tc_badge_val:.3f})"
            else:
                fila.cells[5].content.color = None
                fila.cells[5].content.weight = None
                fila.cells[5].content.tooltip = None

            # Badges visuales en la celda de Descripción del carrito
            badges_desc = []
            if surtido_aplicado:
                txt_badge_surt = f"SURTIDO • {grupo} ({total_grupo}/{unidades_por_caja})" if grupo else "P. CAJA"
                badges_desc.append(
                    ft.Container(
                        padding=ft.padding.symmetric(horizontal=6, vertical=1),
                        bgcolor="#DCFCE7",
                        border=ft.border.all(1, "#10B981"),
                        border_radius=4,
                        content=ft.Text(
                            txt_badge_surt,
                            size=10,
                            color="#065F46",
                            weight=ft.FontWeight.BOLD
                        )
                    )
                )
            elif grupo:
                badges_desc.append(
                    ft.Container(
                        padding=ft.padding.symmetric(horizontal=5, vertical=1),
                        bgcolor="#F1F5F9",
                        border=ft.border.all(1, "#CBD5E1"),
                        border_radius=4,
                        content=ft.Text(
                            f"Surtido: {grupo} ({total_grupo}/{unidades_por_caja})",
                            size=10,
                            color="#475569",
                            weight=ft.FontWeight.W_600
                        )
                    )
                )

            lbl_badge_tc = None
            if convertido_por_tc:
                lbl_badge_tc = ft.Text(
                    f"TC: {tc_badge_val:.3f} (${precio_base_usd:.2f})",
                    size=10,
                    color="#1D4ED8",
                    weight=ft.FontWeight.BOLD
                )
                badges_desc.append(
                    ft.Container(
                        padding=ft.padding.symmetric(horizontal=5, vertical=1),
                        bgcolor="#DBEAFE",
                        border_radius=4,
                        content=lbl_badge_tc
                    )
                )
            meta["lbl_badge_tc"] = lbl_badge_tc

            nom_mostrar = str(meta.get("nombre_producto") or (prod["nombre"] if prod else ""))
            if badges_desc:
                fila.cells[1].content.content = ft.Column([
                    ft.Text(nom_mostrar, size=12, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.Row(badges_desc, spacing=4, wrap=True)
                ], spacing=2, tight=True)
            else:
                fila.cells[1].content.content = ft.Text(nom_mostrar, size=12, max_lines=3, overflow=ft.TextOverflow.ELLIPSIS)

            if surtido_aplicado and grupo and unidades_por_caja > 1:
                p_caja_eval, _, _ = self._evaluar_precio_con_tc(p_caja_s, p_caja_d, moneda_fila)
                grupos_surtidos_activos.setdefault((grupo, moneda_fila), []).append(
                    (fila, cant_fila, p_caja_eval, unidades_por_caja, bool(meta.get("subtotal_editado_manual", False)))
                )

        # Ajuste del último ítem en combos surtidos agrupados para absorber diferencia de redondeo (±0.01–0.04)
        for (_, mon_g), entradas_g in grupos_surtidos_activos.items():
            if not entradas_g or any(ed_manual for _, _, _, _, ed_manual in entradas_g):
                continue
            claves_caja_g = {(round(pc_g, 2), upc_g) for _, _, pc_g, upc_g, _ in entradas_g}
            if len(claves_caja_g) != 1:
                continue
            p_caja_unico, upc_unico = next(iter(claves_caja_g))
            if p_caja_unico <= 0 or upc_unico <= 1:
                continue
            cant_total_g = sum(c_g for _, c_g, _, _, _ in entradas_g)
            total_objetivo_g = round((p_caja_unico * cant_total_g) / upc_unico, 2)
            idx_celda_g = 6 if mon_g == "PEN" else 7
            suma_previa_g = round(
                sum(self._leer_monto_celda(f_g.cells[idx_celda_g]) for f_g, _, _, _, _ in entradas_g[:-1]),
                2
            )
            sub_ultimo_g = max(0.0, round(total_objetivo_g - suma_previa_g, 2))
            entradas_g[-1][0].cells[idx_celda_g].content.value = f"{sub_ultimo_g:.2f}"

        self.actualizar_totales(actualizar_pagina=actualizar_pagina)

    def _recalcular_grupos_surtidos_carrito(self):
        """Alias de compatibilidad conectado a recalcular_surtidos()."""
        self.recalcular_surtidos(actualizar_pagina=False)

    def cambiar_moneda_selector_pos(self, e=None):
        """Refresca las etiquetas de precios del selector de Empaque y el chip de Surtido cuando cambia la moneda (PEN/USD)."""
        self._cargar_empaques_producto_pos(self.producto_pos_actual, conservar_seleccion=True, actualizar_pagina=False)
        self.recalcular_surtidos(actualizar_pagina=True)

    def _actualizar_chip_surtido_pos(self, prod: dict | None):
        """Actualiza el indicador visual de Grupo Surtido del producto seleccionado en el POS."""
        if not hasattr(self, "chip_grupo_surtido_pos"):
            return
        grupo = (prod.get("grupo_surtido") or "").strip().upper() if prod else ""
        if not prod or not grupo:
            self.lbl_chip_surtido_pos.value = ""
            self.chip_grupo_surtido_pos.visible = False
            return

        moneda = self.dropdown_moneda.value or "PEN"
        simb = "$" if moneda == "USD" else "S/"
        unids_c = max(1, int(prod.get("unidades_por_caja", 1) or 1))
        p_caja_s = float(prod.get("precio_caja_s", 0.0) or 0.0)
        p_caja_d = float(prod.get("precio_caja_d", 0.0) or 0.0)

        u_s = round(p_caja_s / unids_c, 2) if (p_caja_s > 0 and unids_c > 1) else 0.0
        u_d = round(p_caja_d / unids_c, 2) if (p_caja_d > 0 and unids_c > 1) else 0.0
        p_u_surt, conv_surt, _ = self._evaluar_precio_con_tc(u_s, u_d, moneda)
        tag_tc = " [TC]" if conv_surt else ""

        if p_u_surt > 0 and unids_c > 1:
            self.lbl_chip_surtido_pos.value = f"Surtido: {grupo}  •  Mín. Caja/Empaque: {unids_c} uds  •  P. Unit Surtido: {simb} {p_u_surt:.2f}{tag_tc}"
        else:
            self.lbl_chip_surtido_pos.value = f"Surtido: {grupo}  •  Mín. Caja/Empaque: {unids_c} uds"
        self.chip_grupo_surtido_pos.visible = True

    def _cargar_empaques_producto_pos(self, prod: dict | None, conservar_seleccion: bool = False, actualizar_pagina: bool = True):
        """
        Puebla dinámicamente el selector de Empaque desde memoria y actualiza el chip de Grupo Surtido.
        """
        seleccion_previa = self.dropdown_empaque.value if conservar_seleccion else "Unidad"
        self.mapa_empaques_pos_actual = {}
        self._actualizar_chip_surtido_pos(prod)

        if not prod:
            self.dropdown_empaque.options = [
                ft.dropdown.Option(key="Unidad", text="Unidad"),
                ft.dropdown.Option(key="Empaque", text="Empaque")
            ]
            self.dropdown_empaque.value = "Unidad"
            if actualizar_pagina:
                self.page.update()
            return

        moneda = self.dropdown_moneda.value or "PEN"
        es_usd = (moneda == "USD")
        simb = "$" if es_usd else "S/"

        p_uni_mostrar, conv_uni, _ = self._evaluar_precio_con_tc(prod["precio_uni_pen"], prod["precio_uni_usd"], moneda)
        unids_caja_base = max(1, int(prod.get("unidades_por_caja", 1) or 1))
        p_caja_s_norm = float(prod.get("precio_caja_s", prod["precio_caja_pen"]) or 0.0)
        p_caja_d_norm = float(prod.get("precio_caja_d", prod["precio_caja_usd"]) or 0.0)
        p_emp_mostrar, conv_emp, _ = self._evaluar_precio_con_tc(p_caja_s_norm, p_caja_d_norm, moneda)
        tag_tc_uni = " [TC]" if conv_uni else ""
        tag_tc_emp = " [TC]" if conv_emp else ""

        self.mapa_empaques_pos_actual["Unidad"] = {
            "nombre": "Unidad",
            "unidades_contenidas": 1,
            "precio_pen": prod["precio_uni_pen"],
            "precio_usd": prod["precio_uni_usd"]
        }
        unids_emp_opt = unids_caja_base if (unids_caja_base > 1 and (p_caja_s_norm > 0 or p_caja_d_norm > 0)) else 1
        self.mapa_empaques_pos_actual["Empaque"] = {
            "nombre": "Empaque",
            "unidades_contenidas": unids_emp_opt,
            "precio_pen": p_caja_s_norm,
            "precio_usd": p_caja_d_norm
        }

        tiene_emp_custom = any(
            str(pe.get("nombre_empaque", "")).strip().lower() not in ("", "unidad", "empaque")
            for pe in prod.get("empaques", [])
        )
        opciones = [
            ft.dropdown.Option(key="Unidad", text=f"Unidad ({simb} {p_uni_mostrar:.2f}{tag_tc_uni})")
        ]
        if not tiene_emp_custom:
            lbl_emp_base = f"Empaque x{unids_emp_opt}" if unids_emp_opt > 1 else "Empaque"
            opciones.append(ft.dropdown.Option(key="Empaque", text=f"{lbl_emp_base} ({simb} {p_emp_mostrar:.2f}{tag_tc_emp})"))

        for pe in prod.get("empaques", []):
            if tiene_emp_custom and str(pe.get("nombre_empaque", "")).strip().lower() in ("", "unidad", "empaque"):
                continue
            nom_pe = pe["nombre_empaque"]
            unids_pe = max(1, int(pe["unidades_contenidas"]))
            p_pen_pe = float(pe["precio_venta_soles"])
            p_usd_pe = float(pe["precio_venta_dolares"])
            p_pe_mostrar, conv_pe, _ = self._evaluar_precio_con_tc(p_pen_pe, p_usd_pe, moneda)
            tag_tc_pe = " [TC]" if conv_pe else ""

            clave_opt = nom_pe if nom_pe not in ("Unidad", "Empaque") else f"{nom_pe} (x{unids_pe})"
            self.mapa_empaques_pos_actual[clave_opt] = {
                "nombre": nom_pe,
                "unidades_contenidas": unids_pe,
                "precio_pen": p_pen_pe,
                "precio_usd": p_usd_pe
            }
            opciones.append(
                ft.dropdown.Option(
                    key=clave_opt,
                    text=f"{nom_pe} x{unids_pe} ({simb} {p_pe_mostrar:.2f}{tag_tc_pe})"
                )
            )

        self.dropdown_empaque.options = opciones
        if seleccion_previa in self.mapa_empaques_pos_actual:
            self.dropdown_empaque.value = seleccion_previa
        else:
            self.dropdown_empaque.value = "Unidad"

        if actualizar_pagina:
            self.page.update()

    # --- LÓGICA DE CLIENTES (CRM FLEXIBLE MULTIMODAL EN MEMORIA) ---
    def cambiar_tipo_documento(self, e):
        tipo = self.dropdown_tipo_doc.value
        if tipo == "DNI":
            self.input_dni.disabled = False
            self.input_dni.input_filter = ft.InputFilter(allow=True, regex_string=r"^[0-9]{0,8}$", replacement_string="")
            self.input_dni.hint_text = "8 dígitos (Opcional)"
            if self.input_dni.value:
                solo_nums = "".join(c for c in self.input_dni.value if c.isdigit())
                self.input_dni.value = solo_nums[:8]
        elif tipo == "RUC":
            self.input_dni.disabled = False
            self.input_dni.input_filter = ft.InputFilter(allow=True, regex_string=r"^[0-9]{0,11}$", replacement_string="")
            self.input_dni.hint_text = "11 dígitos (Opcional)"
            if self.input_dni.value:
                solo_nums = "".join(c for c in self.input_dni.value if c.isdigit())
                self.input_dni.value = solo_nums[:11]
        elif tipo == "Sin Doc.":
            self.input_dni.value = ""
            self.input_dni.hint_text = "Sin documento"
            self.input_dni.disabled = True
        else:
            self.input_dni.disabled = False
            self.input_dni.input_filter = ft.InputFilter(allow=True, regex_string=r"^[a-zA-Z0-9]{0,15}$", replacement_string="")
            self.input_dni.hint_text = "Opcional"
            if self.input_dni.value and len(self.input_dni.value) > 15:
                self.input_dni.value = self.input_dni.value[:15]
        self.page.update()

    def limpiar_campos_cliente(self, e=None):
        self.cliente_seleccionado_id = None
        self.dropdown_tipo_doc.value = "DNI"
        self.input_dni.disabled = False
        self.input_dni.input_filter = ft.InputFilter(allow=True, regex_string=r"^[0-9]{0,8}$", replacement_string="")
        self.input_dni.hint_text = "DNI / RUC"
        self.input_dni.value = ""
        self.input_cliente.value = ""
        self.input_celular.value = ""
        self.input_direccion.value = "Tacna"
        self.lista_resultados_cliente.controls.clear()
        self.lista_resultados_cliente.visible = False
        if e is not None:
            self.page.update()

    def seleccionar_cliente_crm(self, cli: dict):
        """Autocompleta todos los campos del cliente a partir de un registro en memoria."""
        self.cliente_seleccionado_id = cli.get("id")
        n_doc = cli.get("numero_documento") or ""
        t_doc = cli.get("tipo_documento") or ("Sin Doc." if not n_doc else "DNI")
        if not n_doc:
            self.dropdown_tipo_doc.value = "DNI"
            self.input_dni.disabled = False
            self.input_dni.value = ""
        else:
            self.dropdown_tipo_doc.value = t_doc if t_doc in ("DNI", "RUC", "CE", "Pasaporte", "PTP") else "DNI"
            self.input_dni.disabled = False
            self.input_dni.input_filter = ft.InputFilter(allow=True, regex_string=r"^[a-zA-Z0-9]{0,15}$", replacement_string="")
            self.input_dni.value = n_doc

        self.input_cliente.value = cli.get("nombre_razon_social") or ""
        self.input_celular.value = cli.get("celular") or ""
        self.input_direccion.value = cli.get("direccion") or "Tacna"
        self.lista_resultados_cliente.controls.clear()
        self.lista_resultados_cliente.visible = False
        self.page.update()

    def buscar_cliente_multimodal(self, e, origen: str = "nombre"):
        """
        Filtra clientes instantáneamente en memoria ingresando DNI/RUC, Nombre/Razón Social o Celular.
        """
        self.cliente_seleccionado_id = None
        texto = (e.control.value or "").strip()

        if len(texto) < 2:
            if self.lista_resultados_cliente.visible:
                self.lista_resultados_cliente.controls.clear()
                self.lista_resultados_cliente.visible = False
                self.page.update()
            return

        coincidencias = DataManager.buscar_clientes(texto, limite=6)

        if origen == "dni" and len(texto) in (8, 11) and coincidencias:
            primero = coincidencias[0]
            if primero["_doc_lower"] == texto.lower() and not (self.input_cliente.value or "").strip():
                self.seleccionar_cliente_crm(primero)
                return

        self.lista_resultados_cliente.controls.clear()
        if coincidencias:
            for c in coincidencias:
                nom_c = c["nombre_razon_social"] or "SIN NOMBRE"
                doc_c = c["numero_documento"] if c["numero_documento"] else "Sin DNI/RUC"
                cel_c = c["celular"] if c["celular"] else "Sin celular"
                dir_c = c["direccion"] if c["direccion"] else "Tacna"

                self.lista_resultados_cliente.controls.append(
                    ft.ListTile(
                        dense=True,
                        leading=ft.Icon(ft.icons.PERSON_PIN_CIRCLE_OUTLINED, size=18, color="#2563EB"),
                        title=ft.Text(nom_c, weight=ft.FontWeight.W_600, size=12, color="#0F172A"),
                        subtitle=ft.Text(f"Doc: {doc_c}  |  Cel: {cel_c}  |  Dir: {dir_c}", size=11, color="#64748B"),
                        on_click=lambda ev, cli=c: self.seleccionar_cliente_crm(cli)
                    )
                )
            self.lista_resultados_cliente.visible = True
        else:
            self.lista_resultados_cliente.visible = False

        self.page.update()

    def _guardar_o_actualizar_cliente_crm(self, cursor) -> tuple[int, str, str, str, str]:
        """
        Registra o actualiza al cliente en la BD durante una venta o proforma.
        Soporta clientes nuevos SIN DNI/RUC guardando numero_documento como NULL (o vacío).
        """
        self._ultimo_cliente_crm_guardado = None
        tipo_doc = self.dropdown_tipo_doc.value if self.dropdown_tipo_doc.value else "DNI"
        raw_dni = (self.input_dni.value or "").strip()
        if raw_dni in ("00000000", "-") or tipo_doc == "Sin Doc.":
            raw_dni = ""

        nom_cli = (self.input_cliente.value or "").strip() or "VARIOS"
        cel_cli = (self.input_celular.value or "").strip()
        dir_cli = (self.input_direccion.value or "").strip() or "Tacna"

        if raw_dni:
            cursor.execute(
                "SELECT dni FROM clientes WHERE dni = %s OR numero_documento = %s LIMIT 1",
                (raw_dni, raw_dni)
            )
            fila_cliente = cursor.fetchone()
            if fila_cliente:
                dni_pk = str(fila_cliente[0])
                cursor.execute(
                    """UPDATE clientes
                       SET nombre = CASE WHEN %s != 'VARIOS' THEN %s ELSE nombre END,
                           tipo_documento = %s,
                           numero_documento = %s,
                           nombre_razon_social = CASE WHEN %s != 'VARIOS' THEN %s ELSE nombre_razon_social END,
                           celular = CASE WHEN %s != '' THEN %s ELSE celular END,
                           direccion = %s
                       WHERE dni = %s""",
                    (nom_cli, nom_cli, tipo_doc, raw_dni, nom_cli, nom_cli, cel_cli, cel_cli, dir_cli, dni_pk)
                )
            else:
                dni_pk = raw_dni[:20]
                cursor.execute(
                    """INSERT INTO clientes
                       (dni, nombre, tipo_documento, numero_documento, nombre_razon_social, celular, direccion)
                       VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                    (dni_pk, nom_cli, tipo_doc, raw_dni, nom_cli, cel_cli, dir_cli)
                )
            self._ultimo_cliente_crm_guardado = {
                "id": dni_pk,
                "tipo_documento": tipo_doc,
                "numero_documento": raw_dni,
                "nombre_razon_social": nom_cli,
                "celular": cel_cli,
                "direccion": dir_cli,
            }
            return None, tipo_doc, raw_dni, nom_cli, dir_cli

        dni_encontrado = None
        if self.cliente_seleccionado_id:
            cursor.execute("SELECT dni FROM clientes WHERE dni = %s LIMIT 1", (str(self.cliente_seleccionado_id),))
            row_sel = cursor.fetchone()
            if row_sel:
                dni_encontrado = str(row_sel[0])

        if not dni_encontrado and cel_cli:
            cursor.execute(
                "SELECT dni FROM clientes WHERE celular = %s LIMIT 1",
                (cel_cli,)
            )
            row_cel = cursor.fetchone()
            if row_cel:
                dni_encontrado = str(row_cel[0])

        if not dni_encontrado and nom_cli.upper() != "VARIOS":
            cursor.execute(
                "SELECT dni FROM clientes WHERE LOWER(COALESCE(NULLIF(nombre_razon_social, ''), nombre)) = LOWER(%s) LIMIT 1",
                (nom_cli,)
            )
            row_nom = cursor.fetchone()
            if row_nom:
                dni_encontrado = str(row_nom[0])

        if not dni_encontrado and nom_cli.upper() == "VARIOS" and not cel_cli:
            cursor.execute(
                "SELECT dni FROM clientes WHERE dni = '00000000' OR UPPER(COALESCE(NULLIF(nombre_razon_social, ''), nombre)) = 'VARIOS' LIMIT 1"
            )
            row_var = cursor.fetchone()
            if row_var:
                dni_encontrado = str(row_var[0])

        if dni_encontrado:
            if nom_cli.upper() != "VARIOS" or cel_cli:
                cursor.execute(
                    """UPDATE clientes
                       SET nombre = CASE WHEN %s != 'VARIOS' THEN %s ELSE nombre END,
                           nombre_razon_social = CASE WHEN %s != 'VARIOS' THEN %s ELSE nombre_razon_social END,
                           celular = CASE WHEN %s != '' THEN %s ELSE celular END,
                           direccion = %s
                       WHERE dni = %s""",
                    (nom_cli, nom_cli, nom_cli, nom_cli, cel_cli, cel_cli, dir_cli, dni_encontrado)
                )
        else:
            if nom_cli.upper() == "VARIOS" and not cel_cli:
                dni_gen = "00000000"
            elif cel_cli:
                dni_gen = f"SD-{cel_cli[:17]}"
            else:
                dni_gen = f"SD-{abs(hash(nom_cli.upper())) % 1000000000:09d}"
            cursor.execute(
                """INSERT IGNORE INTO clientes
                   (dni, nombre, tipo_documento, numero_documento, nombre_razon_social, celular, direccion)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (dni_gen[:20], nom_cli, tipo_doc, "", nom_cli, cel_cli, dir_cli)
            )
            dni_encontrado = dni_gen[:20]

        self._ultimo_cliente_crm_guardado = {
            "id": dni_encontrado,
            "tipo_documento": tipo_doc,
            "numero_documento": "",
            "nombre_razon_social": nom_cli,
            "celular": cel_cli,
            "direccion": dir_cli,
        }
        return None, tipo_doc, "", nom_cli, dir_cli

    # --- LÓGICA DE CATEGORÍAS DINÁMICAS Y BÚSQUEDA EN MEMORIA ---
    def _estilo_boton_categoria(self, activo: bool) -> ft.ButtonStyle:
        if activo:
            return ft.ButtonStyle(
                bgcolor=theme.PRIMARY,
                color=ft.colors.WHITE,
                elevation=0,
                side=ft.BorderSide(1, theme.PRIMARY),
                shape=ft.RoundedRectangleBorder(radius=8),
                padding=ft.padding.symmetric(horizontal=14, vertical=6)
            )
        return ft.ButtonStyle(
            bgcolor=theme.CARD_BG,
            color=theme.TEXT_SECONDARY,
            elevation=0,
            side=ft.BorderSide(1, theme.CARD_BORDER),
            shape=ft.RoundedRectangleBorder(radius=8),
            padding=ft.padding.symmetric(horizontal=14, vertical=6)
        )

    def _actualizar_estado_visual_categorias(self):
        for ctrl in self.fila_categorias.controls:
            es_activo = (ctrl.data == self.categoria_seleccionada)
            ctrl.style = self._estilo_boton_categoria(es_activo)

    def _renderizar_botones_categorias(self):
        self.fila_categorias.controls.clear()
        categorias_mem = DataManager.obtener_categorias()
        if categorias_mem:
            btn_todas = ft.OutlinedButton(
                "TODAS",
                data=None,
                style=self._estilo_boton_categoria(self.categoria_seleccionada is None),
                height=34,
                on_click=lambda e: self.filtrar_por_categoria(None)
            )
            self.fila_categorias.controls.append(btn_todas)

            for nom_cat in categorias_mem:
                btn_cat = ft.OutlinedButton(
                    nom_cat,
                    data=nom_cat,
                    style=self._estilo_boton_categoria(self.categoria_seleccionada == nom_cat),
                    height=34,
                    on_click=lambda e, c=nom_cat: self.filtrar_por_categoria(c)
                )
                self.fila_categorias.controls.append(btn_cat)

    def cargar_categorias_dinamicas(self, forzar_bd: bool = True):
        """
        Sincroniza la vista POS con el caché en memoria cuando se producen cambios en Inventario/Compras.
        """
        if forzar_bd:
            DataManager.recargar_categorias()
            DataManager.recargar_productos()
        tc_mem_str = DataManager.formatear_tc(DataManager.tc_actual)
        if self.input_tipo_cambio.value != tc_mem_str:
            self.input_tipo_cambio.value = tc_mem_str
            self.recalcular_carrito_por_tc()
        self._renderizar_botones_categorias()
        self._actualizar_panel_alertas_vencimiento(actualizar_pagina=False)
        if self.producto_pos_actual:
            actualizado = DataManager.obtener_producto_por_id(self.producto_pos_actual["id_producto"])
            self.producto_pos_actual = actualizado
            self._cargar_empaques_producto_pos(actualizado, conservar_seleccion=True, actualizar_pagina=False)

    def filtrar_por_categoria(self, nombre_categoria):
        self.categoria_seleccionada = nombre_categoria
        self._actualizar_estado_visual_categorias()
        busqueda_actual = (self.input_buscar.value or "").strip()
        if nombre_categoria is None and len(busqueda_actual) < 2:
            self.lista_resultados.controls.clear()
            self.lista_resultados.visible = False
            self.page.update()
            return
        self.ejecutar_busqueda_dinamica(busqueda_actual)

    def limpiar_busqueda(self, e):
        self.input_buscar.value = ""
        self.producto_pos_actual = None
        self._cargar_empaques_producto_pos(None, actualizar_pagina=False)
        self.categoria_seleccionada = None
        self._actualizar_estado_visual_categorias()
        self.lista_resultados.controls.clear()
        self.lista_resultados.visible = False
        self.page.update()

    def seleccionar_autocompletado(self, prod: dict):
        self.producto_pos_actual = prod
        self.input_buscar.value = prod["nombre"]
        self.lista_resultados.visible = False
        self._cargar_empaques_producto_pos(prod, actualizar_pagina=False)
        self.page.update()

    def buscar_dinamico(self, e):
        """Filtra productos en memoria de forma instantánea (0 consultas SQL)."""
        busqueda = (self.input_buscar.value or "").strip()
        if len(busqueda) < 2 and not self.categoria_seleccionada:
            self.producto_pos_actual = None
            self._cargar_empaques_producto_pos(None, actualizar_pagina=False)
            self.lista_resultados.controls.clear()
            self.lista_resultados.visible = False
            self.page.update()
            return
        self.ejecutar_busqueda_dinamica(busqueda)

    def ejecutar_busqueda_dinamica(self, busqueda: str):
        resultados = DataManager.buscar_productos(
            busqueda=busqueda,
            categoria=self.categoria_seleccionada,
            limite=30
        )

        # Si hay coincidencia exacta o única, pre-cargar sus empaques y su chip de Grupo Surtido desde memoria
        prod_exacto = DataManager.obtener_producto_para_agregar(busqueda) if busqueda else None
        if prod_exacto and (len(resultados) == 1 or prod_exacto["_nombre_lower"] == busqueda.lower()):
            self.producto_pos_actual = prod_exacto
            self._cargar_empaques_producto_pos(prod_exacto, conservar_seleccion=True, actualizar_pagina=False)
        else:
            self._actualizar_chip_surtido_pos(self.producto_pos_actual)

        self.lista_resultados.controls.clear()
        if resultados:
            self.lista_resultados.visible = True
            for prod in resultados:
                p_id = prod["id_producto"]
                nom_limpio = prod["nombre"]
                p_pres = prod["presentacion"]
                p_stock = prod["stock"]
                p_pen = prod["precio_uni_pen"]
                grupo_p = (prod.get("grupo_surtido") or "").strip().upper()
                unids_c = max(1, int(prod.get("unidades_por_caja", 1) or 1))
                cant_emp_extra = len(prod.get("empaques", []))
                info_emp = f" | +{cant_emp_extra} empaque(s)" if cant_emp_extra > 0 else ""
                color_chip = ft.colors.GREEN_700 if p_stock > 10 else (ft.colors.ORANGE_800 if p_stock > 0 else ft.colors.RED_700)

                controles_sub = [
                    ft.Text(f"ID: {p_id} | Unid: S/ {p_pen:.2f}{info_emp}", size=11, color="#64748B")
                ]
                if grupo_p:
                    txt_chip_busq = f"Surtido: {grupo_p} (x{unids_c})" if unids_c > 1 else f"Surtido: {grupo_p}"
                    controles_sub.append(
                        ft.Container(
                            padding=ft.padding.symmetric(horizontal=6, vertical=1),
                            bgcolor="#DCFCE7",
                            border=ft.border.all(1, "#10B981"),
                            border_radius=5,
                            content=ft.Text(
                                txt_chip_busq,
                                size=10,
                                weight=ft.FontWeight.BOLD,
                                color="#065F46"
                            )
                        )
                    )

                self.lista_resultados.controls.append(
                    ft.ListTile(
                        leading=ft.Icon(ft.icons.LOCAL_BAR, size=20, color=color_chip),
                        title=ft.Text(f"{nom_limpio} ({p_pres})", weight=ft.FontWeight.W_500, size=13),
                        subtitle=ft.Row(controles_sub, spacing=6, wrap=True),
                        trailing=ft.Container(
                            content=ft.Text(f"Stock: {p_stock}", size=11, weight=ft.FontWeight.BOLD, color=ft.colors.WHITE),
                            bgcolor=color_chip,
                            padding=ft.padding.symmetric(horizontal=8, vertical=4),
                            border_radius=12
                        ),
                        on_click=lambda e, p=prod: self.seleccionar_autocompletado(p)
                    )
                )
        else:
            self.lista_resultados.visible = False
        self.page.update()

    # --- LÓGICA DE CARRITO Y SUBTOTALES EDITABLES ---
    def _leer_monto_celda(self, celda) -> float:
        try:
            val = celda.content.value
            return max(0.0, float(val.replace(",", ".").strip())) if val and val.strip() else 0.0
        except (ValueError, AttributeError):
            return 0.0

    def _leer_float_input(self, ctrl) -> float:
        try:
            txt = (ctrl.value or "").replace(",", ".").strip()
            return max(0.0, float(txt)) if txt else 0.0
        except (ValueError, AttributeError):
            return 0.0

    def crear_input_subtotal_fila(self, subtotal_inicial: float, moneda_sub: str = "PEN"):
        inp_sub = ft.TextField(
            value=f"{subtotal_inicial:.2f}",
            width=82,
            height=32,
            text_size=12,
            dense=True,
            keyboard_type=ft.KeyboardType.NUMBER,
            text_align=ft.TextAlign.RIGHT,
            content_padding=ft.padding.symmetric(horizontal=6, vertical=4),
            border_color="#CBD5E1",
            focused_border_color="#2563EB",
            bgcolor=ft.colors.WHITE,
            on_change=self.cambiar_subtotal_carrito,
            on_blur=self.formatear_subtotal_carrito
        )
        inp_sub.moneda_sub = moneda_sub
        return inp_sub

    def cambiar_subtotal_carrito(self, e):
        fila = e.control.data
        if not fila:
            return
        try:
            txt_val = e.control.value.replace(",", ".").strip() if e.control.value else "0"
            nuevo_sub = max(0.0, float(txt_val)) if txt_val else 0.0
        except ValueError:
            return

        try:
            if hasattr(fila, "data") and isinstance(fila.data, dict):
                fila.data["subtotal_editado_manual"] = True
            cant_actual = int(fila.cells[4].content.value)
            if cant_actual > 0 and nuevo_sub > 0:
                fila.cells[5].content.value = f"{nuevo_sub / cant_actual:.2f}"
            self.actualizar_totales()
        except Exception as ex:
            print(f"Error recalculando subtotal editable: {ex}")

    def formatear_subtotal_carrito(self, e):
        try:
            txt_val = e.control.value.replace(",", ".").strip() if e.control.value else "0"
            val = max(0.0, float(txt_val)) if txt_val else 0.0
            e.control.value = f"{val:.2f}"
        except ValueError:
            e.control.value = "0.00"
        self.actualizar_totales()

    def restar_cant(self, e):
        val = int(self.input_cantidad.value) if self.input_cantidad.value and self.input_cantidad.value.isdigit() else 1
        if val > 1:
            self.input_cantidad.value = str(val - 1)
            self.page.update()

    def sumar_cant(self, e):
        val = int(self.input_cantidad.value) if self.input_cantidad.value and self.input_cantidad.value.isdigit() else 1
        self.input_cantidad.value = str(val + 1)
        self.page.update()

    def actualizar_totales(self, actualizar_pagina: bool = True):
        t_pen = sum(self._leer_monto_celda(row.cells[6]) for row in self.tabla_carrito.rows)
        t_usd = sum(self._leer_monto_celda(row.cells[7]) for row in self.tabla_carrito.rows)
        if hasattr(self, "lbl_subtotal_pen_resumen"):
            self.lbl_subtotal_pen_resumen.value = f"S/ {t_pen:.2f}"
        self.lbl_total_pen.value = f"S/ {t_pen:.2f}"
        self.lbl_total_usd.value = f"$ {t_usd:.2f}"
        try:
            self._actualizar_badges_stock_carrito()
        except Exception as ex_badge:
            logger.warning("No se pudo actualizar indicadores de stock: %s", ex_badge)
        if actualizar_pagina:
            self.page.update()

    def eliminar_fila(self, fila_a_borrar):
        if fila_a_borrar in self.tabla_carrito.rows:
            self.tabla_carrito.rows.remove(fila_a_borrar)
            self.recalcular_surtidos(actualizar_pagina=True)

    def _obtener_unidades_fila(self, fila) -> int:
        if hasattr(fila, "data") and isinstance(fila.data, dict):
            return max(1, int(fila.data.get("unidades_contenidas", 1)))
        return 1

    def cambiar_cant_carrito(self, fila, delta):
        try:
            id_f = int(fila.cells[0].content.content.value)
            cant_actual = int(fila.cells[4].content.value)
            p_u = float(fila.cells[5].content.value)
            es_pen = self._leer_monto_celda(fila.cells[6]) > 0 or self._leer_monto_celda(fila.cells[7]) == 0
            nueva_cant = cant_actual + delta

            if nueva_cant <= 0:
                if fila in self.tabla_carrito.rows:
                    self.tabla_carrito.rows.remove(fila)
                    self.recalcular_surtidos(actualizar_pagina=True)
                return

            factor_f = self._obtener_unidades_fila(fila)

            if delta > 0 and not self.modo_proforma_activo:
                prod_mem = DataManager.obtener_producto_por_id(id_f)
                if prod_mem:
                    st_bd = prod_mem["stock"]
                    tot_en_carrito = sum(
                        self._obtener_unidades_fila(r) * int(r.cells[4].content.value)
                        for r in self.tabla_carrito.rows
                        if int(r.cells[0].content.content.value) == id_f
                    )
                    if (tot_en_carrito + factor_f) > st_bd:
                        self.page.open(ft.SnackBar(ft.Text(f"⚠️ Stock insuficiente. Solo quedan {st_bd} unidades en inventario."), bgcolor=ft.colors.RED))
                        return

            fila.cells[4].content.value = str(nueva_cant)
            fila.cells[6].content.value = f"{p_u * nueva_cant:.2f}" if es_pen else "0.00"
            fila.cells[7].content.value = f"{p_u * nueva_cant:.2f}" if not es_pen else "0.00"
            self.recalcular_surtidos(actualizar_pagina=True)
        except Exception as ex:
            print(f"Error modificando cantidad: {ex}")

    def _resolver_empaque_seleccionado(self, prod: dict, clave_empaque: str) -> dict:
        """
        Resuelve en memoria el nombre del empaque, sus unidades_contenidas y sus precios (PEN/USD).
        """
        if self.producto_pos_actual and self.producto_pos_actual["id_producto"] == prod["id_producto"]:
            info = self.mapa_empaques_pos_actual.get(clave_empaque)
            if info:
                return info

        for pe in prod.get("empaques", []):
            nom_pe = pe["nombre_empaque"]
            unids_pe = max(1, int(pe["unidades_contenidas"]))
            clave_opt = nom_pe if nom_pe not in ("Unidad", "Empaque") else f"{nom_pe} (x{unids_pe})"
            if clave_empaque in (nom_pe, clave_opt):
                return {
                    "nombre": nom_pe,
                    "unidades_contenidas": unids_pe,
                    "precio_pen": float(pe["precio_venta_soles"]),
                    "precio_usd": float(pe["precio_venta_dolares"])
                }

        if clave_empaque == "Empaque":
            unids_c = max(1, int(prod.get("unidades_por_caja", 1) or 1))
            p_caja_s = float(prod.get("precio_caja_s", prod["precio_caja_pen"]) or 0.0)
            p_caja_d = float(prod.get("precio_caja_d", prod["precio_caja_usd"]) or 0.0)
            return {
                "nombre": "Empaque",
                "unidades_contenidas": unids_c if (unids_c > 1 and (p_caja_s > 0 or p_caja_d > 0)) else 1,
                "precio_pen": p_caja_s,
                "precio_usd": p_caja_d
            }

        return {
            "nombre": "Unidad",
            "unidades_contenidas": 1,
            "precio_pen": prod["precio_uni_pen"],
            "precio_usd": prod["precio_uni_usd"]
        }

    def agregar_producto(self, e=None):
        busqueda = (self.input_buscar.value or "").strip()
        if not busqueda and not self.producto_pos_actual:
            return

        cant_ingresada = int(self.input_cantidad.value) if self.input_cantidad.value and self.input_cantidad.value.isdigit() else 1
        if cant_ingresada <= 0:
            cant_ingresada = 1

        try:
            if self.producto_pos_actual and (not busqueda or self.producto_pos_actual["_nombre_lower"] == busqueda.lower()):
                prod = DataManager.obtener_producto_por_id(self.producto_pos_actual["id_producto"], self.producto_pos_actual)
            else:
                prod = DataManager.obtener_producto_para_agregar(busqueda)

            if not prod:
                self.page.open(ft.SnackBar(ft.Text(f"❌ Código o producto '{busqueda}' no encontrado.", color=ft.colors.WHITE), bgcolor=ft.colors.RED_700, duration=2000))
                return

            id_prod = prod["id_producto"]
            nombre = prod["nombre"]
            pres = prod["presentacion"]
            p_uni_pen = float(prod["precio_uni_pen"] or 0.0)
            p_uni_usd = float(prod["precio_uni_usd"] or 0.0)
            unidades_por_caja = max(1, int(prod.get("unidades_por_caja", 1) or 1))
            p_caja_s = float(prod.get("precio_caja_s", prod["precio_caja_pen"]) or 0.0)
            p_caja_d = float(prod.get("precio_caja_d", prod["precio_caja_usd"]) or 0.0)
            grupo_sur = str(prod.get("grupo_surtido") or "").strip().upper()
            stock_prod = prod["stock"]

            moneda = self.dropdown_moneda.value or "PEN"
            clave_empaque = self.dropdown_empaque.value or "Unidad"
            info_emp = self._resolver_empaque_seleccionado(prod, clave_empaque)

            empaque_nombre = info_emp["nombre"]
            unidades_empaque = max(1, int(info_emp["unidades_contenidas"]))
            precio_emp_pen = info_emp["precio_pen"]
            precio_emp_usd = info_emp["precio_usd"]

            # LÓGICA COMBO SURTIDO (solo cuando el switch "Armar Mix" está activo, pertenece a un grupo_surtido y el empaque contiene > 1 unidad)
            if bool(self.switch_armar_mix.value) and grupo_sur and unidades_empaque > 1:
                unidades_requeridas = unidades_empaque * cant_ingresada
                p_emp_eval, conv_tc_surt, p_base_usd_surt = self._evaluar_precio_con_tc(precio_emp_pen, precio_emp_usd, moneda)
                p_total_combo = round(p_emp_eval * cant_ingresada, 2)
                p_u_combo = round(p_total_combo / unidades_requeridas, 2) if unidades_requeridas > 0 else 0.00

                self.surtidor_estado["requeridas"] = unidades_requeridas
                self.surtidor_estado["seleccionadas"] = 0
                self.surtidor_estado["cant_combos"] = cant_ingresada
                self.surtidor_estado["total_combo_pen"] = p_total_combo if moneda == "PEN" else 0.00
                self.surtidor_estado["total_combo_usd"] = p_total_combo if moneda == "USD" else 0.00
                self.surtidor_estado["precio_emp_base_usd"] = p_base_usd_surt if conv_tc_surt else 0.00
                self.surtidor_estado["precio_u_pen"] = p_u_combo if moneda == "PEN" else 0.00
                self.surtidor_estado["precio_u_usd"] = p_u_combo if moneda == "USD" else 0.00
                self.surtidor_estado["empaque_base"] = empaque_nombre
                self.surtidor_estado["unidades_empaque"] = unidades_empaque
                self.surtidor_estado["convertido_por_tc"] = conv_tc_surt
                self.surtidor_estado["precio_base_u_usd"] = (p_base_usd_surt / unidades_empaque) if unidades_empaque > 0 else 0.00

                hermanos = DataManager.obtener_hermanos_surtido(grupo_sur)
                self.surtidor_items.clear()
                self.lista_surtidor_ui.controls.clear()

                for h in hermanos:
                    item_dict = {
                        "id": h["id_producto"],
                        "nombre": h["nombre"],
                        "pres": h["presentacion"],
                        "stock": h["stock"],
                        "cant": 0,
                        "text_cant": ft.Text("0", size=16, weight=ft.FontWeight.BOLD)
                    }
                    self.surtidor_items.append(item_dict)
                    btn_menos = ft.IconButton(ft.icons.REMOVE_CIRCLE, icon_size=18, width=28, height=28, style=ft.ButtonStyle(padding=0), icon_color=ft.colors.RED, on_click=lambda ev, i=item_dict: self.cambiar_cant_surtidor(i, -1))
                    btn_mas = ft.IconButton(ft.icons.ADD_CIRCLE, icon_size=18, width=28, height=28, style=ft.ButtonStyle(padding=0), icon_color=ft.colors.GREEN, on_click=lambda ev, i=item_dict: self.cambiar_cant_surtidor(i, 1))
                    btn_llenar = ft.IconButton(ft.icons.DOUBLE_ARROW, icon_size=18, width=28, height=28, style=ft.ButtonStyle(padding=0), icon_color=ft.colors.BLUE, tooltip="Llenar todo con este", on_click=lambda ev, i=item_dict: self.llenar_cant_surtidor(i))
                    fila_ui = ft.Row([
                        ft.Container(content=ft.Text(f"{h['nombre']} ({h['presentacion']})\nStock: {h['stock']}", size=12), width=200),
                        ft.Row([btn_menos, item_dict["text_cant"], btn_mas, btn_llenar], spacing=0)
                    ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN)

                    self.lista_surtidor_ui.controls.append(fila_ui)

                self.actualizar_contador_surtidor(actualizar_pagina=False)
                self.input_buscar.value = ""
                self.producto_pos_actual = None
                self._cargar_empaques_producto_pos(None, actualizar_pagina=False)
                self.input_cantidad.value = "1"
                self.lista_resultados.visible = False
                self.page.open(self.dialogo_surtidor)
                return

            if self.switch_precio_caja.value and empaque_nombre == "Unidad" and unidades_por_caja > 1 and (p_caja_s > 0 or p_caja_d > 0):
                base_pen = round(p_caja_s / unidades_por_caja, 2) if p_caja_s > 0 else 0.00
                base_usd = round(p_caja_d / unidades_por_caja, 2) if p_caja_d > 0 else 0.00
            else:
                base_pen = precio_emp_pen
                base_usd = precio_emp_usd

            # Regla 1: Evaluación de los 3 casos multimoneda (USD / PEN nativo / PEN convertido por TC)
            precio_final, convertido_por_tc, precio_base_usd = self._evaluar_precio_con_tc(base_pen, base_usd, moneda)
            tc_actual = self._obtener_tc_actual()

            # Validación de stock en memoria multiplicando por unidades_contenidas
            unidades_solicitadas = unidades_empaque * cant_ingresada
            unidades_en_carrito = sum(
                self._obtener_unidades_fila(r) * int(r.cells[4].content.value)
                for r in self.tabla_carrito.rows
                if int(r.cells[0].content.content.value) == id_prod
            )

            if not self.modo_proforma_activo and (unidades_en_carrito + unidades_solicitadas) > stock_prod:
                self.page.open(ft.SnackBar(
                    ft.Text(f"⚠️ Stock insuficiente para '{nombre}'. Disponible: {stock_prod}, en carrito: {unidades_en_carrito}, solicitado: {unidades_solicitadas}"),
                    bgcolor=ft.colors.RED,
                    duration=4000
                ))
                return

            etiqueta_tipo = f"{empaque_nombre} (x{unidades_empaque})" if unidades_empaque > 1 else empaque_nombre

            # Si ya existe en carrito con mismo empaque y moneda (sin edición manual), se suma
            fila_existente = None
            for r in self.tabla_carrito.rows:
                try:
                    meta_r = r.data if (hasattr(r, "data") and isinstance(r.data, dict)) else {}
                    if (
                        int(r.cells[0].content.content.value) == id_prod
                        and r.cells[3].content.value == etiqueta_tipo
                        and meta_r.get("moneda_origen", moneda) == moneda
                        and not meta_r.get("subtotal_editado_manual", False)
                        and not meta_r.get("precio_cotizado_fijo", False)
                    ):
                        p_actual = float(r.cells[5].content.value)
                        if empaque_nombre == "Unidad" or abs(p_actual - precio_final) < 0.001:
                            fila_existente = r
                            break
                except Exception:
                    pass

            if fila_existente:
                cant_total = int(fila_existente.cells[4].content.value) + cant_ingresada
                fila_existente.cells[4].content.value = str(cant_total)
                sub_pen = round(precio_final * cant_total, 2) if moneda == "PEN" else 0.00
                sub_usd = round(precio_final * cant_total, 2) if moneda == "USD" else 0.00
                fila_existente.cells[6].content.value = f"{sub_pen:.2f}"
                fila_existente.cells[7].content.value = f"{sub_usd:.2f}"
                self.input_buscar.value = ""
                self.producto_pos_actual = None
                self._cargar_empaques_producto_pos(None, actualizar_pagina=False)
                self.input_cantidad.value = "1"
                self.lista_resultados.visible = False
                self.recalcular_surtidos(actualizar_pagina=True)
                return

            sub_pen = round(precio_final * cant_ingresada, 2) if moneda == "PEN" else 0.00
            sub_usd = round(precio_final * cant_ingresada, 2) if moneda == "USD" else 0.00

            id_formateado = str(id_prod).zfill(3)
            inp_sub_pen = self.crear_input_subtotal_fila(sub_pen, "PEN")
            inp_sub_usd = self.crear_input_subtotal_fila(sub_usd, "USD")

            # Indicador visual sutil para Caso 3 (Convertido por TC)
            lbl_badge_tc = None
            tc_aplicado_item = round(tc_actual, 3) if convertido_por_tc else None
            if convertido_por_tc:
                lbl_badge_tc = ft.Text(
                    f"TC: {tc_actual:.3f} (${precio_base_usd:.2f})",
                    size=10,
                    color="#1D4ED8",
                    weight=ft.FontWeight.BOLD
                )
                contenido_desc = ft.Column([
                    ft.Text(str(nombre), size=12, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.Container(
                        padding=ft.padding.symmetric(horizontal=5, vertical=1),
                        bgcolor="#DBEAFE",
                        border_radius=4,
                        content=lbl_badge_tc
                    )
                ], spacing=2, tight=True)
                ctrl_p_unit = ft.Text(
                    f"{precio_final:.2f}",
                    color="#1D4ED8",
                    weight=ft.FontWeight.W_600,
                    tooltip=f"Convertido de ${precio_base_usd:.2f} × TC ({tc_actual:.3f})"
                )
            else:
                contenido_desc = ft.Text(str(nombre), size=12, max_lines=3, overflow=ft.TextOverflow.ELLIPSIS)
                ctrl_p_unit = ft.Text(f"{precio_final:.2f}")

            nueva_fila = ft.DataRow(
                data={
                    "id_producto": id_prod,
                    "nombre_producto": nombre,
                    "nombre_empaque": empaque_nombre,
                    "unidades_contenidas": unidades_empaque,
                    "grupo_surtido": grupo_sur,
                    "unidades_por_caja": unidades_por_caja,
                    "precio_unitario_normal_s": p_uni_pen,
                    "precio_unitario_normal_d": p_uni_usd,
                    "precio_caja_s": p_caja_s,
                    "precio_caja_d": p_caja_d,
                    "surtido_aplicado": False,
                    "moneda_origen": moneda,
                    "convertido_por_tc": convertido_por_tc,
                    "tc_aplicado": tc_aplicado_item,
                    "precio_base_usd": precio_base_usd,
                    "subtotal_editado_manual": False,
                    "lbl_badge_tc": lbl_badge_tc
                },
                cells=[
                    ft.DataCell(ft.Container(content=ft.Text(id_formateado), width=30)),
                    ft.DataCell(ft.Container(content=contenido_desc, width=175)),
                    ft.DataCell(ft.Text(str(pres))),
                    ft.DataCell(ft.Text(etiqueta_tipo)),
                    ft.DataCell(ft.Text(str(cant_ingresada))),
                    ft.DataCell(ctrl_p_unit),
                    ft.DataCell(inp_sub_pen),
                    ft.DataCell(inp_sub_usd)
                ]
            )
            inp_sub_pen.data = nueva_fila
            inp_sub_usd.data = nueva_fila

            btn_menos = ft.IconButton(icon=ft.icons.REMOVE_CIRCLE_OUTLINE, icon_size=16, width=26, height=26, style=ft.ButtonStyle(padding=0), icon_color=ft.colors.ORANGE_800, tooltip="Restar 1", data=nueva_fila, on_click=lambda ev: self.cambiar_cant_carrito(ev.control.data, -1))
            btn_mas = ft.IconButton(icon=ft.icons.ADD_CIRCLE_OUTLINE, icon_size=16, width=26, height=26, style=ft.ButtonStyle(padding=0), icon_color=ft.colors.GREEN_800, tooltip="Sumar 1", data=nueva_fila, on_click=lambda ev: self.cambiar_cant_carrito(ev.control.data, 1))
            btn_eliminar = ft.IconButton(icon=ft.icons.DELETE_OUTLINE, icon_size=16, width=26, height=26, style=ft.ButtonStyle(padding=0), icon_color=ft.colors.RED_600, tooltip="Eliminar", data=nueva_fila, on_click=lambda ev: self.eliminar_fila(ev.control.data))
            nueva_fila.cells.append(ft.DataCell(ft.Row([btn_menos, btn_mas, btn_eliminar], spacing=2)))
            self.tabla_carrito.rows.append(nueva_fila)

            self.input_buscar.value = ""
            self.producto_pos_actual = None
            self._cargar_empaques_producto_pos(None, actualizar_pagina=False)
            self.input_cantidad.value = "1"
            self.lista_resultados.visible = False
            self.recalcular_surtidos(actualizar_pagina=True)
        except Exception as ex:
            print(f"Error al agregar al carrito: {ex}")
            self.page.open(ft.SnackBar(ft.Text("Error al agregar el producto.", color=ft.colors.WHITE), bgcolor=ft.colors.RED))

    # --- LÓGICA DE DIÁLOGO DE SURTIDOR ---
    def actualizar_contador_surtidor(self, actualizar_pagina: bool = True):
        total = sum(item["cant"] for item in self.surtidor_items)
        self.surtidor_estado["seleccionadas"] = total
        self.lbl_contador_surtidor.value = f"Seleccionadas: {total} / {self.surtidor_estado['requeridas']}"
        self.lbl_contador_surtidor.color = ft.colors.GREEN if total == self.surtidor_estado["requeridas"] else ft.colors.RED
        self.btn_confirmar_surtidor.disabled = (total != self.surtidor_estado["requeridas"])
        if actualizar_pagina:
            self.page.update()

    def cambiar_cant_surtidor(self, item, delta):
        nueva_cant = item["cant"] + delta
        if nueva_cant >= 0 and (self.modo_proforma_activo or nueva_cant <= item["stock"]):
            if delta > 0 and self.surtidor_estado["seleccionadas"] >= self.surtidor_estado["requeridas"]:
                return
            item["cant"] = nueva_cant
            item["text_cant"].value = str(nueva_cant)
            self.actualizar_contador_surtidor()

    def llenar_cant_surtidor(self, item):
        faltante = self.surtidor_estado["requeridas"] - self.surtidor_estado["seleccionadas"]
        if faltante > 0:
            posible = faltante if self.modo_proforma_activo else min(faltante, item["stock"] - item["cant"])
            if posible > 0:
                item["cant"] += posible
                item["text_cant"].value = str(item["cant"])
                self.actualizar_contador_surtidor()

    def _al_cerrar_dialogo_surtidor(self, e=None):
        if self.switch_armar_mix.value:
            self.switch_armar_mix.value = False
            if self.page:
                self.page.update()

    def cancelar_surtidor(self, e=None):
        self.switch_armar_mix.value = False
        self.page.close(self.dialogo_surtidor)
        self.page.update()

    def confirmar_surtidor(self, e):
        conv_tc_surt = bool(self.surtidor_estado.get("convertido_por_tc", False))
        p_base_u_usd = float(self.surtidor_estado.get("precio_base_u_usd", 0.0))
        tc_actual = self._obtener_tc_actual()

        items_activos = [it for it in self.surtidor_items if it["cant"] > 0]
        if not items_activos:
            self.switch_armar_mix.value = False
            self.page.close(self.dialogo_surtidor)
            self.page.update()
            return

        pu_pen_base = float(self.surtidor_estado.get("precio_u_pen", 0.0))
        pu_usd_base = float(self.surtidor_estado.get("precio_u_usd", 0.0))
        req_total = int(self.surtidor_estado.get("requeridas", 0) or sum(it["cant"] for it in items_activos))
        total_obj_pen = float(self.surtidor_estado.get("total_combo_pen", round(pu_pen_base * req_total, 2)))
        total_obj_usd = float(self.surtidor_estado.get("total_combo_usd", round(pu_usd_base * req_total, 2)))
        cant_combos = max(1, int(self.surtidor_estado.get("cant_combos", 1) or 1))
        p_emp_base_usd = float(self.surtidor_estado.get("precio_emp_base_usd", 0.0))

        # Si se eligió 1 solo producto en el surtidor, agregar fila normal con su empaque real (NO como Mix ...)
        if len(items_activos) == 1:
            unico = items_activos[0]
            id_unico = int(unico["id"])
            prod_mem_u = DataManager.obtener_producto_por_id(id_unico)
            grupo_u = str(prod_mem_u.get("grupo_surtido") or "").strip().upper() if prod_mem_u else ""
            unids_caja_u = max(1, int(prod_mem_u.get("unidades_por_caja", 1) or 1)) if prod_mem_u else 1
            empaque_base = str(self.surtidor_estado.get("empaque_base") or "Empaque")
            unidades_empaque = max(1, int(self.surtidor_estado.get("unidades_empaque", 1) or 1))
            etiqueta_tipo = f"{empaque_base} (x{unidades_empaque})" if unidades_empaque > 1 else empaque_base

            es_usd_u = (total_obj_usd > 0 and total_obj_pen == 0) or (pu_usd_base > 0 and pu_pen_base == 0)
            moneda_u = "USD" if es_usd_u else "PEN"
            total_combo = total_obj_usd if es_usd_u else total_obj_pen
            precio_unitario = round(total_combo / cant_combos, 2)
            sub_pen_u = round(total_obj_pen, 2) if moneda_u == "PEN" else 0.00
            sub_usd_u = round(total_obj_usd, 2) if moneda_u == "USD" else 0.00

            id_formateado_u = str(id_unico).zfill(3)
            inp_sub_pen_u = self.crear_input_subtotal_fila(sub_pen_u, "PEN")
            inp_sub_usd_u = self.crear_input_subtotal_fila(sub_usd_u, "USD")

            lbl_badge_tc_u = None
            tc_aplicado_u = round(tc_actual, 3) if conv_tc_surt else None
            if conv_tc_surt:
                lbl_badge_tc_u = ft.Text(
                    f"TC: {tc_actual:.3f} (${p_emp_base_usd:.2f})",
                    size=10,
                    color="#1D4ED8",
                    weight=ft.FontWeight.BOLD
                )
                contenido_desc_u = ft.Column([
                    ft.Text(str(unico["nombre"]), size=12, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.Container(
                        padding=ft.padding.symmetric(horizontal=5, vertical=1),
                        bgcolor="#DBEAFE",
                        border_radius=4,
                        content=lbl_badge_tc_u
                    )
                ], spacing=2, tight=True)
                ctrl_pu_u = ft.Text(
                    f"{precio_unitario:.2f}",
                    color="#1D4ED8",
                    weight=ft.FontWeight.W_600,
                    tooltip=f"Convertido de ${p_emp_base_usd:.2f} × TC ({tc_actual:.3f})"
                )
            else:
                contenido_desc_u = ft.Text(str(unico["nombre"]), size=12, max_lines=3, overflow=ft.TextOverflow.ELLIPSIS)
                ctrl_pu_u = ft.Text(f"{precio_unitario:.2f}")

            nueva_fila_u = ft.DataRow(
                data={
                    "id_producto": id_unico,
                    "nombre_producto": unico["nombre"],
                    "nombre_empaque": empaque_base,
                    "unidades_contenidas": unidades_empaque,
                    "grupo_surtido": grupo_u,
                    "unidades_por_caja": unids_caja_u,
                    "precio_unitario_normal_s": float(prod_mem_u["precio_uni_pen"]) if prod_mem_u else precio_unitario,
                    "precio_unitario_normal_d": float(prod_mem_u["precio_uni_usd"]) if prod_mem_u else precio_unitario,
                    "precio_caja_s": float(prod_mem_u.get("precio_caja_s", prod_mem_u.get("precio_caja_pen", 0.0))) if prod_mem_u else 0.0,
                    "precio_caja_d": float(prod_mem_u.get("precio_caja_d", prod_mem_u.get("precio_caja_usd", 0.0))) if prod_mem_u else 0.0,
                    "surtido_aplicado": False,
                    "moneda_origen": moneda_u,
                    "convertido_por_tc": conv_tc_surt,
                    "tc_aplicado": tc_aplicado_u,
                    "precio_base_usd": p_emp_base_usd,
                    "subtotal_editado_manual": False,
                    "lbl_badge_tc": lbl_badge_tc_u
                },
                cells=[
                    ft.DataCell(ft.Container(content=ft.Text(id_formateado_u), width=30)),
                    ft.DataCell(ft.Container(content=contenido_desc_u, width=175)),
                    ft.DataCell(ft.Text(str(unico["pres"]))),
                    ft.DataCell(ft.Text(etiqueta_tipo)),
                    ft.DataCell(ft.Text(str(cant_combos))),
                    ft.DataCell(ctrl_pu_u),
                    ft.DataCell(inp_sub_pen_u),
                    ft.DataCell(inp_sub_usd_u)
                ]
            )
            inp_sub_pen_u.data = nueva_fila_u
            inp_sub_usd_u.data = nueva_fila_u

            btn_menos_u = ft.IconButton(icon=ft.icons.REMOVE_CIRCLE_OUTLINE, icon_size=16, width=26, height=26, style=ft.ButtonStyle(padding=0), icon_color=ft.colors.ORANGE_800, tooltip="Restar 1", data=nueva_fila_u, on_click=lambda ev: self.cambiar_cant_carrito(ev.control.data, -1))
            btn_mas_u = ft.IconButton(icon=ft.icons.ADD_CIRCLE_OUTLINE, icon_size=16, width=26, height=26, style=ft.ButtonStyle(padding=0), icon_color=ft.colors.GREEN_800, tooltip="Sumar 1", data=nueva_fila_u, on_click=lambda ev: self.cambiar_cant_carrito(ev.control.data, 1))
            btn_eliminar_u = ft.IconButton(icon=ft.icons.DELETE_OUTLINE, icon_size=16, width=26, height=26, style=ft.ButtonStyle(padding=0), icon_color=ft.colors.RED_600, tooltip="Eliminar", data=nueva_fila_u, on_click=lambda ev: self.eliminar_fila(ev.control.data))
            nueva_fila_u.cells.append(ft.DataCell(ft.Row([btn_menos_u, btn_mas_u, btn_eliminar_u], spacing=2)))
            self.tabla_carrito.rows.append(nueva_fila_u)

            self.switch_armar_mix.value = False
            self.recalcular_surtidos(actualizar_pagina=False)
            self.page.close(self.dialogo_surtidor)
            self.page.update()
            return

        batch_id = secrets.token_hex(6)

        acum_pen = 0.0
        acum_usd = 0.0
        ultimo_idx = len(items_activos) - 1

        for idx, item in enumerate(items_activos):
            prod_mem = DataManager.obtener_producto_por_id(int(item["id"]))
            grupo_item = str(prod_mem.get("grupo_surtido") or "").strip().upper() if prod_mem else ""
            unids_c_item = max(1, int(prod_mem.get("unidades_por_caja", 1) or 1)) if prod_mem else 1

            if idx < ultimo_idx:
                sub_pen = round(item["cant"] * pu_pen_base, 2) if total_obj_pen > 0 else 0.00
                sub_usd = round(item["cant"] * pu_usd_base, 2) if total_obj_usd > 0 else 0.00
                acum_pen = round(acum_pen + sub_pen, 2)
                acum_usd = round(acum_usd + sub_usd, 2)
            else:
                # El último ítem absorbe cualquier diferencia de redondeo (±0.01–0.04)
                sub_pen = max(0.0, round(total_obj_pen - acum_pen, 2)) if total_obj_pen > 0 else 0.00
                sub_usd = max(0.0, round(total_obj_usd - acum_usd, 2)) if total_obj_usd > 0 else 0.00

            id_formateado = str(item["id"]).zfill(3)
            emp_mix = f"Mix {self.surtidor_estado['empaque_base'][:3]}"
            es_usd_surt = pu_usd_base > 0 and pu_pen_base == 0
            pu_surt = pu_usd_base if es_usd_surt else pu_pen_base
            inp_sub_pen_surt = self.crear_input_subtotal_fila(sub_pen, "PEN")
            inp_sub_usd_surt = self.crear_input_subtotal_fila(sub_usd, "USD")

            ctrl_pu_surt = ft.Text(
                f"{pu_surt:.2f}",
                color="#059669" if not conv_tc_surt else "#1D4ED8",
                weight=ft.FontWeight.W_700,
                tooltip=f"Convertido de ${p_base_u_usd:.2f} × TC ({tc_actual:.3f})" if conv_tc_surt else f"Precio Combo Surtido {grupo_item}"
            )

            badge_surt = ft.Container(
                padding=ft.padding.symmetric(horizontal=6, vertical=1),
                bgcolor="#DCFCE7",
                border=ft.border.all(1, "#10B981"),
                border_radius=4,
                content=ft.Text(
                    f"SURTIDO • {grupo_item}" if grupo_item else "SURTIDO",
                    size=10,
                    color="#065F46",
                    weight=ft.FontWeight.BOLD
                )
            )
            badges_surt_row = [badge_surt]
            lbl_badge_tc_surt = None
            if conv_tc_surt:
                lbl_badge_tc_surt = ft.Text(
                    f"TC: {tc_actual:.3f} (${p_base_u_usd:.2f})",
                    size=10,
                    color="#1D4ED8",
                    weight=ft.FontWeight.BOLD
                )
                badges_surt_row.append(
                    ft.Container(
                        padding=ft.padding.symmetric(horizontal=5, vertical=1),
                        bgcolor="#DBEAFE",
                        border_radius=4,
                        content=lbl_badge_tc_surt
                    )
                )
            desc_col = ft.Column([
                ft.Text(str(item["nombre"]), size=12, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                ft.Row(badges_surt_row, spacing=4, wrap=True)
            ], spacing=2, tight=True)

            nueva_fila = ft.DataRow(
                data={
                    "id_producto": item["id"],
                    "nombre_producto": item["nombre"],
                    "nombre_empaque": emp_mix,
                    "unidades_contenidas": 1,
                    "grupo_surtido": grupo_item,
                    "unidades_por_caja": unids_c_item,
                    "precio_unitario_normal_s": float(prod_mem["precio_uni_pen"]) if prod_mem else pu_surt,
                    "precio_unitario_normal_d": float(prod_mem["precio_uni_usd"]) if prod_mem else pu_surt,
                    "precio_caja_s": float(prod_mem.get("precio_caja_s", 0.0)) if prod_mem else 0.0,
                    "precio_caja_d": float(prod_mem.get("precio_caja_d", 0.0)) if prod_mem else 0.0,
                    "surtido_aplicado": True,
                    "moneda_origen": "USD" if es_usd_surt else "PEN",
                    "convertido_por_tc": conv_tc_surt,
                    "tc_aplicado": round(tc_actual, 3) if conv_tc_surt else None,
                    "precio_base_usd": p_base_u_usd,
                    "subtotal_editado_manual": False,
                    "lbl_badge_tc": lbl_badge_tc_surt,
                    "combo_batch_id": batch_id,
                    "combo_unidades_req": req_total,
                    "combo_cant_combos": cant_combos,
                    "combo_precio_emp_usd": p_emp_base_usd
                },
                cells=[
                    ft.DataCell(ft.Container(content=ft.Text(id_formateado), width=30)),
                    ft.DataCell(ft.Container(content=desc_col, width=175)),
                    ft.DataCell(ft.Text(str(item["pres"]))),
                    ft.DataCell(ft.Text(emp_mix)),
                    ft.DataCell(ft.Text(str(item["cant"]))),
                    ft.DataCell(ctrl_pu_surt),
                    ft.DataCell(inp_sub_pen_surt),
                    ft.DataCell(inp_sub_usd_surt)
                ]
            )
            inp_sub_pen_surt.data = nueva_fila
            inp_sub_usd_surt.data = nueva_fila

            btn_eliminar = ft.IconButton(
                icon=ft.icons.DELETE_OUTLINE, icon_size=18, icon_color=ft.colors.RED_600,
                tooltip="Eliminar", data=nueva_fila,
                on_click=lambda ev: self.eliminar_fila(ev.control.data)
            )
            nueva_fila.cells.append(ft.DataCell(btn_eliminar))
            self.tabla_carrito.rows.append(nueva_fila)

        self.switch_armar_mix.value = False
        self.actualizar_totales(actualizar_pagina=False)
        self.page.close(self.dialogo_surtidor)
        self.page.update()

    # --- LÓGICA DE COBRO Y MÉTODOS DE PAGO ---
    def cambiar_moneda_cobro(self, e):
        self.page.update()

    def cambiar_fecha_pago_credito(self, e=None):
        val = self.dp_fecha_pago.value
        if val:
            f_sel = val.date() if isinstance(val, datetime.datetime) else val
            self.fecha_vencimiento_credito_date = f_sel
            self.input_fecha_vencimiento.value = f_sel.strftime("%d/%m/%Y")
        else:
            self.fecha_vencimiento_credito_date = None
            self.input_fecha_vencimiento.value = ""
        self.page.update()

    def limpiar_fecha_pago_credito(self, e=None):
        self.fecha_vencimiento_credito_date = None
        self.dp_fecha_pago.value = None
        self.input_fecha_vencimiento.value = ""
        self.page.update()

    def seleccionar_condicion(self, cond):
        self.condicion_cobro_estado = cond
        if hasattr(self, "fila_opciones_credito"):
            self.fila_opciones_credito.visible = (cond == "Crédito")
        self.actualizar_estilo_condicion()
        self.calcular_vuelto()

    def actualizar_estilo_condicion(self):
        if self.condicion_cobro_estado == "Contado":
            self.card_cond_contado.border = ft.border.all(2, "#10B981")
            self.card_cond_contado.bgcolor = "#ECFDF5"
            self.card_cond_contado.content.controls[0].color = "#059669"
            self.card_cond_contado.content.controls[1].color = "#065F46"

            self.card_cond_credito.border = ft.border.all(1, "#E2E8F0")
            self.card_cond_credito.bgcolor = ft.colors.WHITE
            self.card_cond_credito.content.controls[0].color = "#64748B"
            self.card_cond_credito.content.controls[1].color = "#64748B"
        else:
            self.card_cond_credito.border = ft.border.all(2, "#2563EB")
            self.card_cond_credito.bgcolor = "#EFF6FF"
            self.card_cond_credito.content.controls[0].color = "#2563EB"
            self.card_cond_credito.content.controls[1].color = "#1E40AF"

            self.card_cond_contado.border = ft.border.all(1, "#E2E8F0")
            self.card_cond_contado.bgcolor = ft.colors.WHITE
            self.card_cond_contado.content.controls[0].color = "#64748B"
            self.card_cond_contado.content.controls[1].color = "#64748B"

    def limpiar_metodo(self, inp):
        inp.value = ""
        self.calcular_vuelto()

    def autollenar_metodo(self, inp, es_dolares=False):
        try:
            t_pen = sum(self._leer_monto_celda(row.cells[6]) for row in self.tabla_carrito.rows)
            t_usd = sum(self._leer_monto_celda(row.cells[7]) for row in self.tabla_carrito.rows)
            if es_dolares:
                inp.value = f"{t_usd:.2f}" if t_usd > 0 else ""
            else:
                otros = 0.0
                for otro_inp in [self.input_pago_efectivo, self.input_pago_yape, self.input_pago_transferencia, self.input_pago_tarjeta]:
                    if otro_inp != inp and otro_inp.value and otro_inp.value.strip():
                        try:
                            otros += float(otro_inp.value)
                        except ValueError:
                            pass
                faltante = max(0.0, t_pen - otros)
                inp.value = f"{faltante:.2f}"
            self.calcular_vuelto()
        except Exception:
            pass

    def crear_tarjeta_metodo(self, titulo, icono, color_primario, color_fondo, input_ctrl, col_spec={"sm": 12, "md": 4}, es_dolares=False):
        btn_x = ft.IconButton(
            icon=ft.icons.CLEAR,
            icon_size=15,
            width=24,
            height=24,
            style=ft.ButtonStyle(padding=0),
            tooltip="Limpiar",
            on_click=lambda _: self.limpiar_metodo(input_ctrl)
        )
        input_ctrl.suffix = btn_x
        input_ctrl.dense = True
        input_ctrl.height = 42
        input_ctrl.text_size = 13
        input_ctrl.border_color = color_primario
        input_ctrl.focused_border_color = color_primario
        input_ctrl.bgcolor = ft.colors.WHITE

        return ft.Container(
            content=ft.Column([
                ft.Row([
                    ft.Row([
                        ft.Icon(icono, size=16, color=color_primario),
                        ft.Text(titulo, size=12, weight=ft.FontWeight.BOLD, color=color_primario),
                    ], spacing=5),
                    ft.TextButton(
                        "Todo",
                        style=ft.ButtonStyle(
                            color=color_primario,
                            padding=ft.padding.symmetric(horizontal=4, vertical=0)
                        ),
                        on_click=lambda _: self.autollenar_metodo(input_ctrl, es_dolares=es_dolares)
                    )
                ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                input_ctrl
            ], spacing=4),
            padding=8,
            border_radius=8,
            bgcolor=color_fondo,
            border=ft.border.all(1.5, color_primario),
            col=col_spec
        )

    def calcular_vuelto(self, e=None, actualizar_pagina: bool = True):
        try:
            t_pen = round(sum(self._leer_monto_celda(row.cells[6]) for row in self.tabla_carrito.rows), 2)
            t_usd = round(sum(self._leer_monto_celda(row.cells[7]) for row in self.tabla_carrito.rows), 2)

            ef = self._leer_float_input(self.input_pago_efectivo)
            yp = self._leer_float_input(self.input_pago_yape)
            tr = self._leer_float_input(self.input_pago_transferencia)
            ta = self._leer_float_input(self.input_pago_tarjeta)
            dl = self._leer_float_input(self.input_pago_dolares)

            gar_monto = self._leer_float_input(self.input_garantia_adelanto)
            gar_mon = self.dropdown_moneda_garantia.value or "PEN"

            condicion = self.condicion_cobro_estado
            es_contado = str(condicion or "").strip().lower() == "contado"
            total_pagado_pen = round(ef + yp + tr + ta, 2)

            if not es_contado:
                tc_act = self._obtener_tc_actual()
                # La garantía es en custodia y NUNCA resta la deuda del cliente
                if t_usd > 0 and t_pen == 0:
                    abono_pen_en_usd = round(total_pagado_pen / tc_act, 2) if (total_pagado_pen > 0 and tc_act > 0) else 0.0
                    total_abono_usd = round(dl + abono_pen_en_usd, 2)
                    if total_abono_usd <= 0:
                        self.lbl_vuelto.value = f"📌 Venta a Crédito Total: $ {t_usd:.2f}"
                    else:
                        saldo_usd = max(0.0, round(t_usd - total_abono_usd, 2))
                        self.lbl_vuelto.value = f"📌 Abono Inicial: $ {total_abono_usd:.2f} | Saldo a Crédito: $ {saldo_usd:.2f}"
                    self.lbl_vuelto.color = "#2563EB"
                elif t_pen > 0 and t_usd == 0:
                    abono_dl_pen = round(dl * tc_act, 2) if dl > 0 else 0.0
                    total_abono_pen = round(total_pagado_pen + abono_dl_pen, 2)
                    if total_abono_pen <= 0:
                        self.lbl_vuelto.value = f"📌 Venta a Crédito Total: S/ {t_pen:.2f}"
                    else:
                        saldo_pen = max(0.0, round(t_pen - total_abono_pen, 2))
                        self.lbl_vuelto.value = f"📌 Abono Inicial: S/ {total_abono_pen:.2f} | Saldo a Crédito: S/ {saldo_pen:.2f}"
                    self.lbl_vuelto.color = "#2563EB"
                else:
                    saldo_pen = max(0.0, round(t_pen - total_pagado_pen, 2))
                    saldo_usd = max(0.0, round(t_usd - dl, 2))
                    self.lbl_vuelto.value = f"📌 Saldo a Crédito: S/ {saldo_pen:.2f} | $ {saldo_usd:.2f}"
                    self.lbl_vuelto.color = "#2563EB"

                if gar_monto > 0:
                    simb_g = "$" if gar_mon == "USD" else "S/"
                    self.lbl_vuelto.value += f"  •  🔒 Garantía en custodia: {simb_g} {gar_monto:.2f}"
            else:
                # Contado: separar estrictamente ventas en USD vs PEN (nunca restar USD contra total PEN = 0)
                if t_usd > 0 and t_pen == 0:
                    diferencia_usd = round(dl - t_usd, 2)
                    if diferencia_usd < -0.001:
                        self.lbl_vuelto.value = f"❌ Faltante: $ {abs(diferencia_usd):.2f}"
                        self.lbl_vuelto.color = ft.colors.RED_700
                    elif abs(diferencia_usd) <= 0.001:
                        self.lbl_vuelto.value = f"✅ Pago Completo Exacto ($ {t_usd:.2f})"
                        self.lbl_vuelto.color = "#059669"
                    else:
                        self.lbl_vuelto.value = f"💵 Vuelto a entregar: $ {diferencia_usd:.2f}"
                        self.lbl_vuelto.color = "#059669"
                elif t_pen > 0 and t_usd == 0:
                    diferencia_pen = round(total_pagado_pen - t_pen, 2)
                    if diferencia_pen < -0.001:
                        self.lbl_vuelto.value = f"❌ Faltante: S/ {abs(diferencia_pen):.2f}"
                        self.lbl_vuelto.color = ft.colors.RED_700
                    elif abs(diferencia_pen) <= 0.001:
                        self.lbl_vuelto.value = "✅ Pago Completo Exacto"
                        self.lbl_vuelto.color = "#059669"
                    else:
                        self.lbl_vuelto.value = f"💵 Vuelto a entregar: S/ {diferencia_pen:.2f}"
                        self.lbl_vuelto.color = "#059669"
                    if dl > 0:
                        self.lbl_vuelto.value += f" (Dólares recibidos: $ {dl:.2f})"
                else:
                    dif_pen = round(total_pagado_pen - t_pen, 2)
                    dif_usd = round(dl - t_usd, 2)
                    if dif_pen < -0.001 or dif_usd < -0.001:
                        faltantes = []
                        if dif_pen < -0.001:
                            faltantes.append(f"S/ {abs(dif_pen):.2f}")
                        if dif_usd < -0.001:
                            faltantes.append(f"$ {abs(dif_usd):.2f}")
                        self.lbl_vuelto.value = f"❌ Faltante: {' y '.join(faltantes)}"
                        self.lbl_vuelto.color = ft.colors.RED_700
                    elif abs(dif_pen) <= 0.001 and abs(dif_usd) <= 0.001:
                        self.lbl_vuelto.value = "✅ Pago Completo Exacto (S/ y $)"
                        self.lbl_vuelto.color = "#059669"
                    else:
                        vueltos = []
                        if dif_pen > 0.001:
                            vueltos.append(f"S/ {dif_pen:.2f}")
                        if dif_usd > 0.001:
                            vueltos.append(f"$ {dif_usd:.2f}")
                        self.lbl_vuelto.value = f"💵 Vuelto a entregar: {' | '.join(vueltos)}"
                        self.lbl_vuelto.color = "#059669"

            if actualizar_pagina:
                self.page.update()
        except ValueError:
            pass

    def procesar_venta(self, e):
        caja_act = self.verificar_estado_caja(actualizar_pagina=False)
        if not caja_act:
            self.page.open(
                ft.SnackBar(
                    ft.Text(
                        "⛔ CAJA CERRADA: Debe aperturar la caja y definir el Tipo de Cambio antes de realizar ventas.",
                        color=ft.colors.WHITE,
                        weight=ft.FontWeight.BOLD
                    ),
                    bgcolor=ft.colors.RED
                )
            )
            self.page.update()
            return
        if not self.tabla_carrito.rows:
            self.page.open(ft.SnackBar(ft.Text("⛔ El carrito está vacío.", color=ft.colors.WHITE, weight=ft.FontWeight.BOLD), bgcolor=ft.colors.RED))
            return
        t_pen = sum(self._leer_monto_celda(row.cells[6]) for row in self.tabla_carrito.rows)
        t_usd = sum(self._leer_monto_celda(row.cells[7]) for row in self.tabla_carrito.rows)

        try:
            with obtener_cursor() as cur_chk:
                faltantes_bd = self._faltantes_stock_bd(cur_chk, bloquear=False)
        except Exception:
            faltantes_bd = self._faltantes_stock_carrito()
        if faltantes_bd:
            self._actualizar_badges_stock_carrito()
            self.page.open(ft.SnackBar(
                ft.Text(
                    "⛔ No se puede cobrar: stock insuficiente en\n" + self._texto_faltantes(faltantes_bd)
                    + "\nAjuste las cantidades o genere una Proforma.",
                    color=ft.colors.WHITE, weight=ft.FontWeight.BOLD
                ),
                bgcolor=ft.colors.RED, duration=7000
            ))
            self.page.update()
            return

        txt_resumen = f"Total a cobrar: S/ {t_pen:.2f}"
        if t_usd > 0:
            txt_resumen += f" | $ {t_usd:.2f}"
        self.lbl_resumen_cobro.value = txt_resumen

        self.condicion_cobro_estado = "Contado"
        self.actualizar_estilo_condicion()

        self.dropdown_moneda_cobro.value = "Dólares" if (t_usd > 0 and t_pen == 0) else "Soles"
        self.dropdown_moneda_garantia.value = "USD" if (t_usd > 0 and t_pen == 0) else "PEN"
        self.input_garantia_adelanto.value = ""
        self.fecha_vencimiento_credito_date = None
        self.dp_fecha_pago.value = None
        self.input_fecha_vencimiento.value = ""
        if hasattr(self, "fila_opciones_credito"):
            self.fila_opciones_credito.visible = False

        self.input_pago_efectivo.value = ""
        self.input_pago_yape.value = ""
        self.input_pago_transferencia.value = ""
        self.input_pago_tarjeta.value = ""
        self.input_pago_dolares.value = ""

        self.calcular_vuelto(actualizar_pagina=False)
        self.page.open(self.dialogo_cobro)

    # --- MODO PROFORMA (SIN LÍMITE DE STOCK) Y CONTROL DE STOCK DEL CARRITO ---
    def _refrescar_estilo_modo_proforma(self):
        activo = self.modo_proforma_activo
        self.btn_modo_proforma.text = (
            "✔ Modo Proforma ACTIVO (Sin límite de stock)" if activo else "Modo Proforma (Sin límite de stock)"
        )
        self.btn_modo_proforma.icon = ft.icons.TOGGLE_ON if activo else ft.icons.TOGGLE_OFF
        self.btn_modo_proforma.style = ft.ButtonStyle(
            bgcolor="#B45309" if activo else "#F8FAFC",
            color=ft.colors.WHITE if activo else "#334155",
            elevation=0,
            side=None if activo else ft.BorderSide(1, theme.INPUT_BORDER),
            shape=ft.RoundedRectangleBorder(radius=8)
        )
        self.btn_modo_proforma.tooltip = (
            "Activo: puedes cotizar productos sin stock. El cobro de ventas sigue bloqueado si falta stock."
            if activo else "Activa para cotizar productos con stock 0 o mayor al disponible"
        )

    def alternar_modo_proforma(self, e=None):
        self.modo_proforma_activo = not self.modo_proforma_activo
        self._refrescar_estilo_modo_proforma()
        self.actualizar_totales(actualizar_pagina=False)
        self.page.open(ft.SnackBar(
            ft.Text(
                "Modo Proforma activo: puedes agregar productos sin stock (solo cotización)."
                if self.modo_proforma_activo else
                "Modo Proforma desactivado: se vuelve a respetar el stock disponible.",
                color=ft.colors.WHITE, weight=ft.FontWeight.BOLD
            ),
            bgcolor="#B45309" if self.modo_proforma_activo else "#334155",
            duration=2500
        ))
        self.page.update()

    def _requeridos_carrito(self) -> dict:
        """Agrupa por id_producto las unidades totales requeridas por TODAS las filas del carrito."""
        req: dict[int, list] = {}
        for row in self.tabla_carrito.rows:
            try:
                id_p = int(row.cells[0].content.content.value)
                cant = int(row.cells[4].content.value)
            except Exception:
                continue
            meta = row.data if (hasattr(row, "data") and isinstance(row.data, dict)) else {}
            prod_mem = DataManager.obtener_producto_por_id(id_p)
            nombre = str(meta.get("nombre_producto") or (prod_mem["nombre"] if prod_mem else f"ID {id_p}"))
            ent = req.setdefault(id_p, [nombre, 0])
            ent[1] += self._obtener_unidades_fila(row) * cant
        return req

    def _faltantes_stock_carrito(self) -> list[tuple[int, str, int, int]]:
        """Lista (id, nombre, disponible, requerido) de productos del carrito sin stock suficiente (caché en memoria)."""
        faltantes = []
        for id_p, (nombre, req_u) in self._requeridos_carrito().items():
            prod_mem = DataManager.obtener_producto_por_id(id_p)
            disp = int(prod_mem["stock"]) if prod_mem else 0
            if req_u > disp:
                faltantes.append((id_p, nombre, disp, req_u))
        return faltantes

    @staticmethod
    def _texto_faltantes(faltantes) -> str:
        return "\n".join(f"• {n}: disponible {d}, solicitado {r}" for _, n, d, r in faltantes)

    def _actualizar_badges_stock_carrito(self):
        """Chip rojo por fila cuando el producto no tiene stock suficiente + alerta sobre el botón de cobrar."""
        req = self._requeridos_carrito()
        faltantes = self._faltantes_stock_carrito()
        self.faltantes_stock_carrito = faltantes
        mapa_falt = {f[0]: f for f in faltantes}
        for row in self.tabla_carrito.rows:
            try:
                id_p = int(row.cells[0].content.content.value)
                contenedor = row.cells[1].content
                if not isinstance(contenedor.content, ft.Column):
                    contenedor.content = ft.Column([contenedor.content], spacing=2, tight=True)
                col = contenedor.content
                meta = row.data if (hasattr(row, "data") and isinstance(row.data, dict)) else None
                if meta is None:
                    continue
                badge = meta.get("badge_sin_stock")
                if id_p in mapa_falt:
                    _, _, disp, req_u = mapa_falt[id_p]
                    txt = f"⛔ Sin stock: disp. {disp}" if disp <= 0 else f"⛔ Sin stock suf.: disp. {disp} / req. {req_u}"
                    if badge is None:
                        badge = ft.Container(
                            padding=ft.padding.symmetric(horizontal=6, vertical=1),
                            bgcolor="#FEE2E2",
                            border=ft.border.all(1, "#DC2626"),
                            border_radius=4,
                            content=ft.Text("", size=10, color="#991B1B", weight=ft.FontWeight.BOLD)
                        )
                        meta["badge_sin_stock"] = badge
                    badge.content.value = txt
                    if badge not in col.controls:
                        col.controls.append(badge)
                elif badge is not None and badge in col.controls:
                    col.controls.remove(badge)
            except Exception:
                continue

        if hasattr(self, "alerta_stock_insuf_cobro"):
            if faltantes:
                self.txt_alerta_stock_cobro.value = (
                    "⛔ No se puede vender: stock insuficiente\n" + self._texto_faltantes(faltantes)
                    + "\n(Puedes generar una Proforma)"
                )
                self.alerta_stock_insuf_cobro.visible = True
            else:
                self.alerta_stock_insuf_cobro.visible = False

    def _bloquear_productos_carrito_bd(self, cursor, ids_productos, bloquear: bool = True) -> dict[int, tuple]:
        """Consulta en una sola sentencia los productos ordenados por id_producto para evitar deadlocks."""
        ids_ordenados = sorted({int(i) for i in ids_productos})
        if not ids_ordenados:
            return {}
        placeholders = ", ".join(["%s"] * len(ids_ordenados))
        sql = (
            f"SELECT id_producto, nombre, stock, "
            f"costo_uni_pen, costo_uni_usd, costo_caja_pen, costo_caja_usd "
            f"FROM productos WHERE id_producto IN ({placeholders}) ORDER BY id_producto"
            + (" FOR UPDATE" if bloquear else "")
        )
        cursor.execute(sql, tuple(ids_ordenados))
        return {int(r[0]): r for r in cursor.fetchall()}

    def _faltantes_stock_bd(self, cursor, bloquear: bool = False, productos_bd: dict[int, tuple] | None = None) -> list[tuple[int, str, int, int]]:
        """Verifica en MySQL (opcionalmente FOR UPDATE en lote ordenado) el stock agregado por producto del carrito."""
        req = self._requeridos_carrito()
        if not req:
            return []
        if productos_bd is None:
            productos_bd = self._bloquear_productos_carrito_bd(cursor, req.keys(), bloquear=bloquear)
        faltantes = []
        for id_p in sorted(req.keys()):
            nombre, req_u = req[id_p]
            r = productos_bd.get(id_p)
            disp = int(r[2] or 0) if r else 0
            nom = str(r[1]) if (r and r[1]) else nombre
            if req_u > disp:
                faltantes.append((id_p, nom, disp, req_u))
        return faltantes

    # --- GENERAR PROFORMA (DIÁLOGO DE VIGENCIA + CLIENTE OPCIONAL) ---
    def _actualizar_texto_fecha_limite_pf(self, e=None):
        txt = (self.dlg_pf_dias.value or "").strip()
        if txt.isdigit() and int(txt) > 0:
            f_lim = fecha_local() + datetime.timedelta(days=int(txt))
            self.dlg_pf_lbl_fecha.value = f"Vence el: {f_lim.strftime('%d/%m/%Y')}"
        else:
            self.dlg_pf_lbl_fecha.value = "Ingrese un plazo válido (días ≥ 1)"
        if e is not None:
            self.page.update()

    def generar_proforma(self, e=None):
        """Abre el diálogo breve de vigencia/cliente. El guardado real ocurre en confirmar_guardar_proforma."""
        if not self.tabla_carrito.rows:
            self.page.open(ft.SnackBar(
                ft.Text("⛔ El carrito está vacío para generar una proforma.", color=ft.colors.WHITE, weight=ft.FontWeight.BOLD),
                bgcolor=ft.colors.RED
            ))
            return

        dias_ini = (self.input_dias_vigencia.value or "").strip()
        if not (dias_ini.isdigit() and int(dias_ini) > 0):
            dias_ini = "7"
        self.dlg_pf_dias = ft.TextField(
            label="Vigencia (días)", value=dias_ini, width=150, dense=True,
            keyboard_type=ft.KeyboardType.NUMBER, input_filter=ft.NumbersOnlyInputFilter(),
            on_change=self._actualizar_texto_fecha_limite_pf
        )
        self.dlg_pf_lbl_fecha = ft.Text("", size=12, color="#475569", weight=ft.FontWeight.W_600)
        self.dlg_pf_dni = ft.TextField(label="DNI / RUC", value=(self.input_dni.value or ""), dense=True)
        self.dlg_pf_nombre = ft.TextField(label="Nombre / Razón Social", value=(self.input_cliente.value or ""), dense=True)
        self.dlg_pf_cel = ft.TextField(label="Celular", value=(self.input_celular.value or ""), dense=True)
        self.dlg_pf_dir = ft.TextField(label="Dirección", value=(self.input_direccion.value or ""), dense=True)
        self._actualizar_texto_fecha_limite_pf()

        aviso_sin_stock = ft.Container(
            visible=bool(self._faltantes_stock_carrito()),
            padding=8, bgcolor="#FEF3C7", border_radius=6,
            content=ft.Text(
                "Hay ítems sin stock suficiente. La proforma NO descuenta inventario; "
                "para convertirla en venta se exigirá stock real.",
                size=11, color="#92400E"
            )
        )
        self.btn_guardar_proforma = ft.ElevatedButton(
            "Generar Proforma", icon=ft.icons.DESCRIPTION_OUTLINED,
            style=ft.ButtonStyle(bgcolor="#0F172A", color=ft.colors.WHITE),
            on_click=self.confirmar_guardar_proforma
        )
        self.dialogo_generar_proforma = ft.AlertDialog(
            modal=True,
            title=ft.Text("Generar Proforma", weight=ft.FontWeight.BOLD),
            content=ft.Container(
                width=380,
                content=ft.Column([
                    aviso_sin_stock,
                    ft.Row([self.dlg_pf_dias, self.dlg_pf_lbl_fecha], vertical_alignment=ft.CrossAxisAlignment.CENTER),
                    ft.Text("Datos preliminares del cliente (opcionales)", size=12, color="#64748B"),
                    self.dlg_pf_dni, self.dlg_pf_nombre, self.dlg_pf_cel, self.dlg_pf_dir
                ], tight=True, spacing=8, scroll=ft.ScrollMode.AUTO)
            ),
            actions=[
                ft.TextButton("Cancelar", on_click=lambda ev: self.page.close(self.dialogo_generar_proforma)),
                self.btn_guardar_proforma
            ],
            actions_alignment=ft.MainAxisAlignment.END
        )
        self.page.open(self.dialogo_generar_proforma)

    def confirmar_guardar_proforma(self, e):
        txt_dias = (self.dlg_pf_dias.value or "").strip()
        if not (txt_dias.isdigit() and 1 <= int(txt_dias) <= 365):
            self.page.open(ft.SnackBar(
                ft.Text("⛔ La vigencia debe ser un número de días entre 1 y 365.", color=ft.colors.WHITE, weight=ft.FontWeight.BOLD),
                bgcolor=ft.colors.RED
            ))
            return
        dias_vigencia = int(txt_dias)

        e.control.disabled = True
        e.control.text = "Generando..."
        self.page.update()

        try:
            # Traspasa los datos opcionales del diálogo a los campos de cliente del POS
            self.input_dias_vigencia.value = str(dias_vigencia)
            self.input_dni.value = (self.dlg_pf_dni.value or "").strip()
            self.input_cliente.value = (self.dlg_pf_nombre.value or "").strip()
            self.input_celular.value = (self.dlg_pf_cel.value or "").strip()
            self.input_direccion.value = (self.dlg_pf_dir.value or "").strip() or "Tacna"
            self.page.close(self.dialogo_generar_proforma)

            t_pen = round(sum(self._leer_monto_celda(row.cells[6]) for row in self.tabla_carrito.rows), 2)
            t_usd = round(sum(self._leer_monto_celda(row.cells[7]) for row in self.tabla_carrito.rows), 2)
            total_proforma = t_pen if t_pen > 0 else t_usd
            moneda_pf = "PEN" if (t_pen > 0 and t_usd <= 0) else ("USD" if (t_usd > 0 and t_pen <= 0) else "MIX")
            tc_proforma = self._obtener_tc_actual()

            dt_operacion = ahora_local()
            fecha_emision_pf = dt_operacion.date()
            fecha_venc_pf = fecha_emision_pf + datetime.timedelta(days=dias_vigencia)

            nombre_pf_opc = (self.input_cliente.value or "").strip() or None
            cel_proforma = (self.input_celular.value or "").strip()
            with obtener_cursor(commit=True) as cursor:
                id_cliente, tipo_doc_pr, dni_pr, nom_pr, dir_pr = self._guardar_o_actualizar_cliente_crm(cursor)

                try:
                    cursor.execute(
                        """INSERT INTO proformas
                           (id_cliente, fecha_emision, dias_vigencia, fecha_vencimiento, total, total_pen, total_usd, moneda,
                            estado, tipo_cambio, cliente_nombre, cliente_dni, cliente_celular, cliente_direccion)
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'Activa', %s, %s, %s, %s, %s)""",
                        (id_cliente, fecha_emision_pf, dias_vigencia, fecha_venc_pf, total_proforma, t_pen, t_usd, moneda_pf,
                         tc_proforma, nombre_pf_opc, (dni_pr or None), (cel_proforma or None), (dir_pr or None))
                    )
                except Exception:
                    cursor.execute(
                        """INSERT INTO proformas
                           (id_cliente, fecha_emision, dias_vigencia, total, estado)
                           VALUES (%s, %s, %s, %s, %s)""",
                        (id_cliente, fecha_emision_pf, dias_vigencia, total_proforma, "Activa")
                    )
                id_proforma = cursor.lastrowid
                codigo_proforma = f"PF-{id_proforma:08d}"

                items_cotizacion = []
                for row in self.tabla_carrito.rows:
                    id_prod = int(row.cells[0].content.content.value)
                    empaque_lbl = str(row.cells[3].content.value or "Unidad")
                    cant = int(row.cells[4].content.value)
                    p_unit = float(row.cells[5].content.value)
                    sub_pen = self._leer_monto_celda(row.cells[6])
                    sub_usd = self._leer_monto_celda(row.cells[7])
                    subtotal_fila = sub_pen if sub_pen > 0 else sub_usd

                    meta_r = row.data if (hasattr(row, "data") and isinstance(row.data, dict)) else {}
                    prod_mem = DataManager.obtener_producto_por_id(id_prod)
                    nom_p = str(meta_r.get("nombre_producto") or (prod_mem["nombre"] if prod_mem else f"Prod {id_prod}"))

                    if sub_pen > 0 and sub_usd <= 0 and prod_mem:
                        nom_emp_meta = str(meta_r.get("nombre_empaque") or "Unidad")
                        info_e = self._resolver_empaque_seleccionado(prod_mem, nom_emp_meta)
                        p_usd_e = float(info_e.get("precio_usd", 0.0) or 0.0)
                        if meta_r.get("surtido_aplicado") and float(meta_r.get("precio_caja_d", 0.0) or 0.0) > 0:
                            u_c = max(1, int(meta_r.get("unidades_por_caja", 1) or 1))
                            p_usd_e = round(float(meta_r.get("precio_caja_d", 0.0)) / u_c, 2)
                        if p_usd_e > 0:
                            sub_usd = round(p_usd_e * cant, 2)
                    elif sub_usd > 0 and sub_pen <= 0 and prod_mem:
                        nom_emp_meta = str(meta_r.get("nombre_empaque") or "Unidad")
                        info_e = self._resolver_empaque_seleccionado(prod_mem, nom_emp_meta)
                        p_pen_e = float(info_e.get("precio_pen", 0.0) or 0.0)
                        if meta_r.get("surtido_aplicado") and float(meta_r.get("precio_caja_s", 0.0) or 0.0) > 0:
                            u_c = max(1, int(meta_r.get("unidades_por_caja", 1) or 1))
                            p_pen_e = round(float(meta_r.get("precio_caja_s", 0.0)) / u_c, 2)
                        if p_pen_e > 0:
                            sub_pen = round(p_pen_e * cant, 2)

                    items_cotizacion.append([nom_p, cant, empaque_lbl, p_unit, sub_pen, sub_usd])

                    moneda_det = "USD" if (self._leer_monto_celda(row.cells[7]) > 0 and self._leer_monto_celda(row.cells[6]) <= 0) else "PEN"
                    try:
                        cursor.execute(
                            """INSERT INTO detalle_proformas
                               (id_proforma, id_producto, cantidad, precio_unitario, subtotal,
                                tipo_empaque, unidades_contenidas, moneda, subtotal_pen, subtotal_usd)
                               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                            (id_proforma, id_prod, cant, p_unit, subtotal_fila,
                             empaque_lbl, self._obtener_unidades_fila(row), moneda_det, sub_pen, sub_usd)
                        )
                    except Exception:
                        cursor.execute(
                            """INSERT INTO detalle_proformas
                               (id_proforma, id_producto, cantidad, precio_unitario, subtotal)
                               VALUES (%s, %s, %s, %s, %s)""",
                            (id_proforma, id_prod, cant, p_unit, subtotal_fila)
                        )

            DataManager.recargar_clientes()
            vendedor_cot = str(getattr(self.page, "nombre_usuario", "") or "").strip().upper() or "ADMIN"
            exportar_proforma_pdf(
                self.page,
                id_proforma,
                codigo_proforma,
                tipo_cambio=tc_proforma,
                items_cotizacion=items_cotizacion,
                hora_emision=dt_operacion.time().strftime("%H:%M:%S"),
                vendedor=vendedor_cot,
                cliente_datos=(tipo_doc_pr, dni_pr, nom_pr, cel_proforma, dir_pr)
            )

            # Limpieza del carrito tras guardar (la proforma no descuenta stock)
            self.tabla_carrito.rows.clear()
            self._limpiar_vinculacion_proforma()
            self.producto_pos_actual = None
            self._cargar_empaques_producto_pos(None, actualizar_pagina=False)
            self.limpiar_campos_cliente()
            self.actualizar_totales(actualizar_pagina=False)

        except Exception as ex:
            logger.exception("Error generando proforma: %s", ex)
            self.page.open(ft.SnackBar(
                ft.Text(f"❌ Error al generar la proforma: {ex}", color=ft.colors.WHITE),
                bgcolor=ft.colors.RED, duration=4000
            ))
        finally:
            e.control.disabled = False
            e.control.text = "Generar Proforma"
            self.page.update()

    # --- CONVERSIÓN EDITABLE DE PROFORMA A NOTA DE VENTA ---
    def _construir_fila_carrito_cotizada(self, id_prod: int, nombre: str, pres: str, etiqueta: str,
                                         nombre_empaque: str, unidades: int, cant: int, p_unit: float,
                                         moneda: str) -> ft.DataRow:
        prod = DataManager.obtener_producto_por_id(id_prod)
        sub = round(p_unit * cant, 2)
        sub_pen = sub if moneda == "PEN" else 0.00
        sub_usd = sub if moneda == "USD" else 0.00
        inp_sub_pen = self.crear_input_subtotal_fila(sub_pen, "PEN")
        inp_sub_usd = self.crear_input_subtotal_fila(sub_usd, "USD")
        fila = ft.DataRow(
            data={
                "id_producto": id_prod,
                "nombre_producto": nombre,
                "nombre_empaque": nombre_empaque,
                "unidades_contenidas": max(1, int(unidades or 1)),
                "grupo_surtido": str(prod.get("grupo_surtido") or "").strip().upper() if prod else "",
                "unidades_por_caja": max(1, int(prod.get("unidades_por_caja", 1) or 1)) if prod else 1,
                "precio_unitario_normal_s": float(prod["precio_uni_pen"]) if prod else 0.0,
                "precio_unitario_normal_d": float(prod["precio_uni_usd"]) if prod else 0.0,
                "precio_caja_s": float(prod.get("precio_caja_s", 0.0)) if prod else 0.0,
                "precio_caja_d": float(prod.get("precio_caja_d", 0.0)) if prod else 0.0,
                "surtido_aplicado": False,
                "moneda_origen": moneda,
                "convertido_por_tc": False,
                "tc_aplicado": None,
                "precio_base_usd": 0.0,
                "subtotal_editado_manual": False,
                "precio_cotizado_fijo": True,
                "lbl_badge_tc": None
            },
            cells=[
                ft.DataCell(ft.Container(content=ft.Text(str(id_prod).zfill(3)), width=30)),
                ft.DataCell(ft.Container(content=ft.Text(str(nombre), size=12, max_lines=3, overflow=ft.TextOverflow.ELLIPSIS), width=175)),
                ft.DataCell(ft.Text(str(pres))),
                ft.DataCell(ft.Text(etiqueta)),
                ft.DataCell(ft.Text(str(cant))),
                ft.DataCell(ft.Text(f"{p_unit:.2f}", tooltip="Precio cotizado en la proforma")),
                ft.DataCell(inp_sub_pen),
                ft.DataCell(inp_sub_usd)
            ]
        )
        inp_sub_pen.data = fila
        inp_sub_usd.data = fila
        btn_menos = ft.IconButton(icon=ft.icons.REMOVE_CIRCLE_OUTLINE, icon_size=16, width=26, height=26, style=ft.ButtonStyle(padding=0), icon_color=ft.colors.ORANGE_800, tooltip="Restar 1", data=fila, on_click=lambda ev: self.cambiar_cant_carrito(ev.control.data, -1))
        btn_mas = ft.IconButton(icon=ft.icons.ADD_CIRCLE_OUTLINE, icon_size=16, width=26, height=26, style=ft.ButtonStyle(padding=0), icon_color=ft.colors.GREEN_800, tooltip="Sumar 1", data=fila, on_click=lambda ev: self.cambiar_cant_carrito(ev.control.data, 1))
        btn_eliminar = ft.IconButton(icon=ft.icons.DELETE_OUTLINE, icon_size=16, width=26, height=26, style=ft.ButtonStyle(padding=0), icon_color=ft.colors.RED_600, tooltip="Eliminar", data=fila, on_click=lambda ev: self.eliminar_fila(ev.control.data))
        fila.cells.append(ft.DataCell(ft.Row([btn_menos, btn_mas, btn_eliminar], spacing=2)))
        return fila

    def cargar_proforma_en_carrito(self, id_proforma: int) -> bool:
        """Carga una proforma (cabecera + detalle) en el carrito del POS, editable antes de facturar."""
        try:
            id_proforma = int(id_proforma)
            with obtener_cursor() as cursor:
                cursor.execute("""
                    SELECT pr.id, COALESCE(NULLIF(TRIM(pr.estado), ''), 'Activa'),
                           COALESCE(NULLIF(TRIM(pr.cliente_nombre), ''), NULLIF(c.nombre_razon_social, ''), c.nombre, ''),
                           COALESCE(NULLIF(TRIM(pr.cliente_dni), ''), NULLIF(c.numero_documento, ''), ''),
                           COALESCE(NULLIF(TRIM(pr.cliente_celular), ''), c.celular, ''),
                           COALESCE(NULLIF(TRIM(pr.cliente_direccion), ''), c.direccion, ''),
                           COALESCE(pr.moneda, 'PEN'), pr.total_pen, pr.total_usd
                    FROM proformas pr
                    LEFT JOIN clientes c ON CAST(pr.id_cliente AS CHAR) COLLATE utf8mb4_general_ci = c.dni COLLATE utf8mb4_general_ci
                    WHERE pr.id = %s
                """, (id_proforma,))
                cab = cursor.fetchone()
                if not cab:
                    raise ValueError(f"No se encontró la proforma #{id_proforma}.")
                estado_pf = str(cab[1])
                if estado_pf in ("Convertida", "Anulada"):
                    raise ValueError(f"La proforma PF-{id_proforma:08d} está {estado_pf} y no puede cargarse.")

                mon_cab = str(cab[6] or "PEN").upper()
                t_pen_cab = float(cab[7] or 0.0) if cab[7] is not None else None
                mon_legacy = "USD" if (mon_cab == "USD" or (t_pen_cab is not None and t_pen_cab <= 0 and float(cab[8] or 0) > 0)) else "PEN"

                try:
                    cursor.execute("""
                        SELECT dp.id_producto, p.nombre, p.presentacion, dp.cantidad, dp.precio_unitario,
                               COALESCE(NULLIF(TRIM(dp.tipo_empaque), ''), 'Unidad'),
                               COALESCE(dp.unidades_contenidas, 1), dp.moneda
                        FROM detalle_proformas dp
                        JOIN productos p ON p.id_producto = dp.id_producto
                        WHERE dp.id_proforma = %s
                        ORDER BY dp.id ASC
                    """, (id_proforma,))
                    detalles = cursor.fetchall()
                except Exception:
                    cursor.execute("""
                        SELECT dp.id_producto, p.nombre, p.presentacion, dp.cantidad, dp.precio_unitario
                        FROM detalle_proformas dp
                        JOIN productos p ON p.id_producto = dp.id_producto
                        WHERE dp.id_proforma = %s
                    """, (id_proforma,))
                    detalles = [tuple(r) + ("Unidad", 1, None) for r in cursor.fetchall()]

            if not detalles:
                raise ValueError(f"La proforma PF-{id_proforma:08d} no tiene ítems.")

            self.tabla_carrito.rows.clear()
            self.producto_pos_actual = None
            self._cargar_empaques_producto_pos(None, actualizar_pagina=False)
            for id_p, nom, pres, cant, p_unit, etiqueta, unids, mon_det in detalles:
                etiqueta = str(etiqueta or "Unidad")
                nombre_emp = etiqueta.split(" (x")[0].strip() or "Unidad"
                # dp.moneda solo es confiable en proformas nuevas (con total_pen registrado)
                moneda_f = str(mon_det).upper() if (str(mon_det or "").upper() in ("PEN", "USD") and t_pen_cab is not None) else mon_legacy
                self.tabla_carrito.rows.append(self._construir_fila_carrito_cotizada(
                    int(id_p), str(nom or ""), str(pres or ""), etiqueta, nombre_emp,
                    int(unids or 1), max(1, int(cant or 1)), float(p_unit or 0.0), moneda_f
                ))

            # Precarga de cliente
            self.limpiar_campos_cliente()
            nom_c, dni_c, cel_c, dir_c = (str(x or "").strip() for x in cab[2:6])
            if nom_c.upper() == "VARIOS":
                nom_c = ""
            if dni_c:
                es_ruc = len(dni_c) == 11
                self.dropdown_tipo_doc.value = "RUC" if es_ruc else "DNI"
                self.input_dni.input_filter = ft.InputFilter(
                    allow=True, regex_string=r"^[0-9]{0,11}$" if es_ruc else r"^[a-zA-Z0-9]{0,15}$", replacement_string=""
                )
                self.input_dni.value = dni_c
            self.input_cliente.value = nom_c
            self.input_celular.value = cel_c
            self.input_direccion.value = dir_c or "Tacna"

            self.proforma_vinculada_id = id_proforma
            self.proforma_vinculada_codigo = f"PF-{id_proforma:08d}"
            self.txt_banner_proforma.value = (
                f"Convirtiendo Proforma #{self.proforma_vinculada_codigo} — "
                "Puedes agregar o eliminar ítems antes de facturar"
            )
            self.banner_proforma_activa.visible = True

            self.recalcular_surtidos(actualizar_pagina=False)
            self.page.update()
            for campo in (self.input_cliente, self.input_dni, self.input_celular):
                if not (campo.value or "").strip():
                    try:
                        campo.focus()
                    except Exception:
                        pass
                    break
            faltan = self._faltantes_stock_carrito()
            self.page.open(ft.SnackBar(
                ft.Text(
                    f"Proforma {self.proforma_vinculada_codigo} cargada con {len(detalles)} ítem(s)."
                    + (" ⚠ Hay productos sin stock suficiente: ajusta antes de vender." if faltan else ""),
                    color=ft.colors.WHITE, weight=ft.FontWeight.BOLD
                ),
                bgcolor="#B45309" if faltan else ft.colors.GREEN_700, duration=4000
            ))
            self.page.update()
            return True
        except Exception as ex:
            logger.exception("Error cargando proforma en POS: %s", ex)
            self.page.open(ft.SnackBar(ft.Text(f"❌ {ex}", color=ft.colors.WHITE), bgcolor=ft.colors.RED, duration=4000))
            self.page.update()
            return False

    def actualizar_carrito_a_precios_actuales(self, e=None):
        """Reemplaza los precios cotizados por los precios vigentes del catálogo y el TC actual."""
        tc_act = self._obtener_tc_actual()
        actualizadas = 0
        for fila in self.tabla_carrito.rows:
            meta = fila.data if (hasattr(fila, "data") and isinstance(fila.data, dict)) else None
            if meta is None or not meta.get("precio_cotizado_fijo"):
                continue
            meta["precio_cotizado_fijo"] = False
            meta["subtotal_editado_manual"] = False
            id_p = int(meta.get("id_producto") or int(fila.cells[0].content.content.value))
            prod = DataManager.obtener_producto_por_id(id_p)
            actualizadas += 1
            if not prod:
                continue
            nom_emp = str(meta.get("nombre_empaque") or "Unidad")
            moneda = str(meta.get("moneda_origen") or "PEN")
            if nom_emp == "Unidad" and int(meta.get("unidades_contenidas", 1)) == 1:
                continue  # recalcular_surtidos() aplica precio vigente/surtido/TC
            if nom_emp.startswith("Mix"):
                u_c = max(1, int(prod.get("unidades_por_caja", 1) or 1))
                b_pen = round(float(prod.get("precio_caja_s", 0.0) or 0.0) / u_c, 2) if u_c > 1 else float(prod["precio_uni_pen"])
                b_usd = round(float(prod.get("precio_caja_d", 0.0) or 0.0) / u_c, 2) if u_c > 1 else float(prod["precio_uni_usd"])
            else:
                info = self._resolver_empaque_seleccionado(prod, nom_emp)
                b_pen, b_usd = float(info.get("precio_pen", 0.0) or 0.0), float(info.get("precio_usd", 0.0) or 0.0)
            p_final, conv, p_base_usd = self._evaluar_precio_con_tc(b_pen, b_usd, moneda)
            meta["convertido_por_tc"] = conv
            meta["precio_base_usd"] = p_base_usd
            meta["tc_aplicado"] = round(tc_act, 3) if conv else None
            try:
                cant = int(fila.cells[4].content.value)
            except Exception:
                cant = 1
            fila.cells[5].content.value = f"{p_final:.2f}"
            fila.cells[5].content.tooltip = f"Precio vigente{' (TC ' + format(tc_act, '.3f') + ')' if conv else ''}"
            fila.cells[6].content.value = f"{round(p_final * cant, 2):.2f}" if moneda == "PEN" else "0.00"
            fila.cells[7].content.value = f"{round(p_final * cant, 2):.2f}" if moneda == "USD" else "0.00"
        self.recalcular_surtidos(actualizar_pagina=False)
        self.page.open(ft.SnackBar(
            ft.Text(f"Precios actualizados en {actualizadas} ítem(s) según catálogo y TC {tc_act:.3f}.", color=ft.colors.WHITE),
            bgcolor=ft.colors.BLUE_700
        ))
        self.page.update()

    def _limpiar_vinculacion_proforma(self):
        self.proforma_vinculada_id = None
        self.proforma_vinculada_codigo = ""
        if hasattr(self, "banner_proforma_activa"):
            self.banner_proforma_activa.visible = False
        for fila in self.tabla_carrito.rows:
            if hasattr(fila, "data") and isinstance(fila.data, dict):
                fila.data.pop("precio_cotizado_fijo", None)

    def cancelar_vinculacion_proforma(self, e=None):
        """Desvincula la proforma: el carrito se conserva como una venta normal (la proforma sigue Activa)."""
        cod = self.proforma_vinculada_codigo
        for fila in self.tabla_carrito.rows:
            if hasattr(fila, "data") and isinstance(fila.data, dict) and fila.data.get("precio_cotizado_fijo"):
                fila.data["subtotal_editado_manual"] = True  # conserva el precio cotizado visible
        self._limpiar_vinculacion_proforma()
        self.actualizar_totales(actualizar_pagina=False)
        self.page.open(ft.SnackBar(
            ft.Text(f"Proforma {cod} desvinculada. Seguirá Activa en Reportes.", color=ft.colors.WHITE),
            bgcolor="#334155"
        ))
        self.page.update()

    def confirmar_y_guardar_venta(self, e):
        e.control.disabled = True
        e.control.text = "Procesando..."
        self.page.update()

        codigo_ticket = None
        id_venta = None

        try:
            if not self.tabla_carrito.rows:
                raise ValueError("⛔ El carrito está vacío.")

            # 1. Extracción de montos de pago
            t_pen = round(sum(self._leer_monto_celda(row.cells[6]) for row in self.tabla_carrito.rows), 2)
            t_usd = round(sum(self._leer_monto_celda(row.cells[7]) for row in self.tabla_carrito.rows), 2)
            tc_venta = self._obtener_tc_actual()

            ef = self._leer_float_input(self.input_pago_efectivo)
            yp = self._leer_float_input(self.input_pago_yape)
            tr = self._leer_float_input(self.input_pago_transferencia)
            ta = self._leer_float_input(self.input_pago_tarjeta)
            dl = self._leer_float_input(self.input_pago_dolares)
            condicion = self.condicion_cobro_estado
            es_contado = str(condicion or "").strip().lower() == "contado"
            if not es_contado:
                nom_cred = (self.input_cliente.value or "").strip()
                if not nom_cred or nom_cred.upper() == "VARIOS":
                    raise ValueError("⛔ Para ventas al Crédito debe indicar el nombre del cliente.")

            # 2. Validaciones estrictas de pago (Contado PEN / USD independientes y medios digitales)
            total_pagado = round(ef + yp + tr + ta, 2)
            if es_contado:
                if t_pen > 0 and t_usd == 0:
                    if total_pagado < (t_pen - 0.01):
                        raise ValueError(f"❌ Pago insuficiente en Soles para venta al Contado (Total: S/ {t_pen:.2f}).")
                elif t_usd > 0 and t_pen == 0:
                    if dl < (t_usd - 0.01):
                        raise ValueError(f"❌ Pago insuficiente en Dólares para venta al Contado (Total: $ {t_usd:.2f}).")
                elif t_pen > 0 and t_usd > 0:
                    if total_pagado < (t_pen - 0.01) or dl < (t_usd - 0.01):
                        raise ValueError("❌ Pago insuficiente para cubrir los subtotales en Soles y Dólares al Contado.")

            if (yp + tr + ta) > (t_pen + 0.01) and t_pen > 0:
                raise ValueError("❌ Medios digitales (Yape, Transferencia, Tarjeta) no pueden exceder el total.")

            vuelto = round(total_pagado - t_pen, 2) if (es_contado and ef > 0 and (total_pagado > t_pen)) else 0.0
            pagos = {"Efectivo": ef, "Yape": yp, "Transferencia": tr, "Tarjeta": ta, "Dólares": dl}
            activos = [k for k, v in pagos.items() if v > 0]
            metodo_principal = "Crédito" if condicion == "Crédito" else ("Mixto" if len(activos) > 1 else (activos[0] if activos else "Efectivo"))

            # 3. Datos complementarios
            dt_operacion = ahora_local()
            fecha_op_date = dt_operacion.date()
            hora_op_str = dt_operacion.time().strftime("%H:%M:%S")

            vendedor_actual = ""
            if hasattr(self.page, "nombre_usuario") and self.page.nombre_usuario:
                nombre_limpio = str(self.page.nombre_usuario).strip()
                if nombre_limpio.upper() not in ("", "USUARIO", "ADMIN"):
                    vendedor_actual = nombre_limpio.upper()

            if not vendedor_actual and hasattr(self.page, "id_usuario") and self.page.id_usuario:
                try:
                    with obtener_cursor() as cur_usr:
                        cur_usr.execute("SELECT nombre FROM usuarios WHERE id = %s", (self.page.id_usuario,))
                        fila_usr = cur_usr.fetchone()
                        if fila_usr and fila_usr[0]:
                            vendedor_actual = str(fila_usr[0]).strip().upper()
                            self.page.nombre_usuario = fila_usr[0].strip()
                except Exception:
                    pass

            if not vendedor_actual and hasattr(self.page, "nombre_usuario") and self.page.nombre_usuario:
                vendedor_actual = str(self.page.nombre_usuario).strip().upper()
            vendedor_actual = vendedor_actual or "ADMIN"

            obs = self.input_observacion.value.strip() if self.input_observacion.value else ""
            t_usd_final = t_usd

            moneda_venta = "Dólares" if (t_usd > 0 and t_pen == 0) else (self.dropdown_moneda_cobro.value or "Soles")

            fecha_venc_guardar = self.fecha_vencimiento_credito_date if condicion == "Crédito" else None
            garantia_moneda_guardar = (self.dropdown_moneda_garantia.value or "PEN") if condicion == "Crédito" else "PEN"
            garantia_adelanto = self._leer_float_input(self.input_garantia_adelanto) if condicion == "Crédito" else 0.0
            garantia_estado_guardar = "EN_CUSTODIA" if (condicion == "Crédito" and garantia_adelanto > 0) else "NINGUNA"

            # 4. Transacción atómica en BD
            items = []
            descuentos_por_id = {}
            costo_total_ticket_pen = 0.0
            costo_total_ticket_usd = 0.0
            cliente_crm_tx = None

            with obtener_cursor(commit=True) as cursor:
                caja_abierta_tx = obtener_caja_abierta(cursor=cursor)
                if not caja_abierta_tx:
                    self.caja_abierta_actual = None
                    if hasattr(self, "banner_caja_cerrada"):
                        self.banner_caja_cerrada.visible = True
                    if hasattr(self, "btn_cobrar_ticket"):
                        self.btn_cobrar_ticket.disabled = True
                        self.btn_cobrar_ticket.style = ft.ButtonStyle(
                            bgcolor="#94A3B8",
                            color=ft.colors.WHITE,
                            shape=ft.RoundedRectangleBorder(radius=10)
                        )
                    self.page.close(self.dialogo_cobro)
                    raise ValueError(
                        "⛔ CAJA CERRADA: Debe aperturar la caja y definir el Tipo de Cambio antes de realizar ventas."
                    )

                id_pf_vinculada = self.proforma_vinculada_id
                if id_pf_vinculada:
                    cursor.execute(
                        "SELECT COALESCE(estado, 'Activa') FROM proformas WHERE id = %s FOR UPDATE",
                        (id_pf_vinculada,)
                    )
                    fila_pf = cursor.fetchone()
                    if not fila_pf:
                        raise ValueError(f"⛔ La proforma vinculada #{id_pf_vinculada} ya no existe.")
                    if str(fila_pf[0]) in ("Convertida", "Anulada"):
                        raise ValueError(
                            f"⛔ La proforma PF-{int(id_pf_vinculada):08d} ya está {fila_pf[0]}. "
                            "Cancele la vinculación para vender como venta normal."
                        )

                ids_carrito = sorted({int(row.cells[0].content.content.value) for row in self.tabla_carrito.rows})
                productos_bloqueados = self._bloquear_productos_carrito_bd(cursor, ids_carrito, bloquear=True)

                faltantes_tx = self._faltantes_stock_bd(cursor, bloquear=False, productos_bd=productos_bloqueados)
                if faltantes_tx:
                    raise ValueError(
                        "⛔ Stock insuficiente, venta rechazada:\n" + self._texto_faltantes(faltantes_tx)
                    )

                stock_disponible_tx = {pid: int(r[2] or 0) for pid, r in productos_bloqueados.items()}

                for row in self.tabla_carrito.rows:
                    id_prod = int(row.cells[0].content.content.value)
                    empaque_lbl = row.cells[3].content.value
                    cant = int(row.cells[4].content.value)
                    if cant <= 0:
                        raise ValueError("⛔ La cantidad de cada producto en el carrito debe ser mayor a 0.")
                    p_unit = float(row.cells[5].content.value)
                    sub_pen = self._leer_monto_celda(row.cells[6])
                    sub_usd = self._leer_monto_celda(row.cells[7])
                    unidades_empaque = max(1, int(self._obtener_unidades_fila(row) or 1))
                    descuento_stock = unidades_empaque * cant
                    meta_fila = row.data if (hasattr(row, "data") and isinstance(row.data, dict)) else {}
                    tc_item_aplicado = None
                    if meta_fila.get("convertido_por_tc") is True:
                        tc_item_aplicado = round(float(meta_fila.get("tc_aplicado") or tc_venta), 3)

                    resultado = productos_bloqueados.get(id_prod)
                    disp_actual = stock_disponible_tx.get(id_prod, 0)
                    if not resultado or disp_actual < descuento_stock:
                        nombre_prod = resultado[1] if resultado else f"ID {id_prod}"
                        raise ValueError(
                            f"⛔ Stock insuficiente para '{nombre_prod}'. "
                            f"Disponible: {disp_actual}, solicitado: {descuento_stock}."
                        )
                    stock_disponible_tx[id_prod] = disp_actual - descuento_stock

                    c_uni_pen, c_uni_usd = float(resultado[3] or 0.0), float(resultado[4] or 0.0)
                    c_caja_pen, c_caja_usd = float(resultado[5] or 0.0), float(resultado[6] or 0.0)

                    if empaque_lbl == "Empaque" and unidades_empaque == 1 and (c_caja_pen > 0 or c_caja_usd > 0):
                        c_u_pen, c_u_usd = c_caja_pen, c_caja_usd
                    else:
                        c_u_pen = c_caja_pen if (c_uni_pen <= 0 and c_caja_pen > 0 and unidades_empaque > 1) else (c_uni_pen * unidades_empaque)
                        c_u_usd = c_caja_usd if (c_uni_usd <= 0 and c_caja_usd > 0 and unidades_empaque > 1) else (c_uni_usd * unidades_empaque)

                    # Conversión de costo multimoneda para exactitud de Utilidad Neta (precisión 4 decimales)
                    if sub_pen > 0 and c_u_pen <= 0 and c_u_usd > 0:
                        c_u_pen = round(c_u_usd * (tc_item_aplicado or tc_venta), 4)
                    elif sub_usd > 0 and c_u_usd <= 0 and c_u_pen > 0 and tc_venta > 0:
                        c_u_usd = round(c_u_pen / tc_venta, 4)
                    c_u_pen = round(c_u_pen, 4)
                    c_u_usd = round(c_u_usd, 4)

                    if sub_pen > 0:
                        costo_total_ticket_pen += c_u_pen * cant
                    if sub_usd > 0:
                        costo_total_ticket_usd += c_u_usd * cant

                    items.append((id_prod, empaque_lbl, cant, unidades_empaque, p_unit, sub_pen, sub_usd, descuento_stock, c_u_pen, c_u_usd, tc_item_aplicado))
                    descuentos_por_id[id_prod] = descuentos_por_id.get(id_prod, 0) + descuento_stock

                utilidad_neta_pen = round(t_pen - costo_total_ticket_pen, 2) if t_pen > 0 else 0.00
                utilidad_neta_usd = round(t_usd_final - costo_total_ticket_usd, 2) if t_usd_final > 0 else 0.00

                id_cliente, _, num_doc, nom_cli, dir_cli = self._guardar_o_actualizar_cliente_crm(cursor)
                cliente_crm_tx = self._ultimo_cliente_crm_guardado
                cel_cli = (self.input_celular.value or "").strip()
                codigo_ticket_tmp = f"TMP-{secrets.token_hex(8)}"

                cursor.execute("""
                    INSERT INTO ventas (
                        id_cliente,
                        codigo_ticket, fecha_emision, hora_emision, vendedor,
                        cliente_nombre, cliente_dni, cliente_direccion, cliente_celular,
                        total_pen, total_usd, observaciones, condicion_pago, metodo_pago,
                        monto_efectivo, monto_yape,
                        monto_plin,
                        monto_tarjeta,
                        monto_transferencia,
                        monto_dolares, vuelto, utilidad_pen, utilidad_usd,
                        moneda, tipo_cambio, garantia_adelanto,
                        fecha_vencimiento, garantia_moneda, garantia_estado
                    ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                """, (
                    id_cliente,
                    codigo_ticket_tmp, fecha_op_date, hora_op_str, vendedor_actual,
                    nom_cli, num_doc, dir_cli, cel_cli,
                    t_pen, t_usd_final, obs, condicion, metodo_principal,
                    ef, yp,
                    0.00,
                    ta,
                    tr,
                    dl, vuelto, utilidad_neta_pen, utilidad_neta_usd,
                    moneda_venta, tc_venta, garantia_adelanto,
                    fecha_venc_guardar, garantia_moneda_guardar, garantia_estado_guardar
                ))
                id_venta = cursor.lastrowid
                codigo_ticket = f"NV-{id_venta:08d}"
                cursor.execute(
                    "UPDATE ventas SET codigo_ticket = %s WHERE id_venta = %s",
                    (codigo_ticket, id_venta)
                )
                if id_pf_vinculada:
                    cursor.execute(
                        "UPDATE proformas SET estado = 'Convertida', id_venta_convertida = %s WHERE id = %s",
                        (id_venta, id_pf_vinculada)
                    )

                for id_prod, empaque, cant, unidades_emp, p_unit, sub_pen, sub_usd, desc_stock, c_pen, c_usd, tc_item in items:
                    cursor.execute(
                        """INSERT INTO detalles_venta
                           (id_venta, id_producto, tipo_empaque, unidades_contenidas, cantidad, precio_unitario,
                            subtotal_pen, subtotal_usd, costo_unitario_pen, costo_unitario_usd, tipo_cambio_aplicado)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (id_venta, id_prod, empaque, max(1, int(unidades_emp or 1)), cant, p_unit, sub_pen, sub_usd, c_pen, c_usd, tc_item)
                    )

                for id_prod in sorted(descuentos_por_id.keys()):
                    cursor.execute(
                        "UPDATE productos SET stock = stock - %s WHERE id_producto = %s",
                        (descuentos_por_id[id_prod], id_prod)
                    )

                # Si es Venta a Crédito y el cliente dejó Abono Inicial (en Soles o Dólares), registrarlo en pagos_credito
                if condicion == "Crédito":
                    ef_abono = max(0.0, round(ef - vuelto, 2))
                    obs_base_abono = f"Abono inicial en venta a crédito ({codigo_ticket})"
                    abonos_modal = [
                        ("Efectivo", ef_abono, obs_base_abono),
                        ("Yape", round(yp, 2), obs_base_abono),
                        ("Transferencia", round(tr, 2), obs_base_abono),
                        ("Tarjeta", round(ta, 2), obs_base_abono),
                    ]
                    abono_pen_calc = round(ef_abono + yp + tr + ta, 2)
                    abono_usd_calc = 0.0

                    if dl > 0:
                        if t_usd_final > 0:
                            monto_dl_reg = round(dl, 2)
                            obs_dl = f"Abono inicial en Dólares ($ {dl:.2f}) ({codigo_ticket})"
                            abonos_modal.append(("Dólares", monto_dl_reg, obs_dl))
                            abono_usd_calc = monto_dl_reg
                        else:
                            monto_dl_pen = round(dl * tc_venta, 2)
                            obs_dl = f"Abono inicial en Dólares convertido ($ {dl:.2f} × TC {tc_venta:.3f}) ({codigo_ticket})"
                            abonos_modal.append(("Efectivo", monto_dl_pen, obs_dl))
                            abono_pen_calc = round(abono_pen_calc + monto_dl_pen, 2)

                    for met_abono, m_abono, obs_abono in abonos_modal:
                        if m_abono > 0:
                            cursor.execute(
                                """INSERT INTO pagos_credito
                                   (id_venta, fecha, hora, monto, metodo_pago, usuario, observaciones)
                                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                                (
                                    id_venta,
                                    fecha_op_date,
                                    hora_op_str,
                                    m_abono,
                                    met_abono,
                                    vendedor_actual,
                                    obs_abono
                                )
                            )

                    saldo_pen = max(0.0, round(t_pen - abono_pen_calc, 2))
                    saldo_usd = max(0.0, round(t_usd_final - abono_usd_calc, 2))
                    nuevo_est_cred = "Pagada" if (saldo_pen <= 0.01 and saldo_usd <= 0.01) else "Pendiente"
                    cursor.execute("UPDATE ventas SET estado = %s WHERE id_venta = %s", (nuevo_est_cred, id_venta))

            # 5. Actualizar Caché en Memoria tras escritura real
            DataManager.actualizar_stock_memoria(descuentos_por_id)
            if cliente_crm_tx:
                DataManager.actualizar_o_insertar_cliente_memoria(cliente_crm_tx)
            if condicion == "Crédito":
                DataManager.recargar_alertas_vencimiento()

            # 6. Limpieza de UI
            self.tabla_carrito.rows.clear()
            self._limpiar_vinculacion_proforma()
            self.modo_proforma_activo = False
            self._refrescar_estilo_modo_proforma()
            self.producto_pos_actual = None
            self._cargar_empaques_producto_pos(None, actualizar_pagina=False)
            self.limpiar_campos_cliente()
            self.input_observacion.value = ""
            self._actualizar_panel_alertas_vencimiento(actualizar_pagina=False)
            self.actualizar_totales(actualizar_pagina=False)
            self.page.close(self.dialogo_cobro)

            # 7. Diálogo de éxito
            abono_ini_pen = round(max(0.0, ef - vuelto) + yp + tr + ta, 2) if condicion == "Crédito" else 0.0
            abono_ini_usd = round(dl, 2) if (condicion == "Crédito" and dl > 0) else 0.0

            def cerrar_alerta_venta(ev):
                self.page.close(alerta_venta)

            alerta_venta = ft.AlertDialog(
                title=ft.Text("¡Venta Realizada!", color=ft.colors.GREEN, weight=ft.FontWeight.BOLD),
                content=ft.Text(f"Ticket: {codigo_ticket}\nStock descontado y Utilidad Neta calculada.", size=16),
                actions=[
                    ft.TextButton(
                        "Ver Nota de Venta",
                        on_click=lambda ev, id_v=id_venta, cod=codigo_ticket, tc_v=tc_venta, ab_p=abono_ini_pen, ab_u=abono_ini_usd, fv=fecha_venc_guardar, gm=garantia_adelanto, gmon=garantia_moneda_guardar: self.ver_nota_venta(
                            id_v, cod, tipo_cambio=tc_v, abono_inicial_pen=ab_p, abono_inicial_usd=ab_u,
                            fecha_vencimiento=fv, garantia_monto=gm, garantia_moneda=gmon
                        )
                    ),
                    ft.ElevatedButton("Aceptar", bgcolor=ft.colors.GREEN, color=ft.colors.WHITE, on_click=cerrar_alerta_venta)
                ]
            )
            self.page.open(alerta_venta)

        except ValueError as ve:
            self.page.open(ft.SnackBar(
                ft.Text(str(ve), color=ft.colors.WHITE, weight=ft.FontWeight.BOLD),
                bgcolor=ft.colors.RED, duration=4000
            ))
        except Exception as ex:
            print(f"Error procesando venta: {ex}")
            self.page.open(ft.SnackBar(
                ft.Text("❌ Error de base de datos. La venta NO fue registrada.", color=ft.colors.WHITE),
                bgcolor=ft.colors.RED, duration=4000
            ))
        finally:
            e.control.disabled = (self.caja_abierta_actual is None)
            e.control.text = "Confirmar Venta"
            self.page.update()

    # --- LÓGICA DE NOTA DE VENTA / TICKET ---
    def ver_nota_venta(self, id_venta_reciente, codigo_ticket, tipo_cambio=None, abono_inicial_pen=0.0, abono_inicial_usd=0.0, fecha_vencimiento=None, garantia_monto=0.0, garantia_moneda="PEN"):
        try:
            c_nom_emp = DataManager.nombre_negocio or "LICOR STORE"
            tc_mostrar = float(tipo_cambio) if (tipo_cambio is not None and float(tipo_cambio) > 0) else self._obtener_tc_actual()

            with obtener_cursor() as cursor:
                cursor.execute("""
                    SELECT v.fecha_emision, v.hora_emision, v.vendedor, v.cliente_nombre, v.cliente_dni, v.cliente_direccion,
                           v.total_pen, v.total_usd, v.metodo_pago, v.monto_efectivo, v.monto_yape,
                           (COALESCE(v.monto_transferencia, 0) + COALESCE(v.monto_plin, 0)) AS monto_transf,
                           v.monto_tarjeta, v.vuelto, v.condicion_pago, COALESCE(NULLIF(TRIM(v.cliente_celular), '') COLLATE utf8mb4_general_ci, c.celular COLLATE utf8mb4_general_ci, '') AS celular,
                           v.fecha_vencimiento, COALESCE(v.garantia_adelanto, 0), COALESCE(v.garantia_moneda, 'PEN'), COALESCE(v.garantia_estado, 'NINGUNA')
                    FROM ventas v
                    LEFT JOIN clientes c ON v.cliente_dni = c.dni
                    WHERE v.id_venta = %s
                """, (id_venta_reciente,))
                cabecera = cursor.fetchone()

                cursor.execute("""
                    SELECT d.cantidad, d.tipo_empaque, p.nombre, d.precio_unitario, d.subtotal_pen, d.subtotal_usd, p.grupo_surtido, p.presentacion
                    FROM detalles_venta d
                    JOIN productos p ON d.id_producto = p.id_producto
                    WHERE d.id_venta = %s
                """, (id_venta_reciente,))
                detalles_db = cursor.fetchall()

            detalles = []
            for det in detalles_db:
                cant, emp, nom, pu, sub_pen, sub_usd, _, _ = det
                detalles.append([cant, emp, nom, pu, sub_pen, sub_usd])

            if not cabecera:
                raise ValueError(f"No se encontró la venta con id {id_venta_reciente}.")

            f_emision, h_emision, vendedor, c_nombre, c_dni, c_dir, t_pen, t_usd, m_pago, m_efec, m_yape, m_transf, m_tarj, vuelto, *resto = cabecera
            cond_pago = resto[0] if resto and resto[0] else "Contado"
            es_contado_ticket = str(cond_pago or "").strip().lower() == "contado"
            c_celular = resto[1] if len(resto) > 1 and resto[1] else ""
            f_venc_bd = resto[2] if len(resto) > 2 else None
            gar_bd = float(resto[3] or 0.0) if len(resto) > 3 else 0.0
            gar_mon_bd = str(resto[4] or "PEN") if len(resto) > 4 else "PEN"
            f_venc_final = fecha_vencimiento if fecha_vencimiento is not None else f_venc_bd
            gar_monto_final = float(garantia_monto or 0.0) if float(garantia_monto or 0.0) > 0 else gar_bd
            gar_mon_final = str(garantia_moneda or gar_mon_bd or "PEN").upper()
            nombre_final = c_nombre.strip() if c_nombre and c_nombre.strip() != "" else "VARIOS"
            dni_final = c_dni.strip() if c_dni and c_dni.strip() not in ("", "00000000") else "-"
            dir_final = c_dir.strip() if c_dir and c_dir.strip() != "" else "Tacna"
            cel_final = str(c_celular).strip() if c_celular and str(c_celular).strip() != "" else "-"

            filas_tabla = []
            for det in detalles:
                filas_tabla.append(
                    ft.DataRow(cells=[
                        ft.DataCell(ft.Container(content=ft.Text(str(det[0]), size=11), width=25)),
                        ft.DataCell(ft.Container(content=ft.Text(str(det[1])[:3].upper(), size=11), width=25)),
                        ft.DataCell(ft.Container(content=ft.Text(str(det[2]), size=11), width=110)),
                        ft.DataCell(ft.Container(content=ft.Text(f"{det[3]:.2f}", size=11), width=35)),
                        ft.DataCell(ft.Container(content=ft.Text(f"{det[4]:.2f}", size=11), width=40)),
                        ft.DataCell(ft.Container(content=ft.Text(f"{det[5]:.2f}", size=11), width=40))
                    ])
                )

            borde_linea = ft.BorderSide(1, ft.colors.BLACK87)

            tabla_ticket = ft.DataTable(
                columns=[
                    ft.DataColumn(ft.Container(content=ft.Text("Cant", size=11, weight=ft.FontWeight.BOLD), width=25)),
                    ft.DataColumn(ft.Container(content=ft.Text("Und", size=11, weight=ft.FontWeight.BOLD), width=25)),
                    ft.DataColumn(ft.Container(content=ft.Text("Desc.", size=11, weight=ft.FontWeight.BOLD), width=110)),
                    ft.DataColumn(ft.Container(content=ft.Text("P.U.", size=11, weight=ft.FontWeight.BOLD), width=35)),
                    ft.DataColumn(ft.Container(content=ft.Text("Sub(S/)", size=11, weight=ft.FontWeight.BOLD), width=40)),
                    ft.DataColumn(ft.Container(content=ft.Text("Sub($)", size=11, weight=ft.FontWeight.BOLD), width=40)),
                ],
                rows=filas_tabla,
                border=ft.border.Border(top=borde_linea, bottom=borde_linea, left=borde_linea, right=borde_linea),
                vertical_lines=borde_linea,
                horizontal_lines=borde_linea,
                column_spacing=10,
                data_row_max_height=45,
                heading_row_height=40
            )
            elementos_finales = [ft.Container(content=tabla_ticket, padding=ft.Padding(left=0, top=10, right=0, bottom=10))]

            if t_pen > 0 or t_usd > 0:
                elementos_finales.append(ft.Divider(color=ft.colors.GREY_300))
                elementos_finales.append(ft.Row([ft.Text("Condición:", size=11, weight=ft.FontWeight.BOLD), ft.Text(str(cond_pago), size=11, weight=ft.FontWeight.BOLD, color=ft.colors.BLUE_800 if cond_pago == "Crédito" else ft.colors.BLACK)], alignment=ft.MainAxisAlignment.SPACE_BETWEEN))
                elementos_finales.append(ft.Row([ft.Text("Método de Pago:", size=11, weight=ft.FontWeight.BOLD), ft.Text(str(m_pago), size=11)], alignment=ft.MainAxisAlignment.SPACE_BETWEEN))

                if m_efec > 0:
                    elementos_finales.append(ft.Row([ft.Text("Efectivo:", size=11), ft.Text(f"S/ {m_efec:.2f}", size=11)], alignment=ft.MainAxisAlignment.SPACE_BETWEEN))
                if m_yape > 0:
                    elementos_finales.append(ft.Row([ft.Text("Yape:", size=11), ft.Text(f"S/ {m_yape:.2f}", size=11)], alignment=ft.MainAxisAlignment.SPACE_BETWEEN))
                if m_transf > 0:
                    elementos_finales.append(ft.Row([ft.Text("Transferencia:", size=11), ft.Text(f"S/ {m_transf:.2f}", size=11)], alignment=ft.MainAxisAlignment.SPACE_BETWEEN))
                if m_tarj > 0:
                    elementos_finales.append(ft.Row([ft.Text("Tarjeta:", size=11), ft.Text(f"S/ {m_tarj:.2f}", size=11)], alignment=ft.MainAxisAlignment.SPACE_BETWEEN))

                if es_contado_ticket and float(vuelto or 0.0) > 0:
                    elementos_finales.append(ft.Row([ft.Text("Vuelto:", size=12, weight=ft.FontWeight.BOLD), ft.Text(f"S/ {vuelto:.2f}", size=12, weight=ft.FontWeight.BOLD, color=ft.colors.RED)], alignment=ft.MainAxisAlignment.SPACE_BETWEEN))
            if t_usd > 0:
                leyenda_usd = f"Son: {monto_a_letras_moneda(t_usd, 'USD')}"
                elementos_finales.append(ft.Row([ft.Text("Total a pagar ($):", weight=ft.FontWeight.BOLD), ft.Text(f"{t_usd:.2f}", weight=ft.FontWeight.BOLD)], alignment=ft.MainAxisAlignment.END))
                elementos_finales.append(ft.Text(leyenda_usd, size=11, italic=True, text_align=ft.TextAlign.RIGHT, width=float("inf")))

            def cerrar_ticket(ev):
                self.page.close(dialogo_ticket)

            elementos_finales.append(ft.Divider(color=ft.colors.GREY_300))
            elementos_finales.append(
                ft.Text(
                    f"Tipo de cambio del día ({f_emision}): S/ {tc_mostrar:.2f}",
                    size=11,
                    italic=True,
                    color="#475569",
                    text_align=ft.TextAlign.CENTER
                )
            )

            dialogo_ticket = ft.AlertDialog(
                content=ft.Container(
                    width=380,
                    content=ft.Column([
                        ft.Text(str(c_nom_emp).upper(), size=18, weight=ft.FontWeight.BOLD, color=ft.colors.BLUE_900),
                        ft.Text("NOTA DE VENTA", size=14, weight=ft.FontWeight.BOLD),
                        ft.Text(codigo_ticket, size=14),
                        ft.Divider(color=ft.colors.GREY_300),
                        ft.Row([ft.Text(f"F. Emisión: {f_emision}", size=12)], alignment=ft.MainAxisAlignment.START),
                        ft.Row([ft.Text(f"H. Emisión: {h_emision}", size=12)], alignment=ft.MainAxisAlignment.START),
                        ft.Row([ft.Text(f"Vendedor: {str(vendedor).upper()}", size=12)], alignment=ft.MainAxisAlignment.START),
                        ft.Divider(color=ft.colors.GREY_300),
                        ft.Row([ft.Text(f"Cliente: {nombre_final}", size=12)], alignment=ft.MainAxisAlignment.START),
                        ft.Row([ft.Text(f"Doc: {dni_final}", size=12)], alignment=ft.MainAxisAlignment.START),
                        ft.Row([ft.Text(f"Dirección: {dir_final}", size=12)], alignment=ft.MainAxisAlignment.START),
                        ft.Row([ft.Text(f"Cel: {cel_final}", size=12)], alignment=ft.MainAxisAlignment.START),
                        ft.Divider(color=ft.colors.GREY_300),
                        *elementos_finales
                    ], tight=True, horizontal_alignment=ft.CrossAxisAlignment.CENTER, scroll=ft.ScrollMode.AUTO)
                ),
                actions=[
                    ft.ElevatedButton(
                        "Imprimir", icon=ft.icons.PRINT, bgcolor=ft.colors.BLUE, color=ft.colors.WHITE,
                        on_click=lambda ev, iv=id_venta_reciente, ct=codigo_ticket, tc_v=tc_mostrar, ab_p=abono_inicial_pen, ab_u=abono_inicial_usd, fv=f_venc_final, gm=gar_monto_final, gmon=gar_mon_final: exportar_ticket_pdf(
                            self.page, iv, ct, tipo_cambio=tc_v, abono_inicial_pen=ab_p, abono_inicial_usd=ab_u,
                            fecha_vencimiento=fv, garantia_monto=gm, garantia_moneda=gmon
                        )
                    ),
                    ft.ElevatedButton("Cerrar Ticket", bgcolor=ft.colors.BLACK, color=ft.colors.WHITE, on_click=cerrar_ticket)
                ]
            )

            self.page.open(dialogo_ticket)

        except Exception as ex:
            print(f"Error generando ticket: {ex}")
            self.page.open(ft.SnackBar(ft.Text("No se pudo generar la nota de venta.", color=ft.colors.WHITE), bgcolor=ft.colors.RED))
