from collections import defaultdict, deque
from datetime import datetime
import threading


class DataBuffer:
    def __init__(self, timeframes, symbols=None, maxlen=400, *, event_timeframes=None):
        self.timeframes = set(timeframes)
        self.symbols = set(symbols or [])
        # Default preserves existing local/replay/legacy semantics. In the
        # acknowledged 1m live pipeline only 1m emits events and indexed closes.
        self.event_timeframes = (None if event_timeframes is None else set(event_timeframes))
        if self.event_timeframes is not None and not self.event_timeframes <= self.timeframes:
            raise ValueError("event_timeframes must be a subset of timeframes")
        self._acknowledged_through = None

        self.closed_events = set()
        self.closed_events_lock = threading.Lock()

        self._last_price = {}
        self._last_timestamp = {}

        self.buffers = defaultdict(
            lambda: {
                tf: deque(maxlen=maxlen)
                for tf in self.timeframes
            }
        )

        self.last_close_time = defaultdict(
            lambda: {
                tf: None
                for tf in self.timeframes
            }
        )

        self.last_ws_close_time = defaultdict(
            lambda: {
                tf: None
                for tf in self.timeframes
            }
        )
        
        self.closed_candles_by_boundary = defaultdict(
            lambda: {
                tf: {}
                for tf in self.timeframes
            }
        )

    def _normalize_symbol(self, symbol):
        if not symbol:
            return None
        return symbol.upper()

    def _extract_symbol(self, msg):
        return self._normalize_symbol(
            msg.get("s") or msg.get("ps")
        )

    # ==========================================
    # WS MESSAGE
    # ==========================================
    def on_ws_message(self, msg):
        if isinstance(msg, dict) and "data" in msg:
            msg = msg["data"]

        if not isinstance(msg, dict):
            return

        if msg.get("e") not in ("continuous_kline", "kline"):
            return

        symbol = self._extract_symbol(msg)

        if not symbol:
            return

        if self.symbols and symbol not in self.symbols:
            return

        k = msg["k"]
        tf = k["i"]

        if tf not in self.timeframes:
            return

        self._last_price[symbol] = float(k["c"])
        self._last_timestamp[symbol] = int(k["t"])

        if not k["x"]:
            return

        open_time = int(k["t"])
        close_time = int(k["T"])

        if close_time == self.last_ws_close_time[symbol][tf]:
            return

        candle = {
            "symbol": symbol,
            "timestamp": open_time,
            "open": float(k["o"]),
            "high": float(k["h"]),
            "low": float(k["l"]),
            "close": float(k["c"]),
            "volume": float(k["v"]),
            "quoteVolume": float(k.get("q", 0)),
            "closed_at": datetime.utcfromtimestamp(close_time / 1000),
        }
        

        if (
            self.buffers[symbol][tf]
            and self.buffers[symbol][tf][-1]["timestamp"] == open_time
        ):
            self.buffers[symbol][tf][-1] = candle
        else:
            self.buffers[symbol][tf].append(candle)

        self.last_close_time[symbol][tf] = open_time
        self.last_ws_close_time[symbol][tf] = close_time
        self._register_close(symbol, tf, close_time, candle)

        #print(
        #    f"\033[94m[DATA LAYER]\033[0m "
        #    f"🕯️ STORED [{symbol}][{tf}] {candle['close']}"
        #)
        
        
    def register_existing_closed_boundary(
        self,
        symbol: str,
        tf: str,
        close_time: int,
        candle: dict,
    ):
        symbol = self._normalize_symbol(
            symbol
        )

        if not symbol:
            return False

        if (
            self.symbols
            and symbol not in self.symbols
        ):
            return False

        if tf not in self.timeframes:
            return False

        if not isinstance(candle, dict):
            return False

        try:
            open_time = int(
                candle["timestamp"]
            )
            close_time = int(
                close_time
            )

        except (
            KeyError,
            TypeError,
            ValueError,
        ):
            return False

        boundary_candle = dict(
            candle
        )

        boundary_candle["symbol"] = symbol
        boundary_candle["timestamp"] = (
            open_time
        )
        boundary_candle["closed_at"] = (
            datetime.utcfromtimestamp(
                close_time / 1000
            )
        )

        # IMPORTANTE:
        # esta candle YA está en buffers[] porque
        # vino de load_historical().
        #
        # No hacemos append.
        # No tocamos last_close_time.
        # No tocamos last_ws_close_time.
        # No retrocedemos _last_price/_last_timestamp.
        self._register_close(symbol, tf, close_time, boundary_candle)

        return True

    def _register_close(self, symbol, tf, close_time, candle):
        if self.event_timeframes is not None and tf not in self.event_timeframes:
            return
        with self.closed_events_lock:
            if self._acknowledged_through is not None and close_time <= self._acknowledged_through:
                # Acknowledged boundary must not be queued again.
                return
            self.closed_candles_by_boundary[symbol][tf][close_time] = candle
            self.closed_events.add((symbol, tf, close_time))

    def acknowledge_closed_through(self, close_time):
        """Release only after all subscribed events through a boundary were processed.

        Never prune a pending event or a newer candle. Rolling candle deques are
        unchanged. Caller must guarantee complete, ordered provider release.
        """
        if self.event_timeframes is None:
            raise RuntimeError("acknowledgement requires explicit event subscription")
        close_time = int(close_time)
        with self.closed_events_lock:
            if self._acknowledged_through is not None and close_time <= self._acknowledged_through:
                return 0
            if any(ts <= close_time for _, _, ts in self.closed_events):
                raise RuntimeError("cannot acknowledge unconsumed close events")
            removed = 0
            for by_tf in self.closed_candles_by_boundary.values():
                for indexed in by_tf.values():
                    stale = [ts for ts in indexed if ts <= close_time]
                    for ts in stale:
                        del indexed[ts]
                    removed += len(stale)
            self._acknowledged_through = close_time
            return removed

    def close_memory_stats(self):
        with self.closed_events_lock:
            return {
                "queued_events": len(self.closed_events),
                "indexed_closes": sum(len(indexed) for by_tf in self.closed_candles_by_boundary.values() for indexed in by_tf.values()),
                "acknowledged_through": self._acknowledged_through,
            }

    # ==========================================
    # EVENT CONSUMER
    # ==========================================
    def consume_closed_tf(self, symbol: str, tf: str) -> bool:
        symbol = self._normalize_symbol(symbol)

        with self.closed_events_lock:
            for event in tuple(self.closed_events):
                event_symbol, event_tf, _ = event

                if (
                    event_symbol == symbol
                    and event_tf == tf
                ):
                    self.closed_events.remove(event)
                    return True

        return False

    def consume_any_closed_tf(self, tf: str):
        with self.closed_events_lock:
            for event in tuple(self.closed_events):
                symbol, closed_tf, close_time = event

                if closed_tf == tf:
                    self.closed_events.remove(event)

                    return (
                        symbol,
                        close_time,
                    )

        return None


    def consume_closed_event(self):
        with self.closed_events_lock:
            if not self.closed_events:
                return None

            event = next(iter(self.closed_events))
            self.closed_events.remove(event)

            return event
        
    def closed_events_snapshot(self):
        with self.closed_events_lock:
            return tuple(self.closed_events)

    # ==========================================
    # GETTERS
    # ==========================================
    def last_price(self, symbol: str):
        symbol = self._normalize_symbol(symbol)
        return self._last_price.get(symbol)

    def last_timestamp(self, symbol: str):
        symbol = self._normalize_symbol(symbol)
        return self._last_timestamp.get(symbol)

    def last_closed_candle(self, symbol: str, tf: str):
        symbol = self._normalize_symbol(symbol)

        if not self.buffers[symbol][tf]:
            return None

        return self.buffers[symbol][tf][-1]
    
    def closed_candle_at(
        self,
        symbol: str,
        tf: str,
        close_time: int,
    ):
        symbol = self._normalize_symbol(symbol)

        with self.closed_events_lock:
            return self.closed_candles_by_boundary[symbol][tf].get(int(close_time))

    def get_candles(
        self,
        symbol: str,
        tf: str,
        as_of_ts: int | None = None,
    ):
        symbol = self._normalize_symbol(symbol)

        candles = list(
            self.buffers[symbol].get(tf, [])
        )

        # Backward compatible:
        # sin as_of_ts se comporta exactamente como antes.
        if as_of_ts is None:
            return candles

        timeframe_ms = {
            "1m": 60_000,
            "5m": 300_000,
            "15m": 900_000,
            "30m": 1_800_000,
            "1h": 3_600_000,
            "4h": 14_400_000,
            "1d": 86_400_000,
        }.get(tf)

        if timeframe_ms is None:
            raise ValueError(
                f"Unsupported timeframe for as_of lookup: {tf}"
            )

        boundary_ts = int(as_of_ts)

        return [
            candle
            for candle in candles
            if (
                int(candle["timestamp"])
                + timeframe_ms
                - 1
            ) <= boundary_ts
        ]

    # ==========================================
    # REPLAY
    # ==========================================
    def on_replay_candle(self, candle: dict, tf: str, symbol: str):
        symbol = self._normalize_symbol(symbol)

        if tf not in self.timeframes:
            return

        self._last_price[symbol] = float(candle["close"])
        self._last_timestamp[symbol] = int(candle["timestamp"])

        close_time = int(candle["timestamp"])

        if close_time == self.last_close_time[symbol][tf]:
            return

        formatted = {
            "symbol": symbol,
            "timestamp": close_time,
            "open": float(candle["open"]),
            "high": float(candle["high"]),
            "low": float(candle["low"]),
            "close": float(candle["close"]),
            "volume": float(candle.get("volume", 0)),
            "quoteVolume": float(
                candle.get("quoteVolume")
                or candle.get("quote_volume")
                or candle.get("quote_asset_volume")
                or candle.get("volume", 0) * candle.get("close", 0)
            ),
            "closed_at": datetime.utcfromtimestamp(close_time / 1000),
        }
        
   

        self.buffers[symbol][tf].append(formatted)
        self.last_close_time[symbol][tf] = close_time
        self._register_close(symbol, tf, close_time, formatted)

        print(
            f"\033[95m[REPLAY DATA]\033[0m "
            f"🕯️ STORED [{symbol}][{tf}] {formatted['close']}"
        )

    # ==========================================
    # HISTORICAL LOAD
    # ==========================================
    def load_historical(self, symbol: str, tf: str, df):
        symbol = self._normalize_symbol(symbol)

        if tf not in self.timeframes:
            return

        for _, row in df.iterrows():
            ts = row["timestamp"]

            if hasattr(ts, "timestamp"):
                close_time = int(ts.timestamp() * 1000)
            else:
                close_time = int(ts)

            if close_time == self.last_close_time[symbol][tf]:
                continue

            candle = {
                "symbol": symbol,
                "timestamp": close_time,
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "volume": float(row["volume"]),
                "quoteVolume": float(
                    row.get("quoteVolume")
                    if "quoteVolume" in row
                    else row.get("quote_volume")
                    if "quote_volume" in row
                    else row.get("quote_asset_volume")
                    if "quote_asset_volume" in row
                    else row["volume"] * row["close"]
                ),
                "closed_at": datetime.utcfromtimestamp(close_time / 1000),
            }

            self.buffers[symbol][tf].append(candle)
            self.last_close_time[symbol][tf] = close_time

        #print(
        #    f"\033[94m[DATA LAYER]\033[0m "
        #    f"📦 Loaded {len(df)} historical candles for [{symbol}][{tf}]"
        #)