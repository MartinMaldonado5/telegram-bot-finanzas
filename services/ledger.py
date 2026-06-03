from google.cloud import firestore
from config import logger
from database import db

async def obtener_o_inicializar_resumen(uid: str) -> dict:
    """
    Obtiene el resumen consolidado en O(1) lecturas.
    Si no existe, se calcula en caliente (migración auto-healing para retrocompatibilidad)
    y se guarda en la base de datos de forma permanente.
    """
    if not db:
        return {}
    try:
        ref_resumen = db.collection("usuarios").document(uid).collection("resumen").document("general")
        doc_snap = await ref_resumen.get()
        if doc_snap.exists:
            return doc_snap.to_dict()
            
        # MIGRACIÓN AUTO-HEALING: Calcular a partir de las transacciones existentes
        logger.info(f"⚡ MIGRACIÓN: Inicializando en caliente resumen consolidado para el usuario: {uid}")
        total_ingresos = 0.0
        total_egresos = 0.0
        categorias = {}
        
        docs = db.collection("usuarios").document(uid).collection("transacciones").select(["monto", "tipo", "categoria"]).stream()
        async for doc in docs:
            data = doc.to_dict()
            monto = float(data.get("monto", 0.0))
            tipo = data.get("tipo", "").lower()
            categoria = data.get("categoria", "Otros").strip()
            
            if not categoria:
                categoria = "Otros"
                
            if categoria not in categorias:
                categorias[categoria] = {"ingresos": 0.0, "egresos": 0.0, "count": 0}
                
            categorias[categoria]["count"] += 1
            if tipo == "ingreso":
                total_ingresos += monto
                categorias[categoria]["ingresos"] += monto
            elif tipo == "egreso":
                total_egresos += monto
                categorias[categoria]["egresos"] += monto
                
        balance_neto = total_ingresos - total_egresos
        resumen_data = {
            "total_ingresos": total_ingresos,
            "total_egresos": total_egresos,
            "balance_neto": balance_neto,
            "categorias": categorias
        }
        
        await ref_resumen.set(resumen_data)
        logger.info(f"✨ MIGRACIÓN EXITOSA: Resumen general creado para {uid}.")
        return resumen_data
    except Exception as e:
        logger.error(f"Error al obtener o inicializar resumen para {uid}: {e}")
        return {}

async def actualizar_resumen_consolidado(uid: str, monto: float, tipo: str, categoria: str, operacion: str = "adicionar"):
    """
    Actualiza de forma incremental e incrementalmente en O(1) el resumen consolidado del usuario.
    operacion: 'adicionar' (al registrar) o 'eliminar' (al borrar)
    """
    if not db:
        return
    try:
        signo = 1 if operacion == "adicionar" else -1
        monto_ajustado = float(monto) * signo
        
        inc_ingresos = monto_ajustado if tipo == "ingreso" else 0.0
        inc_egresos = monto_ajustado if tipo == "egreso" else 0.0
        inc_neto = inc_ingresos - inc_egresos
        
        # Asegurarse de que el resumen exista (si no, se inicializa primero)
        await obtener_o_inicializar_resumen(uid)
        
        ref_resumen = db.collection("usuarios").document(uid).collection("resumen").document("general")
        
        categoria_clean = categoria.strip() if categoria else "Otros"
        if not categoria_clean:
            categoria_clean = "Otros"
            
        data_update = {
            "total_ingresos": firestore.Increment(inc_ingresos),
            "total_egresos": firestore.Increment(inc_egresos),
            "balance_neto": firestore.Increment(inc_neto),
            f"categorias.{categoria_clean}.ingresos": firestore.Increment(inc_ingresos),
            f"categorias.{categoria_clean}.egresos": firestore.Increment(inc_egresos),
            f"categorias.{categoria_clean}.count": firestore.Increment(1 * signo)
        }
        
        await ref_resumen.set(data_update, merge=True)
        logger.info(f"📊 Resumen consolidado {operacion} exitosamente para {uid}. Cambio Neto: S/. {inc_neto:.2f}")
    except Exception as e:
        logger.error(f"Error al actualizar de forma incremental el resumen para {uid}: {e}")

async def forzar_recalculo_resumen(uid: str) -> dict:
    """
    Elimina el resumen consolidado general existente y lo vuelve a calcular sumando todas las transacciones.
    Retorna el nuevo resumen.
    """
    if not db:
        return {}
    try:
        ref_resumen = db.collection("usuarios").document(uid).collection("resumen").document("general")
        await ref_resumen.delete()
        logger.info(f"♻️ Forzando recalculo completo de resumen para usuario {uid}...")
        return await obtener_o_inicializar_resumen(uid)
    except Exception as e:
        logger.error(f"Error al forzar recalculo del resumen para {uid}: {e}")
        return {}

