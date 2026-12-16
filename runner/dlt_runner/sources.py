"""Build the dlt source for a pipeline config."""
from typing import Any

import dlt
from dlt.common.configuration.specs import AwsCredentials, AzureCredentialsWithoutDefaults
from dlt.sources.filesystem import filesystem, read_csv

from dlt_runner.config import PipelineConfig


def _require(mapping: dict, key: str, where: str) -> str:
    value = mapping.get(key)
    if not value:
        raise ValueError(f"missing {where} '{key}'")
    return value


def csv_credentials(
    source: dict, secrets: dict[str, str]
) -> AwsCredentials | AzureCredentialsWithoutDefaults | None:
    """Pick credentials from the bucket URL scheme; local paths need none."""
    url = _require(source, "bucket_url", "source key")
    if url.startswith("s3://"):
        return AwsCredentials(
            aws_access_key_id=_require(secrets, "aws_access_key_id", "secret"),
            aws_secret_access_key=_require(secrets, "aws_secret_access_key", "secret"),
            region_name=source.get("region_name"),
        )
    if url.startswith(("az://", "abfss://")):
        return AzureCredentialsWithoutDefaults(
            azure_storage_account_name=_require(source, "azure_storage_account_name", "source key"),
            azure_storage_account_key=_require(secrets, "azure_storage_account_key", "secret"),
        )
    return None


def _csv_source(cfg: PipelineConfig) -> list:
    url = _require(cfg.source, "bucket_url", "source key")
    credentials = csv_credentials(cfg.source, cfg.secrets)
    creds_kwargs = {} if credentials is None else {"credentials": credentials}
    resources = []
    for entry in cfg.source["files"]:
        table, glob = entry["table"], entry["glob"]
        disposition = entry["write_disposition"]

        def files():
            # The name gives each table its own incremental state.
            return filesystem(
                bucket_url=url, file_glob=glob, **creds_kwargs
            ).with_name(f"{table}_files")

        if disposition == "replace":
            # Replace must read every file; an empty listing would wipe the table.
            if not any(True for _ in files()):
                raise ValueError(f"no files match '{glob}' for table '{table}'")
            listing = files()
        else:
            listing = files()
            listing.apply_hints(incremental=dlt.sources.incremental("modification_date"))

        resource = (listing | read_csv()).with_name(table)
        hints: dict[str, Any] = {"write_disposition": disposition}
        if entry.get("primary_key"):
            hints["primary_key"] = entry["primary_key"]
        resource.apply_hints(**hints)
        resources.append(resource)
    return resources


def build_source(cfg: PipelineConfig) -> Any:
    if cfg.type == "csv":
        return _csv_source(cfg)
    raise ValueError(f"unknown pipeline type '{cfg.type}'")
