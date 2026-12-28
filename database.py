import hashlib
import hmac
import logging
import os
import threading
import time
from datetime import date, datetime, timedelta, timezone
import mysql.connector
import mysql.connector.pooling
from contextlib import contextmanager

logger = logging.getLogger("likio.database")
if not logging.getLogger().handlers:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    )
logging.getLogger("mysql.connector").setLevel(logging.WARNING)

PBKDF2_ITERATIONS = 260000


def hash_password(plain: str) -> str:
    """Genera un hash seguro PBKDF2-HMAC-SHA256 con salt aleatorio de 16 bytes."""
    if plain is None:
        raise ValueError("La contraseña no puede ser nula.")
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", str(plain).encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${dk.hex()}"


def es_hash_sha256_legado(stored_hash: str) -> bool:
    """Detecta si un hash almacenado corresponde al formato legado SHA-256 (64 hex sin '$')."""
    s = str(stored_hash or "").strip()
    return len(s) == 64 and "$" not in s and all(c in "0123456789abcdefABCDEF" for c in s)


def verify_password(plain: str, stored_hash: str) -> bool:
    """Verifica contraseñas en formato PBKDF2-SHA256 o SHA-256 legado usando comparación en tiempo constante."""
    if plain is None or not stored_hash:
        return False
    s_hash = str(stored_hash).strip()
    plain_bytes = str(plain).encode("utf-8")

    if s_hash.startswith("pbkdf2_sha256$"):
        partes = s_hash.split("$")
        if len(partes) != 4:
            return False
        try:
            iteraciones = int(partes[1])
            salt = bytes.fromhex(partes[2])
            esperado_hex = partes[3].lower()
        except (ValueError, TypeError):
            return False
        if iteraciones <= 0 or not salt or not esperado_hex:
            return False
        calculado_hex = hashlib.pbkdf2_hmac("sha256", plain_bytes, salt, iteraciones).hex()
        return hmac.compare_digest(calculado_hex, esperado_hex)

    if es_hash_sha256_legado(s_hash):
        calculado_legado = hashlib.sha256(plain_bytes).hexdigest()
        return hmac.compare_digest(calculado_legado, s_hash.lower())

    return False

_RUTA_ENV = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
try:
    from dotenv import load_dotenv
    load_dotenv(_RUTA_ENV)
except ImportError:
    if os.path.exists(_RUTA_ENV):
        with open(_RUTA_ENV, "r", encoding="utf-8") as _f_env:
            for _lin in _f_env:
                _s = _lin.strip()
                if _s and not _s.startswith("#") and "=" in _s:
                    _k, _v = _s.split("=", 1)
                    os.environ.setdefault(_k.strip(), _v.strip().strip('"').strip("'"))

# ==============================================================================
# DETECCIÓN AUTOMÁTICA DE ENTORNO (Local vs Producción Railway, forzado opcional vía APP_ENV)
# ==============================================================================
_app_env = (os.getenv("APP_ENV") or "").strip().lower()
if _app_env == "local":
    MODO_LOCAL = True
elif _app_env in ("production", "prod"):
    MODO_LOCAL = False
else:
    if _app_env:
        logger.warning("Valor APP_ENV='%s' no reconocido (use 'local' o 'production'). Aplicando autodetección.", _app_env)
    _tiene_entorno_produccion = any(
        bool((os.getenv(_k) or "").strip())
        for _k in ("MYSQL_URL", "MYSQL_PUBLIC_URL", "RAILWAY_ENVIRONMENT", "MYSQLHOST")
    )
    MODO_LOCAL = not _tiene_entorno_produccion

if MODO_LOCAL:
    try:
        _port_local = int(os.getenv("LOCAL_DB_PORT") or 3306)
    except (ValueError, TypeError):
        _port_local = 3306
    DB_CONFIG = {
        "host": (os.getenv("LOCAL_DB_HOST") or "127.0.0.1").strip(),
        "user": (os.getenv("LOCAL_DB_USER") or "root").strip(),
        "password": os.getenv("LOCAL_DB_PASSWORD", ""),
        "database": (os.getenv("LOCAL_DB_NAME") or "likio_local").strip(),
        "port": _port_local
    }
    _ETIQUETA_BD = f"[BD ACTIVA] MODO LOCAL -> {DB_CONFIG['host']} / {DB_CONFIG['database']}"
else:
    _mysql_url = (os.getenv("MYSQL_URL") or os.getenv("MYSQL_PUBLIC_URL") or "").strip()
    if _mysql_url.startswith("mysql://"):
        from urllib.parse import urlparse, unquote
        _u = urlparse(_mysql_url)
        _db_name_url = (_u.path or "").lstrip("/")
        _faltantes_url = []
        if not _u.hostname:
            _faltantes_url.append("hostname en MYSQL_URL")
        if not _u.username:
            _faltantes_url.append("username en MYSQL_URL")
        if _u.password is None or _u.password == "":
            _faltantes_url.append("password en MYSQL_URL")
        if not _db_name_url:
            _faltantes_url.append("database en MYSQL_URL")
        if _faltantes_url:
            raise RuntimeError(
                "Configuración de producción incompleta en MYSQL_URL/MYSQL_PUBLIC_URL. Faltan: "
                + ", ".join(_faltantes_url)
            )
        DB_CONFIG = {
            "host": _u.hostname,
            "user": unquote(_u.username),
            "password": unquote(_u.password),
            "database": _db_name_url,
            "port": int(_u.port or 3306)
        }
    else:
        _host_prod = (os.getenv("MYSQLHOST") or os.getenv("DB_HOST") or "").strip()
        _user_prod = (os.getenv("MYSQLUSER") or os.getenv("DB_USER") or "").strip()
        _pass_prod = os.getenv("MYSQLPASSWORD") if os.getenv("MYSQLPASSWORD") not in (None, "") else os.getenv("DB_PASSWORD")
        _name_prod = (os.getenv("MYSQLDATABASE") or os.getenv("DB_NAME") or "").strip()
        _port_raw = (os.getenv("MYSQLPORT") or os.getenv("DB_PORT") or "").strip()

        _faltantes_prod = []
        if not _host_prod:
            _faltantes_prod.append("MYSQLHOST (o DB_HOST)")
        if not _user_prod:
            _faltantes_prod.append("MYSQLUSER (o DB_USER)")
        if _pass_prod is None or str(_pass_prod) == "":
            _faltantes_prod.append("MYSQLPASSWORD (o DB_PASSWORD)")
        if not _name_prod:
            _faltantes_prod.append("MYSQLDATABASE (o DB_NAME)")
        if not _port_raw:
            _faltantes_prod.append("MYSQLPORT (o DB_PORT)")
        if _faltantes_prod:
            raise RuntimeError(
                "Faltan variables de entorno obligatorias para MySQL en producción (o defina MYSQL_URL): "
                + ", ".join(_faltantes_prod)
            )
        try:
            _port_railway = int(_port_raw)
        except (ValueError, TypeError) as _exc_p:
            raise RuntimeError(f"Puerto MySQL inválido en MYSQLPORT/DB_PORT: '{_port_raw}'") from _exc_p

        DB_CONFIG = {
            "host": _host_prod,
            "user": _user_prod,
            "password": str(_pass_prod),
            "database": _name_prod,
            "port": _port_railway
        }
    _ETIQUETA_BD = f"[BD ACTIVA] PRODUCCIÓN -> Railway ({DB_CONFIG['host']}:{DB_CONFIG['port']} / {DB_CONFIG['database']})"

_pool_init_lock = threading.Lock()
try:
    pool_size = int(os.getenv("DB_POOL_SIZE", 20))
    db_pool = mysql.connector.pooling.MySQLConnectionPool(
        pool_name="licor_store_pool",
        pool_size=pool_size,
        pool_reset_session=True,
        **DB_CONFIG
    )
    print(_ETIQUETA_BD)
    print("[INFO] Pool de conexiones MySQL inicializado correctamente.")
except Exception as ex_pool:
    print(_ETIQUETA_BD)
    logger.warning("No se pudo inicializar el pool MySQL al importar (%s). Se reintentará bajo demanda.", ex_pool)
    db_pool = None


def _es_error_desconexion_mysql(exc: Exception) -> bool:
    errno = getattr(exc, "errno", None)
    if errno in (2006, 2013, 2055, 4031):
        return True
    msg = str(exc).lower()
    return any(
        tok in msg
        for tok in (
            "10054",
            "2006",
            "2013",
            "2055",
            "server has gone away",
            "lost connection",
            "connection reset",
            "forcibly closed",
            "not connected",
            "mysql connection not available",
        )
    )


def _configurar_zona_horaria(conn):
    """Fija la zona horaria de sesión a Perú (UTC-5) para CURRENT_TIMESTAMP y NOW()."""
    cur_tz = conn.cursor()
    try:
        cur_tz.execute("SET time_zone = '-05:00'")
    finally:
        cur_tz.close()


