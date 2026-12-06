from dotenv import load_dotenv
import os
import time
import argparse
from collections import defaultdict
from engine.live.runtime_profile import add_runtime_arguments, resolve_profile, core_config
import json

from pathlib import Path

from config.timeframes import (
    MODE_CONFIG,
    TIMEFRAME_CONFIGS
)

from config.strategies.v1 import SYMBOLS


load_dotenv()

def chunk_list(items, size):
    for i in range(0, len(items), size):
        yield items[i:i + size]

# =========================================================
# CLI
# =========================================================

parser = argparse.ArgumentParser()

add_runtime_arguments(parser)

args = parser.parse_args()

STRATEGY_MODE = args.strategy

mode_config = core_config() if STRATEGY_MODE == "core" else MODE_CONFIG[STRATEGY_MODE]

DEBUG_LOGS = False

TIMEFRAMES = mode_config["timeframes"]
TRIGGER_TF = mode_config["trigger_tf"]

BRANCH_LABEL = (
    f"lookback-10-base-superpuesta-main-tf-{TRIGGER_TF}"
)

# =========================================================
# ENV
# =========================================================

api_key = os.getenv("API_KEY")
secret = os.getenv("SECRET_KEY")

MARKET_DATA_PROVIDER = os.getenv(
    "MARKET_DATA_PROVIDER",
    "local",
).strip().lower()

REDIS_HOST = os.getenv(
    "REDIS_HOST",
    "127.0.0.1",
)

REDIS_PORT = int(
    os.getenv(
        "REDIS_PORT",
        "6379",
    )
)

REDIS_DB = int(
    os.getenv(
        "REDIS_DB",
        "0",
    )
)

MARKET_CLOCK_MODE = os.getenv(
    "MARKET_CLOCK_MODE",
    "real",
).strip().lower()

