import json
import os
import subprocess
from pathlib import Path

import pytest
import tfstate
from cryptography.fernet import Fernet

BRANCH = "terraform-state"


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def make_state(serial=1, lineage="aaa", **extra):
    return json.dumps({"version": 4, "serial": serial, "lineage": lineage, "secret": "PLAIN-MARKER", **extra})


class Clone:
    """A clone of the shared remote, as one user or runner would have it."""

    def __init__(self, path, remote):
        git(path.parent, "clone", "--quiet", str(remote), path.name)
        self.path = path
        self.state = path / "terraform/terraform.tfstate.d/dev/terraform.tfstate"

    def write(self, text):
        self.state.parent.mkdir(parents=True, exist_ok=True)
        self.state.write_text(text, encoding="utf-8")

    def run(self, monkeypatch, *args):
        monkeypatch.chdir(self.path)
        return tfstate.main(list(args))


@pytest.fixture
def remote(tmp_path, monkeypatch):
    # No personal Git settings: a runner has no user.name either.
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("TFSTATE_KEY", Fernet.generate_key().decode())
    path = tmp_path / "remote.git"
    git(tmp_path, "init", "--quiet", "--bare", "-b", "main", path.name)
    seed = tmp_path / "seed"
    git(tmp_path, "init", "--quiet", "-b", "main", seed.name)
    (seed / "a.txt").write_text("a\n")
    git(seed, "add", "a.txt")
    git(seed, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "--quiet", "-m", "seed")
    git(seed, "push", "--quiet", str(path), "main")
    return path


@pytest.fixture
def one(tmp_path, remote):
    return Clone(tmp_path / "one", remote)


@pytest.fixture
def two(tmp_path, remote):
    return Clone(tmp_path / "two", remote)


def push(clone, monkeypatch):
    return clone.run(monkeypatch, "push", "--environment", "dev")


def pull(clone, monkeypatch):
    return clone.run(monkeypatch, "pull", "--environment", "dev")


def tip(remote):
    return git(remote, "rev-parse", BRANCH)


def test_round_trip(one, two, remote, monkeypatch):
    one.write(make_state())
    push(one, monkeypatch)
    pull(two, monkeypatch)
    assert two.state.read_bytes() == one.state.read_bytes()

    two.write(make_state(serial=2))
    push(two, monkeypatch)
    pull(one, monkeypatch)
    assert json.loads(one.state.read_text())["serial"] == 2
    assert git(remote, "rev-list", "--count", BRANCH) == "2"


def test_branch_is_an_orphan_holding_only_encrypted_files(one, remote, monkeypatch):
    one.write(make_state())
    push(one, monkeypatch)
    assert git(remote, "ls-tree", "-r", "--name-only", BRANCH) == "dev.tfstate.enc"
    assert git(remote, "rev-list", "--count", BRANCH) == "1"
    assert "PLAIN-MARKER" not in git(remote, "show", f"{BRANCH}:dev.tfstate.enc")


def test_environments_are_separate_files(one, remote, monkeypatch):
    one.write(make_state())
    push(one, monkeypatch)
    prod = one.path / "terraform/terraform.tfstate.d/prod/terraform.tfstate"
    prod.parent.mkdir()
    prod.write_text(make_state(lineage="prod"))
    one.run(monkeypatch, "push", "--environment", "prod")
    assert git(remote, "ls-tree", "--name-only", BRANCH).split() == ["dev.tfstate.enc", "prod.tfstate.enc"]


def test_unchanged_state_makes_no_commit(one, remote, monkeypatch):
    one.write(make_state())
    push(one, monkeypatch)
    before = tip(remote)
    push(one, monkeypatch)
    assert tip(remote) == before


@pytest.mark.parametrize("command", ["pull", "push"])
def test_wrong_key(one, remote, monkeypatch, command):
    one.write(make_state())
    push(one, monkeypatch)
    before = tip(remote)
    monkeypatch.setenv("TFSTATE_KEY", Fernet.generate_key().decode())
    one.write(make_state(serial=2))
    with pytest.raises(SystemExit, match="TFSTATE_KEY"):
        one.run(monkeypatch, command, "--environment", "dev")
    assert tip(remote) == before
    assert json.loads(one.state.read_text())["serial"] == 2


@pytest.mark.parametrize("key", [None, "", "not-a-key"])
def test_missing_or_malformed_key(one, monkeypatch, key):
    one.write(make_state())
    if key is None:
        monkeypatch.delenv("TFSTATE_KEY")
    else:
        monkeypatch.setenv("TFSTATE_KEY", key)
    with pytest.raises(SystemExit, match="TFSTATE_KEY"):
        push(one, monkeypatch)


