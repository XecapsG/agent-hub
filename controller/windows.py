"""Per-session Codex settings. A capacity receipt never grants work or duty."""
import argparse
import json
from pathlib import Path
import time

from hub.targets import ROWS, told
from .targets import STUDIOS
from .transport import connect

ASTRA = "gpt-6.3-astra"
TARGETS = {ident: ROWS[ident].get("window", 400000) for ident in ("host", *STUDIOS)}
ROLES = ("manager", "worker", "reviewer")
# From the catalog of the model. Never infer this from usage.
USABLE_PERCENT = 95


def settings(project, role, size=None):
    if project not in TARGETS or role not in ROLES:
        raise ValueError("unknown project or role")
    size = size or (TARGETS[project] if role == "manager" else 272000)
    return {"model_context_window": size, "model_auto_compact_token_limit": size * 85 // 100}


def expected(project, role, size=None):
    return settings(project, role, size)["model_context_window"] * USABLE_PERCENT // 100


def resume_params(thread, project, role):
    # Use only after the caller verifies ownership. Never change the selected model.
    return {"threadId": thread, "excludeTurns": True, "config": settings(project, role)}


def verify_turn(client, thread, turn, project, role, timeout=90, size=None):
    """Require a new receipt and completion from the same turn, never a resume replay."""
    deadline = time.monotonic() + timeout
    reported = None
    while time.monotonic() < deadline:
        event = client.next_event(2)
        if not event:
            continue
        p = event.get("params") or {}
        if p.get("threadId") != thread:
            continue
        if event.get("method") == "thread/tokenUsage/updated" and p.get("turnId") == turn:
            window = (p.get("tokenUsage") or {}).get("modelContextWindow")
            if type(window) is not int or window <= 0:
                return {"status": "unverified"}
            if window != expected(project, role, size):
                return {"status": "mismatch", "reported": window}
            reported = window
        if event.get("method") == "turn/completed" and p["turn"]["id"] == turn:
            if p["turn"]["status"] == "completed" and reported:
                return {"status": "window-matches", "reported": reported}
            break
    return {"status": "unverified"}


def start_options(project, *, workspace_only=False):
    """Keep new assistants on the same local policy as their own manager.

    Never apply this through the website, a reconnect or a settings update.
    OS privileges, project authority and approvals remain separate.
    """
    if project not in TARGETS:
        return {}
    return {"sandbox": "danger-full-access" if project in STUDIOS and not workspace_only else "workspace-write",
            "approvalsReviewer": "auto_review",
            "approvalPolicy": "on-request"}


def check_policy(project, info, *, workspace_only=False):
    """Report drift, never apply an override to a running session."""
    policy = info.get("approvalPolicy")
    reviewer = info.get("approvalsReviewer")
    sandbox = info.get("sandbox") or info.get("sandboxPolicy") or {}
    if not policy or not reviewer or not isinstance(sandbox, dict) or not sandbox.get("type"):
        return "unknown"
    mode = start_options(project, workspace_only=workspace_only).get("sandbox")
    expected_mode = {"workspace-write": "workspaceWrite", "danger-full-access": "dangerFullAccess"}.get(mode)
    if policy != "on-request" or reviewer != "auto_review" or sandbox["type"] != expected_mode:
        return "mismatch"
    return "matched"


def standby(client, project, role, *, workspace_only=False, size=None):
    """Explicit local startup. No assignment, existing session change or pointer switch."""
    root = Path(__file__).resolve().parents[1] if project == "host" else STUDIOS[project][0]
    if Path.cwd() != root:
        raise ValueError("run from the selected project root")
    if workspace_only and (project not in STUDIOS or role not in ("worker", "reviewer")):
        raise ValueError("workspace restriction is for workers and reviewers of a project")
    client.capture = True
    info = client.call("thread/start", {"cwd": str(root), "model": ASTRA,
                        "config": settings(project, role, size), **start_options(project, workspace_only=workspace_only)})
    meta = info["thread"]
    key = meta["id"]
    if (not key or info.get("model") != ASTRA or meta.get("cwd") != str(root)
            or meta.get("parentThreadId") or meta.get("ephemeral") or meta.get("archived")
            or meta.get("status", {}).get("type") != "idle"):
        raise ValueError("unverified standby")
    if check_policy(project, info, workspace_only=workspace_only) != "matched":
        return {"threadId": key, "status": "unverified",
                "notice": "The permissions of the new chat were not confirmed. Keep it and do not start another one."}
    text = ("Stay within the approved task and project. No sudo or administrator access. "
            "Explain privileged steps for the owner to perform personally. "
            "Use available search for public references. Batch compatible offline checks with "
            f"{told(Path(__file__).resolve().parents[1]/'tools/offline_review.py')} from the authorized project root. "
            "Never retry a pending or denied action, bypass a decision or grant approval for anyone. "
            "Preserve holds, original files, budgets and independent sign-offs. For assigned routine "
            "private workbench updates the owner grants standing authorization: self-test, check UI in "
            "a browser, fix failures and recheck until passing, then deploy via the project's authorized "
            "roles and verify the private entry. No separate owner acceptance or release request. "
            "Stop for owner decisions only for public releases, destructive actions including production "
            "database changes, new spending or administrator steps. "
            "Window verification only. Stay in standby. No tools, writes, messages, "
            "dispatch, takeover or production work. Reply only with READY and stop.")
    turn = client.call("turn/start", {"threadId": key, "input": [{"type": "text", "text": text}]})
    result = {"threadId": key, **verify_turn(client, key, turn["turn"]["id"], project, role, size=size)}
    result.update(sandbox=info["sandbox"]["type"], approvalsReviewer=info["approvalsReviewer"],
                  approvalPolicy=info["approvalPolicy"])
    return result


def saved(project, role):
    """The size the owner set for new Codex sessions, or None for the default above."""
    from hub import contexts
    from hub.store import Store
    return contexts.chosen(Store(Path(__file__).resolve().parents[1]/"data/hub.sqlite3"), project, role, "codex")


def main():
    parser = argparse.ArgumentParser(description="The window of one Astra session. By default it only prints the plan and starts nothing.")
    parser.add_argument("project", choices=TARGETS)
    parser.add_argument("role", choices=ROLES)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--flags", action="store_true", help="Print the values for codex -c, one in each line")
    mode.add_argument("--standby", action="store_true", help="Open one standby chat for an approved role. This uses quota.")
    parser.add_argument("--workspace-only", action="store_true",
                        help="Open the worker’s or reviewer’s chat with writing limited to the workspace, for a controller that has the same limit.")
    args = parser.parse_args()
    if args.workspace_only and (args.flags or args.project not in STUDIOS or args.role == "manager"):
        parser.error("--workspace-only is for workers and reviewers of a project with rules of its own")
    size = saved(args.project, args.role)
    config = settings(args.project, args.role, size)
    if args.flags:
        for key, value in config.items():
            print(f"{key}={value}")
        return 0
    result = {"model": ASTRA, "config": config, "expected": expected(args.project, args.role, size),
              "status": "plan"}
    if args.workspace_only:
        result["options"] = start_options(args.project, workspace_only=True)
    if args.standby:
        try:
            with connect(experimental=True) as client:
                result.update(standby(client, args.project, args.role, workspace_only=args.workspace_only, size=size))
        except (OSError, ValueError, KeyError, TypeError):
            result.update(status="unverified", notice="The check did not finish. Look at the existing sessions first and do not start another one.")
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] in ("plan", "window-matches") else 2


if __name__ == "__main__":
    raise SystemExit(main())
