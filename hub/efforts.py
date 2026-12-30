"""The reasoning effort that the owner chose for one single task.

It goes before the effort of a helper's place and before the choice of the controller. The page of a task sets it, `bin/hub todo list` and
`todo read` name it, a helper that is registered for the task gets it (an optional module), and the controller hears of a change together
with the next message, never in a turn of its own.
"""
import re
import time

from .engines import ASTRA, EFFORTS, codex_levels
from .store import Problem, require
from .targets import workspace

# In the words of each provider. The effort of the others is part of the name of a model, or cannot be chosen.
LEVELS = {"claude": EFFORTS, "codex": codex_levels(ASTRA)}
NAMES = {"claude": "Claude", "codex": "Codex", "gemini": "Gemini", "grok": "Grok", "deepseek": "DeepSeek"}
ALL = codex_levels(ASTRA)


def offer(owner="", ais=()):
    """What can be chosen for a task: the levels of whoever does it. While nobody knows who that is all of them, with the one that has it."""
    from .crew import MAKERS
    ai = next(iter(ais), None) or MAKERS.get((owner or "").split(":")[0].lower())
    if ai:
        return [{"id": level, "only": ""} for level in LEVELS.get(ai, ())]
    return [{"id": level, "only": "" if all(level in one for one in LEVELS.values()) else ", ".join(NAMES[k] for k, one in LEVELS.items() if level in one)} for level in ALL]


def chosen(db, space):
    """The task and its effort, for every task of this workspace that has one."""
    return {row[0]: row[1] for row in db.execute("SELECT task,effort FROM task_plans WHERE space=? AND effort!=''", (space,))}


def save(store, cfg, actor, space, uid, effort):
    """The owner's choice. An empty one leaves it to the controller again."""
    from . import asked, todos
    workspace(space)
    require(isinstance(uid, str) and isinstance(effort, str) and effort in ("", *ALL))
    uid, _ = asked.known(store, cfg, space, uid)
    with store.db(True) as db:
        if (number := todos.own(space, uid)) and db.execute("SELECT state FROM todos WHERE id=?", (number,)).fetchone()[0] in todos.CLOSED:
            raise Problem(409, "This task has ended already. Please refresh.")
        db.execute("INSERT OR IGNORE INTO task_plans(space,task,at,actor) VALUES(?,?,?,?)", (space, uid, time.time(), actor))
        db.execute("UPDATE task_plans SET effort=? WHERE space=? AND task=?", (effort, space, uid))
        known = db.execute("SELECT effort_known FROM task_plans WHERE space=? AND task=?", (space, uid)).fetchone()[0]
    return {"id": uid, "effort": effort, "told": effort == known}


def news(store, space, message):
    """The words that go to the controller with this message, or nothing. A second try of the same message has them again."""
    from . import todos
    open_ = "FROM task_plans WHERE space=? AND (effort!=effort_known OR effort_in=?)"
    with store.db() as db:
        if not db.execute(f"SELECT 1 {open_} LIMIT 1", (space, message)).fetchone():
            return ""
    with store.db(True) as db:
        rows = db.execute(f"SELECT task,effort {open_} ORDER BY length(task),task", (space, message)).fetchall()
        db.execute("UPDATE task_plans SET effort_known=effort,effort_in=? WHERE space=? AND effort!=effort_known", (message, space))
        titles = {r["id"]: r["title"] for r in db.execute("SELECT id,title FROM todos WHERE space=?", (space,))}
    def line(row):
        title = titles.get(todos.own(space, row["task"]))
        return row["task"]+(f" “{title}”" if title else "")+": "+(row["effort"] or "your choice again")
    return ("\n\n(System note: in Tasks the owner chose the effort for these tasks. "+"; ".join(map(line, rows))+
            ". Whoever does the task works with it. If the provider has no such level, take no other one silently: tell the owner.)")


def wanted(db, space, job):
    """The task that a job names at the beginning of its own name, as in T12 or T12-maps, and the effort that the owner chose for it."""
    found = [(task, effort) for task, effort in chosen(db, space).items() if re.match(re.escape(task)+r"(?![A-Za-z0-9])", job, re.I)]
    return max(found, key=lambda row: len(row[0]), default=(None, None))
