"""Simulation-only intersection policy and thread-safe reference twin adapter."""
from __future__ import annotations
import copy
import math
import threading
import time
from dataclasses import dataclass
from schema import MSG_STATE, MSG_HEARTBEAT, MSG_HELLO


class TwinStore:
    """Reference adapter; external Team 3 callback receives event with idempotency key.
    Callback must be bounded and idempotent; a failed callback does not commit state.
    All ages are receipt-clock + sender timestamp age at receipt.
    """
    def __init__(self, stale_after=.8, sink=None):
        if not math.isfinite(stale_after) or stale_after <= 0:
            raise ValueError('stale_after must be positive')
        self.stale_after, self.sink = stale_after, sink
        self.lock = threading.RLock()
        self.rows = {}
        self.events = []

    def apply(self, request):
        msg = request.message
        now = time.monotonic()
        initial_age = max(0., time.time()-msg.sent_ts)
        with self.lock:
            row = copy.deepcopy(self.rows.get(msg.sender_id, {}))
            if row.get('session_id') != request.session_id:
                row = {'entity_id': msg.sender_id, 'session_id': request.session_id, 'pose': None,
                       'state_seq': None, 'state_received': None, 'initial_age': None}
            row.update(last_received=now, last_seq=msg.seq)
            if msg.msg_type == MSG_STATE:
                row.update(pose=copy.deepcopy(msg.body), state_seq=msg.seq, state_received=now,
                           initial_age=initial_age, sent_ts=msg.sent_ts)
                event = {'event_version': 1, 'event_type': 'mobility.state', 'intersection_id': 'I-01',
                         'entity_id': msg.sender_id, 'session_id': request.session_id, 'seq': msg.seq,
                         'sent_ts': msg.sent_ts, 'pose': copy.deepcopy(msg.body),
                         'event_id': f'{msg.sender_id}:{request.session_id}:{msg.seq}'}
                if self.sink is not None:
                    self.sink(copy.deepcopy(event))
                self.events.append(event)
                self.events = self.events[-256:]
            self.rows[msg.sender_id] = row

    def snapshot(self):
        with self.lock:
            now = time.monotonic()
            result = {}
            for key, row in self.rows.items():
                age = None if row['state_received'] is None else row['initial_age'] + now-row['state_received']
                result[key] = {k:copy.deepcopy(v) for k,v in row.items()
                               if k not in ('last_received','state_received','initial_age')}
                result[key].update(connected=now-row['last_received'] <= self.stale_after,
                                   stale=age is None or age > self.stale_after, state_age_s=age)
            return {'api_version': 1, 'intersection_id': 'I-01', 'entities': result}

    def traffic(self):
        with self.lock:
            return {**self.snapshot(), 'events': copy.deepcopy(self.events)}


@dataclass(frozen=True)
class Decision:
    action: str
    reason: str
    speed_mps: float


def decide_b(snapshot, *, clear_x=3., max_speed=.8):
    """Only for single-pass toy geometry: A goes east, B goes north.
    A must have a fresh explicit state beyond the conflict zone. No control of hardware.
    """
    a = snapshot['entities'].get('car-1')
    if not a or not a['connected'] or a['stale'] or not a['pose']:
        return Decision('HOLD', 'missing_or_stale_car_a', 0.)
    if a['pose']['x'] < clear_x:
        return Decision('HOLD', 'car_a_not_clear', 0.)
    return Decision('PROCEED', 'car_a_clear', max_speed)
