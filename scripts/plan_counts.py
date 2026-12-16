"""Print a plan's counts and the resources it changes, one line each.

terraform show -json <plan file> | python scripts/plan_counts.py

The first line holds the counts to add, change and destroy, such as "2 1 0", or "none".
The second lists each changed resource as <action>:<address>, separated by spaces,
such as update:snowflake_task.pipeline["github_api"], or "none".

The input holds sensitive values, so nothing else of it may be printed, not even in an
error. Addresses hold only names from the repository, and one with any other character
is shown as "?".
"""

import json
import re
import sys

# Resource types, names and for_each keys such as pipeline names: no spaces or newlines.
ADDRESS = re.compile(r'[A-Za-z0-9_.\[\]"-]{1,200}')


def counts(data):
    try:
        plan = json.loads(data)
        if plan["errored"]:
            raise ValueError
        # The same test as terraform plan -detailed-exitcode.
        if not plan["applyable"]:
            return "none"
        actions = [change["change"]["actions"] for change in plan.get("resource_changes", []) if change["mode"] == "managed"]
    except (ValueError, KeyError, TypeError):
        raise SystemExit("Terraform's JSON output is not a finished plan.") from None
    # As in Terraform's own summary, a replacement is one to add and one to destroy.
    replaced = actions.count(["delete", "create"]) + actions.count(["create", "delete"])
    add, change, destroy = (actions.count([name]) for name in ("create", "update", "delete"))
    return f"{add + replaced} {change} {destroy + replaced}"


def changes(data):
    try:
        plan = json.loads(data)
        resources = [(change["address"], change["change"]["actions"]) for change in plan.get("resource_changes", []) if change["mode"] == "managed"]
    except (ValueError, KeyError, TypeError):
        raise SystemExit("Terraform's JSON output is not a finished plan.") from None
    listed = []
    for address, actions in resources:
        # The actions Terraform's own summary counts; forget and no-op are left out.
        action = {"create": "create", "update": "update", "delete": "delete"}.get(actions[0]) if len(actions) == 1 else None
        if sorted(actions) == ["create", "delete"]:
            action = "replace"
        if action:
            shown = address if isinstance(address, str) and ADDRESS.fullmatch(address) else "?"
            listed.append(f"{action}:{shown}")
    return " ".join(listed) or "none"


if __name__ == "__main__":
    data = sys.stdin.buffer.read()
    print(counts(data))
    print(changes(data))
