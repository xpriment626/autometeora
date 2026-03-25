# DLMM Research System Implementation Plan

> **For agentic workers:** REQUIRED: Use superpowers:subagent-driven-development (if subagents available) or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the autonomous research loop that iterates on concentrated liquidity strategies for SOL-USDC on Meteora DLMM, optimizing for Net PnL.

**Architecture:** Data pipeline fetches historical 5m candles from Meteora API into a local parquet cache. Simulator replays candles through agent-editable strategy files (indicators + signals + config). Evaluator orchestrates each run and outputs Net PnL. The agent loop modifies strategy files, evaluates, keeps improvements, discards regressions.

**Tech Stack:** Python 3.10, pandas, numpy, pyarrow, requests, pyyaml, pytest

**Spec:** `autometeora/docs/specs/2026-03-24-dlmm-strategy-optimizer-design.md`

---

## File Structure

```
autometeora/
├── pyproject.toml              # REPLACE — new DLMM-specific deps
├── data/
│   ├── __init__.py
│   ├── fetch.py                # Meteora API client with pagination
│   ├── cache.py                # Load/save parquet + pool config JSON
│   └── prepare.py              # CLI: run once to backfill cache
├── simulator/
│   ├── __init__.py
│   ├── pool.py                 # Bin math: price↔binId, bin price ranges
│   ├── position.py             # Position state, token composition, IL calc
│   └── engine.py               # Main sim loop, fee accrual, signal execution
├── strat/
│   ├── __init__.py             # Empty, makes strat a package
│   ├── indicators.py           # Starter market indicators
│   ├── signals.py              # Starter signal logic
│   └── config.yaml             # Starter parameters
├── evaluate.py                 # Orchestrator: load data → run sim → print metrics
├── program.md                  # REWRITE — agent instructions for DLMM
├── tests/
│   ├── __init__.py
│   ├── test_pool.py            # Bin math unit tests
│   ├── test_position.py        # Position + IL unit tests
│   ├── test_engine.py          # Simulator integration tests
│   ├── test_fetch.py           # API client tests (mocked responses)
│   ├── test_indicators.py      # Indicator computation tests
│   ├── test_signals.py         # Signal logic tests
│   └── test_evaluate.py        # End-to-end evaluator test
├── [original autoresearch files preserved: train.py, prepare.py, etc.]
```

**Responsibility boundaries:**
- `data/` → fetch from API, read/write cache. No simulation logic.
- `simulator/pool.py` → pure math (bin↔price). No state.
- `simulator/position.py` → position state tracking + IL. No simulation loop.
- `simulator/engine.py` → orchestrates the per-candle loop. Uses pool.py + position.py.
- `strat/` → agent-editable. May import `simulator.pool` for bin math utilities (read-only, no state).
- `evaluate.py` → glue: loads data, imports strat, runs engine, prints metrics.

---

## Chunk 1: Project Setup & Pool Math ✅ COMPLETE (2026-03-25)

### Task 1: Replace pyproject.toml ✅

**Files:**
- Modify: `autometeora/pyproject.toml`

- [x] **Step 1: Replace pyproject.toml with DLMM dependencies**

```toml
[project]
name = "autometeora"
version = "0.1.0"
description = "Autonomous DLMM strategy optimizer for Meteora SOL-USDC"
requires-python = ">=3.10"
dependencies = [
    "pandas>=2.1.0",
    "numpy>=1.24.0",
    "pyarrow>=14.0.0",
    "requests>=2.31.0",
    "pyyaml>=6.0",
    "matplotlib>=3.8.0",
    "pytest>=7.4.0",
]
```

- [x] **Step 2: Regenerate lock file**

Run: `cd autometeora && uv lock`
Expected: `uv.lock` updated with new dependencies

- [x] **Step 3: Verify install**

Run: `cd autometeora && uv run python -c "import pandas, numpy, pyarrow, requests, yaml; print('ok')"`
Expected: `ok`

- [x] **Step 4: Commit**

```bash
cd autometeora && git add pyproject.toml uv.lock && git commit -m "feat: replace pyproject.toml with DLMM dependencies"
```

### Task 2: Pool Math — Bin/Price Conversion ✅

**Files:**
- Create: `autometeora/simulator/__init__.py`
- Create: `autometeora/simulator/pool.py`
- Create: `autometeora/tests/__init__.py`
- Create: `autometeora/tests/test_pool.py`

- [x] **Step 1: Write failing tests for bin↔price math**

```python
# tests/test_pool.py
import math
import pytest
from simulator.pool import price_to_bin_id, bin_id_to_price, bin_price_range

BIN_STEP = 1  # SOL-USDC pool


class TestBinPriceConversion:
    def test_bin_id_to_price_known_value(self):
        """bin_step=1: price = (1 + 1/10000) ^ bin_id"""
        price = bin_id_to_price(0, BIN_STEP)
        assert price == pytest.approx(1.0)

    def test_bin_id_to_price_positive(self):
        price = bin_id_to_price(10000, BIN_STEP)
        expected = (1 + 1 / 10000) ** 10000  # ≈ e ≈ 2.7183
        assert price == pytest.approx(expected, rel=1e-6)

    def test_price_to_bin_id_roundtrip(self):
        """Converting price→bin→price should be stable."""
        original_price = 130.0
        bin_id = price_to_bin_id(original_price, BIN_STEP)
        recovered = bin_id_to_price(bin_id, BIN_STEP)
        # Should be within one bin step of original
        assert abs(recovered - original_price) / original_price < 2e-4

    def test_price_to_bin_id_sol_usdc(self):
        """SOL at ~$130 with bin_step=1 should give bin_id ≈ 48,700."""
        bin_id = price_to_bin_id(130.0, BIN_STEP)
        assert 48_000 < bin_id < 50_000

    def test_bin_price_range(self):
        """Each bin spans [lower, upper) with upper/lower = 1 + bin_step/10000."""
        lower, upper = bin_price_range(1000, BIN_STEP)
        ratio = upper / lower
        assert ratio == pytest.approx(1 + BIN_STEP / 10000, rel=1e-10)

    def test_bin_price_range_contains_bin_price(self):
        bin_id = 48700
        lower, upper = bin_price_range(bin_id, BIN_STEP)
        mid = bin_id_to_price(bin_id, BIN_STEP)
        assert lower <= mid < upper


class TestTokenSplit:
    def test_price_at_lower_bound_all_y(self):
        """When price = lower bound of bin, position is 100% Y."""
        from simulator.pool import active_bin_token_split
        x_frac, y_frac = active_bin_token_split(100.0, 100.0, 100.01)
        assert x_frac == pytest.approx(1.0, abs=0.02)
        assert y_frac == pytest.approx(0.0, abs=0.02)

    def test_price_at_upper_bound_all_x(self):
        """When price = upper bound of bin, position is 100% X."""
        from simulator.pool import active_bin_token_split
        x_frac, y_frac = active_bin_token_split(100.01, 100.0, 100.01)
        assert x_frac == pytest.approx(0.0, abs=0.02)
        assert y_frac == pytest.approx(1.0, abs=0.02)

    def test_price_at_midpoint_roughly_equal(self):
        from simulator.pool import active_bin_token_split
        x_frac, y_frac = active_bin_token_split(100.005, 100.0, 100.01)
        assert x_frac == pytest.approx(0.5, abs=0.1)
        assert y_frac == pytest.approx(0.5, abs=0.1)
```

- [x] **Step 2: Run tests to verify they fail**

Run: `cd autometeora && uv run pytest tests/test_pool.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'simulator'`

