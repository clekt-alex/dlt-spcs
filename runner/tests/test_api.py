import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import dlt
import pytest

from dlt_runner.config import PipelineConfig
from dlt_runner.sources import build_source

TOKEN = "t0k"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            self.send_response(401)
            self.end_headers()
            return
        body = json.dumps([{"id": 1, "name": "a"}, {"id": 2, "name": "b"}]).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def api_url():
    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()
    server.server_close()
    thread.join()


def api_source(url, auth):
    return {
        "client": {"base_url": url, "auth": auth},
        "resources": [
            {"name": "repos", "write_disposition": "replace", "endpoint": {"path": "repos"}}
        ],
    }


def test_api_loads_with_bearer_token(tmp_path, api_url):
    cfg = PipelineConfig(
        "p",
        "api",
        "d",
        api_source(api_url, {"type": "bearer", "token": TOKEN}),
        {"token": TOKEN},
    )
    pipeline = dlt.pipeline(
        "apitest",
        destination=dlt.destinations.duckdb(str(tmp_path / "out.duckdb")),
        dataset_name="d",
        pipelines_dir=str(tmp_path / "pipelines"),
    )
    pipeline.run(build_source(cfg))
    with pipeline.sql_client() as client:
        assert client.execute_sql("select count(*) from repos")[0][0] == 2


def test_invalid_api_config_does_not_leak_secret():
    secret = "fake-secret-value-123"
    source = api_source("http://127.0.0.1:1/", {"type": "bearer", "token": secret, "bogus": secret})
    with pytest.raises(ValueError, match="api source") as exc:
        build_source(PipelineConfig("p", "api", "d", source, {"token": secret}))
    assert secret not in str(exc.value)
    assert secret not in repr(exc.value)
    assert exc.value.__cause__ is None
    assert exc.value.__suppress_context__


def test_invalid_resource_value_does_not_leak_secret():
    secret = "fake-secret-value-123"
    source = {
        "client": {"base_url": "http://127.0.0.1:1/"},
        "resources": [{"name": "a", "endpoint": {"path": "p", "method": secret}}],
    }
    with pytest.raises(ValueError, match="api source") as exc:
        build_source(PipelineConfig("p", "api", "d", source, {"token": secret}))
    assert secret not in str(exc.value)
