"use client";

import {
  ArrowLeft,
  ArrowRight,
  BookOpen,
  ChevronRight,
  CircleAlert,
  CircleCheck,
  Database,
  DatabaseZap,
  FolderOpen,
  History,
  Info,
  List,
  LockKeyhole,
  PencilLine,
  RefreshCw,
  RotateCcw,
  Save,
  Search,
  Sparkles,
} from "lucide-react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { AsyncActionButton } from "@/components/feedback/AsyncActionButton";
import { ModalDialog } from "@/components/feedback/ModalDialog";
import { PageState } from "@/components/feedback/PageState";
import { useToast } from "@/components/feedback/ToastProvider";
import { CandidateCompareModal } from "@/components/field-workbench/CandidateCompareModal";
import { ConflictResolutionBanner, type ScenarioConflictDiff } from "@/components/field-workbench/ConflictResolutionBanner";
import { EvidenceSidebar, type SidebarTab } from "@/components/field-workbench/EvidenceSidebar";
import { FieldQueuePanel, type QueueCounts, type QueueFieldItem, type QueueFilter } from "@/components/field-workbench/FieldQueuePanel";
import { StatusPill } from "@/components/field-workbench/StatusPill";
import { JobProgressPanel } from "@/components/jobs/JobProgressPanel";
import { MappingGenerationProvenance } from "@/components/MappingGenerationProvenance";
import { useProjectWorkspace } from "@/components/ProjectContext";
import { useAsyncAction } from "@/hooks/useAsyncAction";
import { useJobPolling } from "@/hooks/useJobPolling";
import { useUnsavedChanges } from "@/hooks/useUnsavedChanges";
import {
  BackgroundJobSummary,
  CandidateSourceRecommendation,
  ColumnProfileSnapshot,
  ColumnProfileTask,
  HybridKnowledgeItem,
  MappingEvidence,
  ProductScenario,
  RegulatoryKnowledgeItem,
  ScenarioBusinessMapping,
  ScenarioReviewPackageView,
  ScenarioTechnicalLineage,
  TargetField,
  apiGet,
  apiPost,
  apiPut,
} from "@/lib/api";
import {
  PROCESSING_LOGIC_TYPE_OPTIONS,
  computeCalibrationStatus,
  resolveFieldEditPermission,
  resolveNextQueueFieldId,
  resolveSafeReturnHref,
  returnTargetLabel,
} from "@/lib/field-workbench-state.mjs";
import { useProjectPermissions } from "@/lib/project-permissions";
import { lineageStatusLabel, statusLabel, workflowStepLabel } from "@/lib/product-language";
import {
  buildAdoptDraftPayload,
  buildScenarioCreatePayload,
  buildScenarioUpdatePayload,
  diffChangedFields,
  extractConflictComparison,
} from "@/lib/scenario-edit-guard.mjs";
import { describeError } from "@/lib/user-message.mjs";

type TaskTab = "business" | "technical" | "review";

type CalibrationQueueResponse = {
  project_id: number;
  scenario_id: number | null;
  total: number;
  page: number;
  page_size: number;
  has_more: boolean;
  counts: QueueCounts;
  items: QueueFieldItem[];
};

const EMPTY_BUSINESS: Record<string, string | boolean> = {
  business_definition: "",
  source_system_screenshot_required: false,
  source_system_change_required: false,
  external_data_required: false,
  manual_supplement_required: false,
  business_owner: "",
  remarks: "",
  ai_generated_content: "",
  final_content: "",
  confidence_level: "medium",
  open_questions: "",
};

const EMPTY_LINEAGE: Record<string, string> = {
  source_system_name: "",
  source_database_name: "",
  source_schema_name: "",
  source_table_english_name: "",
  source_table_chinese_name: "",
  source_field_english_name: "",
  source_field_chinese_name: "",
  processing_logic: "",
  processing_logic_type: "pending_confirmation",
  tech_owner: "",
  remarks: "",
  ai_generated_content: "",
  final_content: "",
  confidence_level: "medium",
  open_questions: "",
};

const EMPTY_PROFILE: ColumnProfileTask = {
  id: 0,
  status: "",
  catalog_column_id: 0,
  profile_result_json: {},
  generated_sql_json: [],
};

const EMPTY_COUNTS: QueueCounts = { all: 0, pending: 0, gap: 0, in_review: 0, confirmed: 0 };

function reviewStatusTone(status?: string | null): "success" | "danger" | "warning" | "info" | "neutral" {
  const value = (status || "").toLowerCase();
  if (["approved", "confirmed", "completed", "success"].includes(value)) return "success";
  if (["rejected", "failed", "error"].includes(value)) return "danger";
  if (["pending", "returned", "running", "processing"].includes(value)) return "warning";
  if (["in_review", "submitted", "claimed", "draft"].includes(value)) return "info";
  return "neutral";
}

