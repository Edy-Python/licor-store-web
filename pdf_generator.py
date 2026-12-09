import os
import secrets
import datetime
import textwrap
from fpdf import FPDF
from num2words import num2words
import flet as ft
from database import obtener_cursor
from time_service import ahora_local

DIR_BASE = os.path.dirname(os.path.abspath(__file__))


def _obtener_ruta_logo() -> str | None:
    """Resuelve la ruta absoluta de LogoLK.png respecto al directorio del proyecto."""
    for ruta in (
        os.path.join(DIR_BASE, "LogoLK.png"),
        os.path.join(DIR_BASE, "assets", "LogoLK.png"),
        os.path.join(os.getcwd(), "LogoLK.png"),
        os.path.join(os.getcwd(), "assets", "LogoLK.png"),
    ):
        if os.path.exists(ruta):
            return ruta
    return None


def _registrar_fuentes_primasans(pdf: FPDF):
    """Registra la familia tipográfica PrimaSans usando rutas absolutas seguras para Railway/Docker."""
    ruta_regular = os.path.join(DIR_BASE, "assets", "prima-sans.otf")
    ruta_bold = os.path.join(DIR_BASE, "assets", "prima-sans-bold.otf")
    if not os.path.exists(ruta_regular):
        ruta_regular = os.path.join(os.getcwd(), "assets", "prima-sans.otf")
    if not os.path.exists(ruta_bold):
        ruta_bold = os.path.join(os.getcwd(), "assets", "prima-sans-bold.otf")
    pdf.add_font("PrimaSans", style="", fname=ruta_regular)
    pdf.add_font("PrimaSans", style="B", fname=ruta_bold)
    pdf.add_font("PrimaSans", style="I", fname=ruta_regular)


def _formatear_doc_cliente(dni_raw) -> str:
    """Normaliza el documento del cliente mostrando '-' cuando es nulo, vacío o '00000000'."""
    val = str(dni_raw or "").strip()
    return val if val not in ("", "00000000", "None") else "-"


def _formatear_fecha_dmy(fecha_raw) -> str:
    """Convierte cualquier fecha (date, datetime o string YYYY-MM-DD / YYYY/MM/DD) al formato DD/MM/YYYY."""
    if fecha_raw is None:
        return ""
    if isinstance(fecha_raw, datetime.datetime):
        return fecha_raw.strftime("%d/%m/%Y")
    if isinstance(fecha_raw, datetime.date):
        return fecha_raw.strftime("%d/%m/%Y")
    s = str(fecha_raw).strip()[:10]
    if not s:
        return ""
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.datetime.strptime(s, fmt).strftime("%d/%m/%Y")
        except ValueError:
            pass
    return s


def monto_a_letras_moneda(monto, moneda: str = "PEN") -> str:
    """
    Convierte un monto numérico a texto comercial con centavos exactos sin riesgo de '100/100'.
    Utiliza divmod(round(float(monto) * 100), 100) y num2words en español.
    """
    try:
        valor = max(0.0, float(monto or 0.0))
    except (ValueError, TypeError):
        valor = 0.0

    entero, centimos = divmod(round(valor * 100), 100)
    texto_entero = num2words(entero, lang='es').capitalize()
    es_usd = str(moneda or "PEN").strip().upper() in ("USD", "DOLARES", "DÓLARES", "$")
    nombre_moneda = "Dólares Americanos" if es_usd else "Soles"
    return f"{texto_entero} con {centimos:02d}/100 {nombre_moneda}"


def _obtener_config_empresa():
    """Retorna los datos de configuración de la empresa desde la base de datos."""
    try:
        with obtener_cursor() as cursor:
            cursor.execute("SELECT nombre_negocio, ruc, direccion, telefono, mensaje_ticket, COALESCE(referencia, '') FROM configuracion LIMIT 1")
            conf = cursor.fetchone()
            if conf:
                return {
                    "nombre": conf[0] or "",
                    "ruc": conf[1] or "",
                    "direccion": conf[2] or "",
                    "telefono": conf[3] or "",
                    "mensaje": conf[4] or "¡Gracias por su compra!",
                    "referencia": conf[5] or ""
                }
    except Exception as ex:
        print(f"Error al obtener configuración de empresa: {ex}")
    return {
        "nombre": "",
        "ruc": "",
        "direccion": "",
        "telefono": "",
        "mensaje": "¡Gracias por su compra!",
        "referencia": ""
    }

def _dibujar_cabecera_pdf(pdf: FPDF, conf: dict, logo_x: float = 7, logo_w: float = 66, espacio_post: float = 3):
    """Dibuja de forma estandarizada el logo y la cabecera comercial de la empresa."""
    logo_path = _obtener_ruta_logo()
    if logo_path:
        pdf.image(logo_path, x=logo_x, y=5, w=logo_w)
        pdf.ln(21)

    w_util = 80 - (2 * pdf.l_margin)
    nom = conf.get("nombre", "").strip()
    if nom:
        pdf.set_font("PrimaSans", 'B', 13)
        pdf.multi_cell(w=w_util, h=5, txt=nom.upper(), align='C')

    pdf.set_font("PrimaSans", size=8)
    ruc = conf.get("ruc", "").strip()
    if ruc:
        pdf.cell(w_util, 4, txt=f"RUC: {ruc}", ln=True, align='C')

    dir_emp = conf.get("direccion", "").strip()
    if dir_emp:
        for linea_dir in textwrap.wrap(dir_emp, width=55):
            pdf.cell(w_util, 4, txt=linea_dir, ln=True, align='C')

    ref_emp = conf.get("referencia", "").strip()
    if ref_emp:
        for linea_ref in textwrap.wrap(ref_emp, width=55):
            pdf.cell(w_util, 4, txt=linea_ref, ln=True, align='C')

    tel = conf.get("telefono", "").strip()
    if tel:
        pdf.cell(w_util, 4, txt=f"Cel: {tel}", ln=True, align='C')

    pdf.ln(espacio_post)

def _dibujar_bloque_tipo_cambio_pdf(pdf: FPDF, tipo_cambio, fecha_doc_str: str = "", margen_x: float = 2):
    """
    Dibuja en la parte final del documento (antes del mensaje de despedida) un bloque discreto
    y ordenado separado por una línea fina que registra el Tipo de Cambio del día.
    """
    try:
        tc_val = float(tipo_cambio) if (tipo_cambio is not None and float(tipo_cambio) > 0) else 3.75
    except (ValueError, TypeError):
        tc_val = 3.75

    w_util = 80 - (2 * margen_x)
    pdf.ln(2)
    y_linea = pdf.get_y()
    pdf.set_draw_color(160, 160, 160)
    pdf.line(margen_x, y_linea, 80 - margen_x, y_linea)
    pdf.set_draw_color(0, 0, 0)
    pdf.ln(1.5)

    fecha_limpia = _formatear_fecha_dmy(fecha_doc_str)
    if fecha_limpia:
        texto_tc = f"Tipo de cambio del día ({fecha_limpia}): S/ {tc_val:.2f}"
    else:
        texto_tc = f"Tipo de cambio del día: S/ {tc_val:.2f}"

    pdf.set_x(margen_x)
    pdf.set_font("PrimaSans", 'I', 6.8)
    pdf.cell(w_util, 3.8, txt=texto_tc, ln=True, align='C')


def _dibujar_bloque_totales_2col(
    pdf: FPDF,
    filas: list[tuple[str, str]],
    x_izquierda: float | None = None,
    x_derecha: float | None = None,
    tam_fuente: float = 7.0,
    alto_fila: float = 4.5,
):
    """
    Dibuja un bloque resumen de 2 columnas alineado con el borde derecho de la tabla de ítems
    y respetando estrictamente el margen imprimible del documento (pdf.w - pdf.r_margin):
    - Columna izquierda (etiqueta con ':'): align='R' para alinear todos los ':' en la misma vertical.
    - Separación exacta de 1 espacio (pdf.get_string_width(" ")) después de ':'.
    - Columna derecha (valor formateado): align='L' alineando símbolo monetario/valor a la izquierda.
    """
    if not filas:
        return

    filas_limpias: list[tuple[str, str]] = []
    for etq_raw, val_raw in filas:
        etq_txt = str(etq_raw or "").strip().rstrip(":")
        if not etq_txt:
            continue
        filas_limpias.append((f"{etq_txt}:", str(val_raw if val_raw is not None else "").strip()))

    if not filas_limpias:
        return

    pdf.set_font("PrimaSans", "B", tam_fuente)
    x_izq = float(x_izquierda) if x_izquierda is not None else float(pdf.l_margin)
    x_der_imprimible = float(pdf.w) - float(pdf.r_margin)
    x_borde_der = min(float(x_derecha), x_der_imprimible) if x_derecha is not None else x_der_imprimible
    ancho_util = max(10.0, x_borde_der - x_izq)

    w_espacio = pdf.get_string_width(" ")
    w_etq_max = max(pdf.get_string_width(etq) for etq, _ in filas_limpias)
    w_val_max = max(pdf.get_string_width(val) for _, val in filas_limpias)

    w_bloque = w_etq_max + w_espacio + w_val_max
    if w_bloque <= ancho_util:
        w_col_etq = w_etq_max
        w_col_val = w_val_max
        x_inicio_bloque = x_borde_der - w_bloque
    else:
        x_inicio_bloque = x_izq
        w_disponible = max(2.0, ancho_util - w_espacio)
        w_col_etq = min(w_etq_max, w_disponible * 0.55)
        w_col_val = max(1.0, w_disponible - w_col_etq)

    c_margin_prev = pdf.c_margin
    pdf.c_margin = 0
    try:
        for etq, val in filas_limpias:
            y_fila = pdf.get_y()
            pdf.set_xy(x_inicio_bloque, y_fila)
            pdf.cell(w_col_etq, alto_fila, txt=etq, border=0, ln=0, align="R")
            pdf.set_xy(x_inicio_bloque + w_col_etq + w_espacio, y_fila)
            pdf.cell(w_col_val, alto_fila, txt=val, border=0, ln=0, align="L")
            pdf.set_xy(x_izq, y_fila + alto_fila)
    finally:
        pdf.c_margin = c_margin_prev

