import os
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

APP_TIMEZONE = os.getenv("APP_TIMEZONE", "America/Lima")

#DB_CONFIG = {
    #"host": os.getenv("DB_HOST", os.getenv("MYSQLHOST", "autorack.proxy.rlwy.net")),
    #"user": os.getenv("DB_USER", os.getenv("MYSQLUSER", "root")),
    #"password": os.getenv("DB_PASSWORD", os.getenv("MYSQLPASSWORD", "LWSwvsNlJSgYvSIHUakxautShyLgNJie")),
    #"database": os.getenv("DB_NAME", os.getenv("MYSQLDATABASE", "railway")),
    #"port": int(os.getenv("DB_PORT", os.getenv("MYSQLPORT", 15565)))
#}

# Configuración local (XAMPP) comentada:
DB_CONFIG = {
     "host": "127.0.0.1",
     "user": "root",
     "database": "likio_local",
     "port": 3306
}