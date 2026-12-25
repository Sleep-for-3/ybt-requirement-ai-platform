"use client";

import {
  ArrowRight,
  CalendarClock,
  CheckCircle2,
  ClipboardList,
  Filter,
  PanelsTopLeft,
  RotateCcw,
  Search,
} from "lucide-react";
import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";

import { PageState } from "@/components/feedback/PageState";
import { StatusPill } from "@/components/field-workbench/StatusPill";
import type { QueueCounts, QueueFieldItem, QueueFilter } from "@/components/field-workbench/FieldQueuePanel";
import { useProjectWorkspace } from "@/components/ProjectContext";
import { RequirementImpactQueue } from "@/components/requirement-workspace/RequirementRecheckPanel";
import { WorkspaceHeader } from "@/components/WorkspaceHeader";
import { ProductScenario, apiGet, apiPost } from "@/lib/api";
import {
  clearListReturnContext,
  readListReturnContext,
  saveListReturnContext,
} from "@/lib/field-workbench-state.mjs";
import { useProjectPermissions } from "@/lib/project-permissions";
import { dueState, formatDateTime, roleLabel, statusLabel, targetTypeLabel, workflowStepLabel } from "@/lib/product-language";
import { describeError } from "@/lib/user-message.mjs";

type TaskTargetContext = {
  target_field_id?: number | null;
  field_code?: string | null;
  field_name?: string | null;
  scenario_id?: number | null;
  scenario_name?: string | null;
  table_name?: string | null;
  package_status?: string | null;
  current_version_no?: number | null;
};

type Task = {
  id: number;
  step_key: string;
  task_type: string;
  status: string;
  project_id: number;
  target_type: string;
  target_id: number;
  assignee_role?: string | null;
  due_at?: string | null;
  created_at?: string | null;
  target_context?: TaskTargetContext | null;
};

type FilterMode = "all" | "pending" | "claimed" | "returned" | "soon";
type WorkViewTab = "reviews" | "queue";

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

const EMPTY_COUNTS: QueueCounts = { all: 0, pending: 0, gap: 0, in_review: 0, confirmed: 0 };

function statusBadge(status: string) {
  if (["approved", "completed", "success"].includes(status)) return "badge-success";
  if (["failed", "rejected", "error"].includes(status)) return "badge-danger";
  if (["pending", "running", "processing", "returned"].includes(status)) return "badge-warning";
  return "badge-neutral";
}

function isVisibleInMode(task: Task, mode: FilterMode) {
  if (mode === "all") return true;
  if (mode === "soon") return dueState(task.due_at) === "overdue" || dueState(task.due_at) === "soon";
  return task.status === mode;
}

