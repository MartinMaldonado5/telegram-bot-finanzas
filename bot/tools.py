from typing import Optional
from google.cloud import firestore
from config import logger, obtener_fecha_hora_lima
from database import db
from services.currency import consultar_tipo_cambio
from services.ledger import obtener_o_inicializar_resumen, actualizar_resumen_consolidado

class BotTools:
    """
    Clase contenedor para las herramientas cognitivas del Bot de Telegram.
    Permite encapsular y aislar el contexto de sesión de cada usuario (uid, chat_id, nombre).
    """
    def __init__(self, uid: str, chat_id: int, nombre_usuario: str):
        self.uid = uid
        self.chat_id = chat_id
        self.nombre_usuario = nombre_usuario

    async def registrar_transaccion(self, monto: float, tipo: str, categoria: str, descripcion: str = "", fecha: str = None, moneda: str = "PEN") -> str:
        if monto <= 0:
            return "Error: El monto debe ser positivo."
        
        tipo_clean = tipo.lower().strip()
        if tipo_clean not in ["ingreso", "egreso"]:
            return "Error: El tipo debe ser 'ingreso' o 'egreso'."
            
        cat_clean = categoria.strip()
        categorias_permitidas = ["Comida", "Transporte", "Sueldo", "Hogar", "Entretenimiento", "Otros"]
        if cat_clean not in categorias_permitidas:
            return f"Error: Categoría inválida. Debe ser una de: {', '.join(categorias_permitidas)}"
            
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
            ref = db.collection("usuarios").document(self.uid).collection("transacciones").document()
            await ref.set(doc_data)
            await actualizar_resumen_consolidado(self.uid, doc_data["monto"], tipo_clean, cat_clean, "adicionar")
            return f"Éxito: Transacción de {tipo_clean} registrada por S/. {monto_final:.2f} en '{cat_clean}' ({doc_data['descripcion'] or 'Sin descripción'}) con fecha {fecha_str}."
        except Exception as e:
            return f"Error al guardar en base de datos: {e}"

    async def consultar_balance_actual(self) -> str:
        try:
            resumen_data = await obtener_o_inicializar_resumen(self.uid)
            total_ingresos = float(resumen_data.get("total_ingresos", 0.0))
            total_egresos = float(resumen_data.get("total_egresos", 0.0))
            balance_neto = float(resumen_data.get("balance_neto", 0.0))
            return f"Balance Neto: S/. {balance_neto:.2f} | Ingresos Totales: S/. {total_ingresos:.2f} | Egresos Totales: S/. {total_egresos:.2f}"
        except Exception as e:
            return f"Error al consultar balance: {e}"

    async def listar_movimientos_recientes(self, limite: int = 5) -> str:
        try:
            docs = db.collection("usuarios").document(self.uid).collection("transacciones").order_by("fecha", direction=firestore.Query.DESCENDING).limit(limite).stream()
            lines = []
            async for doc in docs:
                data = doc.to_dict()
                lines.append(f"- [{data.get('fecha')}] {data.get('tipo').upper()} S/. {data.get('monto'):.2f} en '{data.get('categoria')}' - {data.get('descripcion') or 'Sin descripción'}")
            
            if not lines:
                return "No hay transacciones registradas."
            return "\n".join(lines)
        except Exception as e:
            return f"Error al obtener movimientos: {e}"

    async def buscar_transaccion_extrema(self, tipo_filtro: str = "todos", orden: str = "mayor") -> str:
        try:
            direction = firestore.Query.DESCENDING if orden == "mayor" else firestore.Query.ASCENDING
            query = db.collection("usuarios").document(self.uid).collection("transacciones")
            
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
                docs = db.collection("usuarios").document(self.uid).collection("transacciones").select(["monto", "tipo", "categoria", "descripcion", "fecha"]).stream()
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

    async def buscar_transacciones_por_categoria(self, categoria: str, limite: int = 5) -> str:
        try:
            docs = db.collection("usuarios").document(self.uid).collection("transacciones").where("categoria", "==", categoria).order_by("fecha", direction=firestore.Query.DESCENDING).limit(limite).stream()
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

    async def obtener_resumen_por_categorias(self) -> str:
        try:
            resumen_data = await obtener_o_inicializar_resumen(self.uid)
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
        self,
        fecha_inicio: Optional[str] = None,
        fecha_fin: Optional[str] = None,
        categoria: Optional[str] = None,
        monto_minimo: Optional[float] = None,
        monto_maximo: Optional[float] = None,
        tipo: Optional[str] = None,
        limite: int = 10
    ) -> str:
        try:
            docs = db.collection("usuarios").document(self.uid).collection("transacciones").select(["monto", "tipo", "categoria", "descripcion", "fecha", "fecha_registro"]).stream()
            resultados = []
            async for doc in docs:
                data = doc.to_dict()
                
                # Filtros en memoria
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
