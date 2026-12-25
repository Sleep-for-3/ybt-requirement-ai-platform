/**
 * 前端领域类型定义，与后端 Pydantic Schema 对应。
 * 通过 lib/api.ts 重导出，页面可继续 `import { X } from "@/lib/api"`。
 */

export type Project = {
  id: number;
  name: string;
  bank_name?: string | null;
  description?: string | null;
  institution_id?: number | null;
  project_status?: "active" | "suspended" | string;
};

export type ReadinessBlocker = { code:string;message:string;dimension:string;severity:"critical"|"warning" };
export type ReadinessDimension = { status:"ready"|"partial"|"blocked"|"not_started";score:number;completed_count:number;required_count:number;blocking_reasons:ReadinessBlocker[];recommended_actions:string[];links:string[] };
export type ProjectReadiness = { project_id:number;overall_status:"ready"|"partial"|"blocked"|"not_started";score:number;scoring_method:string;critical_blockers:ReadinessBlocker[];dimensions:Record<string,ReadinessDimension> };
export type OnboardingStep = { step:number;key:string;title:string;status:"completed"|"in_progress"|"blocked"|"not_started";blocking_reasons:ReadinessBlocker[];next_action?:string|null;links:string[];skippable:boolean };
export type ProjectOnboarding = { project_id:number;overall_status:string;steps:OnboardingStep[] };
export type UatCase = { id:number;project_id:number;uat_suite_id:number;case_code:string;case_name:string;description?:string|null;case_category:string;precondition_json:Record<string,unknown>;input_requirement_json:Record<string,unknown>;expected_result_json:Record<string,unknown>;execution_mode:"automatic"|"manual"|"hybrid";severity:string;enabled:boolean;display_order:number };
export type UatSuite = { id:number;institution_id?:number|null;project_id:number;suite_name:string;suite_type:string;description?:string|null;enabled:boolean;is_system:boolean;cases:UatCase[] };
export type UatCaseResult = { id:number;project_id:number;uat_run_id:number;uat_case_id:number;status:string;actual_result_json:Record<string,unknown>;expected_result_json:Record<string,unknown>;evidence_json:Record<string,unknown>;error_message?:string|null;duration_ms?:number|null;executed_at?:string|null;case:UatCase };
export type UatRun = { id:number;institution_id?:number|null;project_id:number;uat_suite_id:number;run_name:string;run_no:number;status:string;environment_name:string;application_version?:string|null;git_commit_sha?:string|null;started_at?:string|null;completed_at?:string|null;summary_json:Record<string,number>;background_job_id?:number|null;results:UatCaseResult[] };
export type UatFinding = { id:number;project_id:number;uat_run_id:number;uat_case_result_id?:number|null;finding_no:number;finding_type:string;severity:string;title:string;description:string;reproduction_steps?:string|null;expected_behavior?:string|null;actual_behavior?:string|null;status:string;assigned_role?:string|null;assigned_user_id?:number|null;resolution_text?:string|null;resolved_at?:string|null;verified_at?:string|null };
export type UatSignoff = { id:number;project_id:number;uat_run_id:number;signoff_role:string;signoff_status:string;comment?:string|null;signed_by?:number|null;signed_at:string };
export type UatPackItem = { id:number;relative_path:string;original_file_name:string;material_type:string;content_hash:string;byte_size:number };
export type UatPack = { id:number;project_id:number;pack_name:string;status:string;manifest_json:{file_count?:number;total_bytes?:number};validation_json:{valid?:boolean;missing_material_types?:string[]};items:UatPackItem[] };

export type TargetTable = {
  id: number;
  project_id: number;
  table_code: string;
  table_name: string;
  description?: string | null;
};

export type TargetField = {
  id: number;
  project_id: number;
  target_table_id: number;
  field_code: string;
  field_name: string;
  field_type?: string | null;
  required_flag: boolean;
  field_definition?: string | null;
  regulatory_description?: string | null;
  data_category?: string | null;
  data_format?: string | null;
  regulatory_original_definition?: string | null;
  regulatory_refined_definition?: string | null;
  report_name?: string | null;
  report_field_name?: string | null;
  east_definition?: string | null;
  internal_definition?: string | null;
  remarks?: string | null;
};

export type ProductScenario = {
  id: number;
  project_id: number;
  scenario_code: string;
  scenario_name: string;
  scenario_type?: string | null;
  description?: string | null;
  business_owner?: string | null;
  tech_owner?: string | null;
  enabled: boolean;
  sort_order: number;
};

export type ScenarioBusinessMapping = {
  id: number;
  project_id: number;
  target_field_id: number;
  scenario_id: number;
  business_definition?: string | null;
  source_system_screenshot_required: boolean;
  source_system_change_required: boolean;
  external_data_required: boolean;
  manual_supplement_required: boolean;
  business_owner?: string | null;
  business_confirm_status: string;
  remarks?: string | null;
  ai_generated_content?: string | null;
  final_content?: string | null;
  confidence_level: string;
  open_questions?: string | null;
  updated_at?: string;
  record_version?: string;
  ai_draft_hash?: string | null;
};

