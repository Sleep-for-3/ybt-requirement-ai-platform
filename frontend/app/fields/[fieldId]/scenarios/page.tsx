"use client";
import { KnowledgeCitations } from "@/components/knowledge/KnowledgeCitations";
import { MappingGenerationProvenance } from "@/components/MappingGenerationProvenance";
import { FieldCandidateRecall } from "@/components/FieldCandidateRecall";
import type { KnowledgeCitation } from "@/lib/knowledge-types";

import { Check, Clock3, DatabaseZap, Link2, Save, Search, Sparkles } from "lucide-react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";

import { WorkspaceHeader } from "@/components/WorkspaceHeader";
import { describeError } from "@/lib/user-message.mjs";
import { aiExecutionPresentation } from "@/lib/ai-execution-label.mjs";
import { AsyncActionButton } from "@/components/feedback/AsyncActionButton";
import { JobProgressPanel } from "@/components/jobs/JobProgressPanel";
import { useAsyncAction } from "@/hooks/useAsyncAction";
import { useJobPolling } from "@/hooks/useJobPolling";
import {
  BackgroundJobSummary, CandidateSourceRecommendation, ColumnProfileSnapshot, ColumnProfileTask, HybridKnowledgeItem, MappingEvidence, ProductScenario, RegulatoryKnowledgeItem, ScenarioBusinessMapping,
  ScenarioReviewPackageView, ScenarioTechnicalLineage, TargetField, apiGet, apiPost, apiPut,
} from "@/lib/api";
import { knowledgeTypeLabel, lineageStatusLabel, statusLabel } from "@/lib/product-language";

const EMPTY_BUSINESS = {
  business_definition: "", source_system_screenshot_required: false, source_system_change_required: false,
  external_data_required: false, manual_supplement_required: false, business_owner: "", remarks: "",
  ai_generated_content: "", final_content: "", confidence_level: "medium", open_questions: "",
};
const EMPTY_LINEAGE = {
  source_system_name: "", source_database_name: "", source_schema_name: "", source_table_english_name: "",
  source_table_chinese_name: "", source_field_english_name: "", source_field_chinese_name: "",
  processing_logic: "", processing_logic_type: "pending_confirmation", tech_owner: "", remarks: "",
  ai_generated_content: "", final_content: "", confidence_level: "medium", open_questions: "",
};
const EMPTY_PROFILE: ColumnProfileTask = { id: 0, status: "", catalog_column_id: 0, profile_result_json: {}, generated_sql_json: [] };

function statusBadgeClass(status?: string | null) {
  const value = (status || "").toLowerCase();
  if (["approved", "success", "completed", "enabled"].includes(value)) return "badge-success";
  if (["failed", "rejected", "error"].includes(value)) return "badge-danger";
  if (["pending", "running", "processing"].includes(value)) return "badge-warning";
  if (["parsed", "draft", "info"].includes(value)) return "badge-info";
  return "badge-neutral";
}