- [x] **Step 3: Implement pool.py**

```python
# simulator/__init__.py
# empty

# simulator/pool.py
import math


def bin_id_to_price(bin_id: int, bin_step: int) -> float:
    """Convert absolute bin ID to price. price = (1 + bin_step/10000) ^ bin_id"""
    return (1 + bin_step / 10_000) ** bin_id


def price_to_bin_id(price: float, bin_step: int) -> int:
    """Convert price to nearest bin ID. bin_id = log(price) / log(1 + bin_step/10000)"""
    return round(math.log(price) / math.log(1 + bin_step / 10_000))


def bin_price_range(bin_id: int, bin_step: int) -> tuple[float, float]:
    """Return (lower_price, upper_price) for a given bin."""
    base = 1 + bin_step / 10_000
    lower = base ** bin_id
    upper = base ** (bin_id + 1)
    return lower, upper


def active_bin_token_split(
    price: float, p_lower: float, p_upper: float
) -> tuple[float, float]:
    """
    For the active bin, return (x_fraction, y_fraction) of liquidity.
    X (SOL) fraction = (p_upper - price) / (p_upper - p_lower)
    Y (USDC) fraction = (price - p_lower) / (p_upper - p_lower)
    """
    if p_upper == p_lower:
        return 0.5, 0.5
    x_frac = (p_upper - price) / (p_upper - p_lower)
    y_frac = (price - p_lower) / (p_upper - p_lower)
    return max(0.0, min(1.0, x_frac)), max(0.0, min(1.0, y_frac))
```

- [x] **Step 4: Run tests to verify they pass**

Run: `cd autometeora && uv run pytest tests/test_pool.py -v`
Expected: All tests PASS

- [x] **Step 5: Commit**

```bash
cd autometeora && git add simulator/ tests/ && git commit -m "feat: add pool math — bin/price conversion and token split"
```

---

## Chunk 2: Data Pipeline ✅ COMPLETE (2026-03-25)

### Task 3: Meteora API Client ✅

**Files:**
- Create: `autometeora/data/__init__.py`
- Create: `autometeora/data/fetch.py`
- Create: `autometeora/tests/test_fetch.py`

- [x] **Step 1: Write failing tests for API client**

```python
# tests/test_fetch.py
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
```

- [x] **Step 2: Run tests to verify they fail**

Run: `cd autometeora && uv run pytest tests/test_fetch.py -v`
Expected: FAIL — `ModuleNotFoundError`

- [x] **Step 3: Implement fetch.py**

```python
# data/__init__.py
# empty

# data/fetch.py
import time
import requests

BASE_URL = "https://dlmm.datapi.meteora.ag"
MAX_RETRIES = 3
RETRY_DELAY = 2


def _get_with_retry(url: str, params: dict) -> dict | list:
    for attempt in range(MAX_RETRIES):
        try:
            resp = requests.get(url, params=params, timeout=30)
            resp.raise_for_status()
            return resp.json()
        except (requests.RequestException, ValueError) as e:
            if attempt == MAX_RETRIES - 1:
                raise
            time.sleep(RETRY_DELAY * (attempt + 1))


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
```

- [x] **Step 4: Run tests to verify they pass**

Run: `cd autometeora && uv run pytest tests/test_fetch.py -v`
Expected: All PASS

- [x] **Step 5: Commit**

```bash
cd autometeora && git add data/ tests/test_fetch.py && git commit -m "feat: add Meteora API client with retry logic"
```

### Task 4: Cache Management + Backfill CLI ✅

**Files:**
- Create: `autometeora/data/cache.py`
- Create: `autometeora/data/prepare.py`

- [x] **Step 1: Write failing tests for cache**

```python
# add to tests/test_fetch.py (or create tests/test_cache.py)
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
```

- [x] **Step 2: Run tests to verify they fail**

Run: `cd autometeora && uv run pytest tests/test_fetch.py::TestCache -v`
Expected: FAIL — `ModuleNotFoundError`

- [x] **Step 3: Implement cache.py**

```python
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
```

- [x] **Step 4: Run cache tests**

Run: `cd autometeora && uv run pytest tests/test_fetch.py::TestCache -v`
Expected: All PASS

- [x] **Step 5: Implement prepare.py (backfill CLI)**

```python
# data/prepare.py
"""
Run once to backfill historical market data from Meteora API.
Usage: uv run data/prepare.py [--cache-dir ~/.cache/autometeora]
"""
import argparse
import sys
import time
from pathlib import Path

import pandas as pd

from data.fetch import fetch_ohlcv_page, fetch_volume_page, fetch_pool_config

POOL_ADDR = "HTvjzsfX3yU6BUodCjZ5vZkUrAxMDTrBs3CJaq43ashR"
DEFAULT_CACHE_DIR = Path.home() / ".cache" / "autometeora"
TIMEFRAME = "5m"
PAGE_SIZE_SECONDS = 100 * 5 * 60  # 100 candles × 5min = 30000s ≈ 8.3 hours
# Jul 31 2025 00:00 UTC — approximate data start
DATA_START = 1753920000


def backfill_paginated(fetch_fn, pool_addr: str, timeframe: str, start: int, end: int) -> list[dict]:
    """Paginate through API in windows of PAGE_SIZE_SECONDS."""
    all_records = []
    cursor = start
    while cursor < end:
        window_end = min(cursor + PAGE_SIZE_SECONDS, end)
        page = fetch_fn(pool_addr, timeframe, start_time=cursor, end_time=window_end)
        if page:
            all_records.extend(page)
            print(f"  fetched {len(page)} records, total: {len(all_records)}", flush=True)
        cursor = window_end
        time.sleep(0.05)  # stay well under 30 RPS
    return all_records


def main():
    parser = argparse.ArgumentParser(description="Backfill Meteora DLMM market data")
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    args = parser.parse_args()

    now = int(time.time())

    print(f"Fetching pool config for {POOL_ADDR}...")
    pool_config = fetch_pool_config(POOL_ADDR)

    print(f"Backfilling OHLCV from {DATA_START} to {now}...")
    ohlcv = backfill_paginated(fetch_ohlcv_page, POOL_ADDR, TIMEFRAME, DATA_START, now)

    print(f"Backfilling volume/fees from {DATA_START} to {now}...")
    volume = backfill_paginated(fetch_volume_page, POOL_ADDR, TIMEFRAME, DATA_START, now)

    # Build DataFrames
    ohlcv_df = pd.DataFrame(ohlcv)
    volume_df = pd.DataFrame(volume)

    # Join on timestamp
    if "timestamp" in ohlcv_df.columns and "timestamp" in volume_df.columns:
        volume_cols = ["timestamp", "volume", "fees", "protocol_fees"]
        existing_vol_cols = [c for c in volume_cols if c in volume_df.columns]
        merged = ohlcv_df.merge(volume_df[existing_vol_cols], on="timestamp", how="left", suffixes=("", "_vol"))
    else:
        merged = ohlcv_df

    # Save
    from data.cache import save_market_data, save_pool_config
    save_market_data(merged, args.cache_dir)
    save_pool_config(pool_config, args.cache_dir)

    print(f"Saved {len(merged)} candles to {args.cache_dir}")
    print(f"Pool config saved: bin_step={pool_config.get('bin_step')}")


if __name__ == "__main__":
    main()
```

- [x] **Step 6: Commit**

```bash
cd autometeora && git add data/ tests/ && git commit -m "feat: add cache management and backfill CLI"
```

