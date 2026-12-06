"""CORE trigger adapter. No order-planning or entry API is used here."""


def process_core_boundary_symbol(*, symbol, close_price, boundary, execution,
                                 signals, snapshot_builder=None, snapshot_manager=None):
    if (snapshot_builder is None) != (snapshot_manager is None):
        raise ValueError('Snapshot builder and manager must be supplied together')
    if snapshot_builder is not None:
        snapshot = snapshot_builder.build(symbol, as_of_ts=boundary)
        if snapshot:
            snapshot_manager.save(snapshot)
    if not execution.get_position(symbol):
        return False
    signal = signals.generate_signal(symbol, as_of_ts=boundary)
    if not signal:
        return False
    execution.update_position_context(
        symbol=symbol, trend=signal.trend.value,
        direction=signal.direction.value, momentum=signal.momentum.value,
        micro_momentum=signal.momentum.value if signal.momentum else None,
        current_price=close_price,
        ema20_1m=getattr(signal, 'ema20_1m', None),
        ema34_1m=getattr(signal, 'ema34_1m', None),
        ema50_1m=getattr(signal, 'ema50_1m', None),
    )
    return True
