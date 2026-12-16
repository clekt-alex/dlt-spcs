"""Runs the part of pr-comment.yml that turns results into table rows. Linux only, like the runner."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="needs the runner's bash")

WORKFLOW = Path(__file__).parents[2] / ".github" / "workflows" / "pr-comment.yml"


def rows(results, counts=""):
    code = re.search(r'^ +new=""\n.*?^ +done <<< "\$RESULTS"\n', WORKFLOW.read_text(), re.M | re.S)[0]
    env = {
        **os.environ,
        **{"WORKFLOW": "w", "RESULTS": results, "COUNTS": counts, "HEAD_SHA": "sha"},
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