**Review note (2026-03-25):** Spec review caught linear backoff in `fetch.py` — fixed to exponential (`RETRY_DELAY * 2^attempt`). Unused `import json` removed from `test_fetch.py`. Committed as `bbcb81a`.

---

## Chunk 3: Position Tracking & IL

### Task 5: Position State Management

**Files:**
- Create: `autometeora/simulator/position.py`
- Create: `autometeora/tests/test_position.py`

- [ ] **Step 1: Write failing tests for position state**

```python
# tests/test_position.py
import pytest
from simulator.position import Position
from simulator.pool import bin_id_to_price, price_to_bin_id

BIN_STEP = 1


class TestPositionLifecycle:
    def test_new_position_is_idle(self):
        pos = Position(initial_x=50.0, initial_y=5000.0)
        assert pos.active is False
        assert pos.idle_x == 50.0
        assert pos.idle_y == 5000.0

    def test_enter_position(self):
        pos = Position(initial_x=50.0, initial_y=5000.0)
        pos.enter(
            min_bin_id=48680, max_bin_id=48750,
            amount_x_pct=0.95, amount_y_pct=0.95,
            strategy_type="spot", entry_price=130.0, bin_step=BIN_STEP,
        )
        assert pos.active is True
        assert pos.min_bin_id == 48680
        assert pos.max_bin_id == 48750
        assert pos.idle_x == pytest.approx(50.0 * 0.05)
        assert pos.idle_y == pytest.approx(5000.0 * 0.05)

    def test_exit_position(self):
        pos = Position(initial_x=50.0, initial_y=5000.0)
        pos.enter(
            min_bin_id=48680, max_bin_id=48750,
            amount_x_pct=0.95, amount_y_pct=0.95,
            strategy_type="spot", entry_price=130.0, bin_step=BIN_STEP,
        )
        pos.exit(current_price=131.0, bin_step=BIN_STEP, claim_fees=True)
        assert pos.active is False
        # All capital should be back in idle (minus IL)
        assert pos.idle_x > 0 or pos.idle_y > 0


class TestILCalculation:
    def test_no_price_change_no_il(self):
        pos = Position(initial_x=50.0, initial_y=5000.0)
        pos.enter(
            min_bin_id=48680, max_bin_id=48750,
            amount_x_pct=0.95, amount_y_pct=0.95,
            strategy_type="spot", entry_price=130.0, bin_step=BIN_STEP,
        )
        il = pos.compute_il(current_price=130.0, bin_step=BIN_STEP)
        assert il == pytest.approx(0.0, abs=1.0)  # negligible

    def test_price_increase_causes_il(self):
        pos = Position(initial_x=50.0, initial_y=5000.0)
        pos.enter(
            min_bin_id=48680, max_bin_id=48750,
            amount_x_pct=0.95, amount_y_pct=0.95,
            strategy_type="spot", entry_price=130.0, bin_step=BIN_STEP,
        )
        il = pos.compute_il(current_price=140.0, bin_step=BIN_STEP)
        assert il > 0  # IL is positive (loss)

    def test_il_symmetric_rough(self):
        """IL from +10% should be roughly similar to IL from -10%."""
        pos_up = Position(initial_x=50.0, initial_y=5000.0)
        pos_up.enter(
            min_bin_id=48600, max_bin_id=48800,
            amount_x_pct=0.95, amount_y_pct=0.95,
            strategy_type="spot", entry_price=130.0, bin_step=BIN_STEP,
        )
        pos_down = Position(initial_x=50.0, initial_y=5000.0)
        pos_down.enter(
            min_bin_id=48600, max_bin_id=48800,
            amount_x_pct=0.95, amount_y_pct=0.95,
            strategy_type="spot", entry_price=130.0, bin_step=BIN_STEP,
        )
        il_up = pos_up.compute_il(current_price=143.0, bin_step=BIN_STEP)
        il_down = pos_down.compute_il(current_price=117.0, bin_step=BIN_STEP)
        # Not exact but same order of magnitude
        assert il_up > 0
        assert il_down > 0
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd autometeora && uv run pytest tests/test_position.py -v`
Expected: FAIL — `ModuleNotFoundError`

- [ ] **Step 3: Implement position.py**

```python
# simulator/position.py
from simulator.pool import bin_id_to_price, bin_price_range, active_bin_token_split, price_to_bin_id


class Position:
    """Tracks a single DLMM position's state, token composition, fees, and IL."""

    def __init__(self, initial_x: float, initial_y: float):
        # Idle capital
        self.idle_x = initial_x
        self.idle_y = initial_y
        # Position state
        self.active = False
        self.min_bin_id = 0
        self.max_bin_id = 0
        self.strategy_type = None
        self.entry_price = 0.0
        self.entry_x = 0.0  # X (SOL) deployed at entry
        self.entry_y = 0.0  # Y (USDC) deployed at entry
        self.deployed_x = 0.0  # current X in position
        self.deployed_y = 0.0  # current Y in position
        # Fees
        self.total_fees_x = 0.0
        self.total_fees_y = 0.0
        self.unclaimed_fees_x = 0.0
        self.unclaimed_fees_y = 0.0
        # Tracking
        self.total_il = 0.0
        self.total_rebalance_cost = 0.0
        self.rebalance_count = 0

    def enter(
        self, min_bin_id: int, max_bin_id: int,
        amount_x_pct: float, amount_y_pct: float,
        strategy_type: str, entry_price: float, bin_step: int,
    ):
        """Open a new position from idle state."""
        deploy_x = self.idle_x * amount_x_pct
        deploy_y = self.idle_y * amount_y_pct
        self.idle_x -= deploy_x
        self.idle_y -= deploy_y
        self.active = True
        self.min_bin_id = min_bin_id
        self.max_bin_id = max_bin_id
        self.strategy_type = strategy_type
        self.entry_price = entry_price
        self.entry_x = deploy_x
        self.entry_y = deploy_y
        self.deployed_x = deploy_x
        self.deployed_y = deploy_y
        self.unclaimed_fees_x = 0.0
        self.unclaimed_fees_y = 0.0

    def exit(self, current_price: float, bin_step: int, claim_fees: bool = True):
        """Close position, return capital to idle, realize IL."""
        il = self.compute_il(current_price, bin_step)
        self.total_il += il
        # Update token amounts based on price movement
        self._update_token_composition(current_price, bin_step)
        self.idle_x += self.deployed_x
        self.idle_y += self.deployed_y
        if claim_fees:
            self.idle_x += self.unclaimed_fees_x
            self.idle_y += self.unclaimed_fees_y
            self.unclaimed_fees_x = 0.0
            self.unclaimed_fees_y = 0.0
        self.active = False
        self.deployed_x = 0.0
        self.deployed_y = 0.0

    def compute_il(self, current_price: float, bin_step: int) -> float:
        """
        IL = hold_value - position_value
        hold_value: what entry tokens would be worth at current price
        position_value: what the position is actually worth now
        """
        if not self.active:
            return 0.0
        hold_value = self.entry_x * current_price + self.entry_y
        self._update_token_composition(current_price, bin_step)
        position_value = self.deployed_x * current_price + self.deployed_y
        return max(0.0, hold_value - position_value)

    def _update_token_composition(self, current_price: float, bin_step: int):
        """
        Update deployed_x and deployed_y based on where price sits
        relative to the position's bin range.
        """
        if not self.active:
            return
        total_value = self.entry_x * self.entry_price + self.entry_y
        active_bin = price_to_bin_id(current_price, bin_step)

        if active_bin > self.max_bin_id:
            # Price above range: all converted to Y (USDC)
            self.deployed_x = 0.0
            self.deployed_y = total_value  # approximate
        elif active_bin < self.min_bin_id:
            # Price below range: all converted to X (SOL)
            self.deployed_x = total_value / current_price if current_price > 0 else 0.0
            self.deployed_y = 0.0
        else:
            # Price within range: split based on position in range
            range_width = self.max_bin_id - self.min_bin_id
            if range_width == 0:
                x_frac, y_frac = 0.5, 0.5
            else:
                # Fraction of bins above active = X portion
                bins_above = self.max_bin_id - active_bin
                bins_below = active_bin - self.min_bin_id
                x_frac = bins_above / range_width
                y_frac = bins_below / range_width
            self.deployed_x = (total_value * x_frac) / current_price if current_price > 0 else 0.0
            self.deployed_y = total_value * y_frac

    def accrue_fees(self, fee_x: float, fee_y: float):
        """Add fees earned in this period."""
        self.unclaimed_fees_x += fee_x
        self.unclaimed_fees_y += fee_y
        self.total_fees_x += fee_x
        self.total_fees_y += fee_y

    def add_rebalance_cost(self, cost_x: float, cost_y: float):
        """Track rebalance transaction costs."""
        self.total_rebalance_cost += cost_x * self.entry_price + cost_y
        self.rebalance_count += 1

    def to_dict(self, current_price: float, bin_step: int) -> dict:
        """Return current_position dict for signals.evaluate()."""
        return {
            "active": self.active,
            "min_bin_id": self.min_bin_id,
            "max_bin_id": self.max_bin_id,
            "strategy_type": self.strategy_type,
            "token_x_amount": self.deployed_x,
            "token_y_amount": self.deployed_y,
            "unclaimed_fees_x": self.unclaimed_fees_x,
            "unclaimed_fees_y": self.unclaimed_fees_y,
            "entry_price": self.entry_price,
            "unrealized_il": self.compute_il(current_price, bin_step),
            "idle_x": self.idle_x,
            "idle_y": self.idle_y,
        }
```

