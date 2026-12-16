import os

import dlt
import pytest
from dlt.common.configuration.specs import AwsCredentials, AzureCredentialsWithoutDefaults

from dlt_runner.config import PipelineConfig
from dlt_runner.sources import build_source, csv_credentials


def write_csv(path, text, mtime):
    path.write_text(text)
    os.utime(path, (mtime, mtime))


def make_cfg(tmp_path, files):
    return PipelineConfig(
        name="p",
        type="csv",
        dataset="d",
        source={"bucket_url": tmp_path.as_uri(), "files": files},
        secrets={},
    )


@pytest.fixture
def pipeline(tmp_path):
    return dlt.pipeline(
        "csvtest",
        destination=dlt.destinations.duckdb(str(tmp_path / "out.duckdb")),
        dataset_name="d",
        pipelines_dir=str(tmp_path / "pipelines"),
    )


def load(pipeline, cfg):
    return pipeline.run(build_source(cfg))


def rows(pipeline, table):
    with pipeline.sql_client() as client:
        return client.execute_sql(f"select count(*) from {table}")[0][0]


def one(table, disposition, glob="*.csv", **extra):
    return {"table": table, "glob": glob, "write_disposition": disposition, **extra}


def test_append_loads_only_new_files(tmp_path, pipeline):
    data = tmp_path / "data"
    data.mkdir()
    write_csv(data / "a.csv", "id\n1\n2\n", 1000)
    cfg = make_cfg(data, [one("t", "append")])
    load(pipeline, cfg)
    assert rows(pipeline, "t") == 2
    load(pipeline, cfg)
    assert rows(pipeline, "t") == 2
    write_csv(data / "b.csv", "id\n3\n", 2000)
    load(pipeline, cfg)
    assert rows(pipeline, "t") == 3


def test_replace_keeps_rows_from_old_files(tmp_path, pipeline):
    data = tmp_path / "data"
    data.mkdir()
    write_csv(data / "a.csv", "id\n1\n2\n", 1000)
    cfg = make_cfg(data, [one("t", "replace")])
    load(pipeline, cfg)
    assert rows(pipeline, "t") == 2
    write_csv(data / "b.csv", "id\n3\n", 2000)
    load(pipeline, cfg)
    assert rows(pipeline, "t") == 3


def test_tables_have_separate_cursors(tmp_path, pipeline):
    data = tmp_path / "data"
    data.mkdir()
    write_csv(data / "orders.csv", "id\n1\n", 2000)
    write_csv(data / "customers.csv", "id\n1\n2\n", 1000)
    cfg = make_cfg(
        data,
        [
            one("orders", "append", glob="orders.csv"),
            one("customers", "append", glob="customers.csv"),
        ],
    )
    load(pipeline, cfg)
    assert rows(pipeline, "orders") == 1
    assert rows(pipeline, "customers") == 2


def test_replace_without_files_fails(tmp_path, pipeline):
    data = tmp_path / "data"
    data.mkdir()
    write_csv(data / "a.csv", "id\n1\n2\n", 1000)
    cfg = make_cfg(data, [one("t", "replace", glob="*.csv")])
    load(pipeline, cfg)
    assert rows(pipeline, "t") == 2
    (data / "a.csv").unlink()
    with pytest.raises(ValueError, match=r"\*\.csv"):
        load(pipeline, cfg)
    assert rows(pipeline, "t") == 2


def test_replace_rerun_unchanged(tmp_path, pipeline):
    data = tmp_path / "data"
    data.mkdir()
    write_csv(data / "a.csv", "id\n1\n2\n", 1000)
    cfg = make_cfg(data, [one("t", "replace")])
    load(pipeline, cfg)
    load(pipeline, cfg)
    assert rows(pipeline, "t") == 2


def test_merge_updates_existing_row(tmp_path, pipeline):
    data = tmp_path / "data"
    data.mkdir()
    write_csv(data / "a.csv", "id,v\n1,x\n2,y\n", 1000)
    cfg = make_cfg(data, [one("t", "merge", primary_key="id")])
    load(pipeline, cfg)
    write_csv(data / "b.csv", "id,v\n1,z\n", 2000)
    load(pipeline, cfg)
    assert rows(pipeline, "t") == 2
    with pipeline.sql_client() as client:
        assert client.execute_sql("select v from t where id = 1")[0][0] == "z"


