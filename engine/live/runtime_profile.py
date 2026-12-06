"""Explicit runtime feature policy. No provider, exchange or file side effects."""
from dataclasses import asdict, dataclass

CORE_TIMEFRAMES = ('1m', '5m', '15m', '30m', '1h', '4h')
LEGACY_MODES = ('default', 'direction', 'aggressive', 'compression')


@dataclass(frozen=True)
class RuntimeProfile:
    mode: str
    legacy_entries: bool
    compression_snapshots: bool
    volume_exhaustion: bool
    bounded_live_buffer: bool

    @property
    def core(self):
        return self.mode == 'core'

    def as_dict(self):
        return asdict(self)


def add_runtime_arguments(parser):
    parser.add_argument('--strategy', choices=(*LEGACY_MODES, 'core'), default='default')
    parser.add_argument('--bounded-live-buffer', action='store_true',
                        help='Opt-in lifecycle fix; Redis real clock with 1m trigger only.')
    parser.add_argument('--core-compression-snapshots', action='store_true',
                        help='Continue publishing legacy compression snapshots, without entries.')
    parser.add_argument('--core-disable-volume', action='store_true',
                        help='Explicitly pause Volume Exhaustion collection and tracking.')
    parser.add_argument('--plan', action='store_true', help='Print effective runtime configuration and exit before connecting.')


def resolve_profile(args, provider, clock, trigger_tf):
    core = args.strategy == 'core'
    if not core and (args.core_compression_snapshots or args.core_disable_volume):
        raise ValueError('Core-only options require --strategy core')
    bounded = core or args.bounded_live_buffer
    if bounded and (provider != 'redis' or clock != 'real' or trigger_tf != '1m'):
        raise ValueError('Bounded buffer and core require Redis real clock and 1m trigger')
    return RuntimeProfile(args.strategy, not core,
                          not core or args.core_compression_snapshots,
                          not (core and args.core_disable_volume), bounded)


def core_config():
    # Independent data/clock policy. Existing direction-context calculations for
    # restored positions require these TFs; no entry rules are invoked in CORE.
    return {'timeframes': list(CORE_TIMEFRAMES), 'trigger_tf': '1m',
            'entry_rules': 'standard'}