export type ScenarioTechnicalLineage = {
  id: number;
  project_id: number;
  target_field_id: number;
  scenario_id: number;
  business_mapping_id?: number | null;
  source_system_name?: string | null;
  source_database_name?: string | null;
  source_schema_name?: string | null;
  source_table_english_name?: string | null;
  source_table_chinese_name?: string | null;
  source_field_english_name?: string | null;
  source_field_chinese_name?: string | null;
  processing_logic?: string | null;
  processing_logic_type?: string | null;
  tech_owner?: string | null;
  tech_confirm_status: string;
  remarks?: string | null;
  ai_generated_content?: string | null;
  final_content?: string | null;
  confidence_level: string;
  open_questions?: string | null;
  lineage_status: string;
  lineage_last_verified_at?: string | null;
  lineage_change_set_id?: number | null;
  updated_at?: string;
  record_version?: string;
  ai_draft_hash?: string | null;
};

export type ScriptFile = { id:number;project_id:number;relative_path:string;file_name:string;file_type:string;logical_target_name?:string|null;enabled:boolean;current_version_no:number };
export type ScriptVersion = { id:number;version_no:number;file_hash:string;normalized_hash:string;parse_status:string;dialect?:string|null;warnings:string[];git_commit_sha?:string|null;created_at:string };
export type ScriptDependency = { id:number;child_script_file_id?:number|null;dependency_type:string;call_expression:string;condition_expression?:string|null;source_line_start?:number|null;source_line_end?:number|null;confidence_level:string;warnings:string[] };
export type AssetDisplay = {
  id?: number | null;
  canonical_entity_id?: number | null;
  entity_type?: string | null;
  display_name?: string | null;
  business_name?: string | null;
  comment?: string | null;
  aliases?: string[];
  description?: string | null;
  technical_name?: string | null;
  technical_identifier?: string | null;
  qualified_technical_name?: string | null;
  display_name_source?: string | null;
  label_quality?: string | null;
  layer_code?: string | null;
  layer_name?: string | null;
  system_name?: string | null;
  [key: string]: unknown;
};