def test_pull_without_branch(one, monkeypatch):
    with pytest.raises(SystemExit, match="no terraform-state branch"):
        pull(one, monkeypatch)
    assert not one.state.exists()


def test_pull_without_file(one, monkeypatch):
    one.write(make_state())
    push(one, monkeypatch)
    with pytest.raises(SystemExit, match="prod.tfstate.enc"):
        one.run(monkeypatch, "pull", "--environment", "prod")


def test_unreachable_remote_is_not_mistaken_for_a_missing_branch(one, monkeypatch):
    one.write(make_state())
    git(one.path, "remote", "set-url", "origin", str(one.path / "nowhere"))
    with pytest.raises(SystemExit, match="git ls-remote"):
        push(one, monkeypatch)


def test_push_without_local_state(one, monkeypatch):
    with pytest.raises(SystemExit, match="no state"):
        push(one, monkeypatch)


@pytest.mark.parametrize(
    "local, message",
    [
        (make_state(serial=6), "newer"),
        (make_state(serial=5, changed=True), "same serial"),
        (make_state(serial=1, lineage="bbb"), "lineage"),
        ("not json", "not a Terraform state"),
    ],
)
def test_pull_keeps_a_local_state_it_cannot_replace(one, two, monkeypatch, local, message):
    one.write(make_state(serial=5))
    push(one, monkeypatch)
    two.write(local)
    with pytest.raises(SystemExit, match=message):
        pull(two, monkeypatch)
    assert two.state.read_text() == local


@pytest.mark.parametrize(
    "local, message",
    [
        (make_state(serial=4), "older"),
        (make_state(serial=5, changed=True), "same serial"),
        (make_state(serial=9, lineage="bbb"), "lineage"),
    ],
)
def test_push_refuses_to_replace_the_stored_state(one, two, remote, monkeypatch, local, message):
    one.write(make_state(serial=5))
    push(one, monkeypatch)
    pull(two, monkeypatch)
    before = tip(remote)
    two.write(local)
    with pytest.raises(SystemExit, match=message):
        push(two, monkeypatch)
    assert tip(remote) == before