def exportar_ticket_pdf(page: ft.Page, id_venta, codigo_ticket, tipo_cambio=None, abono_inicial_pen=0.0, abono_inicial_usd=0.0, fecha_vencimiento=None, garantia_monto=0.0, garantia_moneda="PEN"):
    page.open(ft.SnackBar(ft.Text(f"⏳ Generando PDF de {codigo_ticket}...", color=ft.colors.BLACK, weight=ft.FontWeight.BOLD), bgcolor=ft.colors.YELLOW))

    try:
        conf_empresa = _obtener_config_empresa()
        c_msg_emp = conf_empresa["mensaje"]

        with obtener_cursor() as cursor:
            cursor.execute("""
                SELECT v.fecha_emision, v.hora_emision, v.vendedor, v.cliente_nombre, v.cliente_dni, v.cliente_direccion,
                       v.total_pen, v.total_usd, v.metodo_pago, v.monto_efectivo, v.monto_yape,
                       (COALESCE(v.monto_transferencia, 0) + COALESCE(v.monto_plin, 0)) AS monto_transf,
                       v.monto_tarjeta, v.vuelto, v.condicion_pago, COALESCE(NULLIF(TRIM(v.cliente_celular), '') COLLATE utf8mb4_general_ci, c.celular COLLATE utf8mb4_general_ci, '') AS celular
                FROM ventas v
                LEFT JOIN clientes c ON v.cliente_dni = c.dni
                WHERE v.id_venta = %s
            """, (id_venta,))
            cabecera = cursor.fetchone()

            if tipo_cambio is None:
                try:
                    cursor.execute("SELECT tipo_cambio FROM ventas WHERE id_venta = %s", (id_venta,))
                    row_tc = cursor.fetchone()
                    if row_tc and row_tc[0] is not None and float(row_tc[0]) > 0:
                        tipo_cambio = float(row_tc[0])
                except Exception:
                    pass

            abonado_bd = 0.0
            try:
                cursor.execute(
                    """SELECT fecha_vencimiento, COALESCE(garantia_adelanto, 0), COALESCE(garantia_moneda, 'PEN'), COALESCE(garantia_estado, 'NINGUNA'),
                              COALESCE((SELECT SUM(p.monto) FROM pagos_credito p WHERE p.id_venta = ventas.id_venta), 0)
                       FROM ventas WHERE id_venta = %s""",
                    (id_venta,)
                )
                row_ext = cursor.fetchone()
                if row_ext:
                    if fecha_vencimiento is None and row_ext[0] is not None:
                        fecha_vencimiento = row_ext[0]
                    if (garantia_monto is None or float(garantia_monto or 0.0) <= 0) and float(row_ext[1] or 0.0) > 0 and str(row_ext[3] or "") != "NINGUNA":
                        garantia_monto = float(row_ext[1])
                        garantia_moneda = str(row_ext[2] or "PEN")
                    abonado_bd = float(row_ext[4] or 0.0)
            except Exception:
                pass

            cursor.execute("""
                SELECT p.nombre, d.cantidad, d.tipo_empaque, d.precio_unitario, d.subtotal_pen, d.subtotal_usd, p.grupo_surtido, p.presentacion 
                FROM detalles_venta d 
                JOIN productos p ON d.id_producto = p.id_producto 
                WHERE d.id_venta = %s
            """, (id_venta,))
            detalles_db = cursor.fetchall()

        detalles = []
        mixes_agrupados = {}

        for det in detalles_db:
            nom, cant, emp, pu, sub_pen, sub_usd, grupo, pres = det
            if str(emp).startswith("Mix ") and grupo:
                clave = (grupo, emp, pres)
                if clave not in mixes_agrupados:
                    mixes_agrupados[clave] = {"cant": 0, "sub_pen": 0.0, "sub_usd": 0.0, "items": []}
                mixes_agrupados[clave]["cant"] += int(cant or 0)
                mixes_agrupados[clave]["sub_pen"] += float(sub_pen or 0.0)
                mixes_agrupados[clave]["sub_usd"] += float(sub_usd or 0.0)
                mixes_agrupados[clave]["items"].append([nom, cant, emp, pu, sub_pen, sub_usd])
            else:
                detalles.append([nom, cant, emp, pu, sub_pen, sub_usd])

        for clave, data in mixes_agrupados.items():
            grupo, emp, pres = clave
            if emp == "Mix Six":
                divisor, emp_real = 6, "Six-pack"
            elif emp in ("Mix Caj", "Mix Emp"):
                divisor, emp_real = 12, "Caja"
            elif emp == "Mix Pla":
                divisor, emp_real = 24, "Plancha"
            else:
                divisor, emp_real = 0, emp

            productos_distintos = {str(it[0]).strip().upper() for it in data["items"]}
            if divisor > 0 and data["cant"] >= divisor and (data["cant"] % divisor == 0):
                cant_real = data["cant"] // divisor
                if len(productos_distintos) >= 2:
                    nombre_consolidado = f"{grupo} SURTIDO {pres}"
                else:
                    nombre_consolidado = str(data["items"][0][0])
                monto_base_combo = data["sub_pen"] if data["sub_pen"] > 0 else data["sub_usd"]
                pu_real = monto_base_combo / cant_real if cant_real > 0 else 0.0
                detalles.append([nombre_consolidado, cant_real, emp_real, pu_real, data["sub_pen"], data["sub_usd"]])
            else:
                for it_mix in data["items"]:
                    detalles.append(it_mix)

        if not cabecera:
            raise ValueError(f"No se encontró la venta con id {id_venta}.")

        f_emision, h_emision, vendedor, c_nombre, c_dni, c_dir, t_pen, t_usd, m_pago, m_efec, m_yape, m_transf, m_tarj, vuelto, *resto = cabecera
        cond_pago = resto[0] if resto and resto[0] else "Contado"
        c_celular = resto[1] if len(resto) > 1 and resto[1] else ""
        es_contado = str(cond_pago or "").strip().lower() == "contado"

        # Cálculo dinámico del alto del ticket
        alto_base = 155  # Altura fija estimada (cabecera, datos cliente, totales, pagos, TC y pie)
        alto_por_producto = 10  # Altura promedio de la celda de cada producto
        cantidad_productos = len(detalles)

        alto_total = alto_base + (cantidad_productos * alto_por_producto)

        pdf = FPDF(orientation='P', unit='mm', format=(80, alto_total)) 
        pdf.set_margins(2, 5, 2) 
        pdf.set_auto_page_break(auto=False, margin=0) 

        # 1. Integración de la tipografía PrimaSans (Regular y Bold)
        _registrar_fuentes_primasans(pdf)

        pdf.add_page()
        
        # Requisito 1: Logo centrado más grande (w=66, x=7)
        _dibujar_cabecera_pdf(pdf, conf_empresa, logo_x=7, logo_w=66, espacio_post=3)

        # 2. Equilibrio del Título y Número de Nota de Venta (ambos al mismo tamaño: 10pt)
        pdf.set_font("PrimaSans", 'B', 10)
        pdf.cell(76, 4.2, txt="Nota De Venta", ln=True, align='C')
        pdf.set_font("PrimaSans", 'B', 10)
        pdf.cell(76, 4.8, txt=codigo_ticket, ln=True, align='C')
        pdf.ln(1.5)
        
        # Requisito 2: Estandarización tabular de datos del cliente (1 espacio exacto tras etiqueta más larga y multi_cell hasta el borde derecho)
        margen_izquierdo_tabla = 2
        pdf.set_font("PrimaSans", size=7)
        etiquetas_cab = ("F. Emisión:", "H. Emisión:", "Cliente:", "DNI:", "Dirección:", "Celular:")
        w_etiqueta_cliente = max(pdf.get_string_width(et) for et in etiquetas_cab) + pdf.get_string_width(" ")

        def dibujar_fila_cliente(etiqueta, valor, tam_val=7.5): 
            pdf.set_x(margen_izquierdo_tabla)
            pdf.set_font("PrimaSans", size=7)
            pdf.cell(w_etiqueta_cliente, 3.8, txt=f"{str(etiqueta).rstrip(':')}:", ln=0, align='L')
            
            pdf.set_font("PrimaSans", size=tam_val)
            alto_fila = 4.0 if tam_val > 7 else 3.8
            val_str = str(valor)
            x_val = margen_izquierdo_tabla + w_etiqueta_cliente
            ancho_val = 80 - margen_izquierdo_tabla - x_val
            l_prev = pdf.l_margin
            pdf.set_left_margin(x_val)
            pdf.set_x(x_val)
            pdf.multi_cell(w=ancho_val, h=alto_fila, txt=val_str, border=0, align='L')
            pdf.set_left_margin(l_prev)

        dibujar_fila_cliente("F. Emisión", _formatear_fecha_dmy(f_emision))
        dibujar_fila_cliente("H. Emisión", h_emision)
        dibujar_fila_cliente("Cliente", c_nombre if c_nombre else 'VARIOS')
        dibujar_fila_cliente("DNI", _formatear_doc_cliente(c_dni))
        dibujar_fila_cliente("Dirección", c_dir if c_dir else 'Tacna')
        dibujar_fila_cliente("Celular", str(c_celular).strip() if c_celular and str(c_celular).strip() else '-')
        pdf.ln(3)
        
        # 1. Punto de inicio total de la tabla (Cabecera + Cuerpo) con margen lateral mínimo 2mm (x=2..78, ancho=76mm)
        y_inicio_tabla = pdf.get_y()
        alto_cabecera = 6.5
        alto_celda = 4

        # 2. Imprimir Encabezados con border=0 y altura ampliada (6.5mm)
        pdf.set_font("PrimaSans", 'B', 7.5)
        pdf.set_xy(2, y_inicio_tabla)
        pdf.cell(7, alto_cabecera, txt="Cant", border=0, align='C')
        pdf.cell(8, alto_cabecera, txt="Unid", border=0, align='C')
        pdf.cell(31, alto_cabecera, txt="Descripción", border=0, align='L')
        pdf.cell(10, alto_cabecera, txt="P.U.", border=0, align='C')
        pdf.cell(10, alto_cabecera, txt="Sub S/", border=0, align='C')
        pdf.cell(10, alto_cabecera, txt="Sub $", border=0, ln=True, align='C')

        # 3. Imprimir Productos con border=0 (sin dibujar rectángulos ni líneas internas)
        pdf.set_y(y_inicio_tabla + alto_cabecera)
        for det in detalles:
            lineas = textwrap.wrap(str(det[0]), width=20) or [""]
            alto_fila = len(lineas) * alto_celda
            y_fila = pdf.get_y()

            pdf.set_font("PrimaSans", '', 7)

            pdf.set_xy(2, y_fila)
            pdf.cell(7, alto_celda, txt=str(det[1]), border=0, align='C')

            pdf.set_xy(9, y_fila)
            pdf.cell(8, alto_celda, txt=str(det[2][:3]).upper(), border=0, align='C')

            pdf.set_xy(48, y_fila)
            pdf.cell(10, alto_celda, txt=f"{det[3]:.2f}", border=0, align='C')

            pdf.set_xy(58, y_fila)
            pdf.cell(10, alto_celda, txt=f"{det[4]:.2f}", border=0, align='R')

            pdf.set_xy(68, y_fila)
            pdf.cell(10, alto_celda, txt=f"{det[5]:.2f}", border=0, align='R')

            for i, linea in enumerate(lineas):
                pdf.set_xy(17, y_fila + (i * alto_celda))
                pdf.cell(31, alto_celda, txt=linea, border=0, align='L')

            # Bajar el cursor al final de la fila actual
            pdf.set_y(y_fila + alto_fila)

        # 4. Punto de fin total de la tabla
        y_fin_tabla = pdf.get_y()

        # 5. Dibujar la Cuadrícula Maestra Unificada (x=2..78, ancho 76mm)
        pdf.set_draw_color(0, 0, 0)
        pdf.rect(2, y_inicio_tabla, 76, y_fin_tabla - y_inicio_tabla)
        pdf.line(2, y_inicio_tabla + alto_cabecera, 78, y_inicio_tabla + alto_cabecera)

        pdf.line(9, y_inicio_tabla, 9, y_fin_tabla)
        pdf.line(17, y_inicio_tabla, 17, y_fin_tabla)
        pdf.line(48, y_inicio_tabla, 48, y_fin_tabla)
        pdf.line(58, y_inicio_tabla, 58, y_fin_tabla)
        pdf.line(68, y_inicio_tabla, 68, y_fin_tabla)

        pdf.ln(2)
        
        # Bloque resumen de totales en 2 columnas alineado al margen derecho de la tabla (7pt)
        filas_totales: list[tuple[str, str]] = []
        t_pen_val = float(t_pen or 0.0)
        t_usd_val = float(t_usd or 0.0)
        if t_pen_val > 0:
            filas_totales.append(("Total a pagar:", f"S/ {t_pen_val:.2f}"))
        if t_usd_val > 0:
            filas_totales.append(("Total a pagar:", f"$ {t_usd_val:.2f}"))

        if not es_contado:
            ab_usd = float(abono_inicial_usd or 0.0)
            ab_pen = float(abono_inicial_pen or 0.0)
            tc_calc = float(tipo_cambio) if (tipo_cambio is not None and float(tipo_cambio) > 0) else 3.75
            if t_pen_val > 0 and t_usd_val <= 0:
                ab_total_pen = ab_pen + (round(ab_usd * tc_calc, 2) if ab_usd > 0 else 0.0)
                if ab_total_pen <= 0 and abonado_bd > 0:
                    ab_total_pen = abonado_bd
                saldo_pen = max(0.0, t_pen_val - ab_total_pen)
                filas_totales.append(("Saldo:", f"S/ {saldo_pen:.2f}"))
            elif t_usd_val > 0 and t_pen_val <= 0:
                ab_total_usd = ab_usd + (round(ab_pen / tc_calc, 2) if ab_pen > 0 else 0.0)
                if ab_total_usd <= 0 and abonado_bd > 0:
                    ab_total_usd = abonado_bd
                saldo_usd = max(0.0, t_usd_val - ab_total_usd)
                filas_totales.append(("Saldo:", f"$ {saldo_usd:.2f}"))
            else:
                saldo_pen = max(0.0, t_pen_val - ab_pen)
                saldo_usd = max(0.0, t_usd_val - ab_usd)
                filas_totales.append(("Saldo:", f"S/ {saldo_pen:.2f}"))
                filas_totales.append(("Saldo:", f"$ {saldo_usd:.2f}"))

            gar_m = float(garantia_monto or 0.0)
            if gar_m > 0:
                simb_gar = "$" if str(garantia_moneda or "PEN").strip().upper() == "USD" else "S/"
                filas_totales.append(("Garantía:", f"{simb_gar} {gar_m:.2f}"))
            if fecha_vencimiento:
                f_pago_str = _formatear_fecha_dmy(fecha_vencimiento)
                if f_pago_str:
                    filas_totales.append(("Fecha de Pago:", f_pago_str))

        x_borde_der_tabla = margen_izquierdo_tabla + 76.0
        _dibujar_bloque_totales_2col(
            pdf,
            filas_totales,
            x_izquierda=margen_izquierdo_tabla,
            x_derecha=x_borde_der_tabla,
            tam_fuente=7.0,
            alto_fila=4.5,
        )
            
        pdf.ln(2)
        
        if t_pen > 0:
            pdf.set_x(margen_izquierdo_tabla)
            pdf.set_font("PrimaSans", size=7)
            pdf.write(3.8, "Son: ")
            pdf.set_font("PrimaSans", 'B', 7)
            pdf.write(3.8, f"{monto_a_letras_moneda(t_pen, 'PEN')}\n")
        
        if t_usd > 0:
            pdf.set_x(margen_izquierdo_tabla)
            pdf.set_font("PrimaSans", size=7)
            pdf.write(3.8, "Son: ")
            pdf.set_font("PrimaSans", 'B', 7)
            pdf.write(3.8, f"{monto_a_letras_moneda(t_usd, 'USD')}\n")
        
        pdf.ln(2)
        
        # Datos de pago y cierre estandarizados a 7pt y alineados al margen de la tabla
        pdf.set_x(margen_izquierdo_tabla)
        pdf.set_font("PrimaSans", 'B', 7)
        pdf.write(4, "Condición de Pago: ")
        pdf.set_font("PrimaSans", size=7)
        pdf.write(4, f"{str(cond_pago).capitalize()}\n")
        
        pdf.set_x(margen_izquierdo_tabla)
        pdf.set_font("PrimaSans", 'B', 7)
        pdf.cell(70, 4, txt="Pagos:", ln=True, align='L')
        
        pdf.set_font("PrimaSans", size=7)
        if m_efec > 0: 
            pdf.set_x(margen_izquierdo_tabla)
            pdf.cell(70, 3.8, txt=f"• Efectivo - S/ {m_efec:.2f}", ln=True, align='L')
        if m_yape > 0: 
            pdf.set_x(margen_izquierdo_tabla)
            pdf.cell(70, 3.8, txt=f"• Yape - S/ {m_yape:.2f}", ln=True, align='L')
        if m_transf > 0: 
            pdf.set_x(margen_izquierdo_tabla)
            pdf.cell(70, 3.8, txt=f"• Transferencia - S/ {m_transf:.2f}", ln=True, align='L')
        if m_tarj > 0: 
            pdf.set_x(margen_izquierdo_tabla)
            pdf.cell(70, 3.8, txt=f"• Tarjeta - S/ {m_tarj:.2f}", ln=True, align='L')
        if t_usd > 0: 
            pdf.set_x(margen_izquierdo_tabla)
            pdf.cell(70, 3.8, txt=f"• Dólares - $ {t_usd:.2f}", ln=True, align='L')

        if es_contado:
            pdf.set_x(margen_izquierdo_tabla)
            pdf.set_font("PrimaSans", 'B', 7)
            pdf.write(4, "Vuelto: ")
            pdf.set_font("PrimaSans", size=7)
            pdf.write(4, f"S/ {float(vuelto or 0.0):.2f}\n")

        pdf.set_x(margen_izquierdo_tabla)
        pdf.set_font("PrimaSans", 'B', 7)
        pdf.write(4, "Vendedor: ")
        pdf.set_font("PrimaSans", size=7)
        pdf.write(4, f"{str(vendedor).upper()}\n")

        _dibujar_bloque_tipo_cambio_pdf(pdf, tipo_cambio, _formatear_fecha_dmy(f_emision), margen_x=margen_izquierdo_tabla)

        if c_msg_emp and str(c_msg_emp).strip():
            pdf.ln(1.5)
            pdf.set_x(margen_izquierdo_tabla)
            pdf.set_font("PrimaSans", 'B', 7)
            pdf.cell(76, 4, txt=str(c_msg_emp).strip(), ln=True, align='C')

        dir_base = os.path.dirname(os.path.abspath(__file__))
        nombre_pdf = f"{codigo_ticket}_{secrets.token_urlsafe(8)}.pdf"
        ruta_pdf = os.path.join(dir_base, "assets", nombre_pdf)
        os.makedirs(os.path.dirname(ruta_pdf), exist_ok=True)
        pdf.output(ruta_pdf)

        page.launch_url(f"/{nombre_pdf}", web_window_name="_blank") 
        page.open(ft.SnackBar(ft.Text("✅ ¡PDF generado! Se abrió en una pestaña nueva.", color=ft.colors.WHITE, weight=ft.FontWeight.BOLD), bgcolor=ft.colors.GREEN, duration=6000))

    except Exception as e:
        print(f"Error PDF Térmico: {e}")
        page.open(ft.SnackBar(ft.Text(f"❌ Error al exportar: {e}", color=ft.colors.WHITE), bgcolor=ft.colors.RED))


