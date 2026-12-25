"use client";

import { ArrowRight, ChevronLeft, ChevronRight, RefreshCw, Search, Table2 } from "lucide-react";
import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";

import { PageState } from "@/components/feedback/PageState";
import { StatusPill } from "@/components/field-workbench/StatusPill";
import type { QueueCounts, QueueFieldItem, QueueFilter } from "@/components/field-workbench/FieldQueuePanel";
import { useProjectWorkspace } from "@/components/ProjectContext";
import { WorkspaceHeader } from "@/components/WorkspaceHeader";
import { ProductScenario, apiGet } from "@/lib/api";
import {
  clearListReturnContext,
  readListReturnContext,
  saveListReturnContext,
} from "@/lib/field-workbench-state.mjs";
import { describeError } from "@/lib/user-message.mjs";

type QueueTableOption = { id: number; table_code?: string | null; table_name: string };

type CalibrationQueueResponse = {
  project_id: number;
  scenario_id: number | null;
  total: number;
  page: number;
  page_size: number;
  has_more: boolean;
  counts: QueueCounts;
  tables: QueueTableOption[];
  items: QueueFieldItem[];
};

const EMPTY_COUNTS: QueueCounts = { all: 0, pending: 0, gap: 0, in_review: 0, confirmed: 0 };
const PAGE_SIZE = 50;

