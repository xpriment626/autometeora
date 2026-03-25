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
from data.cache import save_market_data, save_pool_config

POOL_ADDR = "HTvjzsfX3yU6BUodCjZ5vZkUrAxMDTrBs3CJaq43ashR"
DEFAULT_CACHE_DIR = Path.home() / ".cache" / "autometeora"
TIMEFRAME = "5m"
PAGE_SIZE_SECONDS = 100 * 5 * 60  # 100 candles x 5min = 30000s ~ 8.3 hours
# Jul 31 2025 00:00 UTC -- approximate data start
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

    # Build DataFrames and deduplicate
    if not ohlcv:
        print("ERROR: No OHLCV data returned. Check pool address and API availability.", file=sys.stderr)
        sys.exit(1)

    ohlcv_df = pd.DataFrame(ohlcv).drop_duplicates(subset="timestamp", keep="last")
    volume_df = pd.DataFrame(volume).drop_duplicates(subset="timestamp", keep="last") if volume else pd.DataFrame()

    # Join on timestamp
    if "timestamp" in ohlcv_df.columns and not volume_df.empty and "timestamp" in volume_df.columns:
        volume_cols = ["timestamp", "volume", "fees", "protocol_fees"]
        existing_vol_cols = [c for c in volume_cols if c in volume_df.columns]
        merged = ohlcv_df.merge(volume_df[existing_vol_cols], on="timestamp", how="left", suffixes=("", "_vol"))
    else:
        merged = ohlcv_df

    # Sort by timestamp for sequential consumption by simulator
    merged = merged.sort_values("timestamp").reset_index(drop=True)

    # Save
    save_market_data(merged, args.cache_dir)
    save_pool_config(pool_config, args.cache_dir)

    print(f"Saved {len(merged)} candles to {args.cache_dir}")
    print(f"Pool config saved: bin_step={pool_config.get('bin_step')}")


if __name__ == "__main__":
    main()
