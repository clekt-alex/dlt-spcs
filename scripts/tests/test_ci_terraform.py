"""Runs ci-terraform.sh with stub commands and real signals. Linux only, like the runner."""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="needs Linux signals and GNU timeout")

SCRIPT = Path(__file__).parents[1] / "ci-terraform.sh"

# Stops a moment after the first signal, as Terraform does to write its state.
TERRAFORM = f"""#!{sys.executable}
import os, signal, sys, time
log = open(os.environ["LOG"], "a", buffering=1)
stop = []
def handle(number, frame):
    log.write(signal.Signals(number).name + "\\n")
    stop.append(number)
signal.signal(signal.SIGINT, handle)
signal.signal(signal.SIGTERM, handle)
log.write("args " + " ".join(sys.argv[1:]) + "\\n")
end = time.monotonic() + float(os.environ.get("RUN_SECONDS", "0"))
while time.monotonic() < end and not stop:
    time.sleep(0.02)
if stop:
    time.sleep(1)
    log.write("state written\\n")
sys.exit(int(os.environ.get("EXIT_CODE", "0")))
"""

# The script sleeps only in its refresh loop, so the parent is that loop.
SLEEP = """#!/usr/bin/env bash
echo "$PPID" > "$REFRESHER"
exec /bin/sleep "$@"
"""


@pytest.fixture
def start(tmp_path):
    stubs = {
        "terraform": TERRAFORM,
        "sleep": SLEEP,
        "curl": "#!/bin/sh\necho '{}'\n",
        "jq": "#!/bin/sh\ncat > /dev/null\necho token\n",
    }
    (tmp_path / "bin").mkdir()
    for name, text in stubs.items():
        path = tmp_path / "bin" / name
        path.write_text(text)
        path.chmod(0o755)
    processes = []

    def run(*args, **env):
        process = subprocess.Popen(
            ["bash", "-c", 'exec bash "$0" "$@"', str(SCRIPT), *args],  # as deploy.yml starts it
            env={
                **os.environ,
                "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
                "RUNNER_TEMP": str(tmp_path),
                "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "t",
                "ACTIONS_ID_TOKEN_REQUEST_URL": "https://example.invalid/?a=b",
                "LOG": str(tmp_path / "log"),
                "REFRESHER": str(tmp_path / "refresher"),
                **env,
            },
        )
        processes.append(process)
        return process

    yield run
    for process in processes:
        if process.poll() is None:
            process.kill()


def wait_for(condition):
    end = time.monotonic() + 20
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.02)


def lines(tmp_path):
    path = tmp_path / "log"
    return path.read_text().splitlines() if path.exists() else []


def assert_cleaned_up(tmp_path):
    refresher = int((tmp_path / "refresher").read_text())
    wait_for(lambda: not Path(f"/proc/{refresher}").exists())
    assert not (tmp_path / "snowflake-token").exists()


@pytest.mark.parametrize("code", [0, 1, 2])
def test_exit_code_and_arguments_are_kept(start, tmp_path, code):
    process = start("plan", "-detailed-exitcode", "a b", EXIT_CODE=str(code), RUN_SECONDS="0.5")
    assert process.wait(20) == code
    assert lines(tmp_path) == ["args plan -detailed-exitcode a b"]
    assert_cleaned_up(tmp_path)


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM])
def test_signal_reaches_terraform_once_and_the_script_waits(start, tmp_path, number):
    process = start("apply", RUN_SECONDS="60", EXIT_CODE="3")
    wait_for(lambda: lines(tmp_path) and (tmp_path / "refresher").exists())
    process.send_signal(number)
    assert process.wait(20) == 3
    # Once only: Terraform treats a second signal as "exit immediately".
    assert lines(tmp_path)[1:] == [number.name, "state written"]
    assert_cleaned_up(tmp_path)


def test_interrupt_then_terminate(start, tmp_path):
    """GitHub sends both, a few seconds apart, when a run is cancelled."""
    process = start("apply", RUN_SECONDS="60", EXIT_CODE="3")
    wait_for(lambda: lines(tmp_path) and (tmp_path / "refresher").exists())
    process.send_signal(signal.SIGINT)
    wait_for(lambda: "SIGINT" in lines(tmp_path))
    process.send_signal(signal.SIGTERM)
    assert process.wait(20) == 3
    assert lines(tmp_path)[1:] == ["SIGINT", "SIGTERM", "state written"]


def test_time_limit_interrupts_terraform(start, tmp_path):
    process = start("apply", RUN_SECONDS="60", TERRAFORM_TIMEOUT="1s")
    assert process.wait(20) == 124
    assert lines(tmp_path)[1:] == ["SIGINT", "state written"]
    assert_cleaned_up(tmp_path)