export default function FieldsPage() {
  const { projectId } = useProjectWorkspace();
  const [scenarios, setScenarios] = useState<ProductScenario[]>([]);
  const [scenarioId, setScenarioId] = useState<number | null>(null);
  const [tableId, setTableId] = useState<number | null>(null);
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<QueueFilter>("all");
  const [page, setPage] = useState(1);
  const [filtersReady, setFiltersReady] = useState(false);

  const [items, setItems] = useState<QueueFieldItem[]>([]);
  const [tables, setTables] = useState<QueueTableOption[]>([]);
  const [counts, setCounts] = useState<QueueCounts>(EMPTY_COUNTS);
  const [total, setTotal] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [highlightedId, setHighlightedId] = useState<number | null>(null);
  const restoredScrollRef = useRef(false);
  const seqRef = useRef(0);

  // Hydrate filters from URL on mount
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const reqScenario = Number(params.get("scenarioId")) || null;
    const reqTable = Number(params.get("targetTableId") || params.get("tableId")) || null;
    const reqQ = params.get("q") || "";
    const reqStatus = params.get("status") as QueueFilter | null;
    const reqPage = Math.max(1, Number(params.get("page")) || 1);

    if (reqScenario) setScenarioId(reqScenario);
    if (reqTable) setTableId(reqTable);
    setQuery(reqQ);
    if (reqStatus && ["all", "pending", "gap", "in_review", "confirmed"].includes(reqStatus)) {
      setStatusFilter(reqStatus);
    }
    setPage(reqPage);
    setFiltersReady(true);
  }, []);

  // Load enabled scenarios for project
  useEffect(() => {
    if (!projectId) {
      setScenarios([]);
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
  }, [projectId]);

  // Sync URL query params for reload / return bookmark durability
  useEffect(() => {
    if (!filtersReady) return;
    const params = new URLSearchParams(window.location.search);
    if (projectId) params.set("projectId", String(projectId));
    if (scenarioId) params.set("scenarioId", String(scenarioId)); else params.delete("scenarioId");
    if (tableId) params.set("tableId", String(tableId)); else params.delete("tableId");
    params.delete("targetTableId");
    if (query.trim()) params.set("q", query.trim()); else params.delete("q");
    if (statusFilter !== "all") params.set("status", statusFilter); else params.delete("status");
    if (page > 1) params.set("page", String(page)); else params.delete("page");
    const suffix = params.toString();
    window.history.replaceState(null, "", `${window.location.pathname}${suffix ? `?${suffix}` : ""}`);
  }, [filtersReady, page, projectId, query, scenarioId, statusFilter, tableId]);

  // Load paginated calibration queue
  async function loadQueue() {
    if (!projectId || !filtersReady) return;
    const seq = ++seqRef.current;
    setLoading(true);
    setError("");
    try {
      const qs = new URLSearchParams({
        project_id: String(projectId),
        status: statusFilter,
        page: String(page),
        page_size: String(PAGE_SIZE),
      });
      if (scenarioId) qs.set("scenario_id", String(scenarioId));
      if (tableId) qs.set("target_table_id", String(tableId));
      if (query.trim()) qs.set("q", query.trim());
      const res = await apiGet<CalibrationQueueResponse>(`/fields/calibration-queue?${qs.toString()}`);
      if (seq !== seqRef.current) return;
      setItems(res.items);
      setTables(res.tables);
      setCounts(res.counts);
      setTotal(res.total);
      setHasMore(res.has_more);
    } catch (cause) {
      if (seq === seqRef.current) {
        setError(describeError(cause, "字段列表加载失败，请稍后重试。"));
      }
    } finally {
      if (seq === seqRef.current) setLoading(false);
    }
  }

  useEffect(() => {
    if (!projectId || !filtersReady) return;
    const timer = window.setTimeout(() => {
      void loadQueue();
    }, 100);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId, filtersReady, scenarioId, tableId, query, statusFilter, page]);

  // Restore scroll & highlighted row when returning from workbench
  useEffect(() => {
    if (loading || !items.length || restoredScrollRef.current || !projectId) return;
    const saved = readListReturnContext("fields", projectId);
    if (!saved) return;
    restoredScrollRef.current = true;
    if (saved.highlightId) setHighlightedId(Number(saved.highlightId));
    window.requestAnimationFrame(() => {
      if (saved.scrollY > 0) window.scrollTo({ top: saved.scrollY, behavior: "instant" as ScrollBehavior });
      const row = saved.highlightId ? document.querySelector(`[data-field-row="${saved.highlightId}"]`) : null;
      if (row) row.scrollIntoView({ block: "nearest" });
    });
    clearListReturnContext("fields");
  }, [items, loading, projectId]);

  const currentListUrl = useMemo(() => {
    const params = new URLSearchParams();
    if (projectId) params.set("projectId", String(projectId));
    if (scenarioId) params.set("scenarioId", String(scenarioId));
    if (tableId) params.set("tableId", String(tableId));
    if (query.trim()) params.set("q", query.trim());
    if (statusFilter !== "all") params.set("status", statusFilter);
    if (page > 1) params.set("page", String(page));
    const qs = params.toString();
    return `/fields${qs ? `?${qs}` : ""}`;
  }, [page, projectId, query, scenarioId, statusFilter, tableId]);

  function buildDetailHref(fieldId: number) {
    const params = new URLSearchParams();
    if (projectId) params.set("projectId", String(projectId));
    if (scenarioId) params.set("scenarioId", String(scenarioId));
    if (query.trim()) params.set("q", query.trim());
    if (statusFilter !== "all") params.set("status", statusFilter);
    params.set("returnTo", currentListUrl);
    return `/fields/${fieldId}/scenarios?${params.toString()}`;
  }

  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <main>
      <WorkspaceHeader
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {scenarios.length > 0 ? (
              <label className="flex items-center gap-1.5 text-xs text-muted">
                <span>产品场景</span>
                <select
                  aria-label="产品场景"
                  className="control h-8 w-36 py-1 text-xs"
                  onChange={(event) => {
                    setScenarioId(Number(event.target.value) || null);
                    setPage(1);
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
            ) : null}
            <button className="button-secondary min-h-8 px-2.5 text-xs" onClick={() => void loadQueue()} type="button">
              <RefreshCw size={13} />刷新
            </button>
          </div>
        }
        compact
        meta={`${counts.all} 个字段 · 待校核 ${counts.pending} · 待补件 ${counts.gap} · 审核中 ${counts.in_review} · 已确认 ${counts.confirmed}`}
        title="字段校核"
      />

      <div className="mx-auto max-w-[1600px] space-y-3 p-4 lg:px-6 lg:py-4">
        {/* Filter Bar */}
        <section className="panel p-3.5">
          <div className="flex flex-wrap items-center gap-2.5">
            <label className="relative min-w-[220px] flex-1">
              <Search aria-hidden className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" size={15} />
              <span className="sr-only">搜索字段编码或名称</span>
              <input
                aria-label="搜索字段编码或名称"
                className="control h-9 pl-9 text-sm"
                onChange={(event) => {
                  setQuery(event.target.value);
                  setPage(1);
                }}
                placeholder="搜索字段编码、中文名称或报表名称"
                type="search"
                value={query}
              />
            </label>

            {tables.length > 1 ? (
              <select
                aria-label="按目标表筛选"
                className="control h-9 w-52 text-xs"
                onChange={(event) => {
                  setTableId(Number(event.target.value) || null);
                  setPage(1);
                }}
                value={tableId ?? ""}
              >
                <option value="">全部目标表（{tables.length}）</option>
                {tables.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.table_name} ({t.table_code || t.id})
                  </option>
                ))}
              </select>
            ) : null}

            <div className="flex flex-wrap gap-1" role="group" aria-label="按校核状态筛选">
              {([
                { key: "all", label: "全部", count: counts.all },
                { key: "pending", label: "待校核", count: counts.pending },
                { key: "gap", label: "待补件", count: counts.gap },
                { key: "in_review", label: "审核中", count: counts.in_review },
                { key: "confirmed", label: "已确认", count: counts.confirmed },
              ] as const).map((chip) => {
                const active = statusFilter === chip.key;
                return (
                  <button
                    aria-pressed={active}
                    className={`min-h-8 rounded-[7px] border px-2.5 text-xs transition ${
                      active
                        ? "border-brand-200 bg-brand-50 font-semibold text-brand-700"
                        : "border-line bg-white text-muted hover:bg-mist hover:text-ink"
                    }`}
                    key={chip.key}
                    onClick={() => {
                      setStatusFilter(chip.key);
                      setPage(1);
                    }}
                    type="button"
                  >
                    {chip.label} <span className="ml-0.5 tabular-nums">{chip.count}</span>
                  </button>
                );
              })}
            </div>

            {(query || statusFilter !== "all" || tableId) ? (
              <button
                className="button-ghost min-h-8 px-2 text-xs text-brand-600"
                onClick={() => {
                  setQuery("");
                  setStatusFilter("all");
                  setTableId(null);
                  setPage(1);
                }}
                type="button"
              >
                清除筛选
              </button>
            ) : null}
          </div>
        </section>

        {error ? (
          <PageState
            action={<button className="button-secondary" onClick={() => void loadQueue()} type="button">重新加载</button>}
            description={error}
            kind="error"
            title="字段列表加载失败"
          />
        ) : loading && !items.length ? (
          <PageState description="正在读取当前项目的目标字段与场景校核状态。" kind="loading" title="正在加载字段列表" />
        ) : items.length ? (
          <section className="panel overflow-hidden" aria-label="目标字段列表">
            <div className="overflow-x-auto">
              <div className="min-w-[780px]">
                <div className="grid-head grid grid-cols-[170px_minmax(220px,1.5fr)_140px_110px_minmax(150px,1fr)_96px] gap-3">
                  <span>字段编码</span>
                  <span>字段名称 / 监管口径摘要</span>
                  <span>目标表 / 格式</span>
                  <span>校核状态</span>
                  <span>缺口或下一步</span>
                  <span className="text-right">操作</span>
                </div>
                {items.map((item) => {
                  const isHighlighted = highlightedId === item.id;
                  return (
                    <div
                      className={`grid-row grid grid-cols-[170px_minmax(220px,1.5fr)_140px_110px_minmax(150px,1fr)_96px] items-center gap-3 ${
                        isHighlighted ? "bg-[#eaf1ff]/80 shadow-[inset_3px_0_0_#2356ce]" : ""
                      }`}
                      data-field-row={item.id}
                      key={item.id}
                    >
                      <span className="break-all font-mono text-xs text-[#53637c]">{item.field_code}</span>
                      <div className="min-w-0">
                        <div className="truncate font-medium text-ink">{item.field_name}</div>
                        <div className="mt-0.5 line-clamp-1 text-xs text-muted">
                          {item.regulatory_summary || "-"}
                        </div>
                      </div>
                      <div className="min-w-0 text-xs">
                        <div className="truncate text-ink">{item.table_name || "-"}</div>
                        <div className="truncate font-mono text-[11px] text-muted">{item.data_format || "-"}</div>
                      </div>
                      <div>
                        <StatusPill status={item.calibration_status} />
                      </div>
                      <div className="min-w-0 text-xs text-muted">
                        <span className="line-clamp-2 break-words">
                          {item.gap_reason ||
                            (item.calibration_status === "confirmed"
                              ? "已完成核验，可查看记录"
                              : item.calibration_status === "in_review"
                              ? "等待复核人处理"
                              : "校核业务口径与技术溯源")}
                        </span>
                      </div>
                      <div className="flex justify-end">
                        <Link
                          className="button-secondary min-h-8 px-2.5 text-xs text-brand-600"
                          href={buildDetailHref(item.id)}
                          onClick={() =>
                            saveListReturnContext("fields", {
                              scrollY: window.scrollY,
                              highlightId: item.id,
                              projectId,
                            })
                          }
                        >
                          {item.calibration_status === "gap" ? "查缺口" : item.calibration_status === "pending" ? "校核" : "查看"}
                          <ArrowRight size={13} />
                        </Link>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>

            {/* Pagination Footer */}
            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line bg-slate-50/70 px-5 py-2.5 text-xs text-muted">
              <span className="tabular-nums">
                共 {total} 项 · 第 {page} / {totalPages} 页
              </span>
              <div className="flex items-center gap-2">
                <button
                  className="button-secondary min-h-8 px-2.5 text-xs"
                  disabled={page <= 1 || loading}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                  type="button"
                >
                  <ChevronLeft size={14} />上一页
                </button>
                <button
                  className="button-secondary min-h-8 px-2.5 text-xs"
                  disabled={!hasMore || loading}
                  onClick={() => setPage((p) => p + 1)}
                  type="button"
                >
                  下一页<ChevronRight size={14} />
                </button>
              </div>
            </div>
          </section>
        ) : (
          <div className="empty-state">
            <Table2 className="text-slate-300" size={28} />
            <p>
              {counts.all > 0
                ? "当前筛选条件下没有匹配字段，请调整关键词或清除筛选。"
                : "当前项目还没有目标字段，请先在项目初始化中导入监管需求模板并完成字段解析。"}
            </p>
          </div>
        )}
      </div>
    </main>
  );
}