def _asegurar_conexion_viva(conn):
    """Fuerza reconexión MySQL únicamente tras un error de conexión perdida (ej. WinError 10054)."""
    cnx_int = getattr(conn, "_cnx", conn)
    if hasattr(cnx_int, "reconnect"):
        cnx_int.reconnect(attempts=2, delay=0)
    elif hasattr(conn, "reconnect"):
        conn.reconnect(attempts=2, delay=0)


class _CursorConReconexion:
    """Envuelve un cursor MySQL para reconectar solo si una consulta falla por conexión perdida."""
    __slots__ = ("_conn", "_cursor", "_permitir_reintento")

    def __init__(self, conn, cursor, permitir_reintento: bool = True):
        self._conn = conn
        self._cursor = cursor
        self._permitir_reintento = permitir_reintento

    def execute(self, *args, **kwargs):
        try:
            return self._cursor.execute(*args, **kwargs)
        except Exception as ex:
            if self._permitir_reintento and _es_error_desconexion_mysql(ex):
                try:
                    self._cursor.close()
                except Exception:
                    pass
                _asegurar_conexion_viva(self._conn)
                _configurar_zona_horaria(self._conn)
                self._cursor = self._conn.cursor(buffered=True)
                return self._cursor.execute(*args, **kwargs)
            raise

    def close(self):
        if self._cursor is not None:
            self._cursor.close()

    def __iter__(self):
        return iter(self._cursor)

    def __getattr__(self, name):
        return getattr(self._cursor, name)


def _cerrar_conexion_seguro(conn):
    if conn is None:
        return
    try:
        conn.close()
    except Exception:
        try:
            cnx_int = getattr(conn, "_cnx", None)
            if cnx_int is not None and hasattr(cnx_int, "reconnect"):
                cnx_int.reconnect(attempts=1, delay=0)
                conn.close()
        except Exception:
            pass


def conectar_db():
    global db_pool
    if db_pool is None:
        with _pool_init_lock:
            if db_pool is None:
                try:
                    _ps = int(os.getenv("DB_POOL_SIZE", 20))
                    db_pool = mysql.connector.pooling.MySQLConnectionPool(
                        pool_name="licor_store_pool",
                        pool_size=_ps,
                        pool_reset_session=True,
                        **DB_CONFIG
                    )
                except Exception as ex_init:
                    logger.error("Fallo crítico inicializando el pool de conexiones MySQL: %s", ex_init)
                    raise RuntimeError("No se pudo inicializar el pool de conexiones a MySQL.") from ex_init

    ultimo_error = None
    for _ in range(3):
        conn = None
        try:
            conn = db_pool.get_connection()
            _configurar_zona_horaria(conn)
            return conn
        except Exception as ex_conn:
            if conn is not None and _es_error_desconexion_mysql(ex_conn):
                try:
                    _asegurar_conexion_viva(conn)
                    _configurar_zona_horaria(conn)
                    return conn
                except Exception as ex_rec:
                    ultimo_error = ex_rec
                    _cerrar_conexion_seguro(conn)
            else:
                ultimo_error = ex_conn
                _cerrar_conexion_seguro(conn)

    if ultimo_error is not None and _es_error_desconexion_mysql(ultimo_error):
        try:
            conn_directa = mysql.connector.connect(**DB_CONFIG)
            _configurar_zona_horaria(conn_directa)
            return conn_directa
        except Exception as ex_dir:
            ultimo_error = ex_dir

    logger.error("Pool de conexiones MySQL agotado o no disponible tras 2 reintentos: %s", ultimo_error)
    raise RuntimeError(
        "El pool de conexiones a MySQL se encuentra agotado o temporalmente no disponible."
    ) from ultimo_error

@contextmanager
def obtener_cursor(commit=False):
    conn = conectar_db()
    cursor = None
    try:
        try:
            cursor_raw = conn.cursor(buffered=True)
        except Exception as ex_cur:
            if _es_error_desconexion_mysql(ex_cur):
                _asegurar_conexion_viva(conn)
                _configurar_zona_horaria(conn)
                cursor_raw = conn.cursor(buffered=True)
            else:
                raise
        cursor = _CursorConReconexion(conn, cursor_raw, permitir_reintento=not commit)
        yield cursor
        if commit:
            conn.commit()
    except Exception:
        if commit:
            try:
                conn.rollback()
            except Exception as ex_rollback:
                print(f"Error en rollback: {ex_rollback}")
        raise
    finally:
        if cursor is not None:
            try:
                cursor.close()
            except Exception:
                pass
        _cerrar_conexion_seguro(conn)