export type LineageNodeDisplay = AssetDisplay;
export type LineageNode = { id:number;node_type:string;logical_name:string;database_name?:string|null;schema_name?:string|null;table_name?:string|null;column_name?:string|null;catalog_column_id?:number|null;source_field_id?:number|null;mart_field_id?:number|null;target_field_id?:number|null;unresolved_flag:boolean;metadata:Record<string,unknown>;display?:LineageNodeDisplay|null };
export type LineageEdge = { id:number;source_node_id:number;target_node_id:number;edge_type:string;transformation_type?:string|null;transformation_expression?:string|null;join_condition?:string|null;filter_condition?:string|null;aggregation_rule?:string|null;code_mapping_rule?:string|null;source_line_start?:number|null;source_line_end?:number|null;confidence_level:string;evidence:Record<string,unknown> };
export type LineageTraversal = {
  mode:"bounded_traversal"|"revision_snapshot"|"compatibility_facts";
  root?:{ root_type:string;root_id:number;node_id?:number;node_ids?:number[] } | null;
  direction:string;
  depth:number;
  depth_reached:number;
  view:"business"|"technical";
  direction_applied:boolean;
  depth_applied:boolean;
  returned_node_count:number;
  returned_edge_count:number;
  node_budget:number;
  edge_budget:number;
  truncated:boolean;
  truncation_reason?:string | null;
  layer_filtered_node_count:number;
  dangling_edge_count:number;
};
export type LineageGraph = { nodes:LineageNode[];edges:LineageEdge[];direction:string;depth:number;view?:"business"|"technical";traversal?:LineageTraversal;truncated:boolean };
// Phase D 端到端路径契约（GET /projects/{id}/lineage/path）。图形、表格和导出必须
// 消费同一份响应，避免页面各自拼接标签或实体。
export type LineagePathNode = {
  id:string;
  entity_type:string;
  canonical_entity_id?:number|null;
  node_type:string;
  display:AssetDisplay;
  current_display?:AssetDisplay|null;
  layer_code:string;
  layer_name:string;
  technical_identifier?:string|null;
  unresolved_flag:boolean;
  resolution_status:string;
  lineage_node_ids?:number[];
  revision_node_keys?:string[];
  script_file_version_ids?:number[];
  metadata?:Record<string,unknown>;
};
export type LineagePathEdge = {
  id:string;
  source_node_id:string;
  target_node_id:string;
  edge_type:string;
  relation_source:string;
  mapping_type?:string|null;
  mapping_id?:number|null;
  transformation_type?:string|null;
  transformation_expression?:string|null;
  join_condition?:string|null;
  filter_condition?:string|null;
  aggregation_rule?:string|null;
  code_mapping_rule?:string|null;
  source_line_start?:number|null;
  source_line_end?:number|null;
  confidence_level:string;
  verification_status:string;
  evidence_refs?:Record<string,unknown>[];
  rules?:Record<string,unknown>;
};
export type LineageResolvedPath = {
  path_id:string;
  root_node_id:string;
  terminal_node_id:string;
  direction:string;
  node_ids:string[];
  edge_ids:string[];
  complete:boolean;
  confidence:string;
  unresolved_node_ids?:string[];
  evidence_refs?:Record<string,unknown>[];
};
export type LineageGapRecommendation = {
  gap_type:string;
  problem_statement:string;
  recommended_change:string;
  alternative_options?:string[];
  rationale:string;
  evidence_refs?:Record<string,unknown>[];
  affected_assets?:unknown[];
  estimated_impact:string;
  confidence_level:string;
  approval_status:string;
};
export type LineagePathResponse = {
  project_id:number;
  root:{ entity_type:string; entity_id:number; node_id:string; display:AssetDisplay };
  revision_id?:number|null;
  revision_no?:number|null;
  as_of?:string|null;
  direction:string;
  depth:number;
  view:string;
  nodes:LineagePathNode[];
  edges:LineagePathEdge[];
  paths:LineageResolvedPath[];
  unresolved_nodes?:LineagePathNode[];
  gap_recommendations?:LineageGapRecommendation[];
  truncated:boolean;
  warnings?:string[];
  confidence:string;
  evidence_refs?:Record<string,unknown>[];
};
export type ScriptChange = { id:number;script_file_id:number;from_version_id?:number|null;to_version_id?:number|null;change_type:string;status:string;summary:Record<string,unknown>;severity:string;impact_id?:number|null;created_at:string };
export type ChangeSetDetail = {
  id:number;
  project_id:number;
  script_file_id:number;
  from_version_id?:number|null;
  to_version_id?:number|null;
  from_version_no?:number|null;
  to_version_no?:number|null;
  change_type:string;
  status:string;
  summary:Record<string,unknown>;
  items:Array<{
    id:number;
    change_category:string;
    entity_type:string;
    old_value:Record<string,unknown>;
    new_value:Record<string,unknown>;
    severity:string;
  }>;
  impact?:{id:number;project_id:number;severity:string;status:string}|null;
};
export type ImpactAnalysis = {
  id:number;project_id:number;change_set_id:number;status:string;severity:string;created_at?:string|null;completed_at?:string|null;
  affected_source_field_ids:number[];affected_target_field_ids:number[];affected_mart_field_ids:number[];
  affected_mapping_ids:string[];affected_scenario_mapping_ids:number[];affected_lineage_edge_ids:number[];
  affected_semantic_binding_ids:number[];affected_semantic_concept_ids:number[];affected_semantic_version_ids:number[];
  affected_regulatory_rule_ids:number[];affected_regulatory_knowledge_item_ids:number[];
  affected_requirement_ids:number[];affected_review_task_ids:number[];
  summary:Record<string,unknown>;open_questions:string[];
  impact_scope?:{
    semantic_concepts:Array<{id:number;concept_type:string;concept_code:string;concept_name:string;status:string}>;
    effective_versions:Array<{id:number;semantic_concept_id:number;version_no:number;concept_name:string;effective_from:string;effective_to?:string|null}>;
    requirements:Array<{id:number;target_table_id:number;field_code:string;field_name:string}>;
    regulatory_knowledge_items:Array<{id:number;knowledge_type:string;target_table_code?:string|null;target_field_code?:string|null;source_document_name?:string|null}>;
  };
  workflow?:{id:number;status:string;current_step?:string|null;tasks:Array<{id:number;step_key:string;status:string;assignee_user_id?:number|null;assignee_role?:string|null}>}|null
};

export type ScenarioReviewPackageView = {
  id: number;
  project_id: number;
  target_field_id: number;
  scenario_id: number;
  business_mapping_id: number;
  technical_lineage_id: number;
  status: string;
  current_version_no: number;
  workflow_instance?: {
    id: number;
    status: string;
    current_step?: string | null;
    current_task_id?: number | null;
    current_assignee_user_id?: number | null;
    current_assignee_role?: string | null;
    can_withdraw: boolean;
  } | null;
};

export type CandidateSourceRecommendation = {
  id: number;
  recommended_source_system?: string | null;
  recommended_database_name?: string | null;
  recommended_schema_name?: string | null;
  recommended_table_name?: string | null;
  recommended_table_comment?: string | null;
  recommended_field_name?: string | null;
  recommended_field_comment?: string | null;
  recommended_processing_logic?: string | null;
  recommend_reason: string;
  evidence_summary: string;
  confidence_level: string;
  score: number;
  selected_flag: boolean;
  catalog_column_id?: number | null;
  datasource_id?: number | null;
  data_type?: string | null;
  nullable?: boolean | null;
  profile_status?: string | null;
  retrieval_log_id?: number | null;
  knowledge_unit_ids_json?: number[];
  citation_summary_json?: Array<{ knowledge_unit_id:number; source_file_name:string; source_sheet_name?:string|null; source_cell_range?:string|null }>;
  recommendation_basis?: string | null;
};

