"""JSON schemas for the supported RUBEM configuration file formats."""

from enum import StrEnum


class SchemaFormat(StrEnum):
    """Supported configuration file formats."""

    v1 = "v1"
    legacy = "legacy"


def configuration_schema(schema_format: SchemaFormat = SchemaFormat.v1) -> dict:
    """Return the JSON schema using the field names written in a configuration file."""
    if SchemaFormat(schema_format) is SchemaFormat.legacy:
        from .model_configuration_file import ModelConfigurationFile

        return ModelConfigurationFile.model_json_schema(by_alias=True)

    from .model_configuration_file_v1 import ModelConfigurationFileV1

    return ModelConfigurationFileV1.model_json_schema(by_alias=True)
