# data/cache.py
import json
from pathlib import Path
import pandas as pd

MARKET_DATA_FILE = "market_data.parquet"
POOL_CONFIG_FILE = "pool_config.json"


def save_market_data(df: pd.DataFrame, cache_dir: Path) -> None:
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    df.to_parquet(cache_dir / MARKET_DATA_FILE, index=False)


def load_market_data(cache_dir: Path) -> pd.DataFrame:
    path = Path(cache_dir) / MARKET_DATA_FILE
    if not path.exists():
        raise FileNotFoundError(f"No market data at {path}")
    return pd.read_parquet(path)


def save_pool_config(config: dict, cache_dir: Path) -> None:
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    with open(cache_dir / POOL_CONFIG_FILE, "w") as f:
        json.dump(config, f, indent=2)


def load_pool_config(cache_dir: Path) -> dict:
    path = Path(cache_dir) / POOL_CONFIG_FILE
    if not path.exists():
        raise FileNotFoundError(f"No pool config at {path}")
    with open(path) as f:
        return json.load(f)
