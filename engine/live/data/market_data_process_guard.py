"""Bounded process shutdown for the standalone market data producer.

Only used by the CLI entry point. The OS, not an abandoned asyncio manager,
gets the final say in process termination. PM2 owns process restart.
"""
import os
import sys
import threading
import time
import traceback

SHUTDOWN_DEADLINE_SECONDS = 45.0


def _hard_exit(code, reason):
    # Avoid Python logging locks on the watchdog path.
    try:
        os.write(2, ("[MARKET DATA PROCESS GUARD] " + reason + "\n").encode())
    finally:
        os._exit(code)


def run_guarded_process(service, shutdown_deadline=SHUTDOWN_DEADLINE_SECONDS):
    """Run the CLI service, terminating a process with stuck shutdown threads.

    The ordinary service.run()/stop() path retains ownership of Redis cleanup.
    On a deadline breach we do NOT delete locks: their existing TTLs apply.
    """
    def watchdog():
        service.stop_event.wait()
        time.sleep(shutdown_deadline)
        _hard_exit(1, "shutdown deadline exceeded; exiting for PM2 restart")

    threading.Thread(target=watchdog, name="market-data-exit-guard", daemon=True).start()
    exit_code = 0
    try:
        service.run()
    except BaseException:
        exit_code = 1
        traceback.print_exc()
    finally:
        service.stop_event.set()

    # A failed bootstrap or recovery must never leave an interpreter alive
    # solely because a TWM or executor thread did not stop.
    remaining = [t.name for t in threading.enumerate()
                 if t is not threading.current_thread() and t.is_alive() and not t.daemon]
    if exit_code or remaining:
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.flush()
            except Exception:
                pass
        _hard_exit(1, "service ended; remaining non-daemon threads=" + repr(remaining))
    # Successful clean shutdown uses normal interpreter exit. The daemon guard
    # remains armed in case an executor's interpreter-exit hook hangs.
