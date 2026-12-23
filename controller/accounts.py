"""Fixed provider catalog. Never collect credentials or raw account details."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import time

from .transport import connect

PROVIDERS = (
    ("codex","OpenAI","Codex","codex","ChatGPT subscription or API","codex login --device-auth",
     "https://learn.chatgpt.com/docs/auth",
     "Start the device sign-in in a terminal on the server and confirm it on the official page. All controllers share this background service, so "
     "another sign-in can affect them."),
    ("claude","Anthropic","Claude Code","claude","Claude subscription or API","claude auth login",
     "https://code.claude.com/docs/en/authentication",
     "Start the official sign-in in a terminal on the server and open the browser when asked. Being signed in does not depend on whether the Claude "
     "controller of the server is on duty."),
    ("neon","Google","Antigravity · Gemini Neon","agy","Google account","agy login --no-browser",
     "https://antigravity.google/docs/install/?tab=cli",
     "Get the sign-in link in a terminal on the server. Finish the sign-in only on the official page and in that terminal. Neon is a choice of "
     "model, and the account decides which levels are available."),
    ("grok","xAI","Grok Build","grok-xai","Grok account","~/.grok-xai/bin/grok-xai login --device-auth",
     "https://docs.grok.com/build/cli/reference",
     "After the device sign-in, type /usage in grok-xai to check the quota. This page does not read account details."),
    ("deepseek","DeepSeek","OpenCode adapter","opencode","API, pay as you go","opencode auth login --provider deepseek",
     "https://api-docs.deepseek.com/",
     "Can be connected through OpenCode. Manage API keys on the DeepSeek platform and set them up only in the official client on this server or in a "
     "terminal you trust. Projects with their own access are not checked here."),
)


# agy 1.6.1 signs in to a file on a machine without a keyring, but looks for the keyring session unless told so.
FILE_SIGN_IN = {"AGY_CLI_FORCE_FILE_TOKEN_STORAGE": "1"}


def installed(binary):
    for base in (Path.home()/".local/bin",Path("/usr/local/bin"),Path("/usr/bin"),Path.home()/".grok-xai/bin"):
        path=base/binary
        if path.is_file() and os.access(path,os.X_OK):
            return path
    return None


def probe(key, binary):
    try:
        if key=="codex":
            with connect() as client:
                account=client.call("account/read",{"refreshToken":False}).get("account")
            if account is None:
                return "Signed out"
            return {"chatgpt":"Signed in · ChatGPT","apiKey":"Set up · API"}.get(account.get("type"),"Connected")
        flags={"claude":["auth","status"],"neon":["login","--status"]}.get(key)
        if flags is None:
            return "Check in the client"
        # Use only documented status exit codes. Never capture output.
        result=subprocess.run([str(binary),*flags],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL,timeout=5,env={**os.environ,**FILE_SIGN_IN})
        if result.returncode==0:
            return "Signed in"
        if result.returncode==1:
            return "Signed out"
    except (OSError,subprocess.SubprocessError,ValueError,AttributeError):
        pass
    return "Not confirmed"


def catalog(verify=False):
    def item(row):
        key,company,name,cli,billing,command,guide,help_text=row
        binary=installed(cli)
        state="Not checked" if binary else "Client not found"
        if binary and verify:
            state=probe(key,binary)
        return {"id":key,"company":company,"name":name,"billing":billing,"cli":cli,
                "installed":bool(binary),"state":state,"command":command,"guide":guide,"help":help_text}
    with ThreadPoolExecutor(max_workers=3) as pool:
        return {"providers":list(pool.map(item,PROVIDERS)), "at":time.time(), "checked":verify}
