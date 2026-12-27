"""One ordered, acknowledged stream per selected contact."""

from collections import deque
from dataclasses import dataclass


@dataclass
class Flight:
    wire: bytes
    started: float
    sent: float


class Contact:
    def __init__(self, value, seq=0, interrupted=False):
        self.value = value
        self.seq = seq
        self.ack_seq = 0
        self.flight = None
        self.queue = deque()
        if interrupted:
            self.gap()
        else:
            self.snapshot()

    @property
    def interrupted(self):
        return any(item["m"] != "snapshot" for item in self.queue)

    def snapshot(self):
        self.queue.append({"m": "snapshot", **self.value})

    def gap(self):
        self.queue.clear()
        self.queue.append({"m": "gap"})
        self.flight = None

    def update(self, value):
        if value == self.value:
            return
        prior, self.value = self.value, value
        if self.queue and self.queue[0]["m"] == "gap":
            return
        if len(self.queue) == 4:
            self.gap()
        elif value["a"] and prior["a"]:
            self.queue.append({"m": "edge", "x": value["x"]})
        else:
            self.snapshot()

    def ack(self, seq, ack_seq):
        if self.flight and seq == self.seq and ack_seq > self.ack_seq:
            self.ack_seq = ack_seq
            self.flight = None
            if self.queue.popleft()["m"] == "gap":
                self.snapshot()

    def next_wire(self, now, encode):
        """Return a due frame, or raise when the gap itself cannot recover."""
        if self.flight and now - self.flight.started >= 5:
            if self.queue[0]["m"] == "gap":
                raise TimeoutError
            self.gap()
        if not self.queue:
            return None
        if not self.flight:
            wire = encode(self.seq + 1, self.queue[0])
            self.seq += 1
            self.flight = Flight(wire, now, now)
            return wire
        if now - self.flight.sent >= 1:
            self.flight.sent = now
            return self.flight.wire
        return None
