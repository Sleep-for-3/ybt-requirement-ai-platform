"use client";

import { AlertTriangle, PanelLeftClose, PanelLeftOpen, RefreshCw } from "lucide-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { useProjectWorkspace } from "@/components/ProjectContext";
import { RequirementScopePanel, type RequirementScope } from "@/components/requirement-workspace/RequirementScopePanel";
import { RequirementSnapshotsPanel } from "@/components/requirement-workspace/RequirementSnapshotsPanel";
import { RequirementScriptPanel, type ScriptBasis } from "@/components/requirement-workspace/RequirementScriptPanel";
import { RequirementGenerationPanel } from "@/components/requirement-workspace/RequirementGenerationPanel";
import { RequirementGapResolver } from "@/components/requirement-workspace/RequirementGapResolver";
import { RequirementDocumentAssistance } from "@/components/requirement-workspace/RequirementDocumentAssistance";
import { RequirementDeliveryPanel } from "@/components/requirement-workspace/RequirementDeliveryPanel";
import { RequirementRuntimeFactsPanel } from "@/components/requirement-workspace/RequirementRuntimeFactsPanel";
import { RequirementTemplateExportPanel } from "@/components/requirement-workspace/RequirementTemplateExportPanel";
import { RequirementUatPanel } from "@/components/requirement-workspace/RequirementUatPanel";
import { RequirementRecheckPanel } from "@/components/requirement-workspace/RequirementRecheckPanel";
import { diffRequirementContent, type SnapshotDiff } from "@/lib/snapshot-diff";
import { DocumentPreview, type ExportOutcome, type RequirementGap, type RequirementResourceSummary } from "@/components/requirement-workspace/DocumentPreview";
import { EvidenceDrawer } from "@/components/requirement-workspace/EvidenceDrawer";
import { RequirementInputPanel } from "@/components/requirement-workspace/RequirementInputPanel";
import type { FieldWorkspaceRecord, SourceMappingIndex } from "@/components/requirement-workspace/types";
import { useJobPolling } from "@/hooks/useJobPolling";
import { useUnsavedChanges } from "@/hooks/useUnsavedChanges";
import { progressLabel, requirementProgress } from "@/lib/requirement-progress.mjs";
import {
  BackgroundJobSummary,
  MappingEvidence,
  TargetTable,
  ProductScenario,
  MartTable,
  MartField,
  MartToYbtMapping,
  RequirementWorkspaceFieldDetail,
  RequirementWorkspaceRecordSummary,
  ScenarioBusinessMapping,
  ScenarioTechnicalLineage,
  SourceToMartMapping,
  apiDownload,
  apiGet,
  apiPost,
  uploadFormDownload
} from "@/lib/api";
import { workspaceEvidenceOptions, workspaceFieldOptions, workspaceProjectionOptions, workspaceQueryKeys } from "@/lib/workspace-queries";
import { buildAdoptDraftPayload, extractConflictComparison } from "@/lib/scenario-edit-guard.mjs";
import { describeError, describeUserMessage } from "@/lib/user-message.mjs";

