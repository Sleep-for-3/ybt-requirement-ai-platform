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
  if (status === "queued") return `候选草稿任务 #${job.job_id ?? job.id} 已排队，正在等待后台执行…`;
  if (status === "running") return `候选草稿任务 #${job.job_id ?? job.id} 正在生成中…`;
  if (status === "completed") return "候选草稿已生成，尚未采用。";
  if (status === "cancelled") return "候选草稿生成任务已取消。";
  if (status === "failed") {
    const reason = String(job?.error_message || "").trim();
    return reason || "候选草稿生成失败，请稍后重试。";
  }
  return "候选草稿任务处理中…";
}

function waitWithAbort(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException("Aborted", "AbortError"));
      return;
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      reject(new DOMException("Aborted", "AbortError"));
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
  pollIntervalMs = 1500,
  maxPolls = 240,
  sleep = waitWithAbort,
}) {
  const initial = await submit();
  if (!isAsyncDraftJobResponse(initial)) {
    return initial;
  }

  let current = initial;
  const jobId = initial.job_id;
  if (onProgress) onProgress(describeDraftJobProgress(current), current);

  for (let attempt = 0; attempt < maxPolls; attempt += 1) {
    const status = String(current?.status || "").toLowerCase();
    if (status === "completed") {
      return reloadMapping();
    }
    if (status === "failed" || status === "cancelled") {
      throw new Error(describeDraftJobProgress(current));
    }
    await sleep(pollIntervalMs, signal);
    if (signal?.aborted) {
      throw new DOMException("Aborted", "AbortError");
    }
    current = await getJob(jobId);
    if (onProgress) onProgress(describeDraftJobProgress(current), current);
  }

  throw new Error(`候选草稿任务 #${jobId} 等待超时，请在任务中心查看执行进度。`);
}
