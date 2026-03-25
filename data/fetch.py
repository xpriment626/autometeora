import time
import requests

BASE_URL = "https://dlmm.datapi.meteora.ag"
MAX_RETRIES = 3
RETRY_DELAY = 2


def _get_with_retry(url: str, params: dict) -> dict | list:
    assert MAX_RETRIES > 0, "MAX_RETRIES must be positive"
    for attempt in range(MAX_RETRIES):
        try:
            resp = requests.get(url, params=params, timeout=30)
            resp.raise_for_status()
            return resp.json()
        except (requests.RequestException, ValueError) as e:
            if attempt == MAX_RETRIES - 1:
                raise
            time.sleep(RETRY_DELAY * (2 ** attempt))


def fetch_ohlcv_page(
    pool_addr: str, timeframe: str, start_time: int, end_time: int
) -> list[dict]:
    """Fetch one page of OHLCV candles (max 100 per request)."""
    url = f"{BASE_URL}/pools/{pool_addr}/ohlcv"
    params = {"timeframe": timeframe, "start_time": start_time, "end_time": end_time}
    result = _get_with_retry(url, params)
    return result if isinstance(result, list) else []


def fetch_volume_page(
    pool_addr: str, timeframe: str, start_time: int, end_time: int
) -> list[dict]:
    """Fetch one page of volume/fee history (max 100 per request)."""
    url = f"{BASE_URL}/pools/{pool_addr}/volume/history"
    params = {"timeframe": timeframe, "start_time": start_time, "end_time": end_time}
    result = _get_with_retry(url, params)
    return result if isinstance(result, list) else []


def fetch_pool_config(pool_addr: str) -> dict:
    """Fetch current pool configuration snapshot."""
    url = f"{BASE_URL}/pools/{pool_addr}"
    return _get_with_retry(url, {})