def test_pull_rejects_another_environments_file(one, remote, monkeypatch):
    one.write(make_state())
    push(one, monkeypatch)
    blob = git(remote, "rev-parse", f"{BRANCH}:dev.tfstate.enc")
    entry = f"100644 blob {blob}\tprod.tfstate.enc\n".encode()
    tree = subprocess.run(["git", "mktree"], cwd=remote, input=entry, check=True, capture_output=True).stdout.decode().strip()
    commit = git(remote, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit-tree", tree, "-m", "swap")
    git(remote, "update-ref", f"refs/heads/{BRANCH}", commit)
    with pytest.raises(SystemExit, match="belongs to dev, not prod"):
        one.run(monkeypatch, "pull", "--environment", "prod")
    assert not (one.path / "terraform/terraform.tfstate.d/prod").exists()


def test_push_refuses_when_someone_else_pushed_since_the_pull(one, two, remote, monkeypatch):
    one.write(make_state(serial=5))
    push(one, monkeypatch)
    pull(two, monkeypatch)
    one.write(make_state(serial=7))
    push(one, monkeypatch)
    before = tip(remote)
    two.write(make_state(serial=9))  # higher, so the serial alone doesn't show the conflict
    with pytest.raises(SystemExit, match="changed since"):
        push(two, monkeypatch)
    assert tip(remote) == before
    assert json.loads(two.state.read_text())["serial"] == 9


def test_push_needs_a_record_when_a_state_is_stored(one, two, remote, monkeypatch):
    one.write(make_state(serial=5))
    push(one, monkeypatch)
    before = tip(remote)
    two.write(make_state(serial=9))
    with pytest.raises(SystemExit, match="no record"):
        push(two, monkeypatch)
    assert tip(remote) == before


def test_an_unchanged_push_restores_a_lost_record(one, monkeypatch):
    one.write(make_state(serial=5))
    push(one, monkeypatch)
    record = one.state.with_name("terraform.tfstate.pulled")
    record.unlink()
    push(one, monkeypatch)
    one.write(make_state(serial=6))
    push(one, monkeypatch)


def test_failed_push_keeps_the_record(one, two, monkeypatch):
    one.write(make_state(serial=5))
    push(one, monkeypatch)
    record = one.state.with_name("terraform.tfstate.pulled")
    before = record.read_text()
    one.write(make_state(serial=4))
    with pytest.raises(SystemExit, match="older"):
        push(one, monkeypatch)
    assert record.read_text() == before


def test_a_refused_pull_keeps_the_record(one, two, monkeypatch):
    one.write(make_state(serial=5))
    push(one, monkeypatch)
    pull(two, monkeypatch)
    one.write(make_state(serial=7))
    push(one, monkeypatch)
    two.write(make_state(serial=9))
    with pytest.raises(SystemExit, match="newer"):
        pull(two, monkeypatch)
    with pytest.raises(SystemExit, match="changed since"):
        push(two, monkeypatch)


def test_record_is_ignored_by_git_and_holds_only_an_id(one, remote, monkeypatch):
    one.write(make_state())
    push(one, monkeypatch)
    record = one.state.with_name("terraform.tfstate.pulled")
    assert record.read_text().strip() == git(remote, "rev-parse", f"{BRANCH}:dev.tfstate.enc")
    repository = Path(__file__).parents[2]
    relative = record.relative_to(one.path).as_posix()
    assert subprocess.run(["git", "check-ignore", "-q", relative], cwd=repository).returncode == 0


@pytest.mark.parametrize("pulled_before", [True, False])
@pytest.mark.parametrize("changed_since", [True, False])
def test_rescued_state_is_pushed_only_if_nothing_changed(one, two, remote, tmp_path, monkeypatch, changed_since, pulled_before):
    """one is the workflow run whose push failed, two is the user's machine."""
    one.write(make_state(serial=5))
    push(one, monkeypatch)
    one.write(make_state(serial=9))
    rescued = str(tmp_path / "rescued.enc")
    one.run(monkeypatch, "rescue", rescued, "--environment", "dev")
    if changed_since:
        other = Clone(tmp_path / "other", remote)
        pull(other, monkeypatch)
        other.write(make_state(serial=7))
        push(other, monkeypatch)
    if pulled_before:
        pull(two, monkeypatch)
    two.run(monkeypatch, "restore", rescued, "--environment", "dev")
    if changed_since:
        with pytest.raises(SystemExit, match="changed since"):
            push(two, monkeypatch)
    else:
        push(two, monkeypatch)
        assert pull(one, monkeypatch) is None


def race(monkeypatch, one, other):
    """Run other() after one's checks and before its push."""
    real = tfstate.git
    raced = []

    def racing_git(*args, **kwargs):
        if args[0] == "push" and not raced:
            raced.append(True)
            other()
            monkeypatch.chdir(one.path)
        return real(*args, **kwargs)

    monkeypatch.setattr(tfstate, "git", racing_git)
    return raced


def test_push_is_retried_when_another_environment_was_pushed(one, two, remote, monkeypatch):
    one.write(make_state(serial=1))
    push(one, monkeypatch)
    one.write(make_state(serial=2))
    prod = two.path / "terraform/terraform.tfstate.d/prod/terraform.tfstate"
    prod.parent.mkdir(parents=True)
    prod.write_text(make_state(lineage="prod"))
    raced = race(monkeypatch, one, lambda: two.run(monkeypatch, "push", "--environment", "prod"))
    push(one, monkeypatch)
    assert raced
    assert git(remote, "ls-tree", "--name-only", BRANCH).split() == ["dev.tfstate.enc", "prod.tfstate.enc"]
    pull(two, monkeypatch)
    assert json.loads(two.state.read_text())["serial"] == 2


def test_push_does_not_retry_over_a_newer_push_of_the_same_environment(one, two, remote, monkeypatch):
    one.write(make_state(serial=1))
    push(one, monkeypatch)
    pull(two, monkeypatch)
    two.write(make_state(serial=2))
    one.write(make_state(serial=3))  # higher, so the serial check alone would accept it
    race(monkeypatch, one, lambda: push(two, monkeypatch))
    with pytest.raises(SystemExit, match="not pushed"):
        push(one, monkeypatch)
    pull(two, monkeypatch)
    assert json.loads(two.state.read_text())["serial"] == 2


def encrypt_state(tmp_path, text, environment="dev"):
    target = tmp_path / "rescued.enc"
    target.write_bytes(tfstate.encrypt(environment, b"0123abc\n" + text.encode()))
    return str(target)


@pytest.mark.parametrize("local", [None, make_state(serial=4)])
def test_restore(one, tmp_path, monkeypatch, local):
    if local:
        one.write(local)
    rescued = encrypt_state(tmp_path, make_state(serial=5))
    one.run(monkeypatch, "restore", rescued, "--environment", "dev")
    assert one.state.read_text() == make_state(serial=5)


@pytest.mark.parametrize(
    "local, message",
    [
        (make_state(serial=6), "newer"),
        (make_state(serial=5, changed=True), "same serial"),
        (make_state(serial=1, lineage="bbb"), "lineage"),
    ],
)
def test_restore_keeps_a_local_state_it_cannot_replace(one, tmp_path, monkeypatch, local, message):
    one.write(local)
    rescued = encrypt_state(tmp_path, make_state(serial=5))
    with pytest.raises(SystemExit, match=message):
        one.run(monkeypatch, "restore", rescued, "--environment", "dev")
    assert one.state.read_text() == local


def test_restore_rejects_another_environment(one, tmp_path, monkeypatch):
    rescued = encrypt_state(tmp_path, make_state(), environment="prod")
    with pytest.raises(SystemExit, match="belongs to prod, not dev"):
        one.run(monkeypatch, "restore", rescued, "--environment", "dev")
    assert not one.state.exists()


@pytest.mark.parametrize("branch_exists", [True, False])
def test_concurrent_push(one, two, remote, monkeypatch, branch_exists):
    if branch_exists:
        one.write(make_state(serial=1))
        push(one, monkeypatch)
        pull(two, monkeypatch)
    one.write(make_state(serial=2))
    two.write(make_state(serial=3))

    raced = race(monkeypatch, one, lambda: push(two, monkeypatch))
    with pytest.raises(SystemExit, match="not pushed"):
        push(one, monkeypatch)
    assert raced
    assert json.loads(one.state.read_text())["serial"] == 2
    pull(one, monkeypatch)
    assert json.loads(one.state.read_text())["serial"] == 3


def test_working_tree_index_and_branch_are_untouched(one, monkeypatch):
    one.write(make_state())
    (one.path / "a.txt").write_text("edited\n")
    (one.path / "staged.txt").write_text("staged\n")
    git(one.path, "add", "staged.txt")

    def snapshot():
        return (
            (one.path / ".git/index").read_bytes(),
            git(one.path, "status", "--porcelain"),
            git(one.path, "symbolic-ref", "HEAD"),
            git(one.path, "for-each-ref", "refs/heads"),
            (one.path / "a.txt").read_text(),
        )

    git(one.path, "status")  # refreshes the index once, so later reads don't
    before = snapshot()
    push(one, monkeypatch)
    one.write(make_state(serial=2))
    push(one, monkeypatch)
    pull(one, monkeypatch)
    assert snapshot() == before


def test_works_from_the_terraform_folder(one, monkeypatch):
    one.write(make_state())
    monkeypatch.chdir(one.path / "terraform")
    tfstate.main(["push", "--environment", "dev"])
    one.state.unlink()
    tfstate.main(["pull", "--environment", "dev"])
    assert one.state.exists()


@pytest.mark.parametrize("name", ["../x", "Dev", "a/b", "", "dev\n"])
def test_bad_environment_name(one, monkeypatch, name):
    with pytest.raises(SystemExit):
        one.run(monkeypatch, "pull", "--environment", name)


def test_encrypt_and_decrypt_a_file(tmp_path, remote, monkeypatch):
    plan = tmp_path / "tfplan"
    plan.write_bytes(b"PK\x00\r\n\xff binary")
    dev = ["--environment", "dev"]
    tfstate.main(["encrypt", str(plan), str(tmp_path / "p.enc"), *dev])
    assert b"binary" not in (tmp_path / "p.enc").read_bytes()
    tfstate.main(["decrypt", str(tmp_path / "p.enc"), str(tmp_path / "out"), *dev])
    assert (tmp_path / "out").read_bytes() == plan.read_bytes()
    with pytest.raises(SystemExit, match="belongs to dev, not prod"):
        tfstate.main(["decrypt", str(tmp_path / "p.enc"), str(tmp_path / "out2"), "--environment", "prod"])

    monkeypatch.setenv("TFSTATE_KEY", Fernet.generate_key().decode())
    with pytest.raises(SystemExit, match="TFSTATE_KEY"):
        tfstate.main(["decrypt", str(tmp_path / "p.enc"), str(tmp_path / "out2"), *dev])
    assert not (tmp_path / "out2").exists()


def test_new_key_is_usable(capsys):
    tfstate.main(["new-key"])
    Fernet(capsys.readouterr().out.strip())
