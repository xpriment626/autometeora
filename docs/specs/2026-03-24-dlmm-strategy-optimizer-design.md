# DLMM Strategy Optimizer — Design Spec

## Overview

An autonomous research system that iterates on concentrated liquidity provisioning strategies for Meteora DLMM pools on Solana, optimizing for Net PnL (fees earned − impermanent loss − rebalance costs). Built on the autoresearch pattern: an agent modifies strategy code, evaluates against historical data, keeps improvements, discards regressions, and repeats indefinitely.

**Scope:** Single pair — SOL-USDC. Single user. CLI-only interface.

**Core metric:** `Net PnL % = (total_fees - total_IL - total_rebalance_costs) / initial_capital`

## Prerequisites (before implementation)

1. Replace `autometeora/pyproject.toml` with DLMM-specific dependencies (see Component 5 → Dependencies)
2. Create `autometeora/strat/` directory with `__init__.py`, starter `indicators.py`, `signals.py`, `config.yaml`
3. Run data pipeline once to populate `~/.cache/autometeora/`

## Workspace Structure

```
ar-dlmm/                          # plain workspace, not a git repo
├── .claude/                       # Claude Code settings (shared across projects)
├── autometeora/                   # git repo → user's GitHub (upstream: karpathy/autoresearch)
│   ├── data/                      # data pipeline (locked)
│   ├── simulator/                 # backtesting engine (locked)
│   ├── strat/                     # agent-editable strategy files
│   ├── evaluate.py                # scoring function (locked)
│   ├── program.md                 # agent instructions (locked)
│   └── [original autoresearch files preserved]
└── strategy/                      # git repo → user's GitHub, separate remote
    └── [TS executor CLI]
```

Two independent git repos. `autometeora/` is the research project (Python). `strategy/` is the production executor (TypeScript). They share a signal interface contract but are otherwise decoupled.

## System Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                    autometeora/ (research)                   │
│                                                             │
│  ┌──────────┐    ┌──────────────┐    ┌──────────────────┐   │
│  │  Data     │───▶│  Simulator   │───▶│  Evaluator       │   │
│  │  Pipeline │    │  (backtester)│    │  (Net PnL score) │   │
│  └──────────┘    └──────▲───────┘    └──────────────────┘   │
│                         │                                    │
│                  ┌──────┴───────┐                            │
│                  │   Strat      │ ◀── agent edits these      │
│                  │   Files      │     files each experiment  │
│                  └──────────────┘                            │
│                                                             │
│  Agent loop: modify strategy → evaluate → keep/discard      │
└─────────────────────────────────────────────────────────────┘

┌─────────────────────────────────────────────────────────────┐
│                    strategy/ (production)                    │
│                                                             │
│  ┌──────────────┐    ┌───────────────┐                      │
│  │  Signal       │───▶│  Executor     │───▶ Meteora DLMM    │
│  │  Engine       │    │  (Meteora SDK)│     on-chain txs    │
│  └──────────────┘    └───────────────┘                      │
└─────────────────────────────────────────────────────────────┘
```

---

## Component 1: Data Pipeline (`autometeora/data/`)

Fetches and caches historical market data from Meteora's API. Run once, then read from cache for all experiments.

### Data sources

| Data | Endpoint | Granularity |
|---|---|---|
| OHLCV price candles | `GET /pools/{addr}/ohlcv` | 5m |
| Volume + fees | `GET /pools/{addr}/volume/history` | 5m |
| Pool config | `GET /pools/{addr}` | Snapshot |

**Base URL:** `https://dlmm.datapi.meteora.ag`
**Rate limit:** 30 RPS, no auth required.

### Target pool

`HTvjzsfX3yU6BUodCjZ5vZkUrAxMDTrBs3CJaq43ashR` — SOL-USDC, bin_step=1, 0.01% base fee, highest volume.

### Pagination

API caps at 100 datapoints per request. For 5m candles that's ~8 hours per request. Backfilling ~8 months (data available since Jul 31 2025) requires chaining requests by sliding `start_time`/`end_time` windows. Approximately 730 requests per data type.

### Cache

- Location: `~/.cache/autometeora/`
- Format: Parquet (OHLCV + volume/fees joined by timestamp), JSON (pool config)
- Run once to backfill. Optional "update" mode to fetch from where cache left off.

### Fee share approximation

`fee_share = position_value / pool_tvl * total_fees_in_bucket`

This assumes uniform liquidity distribution across the pool. Underestimates when liquidity is concentrated away from your bins, but directionally correct for a first pass.