def _latest_live_trigger_boundary_ms(
    now_ms=None,
):
    if now_ms is None:
        now_ms = int(time.time() * 1000)

    timeframe_ms = int(
        TIMEFRAME_CONFIGS[
            TRIGGER_TF
        ]["ms_per_candle"]
    )

    return (
        (int(now_ms) // timeframe_ms)
        * timeframe_ms
        - 1
    )


def _is_live_entry_window_fresh(
    window_id,
):
    if (
        MARKET_DATA_PROVIDER != "redis"
        or MARKET_CLOCK_MODE != "real"
    ):
        return True, None, None

    boundary_ms = int(window_id)

    if boundary_ms < 10_000_000_000:
        boundary_ms *= 1000

    now_ms = int(time.time() * 1000)

    latest_boundary_ms = (
        _latest_live_trigger_boundary_ms(
            now_ms=now_ms,
        )
    )

    age_ms = max(
        0,
        now_ms - boundary_ms,
    )

    is_fresh = (
        boundary_ms
        == latest_boundary_ms
    )

    return (
        is_fresh,
        latest_boundary_ms,
        age_ms,
    )

HISTORY_FINGERPRINT = (
    os.getenv(
        "HISTORY_FINGERPRINT",
        "0",
    ).strip()
    == "1"
)

HISTORY_FINGERPRINT_EXIT = (
    os.getenv(
        "HISTORY_FINGERPRINT_EXIT",
        "0",
    ).strip()
    == "1"
)

HISTORY_FINGERPRINT_DIR = os.getenv(
    "HISTORY_FINGERPRINT_DIR",
    "history_fingerprints",
)

if MARKET_CLOCK_MODE not in (
    "real",
    "replay",
):
    raise ValueError(
        "MARKET_CLOCK_MODE must be "
        "'real' or 'replay'"
    )

try:
    runtime = resolve_profile(args, MARKET_DATA_PROVIDER, MARKET_CLOCK_MODE, TRIGGER_TF)
except ValueError as exc:
    parser.error(str(exc))
if runtime.core and any(os.getenv(name, "0").strip() == "1" for name in ("VE_REPLAY_ENABLED", "SWEEP_REPLAY_ENABLED")):
    parser.error("CORE V1 does not run replay strategies")
if args.plan:
    print(json.dumps({**runtime.as_dict(), "provider": MARKET_DATA_PROVIDER,
                      "clock": MARKET_CLOCK_MODE, "timeframes": TIMEFRAMES,
                      "trigger_tf": TRIGGER_TF, "symbols": len(set(SYMBOLS)),
                      "consumer": BRANCH_LABEL, "exchange_testnet": True,
                      "position_management": "existing compression-compatible policy" if runtime.core else STRATEGY_MODE}, indent=2))
    raise SystemExit(0)

from engine.live.execution.strategies.core_execution_strategy import CoreExecutionStrategy

from engine.live.journal.compression_watch_journal import CompressionWatchJournal

from engine.live.journal.compression_fidelity_journal import (
    CompressionFidelityJournal,
)

from engine.live.research.confirmed_swing_sweep_replay_strategy import (
    ConfirmedSwingSweepReplayStrategy,
)

from engine.live.research.volume_exhaustion_collector import (
    VolumeExhaustionCollector,
)

from engine.live.research.volume_exhaustion_outcome_tracker import (
    VolumeExhaustionOutcomeTracker,
)

from engine.live.research.volume_exhaustion_replay_strategy import (
    VolumeExhaustionReplayStrategy,
)

from engine.replay.fidelity.history_fingerprint import (
    write_history_fingerprint,
)

from engine.live.data.local_market_data_provider import (
    LocalMarketDataProvider,
)

from engine.live.data.redis_market_data_provider import (
    RedisMarketDataProvider,
)

from engine.live.data.redis_market_data_protocol import (
    REPLAY_BOUNDARY_READY_KEY,
    replay_engine_processed_key,
)

from signals.utils.logger import BotLogger

from services.market_context.btc_correlation_analyzer import (
    BTCCorrelationAnalyzer,
)

from signals.snapshots.signal_compression_snapshot_builder import SignalCompressionSnapshotBuilder

from engine.live.snapshots.compression_snapshot_manager import CompressionSnapshotManager

from engine.live.strategy.modes.compression_strategy import CompressionStrategy

from engine.live.execution.strategies.compression_execution_strategy import CompressionExecutionStrategy

from engine.live.position.position_manager import PositionManager

from engine.live.data.data_buffer import DataBuffer

from engine.live.journal.signal_journal import SignalJournal

from signals.signals_engine import SignalEngine

from engine.live.selection.candidate_scorer import (
    NoOpCandidateScorer,
)

from engine.live.selection.plan_selection_manager import (
    PlanSelectionManager,
)

from engine.live.strategy.entry_engine import EntryEngine

from engine.live.strategy.router import StrategyRouter

from engine.live.execution.execution_engine import ExecutionEngine

from engine.live.execution.strategies.default_execution_strategy import (
    DefaultExecutionStrategy
)

from engine.live.execution.strategies.direction_execution_strategy import DirectionExecutionStrategy

from engine.live.trade.trade_manager import TradeManager

from exchange.binance_exchange import BinanceExchange

from exchange.simulated_futures_exchange import (
    SimulatedFuturesExchange,
)

from ui.banners import print_live_banner

from engine.live.status_writer import StatusWriter

from enums.actions import Action

from engine.live.status_helper import update_status

from services.market_context.btc_velocity_context import BTCVelocityContextService

from engine.live.core_position_context import process_core_boundary_symbol

logger = BotLogger(debug=DEBUG_LOGS)

# =========================================================
# CONFIG
# =========================================================

SYMBOL = "DOGEUSDT"

#TIMEFRAMES = [
#    "5m",
#    "15m",
#    "1h"
#]

#TRIGGER_TF = "15m"

DAYS = 3

DAYS_BY_TF = {
    "1m": 1,
    "5m": 2,
    "15m": 3,
    "30m": 5,
    "1h": 7,
    "4h": 25,
    "1d": 180,
}

STATUS_INTERVAL = 3
MAX_COMPRESSION_ENTRIES_PER_BATCH = 2
MAX_SELECTED_PLANS_PER_WINDOW = len(SYMBOLS)

# =========================================================
# INIT BUFFER
# =========================================================

buffer = DataBuffer(
    TIMEFRAMES,
    symbols=SYMBOLS,
    event_timeframes={"1m"} if runtime.bounded_live_buffer else None,
)

if MARKET_DATA_PROVIDER == "redis":
    market_data = RedisMarketDataProvider(
        buffer=buffer,
        symbols=SYMBOLS,
        timeframes=TIMEFRAMES,
        consumer_name=BRANCH_LABEL,
        host=REDIS_HOST,
        port=REDIS_PORT,
        db=REDIS_DB,
        clock_mode=MARKET_CLOCK_MODE,
    )

elif MARKET_DATA_PROVIDER == "local":
    market_data = LocalMarketDataProvider(
        buffer=buffer,
        symbols=SYMBOLS,
        timeframes=TIMEFRAMES,
        days_by_tf=DAYS_BY_TF,
        chunk_size=15,
        stale_after=90,
    )

else:
    raise ValueError(
        "Invalid MARKET_DATA_PROVIDER: "
        f"{MARKET_DATA_PROVIDER!r}. "
        "Expected 'local' or 'redis'."
    )
    
volume_exhaustion_collector = (
    VolumeExhaustionCollector(
        buffer=buffer,
        timeframe="1m",
        baseline_lookback=30,
        min_relative_volume=2.0,
        rsi_period=14,
        events_path=os.getenv(
            "VOLUME_EXHAUSTION_EVENTS_PATH",
            "volume_exhaustion_events.csv",
        ),
    ) if runtime.volume_exhaustion else None
)

volume_exhaustion_outcome_tracker = (
    VolumeExhaustionOutcomeTracker(
        buffer=buffer,
        outcomes_path=os.getenv(
            "VOLUME_EXHAUSTION_OUTCOMES_PATH",
            "volume_exhaustion_outcomes.csv",
        ),
    ) if runtime.volume_exhaustion else None
)

signal_journal = SignalJournal(
    "live_signals_multi_asset.csv"
) if runtime.legacy_entries else None

print_live_banner()

print(
    f"\033[96m[BRANCH]\033[0m "
    f"{BRANCH_LABEL}"
)

print(
    f"\033[96m[MARKET DATA]\033[0m "
    f"provider={market_data.__class__.__name__}"
)

print(
    f"\033[96m[MARKET DATA]\033[0m "
    f"mode={MARKET_DATA_PROVIDER}"
)

print(
    f"\033[95m[STRATEGY]\033[0m "
    f"mode={STRATEGY_MODE}\n"
)

# =========================================================
# LOAD HISTORICAL
# =========================================================

market_data.load_history()


# =========================================================
# HISTORY FINGERPRINT
# =========================================================

if HISTORY_FINGERPRINT:

    fingerprint_mode = (
        "replay"
        if MARKET_CLOCK_MODE == "replay"
        else "live"
    )

    (
        fingerprint_path,
        fingerprint,
    ) = write_history_fingerprint(
        buffer=buffer,
        symbols=SYMBOLS,
        timeframes=TIMEFRAMES,
        mode=fingerprint_mode,
        branch_label=BRANCH_LABEL,
        output_dir=(
            HISTORY_FINGERPRINT_DIR
        ),
    )

    print(
        "[HISTORY FINGERPRINT] "
        f"mode={fingerprint_mode} "
        f"pairs={len(fingerprint['pairs'])} "
        f"global_sha256="
        f"{fingerprint['global_sha256']} "
        f"path={fingerprint_path}"
    )

    if HISTORY_FINGERPRINT_EXIT:
        print(
            "[HISTORY FINGERPRINT] "
            "exit requested; "
            "strategy/execution not started"
        )

        raise SystemExit(0)


IS_REPLAY = (
    MARKET_DATA_PROVIDER == "redis"
    and MARKET_CLOCK_MODE == "replay"
)

VE_REPLAY_ENABLED = (
    os.getenv(
        "VE_REPLAY_ENABLED",
        "0",
    ).strip()
    == "1"
)

volume_exhaustion_replay_strategy = None

if VE_REPLAY_ENABLED:

    if not IS_REPLAY:
        raise RuntimeError(
            "VE_REPLAY_ENABLED can only be used "
            "with MARKET_CLOCK_MODE=replay"
        )

    volume_exhaustion_replay_strategy = (
        VolumeExhaustionReplayStrategy(
            buffer=buffer,

            trades_path=os.getenv(
                "VE_REPLAY_TRADES_PATH",
                (
                    "volume_exhaustion_"
                    "replay_trades.csv"
                ),
            ),

            rsi_max=float(
                os.getenv(
                    "VE_RSI_MAX",
                    "25",
                )
            ),

            relative_volume_min=float(
                os.getenv(
                    "VE_REL_VOL_MIN",
                    "2.5",
                )
            ),

            volume_3m_min=float(
                os.getenv(
                    "VE_VOL3M_MIN",
                    "2.0",
                )
            ),

            hv5_min=int(
                os.getenv(
                    "VE_HV5_MIN",
                    "2",
                )
            ),

            move_3m_max=float(
                os.getenv(
                    "VE_MOVE3M_MAX",
                    "-0.75",
                )
            ),

            running_low_lookback=int(
                os.getenv(
                    "VE_LOW_LOOKBACK",
                    "30",
                )
            ),

            max_distance_low_pct=float(
                os.getenv(
                    "VE_LOW_DISTANCE_MAX_PCT",
                    "0.15",
                )
            ),

            confirmation_bars=int(
                os.getenv(
                    "VE_CONFIRM_BARS",
                    "3",
                )
            ),

            tp_pct=float(
                os.getenv(
                    "VE_TP_PCT",
                    "0.75",
                )
            ),

            sl_pct=float(
                os.getenv(
                    "VE_SL_PCT",
                    "0.50",
                )
            ),

            max_hold_bars=int(
                os.getenv(
                    "VE_MAX_HOLD_BARS",
                    "30",
                )
            ),

            notional_usdt=float(
                os.getenv(
                    "VE_NOTIONAL_USDT",
                    "100",
                )
            ),

            taker_fee_pct=float(
                os.getenv(
                    "VE_TAKER_FEE_PCT",
                    "0.05",
                )
            ),
        )
    )

SWEEP_REPLAY_ENABLED = (
    os.getenv(
        "SWEEP_REPLAY_ENABLED",
        "0",
    ).strip()
    == "1"
)

confirmed_swing_sweep_replay_strategy = None

if SWEEP_REPLAY_ENABLED:

    if not IS_REPLAY:
        raise RuntimeError(
            "SWEEP_REPLAY_ENABLED can only be used "
            "with MARKET_CLOCK_MODE=replay"
        )

    required_sweep_timeframes = {
        "1m",
        "15m",
    }

    if not required_sweep_timeframes.issubset(
        set(TIMEFRAMES)
    ):
        raise RuntimeError(
            "Sweep Replay V1 requires 1m and 15m "
            f"in TIMEFRAMES, got={TIMEFRAMES}"
        )

    confirmed_swing_sweep_replay_strategy = (
        ConfirmedSwingSweepReplayStrategy(
            buffer=buffer,

            events_path=os.getenv(
                "SWEEP_REPLAY_EVENTS_PATH",
                (
                    "replay-artifacts/"
                    "confirmed_swing_sweep_v1_events.csv"
                ),
            ),

            trades_path=os.getenv(
                "SWEEP_REPLAY_TRADES_PATH",
                (
                    "replay-artifacts/"
                    "confirmed_swing_sweep_v1_trades.csv"
                ),
            ),

            # CANDIDATE V1 CONGELADA
            swing_timeframe="15m",
            left_bars=5,
            right_bars=5,
            min_prominence_pct=0.0,
            min_departure_pct=0.20,
            max_sweep_age_minutes=360,
            entry_offset_pct=0.05,
            tp_pct=0.75,
            sl_pct=1.00,
            max_hold_bars=180,
            fee_per_side_pct=0.05,

            reset_output=(
                os.getenv(
                    "SWEEP_REPLAY_RESET_OUTPUT",
                    "1",
                ).strip()
                == "1"
            ),
        )
    )

if (
    MARKET_CLOCK_MODE == "replay"
    and MARKET_DATA_PROVIDER != "redis"
):
    raise RuntimeError(
        "Replay clock requires "
        "MARKET_DATA_PROVIDER=redis"
    )
    
# =========================================================
# EXCHANGE
# =========================================================

if IS_REPLAY:

    replay_initial_balance = float(
        os.getenv(
            "REPLAY_INITIAL_BALANCE",
            "1000.0",
        )
    )

    exchange = SimulatedFuturesExchange(
        market_data=buffer,
        initial_balance=replay_initial_balance,
    )

    print(
        "\033[95m[REPLAY EXCHANGE]\033[0m "
        "Simulated Futures Exchange enabled"
    )

else:

    exchange = BinanceExchange(
        api_key=api_key,
        api_secret=secret,
        testnet=True,
    )

# =========================================================
# TEST API CONNECTION
# =========================================================

if IS_REPLAY:

    balance = exchange.get_balance()

    print(
        "\033[95m[REPLAY EXCHANGE]\033[0m "
        f"Initial balance: {balance:.2f} USDT"
    )

else:

    try:

        print(
            f"\033[94m[EXCHANGE]\033[0m "
            f"🔐 Testing Binance API connection."
        )

        balance = exchange.get_balance()

        print(
            f"\033[94m[EXCHANGE]\033[0m "
            f"✅ Binance account connected!"
        )

        print(
            f"\033[94m[EXCHANGE]\033[0m "
            f"💰 USDT Balance: {balance}\n"
        )

    except Exception as e:

        print(
            f"\033[94m[EXCHANGE]\033[0m "
            f"❌ Binance API connection failed"
        )

        print(e)

        raise SystemExit(1)

# =========================================================
# INIT ENGINES
# =========================================================

signals = SignalEngine(
    buffer,
    config=mode_config,
    mode="direction" if STRATEGY_MODE in ("compression", "core") else STRATEGY_MODE
)

if runtime.legacy_entries:
    entry_engine = EntryEngine(
        buffer,
        debug=True,
        config=mode_config,
        symbol=SYMBOL,
    )

    candidate_scorer = NoOpCandidateScorer()

    plan_selection_manager = PlanSelectionManager(
        scorer=candidate_scorer,
        max_selected_per_window=MAX_SELECTED_PLANS_PER_WINDOW,
        minimum_score=None,
    )

    trade_manager = TradeManager(
        buffer,
        debug=True
    )

    btc_correlation_analyzer = BTCCorrelationAnalyzer(
        buffer=buffer,
        btc_symbol="BTCUSDT",
    )
position_manager = PositionManager(exchange)

if runtime.core:
    execution_strategy = CoreExecutionStrategy()
elif STRATEGY_MODE == "compression":
    execution_strategy = CompressionExecutionStrategy()
elif STRATEGY_MODE == "direction":
    execution_strategy = DirectionExecutionStrategy()
else:
    execution_strategy = DefaultExecutionStrategy()
    
execution = ExecutionEngine(
    exchange,
    position_manager,
    execution_strategy,
    symbol=SYMBOL,
    execution_mode=(
        "replay"
        if IS_REPLAY
        else "live"
    ),
)

status_writer = StatusWriter()

status_data = status_writer._read_current()

last_signal_direction = None if runtime.core else status_data.get("signal_direction")

if runtime.legacy_entries:
    strategy_router = StrategyRouter(
        mode="direction" if STRATEGY_MODE == "compression" else STRATEGY_MODE,
        entry_rules=mode_config.get(
            "entry_rules",
            "standard"
        )
    )

    btc_context_service = BTCVelocityContextService()

if runtime.compression_snapshots:
    compression_snapshot_builder = SignalCompressionSnapshotBuilder(
        buffer,
        trigger_tf=TRIGGER_TF,
    )
    compression_snapshot_manager = CompressionSnapshotManager()

if runtime.legacy_entries:
    compression_watch_journal = CompressionWatchJournal()
    compression_fidelity_journal = CompressionFidelityJournal()

    compression_strategy = CompressionStrategy(
        buffer=buffer,
        journal=compression_watch_journal,
        fidelity_journal=compression_fidelity_journal,
        market_flow_provider=market_data,
        max_watch_candles=8,
        max_pullback_candles=5,
        pullback_max_pct=1.2,
        pullback_min_hold_high=True,
    )

# =========================================================
# STATUS DEFAULT
# =========================================================

last_status_ts = 0

last_signal_side = "N/A"

last_signal_trend = None
last_signal_momentum = None
opening_position = False

status_writer.write({
    "engine_online": True,
    "ws_online": False,
    "symbol": SYMBOL,
    "balance": 0.0,
    "position_side": "NONE",
    "position_qty": 0.0,
    "entry_price": 0.0,
    "unpnl": 0.0,
    "last_signal": "N/A",
    "signal_trend": None,
    "signal_direction": None,
    "signal_momentum": None,
    
    # 🔥 NUEVO
    "strategy_mode": STRATEGY_MODE,
    "trigger_tf": TRIGGER_TF,
    
    "last_executed_strategy": None,
    "last_router_action": None,
    "last_router_reason": "core_entries_disabled" if runtime.core else None,
    "runtime_features": runtime.as_dict(),
    **({"last_plan_status": "DISABLED", "last_plan_reason": "core_entries_disabled",
        "last_plan_side": None, "last_plan_entry": None, "last_plan_tp": None,
        "last_plan_sl": None, "last_plan_atr": None, "last_plan_atr_pct": None}
       if runtime.core else {}),
})

# =========================================================
# RESTORE STATE
# =========================================================

restored_count = 0

if not IS_REPLAY:

    for symbol in SYMBOLS:
        try:
            before = len(
                execution.positions
            )

            execution.restore_state(
                symbol
            )

            after = len(
                execution.positions
            )

            if after > before:
                restored_count += 1

        except Exception as e:
            print(
                "\033[94m[SYNC]\033[0m "
                f"⚠️ Restore failed | "
                f"symbol={symbol} | "
                f"error={e}"
            )
            continue

    if restored_count == 0:
        print(
            "\033[94m[SYNC]\033[0m "
            "ℹ️ No position restored."
        )
    else:
        print(
            "\033[94m[SYNC]\033[0m "
            f"✅ Restored "
            f"{restored_count} positions: "
            f"{list(execution.positions.keys())}"
        )

else:

    print(
        "\033[95m[REPLAY]\033[0m "
        "Snapshot restore disabled"
    )

# =========================================================
# CONNECT WS
# =========================================================

market_data.start()

last_replay_boundary_ts = None
last_replay_context_processed_ts = None


def get_replay_boundary():
    if (
        MARKET_DATA_PROVIDER != "redis"
        or MARKET_CLOCK_MODE != "replay"
    ):
        return None

    raw = market_data.redis.get(
        REPLAY_BOUNDARY_READY_KEY
    )

    if not raw:
        return None

    payload = json.loads(raw)

    timestamp = int(
        payload["timestamp"]
    )

    end_stream_id = str(
        payload["end_stream_id"]
    )

    return {
        "timestamp": timestamp,
        "end_stream_id": end_stream_id,
    }

def publish_replay_engine_ack(
    boundary_ts,
):
    if (
        MARKET_DATA_PROVIDER != "redis"
        or MARKET_CLOCK_MODE != "replay"
    ):
        return

    market_data.redis.set(
        replay_engine_processed_key(
            BRANCH_LABEL
        ),
        int(boundary_ts),
    )

print(
    "\033[94m[LIVE ENGINE]\033[0m "
    "🚀 Live Engine started! Ctrl+C to stop.\n"
)

# =========================================================
# HEARTBEAT
# =========================================================

def write_heartbeat():

    try:
        balance = exchange.get_balance()
    except Exception:
        balance = 0.0

    try:
        open_positions = exchange.get_open_positions()
    except Exception:
        open_positions = []

    first_position = open_positions[0] if open_positions else None

    if first_position:
        position_side = first_position["side"]
        position_qty = first_position["quantity"]
        entry_price = first_position["entry_price"]
        unpnl = first_position["unrealized_pnl"]
        symbol_status = first_position["symbol"]

    else:
        position_side = "NONE"
        position_qty = 0.0
        entry_price = 0.0
        unpnl = 0.0
        symbol_status = SYMBOL

    current_status = status_writer._read_current()
    diagnostics = {}
    if runtime.bounded_live_buffer:
        diagnostics = buffer.close_memory_stats()
        try:
            with open("/proc/self/status", encoding="utf-8") as proc_status:
                for line in proc_status:
                    if line.startswith(("VmRSS:", "VmHWM:")):
                        key, value = line.split(":", 1)
                        diagnostics[key + "_KiB"] = int(value.split()[0])
        except (OSError, ValueError, IndexError):
            pass
        diagnostics.update({
            "pending_trigger_boundaries": len(pending_trigger_batches),
            "pending_context_boundaries": len(pending_context_batches),
            "provider_pending_boundaries": len(market_data._live_boundary_batches),
            "provider_last_released": market_data._live_boundary_last_released,
        })
        if volume_exhaustion_outcome_tracker is not None:
            diagnostics["volume_active_events"] = len(volume_exhaustion_outcome_tracker.active_events)
        print("[ENGINE MEMORY] " + json.dumps(diagnostics, sort_keys=True))

    status_writer.write({
        "engine_online": True,
        "ws_online": market_data.is_connected,
        "symbol": symbol_status,
        "balance": balance,

        # compat dashboard viejo
        "position_side": position_side,
        "position_qty": position_qty,
        "entry_price": entry_price,
        "unpnl": unpnl,

        # nuevo multi-position
        "open_positions": open_positions,

        "last_signal": last_signal_side,
        "signal_trend": last_signal_trend,
        "signal_direction": last_signal_direction,
        "signal_momentum": last_signal_momentum,

        "strategy_mode": STRATEGY_MODE,
        "trigger_tf": TRIGGER_TF,
        "runtime_features": runtime.as_dict(),
        "memory_diagnostics": diagnostics,
        
        "last_executed_strategy": current_status.get("last_executed_strategy"),
        "last_router_action": current_status.get("last_router_action"),
        "last_router_reason": current_status.get("last_router_reason"),
    })
    
# =========================================================
# EVENT LOOP
# =========================================================

try:

    max_trigger_queue = 0

    pending_context_batches = defaultdict(set)
    pending_trigger_batches = defaultdict(set)

    while True:

        replay_boundary = None

        if (
            MARKET_DATA_PROVIDER == "redis"
            and MARKET_CLOCK_MODE == "replay"
        ):
            replay_boundary = (
                get_replay_boundary()
            )

            if replay_boundary is None:
                time.sleep(0.01)
                continue

            replay_boundary_ts = int(
                replay_boundary["timestamp"]
            )
            
            exchange.set_market_timestamp(
                replay_boundary_ts
            )

            if (
                last_replay_boundary_ts
                == replay_boundary_ts
            ):
                time.sleep(0.01)
                continue

        now = time.time()

        # =================================================
        # HEARTBEAT
        # =================================================

        if now - last_status_ts >= STATUS_INTERVAL:

            write_heartbeat()

            last_status_ts = now

        # =================================================
        # 1m CONTEXT UPDATE
        # =================================================

        context_events = []

        while True:
            context_event = (
                buffer.consume_any_closed_tf("1m")
            )

            if not context_event:
                break

            context_events.append(
                context_event
            )

        if MARKET_CLOCK_MODE == "replay" or runtime.bounded_live_buffer:
            context_events.sort(
                key=lambda item: (
                    item[1],
                    item[0],
                )
            )

        for context_symbol, context_close_time in context_events:
            context_close_time = int(
                context_close_time
            )

            pending_context_batches[
                context_close_time
            ].add(context_symbol)

            # ==========================================
            # VOLUME EXHAUSTION OUTCOMES
            # ==========================================
            #
            # IMPORTANTE:
            # Primero actualizamos eventos ANTERIORES
            # con esta nueva vela.
            #
            # Después evaluamos si esta misma vela
            # crea un evento NUEVO.
            #
            # De esta forma T0 nunca cuenta como T+1.
            # ==========================================

            context_candle = (
                buffer.closed_candle_at(
                    context_symbol,
                    "1m",
                    context_close_time,
                )
            )

            if runtime.volume_exhaustion:
                if context_candle is not None:

                    completed_outcomes = (
                        volume_exhaustion_outcome_tracker
                        .on_candle(
                            symbol=context_symbol,
                            close_time=context_close_time,
                            candle=context_candle,
                        )
                    )

                    for outcome in completed_outcomes:
                        print(
                            "[VOLUME EXHAUSTION OUTCOME] "
                            f"symbol={outcome['symbol']} "
                            f"side={outcome['potential_side']} "
                            f"r5={outcome['return_5m_pct']:.3f}% "
                            f"mfe5={outcome['mfe_5m_pct']:.3f}% "
                            f"mae5={outcome['mae_5m_pct']:.3f}% "
                            f"r30={outcome['return_30m_pct']:.3f}% "
                            f"mfe30={outcome['mfe_30m_pct']:.3f}% "
                            f"mae30={outcome['mae_30m_pct']:.3f}%"
                        )

                    if (
                        volume_exhaustion_replay_strategy
                        is not None
                    ):
                        (
                            volume_exhaustion_replay_strategy
                            .on_candle(
                                symbol=context_symbol,
                                close_time=context_close_time,
                                candle=context_candle,
                            )
                        )
                    
                    if (
                        context_candle is not None
                        and confirmed_swing_sweep_replay_strategy
                        is not None
                    ):
                        (
                            confirmed_swing_sweep_replay_strategy
                            .on_candle(
                                symbol=context_symbol,
                                close_time=context_close_time,
                                candle=context_candle,
                            )
                        )

                    
                # ==========================================
                # DETECT NEW EVENT
                # ==========================================

                event = (
                    volume_exhaustion_collector.evaluate(
                        symbol=context_symbol,
                        close_time=context_close_time,
                    )
                )

                if event:

                    registered = (
                        volume_exhaustion_outcome_tracker
                        .register(event)
                    )
                
                    if (
                        volume_exhaustion_replay_strategy
                        is not None
                    ):
                        (
                            volume_exhaustion_replay_strategy
                            .on_event(event)
                        )

                    print(
                        "[VOLUME EXHAUSTION CANDIDATE] "
                        f"symbol={event['symbol']} "
                        f"dir={event['candle_direction']} "
                        f"vol={event['relative_volume']:.2f}x "
                        f"vol3m={event['volume_3m_ratio']:.2f}x "
                        f"hv5={event['high_volume_candles_5m']} "
                        f"move3m={event['move_3m_pct']:.3f}% "
                        f"move5m={event['move_5m_pct']:.3f}% "
                        f"rsi={event['rsi_1m']:.1f} "
                        f"closeLoc={event['close_location']:.2f} "
                        f"eff3m={event['efficiency_3m']:.4f} "
                        f"tracking={registered}"
                    )
            
        replay_context_symbols = []

        if IS_REPLAY:
            replay_context_boundary = pending_context_batches.get(
                int(replay_boundary_ts),
                set(),
            )

            if (
                replay_context_boundary == set(SYMBOLS)
                and last_replay_context_processed_ts
                != int(replay_boundary_ts)
            ):
                replay_context_symbols = sorted(
                    replay_context_boundary
                )
            
        context_symbols = [
            symbol
            for symbol, _ in context_events
        ]
            
        if context_symbols:
            unique_context_symbols = set(
                context_symbols
            )

            duplicate_context_events = (
                len(context_symbols)
                - len(unique_context_symbols)
            )

            print(
                "[MAIN 1M CONTEXT] "
                f"events={len(context_symbols)} "
                f"unique={len(unique_context_symbols)} "
                f"duplicates={duplicate_context_events} "
                f"expected={len(set(SYMBOLS))}"
            )
            
        # =================================================
        # REPLAY PROTECTIVE ORDER EXECUTION
        # =================================================

        if IS_REPLAY:

            replay_open_symbols = set(
                exchange.positions.keys()
            )

            replay_symbols_to_check = (
                replay_context_boundary
                & replay_open_symbols
            )

            for replay_symbol in sorted(
                replay_symbols_to_check
            ):

                candle = buffer.closed_candle_at(
                    replay_symbol,
                    "1m",
                    int(replay_boundary_ts),
                )

                if candle is None:
                    raise RuntimeError(
                        "Replay 1m close event without "
                        f"candle | symbol={replay_symbol}"
                    )

                exit_event = exchange.process_candle(
                    symbol=replay_symbol,
                    open_price=candle["open"],
                    high=candle["high"],
                    low=candle["low"],
                    close=candle["close"],
                    timestamp_ms=replay_boundary_ts,
                )

                if exit_event:

                    print(
                        "\033[95m[REPLAY EXIT EVENT]\033[0m "
                        f"symbol={replay_symbol} "
                        f"reason={exit_event['exit_reason']} "
                        f"gross={exit_event['gross_pnl']:.8f} "
                        f"net={exit_event['net_pnl']:.8f} "
                        f"ambiguous={exit_event['ambiguous']}"
                    )
                    
                    execution.handle_replay_exit(
                        exit_event
                    )
                    
            if replay_context_symbols:
                last_replay_context_processed_ts = int(
                    replay_boundary_ts
                )
                    
        # =================================================
        # PRICE UPDATE
        # =================================================

        for pos_symbol in list(execution.positions.keys()):

            price = buffer.last_price(pos_symbol)
            timestamp = buffer.last_timestamp(pos_symbol)

            if price is not None and timestamp is not None:
                execution.on_price_update(
                    pos_symbol,
                    price,
                    timestamp
                )

        for context_symbol in context_symbols:

            if not execution.get_position(
                context_symbol
            ):
                continue

            context_signal = (
                signals.generate_direction_context(
                    context_symbol
                )
            )

            if not context_signal:
                continue

            context_price = buffer.last_price(
                context_symbol
            )

            micro = getattr(
                context_signal,
                "micro",
                None,
            )

            execution.update_position_context(
                symbol=context_symbol,
                trend=context_signal.trend.value,
                direction=context_signal.direction.value,
                momentum=context_signal.momentum.value,
                micro_momentum=(
                    micro.value
                    if micro
                    else context_signal.momentum.value
                ),
                current_price=context_price,
                ema20_1m=getattr(
                    context_signal,
                    "ema20_1m",
                    None,
                ),
                ema34_1m=getattr(
                    context_signal,
                    "ema34_1m",
                    None,
                ),
                ema50_1m=getattr(
                    context_signal,
                    "ema50_1m",
                    None,
                ),
            )
        # =================================================
        # TRIGGER TF CLOSED
        # =================================================
        
        closed_events_snapshot = buffer.closed_events_snapshot()

        pending_trigger = sum(
            1
            for _, tf, _ in closed_events_snapshot
            if tf == TRIGGER_TF
        )

        if pending_trigger > 0:
            max_trigger_queue = max(max_trigger_queue, pending_trigger)

            print(
                f"\033[93m[{TRIGGER_TF} QUEUE]\033[0m "
                f"pending={pending_trigger} max={max_trigger_queue}"
            )

        # =================================================
        # BUILD TRIGGER BATCHES BY CANDLE BOUNDARY
        # =================================================

        if TRIGGER_TF == "1m":

            # Los eventos 1m ya fueron consumidos arriba y agrupados
            # por close_time en pending_context_batches.
            for boundary_ts, symbols in pending_context_batches.items():
                pending_trigger_batches[
                    int(boundary_ts)
                ].update(symbols)

            pending_context_batches.clear()

        else:

            while True:
                trigger_event = (
                    buffer.consume_any_closed_tf(
                        TRIGGER_TF
                    )
                )

                if not trigger_event:
                    break

                trigger_symbol, trigger_close_time = trigger_event

                pending_trigger_batches[
                    int(trigger_close_time)
                ].add(trigger_symbol)


        symbols_to_process = []
        trigger_batch_boundary_ts = None
        
        replay_boundary_complete = False


        # =================================================
        # SELECT BOUNDARY TO PROCESS
        # =================================================

        if MARKET_CLOCK_MODE == "replay":

            # En replay SOLO procesamos el boundary que el replay
            # engine declaró listo.
            trigger_batch_boundary_ts = int(
                replay_boundary_ts
            )

            expected_symbols = set(SYMBOLS)

            boundary_symbols = pending_trigger_batches.get(
                trigger_batch_boundary_ts,
                set(),
            )

            replay_boundary_complete = (
                boundary_symbols == expected_symbols
            )

            if replay_boundary_complete:
                symbols_to_process = sorted(
                    pending_trigger_batches.pop(
                        trigger_batch_boundary_ts
                    )
                )

        else:

            # En LIVE procesamos siempre el boundary
            # más viejo, pero solamente cuando:
            #
            # 1. llegaron TODOS los símbolos del trigger TF
            # 2. el Redis provider terminó de aplicar
            #    TODOS los TF que cierran en ese boundary
            #
            # Esto evita evaluar una boundary parcial.
            if pending_trigger_batches:

                trigger_batch_boundary_ts = min(
                    pending_trigger_batches
                )

                expected_symbols = set(
                    SYMBOLS
                )

                boundary_symbols = (
                    pending_trigger_batches.get(
                        trigger_batch_boundary_ts,
                        set(),
                    )
                )

                live_trigger_complete = (
                    boundary_symbols
                    == expected_symbols
                )

                live_boundary_applied = True

                if (
                    MARKET_DATA_PROVIDER == "redis"
                    and MARKET_CLOCK_MODE == "real"
                ):
                    live_boundary_applied = (
                        market_data
                        .is_live_boundary_applied(
                            trigger_batch_boundary_ts
                        )
                    )

                if (
                    live_trigger_complete
                    and live_boundary_applied
                ):
                    symbols_to_process = sorted(
                        pending_trigger_batches.pop(
                            trigger_batch_boundary_ts
                        )
                    )

        if symbols_to_process:

            unique_symbols_to_process = set(
                symbols_to_process
            )

            duplicate_trigger_events = (
                len(symbols_to_process)
                - len(unique_symbols_to_process)
            )

            missing_trigger_symbols = sorted(
                set(SYMBOLS)
                - unique_symbols_to_process
            )

            print(
                f"\033[93m[{TRIGGER_TF} BATCH]\033[0m "
                f"events={len(symbols_to_process)} "
                f"unique={len(unique_symbols_to_process)} "
                f"expected={len(set(SYMBOLS))} "
                f"duplicates={duplicate_trigger_events} "
                f"missing={len(missing_trigger_symbols)} "
                f"missing_symbols="
                f"{','.join(missing_trigger_symbols) or '-'}"
            )

            batch_started = time.perf_counter()
            max_delay_seen = 0
            compression_entries_opened_in_batch = 0
            
            if STRATEGY_MODE == "compression":
                compression_strategy.reset_stats()
                
            for symbol in symbols_to_process:

                logger.debug(
                    f"\033[93m[LIVE MAIN]\033[0m "
                    f"✅ {TRIGGER_TF} close event consumed"
                )

                # =================================================
                # 1. SNAPSHOT + SIGNAL GENERATION (PRIMERO SIEMPRE)
                # =================================================
                if trigger_batch_boundary_ts is None:
                    raise RuntimeError(
                        "Trigger batch without boundary | "
                        f"symbol={symbol}"
                    )

                closed_candle_ts = int(
                    trigger_batch_boundary_ts
                )

                trigger_candle = buffer.closed_candle_at(
                    symbol,
                    TRIGGER_TF,
                    closed_candle_ts,
                )

                if trigger_candle is None:
                    raise RuntimeError(
                        "Trigger candle missing for batch boundary | "
                        f"symbol={symbol} "
                        f"tf={TRIGGER_TF} "
                        f"boundary={closed_candle_ts}"
                    )

                close_price = float(
                    trigger_candle["close"]
                )
                
                # =================================================
                # COMPRESSION SNAPSHOT LIVE
                # =================================================

                if runtime.core:
                    process_core_boundary_symbol(
                        symbol=symbol, close_price=close_price,
                        boundary=trigger_batch_boundary_ts,
                        execution=execution, signals=signals,
                        snapshot_builder=compression_snapshot_builder if runtime.compression_snapshots else None,
                        snapshot_manager=compression_snapshot_manager if runtime.compression_snapshots else None,
                    )
                    max_delay_seen = max(max_delay_seen, time.time() - closed_candle_ts / 1000)
                    continue

                if runtime.compression_snapshots:
                    compression_snapshot = compression_snapshot_builder.build(
                        symbol,
                        as_of_ts=trigger_batch_boundary_ts,
                    )

                    if compression_snapshot:
                        compression_snapshot_manager.save(compression_snapshot)

                if not closed_candle_ts:
                    continue

                closed_ts = closed_candle_ts

                if closed_ts > 10_000_000_000:
                    closed_ts = closed_ts / 1000

                event_delay_sec = time.time() - closed_ts

                logger.debug(
                    f"\033[91m[EVENT DELAY]\033[0m "
                    f"{symbol} tf={TRIGGER_TF} "
                    f"delay={event_delay_sec:.2f}s"
                )
                
                max_delay_seen = max(
                    max_delay_seen,
                    event_delay_sec
                )

                signal_started = time.perf_counter()

                signal = signals.generate_signal(
                    symbol,
                    as_of_ts=trigger_batch_boundary_ts,
                )

                elapsed_ms = (time.perf_counter() - signal_started) * 1000

                logger.debug(
                    f"\033[96m[ANALYZE TIME]\033[0m "
                    f"{symbol} {elapsed_ms:.2f}ms"
                )

                if not signal:
                    continue
                

                signal_delay_sec = (
                    int(time.time() * 1000) - int(signal.signal_ts)
                ) / 1000

                logger.debug(
                    f"\033[91m[SIGNAL DELAY]\033[0m "
                    f"{symbol} delay={signal_delay_sec:.2f}s"
                )
                
                btc_context = btc_context_service.evaluate(
                    buffer,
                    as_of_ts=trigger_batch_boundary_ts,
                )

                logger.debug(
                    f"[BTC CONTEXT] "
                    f"state={btc_context.state} | "
                    f"reason={btc_context.reason} | "
                    f"v15={btc_context.velocity_15m} | "
                    f"v1h={btc_context.velocity_1h} | "
                    f"move15={btc_context.signed_move_15m_pct} | "
                    f"move1h={btc_context.signed_move_1h_pct} | "
                    f"d15={btc_context.direction_15m} | "
                    f"d1h={btc_context.direction_1h} | "
                    f"alignment={btc_context.direction_alignment}"
                )
                
                # ================================
                # DEBUG ROUTER INPUT
                # ================================

                compression_signal_context = {}

                if STRATEGY_MODE == "compression":

                    compression_result = compression_strategy.evaluate(
                        symbol=symbol,
                        signal=signal,
                        tf=TRIGGER_TF,
                        btc_context=btc_context,
                        current_position=execution.get_position(symbol),
                        as_of_ts=trigger_batch_boundary_ts,
                    )

                    trade_action = compression_result.trade_action
                    compression_signal_context = compression_result.signal_context

                else:
                    trade_action = strategy_router.evaluate(
                        signal,
                        previous_direction=None,
                        current_position=execution.get_position(symbol),
                    )

                update_status(
                    status_writer,
                    last_router_action=trade_action.action.value,
                    last_router_reason=trade_action.reason
                )
                
                if trade_action.action != Action.HOLD:
                    print(
                        f"\033[93m[STRATEGY ROUTER]\033[0m "
                        f"symbol={symbol} "
                        f"action={trade_action.action.value} "
                        f"reason={trade_action.reason}"
                    )

                logger.debug(
                    f"\033[93m[LIVE MAIN]\033[0m "
                    f"signal returned: {signal}"
                )

                # =================================================
                # 2. UPDATE CONTEXT (SI YA HAY POSICIÓN)
                # =================================================

                if execution.get_position(symbol):

                    execution.update_position_context(
                        symbol=symbol,
                        trend=signal.trend.value,
                        direction=signal.direction.value,
                        momentum=signal.momentum.value,
                        micro_momentum=signal.momentum.value if signal.momentum else None,
                        current_price=close_price,                    
                        ema20_1m=getattr(signal, "ema20_1m", None),
                        ema34_1m=getattr(signal, "ema34_1m", None),
                        ema50_1m=getattr(signal, "ema50_1m", None),
                    )

                # =================================================
                # 3. STATUS UPDATE
                # =================================================

                last_signal_side = trade_action.action.value
                last_signal_trend = signal.trend.value
                last_signal_direction = signal.direction.value
                last_signal_momentum = signal.momentum.value

                # =================================================
                # 4. SIGNAL JOURNAL
                # =================================================

                signal_journal.log_signal(
                    timestamp=signal.signal_ts,
                    tf=TRIGGER_TF,
                    side=trade_action.action.value,
                    signal_price=signal.signal_price,
                    direction=signal.direction.value,
                    trend=signal.trend.value,
                    momentum=signal.momentum.value,
                )

                # =================================================
                # 5. HOLD CHECK
                # =================================================

                if trade_action.action == Action.HOLD:
                    continue
                
                # =================================================
                # GLOBAL POSITION LOCK
                # =================================================

                #if not execution.can_open_position(symbol) or opening_position:
                #    print(
                #        f"\033[93m[LIVE MAIN]\033[0m "
                #        f"⛔ global lock active"
                #    )
                #    continue

                # =================================================
                # 6. ENTRY PLAN
                # =================================================

                plan = entry_engine.generate_entry(trade_action)

                if not plan:
                    print(
                        "\033[94m[ENTRY PLANNER]\033[0m "
                        "❌ PLAN DESCARTADO\n"
                    )
                    continue

                if STRATEGY_MODE == "compression":
                    plan.signal_context = {
                        **(plan.signal_context or {}),
                        **compression_signal_context,
                    }
                    
                try:
                    btc_correlation_context = (
                        btc_correlation_analyzer.analyze(
                            symbol=plan.symbol
                        )
                    )

                except Exception as exc:
                    print(
                        f"[BTC CORRELATION] "
                        f"symbol={plan.symbol} "
                        f"error={exc}"
                    )

                    btc_correlation_context = {
                        "btc_correlation_error": str(exc),
                    }

                btc_velocity_context = {
                    "btc_velocity_15m": (
                        btc_context.velocity_15m
                    ),
                    "btc_velocity_1h": (
                        btc_context.velocity_1h
                    ),
                    "btc_signed_move_15m_pct": (
                        btc_context.signed_move_15m_pct
                    ),
                    "btc_signed_move_1h_pct": (
                        btc_context.signed_move_1h_pct
                    ),
                    "btc_direction_15m": (
                        btc_context.direction_15m
                    ),
                    "btc_direction_1h": (
                        btc_context.direction_1h
                    ),
                    "btc_direction_alignment": (
                        btc_context.direction_alignment
                    ),
                    "btc_context_state": (
                        btc_context.state
                    ),
                    "btc_context_reason": (
                        btc_context.reason
                    ),
                }

                plan.signal_context = {
                    **(plan.signal_context or {}),
                    **btc_velocity_context,
                    **btc_correlation_context,
                }
                
                btc_trade_relationship = (
                    btc_context_service
                    .evaluate_trade_relationship(
                        context=btc_context,
                        side=plan.side,
                        correlation=(
                            btc_correlation_context.get(
                                "btc_corr_5m_1h"
                            )
                        ),
                        beta=(
                            btc_correlation_context.get(
                                "btc_beta_5m_1h"
                            )
                        ),
                    )
                )
                
                plan.signal_context = {
                    **(plan.signal_context or {}),
                    **btc_trade_relationship,
                }
                
                logger.debug(
                    f"[BTC TRADE RELATIONSHIP] "
                    f"symbol={plan.symbol} | "
                    f"side={plan.side} | "
                    f"btc_state={btc_context.state} | "
                    f"btc_direction_alignment="
                    f"{btc_context.direction_alignment} | "
                    f"corr_1h="
                    f"{btc_correlation_context.get('btc_corr_5m_1h')} | "
                    f"beta_1h="
                    f"{btc_correlation_context.get('btc_beta_5m_1h')} | "
                    f"trade_alignment="
                    f"{btc_trade_relationship.get('btc_trade_alignment')} | "
                    f"risk_state="
                    f"{btc_trade_relationship.get('btc_trade_risk_state')} | "
                    f"relationship="
                    f"{btc_trade_relationship.get('btc_relationship_label')}"
                )

                logger.debug(
                    f"[DEBUG PLAN] "
                    f"signal_price={signal.signal_price} "
                    f"plan_symbol={plan.symbol} "
                    f"entry={plan.entry}"
                )

                # =================================================
                # 7. SEND PLAN TO SELECTION LAYER
                # =================================================

                window_id = int(closed_candle_ts)

                if window_id < 10_000_000_000:
                    window_id *= 1000

                plan_selection_manager.add_plan(
                    plan=plan,
                    trade_action=trade_action,
                    window_id=window_id,
                )
                
            # =========================================================
            # RESOLVE SELECTION WINDOWS
            # =========================================================

            if runtime.legacy_entries:
                pending_window_ids = (
                    plan_selection_manager.pending_window_ids()
                )

                for window_id in sorted(pending_window_ids):

                    selected_candidates, rejected_candidates = (
                        plan_selection_manager.resolve_window(window_id)
                    )

                    for candidate in selected_candidates:

                        plan = candidate.plan
                        trade_action = candidate.trade_action
                        symbol = candidate.symbol

                        # =================================================
                        # FINAL EXECUTION LOCK
                        # =================================================

                        (
                            entry_window_fresh,
                            latest_live_boundary,
                            entry_window_age_ms,
                        ) = _is_live_entry_window_fresh(
                            window_id
                        )

                        if not entry_window_fresh:
                            candidate.reject(
                                "stale_live_entry_boundary"
                            )

                            print(
                                "[SELECTION BLOCKED] "
                                f"symbol={symbol} "
                                "reason=stale_live_entry_boundary "
                                f"window={window_id} "
                                f"latest={latest_live_boundary} "
                                f"age_ms={entry_window_age_ms}"
                            )

                            continue

                        if opening_position:
                            candidate.reject("opening_position_lock")

                            print(
                                f"[SELECTION BLOCKED] "
                                f"symbol={symbol} "
                                f"reason=opening_position_lock"
                            )

                            continue

                        if not execution.can_open_position(symbol):
                            candidate.reject("cannot_open_position")

                            print(
                                f"[SELECTION BLOCKED] "
                                f"symbol={symbol} "
                                f"reason=cannot_open_position"
                            )
                            continue

                        # =================================================
                        # EXECUTION OF SELECTED CANDIDATE
                        # =================================================

                        try:
                            opening_position = True

                            exec_started = time.perf_counter()

                            executed = execution_strategy.on_signal(
                                execution_engine=execution,
                                trade_action=trade_action,
                                plan=plan,
                            )

                            if (
                                STRATEGY_MODE == "compression"
                                and executed
                            ):
                                compression_entries_opened_in_batch += 1

                            exec_elapsed = (
                                time.perf_counter() - exec_started
                            )

                            print(
                                f"\033[91m[EXECUTION TIME]\033[0m "
                                f"symbol={symbol} "
                                f"rank={candidate.rank} "
                                f"score={candidate.score:.4f} "
                                f"elapsed={exec_elapsed:.2f}s"
                            )

                            update_status(
                                status_writer,
                                last_executed_strategy=(
                                    execution_strategy.__class__.__name__
                                ),
                            )

                            logger.debug(
                                f"[LIVE MAIN] "
                                f"execution result: {executed}"
                            )

                        except Exception as e:
                            print(
                                f"[LIVE MAIN] "
                                f"❌ execution error but loop continues: {e}"
                            )

                        finally:
                            opening_position = False
                    
            if runtime.bounded_live_buffer:
                # The live provider has already released the whole boundary;
                # all 1m context and trigger consumers above have completed it.
                released = buffer.acknowledge_closed_through(trigger_batch_boundary_ts)
                print(f"[ENGINE BUFFER ACK] boundary={trigger_batch_boundary_ts} released={released}")

            batch_elapsed = time.perf_counter() - batch_started

            if STRATEGY_MODE == "compression":

                alive_watches = compression_strategy.alive_watches_count()

                print(
                    f"[COMPRESSION SUMMARY] "
                    f"alive_watches={alive_watches} "
                    f"{compression_strategy.get_stats()}"
                )
                
                pipeline_path = Path("compression_pipeline.json")
                tmp_path = pipeline_path.with_suffix(".json.tmp")

                with open(tmp_path, "w", encoding="utf-8") as f:
                    json.dump(
                        compression_strategy.active_watches(),
                        f,
                        indent=4,
                        default=str
                    )

                tmp_path.replace(pipeline_path)
                
                print(f"[PIPELINE] Saved -> {pipeline_path.resolve()}")

            print(
                f"\033[95m[{TRIGGER_TF} BATCH SUMMARY]\033[0m "
                f"symbols={len(symbols_to_process)} "
                f"elapsed={batch_elapsed:.2f}s "
                f"max_delay={max_delay_seen:.2f}s"
            )
            
        if runtime.core and not context_events and not symbols_to_process:
            time.sleep(0.01)

        # =================================================
        # REPLAY BOUNDARY ACK
        # =================================================

        if (
            MARKET_DATA_PROVIDER == "redis"
            and MARKET_CLOCK_MODE == "replay"
        ):
            trigger_tf_ms = int(
                TIMEFRAME_CONFIGS[
                    TRIGGER_TF
                ]["ms_per_candle"]
            )

            is_trigger_boundary = (
                (
                    int(replay_boundary_ts)
                    + 1
                )
                % trigger_tf_ms
                == 0
            )

            replay_context_complete = (
                replay_context_boundary
                == set(SYMBOLS)
            )

            replay_boundary_processed = (
                replay_boundary_complete
                if is_trigger_boundary
                else replay_context_complete
            )

            if replay_boundary_processed:
                publish_replay_engine_ack(
                    replay_boundary_ts
                )

                last_replay_boundary_ts = (
                    replay_boundary_ts
                )
        
        

# =========================================================
# STOP
# =========================================================

except KeyboardInterrupt:
    if (
        confirmed_swing_sweep_replay_strategy
        is not None
    ):
        (
            confirmed_swing_sweep_replay_strategy
            .print_summary()
        )
        
    market_data.stop()

    status_writer.write({
        "engine_online": False,
        "ws_online": False,
        "symbol": SYMBOL,
        "balance": 0.0,
        "position_side": "NONE",
        "position_qty": 0.0,
        "entry_price": 0.0,
        "unpnl": 0.0,
        "last_signal": "STOPPED",
        "signal_trend": None,
        "signal_direction": None,
        "signal_momentum": None,
        "strategy_mode": STRATEGY_MODE,
        "trigger_tf": TRIGGER_TF,
    })

    print(
        "\033[94m[LIVE ENGINE]\033[0m "
        "🛑 Live Engine stopped."
    )