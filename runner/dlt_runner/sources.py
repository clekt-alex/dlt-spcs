"""Build the dlt source for a pipeline config."""
import importlib
import re
from typing import Any
from urllib.parse import urlparse

import dlt
from dlt.common.configuration.specs import AwsCredentials, AzureCredentialsWithoutDefaults
from dlt.common.exceptions import DictValidationException
from dlt.sources.filesystem import filesystem, read_csv
from dlt.sources.rest_api import rest_api_source

from dlt_runner.config import PipelineConfig

_DISPOSITIONS = ("append", "replace", "merge")
_MODULE = re.compile(r"[a-z][a-z0-9_]*")


def _require(mapping: dict, key: str, where: str) -> str:
    value = mapping.get(key)
    if not value:
        raise ValueError(f"missing {where} '{key}'")
    return value


def csv_credentials(
    source: dict, secrets: dict[str, str]
) -> AwsCredentials | AzureCredentialsWithoutDefaults | None:
    """Pick credentials from the bucket URL scheme; only file:// needs none."""
    url = _require(source, "bucket_url", "source key")
    scheme = urlparse(url).scheme
    if scheme == "s3":
        return AwsCredentials(
            aws_access_key_id=_require(secrets, "aws_access_key_id", "secret"),
            aws_secret_access_key=_require(secrets, "aws_secret_access_key", "secret"),
            region_name=source.get("region_name"),
        )
    if scheme in ("az", "abfss"):
        return AzureCredentialsWithoutDefaults(
            azure_storage_account_name=_require(source, "azure_storage_account_name", "source key"),
            azure_storage_account_key=_require(secrets, "azure_storage_account_key", "secret"),
        )
    if scheme == "file":
        return None
    # Name only the scheme: a URL can carry credentials.
    raise ValueError(f"unsupported bucket_url scheme '{scheme}' (use file, s3, az or abfss)")


def _entries(source: dict) -> list[dict]:
    files = source.get("files")
    if not isinstance(files, list) or not files:
        raise ValueError("source 'files' must be a non-empty list")
    for i, entry in enumerate(files):
        if not isinstance(entry, dict):
            raise ValueError(f"source files[{i}] must be an object")
        for key in ("table", "glob", "write_disposition"):
            if not isinstance(entry.get(key), str) or not entry[key]:
                raise ValueError(f"source files[{i}] '{key}' must be a non-empty string")
        table, disposition = entry["table"], entry["write_disposition"]
        if disposition not in _DISPOSITIONS:
            raise ValueError(
                f"files[{i}] table '{table}': write_disposition '{disposition}' "
                f"must be one of {', '.join(_DISPOSITIONS)}"
            )
        if disposition == "merge" and not entry.get("primary_key"):
            raise ValueError(f"files[{i}] table '{table}': merge requires 'primary_key'")
    return files


def _files_resource(url: str, credentials: Any, glob: str, table: str):
    # The name gives each table its own incremental state.
    kwargs = {} if credentials is None else {"credentials": credentials}
    return filesystem(bucket_url=url, file_glob=glob, **kwargs).with_name(f"{table}_files")


def _csv_source(cfg: PipelineConfig) -> list:
    url = _require(cfg.source, "bucket_url", "source key")
    credentials = csv_credentials(cfg.source, cfg.secrets)
    resources = []
    for entry in _entries(cfg.source):
        table, glob = entry["table"], entry["glob"]
        disposition = entry["write_disposition"]
        listing = _files_resource(url, credentials, glob, table)
        if disposition == "replace":
            # Replace must read every file; an empty listing would wipe the table.
            if not any(True for _ in _files_resource(url, credentials, glob, table)):
                raise ValueError(f"no files match '{glob}' for table '{table}'")
        else:
            listing.apply_hints(incremental=dlt.sources.incremental("modification_date"))

        resource = (listing | read_csv()).with_name(table)
        hints: dict[str, Any] = {"write_disposition": disposition}
        if entry.get("primary_key"):
            hints["primary_key"] = entry["primary_key"]
        resource.apply_hints(**hints)
        resources.append(resource)
    return resources


def _api_source(cfg: PipelineConfig) -> Any:
    try:
        return rest_api_source(cfg.source)
    except Exception as exc:
        # dlt's messages echo the offending values, which may be substituted secrets.
        detail = type(exc).__name__
        if isinstance(exc, DictValidationException):
            detail += f" at '{exc.path}'" + (f" field '{exc.field}'" if exc.field else "")
        raise ValueError(f"invalid api source config ({detail})") from None


def _custom_source(cfg: PipelineConfig) -> Any:
    module = cfg.source.get("module")
    if not isinstance(module, str) or not _MODULE.fullmatch(module):
        raise ValueError("custom source 'module' must match [a-z][a-z0-9_]*")
    qualified = f"custom.{module}"
    try:
        imported = importlib.import_module(qualified)
    except ModuleNotFoundError as exc:
        # Only the module itself being absent counts; a missing import inside it propagates.
        if exc.name != qualified:
            raise
        raise ValueError(f"custom module '{module}' not found") from None
    build = getattr(imported, "build", None)
    if not callable(build):
        raise ValueError(f"custom module '{module}' has no callable 'build'")
    return build(cfg.source, cfg.secrets)


def build_source(cfg: PipelineConfig) -> Any:
    if cfg.type == "csv":
        return _csv_source(cfg)
    if cfg.type == "api":
        return _api_source(cfg)
    if cfg.type == "custom":
        return _custom_source(cfg)
    raise ValueError(f"unknown pipeline type '{cfg.type}'")