export type CatalogSchema = { id:number; datasource_id:number; schema_name:string; schema_comment?:string|null; enabled:boolean };
export type CatalogTable = { id:number; datasource_id:number; database_name?:string|null; schema_name:string; table_name:string; table_comment?:string|null; table_type:string; estimated_row_count?:number|null; primary_key_columns_json:string[]; enabled:boolean };
export type CatalogColumn = { id:number; datasource_id:number; catalog_table_id:number; schema_name:string; table_name:string; column_name:string; column_comment?:string|null; data_type?:string|null; nullable:boolean; ordinal_position:number; is_primary_key:boolean; enabled:boolean };
export type CatalogSearchItem = { catalog_column_id:number; datasource_id:number; datasource_name:string; schema_name:string; table_name:string; table_comment?:string|null; column_name:string; column_comment?:string|null; data_type?:string|null; nullable:boolean; is_primary_key:boolean; score:number; match_reasons:string[]; imported_source_field_id?:number|null; imported_mart_field_id?:number|null };
export type SemanticConceptType = "business_term" | "metric" | "dimension" | "code_set" | "business_rule" | "regulatory_rule";
export type SemanticLifecycleStatus = "draft" | "ai_suggested" | "confirmed" | "rejected" | "deprecated";
export type SemanticBindingEntityType = "target_table" | "target_field" | "mart_table" | "mart_field" | "source_table" | "source_field" | "scenario" | "knowledge_unit" | "source_to_mart_mapping" | "mart_to_ybt_mapping" | "scenario_business_mapping" | "scenario_technical_lineage";
export type SemanticCatalogEffectiveVersion = { id:number;version_no:number;concept_name:string;definition?:string|null;aliases:string[];business_domain?:string|null;owner_department?:string|null;status:"confirmed";source_type:string;source_id?:number|null;confirmed_by?:string|null;confirmed_at?:string|null;effective_from:string;effective_to?:string|null;updated_at:string };
export type SemanticCatalogReviewSummary = { pending:boolean;pending_count:number;task_id?:number|null;status?:string|null;current_step?:string|null };
export type ReadableSemanticAssetReference = { entity_type:SemanticBindingEntityType;restricted:false;entity_id:number;display_name:string;display_code?:string|null;href?:string|null;target_field_id?:number|null;document_id?:number|null };
export type RestrictedSemanticAssetReference = { entity_type:SemanticBindingEntityType;restricted:true };
export type SemanticAssetReference = ReadableSemanticAssetReference | RestrictedSemanticAssetReference;
export type SemanticCatalogItem = { id:number;project_id:number;concept_type:SemanticConceptType;concept_code:string;concept_name:string;status:SemanticLifecycleStatus;business_domain?:string|null;owner_department?:string|null;effective_version?:SemanticCatalogEffectiveVersion|null;related_asset_count:number;related_assets:SemanticAssetReference[];has_relation:boolean;open_question_count:number;review:SemanticCatalogReviewSummary;updated_at:string };
export type SemanticCatalogFacets = { concept_types:Record<string,number>;business_domains:Record<string,number>;owners:Record<string,number>;statuses:Record<string,number> };
export type SemanticCatalogPage = { items:SemanticCatalogItem[];total:number;page:number;page_size:number;as_of:string;mode:"trusted"|"candidate"|"audit";facets:SemanticCatalogFacets };
export type MetadataSyncTask = { id:number; datasource_id:number; status:string; sync_mode:string; started_at?:string|null; finished_at?:string|null; schema_count:number; table_count:number; column_count:number; warnings_json:string[]; error_message?:string|null; created_at?:string; updated_at?:string };
export type MetadataDriftEvent = { id:number; sync_task_id:number; entity_type:"table"|"column"; entity_key:string; change_type:"added"|"removed"|"modified"; schema_name?:string|null; table_name?:string|null; column_name?:string|null; changed_attributes_json:string[]; previous_snapshot_json:Record<string,unknown>; current_snapshot_json:Record<string,unknown>; rename_candidate_key?:string|null; created_at:string };
export type ColumnProfileTask = { id:number; status:string; catalog_column_id:number; profile_result_json:Record<string,unknown>; generated_sql_json:Array<{metric:string;sql:string}>; error_message?:string|null };
export type ColumnProfileSnapshot = { id:number; profile_task_id:number; catalog_column_id:number; profile_date:string; total_count?:number|null; null_rate?:number|null; distinct_count?:number|null; min_value_text?:string|null; max_value_text?:string|null; min_length?:number|null; max_length?:number|null; average_length?:number|null; top_values_json:unknown[]; warnings_json:unknown[] };
export type KnowledgeRagDocument = { id:number; project_id:number; file_name:string; knowledge_type:string; knowledge_scope:string; institution_name?:string|null; document_status:string; confidentiality_level:string; current_version_no:number; current_version_id?:number|null;logical_code?:string|null;source_category?:string;regulatory_document_no?:string|null;publisher?:string|null;parse_summary_json:Record<string,unknown>; warnings_json:string[] };
export type KnowledgeUnit = { id:number; document_id:number; knowledge_type:string; unit_type:string; title?:string|null; content:string; source_file_name:string; source_sheet_name?:string|null; source_page_no?:number|null; source_heading?:string|null; source_cell_range?:string|null; target_field_code?:string|null; enabled:boolean };
export type KnowledgeFragmentLocator = { parent_unit_id:number|null; fragment_index:number; char_start:number|null; char_end:number|null; strategy_version:string|null; estimated_tokens:number|null };
export type HybridKnowledgeItem = { knowledge_unit_id:number; title?:string|null; content:string; knowledge_type:string; source_file_name:string; source_sheet_name?:string|null; source_cell_range?:string|null; source_page_no?:number|null; keyword_score:number; vector_score:number; rerank_score:number; match_reasons:string[]; fragment?:KnowledgeFragmentLocator|null };
export type RenderIssue = { severity:"error"|"warning"|"info";code:string;message:string;sheet_name?:string|null;cell?:string|null;business_section?:string|null;business_field?:string|null;target_field_id?:number|null };
export type ValidationResult = { valid?:boolean;error_count:number;warning_count:number;info_count?:number;issues:RenderIssue[] };
export type BackgroundJobSummary = {
  id:number;
  job_id?:number;
  institution_id?:number|null;
  project_id?:number|null;
  job_type:string;
  status:string;
  progress:number;
  current_step?:string|null;
  payload_summary_json?:Record<string,unknown>;
  result_summary_json:Record<string,unknown>;
  error_message?:string|null;
  created_at?:string;
  started_at?:string|null;
  finished_at?:string|null;
  updated_at?:string;
  deduplicated?:boolean;
  message?:string;
  status_url?:string;
  retry_count?:number;
  max_retries?:number;
  items?:BackgroundJobItemSummary[];
  agent_task_id?:number;
  execution_attempts?:Array<{
    id:number; tool_key:string; step_key:string; attempt:number; batch:number; status:string;
    started_at:string; updated_at:string; duration_ms:number|null; evidence_count:number; failure_code?:string|null;
  }>;
};
export type BackgroundJobItemSummary = {
  id:number;
  item_key:string;
  status:string;
  error_message?:string|null;
  created_at?:string;
  updated_at?:string;
};
export type DeliverableTemplate = { id:number;project_id:number;template_name:string;template_type:string;description?:string|null;enabled:boolean;is_default:boolean;current_version_no:number;current_version_id?:number|null;current_version_status?:string|null;validation_error_count?:number;validation_warning_count?:number };
export type DeliverableTemplateVersion = { id:number;project_id:number;template_id:number;stored_file_id:number;version_no:number;file_hash:string;sheet_config_json:Array<{sheet_name:string}>;parse_status:string;warnings_json:RenderIssue[];created_at?:string;validation?:ValidationResult;sheet_mapping_count?:number;enabled_sheet_mapping_count?:number };
export type FieldReadiness = { target_field_id:number;status:string;source_to_mart_status:string;mart_to_ybt_status:string;evidence_completeness:number;open_question_count:number;blocking_reasons:Array<{code:string;message:string}>;evidence_dimensions:Record<string,string> };
export type DeliverableFieldItem = { id:number;target_field_id:number;field_order:number;field_status:string;business_summary?:string|null;technical_summary?:string|null;evidence_completeness:number;confidence_level:string;open_question_count:number;readiness?:FieldReadiness;validation_result_json?:FieldReadiness };
export type DeliverablePackageVersion = { id:number;version_no:number;generated_file_id:number;workflow_instance_id?:number|null;content_hash:string;approved_by?:number|null;approved_at?:string;created_at:string };
export type DeliverablePackage = { id:number;project_id:number;package_name:string;package_type:string;target_table_id:number;template_version_id:number;status:string;version_no:number;generated_file_id?:number|null;generation_job_id?:number|null;render_job_id?:number|null;summary_json:{validation?:ValidationResult;render_validation?:ValidationResult;review_submission?:Record<string,unknown>;[key:string]:unknown};warnings_json:RenderIssue[];field_count:number;approved_field_count:number;blocking_field_count:number;high_priority_question_count:number;unreviewed_impact_count:number;lineage_record_count?:number;change_impact_record_count?:number;generation_job?:BackgroundJobSummary|null;render_job?:BackgroundJobSummary|null;workflow?:{id:number;status:string;current_step?:string|null;current_assignee_user_id?:number|null;current_assignee_role?:string|null}|null;readiness?:{field_count:number;approved_count:number;blocked_count:number;status_counts:Record<string,number>};questions?:PendingQuestion[];versions?:DeliverablePackageVersion[];items:DeliverableFieldItem[];updated_at?:string };
export type PendingQuestion = { id:number;project_id:number;target_table_id:number;target_field_id?:number|null;scenario_id?:number|null;question_type:string;question_text:string;question_status:string;priority:string;assigned_role?:string|null;assigned_user_id?:number|null;source_type?:string|null;source_id?:number|null;resolution_text?:string|null };
export type HistoricalCaliberImport = { id:number;project_id:number;import_name:string;document_type:string;status:string;parse_summary_json:Record<string,number>;warnings_json:unknown[];created_at?:string };
export type HistoricalCaliberItem = { id:number;project_id?:number;target_field_code?:string|null;target_field_name?:string|null;scenario_name?:string|null;business_content?:string|null;technical_content?:string|null;source_sheet_name:string;source_cell_range:string;match_status:string;matched_target_field_id?:number|null;matched_scenario_id?:number|null };
export type ProjectMembership = { id:number;project_id:number;user_id:number;project_role:string;status:string };

