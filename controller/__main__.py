"""Process one private pipe request. Never log the request or raw events."""
import json
import signal
import sys

from .session import exchange
from .context_stats import Observer
from .continuity import approved, reconnect

if __name__ == "__main__":
    # Unwind the live watch when its browser stream disconnects.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    for event in exchange(json.loads(sys.stdin.buffer.readline()), observer_factory=Observer,
                          recover=reconnect, read_pin=approved):
        sys.stdout.buffer.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")).encode("utf-8","replace")+b"\n")
        sys.stdout.buffer.flush()
