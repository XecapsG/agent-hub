"""How each provider of hub/providers.py stands on this computer. Never collect credentials or raw account details."""
from concurrent.futures import ThreadPoolExecutor
import os
import subprocess
import time

from hub import machine, usage

from hub.providers import CONTROLLER, PROVIDERS, BY_ID, find, typed
from hub.targets import shown
from . import deepseek, seat, setup
from .transport import connect

# agy 1.6.1 signs in to a file on a machine without a keyring, but looks for the keyring session unless told so.
FILE_SIGN_IN = {"AGY_CLI_FORCE_FILE_TOKEN_STORAGE": "1"}
# How an account stands, for the page and for setup: not installed, signed out, ready, ready but nothing left, or nobody can tell.
MISSING, OUT, READY, EMPTY, UNKNOWN = "missing", "out", "ready", "empty", "unknown"


def installed(key):
    return find(BY_ID[key])


def probe(key, binary, path=None):
    try:
        if key=="codex" and path is None:
            try:
                with connect() as client:
                    reply=client.call("account/read",{"refreshToken":False})
                if not isinstance(reply,dict) or "account" not in reply:
                    return "Not confirmed", UNKNOWN
                account=reply["account"]
                if account is None:
                    return "Signed out", OUT
                if account.get("type") == "chatgpt":
                    return "Signed in · ChatGPT", READY
                if account.get("type") == "apiKey":
                    return "Set up · API", READY
                return "Not confirmed", UNKNOWN
            except (FileNotFoundError,ConnectionRefusedError):
                # No app-server runs here, so the program itself is asked.
                binary=binary or installed(key)
                if binary is None:
                    raise
        if key=="deepseek":
            if deepseek.kept():
                return {deepseek.FINE:("Set up · API", READY),deepseek.REFUSED:("Key not accepted", "rejected")}.get(deepseek.look(),("Not confirmed", UNKNOWN))
            if usage.PAID["balance"] and (money:=usage.balance()):
                return ("Not confirmed", UNKNOWN) if money["old"] else ("Set up · API", READY)
            return "Signed out", OUT
        flags=BY_ID[key].status
        if not flags:
            return ("Check in the client", "manual") if binary else ("Not confirmed", UNKNOWN)
        if not binary:
            return "Not confirmed", UNKNOWN
        # Use only documented status exit codes. Never capture output.
        env={**os.environ,**FILE_SIGN_IN,**({"PATH":path} if path is not None else {})}
        result=subprocess.run([str(binary),*flags],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL,timeout=5,env=env,**machine.QUIET)
        if result.returncode==0:
            return "Signed in", READY
        if result.returncode==1:
            return "Signed out", OUT
    except (OSError,subprocess.SubprocessError,ValueError,AttributeError):
        pass
    return "Not confirmed", UNKNOWN


def phase(reading):
    _, login = reading
    if login == "rejected":
        return OUT
    return login if login in (READY, OUT, MISSING) else UNKNOWN


def command(row, binary):
    """The official sign-in, to be typed on the server."""
    if row.id=="deepseek":
        return row.login
    if machine.WINDOWS and row.id=="neon":
        return "$env:AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1; "+typed(row,binary)+" "+row.login
    prefix=" ".join(f"{k}={v}" for k,v in FILE_SIGN_IN.items())+" " if row.id=="neon" else ""
    return prefix+typed(row,binary)+" "+row.login


def card(row, binary, reading, stands, there=True, until=None):
    """What the page gets about one provider."""
    return {"id":row.id,"company":row.company,"name":row.name,"billing":row.billing,"installed":there,"state":reading[0],"login":reading[1],"phase":stands,
            "until":until,"role":row.role,"does":row.does,"command":command(row,binary),"install":row.install,"guide":row.guide,"portal":row.portal,"help":row.help}


def start():
    """The command for each chat, for somebody who sets the Hub up. Nothing here runs it."""
    services=setup.managed()
    return list(dict.fromkeys(seat.start_command(t.id,services) for t in shown() if t.kind=="controller"))


def catalog(verify=False, store=None):
    empty=usage.spent(store) if store else {}

    def item(row):
        binary=installed(row.id)
        there=bool(binary) or row.id=="deepseek"
        reading=("Not checked", "unchecked") if there else ("Client not found", MISSING)
        if there and verify:
            reading=probe(row.id,binary)
        stands=phase(reading)
        # A quota that is used up belongs to an account, so somebody has signed in.
        if stands in (READY,UNKNOWN) and there and row.maker in empty:
            stands=EMPTY
        return card(row,binary,reading,stands,there,empty.get(row.maker))
    with ThreadPoolExecutor(max_workers=len(PROVIDERS)) as pool:
        pending=[pool.submit(item,row) for row in PROVIDERS]
        commands=pool.submit(start)
        rows=[job.result() for job in pending]
        starts=commands.result()
    # Without one of these no chat can answer. When nobody can tell, the page does not claim that something is missing.
    lead=[r for r in rows if r["role"]==CONTROLLER]
    return {"providers":rows,"at":time.time(),"checked":verify,"start":starts,"alone":verify and all(r["phase"] in (MISSING,OUT) for r in lead)}