export type RegulatoryKnowledgeItem = {
  id: number;
  knowledge_type: string;
  target_field_code?: string | null;
  scenario_id?: number | null;
  business_explanation?: string | null;
  source_document_name?: string | null;
  source_sheet_name?: string | null;
  source_cell_range?: string | null;
  score?: number;
};

export type TraceabilityTemplateDocument = {
  id: number;
  project_id: number;
  file_name: string;
  parse_status: string;
  sheet_names_json: string[];
  detected_scenarios_json: Array<{ scenario_code: string; scenario_name: string }>;
  parse_summary_json: { sheet_count?: number; row_count?: number; parse_report?: ParseReportPayload | null };
  warnings_json: string[];
  error_message?: string | null;
};

export type KnowledgeDocument = {
  id: number;
  project_id: number;
  file_name: string;
  file_type: string;
  source_type: string;
};

export type SqlFile = {
  id: number;
  project_id: number;
  file_name: string;
  raw_sql: string;
  parse_result?: {
    parsed_success: boolean;
    source_tables_json: string[];
    selected_fields_json: string[];
    joins_json: string[];
    where_conditions_json: string[];
    error_message?: string | null;
  } | null;
};

export type FieldDraft = {
  id: number;
  business_to_mart_rule?: string | null;
  mart_to_ybt_rule?: string | null;
  source_system_candidates_json: string[];
  source_table_candidates_json: string[];
  source_field_candidates_json: string[];
  east_reference_summary?: string | null;
  sql_reference_summary?: string | null;
  validation_notes?: string | null;
  confidence_level: string;
  review_status: string;
  final_content?: string | null;
  risk_points_json: string[];
  questions_for_human_json: string[];
  template_reference_summary?: string | null;
  db_query_summary?: string | null;
  data_quality_notes?: string | null;
  evidence_completeness?: string;
  evidences: Array<{
    id: number;
    evidence_type: string;
    source_name: string;
    location_text: string;
    quoted_content: string;
  }>;
};

