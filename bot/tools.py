from typing import Optional
from google.cloud import firestore
from google.adk.tools import ToolContext

from config import logger, obtener_fecha_hora_lima
from database import db
from services.currency import consultar_tipo_cambio
from services.ledger import obtener_o_inicializar_resumen, actualizar_resumen_consolidado, forzar_recalculo_resumen

def obtener_uid_contexto(tool_context: ToolContext) -> Optional[str]:
    """
    Recupera el ID de usuario de la sesión de ADK de forma segura.
    Si no está presente en el state (por ejemplo, en el entorno de pruebas adk web),
    utiliza un usuario de prueba como fallback para que las herramientas no fallen.
    """
    if tool_context.state:
        uid = tool_context.state.get("uid")
        if uid:
            return uid
            
    uid = getattr(tool_context, "user_id", None)
    if uid and uid not in ["user", "default", "guest", ""]:
        return uid
        
    logger.warning("Falta 'uid' en tool_context.state o user_id. Usando fallback 'test_user_adk_1' para adk web.")
    return "test_user_adk_1"


async def registrar_transaccion(
    tool_context: ToolContext,
    monto: float,
    tipo: str,
    categoria: str,
    descripcion: str = "",
    fecha: Optional[str] = None,
    moneda: str = "PEN"
) -> str:
    """
    Registra un nuevo movimiento (ingreso o egreso) en la cuenta de finanzas del usuario.

    Args:
        monto: El monto de dinero. Debe ser positivo y mayor a cero.
        tipo: Debe ser estrictamente 'ingreso' o 'egreso'.
        categoria: Clasificación de la transacción. Elegir entre: 'Comida', 'Transporte', 'Sueldo', 'Hogar', 'Entretenimiento', 'Otros'.
        descripcion: Detalle u observaciones del movimiento (ej: Almuerzo con clientes).
        fecha: Fecha en formato YYYY-MM-DD. Si no se especifica, usar el día de hoy.
        moneda: Código de la moneda en 3 letras (PEN, USD, EUR). Por defecto es PEN.
    """
    uid = obtener_uid_contexto(tool_context)
    if not uid:
        return "Error: Sesión de usuario no inicializada (falta uid)."

    if monto <= 0:
        return "Error: El monto debe ser positivo."
    
    tipo_clean = tipo.lower().strip()
    if tipo_clean not in ["ingreso", "egreso"]:
        return "Error: El tipo debe ser 'ingreso' o 'egreso'."
        
    cat_input = categoria.strip().lower()
    cat_map = {
        "comida": "Comida", "comidas": "Comida", "alimento": "Comida", "alimentos": "Comida", "restaurante": "Comida", "restaurantes": "Comida",
        "transporte": "Transporte", "transportes": "Transporte", "taxi": "Transporte", "taxis": "Transporte", "bus": "Transporte", "pasaje": "Transporte", "pasajes": "Transporte",
        "sueldo": "Sueldo", "sueldos": "Sueldo", "salario": "Sueldo", "ingreso": "Sueldo", "pago": "Sueldo",
        "hogar": "Hogar", "casa": "Hogar", "alquiler": "Hogar", "servicios": "Hogar", "luz": "Hogar", "agua": "Hogar",
        "entretenimiento": "Entretenimiento", "diversion": "Entretenimiento", "cine": "Entretenimiento", "salida": "Entretenimiento", "ocio": "Entretenimiento",
        "otros": "Otros", "otro": "Otros", "varios": "Otros"
    }
    
    cat_clean = cat_map.get(cat_input, "Otros")
    categorias_permitidas = ["Comida", "Transporte", "Sueldo", "Hogar", "Entretenimiento", "Otros"]
    if cat_clean not in categorias_permitidas:
        cat_clean = "Otros"
        
    fecha_str = fecha
    if not fecha_str:
        fecha_str = obtener_fecha_hora_lima().strftime("%Y-%m-%d")
        
    moneda_clean = moneda.upper().strip() if moneda else "PEN"
    monto_final = monto
    tc_info = ""
    
    if moneda_clean != "PEN":
        try:
            tasa = await consultar_tipo_cambio(moneda_clean, "PEN", fecha=fecha_str)
            monto_final = monto * tasa
            tc_info = f" [Equiv. a {moneda_clean} {monto:.2f} con T.C. {tasa:.4f}]"
        except Exception as e:
            logger.error(f"Error al convertir moneda en bot registrar_transaccion: {e}")
        
    doc_data = {
        "monto": float(monto_final),
        "tipo": tipo_clean,
        "categoria": cat_clean,
        "descripcion": f"{descripcion or ''}{tc_info}".strip(),
        "fecha": fecha_str,
        "fecha_registro": obtener_fecha_hora_lima().isoformat()
    }
    
    try:
        ref = db.collection("usuarios").document(uid).collection("transacciones").document()
        await ref.set(doc_data)
        await actualizar_resumen_consolidado(uid, doc_data["monto"], tipo_clean, cat_clean, "adicionar")
        return f"Éxito: Transacción de {tipo_clean} registrada por S/. {monto_final:.2f} en '{cat_clean}' ({doc_data['descripcion'] or 'Sin descripción'}) con fecha {fecha_str}."
    except Exception as e:
        return f"Error al guardar en base de datos: {e}"


