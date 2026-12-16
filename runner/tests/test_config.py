import json

import pytest

from dlt_runner.config import load_config


def env(source, secrets=(), **values):
    cfg = {"name": "p", "type": "api", "dataset": "d", "source": source, "secrets": list(secrets)}
    return {"PIPELINE_CONFIG": json.dumps(cfg), **values}


def test_substitutes_nested_secret_verbatim():
    cfg = load_config(env({"a": [{"t": "Bearer ${tok}"}]}, ["tok"], SECRET_TOK='x"$\\y'))
    assert cfg.source == {"a": [{"t": 'Bearer x"$\\y'}]}


def test_leaves_rest_api_placeholders_alone():
    assert load_config(env({"path": "r/{resources.x.id}"})).source["path"] == "r/{resources.x.id}"


def test_undeclared_secret_is_named():
    with pytest.raises(ValueError, match="tok"):
        load_config(env({"t": "${tok}"}))


@pytest.mark.parametrize("value", [{}, {"SECRET_TOK": ""}, {"SECRET_TOK": "REPLACE_ME"}])
def test_unset_or_placeholder_secret_is_named(value):
    with pytest.raises(ValueError, match="tok"):
        load_config(env({}, ["tok"], **value))


def test_missing_config():
    with pytest.raises(ValueError, match="PIPELINE_CONFIG"):
        load_config({})
