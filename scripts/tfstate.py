"""Keep Terraform state, encrypted, on the terraform-state branch.

uv run --only-group tfstate scripts/tfstate.py pull --environment dev
"""

import argparse
import json
import os
import re
import subprocess
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

REMOTE = "origin"
BRANCH = "terraform-state"
REF = f"refs/heads/{BRANCH}"
# Fixed, because the branch may be public and the user's own address shouldn't be.
IDENTITY = {
    f"GIT_{role}_{field}": value
    for role in ("AUTHOR", "COMMITTER")
    for field, value in (("NAME", "tfstate"), ("EMAIL", "tfstate@example.invalid"))
}


def git(*args, stdin=None):
    """Run git and return its raw output."""
    result = subprocess.run(["git", *args], input=stdin, capture_output=True, env={**os.environ, **IDENTITY})
    if result.returncode:
        raise SystemExit(f"git {args[0]} failed:\n{result.stderr.decode(errors='replace').strip()}")
    return result.stdout


def git_id(*args, stdin=None):
    return git(*args, stdin=stdin).decode().strip()


def fernet():
    try:
        return Fernet(os.environ.get("TFSTATE_KEY", ""))
    except ValueError:
        raise SystemExit("TFSTATE_KEY is missing or is not a key made by new-key.") from None


def decrypt(data):
    try:
        return fernet().decrypt(data)
    except InvalidToken:
        raise SystemExit("Cannot decrypt: TFSTATE_KEY is the wrong key, or the file is damaged.") from None


def parse(data, where):
    try:
        state = json.loads(data)
        state["lineage"], state["serial"] + 0
    except (ValueError, KeyError, TypeError):
        raise SystemExit(f"{where} is not a Terraform state file.") from None
    return state


def environment_name(value):
    # The same rule as the Terraform variable. The name becomes part of a path.
    if not re.fullmatch(r"[a-z][a-z0-9_-]*", value):
        raise argparse.ArgumentTypeError("use lower-case letters, digits, hyphens and underscores")
    return value


def local_path(environment):
    root = Path(git("rev-parse", "--show-toplevel").decode().strip())
    return root / "terraform" / "terraform.tfstate.d" / environment / "terraform.tfstate"


def write(path, data):
    """Replace path in one step, so a failure can't leave half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(data)
    temporary.replace(path)


def fetch(environment):
    """Return the branch's commit and the decrypted state, each None if absent."""
    found = git_id("ls-remote", REMOTE, REF)
    if not found:
        return None, None
    commit = found.split()[0]
    # By commit ID, so this leaves the user's refs and FETCH_HEAD alone.
    git("fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "--refmap=", REMOTE, commit)
    name = f"{environment}.tfstate.enc"
    if not git("ls-tree", "--full-tree", commit, "--", name):
        return commit, None
    return commit, decrypt(git("cat-file", "blob", f"{commit}:{name}"))


def pull(environment):
    path = local_path(environment)
    commit, stored = fetch(environment)
    if commit is None:
        raise SystemExit(f"There is no {BRANCH} branch on {REMOTE}. Run push where the state is now.")
    if stored is None:
        raise SystemExit(f"The {BRANCH} branch has no {environment}.tfstate.enc. Run push where the state is now.")
    theirs = parse(stored, "The stored state")
    if path.exists():
        ours = parse(path.read_bytes(), path)
        if ours["lineage"] != theirs["lineage"]:
            raise SystemExit(f"{path} has another lineage: it belongs to a different deployment. Nothing was changed.")
        if ours["serial"] > theirs["serial"]:
            raise SystemExit(f"{path} is newer than the stored state. Push it, or move it away to discard it.")
        if ours["serial"] == theirs["serial"] and ours != theirs:
            raise SystemExit(f"{path} differs from the stored state at the same serial. Compare them before moving it.")
    write(path, stored)
    print(f"Pulled {environment} state, serial {theirs['serial']}.")


def push(environment):
    path = local_path(environment)
    if not path.exists():
        raise SystemExit(f"There is no state at {path}.")
    data = path.read_bytes()
    ours = parse(data, path)
    encrypted = fernet().encrypt(data)
    commit, stored = fetch(environment)
    if stored is not None:
        theirs = parse(stored, "The stored state")
        if ours["lineage"] != theirs["lineage"]:
            raise SystemExit("The stored state has another lineage: it belongs to a different deployment. Nothing was pushed.")
        if ours["serial"] < theirs["serial"]:
            raise SystemExit("The local state is older than the stored one. Run pull first. Nothing was pushed.")
        if ours["serial"] == theirs["serial"]:
            if ours != theirs:
                raise SystemExit("The stored state differs at the same serial: two applies ran from one state. Nothing was pushed.")
            print(f"{environment} state is unchanged at serial {ours['serial']}.")
            return

    # Built from objects alone, so the working tree, index and branch stay as they are.
    name = f"{environment}.tfstate.enc"
    entries = git("ls-tree", "--full-tree", commit).decode().splitlines() if commit else []
    entries = [entry for entry in entries if entry.split("\t", 1)[1] != name]
    blob = git_id("hash-object", "-w", "--stdin", stdin=encrypted)
    entries.append(f"100644 blob {blob}\t{name}")
    tree = git_id("mktree", stdin="".join(f"{entry}\n" for entry in entries).encode())
    parent = ["-p", commit] if commit else []
    new = git_id("commit-tree", tree, *parent, "-m", f"{environment}: serial {ours['serial']}")
    try:
        # Not forced: Git rejects this if the branch moved since fetch().
        git("push", "--quiet", REMOTE, f"{new}:{REF}")
    except SystemExit as error:
        raise SystemExit(
            f"{error}\n\nThe state was not pushed; {path} still has it. If someone else pushed in between, "
            "run push again: it succeeds if they changed another environment. If it then reports a conflict, "
            "two applies ran from one state. Keep a copy of your file and compare both with Snowflake."
        ) from None
    print(f"Pushed {environment} state, serial {ours['serial']}.")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Keep Terraform state, encrypted, on a Git branch.")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, text in (("pull", "fetch the stored state"), ("push", "store the local state")):
        command = commands.add_parser(name, help=text)
        command.add_argument("--environment", required=True, type=environment_name)
    for name in ("encrypt", "decrypt"):
        command = commands.add_parser(name, help=f"{name} one file")
        command.add_argument("source", type=Path)
        command.add_argument("target", type=Path)
    commands.add_parser("new-key", help="print a new TFSTATE_KEY")
    args = parser.parse_args(argv)

    if args.command == "pull":
        pull(args.environment)
    elif args.command == "push":
        push(args.environment)
    elif args.command == "encrypt":
        write(args.target, fernet().encrypt(args.source.read_bytes()))
    elif args.command == "decrypt":
        write(args.target, decrypt(args.source.read_bytes()))
    else:
        print(Fernet.generate_key().decode())


if __name__ == "__main__":
    main()