**Known limitation:** Using a single TVL snapshot means the fee share estimate reflects current TVL levels, not historical. TVL can vary significantly over the 8-month backtest period. This introduces systematic bias — the absolute PnL numbers are unreliable, but the research loop only needs **relative** comparisons between strategies (keep/discard), which remains valid since all experiments use the same TVL assumption.

**Future improvement:** Derive rough historical TVL from the volume/fee data: `volume ≈ fees / fee_rate`, then estimate TVL from volume turnover ratios.

### Locked

Agent cannot modify the data pipeline. All experiments run against the same fixed dataset.

---

## Component 2: Simulator (`autometeora/simulator/`)

Backtesting engine that replays historical data through the strategy and tracks position state.

### Simulation loop

```
for each 5m candle in historical data:
    1. Build candle_history (DataFrame of all candles up to current)
    2. Call indicators.compute(candle_history, config) → indicator_values dict
    3. Call signals.evaluate(indicator_values, current_position, pool_config) → Signal
    4. If signal.action != "hold": execute signal against simulated pool state
    5. Track: position bins, liquidity deployed, fees accrued, IL
    6. At end: compute Net PnL
```

### Data flow interfaces

**Simulator → indicators.py:**
```python
def compute(candle_history: pd.DataFrame, config: dict) -> dict:
    """
    candle_history columns: timestamp, open, high, low, close, volume, fees, protocol_fees
    config: parsed config.yaml contents
    Returns: flat dict of indicator name → float value
             e.g. {"vol_fast": 0.023, "rsi": 45.2, "bb_width": 0.018, ...}
    Keys are opaque to the simulator — it passes the dict through to signals.py
    without inspection. Only signals.py consumes indicator keys.
    """
```

**Indicators → signals.py:**
```python
def evaluate(indicators: dict, current_position: dict, pool_config: dict) -> Signal:
    """
    indicators: output of indicators.compute()
    current_position: {
        "active": bool,           # whether a position is currently open
        "min_bin_id": int,        # current position lower bound (0 if no position)
        "max_bin_id": int,        # current position upper bound (0 if no position)
        "strategy_type": str,     # "spot" | "curve" | "bid_ask" | None
        "token_x_amount": float,  # current SOL in position
        "token_y_amount": float,  # current USDC in position
        "unclaimed_fees_x": float,
        "unclaimed_fees_y": float,
        "entry_price": float,     # price when position was opened
        "unrealized_il": float,   # current IL estimate
        "idle_x": float,          # SOL not deployed (available capital)
        "idle_y": float,          # USDC not deployed (available capital)
    }
    pool_config: {"bin_step": 1, "base_fee_pct": 0.01, "pool_tvl": float, ...}
    """
```

### Initial capital

Simulation starts with a configurable capital amount, default: 10,000 USDC equivalent (split 50/50 SOL/USDC at starting price). This is defined in the evaluator, not editable by the agent. The fee share approximation and rebalance costs scale proportionally.

### Simulated pool state