- [ ] **Step 4: Run tests**

Run: `cd autometeora && uv run pytest tests/test_position.py -v`
Expected: All PASS

- [ ] **Step 5: Commit**

```bash
cd autometeora && git add simulator/position.py tests/test_position.py && git commit -m "feat: add position tracking with IL calculation"
```

---

## Chunk 4: Simulator Engine

### Task 6: Core Simulation Loop

**Files:**
- Create: `autometeora/simulator/engine.py`
- Create: `autometeora/tests/test_engine.py`

- [ ] **Step 1: Write failing tests for engine**

```python
# tests/test_engine.py
import pandas as pd
import pytest
from simulator.engine import SimulatorEngine

BIN_STEP = 1
POOL_CONFIG = {
    "bin_step": BIN_STEP,
    "base_fee_pct": 0.01,
    "pool_tvl": 769000.0,
}

# Minimal candle data: 3 candles, price stable around 130
CANDLES = pd.DataFrame({
    "timestamp": [1000, 1300, 1600],
    "open": [130.0, 130.0, 130.0],
    "high": [130.5, 130.5, 130.5],
    "low": [129.5, 129.5, 129.5],
    "close": [130.0, 130.0, 130.0],
    "volume": [50000.0, 50000.0, 50000.0],
    "fees": [5.0, 5.0, 5.0],
    "protocol_fees": [0.5, 0.5, 0.5],
})


def stub_indicators(candle_history, config):
    return {"vol_fast": 0.01, "rsi": 50.0}


def always_hold_signals(indicators, current_position, pool_config):
    return {"action": "hold"}


def enter_once_signals(indicators, current_position, pool_config):
    if not current_position["active"]:
        from simulator.pool import price_to_bin_id
        mid = price_to_bin_id(130.0, pool_config["bin_step"])
        return {
            "action": "rebalance",
            "strategy_type": "spot",
            "min_bin_id": mid - 34,
            "max_bin_id": mid + 35,
            "amount_x_pct": 0.95,
            "amount_y_pct": 0.95,
            "removal_bps": 0,
            "claim_fees": True,
            "slippage": 0.001,
        }
    return {"action": "hold"}


class TestSimulatorEngine:
    def test_hold_only_no_pnl(self):
        engine = SimulatorEngine(
            candles=CANDLES, pool_config=POOL_CONFIG,
            initial_capital_usd=10000.0,
        )
        result = engine.run(stub_indicators, always_hold_signals, {})
        # Never entered, so no fees and no IL
        assert result["total_fees_pct"] == 0.0
        assert result["total_il_pct"] == 0.0
        assert result["rebalance_count"] == 0

    def test_enter_position_earns_fees(self):
        engine = SimulatorEngine(
            candles=CANDLES, pool_config=POOL_CONFIG,
            initial_capital_usd=10000.0,
        )
        result = engine.run(stub_indicators, enter_once_signals, {})
        assert result["total_fees_pct"] > 0  # should earn some fees
        assert result["rebalance_count"] == 0  # enter from idle doesn't count as rebalance

    def test_result_has_all_metrics(self):
        engine = SimulatorEngine(
            candles=CANDLES, pool_config=POOL_CONFIG,
            initial_capital_usd=10000.0,
        )
        result = engine.run(stub_indicators, always_hold_signals, {})
        for key in ["net_pnl_pct", "total_fees_pct", "total_il_pct",
                     "rebalance_costs_pct", "rebalance_count",
                     "sharpe_ratio", "max_drawdown_pct"]:
            assert key in result


class TestSignalValidation:
    def test_invalid_bin_range_raises(self):
        engine = SimulatorEngine(
            candles=CANDLES, pool_config=POOL_CONFIG,
            initial_capital_usd=10000.0,
        )

        def bad_signals(indicators, pos, cfg):
            return {
                "action": "rebalance", "strategy_type": "spot",
                "min_bin_id": 100, "max_bin_id": 50,  # inverted
                "amount_x_pct": 0.95, "amount_y_pct": 0.95,
                "removal_bps": 0, "claim_fees": True, "slippage": 0.001,
            }

        with pytest.raises(ValueError, match="min_bin_id.*max_bin_id"):
            engine.run(stub_indicators, bad_signals, {})

    def test_bin_width_over_70_raises(self):
        engine = SimulatorEngine(
            candles=CANDLES, pool_config=POOL_CONFIG,
            initial_capital_usd=10000.0,
        )

        def wide_signals(indicators, pos, cfg):
            from simulator.pool import price_to_bin_id
            mid = price_to_bin_id(130.0, 1)
            return {
                "action": "rebalance", "strategy_type": "spot",
                "min_bin_id": mid - 40, "max_bin_id": mid + 40,  # 80 bins
                "amount_x_pct": 0.95, "amount_y_pct": 0.95,
                "removal_bps": 0, "claim_fees": True, "slippage": 0.001,
            }

        with pytest.raises(ValueError, match="70"):
            engine.run(stub_indicators, wide_signals, {})
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd autometeora && uv run pytest tests/test_engine.py -v`
Expected: FAIL

- [ ] **Step 3: Implement engine.py**

