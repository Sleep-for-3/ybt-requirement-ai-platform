"""Version and candidate-digest helpers for scenario business/technical mappings (D01)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.services.llm.execution_metadata import stable_hash


BUSINESS_VERSION_FIELDS = (
    "id",
    "project_id",
    "target_field_id",
    "scenario_id",
    "business_definition",
    "source_system_screenshot_required",
    "source_system_change_required",
    "external_data_required",
    "manual_supplement_required",
    "business_owner",
    "business_confirm_status",
    "remarks",
    "ai_generated_content",
    "final_content",
    "confidence_level",
    "open_questions",
)

TECHNICAL_VERSION_FIELDS = (
    "id",
    "project_id",
    "target_field_id",
    "scenario_id",
    "business_mapping_id",
    "source_system_name",
    "source_database_name",
    "source_schema_name",
    "source_table_english_name",
    "source_table_chinese_name",
    "source_field_english_name",
    "source_field_chinese_name",
    "processing_logic",
    "processing_logic_type",
    "tech_owner",
    "tech_confirm_status",
    "remarks",
    "ai_generated_content",
    "final_content",
    "confidence_level",
    "open_questions",
)


def scenario_ai_draft_hash(content: str | None) -> str | None:
    if not content or not content.strip():
        return None
    return stable_hash(content)


def _is_business_record(row: Any) -> bool:
    return hasattr(row, "business_confirm_status")


def scenario_record_version(row: Any) -> str:
    fields = BUSINESS_VERSION_FIELDS if _is_business_record(row) else TECHNICAL_VERSION_FIELDS
    snapshot = {field: getattr(row, field, None) for field in fields}
    return stable_hash(snapshot)


def scenario_conflict_snapshot(row: Any) -> dict[str, Any]:
    fields = BUSINESS_VERSION_FIELDS if _is_business_record(row) else TECHNICAL_VERSION_FIELDS
    snapshot: dict[str, Any] = {field: getattr(row, field, None) for field in fields}
    updated_at = getattr(row, "updated_at", None)
    snapshot["updated_at"] = updated_at.isoformat() if isinstance(updated_at, datetime) else updated_at
    snapshot["record_version"] = scenario_record_version(row)
    snapshot["ai_draft_hash"] = scenario_ai_draft_hash(getattr(row, "ai_generated_content", None))
    return snapshot


def normalize_utc_timestamp(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
