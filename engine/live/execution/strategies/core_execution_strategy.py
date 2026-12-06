"""Position management compatibility with the existing Compression execution policy.
No new entry may be initiated through the strategy interface in CORE V1.
"""
from engine.live.execution.strategies.compression_execution_strategy import CompressionExecutionStrategy


class CoreExecutionStrategy(CompressionExecutionStrategy):
    def on_signal(self, execution_engine, trade_action, plan):
        return False