export default function Page() {
  const { projectId } = useProjectWorkspace();
  const permissions = useProjectPermissions(projectId);
  const canEditFields = permissions.can("business.edit") || permissions.can("technical.edit");

  const [activeTab, setActiveTab] = useState<WorkViewTab>("reviews");
  const [items, setItems] = useState<Task[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [actionId, setActionId] = useState<number | null>(null);
  const [notice, setNotice] = useState("");
  const [filtersReady, setFiltersReady] = useState(false);
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<FilterMode>("all");

  // Project calibration queue (strictly separated from personal review tasks, visible only to edit roles)
  const [scenarios, setScenarios] = useState<ProductScenario[]>([]);
  const [scenarioId, setScenarioId] = useState<number | null>(null);
  const [queueFilter, setQueueFilter] = useState<QueueFilter>("pending");
  const [queueQuery, setQueueQuery] = useState("");
  const [queueItems, setQueueItems] = useState<QueueFieldItem[]>([]);
  const [queueCounts, setQueueCounts] = useState<QueueCounts>(EMPTY_COUNTS);
  const [queueLoading, setQueueLoading] = useState(false);
  const [queueError, setQueueError] = useState("");

  const [highlightedId, setHighlightedId] = useState<string | null>(null);
  const restoredScrollRef = useRef(false);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    setQuery(params.get("q") || "");
    const requested = params.get("status") as FilterMode | null;
    if (requested && ["all", "pending", "claimed", "returned", "soon"].includes(requested)) setMode(requested);
    const reqTab = params.get("tab") as WorkViewTab | null;
    if (reqTab === "queue" || reqTab === "reviews") setActiveTab(reqTab);
    const reqSc = Number(params.get("scenarioId")) || null;
    if (reqSc) setScenarioId(reqSc);
    const reqQf = params.get("qstatus") as QueueFilter | null;
    if (reqQf && ["all", "pending", "gap", "in_review", "confirmed"].includes(reqQf)) setQueueFilter(reqQf);
    setQueueQuery(params.get("qq") || "");
    setFiltersReady(true);
  }, []);

  // Ensure non-editors never remain on the edit queue tab
  useEffect(() => {
    if (permissions.ready && !canEditFields && activeTab === "queue") {
      setActiveTab("reviews");
    }
  }, [activeTab, canEditFields, permissions.ready]);

  useEffect(() => {
    if (!filtersReady) return;
    const params = new URLSearchParams(window.location.search);
    if (projectId) params.set("projectId", String(projectId));
    if (activeTab !== "reviews") params.set("tab", activeTab); else params.delete("tab");
    if (query.trim()) params.set("q", query.trim()); else params.delete("q");
    if (mode !== "all") params.set("status", mode); else params.delete("status");
    if (scenarioId) params.set("scenarioId", String(scenarioId)); else params.delete("scenarioId");
    if (queueFilter !== "pending") params.set("qstatus", queueFilter); else params.delete("qstatus");
    if (queueQuery.trim()) params.set("qq", queueQuery.trim()); else params.delete("qq");
    const suffix = params.toString();
    window.history.replaceState(null, "", `${window.location.pathname}${suffix ? `?${suffix}` : ""}`);
  }, [activeTab, filtersReady, mode, projectId, query, queueFilter, queueQuery, scenarioId]);

  async function reload() {
    setLoading(true);
    setError("");
    try {
      setItems(await apiGet<Task[]>("/me/tasks"));
    } catch (cause) {
      setError(describeError(cause, "待办加载失败，请稍后重试。"));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { void reload(); }, []);

  // Load project scenarios & calibration queue when user has edit permissions
  useEffect(() => {
    if (!projectId || !canEditFields) {
      setScenarios([]);
      setQueueItems([]);
      return;
    }
    let cancelled = false;
    void apiGet<ProductScenario[]>(`/projects/${projectId}/scenarios?enabled=true`)
      .then((rows) => {
        if (cancelled) return;
        setScenarios(rows);
        setScenarioId((prev) => (prev && rows.some((s) => s.id === prev) ? prev : rows[0]?.id || null));
      })
      .catch(() => {
        if (!cancelled) setScenarios([]);
      });
    return () => { cancelled = true; };
  }, [projectId, canEditFields]);

  useEffect(() => {
    if (!projectId || !canEditFields || !filtersReady) return;
    let cancelled = false;
    setQueueLoading(true);
    setQueueError("");
    const qs = new URLSearchParams({
      project_id: String(projectId),
      status: queueFilter,
      page: "1",
      page_size: "50",
    });
    if (scenarioId) qs.set("scenario_id", String(scenarioId));
    if (queueQuery.trim()) qs.set("q", queueQuery.trim());
    void apiGet<CalibrationQueueResponse>(`/fields/calibration-queue?${qs.toString()}`)
      .then((res) => {
        if (cancelled) return;
        setQueueItems(res.items);
        setQueueCounts(res.counts);
      })
      .catch((cause) => {
        if (!cancelled) setQueueError(describeError(cause, "项目字段队列加载失败，请重试。"));
      })
      .finally(() => {
        if (!cancelled) setQueueLoading(false);
      });
    return () => { cancelled = true; };
  }, [canEditFields, filtersReady, projectId, queueFilter, queueQuery, scenarioId]);

  // Restore scroll & highlight row on return from task or field workbench
  useEffect(() => {
    if (restoredScrollRef.current || !projectId) return;
    if (activeTab === "reviews" && loading) return;
    if (activeTab === "queue" && queueLoading) return;
    const saved = readListReturnContext("work", projectId);
    if (!saved) return;
    restoredScrollRef.current = true;
    if (saved.highlightId) setHighlightedId(String(saved.highlightId));
    window.requestAnimationFrame(() => {
      if (saved.scrollY > 0) window.scrollTo({ top: saved.scrollY, behavior: "instant" as ScrollBehavior });
      const row = saved.highlightId ? document.querySelector(`[data-work-row="${saved.highlightId}"]`) : null;
      if (row) row.scrollIntoView({ block: "nearest" });
    });
    clearListReturnContext("work");
  }, [activeTab, loading, projectId, queueLoading]);

  async function claim(id: number) {
    setActionId(id);
    setError("");
    setNotice("");
    try {
      await apiPost(`/review-tasks/${id}/claim`, {});
      setNotice("任务已领取，可以开始处理。");
      await reload();
    } catch (cause) {
      setError(describeError(cause, "领取失败，请稍后重试。"));
    } finally {
      setActionId(null);
    }
  }

  const normalized = query.trim().toLocaleLowerCase();
  const visible = useMemo(() => items.filter((task) => {
    if (!isVisibleInMode(task, mode)) return false;
    if (!normalized) return true;
    return [
      task.step_key,
      task.task_type,
      task.target_type,
      String(task.target_id),
      String(task.project_id),
      task.target_context?.field_code || "",
      task.target_context?.field_name || "",
      task.target_context?.scenario_name || "",
    ].some((value) => value.toLocaleLowerCase().includes(normalized));
  }), [items, mode, normalized]);

  const returnedCount = items.filter((task) => task.status === "returned").length;
  const soonCount = items.filter((task) => dueState(task.due_at) === "overdue" || dueState(task.due_at) === "soon").length;

  const returnTo = useMemo(() => {
    const params = new URLSearchParams();
    if (projectId) params.set("projectId", String(projectId));
    if (activeTab !== "reviews") params.set("tab", activeTab);
    if (query.trim()) params.set("q", query.trim());
    if (mode !== "all") params.set("status", mode);
    if (scenarioId) params.set("scenarioId", String(scenarioId));
    if (queueFilter !== "pending") params.set("qstatus", queueFilter);
    if (queueQuery.trim()) params.set("qq", queueQuery.trim());
    return `/work${params.toString() ? `?${params.toString()}` : ""}`;
  }, [activeTab, mode, projectId, query, queueFilter, queueQuery, scenarioId]);

  return (
    <main>
      <WorkspaceHeader
        actions={
          projectId && permissions.can("deliverable.view") ? (
            <div className="flex flex-wrap gap-2">
              <Link className="button-secondary min-h-8 px-3 text-xs" href={`/questions?projectId=${projectId}`}>待确认问题</Link>
              <Link className="button-secondary min-h-8 px-3 text-xs" href={`/deliverables?projectId=${projectId}`}>正式交付</Link>
            </div>
          ) : null
        }
        compact
        meta={`待我审核 ${items.length} 项${canEditFields ? ` · 项目待校核 ${queueCounts.pending + queueCounts.gap} 项` : ""}`}
        title="我的工作"
      />

      <div className="mx-auto max-w-6xl space-y-3.5 p-4 lg:p-5">
        {projectId ? <RequirementImpactQueue key={projectId} projectId={projectId} /> : null}

        {/* Clear Separation: Personal Review Tasks vs Project Calibration Queue */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line" role="tablist" aria-label="工作分组">
          <div className="flex items-center gap-1">
            <button
              aria-selected={activeTab === "reviews"}
              className={`relative flex h-10 items-center gap-2 px-3.5 text-sm transition ${
                activeTab === "reviews"
                  ? "font-semibold text-brand-600 after:absolute after:bottom-0 after:left-2 after:right-2 after:h-[3px] after:rounded-t after:bg-brand-600"
                  : "text-muted hover:text-ink"
              }`}
              onClick={() => setActiveTab("reviews")}
              role="tab"
              type="button"
            >
              <ClipboardList size={15} />
              需要我审核（个人待办）
              <span className="rounded-full bg-[#f1f4fa] px-1.5 text-xs tabular-nums text-[#526580]">{items.length}</span>
            </button>

            {canEditFields ? (
              <button
                aria-selected={activeTab === "queue"}
                className={`relative flex h-10 items-center gap-2 px-3.5 text-sm transition ${
                  activeTab === "queue"
                    ? "font-semibold text-brand-600 after:absolute after:bottom-0 after:left-2 after:right-2 after:h-[3px] after:rounded-t after:bg-brand-600"
                    : "text-muted hover:text-ink"
                }`}
                data-testid="work-tab-calibration-queue"
                onClick={() => setActiveTab("queue")}
                role="tab"
                type="button"
              >
                <PanelsTopLeft size={15} />
                项目字段校核队列
                <span className="rounded-full bg-[#f1f4fa] px-1.5 text-xs tabular-nums text-[#526580]">
                  {queueCounts.pending + queueCounts.gap}
                </span>
              </button>
            ) : null}
          </div>
        </div>

        {activeTab === "reviews" ? (
          <>
            <section className="panel p-4">
              <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-sm">
                <div className="flex items-center gap-2 text-slate-600"><ClipboardList className="text-brand-600" size={16} /><strong className="text-ink">待我审核</strong><span className="tabular-nums">{items.length}</span></div>
                <div className="flex items-center gap-2 text-slate-600"><CalendarClock className={soonCount ? "text-gold-600" : "text-slate-400"} size={16} /><span>临近或已超期</span><span className="tabular-nums">{soonCount}</span></div>
                <div className="flex items-center gap-2 text-slate-600"><RotateCcw className={returnedCount ? "text-coral-600" : "text-slate-400"} size={16} /><span>已退回</span><span className="tabular-nums">{returnedCount}</span></div>
              </div>
              <div className="mt-3 flex flex-col gap-2 md:flex-row">
                <label className="relative min-w-0 flex-1">
                  <Search aria-hidden className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" size={15} />
                  <span className="sr-only">搜索我的工作</span>
                  <input className="control h-9 pl-9 text-sm" onChange={(event) => setQuery(event.target.value)} placeholder="搜索字段编码、名称、流程或编号" value={query} />
                </label>
                <label className="flex items-center gap-2">
                  <Filter aria-hidden className="text-slate-400" size={15} />
                  <span className="sr-only">筛选任务状态</span>
                  <select aria-label="筛选任务状态" className="control h-9 min-w-36 text-xs" onChange={(event) => setMode(event.target.value as FilterMode)} value={mode}>
                    <option value="all">全部任务</option>
                    <option value="pending">待领取</option>
                    <option value="claimed">已领取</option>
                    <option value="returned">已退回</option>
                    <option value="soon">临近或已超期</option>
                  </select>
                </label>
              </div>
            </section>

            {error ? <PageState action={<button className="button-secondary" onClick={() => void reload()} type="button">重新加载</button>} description={error} kind="error" title="我的工作加载失败" /> : null}
            {loading ? <PageState description="正在读取分派给你的审核流程。" kind="loading" title="正在加载我的工作" /> : null}
            {!loading && !error && !visible.length ? (
              <PageState
                description={items.length ? "当前筛选条件下没有匹配任务。可以清除搜索或切换状态筛选。" : "评审流程流转到你时会出现在这里。"}
                kind="empty"
                title={items.length ? "没有匹配任务" : "暂无审核待办"}
              />
            ) : null}

            {!loading && !error && visible.length ? (
              <section aria-label="审核任务列表" className="panel overflow-hidden">
                <div className="hidden grid-cols-[minmax(0,1.2fr)_minmax(0,1.2fr)_110px_140px_150px] gap-3 border-b border-line bg-slate-50 px-4 py-2.5 text-[11px] font-semibold text-slate-500 md:grid">
                  <span>审核步骤</span>
                  <span>业务对象（表 / 字段 / 场景）</span>
                  <span>状态</span>
                  <span>截止时间</span>
                  <span className="text-right">操作</span>
                </div>
                {visible.map((item) => {
                  const due = dueState(item.due_at);
                  const ctx = item.target_context;
                  const rowKey = `task-${item.id}`;
                  const isHighlighted = highlightedId === rowKey;
                  // Review tasks ALWAYS route to the review view (/tasks/[id]) to preserve strict RBAC.
                  const reviewHref = `/tasks/${item.id}?projectId=${item.project_id}&from=work&returnTo=${encodeURIComponent(returnTo)}`;
                  return (
                    <article
                      className={`grid gap-3 border-b border-line p-4 last:border-0 md:grid-cols-[minmax(0,1.2fr)_minmax(0,1.2fr)_110px_140px_150px] md:items-center ${
                        isHighlighted ? "bg-[#eaf1ff]/80 shadow-[inset_3px_0_0_#2356ce]" : ""
                      }`}
                      data-work-row={rowKey}
                      key={item.id}
                    >
                      <div className="min-w-0">
                        <p className="font-semibold text-ink">{workflowStepLabel(item.step_key)}</p>
                        <p className="mt-0.5 text-xs text-muted">
                          {item.task_type ? targetTypeLabel(item.task_type) : "审核流程"}
                          {item.assignee_role ? ` · ${roleLabel(item.assignee_role)}` : ""}
                        </p>
                      </div>
                      <div className="min-w-0">
                        {ctx?.field_name ? (
                          <>
                            <p className="truncate text-sm font-medium text-ink">
                              {ctx.field_name} <span className="font-mono text-xs text-muted">{ctx.field_code}</span>
                            </p>
                            <p className="mt-0.5 truncate text-xs text-muted">
                              {ctx.table_name || "目标表"} · {ctx.scenario_name || `场景 #${ctx.scenario_id}`} · v{ctx.current_version_no || 1}
                            </p>
                          </>
                        ) : (
                          <>
                            <p className="truncate text-sm text-slate-700">{targetTypeLabel(item.target_type)} · #{item.target_id}</p>
                            <p className="mt-0.5 text-xs text-muted">项目 #{item.project_id}</p>
                          </>
                        )}
                      </div>
                      <span className={`${statusBadge(item.status)} w-fit`}>{statusLabel(item.status)}</span>
                      <div className={due === "overdue" ? "text-xs font-semibold text-coral-700" : due === "soon" ? "text-xs font-medium text-gold-700" : "text-xs text-muted"}>
                        <span>{formatDateTime(item.due_at)}</span>
                        {due === "overdue" ? <span className="ml-1 text-[10px]">已超期</span> : due === "soon" ? <span className="ml-1 text-[10px]">即将到期</span> : null}
                      </div>
                      <div className="flex justify-end gap-2">
                        <button className="button-secondary min-h-8 px-2.5 text-xs" disabled={actionId !== null || item.status === "claimed"} onClick={() => void claim(item.id)} type="button">
                          {actionId === item.id ? "领取中…" : "领取"}
                        </button>
                        <Link
                          className="button-primary min-h-8 px-3 text-xs"
                          href={reviewHref}
                          onClick={() =>
                            saveListReturnContext("work", {
                              scrollY: window.scrollY,
                              highlightId: rowKey,
                              projectId,
                            })
                          }
                        >
                          进入审核
                        </Link>
                      </div>
                    </article>
                  );
                })}
              </section>
            ) : null}
          </>
        ) : (
          /* Tab 2: Project Calibration Queue (strictly for edit roles, separated from personal review tasks) */
          <section className="space-y-3">
            <div className="rounded-lg border border-[#c5d9ff] bg-[#f3f7ff] px-3.5 py-2.5 text-xs text-[#244677]">
              此处展示当前项目的未分派字段校核队列（与个人审核待办分离）。点击任意字段即可直达对应项目、字段与产品场景，保存后按当前筛选顺序连续处理，返回时保留原位置。
            </div>

            <div className="panel p-3.5">
              <div className="flex flex-wrap items-center gap-2.5">
                <label className="relative min-w-[200px] flex-1">
                  <Search aria-hidden className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" size={15} />
                  <span className="sr-only">搜索项目待校核字段</span>
                  <input
                    aria-label="搜索项目待校核字段"
                    className="control h-9 pl-9 text-sm"
                    onChange={(event) => setQueueQuery(event.target.value)}
                    placeholder="搜索字段名称或编码"
                    type="search"
                    value={queueQuery}
                  />
                </label>

                {scenarios.length > 0 ? (
                  <select
                    aria-label="队列产品场景"
                    className="control h-9 w-36 text-xs"
                    onChange={(event) => setScenarioId(Number(event.target.value) || null)}
                    value={scenarioId ?? ""}
                  >
                    {scenarios.map((sc) => (
                      <option key={sc.id} value={sc.id}>{sc.scenario_name}</option>
                    ))}
                  </select>
                ) : null}

                <div className="flex flex-wrap gap-1" role="group" aria-label="按校核状态筛选队列">
                  {([
                    { key: "pending", label: "待校核", count: queueCounts.pending },
                    { key: "gap", label: "待补件", count: queueCounts.gap },
                    { key: "all", label: "全部", count: queueCounts.all },
                  ] as const).map((chip) => {
                    const active = queueFilter === chip.key;
                    return (
                      <button
                        aria-pressed={active}
                        className={`min-h-8 rounded-[7px] border px-2.5 text-xs transition ${
                          active
                            ? "border-brand-200 bg-brand-50 font-semibold text-brand-700"
                            : "border-line bg-white text-muted hover:bg-mist hover:text-ink"
                        }`}
                        key={chip.key}
                        onClick={() => setQueueFilter(chip.key)}
                        type="button"
                      >
                        {chip.label} <span className="tabular-nums">{chip.count}</span>
                      </button>
                    );
                  })}
                </div>
              </div>
            </div>

            {queueError ? (
              <PageState description={queueError} kind="error" title="项目字段队列加载失败" />
            ) : queueLoading ? (
              <PageState description="正在读取当前项目的待校核字段队列…" kind="loading" title="正在加载项目队列" />
            ) : queueItems.length ? (
              <section aria-label="项目字段校核队列列表" className="panel overflow-hidden">
                <div className="hidden grid-cols-[minmax(0,1.2fr)_110px_minmax(0,1.6fr)_100px] gap-3 border-b border-line bg-slate-50 px-4 py-2.5 text-[11px] font-semibold text-slate-500 md:grid">
                  <span>字段名称</span>
                  <span>当前状态</span>
                  <span>下一步 / 缺口说明</span>
                  <span className="text-right">操作</span>
                </div>
                {queueItems.map((item) => {
                  const rowKey = `field-${item.id}`;
                  const isHighlighted = highlightedId === rowKey;
                  const params = new URLSearchParams();
                  if (projectId) params.set("projectId", String(projectId));
                  if (scenarioId) params.set("scenarioId", String(scenarioId));
                  if (queueQuery.trim()) params.set("q", queueQuery.trim());
                  if (queueFilter !== "all") params.set("status", queueFilter);
                  params.set("returnTo", returnTo);
                  const href = `/fields/${item.id}/scenarios?${params.toString()}`;

                  return (
                    <article
                      className={`grid gap-3 border-b border-line p-3.5 last:border-0 md:grid-cols-[minmax(0,1.2fr)_110px_minmax(0,1.6fr)_100px] md:items-center ${
                        isHighlighted ? "bg-[#eaf1ff]/80 shadow-[inset_3px_0_0_#2356ce]" : ""
                      }`}
                      data-work-row={rowKey}
                      key={item.id}
                    >
                      <div className="min-w-0">
                        <p className="truncate text-sm font-medium text-ink">{item.field_name}</p>
                        <p className="mt-0.5 truncate font-mono text-xs text-muted">
                          {item.field_code} · {item.table_name || "目标表"}
                        </p>
                      </div>
                      <div>
                        <StatusPill status={item.calibration_status} />
                      </div>
                      <p className="line-clamp-2 break-words text-xs text-muted">
                        {item.gap_reason ||
                          (item.calibration_status === "pending"
                            ? "校核业务口径与技术溯源，完成后提交审核"
                            : item.calibration_status === "in_review"
                            ? "等待复核人审核"
                            : "已完成核验，可查看记录")}
                      </p>
                      <div className="flex justify-end">
                        <Link
                          className="button-secondary min-h-8 px-2.5 text-xs text-brand-600"
                          href={href}
                          onClick={() =>
                            saveListReturnContext("work", {
                              scrollY: window.scrollY,
                              highlightId: rowKey,
                              projectId,
                            })
                          }
                        >
                          {item.calibration_status === "gap" ? "查缺口" : "校核"}
                          <ArrowRight size={13} />
                        </Link>
                      </div>
                    </article>
                  );
                })}
              </section>
            ) : (
              <PageState
                description="当前筛选条件下没有待校核字段，可以切换状态筛选或产品场景。"
                kind="empty"
                title="暂无匹配字段"
              />
            )}
          </section>
        )}

        {notice ? (
          <p className="flex items-center gap-2 rounded-lg border border-[#b7e4d4] bg-[#e1f5ed] px-3 py-2 text-sm text-[#14634c]" role="status">
            <CheckCircle2 size={16} />{notice}
          </p>
        ) : null}
      </div>
    </main>
  );
}
