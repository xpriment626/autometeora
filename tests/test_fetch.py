import json
from unittest.mock import patch, MagicMock
import pytest
from data.fetch import fetch_ohlcv_page, fetch_volume_page, fetch_pool_config

POOL_ADDR = "HTvjzsfX3yU6BUodCjZ5vZkUrAxMDTrBs3CJaq43ashR"


class TestFetchOhlcvPage:
    @patch("data.fetch.requests.get")
    def test_returns_list_of_candles(self, mock_get):
        mock_get.return_value = MagicMock(
            status_code=200,
            json=lambda: [
                {"timestamp": 1000, "open": 130.0, "high": 131.0,
                 "low": 129.0, "close": 130.5, "volume": 50000.0}
            ],
        )
        result = fetch_ohlcv_page(POOL_ADDR, "5m", start_time=900, end_time=1100)
        assert len(result) == 1
        assert result[0]["close"] == 130.5

    @patch("data.fetch.requests.get")
    def test_passes_correct_params(self, mock_get):
        mock_get.return_value = MagicMock(status_code=200, json=lambda: [])
        fetch_ohlcv_page(POOL_ADDR, "5m", start_time=1000, end_time=2000)
        mock_get.assert_called_once()
        call_args = mock_get.call_args
        assert POOL_ADDR in call_args[0][0]
        assert call_args[1]["params"]["timeframe"] == "5m"
        assert call_args[1]["params"]["start_time"] == 1000
        assert call_args[1]["params"]["end_time"] == 2000


class TestFetchPoolConfig:
    @patch("data.fetch.requests.get")
    def test_returns_pool_dict(self, mock_get):
        mock_get.return_value = MagicMock(
            status_code=200,
            json=lambda: {"bin_step": 1, "base_fee_pct": "0.01"},
        )
        result = fetch_pool_config(POOL_ADDR)
        assert result["bin_step"] == 1
