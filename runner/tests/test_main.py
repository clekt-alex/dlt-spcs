import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import duckdb
import pytest

from dlt_runner.__main__ import redact

RUNNER = Path(__file__).resolve().parents[1]
API_KEY = "fake-api-key-0123456789"
BEARER = "fake-bearer-token-abcdef"


class Unauthorized(BaseHTTPRequestHandler):
    def do_GET(self):
        # 401 is not retried by dlt, so the run fails fast.
        self.send_response(401)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def api_url():
    server = HTTPServer(("127.0.0.1", 0), Unauthorized)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()
    server.server_close()
    thread.join()


def run_module(tmp_path, config=None, **extra):
    env = {
        **os.environ,
        "PIPELINE_DESTINATION": "duckdb",
        "DESTINATION__DUCKDB__CREDENTIALS": str(tmp_path / "out.duckdb"),
        "DLT_DATA_DIR": str(tmp_path / "dlt-data"),
        "RUNTIME__DLTHUB_TELEMETRY": "false",
        **extra,
    }
    if config is not None:
        env["PIPELINE_CONFIG"] = json.dumps(config)
    return subprocess.run(
        [sys.executable, "-m", "dlt_runner"],
        cwd=RUNNER,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_csv_config_loads_rows(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "a.csv").write_text("id,name\n1,x\n2,y\n")
    config = {
        "name": "p",
        "type": "csv",
        "dataset": "d",
        "source": {
            "bucket_url": data.as_uri(),
            "files": [{"table": "t", "glob": "*.csv", "write_disposition": "replace"}],
        },
        "secrets": [],
    }
    result = run_module(tmp_path, config)
    assert result.returncode == 0, result.stderr
    with duckdb.connect(str(tmp_path / "out.duckdb"), read_only=True) as con:
        assert con.execute("select count(*) from d.t").fetchone()[0] == 2


def test_missing_config_exits_nonzero(tmp_path):
    result = run_module(tmp_path)
    assert result.returncode == 1
    assert "PIPELINE_CONFIG is not set" in result.stderr


def test_failing_api_call_exits_nonzero_without_leaking_secrets(tmp_path, api_url):
    config = {
        "name": "p",
        "type": "api",
        "dataset": "d",
        "source": {
            "client": {
                "base_url": api_url,
                "auth": {"type": "bearer", "token": "${bearer}"},
            },
            "resources": [
                {
                    "name": "repos",
                    "write_disposition": "replace",
                    "endpoint": {"path": "repos", "params": {"key": "${api_key}"}},
                }
            ],
        },
        "secrets": ["api_key", "bearer"],
    }
    result = run_module(
        tmp_path,
        config,
        SECRET_API_KEY=API_KEY,
        SECRET_BEARER=BEARER,
        RUNTIME__LOG_LEVEL="DEBUG",
    )
    assert result.returncode == 1
    assert "401" in result.stderr
    for secret in (API_KEY, BEARER):
        assert secret not in result.stdout
        assert secret not in result.stderr


def test_redact_covers_encoded_forms_and_skips_empty():
    env = {"SECRET_A": "p@ss word", "SECRET_B": "p@ss word-longer", "SECRET_C": ""}
    text = "a=p@ss word b=p%40ss%20word c=p%40ss+word d=p@ss word-longer"
    assert redact(text, env) == "a=*** b=*** c=*** d=***"