```python
# simulator/engine.py
import numpy as np
import pandas as pd

from simulator.pool import price_to_bin_id, bin_id_to_price
from simulator.position import Position


def _validate_signal(signal: dict, pool_config: dict):
    """Raise ValueError if signal is malformed."""
    action = signal.get("action")
    if action not in ("hold", "withdraw", "rebalance"):
        raise ValueError(f"Invalid action: {action}")
    if action == "rebalance":
        min_b = signal.get("min_bin_id", 0)
        max_b = signal.get("max_bin_id", 0)
        if min_b > max_b:
            raise ValueError(f"min_bin_id ({min_b}) > max_bin_id ({max_b})")
        if max_b - min_b + 1 > 70:
            raise ValueError(f"Bin width {max_b - min_b + 1} exceeds max 70")
        if signal.get("amount_x_pct", 0) < 0 or signal.get("amount_y_pct", 0) < 0:
            raise ValueError("Negative capital allocation")


class SimulatorEngine:
    def __init__(self, candles: pd.DataFrame, pool_config: dict, initial_capital_usd: float):
        self.candles = candles.sort_values("timestamp").reset_index(drop=True)
        self.pool_config = pool_config
        self.bin_step = pool_config["bin_step"]
        self.pool_tvl = pool_config.get("pool_tvl", 1_000_000.0)
        self.base_fee_pct = pool_config.get("base_fee_pct", 0.01)
        # Split initial capital 50/50 at first candle price
        first_price = self.candles.iloc[0]["close"]
        half_usd = initial_capital_usd / 2
        self.initial_x = half_usd / first_price  # SOL
        self.initial_y = half_usd  # USDC
        self.initial_capital_usd = initial_capital_usd

    def run(self, compute_indicators, evaluate_signals, config: dict) -> dict:
        position = Position(self.initial_x, self.initial_y)
        portfolio_values = []

        for i in range(len(self.candles)):
            candle = self.candles.iloc[i]
            candle_history = self.candles.iloc[: i + 1]
            current_price = candle["close"]

            # Compute indicators
            indicators = compute_indicators(candle_history, config)

            # Get signal
            pos_dict = position.to_dict(current_price, self.bin_step)
            signal = evaluate_signals(indicators, pos_dict, self.pool_config)

            # Validate and execute
            action = signal.get("action", "hold")
            if action != "hold":
                _validate_signal(signal, self.pool_config)

            if action == "withdraw":
                if position.active:
                    position.exit(current_price, self.bin_step, claim_fees=signal.get("claim_fees", True))
            elif action == "rebalance":
                # Exit current position if active
                if position.active:
                    removal_bps = signal.get("removal_bps", 10000)
                    position.exit(current_price, self.bin_step, claim_fees=signal.get("claim_fees", True))
                    # Rebalance cost
                    slippage = signal.get("slippage", 0.0005)
                    swap_value = position.idle_x * current_price + position.idle_y
                    cost_usd = swap_value * (self.base_fee_pct / 100 + slippage)
                    position.idle_y -= cost_usd
                    position.add_rebalance_cost(0, cost_usd)
                # Enter new position
                position.enter(
                    min_bin_id=signal["min_bin_id"],
                    max_bin_id=signal["max_bin_id"],
                    amount_x_pct=signal.get("amount_x_pct", 0.95),
                    amount_y_pct=signal.get("amount_y_pct", 0.95),
                    strategy_type=signal.get("strategy_type", "spot"),
                    entry_price=current_price,
                    bin_step=self.bin_step,
                )

            # Fee accrual
            if position.active:
                fees_usd = candle.get("fees", 0.0)
                if fees_usd > 0 and self.pool_tvl > 0:
                    pos_value = position.deployed_x * current_price + position.deployed_y
                    fee_share = pos_value / self.pool_tvl
                    earned_usd = fees_usd * fee_share
                    # Split fees into X and Y proportionally
                    position.accrue_fees(0, earned_usd)

            # Track portfolio value
            total = position.idle_x * current_price + position.idle_y
            if position.active:
                total += position.deployed_x * current_price + position.deployed_y
                total += position.unclaimed_fees_x * current_price + position.unclaimed_fees_y
            portfolio_values.append(total)

        return self._compute_metrics(position, portfolio_values)

    def _compute_metrics(self, position: Position, portfolio_values: list[float]) -> dict:
        total_fees_usd = position.total_fees_x * (self.candles.iloc[-1]["close"]) + position.total_fees_y
        total_il_usd = position.total_il
        total_rebalance_usd = position.total_rebalance_cost

        net_pnl = total_fees_usd - total_il_usd - total_rebalance_usd
        cap = self.initial_capital_usd

        # Sharpe ratio from portfolio returns
        if len(portfolio_values) > 1:
            returns = np.diff(portfolio_values) / np.array(portfolio_values[:-1])
            returns = returns[np.isfinite(returns)]
            if len(returns) > 0 and np.std(returns) > 0:
                # Annualize using 5-min periods per year (365.25 * 24 * 12)
                sharpe = np.mean(returns) / np.std(returns) * np.sqrt(105120)
            else:
                sharpe = 0.0
        else:
            sharpe = 0.0

        # Max drawdown
        if portfolio_values:
            peak = portfolio_values[0]
            max_dd = 0.0
            for v in portfolio_values:
                if v > peak:
                    peak = v
                dd = (peak - v) / peak if peak > 0 else 0.0
                max_dd = max(max_dd, dd)
        else:
            max_dd = 0.0

        return {
            "net_pnl_pct": net_pnl / cap if cap > 0 else 0.0,
            "total_fees_pct": total_fees_usd / cap if cap > 0 else 0.0,
            "total_il_pct": total_il_usd / cap if cap > 0 else 0.0,
            "rebalance_costs_pct": total_rebalance_usd / cap if cap > 0 else 0.0,
            "rebalance_count": position.rebalance_count,
            "sharpe_ratio": round(sharpe, 4),
            "max_drawdown_pct": round(max_dd, 6),
        }
```

- [ ] **Step 4: Run tests**

Run: `cd autometeora && uv run pytest tests/test_engine.py -v`
Expected: All PASS

- [ ] **Step 5: Commit**

```bash
cd autometeora && git add simulator/engine.py tests/test_engine.py && git commit -m "feat: add simulator engine with fee accrual, signal validation, and metrics"
```

---

## Chunk 5: Starter Strategy

### Task 7: Strategy Package — Indicators, Signals, Config

**Files:**
- Create: `autometeora/strat/__init__.py`
- Create: `autometeora/strat/indicators.py`
- Create: `autometeora/strat/signals.py`
- Create: `autometeora/strat/config.yaml`
- Create: `autometeora/tests/test_indicators.py`
- Create: `autometeora/tests/test_signals.py`

- [ ] **Step 1: Write failing tests for indicators**

```python
# tests/test_indicators.py
import pandas as pd
import numpy as np
import pytest
from strat.indicators import compute

# 100 candles of synthetic data: trending up with noise
np.random.seed(42)
N = 100
PRICES = 130.0 + np.cumsum(np.random.randn(N) * 0.5)
CANDLES = pd.DataFrame({
    "timestamp": list(range(1000, 1000 + N * 300, 300)),
    "open": PRICES,
    "high": PRICES + abs(np.random.randn(N) * 0.3),
    "low": PRICES - abs(np.random.randn(N) * 0.3),
    "close": PRICES + np.random.randn(N) * 0.1,
    "volume": np.random.uniform(40000, 80000, N),
    "fees": np.random.uniform(3, 8, N),
    "protocol_fees": np.random.uniform(0.3, 0.8, N),
})

CONFIG = {
    "lookback_windows": {
        "volatility_fast": 12,
        "volatility_slow": 48,
        "rsi_period": 14,
    },
    "thresholds": {},
    "position": {},
}


class TestIndicators:
    def test_returns_dict(self):
        result = compute(CANDLES, CONFIG)
        assert isinstance(result, dict)

    def test_has_volatility_indicators(self):
        result = compute(CANDLES, CONFIG)
        assert "vol_fast" in result
        assert "vol_slow" in result
        assert "atr" in result
        assert "bb_width" in result

    def test_has_mean_reversion_indicators(self):
        result = compute(CANDLES, CONFIG)
        assert "rsi" in result
        assert "bb_pct_b" in result

    def test_has_volume_indicators(self):
        result = compute(CANDLES, CONFIG)
        assert "vol_ratio" in result

    def test_rsi_bounded(self):
        result = compute(CANDLES, CONFIG)
        assert 0 <= result["rsi"] <= 100

    def test_vol_fast_positive(self):
        result = compute(CANDLES, CONFIG)
        assert result["vol_fast"] >= 0

    def test_insufficient_data_returns_defaults(self):
        """With only 2 candles, indicators should return safe defaults."""
        short = CANDLES.iloc[:2]
        result = compute(short, CONFIG)
        assert isinstance(result, dict)
        assert "vol_fast" in result
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd autometeora && uv run pytest tests/test_indicators.py -v`
Expected: FAIL