def exportar_recibo_abono_pdf(page: ft.Page, id_pago):
    try:
        with obtener_cursor() as cursor:
            cursor.execute("""
                SELECT p.id_pago, p.id_venta, p.fecha, p.hora, p.monto, p.metodo_pago, p.usuario, p.observaciones,
                       v.codigo_ticket, v.cliente_nombre, v.cliente_dni, v.cliente_direccion, v.total_pen, v.vendedor,
                       COALESCE(v.total_usd, 0)
                FROM pagos_credito p
                JOIN ventas v ON p.id_venta = v.id_venta
                WHERE p.id_pago = %s
            """, (id_pago,))
            datos = cursor.fetchone()
            if not datos:
                page.open(ft.SnackBar(ft.Text("No se encontró el abono."), bgcolor=ft.colors.RED))
                return

            (p_id, v_id, p_fecha, p_hora, p_monto, p_metodo, p_usuario, p_obs,
             v_cod, v_cliente, v_dni, v_dir, v_total_pen, v_vendedor, v_total_usd) = datos
            p_monto = float(p_monto)
            es_usd_rec = str(p_metodo or "").strip().lower() in ("dólares", "dolares", "usd")
            v_total = float(v_total_usd or 0.0) if es_usd_rec else float(v_total_pen or 0.0)
            simb_rec = "$" if es_usd_rec else "S/"
            moneda_cod_rec = "USD" if es_usd_rec else "PEN"

            if es_usd_rec:
                cursor.execute(
                    "SELECT COALESCE(SUM(monto), 0) FROM pagos_credito WHERE id_venta = %s AND id_pago <= %s AND metodo_pago = 'Dólares'",
                    (v_id, p_id)
                )
            else:
                cursor.execute(
                    "SELECT COALESCE(SUM(monto), 0) FROM pagos_credito WHERE id_venta = %s AND id_pago <= %s AND COALESCE(metodo_pago, '') != 'Dólares'",
                    (v_id, p_id)
                )
            total_pagado_hasta_aqui = float(cursor.fetchone()[0] or 0.0)

            saldo_anterior = max(0.0, round(v_total - (total_pagado_hasta_aqui - p_monto), 2))
            saldo_restante = max(0.0, round(v_total - total_pagado_hasta_aqui, 2))

        conf_empresa = _obtener_config_empresa()
        c_msg_emp = conf_empresa["mensaje"]

        pdf = FPDF(orientation='P', unit='mm', format=(80, 175))
        pdf.set_margins(5, 5, 5)
        pdf.set_auto_page_break(auto=False, margin=0)

        # Integración de la tipografía PrimaSans (Regular y Bold)
        _registrar_fuentes_primasans(pdf)

        pdf.add_page()

        _dibujar_cabecera_pdf(pdf, conf_empresa, logo_x=7, logo_w=66, espacio_post=2)

        pdf.set_font("PrimaSans", 'B', 10.5)
        pdf.cell(70, 5, txt="RECIBO DE ABONO / COBRANZA", ln=True, align='C')
        pdf.set_font("PrimaSans", 'B', 8.5)
        pdf.cell(70, 4.5, txt=f"N° RECIBO: ABON-{p_id:06d}", ln=True, align='C')
        pdf.ln(2)

        y_actual = pdf.get_y()
        pdf.set_draw_color(0, 0, 0)
        pdf.line(5, y_actual, 75, y_actual)
        pdf.ln(2)

        def fila_rec_info(etiqueta, valor):
            pdf.set_font("PrimaSans", 'B', 8)
            pdf.cell(24, 4.5, txt=etiqueta, align='L')
            pdf.set_font("PrimaSans", size=8)
            pdf.cell(46, 4.5, txt=str(valor), ln=True, align='L')

        fila_rec_info("Fecha / Hora:", f"{_formatear_fecha_dmy(p_fecha)} {p_hora}")
        fila_rec_info("Ticket Venta:", v_cod)
        fila_rec_info("Cliente:", v_cliente if v_cliente else 'VARIOS')
        fila_rec_info("DNI / RUC:", _formatear_doc_cliente(v_dni))
        fila_rec_info("Cajero/Usuario:", str(p_usuario).upper())
        pdf.ln(2)

        y_actual = pdf.get_y()
        pdf.set_draw_color(0, 0, 0)
        pdf.line(5, y_actual, 75, y_actual)
        pdf.ln(2)

        pdf.set_font("PrimaSans", 'B', 9.5)
        pdf.cell(40, 5, txt="MONTO ABONADO:", align='L')
        pdf.cell(30, 5, txt=f"{simb_rec} {p_monto:.2f}", ln=True, align='R')

        pdf.set_font("PrimaSans", size=8)
        pdf.write(4, "Son: ")
        pdf.set_font("PrimaSans", 'B', 8)
        pdf.write(4, f"{monto_a_letras_moneda(p_monto, moneda_cod_rec)}\n")

        pdf.ln(2)
        fila_rec_info("Método de Pago:", p_metodo)

        y_actual = pdf.get_y()
        pdf.set_draw_color(0, 0, 0)
        pdf.line(5, y_actual, 75, y_actual)
        pdf.ln(2)

        pdf.set_font("PrimaSans", 'B', 8.5)
        pdf.cell(70, 4.5, txt="ESTADO DE LA DEUDA:", ln=True, align='L')
        pdf.set_font("PrimaSans", size=8)
        pdf.cell(45, 4.5, txt="Total Venta Original:", align='L')
        pdf.cell(25, 4.5, txt=f"{simb_rec} {v_total:.2f}", ln=True, align='R')
        pdf.cell(45, 4.5, txt="Saldo Anterior:", align='L')
        pdf.cell(25, 4.5, txt=f"{simb_rec} {saldo_anterior:.2f}", ln=True, align='R')
        pdf.set_font("PrimaSans", 'B', 8)
        pdf.cell(45, 4.5, txt="(-) Abono Realizado:", align='L')
        pdf.cell(25, 4.5, txt=f"{simb_rec} {p_monto:.2f}", ln=True, align='R')
        pdf.set_font("PrimaSans", 'B', 8.5)
        pdf.cell(45, 5, txt="(=) SALDO RESTANTE:", align='L')
        pdf.cell(25, 5, txt=f"{simb_rec} {saldo_restante:.2f}", ln=True, align='R')

        if p_obs and str(p_obs).strip():
            pdf.ln(2)
            pdf.set_font("PrimaSans", 'I', 8)
            pdf.cell(70, 4, txt=f"Nota: {p_obs[:50]}", ln=True, align='L')

        pdf.ln(6)
        pdf.set_font("PrimaSans", size=8)
        pdf.cell(70, 4, txt="____________________________", ln=True, align='C')
        pdf.cell(70, 4, txt="Firma / Sello de Conformidad", ln=True, align='C')

        if c_msg_emp and str(c_msg_emp).strip():
            pdf.ln(3)
            pdf.set_font("PrimaSans", 'B', 8)
            pdf.cell(70, 4.5, txt=str(c_msg_emp).strip(), ln=True, align='C')

        dir_base = os.path.dirname(os.path.abspath(__file__))
        nom_arch = f"recibo_abono_{p_id}_{secrets.token_urlsafe(8)}.pdf"
        ruta_pdf = os.path.join(dir_base, "assets", nom_arch)
        os.makedirs(os.path.dirname(ruta_pdf), exist_ok=True)
        pdf.output(ruta_pdf)

        page.launch_url(f"/{nom_arch}", web_window_name="_blank")
        page.open(ft.SnackBar(ft.Text("✅ Recibo de abono generado en PDF térmico.", color=ft.colors.WHITE), bgcolor=ft.colors.GREEN, duration=4000))

    except Exception as ex:
        print(f"Error generando recibo abono: {ex}")
        page.open(ft.SnackBar(ft.Text(f"❌ Error al generar recibo: {ex}"), bgcolor=ft.colors.RED))


