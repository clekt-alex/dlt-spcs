import sys
import types

import pytest

from dlt_runner.config import PipelineConfig
from dlt_runner.sources import build_source


def cfg(module, **extra):
    return PipelineConfig("p", "custom", "d", {"module": module, **extra}, {"k": "fake-secret"})


def test_custom_module_receives_config_and_secrets(monkeypatch):
    calls = []
    demo = types.ModuleType("custom.demo")
    demo.build = lambda config, secrets: calls.append((config, secrets)) or "SRC"
    monkeypatch.setitem(sys.modules, "custom.demo", demo)
    assert build_source(cfg("demo", extra=1)) == "SRC"
    assert calls == [({"module": "demo", "extra": 1}, {"k": "fake-secret"})]


@pytest.mark.parametrize("module", ["../x", "os.path", "", "Demo", "1a", None, 5])
def test_custom_module_name_is_restricted(module):
    with pytest.raises(ValueError, match="module"):
        build_source(cfg(module))


def test_custom_missing_module_is_named():
    with pytest.raises(ValueError, match="nonexistent_mod"):
        build_source(cfg("nonexistent_mod"))


def test_custom_module_without_build_is_named(monkeypatch):
    monkeypatch.setitem(sys.modules, "custom.nobuild", types.ModuleType("custom.nobuild"))
    with pytest.raises(ValueError, match="nobuild"):
        build_source(cfg("nobuild"))


def test_import_error_inside_module_is_not_reported_as_missing(tmp_path, monkeypatch):
    import custom

    (tmp_path / "broken.py").write_text("import not_a_real_dependency_xyz\n")
    monkeypatch.setattr(custom, "__path__", [str(tmp_path)])
    with pytest.raises(ImportError, match="not_a_real_dependency_xyz"):
        build_source(cfg("broken"))