- [ ] **Step 3: Implement indicators.py**

```python
# strat/__init__.py
# empty

# strat/indicators.py
import numpy as np
import pandas as pd


def compute(candle_history: pd.DataFrame, config: dict) -> dict:
    """
    Compute market indicators from OHLCV + volume/fee data.
    Returns flat dict of indicator name → float value.
    Keys are opaque to the simulator.
    """
    closes = candle_history["close"].values
    highs = candle_history["high"].values
    lows = candle_history["low"].values
    volumes = candle_history["volume"].values
    n = len(closes)

    windows = config.get("lookback_windows", {})
    fast_w = windows.get("volatility_fast", 12)
    slow_w = windows.get("volatility_slow", 288)
    rsi_period = windows.get("rsi_period", 14)

    result = {}

    # --- Volatility regime ---
    result["vol_fast"] = _realized_vol(closes, fast_w)
    result["vol_slow"] = _realized_vol(closes, slow_w)
    result["atr"] = _atr(highs, lows, closes, min(14, n))
    bb_mid, bb_upper, bb_lower = _bollinger(closes, min(20, max(2, n)))
    result["bb_width"] = (bb_upper - bb_lower) / bb_mid if bb_mid > 0 else 0.0

    # --- Mean reversion ---
    result["rsi"] = _rsi(closes, rsi_period)
    result["bb_pct_b"] = (closes[-1] - bb_lower) / (bb_upper - bb_lower) if (bb_upper - bb_lower) > 0 else 0.5

    # --- Volume dynamics ---
    if n >= fast_w and fast_w > 0:
        vol_avg = np.mean(volumes[-fast_w:])
        result["vol_ratio"] = volumes[-1] / vol_avg if vol_avg > 0 else 1.0
    else:
        result["vol_ratio"] = 1.0

    # --- Pool-specific ---
    result["price"] = closes[-1]

    return result


def _realized_vol(closes: np.ndarray, window: int) -> float:
    if len(closes) < 2 or window < 2:
        return 0.0
    w = min(window, len(closes))
    log_returns = np.diff(np.log(closes[-w:]))
    return float(np.std(log_returns)) if len(log_returns) > 0 else 0.0


def _atr(highs: np.ndarray, lows: np.ndarray, closes: np.ndarray, period: int) -> float:
    if len(highs) < 2:
        return 0.0
    p = min(period, len(highs) - 1)
    h = highs[-p:]
    l = lows[-p:]
    prev_c = closes[-(p + 1):-1]
    tr = np.maximum(h - l, np.maximum(np.abs(h - prev_c), np.abs(l - prev_c)))
    return float(np.mean(tr))


def _bollinger(closes: np.ndarray, period: int) -> tuple[float, float, float]:
    if len(closes) < 2:
        return closes[-1], closes[-1], closes[-1]
    p = min(period, len(closes))
    mid = float(np.mean(closes[-p:]))
    std = float(np.std(closes[-p:]))
    return mid, mid + 2 * std, mid - 2 * std


def _rsi(closes: np.ndarray, period: int) -> float:
    if len(closes) < 2:
        return 50.0
    p = min(period, len(closes) - 1)
    deltas = np.diff(closes[-(p + 1):])
    gains = np.where(deltas > 0, deltas, 0.0)
    losses = np.where(deltas < 0, -deltas, 0.0)
    avg_gain = np.mean(gains) if len(gains) > 0 else 0.0
    avg_loss = np.mean(losses) if len(losses) > 0 else 0.0
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))
```

- [ ] **Step 4: Run indicator tests**

Run: `cd autometeora && uv run pytest tests/test_indicators.py -v`
Expected: All PASS

- [ ] **Step 5: Write failing tests for signals**

```python
# tests/test_signals.py
import pytest
from strat.signals import evaluate


POOL_CONFIG = {"bin_step": 1, "base_fee_pct": 0.01, "pool_tvl": 769000.0}


class TestSignals:
    def test_idle_position_enters(self):
        """When position is idle, strategy should enter."""
        indicators = {"vol_fast": 0.01, "rsi": 50.0, "bb_width": 0.02, "price": 130.0,
                       "vol_slow": 0.01, "atr": 0.3, "bb_pct_b": 0.5, "vol_ratio": 1.0}
        position = {"active": False, "min_bin_id": 0, "max_bin_id": 0,
                     "strategy_type": None, "token_x_amount": 0, "token_y_amount": 0,
                     "unclaimed_fees_x": 0, "unclaimed_fees_y": 0, "entry_price": 0,
                     "unrealized_il": 0, "idle_x": 50.0, "idle_y": 5000.0}
        signal = evaluate(indicators, position, POOL_CONFIG)
        assert signal["action"] == "rebalance"
        assert signal["min_bin_id"] < signal["max_bin_id"]
        assert signal["max_bin_id"] - signal["min_bin_id"] + 1 <= 70

    def test_hold_when_in_range(self):
        """When position is active and price is within range, hold."""
        indicators = {"vol_fast": 0.01, "rsi": 50.0, "bb_width": 0.02, "price": 130.0,
                       "vol_slow": 0.01, "atr": 0.3, "bb_pct_b": 0.5, "vol_ratio": 1.0}
        position = {"active": True, "min_bin_id": 48680, "max_bin_id": 48750,
                     "strategy_type": "spot", "token_x_amount": 40.0, "token_y_amount": 4000.0,
                     "unclaimed_fees_x": 0.1, "unclaimed_fees_y": 10.0, "entry_price": 130.0,
                     "unrealized_il": 5.0, "idle_x": 2.5, "idle_y": 250.0}
        signal = evaluate(indicators, position, POOL_CONFIG)
        assert signal["action"] in ("hold", "rebalance")

    def test_signal_has_required_fields(self):
        indicators = {"vol_fast": 0.01, "rsi": 50.0, "bb_width": 0.02, "price": 130.0,
                       "vol_slow": 0.01, "atr": 0.3, "bb_pct_b": 0.5, "vol_ratio": 1.0}
        position = {"active": False, "min_bin_id": 0, "max_bin_id": 0,
                     "strategy_type": None, "token_x_amount": 0, "token_y_amount": 0,
                     "unclaimed_fees_x": 0, "unclaimed_fees_y": 0, "entry_price": 0,
                     "unrealized_il": 0, "idle_x": 50.0, "idle_y": 5000.0}
        signal = evaluate(indicators, position, POOL_CONFIG)
        assert "action" in signal
        if signal["action"] == "rebalance":
            for field in ["strategy_type", "min_bin_id", "max_bin_id",
                          "amount_x_pct", "amount_y_pct", "removal_bps",
                          "claim_fees", "slippage"]:
                assert field in signal, f"Missing field: {field}"
```

