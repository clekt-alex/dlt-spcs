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


def raw(**overrides):
    cfg = {"name": "p", "type": "api", "dataset": "d", "source": {}, "secrets": []}
    cfg.update(overrides)
    return {"PIPELINE_CONFIG": json.dumps(cfg)}


def test_invalid_json():
    with pytest.raises(ValueError, match="valid JSON"):
        load_config({"PIPELINE_CONFIG": "{nope"})


def test_non_object_config():
    with pytest.raises(ValueError, match="JSON object"):
        load_config({"PIPELINE_CONFIG": "[1]"})


@pytest.mark.parametrize("key", ["name", "type", "dataset", "source", "secrets"])
def test_missing_key_is_named(key):
    cfg = json.loads(raw()["PIPELINE_CONFIG"])
    del cfg[key]
    with pytest.raises(ValueError, match=key):
        load_config({"PIPELINE_CONFIG": json.dumps(cfg)})


@pytest.mark.parametrize("overrides", [{"source": []}, {"source": "x"}, {"secrets": "tok"}, {"secrets": {}}])
def test_wrong_types_for_source_and_secrets(overrides):
    with pytest.raises(ValueError):
        load_config(raw(**overrides))


@pytest.mark.parametrize("bad", [1, None, "Tok", "a-b", "", "a b"])
def test_bad_secret_name_is_rejected(bad):
    with pytest.raises(ValueError, match="secrets"):
        load_config(raw(secrets=[bad]))


@pytest.mark.parametrize("key", ["name", "type", "dataset"])
@pytest.mark.parametrize("bad", [1, None, ""])
def test_name_type_dataset_must_be_nonempty_strings(key, bad):
    with pytest.raises(ValueError, match=key):
        load_config(raw(**{key: bad}))


def test_repr_hides_secrets_and_source():
    cfg = load_config(env({"t": "${tok}"}, ["tok"], SECRET_TOK="s3cret-value"))
    assert "s3cret-value" not in repr(cfg)


def test_error_does_not_leak_secret_value():
    with pytest.raises(ValueError) as exc:
        load_config(env({"t": "${other}"}, ["tok"], SECRET_TOK="s3cret-value"))
    assert "other" in str(exc.value)
    assert "s3cret-value" not in str(exc.value)
