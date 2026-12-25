import { formatApiErrorText } from "./http-response.mjs";

const TERMINAL_STATUSES = new Set([
  "completed",
  "partially_completed",
  "blocked",
  "failed",
  "cancelled",
  "timed_out"
]);

export function isTerminalJob(job) {
  return TERMINAL_STATUSES.has(job.status);
}

/**
 * Q01: 统一任务终态、子项计数、拦截原因与本次产出入口判定，供任务列表、任务详情及页面内嵌进度面板共用。
 */
export function summarizeJobOutcome(job) {
  const summary =
    job && typeof job.result_summary_json === "object" && job.result_summary_json !== null
      ? job.result_summary_json
      : {};
  const successCount = Math.max(0, Number(summary.success_count ?? 0) || 0);
  const failedCount = Math.max(0, Number(summary.failed_count ?? 0) || 0);
  const blockedCount = Math.max(0, Number(summary.blocked_count ?? 0) || 0);
  const cancelledCount = Math.max(0, Number(summary.cancelled_count ?? 0) || 0);
  const rawTotal = Math.max(0, Number(summary.total_count ?? 0) || 0);
  const countedSum = successCount + failedCount + blockedCount + cancelledCount;
  const totalCount = Math.max(rawTotal, countedSum);

  const rawStatus = String(job?.status || "");
  let effectiveStatus = rawStatus;
  if (
    rawStatus === "completed" &&
    blockedCount > 0 &&
    successCount === 0 &&
    failedCount === 0 &&
    cancelledCount === 0
  ) {
    effectiveStatus = "blocked";
  } else if (
    rawStatus === "completed" &&
    successCount > 0 &&
    (blockedCount > 0 || failedCount > 0 || cancelledCount > 0)
  ) {
    effectiveStatus = "partially_completed";
  }

  const hasBatchCounts = totalCount > 0 || countedSum > 0;
  const hasNewOutput =
    effectiveStatus === "completed"
      ? !hasBatchCounts || successCount > 0
      : effectiveStatus === "partially_completed"
        ? successCount > 0
        : false;

  const parts = [];
  if (hasBatchCounts) {
    parts.push(`成功 ${successCount}`);
    if (blockedCount > 0) parts.push(`被拦截 ${blockedCount}`);
    if (failedCount > 0) parts.push(`失败 ${failedCount}`);
    if (cancelledCount > 0) parts.push(`已取消 ${cancelledCount}`);
    parts.push(`共 ${totalCount} 项`);
  }
  const breakdownText = parts.join(" · ");

  const budget =
    summary.context_budget && typeof summary.context_budget === "object"
      ? summary.context_budget
      : null;
  const budgetSummaryText = budget?.summary_text
    ? String(budget.summary_text)
    : budget && (budget.facts_available || budget.limit || budget.char_limit)
      ? `事实 ${budget.facts_available ?? 0} 条（已纳入 ${budget.facts_included ?? 0}，省略 ${budget.facts_omitted ?? 0}）；字符 ${budget.chars_used ?? budget.used ?? 0} / ${budget.char_limit ?? budget.limit ?? 0}`
      : null;
  const narrowingSuggestions = Array.isArray(budget?.narrowing_suggestions)
    ? budget.narrowing_suggestions.map((item) => String(item)).filter(Boolean)
    : [];

  let blockedReason =
    typeof summary.blocked_reason === "string" && summary.blocked_reason.trim()
      ? summary.blocked_reason.trim()
      : null;
  if (!blockedReason && effectiveStatus === "blocked") {
    blockedReason =
      (typeof job?.error_message === "string" && job.error_message.trim()) ||
      (budgetSummaryText
        ? `本次任务全部被拦截（${budgetSummaryText}），未生成新的候选结果。`
        : "本次任务全部被拦截，未生成新的候选结果。");
  }

  let outputNotice = null;
  if (effectiveStatus === "blocked") {
    outputNotice =
      "本次任务全部被拦截，未写入新候选；页面中如仍显示候选草稿，均为历史旧稿，请核对生成时间与版本。";
  } else if (effectiveStatus === "partially_completed" && blockedCount > 0) {
    outputNotice = `本次任务部分成功（成功 ${successCount}，被拦截 ${blockedCount}），被拦截项仍保留原历史内容。`;
  } else if (effectiveStatus === "cancelled") {
    outputNotice = "任务已取消，未执行项不会写入新候选。";
  }

  return {
    effectiveStatus,
    successCount,
    failedCount,
    blockedCount,
    cancelledCount,
    totalCount,
    hasBatchCounts,
    hasNewOutput,
    breakdownText,
    blockedReason,
    budgetSummaryText,
    narrowingSuggestions,
    outputNotice
  };
}

export function describeKnowledgeJob(job) {
  const { effectiveStatus } = summarizeJobOutcome(job);
  if (effectiveStatus === "queued") {
    return "文件已上传，等待后台索引";
  }
  if (effectiveStatus === "running") {
    const step = job.current_step || "正在解析和索引";
    return `${step}（${job.progress || 0}%）`;
  }
  if (effectiveStatus === "completed") {
    return "解析和索引完成";
  }
  if (effectiveStatus === "blocked") {
    return "任务已被拦截，未产生新结果";
  }
  if (effectiveStatus === "partially_completed") {
    return "索引部分完成，请查看后台任务详情";
  }
  if (effectiveStatus === "cancelled") {
    return "索引任务已取消";
  }
  if (effectiveStatus === "failed") {
    const error = job.error_message
      ? formatApiErrorText(JSON.stringify({ detail: job.error_message }), 500)
      : "请查看后台任务日志";
    return `索引失败：${error}`;
  }
  return `索引状态：${effectiveStatus}`;
}
