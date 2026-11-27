"""
Servicio centralizado de gestión de fechas y zonas horarias (Timezone Architecture).
Garantiza que toda la lógica de negocio y persistencia en base de datos
opere con la zona horaria comercial local (America/Lima, UTC-5),
independientemente de la hora del sistema operativo o servidor en la nube.
"""
import os
from datetime import datetime, timezone, date, time, timedelta
from zoneinfo import ZoneInfo

# Configuración de Timezone Comercial (por defecto America/Lima, UTC-5)
APP_TIMEZONE_NAME = os.getenv("APP_TIMEZONE", "America/Lima")

try:
    LOCAL_TZ = ZoneInfo(APP_TIMEZONE_NAME)
except Exception:
    LOCAL_TZ = timezone(timedelta(hours=-5))

def ahora_local() -> datetime:
    """Retorna el timestamp actual con timezone en la hora local comercial."""
    return datetime.now(LOCAL_TZ)

def fecha_local() -> date:
    """Retorna la fecha calendario actual correspondiente a la hora local."""
    return ahora_local().date()

def hora_local() -> time:
    """Retorna la hora actual correspondiente a la hora local."""
    return ahora_local().time()


