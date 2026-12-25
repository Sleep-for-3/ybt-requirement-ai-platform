"use client";

import Link from "next/link";

import { StatefulLink } from "@/components/StatefulLink";
import { JobStatusBadge } from "@/components/jobs/JobStatusBadge";
import { BackgroundJobSummary } from "@/lib/api";
import { formatApiErrorText } from "@/lib/http-response.mjs";
import { useJobPollingStatus } from "@/hooks/useJobPolling";
import { jobDetailsHref } from "@/lib/job-links.mjs";
import { summarizeJobOutcome } from "@/lib/background-job.mjs";

const JOB_TYPE_LABELS: Record<string, string> = {
  agent_task_run: "智能体分析",
  resource_batch_import: "统一批量导入",
  batch_ai_generation_business: "批量生成业务口径草稿",
  batch_ai_generation_technical: "批量生成技术溯源草稿",
  batch_review_tasks: "批量创建审核任务",
  column_profile: "字段探查",
  catalog_column_profile: "字段探查",
  deliverable_generate_field_items: "生成正式交付内容",
  deliverable_render_excel: "渲染正式交付文件",
  excel_export: "导出口径与溯源表",
  knowledge_ingestion: "知识文件摄取",
  knowledge_document_ingest: "知识文件摄取",
  knowledge_reindex: "知识库重新索引",
  knowledge_embedding_reindex: "正式语义索引重建",
  lineage_export: "血缘分析结果导出",
  metadata_sync: "元数据同步",
  project_manifest_export: "项目元数据清单（非完整备份）",
  // retired key kept so historical jobs still render with an honest label
  project_backup: "项目元数据清单（非完整备份）",
  rag_evaluation: "知识检索效果评估",
  repository_sync: "代码仓库同步",
  script_repository_sync: "代码仓库同步",
  script_upload_ingestion: "SQL 文件解析与血缘分析",
  sql_archive_ingest: "SQL 文件解析与血缘分析",
  uat_run_execute: "验收运行"
};

const ERROR_LABELS: Record<string, string> = {
  "All items failed": "所有任务项均执行失败",
  "No worker handler is registered for this job type": "当前任务类型没有可用的后台处理程序"
};

function dateText(value?: string | null) {
  return value ? new Date(value).toLocaleString("zh-CN", { hour12: false }) : "—";
}

export function jobTypeLabel(jobType: string) {
  return JOB_TYPE_LABELS[jobType] || jobType.replaceAll("_", " ");
}

export function JobProgressPanel({
  job,
  compact = false,
  resultHref,
  showDetailsLink = true,
  showJobId = true
}: {
  job: BackgroundJobSummary;
  compact?: boolean;
  resultHref?: string;
  showDetailsLink?: boolean;
  showJobId?: boolean;
}) {
  // R08: 公共进度区统一接入“断连/恢复”提示 —— 所有渲染本组件的页面自动获得，
  // 不再只给主任务详情页单独接线。状态按 job 归属，互不污染。
  const { unavailable, lastSuccessAt, resume } = useJobPollingStatus(job.id);
  const outcome = summarizeJobOutcome(job);
  const hasProgress = Number.isFinite(job.progress) && job.progress > 0;
  const safeError =
    outcome.effectiveStatus !== "blocked" && job.error_message
      ? ERROR_LABELS[job.error_message] || formatApiErrorText(JSON.stringify({ detail: job.error_message }), 500)
      : null;

  return (
    <section aria-live="polite" className="rounded-xl border border-line bg-white p-4" data-job-id={job.id}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        {/* R08: 断连与恢复入口（可见、可操作）。 */}
        {unavailable ? (
          <div className="w-full rounded-lg border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900" role="status">
            <span>后台任务状态暂时无法更新（{unavailable}）。显示的是最后一次成功读取的状态。</span>
            {lastSuccessAt ? (
              <span className="ml-1 text-amber-700">
                最后成功：{new Date(lastSuccessAt).toLocaleTimeString("zh-CN", { hour12: false })}
              </span>
            ) : null}
            <button className="ml-2 underline" onClick={resume} type="button">立即重试</button>
          </div>
        ) : null}
        <div>
          <div className="text-sm font-semibold text-ink">{jobTypeLabel(job.job_type)} {showJobId ? <span className="font-normal text-slate-400">#{job.id}</span> : null}</div>
          {!compact ? <div className="mt-1 text-xs text-slate-500">创建：{dateText(job.created_at)} · 开始：{dateText(job.started_at)}</div> : null}
        </div>
        <JobStatusBadge status={outcome.effectiveStatus} />
      </div>
      {job.current_step ? <p className="mt-3 text-sm text-slate-600">{job.current_step}</p> : null}
      {hasProgress ? (
        <div className="mt-3">
          <div className="mb-1 flex flex-wrap justify-between gap-2 text-xs text-slate-500">
            <span>{outcome.breakdownText || "任务进度"}</span>
            <span>{outcome.effectiveStatus === "blocked" ? "已拦截（无新产出）" : `${job.progress}%`}</span>
          </div>
          <div className="h-2 overflow-hidden rounded-full bg-slate-100">
            <div
              className={`h-full rounded-full transition-[width] ${outcome.effectiveStatus === "blocked" ? "bg-amber-500" : outcome.effectiveStatus === "failed" ? "bg-coral-500" : "bg-pine"}`}
              style={{ width: `${Math.min(100, Math.max(0, job.progress))}%` }}
            />
          </div>
        </div>
      ) : (
        <p className="mt-3 text-xs text-slate-500">
          {job.status === "queued" ? "任务已创建，正在等待 Worker 处理" : job.status === "running" ? "后台正在处理，当前任务未提供精确百分比" : outcome.breakdownText}
        </p>
      )}
      {outcome.blockedReason ? (
        <div className="mt-3 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900" role="alert">
          <p className="font-medium">{outcome.blockedReason}</p>
          {outcome.budgetSummaryText ? <p className="mt-1 text-xs text-amber-800">上下文预算：{outcome.budgetSummaryText}</p> : null}
          {outcome.narrowingSuggestions.length ? (
            <ul className="mt-1.5 list-disc pl-4 text-xs text-amber-800 space-y-0.5">
              {outcome.narrowingSuggestions.map((hint, idx) => (
                <li key={idx}>{hint}</li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}
      {outcome.outputNotice ? (
        <p className="mt-2 text-xs text-slate-600" role="status">{outcome.outputNotice}</p>
      ) : null}
      {safeError ? <p className="mt-3 rounded-lg border border-coral-200 bg-coral-50 px-3 py-2 text-sm text-coral-700" role="alert">{safeError}</p> : null}
      <div className="mt-3 flex gap-3 text-sm">
        {showDetailsLink ? <StatefulLink className="font-medium text-pine-700 hover:underline" href={jobDetailsHref(job.id)}>查看任务详情</StatefulLink> : null}
        {resultHref && outcome.hasNewOutput ? <Link className="font-medium text-pine-700 hover:underline" href={resultHref}>查看结果</Link> : null}
      </div>
    </section>
  );
}
