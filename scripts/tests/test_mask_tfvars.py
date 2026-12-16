"""Runs mask-tfvars.sh as the workflows do. Linux only, like the runner."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="needs the runner's bash")

SCRIPT = Path(__file__).parents[1] / "mask-tfvars.sh"


def run(tfvars):
    return subprocess.run(["bash", str(SCRIPT)], env={**os.environ, "TFVARS": tfvars}, capture_output=True, text=True)


def test_names_and_hosts_are_masked_in_each_form():
    result = run(
        'organization_name = "My_Org" # comment\naccount_name="acct"\n'
        'extra_egress_hosts = [\n  "*.one.example.com:443", # "not.this.example.com"\n  "two.example.com:443"]\n'
        'reader_roles = ["ANALYST"]\n'
    )
    assert result.returncode == 0
    masked = [line.removeprefix("::add-mask::") for line in result.stdout.splitlines()]
    assert set(masked) == {
        *("My_Org", "My-Org", "my_org", "my-org", "MY_ORG", "MY-ORG", "acct", "ACCT"),
        *("one.example.com", "two.example.com"),
    }


def test_a_missing_name_fails():
    result = run('organization_name = "org"\n')
    assert result.returncode == 1
    assert "::error::the TFVARS secret has no account_name" in result.stdout
