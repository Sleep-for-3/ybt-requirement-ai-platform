"use client";

import { useEffect, useState } from "react";

import { WorkspaceHeader } from "@/components/WorkspaceHeader";
import { apiGet } from "@/lib/api";
import { ApiError } from "@/lib/http-response.mjs";
import { statusLabel } from "@/lib/product-language";

type Check = { revision?: string | null; current_revision?: string | null; head_revision?: string | null; status?: string; message?: string; latency_ms?: number; details?: Record<string, unknown> };
type Health = { status?: string; checks?: Record<string, Check>; summary?: Record<string, unknown> };

const CHECK_LABELS: Record<string, string> = {
  application: "应用服务",
  database: "PostgreSQL 数据库",
  alembic_revision: "数据库迁移版本",
  storage: "存储服务",
  redis: "Redis",
  task_queue: "后台任务队列",
  vector_store: "向量检索服务",
  llm_provider: "大语言模型运行时",
  embedding_provider: "嵌入模型运行时",
  semantic_index: "语义索引",
  disk_space: "磁盘空间",
};

export default function SystemHealthPage() {
  const [data, setData] = useState<Health | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(true);
  const [updatedAt, setUpdatedAt] = useState("");
  async function refresh() {
    setError("");
    setBusy(true);
    try {
      setData(await apiGet<Health>("/health/details"));
      setUpdatedAt(new Date().toLocaleString("zh-CN"));
    } catch (cause) {
      setData(null);
      setUpdatedAt("");
      const status = cause instanceof ApiError ? cause.status : 0;
      if (status === 401) setError("登录状态已失效，请重新登录。");
      else if (status === 403) setError("当前账号无平台健康查看权限。");
      else if (status === 500 || status === 503) setError("健康检查服务暂时不可用，请稍后重试。");
      else if (status === 0) setError("无法连接服务，请检查后端是否正常运行。");
      else setError(cause instanceof Error ? cause.message : "无法读取系统健康详情，请稍后重试。");
    } finally { setBusy(false); }
  }
  useEffect(() => { void refresh(); }, []);
  const clientRevision = process.env.NEXT_PUBLIC_YBT_REVISION;
  const serverRevision = data?.checks?.application?.revision;
  const migration = data?.checks?.alembic_revision;
  const known = Boolean(clientRevision && serverRevision);
  const checks = Object.entries(data?.checks ?? {});
  return <main><WorkspaceHeader title="平台健康" meta="PostgreSQL、Redis、Celery、向量检索与运行时的真实健康检查" />
    <div className="mx-auto max-w-6xl space-y-5 p-4 lg:p-6">
      <div className="flex items-center justify-between"><p className="text-xs text-slate-500">最近刷新：{updatedAt || (busy ? "加载中…" : "—")}</p><button className="button-secondary" disabled={busy} onClick={() => void refresh()} type="button">刷新健康状态</button></div>
      {error ? <div className="rounded-lg border border-coral-200 bg-coral-50 px-3 py-2 text-sm text-coral-700" role="alert">{error}</div> : null}
      {data && <section className="panel">
        <div className="panel-header flex flex-wrap items-center justify-between gap-2">
          <h2 className="font-semibold">部署版本</h2>
          {!known ? <span className="badge-neutral">缺少构建信息，无法比对</span> :
            clientRevision === serverRevision ? <span className="badge-success">前后端提交一致</span> :
            <span className="badge-warning">前后端提交不同</span>}
        </div>
        <dl className="panel-body grid gap-4 text-sm sm:grid-cols-2">
          {[
            ["当前页面构建提交", clientRevision], ["API 构建提交", serverRevision],
            ["当前数据库版本", migration?.current_revision], ["应用要求的迁移版本", migration?.head_revision]
          ].map(([label, value]) => <div key={label}><dt className="text-xs text-slate-500">{label}</dt>
            <dd className="mt-1 break-all font-mono">{value || "未提供"}</dd></div>)}
        </dl>
        <p className="px-5 pb-4 text-xs text-slate-500">仅比较当前页面和 API 的构建记录，未连接 GitHub 查询最新提交。</p>
      </section>}
      <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">{checks.map(([checkName, check]) => <article className="stat-card" key={checkName}><div className="flex items-center justify-between"><strong className="text-sm text-ink">{CHECK_LABELS[checkName] || checkName}</strong><span className={check.status === "healthy" || check.status === "ready" ? "badge-success" : check.status === "degraded" ? "badge-warning" : "badge-danger"}>{statusLabel(check.status)}</span></div><p className="mt-3 text-xs text-slate-600">{check.message || "未提供详情"}</p>{typeof check.latency_ms === "number" ? <p className="mt-2 text-xs text-slate-400">延迟 {Math.round(check.latency_ms)} ms</p> : null}</article>)}</section>
      {!error && data && !checks.length ? <div className="empty-state"><p>服务未返回可展示的逐项检查结果</p></div> : null}
    </div>
  </main>;
}
