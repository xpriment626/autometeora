# tests/test_cache.py
import tempfile
import os
import pandas as pd
import pytest
from data.cache import save_market_data, load_market_data, save_pool_config, load_pool_config


class TestCache:
    def test_save_and_load_market_data(self, tmp_path):
        df = pd.DataFrame({
            "timestamp": [1000, 1300, 1600],
            "open": [130.0, 130.5, 131.0],
            "high": [131.0, 131.5, 132.0],
            "low": [129.0, 130.0, 130.5],
            "close": [130.5, 131.0, 131.5],
            "volume": [50000.0, 60000.0, 55000.0],
            "fees": [5.0, 6.0, 5.5],
            "protocol_fees": [0.5, 0.6, 0.55],
        })
        save_market_data(df, tmp_path)
        loaded = load_market_data(tmp_path)
        assert len(loaded) == 3
        assert list(loaded.columns) == list(df.columns)
        assert loaded["close"].iloc[0] == 130.5

    def test_save_and_load_pool_config(self, tmp_path):
        config = {"bin_step": 1, "base_fee_pct": 0.01, "pool_tvl": 769000.0}
        save_pool_config(config, tmp_path)
        loaded = load_pool_config(tmp_path)
        assert loaded["bin_step"] == 1
        assert loaded["pool_tvl"] == 769000.0

    def test_load_missing_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            load_market_data(tmp_path / "nonexistent")
