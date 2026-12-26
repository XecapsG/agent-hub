"""Numeric observations from an already bound, live Codex watch. No history reads."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import time

from .targets import STUDIOS
from .windows import ASTRA, TARGETS, check_policy, expected, settings

DB = Path(__file__).resolve().parents[1] / "data" / "hub.sqlite3"
PREFIX = "controller/context-v1/"
LATEST = "controller/window-v1/"
RETENTION = 32 * 86400


def number(n):
    return type(n) is int and 0 <= n <= 10**15


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def observed_policy(target, info):
    """Describe the manager's actual limits without changing the launch checks."""
    if target in STUDIOS and check_policy(target, info, workspace_only=True) == "matched":
        return "workspace"
    return check_policy(target, info)


class Observer:
    """One stream per connection. Pair usage samples only within this stream."""

    def __init__(self, target, thread, path=DB, clock=time.time):
        self.key = PREFIX + target + "/" + digest(thread)
        self.latest = LATEST + target + "/" + digest(thread)
        self.target = target
        self.model = None
        self.sample = {}
        self.seen = set()
        self.sample_seq = None
        self.path = path
        self.thread = thread
        self.clock = clock
        self.window = self.previous = self.pending = None
        self.summary = {}
        self.active_turn = None
        self.current_receipt = False
        self.policy = "unknown"

    def _read(self, db):
        row = db.execute("SELECT value FROM cache WHERE name=?", (self.key,)).fetchone()
        if not row:
            return []
        events = json.loads(row[0])
        return [e for e in events if e["at"] >= self.clock() - RETENTION]

    def _sync(self, event=None, after=None, *, load=False, save=False):
        try:
            with closing(sqlite3.connect(self.path.as_uri()+"?mode=rw", uri=True, timeout=.05)) as db, db:
                if event or after or save:
                    db.execute("BEGIN IMMEDIATE")
                if load:
                    row = db.execute("SELECT at,value FROM cache WHERE name=?", (self.latest,)).fetchone()
                    if row and -30 <= self.clock()-row[0] <= RETENTION:
                        window, amount, seq = json.loads(row[1])
                        if number(window) and window and (amount is None or number(amount)):
                            self.sample = {"reportedWindow":window, "lastInput":amount,
                                           "reportedAt":row[0], "cached":True}
                            self.sample_seq = seq if number(seq) else None
                if save:
                    at = self.sample["reportedAt"]
                    db.execute("INSERT INTO cache VALUES(?,?,?) ON CONFLICT(name) DO UPDATE SET "
                               "at=excluded.at,value=excluded.value WHERE cache.at<=excluded.at",
                               (self.latest, at, json.dumps([self.window, self.sample["lastInput"], self.sample_seq])))
                    db.execute("DELETE FROM cache WHERE name GLOB ? AND at<?", (LATEST+"*", at-RETENTION))
                events = self._read(db)
                changed = False
                if event and all(e["ref"] != event["ref"] for e in events):
                    events.append(event)
                    events.sort(key=lambda e: e["at"])
                    events = events[-128:]
                    changed = True
                if after:
                    for e in events:
                        if e["ref"] == after[0] and e["after"] is None:
                            e["after"] = after[1]
                            changed = True
                if changed:
                    now = self.clock()
                    db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)",
                               (self.key, now, json.dumps(events, separators=(",", ":"))))
                    db.execute("DELETE FROM cache WHERE name GLOB ? AND at<?", (PREFIX+"*", now-RETENTION))
            # A replay must not take the next sample from a newer compaction.
            if load or event:
                self.seen = {e["ref"] for e in events}
            self.summary = {"observed": len(events)}
            if events:
                last = events[-1]
                self.summary.update({k: last[k] for k in ("at", "window", "before", "after")})
                if len(events) > 1 and last["window"] and last["window"] == events[-2]["window"]:
                    self.summary["gapSeconds"] = int(last["at"]-events[-2]["at"])
            return changed
        except (OSError, sqlite3.Error, ValueError, KeyError, IndexError, TypeError):
            # A busy or damaged cache must not break controller chat.
            self.summary = {}

    def snapshot(self):
        return {"targetWindow": TARGETS[self.target],
                "compactTarget": settings(self.target, "manager")["model_auto_compact_token_limit"],
                "expectedWindow": expected(self.target, "manager") if self.model == ASTRA else None,
                "currentReceipt":self.current_receipt, "approvalCheck":self.policy,
                "reportedWindow": None, **self.sample, **self.summary}

    def watch_turn(self, turn, info=None):
        """Old samples remain visible, never sign off a new turn using an old receipt."""
        if info is not None:
            self.policy = observed_policy(self.target, info)
        self.active_turn = turn
        self.current_receipt = False
        return self.snapshot()

    def start(self, model=None):
        self.model = model
        self._sync(load=not self.sample)
        return self.snapshot()

    def record(self, method, params):
        if params.get("threadId") != self.thread:
            return None
        if method in ("thread/settings/updated", "model/rerouted"):
            fields = params.get("threadSettings") or {}
            policy = observed_policy(self.target, fields) if method == "thread/settings/updated" else self.policy
            policy_changed = self.policy != policy
            self.policy = policy
            model = fields.get("model") if method == "thread/settings/updated" else None
            if method == "thread/settings/updated" and model == self.model:
                return self.snapshot() if policy_changed else None
            self.current_receipt = False
            self.model = model
            self.window = self.previous = self.pending = self.sample_seq = None
            self.sample = {"reportedWindow":None, "lastInput":None, "reportedAt":self.clock()}
            self._sync(save=True)
            return self.snapshot()
        if method == "thread/tokenUsage/updated":
            if self.active_turn and params.get("turnId") != self.active_turn:
                return None
            usage = params.get("tokenUsage")
            if not isinstance(usage, dict):
                return None
            window = usage.get("modelContextWindow")
            if not number(window) or not window:
                window = None
            changed = self.window != window
            self.window = window
            last, total = usage.get("last"), usage.get("total")
            amount = last.get("inputTokens") if isinstance(last, dict) else None
            seq = total.get("totalTokens") if isinstance(total, dict) else None
            amount = amount if number(amount) else None
            now = self.clock()
            seq = seq if number(seq) else None
            # Replaying an old notification on a new connection is not a new observation.
            notify = (not self.sample or self.sample.get("reportedWindow") != window
                      or self.sample.get("lastInput") != amount or self.sample_seq != seq)
            if notify:
                self.current_receipt = bool(self.active_turn and window)
                self.sample = {"reportedWindow":window, "lastInput":amount, "reportedAt":now}
                self.sample_seq = seq
                self._sync(save=True)
            if not number(amount) or not number(seq) or not window:
                self.previous = self.pending = None
                return self.snapshot() if notify else None
            if self.pending and self.previous and not changed:
                if seq > self.previous[0]:
                    self._sync(after=(self.pending, amount))
                    self.pending = None
                    notify = True
                elif seq < self.previous[0]:
                    self.pending = None
            else:
                self.pending = None
            self.previous = (seq, amount)
            return self.snapshot() if notify else None
        if method != "item/completed":
            return None
        if self.active_turn and params.get("turnId") != self.active_turn:
            return None
        item = params.get("item")
        if not isinstance(item, dict) or item.get("type") != "contextCompaction":
            return None
        key, ms = item.get("id"), params.get("completedAtMs")
        if not isinstance(key, str) or not key or not number(ms):
            return None
        at = ms / 1000
        if not -30 <= self.clock()-at <= 600:
            return None
        ref = digest(key)
        if self.pending == ref or ref in self.seen:
            return None
        before = self.previous[1] if self.previous and not self.pending else None
        # Only the watch that inserted the event can pair its next sample.
        inserted = self._sync(event={"ref": ref, "at": at, "window": self.window, "before": before, "after": None})
        self.pending = ref if inserted else None
        return self.snapshot()