export default function FieldScenarioPage() {
  const fieldId = Number(useParams<{ fieldId: string }>().fieldId);
  const [field, setField] = useState<TargetField | null>(null);
  const [scenarios, setScenarios] = useState<ProductScenario[]>([]);
  const [businesses, setBusinesses] = useState<ScenarioBusinessMapping[]>([]);
  const [lineages, setLineages] = useState<ScenarioTechnicalLineage[]>([]);
  const [scenarioId, setScenarioId] = useState<number | null>(null);
  const [businessForm, setBusinessForm] = useState<Record<string, string | boolean>>(EMPTY_BUSINESS);
  const [lineageForm, setLineageForm] = useState<Record<string, string>>(EMPTY_LINEAGE);
  const [knowledge, setKnowledge] = useState<RegulatoryKnowledgeItem[]>([]);
  const [searchResult, setSearchResult] = useState<{ retrieval_log_id: number; items: HybridKnowledgeItem[] } | null>(null);
  const ragKnowledge = searchResult?.items ?? [];
  const searchSequence = useRef(0);
  const [savingFeedback, setSavingFeedback] = useState(false);
  const [rated, setRated] = useState<Record<number, string>>({});
  const [groundedAnswer, setGroundedAnswer] = useState<Record<string, unknown> | null>(null);
  const [recommendations, setRecommendations] = useState<CandidateSourceRecommendation[]>([]);
  const [recommendationExecution, setRecommendationExecution] = useState<Record<string, unknown> | null>(null);
  const [selectedRecommendationId, setSelectedRecommendationId] = useState<number | null>(null);
  const [profileTask, setProfileTask] = useState<ColumnProfileTask>(EMPTY_PROFILE);
  const [profileHistory, setProfileHistory] = useState<{ columnId: number; items: ColumnProfileSnapshot[] } | null>(null);
  const [datasourceFilter, setDatasourceFilter] = useState("");
  const [schemaFilter, setSchemaFilter] = useState("");
  const [businessEvidences, setBusinessEvidences] = useState<MappingEvidence[]>([]);
  const [businessEvidenceText, setBusinessEvidenceText] = useState("");
  const [showBusinessEvidenceForm, setShowBusinessEvidenceForm] = useState(false);
  const [technicalEvidences, setTechnicalEvidences] = useState<MappingEvidence[]>([]);
  const [evidenceText, setEvidenceText] = useState("");
  const [showEvidenceForm, setShowEvidenceForm] = useState(false);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [reviewTasks,setReviewTasks]=useState<Array<{id:number;step_key:string;status:string;target_type:string;target_id:number;assignee_user_id?:number|null;due_at?:string|null}>>([]);
  const [reviewPackage,setReviewPackage]=useState<ScenarioReviewPackageView|null>(null);
  const [activeDraftJob, setActiveDraftJob] = useState<BackgroundJobSummary | null>(null);
  const [activeProfileJob, setActiveProfileJob] = useState<BackgroundJobSummary | null>(null);
  const draftAction = useAsyncAction<BackgroundJobSummary>({
    successMessage: (job) => job.deduplicated ? "相同草稿任务已在执行，已打开当前任务" : "AI 草稿任务已提交"
  });
  const draftJob = useJobPolling(activeDraftJob?.id, {
    initialJob: activeDraftJob,
    onTerminal: async () => { await reload(); }
  });
  const profileAction = useAsyncAction<ColumnProfileTask | BackgroundJobSummary>({
    successMessage: (result) => "job_type" in result
      ? result.deduplicated ? "相同字段探查正在执行，已打开当前任务" : "字段探查任务已提交"
      : "字段安全探查完成"
  });
  const profileJob = useJobPolling(activeProfileJob?.id, {
    initialJob: activeProfileJob,
    onTerminal: async (job) => {
      const taskId = Number(job.result_summary_json?.profile_task_id || 0);
      if (taskId) setProfileTask(await apiGet<ColumnProfileTask>(`/profile-tasks/${taskId}`));
    }
  });

  const business = useMemo(() => businesses.find((item) => item.scenario_id === scenarioId) || null, [businesses, scenarioId]);
  const lineage = useMemo(() => lineages.find((item) => item.scenario_id === scenarioId) || null, [lineages, scenarioId]);
  const contextualReviewTasks = useMemo(() => reviewTasks.filter((task) =>
    task.target_type === "scenario_review_package" && task.target_id === reviewPackage?.id
  ), [reviewTasks, reviewPackage?.id]);

  async function reload() {
    const target = await apiGet<TargetField>(`/fields/${fieldId}`);
    const [scenarioItems, businessItems, lineageItems] = await Promise.all([
      apiGet<ProductScenario[]>(`/projects/${target.project_id}/scenarios?enabled=true`),
      apiGet<ScenarioBusinessMapping[]>(`/target-fields/${fieldId}/scenario-business-mappings`),
      apiGet<ScenarioTechnicalLineage[]>(`/target-fields/${fieldId}/scenario-technical-lineages`),
    ]);
    setField(target); setScenarios(scenarioItems); setBusinesses(businessItems); setLineages(lineageItems);
    try { setReviewTasks(await apiGet(`/projects/${target.project_id}/tasks`)); } catch { setReviewTasks([]); }
    setScenarioId((value) => value || scenarioItems[0]?.id || null);
  }
  useEffect(() => { if (fieldId) void reload(); }, [fieldId]);
  useEffect(() => {
    if (!scenarioId) { setReviewPackage(null); return; }
    void apiGet<ScenarioReviewPackageView>(`/target-fields/${fieldId}/scenarios/${scenarioId}/review-package`)
      .then(setReviewPackage)
      .catch(() => setReviewPackage(null));
  }, [fieldId, scenarioId, businesses, lineages]);
  useEffect(() => {
    setBusinessForm(business ? {
      business_definition: business.business_definition || "",
      source_system_screenshot_required: business.source_system_screenshot_required,
      source_system_change_required: business.source_system_change_required,
      external_data_required: business.external_data_required,
      manual_supplement_required: business.manual_supplement_required,
      business_owner: business.business_owner || "",
      remarks: business.remarks || "",
      ai_generated_content: business.ai_generated_content || "",
      final_content: business.final_content || "",
      confidence_level: business.confidence_level,
      open_questions: business.open_questions || "",
    } : EMPTY_BUSINESS);
    setLineageForm(lineage ? {
      source_system_name: lineage.source_system_name || "",
      source_database_name: lineage.source_database_name || "",
      source_schema_name: lineage.source_schema_name || "",
      source_table_english_name: lineage.source_table_english_name || "",
      source_table_chinese_name: lineage.source_table_chinese_name || "",
      source_field_english_name: lineage.source_field_english_name || "",
      source_field_chinese_name: lineage.source_field_chinese_name || "",
      processing_logic: lineage.processing_logic || "",
      processing_logic_type: lineage.processing_logic_type || "pending_confirmation",
      tech_owner: lineage.tech_owner || "",
      remarks: lineage.remarks || "",
      ai_generated_content: lineage.ai_generated_content || "",
      final_content: lineage.final_content || "",
      confidence_level: lineage.confidence_level,
      open_questions: lineage.open_questions || "",
    } : EMPTY_LINEAGE);
    searchSequence.current++;
    setSearchResult(null); setRated({}); setSavingFeedback(false);
    setKnowledge([]); setGroundedAnswer(null); setRecommendations([]); setSelectedRecommendationId(null); setProfileTask(EMPTY_PROFILE); setProfileHistory(null); setMessage("");
    setBusinessEvidenceText(""); setShowBusinessEvidenceForm(false);
    setEvidenceText(""); setShowEvidenceForm(false);
    if (business) {
      void apiGet<MappingEvidence[]>(`/mappings/scenario_business/${business.id}/evidence`).then(setBusinessEvidences);
    } else {
      setBusinessEvidences([]);
    }
    if (lineage) {
      void apiGet<MappingEvidence[]>(`/mappings/scenario_technical/${lineage.id}/evidence`).then(setTechnicalEvidences);
    } else {
      setTechnicalEvidences([]);
    }
  }, [business, lineage, scenarioId, fieldId]);

  async function run(action: () => Promise<unknown>, success: string) {
    setBusy(true); setMessage("");
    try { await action(); setMessage(success); await reload(); }
    catch (error) { setMessage(describeError(error, "操作未完成，请稍后重试。")); }
    finally { setBusy(false); }
  }

  async function saveBusiness() {
    if (!scenarioId) return;
    const payload = businessForm;
    await run(
      () => business ? apiPut(`/scenario-business-mappings/${business.id}`, payload) : apiPost(`/target-fields/${fieldId}/scenarios/${scenarioId}/business-mapping`, payload),
      "业务口径已保存",
    );
  }
  async function saveLineage() {
    if (!scenarioId) return;
    const payload = { ...lineageForm, business_mapping_id: business?.id || null };
    await run(
      () => lineage ? apiPut(`/scenario-technical-lineages/${lineage.id}`, payload) : apiPost(`/target-fields/${fieldId}/scenarios/${scenarioId}/technical-lineage`, payload),
      "技术溯源已保存",
    );
  }
  async function submitDraft(kind: "business" | "technical") {
    if (!field || !scenarioId) return;
    const job = await draftAction.run(() => apiPost<BackgroundJobSummary>(
      `/projects/${field.project_id}/batch/generate-${kind}-drafts`,
      { field_ids: [field.id], scenario_id: scenarioId }
    ));
    if (job) setActiveDraftJob(job);
  }
  async function searchKnowledge() {
    if (!field || !scenarioId) return;
    const result = await apiPost<{ items: RegulatoryKnowledgeItem[] }>(`/projects/${field.project_id}/knowledge/search`, {
      target_field_code: field.field_code, scenario_id: scenarioId, query: field.field_name, top_k: 20,
    });
    setKnowledge(result.items); setMessage(`检索到 ${result.items.length} 条历史知识`);
  }
  async function searchRagKnowledge(knowledgeTypes?: string[]) {
    if (!field || !scenarioId) return;
    const sequence = ++searchSequence.current;
    setSearchResult(null); setRated({}); setSavingFeedback(false);
    setMessage("正在检索知识…");
    try {
      const result = await apiPost<{ retrieval_log_id: number; items: HybridKnowledgeItem[] }>(`/projects/${field.project_id}/knowledge/hybrid-search`, {
        query: `${field.field_code} ${field.field_name}`,
        target_field_id: field.id,
        scenario_id: scenarioId,
        knowledge_types: knowledgeTypes || [],
        top_k: 20,
      });
      if (sequence !== searchSequence.current) return;
      setSearchResult(result);
      setMessage(`混合检索命中 ${result.items.length} 条带出处知识`);
    } catch (error) {
      if (sequence === searchSequence.current) setMessage(describeError(error, "检索失败，请重试。"));
    }
  }
  async function explainField() {
    if (!field || !scenarioId) return;
    const result = await apiPost<Record<string, unknown>>(`/projects/${field.project_id}/knowledge/ask`, {
      query: `请解释 ${field.field_code} ${field.field_name} 在当前场景中的监管含义和来源依据`,
      target_field_id: field.id,
      scenario_id: scenarioId,
      top_k: 10,
    });
    setGroundedAnswer(result); setMessage("已生成带真实引用的字段解释");
  }
  async function submitFeedback(targetId: number, rating: "correct" | "partially_correct" | "incorrect") {
    if (!field || !searchResult || savingFeedback || rated[targetId]) return;
    const sequence = searchSequence.current;
    setSavingFeedback(true);
    try {
      await apiPost(`/projects/${field.project_id}/feedback`, {
        feedback_type: "retrieval", target_type: "knowledge_unit", target_id: targetId, rating,
        retrieval_log_id: searchResult.retrieval_log_id,
      });
      if (sequence !== searchSequence.current) return;
      const label = { correct: "正确", partially_correct: "部分正确", incorrect: "错误" }[rating];
      setRated(previous => ({ ...previous, [targetId]: label }));
      setMessage("反馈已保存，可在 AI 评测中转为回归样例。");
    } catch (error) {
      if (sequence === searchSequence.current) setMessage(describeError(error, "反馈保存失败，请重试。"));
    } finally {
      if (sequence === searchSequence.current) setSavingFeedback(false);
    }
  }
  async function recommend() {
    if (!scenarioId) return;
    const result = await apiPost<{ recommendations: CandidateSourceRecommendation[]; execution_metadata?: Record<string, unknown> }>(`/target-fields/${fieldId}/scenarios/${scenarioId}/recommend-sources`, {});
    setRecommendations(result.recommendations); setRecommendationExecution(result.execution_metadata || null); setMessage(`生成 ${result.recommendations.length} 个候选来源`);
  }
  async function selectCatalogCandidate(item: CandidateSourceRecommendation) {
    if (busy) return;
    setBusy(true); setMessage(""); setSelectedRecommendationId(null); setProfileTask(EMPTY_PROFILE); setActiveProfileJob(null);
    try {
      const result = await apiPost<{ recommendation: CandidateSourceRecommendation }>(`/source-recommendations/${item.id}/select`, {});
      setSelectedRecommendationId(result.recommendation.id); setMessage("候选已选择，尚未探查或采用");
      if (!item.catalog_column_id) await reload();
    } catch (error) {setMessage(describeError(error, "选择失败，请重新检索候选。"));}
    finally {setBusy(false);}
  }
  async function profileCatalogCandidate(item: CandidateSourceRecommendation) {
    if (!field || !scenarioId || !item.catalog_column_id) return;
    const task = await profileAction.run(() => apiPost<ColumnProfileTask | BackgroundJobSummary>(`/catalog/columns/${item.catalog_column_id}/profile`, { target_field_id: field.id, scenario_id: scenarioId, source_recommendation_id: item.id, metrics: ["null_rate", "distinct_count", "top_values", "min_max", "length_distribution"] }));
    if (!task) return;
    if ("job_type" in task) {
      setActiveProfileJob(task);
      setMessage("字段探查任务已创建");
    } else {
      setProfileTask(task);
      setMessage(`安全探查 ${statusLabel(task.status)}`);
    }
  }
  async function adoptCatalogCandidate(item: CandidateSourceRecommendation) {
    await run(() => apiPost(`/source-recommendations/${item.id}/adopt`, {}), "已采用目录候选作为技术来源");
  }
  async function showProfileHistory(item: CandidateSourceRecommendation) {
    if (!item.catalog_column_id) return;
    const items = await apiGet<ColumnProfileSnapshot[]>(`/catalog/columns/${item.catalog_column_id}/profiles`);
    setProfileHistory({ columnId: item.catalog_column_id, items });
  }
  async function bindTechnicalEvidence() {
    if (!lineage || !field || !evidenceText.trim()) return;
    await run(
      () => apiPost(`/mappings/scenario_technical/${lineage.id}/evidence`, {
        evidence_type: "manual_note",
        source_name: "字段场景工作台人工证据",
        location_text: `${field.field_code} / ${scenarios.find((item) => item.id === scenarioId)?.scenario_name || "当前场景"}`,
        quoted_content: evidenceText.trim(),
        evidence_summary: evidenceText.trim(),
      }),
      "技术溯源证据已绑定",
    );
  }
  async function bindBusinessEvidence() {
    if (!business || !field || !businessEvidenceText.trim()) return;
    await run(
      () => apiPost(`/mappings/scenario_business/${business.id}/evidence`, {
        evidence_type: "manual_note",
        source_name: "字段场景工作台人工证据",
        location_text: `${field.field_code} / ${scenarios.find((item) => item.id === scenarioId)?.scenario_name || "当前场景"}`,
        quoted_content: businessEvidenceText.trim(),
        evidence_summary: businessEvidenceText.trim(),
      }),
      "业务口径证据已绑定",
    );
  }
  async function submitReview() {
    if (!scenarioId) return;
    await run(
      () => apiPost(`/target-fields/${fieldId}/scenarios/${scenarioId}/review-package/submit`, { assignments: {} }),
      "审核申请已提交",
    );
  }
  async function withdrawReview() {
    if (!reviewPackage) return;
    await run(() => apiPost(`/scenario-review-packages/${reviewPackage.id}/withdraw`, {}), "审核申请已撤回");
  }

  if (!field) return <main className="p-6 text-sm text-slate-500">加载中...</main>;
  return (
    <main>
      <WorkspaceHeader title={`${field.field_code} ${field.field_name}`} meta={`${field.data_category || "未分类"} / ${field.data_format || field.field_type || "格式待确认"}`} />
      <div className="border-b border-line bg-white px-4 py-4 lg:px-6">
        <div className="mx-auto grid max-w-[1600px] gap-3 text-sm md:grid-cols-3 xl:grid-cols-6">
          <Meta label="监管原始口径" value={field.regulatory_original_definition || field.regulatory_description} />
          <Meta label="监管定义细化" value={field.regulatory_refined_definition} />
          <Meta label="EAST 同源映射" value={field.east_definition} />
          <Meta label="字段业务定义（行内）" value={field.internal_definition || field.field_definition} />
          <Meta label="报表名称" value={field.report_name} />
          <Meta label="字段名称" value={field.report_field_name} />
        </div>
      </div>
      <div className="mx-auto max-w-[1600px] p-4 lg:p-6">
        <div className="mb-4 flex gap-2 overflow-x-auto border-b border-line pb-3">
          {scenarios.map((item) => (
            <button
              className={`inline-flex h-9 shrink-0 select-none items-center whitespace-nowrap rounded-lg border px-3.5 text-sm font-medium transition ${
                item.id === scenarioId
                  ? "border-pine bg-pine-50 text-pine-700"
                  : "border-line bg-white text-slate-600 hover:bg-mist"
              }`}
              key={item.id}
              onClick={() => setScenarioId(item.id)}
            >
              {item.scenario_name}
            </button>
          ))}
        </div>
        {message ? (
          <div className="mb-4 rounded-lg border border-line bg-white px-3 py-2 text-sm text-slate-600">{message}</div>
        ) : null}

        <section className="panel mb-5 overflow-hidden">
          <div className="panel-header flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-[15px] font-semibold text-ink">协作、审核与脚本血缘状态</h2>
              <p className="mt-0.5 text-xs text-slate-500">场景口径走五阶段审核；脚本高风险变化另走三阶段血缘复核</p>
            </div>
            <div className="flex flex-wrap gap-2">
              <button
                className="button-primary"
                disabled={!business || !lineage || busy || ["in_review", "returned", "approved"].includes(reviewPackage?.status || "")}
                onClick={submitReview}
              >
                提交审核
              </button>
              {reviewPackage?.workflow_instance?.can_withdraw ? (
                <button className="button-secondary" disabled={busy} onClick={withdrawReview}>撤回申请</button>
              ) : null}
              {reviewPackage?.workflow_instance?.current_task_id ? (
                <Link className="button-secondary" href={`/tasks/${reviewPackage.workflow_instance.current_task_id}`}>查看任务</Link>
              ) : null}
              <Link className="button-secondary" href={`/lineage/fields/${field.id}`}>查看上下游血缘</Link>
              {lineage?.lineage_change_set_id ? (
                <Link className="button-secondary" href={`/lineage/changes/${lineage.lineage_change_set_id}`}>查看最近影响</Link>
              ) : null}
              <Link className="button-secondary" href={`/projects/${field.project_id}/dashboard`}>项目看板</Link>
              <Link className="button-secondary" href={`/audit?projectId=${field.project_id}`}>操作审计</Link>
            </div>
          </div>
          <div className="panel-body">
            <div className="grid gap-3 md:grid-cols-4">
              <ReviewMeta label="审核包" value={reviewPackage ? `#${reviewPackage.id} · ${statusLabel(reviewPackage.status)} · v${reviewPackage.current_version_no}` : "尚未创建"} />
              <ReviewMeta label="当前审核步骤" value={reviewPackage?.workflow_instance?.current_step || "尚未提交"} />
              <ReviewMeta label="当前负责人" value={reviewPackage?.workflow_instance?.current_assignee_user_id ? `用户 #${reviewPackage.workflow_instance.current_assignee_user_id}` : (reviewPackage?.workflow_instance?.current_assignee_role || "待分配")} />
              <ReviewMeta label="血缘状态" value={lineage ? `${lineageStatusLabel(lineage.lineage_status)}${lineage.lineage_last_verified_at ? ` · ${new Date(lineage.lineage_last_verified_at).toLocaleString()}` : ""}` : lineageStatusLabel("not_linked")} />
            </div>
            <div className="mt-4 grid gap-3 md:grid-cols-3 xl:grid-cols-5">
              {contextualReviewTasks.map((task) => (
                <Link
                  className="rounded-lg border border-line bg-white p-3 text-sm shadow-xs transition hover:bg-mist"
                  href={`/tasks/${task.id}`}
                  key={task.id}
                >
                  <b>{task.step_key}</b>
                  <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-xs text-slate-500">
                    <span className={statusBadgeClass(task.status)}>{statusLabel(task.status)}</span>
                    <span>负责人 #{task.assignee_user_id || "待领取"}</span>
                  </div>
                  <div className="mt-1 text-xs text-slate-500">到期：{task.due_at || "未设置"}</div>
                  <div className="mt-2 text-xs font-medium text-pine-600 hover:text-pine-700">审核意见与历史快照 →</div>
                </Link>
              ))}
              {!contextualReviewTasks.length ? (
                <div className="text-sm text-slate-500">当前字段场景暂无审核任务</div>
              ) : null}
            </div>
          </div>
        </section>

        {draftJob ? <div className="mb-5"><JobProgressPanel job={draftJob} resultHref={`/fields/${fieldId}/scenarios`} /></div> : null}
        {profileJob ? <div className="mb-5"><JobProgressPanel job={profileJob} resultHref={`/fields/${fieldId}/scenarios`} /></div> : null}
        <div className="grid gap-5 xl:grid-cols-2">
          <section className="panel overflow-hidden">
            <PanelTitle title="业务口径" status={business?.business_confirm_status || "未维护"} />
            <div className="grid gap-3 p-5 md:grid-cols-2">
              <Field label="字段业务定义" wide>
                <textarea className="control min-h-24" value={String(businessForm.business_definition || "")} onChange={(e) => setBusinessForm({ ...businessForm, business_definition: e.target.value })} />
              </Field>
              {[
                ["source_system_screenshot_required", "源系统截图"], ["source_system_change_required", "源系统改造"],
                ["external_data_required", "外部数据"], ["manual_supplement_required", "手工补录"],
              ].map(([key, label]) => (
                <label className="flex h-10 items-center gap-2 rounded-lg border border-line px-3 text-sm transition hover:bg-mist" key={key}>
                  <input checked={Boolean(businessForm[key])} className="accent-pine-600" onChange={(e) => setBusinessForm({ ...businessForm, [key]: e.target.checked })} type="checkbox" />
                  {label}
                </label>
              ))}
              <TextInput label="业务口径确认人" value={String(businessForm.business_owner || "")} onChange={(value) => setBusinessForm({ ...businessForm, business_owner: value })} />
              <TextInput label="置信度" value={String(businessForm.confidence_level || "medium")} onChange={(value) => setBusinessForm({ ...businessForm, confidence_level: value })} />
              <Field label="备注" wide>
                <textarea className="control min-h-20" value={String(businessForm.remarks || "")} onChange={(e) => setBusinessForm({ ...businessForm, remarks: e.target.value })} />
              </Field>
              <Field label="AI 草稿" wide>
                <textarea className="control min-h-28 bg-mist/60" readOnly value={String(businessForm.ai_generated_content || "")} />
                {business && <MappingGenerationProvenance mappingType="scenario_business" mappingId={business.id} draftText={business.ai_generated_content}/>}
              </Field>
              <Field label="最终口径" wide>
                <textarea className="control min-h-32" value={String(businessForm.final_content || "")} onChange={(e) => setBusinessForm({ ...businessForm, final_content: e.target.value })} />
              </Field>
              <Field label="待确认问题" wide>
                <textarea className="control min-h-20" value={String(businessForm.open_questions || "")} onChange={(e) => setBusinessForm({ ...businessForm, open_questions: e.target.value })} />
              </Field>
            </div>
            <div className="flex flex-wrap gap-2 border-t border-line px-5 py-4">
              <button className="button-secondary" onClick={searchKnowledge}><Search size={16} />检索历史知识</button>
              <button className="button-secondary" onClick={() => searchRagKnowledge(["regulatory_qa"])}><Search size={16} />检索监管答疑</button>
              <button className="button-secondary" onClick={() => searchRagKnowledge(["historical_mapping", "historical_traceability"])}><Search size={16} />检索历史口径</button>
              <button className="button-secondary" onClick={explainField}><Sparkles size={16} />解释字段含义</button>
              <button className="button-secondary" onClick={recommend}><DatabaseZap size={16} />从数据目录搜索</button>
              <AsyncActionButton actionStatus={draftAction.status} className="button-secondary" disabled={!business || busy} disabledReason={!business ? "请先保存业务口径" : undefined} loadingText="正在提交草稿任务…" onClick={() => void submitDraft("business")}><Sparkles size={16} />AI 草稿</AsyncActionButton>
              <button className="button-secondary" disabled={!business?.ai_generated_content || busy} onClick={() => run(() => apiPost(`/scenario-business-mappings/${business!.id}/adopt-ai-draft`, {}), "已采用 AI 草稿")}><Check size={16} />采用草稿</button>
              <button className="button-primary" disabled={busy} onClick={saveBusiness}><Save size={16} />保存</button>
              <button className="button-secondary" disabled={!business} onClick={() => setShowBusinessEvidenceForm((value) => !value)}><Link2 size={16} />绑定证据</button>
            </div>
            {showBusinessEvidenceForm ? (
              <div className="border-t border-line bg-mist/60 p-5">
                <label className="text-xs font-medium text-slate-500" htmlFor="business-evidence">人工证据说明</label>
                <textarea className="control mt-1 min-h-20" id="business-evidence" onChange={(event) => setBusinessEvidenceText(event.target.value)} placeholder="填写脱敏的业务访谈结论或监管答疑依据" value={businessEvidenceText} />
                <button className="button-primary mt-2" disabled={!businessEvidenceText.trim() || busy} onClick={bindBusinessEvidence}><Link2 size={16} />确认绑定</button>
                {businessEvidences.length ? (
                  <div className="mt-3 space-y-2">
                    {businessEvidences.map((item) => (
                      <div className="rounded-lg border border-line bg-white p-2.5 text-xs shadow-xs" key={item.id}>
                        <strong className="text-ink">{item.source_name}</strong>
                        <p className="mt-1 text-slate-600">{item.evidence_summary || item.quoted_content || "-"}</p>
                      </div>
                    ))}
                  </div>
                ) : null}
              </div>
            ) : null}
          </section>

          <section className="panel overflow-hidden">
            <PanelTitle title="技术溯源" status={lineage?.tech_confirm_status || "未维护"} />
            <div className="grid gap-3 p-5 md:grid-cols-2">
              {[
                ["source_system_name", "来源系统"], ["source_database_name", "来源库"], ["source_schema_name", "来源 schema"],
                ["source_table_english_name", "来源表英文名"], ["source_table_chinese_name", "来源表中文名"],
                ["source_field_english_name", "来源字段英文名"], ["source_field_chinese_name", "来源字段中文名"],
                ["tech_owner", "技术口径确认人"],
              ].map(([key, label]) => <TextInput key={key} label={label} value={lineageForm[key] || ""} onChange={(value) => setLineageForm({ ...lineageForm, [key]: value })} />)}
              <Field label="处理逻辑类型">
                <select className="control" value={lineageForm.processing_logic_type} onChange={(e) => setLineageForm({ ...lineageForm, processing_logic_type: e.target.value })}>
                  {["direct", "default_value", "code_mapping", "concatenate", "calculate", "conditional", "manual_supplement", "external_data", "pending_confirmation"].map((item) => <option key={item}>{item}</option>)}
                </select>
              </Field>
              <TextInput label="置信度" value={lineageForm.confidence_level || "medium"} onChange={(value) => setLineageForm({ ...lineageForm, confidence_level: value })} />
              <Field label="处理逻辑" wide>
                <textarea className="control min-h-24" value={lineageForm.processing_logic} onChange={(e) => setLineageForm({ ...lineageForm, processing_logic: e.target.value })} />
              </Field>
              <Field label="备注" wide>
                <textarea className="control min-h-20" value={lineageForm.remarks} onChange={(e) => setLineageForm({ ...lineageForm, remarks: e.target.value })} />
              </Field>
              <Field label="AI 草稿" wide>
                <textarea className="control min-h-28 bg-mist/60" readOnly value={lineageForm.ai_generated_content} />
                {lineage && <MappingGenerationProvenance mappingType="scenario_technical" mappingId={lineage.id} draftText={lineage.ai_generated_content}/>}
              </Field>
              <Field label="最终技术口径" wide>
                <textarea className="control min-h-32" value={lineageForm.final_content} onChange={(e) => setLineageForm({ ...lineageForm, final_content: e.target.value })} />
              </Field>
              <Field label="待确认问题" wide>
                <textarea className="control min-h-20" value={lineageForm.open_questions} onChange={(e) => setLineageForm({ ...lineageForm, open_questions: e.target.value })} />
              </Field>
            </div>
            <div className="flex flex-wrap gap-2 border-t border-line px-5 py-4">
              <button className="button-secondary" onClick={recommend}><DatabaseZap size={16} />推荐来源字段</button>
              <AsyncActionButton actionStatus={draftAction.status} className="button-secondary" disabled={!lineage || busy} disabledReason={!lineage ? "请先保存技术溯源" : undefined} loadingText="正在提交草稿任务…" onClick={() => void submitDraft("technical")}><Sparkles size={16} />AI 草稿</AsyncActionButton>
              <button className="button-secondary" disabled={!lineage?.ai_generated_content || busy} onClick={() => run(() => apiPost(`/scenario-technical-lineages/${lineage!.id}/adopt-ai-draft`, {}), "已采用 AI 草稿")}><Check size={16} />采用草稿</button>
              <button className="button-primary" disabled={busy} onClick={saveLineage}><Save size={16} />保存</button>
              <button className="button-secondary" disabled={!lineage} onClick={() => setShowEvidenceForm((value) => !value)}><Link2 size={16} />绑定证据</button>
            </div>
            {showEvidenceForm ? (
              <div className="border-t border-line bg-mist/60 p-5">
                <label className="text-xs font-medium text-slate-500" htmlFor="technical-evidence">人工证据说明</label>
                <textarea className="control mt-1 min-h-20" id="technical-evidence" onChange={(event) => setEvidenceText(event.target.value)} placeholder="填写脱敏的来源依据、访谈结论或待核实说明" value={evidenceText} />
                <button className="button-primary mt-2" disabled={!evidenceText.trim() || busy} onClick={bindTechnicalEvidence}><Link2 size={16} />确认绑定</button>
                {technicalEvidences.length ? (
                  <div className="mt-3 space-y-2">
                    {technicalEvidences.map((item) => (
                      <div className="rounded-lg border border-line bg-white p-2.5 text-xs shadow-xs" key={item.id}>
                        <strong className="text-ink">{item.source_name}</strong>
                        <p className="mt-1 text-slate-600">{item.evidence_summary || item.quoted_content || "-"}</p>
                      </div>
                    ))}
                  </div>
                ) : null}
              </div>
            ) : null}
          </section>
        </div>

        <FieldCandidateRecall key={`${field.project_id}:${fieldId}:${scenarioId}`} projectId={field.project_id} fieldId={fieldId} scenarioId={scenarioId}
          onPrepared={item => {setRecommendations(old => [item, ...old.filter(row => row.id !== item.id)]);
            setRecommendationExecution({execution_kind: "deterministic"});
            setMessage("已加入下方来源候选。请先选择，再按需进行安全探查，最后人工采用；本次未改写技术来源。");}} />

        {(recommendations.length || knowledge.length || ragKnowledge.length || groundedAnswer) ? (
          <section className="mt-5 grid gap-5 xl:grid-cols-2">
            <div className="panel h-fit overflow-hidden">
              <div className="panel-header flex flex-wrap items-center justify-between gap-2">
                <h2 className="flex items-center gap-2 text-[15px] font-semibold text-ink">候选来源<span className="rounded bg-slate-100 px-2 py-0.5 text-[10px] font-normal text-slate-700">{aiExecutionPresentation(recommendationExecution).label}</span></h2>
                <div className="flex gap-2">
                  <select className="control" onChange={(e) => setDatasourceFilter(e.target.value)} value={datasourceFilter}>
                    <option value="">全部数据源</option>
                    {Array.from(new Set(recommendations.map((item) => item.recommended_source_system || ""))).filter(Boolean).map((value) => (
                      <option key={value}>{value}</option>
                    ))}
                  </select>
                  <select className="control" onChange={(e) => setSchemaFilter(e.target.value)} value={schemaFilter}>
                    <option value="">全部数据模式</option>
                    {Array.from(new Set(recommendations.map((item) => item.recommended_schema_name || ""))).filter(Boolean).map((value) => (
                      <option key={value}>{value}</option>
                    ))}
                  </select>
                </div>
              </div>
              <div className="panel-body">
                {recommendations.length ? (
                  <div className="space-y-3">
                    {recommendations
                      .filter((item) => (!datasourceFilter || item.recommended_source_system === datasourceFilter) && (!schemaFilter || item.recommended_schema_name === schemaFilter))
                      .map((item) => (
                        <div className="rounded-lg border border-line bg-white p-3 text-sm shadow-xs" key={item.id}>
                          <div className="flex items-center justify-between gap-3">
                            <strong className="text-ink">{item.recommended_source_system} / {item.recommended_database_name || "-"} / {item.recommended_schema_name}.{item.recommended_table_name}.{item.recommended_field_name}</strong>
                            <span className="shrink-0 text-sm font-semibold tabular-nums text-pine-600">{Math.round(item.score * 100)}%</span>
                          </div>
                          <p className="mt-1 text-xs text-slate-500">{item.data_type || "类型待确认"} / {item.nullable === false ? "非空" : "可空或未知"} / profile: {item.profile_status || "未探查"} / {item.recommendation_basis || "依据待确认"}</p>
                          <p className="mt-2 text-slate-600">{item.recommend_reason}</p>
                          <p className="mt-1 text-xs text-slate-500">{item.evidence_summary}</p>
                          {item.citation_summary_json?.length ? (
                            <div className="mt-2 rounded-lg border border-line bg-mist/60 p-2 text-xs">
                              <strong>知识引用</strong>
                              {field?<KnowledgeCitations items={item.citation_summary_json} projectId={field.project_id}/>:null}
                            </div>
                          ) : null}
                          <div className="mt-3 flex flex-wrap gap-2">
                            <button className="button-secondary" disabled={busy} onClick={() => void selectCatalogCandidate(item)}><Check size={16} />选择候选</button>
                            {item.catalog_column_id ? (
                              <button className="button-secondary" onClick={() => showProfileHistory(item)}><Clock3 size={16} />探查历史</button>
                            ) : null}
                            {item.catalog_column_id ? (
                              <AsyncActionButton actionStatus={profileAction.status} className="button-secondary" disabled={selectedRecommendationId !== item.id} disabledReason={selectedRecommendationId !== item.id ? "请先选择该候选字段" : undefined} onClick={() => void profileCatalogCandidate(item)}><DatabaseZap size={16} />执行安全探查</AsyncActionButton>
                            ) : null}
                            {item.catalog_column_id ? (
                              <button
                                className="button-primary"
                                disabled={busy || selectedRecommendationId !== item.id || !profileTask || profileTask.catalog_column_id !== item.catalog_column_id || !["completed", "partially_completed"].includes(profileTask.status) || profileTask.profile_result_json.total_count == null}
                                onClick={() => adoptCatalogCandidate(item)}
                              >
                                <Check size={16} />采用为技术来源
                              </button>
                            ) : null}
                          </div>
                          {profileTask?.catalog_column_id === item.catalog_column_id ? (
                            <pre className="mt-3 overflow-auto rounded-lg border border-line bg-mist/60 p-2 text-xs">{JSON.stringify(profileTask.profile_result_json, null, 2)}</pre>
                          ) : null}
                          {profileHistory && profileHistory.columnId === item.catalog_column_id ? <CandidateProfileHistory items={profileHistory.items} /> : null}
                        </div>
                      ))}
                  </div>
                ) : (
                  <div className="empty-state">
                    <DatabaseZap className="text-slate-300" size={28} />
                    <p>暂无候选来源，点击“从数据目录搜索”或“推荐来源字段”生成推荐</p>
                  </div>
                )}
              </div>
            </div>
            <div className="space-y-5">
              <div className="panel overflow-hidden">
                <div className="panel-header">
                  <h2 className="text-[15px] font-semibold text-ink">带出处知识</h2>
                </div>
                <div className="panel-body">
                  {ragKnowledge.length ? (
                    <div className="space-y-3">
                      {ragKnowledge.map((item) => (
                        <div className="rounded-lg border border-line bg-white p-3 text-sm shadow-xs" key={item.knowledge_unit_id}>
                          <div className="flex justify-between gap-3">
                            <strong className="text-ink">{item.title || knowledgeTypeLabel(item.knowledge_type)}</strong>
                            <span className="shrink-0 text-sm font-semibold tabular-nums text-pine-600">{Math.round(item.rerank_score * 100)}%</span>
                          </div>
                          <p className="mt-2 text-slate-600">{item.content}</p>
                          {field?<KnowledgeCitations items={[item]} projectId={field.project_id}/>:null}
                          <p className="mt-1 text-xs text-slate-500">{item.source_file_name} / {item.source_sheet_name || "-"} / {item.source_cell_range || (item.source_page_no ? `第 ${item.source_page_no} 页` : "-")}</p>
                          {rated[item.knowledge_unit_id] ? (
                            <p className="mt-2 text-sm text-pine-700">已反馈 · {rated[item.knowledge_unit_id]}</p>
                          ) : (
                            <fieldset disabled={savingFeedback} className="mt-2 flex flex-wrap gap-2">
                              <button className="button-secondary" onClick={() => submitFeedback(item.knowledge_unit_id, "correct")}>正确</button>
                              <button className="button-secondary" onClick={() => submitFeedback(item.knowledge_unit_id, "partially_correct")}>部分正确</button>
                              <button className="button-danger" onClick={() => submitFeedback(item.knowledge_unit_id, "incorrect")}>错误</button>
                            </fieldset>
                          )}
                        </div>
                      ))}
                    </div>
                  ) : (
                    <div className="empty-state">
                      <Search className="text-slate-300" size={28} />
                      <p>暂无检索结果，试试上方的“检索监管答疑”或“检索历史口径”</p>
                    </div>
                  )}
                </div>
              </div>
              {groundedAnswer ? (
                <div className="panel overflow-hidden">
                  <div className="panel-header">
                    <h2 className="text-[15px] font-semibold text-ink">字段解释与引用</h2>
                  </div>
                  <div className="panel-body">
                    <p className="mb-4 whitespace-pre-wrap break-words text-sm leading-7">{String(groundedAnswer.answer || "结论待确认。")}</p>
                    {field&&Array.isArray(groundedAnswer.citations)?<KnowledgeCitations items={groundedAnswer.citations as KnowledgeCitation[]} projectId={field.project_id}/>:null}
                    {Array.isArray(groundedAnswer.open_questions)?<ul className="mt-4 list-inside list-disc text-sm">{groundedAnswer.open_questions.map((q,i)=><li key={i}>{String(q)}</li>)}</ul>:null}
                  </div>
                </div>
              ) : null}
              {knowledge.length ? (
                <div className="panel overflow-hidden">
                  <div className="panel-header">
                    <h2 className="text-[15px] font-semibold text-ink">兼容历史结构化知识</h2>
                  </div>
                  <div className="panel-body space-y-3">
                    {knowledge.map((item) => (
                      <div className="rounded-lg border border-line bg-white p-3 text-sm shadow-xs" key={item.id}>
                        <strong className="text-ink">{knowledgeTypeLabel(item.knowledge_type)}</strong>
                        <p className="mt-2 text-slate-600">{item.business_explanation || "-"}</p>
                        <p className="mt-1 text-xs text-slate-500">{item.source_document_name} / {item.source_sheet_name} / {item.source_cell_range}</p>
                      </div>
                    ))}
                  </div>
                </div>
              ) : null}
            </div>
          </section>
        ) : null}
      </div>
    </main>
  );
}

