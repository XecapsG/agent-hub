"""Invented records in the form the Hub stores them. For the story of the demo and for tools/ultra_fixtures.py, which each
bring their own words and numbers. Every function takes the store of a temporary folder and moments that may lie in the past.
"""
import json
import math
import time

from controller import workspaces
from controller.seat import Log
from hub import asks, briefs, collaboration, reports, usage


def moved(store, table, number, **times):
    """What was just written happened earlier."""
    with store.db(True) as db:
        db.execute(f"UPDATE {table} SET {','.join(name+'=?' for name in times)} WHERE id=?", (*times.values(), number))
    return number


def message(store, seat, role, text, at, final=True, author=None):
    number = Log(store, seat).add(role, text, final=final)
    return moved(store, "seat_messages", number, at=at, **({"author": author} if author else {}),
                 **({"handed": at, "delivered": at} if role == "owner" else {}))


def report(store, cfg, actor, space, title, summary, at, pictures=(), tasks=(), link="", links=(), **times):
    return moved(store, "reports", reports.add(store, cfg, actor, space, title, summary, pictures, tasks, link, links)["id"], at=at, **times)


def ask(store, cfg, actor, seat, question, at, options=(), recommend=None, why="", tasks=(), pictures=(), meanwhile="", until=None, **more):
    number = asks.add(store, cfg, actor, seat, question, options, recommend, why, tasks, pictures, "", meanwhile, **more)["id"]
    return moved(store, "asks", number, at=at, until=until)


def brief(store, actor, space, at, **given):
    return moved(store, "briefs", briefs.write(store, actor, space, given)["id"], at=at, checked=at)


def project(store, home, row, tasks=(), events=()):
    """An added project with the board that `bin/hub project open` writes, and work on it."""
    with store.db(True) as db:
        db.execute(f"INSERT INTO projects({','.join(row)}) VALUES({','.join('?'*len(row))})", tuple(row.values()))
    board = json.loads(workspaces.starter(row, row["at"]))
    board["tasks"] += tasks
    board["events"] += events
    path = home/row["folder"]/collaboration.BOARD
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(board))


# ---- who uses the computer, in the form of hub/resources.py

def programs(rows):
    return [dict(zip(("name", "cores", "memory", "video", "share"), row)) for row in rows]


def use(cores, memory, video, share, rows=(), count=9):
    return {"cpu": cores*100, "rss": int(memory*2**30), "gpu": video, "share": share, "count": count, "top": [], "programs": programs(rows)}


def job(folder, at, now, waits=False, name="node"):
    return {"folder": folder, "at": at, "name": "" if waits else name, "active": now, "waits": waits, "cores": 1, "memory": 0, "video": 0}


def odd(state, what, folder, name, since, cores=0, memory=0, video=0, space=None):
    """Something that may be stuck."""
    return {"state": state, "what": what, "folder": folder, "space": space, "name": name, "since": since, "cores": cores,
            "memory": int(memory*2**30), "video": video}


def wave(minute, low, high):
    return low+(high-low)*(1+[0, .7, 1, .4, -.3, -.9, -1, -.5][minute//4 % 8])/2


# ---- usage

def rhythm(rng, now, days):
    """Hours of the last days with how busy each was, 0 to 1: little at night, most in the afternoon."""

    for ago in range(days*24):
        at = int(now//3600-ago)*3600
        hour, today = (time.localtime(at)[i] for i in (3, 6))
        busy = max(0.0, math.sin((hour-7)/16*math.pi)) if 7 <= hour <= 23 else .04
        yield at, busy*(.55 if today > 4 else 1)*rng.uniform(.6, 1.3)


def answers(db, provider, project, at, model, fresh, cached, output, calls):
    """What one model did for one project in one hour. `cached` is context read again."""
    usage.save_slots(db, provider, {(project, int(at)//usage.INTERVAL*usage.INTERVAL, model): [fresh, cached, fresh//3, output, calls]})
