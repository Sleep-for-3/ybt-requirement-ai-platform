"use client";

import { ListChecks } from "lucide-react";
import { useParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { useProjectWorkspace } from "@/components/ProjectContext";
import { statusLabel } from "@/lib/product-language";

import { WorkspaceHeader } from "@/components/WorkspaceHeader";
import { apiGet } from "@/lib/api";

type EvaluationRun = {
  project_id: number;
  id?: number;
  run_name?: string | null;
  status?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  created_by?: string | null;
  retrieval_config_json?: { top_k?: number } | null;
  summary_metrics_json?: Record<string, number | undefined> | null;
};

type EvaluationResult = {
  id?: number;
  evaluation_case_id?: number;
  generated_answer?: string | null;
  error_message?: string | null;
  recall_at_k?: number;
  reciprocal_rank?: number;
  source_hit?: boolean;
  citation_coverage?: number;
  groundedness_score?: number;
  keyword_coverage?: number;
  latency_ms?: number;
};

function statusBadgeClass(status?: unknown) {
  const value = String(status || "").toLowerCase();
  if (["approved", "success", "completed", "enabled"].includes(value)) return "badge-success";
  if (["failed", "rejected", "error"].includes(value)) return "badge-danger";
  if (["pending", "running", "processing"].includes(value)) return "badge-warning";
  if (["parsed", "draft", "info"].includes(value)) return "badge-info";
  return "badge-neutral";
}

function formatRatio(value?: unknown) {
  return typeof value === "number" && Number.isFinite(value) ? `${(value * 100).toFixed(1)}%` : "—";
}

function formatScore(value?: unknown) {
  return typeof value === "number" && Number.isFinite(value) ? value.toFixed(3) : "—";
}

function formatMs(value?: unknown) {
  return typeof value === "number" && Number.isFinite(value) ? `${Math.round(value)} ms` : "—";
}

function formatTime(value?: unknown) {
  if (typeof value !== "string" || !value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString("zh-CN", { hour12: false });
}

export default function Page() {
  const id = Number(useParams<{ runId: string }>().runId);
  const { projectId } = useProjectWorkspace();
  const query = useQuery({
    queryKey: ["evaluation-result", projectId, id],
    enabled: Boolean(projectId) && Number.isSafeInteger(id) && id > 0,
    queryFn: async ({ signal }) => {
      const run = await apiGet<EvaluationRun>(`/evaluation-runs/${id}`, { signal });
      if (run.project_id !== projectId) throw new Error("当前项目与评测所属项目不一致");
      const results = await apiGet<EvaluationResult[]>(`/evaluation-runs/${id}/results`, { signal });
      return { run, results };
    },
    staleTime: 0,
    refetchInterval: query => !query.state.error && ["pending", "queued", "running", "processing"].includes(query.state.data?.run.status || "") ? 4000 : false
  });
  const run = query.data?.run;
  const results = query.data?.results ?? [];
  const metrics = run?.summary_metrics_json;
  return (
    <main>
      <WorkspaceHeader title="评测结果" actions={<button className="button-secondary" disabled={query.isFetching} onClick={() => void query.refetch()}>刷新结果</button>} />
      <div className="mx-auto max-w-6xl space-y-4 p-4 lg:p-6">
        {query.isError || !query.isEnabled ? <div role="alert" className="panel p-5">无法读取评测，请确认当前项目、运行编号及访问权限。</div>
          : query.isPending ? <p role="status">正在加载评测…</p> : <>
        <section className="panel">
          <div className="panel-header flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-[15px] font-semibold text-ink">{run?.run_name || `评测运行 #${id || "—"}`}</h2>
              <p className="mt-0.5 text-xs text-slate-500">运行编号 #{id || "—"}</p>
            </div>
            <span className={statusBadgeClass(run?.status)}>{statusLabel(run?.status || "unknown")}</span>
          </div>
          <div className="panel-body grid gap-4 text-sm sm:grid-cols-2 lg:grid-cols-4">
            <div>
              <p className="text-xs font-medium text-slate-500">开始时间</p>
              <p className="mt-1 text-ink">{formatTime(run?.started_at)}</p>
            </div>
            <div>
              <p className="text-xs font-medium text-slate-500">结束时间</p>
              <p className="mt-1 text-ink">{formatTime(run?.finished_at)}</p>
            </div>
            <div>
              <p className="text-xs font-medium text-slate-500">创建人</p>
              <p className="mt-1 text-ink">{run?.created_by || "—"}</p>
            </div>
            <div>
              <p className="text-xs font-medium text-slate-500">检索 Top-K</p>
              <p className="mt-1 text-ink">{run?.retrieval_config_json?.top_k ?? "—"}</p>
            </div>
          </div>
        </section>

        {metrics?.degraded_count != null ? <section className="panel p-5">
          <h2 className="font-semibold">生成质量</h2>
          <div className="mt-4 grid grid-cols-2 gap-4 text-sm sm:grid-cols-5">
            {[
              ["回答得分", formatRatio(metrics.answer_correctness)],
              ["有证据支持", metrics.grounded_count], ["降级", metrics.degraded_count],
              ["待确认", metrics.needs_confirmation_count], ["运行失败", metrics.failed_query_count]
            ].map(([label, value]) => <div key={label}><span className="text-slate-500">{label}</span>
              <p className="mt-1 text-xl font-semibold tabular-nums">{value ?? "—"}</p></div>)}
          </div>
          <p className="mt-3 text-xs text-slate-500">回答得分按关键词和引用计算。降级、待确认和失败案例的回答得分为零，检索指标单独统计。</p>
        </section> : run?.status === "completed" ? <p className="badge-warning">历史评测未区分降级回答，请重新运行以获取新指标。</p> : null}
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div className="stat-card">
            <div className="stat-label">用例数</div>
            <div className="stat-value">{typeof metrics?.case_count === "number" ? metrics?.case_count : results.length}</div>
          </div>
          <div className="stat-card">
            <div className="stat-label">Recall@5</div>
            <div className="stat-value">{formatRatio(metrics?.recall_at_5)}</div>
          </div>
          <div className="stat-card">
            <div className="stat-label">Recall@10</div>
            <div className="stat-value">{formatRatio(metrics?.recall_at_10)}</div>
          </div>
          <div className="stat-card">
            <div className="stat-label">MRR</div>
            <div className="stat-value">{formatScore(metrics?.mrr)}</div>
          </div>
          <div className="stat-card">
            <div className="stat-label">来源命中率</div>
            <div className="stat-value">{formatRatio(metrics?.source_hit_rate)}</div>
          </div>
          <div className="stat-card">
            <div className="stat-label">引用覆盖率</div>
            <div className="stat-value">{formatRatio(metrics?.citation_coverage)}</div>
          </div>
          <div className="stat-card">
            <div className="stat-label">证据支持率</div>
            <div className="stat-value">{formatRatio(metrics?.groundedness)}</div>
          </div>
          <div className="stat-card">
            <div className="stat-label">平均耗时</div>
            <div className="stat-value">{formatMs(metrics?.average_latency_ms)}</div>
          </div>
        </div>

        <section className="panel">
          <div className="panel-header flex items-center gap-2">
            <h2 className="text-[15px] font-semibold text-ink">逐条案例结果</h2>
            <span className="badge-neutral">{results.length} 条</span>
          </div>
          {results.length ? (
            <div className="overflow-x-auto">
              <div className="min-w-[900px]">
                <div className="grid-head grid grid-cols-[minmax(0,2fr)_repeat(6,minmax(0,1fr))_88px] gap-3">
                  <span>案例</span>
                  <span>Recall@K</span>
                  <span>MRR</span>
                  <span>来源命中</span>
                  <span>引用覆盖</span>
                  <span>证据支持率</span>
                  <span>关键词覆盖</span>
                  <span>耗时</span>
                </div>
                {results.map((item, index) => (
                  <div
                    className="grid-row grid grid-cols-[minmax(0,2fr)_repeat(6,minmax(0,1fr))_88px] items-center gap-3"
                    key={item?.id ?? index}
                  >
                    <div className="min-w-0">
                      <p className="font-medium text-ink">案例 #{item?.evaluation_case_id ?? "—"}</p>
                      {item?.generated_answer ? (
                        <details className="mt-1 text-xs text-slate-600"><summary className="cursor-pointer text-pine">查看回答</summary><p className="mt-2 whitespace-pre-wrap break-words">{item.generated_answer}</p></details>
                      ) : null}
                      {item?.error_message ? (
                        <p className="mt-0.5 truncate text-xs text-coral-600">{item.error_message}</p>
                      ) : null}
                    </div>
                    <span className="tabular-nums text-slate-600">{formatRatio(item?.recall_at_k)}</span>
                    <span className="tabular-nums text-slate-600">{formatScore(item?.reciprocal_rank)}</span>
                    <div>
                      {item?.source_hit ? <span className="badge-success">命中</span> : <span className="badge-neutral">未命中</span>}
                    </div>
                    <span className="tabular-nums text-slate-600">{formatRatio(item?.citation_coverage)}</span>
                    <span className="tabular-nums text-slate-600">{formatRatio(item?.groundedness_score)}</span>
                    <span className="tabular-nums text-slate-600">{formatRatio(item?.keyword_coverage)}</span>
                    <span className="tabular-nums text-slate-600">{formatMs(item?.latency_ms)}</span>
                  </div>
                ))}
              </div>
            </div>
          ) : (
            <div className="panel-body">
              <div className="empty-state">
                <ListChecks className="text-slate-300" size={28} />
                <p>暂无案例结果，运行中的任务会自动刷新</p>
              </div>
            </div>
          )}
        </section>

        <details className="panel">
          <summary className="cursor-pointer select-none px-5 py-3.5 text-sm font-medium text-slate-600 transition hover:text-ink">
            原始数据
          </summary>
          <pre className="overflow-auto border-t border-line bg-mist/60 p-4 text-xs leading-relaxed text-slate-600">
            {JSON.stringify({ run, results }, null, 2)}
          </pre>
        </details>
        </>}
      </div>
    </main>
  );
}