- **Active bin:** derived from candle close price via `bin_id = log(price) / log(1 + bin_step/10000)`
- **Bin ID ↔ price conversion:** `price = (1 + bin_step/10000) ^ bin_id`. For SOL-USDC with bin_step=1 and SOL at ~$130, active bin ≈ 94,000.
- **Position tracking:** which bins, how much liquidity per bin, strategy type (spot/curve/bid_ask)
- **Fee accrual:** when price passes through your bins, earn `(position_value / pool_tvl) * fees_in_bucket`
- **Rebalance cost:** simulated swap fee (pool's base_fee_pct applied to swapped amounts) + configurable slippage estimate (default: 0.05%)

### IL calculation

Impermanent loss for DLMM discrete bins, computed at each rebalance and at simulation end:

```
IL = hold_value - position_value

Where:
  hold_value = initial_x * current_price + initial_y
  position_value = current_x * current_price + current_y
```

At position entry, we record the token amounts (x_entry, y_entry) and the entry price. As price moves through bins:
- Price moves up → bins below active are 100% token Y (USDC), bins above are 100% token X (SOL)
- Active bin contains a mix: for a bin spanning price range [p_lower, p_upper] at current price p, the X (SOL) fraction = `(p_upper - p) / (p_upper - p_lower)` and Y (USDC) fraction = `(p - p_lower) / (p_upper - p_lower)`
- When price exits the position range entirely, all tokens convert to one side (max IL scenario)

The simulator tracks token composition per bin based on the strategy_type distribution weights (Spot = uniform, Curve = gaussian, BidAsk = inverse gaussian). IL is realized on each rebalance (when the position is closed and reopened at new bins). Unrealized IL is tracked continuously for reporting.

### Signal semantics

**Required fields per action type:**

| Field | `"hold"` | `"withdraw"` | `"rebalance"` |
|---|---|---|---|
| `action` | required | required | required |
| `strategy_type` | ignored | ignored | required |
| `min_bin_id` | ignored | ignored | required |
| `max_bin_id` | ignored | ignored | required |
| `amount_x_pct` | ignored | ignored | required |
| `amount_y_pct` | ignored | ignored | required |
| `removal_bps` | ignored | ignored | required (0 if entering from idle) |
| `claim_fees` | ignored | required | required |
| `slippage` | ignored | ignored | required |

- **`"hold"`**: no action taken. Simulator keeps current position as-is. Only `action` field is read.
- **`"withdraw"`**: remove all liquidity, claim fees, go to idle. Strategy can re-enter on a subsequent candle by emitting `"rebalance"` from idle state. This is NOT terminal — it's a risk management tool (e.g., go to sidelines during extreme volatility).
- **`"rebalance"`**: full rebalance sequence: (1) remove `removal_bps` of current position, (2) claim fees if `claim_fees=true`, (3) add new position with specified parameters. If no current position exists (idle or first entry), `removal_bps` should be 0 and steps 1-2 are skipped.

### Simulation initial state

The simulation begins in **idle state** (`current_position["active"] = False`, all capital in `idle_x`/`idle_y`). The strategy must emit a `"rebalance"` signal to enter its first position. This mirrors the production executor's warm-up behavior.

### Error handling

If a strategy emits an invalid signal (e.g., `min_bin_id > max_bin_id`, bin width > 70, negative amounts), the evaluator treats it as a crash: logs the error, assigns `net_pnl_pct: 0.0` and `status: crash`. The agent reads the error from `run.log` and fixes the strategy, same as original autoresearch handles training crashes.

### Deterministic

Same strategy + same data = same PnL score every time. No randomness in the simulator.

### Locked

Agent cannot modify the simulator engine — only the strategy that produces signals.

---

## Component 3: Strategy Files (`autometeora/strat/`) — Agent-Editable

Python package with three editable files plus `__init__.py`. The evaluator imports via `import strat.indicators` and `import strat.signals`, so `strat/__init__.py` must exist (can be empty).

### `indicators.py`

Computes market features from raw OHLCV + volume/fee data.

**Starter set:**

Volatility regime (how wide to set bins):
- Realized volatility (rolling, multiple timeframes)
- ATR (Average True Range)
- Bollinger Band width — squeeze = low vol, expansion = breakout risk

Mean reversion strength (how likely price returns to center):
- RSI divergence from midline
- Price distance from VWAP
- Bollinger %B (where price sits within bands)

Volume dynamics (fee opportunity vs rebalance pressure):
- Volume relative to rolling average
- Volume-weighted price momentum

Pool-specific (DLMM mechanics):
- Fee APR rolling estimate
- Active bin velocity (rate of active bin migration)
- Rebalance cost estimate

Agent can: add, remove, modify indicators. Add derived features (ratios, crosses, rolling z-scores). Tune lookback windows.

### `signals.py`

Decision logic: takes indicator values, outputs a position signal.

```python
def evaluate(indicators: dict, current_position: dict, pool_config: dict) -> Signal:
    # Agent writes and iterates on this logic
    ...
```

The signal interface (output shape):

```python
Signal = {
    # Position shape
    "action": "rebalance" | "hold" | "withdraw",
    "strategy_type": "spot" | "curve" | "bid_ask",
    "min_bin_id": int,          # absolute bin ID (lower bound)
    "max_bin_id": int,          # absolute bin ID (upper bound)

    # Capital allocation
    "amount_x_pct": float,      # % of available SOL to deploy (0-1)
    "amount_y_pct": float,      # % of available USDC to deploy (0-1)

    # Execution parameters
    "removal_bps": int,         # how much to pull from current position (0-10000)
    "claim_fees": bool,         # claim accrued fees during rebalance
    "slippage": float           # tolerance for execution
}
```

This maps directly to Meteora DLMM transaction parameters:
- `strategy_type` → on-chain `StrategyType` enum (Spot/Curve/BidAsk)
- `min_bin_id`/`max_bin_id` → position range (max 70 bins per position)
- `amount_x_pct`/`amount_y_pct` → `totalXAmount`/`totalYAmount` in SDK calls
- `removal_bps` → `bps` parameter in `removeLiquidity`

`strategy_type` is a first-class decision the agent optimizes:
- **Spot:** uniform weight across bins — vanilla range order
- **Curve:** gaussian centered on active bin — max capital efficiency near current price, best for range-bound markets
- **BidAsk:** inverted gaussian, heavy at edges — captures volatility during swings, reduces IL from sudden moves

Agent can: change all decision logic, add regime classification, change how strategy_type is selected.

### `config.yaml`

Tunable parameters without changing logic:

```yaml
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

Agent can: change any parameter values AND add new keys (e.g., new lookback windows for newly added indicators). The config structure is fully editable.

### Locked

The signal interface shape (output of `signals.py`). The simulator expects specific output fields. Agent changes how signals are computed, not what fields they contain. `config.yaml` structure is NOT locked — the agent needs freedom to add config for new indicators.

---

## Component 4: Evaluator (`autometeora/evaluate.py`) — Locked

Orchestrates the simulation and outputs a single score. Equivalent to the original autoresearch's `val_bpb`.

### Orchestration

```python
# evaluate.py pseudocode
1. Load cached market data from ~/.cache/autometeora/ (Parquet → DataFrame)
2. Load pool config from ~/.cache/autometeora/pool_config.json
3. Import strat.indicators and strat.signals (agent-editable modules)
4. Parse strat/config.yaml
5. Initialize simulator with pool_config, initial_capital=10000 USDC equiv
6. For each 5m candle in historical data:
   a. indicator_values = strat.indicators.compute(candle_history, config)
   b. signal = strat.signals.evaluate(indicator_values, current_position, pool_config)
   c. simulator.execute(signal)  # updates position state, tracks fees/IL
7. Compute final metrics from simulator state
8. Print metrics to stdout
```

If any step raises an exception (import error, invalid signal, computation error), the evaluator catches it, prints the traceback to stderr, and outputs `net_pnl_pct: 0.000000` with `status: crash`.

### Execution

```bash
uv run evaluate.py > run.log 2>&1
```

### Output

Printed to stdout:

```
net_pnl_pct: 0.042315
total_fees_pct: 0.067200
total_il_pct: 0.019885
rebalance_costs_pct: 0.005000
rebalance_count: 47
sharpe_ratio: 1.83
max_drawdown_pct: 0.012400
```

### Primary metric

`net_pnl_pct` — percentage return on initial capital. Agent reads this value to decide keep/discard.

### Secondary metrics (logged, not optimized directly)

- Sharpe ratio (risk-adjusted return)
- Max drawdown
- Rebalance count
- Time in position vs time idle
- Fee capture rate (fees earned / theoretical max)

### Locked

Everything. The evaluator is the immutable scoring function.

---

## Component 5: Research Agent Loop (`autometeora/program.md`)

Autonomous agent instructions, same pattern as original autoresearch.

### Setup phase

1. Agree on run tag (e.g., `mar24`)
2. Branch: `git checkout -b research/<tag>`
3. Read locked files (data pipeline, simulator, evaluator)
4. Verify cached market data exists in `~/.cache/autometeora/`
5. Run baseline experiment with starter indicators unchanged
6. Log baseline Net PnL to `results.tsv`

### Experiment loop (runs indefinitely)

1. Read current git state
2. Modify strategy files (`indicators.py`, `signals.py`, and/or `config.yaml`)
3. `git commit` the change
4. Run `evaluate.py`, extract `net_pnl_pct`
5. If improved → keep (advance branch)
6. If equal/worse → discard (`git reset`)
7. Log to `results.tsv` (header: `commit\tnet_pnl_pct\ttotal_il_pct\trebalance_count\tsharpe_ratio\tmax_drawdown_pct\tstatus\tdescription`)
8. Repeat

### Agent can explore

- Add/remove/modify indicators
- Change signal logic and regime classification
- Tune config parameters
- Switch between strategy types conditionally
- Adjust bin width dynamically based on volatility
- Optimize capital allocation
- Try small ML models for regime detection (GPU available if needed)

### Agent cannot touch

- `data/` (data pipeline)
- `simulator/` (backtesting engine)
- `evaluate.py` (scoring function)
- Signal interface shape

### Constraints

- Fixed historical dataset for all experiments
- Configurable timeout per evaluation run
- Cannot install new packages

### Compute

Runpod CPU instance for persistent uptime — the research loop runs overnight and the user's laptop may sleep. Instances are spun up/down as needed — no always-on requirement. GPU instance available if agent explores ML-based approaches but not required for indicator-based strategies.

### Dependencies

The existing `pyproject.toml` (from autoresearch LLM training) is not applicable. The DLMM project needs a new `pyproject.toml` with: `pandas`, `numpy`, `pyarrow`, `requests`, `pyyaml`, `matplotlib` (for analysis). No CUDA/torch/training dependencies unless the agent explicitly adds ML approaches later (at which point it would need a GPU instance).

---

## Component 6: Executor CLI (`strategy/`) — TypeScript

Production executor built separately. Reads the optimized strategy and executes it against live Meteora DLMM pools.

### CLI commands

```bash
# Wallet management
dlmm wallet              # show public key + SOL/USDC balances
dlmm withdraw <address>  # withdraw all funds to specified address

# Strategy execution
dlmm start               # begin warm-up → strategy loop
dlmm stop                # graceful exit: remove liquidity, claim fees, stop
dlmm status              # current position, P&L, indicator values

# Cloud deployment
dlmm deploy              # push and start on cloud instance
dlmm terminate           # graceful stop + kill cloud instance
dlmm logs                # tail logs from running instance
```

### Runtime loop

```
start → warm-up period (collect 5m candles, compute indicators)
      → indicators ready → strategy evaluates → first position entry
      → loop every 5m candle:
          fetch latest candle from Meteora API
          update indicators
          evaluate strategy
          if signal != hold:
            execute via Meteora SDK (remove liquidity → add liquidity)
          log state (structured JSON to stdout)
      → on stop/SIGTERM:
          remove all liquidity
          claim accrued fees
          exit cleanly, funds remain in wallet
```

### Warm-up

After starting, the executor collects candles until the longest lookback window is satisfied (30-60 min typically). The strategy decides when to enter — no blind auto-entry. This is consistent with how the strategy behaves during normal operation.

### Graceful shutdown

On `dlmm stop` or SIGTERM: removes liquidity, claims fees, leaves funds in the executor wallet. No orphaned positions.

### Key design decisions

- **Keypair** stored locally, loaded via env var or keyfile path. Never committed to git.
- **Strategy translation:** the final optimized `indicators.py`, `signals.py`, and `config.yaml` from the research loop are manually reimplemented in TypeScript in the executor. This means both the indicator computation and signal logic are rewritten in TS. For v1, exact floating-point parity between Python and TS is not required — minor differences in indicator values at threshold boundaries are accepted as a known limitation. The `config.yaml` values transfer directly.
- **Minimal state:** current position, last candle timestamp, indicator buffer. On restart, warms up again from API. No database.
- **Logging:** structured JSON to stdout, cloud deployment pipes to a file.

### Cloud deployment

The executor runs on a basic cloud instance (not Runpod — any cheap VPS works for execution since there's no GPU requirement). `dlmm deploy` pushes the code and starts the process. `dlmm terminate` gracefully stops and kills the instance. User controls cost by only running when actively deploying capital.

### Not in v1

- No web dashboard
- No multi-pool support
- No multiple positions for >70 bin coverage
- No Telegram/Discord alerts
- No auto-scaling

---

## Rebalance Frequency Expectations

Based on SOL-USDC volatility and DLMM bin mechanics:

| Position Width | Calm Market | Normal | Volatile |
|---|---|---|---|
| ±0.5% (1% total) | every few hours | ~1-2 hrs | minutes |
| ±1% (2% total) | 4-8 hrs | 2-4 hrs | under 1 hr |
| ±2.5% (5% total) | 1-2 days | 6-12 hrs | 2-4 hrs |
| ±5% (10% total) | 3-5 days | 1-2 days | 6-12 hrs |

Expected cadence for a reasonable strategy: 3-12 rebalances per day. Execution latency on the order of minutes is sufficient.

---

## Data Availability & Limitations

### Available from Meteora API

- OHLCV candles (5m-24h), back to Jul 31 2025 (~8 months)
- Historical volume + fees + protocol fees at same granularity
- Current pool config (bin_step, fee rates, TVL)

### Not available (known gaps)

- No historical bin-level liquidity distribution (using TVL-based approximation)
- No individual swap events (old endpoint decommissioned)
- No historical active bin / TVL series (derived from OHLCV + bin_step math)
- 100 datapoints per request limit (handled by pagination)

### Future improvements

- Bitquery integration for swap-level data
- Bin liquidity indexer for more accurate fee share modeling
- Extended historical data from third-party sources