export function RequirementWorkspace() {
  const { projectId, selectedProject } = useProjectWorkspace();
  const queryClient = useQueryClient();
  const [requirement, setRequirement] = useState<RequirementScope | null>(null);
  const pendingReturnField = useRef<number | null>(null);
  // 深链里的 fieldId 也要让右侧文档预览知道（否则只会选中左侧字段，不定位、不切页签）。
  const [initialFocusFieldId, setInitialFocusFieldId] = useState<number | null>(null);
  // 从看板「待采纳」进来时，直接把第一条待采纳候选的抽屉打开：否则用户还要自己找轮次、找条目。
  const [autoOpenPendingCandidate, setAutoOpenPendingCandidate] = useState(false);
  const [scopeDirty, setScopeDirty] = useState(false);
  const [tableId, setTableId] = useState<number | null>(null);
  const [fieldId, setFieldId] = useState<number | null>(null);
  const [scenarioId, setScenarioId] = useState<number | null>(null);
  const [generating, setGenerating] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [adoptConflict, setAdoptConflict] = useState<{
    side: "business" | "technical";
    label: string;
    code: string;
    message: string;
    serverFinalContent: string;
    serverAiDraft: string;
    localSnapshot: { final_content?: string; ai_generated_content?: string };
  } | null>(null);
  const [evidenceOpen, setEvidenceOpen] = useState(false);
  const [inputPanelPreference, setInputPanelPreference] = useState<boolean | null>(null);
  const inputPanelOpen = inputPanelPreference ?? (!requirement || autoOpenPendingCandidate);
  const [editorDirty, setEditorDirty] = useState(false);
  const [businessJobId, setBusinessJobId] = useState<number | null>(null);
  const [technicalJobId, setTechnicalJobId] = useState<number | null>(null);
  const [businessJobSeed, setBusinessJobSeed] = useState<BackgroundJobSummary | null>(null);
  const [technicalJobSeed, setTechnicalJobSeed] = useState<BackgroundJobSummary | null>(null);
  const [activeTab, setActiveTab] = useState<"structured" | "lineage" | "evidence" | "questions" | "document">("structured");
  // B11: register the workspace's own dirty flags with the shared registry so the tab-level
  // guard (refresh/close) and other navigation paths can see them, in addition to the local
  // per-handler confirms below that already protect field/table/scenario switches.
  useUnsavedChanges(`requirement-editor:${projectId ?? "none"}:${requirement?.id ?? "new"}`, editorDirty);
  useUnsavedChanges(`requirement-scope:${projectId ?? "none"}:${tableId ?? "none"}:${scenarioId ?? "none"}`, scopeDirty);
  const generationContext = `${projectId}:${tableId}:${scenarioId}:${fieldId}:${requirement?.id || "new"}:${requirement?.version || 0}`;
  const generationContextRef = useRef(generationContext);
  generationContextRef.current = generationContext;
  const generationSequence = useRef(0);
  const generationFlight = useRef<{context:string; sequence:number} | null>(null);
  useEffect(() => {
    // A response from a previous visit must not become current after switching back.
    generationSequence.current += 1;
    generationFlight.current = null;
    setGenerating(false);
    return () => { generationSequence.current += 1; };
  }, [generationContext]);
  const projectionQuery = useQuery({
    ...workspaceProjectionOptions(projectId || 0, tableId, scenarioId),
    enabled:Boolean(projectId)
  });
  const projection = projectionQuery.data;
  const scopedDocument = useQuery({
    queryKey: ["requirement-document", projectId, requirement?.id, requirement?.version, tableId, scenarioId],
    enabled: Boolean(projectId && requirement && requirement.project_id === projectId && requirement.target_table_id === tableId && requirement.scenario_id === scenarioId),
    queryFn: ({signal}) => apiGet<{
      fields: (RequirementWorkspaceFieldDetail & {evidence?:MappingEvidence[];path_confirmed?:boolean;
        confirmed_path?:FieldWorkspaceRecord["confirmedPath"]})[];
      content_hash: string;
      script_basis?: ScriptBasis;
      assessment: "unassessed" | "gaps" | "clear";
      gaps: RequirementGap[];
      resources: RequirementResourceSummary[];
      revision?: {content_version:number;status:string;content_hash:string};
      target_table?:TargetTable;scenario?:ProductScenario;mart_tables?:MartTable[];mart_fields?:MartField[];
    }>(`/projects/${projectId}/requirements/${requirement?.id}/document`, {signal})
  });
  const detailQuery = useQuery({
    ...workspaceFieldOptions(projectId || 0, fieldId || 0, scenarioId),
    enabled:Boolean(projectId && fieldId)
  });
  const evidenceQuery = useQuery({
    ...workspaceEvidenceOptions(projectId || 0, fieldId || 0, scenarioId),
    enabled:Boolean(projectId && fieldId && evidenceOpen && !requirement)
  });

  const tables = projection?.tables || [];
  const scenarios = projection?.scenarios || [];
  const assetSummary = projection?.asset_summary || { business_system_count: 0, datasource_count: 0, healthy_datasource_count: 0, mart_table_count: 0 };
  const martTables = requirement ? scopedDocument.data?.mart_tables || [] : projection?.mart_tables || [];
  const martFields = requirement ? scopedDocument.data?.mart_fields || [] : projection?.mart_fields || [];
  const questions = projection?.question_summaries || [];
  const fields = useMemo(() => (projection?.records || []).map((item) => summaryTargetField(item)), [projection?.records]);
  const summaryRecords = useMemo(() => (projection?.records || []).map((item) => summaryWorkspaceRecord(item, scenarioId)), [projection?.records, scenarioId]);
  const summarySourceMappings = useMemo(() => summarySourceMappingIndex(projection?.records || []), [projection?.records]);
  const allRecords = useMemo(() => mergeSelectedDetail(summaryRecords, detailQuery.data || null), [summaryRecords, detailQuery.data]);
  const sourceMappings = useMemo(() => requirement
    ? Object.assign({}, ...(scopedDocument.data?.fields || []).map(record => record.source_mappings))
    : ({...summarySourceMappings, ...(detailQuery.data?.source_mappings || {})}), [requirement, scopedDocument.data, summarySourceMappings, detailQuery.data]);
  const records: FieldWorkspaceRecord[] = requirement
    ? (scopedDocument.data?.fields || []).map(record => ({field:record.field, business:record.business || null, lineage:record.lineage || null,
        martMappings:record.mart_mappings,pathConfirmed:record.path_confirmed,confirmedPath:record.confirmed_path}))
    : allRecords;
  const selectedTable = requirement ? scopedDocument.data?.target_table || null : tables.find((table) => table.id === tableId) || null;
  const selectedScenario = requirement ? scopedDocument.data?.scenario || null : scenarios.find((scenario) => scenario.id === scenarioId) || null;
  const selectedRecord = records.find((record) => record.field.id === fieldId) || null;
  const selectedField = selectedRecord?.field || fields.find((field) => field.id === fieldId) || null;
  const tableQuestions = questions.filter((question) => question.target_table_id === tableId && (!question.scenario_id || question.scenario_id === scenarioId));
  const selectedEvidence = requirement ? scopedDocument.data?.fields.find(item=>item.field.id===fieldId)?.evidence || [] : evidenceQuery.data || [];
  const evidenceCountByField = useMemo(() => requirement
    ? Object.fromEntries((scopedDocument.data?.fields || []).map(item=>[item.field.id,item.evidence?.length||0]))
    : Object.fromEntries((projection?.records || []).map((item) => [item.field.id, item.evidence_count])), [requirement, scopedDocument.data, projection?.records]);
  const refreshWorkspace = useCallback(async () => {
    if (!projectId) return;
    await Promise.all([
      queryClient.invalidateQueries({queryKey:workspaceQueryKeys.project(projectId)}),
      queryClient.invalidateQueries({queryKey:["requirement-document", projectId]}),
      queryClient.invalidateQueries({queryKey:["requirement-table-lineage", projectId]})
    ]);
  }, [projectId, queryClient]);

  const businessJob = useJobPolling(businessJobId, { initialJob: businessJobSeed, onTerminal: () => { void refreshWorkspace(); } }) || businessJobSeed;
  const technicalJob = useJobPolling(technicalJobId, { initialJob: technicalJobSeed, onTerminal: () => { void refreshWorkspace(); } }) || technicalJobSeed;

  useEffect(() => {
    setRequirement(null); setScopeDirty(false);
  }, [projectId, tableId, scenarioId]);
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const sameProject = Number(params.get("projectId")) === projectId;
    const positiveId = (key: string) => {const id = Number(params.get(key)); return sameProject && Number.isSafeInteger(id) && id > 0 ? id : null;};
    pendingReturnField.current = positiveId("fieldId");
    setInitialFocusFieldId(positiveId("fieldId"));
    setAutoOpenPendingCandidate(params.get("pendingCandidate") === "1");
    setTableId(positiveId("tableId")); setFieldId(null); setScenarioId(positiveId("scenarioId")); setEvidenceOpen(false); setError(""); setNotice("");
    setActiveTab("structured");
    setInputPanelPreference(null);
  }, [projectId]);
  useEffect(() => {
    if (!projectId || !projection) return;
    const nextTableId = tableId && projection.tables.some((item) => item.id === tableId) ? tableId : projection.selected_target_table_id || null;
    const nextScenarioId = scenarioId && projection.scenarios.some((item) => item.id === scenarioId) ? scenarioId : projection.selected_scenario_id || null;
    if (nextTableId !== tableId || nextScenarioId !== scenarioId) {
      setTableId(nextTableId); setScenarioId(nextScenarioId);
    }
    const recentBusiness = projection.recent_jobs.find((job) => job.job_type === "batch_ai_generation_business") || null;
    const recentTechnical = projection.recent_jobs.find((job) => job.job_type === "batch_ai_generation_technical") || null;
    setBusinessJobSeed(recentBusiness); setBusinessJobId(recentBusiness?.id || null);
    setTechnicalJobSeed(recentTechnical); setTechnicalJobId(recentTechnical?.id || null);
    if (!projection.tables.length) setNotice("当前项目没有目标表，请先导入并应用一表通监管模板。");
  }, [projectId, projection, queryClient, scenarioId, tableId]);
  useEffect(() => {
    if (!fields.length) { setFieldId(null); return; }
    if (projection?.selected_target_table_id !== tableId) return;
    const requested = pendingReturnField.current;
    const allowed = requirement ? fields.filter(field => requirement.field_ids.includes(field.id)) : fields;
    if (requested && allowed.some(field => field.id === requested)) {
      pendingReturnField.current = null;
      setFieldId(requested);
      return;
    }
    setFieldId((current) => current && allowed.some((field) => field.id === current) ? current : allowed[0]?.id || null);
  }, [fields, requirement, projection?.selected_target_table_id, tableId]);
    function guardUnsaved(action: () => void) {
    if (editorDirty && !window.confirm("当前字段有未保存修改。放弃修改并切换吗？")) return;
    setEditorDirty(false);
    action();
  }

    function changeTable(nextTableId: number | null) {
    if (scopeDirty && !window.confirm("需求说明尚未保存，确定放弃并切换？")) return;
    guardUnsaved(() => {
      if (projectId && nextTableId) void queryClient.prefetchQuery(workspaceProjectionOptions(projectId, nextTableId, scenarioId));
      setTableId(nextTableId); setFieldId(null);
    });
  }

  function changeScenario(nextScenarioId: number | null) {
    if (scopeDirty && !window.confirm("需求说明尚未保存，确定放弃并切换？")) return;
    guardUnsaved(() => {
      if (projectId) void queryClient.prefetchQuery(workspaceProjectionOptions(projectId, tableId, nextScenarioId));
      setScenarioId(nextScenarioId);
    });
  }

  function changeField(nextFieldId: number) {
    if (!fields.some(field => field.id === nextFieldId) || (requirement && !requirement.field_ids.includes(nextFieldId))) return;
    guardUnsaved(() => {
      if (projectId) void queryClient.prefetchQuery(workspaceFieldOptions(projectId, nextFieldId, scenarioId));
      setFieldId(nextFieldId);
    });
  }

  function selectRequirement(next: RequirementScope | null, options?: { userSwitch?: boolean }) {
    // F01: one decision function for every requirement switch, evaluated before any state change.
    // The panel calls it as ``confirmSwitch`` prior to touching its own state, so a cancelled switch
    // leaves the left-hand panel, the field range, the body text and both dirty flags untouched.
    // ``userSwitch`` marks the call that already passed that gate, so the confirm is asked once.
    if (options?.userSwitch) {
      if (next?.id !== requirement?.id) setScopeDirty(false);
      setEditorDirty(false);
      setRequirement(next);
      return;
    }
    if (!canLeaveCurrentEdits()) return;
    if (next?.id !== requirement?.id) setScopeDirty(false);
    setEditorDirty(false);
    setRequirement(next);
  }

  function canLeaveCurrentEdits(): boolean {
    // Scope edits and field edits are two different unsaved states; the user must clear both before
    // a switch is allowed, so the same predicate drives the panel gate and every internal switch.
    if (scopeDirty && !window.confirm("需求说明尚未保存，确定放弃并切换？")) return false;
    if (editorDirty && !window.confirm("当前字段有未保存修改。放弃修改并切换吗？")) return false;
    return true;
  }

  async function generateDrafts() {
    if (!projectId || !selectedField || !scenarioId) return;
    if (scopeDirty) { setError("请先保存需求说明。"); return; }
    if (requirement) { setError("该需求的范围生成暂不可用；已有内容仍可查看、编辑和导出草稿。"); return; }
    if (editorDirty) { setError("请先保存当前人工修改，再触发 AI 草稿任务。"); return; }
    if (generationFlight.current?.context === generationContext) return;
    const sequence = ++generationSequence.current;
    generationFlight.current = {context:generationContext, sequence};
    const isCurrent = () => generationSequence.current === sequence && generationContextRef.current === generationContext;
    setGenerating(true); setError(""); setNotice("");
    try {
      let business = selectedRecord?.business || null;
      if (!business) {
        business = await apiPost<ScenarioBusinessMapping>(`/target-fields/${selectedField.id}/scenarios/${scenarioId}/business-mapping`, {
          business_definition: selectedField.regulatory_refined_definition || selectedField.regulatory_description || selectedField.field_definition || null
        });
      }
      if (!isCurrent()) return;
      let lineage = selectedRecord?.lineage || null;
      if (!lineage) {
        lineage = await apiPost<ScenarioTechnicalLineage>(`/target-fields/${selectedField.id}/scenarios/${scenarioId}/technical-lineage`, {
          business_mapping_id: business.id,
          processing_logic_type: "pending_confirmation"
        });
      }
      if (!isCurrent()) return;
      const [nextBusinessJob, nextTechnicalJob] = await Promise.all([
        apiPost<BackgroundJobSummary>(`/projects/${projectId}/batch/generate-business-drafts`, { field_ids: [selectedField.id], scenario_id: scenarioId }),
        apiPost<BackgroundJobSummary>(`/projects/${projectId}/batch/generate-technical-drafts`, { field_ids: [selectedField.id], scenario_id: scenarioId })
      ]);
      if (!isCurrent()) return;
      setBusinessJobSeed(nextBusinessJob); setBusinessJobId(nextBusinessJob.id);
      setTechnicalJobSeed(nextTechnicalJob); setTechnicalJobId(nextTechnicalJob.id);
      setNotice("当前字段的草稿任务已提交；生成结果仍需核验。");
      await refreshWorkspace();
    } catch (cause) {
      if (isCurrent()) setError(readError(cause, "AI 分析任务提交失败，现有人工口径未被修改"));
    } finally {
      if (isCurrent()) { generationFlight.current = null; setGenerating(false); }
    }
  }

  async function adoptDraft(kind: "business" | "technical") {
    const mapping = kind === "business" ? selectedRecord?.business : selectedRecord?.lineage;
    if (!mapping) return;
    setAdoptConflict(null);
    setError("");
    try {
      const payload = await buildAdoptDraftPayload(mapping);
      const path = kind === "business" ? `/scenario-business-mappings/${mapping.id}/adopt-ai-draft` : `/scenario-technical-lineages/${mapping.id}/adopt-ai-draft`;
      await apiPost(path, payload);
      setNotice(`${kind === "business" ? "业务口径" : "技术溯源"} AI 草稿已显式采用为人工可编辑内容，尚未确认。`);
      await refreshWorkspace();
    } catch (cause) {
      const conflict = extractConflictComparison(cause, {
        ai_generated_content: mapping.ai_generated_content || "",
        final_content: mapping.final_content || "",
      });
      if (conflict) {
        setAdoptConflict({
          side: kind,
          label: kind === "business" ? "业务口径" : "技术溯源",
          ...conflict,
        });
        setError(conflict.message);
      } else {
        setError(readError(cause, "采用 AI 草稿失败"));
      }
    }
  }

  function saveBlob(blob: Blob, fileName: string) {
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a"); anchor.href = url; anchor.download = fileName; anchor.click();
    URL.revokeObjectURL(url);
  }

  async function exportWorkbook() {
    if (!projectId || !tableId) return;
    if (scopeDirty) { setError("请先保存需求说明后导出。"); return; }
    setExporting(true); setError("");
    try {
      const file = await apiDownload(`/target-tables/${tableId}/export/traceability-workbook`);
      saveBlob(file.blob, file.fileName); setNotice(`已生成 ${file.fileName}`);
    } catch (cause) { setError(readError(cause, "需求文档导出失败")); }
    finally { setExporting(false); }
  }

  // 与最近一次冻结的快照逐字段比口径，回答"这版和上版差在哪"。
  // 读取失败时返回 null 而不是抛错：预检是"看一眼再决定"，不该因为它拿不到数据就挡住导出。
  async function loadSnapshotDiff(): Promise<SnapshotDiff | null> {
    if (!projectId || !requirement) return null;
    const current = scopedDocument.data;
    if (!current) return null;
    const snapshots = await apiGet<{ id: number; requirement_id: number }[]>(`/projects/${projectId}/requirements/${requirement.id}/snapshots`);
    const latest = snapshots?.[0];
    if (!latest) return null;
    const frozen = await apiGet<{ id: number; content: unknown; content_hash: string }>(`/projects/${projectId}/requirements/${requirement.id}/snapshots/${latest.id}/content`);
    return diffRequirementContent(
      frozen.content as Parameters<typeof diffRequirementContent>[0],
      current as unknown as Parameters<typeof diffRequirementContent>[1],
      latest.id,
      Boolean(frozen.content_hash) && frozen.content_hash === current.content_hash,
    );
  }

  // 需求模式的导出必须先冻结：编辑态内容每次都可能不同，评审拿到文件后无法复现。
  async function downloadExportArtifact(artifactId: string) {
    if (!projectId || !requirement) return;
    try {
      const file = await apiDownload(`/projects/${projectId}/requirements/${requirement.id}/render-artifacts/${artifactId}/download`);
      saveBlob(file.blob, file.fileName);
      setNotice(`已下载 ${file.fileName}`);
    } catch (cause) { setError(readError(cause, "下载导出文件失败")); }
  }

  async function freezeAndExport(options: { format: "xlsx" | "docx"; layout: "survey" | "standard" }): Promise<ExportOutcome | null> {
    if (!projectId || !requirement) return null;
    if (scopeDirty) { setError("请先保存需求说明后再导出。"); return null; }
    const contentHash = scopedDocument.data?.content_hash;
    if (!contentHash) { setError("当前内容尚未加载完成，无法冻结导出。"); return null; }
    setExporting(true); setError("");
    try {
      const form = new FormData();
      form.append("format", options.format);
      form.append("layout", options.layout);
      form.append("expected_version", String(requirement.version));
      form.append("expected_hash", contentHash);
      const file = await uploadFormDownload(`/projects/${projectId}/requirements/${requirement.id}/freeze-and-export`, form);
      saveBlob(file.blob, file.fileName);
      const outcome: ExportOutcome = {
        fileName: file.fileName,
        snapshotId: file.headers["x-requirement-snapshot-id"] || "未返回",
        snapshotCreated: file.headers["x-requirement-snapshot-created"] === "true",
        artifactId: file.headers["x-requirement-render-artifact-id"] || "未返回",
        fileSha256: file.headers["x-requirement-rendered-file-sha256"] || "未返回",
        qualityGate: file.headers["x-requirement-quality-gate"] || "",
        groundingCoverage: file.headers["x-requirement-grounding-coverage"] || "",
        groundingReasonCount: file.headers["x-requirement-grounding-reason-count"] || "",
      };
      setNotice(`已冻结并导出 ${file.fileName}（快照 #${outcome.snapshotId}）`);
      await refreshWorkspace();
      return outcome;
    } catch (cause) { setError(readError(cause, "冻结并导出失败")); return null; }
    finally { setExporting(false); }
  }

  if (!projectId) {
    return <div className="p-6"><div className="empty-state min-h-[420px]"><AlertTriangle className="text-gold-400" size={32} /><p>当前未选择项目</p><p className="text-xs">请先在顶栏选择一个真实项目，再进入需求文档工作台。</p></div></div>;
  }

  if (projectionQuery.isPending) return <WorkspaceSkeleton />;

  const queryError = projectionQuery.error ? readError(projectionQuery.error, "无法加载当前项目，请确认后端服务和项目权限") : scopedDocument.error ? readError(scopedDocument.error, "无法加载需求文档，请检查项目权限后刷新") : detailQuery.error ? readError(detailQuery.error, "无法加载当前字段详情") : "";
  // F03: in requirement mode the progress must come from the *current requirement's* own field
  // scope, not from the shared whole-table projection (which listed every field of the table and
  // made 1-of-8 look complete, or 2-of-2 that were done look incomplete).
  const progressRecords = requirement ? records : summaryRecords;
  const progressScope: "requirement" | "shared" = requirement ? "requirement" : "shared";
  const progress = requirementProgress(progressRecords);
  return (
    <>
      <main className="min-w-0">
        <div className="border-b border-line bg-white px-5 py-4">
          <div className="flex items-end gap-4">
            <div className="min-w-0 flex-1"><h1 className="break-words text-lg font-semibold text-ink">{requirement?.name || "监管需求文档"}</h1><p className="break-words text-xs text-slate-500">{selectedProject?.name}</p></div>
            <button className="button-secondary" disabled={projectionQuery.isFetching} onClick={() => { void refreshWorkspace(); }} type="button"><RefreshCw size={15} />{projectionQuery.isFetching?"刷新中…":"刷新"}</button>
          </div>
        </div>
        <div className="px-5 pt-4">
          <StepBar hasTable={Boolean(tableId)} hasScenario={Boolean(scenarioId)} hasDraft={progress.draftComplete} hasFinal={progress.finalComplete} draftProgress={progressLabel(progress.draftCount, progress.total)} finalProgress={progressLabel(progress.finalCount, progress.total)} scope={progressScope} />
          {error || queryError ? <div className="mt-3 flex items-start gap-2 rounded-lg border border-coral-200 bg-coral-50 px-3 py-2 text-sm text-coral-700" role="alert"><AlertTriangle className="mt-0.5 shrink-0" size={16} />{error || queryError}</div> : null}
          {notice ? <div className="mt-3 rounded-lg border border-pine-100 bg-pine-50 px-3 py-2 text-sm text-pine-800">{notice}</div> : null}
          {adoptConflict ? (
            <div className="mt-3 rounded-lg border border-amber-300 bg-amber-50 p-3 text-xs text-amber-950" role="alert">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <strong>{adoptConflict.label}系统候选或记录已更新，未覆盖人工内容、审核状态未改变</strong>
                <button className="button-secondary h-7 px-2 text-[11px]" onClick={() => { setAdoptConflict(null); void refreshWorkspace(); }} type="button">
                  <RefreshCw size={12} />刷新加载最新候选与版本
                </button>
              </div>
              <p className="mt-1">{adoptConflict.message}</p>
              <div className="mt-2 grid gap-2 md:grid-cols-2">
                <div className="rounded border border-amber-200 bg-white p-2">
                  <p className="text-[10px] font-semibold text-slate-500">当前窗口看到的系统候选</p>
                  <pre className="mt-1 whitespace-pre-wrap break-words text-[11px] text-slate-700">{adoptConflict.localSnapshot.ai_generated_content || "（空）"}</pre>
                </div>
                <div className="rounded border border-amber-200 bg-white p-2">
                  <p className="text-[10px] font-semibold text-slate-500">服务端最新系统候选 / 当前人工最终内容</p>
                  <pre className="mt-1 whitespace-pre-wrap break-words text-[11px] text-slate-800">{`最新候选：\n${adoptConflict.serverAiDraft || "（空）"}\n\n当前人工稿：\n${adoptConflict.serverFinalContent || "（空）"}`}</pre>
                </div>
              </div>
            </div>
          ) : null}
        </div>
        <div className={`grid min-w-0 items-start gap-4 p-4 sm:p-5 ${inputPanelOpen ? "lg:grid-cols-[minmax(280px,340px)_minmax(0,1fr)]" : ""}`}>
          {/* F10: one grid child. The toggle stays in an always-visible header and only the panel
              *content* is hidden, so collapsing can never remove the way back at any width. */}
          <div className="min-w-0">
          <div className="mb-2 flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-600">分析范围与资产</span>
            <button aria-expanded={inputPanelOpen} className="button-secondary h-8 px-2.5 text-xs" onClick={() => setInputPanelPreference(!inputPanelOpen)} type="button">
              {inputPanelOpen ? <PanelLeftClose size={14} /> : <PanelLeftOpen size={14} />}
              {inputPanelOpen ? "收起" : "展开"}
            </button>
          </div>
          <div className={inputPanelOpen ? "" : "hidden"}>
          <RequirementScopePanel key={`${projectId}:${tableId}:${scenarioId}`} projectId={projectId} tableId={tableId} scenarioId={scenarioId} fields={fields} onSelect={selectRequirement} onDirty={setScopeDirty} contentVersion={scopedDocument.data?.revision?.content_version} confirmSwitch={canLeaveCurrentEdits} />
          {requirement ? <RequirementScriptPanel key={`scripts:${projectId}:${requirement.id}:${scopedDocument.data?.revision?.content_version||0}`} projectId={projectId}
            requirementId={requirement.id} contentVersion={scopedDocument.data?.revision?.content_version||0}
            fields={records.map(record=>record.field)} dirty={scopeDirty||editorDirty}
            locked={Boolean(scopedDocument.data?.revision&&scopedDocument.data.revision.status!=="draft")}
            basis={scopedDocument.data?.script_basis} onChanged={()=>{void refreshWorkspace();}}/> : null}
          {requirement ? <RequirementGenerationPanel key={`generation:${projectId}:${requirement.id}`} projectId={projectId} autoOpenPending={autoOpenPendingCandidate}
            requirementId={requirement.id} contentVersion={scopedDocument.data?.revision?.content_version||0}
            currentFieldId={fieldId} fields={records.map(record=>record.field)} dirty={scopeDirty||editorDirty}
            onSelectField={changeField} onChanged={()=>{setEditorDirty(false);void refreshWorkspace();}}/> : null}
          {requirement ? <RequirementDocumentAssistance key={`document-assistance:${projectId}:${requirement.id}:${scopedDocument.data?.revision?.content_version||0}`} projectId={projectId} requirementId={requirement.id} contentVersion={scopedDocument.data?.revision?.content_version||0} dirty={scopeDirty||editorDirty}/> : null}
          {requirement ? <RequirementSnapshotsPanel key={`snapshots:${projectId}:${requirement.id}`} projectId={projectId} requirementId={requirement.id} version={requirement.version} contentHash={scopedDocument.isFetching?undefined:scopedDocument.data?.content_hash} dirty={scopeDirty||editorDirty} /> : null}
          {requirement ? <section className="panel mb-3 p-4" aria-label="需求完整性评估">
            <h2 className="text-sm font-semibold">需求缺口</h2>
            {scopedDocument.isError ? <p role="alert">评估加载失败，不能判断是否可交付。<button onClick={()=>void scopedDocument.refetch()}>重试</button></p>
              : !scopedDocument.data ? <p role="status">正在评估需求范围…</p>
              : <RequirementGapList
                  projectId={projectId}
                  requirementId={requirement.id}
                  contentVersion={scopedDocument.data?.revision?.content_version}
                  gaps={scopedDocument.data.gaps}
                  assessment={scopedDocument.data.assessment}
                  onSelectField={changeField}
                  onChanged={()=>{setEditorDirty(false);void refreshWorkspace();}}
                />}
          </section> : null}
          {requirement ? <RequirementRuntimeFactsPanel key={`runtime-facts:${projectId}:${requirement.id}`} projectId={projectId} requirementId={requirement.id} /> : null}
          {requirement ? <RequirementTemplateExportPanel key={`template-export:${projectId}:${requirement.id}`} projectId={projectId} requirementId={requirement.id} /> : null}
          {requirement ? <RequirementDeliveryPanel key={`delivery:${projectId}:${requirement.id}`} projectId={projectId}
            requirementId={requirement.id} contentVersion={scopedDocument.data?.revision?.content_version||0}
            contentHash={scopedDocument.data?.revision?.content_hash} dirty={scopeDirty||editorDirty}
            onChanged={()=>{setEditorDirty(false);void refreshWorkspace();}}/> : null}
          {requirement && scopedDocument.data?.script_basis ? <RequirementUatPanel key={`uat:${projectId}:${requirement.id}`}
            projectId={projectId} requirementId={requirement.id} contentVersion={scopedDocument.data?.revision?.content_version||0}
            dirty={scopeDirty||editorDirty}/> : null}
          {requirement && scopedDocument.data?.script_basis ? <RequirementRecheckPanel key={`recheck:${projectId}:${requirement.id}`}
            projectId={projectId} requirementId={requirement.id} contentVersion={scopedDocument.data?.revision?.content_version||0}
            dirty={scopeDirty||editorDirty} onChanged={()=>{void refreshWorkspace();}}/> : null}
          {inputPanelOpen ? <RequirementInputPanel
            assetSummary={assetSummary}
            businessJob={businessJob}
            fieldId={fieldId}
            fields={fields}
            generating={generating}
            onFieldChange={changeField}
            onGenerate={() => void generateDrafts()}
            onScenarioChange={changeScenario}
            onTableChange={changeTable}
            scenarioId={scenarioId}
            scenarios={scenarios}
            selectedBusiness={selectedRecord?.business || null}
            selectedField={selectedField}
            selectedLineage={selectedRecord?.lineage || null}
            tableId={tableId}
            tables={tables}
            technicalJob={technicalJob}
            requirementMode={Boolean(requirement)}
          /> : null}
          </div>
          </div>
          <div className="relative min-w-0">
            {detailQuery.isFetching ? <div className="absolute inset-x-0 top-0 z-20 flex h-14 items-center justify-center border-b border-line bg-white/90 text-xs text-slate-500 backdrop-blur">正在读取字段口径与来源映射…</div> : null}
            {requirement && scopedDocument.isPending ? <p className="p-3 text-sm text-slate-500" role="status">正在读取需求文档…</p> : scopedDocument.isError && requirement ? null : <DocumentPreview
              initialFocusFieldId={initialFocusFieldId}
              requirementId={requirement?.id}
              requirementBackground={requirement?.background}
              requirementScope={requirement || undefined}
              requirementGaps={scopedDocument.isError?undefined:scopedDocument.data?.gaps}
              requirementResources={scopedDocument.data?.resources}
              contentVersion={scopedDocument.data?.revision?.content_version}
              contentStatus={scopedDocument.data?.revision?.status}
              activeTab={activeTab}
              detailReady={Boolean(detailQuery.data)}
              editorDirty={editorDirty}
              evidenceCountByField={evidenceCountByField}
              evidenceForSelected={fieldId ? evidenceCountByField[fieldId] || 0 : 0}
              exporting={exporting}
              martFields={martFields}
              martTables={martTables}
              onAdoptBusiness={() => void adoptDraft("business")}
              onAdoptTechnical={() => void adoptDraft("technical")}
              onEditorDirtyChange={setEditorDirty}
              onEditorError={setError}
              onEditorNotice={setNotice}
              onEditorSaved={() => { setEditorDirty(false); setNotice(requirement ? "本需求内容版本已保存，尚未审核确认。" : "人工内容已保存。"); void refreshWorkspace(); }}
              onExport={() => void exportWorkbook()}
              onFreezeAndExport={requirement ? freezeAndExport : undefined}
              onDownloadArtifact={requirement ? downloadExportArtifact : undefined}
              snapshotDiffLoader={requirement ? loadSnapshotDiff : undefined}
              onSelectField={changeField}
              onShowEvidence={() => setEvidenceOpen(true)}
              onTabChange={setActiveTab}
              projectName={selectedProject?.name || "当前项目"}
              questions={tableQuestions}
              records={records}
              scenario={selectedScenario}
              selectedFieldId={fieldId}
              sourceMappings={sourceMappings}
              table={selectedTable}
            />}
          </div>
        </div>
      </main>
      <EvidenceDrawer error={evidenceQuery.error ? readError(evidenceQuery.error,"证据加载失败") : ""} items={selectedEvidence} loading={evidenceQuery.isPending && evidenceQuery.fetchStatus === "fetching"} onClose={() => setEvidenceOpen(false)} open={evidenceOpen} projectId={projectId} />
    </>
  );
}