def test_replace_and_append_in_one_pipeline(tmp_path, pipeline):
    data = tmp_path / "data"
    data.mkdir()
    write_csv(data / "r.csv", "id\n1\n2\n", 1000)
    write_csv(data / "a.csv", "id\n1\n", 1000)
    cfg = make_cfg(
        data,
        [one("r", "replace", glob="r*.csv"), one("a", "append", glob="a*.csv")],
    )
    load(pipeline, cfg)
    load(pipeline, cfg)
    assert rows(pipeline, "r") == 2
    assert rows(pipeline, "a") == 1


@pytest.mark.parametrize(
    "source, match",
    [
        ({"bucket_url": "file:///x"}, "files"),
        ({"bucket_url": "file:///x", "files": []}, "files"),
        ({"bucket_url": "file:///x", "files": "nope"}, "files"),
        ({"bucket_url": "file:///x", "files": ["nope"]}, r"files\[0\]"),
        ({"bucket_url": "file:///x", "files": [{"glob": "*", "write_disposition": "append"}]}, "table"),
        ({"bucket_url": "file:///x", "files": [{"table": "t", "write_disposition": "append"}]}, "glob"),
        ({"bucket_url": "file:///x", "files": [{"table": "t", "glob": "*"}]}, "write_disposition"),
        ({"bucket_url": "file:///x", "files": [{"table": "t", "glob": "*", "write_disposition": "replce"}]}, "replce"),
        ({"bucket_url": "file:///x", "files": [{"table": "t", "glob": "*", "write_disposition": "merge"}]}, "primary_key"),
    ],
)
def test_invalid_source_is_value_error(source, match):
    with pytest.raises(ValueError, match=match):
        build_source(PipelineConfig("p", "csv", "d", source, {}))


def test_unknown_scheme_names_scheme_not_url():
    url = "gs://user:hunter2@bucket/x"
    with pytest.raises(ValueError, match="gs") as exc:
        csv_credentials({"bucket_url": url}, {})
    assert "hunter2" not in str(exc.value)


def test_aws_credentials():
    creds = csv_credentials(
        {"bucket_url": "s3://bucket/x", "region_name": "eu-west-2"},
        {"aws_access_key_id": "fake-key-id", "aws_secret_access_key": "fake-secret"},
    )
    assert isinstance(creds, AwsCredentials)
    assert creds.aws_access_key_id == "fake-key-id"
    assert creds.aws_secret_access_key == "fake-secret"
    assert creds.region_name == "eu-west-2"


def test_aws_credentials_missing_secret_is_named():
    with pytest.raises(ValueError, match="aws_secret_access_key"):
        csv_credentials({"bucket_url": "s3://bucket"}, {"aws_access_key_id": "fake-key-id"})


def test_azure_credentials():
    creds = csv_credentials(
        {"bucket_url": "az://container/x", "azure_storage_account_name": "fakeacct"},
        {"azure_storage_account_key": "fake-key"},
    )
    assert isinstance(creds, AzureCredentialsWithoutDefaults)
    assert creds.azure_storage_account_name == "fakeacct"
    assert creds.azure_storage_account_key == "fake-key"


def test_azure_credentials_missing_account_name_is_named():
    with pytest.raises(ValueError, match="azure_storage_account_name"):
        csv_credentials({"bucket_url": "abfss://c"}, {"azure_storage_account_key": "fake-key"})


def test_abfss_credentials():
    creds = csv_credentials(
        {"bucket_url": "abfss://c@fakeacct.dfs.core.windows.net/x", "azure_storage_account_name": "fakeacct"},
        {"azure_storage_account_key": "fake-key"},
    )
    assert isinstance(creds, AzureCredentialsWithoutDefaults)


def test_local_url_has_no_credentials(tmp_path):
    assert csv_credentials({"bucket_url": tmp_path.as_uri()}, {}) is None


def test_unknown_type():
    cfg = PipelineConfig("p", "oracle", "d", {}, {})
    with pytest.raises(ValueError, match="oracle"):
        build_source(cfg)
