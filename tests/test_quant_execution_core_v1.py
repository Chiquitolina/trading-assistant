import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from engine.live.data.data_buffer import DataBuffer
from engine.live.runtime_profile import add_runtime_arguments, resolve_profile, core_config
from engine.live.core_position_context import process_core_boundary_symbol
from engine.live.execution.strategies.core_execution_strategy import CoreExecutionStrategy
from engine.live.execution.strategies.compression_execution_strategy import CompressionExecutionStrategy

TF_MS = {'1m': 60000, '5m': 300000, '15m': 900000}


def emit(buf, symbol, tf, close_time):
    return buf.on_ws_message({'e': 'kline', 's': symbol, 'k': {
        'i': tf, 't': close_time - TF_MS[tf] + 1, 'T': close_time,
        'x': True, 'o': '1', 'h': '2', 'l': '0.5', 'c': '1.5', 'v': '3', 'q': '4',
    }})


def profile(*args, provider='redis', clock='real', trigger='1m'):
    p = argparse.ArgumentParser()
    add_runtime_arguments(p)
    return resolve_profile(p.parse_args(args), provider, clock, trigger)


class BufferLifecycleTests(unittest.TestCase):
    def test_legacy_preserves_all_events_and_index(self):
        b = DataBuffer(TF_MS, ['BTCUSDT'], maxlen=2)
        for i in range(1, 6):
            emit(b, 'BTCUSDT', '1m', i * 60000 - 1)
        emit(b, 'BTCUSDT', '5m', 299999)
        self.assertEqual(len(b.get_candles('BTCUSDT', '1m')), 2)
        self.assertEqual(b.close_memory_stats()['indexed_closes'], 6)
        self.assertEqual(b.close_memory_stats()['queued_events'], 6)
        self.assertIsNotNone(b.closed_candle_at('BTCUSDT', '1m', 59999))
        with self.assertRaises(RuntimeError):
            b.acknowledge_closed_through(299999)

    def test_only_subscribed_events_but_all_candles(self):
        b = DataBuffer(TF_MS, ['BTCUSDT'], event_timeframes={'1m'})
        for tf, ms in TF_MS.items():
            emit(b, 'BTCUSDT', tf, ms - 1)
            self.assertEqual(len(b.get_candles('BTCUSDT', tf)), 1)
        self.assertEqual(b.close_memory_stats()['queued_events'], 1)
        self.assertEqual(b.close_memory_stats()['indexed_closes'], 1)
        self.assertIsNone(b.closed_candle_at('BTCUSDT', '5m', 299999))

    def test_ack_refuses_pending_and_preserves_future(self):
        b = DataBuffer(TF_MS, ['BTCUSDT'], event_timeframes={'1m'})
        for ts in (59999, 119999):
            emit(b, 'BTCUSDT', '1m', ts)
        with self.assertRaises(RuntimeError):
            b.acknowledge_closed_through(59999)
        self.assertEqual(b.close_memory_stats()['indexed_closes'], 2)
        # Consume both into caller-owned pending batch; only acknowledge first.
        while b.consume_any_closed_tf('1m'):
            pass
        self.assertEqual(b.acknowledge_closed_through(59999), 1)
        self.assertIsNotNone(b.closed_candle_at('BTCUSDT', '1m', 119999))
        self.assertEqual(b.acknowledge_closed_through(59999), 0)
        self.assertEqual(b.acknowledge_closed_through(119999), 1)
        self.assertEqual(len(b.get_candles('BTCUSDT', '1m')), 2)

    def test_seed_replays_existing_history_without_requeue_after_ack(self):
        b = DataBuffer(TF_MS, ['BTCUSDT'], event_timeframes={'1m'})
        candle = {'timestamp': 0, 'open': 1, 'high': 2, 'low': 0.5, 'close': 1, 'volume': 3}
        self.assertTrue(b.register_existing_closed_boundary('BTCUSDT','1m',59999,candle))
        self.assertEqual(b.consume_any_closed_tf('1m'), ('BTCUSDT',59999))
        self.assertEqual(b.acknowledge_closed_through(59999), 1)
        self.assertTrue(b.register_existing_closed_boundary('BTCUSDT','1m',59999,candle))
        self.assertIsNone(b.consume_any_closed_tf('1m'))
        self.assertEqual(b.close_memory_stats()['indexed_closes'], 0)

    def test_history_bounded_after_1000_boundaries(self):
        symbols = [f'S{i}' for i in range(24)]
        b = DataBuffer(TF_MS, symbols, maxlen=20, event_timeframes={'1m'})
        expected = 0
        for i in range(1,1001):
            ts = i*60000-1
            for symbol in symbols:
                for tf, ms in TF_MS.items():
                    if (ts+1)%ms == 0:
                        emit(b,symbol,tf,ts)
            actual = set()
            while (event := b.consume_any_closed_tf('1m')):
                actual.add(event)
                self.assertIsNotNone(b.closed_candle_at(event[0], '1m', event[1]))
            self.assertEqual(actual,{(symbol,ts) for symbol in symbols})
            expected += b.acknowledge_closed_through(ts)
            self.assertEqual(b.close_memory_stats()['indexed_closes'], 0)
        self.assertEqual(expected, 24000)
        self.assertEqual(len(b.get_candles('S0','1m')),20)
        self.assertEqual(len(b.get_candles('S0','5m')),20)
        self.assertEqual(len(b.get_candles('S0','15m')),20)

    def test_replay_default_index_is_unchanged(self):
        b = DataBuffer(['1m'], ['BTCUSDT'])
        candle = {'timestamp': 100, 'open': 1, 'high': 2, 'low': .5, 'close': 1}
        b.on_replay_candle(candle, '1m', 'BTCUSDT')
        self.assertEqual(b.consume_any_closed_tf('1m'), ('BTCUSDT',100))
        self.assertEqual(b.closed_candle_at('BTCUSDT','1m',100)['close'],1)

    def test_as_of_history_unchanged_after_ack(self):
        legacy = DataBuffer(TF_MS, ['BTCUSDT'])
        bounded = DataBuffer(TF_MS, ['BTCUSDT'], event_timeframes={'1m'})
        for i in range(1,16):
            ts=i*60000-1
            for tf,ms in TF_MS.items():
                if (ts+1)%ms==0:
                    emit(legacy,'BTCUSDT',tf,ts);emit(bounded,'BTCUSDT',tf,ts)
            bounded.consume_any_closed_tf('1m')
            bounded.acknowledge_closed_through(ts)
        for tf in TF_MS:
            for ts in [59999,299999,899999]:
                self.assertEqual(legacy.get_candles('BTCUSDT',tf,ts), bounded.get_candles('BTCUSDT',tf,ts))


