import json

import pytest

from plan_counts import changes, counts


def plan(*actions, applyable=True, mode="managed", addresses=None):
    addresses = addresses or [f"snowflake_task.t{i}" for i in range(len(actions))]
    resources = [{"address": a, "mode": mode, "change": {"actions": list(action)}} for a, action in zip(addresses, actions)]
    return json.dumps({"applyable": applyable, "errored": False, "resource_changes": resources})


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


def test_changes_list_each_resource_with_its_action():
    data = plan(["create"], ["update"], ["delete"], ["delete", "create"], ["no-op"], ["forget"])
    assert changes(data) == (
        "create:snowflake_task.t0 update:snowflake_task.t1 delete:snowflake_task.t2 replace:snowflake_task.t3"
    )


def test_changes_keep_for_each_keys():
    data = plan(["update"], addresses=['snowflake_task.pipeline["github_api"]'])
    assert changes(data) == 'update:snowflake_task.pipeline["github_api"]'


def test_changes_leave_out_data_sources_and_say_none_when_empty():
    assert changes(plan(["read"], mode="data")) == "none"
    assert changes('{"applyable": false, "errored": false}') == "none"


@pytest.mark.parametrize("address", ['x.y["a b"]', 'x.y["a\nb"]', "x" * 201, "", 'x.y["$(id)"]'])
def test_an_address_with_other_characters_is_hidden(address):
    assert changes(plan(["update"], addresses=[address])) == "update:?"
