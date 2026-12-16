"""Print a plan's counts to add, change and destroy, such as "2 1 0", or "none".

terraform show -json <plan file> | python scripts/plan_counts.py

The input holds sensitive values, so nothing else of it may be printed, not even in an error.
"""

import json
import sys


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


if __name__ == "__main__":
    print(counts(sys.stdin.buffer.read()))