async def consultar_balance_actual(
    tool_context: ToolContext,
    moneda_destino: str = "PEN"
) -> str:
    """
    Consulta el saldo neto, ingresos totales y egresos totales acumulados del usuario en Firestore.

    Args:
        moneda_destino: Código opcional de la moneda extranjera a la que convertir el balance (ej. USD, EUR, PEN).
    """
    uid = obtener_uid_contexto(tool_context)
    if not uid:
        return "Error: Sesión de usuario no inicializada (falta uid)."

    try:
        resumen_data = await obtener_o_inicializar_resumen(uid)
        total_ingresos = float(resumen_data.get("total_ingresos", 0.0))
        total_egresos = float(resumen_data.get("total_egresos", 0.0))
        balance_neto = float(resumen_data.get("balance_neto", 0.0))
        
        moneda_clean = moneda_destino.upper().strip() if moneda_destino else "PEN"
        if moneda_clean != "PEN":
            try:
                tasa = await consultar_tipo_cambio("PEN", moneda_clean)
                total_ingresos *= tasa
                total_egresos *= tasa
                balance_neto *= tasa
                return f"Balance Neto: {moneda_clean} {balance_neto:.2f} | Ingresos Totales: {moneda_clean} {total_ingresos:.2f} | Egresos Totales: {moneda_clean} {total_egresos:.2f} (T.C. de PEN a {moneda_clean}: {tasa:.4f})"
            except Exception as e:
                logger.error(f"Error al convertir balance a {moneda_clean}: {e}")
                
        return f"Balance Neto: S/. {balance_neto:.2f} | Ingresos Totales: S/. {total_ingresos:.2f} | Egresos Totales: S/. {total_egresos:.2f}"
    except Exception as e:
        return f"Error al consultar balance: {e}"


async def listar_movimientos_recientes(
    tool_context: ToolContext,
    limite: int = 5
) -> str:
    """
    Retorna una lista de las transacciones financieras más recientes del usuario, ordenadas por fecha.

    Args:
        limite: Límite de transacciones a retornar (ej: 5).
    """
    uid = obtener_uid_contexto(tool_context)
    if not uid:
        return "Error: Sesión de usuario no inicializada (falta uid)."

    try:
        docs = db.collection("usuarios").document(uid).collection("transacciones").order_by("fecha", direction=firestore.Query.DESCENDING).limit(limite).stream()
        lines = []
        async for doc in docs:
            data = doc.to_dict()
            lines.append(f"- [{data.get('fecha')}] {data.get('tipo').upper()} S/. {data.get('monto'):.2f} en '{data.get('categoria')}' - {data.get('descripcion') or 'Sin descripción'}")
        
        if not lines:
            return "No hay transacciones registradas."
        return "\n".join(lines)
    except Exception as e:
        return f"Error al obtener movimientos: {e}"