def exportar_cierre_turno_pdf(page: ft.Page, id_cierre):
    try:
        with obtener_cursor() as cursor:
            cursor.execute("""
                SELECT id_cierre, fecha, hora, usuario, monto_apertura, 
                       total_ventas_efectivo, total_ventas_yape, total_ventas_transferencia, total_ventas_tarjeta, total_ventas_dolares,
                       total_abonos_cobrados, total_gastos, efectivo_esperado, efectivo_real_conteo, diferencia, estado_cuadre, observaciones
                FROM cierres_caja WHERE id_cierre = %s
            """, (id_cierre,))
            row = cursor.fetchone()
            if not row:
                page.open(ft.SnackBar(ft.Text("No se encontró el registro de cierre."), bgcolor=ft.colors.RED))
                return

            (c_id, c_fecha, c_hora, c_usr, c_ape,
             c_vef, c_vyp, c_vtr, c_vta, c_vusd,
             c_abo, c_gas, c_esp, c_fis, c_dif, c_est, c_obs) = row

            garantias_recibidas_pen = 0.0
            garantias_devueltas_pen = 0.0
            try:
                cursor.execute("""
                    SELECT COALESCE(SUM(garantia_adelanto), 0)
                    FROM ventas
                    WHERE fecha_emision = %s
                      AND estado != 'Anulada'
                      AND COALESCE(garantia_adelanto, 0) > 0
                      AND UPPER(COALESCE(garantia_moneda, 'PEN')) != 'USD'
                      AND COALESCE(garantia_estado, 'NINGUNA') IN ('EN_CUSTODIA', 'DEVUELTA', 'APLICADA')
                """, (c_fecha,))
                row_grec = cursor.fetchone()
                garantias_recibidas_pen = float(row_grec[0] or 0.0) if row_grec else 0.0

                cursor.execute("""
                    SELECT COALESCE(SUM(garantia_adelanto), 0)
                    FROM ventas
                    WHERE DATE(garantia_fecha_devolucion) = %s
                      AND estado != 'Anulada'
                      AND COALESCE(garantia_adelanto, 0) > 0
                      AND UPPER(COALESCE(garantia_moneda, 'PEN')) != 'USD'
                      AND COALESCE(garantia_estado, 'NINGUNA') = 'DEVUELTA'
                """, (c_fecha,))
                row_gdev = cursor.fetchone()
                garantias_devueltas_pen = float(row_gdev[0] or 0.0) if row_gdev else 0.0
            except Exception:
                pass

        conf_empresa = _obtener_config_empresa()
        c_msg_emp = conf_empresa["mensaje"]

        lineas_garantia = (1 if garantias_recibidas_pen > 0 else 0) + (1 if garantias_devueltas_pen > 0 else 0)
        alto_cierre = 210 + (lineas_garantia * 5)
        pdf = FPDF(orientation='P', unit='mm', format=(80, alto_cierre))
        pdf.set_margins(5, 5, 5)
        pdf.set_auto_page_break(auto=False, margin=0)

        # Integración de la tipografía PrimaSans (Regular y Bold)
        _registrar_fuentes_primasans(pdf)

        pdf.add_page()

        _dibujar_cabecera_pdf(pdf, conf_empresa, logo_x=7, logo_w=66, espacio_post=2)

        pdf.set_font("PrimaSans", 'B', 10.5)
        pdf.cell(70, 5, txt="CIERRE Y ARQUEO DE CAJA", ln=True, align='C')
        pdf.set_font("PrimaSans", 'B', 8.5)
        pdf.cell(70, 4.5, txt=f"TURNO N°: CC-{c_id:05d}", ln=True, align='C')
        pdf.ln(2)

        y_actual = pdf.get_y()
        pdf.set_draw_color(0, 0, 0)
        pdf.line(5, y_actual, 75, y_actual)
        pdf.ln(2)

        def fila_cie_item(etiqueta, valor, negrita=False, tam=8):
            pdf.set_font("PrimaSans", 'B' if negrita else '', tam)
            pdf.cell(48, 4.5, txt=etiqueta, align='L')
            pdf.cell(22, 4.5, txt=str(valor), ln=True, align='R')

        pdf.set_font("PrimaSans", 'B', 8)
        pdf.cell(24, 4.5, txt="Fecha / Hora:", align='L')
        pdf.set_font("PrimaSans", size=8)
        pdf.cell(46, 4.5, txt=f"{_formatear_fecha_dmy(c_fecha)} {c_hora}", ln=True, align='L')
        pdf.set_font("PrimaSans", 'B', 8)
        pdf.cell(24, 4.5, txt="Responsable:", align='L')
        pdf.set_font("PrimaSans", size=8)
        pdf.cell(46, 4.5, txt=f"{str(c_usr).upper()}", ln=True, align='L')
        pdf.ln(2)

        y_actual = pdf.get_y()
        pdf.set_draw_color(0, 0, 0)
        pdf.line(5, y_actual, 75, y_actual)
        pdf.ln(2)

        pdf.set_font("PrimaSans", 'B', 8.5)
        pdf.cell(70, 4.5, txt="MOVIMIENTOS DE EFECTIVO (CAJA):", ln=True, align='L')
        fila_cie_item("(+) Base Inicial Apertura:", f"S/ {float(c_ape):.2f}")
        fila_cie_item("(+) Ventas en Efectivo:", f"S/ {float(c_vef):.2f}")
        fila_cie_item("(+) Cobranzas de Crédito:", f"S/ {float(c_abo):.2f}")
        if garantias_recibidas_pen > 0:
            fila_cie_item("(+) Garantías Recibidas:", f"S/ {garantias_recibidas_pen:.2f}")
        if garantias_devueltas_pen > 0:
            fila_cie_item("(-) Garantías Devueltas:", f"S/ {garantias_devueltas_pen:.2f}")
        fila_cie_item("(-) Salidas / Gastos del Día:", f"S/ {float(c_gas):.2f}")
        pdf.ln(1)

        y_actual = pdf.get_y()
        pdf.set_draw_color(0, 0, 0)
        pdf.line(5, y_actual, 75, y_actual)
        pdf.ln(2)

        fila_cie_item("(=) TOTAL ESPERADO EN CAJA:", f"S/ {float(c_esp):.2f}", negrita=True, tam=8.5)
        fila_cie_item("(=) EFECTIVO FÍSICO CONTADO:", f"S/ {float(c_fis):.2f}", negrita=True, tam=8.5)
        dif_sign = "+" if float(c_dif) > 0 else ""
        fila_cie_item(f"DIFERENCIA ({c_est}):", f"{dif_sign}S/ {float(c_dif):.2f}", negrita=True, tam=8.5)
        pdf.ln(2)

        y_actual = pdf.get_y()
        pdf.set_draw_color(0, 0, 0)
        pdf.line(5, y_actual, 75, y_actual)
        pdf.ln(2)

        pdf.set_font("PrimaSans", 'B', 8.5)
        pdf.cell(70, 4.5, txt="VENTAS EN OTROS MEDIOS (BANCOS):", ln=True, align='L')
        fila_cie_item("Yape:", f"S/ {float(c_vyp):.2f}")
        fila_cie_item("Transferencias:", f"S/ {float(c_vtr):.2f}")
        fila_cie_item("Tarjetas:", f"S/ {float(c_vta):.2f}")
        fila_cie_item("Dólares Físicos:", f"$ {float(c_vusd):.2f}")

        if c_obs and str(c_obs).strip():
            pdf.ln(2)
            pdf.set_font("PrimaSans", 'B', 8)
            pdf.cell(70, 4, txt="Observaciones:", ln=True, align='L')
            pdf.set_font("PrimaSans", size=8)
            for l_obs in textwrap.wrap(str(c_obs).strip(), width=45):
                pdf.cell(70, 3.8, txt=l_obs, ln=True, align='L')

        pdf.ln(8)
        pdf.set_font("PrimaSans", size=8)
        pdf.cell(70, 4, txt="____________________________", ln=True, align='C')
        pdf.cell(70, 4, txt="Firma de Conformidad del Cajero", ln=True, align='C')

        if c_msg_emp and str(c_msg_emp).strip():
            pdf.ln(3)
            pdf.set_font("PrimaSans", 'B', 8)
            pdf.cell(70, 4.5, txt=str(c_msg_emp).strip(), ln=True, align='C')

        dir_base = os.path.dirname(os.path.abspath(__file__))
        nom_arch = f"cierre_turno_{c_id}_{secrets.token_urlsafe(8)}.pdf"
        ruta_pdf = os.path.join(dir_base, "assets", nom_arch)
        os.makedirs(os.path.dirname(ruta_pdf), exist_ok=True)
        pdf.output(ruta_pdf)

        page.launch_url(f"/{nom_arch}", web_window_name="_blank")
        page.open(ft.SnackBar(ft.Text("✅ Ticket de Cierre de Turno generado en PDF.", color=ft.colors.WHITE), bgcolor=ft.colors.GREEN, duration=4000))

    except Exception as ex:
        print(f"Error generando ticket cierre: {ex}")
        page.open(ft.SnackBar(ft.Text(f"❌ Error al generar ticket cierre: {ex}"), bgcolor=ft.colors.RED))


