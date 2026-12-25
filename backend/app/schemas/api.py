from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator, model_serializer
from app.services.mapping.scenario_versioning import scenario_ai_draft_hash, scenario_record_version


class OrmModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ExecutionAwareOrmModel(OrmModel):
    execution_metadata: dict[str, Any] | None = None

    @model_serializer(mode="wrap")
    def _serialize_execution_metadata(self, handler):
        payload = handler(self)
        if self.execution_metadata is None:
            payload.pop("execution_metadata", None)
        return payload


class ProjectCreate(BaseModel):
    name: str
    bank_name: str | None = None
    description: str | None = None
    institution_id: int | None = None
    client_request_id: str | None = Field(default=None, min_length=16, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    project_status: str = "active"
    confidentiality_level: str = "internal"
    governance_workflow_enabled: bool = False


class ProjectRead(OrmModel):
    id: int
    name: str
    bank_name: str | None
    description: str | None
    institution_id: int | None = None
    project_status: str = "active"
    project_owner_id: int | None = None
    confidentiality_level: str = "internal"
    governance_workflow_enabled: bool = False
    created_at: datetime
    updated_at: datetime


class TargetTableCreate(BaseModel):
    project_id: int
    table_code: str
    table_name: str
    description: str | None = None


class TargetTableRead(OrmModel):
    id: int
    project_id: int
    table_code: str
    table_name: str
    description: str | None


class TargetFieldCreate(BaseModel):
    project_id: int
    target_table_id: int
    field_code: str
    field_name: str
    field_type: str | None = None
    required_flag: bool = False
    field_definition: str | None = None
    regulatory_description: str | None = None
    data_category: str | None = None
    data_format: str | None = None
    regulatory_original_definition: str | None = None
    regulatory_refined_definition: str | None = None
    report_name: str | None = None
    report_field_name: str | None = None
    east_definition: str | None = None
    internal_definition: str | None = None
    remarks: str | None = None


class TargetFieldRead(OrmModel):
    id: int
    project_id: int
    target_table_id: int
    field_code: str
    field_name: str
    field_type: str | None
    required_flag: bool
    field_definition: str | None
    regulatory_description: str | None
    data_category: str | None
    data_format: str | None
    regulatory_original_definition: str | None
    regulatory_refined_definition: str | None
    report_name: str | None
    report_field_name: str | None
    east_definition: str | None
    internal_definition: str | None
    remarks: str | None
    created_at: datetime
    updated_at: datetime


class KnowledgeDocumentRead(OrmModel):
    id: int
    project_id: int
    file_name: str
    file_type: str
    source_type: str
    created_at: datetime


class KnowledgeChunkRead(OrmModel):
    id: int
    document_id: int
    project_id: int
    chunk_index: int
    content: str
    metadata_json: dict[str, Any]
    embedding_id: str | None
    created_at: datetime


class SqlParseResultRead(OrmModel):
    id: int
    sql_file_id: int
    project_id: int
    parsed_success: bool
    source_tables_json: list[Any]
    selected_fields_json: list[Any]
    joins_json: list[Any]
    where_conditions_json: list[Any]
    error_message: str | None
    created_at: datetime


class SqlFileRead(OrmModel):
    id: int
    project_id: int
    file_name: str
    raw_sql: str
    created_at: datetime
    parse_result: SqlParseResultRead | None = None


class RetrievalSearchRequest(BaseModel):
    project_id: int
    query: str
    top_k: int = Field(default=10, ge=1, le=50)
    filters: dict[str, Any] = Field(default_factory=dict)


class RetrievalSource(BaseModel):
    document_id: int
    file_name: str
    source_type: str
    chunk_index: int


class RetrievalResult(BaseModel):
    content: str
    score: float
    source: RetrievalSource


class RetrievalSearchResponse(BaseModel):
    results: list[RetrievalResult]


class FieldAnalysisTaskRead(OrmModel):
    id: int
    project_id: int
    target_field_id: int
    status: str
    task_type: str
    created_by: int | None
    created_at: datetime
    updated_at: datetime
    error_message: str | None


class EvidenceReferenceRead(OrmModel):
    id: int
    draft_id: int
    evidence_type: str
    source_id: int
    source_name: str
    location_text: str
    quoted_content: str
    created_at: datetime


class FieldMappingDraftRead(OrmModel):
    id: int
    task_id: int
    project_id: int
    target_field_id: int
    business_to_mart_rule: str | None
    mart_to_ybt_rule: str | None
    source_system_candidates_json: list[Any]
    source_table_candidates_json: list[Any]
    source_field_candidates_json: list[Any]
    east_reference_summary: str | None
    sql_reference_summary: str | None
    validation_notes: str | None
    confidence_level: str
    review_status: str
    final_content: str | None
    risk_points_json: list[Any]
    questions_for_human_json: list[Any]
    template_reference_summary: str | None = None
    db_query_summary: str | None = None
    data_quality_notes: str | None = None
    evidence_completeness: str = "medium"
    created_at: datetime
    updated_at: datetime
    evidences: list[EvidenceReferenceRead] = Field(default_factory=list)


class GenerateMappingRequest(BaseModel):
    include_template: bool = True
    include_documents: bool = True
    include_sql_parse_results: bool = True
    include_nl_task_results: bool = True


class GenerateMappingResponse(BaseModel):
    task: FieldAnalysisTaskRead
    draft: FieldMappingDraftRead


class ReviewDraftRequest(BaseModel):
    review_status: str
    final_content: str | None = None


class DbProfileTaskCreate(BaseModel):
    project_id: int
    target_field_id: int | None = None
    connection_name: str | None = None
    table_name: str | None = None
    field_name: str | None = None


class DbProfileTaskRead(OrmModel):
    id: int
    project_id: int
    target_field_id: int | None
    status: str
    connection_name: str | None
    table_name: str | None
    field_name: str | None
    profile_result_json: dict[str, Any]
    error_message: str | None
    created_at: datetime
    updated_at: datetime


class TemplatePreviewItem(BaseModel):
    sheet_name: str
    table_code: str | None
    table_name: str | None
    field_count: int


class TemplateUploadResponse(BaseModel):
    template_id: int
    version_id: int | None = None
    version_no: int | None = None
    file_name: str
    parse_status: str
    sheet_count: int
    table_count: int
    field_count: int
    warnings: list[str]
    parse_report: dict[str, Any] | None = None
    preview: list[TemplatePreviewItem]


class TemplateDocumentRead(OrmModel):
    id: int
    project_id: int
    file_name: str
    file_type: str
    sheet_names_json: list[Any]
    parse_status: str
    error_message: str | None
    template_code: str | None = None
    display_name: str | None = None
    current_version_id: int | None = None
    created_at: datetime
    updated_at: datetime


class TemplateParseResultRead(OrmModel):
    id: int
    template_document_id: int
    template_version_id: int | None = None
    project_id: int
    sheet_name: str
    table_code: str | None
    table_name: str | None
    field_count: int
    raw_header_json: list[Any]
    parsed_rows_json: list[Any]
    warnings_json: list[Any]
    created_at: datetime
    updated_at: datetime


class TemplateApplyResponse(BaseModel):
    template_id: int
    created_tables: int
    updated_tables: int
    created_fields: int
    updated_fields: int
    created_mart_tables: int = 0
    created_mart_fields: int = 0
    created_mart_mappings: int = 0
    skipped_rows: int
    warnings: list[str]
    template_version_id: int | None = None
    application_id: int | None = None
    change_set: list[dict[str, Any]] = Field(default_factory=list)


class TemplateVersionRead(OrmModel):
    id: int
    template_document_id: int
    project_id: int
    version_no: int
    regulatory_version: str | None = None
    release_batch: str | None = None
    template_code: str
    publisher: str | None = None
    published_at: datetime | None = None
    effective_at: datetime | None = None
    expires_at: datetime | None = None
    status: str
    replaces_version_id: int | None = None
    change_note: str | None = None
    file_name: str
    file_type: str
    file_hash: str
    sheet_names_json: list[Any]
    parsed_snapshot_json: list[Any]
    parse_report_json: dict[str, Any] | None = None
    parse_status: str
    error_message: str | None = None
    uploaded_by: str | None = None
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    activated_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ProjectStatusUpdate(BaseModel):
    project_status: Literal["active", "suspended"]


class DataSourceCreate(BaseModel):
    name: str
    display_name: str | None = None
    description: str | None = None
    db_type: str
    host: str | None = None
    port: int | None = None
    database_name: str | None = None
    service_name: str | None = None
    schema_name: str | None = None
    username: str | None = None
    password: str | None = None
    connection_params_json: dict[str, Any] = Field(default_factory=dict)
    readonly_flag: bool = True
    enabled: bool = True


class DataSourceUpdate(BaseModel):
    display_name: str | None = None
    description: str | None = None
    db_type: str | None = None
    host: str | None = None
    port: int | None = None
    database_name: str | None = None
    service_name: str | None = None
    schema_name: str | None = None
    username: str | None = None
    password: str | None = None
    connection_params_json: dict[str, Any] | None = None
    readonly_flag: bool | None = None
    enabled: bool | None = None


class DataSourceRead(OrmModel):
    id: int
    project_id: int
    name: str
    display_name: str | None
    description: str | None
    db_type: str
    host: str | None
    port: int | None
    database_name: str | None
    service_name: str | None
    schema_name: str | None
    username: str | None
    connection_params_json: dict[str, Any]
    readonly_flag: bool
    enabled: bool
    password_configured: bool
    last_test_status: str | None
    last_test_message: str | None
    last_test_at: datetime | None
    last_database_version: str | None
    last_discovered_schemas_json: list[str]
    created_at: datetime
    updated_at: datetime

    @field_validator("connection_params_json", mode="before")
    @classmethod
    def redact_connection_params(cls, value: Any) -> dict[str, Any]:
        return _redact_connection_params(value if isinstance(value, dict) else {})


class DataSourceTestResponse(BaseModel):
    status: str
    message: str
    error_code: str | None = None
    driver: str | None = None
    database_version: str | None = None
    schemas: list[str] = Field(default_factory=list)
    readonly_validation: str | None = None
    steps: list[dict[str, str]] = Field(default_factory=list)


class SafeSqlRequest(BaseModel):
    sql: str
    max_rows: int = 100


class SafeSqlResponse(BaseModel):
    status: str
    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0
    execution_time_ms: int = 0
    warnings: list[str] = Field(default_factory=list)
    sanitized_sql: str | None = None
    reject_reason: str | None = None
    error_message: str | None = None


class NaturalLanguageTaskCreate(BaseModel):
    project_id: int
    text: str


class NaturalLanguageTaskCreateResponse(BaseModel):
    task_id: int
    status: str
    datasource_name: str | None = None
    intent: str | None = None
    extracted_table_name: str | None = None
    extracted_field_name: str | None = None
    message: str
    available_datasources: list[str] = Field(default_factory=list)


class NaturalLanguageTaskRead(OrmModel):
    id: int
    project_id: int
    raw_text: str
    datasource_id: int | None
    datasource_name: str | None
    intent: str | None
    status: str
    extracted_table_name: str | None
    extracted_field_name: str | None
    generated_sql_json: list[Any]
    result_summary_json: dict[str, Any]
    error_message: str | None
    created_at: datetime
    updated_at: datetime
    created_by: int | None


class BusinessSystemCreate(BaseModel):
    system_code: str
    system_name: str
    description: str | None = None
    owner_department: str | None = None
    enabled: bool = True


class BusinessSystemUpdate(BaseModel):
    system_code: str | None = None
    system_name: str | None = None
    description: str | None = None
    owner_department: str | None = None
    enabled: bool | None = None


class BusinessSystemRead(OrmModel):
    id: int
    project_id: int
    system_code: str
    system_name: str
    description: str | None
    owner_department: str | None
    enabled: bool
    created_at: datetime
    updated_at: datetime


class SourceTableCreate(BaseModel):
    table_code: str
    table_name: str
    table_comment: str | None = None
    datasource_id: int | None = None
    database_name: str | None = None
    schema_name: str | None = None
    physical_table_name: str | None = None
    description: str | None = None


class SourceTableUpdate(BaseModel):
    table_code: str | None = None
    table_name: str | None = None
    table_comment: str | None = None
    datasource_id: int | None = None
    database_name: str | None = None
    schema_name: str | None = None
    physical_table_name: str | None = None
    description: str | None = None


class SourceTableRead(OrmModel):
    id: int
    project_id: int
    business_system_id: int
    table_code: str
    table_name: str
    table_comment: str | None
    datasource_id: int | None
    database_name: str | None
    schema_name: str | None
    physical_table_name: str | None
    description: str | None
    created_at: datetime
    updated_at: datetime


class SourceFieldCreate(BaseModel):
    field_code: str
    field_name: str
    field_type: str | None = None
    field_comment: str | None = None
    physical_column_name: str | None = None
    description: str | None = None


class SourceFieldUpdate(BaseModel):
    field_code: str | None = None
    field_name: str | None = None
    field_type: str | None = None
    field_comment: str | None = None
    physical_column_name: str | None = None
    description: str | None = None


class SourceFieldRead(OrmModel):
    id: int
    project_id: int
    source_table_id: int
    field_code: str
    field_name: str
    field_type: str | None
    field_comment: str | None
    physical_column_name: str | None
    description: str | None
    created_at: datetime
    updated_at: datetime


class MartTableCreate(BaseModel):
    table_code: str
    table_name: str
    subject_area: str | None = None
    table_comment: str | None = None
    datasource_id: int | None = None
    database_name: str | None = None
    schema_name: str | None = None
    physical_table_name: str | None = None
    is_existing: bool = True
    description: str | None = None


class MartTableUpdate(BaseModel):
    table_code: str | None = None
    table_name: str | None = None
    subject_area: str | None = None
    table_comment: str | None = None
    datasource_id: int | None = None
    database_name: str | None = None
    schema_name: str | None = None
    physical_table_name: str | None = None
    is_existing: bool | None = None
    description: str | None = None


class MartTableRead(OrmModel):
    id: int
    project_id: int
    table_code: str
    table_name: str
    subject_area: str | None
    table_comment: str | None
    datasource_id: int | None
    schema_name: str | None
    physical_table_name: str | None
    is_existing: bool
    description: str | None
    created_at: datetime
    updated_at: datetime


class MartFieldCreate(BaseModel):
    field_code: str
    field_name: str
    field_type: str | None = None
    field_comment: str | None = None
    physical_column_name: str | None = None
    is_existing: bool = True
    description: str | None = None


class MartFieldUpdate(BaseModel):
    field_code: str | None = None
    field_name: str | None = None
    field_type: str | None = None
    field_comment: str | None = None
    physical_column_name: str | None = None
    is_existing: bool | None = None
    description: str | None = None


class MartFieldRead(OrmModel):
    id: int
    project_id: int
    mart_table_id: int
    field_code: str
    field_name: str
    field_type: str | None
    field_comment: str | None
    physical_column_name: str | None
    is_existing: bool
    description: str | None
    created_at: datetime
    updated_at: datetime


class SourceToMartMappingCreate(BaseModel):
    mapping_name: str | None = None
    source_system_summary: str | None = None
    source_tables_summary: str | None = None
    source_fields_summary: str | None = None
    business_rule: str | None = None
    filter_condition: str | None = None
    join_condition: str | None = None
    priority_rule: str | None = None
    merge_rule: str | None = None
    code_mapping_rule: str | None = None
    null_handling_rule: str | None = None
    exception_rule: str | None = None
    quality_check_rule: str | None = None
    open_questions: str | None = None
    final_content: str | None = None
    confidence_level: str = "medium"
    created_by: str | None = None


class SourceToMartMappingUpdate(BaseModel):
    mapping_name: str | None = None
    mapping_status: str | None = None
    source_system_summary: str | None = None
    source_tables_summary: str | None = None
    source_fields_summary: str | None = None
    business_rule: str | None = None
    filter_condition: str | None = None
    join_condition: str | None = None
    priority_rule: str | None = None
    merge_rule: str | None = None
    code_mapping_rule: str | None = None
    null_handling_rule: str | None = None
    exception_rule: str | None = None
    quality_check_rule: str | None = None
    open_questions: str | None = None
    ai_generated_content: str | None = None
    final_content: str | None = None
    confidence_level: str | None = None


class SourceToMartMappingRead(ExecutionAwareOrmModel):
    id: int
    project_id: int
    mart_field_id: int
    mapping_name: str | None
    mapping_status: str
    source_system_summary: str | None
    source_tables_summary: str | None
    source_fields_summary: str | None
    business_rule: str | None
    filter_condition: str | None
    join_condition: str | None
    priority_rule: str | None
    merge_rule: str | None
    code_mapping_rule: str | None
    null_handling_rule: str | None
    exception_rule: str | None
    quality_check_rule: str | None
    open_questions: str | None
    ai_generated_content: str | None
    final_content: str | None
    confidence_level: str
    created_at: datetime
    updated_at: datetime
    created_by: str | None
    reviewed_by: str | None
    reviewed_at: datetime | None
    lineage_status: str
    lineage_last_verified_at: datetime | None
    lineage_change_set_id: int | None


class MartToYbtMappingCreate(BaseModel):
    mart_field_id: int | None = None
    mapping_name: str | None = None
    mart_table_summary: str | None = None
    mart_field_summary: str | None = None
    business_rule: str | None = None
    filter_condition: str | None = None
    join_condition: str | None = None
    code_mapping_rule: str | None = None
    null_handling_rule: str | None = None
    reporting_condition: str | None = None
    validation_rule: str | None = None
    open_questions: str | None = None
    final_content: str | None = None
    confidence_level: str = "medium"
    created_by: str | None = None


class MartToYbtMappingUpdate(BaseModel):
    mart_field_id: int | None = None
    mapping_name: str | None = None
    mapping_status: str | None = None
    mart_table_summary: str | None = None
    mart_field_summary: str | None = None
    business_rule: str | None = None
    filter_condition: str | None = None
    join_condition: str | None = None
    code_mapping_rule: str | None = None
    null_handling_rule: str | None = None
    reporting_condition: str | None = None
    validation_rule: str | None = None
    open_questions: str | None = None
    ai_generated_content: str | None = None
    final_content: str | None = None
    confidence_level: str | None = None


class MartToYbtMappingRead(ExecutionAwareOrmModel):
    id: int
    project_id: int
    target_field_id: int
    mart_field_id: int | None
    mapping_name: str | None
    mapping_status: str
    mart_table_summary: str | None
    mart_field_summary: str | None
    business_rule: str | None
    filter_condition: str | None
    join_condition: str | None
    code_mapping_rule: str | None
    null_handling_rule: str | None
    reporting_condition: str | None
    validation_rule: str | None
    open_questions: str | None
    ai_generated_content: str | None
    final_content: str | None
    confidence_level: str
    created_at: datetime
    updated_at: datetime
    created_by: str | None
    reviewed_by: str | None
    reviewed_at: datetime | None
    lineage_status: str
    lineage_last_verified_at: datetime | None
    lineage_change_set_id: int | None


class MappingEvidenceCreate(BaseModel):
    evidence_type: str
    evidence_id: int | None = None
    source_name: str
    location_text: str | None = None
    quoted_content: str | None = None
    evidence_summary: str | None = None


class MappingEvidenceRead(OrmModel):
    id: int
    project_id: int
    mapping_type: str
    mapping_id: int
    evidence_type: str
    evidence_id: int | None
    source_name: str
    location_text: str | None
    quoted_content: str | None
    evidence_summary: str | None
    created_at: datetime


class MappingReviewRequest(BaseModel):
    reviewed_by: str | None = None
    final_content: str | None = None
    change_note: str | None = None


class MappingVersionCreate(BaseModel):
    content_snapshot: str | None = None
    change_note: str | None = None
    created_by: str | None = None


class MappingVersionRead(OrmModel):
    id: int
    project_id: int
    mapping_type: str
    mapping_id: int
    version_no: int
    content_snapshot: str
    change_note: str | None
    created_at: datetime
    created_by: str | None


class MappingDocumentExportRead(BaseModel):
    format: str
    scope: str
    scope_id: int
    file_name: str
    content: str


class ProductScenarioCreate(BaseModel):
    scenario_code: str
    scenario_name: str
    scenario_type: str | None = None
    description: str | None = None
    business_owner: str | None = None
    tech_owner: str | None = None
    enabled: bool = True
    sort_order: int = 0


class ProductScenarioUpdate(BaseModel):
    scenario_code: str | None = None
    scenario_name: str | None = None
    scenario_type: str | None = None
    description: str | None = None
    business_owner: str | None = None
    tech_owner: str | None = None
    enabled: bool | None = None
    sort_order: int | None = None


class ProductScenarioRead(OrmModel):
    id: int
    project_id: int
    scenario_code: str
    scenario_name: str
    scenario_type: str | None
    description: str | None
    business_owner: str | None
    tech_owner: str | None
    enabled: bool
    sort_order: int
    created_at: datetime
    updated_at: datetime


def _redact_connection_params(value: dict[str, Any]) -> dict[str, Any]:
    secret_fragments = ("password", "passwd", "pwd", "secret", "token", "credential", "api_key", "access_key")
    redacted: dict[str, Any] = {}
    for key, item in value.items():
        normalized_key = str(key).lower()
        if normalized_key == "sqlalchemy_url" or any(fragment in normalized_key for fragment in secret_fragments):
            continue
        if isinstance(item, dict):
            redacted[key] = _redact_connection_params(item)
        elif isinstance(item, list):
            redacted[key] = [_redact_connection_params(entry) if isinstance(entry, dict) else entry for entry in item]
        else:
            redacted[key] = item
    return redacted


class ScenarioBusinessMappingCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    business_definition: str | None = None
    source_system_screenshot_required: bool = False
    source_system_change_required: bool = False
    external_data_required: bool = False
    manual_supplement_required: bool = False
    business_owner: str | None = None
    remarks: str | None = None
    ai_generated_content: str | None = None
    final_content: str | None = None
    confidence_level: str = "medium"
    open_questions: str | None = None
    created_by: str | None = None


class ScenarioBusinessMappingUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    business_definition: str | None = None
    source_system_screenshot_required: bool | None = None
    source_system_change_required: bool | None = None
    external_data_required: bool | None = None
    manual_supplement_required: bool | None = None
    business_owner: str | None = None
    remarks: str | None = None
    ai_generated_content: str | None = None
    final_content: str | None = None
    confidence_level: str | None = None
    open_questions: str | None = None
    expected_record_version: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    expected_updated_at: datetime | None = None


class ScenarioBusinessMappingRead(ExecutionAwareOrmModel):
    id: int
    project_id: int
    target_field_id: int
    scenario_id: int
    business_definition: str | None
    source_system_screenshot_required: bool
    source_system_change_required: bool
    external_data_required: bool
    manual_supplement_required: bool
    business_owner: str | None
    business_confirm_status: str
    business_confirm_at: datetime | None
    remarks: str | None
    ai_generated_content: str | None
    final_content: str | None
    confidence_level: str
    open_questions: str | None
    created_at: datetime
    updated_at: datetime
    created_by: str | None

    @computed_field
    @property
    def record_version(self) -> str:
        return scenario_record_version(self)

    @computed_field
    @property
    def ai_draft_hash(self) -> str | None:
        return scenario_ai_draft_hash(self.ai_generated_content)


class ScenarioTechnicalLineageCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    business_mapping_id: int | None = None
    source_system_name: str | None = None
    source_database_name: str | None = None
    source_schema_name: str | None = None
    source_table_english_name: str | None = None
    source_table_chinese_name: str | None = None
    source_field_english_name: str | None = None
    source_field_chinese_name: str | None = None
    processing_logic: str | None = None
    processing_logic_type: str | None = None
    tech_owner: str | None = None
    remarks: str | None = None
    ai_generated_content: str | None = None
    final_content: str | None = None
    confidence_level: str = "medium"
    open_questions: str | None = None
    created_by: str | None = None


class ScenarioTechnicalLineageUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    business_mapping_id: int | None = None
    source_system_name: str | None = None
    source_database_name: str | None = None
    source_schema_name: str | None = None
    source_table_english_name: str | None = None
    source_table_chinese_name: str | None = None
    source_field_english_name: str | None = None
    source_field_chinese_name: str | None = None
    processing_logic: str | None = None
    processing_logic_type: str | None = None
    tech_owner: str | None = None
    remarks: str | None = None
    ai_generated_content: str | None = None
    final_content: str | None = None
    confidence_level: str | None = None
    open_questions: str | None = None
    expected_record_version: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    expected_updated_at: datetime | None = None


class ScenarioTechnicalLineageRead(ExecutionAwareOrmModel):
    id: int
    project_id: int
    target_field_id: int
    scenario_id: int
    business_mapping_id: int | None
    source_system_name: str | None
    source_database_name: str | None
    source_schema_name: str | None
    source_table_english_name: str | None
    source_table_chinese_name: str | None
    source_field_english_name: str | None
    source_field_chinese_name: str | None
    processing_logic: str | None
    processing_logic_type: str | None
    tech_owner: str | None
    tech_confirm_status: str
    tech_confirm_at: datetime | None
    remarks: str | None
    ai_generated_content: str | None
    final_content: str | None
    confidence_level: str
    open_questions: str | None
    created_at: datetime
    updated_at: datetime
    lineage_status: str
    lineage_last_verified_at: datetime | None
    lineage_change_set_id: int | None
    created_by: str | None

    @computed_field
    @property
    def record_version(self) -> str:
        return scenario_record_version(self)

    @computed_field
    @property
    def ai_draft_hash(self) -> str | None:
        return scenario_ai_draft_hash(self.ai_generated_content)


class ConfirmMappingRequest(BaseModel):
    confirmed_by: str | None = None


class RegulatoryKnowledgeItemCreate(BaseModel):
    knowledge_type: str
    target_table_code: str | None = None
    target_field_code: str | None = None
    target_field_name: str | None = None
    scenario_id: int | None = None
    question_text: str | None = None
    answer_text: str | None = None
    institution_suggestion: str | None = None
    regulatory_reply: str | None = None
    business_explanation: str | None = None
    source_document_name: str | None = None
    source_sheet_name: str | None = None
    source_cell_range: str | None = None
    tags_json: list[Any] = Field(default_factory=list)


class RegulatoryKnowledgeItemRead(OrmModel):
    id: int
    project_id: int
    knowledge_type: str
    target_table_code: str | None
    target_field_code: str | None
    target_field_name: str | None
    scenario_id: int | None
    question_text: str | None
    answer_text: str | None
    institution_suggestion: str | None
    regulatory_reply: str | None
    business_explanation: str | None
    source_document_name: str | None
    source_sheet_name: str | None
    source_cell_range: str | None
    tags_json: list[Any]
    created_at: datetime
    updated_at: datetime


class KnowledgeSearchRequest(BaseModel):
    target_table_code: str | None = None
    target_field_code: str | None = None
    target_field_name: str | None = None
    scenario_id: int | None = None
    knowledge_type: str | None = None
    query: str | None = None
    top_k: int = Field(default=10, ge=1, le=100)


class ScoredKnowledgeItem(RegulatoryKnowledgeItemRead):
    score: float


class KnowledgeSearchResponse(BaseModel):
    items: list[ScoredKnowledgeItem]


class TraceabilityTemplateDocumentRead(OrmModel):
    id: int
    project_id: int
    file_name: str
    parse_status: str
    sheet_names_json: list[Any]
    detected_scenarios_json: list[Any]
    parse_summary_json: dict[str, Any]
    warnings_json: list[Any]
    error_message: str | None
    created_at: datetime
    updated_at: datetime


class TraceabilityTemplateParseResultRead(OrmModel):
    id: int
    project_id: int
    template_document_id: int
    sheet_name: str
    header_start_row: int
    header_end_row: int
    fixed_columns_json: list[Any]
    scenario_groups_json: list[Any]
    parsed_rows_json: list[Any]
    warnings_json: list[Any]
    created_at: datetime
    updated_at: datetime


class TraceabilityTemplateUploadResponse(BaseModel):
    template_id: int
    file_name: str
    parse_status: str
    sheet_count: int
    row_count: int
    detected_scenarios: list[dict[str, str]]
    warnings: list[str]
    parse_report: dict[str, Any] | None = None


class TraceabilityTemplatePreviewResponse(BaseModel):
    document: TraceabilityTemplateDocumentRead
    results: list[TraceabilityTemplateParseResultRead]


class TraceabilityTemplateApplyResponse(BaseModel):
    template_id: int
    created_tables: int = 0
    created_fields: int = 0
    updated_fields: int = 0
    created_scenarios: int = 0
    updated_scenarios: int = 0
    created_business_mappings: int = 0
    updated_business_mappings: int = 0
    created_technical_lineages: int = 0
    updated_technical_lineages: int = 0
    created_knowledge_items: int = 0
    skipped_rows: int = 0
    warnings: list[str] = Field(default_factory=list)


class CandidateSourceRecommendationRead(OrmModel):
    id: int
    project_id: int
    target_field_id: int
    scenario_id: int
    recommended_source_system: str | None
    recommended_database_name: str | None
    recommended_schema_name: str | None
    recommended_table_name: str | None
    recommended_table_comment: str | None
    recommended_field_name: str | None
    recommended_field_comment: str | None
    recommended_processing_logic: str | None
    recommend_reason: str
    evidence_summary: str
    confidence_level: str
    score: float
    selected_flag: bool
    catalog_column_id: int | None
    datasource_id: int | None
    data_type: str | None
    nullable: bool | None
    profile_status: str | None
    retrieval_log_id: int | None
    knowledge_unit_ids_json: list[Any]
    citation_summary_json: list[Any]
    recommendation_basis: str | None
    created_at: datetime
    updated_at: datetime


class SourceRecommendationResponse(BaseModel):
    recommendations: list[CandidateSourceRecommendationRead]
    execution_metadata: dict[str, Any] = Field(default_factory=dict)


class SourceRecommendationSelectionResponse(BaseModel):
    recommendation: CandidateSourceRecommendationRead
    lineage: ScenarioTechnicalLineageRead
