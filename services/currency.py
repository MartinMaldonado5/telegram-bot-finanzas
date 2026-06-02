from typing import Optional
from datetime import datetime, timedelta
from config import obtener_fecha_hora_lima, logger
from database import http_client

async def consultar_tipo_cambio(moneda_origen: str, moneda_destino: str = "PEN", fecha: Optional[str] = None) -> float:
    """
    Consulta el tipo de cambio oficial (en tiempo real o histórico) entre dos monedas.
    Retorna el factor de conversión (ej. cuántos Soles es 1 Dólar).
    """
    origen = moneda_origen.upper().strip()
    destino = moneda_destino.upper().strip()
    
    if origen == destino:
        return 1.0
        
    today_str = obtener_fecha_hora_lima().strftime("%Y-%m-%d")
    is_historical = False
    
    if fecha:
        try:
            if fecha < today_str:
                is_historical = True
        except Exception:
            pass
            
    if not is_historical:
        # 1. Consulta en tiempo real con open.er-api.com
        try:
            res = await http_client.get(f"https://open.er-api.com/v6/latest/{origen}", timeout=10.0)
            if res.status_code == 200:
                data = res.json()
                if data.get("result") == "success":
                    rates = data.get("rates", {})
                    rate = rates.get(destino)
                    if rate:
                        return float(rate)
        except Exception as e:
            logger.error(f"Error al consultar API de tipo de cambio en tiempo real: {e}")
    else:
        # 2. Consulta histórica
        # Para USD/PEN y EUR/PEN, usamos el API oficial y gratuito del Banco Central de Reserva del Perú (BCRP)
        series_map = {
            ("USD", "PEN"): "PD04637PD",
            ("EUR", "PEN"): "PD04647PD"
        }
        serie = series_map.get((origen, destino))
        if serie:
            try:
                # El BCRP no publica fines de semana ni feriados. Consultamos un rango de 7 días hacia atrás
                fecha_dt = datetime.strptime(fecha, "%Y-%m-%d")
                fecha_ini_dt = fecha_dt - timedelta(days=7)
                fecha_ini_str = fecha_ini_dt.strftime("%Y-%m-%d")
                
                url = f"https://estadisticas.bcrp.gob.pe/estadisticas/series/api/{serie}/json/{fecha_ini_str}/{fecha}/esp"
                headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
                res = await http_client.get(url, headers=headers, timeout=10.0)
                if res.status_code == 200:
                    data = res.json()
                    periods = data.get("periods", [])
                    if periods:
                        # Obtener el último período con un valor válido (no "n.d.")
                        for period in reversed(periods):
                            values = period.get("values", [])
                            if values and values[0] != "n.d.":
                                return float(values[0])
            except Exception as e:
                logger.error(f"Error al consultar API histórica del BCRP para {origen}->{destino} en fecha {fecha}: {e}")
                
        # Fallback histórico secundario: Frankfurter API (para otras combinaciones de monedas)
        # Nota: Frankfurter no soporta PEN, pero sí USD/EUR etc.
        try:
            url = f"https://api.frankfurter.app/{fecha}?from={origen}&to={destino}"
            headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
            res = await http_client.get(url, headers=headers, timeout=10.0)
            if res.status_code == 200:
                data = res.json()
                rates = data.get("rates", {})
                rate = rates.get(destino)
                if rate:
                    return float(rate)
        except Exception as e:
            logger.error(f"Error al consultar API histórica Frankfurter para {origen}->{destino} en fecha {fecha}: {e}")
            
    # Fallback estático estructurado para resiliencia offline/local
    fallbacks = {
        ("USD", "PEN"): 3.75,
        ("EUR", "PEN"): 4.05,
        ("USD", "EUR"): 0.92,
        ("PEN", "USD"): 0.27,
    }
    return fallbacks.get((origen, destino), 1.0)