export type TemplateDocument = {
  id: number;
  project_id: number;
  file_name: string;
  parse_status: string;
  sheet_names_json: string[];
  error_message?: string | null;
  template_code?: string | null;
  display_name?: string | null;
  current_version_id?: number | null;
};

export type TemplateUploadResponse = {
  template_id: number;
  version_id?: number | null;
  version_no?: number | null;
  file_name: string;
  parse_status: string;
  sheet_count: number;
  table_count: number;
  field_count: number;
  warnings: string[];
  preview: Array<{
    sheet_name: string;
    table_code?: string | null;
    table_name?: string | null;
    field_count: number;
  }>;
};

export type TemplateApplyResponse = {
  template_id: number;
  created_tables: number;
  updated_tables: number;
  created_fields: number;
  updated_fields: number;
  skipped_rows: number;
  warnings: string[];
};

export type DataSource = {
  id: number;
  project_id: number;
  name: string;
  display_name?: string | null;
  db_type: string;
  host?: string | null;
  port?: number | null;
  database_name?: string | null;
  schema_name?: string | null;
  username?: string | null;
  connection_params_json: Record<string,unknown>;
  password_configured: boolean;
  readonly_flag: boolean;
  enabled: boolean;
  last_test_status?: string | null;
  last_test_message?: string | null;
  last_test_at?: string | null;
  last_database_version?: string | null;
  last_discovered_schemas_json: string[];
};

