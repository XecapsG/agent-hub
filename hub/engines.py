"""The owner's choice of Claude model and reasoning effort for each controller and agent.

A seat applies a new choice at its next idle moment, with its conversation kept. Fable is left out:
depending on the plan it can bill usage credits without asking, and new spending is the owner's decision.
https://code.claude.com/docs/en/model-config
"""
import time

from . import shifts
from .store import Problem, require
from .targets import TARGETS, agent, bridged

MODELS = {"claude-opus-5-6": "Opus 5.6", "claude-sonnet-5-6": "Sonnet 5.6", "claude-haiku-5-5": "Haiku 5.5"}
EFFORTS = ("low", "medium", "high", "xhigh", "max")
ASTRA = "gpt-6.3-astra"
CODEX_LEVELS = ("low", "medium", "high", "xhigh")


def codex_levels(model):
    # Verified with the installed Codex model catalog. Other models retain their existing range.
    return CODEX_LEVELS + ("max", "ultra", "persistent") if model == ASTRA else CODEX_LEVELS


DEFAULT = ("claude-opus-5-6", "xhigh")
AGENT = ("claude-opus-5-6", "high")


def default(space):
    return AGENT if agent(space) else DEFAULT


def chosen(store, space):
    require(space in TARGETS and not bridged(space), "Controller missing or managed elsewhere. No settings changed. Check the workspace.")
    with store.db() as db:
        row = db.execute("SELECT model,effort FROM seat_engines WHERE space=?", (space,)).fetchone()
    # A model that has since left the list falls back instead of stopping the seat.
    return (row["model"], row["effort"]) if row and row["model"] in MODELS and row["effort"] in EFFORTS else default(space)


def codex_effort(db, space):
    row = db.execute("SELECT effort,model FROM seat_engines WHERE space=?", ("codex/"+space,)).fetchone()
    if not row or row[0] not in codex_levels(row[1]):
        return "medium"
    if row[0] not in CODEX_LEVELS and shifts.current(db, space)["model"] != row[1]:
        return "medium"
    return row[0]


def codex_state(db, space, duty):
    effort = codex_effort(db, space)
    return {"model": duty["model"] or "codex", "effort": effort, "waiting": duty["effort"] != effort}


def save(store, actor, space, model, effort, seen=None):
    if bridged(space):
        from . import bridge_engine
        return bridge_engine.choose(store,actor,space,model,effort,seen)
    require(space in TARGETS and not bridged(space), "Controller missing or managed elsewhere. No settings changed. Check the workspace.")
    if model not in MODELS:
        with store.db(True) as db:
            duty = shifts.current(db, space)
            if duty["holder"] == "codex" and shifts.adjustable(space, duty):
                require(duty["state"] == "on" and duty["thread"] and model == duty["model"] and effort in codex_levels(model))
                if seen != model+"/"+codex_effort(db, space):
                    raise Problem(409, "A newer version exists. Edits unconfirmed. Copy your changes before checking the new version.")
                db.execute("INSERT OR REPLACE INTO seat_engines VALUES(?,?,?,?,?)",
                           ("codex/"+space, model, effort, time.time(), actor))
                return codex_state(db, space, duty)
    if model not in MODELS or effort not in EFFORTS:
        raise Problem(400, "Model or effort invalid. Nothing saved. Choose again from the project list.")
    with store.db(True) as db:
        if seen is not None and (shifts.current(db, space)["holder"] != "claude" or seen != "/".join(chosen(store, space))):
            raise Problem(409, "A newer version exists. Edits unconfirmed. Copy your changes before checking the new version.")
        db.execute("INSERT OR REPLACE INTO seat_engines VALUES(?,?,?,?,?)", (space, model, effort, time.time(), actor))
    return state(store, space)


def command(store, actor, space, choice, *, details=True):
    """Read the controller on duty. Explicit Claude choices still configure Claude."""
    require(space in TARGETS and not bridged(space))
    if not choice or choice[0] not in MODELS:
        now = None
        with store.db() as db:
            duty = shifts.current(db, space)
            if duty["holder"] == "codex":
                if not shifts.adjustable(space, duty):
                    # A fixed shift uses the running model, regardless of either provider's saved choice.
                    require(not choice)
                    effort = duty["effort"] or ""
                    return {"model": duty["model"] or "codex", "effort": effort, "applied": effort,
                            "waiting": False, "adjustable": False, **({"levels": (effort,) if effort else ()} if details else {})}
                now = codex_state(db, space, duty)
                if not choice:
                    if not details:
                        return {**now, "applied": duty["effort"]}
                    from controller import renewal
                    return {**now, "levels": codex_levels(now["model"]), "applied": duty["effort"],
                            "idle": bool(renewal.quiet(db, space, codex=True))}
        if now is not None:
            return save(store, actor, space, *choice, seen=now["model"]+"/"+now["effort"])
    return save(store, actor, space, *choice) if choice else state(store, space)


def offer(store, space):
    """The controller on duty with its model and effort, and what the owner can choose for it: the same as in its chat."""
    now = command(store, "", space, (), details=False)
    fixed = now.get("adjustable") is False
    levels = ([now["effort"]] if now["effort"] else []) if fixed else codex_levels(now["model"])
    models = {k: {"label": v, "levels": EFFORTS} for k, v in MODELS.items()} if now["model"] in MODELS else {now["model"]: {"label": now["model"], "levels": levels}}
    return {**{k: now[k] for k in ("model", "effort", "waiting")}, "fixed": fixed, "models": models}


def started(store, space, engine):
    """The seat process reports what its session actually runs with."""
    store.cache_put("engine/live/"+space, time.time(), list(engine))


def applied(store, space):
    require(space in TARGETS and not bridged(space), "Controller missing or managed elsewhere. No settings changed. Check the workspace.")
    _, live = store.cache("engine/live/"+space)
    # A seat started before this setting existed runs the default.
    return tuple(live or default(space))


def state(store, space):
    model, effort = chosen(store, space)
    return {"model": model, "effort": effort, "waiting": applied(store, space) != (model, effort)}