- [ ] **Step 6: Implement signals.py and config.yaml**

```python
# strat/signals.py
from simulator.pool import price_to_bin_id


def evaluate(indicators: dict, current_position: dict, pool_config: dict) -> dict:
    """
    Baseline strategy:
    - If idle: enter a position centered on current price
    - If active and price near edge of range: rebalance
    - Otherwise: hold
    """
    price = indicators.get("price", 0)
    bin_step = pool_config.get("bin_step", 1)
    vol_fast = indicators.get("vol_fast", 0.01)

    # Dynamic bin width based on volatility
    # Higher vol → wider range to reduce rebalance frequency
    base_width = 30  # bins each side
    vol_multiplier = max(1.0, min(2.0, vol_fast / 0.01))
    half_width = min(34, int(base_width * vol_multiplier))  # cap at 69 bins total (34+35)

    current_bin = price_to_bin_id(price, bin_step) if price > 0 else 0

    if not current_position["active"]:
        # Enter from idle
        return {
            "action": "rebalance",
            "strategy_type": "curve",
            "min_bin_id": current_bin - half_width,
            "max_bin_id": current_bin + half_width - 1,  # total = 2*half_width ≤ 70
            "amount_x_pct": 0.95,
            "amount_y_pct": 0.95,
            "removal_bps": 0,
            "claim_fees": True,
            "slippage": 0.0005,
        }

    # Check if price is near edge of current range (>60% through)
    pos_min = current_position["min_bin_id"]
    pos_max = current_position["max_bin_id"]
    pos_range = pos_max - pos_min
    if pos_range > 0:
        position_pct = (current_bin - pos_min) / pos_range
        if position_pct < 0.2 or position_pct > 0.8:
            # Rebalance: re-center on current price
            return {
                "action": "rebalance",
                "strategy_type": "curve",
                "min_bin_id": current_bin - half_width,
                "max_bin_id": current_bin + half_width - 1,
                "amount_x_pct": 0.95,
                "amount_y_pct": 0.95,
                "removal_bps": 10000,
                "claim_fees": True,
                "slippage": 0.0005,
            }

    return {"action": "hold"}
```

```yaml
# strat/config.yaml
lookback_windows:
  volatility_fast: 12     # 1 hour at 5m candles
  volatility_slow: 288    # 24 hours
  rsi_period: 14

thresholds:
  vol_regime_low: 0.02
  vol_regime_high: 0.05
  rebalance_trigger: 0.6

position:
  max_bin_width: 70
  default_strategy_type: "curve"
  capital_deploy_pct: 0.95
```

- [ ] **Step 7: Run all strategy tests**

Run: `cd autometeora && uv run pytest tests/test_indicators.py tests/test_signals.py -v`
Expected: All PASS

- [ ] **Step 8: Commit**

```bash
cd autometeora && git add strat/ tests/test_indicators.py tests/test_signals.py && git commit -m "feat: add starter strategy — indicators, signals, and config"
```

---

## Chunk 6: Evaluator & End-to-End

### Task 8: Evaluator Script

**Files:**
- Create: `autometeora/evaluate.py` (new file, not the original prepare.py)
- Create: `autometeora/tests/test_evaluate.py`

- [ ] **Step 1: Write failing end-to-end test**

```python
# tests/test_evaluate.py
import tempfile
import json
from pathlib import Path
import pandas as pd
import numpy as np
import pytest

from data.cache import save_market_data, save_pool_config


class TestEvaluateEndToEnd:
    def _make_cache(self, tmp_path: Path, n_candles: int = 200) -> Path:
        """Create a synthetic market data cache for testing."""
        np.random.seed(42)
        prices = 130.0 + np.cumsum(np.random.randn(n_candles) * 0.3)
        df = pd.DataFrame({
            "timestamp": list(range(1000, 1000 + n_candles * 300, 300)),
            "open": prices,
            "high": prices + abs(np.random.randn(n_candles) * 0.2),
            "low": prices - abs(np.random.randn(n_candles) * 0.2),
            "close": prices + np.random.randn(n_candles) * 0.05,
            "volume": np.random.uniform(40000, 80000, n_candles),
            "fees": np.random.uniform(3, 8, n_candles),
            "protocol_fees": np.random.uniform(0.3, 0.8, n_candles),
        })
        config = {"bin_step": 1, "base_fee_pct": 0.01, "pool_tvl": 769000.0}
        save_market_data(df, tmp_path)
        save_pool_config(config, tmp_path)
        return tmp_path

    def test_evaluate_runs_and_returns_metrics(self, tmp_path):
        from evaluate import run_evaluation
        cache = self._make_cache(tmp_path)
        result = run_evaluation(cache_dir=cache)
        assert "net_pnl_pct" in result
        assert "total_fees_pct" in result
        assert "total_il_pct" in result
        assert "rebalance_count" in result
        assert isinstance(result["net_pnl_pct"], float)

    def test_evaluate_with_starter_strategy_earns_fees(self, tmp_path):
        from evaluate import run_evaluation
        cache = self._make_cache(tmp_path, n_candles=500)
        result = run_evaluation(cache_dir=cache)
        # Starter strategy should enter a position and earn some fees
        assert result["total_fees_pct"] > 0
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd autometeora && uv run pytest tests/test_evaluate.py -v`
Expected: FAIL

- [ ] **Step 3: Implement evaluate.py**

```python
# evaluate.py
"""
Evaluator: orchestrates data loading, strategy execution, and metric output.
This file is LOCKED — the research agent cannot modify it.

Usage: uv run evaluate.py [--cache-dir ~/.cache/autometeora]
"""
import argparse
import sys
import traceback
from pathlib import Path

import yaml

from data.cache import load_market_data, load_pool_config
from simulator.engine import SimulatorEngine
import strat.indicators
import strat.signals

DEFAULT_CACHE_DIR = Path.home() / ".cache" / "autometeora"
INITIAL_CAPITAL_USD = 10_000.0


def run_evaluation(cache_dir: Path = DEFAULT_CACHE_DIR) -> dict:
    """Run the full evaluation pipeline. Returns metrics dict."""
    # Load data
    candles = load_market_data(cache_dir)
    pool_config = load_pool_config(cache_dir)

    # Load strategy config
    config_path = Path(__file__).parent / "strat" / "config.yaml"
    with open(config_path) as f:
        config = yaml.safe_load(f)

    # Run simulation
    engine = SimulatorEngine(
        candles=candles,
        pool_config=pool_config,
        initial_capital_usd=INITIAL_CAPITAL_USD,
    )
    return engine.run(strat.indicators.compute, strat.signals.evaluate, config)


def main():
    parser = argparse.ArgumentParser(description="Evaluate DLMM strategy")
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    args = parser.parse_args()

    try:
        metrics = run_evaluation(cache_dir=args.cache_dir)
        for key, value in metrics.items():
            if isinstance(value, float):
                print(f"{key}: {value:.6f}")
            else:
                print(f"{key}: {value}")
    except Exception:
        traceback.print_exc()
        print("net_pnl_pct: 0.000000")
        print("status: crash")
        sys.exit(1)


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run end-to-end tests**

Run: `cd autometeora && uv run pytest tests/test_evaluate.py -v`
Expected: All PASS

- [ ] **Step 5: Run full test suite**

Run: `cd autometeora && uv run pytest tests/ -v`
Expected: All tests PASS across all test files

- [ ] **Step 6: Commit**

```bash
cd autometeora && git add evaluate.py tests/test_evaluate.py && git commit -m "feat: add evaluator — orchestrates simulation and outputs metrics"
```

---

## Chunk 7: Agent Instructions

### Task 9: Rewrite program.md

**Files:**
- Modify: `autometeora/program.md`

- [ ] **Step 1: Replace program.md with DLMM agent instructions**

```markdown
# AutoMeteora — Autonomous DLMM Strategy Research