export function FieldCalibrationWorkbench() {
  const params = useParams<{ fieldId: string }>();
  const searchParams = useSearchParams();
  const router = useRouter();
  const toast = useToast();
  const { projectId: workspaceProjectId, selectedProject, selectProject } = useProjectWorkspace();

  const fieldId = Number(params.fieldId);
  const requestedScenarioId = Number(searchParams.get("scenarioId")) || null;
  const requestedTab = searchParams.get("tab") as TaskTab | null;
  const rawReturnTo = searchParams.get("returnTo");
  const returnHref = useMemo(() => {
    const fallback = workspaceProjectId ? `/fields?projectId=${workspaceProjectId}` : "/fields";
    return resolveSafeReturnHref(rawReturnTo, fallback);
  }, [rawReturnTo, workspaceProjectId]);
  const returnLabel = useMemo(() => returnTargetLabel(returnHref), [returnHref]);

  const [field, setField] = useState<TargetField | null>(null);
  const [loadError, setLoadError] = useState("");
  const [loadingField, setLoadingField] = useState(true);
  const [scenarios, setScenarios] = useState<ProductScenario[]>([]);
  const [businesses, setBusinesses] = useState<ScenarioBusinessMapping[]>([]);
  const [lineages, setLineages] = useState<ScenarioTechnicalLineage[]>([]);
  const [scenarioId, setScenarioId] = useState<number | null>(requestedScenarioId);
  const [activeTab, setActiveTab] = useState<TaskTab>(
    requestedTab && ["business", "technical", "review"].includes(requestedTab) ? requestedTab : "business"
  );
  const [activeSideTab, setActiveSideTab] = useState<SidebarTab>("evidence");

  const [businessForm, setBusinessForm] = useState<Record<string, string | boolean>>(EMPTY_BUSINESS);
  const [initialBusinessForm, setInitialBusinessForm] = useState<Record<string, string | boolean>>(EMPTY_BUSINESS);
  const [lineageForm, setLineageForm] = useState<Record<string, string>>(EMPTY_LINEAGE);
  const [initialLineageForm, setInitialLineageForm] = useState<Record<string, string>>(EMPTY_LINEAGE);
  const [previewUndoSnapshot, setPreviewUndoSnapshot] = useState<{ side: "business" | "technical"; previousFinal: string } | null>(null);

  const [conflictDiff, setConflictDiff] = useState<ScenarioConflictDiff | null>(null);
  const [saveError, setSaveError] = useState("");
  const [saving, setSaving] = useState(false);
  const saveInFlightRef = useRef(false);
  const isComposingRef = useRef(false);
  const fieldLoadSeqRef = useRef(0);
  const primaryEditorRef = useRef<HTMLTextAreaElement | null>(null);

  // Queue state (left pane & narrow modal)
  const [queueItems, setQueueItems] = useState<QueueFieldItem[]>([]);
  const [queueTotal, setQueueTotal] = useState(0);
  const [queueCounts, setQueueCounts] = useState<QueueCounts>(EMPTY_COUNTS);
  const [queuePage, setQueuePage] = useState(1);
  const [queueHasMore, setQueueHasMore] = useState(false);
  const [queueQuery, setQueueQuery] = useState(searchParams.get("q") || "");
  const [queueFilter, setQueueFilter] = useState<QueueFilter>(
    (["all", "pending", "gap", "in_review", "confirmed"].includes(searchParams.get("status") || "")
      ? (searchParams.get("status") as QueueFilter)
      : "all")
  );
  const [queueLoading, setQueueLoading] = useState(false);
  const [queueLoadingMore, setQueueLoadingMore] = useState(false);
  const [queueError, setQueueError] = useState("");
  const queueSeqRef = useRef(0);

  // Evidence, Search, Source recommendations & Review state
  const [businessEvidences, setBusinessEvidences] = useState<MappingEvidence[]>([]);
  const [technicalEvidences, setTechnicalEvidences] = useState<MappingEvidence[]>([]);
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
  const [reviewTasks, setReviewTasks] = useState<
    Array<{ id: number; step_key: string; status: string; target_type: string; target_id: number; assignee_user_id?: number | null; due_at?: string | null }>
  >([]);
  const [reviewPackage, setReviewPackage] = useState<ScenarioReviewPackageView | null>(null);
  const [activeDraftJob, setActiveDraftJob] = useState<BackgroundJobSummary | null>(null);
  const [activeProfileJob, setActiveProfileJob] = useState<BackgroundJobSummary | null>(null);

  // Modals (single active modal at a time — never stacked!)
  const [openModal, setOpenModal] = useState<
    | null
    | { kind: "queue" }
    | { kind: "evidence" }
    | { kind: "compare"; side: "business" | "technical" }
    | { kind: "reader"; title: string; subtitle: string; body: string }
    | { kind: "unsaved"; description: string; onProceed: () => void }
    | { kind: "confirm_submit" }
    | { kind: "confirm_withdraw" }
  >(null);

  const permissions = useProjectPermissions(field?.project_id ?? workspaceProjectId);
  const business = useMemo(() => businesses.find((item) => item.scenario_id === scenarioId) || null, [businesses, scenarioId]);
  const lineage = useMemo(() => lineages.find((item) => item.scenario_id === scenarioId) || null, [lineages, scenarioId]);
  const contextualReviewTasks = useMemo(
    () => reviewTasks.filter((task) => task.target_type === "scenario_review_package" && task.target_id === reviewPackage?.id),
    [reviewTasks, reviewPackage?.id]
  );

  const calibrationStatus = useMemo(
    () => computeCalibrationStatus({ business, lineage, reviewPackage }),
    [business, lineage, reviewPackage]
  );

  const businessPerm = useMemo(
    () =>
      resolveFieldEditPermission({
        side: "business",
        permissionsReady: permissions.ready,
        canBusinessEdit: permissions.can("business.edit"),
        canTechnicalEdit: permissions.can("technical.edit"),
        mappingStatus: business?.business_confirm_status,
        reviewPackageStatus: reviewPackage?.status,
      }),
    [permissions, business?.business_confirm_status, reviewPackage?.status]
  );

  const technicalPerm = useMemo(
    () =>
      resolveFieldEditPermission({
        side: "technical",
        permissionsReady: permissions.ready,
        canBusinessEdit: permissions.can("business.edit"),
        canTechnicalEdit: permissions.can("technical.edit"),
        mappingStatus: lineage?.tech_confirm_status,
        reviewPackageStatus: reviewPackage?.status,
      }),
    [permissions, lineage?.tech_confirm_status, reviewPackage?.status]
  );

  const businessDirty = useMemo(
    () => diffChangedFields(initialBusinessForm, businessForm).changedKeys.length > 0,
    [initialBusinessForm, businessForm]
  );
  const technicalDirty = useMemo(
    () => diffChangedFields(initialLineageForm, lineageForm).changedKeys.length > 0,
    [initialLineageForm, lineageForm]
  );
  const anyDirty = businessDirty || technicalDirty;
  const activeTabDirty = activeTab === "business" ? businessDirty : activeTab === "technical" ? technicalDirty : false;
  const activeSidePerm = activeTab === "business" ? businessPerm : technicalPerm;

  // Register global browser beforeunload & in-app anchor navigation protection
  useUnsavedChanges(`field-workbench-${fieldId}`, anyDirty);

  const draftAction = useAsyncAction<BackgroundJobSummary>({
    successMessage: (job) => (job.deduplicated ? "相同草稿任务已在执行，已打开当前任务" : "AI 草稿任务已提交"),
  });
  const profileAction = useAsyncAction<ColumnProfileTask | BackgroundJobSummary>({
    successMessage: (result) =>
      "job_type" in result
        ? result.deduplicated
          ? "相同字段探查正在执行，已打开当前任务"
          : "字段探查任务已提交"
        : "字段安全探查完成",
  });

  const reloadField = useCallback(async () => {
    if (!fieldId || Number.isNaN(fieldId)) {
      setLoadError("无效的字段编号，请返回字段列表重新选择。");
      setLoadingField(false);
      return;
    }
    const seq = ++fieldLoadSeqRef.current;
    setLoadingField(true);
    setLoadError("");
    try {
      const target = await apiGet<TargetField>(`/fields/${fieldId}`);
      if (seq !== fieldLoadSeqRef.current) return;
      // Sync workspace project context if deep-linked directly to another project's field
      if (workspaceProjectId && target.project_id !== workspaceProjectId) {
        selectProject(target.project_id);
      }
      const [scenarioItems, businessItems, lineageItems] = await Promise.all([
        apiGet<ProductScenario[]>(`/projects/${target.project_id}/scenarios?enabled=true`),
        apiGet<ScenarioBusinessMapping[]>(`/target-fields/${fieldId}/scenario-business-mappings`),
        apiGet<ScenarioTechnicalLineage[]>(`/target-fields/${fieldId}/scenario-technical-lineages`),
      ]);
      if (seq !== fieldLoadSeqRef.current) return;
      setField(target);
      setScenarios(scenarioItems);
      setBusinesses(businessItems);
      setLineages(lineageItems);
      try {
        const tasks = await apiGet<typeof reviewTasks>(`/projects/${target.project_id}/tasks`);
        if (seq === fieldLoadSeqRef.current) setReviewTasks(tasks);
      } catch {
        if (seq === fieldLoadSeqRef.current) setReviewTasks([]);
      }
      setScenarioId((prev) => {
        if (prev && scenarioItems.some((s) => s.id === prev)) return prev;
        if (requestedScenarioId && scenarioItems.some((s) => s.id === requestedScenarioId)) return requestedScenarioId;
        return scenarioItems[0]?.id || null;
      });
    } catch (error) {
      if (seq === fieldLoadSeqRef.current) {
        setLoadError(describeError(error, "字段详情加载失败，可能无权查看或记录已被移除。"));
        setField(null);
      }
    } finally {
      if (seq === fieldLoadSeqRef.current) setLoadingField(false);
    }
  }, [fieldId, requestedScenarioId, selectProject, workspaceProjectId]);

  const draftJob = useJobPolling(activeDraftJob?.id, {
    initialJob: activeDraftJob,
    onTerminal: async () => {
      await reloadField();
    },
  });
  const profileJob = useJobPolling(activeProfileJob?.id, {
    initialJob: activeProfileJob,
    onTerminal: async (job) => {
      const taskId = Number(job.result_summary_json?.profile_task_id || 0);
      if (taskId) setProfileTask(await apiGet<ColumnProfileTask>(`/profile-tasks/${taskId}`));
    },
  });

  useEffect(() => {
    void reloadField();
  }, [reloadField]);

  // Fetch review package for active field + scenario (with stale-response guard)
  useEffect(() => {
    if (!field || !scenarioId) {
      setReviewPackage(null);
      return;
    }
    let cancelled = false;
    void apiGet<ScenarioReviewPackageView>(`/target-fields/${field.id}/scenarios/${scenarioId}/review-package`)
      .then((pkg) => {
        if (!cancelled) setReviewPackage(pkg);
      })
      .catch(() => {
        if (!cancelled) setReviewPackage(null);
      });
    return () => {
      cancelled = true;
    };
  }, [field, scenarioId, businesses, lineages]);

  // Sync form baselines & evidences whenever field, scenario, or loaded records change
  useEffect(() => {
    const nextBusiness: Record<string, string | boolean> = business
      ? {
          business_definition: business.business_definition || "",
          source_system_screenshot_required: business.source_system_screenshot_required,
          source_system_change_required: business.source_system_change_required,
          external_data_required: business.external_data_required,
          manual_supplement_required: business.manual_supplement_required,
          business_owner: business.business_owner || "",
          remarks: business.remarks || "",
          ai_generated_content: business.ai_generated_content || "",
          final_content: business.final_content || "",
          confidence_level: business.confidence_level || "medium",
          open_questions: business.open_questions || "",
        }
      : EMPTY_BUSINESS;

    const nextLineage: Record<string, string> = lineage
      ? {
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
          confidence_level: lineage.confidence_level || "medium",
          open_questions: lineage.open_questions || "",
        }
      : EMPTY_LINEAGE;

    setBusinessForm(nextBusiness);
    setInitialBusinessForm(nextBusiness);
    setLineageForm(nextLineage);
    setInitialLineageForm(nextLineage);
    setPreviewUndoSnapshot(null);
    setConflictDiff(null);
    setSaveError("");

    searchSequence.current += 1;
    setSearchResult(null);
    setRated({});
    setSavingFeedback(false);
    setKnowledge([]);
    setGroundedAnswer(null);
    setRecommendations([]);
    setSelectedRecommendationId(null);
    setProfileTask(EMPTY_PROFILE);
    setProfileHistory(null);

    let cancelled = false;
    if (business) {
      void apiGet<MappingEvidence[]>(`/mappings/scenario_business/${business.id}/evidence`)
        .then((rows) => { if (!cancelled) setBusinessEvidences(rows); })
        .catch(() => { if (!cancelled) setBusinessEvidences([]); });
    } else {
      setBusinessEvidences([]);
    }
    if (lineage) {
      void apiGet<MappingEvidence[]>(`/mappings/scenario_technical/${lineage.id}/evidence`)
        .then((rows) => { if (!cancelled) setTechnicalEvidences(rows); })
        .catch(() => { if (!cancelled) setTechnicalEvidences([]); });
    } else {
      setTechnicalEvidences([]);
    }
    return () => {
      cancelled = true;
    };
  }, [business, lineage, scenarioId, fieldId]);

  // Load paginated left queue for current project + scenario + filter + search
  const loadQueue = useCallback(
    async (pageToLoad: number, append: boolean): Promise<CalibrationQueueResponse | null> => {
      if (!field?.project_id) return null;
      const seq = ++queueSeqRef.current;
      if (append) setQueueLoadingMore(true);
      else setQueueLoading(true);
      setQueueError("");
      try {
        const qs = new URLSearchParams({
          project_id: String(field.project_id),
          status: queueFilter,
          page: String(pageToLoad),
          page_size: "50",
        });
        if (scenarioId) qs.set("scenario_id", String(scenarioId));
        if (field.target_table_id && !searchParams.get("allTables")) {
          qs.set("target_table_id", String(field.target_table_id));
        }
        if (queueQuery.trim()) qs.set("q", queueQuery.trim());
        const res = await apiGet<CalibrationQueueResponse>(`/fields/calibration-queue?${qs.toString()}`);
        if (seq !== queueSeqRef.current) return null;
        setQueueItems((prev) => (append ? [...prev, ...res.items.filter((r) => !prev.some((p) => p.id === r.id))] : res.items));
        setQueueTotal(res.total);
        setQueueCounts(res.counts);
        setQueuePage(res.page);
        setQueueHasMore(res.has_more);
        return res;
      } catch (error) {
        if (seq === queueSeqRef.current) {
          setQueueError(describeError(error, "字段队列加载失败，请点击重试。"));
        }
        return null;
      } finally {
        if (seq === queueSeqRef.current) {
          setQueueLoading(false);
          setQueueLoadingMore(false);
        }
      }
    },
    [field?.project_id, field?.target_table_id, queueFilter, queueQuery, scenarioId, searchParams]
  );

  useEffect(() => {
    if (!field?.project_id) return;
    const timer = window.setTimeout(() => {
      void loadQueue(1, false);
    }, 120);
    return () => window.clearTimeout(timer);
  }, [field?.project_id, loadQueue]);

  // Build URL when navigating to another field in the queue while preserving returnTo, scenario, filter, search
  const buildFieldHref = useCallback(
    (targetFieldId: number, nextScenarioId?: number | null) => {
      const qs = new URLSearchParams();
      if (field?.project_id) qs.set("projectId", String(field.project_id));
      const sc = nextScenarioId ?? scenarioId;
      if (sc) qs.set("scenarioId", String(sc));
      if (activeTab !== "business") qs.set("tab", activeTab);
      if (queueQuery.trim()) qs.set("q", queueQuery.trim());
      if (queueFilter !== "all") qs.set("status", queueFilter);
      if (rawReturnTo) qs.set("returnTo", rawReturnTo);
      if (searchParams.get("allTables")) qs.set("allTables", "1");
      return `/fields/${targetFieldId}/scenarios?${qs.toString()}`;
    },
    [activeTab, field?.project_id, queueFilter, queueQuery, rawReturnTo, scenarioId, searchParams]
  );

  // Guard unsaved changes before changing field, scenario, tab, or leaving
  const guardUnsaved = useCallback(
    (description: string, onProceed: () => void) => {
      if (!activeTabDirty && !anyDirty) {
        onProceed();
        return;
      }
      setOpenModal({ kind: "unsaved", description, onProceed });
    },
    [activeTabDirty, anyDirty]
  );

  const saveCurrentSide = useCallback(async (): Promise<boolean> => {
    if (saveInFlightRef.current || !scenarioId || !field) return false;
    if (activeTab === "review") return true;

    const side: "business" | "technical" = activeTab;
    const perm = side === "business" ? businessPerm : technicalPerm;
    if (!perm.editable) {
      setSaveError(perm.reason || "当前状态为只读，无法保存。");
      toast.warning(perm.reason || "当前状态为只读，无法保存。");
      return false;
    }

    setConflictDiff(null);
    setSaveError("");

    if (side === "business") {
      if (business) {
        const payload = buildScenarioUpdatePayload(initialBusinessForm, businessForm, business);
        if (!payload) {
          toast.info("业务口径没有改动字段，无需重复保存。");
          return true;
        }
        saveInFlightRef.current = true;
        setSaving(true);
        try {
          await apiPut(`/scenario-business-mappings/${business.id}`, payload);
          toast.success("业务口径已保存");
          await reloadField();
          return true;
        } catch (error) {
          const conflict = extractConflictComparison(error, businessForm);
          if (conflict) {
            setConflictDiff({ side: "business", label: "业务口径", ...conflict });
            setSaveError(conflict.message);
            toast.warning("检测到并发版本冲突，本地输入已保留。");
          } else {
            const msg = describeError(error, "业务口径保存失败，输入内容已保留，请重试。");
            setSaveError(msg);
            toast.error(msg);
          }
          return false;
        } finally {
          saveInFlightRef.current = false;
          setSaving(false);
        }
      } else {
        const createPayload = buildScenarioCreatePayload(businessForm);
        saveInFlightRef.current = true;
        setSaving(true);
        try {
          await apiPost(`/target-fields/${field.id}/scenarios/${scenarioId}/business-mapping`, createPayload);
          toast.success("业务口径已创建并保存");
          await reloadField();
          return true;
        } catch (error) {
          const msg = describeError(error, "业务口径保存失败，输入内容已保留，请重试。");
          setSaveError(msg);
          toast.error(msg);
          return false;
        } finally {
          saveInFlightRef.current = false;
          setSaving(false);
        }
      }
    } else {
      if (lineage) {
        const extra = business?.id && lineage.business_mapping_id !== business.id ? { business_mapping_id: business.id } : {};
        const payload = buildScenarioUpdatePayload(initialLineageForm, lineageForm, lineage, extra);
        if (!payload) {
          toast.info("技术溯源没有改动字段，无需重复保存。");
          return true;
        }
        saveInFlightRef.current = true;
        setSaving(true);
        try {
          await apiPut(`/scenario-technical-lineages/${lineage.id}`, payload);
          toast.success("技术溯源已保存");
          await reloadField();
          return true;
        } catch (error) {
          const conflict = extractConflictComparison(error, lineageForm);
          if (conflict) {
            setConflictDiff({ side: "technical", label: "技术溯源", ...conflict });
            setSaveError(conflict.message);
            toast.warning("检测到并发版本冲突，本地输入已保留。");
          } else {
            const msg = describeError(error, "技术溯源保存失败，输入内容已保留，请重试。");
            setSaveError(msg);
            toast.error(msg);
          }
          return false;
        } finally {
          saveInFlightRef.current = false;
          setSaving(false);
        }
      } else {
        const createPayload = buildScenarioCreatePayload(lineageForm, { business_mapping_id: business?.id || null });
        saveInFlightRef.current = true;
        setSaving(true);
        try {
          await apiPost(`/target-fields/${field.id}/scenarios/${scenarioId}/technical-lineage`, createPayload);
          toast.success("技术溯源已创建并保存");
          await reloadField();
          return true;
        } catch (error) {
          const msg = describeError(error, "技术溯源保存失败，输入内容已保留，请重试。");
          setSaveError(msg);
          toast.error(msg);
          return false;
        } finally {
          saveInFlightRef.current = false;
          setSaving(false);
        }
      }
    }
  }, [
    activeTab,
    business,
    businessForm,
    businessPerm,
    field,
    initialBusinessForm,
    initialLineageForm,
    lineage,
    lineageForm,
    reloadField,
    scenarioId,
    technicalPerm,
    toast,
  ]);

  const saveAndNext = useCallback(async () => {
    const preSaveOrderedIds = queueItems.map((item) => item.id);
    const saved = await saveCurrentSide();
    if (!saved) {
      primaryEditorRef.current?.focus();
      return;
    }

    // Refresh first page (or current loaded set) to reflect any status change after save
    const refreshed = await loadQueue(1, false);
    const orderedIds = refreshed ? refreshed.items.map((item) => item.id) : preSaveOrderedIds;
    const hasMoreNow = refreshed ? refreshed.has_more : queueHasMore;
    const resolution = resolveNextQueueFieldId({
      orderedIds,
      currentId: fieldId,
      preSaveOrderedIds,
      hasMore: hasMoreNow,
    });

    if (resolution.nextId) {
      router.push(buildFieldHref(resolution.nextId));
      return;
    }

    if (resolution.needLoadMore) {
      const nextPageRes = await loadQueue(queuePage + 1, true);
      if (!nextPageRes) {
        toast.error("下一页字段列表加载失败，已留在当前项，可点击左侧重试加载。");
        return;
      }
      const nextItem = nextPageRes.items.find((item) => item.id !== fieldId);
      if (nextItem) {
        router.push(buildFieldHref(nextItem.id));
        return;
      }
    }

    toast.info("已保存，当前已是筛选队列的最后一项");
  }, [buildFieldHref, fieldId, loadQueue, queueHasMore, queueItems, queuePage, router, saveCurrentSide, toast]);

  // Ctrl/Cmd+S shortcut with strict IME composition & read-only guard (Test 11 & Test 13)
  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.isComposing || isComposingRef.current || event.keyCode === 229) return;
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
        event.preventDefault();
        if (activeTab === "review") return;
        if (!activeSidePerm.editable) {
          toast.warning(activeSidePerm.reason || "当前为只读状态，不能保存。");
          return;
        }
        void saveCurrentSide();
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [activeSidePerm, activeTab, saveCurrentSide, toast]);

  async function adoptScenarioDraft(kind: "business" | "technical") {
    const target = kind === "business" ? business : lineage;
    if (!target || saveInFlightRef.current) return;
    setConflictDiff(null);
    setSaveError("");
    saveInFlightRef.current = true;
    setSaving(true);
    try {
      const payload = await buildAdoptDraftPayload(target);
      const path =
        kind === "business"
          ? `/scenario-business-mappings/${target.id}/adopt-ai-draft`
          : `/scenario-technical-lineages/${target.id}/adopt-ai-draft`;
      await apiPost(path, payload);
      setOpenModal(null);
      toast.success(`已采用 AI 候选并保存${kind === "business" ? "业务口径" : "技术溯源"}`);
      await reloadField();
    } catch (error) {
      const conflict = extractConflictComparison(error, {
        ai_generated_content: target.ai_generated_content || "",
        final_content: target.final_content || "",
      });
      setOpenModal(null);
      if (conflict) {
        setConflictDiff({ side: kind, label: kind === "business" ? "业务口径" : "技术溯源", ...conflict });
        setSaveError(conflict.message);
        toast.warning("AI 候选已在其他窗口更新，已阻止覆盖并展示差异。");
      } else {
        const msg = describeError(error, "采用 AI 候选失败，请核对后重试。");
        setSaveError(msg);
        toast.error(msg);
      }
    } finally {
      saveInFlightRef.current = false;
      setSaving(false);
    }
  }

  function previewCandidateIntoEditor(kind: "business" | "technical") {
    const candidate = kind === "business" ? String(businessForm.ai_generated_content || "") : String(lineageForm.ai_generated_content || "");
    if (!candidate.trim()) return;
    if (kind === "business") {
      setPreviewUndoSnapshot({ side: "business", previousFinal: String(businessForm.final_content || "") });
      setBusinessForm((prev) => ({ ...prev, final_content: candidate }));
    } else {
      setPreviewUndoSnapshot({ side: "technical", previousFinal: String(lineageForm.final_content || "") });
      setLineageForm((prev) => ({ ...prev, final_content: candidate }));
    }
    setOpenModal(null);
    toast.info("已填入编辑区预览（尚未保存，可随时撤销填入）");
    window.setTimeout(() => primaryEditorRef.current?.focus(), 60);
  }

  function undoPreviewAdopt() {
    if (!previewUndoSnapshot) return;
    if (previewUndoSnapshot.side === "business") {
      setBusinessForm((prev) => ({ ...prev, final_content: previewUndoSnapshot.previousFinal }));
    } else {
      setLineageForm((prev) => ({ ...prev, final_content: previewUndoSnapshot.previousFinal }));
    }
    setPreviewUndoSnapshot(null);
    toast.info("已撤销 AI 候选填入");
  }

  async function submitDraft(kind: "business" | "technical") {
    if (!field || !scenarioId) return;
    const job = await draftAction.run(() =>
      apiPost<BackgroundJobSummary>(`/projects/${field.project_id}/batch/generate-${kind}-drafts`, {
        field_ids: [field.id],
        scenario_id: scenarioId,
      })
    );
    if (job) setActiveDraftJob(job);
  }

  async function searchKnowledge() {
    if (!field || !scenarioId) return;
    try {
      const result = await apiPost<{ items: RegulatoryKnowledgeItem[] }>(`/projects/${field.project_id}/knowledge/search`, {
        target_field_code: field.field_code,
        scenario_id: scenarioId,
        query: field.field_name,
        top_k: 20,
      });
      setKnowledge(result.items);
      setActiveSideTab("search");
      toast.info(`检索到 ${result.items.length} 条历史知识`);
    } catch (error) {
      toast.error(describeError(error, "检索历史知识失败，请重试。"));
    }
  }

  async function searchRagKnowledge(knowledgeTypes?: string[]) {
    if (!field || !scenarioId) return;
    const sequence = ++searchSequence.current;
    setSearchResult(null);
    setRated({});
    setSavingFeedback(false);
    setActiveSideTab("search");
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
      toast.info(`混合检索命中 ${result.items.length} 条带出处知识`);
    } catch (error) {
      if (sequence === searchSequence.current) toast.error(describeError(error, "知识检索失败，请重试。"));
    }
  }

  async function explainField() {
    if (!field || !scenarioId) return;
    const sequence = ++searchSequence.current;
    setActiveSideTab("search");
    try {
      const result = await apiPost<Record<string, unknown>>(`/projects/${field.project_id}/knowledge/ask`, {
        query: `请解释 ${field.field_code} ${field.field_name} 在当前场景中的监管含义和来源依据`,
        target_field_id: field.id,
        scenario_id: scenarioId,
        top_k: 10,
      });
      if (sequence !== searchSequence.current) return;
      setGroundedAnswer(result);
      toast.success("已生成带真实引用的字段解释");
    } catch (error) {
      if (sequence === searchSequence.current) toast.error(describeError(error, "字段解释请求失败，请重试。"));
    }
  }

  async function submitFeedback(targetId: number, rating: "correct" | "partially_correct" | "incorrect") {
    if (!field || !searchResult || savingFeedback || rated[targetId]) return;
    const sequence = searchSequence.current;
    setSavingFeedback(true);
    try {
      await apiPost(`/projects/${field.project_id}/feedback`, {
        feedback_type: "retrieval",
        target_type: "knowledge_unit",
        target_id: targetId,
        rating,
        retrieval_log_id: searchResult.retrieval_log_id,
      });
      if (sequence !== searchSequence.current) return;
      const label = { correct: "正确", partially_correct: "部分正确", incorrect: "错误" }[rating];
      setRated((prev) => ({ ...prev, [targetId]: label }));
      toast.success("检索反馈已记录");
    } catch (error) {
      if (sequence === searchSequence.current) toast.error(describeError(error, "反馈保存失败，请重试。"));
    } finally {
      if (sequence === searchSequence.current) setSavingFeedback(false);
    }
  }

  async function recommendSources() {
    if (!scenarioId || !field) return;
    setActiveSideTab("sources");
    try {
      const result = await apiPost<{ recommendations: CandidateSourceRecommendation[]; execution_metadata?: Record<string, unknown> }>(
        `/target-fields/${field.id}/scenarios/${scenarioId}/recommend-sources`,
        {}
      );
      setRecommendations(result.recommendations);
      setRecommendationExecution(result.execution_metadata || null);
      toast.info(`已生成 ${result.recommendations.length} 个候选来源`);
    } catch (error) {
      toast.error(describeError(error, "生成来源推荐失败，请重试。"));
    }
  }

  async function selectCatalogCandidate(item: CandidateSourceRecommendation) {
    if (saving) return;
    setSaving(true);
    setSelectedRecommendationId(null);
    setProfileTask(EMPTY_PROFILE);
    setActiveProfileJob(null);
    try {
      const result = await apiPost<{ recommendation: CandidateSourceRecommendation }>(`/source-recommendations/${item.id}/select`, {});
      setSelectedRecommendationId(result.recommendation.id);
      toast.info("候选已选择，可继续执行安全探查或采用");
      if (!item.catalog_column_id) await reloadField();
    } catch (error) {
      toast.error(describeError(error, "选择候选失败，请重试。"));
    } finally {
      setSaving(false);
    }
  }

  async function profileCatalogCandidate(item: CandidateSourceRecommendation) {
    if (!field || !scenarioId || !item.catalog_column_id) return;
    const task = await profileAction.run(() =>
      apiPost<ColumnProfileTask | BackgroundJobSummary>(`/catalog/columns/${item.catalog_column_id}/profile`, {
        target_field_id: field.id,
        scenario_id: scenarioId,
        source_recommendation_id: item.id,
        metrics: ["null_rate", "distinct_count", "top_values", "min_max", "length_distribution"],
      })
    );
    if (!task) return;
    if ("job_type" in task) {
      setActiveProfileJob(task);
    } else {
      setProfileTask(task);
    }
  }

  async function adoptCatalogCandidate(item: CandidateSourceRecommendation) {
    setSaving(true);
    try {
      await apiPost(`/source-recommendations/${item.id}/adopt`, {});
      toast.success("已采用目录候选作为技术来源");
      await reloadField();
    } catch (error) {
      toast.error(describeError(error, "采用候选失败，请重试。"));
    } finally {
      setSaving(false);
    }
  }

  async function showProfileHistory(item: CandidateSourceRecommendation) {
    if (!item.catalog_column_id) return;
    try {
      const items = await apiGet<ColumnProfileSnapshot[]>(`/catalog/columns/${item.catalog_column_id}/profiles`);
      setProfileHistory({ columnId: item.catalog_column_id, items });
    } catch (error) {
      toast.error(describeError(error, "加载探查历史失败"));
    }
  }

  async function bindEvidence(side: "business" | "technical", text: string): Promise<boolean> {
    if (!field || !scenarioId) return false;
    const mapping = side === "business" ? business : lineage;
    if (!mapping) return false;
    setSaving(true);
    try {
      const mappingType = side === "business" ? "scenario_business" : "scenario_technical";
      const scenarioName = scenarios.find((s) => s.id === scenarioId)?.scenario_name || "当前场景";
      await apiPost(`/mappings/${mappingType}/${mapping.id}/evidence`, {
        evidence_type: "manual_note",
        source_name: "字段校核工作台人工证据",
        location_text: `${field.field_code} / ${scenarioName}`,
        quoted_content: text,
        evidence_summary: text,
      });
      toast.success(`${side === "business" ? "业务口径" : "技术溯源"}证据已绑定`);
      const rows = await apiGet<MappingEvidence[]>(`/mappings/${mappingType}/${mapping.id}/evidence`);
      if (side === "business") setBusinessEvidences(rows);
      else setTechnicalEvidences(rows);
      return true;
    } catch (error) {
      toast.error(describeError(error, "绑定证据失败，请重试。"));
      return false;
    } finally {
      setSaving(false);
    }
  }

  async function confirmSubmitReview() {
    if (!scenarioId || !field) return;
    setSaving(true);
    try {
      await apiPost(`/target-fields/${field.id}/scenarios/${scenarioId}/review-package/submit`, { assignments: {} });
      setOpenModal(null);
      toast.success("审核申请已提交，当前字段场景已进入审核只读状态");
      await reloadField();
      void loadQueue(1, false);
    } catch (error) {
      toast.error(describeError(error, "提交审核失败，请检查权限与完整性。"));
    } finally {
      setSaving(false);
    }
  }

  async function confirmWithdrawReview() {
    if (!reviewPackage) return;
    setSaving(true);
    try {
      await apiPost(`/scenario-review-packages/${reviewPackage.id}/withdraw`, {});
      setOpenModal(null);
      toast.success("审核申请已撤回，可继续编辑修订");
      await reloadField();
      void loadQueue(1, false);
    } catch (error) {
      toast.error(describeError(error, "撤回审核失败，请重试。"));
    } finally {
      setSaving(false);
    }
  }

  if (loadError) {
    return (
      <main className="mx-auto max-w-3xl p-6">
        <PageState
          action={
            <div className="flex flex-wrap justify-center gap-2">
              <button className="button-secondary" onClick={() => void reloadField()} type="button">
                <RefreshCw size={14} />重新加载
              </button>
              <Link className="button-primary" href={returnHref}>
                {returnLabel}
              </Link>
            </div>
          }
          description={loadError}
          kind="error"
          title="无法打开字段校核工作台"
        />
      </main>
    );
  }

  if (loadingField && !field) {
    return (
      <main className="mx-auto max-w-3xl p-6">
        <PageState description="正在读取字段定义、产品场景、口径版本与核验依据。" kind="loading" title="正在加载字段校核工作台" />
      </main>
    );
  }

  if (!field) return null;

  const activeScenario = scenarios.find((s) => s.id === scenarioId) || null;
  const activeVersionLabel =
    reviewPackage?.current_version_no
      ? `版本 v${reviewPackage.current_version_no}`
      : (activeTab === "technical" ? lineage?.record_version : business?.record_version)
      ? "已建立版本锁"
      : "新建草稿";
  const activeOwner =
    activeTab === "technical"
      ? String(lineageForm.tech_owner || lineage?.tech_owner || "未指定技术负责人")
      : String(businessForm.business_owner || business?.business_owner || "未指定业务负责人");

  const currentFinalText = activeTab === "technical" ? String(lineageForm.final_content || "") : String(businessForm.final_content || "");
  const currentAiDraft = activeTab === "technical" ? String(lineageForm.ai_generated_content || "") : String(businessForm.ai_generated_content || "");
  const currentMappingId = activeTab === "technical" ? lineage?.id ?? null : business?.id ?? null;
  const canSubmitReview =
    Boolean(business && lineage && permissions.can("business.edit")) &&
    !["in_review", "submitted", "under_review", "approved"].includes((reviewPackage?.status || "").toLowerCase()) &&
    !anyDirty;

  const queuePanelNode = (autoFocusSearch = false) => (
    <FieldQueuePanel
      activeFieldId={field.id}
      autoFocusSearch={autoFocusSearch}
      counts={queueCounts}
      error={queueError}
      filter={queueFilter}
      hasMore={queueHasMore}
      items={queueItems}
      loading={queueLoading}
      loadingMore={queueLoadingMore}
      onClearFilters={() => {
        setQueueQuery("");
        setQueueFilter("all");
      }}
      onFilterChange={(nextFilter) => setQueueFilter(nextFilter)}
      onLoadMore={() => void loadQueue(queuePage + 1, true)}
      onQueryChange={(nextQ) => setQueueQuery(nextQ)}
      onRetry={() => void loadQueue(queueItems.length ? queuePage + 1 : 1, queueItems.length > 0)}
      onSelectField={(targetId) => {
        if (targetId === field.id) {
          setOpenModal(null);
          return;
        }
        guardUnsaved(`切换至其他字段前，请决定如何处理「${field.field_name}」尚未保存的修改。`, () => {
          setOpenModal(null);
          router.push(buildFieldHref(targetId));
        });
      }}
      query={queueQuery}
      title={field.report_name || "目标字段队列"}
      total={queueTotal}
    />
  );

  const sidebarNode = (
    <EvidenceSidebar
      activeSideTab={activeSideTab}
      activeTaskTab={activeTab}
      business={business}
      businessEvidences={businessEvidences}
      busy={saving}
      calibrationStatus={calibrationStatus}
      canEditBusiness={businessPerm.editable}
      canEditTechnical={technicalPerm.editable}
      field={field}
      groundedAnswer={groundedAnswer}
      knowledge={knowledge}
      lineage={lineage}
      onAdoptCandidate={(item) => void adoptCatalogCandidate(item)}
      onBindBusinessEvidence={(text) => bindEvidence("business", text)}
      onBindTechnicalEvidence={(text) => bindEvidence("technical", text)}
      onCandidatePrepared={(item) => {
        setRecommendations((old) => [item, ...old.filter((row) => row.id !== item.id)]);
        setRecommendationExecution({ execution_kind: "deterministic" });
        toast.info("已加入来源候选。请先选择并按需安全探查，最后人工采用。");
      }}
      onChangeSideTab={setActiveSideTab}
      onExplainField={() => void explainField()}
      onOpenReader={(doc) => setOpenModal({ kind: "reader", ...doc })}
      onProfileCandidate={(item) => void profileCatalogCandidate(item)}
      onRecommend={() => void recommendSources()}
      onSearchKnowledge={() => void searchKnowledge()}
      onSearchRagKnowledge={(types) => void searchRagKnowledge(types)}
      onSelectCandidate={(item) => void selectCatalogCandidate(item)}
      onShowProfileHistory={(item) => void showProfileHistory(item)}
      onSubmitFeedback={(id, rating) => void submitFeedback(id, rating)}
      profileActionStatus={profileAction.status}
      profileHistory={profileHistory}
      profileTask={profileTask}
      ragKnowledge={ragKnowledge}
      rated={rated}
      recommendationExecution={recommendationExecution}
      recommendations={recommendations}
      reviewPackage={reviewPackage}
      savingFeedback={savingFeedback}
      scenarioId={scenarioId}
      selectedRecommendationId={selectedRecommendationId}
      technicalEvidences={technicalEvidences}
    />
  );

  return (
    <main className="flex h-[calc(100dvh-56px)] max-h-[calc(100dvh-56px)] min-h-[340px] flex-col overflow-hidden bg-mist">
      {/* Compact Context Bar (~36-40px) */}
      <div className="flex h-9 shrink-0 items-center justify-between gap-2 px-3 text-[13px] text-muted sm:h-10 lg:px-5">
        <div className="flex min-w-0 items-center gap-1.5">
          <button
            className="inline-flex shrink-0 items-center gap-1 rounded px-1.5 py-1 text-xs font-medium text-brand-600 transition hover:bg-brand-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#7ca7ff]"
            onClick={() => {
              guardUnsaved(`离开前，请决定如何处理「${field.field_name}」尚未保存的修改。`, () => {
                router.push(returnHref);
              });
            }}
            type="button"
          >
            <ArrowLeft aria-hidden size={14} />
            <span>{returnLabel}</span>
          </button>
          <span className="hidden items-center gap-1 text-xs text-muted md:inline-flex">
            <ChevronRight aria-hidden size={13} />
            <FolderOpen aria-hidden size={13} />
            <span className="max-w-44 truncate">{selectedProject?.name || `项目 #${field.project_id}`}</span>
          </span>
          <span className="hidden items-center gap-1 text-xs text-ink font-medium sm:inline-flex">
            <ChevronRight aria-hidden size={13} />
            <span className="max-w-44 truncate">{field.report_name || "目标表"}</span>
          </span>
          {/* Narrow screen (<880px): Field Queue trigger */}
          <button
            className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-medium text-brand-600 hover:bg-brand-50 min-[880px]:hidden"
            onClick={() => setOpenModal({ kind: "queue" })}
            type="button"
          >
            <List aria-hidden size={14} />
            切换字段
          </button>
        </div>

        <div className="flex shrink-0 items-center gap-2">
          {/* Medium/Narrow screen (<1150px): Evidence Sidebar trigger */}
          <button
            className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-medium text-brand-600 hover:bg-brand-50 min-[1150px]:hidden"
            onClick={() => setOpenModal({ kind: "evidence" })}
            type="button"
          >
            <BookOpen aria-hidden size={14} />
            核验依据
            <span className="rounded-full bg-brand-50 px-1.5 text-[10px] tabular-nums text-brand-700">
              {businessEvidences.length + technicalEvidences.length}
            </span>
          </button>
          <span className="hidden text-xs text-muted xl:inline">
            快捷键 Ctrl/Cmd+S 保存当前任务
          </span>
        </div>
      </div>

      {/* Three-Column Viewport-Locked Workbench Shell */}
      <div className="grid min-h-0 flex-1 grid-cols-1 gap-3 overflow-hidden px-2 pb-2 min-[880px]:grid-cols-[244px_minmax(0,1fr)] min-[880px]:px-3.5 min-[880px]:pb-3 min-[1150px]:grid-cols-[252px_minmax(0,1fr)_316px] min-[1550px]:grid-cols-[276px_minmax(0,1fr)_356px] lg:px-5">
        {/* Left Column: Field Queue (visible >= 880px) */}
        <section
          aria-label="目标字段队列"
          className="panel hidden min-h-0 flex-col overflow-hidden min-[880px]:flex"
        >
          {queuePanelNode(false)}
        </section>

        {/* Center Column: Primary Field Calibration Editor */}
        <section
          aria-label="字段校核主工作区"
          className="panel flex min-h-0 min-w-0 flex-col overflow-hidden"
        >
          {/* Sticky Compact Field Header */}
          <div className="shrink-0 px-4 pb-2 pt-2.5 sm:px-5 sm:pt-3">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <h1 className="break-words text-[18px] font-semibold leading-snug tracking-tight text-ink sm:text-[20px]">
                    {field.field_name}
                  </h1>
                  <StatusPill status={calibrationStatus.code} />
                </div>
                <p className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-muted">
                  <span className="break-all font-mono text-[12px] text-[#53637c]">{field.field_code}</span>
                  <span aria-hidden>·</span>
                  <span>{activeVersionLabel}</span>
                  <span aria-hidden>·</span>
                  <span>{activeOwner}</span>
                </p>
              </div>
              <div className="flex shrink-0 items-center gap-2">
                <label className="flex items-center gap-1.5 text-xs text-muted">
                  <span className="hidden sm:inline">产品场景</span>
                  <select
                    aria-label="产品场景"
                    className="h-8 rounded-[7px] border border-[#d5deeb] bg-white px-2.5 text-[13px] font-medium text-ink transition hover:border-[#b3c7ec] focus:border-brand-500 focus:outline-none focus:ring-2 focus:ring-[#7ca7ff]/40"
                    onChange={(event) => {
                      const nextSc = Number(event.target.value) || null;
                      if (nextSc === scenarioId) return;
                      guardUnsaved("切换产品场景前，请决定如何处理尚未保存的修改。", () => {
                        setScenarioId(nextSc);
                        router.replace(buildFieldHref(field.id, nextSc), { scroll: false });
                      });
                    }}
                    value={scenarioId ?? ""}
                  >
                    {scenarios.map((sc) => (
                      <option key={sc.id} value={sc.id}>
                        {sc.scenario_name}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
            </div>
          </div>

          {/* Task Tabs */}
          <div className="flex h-10 shrink-0 items-center gap-1 border-b border-line px-3 sm:px-4" role="tablist" aria-label="校核任务视图">
            {([
              { key: "business", label: "业务口径", icon: PencilLine, dirty: businessDirty },
              { key: "technical", label: "技术溯源", icon: Database, dirty: technicalDirty },
              { key: "review", label: "审核记录", icon: History, dirty: false },
            ] as const).map((item) => {
              const active = activeTab === item.key;
              const Icon = item.icon;
              return (
                <button
                  aria-selected={active}
                  className={`relative flex h-full items-center gap-1.5 whitespace-nowrap px-3 text-[13.5px] transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#7ca7ff] ${
                    active
                      ? "font-semibold text-brand-600 after:absolute after:bottom-0 after:left-2 after:right-2 after:h-[3px] after:rounded-t after:bg-brand-600"
                      : "text-[#495e78] hover:text-brand-600"
                  }`}
                  key={item.key}
                  onClick={() => {
                    if (activeTab === item.key) return;
                    if (activeTabDirty) {
                      guardUnsaved(`切换到「${item.label}」前，当前标签页有未保存的修改。`, () => setActiveTab(item.key));
                    } else {
                      setActiveTab(item.key);
                    }
                  }}
                  role="tab"
                  type="button"
                >
                  <Icon aria-hidden size={15} />
                  <span>{item.label}</span>
                  {item.dirty ? <span aria-label="有未保存修改" className="h-1.5 w-1.5 rounded-full bg-[#a15400]" /> : null}
                </button>
              );
            })}
          </div>

          {/* Single Predictable Scrollable Main Content Body */}
          <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 py-3.5 sm:px-5" data-testid="workbench-editor-scroll">
            {conflictDiff ? (
              <ConflictResolutionBanner
                conflict={conflictDiff}
                onKeepLocalDismiss={() => setConflictDiff(null)}
                onReloadServer={() => {
                  setConflictDiff(null);
                  setSaveError("");
                  void reloadField();
                }}
              />
            ) : null}

            {saveError && !conflictDiff ? (
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#f5c2c2] bg-[#ffebeb] px-3 py-2 text-xs text-[#ae3535]" role="alert">
                <span className="break-words">{saveError}</span>
                {activeTab !== "review" && activeSidePerm.editable ? (
                  <button className="button-secondary min-h-7 px-2 text-xs" onClick={() => void saveCurrentSide()} type="button">
                    重试保存
                  </button>
                ) : null}
              </div>
            ) : null}

            {draftJob ? (
              <div className="mb-3">
                <JobProgressPanel job={draftJob} resultHref={buildFieldHref(field.id)} />
              </div>
            ) : null}
            {profileJob ? (
              <div className="mb-3">
                <JobProgressPanel job={profileJob} resultHref={buildFieldHref(field.id)} />
              </div>
            ) : null}

            {/* Task 1: 业务口径 */}
            {activeTab === "business" ? (
              <div className="space-y-4">
                {!businessPerm.editable ? (
                  <div className="flex items-start gap-2 rounded-[7px] bg-[#fff6e6] px-3.5 py-2.5 text-[13px] leading-6 text-[#784300]" data-testid="readonly-reason-banner" role="status">
                    <LockKeyhole aria-hidden className="mt-1 shrink-0 text-[#a46714]" size={15} />
                    <span>{businessPerm.reason}</span>
                  </div>
                ) : calibrationStatus.gapReason ? (
                  <div className="flex items-start gap-2 rounded-[7px] bg-[#fff6e6] px-3.5 py-2.5 text-[13px] leading-6 text-[#784300]" role="status">
                    <CircleAlert aria-hidden className="mt-1 shrink-0 text-[#a46714]" size={15} />
                    <div className="min-w-0 break-words">
                      <strong>待补件提醒：</strong>
                      {calibrationStatus.gapReason}
                    </div>
                  </div>
                ) : (
                  <div className="flex items-start gap-2 rounded-[7px] bg-[#f3f7ff] px-3.5 py-2 text-[13px] leading-6 text-[#244677]">
                    <Info aria-hidden className="mt-1 shrink-0 text-[#3561c0]" size={15} />
                    <span>核对适用范围与取值规则，保存后可在「审核记录」提交复核。</span>
                  </div>
                )}

                {/* Primary Above-the-Fold Editable Body */}
                <div>
                  <div className="flex items-center justify-between gap-2">
                    <label className="text-[14px] font-semibold text-ink" htmlFor="business-final-editor">
                      人工确认稿（最终业务口径）{!businessPerm.editable ? " · 只读" : ""}
                    </label>
                    <span className="text-xs tabular-nums text-muted">
                      {String(businessForm.final_content || "").length} 字
                    </span>
                  </div>
                  <textarea
                    className="mt-1.5 block min-h-[124px] w-full resize-y rounded-[7px] border border-[#cbd6e6] bg-white px-3.5 py-2.5 text-[14px] leading-7 text-ink break-words focus:border-brand-500 focus:outline-none focus:ring-2 focus:ring-[#7ca7ff]/40 read-only:bg-[#f7f9fc] read-only:text-slate-600"
                    data-testid="primary-business-editor"
                    id="business-final-editor"
                    onChange={(event) => setBusinessForm((prev) => ({ ...prev, final_content: event.target.value }))}
                    onCompositionEnd={() => { isComposingRef.current = false; }}
                    onCompositionStart={() => { isComposingRef.current = true; }}
                    placeholder="填写经人工确认的最终业务口径（支持长正文与规则说明）"
                    readOnly={!businessPerm.editable}
                    ref={primaryEditorRef}
                    rows={5}
                    value={String(businessForm.final_content || "")}
                  />
                  {previewUndoSnapshot?.side === "business" ? (
                    <div className="mt-1.5 flex items-center justify-between rounded bg-[#edf3ff] px-3 py-1.5 text-xs text-brand-700">
                      <span>已从 AI 候选填入编辑区（尚未保存）</span>
                      <button className="inline-flex items-center gap-1 font-medium underline" onClick={undoPreviewAdopt} type="button">
                        <RotateCcw size={12} />撤销填入
                      </button>
                    </div>
                  ) : null}
                </div>

                {/* Compact AI Candidate Strip */}
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-[8px] border border-[#dfe5f1] bg-white px-3.5 py-2.5">
                  <div className="min-w-0 flex-1">
                    <p className="flex items-center gap-1.5 text-[13.5px] font-semibold text-ink">
                      <Sparkles aria-hidden className="text-[#5b55c5]" size={15} />
                      AI 候选（只读）
                    </p>
                    <p className="mt-0.5 truncate text-xs text-muted">
                      {currentAiDraft.trim() ? currentAiDraft : "尚未生成业务口径 AI 候选，可按需触发生成。"}
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <AsyncActionButton
                      actionStatus={draftAction.status}
                      className="button-secondary min-h-8 px-2.5 text-xs"
                      disabled={!business || !businessPerm.editable || saving}
                      disabledReason={!businessPerm.editable ? "只读状态不可生成" : !business ? "请先保存业务口径记录" : undefined}
                      loadingText="正在提交…"
                      onClick={() => void submitDraft("business")}
                    >
                      <Sparkles size={13} />
                      生成 AI 草稿
                    </AsyncActionButton>
                    <button
                      className="button-secondary min-h-8 px-3 text-xs text-[#3d50b0]"
                      disabled={!currentAiDraft.trim()}
                      onClick={() => setOpenModal({ kind: "compare", side: "business" })}
                      type="button"
                    >
                      对比候选
                    </button>
                  </div>
                </div>

                {business && currentAiDraft.trim() ? (
                  <MappingGenerationProvenance draftText={business.ai_generated_content} mappingId={business.id} mappingType="scenario_business" />
                ) : null}

                {/* All Structured Business Fields Preserved */}
                <div className="border-t border-line pt-4">
                  <h2 className="mb-3 text-[14px] font-semibold text-ink">结构化业务属性</h2>
                  <div className="grid gap-3 md:grid-cols-2">
                    <label className="md:col-span-2">
                      <span className="mb-1 block text-xs font-medium text-muted">字段业务定义（适用范围与取值口径）</span>
                      <textarea
                        className="control min-h-20 text-[13.5px] leading-6"
                        disabled={!businessPerm.editable}
                        onChange={(e) => setBusinessForm((prev) => ({ ...prev, business_definition: e.target.value }))}
                        value={String(businessForm.business_definition || "")}
                      />
                    </label>

                    {[
                      ["source_system_screenshot_required", "需要源系统截图"],
                      ["source_system_change_required", "需要源系统改造"],
                      ["external_data_required", "需要外部数据"],
                      ["manual_supplement_required", "需要手工补录"],
                    ].map(([key, label]) => (
                      <label
                        className="flex min-h-9 items-center gap-2 rounded-[7px] border border-line bg-white px-3 text-[13px] text-ink transition hover:bg-mist"
                        key={key}
                      >
                        <input
                          checked={Boolean(businessForm[key])}
                          className="accent-brand-600"
                          disabled={!businessPerm.editable}
                          onChange={(e) => setBusinessForm((prev) => ({ ...prev, [key]: e.target.checked }))}
                          type="checkbox"
                        />
                        {label}
                      </label>
                    ))}

                    <label>
                      <span className="mb-1 block text-xs font-medium text-muted">业务口径确认人</span>
                      <input
                        className="control h-9 text-[13px]"
                        disabled={!businessPerm.editable}
                        onChange={(e) => setBusinessForm((prev) => ({ ...prev, business_owner: e.target.value }))}
                        value={String(businessForm.business_owner || "")}
                      />
                    </label>

                    <label>
                      <span className="mb-1 block text-xs font-medium text-muted">置信度</span>
                      <select
                        className="control h-9 text-[13px]"
                        disabled={!businessPerm.editable}
                        onChange={(e) => setBusinessForm((prev) => ({ ...prev, confidence_level: e.target.value }))}
                        value={String(businessForm.confidence_level || "medium")}
                      >
                        <option value="high">高 (high)</option>
                        <option value="medium">中 (medium)</option>
                        <option value="low">低 (low)</option>
                      </select>
                    </label>

                    <label className="md:col-span-2">
                      <span className="mb-1 block text-xs font-medium text-muted">待确认问题 / 缺口说明（填写后自动标记为待补件）</span>
                      <textarea
                        className="control min-h-16 text-[13px] leading-6"
                        disabled={!businessPerm.editable}
                        onChange={(e) => setBusinessForm((prev) => ({ ...prev, open_questions: e.target.value }))}
                        placeholder="若缺少对照表、监管答疑或部门确认，请写明缺什么及责任方"
                        value={String(businessForm.open_questions || "")}
                      />
                    </label>

                    <label className="md:col-span-2">
                      <span className="mb-1 block text-xs font-medium text-muted">例外与备注</span>
                      <textarea
                        className="control min-h-16 text-[13px] leading-6"
                        disabled={!businessPerm.editable}
                        onChange={(e) => setBusinessForm((prev) => ({ ...prev, remarks: e.target.value }))}
                        value={String(businessForm.remarks || "")}
                      />
                    </label>
                  </div>
                </div>

                {/* Contextual Quick Links to Sidebar Tools (preserving discoverability) */}
                <div className="flex flex-wrap items-center gap-2 border-t border-line pt-3 text-xs">
                  <span className="text-muted">辅助检索：</span>
                  <button
                    className="button-secondary min-h-8 px-2.5 text-xs"
                    onClick={() => {
                      setActiveSideTab("search");
                      void searchRagKnowledge(["regulatory_qa"]);
                      if (window.innerWidth < 1150) setOpenModal({ kind: "evidence" });
                    }}
                    type="button"
                  >
                    <Search size={13} />检索监管答疑
                  </button>
                  <button
                    className="button-secondary min-h-8 px-2.5 text-xs"
                    onClick={() => {
                      setActiveSideTab("search");
                      void searchRagKnowledge(["historical_mapping", "historical_traceability"]);
                      if (window.innerWidth < 1150) setOpenModal({ kind: "evidence" });
                    }}
                    type="button"
                  >
                    <Search size={13} />检索历史口径
                  </button>
                  <button
                    className="button-secondary min-h-8 px-2.5 text-xs"
                    onClick={() => {
                      setActiveSideTab("search");
                      void explainField();
                      if (window.innerWidth < 1150) setOpenModal({ kind: "evidence" });
                    }}
                    type="button"
                  >
                    <Sparkles size={13} />解释字段含义
                  </button>
                </div>
              </div>
            ) : null}

            {/* Task 2: 技术溯源 */}
            {activeTab === "technical" ? (
              <div className="space-y-4">
                {!technicalPerm.editable ? (
                  <div className="flex items-start gap-2 rounded-[7px] bg-[#fff6e6] px-3.5 py-2.5 text-[13px] leading-6 text-[#784300]" data-testid="readonly-reason-banner" role="status">
                    <LockKeyhole aria-hidden className="mt-1 shrink-0 text-[#a46714]" size={15} />
                    <span>{technicalPerm.reason}</span>
                  </div>
                ) : (
                  <div className="flex items-start gap-2 rounded-[7px] bg-[#f3f7ff] px-3.5 py-2 text-[13px] leading-6 text-[#244677]">
                    <Info aria-hidden className="mt-1 shrink-0 text-[#3561c0]" size={15} />
                    <span>核对来源系统、库表字段、码值与加工逻辑。仅提交本次改动的技术溯源字段，不覆盖业务口径。</span>
                  </div>
                )}

                {/* Primary Technical Editable Content Above the Fold */}
                <div>
                  <div className="flex items-center justify-between gap-2">
                    <label className="text-[14px] font-semibold text-ink" htmlFor="technical-final-editor">
                      最终技术口径（人工确认稿）{!technicalPerm.editable ? " · 只读" : ""}
                    </label>
                    <span className="text-xs tabular-nums text-muted">
                      {String(lineageForm.final_content || "").length} 字
                    </span>
                  </div>
                  <textarea
                    className="mt-1.5 block min-h-[116px] w-full resize-y rounded-[7px] border border-[#cbd6e6] bg-white px-3.5 py-2.5 text-[14px] leading-7 text-ink break-words focus:border-brand-500 focus:outline-none focus:ring-2 focus:ring-[#7ca7ff]/40 read-only:bg-[#f7f9fc] read-only:text-slate-600"
                    data-testid="primary-technical-editor"
                    id="technical-final-editor"
                    onChange={(event) => setLineageForm((prev) => ({ ...prev, final_content: event.target.value }))}
                    onCompositionEnd={() => { isComposingRef.current = false; }}
                    onCompositionStart={() => { isComposingRef.current = true; }}
                    placeholder="填写最终确认的技术取值口径与加工说明"
                    readOnly={!technicalPerm.editable}
                    ref={primaryEditorRef}
                    rows={4}
                    value={String(lineageForm.final_content || "")}
                  />
                  {previewUndoSnapshot?.side === "technical" ? (
                    <div className="mt-1.5 flex items-center justify-between rounded bg-[#edf3ff] px-3 py-1.5 text-xs text-brand-700">
                      <span>已从 AI 候选填入编辑区（尚未保存）</span>
                      <button className="inline-flex items-center gap-1 font-medium underline" onClick={undoPreviewAdopt} type="button">
                        <RotateCcw size={12} />撤销填入
                      </button>
                    </div>
                  ) : null}
                </div>

                {/* Compact Technical AI Candidate Strip */}
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-[8px] border border-[#dfe5f1] bg-white px-3.5 py-2.5">
                  <div className="min-w-0 flex-1">
                    <p className="flex items-center gap-1.5 text-[13.5px] font-semibold text-ink">
                      <Sparkles aria-hidden className="text-[#5b55c5]" size={15} />
                      技术溯源 AI 候选（只读）
                    </p>
                    <p className="mt-0.5 truncate text-xs text-muted">
                      {currentAiDraft.trim() ? currentAiDraft : "尚未生成技术溯源 AI 候选。"}
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <AsyncActionButton
                      actionStatus={draftAction.status}
                      className="button-secondary min-h-8 px-2.5 text-xs"
                      disabled={!lineage || !technicalPerm.editable || saving}
                      disabledReason={!technicalPerm.editable ? "只读状态不可生成" : !lineage ? "请先保存技术溯源记录" : undefined}
                      loadingText="正在提交…"
                      onClick={() => void submitDraft("technical")}
                    >
                      <Sparkles size={13} />
                      生成 AI 草稿
                    </AsyncActionButton>
                    <button
                      className="button-secondary min-h-8 px-3 text-xs text-[#3d50b0]"
                      disabled={!currentAiDraft.trim()}
                      onClick={() => setOpenModal({ kind: "compare", side: "technical" })}
                      type="button"
                    >
                      对比候选
                    </button>
                  </div>
                </div>

                {lineage && currentAiDraft.trim() ? (
                  <MappingGenerationProvenance draftText={lineage.ai_generated_content} mappingId={lineage.id} mappingType="scenario_technical" />
                ) : null}

                {/* All Structured Technical Lineage Inputs Preserved (never downgraded to summary!) */}
                <div className="border-t border-line pt-4">
                  <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                    <h2 className="text-[14px] font-semibold text-ink">结构化技术来源与加工逻辑</h2>
                    <button
                      className="button-secondary min-h-8 px-2.5 text-xs"
                      onClick={() => {
                        setActiveSideTab("sources");
                        void recommendSources();
                        if (window.innerWidth < 1150) setOpenModal({ kind: "evidence" });
                      }}
                      type="button"
                    >
                      <DatabaseZap size={13} />推荐来源字段 / 目录核验
                    </button>
                  </div>
                  <div className="grid gap-3 md:grid-cols-2">
                    {[
                      ["source_system_name", "来源系统"],
                      ["source_database_name", "来源库"],
                      ["source_schema_name", "来源 Schema"],
                      ["source_table_english_name", "来源表英文名"],
                      ["source_table_chinese_name", "来源表中文名"],
                      ["source_field_english_name", "来源字段英文名"],
                      ["source_field_chinese_name", "来源字段中文名"],
                      ["tech_owner", "技术口径确认人"],
                    ].map(([key, label]) => (
                      <label key={key}>
                        <span className="mb-1 block text-xs font-medium text-muted">{label}</span>
                        <input
                          className="control h-9 text-[13px]"
                          disabled={!technicalPerm.editable}
                          onChange={(e) => setLineageForm((prev) => ({ ...prev, [key]: e.target.value }))}
                          value={lineageForm[key] || ""}
                        />
                      </label>
                    ))}

                    <label>
                      <span className="mb-1 block text-xs font-medium text-muted">处理逻辑类型</span>
                      <select
                        className="control h-9 text-[13px]"
                        disabled={!technicalPerm.editable}
                        onChange={(e) => setLineageForm((prev) => ({ ...prev, processing_logic_type: e.target.value }))}
                        value={lineageForm.processing_logic_type || "pending_confirmation"}
                      >
                        {PROCESSING_LOGIC_TYPE_OPTIONS.map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                      </select>
                    </label>

                    <label>
                      <span className="mb-1 block text-xs font-medium text-muted">置信度</span>
                      <select
                        className="control h-9 text-[13px]"
                        disabled={!technicalPerm.editable}
                        onChange={(e) => setLineageForm((prev) => ({ ...prev, confidence_level: e.target.value }))}
                        value={lineageForm.confidence_level || "medium"}
                      >
                        <option value="high">高 (high)</option>
                        <option value="medium">中 (medium)</option>
                        <option value="low">低 (low)</option>
                      </select>
                    </label>

                    <label className="md:col-span-2">
                      <span className="mb-1 block text-xs font-medium text-muted">加工逻辑 / 转换条件 / 码值规则（SQL 或规则描述）</span>
                      <textarea
                        className="control min-h-24 font-mono text-[12.5px] leading-6 break-all"
                        disabled={!technicalPerm.editable}
                        onChange={(e) => setLineageForm((prev) => ({ ...prev, processing_logic: e.target.value }))}
                        value={lineageForm.processing_logic || ""}
                      />
                    </label>

                    <label className="md:col-span-2">
                      <span className="mb-1 block text-xs font-medium text-muted">待确认技术问题</span>
                      <textarea
                        className="control min-h-16 text-[13px] leading-6"
                        disabled={!technicalPerm.editable}
                        onChange={(e) => setLineageForm((prev) => ({ ...prev, open_questions: e.target.value }))}
                        value={lineageForm.open_questions || ""}
                      />
                    </label>

                    <label className="md:col-span-2">
                      <span className="mb-1 block text-xs font-medium text-muted">技术备注</span>
                      <textarea
                        className="control min-h-16 text-[13px] leading-6"
                        disabled={!technicalPerm.editable}
                        onChange={(e) => setLineageForm((prev) => ({ ...prev, remarks: e.target.value }))}
                        value={lineageForm.remarks || ""}
                      />
                    </label>
                  </div>
                </div>
              </div>
            ) : null}

            {/* Task 3: 审核记录与治理操作 */}
            {activeTab === "review" ? (
              <div className="space-y-4">
                <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
                  <div className="rounded-lg border border-line bg-mist/60 p-3">
                    <p className="text-xs text-muted">审核包</p>
                    <p className="mt-1 text-sm font-semibold text-ink">
                      {reviewPackage ? `#${reviewPackage.id} · ${statusLabel(reviewPackage.status)} · v${reviewPackage.current_version_no}` : "尚未创建"}
                    </p>
                  </div>
                  <div className="rounded-lg border border-line bg-mist/60 p-3">
                    <p className="text-xs text-muted">当前审核步骤</p>
                    <p className="mt-1 text-sm font-semibold text-ink">
                      {reviewPackage?.workflow_instance?.current_step
                        ? workflowStepLabel(reviewPackage.workflow_instance.current_step)
                        : "尚未提交"}
                    </p>
                  </div>
                  <div className="rounded-lg border border-line bg-mist/60 p-3">
                    <p className="text-xs text-muted">当前负责人</p>
                    <p className="mt-1 text-sm font-semibold text-ink">
                      {reviewPackage?.workflow_instance?.current_assignee_user_id
                        ? `用户 #${reviewPackage.workflow_instance.current_assignee_user_id}`
                        : reviewPackage?.workflow_instance?.current_assignee_role || "待分配"}
                    </p>
                  </div>
                  <div className="rounded-lg border border-line bg-mist/60 p-3">
                    <p className="text-xs text-muted">血缘核验状态</p>
                    <p className="mt-1 text-sm font-semibold text-ink">
                      {lineage ? lineageStatusLabel(lineage.lineage_status) : lineageStatusLabel("not_linked")}
                    </p>
                  </div>
                </div>

                <div className="flex flex-wrap gap-2">
                  {reviewPackage?.workflow_instance?.current_task_id ? (
                    <Link
                      className="button-primary"
                      href={`/tasks/${reviewPackage.workflow_instance.current_task_id}?projectId=${field.project_id}&from=work&returnTo=${encodeURIComponent(buildFieldHref(field.id))}`}
                    >
                      前往当前审核任务
                    </Link>
                  ) : null}
                  <Link className="button-secondary" href={`/lineage/fields/${field.id}`}>查看上下游血缘</Link>
                  {lineage?.lineage_change_set_id ? (
                    <Link className="button-secondary" href={`/lineage/changes/${lineage.lineage_change_set_id}`}>查看最近影响</Link>
                  ) : null}
                  <Link className="button-secondary" href={`/projects/${field.project_id}/dashboard`}>项目看板</Link>
                  <Link className="button-secondary" href={`/audit?projectId=${field.project_id}`}>操作审计</Link>
                </div>

                <div>
                  <h2 className="text-[14px] font-semibold text-ink">审核任务轨迹</h2>
                  {contextualReviewTasks.length ? (
                    <div className="mt-3 space-y-2.5 border-l-2 border-[#dfe8f4] pl-4">
                      {contextualReviewTasks.map((task) => (
                        <Link
                          className="block rounded-lg border border-line bg-white p-3 transition hover:border-[#b3c7ec] hover:bg-[#f7faff]"
                          href={`/tasks/${task.id}?projectId=${field.project_id}&from=work&returnTo=${encodeURIComponent(buildFieldHref(field.id))}`}
                          key={task.id}
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <strong className="text-sm text-ink">{workflowStepLabel(task.step_key)}</strong>
                            <StatusPill label={statusLabel(task.status)} size="xs" tone={reviewStatusTone(task.status)} />
                          </div>
                          <p className="mt-1 text-xs text-muted">
                            负责人：{task.assignee_user_id ? `用户 #${task.assignee_user_id}` : "待领取"} · 到期：{task.due_at || "未设置"}
                          </p>
                          <p className="mt-1.5 text-xs font-medium text-brand-600">进入审核视图与历史快照 →</p>
                        </Link>
                      ))}
                    </div>
                  ) : (
                    <p className="mt-2 rounded-lg border border-dashed border-line bg-mist/60 px-4 py-6 text-center text-xs text-muted">
                      当前字段场景尚未发起审核流程。完成业务口径与技术溯源保存后，可点击下方「提交审核」。
                    </p>
                  )}
                </div>
              </div>
            ) : null}
          </div>

          {/* Sticky Bottom Action Bar (Always Visible Without Scrolling!) */}
          <div
            className="flex min-h-[56px] shrink-0 flex-wrap items-center justify-between gap-2 border-t border-line bg-white px-4 py-2 sm:px-5"
            data-testid="workbench-action-bar"
          >
            <div className="flex min-w-0 items-center gap-1.5 text-xs" role="status">
              {activeTab === "review" ? (
                <span className="text-muted">审核提交与撤回仅作用于当前场景（{activeScenario?.scenario_name || "-"}）</span>
              ) : !activeSidePerm.editable ? (
                <span className="flex items-center gap-1.5 font-medium text-[#925001]">
                  <LockKeyhole aria-hidden size={14} />
                  只读（{activeTab === "business" ? "业务口径" : "技术溯源"}）
                </span>
              ) : saving ? (
                <span className="flex items-center gap-1.5 font-medium text-brand-600">
                  正在保存{activeTab === "business" ? "业务口径" : "技术溯源"}…
                </span>
              ) : saveError ? (
                <span className="flex items-center gap-1.5 font-medium text-[#ae3535]">
                  <CircleAlert aria-hidden size={14} />
                  保存失败（本地输入已保留）
                </span>
              ) : activeTabDirty ? (
                <span className="flex items-center gap-1.5 font-medium text-[#a15400]">
                  <PencilLine aria-hidden size={14} />
                  未保存 · {activeTab === "business" ? "业务口径" : "技术溯源"}
                </span>
              ) : (
                <span className="flex items-center gap-1.5 text-[#14634c]">
                  <CircleCheck aria-hidden size={14} />
                  已保存 · {activeTab === "business" ? "业务口径" : "技术溯源"}
                </span>
              )}
            </div>

            <div className="flex shrink-0 items-center gap-2">
              {activeTab === "review" ? (
                <>
                  {reviewPackage?.workflow_instance?.can_withdraw ? (
                    <button
                      className="button-secondary"
                      disabled={saving}
                      onClick={() => setOpenModal({ kind: "confirm_withdraw" })}
                      type="button"
                    >
                      撤回申请
                    </button>
                  ) : null}
                  {canSubmitReview ? (
                    <button
                      className="button-primary"
                      disabled={saving}
                      onClick={() => setOpenModal({ kind: "confirm_submit" })}
                      type="button"
                    >
                      提交审核
                    </button>
                  ) : (
                    <button className="button-secondary" onClick={() => setActiveTab("business")} type="button">
                      返回口径编辑
                    </button>
                  )}
                </>
              ) : !activeSidePerm.editable ? (
                <button className="button-secondary" onClick={() => setActiveTab("review")} type="button">
                  查看审核记录
                </button>
              ) : (
                <>
                  <button
                    className="button-secondary"
                    data-testid="workbench-save-btn"
                    disabled={saving}
                    onClick={() => void saveCurrentSide()}
                    type="button"
                  >
                    <Save size={14} />
                    保存
                  </button>
                  <button
                    className="button-primary"
                    data-testid="workbench-save-next-btn"
                    disabled={saving}
                    onClick={() => void saveAndNext()}
                    type="button"
                  >
                    保存并下一项
                    <ArrowRight size={14} />
                  </button>
                </>
              )}
            </div>
          </div>
        </section>

        {/* Right Column: Contextual Evidence & Tools Sidebar (visible >= 1150px) */}
        <aside
          aria-label="核验依据与字段属性"
          className="panel hidden min-h-0 flex-col overflow-hidden min-[1150px]:flex"
        >
          {sidebarNode}
        </aside>
      </div>

      {/* Narrow Screen Field Queue Modal */}
      <ModalDialog
        onClose={() => setOpenModal(null)}
        open={openModal?.kind === "queue"}
        title="选择目标字段"
      >
        <div className="flex h-[62dvh] flex-col">{queuePanelNode(true)}</div>
      </ModalDialog>

      {/* Medium/Narrow Screen Evidence & Tools Modal */}
      <ModalDialog
        onClose={() => setOpenModal(null)}
        open={openModal?.kind === "evidence"}
        title="核验依据、检索与来源推荐"
      >
        <div className="flex h-[68dvh] flex-col">{sidebarNode}</div>
      </ModalDialog>

      {/* AI Candidate Compare Modal */}
      <CandidateCompareModal
        busy={saving}
        candidateText={openModal?.kind === "compare" ? (openModal.side === "business" ? String(businessForm.ai_generated_content || "") : String(lineageForm.ai_generated_content || "")) : ""}
        currentText={openModal?.kind === "compare" ? (openModal.side === "business" ? String(businessForm.final_content || "") : String(lineageForm.final_content || "")) : ""}
        editable={openModal?.kind === "compare" ? (openModal.side === "business" ? businessPerm.editable : technicalPerm.editable) : false}
        mappingId={openModal?.kind === "compare" ? (openModal.side === "business" ? business?.id ?? null : lineage?.id ?? null) : null}
        onAdoptAndSave={() => {
          if (openModal?.kind === "compare") void adoptScenarioDraft(openModal.side);
        }}
        onClose={() => setOpenModal(null)}
        onPreviewIntoEditor={() => {
          if (openModal?.kind === "compare") previewCandidateIntoEditor(openModal.side);
        }}
        open={openModal?.kind === "compare"}
        side={openModal?.kind === "compare" ? openModal.side : "business"}
      />

      {/* Full-Text Reading View Modal (restores focus to editor on close) */}
      <ModalDialog
        description={openModal?.kind === "reader" ? openModal.subtitle : undefined}
        onClose={() => setOpenModal(null)}
        open={openModal?.kind === "reader"}
        title={openModal?.kind === "reader" ? openModal.title : "阅读视图"}
      >
        <div className="max-h-[60dvh] overflow-y-auto whitespace-pre-wrap break-words rounded-lg border border-line bg-[#f7f9fc] p-4 text-[13.5px] leading-7 text-ink">
          {openModal?.kind === "reader" ? openModal.body : ""}
        </div>
        <div className="mt-4 flex justify-end">
          <button className="button-primary" onClick={() => setOpenModal(null)} type="button">
            返回编辑
          </button>
        </div>
      </ModalDialog>

      {/* Unsaved Changes Guard Modal */}
      <ModalDialog
        onClose={() => setOpenModal(null)}
        open={openModal?.kind === "unsaved"}
        title="保留当前修改？"
      >
        <p className="text-sm leading-6 text-ink">
          {openModal?.kind === "unsaved" ? openModal.description : ""}
        </p>
        <div className="mt-5 flex flex-wrap justify-end gap-2">
          <button className="button-secondary" onClick={() => setOpenModal(null)} type="button">
            继续编辑
          </button>
          <button
            className="button-secondary text-[#ae3535]"
            onClick={() => {
              const proceed = openModal?.kind === "unsaved" ? openModal.onProceed : null;
              setBusinessForm(initialBusinessForm);
              setLineageForm(initialLineageForm);
              setOpenModal(null);
              proceed?.();
            }}
            type="button"
          >
            放弃修改
          </button>
          {activeTab !== "review" && activeSidePerm.editable ? (
            <button
              className="button-primary"
              disabled={saving}
              onClick={async () => {
                const proceed = openModal?.kind === "unsaved" ? openModal.onProceed : null;
                const ok = await saveCurrentSide();
                if (ok) {
                  setOpenModal(null);
                  proceed?.();
                }
              }}
              type="button"
            >
              保存后离开
            </button>
          ) : null}
        </div>
      </ModalDialog>

      {/* Confirm Submit Review Modal */}
      <ModalDialog
        onClose={() => setOpenModal(null)}
        open={openModal?.kind === "confirm_submit"}
        title="确认提交审核"
      >
        <p className="text-sm leading-6 text-ink">
          即将把「{activeScenario?.scenario_name || "当前场景"}」下的 <strong>{field.field_name}（{field.field_code}）</strong> 提交给复核人审核。提交后业务口径与技术溯源将锁定为只读，直至审核完成或撤回。
        </p>
        <div className="mt-5 flex justify-end gap-2">
          <button className="button-secondary" onClick={() => setOpenModal(null)} type="button">取消</button>
          <button className="button-primary" disabled={saving} onClick={() => void confirmSubmitReview()} type="button">
            确认提交审核
          </button>
        </div>
      </ModalDialog>

      {/* Confirm Withdraw Review Modal */}
      <ModalDialog
        onClose={() => setOpenModal(null)}
        open={openModal?.kind === "confirm_withdraw"}
        title="确认撤回审核申请"
      >
        <p className="text-sm leading-6 text-ink">
          撤回后，当前待处理审核任务将被取消，「{field.field_name}（{activeScenario?.scenario_name || "当前场景"}）」将恢复为可编辑状态。
        </p>
        <div className="mt-5 flex justify-end gap-2">
          <button className="button-secondary" onClick={() => setOpenModal(null)} type="button">取消</button>
          <button className="button-danger" disabled={saving} onClick={() => void confirmWithdrawReview()} type="button">
            确认撤回
          </button>
        </div>
      </ModalDialog>
    </main>
  );
}