function StepBar({ hasTable, hasScenario, hasDraft, hasFinal, draftProgress, finalProgress, scope }: { hasTable: boolean; hasScenario: boolean; hasDraft: boolean; hasFinal: boolean; draftProgress?: string; finalProgress?: string; scope?: "requirement" | "shared" }) {
  // F03/W07: the AI-analysis and review steps show how much of the *current scope* is actually
  // done, so a partially finished requirement is visible instead of appearing complete. In shared
  // whole-table mode the counts describe every field of the table, which is stated explicitly
  // instead of being presented as the current requirement's progress.
  const steps = [
    { label: "选择监管目标", done: hasTable },
    { label: "配置分析范围", done: hasTable && hasScenario },
    { label: "AI 口径分析", done: hasDraft, detail: draftProgress },
    { label: "人工校核与导出", done: hasFinal, detail: finalProgress }
  ];
  const scopeNote = scope === "shared" ? "共享整表模式（计数覆盖该表全部字段）" : "当前需求范围";
  const active = Math.max(0, steps.findIndex((step) => !step.done));
  return <div className="panel px-4 py-3"><div className="grid grid-cols-2 gap-3 lg:flex lg:items-center">{steps.map((step, index) => <div className="contents" key={step.label}><div className="flex min-w-0 items-center gap-2 lg:min-w-[145px]"><span className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full border text-[10px] font-bold ${step.done || index === active ? "border-pine bg-pine text-white" : "border-slate-300 bg-white text-slate-400"}`}>{step.done ? "✓" : index + 1}</span><span className={`text-xs font-semibold ${step.done ? "text-pine-700" : index === active ? "text-ink" : "text-slate-400"}`}>{step.label}{step.detail ? <span className="ml-1 font-normal text-slate-500">{step.detail}</span> : null}</span></div>{index < steps.length - 1 ? <div className={`mx-2 hidden h-px flex-1 lg:block ${step.done ? "bg-pine-300" : "bg-line"}`} /> : null}</div>)}</div><p className="mt-1 text-[11px] text-slate-500">进度口径：{scopeNote}</p></div>;
}

function WorkspaceSkeleton() {
  return <div className="min-w-0 p-4 sm:p-5"><div className="h-16 animate-pulse rounded-xl bg-white" /><div className="mt-4 grid gap-4 lg:grid-cols-[minmax(280px,340px)_minmax(0,1fr)]"><div className="h-[700px] animate-pulse rounded-xl bg-white" /><div className="h-[760px] animate-pulse rounded-xl bg-white" /></div></div>;
}

function summaryTargetField(item: RequirementWorkspaceRecordSummary): FieldWorkspaceRecord["field"] {
  return {
    id:item.field.id, project_id:item.field.project_id, target_table_id:item.field.target_table_id,
    field_code:item.field.field_code, field_name:item.field.field_name, field_type:item.field.field_type,
    required_flag:item.field.required_flag, regulatory_refined_definition:item.field.definition_preview
  };
}

function summaryWorkspaceRecord(item:RequirementWorkspaceRecordSummary, scenarioId:number|null):FieldWorkspaceRecord {
  const field = summaryTargetField(item);
  const business:ScenarioBusinessMapping|null = item.business ? {
    id:item.business.id, project_id:field.project_id, target_field_id:field.id, scenario_id:scenarioId || 0,
    business_definition:item.business.content_preview, source_system_screenshot_required:false,
    source_system_change_required:false, external_data_required:false, manual_supplement_required:false,
    business_confirm_status:item.business.status, ai_generated_content:item.business.has_ai_draft?item.business.content_preview:null,
    final_content:null, confidence_level:item.business.confidence_level
  } : null;
  const lineage:ScenarioTechnicalLineage|null = item.lineage ? {
    id:item.lineage.id, project_id:field.project_id, target_field_id:field.id, scenario_id:scenarioId || 0,
    source_system_name:item.lineage.source_system_name, source_database_name:item.lineage.source_database_name,
    source_schema_name:item.lineage.source_schema_name, source_table_english_name:item.lineage.source_table_name,
    source_field_english_name:item.lineage.source_field_name, processing_logic:item.lineage.content_preview,
    tech_confirm_status:item.lineage.status, ai_generated_content:item.lineage.has_ai_draft?item.lineage.content_preview:null,
    final_content:null, confidence_level:item.lineage.confidence_level,
    lineage_status:item.lineage.lineage_status
  } : null;
  const martMappings:MartToYbtMapping[] = item.mart_mappings.map((mapping)=>({
    id:mapping.id, project_id:field.project_id, target_field_id:field.id, mart_field_id:mapping.mart_field_id,
    mapping_status:mapping.status, business_rule:mapping.content_preview, final_content:mapping.content_preview,
    confidence_level:mapping.confidence_level, lineage_status:mapping.lineage_status
  }));
  return {field,business,lineage,martMappings};
}

function summarySourceMappingIndex(items:RequirementWorkspaceRecordSummary[]):SourceMappingIndex {
  const output:SourceMappingIndex={};
  for (const item of items) for (const [martFieldId,rows] of Object.entries(item.source_mappings)) {
    output[Number(martFieldId)] = rows.map((mapping):SourceToMartMapping=>({
      id:mapping.id, project_id:item.field.project_id, mart_field_id:Number(martFieldId), mapping_status:mapping.status,
      source_system_summary:mapping.source_system_summary, business_rule:mapping.content_preview,
      final_content:mapping.content_preview, confidence_level:mapping.confidence_level, lineage_status:mapping.lineage_status
    }));
  }
  return output;
}

function mergeSelectedDetail(records:FieldWorkspaceRecord[], detail:RequirementWorkspaceFieldDetail|null):FieldWorkspaceRecord[] {
  if (!detail) return records;
  return records.map((record)=>record.field.id===detail.field.id?{
    field:detail.field, business:detail.business||null, lineage:detail.lineage||null, martMappings:detail.mart_mappings
  }:record);
}

function readError(error: unknown, fallback: string) {
  return describeError(error, fallback);
}

function isGapClosed(gap: RequirementGap): boolean {
  return gap.status === "resolved" || gap.status === "closed";
}

/**
 * 已关闭的缺口仍然保留在快照里用于追溯，但不再提供“关闭”入口：
 * 否者用户会反复点同一张已关闭的卡片，服务端只能幂等返回，界面却永远推进不了。
 */
function RequirementGapList({ projectId, requirementId, contentVersion, gaps, assessment, onSelectField, onChanged }:{
  projectId:number|null;
  requirementId:number;
  contentVersion?:number;
  gaps:RequirementGap[];
  assessment?:string;
  onSelectField:(fieldId:number)=>void;
  onChanged:()=>void;
}) {
  const openGaps=gaps.filter((gap)=>!isGapClosed(gap));
  const closedGaps=gaps.filter(isGapClosed);
  const summary=assessment==="unassessed"?"尚未评估"
    :openGaps.length?`发现 ${openGaps.length} 项待确认`
    :closedGaps.length?`当前没有待确认缺口（已关闭 ${closedGaps.length} 项）；仍需审核确认。`
    :"本次完整性检查未发现缺口；仍需审核确认。";
  return <>
    <p className="my-2 text-xs">{summary}</p>
    <ul className="max-h-64 space-y-2 overflow-auto text-xs">
      {[...openGaps,...closedGaps].map((gap, index)=><li key={`${gap.id}-${index}`} className={isGapClosed(gap)?"rounded bg-slate-50 p-2 opacity-75":"rounded bg-amber-50 p-2"}>
        <span>{isGapClosed(gap)?"已关闭":gap.origin === "manual" ? "人工问题" : "分析发现"}：</span>
        <button className="text-left underline" onClick={()=>{if(gap.field_id)onSelectField(gap.field_id);}} type="button">{describeUserMessage(gap.message, "该问题说明待补充，请人工核验。")}</button>
        <RequirementGapResolver projectId={projectId} requirementId={requirementId} contentVersion={contentVersion} gap={gap} onChanged={onChanged} />
      </li>)}
    </ul>
  </>;
}
