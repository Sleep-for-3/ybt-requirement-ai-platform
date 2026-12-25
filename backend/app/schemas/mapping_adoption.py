from pydantic import BaseModel, ConfigDict, Field


class MappingDraftAdoption(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_draft_hash: str = Field(pattern=r"^[0-9a-f]{64}$")


class ScenarioDraftAdoption(MappingDraftAdoption):
    expected_record_version: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
