"""Real subprocess tests of CLI process exit, without Binance or Redis."""
import ast
import pathlib
import subprocess
import sys
import textwrap
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'engine/live/data/market_data_service.py'


class ProcessGuardTests(unittest.TestCase):
    def scenario(self, body):
        code = '''
import threading, time
from engine.live.data.market_data_process_guard import run_guarded_process
class Service:
    def __init__(self):
        self.stop_event = threading.Event()
    def run(self):
'''+textwrap.indent(textwrap.dedent(body).strip(), '        ')+'''
run_guarded_process(Service(), shutdown_deadline=0.25)
'''
        return subprocess.run([sys.executable, '-u', '-c', code], cwd=ROOT,
                              text=True, capture_output=True, timeout=5)

    def test_clean_exit(self):
        r = self.scenario('self.stop_event.set()')
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_failed_startup_with_orphan(self):
        r = self.scenario('''
threading.Thread(target=lambda: time.sleep(60), name='fake-TWM').start()
raise RuntimeError('bootstrap failed')
''')
        self.assertEqual(r.returncode, 1)
        self.assertIn('bootstrap failed', r.stderr)
        self.assertIn('fake-TWM', r.stderr)

    def test_normal_return_with_orphan(self):
        r = self.scenario('''
threading.Thread(target=lambda: time.sleep(60), name='fake-TWM').start()
self.stop_event.set()
print('cleanup finished')
''')
        self.assertEqual(r.returncode, 1)
        self.assertIn('cleanup finished', r.stdout)
        self.assertIn('fake-TWM', r.stderr)

    def test_hung_cleanup(self):
        r = self.scenario('''
self.stop_event.set()
time.sleep(60)
''')
        self.assertEqual(r.returncode, 1)
        self.assertIn('shutdown deadline exceeded', r.stderr)

    def test_failed_startup_without_orphan(self):
        r = self.scenario("raise RuntimeError('bootstrap failed')")
        self.assertEqual(r.returncode, 1)
        self.assertIn('bootstrap failed', r.stderr)

    def test_guard_does_not_kill_running_service(self):
        r = self.scenario('''
time.sleep(0.5)
print('still running')
self.stop_event.set()
''')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('still running', r.stdout)

    def test_cli_uses_guard(self):
        tree = ast.parse(SOURCE.read_text(encoding='utf-8'))
        main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'main')
        self.assertTrue(any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                            and n.func.id == 'run_guarded_process' for n in ast.walk(main)))


    def load_service_methods(self, **namespace):
        tree = ast.parse(SOURCE.read_text(encoding='utf-8'))
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'MarketDataService')
        methods = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in
                   {'_start_websocket', '_on_ws_message', '_on_micro_flow_ws_message'}]
        module = ast.fix_missing_locations(ast.Module(body=methods, type_ignores=[]))
        exec(compile(module, str(SOURCE), 'exec'), namespace)
        return namespace

    def test_failed_initial_connect_does_not_start_reconnect_thread(self):
        client = Mock(is_connected=False)
        thread = Mock()
        ns = self.load_service_methods(WSClient=Mock(return_value=client),
                                       threading=SimpleNamespace(Thread=thread))
        service = SimpleNamespace(_on_ws_message=Mock(), timeframes=['1m'],
                                  symbols=['BTCUSDT'], chunk_size=40, stale_after=60,
                                  running=True, ws_thread=None)
        ns['_start_websocket'](service)
        client.start.assert_called_once()
        thread.assert_not_called()

    def test_connected_initial_start_launches_supervisor(self):
        client = Mock(is_connected=True)
        thread = Mock()
        ns = self.load_service_methods(WSClient=Mock(return_value=client),
                                       threading=SimpleNamespace(Thread=thread))
        service = SimpleNamespace(_on_ws_message=Mock(), timeframes=['1m'],
                                  symbols=['BTCUSDT'], chunk_size=40, stale_after=60,
                                  running=True, ws_thread=None)
        ns['_start_websocket'](service)
        thread.return_value.start.assert_called_once()

    def test_stopped_callbacks_do_not_publish(self):
        ns = self.load_service_methods()
        service = SimpleNamespace(running=False, _buffer_closed_ws_message_if_needed=Mock(),
                                  _process_ws_message=Mock(), micro_flow_aggregator=Mock())
        self.assertIsNone(ns['_on_ws_message'](service, {}))
        self.assertIsNone(ns['_on_micro_flow_ws_message'](service, {}))
        service._buffer_closed_ws_message_if_needed.assert_not_called()
        service._process_ws_message.assert_not_called()


if __name__ == '__main__':
    unittest.main()
