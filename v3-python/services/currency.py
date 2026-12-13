import time
from datetime import datetime, timedelta
from typing import Dict, Optional, Tuple

from config import logger, obtener_fecha_hora_lima
from database import http_client

_LIVE_RATE_TTL_SECONDS = 900
_HIST_RATE_TTL_SECONDS = 86400
_MAX_CACHE_ENTRIES = 256
# Cachea únicamente tasas obtenidas de APIs externas: {(origen, destino, fecha_key): (rate, expires_at)}
_RATE_CACHE: Dict[Tuple[str, str, str], Tuple[float, float]] = {}


def _get_cached_rate(cache_key: Tuple[str, str, str]) -> Optional[float]:
    entry = _RATE_CACHE.get(cache_key)
    if not entry:
        return None
    rate, expires_at = entry
    if time.monotonic() >= expires_at:
        _RATE_CACHE.pop(cache_key, None)
        return None
    return rate


def _store_cached_rate(cache_key: Tuple[str, str, str], rate: float, ttl_seconds: int) -> None:
    if len(_RATE_CACHE) >= _MAX_CACHE_ENTRIES:
        oldest_key = next(iter(_RATE_CACHE))
        _RATE_CACHE.pop(oldest_key, None)
    _RATE_CACHE[cache_key] = (rate, time.monotonic() + ttl_seconds)


async def consultar_tipo_cambio(
    moneda_origen: str, moneda_destino: str = "PEN", fecha: str | None = None
) -> float:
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

    cache_key = (origen, destino, fecha.strip() if is_historical and fecha else f"live:{today_str}")
    cached = _get_cached_rate(cache_key)
    if cached is not None:
        return cached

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
                        val = float(rate)
                        _store_cached_rate(cache_key, val, _LIVE_RATE_TTL_SECONDS)
                        return val
        except Exception as e:
            logger.error(f"Error al consultar API de tipo de cambio en tiempo real: {e}")
    else:
        # 2. Consulta histórica
        # Para USD/PEN y EUR/PEN, usamos el API oficial y gratuito del Banco Central de Reserva del Perú (BCRP)
        series_map = {
            ("USD", "PEN"): "PD04637PD",
            ("EUR", "PEN"): "PD04647PD",
        }
        serie = series_map.get((origen, destino))
        if serie and fecha:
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
                        for period in reversed(periods):
                            values = period.get("values", [])
                            if values and values[0] != "n.d.":
                                val = float(values[0])
                                _store_cached_rate(cache_key, val, _HIST_RATE_TTL_SECONDS)
                                return val
            except Exception as e:
                logger.error(f"Error al consultar API histórica del BCRP para {origen}->{destino} en fecha {fecha}: {e}")

        # Fallback histórico secundario: Frankfurter API (para otras combinaciones de monedas)
        try:
            url = f"https://api.frankfurter.app/{fecha}?from={origen}&to={destino}"
            headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
            res = await http_client.get(url, headers=headers, timeout=10.0)
            if res.status_code == 200:
                data = res.json()
                rates = data.get("rates", {})
                rate = rates.get(destino)
                if rate:
                    val = float(rate)
                    _store_cached_rate(cache_key, val, _HIST_RATE_TTL_SECONDS)
                    return val
        except Exception as e:
            logger.error(f"Error al consultar API histórica Frankfurter para {origen}->{destino} en fecha {fecha}: {e}")

    # Fallback estático estructurado para resiliencia offline/local (no se cachea para reintentar red luego)
    fallbacks = {
        ("USD", "PEN"): 3.75,
        ("EUR", "PEN"): 4.05,
        ("USD", "EUR"): 0.92,
        ("PEN", "USD"): 0.27,
    }
    return fallbacks.get((origen, destino), 1.0)
