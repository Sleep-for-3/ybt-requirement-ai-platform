/**
 * 异步草稿生成轮询工具（P1-6）。
 *
 * 兼容两类服务端响应：
 * - 202 异步提交响应（含 `job_id` 与 `status`）：按间隔轮询 `/jobs/{job_id}`，上报进度，完成后重新读取映射；
 * - 200 同步映射响应（旧行为/本地同步模式）：直接返回映射对象。
 */

export function isAsyncDraftJobResponse(payload) {
  return Boolean(
    payload &&
      typeof payload === "object" &&
      typeof payload.job_id === "number" &&
      payload.job_id > 0 &&
      typeof payload.status === "string"
  );
}

export function describeDraftJobProgress(job) {
  const status = String(job?.status || "").toLowerCase();
  const jobId = job?.job_id ?? job?.id;
  const label = jobId ? ` #${jobId}` : "";
  const summary = job?.result_summary && typeof job.result_summary === "object" ? job.result_summary : null;
  const blockedCount = Number(summary?.blocked_count || 0);
  const successCount = Number(summary?.success_count || 0);
  if (status === "queued") return `候选草稿任务${label} 已排队，正在等待后台执行…`;
  if (status === "running") return `候选草稿任务${label} 正在生成中…`;
  if (status === "blocked" || (status === "completed" && blockedCount > 0 && successCount === 0)) {
    const reason = String(job?.error_message || summary?.blocked_reason || "").trim();
    return reason || `候选草稿任务${label} 已被拦截，未写入新候选草稿。`;
  }
  if (status === "completed") return "候选草稿已生成，尚未采用。";
  if (status === "partially_completed") return `候选草稿任务${label} 部分完成，请核对本次产出与被拦截项。`;
  if (status === "cancelled") return `候选草稿生成任务${label} 已取消，未写入候选草稿。`;
  if (status === "timed_out") return `候选草稿生成任务${label} 执行超时，请在任务中心查看详情。`;
  if (status === "failed") {
    const reason = String(job?.error_message || "").trim();
    return reason || `候选草稿生成任务${label} 执行失败，请稍后重试。`;
  }
  return `候选草稿任务${label} 处理中…`;
}

function createAbortError() {
  return new DOMException("Aborted", "AbortError");
}

function classifyDraftTerminalStatus(job) {
  const status = String(job?.status || "").toLowerCase();
  const summary = job?.result_summary && typeof job.result_summary === "object" ? job.result_summary : null;
  const blockedCount = Number(summary?.blocked_count || 0);
  const successCount = Number(summary?.success_count || 0);
  if (status === "blocked" || (status === "completed" && blockedCount > 0 && successCount === 0)) {
    return "error";
  }
  if (status === "completed" || status === "partially_completed") {
    return "completed";
  }
  if (status === "failed" || status === "cancelled" || status === "timed_out") {
    return "error";
  }
  return "pending";
}

function waitWithAbort(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(createAbortError());
      return;
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      reject(createAbortError());
    };
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

export async function runAsyncDraftGeneration({
  submit,
  getJob,
  reloadMapping,
  onProgress,
  signal,
  subscribeSessionChange,
  pollIntervalMs = 1500,
  maxPolls = 240,
  sleep = waitWithAbort,
}) {
  const controller = new AbortController();
  const abortInternal = () => {
    if (!controller.signal.aborted) {
      controller.abort();
    }
  };
  if (signal?.aborted) {
    abortInternal();
  } else if (signal) {
    signal.addEventListener("abort", abortInternal, { once: true });
  }
  const unsubscribeSession =
    typeof subscribeSessionChange === "function"
      ? subscribeSessionChange(() => {
          abortInternal();
        })
      : null;

  try {
    if (controller.signal.aborted) {
      throw createAbortError();
    }
    const initial = await submit();
    if (controller.signal.aborted) {
      throw createAbortError();
    }
    if (!isAsyncDraftJobResponse(initial)) {
      return initial;
    }

    let current = initial;
    const jobId = initial.job_id;
    if (onProgress) onProgress(describeDraftJobProgress(current), current);

    const initialOutcome = classifyDraftTerminalStatus(current);
    if (initialOutcome === "completed") {
      return reloadMapping();
    }
    if (initialOutcome === "error") {
      throw new Error(describeDraftJobProgress(current));
    }

    for (let attempt = 0; attempt < maxPolls; attempt += 1) {
      await sleep(pollIntervalMs, controller.signal);
      if (controller.signal.aborted) {
        throw createAbortError();
      }
      current = await getJob(jobId);
      if (controller.signal.aborted) {
        throw createAbortError();
      }
      if (onProgress) onProgress(describeDraftJobProgress(current), current);

      const outcome = classifyDraftTerminalStatus(current);
      if (outcome === "completed") {
        if (controller.signal.aborted) {
          throw createAbortError();
        }
        return reloadMapping();
      }
      if (outcome === "error") {
        throw new Error(describeDraftJobProgress(current));
      }
    }

    throw new Error(
      `候选草稿任务 #${jobId} 仍在后台执行中（等待超时），请在任务中心（/jobs/${jobId}）查看执行进度。`
    );
  } finally {
    signal?.removeEventListener("abort", abortInternal);
    if (typeof unsubscribeSession === "function") {
      unsubscribeSession();
    }
  }
}