async def buscar_transaccion_extrema(
    tool_context: ToolContext,
    tipo_filtro: str = "todos",
    orden: str = "mayor"
) -> str:
    """
    Busca la transacción más alta (mayor monto) o más baja (menor monto) del usuario. 
    Ideal para preguntas como 'cuál fue mi mayor gasto', 'mi ingreso más alto', o 'el gasto más pequeño'.

    Args:
        tipo_filtro: Filtrar por 'ingreso', 'egreso' o 'todos'.
        orden: 'mayor' para obtener la de monto más alto, o 'menor' para la de monto más bajo.
    """
    uid = obtener_uid_contexto(tool_context)
    if not uid:
        return "Error: Sesión de usuario no inicializada (falta uid)."

    try:
        direction = firestore.Query.DESCENDING if orden == "mayor" else firestore.Query.ASCENDING
        query = db.collection("usuarios").document(uid).collection("transacciones")
        
        if tipo_filtro != "todos":
            query = query.where("tipo", "==", tipo_filtro.lower())
            
        query = query.order_by("monto", direction=direction).limit(1)
        docs = query.stream()
        
        elegida = None
        async for doc in docs:
            elegida = doc.to_dict()
            elegida["id"] = doc.id
            break
            
        if not elegida:
            return "VACIO|No se encontraron transacciones con ese filtro."
            
        return f"ENCONTRADA|{elegida.get('tipo','').upper()}|S/. {float(elegida.get('monto',0)):.2f}|{elegida.get('categoria','')}|{elegida.get('descripcion','Sin descripción')}|{elegida.get('fecha','')}"
        
    except Exception as err:
        logger.info(f"Índice compuesto no disponible, utilizando fallback de proyección en memoria: {err}")
        try:
            docs = db.collection("usuarios").document(uid).collection("transacciones").select(["monto", "tipo", "categoria", "descripcion", "fecha"]).stream()
            todas = []
            async for doc in docs:
                data = doc.to_dict()
                data["id"] = doc.id
                if tipo_filtro != "todos" and data.get("tipo", "").lower() != tipo_filtro.lower():
                    continue
                todas.append(data)
            
            if not todas:
                return "VACIO|No se encontraron transacciones con ese filtro."
            
            if orden == "mayor":
                elegida = max(todas, key=lambda x: float(x.get("monto", 0)))
            else:
                elegida = min(todas, key=lambda x: float(x.get("monto", 0)))
            
            return f"ENCONTRADA|{elegida.get('tipo','').upper()}|S/. {float(elegida.get('monto',0)):.2f}|{elegida.get('categoria','')}|{elegida.get('descripcion','Sin descripción')}|{elegida.get('fecha','')}"
        except Exception as e:
            return f"ERROR|Error al buscar transacción: {e}"


async def buscar_transacciones_por_categoria(
    tool_context: ToolContext,
    categoria: str,
    limite: int = 5
) -> str:
    """
    Busca transacciones filtradas por categoría específica. 
    Ideal para preguntas como 'cuánto gasté en comida', 'mis gastos de transporte' o 'movimientos de entretenimiento'.

    Args:
        categoria: La categoría a filtrar: 'Comida', 'Transporte', 'Sueldo', 'Hogar', 'Entretenimiento' u 'Otros'.
        limite: Cantidad máxima de resultados a retornar (por defecto 5).
    """
    uid = obtener_uid_contexto(tool_context)
    if not uid:
        return "Error: Sesión de usuario no inicializada (falta uid)."

    try:
        docs = db.collection("usuarios").document(uid).collection("transacciones").where("categoria", "==", categoria).order_by("fecha", direction=firestore.Query.DESCENDING).limit(limite).stream()
        lines = []
        total = 0.0
        async for doc in docs:
            data = doc.to_dict()
            monto = float(data.get("monto", 0))
            total += monto
            lines.append(f"- [{data.get('fecha')}] {data.get('tipo','').upper()} S/. {monto:.2f} - {data.get('descripcion') or 'Sin descripción'}")
        
        if not lines:
            return f"VACIO|No hay transacciones en la categoría '{categoria}'."
        return f"DATOS|{categoria}|{len(lines)}|S/. {total:.2f}|\n" + "\n".join(lines)
    except Exception as e:
        return f"ERROR|Error al buscar por categoría: {e}"


