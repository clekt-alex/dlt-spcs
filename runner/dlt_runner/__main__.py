"""Run the pipeline described by the environment: python -m dlt_runner."""
import json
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
        destination=env.get("PIPELINE_DESTINATION") or DEFAULT_DESTINATION,
        dataset_name=cfg.dataset,
        progress="log",
    )
    info = pipeline.run(build_source(cfg))
    print(info)
    # dlt's own raise is configurable (LOAD__RAISE_ON_FAILED_JOBS); a failed job must always fail the run.
    info.raise_on_failed_jobs()


def _secret_forms(env: Mapping[str, str]) -> list[str]:
    """Each SECRET_* value, raw and URL-encoded, longest first."""
    forms: set[str] = set()
    for key, value in env.items():
        if key.startswith("SECRET_") and value:
            forms.update(
                (
                    value,
                    quote(value),
                    quote(value, safe=""),
                    quote_plus(value),
                    json.dumps(value)[1:-1],
                    repr(value)[1:-1],
                )
            )
    return sorted(forms, key=len, reverse=True)


def redact(text: str, env: Mapping[str, str]) -> str:
    for form in _secret_forms(env):
        text = text.replace(form, "***")
    return text


def _redact_logs(env: Mapping[str, str]) -> None:
    """Redact every log record whatever its handler: message, exception and stack."""
    make_record = logging.getLogRecordFactory()

    def factory(*args, **kwargs):
        record = make_record(*args, **kwargs)
        try:
            record.msg = redact(record.getMessage(), env)
            if record.exc_info and not record.exc_text:
                # Formatters reuse a preset exc_text instead of rendering exc_info.
                record.exc_text = redact("".join(traceback.format_exception(*record.exc_info)), env)
            if record.stack_info:
                record.stack_info = redact(record.stack_info, env)
        except Exception:
            # Never emit unredacted arguments, and never break the run over a log line.
            record.msg = "<log message dropped: it could not be redacted>"
            record.exc_text = "<dropped>" if record.exc_info else None
            record.stack_info = "<dropped>" if record.stack_info else None
        record.args = None
        return record

    logging.setLogRecordFactory(factory)


def main() -> None:
    env = os.environ
    # Tasks normally run the image under a moving tag, so name the commit it was built from.
    print(f"dlt-runner built from commit {env.get('DLT_RUNNER_GIT_SHA') or 'unknown'}", file=sys.stderr)
    _redact_logs(env)
    try:
        run(env)
    except Exception:
        # Errors such as HTTP failures can carry a URL with a secret in it.
        print(redact(traceback.format_exc(), env), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