def inicializar_tablas():
    """
    Inicializa todas las tablas activas del sistema POS garantizando integridad referencial,
    índices de rendimiento y sembrado inicial de datos para despliegues locales o en Railway.
    (No ejecuta DROP COLUMN ni DROP TABLE sobre bases de datos existentes).
    """
    try:
        with obtener_cursor(commit=True) as cursor:
            # 1. TABLA: CONFIGURACION (Datos del Negocio)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS configuracion (
                    id INT PRIMARY KEY DEFAULT 1,
                    nombre_negocio VARCHAR(200) NOT NULL DEFAULT '',
                    ruc VARCHAR(20) DEFAULT '',
                    direccion VARCHAR(255) DEFAULT '',
                    referencia VARCHAR(255) DEFAULT '',
                    telefono VARCHAR(50) DEFAULT '',
                    mensaje_ticket TEXT,
                    actualizado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
            """)
            for sql_alter_conf in (
                "ALTER TABLE configuracion ADD COLUMN referencia VARCHAR(255) DEFAULT ''",
                "ALTER TABLE configuracion ADD COLUMN tipo_cambio DECIMAL(10,3) DEFAULT 3.750",
            ):
                try:
                    cursor.execute(sql_alter_conf)
                except Exception:
                    pass
            cursor.execute("""
                INSERT INTO configuracion (id, nombre_negocio, ruc, direccion, referencia, telefono, mensaje_ticket)
                VALUES (1, '', '20000000001', 'Av. Principal 123', '', '999999999', '¡Gracias por su preferencia!')
                ON DUPLICATE KEY UPDATE id=id;
            """)

            # 2. TABLA: USUARIOS (Control de Acceso y Roles)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS usuarios (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    nombre VARCHAR(100) NOT NULL,
                    email VARCHAR(150) NOT NULL UNIQUE,
                    password_hash VARCHAR(255) NOT NULL,
                    rol VARCHAR(50) NOT NULL DEFAULT 'vendedor',
                    creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
            """)
            cursor.execute("SELECT COUNT(*) FROM usuarios")
            if cursor.fetchone()[0] == 0:
                admin_default_pw = (os.getenv("ADMIN_DEFAULT_PASSWORD") or "").strip()
                if not admin_default_pw:
                    admin_default_pw = "admin"
                    logger.warning(
                        "[SEGURIDAD] ADMIN_DEFAULT_PASSWORD no está configurada en .env. "
                        "Se creó el usuario inicial admin@admin.com con clave temporal; cámbiela inmediatamente."
                    )
                admin_pass_hash = hash_password(admin_default_pw)
                cursor.execute("""
                    INSERT INTO usuarios (nombre, email, password_hash, rol)
                    VALUES ('Administrador', 'admin@admin.com', %s, 'admin')
                """, (admin_pass_hash,))
                logger.info("Usuario administrador inicial creado correctamente (admin@admin.com).")

            # 3. TABLA: CATEGORIAS
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS categorias (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    nombre VARCHAR(100) NOT NULL UNIQUE,
                    color_hex VARCHAR(20) DEFAULT '#64748B'
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
            """)

            # 4. TABLA: CLIENTES (CRM Flexible Multimodal sin DNI obligatorio)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS clientes (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    tipo_documento VARCHAR(20) NULL DEFAULT NULL,
                    numero_documento VARCHAR(30) NULL DEFAULT NULL,
                    nombre_razon_social VARCHAR(200) NOT NULL DEFAULT 'VARIOS',
                    celular VARCHAR(30) DEFAULT '',
                    direccion VARCHAR(255) DEFAULT 'Tacna',
                    creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_cli_doc (numero_documento),
                    INDEX idx_cli_nombre (nombre_razon_social)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
            """)
            for sql_cli_col in (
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
                    cursor.execute(sql_cli_col)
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

            # 5. TABLA: PRODUCTOS (Esquema Simplificado Unidad/Empaque + Grupo Surtido)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS productos (
                    id_producto INT AUTO_INCREMENT PRIMARY KEY,
                    nombre VARCHAR(255) NOT NULL,
                    presentacion VARCHAR(100) DEFAULT 'UNIDAD',
                    categoria VARCHAR(100) DEFAULT 'LICOR',
                    grupo_surtido VARCHAR(100) DEFAULT '',
                    stock INT NOT NULL DEFAULT 0,
                    codigo_barras VARCHAR(100) DEFAULT '',
                    codigo_producto VARCHAR(100) DEFAULT '',
                    orden INT NOT NULL DEFAULT 0,
                    costo_uni_pen DECIMAL(12,4) NULL DEFAULT 0.0000,
                    costo_uni_usd DECIMAL(12,4) NULL DEFAULT 0.0000,
                    costo_caja_pen DECIMAL(10,2) NOT NULL DEFAULT 0.00,
                    costo_caja_usd DECIMAL(10,2) NOT NULL DEFAULT 0.00,
                    precio_uni_pen DECIMAL(10,2) NOT NULL DEFAULT 0.00,
                    precio_uni_usd DECIMAL(10,2) NOT NULL DEFAULT 0.00,
                    precio_caja_pen DECIMAL(10,2) NOT NULL DEFAULT 0.00,
                    precio_caja_usd DECIMAL(10,2) NOT NULL DEFAULT 0.00,
                    calc_empaque VARCHAR(80) NULL DEFAULT NULL,
                    calc_unidades INT NULL DEFAULT NULL,
                    calc_moneda VARCHAR(10) NULL DEFAULT NULL,
                    calc_costo_empaque DECIMAL(10,4) NULL DEFAULT NULL,
                    creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_prod_nombre (nombre),
                    INDEX idx_prod_codigo (codigo_barras),
                    INDEX idx_prod_sku (codigo_producto),
                    INDEX idx_prod_orden (orden),
                    INDEX idx_prod_categoria (categoria)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
            """)
            for sql_alter_prod in (
                "ALTER TABLE productos ADD COLUMN grupo_surtido VARCHAR(100) DEFAULT ''",
                "ALTER TABLE productos ADD COLUMN codigo_barras VARCHAR(100) DEFAULT ''",
                "ALTER TABLE productos ADD COLUMN codigo_producto VARCHAR(100) DEFAULT ''",
                "ALTER TABLE productos ADD COLUMN orden INT DEFAULT 0"
            ):
                try:
                    cursor.execute(sql_alter_prod)
                except Exception:
                    pass
            asegurar_columnas_calculadora_productos(cursor)
            asegurar_precision_costos_unitarios_productos(cursor)

            try:
                cursor.execute("SELECT COUNT(*) FROM productos WHERE orden = 0")
                if cursor.fetchone()[0] > 0:
                    cursor.execute("SELECT COALESCE(MAX(orden), 0) FROM productos")
                    max_ord = int(cursor.fetchone()[0] or 0)
                    cursor.execute(
                        """UPDATE productos p
                           JOIN (
                               SELECT id_producto,
                                      ROW_NUMBER() OVER (ORDER BY id_producto ASC) AS rn
                               FROM productos
                               WHERE orden = 0
                           ) seq ON p.id_producto = seq.id_producto
                           SET p.orden = %s + seq.rn""",
                        (max_ord,)
                    )
            except Exception as ex_ord:
                logger.warning("[AVISO] No se pudo normalizar productos con orden = 0: %s", ex_ord)

            # 6. TABLA: PRODUCTO_EMPAQUES (Empaques Dinámicos Personalizados)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS producto_empaques (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    id_producto INT NOT NULL,
                    nombre_empaque VARCHAR(100) NOT NULL,
                    unidades_contenidas INT NOT NULL DEFAULT 1,
                    precio_venta_soles DECIMAL(10,2) NOT NULL DEFAULT 0.00,
                    precio_venta_dolares DECIMAL(10,2) NOT NULL DEFAULT 0.00,
                    INDEX idx_pe_producto (id_producto)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
            """)

            # 7. TABLAS: ALMACENES Y TRASLADOS (Inventario Multisede)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS almacenes (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    nombre VARCHAR(120) NOT NULL,
                    direccion VARCHAR(255) DEFAULT 'Tacna',
                    tipo VARCHAR(50) DEFAULT 'Principal'
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS traslados (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    codigo_lote VARCHAR(50) DEFAULT NULL,
                    id_producto INT NOT NULL,
                    id_almacen_origen INT NOT NULL,
                    id_almacen_destino INT NOT NULL,
                    cantidad INT NOT NULL DEFAULT 1,
                    estado VARCHAR(30) NOT NULL DEFAULT 'EN TRANSITO',
                    observacion VARCHAR(255) DEFAULT '',
                    fecha_salida DATETIME NOT NULL,
                    fecha_recepcion DATETIME NULL,
                    INDEX idx_tras_prod (id_producto),
                    INDEX idx_tras_estado (estado)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
            """)
            for sql_alter_tras in (
                "ALTER TABLE traslados ADD COLUMN codigo_lote VARCHAR(50) DEFAULT NULL",
                "ALTER TABLE traslados ADD COLUMN observacion VARCHAR(255) DEFAULT ''"
            ):
                try:
                    cursor.execute(sql_alter_tras)
                except Exception:
                    pass

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS traslados_cabecera (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    codigo_lote VARCHAR(50) NOT NULL UNIQUE,
                    id_almacen_origen INT NOT NULL,
                    id_almacen_destino INT NOT NULL,
                    total_items INT NOT NULL DEFAULT 1,
                    total_unidades INT NOT NULL DEFAULT 0,
                    estado VARCHAR(30) NOT NULL DEFAULT 'EN TRANSITO',
                    observaciones VARCHAR(255) DEFAULT '',
                    fecha_salida DATETIME NOT NULL,
                    fecha_recepcion DATETIME NULL,
                    INDEX idx_lote_estado (estado),
                    INDEX idx_lote_codigo (codigo_lote)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
            """)

            # 8. TABLAS: PROVEEDORES, COMPRAS Y LOTES_INGRESO
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS proveedores (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    ruc VARCHAR(20) NOT NULL,
                    razon_social VARCHAR(200) NOT NULL,
                    telefono VARCHAR(50) DEFAULT '',
                    direccion VARCHAR(255) DEFAULT ''
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS compras (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    id_proveedor INT NOT NULL,
                    fecha_compra DATETIME NOT NULL,
                    tipo_comprobante VARCHAR(50) DEFAULT 'Factura',
                    numero_comprobante VARCHAR(60) DEFAULT '',
                    estado_pago VARCHAR(30) DEFAULT 'PAGADO',
                    condicion_inicial VARCHAR(20) DEFAULT NULL,
                    total_compra DECIMAL(12,2) NOT NULL DEFAULT 0.00,
                    total_pen DECIMAL(12,2) NOT NULL DEFAULT 0.00,
                    total_usd DECIMAL(12,2) NOT NULL DEFAULT 0.00,
                    monto_pagado_pen DECIMAL(12,2) NOT NULL DEFAULT 0.00,
                    monto_pagado_usd DECIMAL(12,2) NOT NULL DEFAULT 0.00,
                    moneda VARCHAR(10) DEFAULT 'USD',
                    almacen_destino VARCHAR(120) DEFAULT 'Almacén Principal',
                    INDEX idx_comp_fecha (fecha_compra),
                    INDEX idx_comp_estado_fecha (estado_pago, fecha_compra),
                    INDEX idx_comp_proveedor (id_proveedor)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS lotes_ingreso (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    id_compra INT NOT NULL,
                    id_producto INT NOT NULL,
                    cantidad_cajas INT NOT NULL DEFAULT 1,
                    unidades_por_caja INT NOT NULL DEFAULT 1,
                    cantidad_total_unidades INT NOT NULL DEFAULT 1,
                    stock_restante INT NOT NULL DEFAULT 1,
                    precio_compra_caja DECIMAL(12,2) NOT NULL DEFAULT 0.00,
                    costo_unitario DECIMAL(12,4) NOT NULL DEFAULT 0.0000,
                    moneda VARCHAR(10) DEFAULT 'PEN',
                    INDEX idx_lote_prod (id_producto),
                    INDEX idx_lote_compra (id_compra)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
            """)
            asegurar_esquema_compras_credito(cursor)
            for idx_name, idx_cols in (
                ("idx_comp_estado_fecha", "(estado_pago, fecha_compra)"),
                ("idx_comp_proveedor", "(id_proveedor)"),
            ):
                try:
                    cursor.execute(
                        """SELECT 1
                           FROM information_schema.STATISTICS
                           WHERE TABLE_SCHEMA = DATABASE()
                             AND TABLE_NAME = 'compras'
                             AND INDEX_NAME = %s
                           LIMIT 1""",
                        (idx_name,),
                    )
                    if not cursor.fetchone():
                        cursor.execute(f"ALTER TABLE compras ADD INDEX {idx_name} {idx_cols}")
                except Exception as ex_idx_comp:
                    logger.warning(
                        "[AVISO] No se pudo verificar/crear %s en compras: %s",
                        idx_name,
                        ex_idx_comp,
                    )

            # 9. TABLA: VENTAS (Cabecera de Transacciones y Finanzas)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS ventas (
                    id_venta INT AUTO_INCREMENT PRIMARY KEY,
                    id_cliente INT NULL DEFAULT NULL,
                    codigo_ticket VARCHAR(50) NOT NULL,
                    fecha_emision DATE NOT NULL,
                    hora_emision TIME NOT NULL,
                    vendedor VARCHAR(100) DEFAULT 'Admin',
                    cliente_nombre VARCHAR(150) DEFAULT 'VARIOS',
                    cliente_dni VARCHAR(20) DEFAULT '',
                    cliente_direccion VARCHAR(255) DEFAULT 'Tacna',
                    total_pen DECIMAL(10,2) NOT NULL DEFAULT 0.00,
                    total_usd DECIMAL(10,2) NOT NULL DEFAULT 0.00,
                    observaciones TEXT,
                    condicion_pago VARCHAR(50) DEFAULT 'Contado',
                    metodo_pago VARCHAR(50) DEFAULT 'Efectivo',
                    monto_efectivo DECIMAL(10,2) DEFAULT 0.00,
                    monto_yape DECIMAL(10,2) DEFAULT 0.00,
                    monto_plin DECIMAL(10,2) DEFAULT 0.00,
                    monto_tarjeta DECIMAL(10,2) DEFAULT 0.00,
                    monto_transferencia DECIMAL(10,2) DEFAULT 0.00,
                    monto_dolares DECIMAL(10,2) DEFAULT 0.00,
                    vuelto DECIMAL(10,2) DEFAULT 0.00,
                    utilidad_pen DECIMAL(10,2) DEFAULT 0.00,
                    utilidad_usd DECIMAL(10,2) DEFAULT 0.00,
                    moneda VARCHAR(20) DEFAULT 'Soles',
                    tipo_cambio DECIMAL(10,3) DEFAULT 3.750,
                    garantia_adelanto DECIMAL(10,2) DEFAULT 0.00,
                    estado VARCHAR(50) DEFAULT 'Completada',
                    creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_ventas_fecha (fecha_emision),
                    INDEX idx_ventas_ticket (codigo_ticket),
                    INDEX idx_ventas_estado (estado),
                    INDEX idx_ventas_credito_estado (condicion_pago, estado, fecha_emision),
                    INDEX idx_ventas_cliente (id_cliente)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
            """)
            for sql_fk_drop in (
                "ALTER TABLE ventas DROP FOREIGN KEY fk_venta_cliente",
                "ALTER TABLE proformas DROP FOREIGN KEY proformas_ibfk_1",
            ):
                try:
                    cursor.execute(sql_fk_drop)
                except Exception:
                    pass
            for sql_alter_ventas in (
                "ALTER TABLE ventas ADD COLUMN id_cliente INT NULL DEFAULT NULL",
                "ALTER TABLE ventas MODIFY COLUMN id_cliente INT NULL DEFAULT NULL",
                "ALTER TABLE ventas ADD COLUMN monto_transferencia DECIMAL(10,2) DEFAULT 0.00",
                "ALTER TABLE ventas ADD COLUMN monto_dolares DECIMAL(10,2) DEFAULT 0.00",
                "ALTER TABLE ventas ADD COLUMN moneda VARCHAR(20) DEFAULT 'Soles'",
                "ALTER TABLE ventas ADD COLUMN tipo_cambio DECIMAL(10,3) DEFAULT 3.750",
                "ALTER TABLE ventas ADD COLUMN garantia_adelanto DECIMAL(10,2) DEFAULT 0.00",
                "ALTER TABLE ventas ADD COLUMN fecha_vencimiento DATE DEFAULT NULL",
                "ALTER TABLE ventas ADD COLUMN garantia_moneda VARCHAR(5) DEFAULT 'PEN'",
                "ALTER TABLE ventas ADD COLUMN garantia_estado VARCHAR(20) DEFAULT 'NINGUNA'",
                "ALTER TABLE ventas ADD COLUMN garantia_fecha_devolucion DATETIME DEFAULT NULL"
            ):
                try:
                    cursor.execute(sql_alter_ventas)
                except Exception:
                    pass

            # Índice UNIQUE seguro sobre ventas(codigo_ticket) si no existe y no hay duplicados históricos
            try:
                cursor.execute(
                    "SHOW INDEX FROM ventas WHERE Column_name = 'codigo_ticket' AND Non_unique = 0"
                )
                idx_unico_ticket = cursor.fetchone()
                if not idx_unico_ticket:
                    cursor.execute(
                        """SELECT codigo_ticket, COUNT(*)
                           FROM ventas
                           GROUP BY codigo_ticket
                           HAVING COUNT(*) > 1
                           LIMIT 1"""
                    )
                    dup_ticket = cursor.fetchone()
                    if dup_ticket:
                        logger.warning(
                            "[AVISO] No se creó índice UNIQUE en ventas(codigo_ticket) porque existen duplicados históricos (ej. '%s', %s filas).",
                            dup_ticket[0],
                            dup_ticket[1]
                        )
                    else:
                        cursor.execute(
                            "ALTER TABLE ventas ADD UNIQUE INDEX uq_ventas_codigo_ticket (codigo_ticket)"
                        )
            except Exception as ex_idx_ticket:
                logger.warning(
                    "[AVISO] No se pudo verificar/crear índice UNIQUE en ventas(codigo_ticket): %s",
                    ex_idx_ticket
                )

            # Índices idempotentes sobre ventas(condicion_pago, estado, fecha_emision) y ventas(id_cliente)
            for idx_name, idx_cols in (
                ("idx_ventas_credito_estado", "(condicion_pago, estado, fecha_emision)"),
                ("idx_ventas_cliente", "(id_cliente)"),
            ):
                try:
                    cursor.execute(
                        """SELECT 1
                           FROM information_schema.STATISTICS
                           WHERE TABLE_SCHEMA = DATABASE()
                             AND TABLE_NAME = 'ventas'
                             AND INDEX_NAME = %s
                           LIMIT 1""",
                        (idx_name,),
                    )
                    if not cursor.fetchone():
                        cursor.execute(f"ALTER TABLE ventas ADD INDEX {idx_name} {idx_cols}")
                except Exception as ex_idx_v:
                    logger.warning(
                        "[AVISO] No se pudo verificar/crear %s en ventas: %s",
                        idx_name,
                        ex_idx_v,
                    )

            # 10. TABLA: DETALLES_VENTA (Ítems Vendidos con Llaves Foráneas)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS detalles_venta (
                    id_detalle INT AUTO_INCREMENT PRIMARY KEY,
                    id_venta INT NOT NULL,
                    id_producto INT NOT NULL,
                    tipo_empaque VARCHAR(50) DEFAULT 'Unidad',
                    cantidad INT NOT NULL DEFAULT 1,
                    unidades_contenidas INT NULL DEFAULT 1,
                    precio_unitario DECIMAL(10,2) NOT NULL DEFAULT 0.00,
                    subtotal_pen DECIMAL(10,2) NOT NULL DEFAULT 0.00,
                    subtotal_usd DECIMAL(10,2) NOT NULL DEFAULT 0.00,
                    costo_unitario_pen DECIMAL(10,2) DEFAULT 0.00,
                    costo_unitario_usd DECIMAL(10,2) DEFAULT 0.00,
                    FOREIGN KEY (id_venta) REFERENCES ventas(id_venta) ON DELETE CASCADE,
                    FOREIGN KEY (id_producto) REFERENCES productos(id_producto) ON DELETE RESTRICT,
                    INDEX idx_det_venta (id_venta),
                    INDEX idx_det_producto (id_producto)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
            """)
            for sql_alter_det in (
                "ALTER TABLE detalles_venta ADD COLUMN tipo_cambio_aplicado DECIMAL(10,3) DEFAULT NULL",
                "ALTER TABLE detalle_ventas ADD COLUMN tipo_cambio_aplicado DECIMAL(10,3) DEFAULT NULL"
            ):
                try:
                    cursor.execute(sql_alter_det)
                except Exception:
                    pass
            try:
                cursor.execute(
                    """SELECT 1
                       FROM information_schema.COLUMNS
                       WHERE TABLE_SCHEMA = DATABASE()
                         AND TABLE_NAME = 'detalles_venta'
                         AND COLUMN_NAME = 'unidades_contenidas'
                       LIMIT 1"""
                )
                if not cursor.fetchone():
                    cursor.execute(
                        "ALTER TABLE detalles_venta ADD COLUMN unidades_contenidas INT NULL DEFAULT 1"
                    )
            except Exception as ex_col_det:
                logger.warning(
                    "[AVISO] No se pudo verificar/agregar unidades_contenidas en detalles_venta: %s",
                    ex_col_det,
                )

            # 11. TABLAS: PROFORMAS Y DETALLE_PROFORMAS
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS proformas (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    id_cliente INT NULL DEFAULT NULL,
                    fecha_emision DATE NOT NULL,
                    fecha_vencimiento DATE NULL DEFAULT NULL,
                    dias_vigencia INT NOT NULL DEFAULT 7,
                    total DECIMAL(12,2) NOT NULL DEFAULT 0.00,
                    total_pen DECIMAL(12,2) NULL DEFAULT NULL,
                    total_usd DECIMAL(12,2) NULL DEFAULT NULL,
                    moneda VARCHAR(10) DEFAULT 'PEN',
                    estado VARCHAR(20) DEFAULT 'Activa',
                    id_venta_convertida INT NULL DEFAULT NULL,
                    cliente_nombre VARCHAR(200) NULL DEFAULT NULL,
                    cliente_dni VARCHAR(20) NULL DEFAULT NULL,
                    cliente_celular VARCHAR(30) NULL DEFAULT NULL,
                    cliente_direccion VARCHAR(255) NULL DEFAULT NULL,
                    tipo_cambio DECIMAL(10,3) DEFAULT 3.750,
                    creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_proformas_estado_venc (estado, fecha_vencimiento)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
            """)
            for sql_alter_prof in (
                "ALTER TABLE proformas MODIFY COLUMN id_cliente INT NULL DEFAULT NULL",
                "ALTER TABLE proformas ADD COLUMN tipo_cambio DECIMAL(10,3) DEFAULT 3.750",
                "ALTER TABLE proformas ADD COLUMN fecha_vencimiento DATE NULL DEFAULT NULL",
                "ALTER TABLE proformas ADD COLUMN dias_vigencia INT DEFAULT 7",
                "ALTER TABLE proformas ADD COLUMN estado VARCHAR(20) DEFAULT 'Activa'",
                "ALTER TABLE proformas MODIFY COLUMN estado VARCHAR(20) DEFAULT 'Activa'",
                "ALTER TABLE proformas ADD COLUMN id_venta_convertida INT NULL DEFAULT NULL",
                "ALTER TABLE proformas ADD COLUMN cliente_nombre VARCHAR(200) NULL DEFAULT NULL",
                "ALTER TABLE proformas ADD COLUMN cliente_dni VARCHAR(20) NULL DEFAULT NULL",
                "ALTER TABLE proformas ADD COLUMN cliente_celular VARCHAR(30) NULL DEFAULT NULL",
                "ALTER TABLE proformas ADD COLUMN cliente_direccion VARCHAR(255) NULL DEFAULT NULL",
                "ALTER TABLE proformas ADD COLUMN total_pen DECIMAL(12,2) NULL DEFAULT NULL",
                "ALTER TABLE proformas ADD COLUMN total_usd DECIMAL(12,2) NULL DEFAULT NULL",
                "ALTER TABLE proformas ADD COLUMN moneda VARCHAR(10) DEFAULT 'PEN'",
            ):
                try:
                    cursor.execute(sql_alter_prof)
                except Exception:
                    pass

            try:
                cursor.execute(
                    """UPDATE proformas
                       SET fecha_vencimiento = DATE_ADD(fecha_emision, INTERVAL COALESCE(dias_vigencia, 7) DAY)
                       WHERE fecha_vencimiento IS NULL AND fecha_emision IS NOT NULL"""
                )
                cursor.execute(
                    """UPDATE proformas
                       SET estado = 'Activa'
                       WHERE estado IS NULL OR TRIM(estado) IN ('', 'Pendiente')"""
                )
            except Exception as ex_mig_pf:
                logger.warning("[AVISO] No se pudo normalizar vigencia/estado histórico de proformas: %s", ex_mig_pf)

            try:
                cursor.execute(
                    """SELECT 1
                       FROM information_schema.STATISTICS
                       WHERE TABLE_SCHEMA = DATABASE()
                         AND TABLE_NAME = 'proformas'
                         AND INDEX_NAME = 'idx_proformas_estado_venc'
                       LIMIT 1"""
                )
                if not cursor.fetchone():
                    cursor.execute(
                        "ALTER TABLE proformas ADD INDEX idx_proformas_estado_venc (estado, fecha_vencimiento)"
                    )
            except Exception as ex_idx_pf:
                logger.warning("[AVISO] No se pudo verificar/crear idx_proformas_estado_venc: %s", ex_idx_pf)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS detalle_proformas (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    id_proforma INT NOT NULL,
                    id_producto INT NOT NULL,
                    tipo_empaque VARCHAR(60) DEFAULT 'Unidad',
                    unidades_contenidas INT NOT NULL DEFAULT 1,
                    moneda VARCHAR(10) DEFAULT 'PEN',
                    cantidad INT NOT NULL DEFAULT 1,
                    precio_unitario DECIMAL(10,2) NOT NULL DEFAULT 0.00,
                    subtotal DECIMAL(12,2) NOT NULL DEFAULT 0.00,
                    subtotal_pen DECIMAL(12,2) NULL DEFAULT NULL,
                    subtotal_usd DECIMAL(12,2) NULL DEFAULT NULL,
                    INDEX idx_det_prof (id_proforma)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
            """)
            for sql_alter_dp in (
                "ALTER TABLE detalle_proformas ADD COLUMN tipo_empaque VARCHAR(60) DEFAULT 'Unidad'",
                "ALTER TABLE detalle_proformas ADD COLUMN unidades_contenidas INT NOT NULL DEFAULT 1",
                "ALTER TABLE detalle_proformas ADD COLUMN moneda VARCHAR(10) DEFAULT 'PEN'",
                "ALTER TABLE detalle_proformas ADD COLUMN subtotal_pen DECIMAL(12,2) NULL DEFAULT NULL",
                "ALTER TABLE detalle_proformas ADD COLUMN subtotal_usd DECIMAL(12,2) NULL DEFAULT NULL",
            ):
                try:
                    cursor.execute(sql_alter_dp)
                except Exception:
                    pass

            # 12. TABLA: GASTOS (Egresos de Caja y Operativos)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS gastos (
                    id_gasto INT AUTO_INCREMENT PRIMARY KEY,
                    fecha DATE NOT NULL,
                    hora TIME NOT NULL,
                    concepto VARCHAR(255) NOT NULL,
                    monto DECIMAL(10,2) NOT NULL,
                    categoria VARCHAR(100) DEFAULT 'General',
                    usuario VARCHAR(100) DEFAULT 'Admin',
                    comprobante VARCHAR(100) DEFAULT '',
                    creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_gastos_fecha (fecha)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
            """)

            # 13. TABLA: PAGOS_CREDITO (Abonos a Ventas al Crédito)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS pagos_credito (
                    id_pago INT AUTO_INCREMENT PRIMARY KEY,
                    id_venta INT NOT NULL,
                    fecha DATE NOT NULL,
                    hora TIME NOT NULL,
                    monto DECIMAL(10,2) NOT NULL,
                    metodo_pago VARCHAR(50) DEFAULT 'Efectivo',
                    usuario VARCHAR(100) DEFAULT 'Admin',
                    observaciones VARCHAR(255) DEFAULT '',
                    creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (id_venta) REFERENCES ventas(id_venta) ON DELETE CASCADE,
                    INDEX idx_pagos_venta (id_venta),
                    INDEX idx_pagos_fecha (fecha),
                    INDEX idx_pagos_credito_venta (id_venta, metodo_pago)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
            """)
            # Índice compuesto idempotente sobre pagos_credito(id_venta, metodo_pago)
            try:
                cursor.execute(
                    """SELECT 1
                       FROM information_schema.STATISTICS
                       WHERE TABLE_SCHEMA = DATABASE()
                         AND TABLE_NAME = 'pagos_credito'
                         AND INDEX_NAME = 'idx_pagos_credito_venta'
                       LIMIT 1"""
                )
                if not cursor.fetchone():
                    cursor.execute(
                        "ALTER TABLE pagos_credito ADD INDEX idx_pagos_credito_venta (id_venta, metodo_pago)"
                    )
            except Exception as ex_idx_pagos:
                logger.warning(
                    "[AVISO] No se pudo verificar/crear idx_pagos_credito_venta: %s",
                    ex_idx_pagos
                )

            # 14. TABLA: CIERRES_CAJA (Turnos, Aperturas, Arqueos y Cuadres Diarios)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS cierres_caja (
                    id_cierre INT AUTO_INCREMENT PRIMARY KEY,
                    fecha DATE NOT NULL,
                    hora TIME NOT NULL,
                    usuario VARCHAR(100) NOT NULL,
                    monto_apertura DECIMAL(10,2) DEFAULT 0.00,
                    total_ventas_efectivo DECIMAL(10,2) DEFAULT 0.00,
                    total_ventas_yape DECIMAL(10,2) DEFAULT 0.00,
                    total_ventas_transferencia DECIMAL(10,2) DEFAULT 0.00,
                    total_ventas_tarjeta DECIMAL(10,2) DEFAULT 0.00,
                    total_ventas_dolares DECIMAL(10,2) DEFAULT 0.00,
                    total_abonos_cobrados DECIMAL(10,2) DEFAULT 0.00,
                    total_gastos DECIMAL(10,2) DEFAULT 0.00,
                    garantias_recibidas DECIMAL(10,2) DEFAULT 0.00,
                    garantias_devueltas DECIMAL(10,2) DEFAULT 0.00,
                    efectivo_esperado DECIMAL(10,2) DEFAULT 0.00,
                    efectivo_real_conteo DECIMAL(10,2) DEFAULT 0.00,
                    diferencia DECIMAL(10,2) DEFAULT 0.00,
                    estado_cuadre VARCHAR(50) DEFAULT 'Exacto',
                    observaciones TEXT,
                    estado VARCHAR(20) NOT NULL DEFAULT 'CERRADO',
                    hora_apertura VARCHAR(20) DEFAULT NULL,
                    hora_cierre VARCHAR(20) DEFAULT NULL,
                    tipo_cambio_apertura DECIMAL(10,3) DEFAULT NULL,
                    id_usuario_apertura INT NULL DEFAULT NULL,
                    id_usuario_cierre INT NULL DEFAULT NULL,
                    creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_cierres_fecha (fecha),
                    INDEX idx_cierres_estado (estado)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
            """)
            _asegurar_columnas_turno_caja(cursor)

            # 15. TABLA: HISTORIAL_INGRESOS (Kardex Físico de Mercadería)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS historial_ingresos (
                    id_ingreso INT AUTO_INCREMENT PRIMARY KEY,
                    id_producto INT NOT NULL,
                    cantidad INT NOT NULL,
                    destino VARCHAR(150) DEFAULT 'Inventario',
                    comentarios TEXT,
                    fecha_ingreso DATETIME NOT NULL,
                    FOREIGN KEY (id_producto) REFERENCES productos(id_producto) ON DELETE RESTRICT,
                    INDEX idx_hist_producto (id_producto),
                    INDEX idx_hist_fecha (fecha_ingreso)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
            """)

            # 16. TABLA: CONTROL_SUSCRIPCION (Control de Pagos Mensuales / Proveedor)
            _asegurar_tabla_control_suscripcion(cursor)

            print("[INFO] Esquema de Base de Datos verificado e inicializado correctamente.")
    except Exception as ex:
        print(f"[ERROR CRÍTICO] Fallo al inicializar tablas en MySQL: {ex}")


def asegurar_columnas_calculadora_productos(cursor=None):
    """
    Agrega de forma idempotente las columnas opcionales de persistencia de la
    calculadora de costos en `productos`, verificando `INFORMATION_SCHEMA.COLUMNS`.
    """
    columnas_calc = (
        ("calc_empaque", "VARCHAR(80) NULL"),
        ("calc_unidades", "INT NULL"),
        ("calc_moneda", "VARCHAR(10) NULL"),
        ("calc_costo_empaque", "DECIMAL(10,4) NULL"),
    )

    def _migrar_en_cursor(cur):
        cur.execute(
            """SELECT COLUMN_NAME
               FROM INFORMATION_SCHEMA.COLUMNS
               WHERE TABLE_SCHEMA = DATABASE()
                 AND TABLE_NAME = 'productos'"""
        )
        existentes = {str(fila[0]).lower() for fila in cur.fetchall() if fila and fila[0]}
        for col_nombre, col_def in columnas_calc:
            if col_nombre.lower() not in existentes:
                cur.execute(f"ALTER TABLE productos ADD COLUMN {col_nombre} {col_def}")

    try:
        if cursor is not None:
            _migrar_en_cursor(cursor)
        else:
            with obtener_cursor(commit=True) as cur_mig:
                _migrar_en_cursor(cur_mig)
    except Exception as ex_calc_col:
        logger.warning(
            "[AVISO] No se pudieron verificar/crear columnas de calculadora en productos: %s",
            ex_calc_col
        )


def asegurar_precision_costos_unitarios_productos(cursor=None):
    """
    Migración segura e idempotente: verifica en `INFORMATION_SCHEMA.COLUMNS` la escala
    decimal de las columnas de costo unitario existentes en `productos` y las amplía a
    `DECIMAL(12,4)` cuando `NUMERIC_SCALE < 4` para evitar truncado a 2 decimales.
    """
    columnas_objetivo = ("costo", "costo_usd", "costo_uni_pen", "costo_uni_usd")

    def _migrar_en_cursor(cur):
        cur.execute(
            """SELECT COLUMN_NAME, NUMERIC_SCALE
               FROM INFORMATION_SCHEMA.COLUMNS
               WHERE TABLE_SCHEMA = DATABASE()
                 AND TABLE_NAME = 'productos'
                 AND LOWER(COLUMN_NAME) IN ('costo', 'costo_usd', 'costo_uni_pen', 'costo_uni_usd')"""
        )
        cols_escala = {
            str(fila[0]).lower(): fila[1]
            for fila in cur.fetchall()
            if fila and fila[0]
        }
        for col_nombre in columnas_objetivo:
            if col_nombre not in cols_escala:
                continue
            escala = cols_escala[col_nombre]
            if escala is not None and int(escala) < 4:
                cur.execute(
                    f"ALTER TABLE productos MODIFY COLUMN {col_nombre} DECIMAL(12,4) NULL DEFAULT 0.0000"
                )

    try:
        if cursor is not None:
            _migrar_en_cursor(cursor)
        else:
            with obtener_cursor(commit=True) as cur_mig:
                _migrar_en_cursor(cur_mig)
    except Exception as ex_prec:
        logger.warning(
            "[AVISO] No se pudo verificar/ampliar precisión decimal de costos unitarios en productos: %s",
            ex_prec
        )


def asegurar_esquema_compras_credito(cursor=None):
    """
    Migración idempotente vía INFORMATION_SCHEMA para compras multimoneda (PEN/USD/MIXTO)
    y cuentas por pagar (CREDITO/PRESTADO/PARCIAL/PAGADO + tabla pagos_compras).
    """
    def _migrar_en_cursor(cur):
        # 1. Columnas de cabecera en `compras`
        cur.execute(
            """SELECT COLUMN_NAME, DATA_TYPE, CHARACTER_MAXIMUM_LENGTH
               FROM INFORMATION_SCHEMA.COLUMNS
               WHERE TABLE_SCHEMA = DATABASE()
                 AND TABLE_NAME = 'compras'"""
        )
        cols_compras = {
            str(fila[0]).lower(): (str(fila[1] or "").lower(), fila[2])
            for fila in cur.fetchall()
            if fila and fila[0]
        }

        if "moneda" not in cols_compras:
            cur.execute("ALTER TABLE compras ADD COLUMN moneda VARCHAR(10) DEFAULT 'USD'")
        else:
            dt_m, len_m = cols_compras["moneda"]
            if dt_m == "enum" or (len_m is not None and int(len_m) < 10):
                cur.execute("ALTER TABLE compras MODIFY COLUMN moneda VARCHAR(10) DEFAULT 'USD'")

        if "almacen_destino" not in cols_compras:
            cur.execute("ALTER TABLE compras ADD COLUMN almacen_destino VARCHAR(120) DEFAULT 'Almacén Principal'")

        if "estado_pago" not in cols_compras:
            cur.execute("ALTER TABLE compras ADD COLUMN estado_pago VARCHAR(20) DEFAULT 'PAGADO'")
        else:
            dt_ep, len_ep = cols_compras["estado_pago"]
            if dt_ep == "enum" or (len_ep is not None and int(len_ep) < 20):
                cur.execute("ALTER TABLE compras MODIFY COLUMN estado_pago VARCHAR(20) DEFAULT 'PAGADO'")

        for col_nom, col_def in (
            ("total_pen", "DECIMAL(12,2) DEFAULT 0"),
            ("total_usd", "DECIMAL(12,2) DEFAULT 0"),
            ("monto_pagado_pen", "DECIMAL(12,2) DEFAULT 0"),
            ("monto_pagado_usd", "DECIMAL(12,2) DEFAULT 0"),
            ("condicion_inicial", "VARCHAR(20) DEFAULT NULL"),
        ):
            if col_nom not in cols_compras:
                cur.execute(f"ALTER TABLE compras ADD COLUMN {col_nom} {col_def}")

        # 2. Columna `moneda` en detalle `lotes_ingreso`
        cur.execute(
            """SELECT COLUMN_NAME
               FROM INFORMATION_SCHEMA.COLUMNS
               WHERE TABLE_SCHEMA = DATABASE()
                 AND TABLE_NAME = 'lotes_ingreso'"""
        )
        cols_lotes = {str(fila[0]).lower() for fila in cur.fetchall() if fila and fila[0]}
        lotes_moneda_agregada = False
        if "moneda" not in cols_lotes:
            cur.execute("ALTER TABLE lotes_ingreso ADD COLUMN moneda VARCHAR(10) DEFAULT 'PEN'")
            lotes_moneda_agregada = True

        # 3. Tabla `pagos_compras`
        cur.execute("""
            CREATE TABLE IF NOT EXISTS pagos_compras (
                id INT AUTO_INCREMENT PRIMARY KEY,
                compra_id INT NOT NULL,
                fecha DATETIME NOT NULL,
                moneda VARCHAR(10) NOT NULL,
                monto DECIMAL(12,2) NOT NULL,
                metodo_pago VARCHAR(40) NULL,
                nota VARCHAR(255) NULL,
                usuario VARCHAR(80) NULL,
                INDEX idx_pagos_compras_compra (compra_id),
                INDEX idx_pagos_compras_fecha (fecha)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
        """)

        # 4. Normalización segura e idempotente de registros históricos
        try:
            cur.execute("""
                UPDATE compras
                SET total_usd = CASE WHEN UPPER(TRIM(COALESCE(moneda, 'USD'))) IN ('USD', '$') THEN total_compra ELSE 0 END,
                    total_pen = CASE WHEN UPPER(TRIM(COALESCE(moneda, 'USD'))) IN ('USD', '$') THEN 0 ELSE total_compra END,
                    monto_pagado_usd = CASE
                        WHEN UPPER(TRIM(COALESCE(moneda, 'USD'))) IN ('USD', '$')
                         AND UPPER(TRIM(COALESCE(estado_pago, 'PAGADO'))) = 'PAGADO'
                        THEN total_compra
                        ELSE COALESCE(monto_pagado_usd, 0)
                    END,
                    monto_pagado_pen = CASE
                        WHEN UPPER(TRIM(COALESCE(moneda, 'USD'))) NOT IN ('USD', '$')
                         AND UPPER(TRIM(COALESCE(estado_pago, 'PAGADO'))) = 'PAGADO'
                        THEN total_compra
                        ELSE COALESCE(monto_pagado_pen, 0)
                    END
                WHERE COALESCE(total_pen, 0) = 0
                  AND COALESCE(total_usd, 0) = 0
                  AND COALESCE(total_compra, 0) > 0
            """)
        except Exception:
            pass

        try:
            cur.execute("""
                UPDATE compras
                SET condicion_inicial = CASE
                    WHEN UPPER(TRIM(COALESCE(estado_pago, 'PAGADO'))) IN ('CREDITO', 'PRESTADO', 'PAGADO')
                    THEN UPPER(TRIM(estado_pago))
                    ELSE 'CREDITO'
                END
                WHERE condicion_inicial IS NULL OR TRIM(condicion_inicial) = ''
            """)
        except Exception:
            pass

        if lotes_moneda_agregada:
            try:
                cur.execute("""
                    UPDATE lotes_ingreso l
                    JOIN compras c ON l.id_compra = c.id
                    SET l.moneda = CASE
                        WHEN UPPER(TRIM(COALESCE(c.moneda, 'PEN'))) IN ('USD', '$') THEN 'USD'
                        ELSE 'PEN'
                    END
                """)
            except Exception:
                pass

    try:
        if cursor is not None:
            _migrar_en_cursor(cursor)
        else:
            with obtener_cursor(commit=True) as cur_mig:
                _migrar_en_cursor(cur_mig)
    except Exception as ex_mig_comp:
        logger.warning(
            "[AVISO] No se pudo verificar/migrar esquema de compras multimoneda/crédito: %s",
            ex_mig_comp
        )


def _asegurar_columnas_turno_caja(cursor):
    """
    Agrega de forma idempotente las columnas de apertura/cierre de turno en `cierres_caja`
    preservando todos los registros históricos con `estado = 'CERRADO'`.
    """
    for sql_alter_cie in (
        "ALTER TABLE cierres_caja ADD COLUMN garantias_recibidas DECIMAL(10,2) DEFAULT 0.00",
        "ALTER TABLE cierres_caja ADD COLUMN garantias_devueltas DECIMAL(10,2) DEFAULT 0.00",
        "ALTER TABLE cierres_caja ADD COLUMN estado VARCHAR(20) NOT NULL DEFAULT 'CERRADO'",
        "ALTER TABLE cierres_caja ADD COLUMN hora_apertura VARCHAR(20) DEFAULT NULL",
        "ALTER TABLE cierres_caja ADD COLUMN hora_cierre VARCHAR(20) DEFAULT NULL",
        "ALTER TABLE cierres_caja ADD COLUMN tipo_cambio_apertura DECIMAL(10,3) DEFAULT NULL",
        "ALTER TABLE cierres_caja ADD COLUMN id_usuario_apertura INT NULL DEFAULT NULL",
        "ALTER TABLE cierres_caja ADD COLUMN id_usuario_cierre INT NULL DEFAULT NULL",
    ):
        try:
            cursor.execute(sql_alter_cie)
        except Exception:
            pass

    try:
        cursor.execute(
            "UPDATE cierres_caja SET estado = 'CERRADO' WHERE estado IS NULL OR TRIM(estado) = '' OR (UPPER(TRIM(estado)) = 'CERRADO' AND BINARY estado <> 'CERRADO')"
        )
        cursor.execute(
            "UPDATE cierres_caja SET estado = 'ABIERTO' WHERE UPPER(TRIM(estado)) = 'ABIERTO' AND BINARY estado <> 'ABIERTO'"
        )
    except Exception:
        pass

    try:
        cursor.execute(
            """SELECT 1
               FROM information_schema.STATISTICS
               WHERE TABLE_SCHEMA = DATABASE()
                 AND TABLE_NAME = 'cierres_caja'
                 AND INDEX_NAME = 'idx_cierres_estado'
               LIMIT 1"""
        )
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE cierres_caja ADD INDEX idx_cierres_estado (estado)")
    except Exception as ex_idx_cie:
        logger.warning("[AVISO] No se pudo verificar/crear idx_cierres_estado: %s", ex_idx_cie)


def obtener_caja_abierta(cursor=None, for_update: bool = False) -> dict | None:
    """
    Consulta en MySQL si existe un turno activo con `estado = 'ABIERTO'` en `cierres_caja`.
    Retorna un diccionario con `id_cierre`, `fecha`, `hora`, `hora_apertura`, `monto_apertura`,
    `tipo_cambio_apertura`, `usuario`, `id_usuario_apertura`, `estado`, o `None` si está cerrada.
    Si se pasa `cursor`, reutiliza la transacción activa (con bloqueo `FOR UPDATE` opcional).
    """
    clausula_lock = " FOR UPDATE" if for_update else ""
    sql_consulta = f"""
        SELECT id_cierre,
               fecha,
               hora,
               usuario,
               COALESCE(monto_apertura, 0),
               tipo_cambio_apertura,
               COALESCE(hora_apertura, CAST(hora AS CHAR)),
               id_usuario_apertura,
               COALESCE(estado, 'CERRADO')
        FROM cierres_caja
        WHERE estado = 'ABIERTO'
        ORDER BY id_cierre DESC
        LIMIT 1{clausula_lock}
    """

    def _ejecutar_en_cursor(cur):
        cur.execute(sql_consulta)
        fila = cur.fetchone()
        if not fila:
            return None
        tc_ap = None
        if fila[5] is not None:
            try:
                val_tc = float(fila[5])
                if val_tc > 0:
                    tc_ap = round(val_tc, 3)
            except (ValueError, TypeError):
                tc_ap = None
        return {
            "id_cierre": int(fila[0]),
            "fecha": fila[1],
            "hora": fila[2],
            "usuario": str(fila[3] or ""),
            "monto_apertura": float(fila[4] or 0.0),
            "tipo_cambio_apertura": tc_ap,
            "hora_apertura": str(fila[6] or fila[2] or ""),
            "id_usuario_apertura": int(fila[7]) if fila[7] is not None else None,
            "estado": str(fila[8] or "ABIERTO"),
        }

    if cursor is not None:
        return _ejecutar_en_cursor(cursor)

    try:
        with obtener_cursor() as cur_lectura:
            return _ejecutar_en_cursor(cur_lectura)
    except Exception as ex_cie:
        if "1054" in str(ex_cie) or "Unknown column" in str(ex_cie):
            try:
                with obtener_cursor(commit=True) as cur_mig:
                    _asegurar_columnas_turno_caja(cur_mig)
                with obtener_cursor() as cur_retry:
                    return _ejecutar_en_cursor(cur_retry)
            except Exception as ex_mig_err:
                logger.warning("Error migrando/consultando turno de caja: %s", ex_mig_err)
                return None
        logger.warning("Error consultando obtener_caja_abierta: %s", ex_cie)
        return None


_TZ_PERU = timezone(timedelta(hours=-5))
_DATOS_PAGO_DEFAULT = "Coordinar pago con su proveedor de sistema."


def _ahora_peru() -> datetime:
    return datetime.now(_TZ_PERU)


def _primer_dia_mes_siguiente(fecha_base: date) -> date:
    if fecha_base.month == 12:
        return date(fecha_base.year + 1, 1, 1)
    return date(fecha_base.year, fecha_base.month + 1, 1)


def _parsear_fecha_suscripcion(valor) -> date:
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    if isinstance(valor, str) and valor.strip():
        return datetime.strptime(valor.strip()[:10], "%Y-%m-%d").date()
    return _primer_dia_mes_siguiente(_ahora_peru().date())


def _asegurar_tabla_control_suscripcion(cursor):
    """Crea la tabla `control_suscripcion` e inserta el registro inicial id=1 solo si está vacía."""
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS control_suscripcion (
            id INT PRIMARY KEY DEFAULT 1,
            activo TINYINT(1) DEFAULT 1,
            proximo_vencimiento DATE NOT NULL,
            dias_aviso INT DEFAULT 3,
            cuotas_pagadas INT DEFAULT 0,
            total_cuotas INT DEFAULT 12,
            monto_mensual DECIMAL(10,2) DEFAULT 0.00,
            moneda VARCHAR(5) DEFAULT 'S/',
            datos_pago VARCHAR(255) DEFAULT 'Coordinar pago con su proveedor de sistema.',
            actualizado_en DATETIME NULL
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
    """)
    cursor.execute("SELECT COUNT(*) FROM control_suscripcion")
    if int(cursor.fetchone()[0] or 0) == 0:
        ahora_pe = _ahora_peru()
        prox_venc = _primer_dia_mes_siguiente(ahora_pe.date())
        cursor.execute(
            """INSERT IGNORE INTO control_suscripcion
               (id, activo, proximo_vencimiento, dias_aviso, cuotas_pagadas, total_cuotas,
                monto_mensual, moneda, datos_pago, actualizado_en)
               VALUES (1, 1, %s, 3, 0, 12, 0.00, 'S/', %s, %s)""",
            (prox_venc, _DATOS_PAGO_DEFAULT, ahora_pe.replace(tzinfo=None)),
        )


