"""The owner's choice of Claude model and reasoning effort for each controller and agent.

A seat applies a new choice at its next idle moment, with its conversation kept. Fable is left out:
depending on the plan it can bill usage credits without asking, and new spending is the owner's decision.
https://code.claude.com/docs/en/model-config
"""
import time

from .store import Problem, require
from .targets import TARGETS, agent, bridged

MODELS = {"claude-opus-5-6": "Opus 5.6", "claude-sonnet-5-6": "Sonnet 5.6", "claude-haiku-5-5": "Haiku 5.5"}
EFFORTS = ("low", "medium", "high", "xhigh", "max")
DEFAULT = ("claude-opus-5-6", "xhigh")
AGENT = ("claude-opus-5-6", "high")


def default(space):
    return AGENT if agent(space) else DEFAULT


def chosen(store, space):
    require(space in TARGETS and not bridged(space), "There is no such controller, or it is not started from here")
    with store.db() as db:
        row = db.execute("SELECT model,effort FROM seat_engines WHERE space=?", (space,)).fetchone()
    # A model that has since left the list falls back instead of stopping the seat.
    return (row["model"], row["effort"]) if row and row["model"] in MODELS and row["effort"] in EFFORTS else default(space)


def save(store, actor, space, model, effort, seen=None):
    require(space in TARGETS and not bridged(space), "There is no such controller, or it is not started from here")
    if model not in MODELS or effort not in EFFORTS:
        raise Problem(400, f"Models: {', '.join(MODELS)}. Reasoning efforts: {', '.join(EFFORTS)}.")
    with store.db(True) as db:
        if seen is not None and seen != "/".join(chosen(store, space)):
            raise Problem(409, "It was changed somewhere else")
        db.execute("INSERT OR REPLACE INTO seat_engines VALUES(?,?,?,?,?)", (space, model, effort, time.time(), actor))
    return state(store, space)


def started(store, space, engine):
    """The seat process reports what its session actually runs with."""
    store.cache_put("engine/live/"+space, time.time(), list(engine))


def applied(store, space):
    require(space in TARGETS and not bridged(space), "There is no such controller, or it is not started from here")
    _, live = store.cache("engine/live/"+space)
    # A seat started before this setting existed runs the default.
    return tuple(live or default(space))


def state(store, space):
    model, effort = chosen(store, space)
    return {"model": model, "effort": effort, "waiting": applied(store, space) != (model, effort)}