function Meta({ label, value }: { label: string; value?: string | null }) {
  return (
    <div>
      <div className="text-xs font-medium text-slate-500">{label}</div>
      <div className="mt-1 line-clamp-3 text-sm text-ink">{value || "-"}</div>
    </div>
  );
}

function ReviewMeta({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-line bg-mist/60 p-3">
      <div className="text-xs font-medium text-slate-500">{label}</div>
      <div className="mt-1 text-sm font-medium text-ink">{value}</div>
    </div>
  );
}

function PanelTitle({ title, status }: { title: string; status: string }) {
  return (
    <div className="panel-header flex items-center justify-between gap-3">
      <h2 className="text-[15px] font-semibold text-ink">{title}</h2>
      <span className={statusBadgeClass(status)}>{status}</span>
    </div>
  );
}

function Field({ label, wide, children }: { label: string; wide?: boolean; children: React.ReactNode }) {
  return (
    <label className={wide ? "md:col-span-2" : ""}>
      <span className="mb-1 block text-xs font-medium text-slate-500">{label}</span>
      {children}
    </label>
  );
}

function TextInput({ label, value, onChange }: { label: string; value: string; onChange: (value: string) => void }) {
  return (
    <Field label={label}>
      <input className="control" onChange={(event) => onChange(event.target.value)} value={value} />
    </Field>
  );
}

function CandidateProfileHistory({ items }: { items: ColumnProfileSnapshot[] }) {
  return (
    <div className="mt-3 rounded-lg border border-line bg-mist/60 p-2 text-xs">
      {items.length
        ? items.map((snapshot) => (
            <div key={snapshot.id}>
              {new Date(snapshot.profile_date).toLocaleString()} · total {snapshot.total_count ?? "-"} · null rate {snapshot.null_rate ?? "-"} · distinct {snapshot.distinct_count ?? "-"}
            </div>
          ))
        : "暂无探查历史"}
    </div>
  );
}