async def obtener_resumen_por_categorias(
    tool_context: ToolContext
) -> str:
    """
    Genera un desglose de gastos e ingresos agrupados por categoría. 
    Ideal para preguntas como 'en qué gasto más', 'dame un resumen por categorías' o 'desglose de mis finanzas'.
    """
    uid = obtener_uid_contexto(tool_context)
    if not uid:
        return "Error: Sesión de usuario no inicializada (falta uid)."

    try:
        resumen_data = await obtener_o_inicializar_resumen(uid)
        categorias = resumen_data.get("categorias", {})
        if not categorias:
            return "VACIO|No hay transacciones registradas."
        
        lines = []
        for cat, vals in sorted(categorias.items(), key=lambda x: float(x[1].get("egresos", 0.0)), reverse=True):
            count = vals.get("count", 0)
            if count <= 0:
                continue
            ing = float(vals.get("ingresos", 0.0))
            egr = float(vals.get("egresos", 0.0))
            neto = ing - egr
            lines.append(f"{cat}|{count}|{ing:.2f}|{egr:.2f}|{neto:.2f}")
        
        if not lines:
            return "VACIO|No hay transacciones registradas."
        return "RESUMEN|" + ";".join(lines)
    except Exception as e:
        return f"ERROR|Error al generar resumen: {e}"


async def ejecutar_consulta_financiera(
    tool_context: ToolContext,
    fecha_inicio: Optional[str] = None,
    fecha_fin: Optional[str] = None,
    categoria: Optional[str] = None,
    monto_minimo: Optional[float] = None,
    monto_maximo: Optional[float] = None,
    tipo: Optional[str] = None,
    texto_busqueda: Optional[str] = None,
    limite: int = 10
) -> str:
    """
    Busca y filtra transacciones del usuario de manera avanzada y flexible por rango de fechas, montos mínimos/máximos, tipo, categoría y palabra clave en la descripción/concepto.

    Args:
        fecha_inicio: Fecha de inicio en formato YYYY-MM-DD (opcional).
        fecha_fin: Fecha de fin en formato YYYY-MM-DD (opcional).
        categoria: Categoría exacta a filtrar (opcional): 'Comida', 'Transporte', 'Sueldo', 'Hogar', 'Entretenimiento', 'Otros'.
        monto_minimo: Monto mínimo de la transacción (opcional).
        monto_maximo: Monto máximo de la transacción (opcional).
        tipo: Tipo de transacción (opcional): 'ingreso' o 'egreso'.
        texto_busqueda: Palabra o frase para buscar coincidencias (insensible a mayúsculas) en la descripción o concepto (ej: 'metro', 'tambo', 'luz') (opcional).
        limite: Límite máximo de resultados (opcional, por defecto 10).
    """
    uid = obtener_uid_contexto(tool_context)
    if not uid:
        return "Error: Sesión de usuario no inicializada (falta uid)."

    try:
        docs = db.collection("usuarios").document(uid).collection("transacciones").select(["monto", "tipo", "categoria", "descripcion", "fecha", "fecha_registro"]).stream()
        resultados = []
        async for doc in docs:
            data = doc.to_dict()
            
            if tipo and data.get("tipo", "").lower() != tipo.lower():
                continue
            if categoria and data.get("categoria", "").lower() != categoria.lower():
                continue
            if monto_minimo and float(data.get("monto", 0.0)) < float(monto_minimo):
                continue
            if monto_maximo and float(data.get("monto", 0.0)) > float(monto_maximo):
                continue
            if fecha_inicio and data.get("fecha", "") < fecha_inicio:
                continue
            if fecha_fin and data.get("fecha", "") > fecha_fin:
                continue
            if texto_busqueda:
                search_term = texto_busqueda.lower()
                desc = data.get("descripcion", "").lower()
                cat = data.get("categoria", "").lower()
                if search_term not in desc and search_term not in cat:
                    continue
                
            resultados.append(data)
            
        resultados.sort(key=lambda x: x.get("fecha", ""), reverse=True)
        subset = resultados[:limite]
        
        if not subset:
            return "VACIO|No se encontraron transacciones con los criterios especificados."
            
        lines = []
        total_monto = 0.0
        for r in subset:
            m = float(r.get("monto", 0.0))
            total_monto += m
            lines.append(f"- [{r.get('fecha')}] {r.get('tipo','').upper()} S/. {m:.2f} en '{r.get('categoria')}' - {r.get('descripcion') or 'Sin descripción'}")
            
        return f"DATOS|{len(resultados)}|S/. {total_monto:.2f}|" + "\n".join(lines)
    except Exception as e:
        return f"ERROR|Error al ejecutar consulta: {e}"