def _fila_a_dict_suscripcion(fila) -> dict:
    return {
        "id": int(fila[0]),
        "activo": int(fila[1] or 0),
        "proximo_vencimiento": _parsear_fecha_suscripcion(fila[2]),
        "dias_aviso": int(fila[3] if fila[3] is not None else 3),
        "cuotas_pagadas": int(fila[4] or 0),
        "total_cuotas": int(fila[5] if fila[5] is not None else 12),
        "monto_mensual": float(fila[6] or 0.0),
        "moneda": (str(fila[7] or "S/").strip() or "S/")[:5],
        "datos_pago": str(fila[8] if fila[8] is not None else _DATOS_PAGO_DEFAULT),
        "actualizado_en": fila[9],
    }


def obtener_control_suscripcion() -> dict:
    """Devuelve un dict con la fila id=1 de `control_suscripcion`."""
    sql = """
        SELECT id, activo, proximo_vencimiento, dias_aviso, cuotas_pagadas,
               total_cuotas, monto_mensual, moneda, datos_pago, actualizado_en
        FROM control_suscripcion
        WHERE id = 1
        LIMIT 1
    """
    try:
        with obtener_cursor() as cursor:
            cursor.execute(sql)
            fila = cursor.fetchone()
            if fila:
                return _fila_a_dict_suscripcion(fila)
    except Exception as ex:
        if "1146" not in str(ex) and "doesn't exist" not in str(ex).lower():
            logger.warning("Error consultando control_suscripcion: %s", ex)
            raise

    with obtener_cursor(commit=True) as cursor:
        _asegurar_tabla_control_suscripcion(cursor)
        cursor.execute(sql)
        fila = cursor.fetchone()
        if not fila:
            ahora_pe = _ahora_peru()
            prox_venc = _primer_dia_mes_siguiente(ahora_pe.date())
            cursor.execute(
                """INSERT IGNORE INTO control_suscripcion
                   (id, activo, proximo_vencimiento, dias_aviso, cuotas_pagadas, total_cuotas,
                    monto_mensual, moneda, datos_pago, actualizado_en)
                   VALUES (1, 1, %s, 3, 0, 12, 0.00, 'S/', %s, %s)""",
                (prox_venc, _DATOS_PAGO_DEFAULT, ahora_pe.replace(tzinfo=None)),
            )
            cursor.execute(sql)
            fila = cursor.fetchone()
        return _fila_a_dict_suscripcion(fila)