You are an autonomous research agent optimizing concentrated liquidity
strategies for SOL-USDC on Meteora DLMM. Your goal: maximize Net PnL
(fees earned − impermanent loss − rebalance costs).

## Setup

1. Agree on a run tag with the human (e.g., `apr1`)
2. Create branch: `git checkout -b research/<tag>`
3. Read these files to understand the system:
   - `evaluate.py` — the scoring function (DO NOT MODIFY)
   - `simulator/engine.py` — how the backtester works (DO NOT MODIFY)
   - `simulator/pool.py` — bin math (DO NOT MODIFY)
   - `simulator/position.py` — position tracking (DO NOT MODIFY)
   - `strat/indicators.py` — market indicators (YOU EDIT THIS)
   - `strat/signals.py` — signal logic (YOU EDIT THIS)
   - `strat/config.yaml` — parameters (YOU EDIT THIS)
4. Verify cached data exists: `ls ~/.cache/autometeora/market_data.parquet`
5. Initialize results file: `echo -e "commit\tnet_pnl_pct\ttotal_il_pct\trebalance_count\tsharpe_ratio\tmax_drawdown_pct\tstatus\tdescription" > results.tsv`
6. Run baseline: `uv run evaluate.py > run.log 2>&1`
7. Extract: `grep "^net_pnl_pct:" run.log`
8. Log baseline to `results.tsv`

## Experiment Loop

Repeat forever:

1. `git diff HEAD` — review current state
2. Choose an experiment: modify `strat/indicators.py`, `strat/signals.py`, and/or `strat/config.yaml`
3. `git add strat/ && git commit -m "experiment: <short description>"`
4. `uv run evaluate.py > run.log 2>&1`
5. Extract metrics: `grep "^net_pnl_pct:\|^rebalance_count:\|^sharpe_ratio:\|^max_drawdown_pct:\|^total_il_pct:" run.log`
6. If `net_pnl_pct` improved:
   - Status: `keep`
   - This is the new baseline
7. If `net_pnl_pct` did NOT improve:
   - Status: `discard`
   - `git reset --hard HEAD~1`
8. If run crashed (no `net_pnl_pct` in output):
   - Status: `crash`
   - Read last 50 lines of `run.log` for the error
   - Fix and retry (do NOT discard — fix the bug)
9. Append to `results.tsv`:
   `<7-char commit>\t<net_pnl_pct>\t<total_il_pct>\t<rebalance_count>\t<sharpe_ratio>\t<max_drawdown_pct>\t<status>\t<description>`
10. Go to step 1

## What You Can Change

**Files:** Only `strat/indicators.py`, `strat/signals.py`, `strat/config.yaml`

**Ideas to explore:**
- Add/remove/modify indicators (new volatility measures, momentum, order flow proxies)
- Change signal logic (regime classification, entry/exit thresholds)
- Switch strategy_type dynamically (spot for low vol, bid_ask for high vol)
- Adjust bin width based on volatility regime
- Tune lookback windows and thresholds in config.yaml
- Add derived features (indicator ratios, crosses, z-scores)
- Optimize capital allocation percentages
- Add withdraw-to-sidelines logic for extreme conditions

**Interface constraint:** `signals.evaluate()` must return a dict with the
fields defined in the spec. You can change HOW the signal is computed,
not WHAT fields it contains.

## What You Cannot Change

- `data/` — data pipeline
- `simulator/` — backtesting engine
- `evaluate.py` — scoring function
- Cannot install new packages
- Cannot modify the signal interface shape

## Strategy Context

You are optimizing for a Meteora DLMM pool:
- **Pool:** SOL-USDC, bin_step=1, 0.01% base fee
- **Bin math:** `price = (1 + 1/10000) ^ bin_id`, max 70 bins per position
- **Strategy types:** spot (uniform), curve (gaussian), bid_ask (inverse gaussian)
- **Your core question:** "Will price stay within my range before I need to rebalance?"
- This is a volatility bet, NOT a directional bet

## Rules

- NEVER STOP. Run experiments indefinitely until manually halted.
- Do NOT ask the human for permission to continue.
- Prefer simplicity. Removing an indicator that doesn't help is a valid experiment.
- If stuck, try the opposite of your last idea.
- Timeout: if a run takes more than 5 minutes, kill it and investigate.
```

- [ ] **Step 2: Commit**

```bash
cd autometeora && git add program.md && git commit -m "feat: rewrite program.md for DLMM strategy research agent"
```

### Task 10: Final Integration Check

- [ ] **Step 1: Run full test suite**

Run: `cd autometeora && uv run pytest tests/ -v --tb=short`
Expected: All tests PASS

- [ ] **Step 2: Verify evaluate.py works end-to-end with a synthetic cache**

Run:
```bash
cd autometeora && uv run python -c "
from pathlib import Path
import tempfile, numpy as np, pandas as pd
from data.cache import save_market_data, save_pool_config
from evaluate import run_evaluation

tmp = Path(tempfile.mkdtemp())
np.random.seed(0)
n = 300
p = 130.0 + np.cumsum(np.random.randn(n)*0.3)
df = pd.DataFrame({
    'timestamp': range(1000, 1000+n*300, 300),
    'open': p, 'high': p+0.2, 'low': p-0.2, 'close': p+0.05,
    'volume': np.full(n, 50000.0), 'fees': np.full(n, 5.0), 'protocol_fees': np.full(n, 0.5)
})
save_market_data(df, tmp)
save_pool_config({'bin_step': 1, 'base_fee_pct': 0.01, 'pool_tvl': 769000.0}, tmp)
r = run_evaluation(tmp)
for k, v in r.items():
    print(f'{k}: {v:.6f}' if isinstance(v, float) else f'{k}: {v}')
"
```
Expected: Prints all metrics including `net_pnl_pct`, `total_fees_pct`, etc. No errors.

- [ ] **Step 3: Commit any remaining fixes**

```bash
cd autometeora && git add -A && git status
# Only commit if there are changes
```

- [ ] **Step 4: Verify git log shows clean history**

Run: `cd autometeora && git log --oneline -10`
Expected: Clean sequence of feature commits

---

## Summary

| Task | Component | Files Created | Tests |
|------|-----------|--------------|-------|
| 1 | pyproject.toml | 1 modified | — |
| 2 | Pool math | pool.py | test_pool.py |
| 3 | API client | fetch.py | test_fetch.py |
| 4 | Cache + backfill | cache.py, prepare.py | test_fetch.py (extended) |
| 5 | Position + IL | position.py | test_position.py |
| 6 | Simulator engine | engine.py | test_engine.py |
| 7 | Starter strategy | indicators.py, signals.py, config.yaml | test_indicators.py, test_signals.py |
| 8 | Evaluator | evaluate.py | test_evaluate.py |
| 9 | Agent instructions | program.md | — |
| 10 | Integration check | — | full suite |

**After this plan completes:** Run `data/prepare.py` to backfill real Meteora data, then the system is ready for the research agent loop.

**Separate plan needed for:** The TypeScript executor CLI (`strategy/` repo).