def exportar_proforma_pdf(page: ft.Page, id_proforma, codigo_proforma=None, tipo_cambio=None, items_cotizacion=None, hora_emision=None, vendedor=None, cliente_datos=None):
    if not codigo_proforma:
        codigo_proforma = f"PF-{int(id_proforma):08d}"

    page.open(ft.SnackBar(ft.Text(f"⏳ Generando PDF de Cotización {codigo_proforma}...", color=ft.colors.BLACK, weight=ft.FontWeight.BOLD), bgcolor=ft.colors.YELLOW))

    try:
        conf_empresa = _obtener_config_empresa()
        c_msg_emp = conf_empresa["mensaje"]

        with obtener_cursor() as cursor:
            try:
                cursor.execute("""
                    SELECT pr.id, pr.fecha_emision, pr.dias_vigencia, pr.total, pr.estado,
                           COALESCE(c.tipo_documento, CASE WHEN LENGTH(TRIM(COALESCE(pr.cliente_dni, ''))) = 11 THEN 'RUC' ELSE 'DNI' END),
                           COALESCE(NULLIF(TRIM(pr.cliente_dni), ''), NULLIF(c.numero_documento, ''), c.dni),
                           COALESCE(NULLIF(TRIM(pr.cliente_nombre), ''), NULLIF(c.nombre_razon_social, ''), c.nombre),
                           COALESCE(NULLIF(TRIM(pr.cliente_celular), ''), c.celular, ''),
                           COALESCE(NULLIF(TRIM(pr.cliente_direccion), ''), c.direccion, 'Tacna')
                    FROM proformas pr
                    LEFT JOIN clientes c ON CAST(pr.id_cliente AS CHAR) COLLATE utf8mb4_general_ci = c.dni COLLATE utf8mb4_general_ci
                    WHERE pr.id = %s
                """, (id_proforma,))
                cabecera = cursor.fetchone()
            except Exception:
                cursor.execute("""
                    SELECT pr.id, pr.fecha_emision, pr.dias_vigencia, pr.total, pr.estado,
                           COALESCE(c.tipo_documento, 'DNI'),
                           COALESCE(NULLIF(c.numero_documento, ''), c.dni),
                           COALESCE(NULLIF(c.nombre_razon_social, ''), c.nombre),
                           COALESCE(c.celular, ''),
                           COALESCE(c.direccion, 'Tacna')
                    FROM proformas pr
                    LEFT JOIN clientes c ON CAST(pr.id_cliente AS CHAR) COLLATE utf8mb4_general_ci = c.dni COLLATE utf8mb4_general_ci
                    WHERE pr.id = %s
                """, (id_proforma,))
                cabecera = cursor.fetchone()

            if tipo_cambio is None:
                try:
                    cursor.execute("SELECT tipo_cambio FROM proformas WHERE id = %s", (id_proforma,))
                    row_tc_pr = cursor.fetchone()
                    if row_tc_pr and row_tc_pr[0] is not None and float(row_tc_pr[0]) > 0:
                        tipo_cambio = float(row_tc_pr[0])
                except Exception:
                    pass

            tiene_cols_ext_dp = False
            try:
                cursor.execute("""
                    SELECT p.nombre, dp.cantidad, dp.precio_unitario, dp.subtotal, p.presentacion,
                           COALESCE(p.precio_uni_pen, 0), COALESCE(p.precio_uni_usd, 0),
                           COALESCE(NULLIF(TRIM(dp.tipo_empaque), ''), 'Unidad'),
                           dp.subtotal_pen, dp.subtotal_usd
                    FROM detalle_proformas dp
                    JOIN productos p ON dp.id_producto = p.id_producto
                    WHERE dp.id_proforma = %s
                """, (id_proforma,))
                detalles_db = cursor.fetchall()
                tiene_cols_ext_dp = True
            except Exception:
                cursor.execute("""
                    SELECT p.nombre, dp.cantidad, dp.precio_unitario, dp.subtotal, p.presentacion,
                           COALESCE(p.precio_uni_pen, 0), COALESCE(p.precio_uni_usd, 0)
                    FROM detalle_proformas dp
                    JOIN productos p ON dp.id_producto = p.id_producto
                    WHERE dp.id_proforma = %s
                """, (id_proforma,))
                detalles_db = cursor.fetchall()

        if not cabecera:
            raise ValueError(f"No se encontró la proforma con ID {id_proforma}.")

        pr_id, pr_fecha, pr_dias, pr_total, pr_estado, c_tipo_doc, c_dni, c_nombre, c_celular, c_dir = cabecera
        if cliente_datos and len(cliente_datos) >= 5:
            c_tipo_doc, c_dni, c_nombre, c_celular, c_dir = cliente_datos
        f_emision_dmy = _formatear_fecha_dmy(pr_fecha)
        h_emision_str = str(hora_emision).strip() if hora_emision else ahora_local().strftime("%H:%M:%S")
        vendedor_str = str(vendedor).strip().upper() if (vendedor and str(vendedor).strip()) else (
            str(getattr(page, "nombre_usuario", "") or "ADMIN").strip().upper()
        )

        detalles = []
        t_pen = 0.0
        t_usd = 0.0
        if items_cotizacion:
            for it in items_cotizacion:
                nom_it, cant_it, emp_it, pu_it, sub_pen_it, sub_usd_it = it
                sp = round(float(sub_pen_it or 0.0), 2)
                su = round(float(sub_usd_it or 0.0), 2)
                t_pen += sp
                t_usd += su
                detalles.append([nom_it, cant_it, emp_it, float(pu_it or 0.0), sp, su])
        else:
            for det in detalles_db:
                if tiene_cols_ext_dp and len(det) >= 10:
                    nom_prod, cant_prod, pu_prod, sub_prod, pres_prod, p_u_pen, p_u_usd, emp_db, sp_db, su_db = det
                else:
                    nom_prod, cant_prod, pu_prod, sub_prod, pres_prod, p_u_pen, p_u_usd = det[:7]
                    emp_db, sp_db, su_db = "UNI", None, None
                cant_int = int(cant_prod or 1)
                pu_fl = float(pu_prod or 0.0)
                sub_fl = float(sub_prod or 0.0)
                p_pen_cat = float(p_u_pen or 0.0)
                p_usd_cat = float(p_u_usd or 0.0)
                if sp_db is not None or su_db is not None:
                    sp = round(float(sp_db or 0.0), 2)
                    su = round(float(su_db or 0.0), 2)
                elif p_pen_cat > 0 and p_usd_cat > 0:
                    sp = round(p_pen_cat * cant_int, 2) if abs(pu_fl - p_usd_cat) < 0.01 else round(sub_fl, 2)
                    su = round(sub_fl, 2) if abs(pu_fl - p_usd_cat) < 0.01 else round(p_usd_cat * cant_int, 2)
                elif p_usd_cat > 0 and p_pen_cat <= 0 and abs(pu_fl - p_usd_cat) < 0.01:
                    sp = 0.0
                    su = round(sub_fl, 2)
                else:
                    sp = round(sub_fl, 2)
                    su = 0.0
                t_pen += sp
                t_usd += su
                detalles.append([nom_prod, cant_int, str(emp_db or "UNI"), pu_fl, sp, su])

        t_pen = round(t_pen, 2)
        t_usd = round(t_usd, 2)

        # Cálculo dinámico del alto del ticket (mismo diseño que Nota de Venta)
        alto_base = 145
        alto_por_producto = 10
        cantidad_productos = len(detalles)
        alto_total = alto_base + (cantidad_productos * alto_por_producto)

        pdf = FPDF(orientation='P', unit='mm', format=(80, alto_total))
        pdf.set_margins(2, 5, 2)
        pdf.set_auto_page_break(auto=False, margin=0)

        _registrar_fuentes_primasans(pdf)

        pdf.add_page()

        # 1. Cabecera con logo e información de empresa
        _dibujar_cabecera_pdf(pdf, conf_empresa, logo_x=7, logo_w=66, espacio_post=3)

        # 2. Título "Proforma" y Serie (idéntico en fuente y tamaño a Nota de Venta)
        pdf.set_font("PrimaSans", 'B', 10)
        pdf.cell(76, 4.2, txt="Proforma", ln=True, align='C')
        pdf.set_font("PrimaSans", 'B', 10)
        pdf.cell(76, 4.8, txt=codigo_proforma, ln=True, align='C')
        pdf.ln(1.5)

        # 3. Datos tabulares del cliente (idéntico a Nota de Venta con 1 espacio y multi_cell)
        margen_izquierdo_tabla = 2
        pdf.set_font("PrimaSans", size=7)
        etiquetas_cab = ("F. Emisión:", "H. Emisión:", "Cliente:", "DNI:", "Dirección:", "Celular:")
        w_etiqueta_cliente = max(pdf.get_string_width(et) for et in etiquetas_cab) + pdf.get_string_width(" ")

        def dibujar_fila_cliente(etiqueta, valor, tam_val=7.5):
            pdf.set_x(margen_izquierdo_tabla)
            pdf.set_font("PrimaSans", size=7)
            pdf.cell(w_etiqueta_cliente, 3.8, txt=f"{str(etiqueta).rstrip(':')}:", ln=0, align='L')

            pdf.set_font("PrimaSans", size=tam_val)
            alto_fila = 4.0 if tam_val > 7 else 3.8
            val_str = str(valor)
            x_val = margen_izquierdo_tabla + w_etiqueta_cliente
            ancho_val = 80 - margen_izquierdo_tabla - x_val
            l_prev = pdf.l_margin
            pdf.set_left_margin(x_val)
            pdf.set_x(x_val)
            pdf.multi_cell(w=ancho_val, h=alto_fila, txt=val_str, border=0, align='L')
            pdf.set_left_margin(l_prev)

        dibujar_fila_cliente("F. Emisión", f_emision_dmy)
        dibujar_fila_cliente("H. Emisión", h_emision_str)
        dibujar_fila_cliente("Cliente", c_nombre if c_nombre else 'VARIOS')
        dibujar_fila_cliente("DNI", _formatear_doc_cliente(c_dni))
        dibujar_fila_cliente("Dirección", c_dir if c_dir else 'Tacna')
        dibujar_fila_cliente("Celular", str(c_celular).strip() if c_celular and str(c_celular).strip() else '-')
        pdf.ln(3)

        # 4. Tabla de Productos Cotizados (idéntica a Nota de Venta: Cant | Unid | Descripción | P.U. | Sub S/ | Sub $)
        y_inicio_tabla = pdf.get_y()
        alto_cabecera = 6.5
        alto_celda = 4

        pdf.set_font("PrimaSans", 'B', 7.5)
        pdf.set_xy(2, y_inicio_tabla)
        pdf.cell(7, alto_cabecera, txt="Cant", border=0, align='C')
        pdf.cell(8, alto_cabecera, txt="Unid", border=0, align='C')
        pdf.cell(31, alto_cabecera, txt="Descripción", border=0, align='L')
        pdf.cell(10, alto_cabecera, txt="P.U.", border=0, align='C')
        pdf.cell(10, alto_cabecera, txt="Sub S/", border=0, align='C')
        pdf.cell(10, alto_cabecera, txt="Sub $", border=0, ln=True, align='C')

        pdf.set_y(y_inicio_tabla + alto_cabecera)
        for det in detalles:
            lineas = textwrap.wrap(str(det[0]), width=20) or [""]
            alto_fila = len(lineas) * alto_celda
            y_fila = pdf.get_y()

            pdf.set_font("PrimaSans", '', 7)

            pdf.set_xy(2, y_fila)
            pdf.cell(7, alto_celda, txt=str(det[1]), border=0, align='C')

            pdf.set_xy(9, y_fila)
            pdf.cell(8, alto_celda, txt=str(det[2][:3]).upper(), border=0, align='C')

            pdf.set_xy(48, y_fila)
            pdf.cell(10, alto_celda, txt=f"{det[3]:.2f}", border=0, align='C')

            pdf.set_xy(58, y_fila)
            pdf.cell(10, alto_celda, txt=f"{det[4]:.2f}", border=0, align='R')

            pdf.set_xy(68, y_fila)
            pdf.cell(10, alto_celda, txt=f"{det[5]:.2f}", border=0, align='R')

            for i, linea in enumerate(lineas):
                pdf.set_xy(17, y_fila + (i * alto_celda))
                pdf.cell(31, alto_celda, txt=linea, border=0, align='L')

            pdf.set_y(y_fila + alto_fila)

        y_fin_tabla = pdf.get_y()

        # Cuadrícula maestra de la tabla (x=2..78, ancho 76mm)
        pdf.set_draw_color(0, 0, 0)
        pdf.rect(2, y_inicio_tabla, 76, y_fin_tabla - y_inicio_tabla)
        pdf.line(2, y_inicio_tabla + alto_cabecera, 78, y_inicio_tabla + alto_cabecera)
        pdf.line(9, y_inicio_tabla, 9, y_fin_tabla)
        pdf.line(17, y_inicio_tabla, 17, y_fin_tabla)
        pdf.line(48, y_inicio_tabla, 48, y_fin_tabla)
        pdf.line(58, y_inicio_tabla, 58, y_fin_tabla)
        pdf.line(68, y_inicio_tabla, 68, y_fin_tabla)

        pdf.ln(2)

        # 5. Totales e importe en letras (Soles y Dólares cuando corresponda)
        filas_totales_pf: list[tuple[str, str]] = []
        if t_pen > 0:
            filas_totales_pf.append(("Total a pagar:", f"S/ {t_pen:.2f}"))
        if t_usd > 0:
            filas_totales_pf.append(("Total a pagar:", f"$ {t_usd:.2f}"))
        x_borde_der_tabla_pf = margen_izquierdo_tabla + 76.0
        _dibujar_bloque_totales_2col(
            pdf,
            filas_totales_pf,
            x_izquierda=margen_izquierdo_tabla,
            x_derecha=x_borde_der_tabla_pf,
            tam_fuente=7.0,
            alto_fila=4.5,
        )

        pdf.ln(2)

        if t_pen > 0:
            pdf.set_x(margen_izquierdo_tabla)
            pdf.set_font("PrimaSans", size=7)
            pdf.write(3.8, "Son: ")
            pdf.set_font("PrimaSans", 'B', 7)
            pdf.write(3.8, f"{monto_a_letras_moneda(t_pen, 'PEN')}\n")

        if t_usd > 0:
            pdf.set_x(margen_izquierdo_tabla)
            pdf.set_font("PrimaSans", size=7)
            pdf.write(3.8, "Son: ")
            pdf.set_font("PrimaSans", 'B', 7)
            pdf.write(3.8, f"{monto_a_letras_moneda(t_usd, 'USD')}\n")

        pdf.ln(2)

        pdf.set_x(margen_izquierdo_tabla)
        pdf.set_font("PrimaSans", 'B', 7)
        pdf.write(4, "Vendedor: ")
        pdf.set_font("PrimaSans", size=7)
        pdf.write(4, f"{vendedor_str}\n")

        _dibujar_bloque_tipo_cambio_pdf(pdf, tipo_cambio, f_emision_dmy, margen_x=margen_izquierdo_tabla)

        if c_msg_emp and str(c_msg_emp).strip():
            pdf.ln(1.5)
            pdf.set_x(margen_izquierdo_tabla)
            pdf.set_font("PrimaSans", 'B', 7)
            pdf.cell(76, 4, txt=str(c_msg_emp).strip(), ln=True, align='C')

        dir_base = os.path.dirname(os.path.abspath(__file__))
        nombre_pdf = f"{codigo_proforma}_{secrets.token_urlsafe(8)}.pdf"
        ruta_pdf = os.path.join(dir_base, "assets", nombre_pdf)
        os.makedirs(os.path.dirname(ruta_pdf), exist_ok=True)
        pdf.output(ruta_pdf)

        page.launch_url(f"/{nombre_pdf}", web_window_name="_blank")
        page.open(ft.SnackBar(ft.Text("✅ ¡Proforma generada en PDF! Se abrió en una pestaña nueva.", color=ft.colors.WHITE, weight=ft.FontWeight.BOLD), bgcolor=ft.colors.GREEN, duration=6000))

    except Exception as e:
        print(f"Error PDF Proforma: {e}")
        page.open(ft.SnackBar(ft.Text(f"❌ Error al exportar proforma: {e}", color=ft.colors.WHITE), bgcolor=ft.colors.RED))


