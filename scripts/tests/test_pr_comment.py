"""Runs the part of pr-comment.yml that turns results into table rows. Linux only, like the runner."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="needs the runner's bash")

WORKFLOW = Path(__file__).parents[2] / ".github" / "workflows" / "pr-comment.yml"


def rows(results, counts="", changes=""):
    code = re.search(r'^ +new=""\n.*?^ +done <<< "\$RESULTS"\n', WORKFLOW.read_text(), re.M | re.S)[0]
    env = {
        **os.environ,
        **{"WORKFLOW": "w", "RESULTS": results, "COUNTS": counts, "CHANGES": changes, "HEAD_SHA": "sha"},
        **{"GITHUB_SERVER_URL": "https://example.invalid", "GITHUB_REPOSITORY": "o/r", "GITHUB_RUN_ID": "1"},
    }
    script = code + 'printf "%s" "$new"'
    return subprocess.run(["bash", "-eo", "pipefail", "-c", script], env=env, capture_output=True, text=True, check=True).stdout


def row(text):
    return f"| w | Plan | {text} | [run](https://example.invalid/o/r/actions/runs/1) <!-- sha --> |\n"


@pytest.mark.parametrize(
    "outcome, text",
    [
        ("success", "passed"),
        ("failure", "failed"),
        ("cancelled", "stopped before it finished"),
        ("no changes", "no changes"),
        ("not started", "not run: rejected, expired or not allowed to start"),
        ("anything else", "no result"),
    ],
)
def test_outcomes(outcome, text):
    assert rows(f"Plan: {outcome}\n") == row(text)


def test_counts():
    assert rows("Plan: counts\n", "2 1 0") == row("2 to add, 1 to change, 0 to destroy")


@pytest.mark.parametrize("counts", ["", "1 2", "1 2 3 4", "1 2 x", "-1 2 3", "1 2 3\n| w | x |", "\n1 2 3", "$(id) 1 2", "1 2 3 "])
def test_counts_that_are_not_three_integers_are_not_shown(counts):
    assert rows("Plan: counts\n", counts) == row("no result")


def test_changes_are_listed_under_the_counts():
    changes = 'create:snowflake_task.pipeline["a"] update:snowflake_task.t delete:x.y replace:x.z update:?'
    assert rows("Plan: counts\n", "2 1 2", changes) == row(
        "2 to add, 1 to change, 2 to destroy"
        '<br>+ <code>snowflake_task.pipeline["a"]</code><br>~ <code>snowflake_task.t</code>'
        "<br>- <code>x.y</code><br>-/+ <code>x.z</code><br>~ <code>?</code>"
    )


def test_a_long_list_is_cut_short():
    changes = " ".join(f"update:x.t{i}" for i in range(32))
    text = rows("Plan: counts\n", "0 32 0", changes)
    assert text.count("<code>") == 30 and "<br>and 2 more |" in text


@pytest.mark.parametrize(
    "changes",
    ["update:x|y", "update:<b>x</b>", "edit:x.y", "update:x.y\n| w | z |", "update:x y", "update:$(id)", "update:`x`", "update:x\\y"],
)
def test_a_list_with_any_unexpected_entry_is_left_out(changes):
    assert rows("Plan: counts\n", "0 1 0", changes) == row("0 to add, 1 to change, 0 to destroy")


def test_no_list_for_none():
    assert rows("Plan: counts\n", "0 0 0", "none") == row("0 to add, 0 to change, 0 to destroy")
