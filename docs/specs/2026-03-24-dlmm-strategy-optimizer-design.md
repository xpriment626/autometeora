# DLMM Strategy Optimizer — Design Spec

## Overview

An autonomous research system that iterates on concentrated liquidity provisioning strategies for Meteora DLMM pools on Solana, optimizing for Net PnL (fees earned − impermanent loss − rebalance costs). Built on the autoresearch pattern: an agent modifies strategy code, evaluates against historical data, keeps improvements, discards regressions, and repeats indefinitely.

**Scope:** Single pair — SOL-USDC. Single user. CLI-only interface.

**Core metric:** `Net PnL % = (total_fees - total_IL - total_rebalance_costs) / initial_capital`

## Workspace Structure

```
ar-dlmm/                          # plain workspace, not a git repo
├── .claude/                       # Claude Code settings (shared across projects)
├── autometeora/                   # git repo → user's GitHub (upstream: karpathy/autoresearch)
│   ├── data/                      # data pipeline (locked)
│   ├── simulator/                 # backtesting engine (locked)
│   ├── strategy/                  # agent-editable strategy files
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
│                  │   Strategy   │ ◀── agent edits these      │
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

This assumes uniform liquidity distribution across the pool. Underestimates when liquidity is concentrated away from your bins, but directionally correct for a first pass. TVL comes from the pool config snapshot.

### Locked

Agent cannot modify the data pipeline. All experiments run against the same fixed dataset.

---

## Component 2: Simulator (`autometeora/simulator/`)

Backtesting engine that replays historical data through the strategy and tracks position state.

### Simulation loop

```
for each 5m candle in historical data:
    1. Feed candle + rolling indicator history to strategy
    2. Strategy returns a signal (or hold)
    3. Simulator executes signal against simulated pool state
    4. Track: position bins, liquidity deployed, fees accrued, IL
    5. At end: compute Net PnL
```

### Simulated pool state

- **Active bin:** derived from candle close price + bin_step formula: `price = (1 + bin_step/10000) ^ bin_id`
- **Position tracking:** which bins, how much liquidity per bin, strategy type (spot/curve/bid_ask)
- **Fee accrual:** when price passes through your bins, earn `(position_value / pool_tvl) * fees_in_bucket`
- **IL calculation:** difference between hold value and position value at each rebalance
- **Rebalance cost:** simulated swap fee + configurable slippage estimate

### Deterministic

Same strategy + same data = same PnL score every time. No randomness in the simulator.

### Locked

Agent cannot modify the simulator engine — only the strategy that produces signals.

---

## Component 3: Strategy Files (`autometeora/strategy/`) — Agent-Editable

Three files the research agent iterates on.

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

Agent can: change any parameter values. Cannot add new keys (signal interface is fixed).

### Locked

The signal interface shape. The simulator expects specific output fields. Agent changes how signals are computed, not what fields they contain.

---

## Component 4: Evaluator (`autometeora/evaluate.py`) — Locked

Orchestrates the simulation and outputs a single score. Equivalent to the original autoresearch's `val_bpb`.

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
7. Log to `results.tsv`: commit hash, net_pnl_pct, rebalance_count, sharpe_ratio, status, description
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

Runpod CPU instance for persistent uptime (research loop runs overnight, user's laptop may sleep). GPU instance available if agent explores ML-based approaches but not required for indicator-based strategies. Instances are spun up/down as needed — no always-on requirement.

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
- **Strategy translation:** the final optimized `indicators.py`, `signals.py`, and `config.yaml` from the research loop are manually ported to TypeScript in the executor. Manual step for v1.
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