def actualizar_control_suscripcion(datos: dict) -> dict:
    """Actualiza los campos permitidos de `control_suscripcion` (id=1) y `actualizado_en` en UTC-5."""
    if not isinstance(datos, dict):
        raise ValueError("El parámetro 'datos' debe ser un diccionario.")

    campos_set = []
    valores = []

    if "activo" in datos and datos["activo"] is not None:
        campos_set.append("activo = %s")
        valores.append(1 if bool(int(datos["activo"]) if isinstance(datos["activo"], (int, str)) and str(datos["activo"]).strip().isdigit() else datos["activo"]) else 0)
    if "proximo_vencimiento" in datos and datos["proximo_vencimiento"] is not None:
        fecha_v = _parsear_fecha_suscripcion(datos["proximo_vencimiento"])
        campos_set.append("proximo_vencimiento = %s")
        valores.append(fecha_v)
    if "dias_aviso" in datos and datos["dias_aviso"] is not None:
        dias = max(0, int(datos["dias_aviso"]))
        campos_set.append("dias_aviso = %s")
        valores.append(dias)
    if "cuotas_pagadas" in datos and datos["cuotas_pagadas"] is not None:
        cuotas = max(0, int(datos["cuotas_pagadas"]))
        campos_set.append("cuotas_pagadas = %s")
        valores.append(cuotas)
    if "total_cuotas" in datos and datos["total_cuotas"] is not None:
        total_c = max(1, int(datos["total_cuotas"]))
        campos_set.append("total_cuotas = %s")
        valores.append(total_c)
    if "monto_mensual" in datos and datos["monto_mensual"] is not None:
        monto = max(0.0, round(float(datos["monto_mensual"]), 2))
        campos_set.append("monto_mensual = %s")
        valores.append(monto)
    if "moneda" in datos and datos["moneda"] is not None:
        moneda = (str(datos["moneda"]).strip() or "S/")[:5]
        campos_set.append("moneda = %s")
        valores.append(moneda)
    if "datos_pago" in datos and datos["datos_pago"] is not None:
        datos_p = str(datos["datos_pago"]).strip()[:255] or _DATOS_PAGO_DEFAULT
        campos_set.append("datos_pago = %s")
        valores.append(datos_p)

    ahora_pe_naive = _ahora_peru().replace(tzinfo=None)
    campos_set.append("actualizado_en = %s")
    valores.append(ahora_pe_naive)
    valores.append(1)

    with obtener_cursor(commit=True) as cursor:
        _asegurar_tabla_control_suscripcion(cursor)
        cursor.execute(
            f"UPDATE control_suscripcion SET {', '.join(campos_set)} WHERE id = %s",
            tuple(valores),
        )
    return obtener_control_suscripcion()


