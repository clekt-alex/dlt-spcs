"""Run the pipeline described by the environment: python -m dlt_runner."""
import logging
import os
import sys
import traceback
from collections.abc import Mapping
from urllib.parse import quote, quote_plus

import dlt

from dlt_runner.config import load_config
from dlt_runner.sources import build_source

DEFAULT_DESTINATION = "snowflake"


def run(env: Mapping[str, str]) -> None:
    cfg = load_config(env)
    pipeline = dlt.pipeline(
        pipeline_name=cfg.name,
        destination=env.get("PIPELINE_DESTINATION", DEFAULT_DESTINATION),
        dataset_name=cfg.dataset,
        progress="log",
    )
    # dlt raises on failed load jobs by default, so a failed load exits non-zero.
    print(pipeline.run(build_source(cfg)))


def _secret_forms(env: Mapping[str, str]) -> list[str]:
    """Each SECRET_* value, raw and URL-encoded, longest first."""
    forms: set[str] = set()
    for key, value in env.items():
        if key.startswith("SECRET_") and value:
            forms.update((value, quote(value, safe=""), quote_plus(value)))
    return sorted(forms, key=len, reverse=True)


def redact(text: str, env: Mapping[str, str]) -> str:
    for form in _secret_forms(env):
        text = text.replace(form, "***")
    return text


def _redact_logs(env: Mapping[str, str]) -> None:
    """dlt logs request params at DEBUG; redact every record whatever its handler."""
    make_record = logging.getLogRecordFactory()

    def factory(*args, **kwargs):
        record = make_record(*args, **kwargs)
        record.msg = redact(record.getMessage(), env)
        record.args = None
        return record

    logging.setLogRecordFactory(factory)


def main() -> None:
    env = os.environ
    _redact_logs(env)
    try:
        run(env)
    except Exception:
        # Errors such as HTTP failures can carry a URL with a secret in it.
        print(redact(traceback.format_exc(), env), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