/** 解析诊断（与 backend/app/services/parse_diagnostics.py 的 to_dict 对齐）。 */
export type ParseFindingPayload = {
  code: string; severity: "info" | "warning" | "blocking"; message: string;
  category?: string; locator?: Record<string, unknown>; suggestion?: string | null;
};
export type ParseReportPayload = {
  strategy_version?: string; config_version?: string; reader?: string; file_suffix?: string;
  sheet_total?: number; sheet_parsed?: number; sheets_skipped?: Array<Record<string, unknown>>;
  row_total?: number; row_emitted?: number; row_skipped_blank?: number; row_skipped_duplicate?: number;
  columns_unrecognized?: string[]; columns_critical_missing?: string[];
  duplicate_headers?: Array<{ sheet: string; row: number; name: string; columns: number[] }>;
  formula_total?: number; formula_cached?: number; formula_uncached?: number;
  formula_cells?: Array<Record<string, unknown>>; formula_cells_truncated?: boolean;
  header_rows?: unknown[]; merged_header_cells?: number;
  findings?: ParseFindingPayload[]; blocking_count?: number; complete?: boolean;
};

export type TemplateVersion = {
  id:number;template_document_id:number;project_id:number;version_no:number;
  regulatory_version?:string|null;release_batch?:string|null;template_code:string;
  publisher?:string|null;published_at?:string|null;effective_at?:string|null;expires_at?:string|null;
  status:string;replaces_version_id?:number|null;change_note?:string|null;file_name:string;file_type:string;
  file_hash:string;sheet_names_json:string[];parsed_snapshot_json:Array<Record<string,unknown>>;
  parse_status:string;parse_report_json?:ParseReportPayload|null;uploaded_by?:string|null;reviewed_by?:string|null;reviewed_at?:string|null;
  activated_at?:string|null;created_at:string;updated_at:string;
};

export type TemplateDetail = {template:TemplateDocument;versions:TemplateVersion[];applications:Array<{
  id:number;template_version_id?:number|null;change_set_json:Array<Record<string,unknown>>;
  impact_json:Record<string,number>;applied_by?:string|null;applied_at:string;
}>};

export type ProjectJobsSummary = {
  queued_count: number;
  running_count: number;
  active_count: number;
};

export type DataSourceConnector = {
  engine_type:string;
  label:string;
  aliases:string[];
  status:"available"|"disabled"|"driver_missing"|"extension_only";
  enabled:boolean;
  drivers:Array<{module:string;label:string;installed:boolean}>;
  default_port?:number|null;
  required_fields:string[];
  optional_fields:string[];
  database_label:string;
  schema_label:string;
  service_name_mode:string;
  ssl_tls_capability:string;
  readonly_validation:string;
  metadata_discovery:boolean;
  safe_query:boolean;
  implementation:string;
};

export type DataSourceConnectionDiagnostic = {
  status:"success"|"failed";
  message:string;
  error_code?:string|null;
  driver?:string|null;
  database_version?:string|null;
  schemas:string[];
  readonly_validation?:string|null;
  steps:Array<{code:string;status:string;message:string}>;
};

export type NaturalLanguageTask = {
  id: number;
  project_id: number;
  raw_text: string;
  datasource_name?: string | null;
  intent?: string | null;
  status: string;
  extracted_table_name?: string | null;
  extracted_field_name?: string | null;
  generated_sql_json: Array<{ name: string; sql: string }>;
  result_summary_json: Record<string, unknown>;
  error_message?: string | null;
};

export type NaturalLanguageTaskCreateResponse = {
  task_id: number;
  status: string;
  datasource_name?: string | null;
  intent?: string | null;
  extracted_table_name?: string | null;
  extracted_field_name?: string | null;
  message: string;
  available_datasources: string[];
};

export type BusinessSystem = {
  id: number;
  project_id: number;
  system_code: string;
  system_name: string;
  description?: string | null;
  owner_department?: string | null;
  enabled: boolean;
};

export type SourceTable = {
  id: number;
  project_id: number;
  business_system_id: number;
  table_code: string;
  table_name: string;
  table_comment?: string | null;
  datasource_id?: number | null;
  schema_name?: string | null;
  physical_table_name?: string | null;
  description?: string | null;
};

export type SourceField = {
  id: number;
  project_id: number;
  source_table_id: number;
  field_code: string;
  field_name: string;
  field_type?: string | null;
  field_comment?: string | null;
  physical_column_name?: string | null;
  description?: string | null;
};

export type MartTable = {
  id: number;
  project_id: number;
  table_code: string;
  table_name: string;
  subject_area?: string | null;
  table_comment?: string | null;
  datasource_id?: number | null;
  schema_name?: string | null;
  physical_table_name?: string | null;
  is_existing: boolean;
  description?: string | null;
};

export type MartField = {
  id: number;
  project_id: number;
  mart_table_id: number;
  field_code: string;
  field_name: string;
  field_type?: string | null;
  field_comment?: string | null;
  physical_column_name?: string | null;
  is_existing: boolean;
  description?: string | null;
};