def generar_ticket_proforma_compra(page: ft.Page, items: list, moneda: str = "PEN", usuario_actual: str = "ADMIN"):
    """
    Genera un Ticket Térmico (80 mm) independiente para Borrador / Proforma de Compra.
    - Cabecera minimalista: Solo Logo centrado, Título 'PROFORMA DE COMPRA' y Fecha/Hora (dd/mm/yyyy HH:MM:SS).
    - Prohibido incluir dirección, referencia, celular ni datos comerciales de la tienda.
    - Muestra 'Cotizado por: {usuario_actual}', tabla de productos con empaque y precio,
      y cierre alineado a la derecha con 'Cotización aproximada:' y monto en letras (Python puro).
    """
    if not items:
        page.open(ft.SnackBar(ft.Text("⚠️ Agrega al menos un producto para generar la proforma de compra."), bgcolor=ft.colors.RED))
        return

    page.open(ft.SnackBar(
        ft.Text("⏳ Generando Ticket de Proforma de Compra...", color=ft.colors.BLACK, weight=ft.FontWeight.BOLD),
        bgcolor=ft.colors.YELLOW
    ))

    try:
        es_usd = str(moneda or "PEN").strip().upper() in ("USD", "DOLARES", "DÓLARES", "$")
        simb = "$" if es_usd else "S/"
        dt_now = ahora_local()
        fecha_hora_str = dt_now.strftime("%d/%m/%Y %H:%M:%S")
        responsable_str = (str(usuario_actual).strip() if usuario_actual and str(usuario_actual).strip() else "ADMIN").upper()

        # Preprocesar filas y calcular altura dinámica exacta
        filas_procesadas = []
        total_general = 0.0
        lineas_totales_tabla = 0

        for it in items:
            nom_prod = str(it.get("nombre", "")).strip()
            pres_prod = str(it.get("pres", "")).strip()
            desc_completa = f"{nom_prod} ({pres_prod})" if pres_prod else nom_prod

            cant_cajas = int(it.get("cantidad_cajas", 1) or 1)
            unids_x_caja = int(it.get("unidades_por_caja", 1) or 1)
            nom_empaque = str(it.get("empaque", "")).strip()
            if not nom_empaque:
                nom_empaque = "Unidad" if unids_x_caja == 1 else f"Caja x{unids_x_caja}"
            empaque_col_txt = f"{cant_cajas} {nom_empaque}"

            precio_emp = float(it.get("precio_compra_caja", 0.0) or 0.0)
            subtotal_it = float(it.get("subtotal", cant_cajas * precio_emp) or 0.0)
            total_general += subtotal_it

            lineas_desc = textwrap.wrap(desc_completa, width=16) or [desc_completa]
            lineas_emp = textwrap.wrap(empaque_col_txt, width=11) or [empaque_col_txt]
            num_lineas_fila = max(len(lineas_desc), len(lineas_emp))
            lineas_totales_tabla += num_lineas_fila

            filas_procesadas.append({
                "lineas_desc": lineas_desc,
                "lineas_emp": lineas_emp,
                "num_lineas": num_lineas_fila,
                "precio_str": f"{simb} {precio_emp:,.2f}",
                "subtotal_str": f"{simb} {subtotal_it:,.2f}"
            })

        leyenda_letras = f"SON: {monto_a_letras_moneda(total_general, 'USD' if es_usd else 'PEN').upper()}"
        lineas_letras = textwrap.wrap(leyenda_letras, width=42) or [leyenda_letras]

        alto_base = 88
        alto_celda = 4.0
        alto_total = alto_base + (lineas_totales_tabla * alto_celda) + (len(lineas_letras) * 4.0)

        pdf = FPDF(orientation='P', unit='mm', format=(80, alto_total))
        pdf.set_margins(5, 5, 5)
        pdf.set_auto_page_break(auto=False, margin=0)

        _registrar_fuentes_primasans(pdf)

        pdf.add_page()

        # 1. Cabecera Minimalista Estricta: Solo Logo centrado, Título y Fecha/Hora
        logo_path = _obtener_ruta_logo()
        if logo_path:
            pdf.image(logo_path, x=7, y=5, w=66)
            pdf.ln(21)

        pdf.set_font("PrimaSans", 'B', 10.5)
        pdf.cell(70, 5, txt="Proforma de Compra", ln=True, align='C')

        pdf.set_font("PrimaSans", '', 8)
        pdf.cell(70, 4.2, txt=fecha_hora_str, ln=True, align='C')
        pdf.ln(1.5)

        # 2. Línea separadora fina y Datos del Responsable
        y_sep = pdf.get_y()
        pdf.set_draw_color(120, 120, 120)
        pdf.line(5, y_sep, 75, y_sep)
        pdf.set_draw_color(0, 0, 0)
        pdf.ln(2)

        pdf.set_x(5)
        pdf.set_font("PrimaSans", 'B', 7.5)
        pdf.write(4.2, "Cotizado por: ")
        pdf.set_font("PrimaSans", '', 7.5)
        pdf.write(4.2, f"{responsable_str}\n")
        pdf.ln(2)

        # 3. Tabla Compacta de Productos de Compra (x=5 a x=75, ancho 70mm)
        # Columnas: Producto (26mm: 5..31) | Empaque (16mm: 31..47) | P.Emp (13mm: 47..60) | Total (15mm: 60..75)
        y_inicio_tabla = pdf.get_y()
        alto_cabecera = 6.0

        pdf.set_font("PrimaSans", 'B', 7.2)
        pdf.set_xy(5, y_inicio_tabla)
        pdf.cell(26, alto_cabecera, txt="Producto", border=0, align='L')
        pdf.cell(16, alto_cabecera, txt="Empaque", border=0, align='C')
        pdf.cell(13, alto_cabecera, txt="P. Emp.", border=0, align='R')
        pdf.cell(15, alto_cabecera, txt="Subtotal", border=0, ln=True, align='R')

        pdf.set_y(y_inicio_tabla + alto_cabecera)
        pdf.set_font("PrimaSans", '', 6.8)

        for fp in filas_procesadas:
            y_fila = pdf.get_y()
            alto_fila = fp["num_lineas"] * alto_celda

            for i, l_desc in enumerate(fp["lineas_desc"]):
                pdf.set_xy(5.5, y_fila + (i * alto_celda))
                pdf.cell(25, alto_celda, txt=l_desc, border=0, align='L')

            for j, l_emp in enumerate(fp["lineas_emp"]):
                pdf.set_xy(31, y_fila + (j * alto_celda))
                pdf.cell(16, alto_celda, txt=l_emp, border=0, align='C')

            pdf.set_xy(47, y_fila)
            pdf.cell(12.5, alto_celda, txt=fp["precio_str"], border=0, align='R')

            pdf.set_xy(60, y_fila)
            pdf.cell(14.5, alto_celda, txt=fp["subtotal_str"], border=0, align='R')

            pdf.set_y(y_fila + alto_fila)

        y_fin_tabla = pdf.get_y()

        # Cuadrícula maestra de la tabla
        pdf.set_draw_color(0, 0, 0)
        pdf.rect(5, y_inicio_tabla, 70, y_fin_tabla - y_inicio_tabla)
        pdf.line(5, y_inicio_tabla + alto_cabecera, 75, y_inicio_tabla + alto_cabecera)
        pdf.line(31, y_inicio_tabla, 31, y_fin_tabla)
        pdf.line(47, y_inicio_tabla, 47, y_fin_tabla)
        pdf.line(60, y_inicio_tabla, 60, y_fin_tabla)

        pdf.ln(3)

        # 4. Cierre: Cotización Aproximada y Monto en Letras (Lado Derecho Inferior, alineado al borde de la tabla 5..75)
        _dibujar_bloque_totales_2col(
            pdf,
            [("Cotización aproximada:", f"{simb} {total_general:,.2f}")],
            x_izquierda=5.0,
            x_derecha=75.0,
            tam_fuente=8.5,
            alto_fila=4.8,
        )

        pdf.ln(1)
        pdf.set_font("PrimaSans", 'B', 6.8)
        for linea_l in lineas_letras:
            pdf.set_x(5)
            pdf.cell(70, 3.8, txt=linea_l, ln=True, align='R')

        dir_base = os.path.dirname(os.path.abspath(__file__))
        nombre_pdf = f"Proforma_Compra_{dt_now.strftime('%Y%m%d_%H%M%S')}_{secrets.token_urlsafe(8)}.pdf"
        ruta_pdf = os.path.join(dir_base, "assets", nombre_pdf)
        os.makedirs(os.path.dirname(ruta_pdf), exist_ok=True)
        pdf.output(ruta_pdf)

        page.launch_url(f"/{nombre_pdf}?t={int(dt_now.timestamp())}", web_window_name="_blank")
        page.open(ft.SnackBar(
            ft.Text("✅ ¡Ticket de Proforma de Compra generado! Se abrió en una pestaña nueva.", color=ft.colors.WHITE, weight=ft.FontWeight.BOLD),
            bgcolor=ft.colors.GREEN,
            duration=5000
        ))
    except Exception as ex:
        print(f"Error generando ticket proforma de compra: {ex}")
        page.open(ft.SnackBar(ft.Text(f"❌ Error al generar proforma de compra: {ex}", color=ft.colors.WHITE), bgcolor=ft.colors.RED))
