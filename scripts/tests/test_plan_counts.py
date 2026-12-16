import json

import pytest

from plan_counts import counts


def plan(*actions, applyable=True, mode="managed"):
    changes = [{"mode": mode, "change": {"actions": list(action)}} for action in actions]
    return json.dumps({"applyable": applyable, "errored": False, "resource_changes": changes})


def test_each_action_is_counted():
    data = plan(["create"], ["create"], ["update"], ["delete"], ["no-op"])
    assert counts(data) == "2 1 1"


@pytest.mark.parametrize("action", [["delete", "create"], ["create", "delete"]])
def test_a_replacement_is_one_to_add_and_one_to_destroy(action):
    assert counts(plan(action)) == "1 0 1"


def test_actions_that_terraform_leaves_out_of_its_summary():
    assert counts(plan(["forget"], ["create", "forget"], ["read"])) == "0 0 0"
    assert counts(plan(["delete"], mode="data")) == "0 0 0"


def test_no_changes():
    assert counts('{"applyable": false, "errored": false}') == "none"
    assert counts(plan(["no-op"], applyable=False)) == "none"


def test_changes_to_outputs_only_are_not_called_no_changes():
    assert counts('{"applyable": true, "errored": false}') == "0 0 0"


@pytest.mark.parametrize("data", ["", "{}", '{"applyable": true, "errored": true}'])
def test_anything_but_a_finished_plan_fails_without_printing_it(data):
    with pytest.raises(SystemExit, match="^Terraform's JSON output is not a finished plan.$"):
        counts(data)