async def verificar_consistencia_datos(
    tool_context: ToolContext
) -> str:
    """
    Verifica si la suma matemática de todas las transacciones individuales coincide con el resumen consolidado en Firestore.
    """
    uid = obtener_uid_contexto(tool_context)
    if not uid:
        return "Error: Sesión de usuario no inicializada (falta uid)."

    try:
        # 1. Obtener todas las transacciones individuales
        docs = db.collection("usuarios").document(uid).collection("transacciones").select(["monto", "tipo"]).stream()
        sum_ingresos = 0.0
        sum_egresos = 0.0
        async for doc in docs:
            data = doc.to_dict()
            monto = float(data.get("monto", 0.0))
            tipo = data.get("tipo", "").lower()
            if tipo == "ingreso":
                sum_ingresos += monto
            elif tipo == "egreso":
                sum_egresos += monto
        
        sum_neto = sum_ingresos - sum_egresos
        
        # 2. Obtener resumen consolidado actual
        resumen = await obtener_o_inicializar_resumen(uid)
        resumen_ingresos = float(resumen.get("total_ingresos", 0.0))
        resumen_egresos = float(resumen.get("total_egresos", 0.0))
        resumen_neto = float(resumen.get("balance_neto", 0.0))
        
        # 3. Comparar
        diff_ingresos = abs(sum_ingresos - resumen_ingresos)
        diff_egresos = abs(sum_egresos - resumen_egresos)
        diff_neto = abs(sum_neto - resumen_neto)
        
        umbral = 0.01
        if diff_ingresos < umbral and diff_egresos < umbral and diff_neto < umbral:
            return f"CONSISTENTE|El balance de tu cuenta es consistente. Suma de transacciones: Ingresos S/. {sum_ingresos:.2f}, Egresos S/. {sum_egresos:.2f}, Neto S/. {sum_neto:.2f}. Resumen en base de datos: Ingresos S/. {resumen_ingresos:.2f}, Egresos S/. {resumen_egresos:.2f}, Neto S/. {resumen_neto:.2f}. Todo coincide perfectamente."
        else:
            return f"INCONSISTENTE|Se detectaron discrepancias entre las transacciones individuales y el balance consolidado.\n- Transacciones: Ingresos S/. {sum_ingresos:.2f}, Egresos S/. {sum_egresos:.2f}, Neto S/. {sum_neto:.2f}.\n- Resumen consolidado: Ingresos S/. {resumen_ingresos:.2f}, Egresos S/. {resumen_egresos:.2f}, Neto S/. {resumen_neto:.2f}.\n\n⚠️ Por favor, ejecuta la herramienta 'reparar_balances_desalineados' para recalcular el balance consolidado y sanar los datos automáticamente."
    except Exception as e:
        return f"ERROR|No se pudo verificar la consistencia de los datos: {e}"


async def reparar_balances_desalineados(
    tool_context: ToolContext
) -> str:
    """
    Borra el resumen consolidado general y lo recalcula sumando de forma atómica todas las transacciones individuales en la base de datos.
    """
    uid = obtener_uid_contexto(tool_context)
    if not uid:
        return "Error: Sesión de usuario no inicializada (falta uid)."

    try:
        nuevo_resumen = await forzar_recalculo_resumen(uid)
        if not nuevo_resumen:
            return "ERROR|No se pudo recalcular el resumen."
        
        res_ingresos = float(nuevo_resumen.get("total_ingresos", 0.0))
        res_egresos = float(nuevo_resumen.get("total_egresos", 0.0))
        res_neto = float(nuevo_resumen.get("balance_neto", 0.0))
        
        return f"CORREGIDO|Éxito: El balance consolidado ha sido recalculado desde cero a partir de tus transacciones individuales. Nuevo Balance Consolidado:\n- Ingresos Totales: S/. {res_ingresos:.2f}\n- Egresos Totales: S/. {res_egresos:.2f}\n- Saldo Neto: S/. {res_neto:.2f}"
    except Exception as e:
        return f"ERROR|No se pudo completar la reparación: {e}"