export type SourceToMartMapping = {
  id: number;
  project_id: number;
  mart_field_id: number;
  mapping_name?: string | null;
  mapping_status: string;
  source_system_summary?: string | null;
  source_tables_summary?: string | null;
  source_fields_summary?: string | null;
  business_rule?: string | null;
  filter_condition?: string | null;
  join_condition?: string | null;
  priority_rule?: string | null;
  merge_rule?: string | null;
  code_mapping_rule?: string | null;
  null_handling_rule?: string | null;
  exception_rule?: string | null;
  quality_check_rule?: string | null;
  open_questions?: string | null;
  ai_generated_content?: string | null;
  final_content?: string | null;
  confidence_level: string;
  lineage_status: string;
  lineage_last_verified_at?: string | null;
  lineage_change_set_id?: number | null;
  updated_at?: string;
  record_version?: string;
  ai_draft_hash?: string | null;
};

export type MartToYbtMapping = {
  id: number;
  project_id: number;
  target_field_id: number;
  mart_field_id?: number | null;
  mapping_name?: string | null;
  mapping_status: string;
  mart_table_summary?: string | null;
  mart_field_summary?: string | null;
  business_rule?: string | null;
  filter_condition?: string | null;
  join_condition?: string | null;
  code_mapping_rule?: string | null;
  null_handling_rule?: string | null;
  reporting_condition?: string | null;
  validation_rule?: string | null;
  open_questions?: string | null;
  ai_generated_content?: string | null;
  final_content?: string | null;
  confidence_level: string;
  lineage_status: string;
  lineage_last_verified_at?: string | null;
  lineage_change_set_id?: number | null;
  updated_at?: string;
  record_version?: string;
  ai_draft_hash?: string | null;
};

export type MappingEvidence = {
  id: number;
  project_id: number;
  mapping_type: string;
  mapping_id: number;
  evidence_type: string;
  evidence_id?: number | null;
  source_name: string;
  location_text?: string | null;
  quoted_content?: string | null;
  evidence_summary?: string | null;
};

export type RequirementWorkspaceBusinessSummary = { id:number;status:string;confidence_level:string;has_ai_draft:boolean;has_final:boolean;content_preview?:string|null;locked:boolean };
export type RequirementWorkspaceLineageSummary = { id:number;status:string;confidence_level:string;has_ai_draft:boolean;has_final:boolean;content_preview?:string|null;source_system_name?:string|null;source_database_name?:string|null;source_schema_name?:string|null;source_table_name?:string|null;source_field_name?:string|null;lineage_status:string;locked:boolean };
export type RequirementWorkspaceMappingSummary = { id:number;mart_field_id?:number|null;status:string;confidence_level:string;content_preview?:string|null;lineage_status:string;source_system_summary?:string|null };
export type RequirementWorkspaceFieldSummary = { id:number;project_id:number;target_table_id:number;field_code:string;field_name:string;field_type?:string|null;required_flag:boolean;definition_preview?:string|null };
export type RequirementWorkspaceAssetSummary = { business_system_count:number;datasource_count:number;healthy_datasource_count:number;mart_table_count:number };
export type RequirementWorkspaceRecordSummary = {
  field:RequirementWorkspaceFieldSummary;
  business?:RequirementWorkspaceBusinessSummary|null;
  lineage?:RequirementWorkspaceLineageSummary|null;
  mart_mappings:RequirementWorkspaceMappingSummary[];
  source_mappings:Record<string,RequirementWorkspaceMappingSummary[]>;
  evidence_count:number;
  question_count:number;
  readiness_status:"complete"|"incomplete";
};
export type RequirementWorkspaceProjection = {
  project_id:number;
  selected_target_table_id?:number|null;
  selected_scenario_id?:number|null;
  tables:TargetTable[];
  scenarios:ProductScenario[];
  asset_summary:RequirementWorkspaceAssetSummary;
  mart_tables:MartTable[];
  mart_fields:MartField[];
  records:RequirementWorkspaceRecordSummary[];
  question_summaries:PendingQuestion[];
  deliverable_summary?:{id:number;target_table_id:number;status:string;version_no:number}|null;
  recent_jobs:BackgroundJobSummary[];
  readiness_summary:{field_count:number;complete_field_count:number;open_question_count:number;evidence_count:number};
  performance_budget:{projection_version:string;initial_api_request_budget:number;bounded_sql_query_budget:number;large_content_deferred:boolean;project_assets_summarized:boolean;mart_entities_reference_scoped:boolean};
};
export type RequirementWorkspaceFieldDetail = {
  field:TargetField;
  business?:ScenarioBusinessMapping|null;
  lineage?:ScenarioTechnicalLineage|null;
  mart_mappings:MartToYbtMapping[];
  source_mappings:Record<string,SourceToMartMapping[]>;
};

export type MappingDocumentExport = {
  format: string;
  scope: string;
  scope_id: number;
  file_name: string;
  content: string;
};