class RuntimeTests(unittest.TestCase):
    def test_legacy_profiles_unchanged_by_default(self):
        for mode in ('default','direction','aggressive','compression'):
            p=profile('--strategy',mode, provider='local', trigger='15m')
            self.assertTrue(p.legacy_entries and p.compression_snapshots and p.volume_exhaustion)
            self.assertFalse(p.bounded_live_buffer)

    def test_core_defaults_and_independent_options(self):
        p=profile('--strategy','core')
        self.assertFalse(p.legacy_entries or p.compression_snapshots)
        self.assertTrue(p.volume_exhaustion and p.bounded_live_buffer)
        p=profile('--strategy','core','--core-compression-snapshots','--core-disable-volume')
        self.assertTrue(p.compression_snapshots)
        self.assertFalse(p.volume_exhaustion)
        self.assertEqual(core_config()['trigger_tf'],'1m')

    def test_bounded_legacy_requires_real_redis_1m(self):
        for provider,clock,trigger in [('local','real','1m'),('redis','replay','1m'),('redis','real','5m')]:
            with self.assertRaises(ValueError):
                profile('--strategy','compression','--bounded-live-buffer',provider=provider,clock=clock,trigger=trigger)
        with self.assertRaises(ValueError): profile('--strategy','compression','--core-disable-volume')
        self.assertTrue(profile('--strategy','compression','--bounded-live-buffer').legacy_entries)

    def test_core_entry_strategy_always_rejects(self):
        ex=Mock()
        self.assertFalse(CoreExecutionStrategy().on_signal(ex,Mock(),Mock()))
        ex.assert_not_called()
        ex.open_position.assert_not_called()
        self.assertIs(CoreExecutionStrategy.on_price_update,CompressionExecutionStrategy.on_price_update)
        self.assertIs(CoreExecutionStrategy.update_position_context,CompressionExecutionStrategy.update_position_context)

    def test_flat_symbol_never_calls_legacy_signal(self):
        ex=Mock(); ex.get_position.return_value=None
        signals=Mock()
        result=process_core_boundary_symbol(symbol='BTCUSDT',close_price=1,boundary=59999,execution=ex,signals=signals)
        self.assertFalse(result)
        signals.generate_signal.assert_not_called()
        ex.open_position.assert_not_called()
        ex.update_position_context.assert_not_called()

    def test_open_position_context_and_optional_snapshot(self):
        ex=Mock(); signals=Mock(); builder=Mock(); manager=Mock()
        sig=SimpleNamespace(trend=SimpleNamespace(value='UP'),direction=SimpleNamespace(value='LONG'),momentum=SimpleNamespace(value='UP'),ema20_1m=1)
        signals.generate_signal.return_value=sig
        self.assertTrue(process_core_boundary_symbol(symbol='BTCUSDT',close_price=2,boundary=59999,execution=ex,signals=signals,snapshot_builder=builder,snapshot_manager=manager))
        builder.build.assert_called_once_with('BTCUSDT',as_of_ts=59999)
        manager.save.assert_called_once_with(builder.build.return_value)
        signals.generate_signal.assert_called_once_with('BTCUSDT',as_of_ts=59999)
        self.assertEqual(ex.update_position_context.call_args.kwargs['current_price'],2)
        ex.open_position.assert_not_called()
        with self.assertRaises(ValueError):
            process_core_boundary_symbol(symbol='BTCUSDT',close_price=2,boundary=59999,execution=ex,signals=signals,snapshot_builder=builder)

    def test_plan_entrypoint_no_runtime_deps(self):
        root=Path(__file__).resolve().parents[1]
        env={**os.environ,'MARKET_DATA_PROVIDER':'redis','MARKET_CLOCK_MODE':'real','MAIN_TF':'1m','VE_REPLAY_ENABLED':'0','SWEEP_REPLAY_ENABLED':'0'}
        proc=subprocess.run([sys.executable,'-m','engine.live.main','--strategy','core','--plan'],cwd=root,env=env,capture_output=True,text=True,check=True)
        data=json.loads(proc.stdout)
        self.assertEqual(data['mode'],'core');self.assertFalse(data['legacy_entries'])
        self.assertEqual(data['consumer'],'lookback-10-base-superpuesta-main-tf-1m')
        self.assertEqual(data['symbols'],290)
        proc=subprocess.run([sys.executable,'-m','engine.live.main','--strategy','core','--plan'],cwd=root,env={**env,'MARKET_CLOCK_MODE':'replay'},capture_output=True,text=True)
        self.assertNotEqual(proc.returncode,0)


if __name__ == '__main__':
    unittest.main()