async def registrar_deuda(
    tool_context: ToolContext,
    persona: str,
    monto: float,
    tipo: str,
    descripcion: str = ""
) -> str:
    """
    Registra una deuda activa o cuenta por cobrar.

    Args:
        persona: Nombre de la persona involucrada.
        monto: Monto de la deuda (debe ser positivo).
        tipo: Tipo de deuda. Debe ser estrictamente 'debo' (si yo le debo a la persona) o 'me_deben' (si la persona me debe a mí).
        descripcion: Detalle u observaciones opcionales de la deuda.
    """
    uid = obtener_uid_contexto(tool_context)
    if not uid:
        return "Error: Sesión de usuario no inicializada (falta uid)."

    if monto <= 0:
        return "Error: El monto de la deuda debe ser positivo."
    tipo_clean = tipo.lower().strip()
    if tipo_clean not in ["debo", "me_deben"]:
        return "Error: El tipo de deuda debe ser 'debo' o 'me_deben'."
    
    try:
        ref = db.collection("usuarios").document(uid).collection("deudas").document()
        doc_data = {
            "persona": persona.strip(),
            "monto": float(monto),
            "tipo": tipo_clean,
            "descripcion": descripcion.strip(),
            "fecha_registro": obtener_fecha_hora_lima().isoformat(),
            "activo": True
        }
        await ref.set(doc_data)
        tipo_label = "le debes a" if tipo_clean == "debo" else "te debe"
        return f"Éxito: Deuda registrada. Ahora {tipo_label} {persona} la suma de S/. {monto:.2f}."
    except Exception as e:
        return f"Error al registrar la deuda en base de datos: {e}"


async def listar_deudas(
    tool_context: ToolContext
) -> str:
    """
    Lista todas las deudas y cuentas por cobrar activas del usuario.
    """
    uid = obtener_uid_contexto(tool_context)
    if not uid:
        return "Error: Sesión de usuario no inicializada (falta uid)."

    try:
        docs = db.collection("usuarios").document(uid).collection("deudas").where("activo", "==", True).stream()
        lines = []
        async for doc in docs:
            data = doc.to_dict()
            tipo_label = "Debes a" if data.get("tipo") == "debo" else "Te debe"
            desc = f" ({data.get('descripcion')})" if data.get("descripcion") else ""
            lines.append(f"- {tipo_label} {data.get('persona')}: S/. {data.get('monto'):.2f}{desc}")
        
        if not lines:
            return "No tienes deudas ni cuentas por cobrar registradas."
        return "Cuentas y Deudas Activas:\n" + "\n".join(lines)
    except Exception as e:
        return f"Error al listar las deudas: {e}"


async def registrar_recordatorio(
    tool_context: ToolContext,
    titulo: str,
    fecha: str,
    descripcion: str = ""
) -> str:
    """
    Registra un recordatorio con fecha y título.

    Args:
        titulo: Título o asunto del recordatorio.
        fecha: Fecha del recordatorio en formato YYYY-MM-DD.
        descripcion: Descripción u observaciones opcionales del recordatorio.
    """
    uid = obtener_uid_contexto(tool_context)
    if not uid:
        return "Error: Sesión de usuario no inicializada (falta uid)."

    try:
        ref = db.collection("usuarios").document(uid).collection("recordatorios").document()
        doc_data = {
            "titulo": titulo.strip(),
            "fecha": fecha.strip(),
            "descripcion": descripcion.strip(),
            "fecha_registro": obtener_fecha_hora_lima().isoformat(),
            "activo": True
        }
        await ref.set(doc_data)
        return f"Éxito: Recordatorio guardado para el {fecha}: '{titulo}'."
    except Exception as e:
        return f"Error al registrar recordatorio en base de datos: {e}"