def registrar_pago_cuota_suscripcion() -> dict:
    """
    Incrementa `cuotas_pagadas` en 1, avanza `proximo_vencimiento` al día 1 del mes siguiente,
    y si `cuotas_pagadas >= total_cuotas` establece `activo = 0` automáticamente.
    """
    ahora_pe_naive = _ahora_peru().replace(tzinfo=None)
    with obtener_cursor(commit=True) as cursor:
        _asegurar_tabla_control_suscripcion(cursor)
        cursor.execute(
            """SELECT activo, proximo_vencimiento, cuotas_pagadas, total_cuotas
               FROM control_suscripcion
               WHERE id = 1
               FOR UPDATE"""
        )
        fila = cursor.fetchone()
        activo_actual = int(fila[0] or 0)
        venc_actual = _parsear_fecha_suscripcion(fila[1])
        cuotas_actuales = int(fila[2] or 0)
        total_cuotas = max(1, int(fila[3] if fila[3] is not None else 12))

        nuevas_cuotas = cuotas_actuales + 1
        nuevo_venc = _primer_dia_mes_siguiente(venc_actual)
        nuevo_activo = 0 if nuevas_cuotas >= total_cuotas else activo_actual

        cursor.execute(
            """UPDATE control_suscripcion
               SET cuotas_pagadas = %s,
                   proximo_vencimiento = %s,
                   activo = %s,
                   actualizado_en = %s
               WHERE id = 1""",
            (nuevas_cuotas, nuevo_venc, nuevo_activo, ahora_pe_naive),
        )
    return obtener_control_suscripcion()