async def listar_recordatorios(
    tool_context: ToolContext
) -> str:
    """
    Retorna la lista de todos los recordatorios activos y pendientes del usuario.
    """
    uid = obtener_uid_contexto(tool_context)
    if not uid:
        return "Error: Sesión de usuario no inicializada (falta uid)."

    try:
        docs = db.collection("usuarios").document(uid).collection("recordatorios").where("activo", "==", True).stream()
        lines = []
        async for doc in docs:
            data = doc.to_dict()
            desc = f" - {data.get('descripcion')}" if data.get('descripcion') else ""
            lines.append(f"- [{data.get('fecha')}] {data.get('titulo')}{desc}")
        
        if not lines:
            return "No tienes recordatorios pendientes."
        return "Recordatorios Pendientes:\n" + "\n".join(lines)
    except Exception as e:
        return f"Error al obtener recordatorios: {e}"


async def calcular_fecha_relativa(
    expresion: str
) -> str:
    """
    Calcula una fecha exacta en formato AAAA-MM-DD a partir de expresiones de tiempo relativas (ej. 'fin de semana pasado', 'hace 3 dias').

    Args:
        expresion: La expresión de tiempo relativa (ej. 'fin de semana pasado', 'hace 5 dias').
    """
    from datetime import timedelta
    ahora = obtener_fecha_hora_lima()
    exp = expresion.lower().strip()
    
    try:
        if "hoy" in exp:
            dt = ahora
        elif "ayer" in exp:
            dt = ahora - timedelta(days=1)
        elif "anteayer" in exp:
            dt = ahora - timedelta(days=2)
        elif "hace" in exp and "dia" in exp:
            import re
            nums = re.findall(r'\d+', exp)
            if nums:
                dt = ahora - timedelta(days=int(nums[0]))
            else:
                dt = ahora
        elif "fin de semana pasado" in exp:
            dias_al_domingo = (ahora.weekday() - 6) % 7
            if dias_al_domingo == 0:
                dias_al_domingo = 7
            domingo_pasado = ahora - timedelta(days=dias_al_domingo)
            sabado_pasado = domingo_pasado - timedelta(days=1)
            return f"RANGO|{sabado_pasado.strftime('%Y-%m-%d')}|{domingo_pasado.strftime('%Y-%m-%d')}"
        else:
            return f"FECHA|{ahora.strftime('%Y-%m-%d')}"
        return f"FECHA|{dt.strftime('%Y-%m-%d')}"
    except Exception as e:
        return f"ERROR|No se pudo calcular la fecha: {e}"


async def guardar_dato_perfil(
    tool_context: ToolContext,
    clave: str,
    valor: str
) -> str:
    """
    Guarda o actualiza una preferencia, hecho o dato importante sobre el perfil o gustos del usuario en su memoria.

    Args:
        clave: La clave identificadora del dato en minúsculas y sin espacios (ej. 'comida_favorita', 'meta_ahorro', 'esposa').
        valor: La información a recordar sobre el usuario.
    """
    uid = obtener_uid_contexto(tool_context)
    if not uid:
        return "Error: Sesión de usuario no inicializada (falta uid)."

    try:
        clave_clean = clave.strip().lower().replace(" ", "_")
        ref = db.collection("usuarios").document(uid).collection("perfil").document(clave_clean)
        await ref.set({
            "valor": valor.strip(),
            "fecha_registro": obtener_fecha_hora_lima().isoformat()
        })
        return f"Éxito: Recordaré que '{clave_clean}' es '{valor.strip()}'."
    except Exception as e:
        return f"Error al guardar dato en perfil: {e}"


async def obtener_datos_perfil(
    tool_context: ToolContext
) -> str:
    """
    Recupera y lista todos los hechos, datos y preferencias guardados en el perfil de memoria del usuario.
    """
    uid = obtener_uid_contexto(tool_context)
    if not uid:
        return "Error: Sesión de usuario no inicializada (falta uid)."

    try:
        docs = db.collection("usuarios").document(uid).collection("perfil").stream()
        lines = []
        async for doc in docs:
            data = doc.to_dict()
            lines.append(f"- {doc.id}: {data.get('valor')}")
        
        if not lines:
            return "No hay preferencias o hechos registrados sobre el usuario en su perfil."
        return "Hechos y Preferencias del Usuario:\n" + "\n".join(lines)
    except Exception as e:
        return f"Error al obtener datos de perfil: {e}"

