export interface AsyncDraftJob {
  id?: number;
  job_id?: number;
  status: string;
  error_message?: string | null;
  status_url?: string;
}

export function isAsyncDraftJobResponse(payload: unknown): payload is AsyncDraftJob & { job_id: number };
export function describeDraftJobProgress(job: AsyncDraftJob | null | undefined): string;
export function runAsyncDraftGeneration<T>(options: {
  submit: () => Promise<T | (AsyncDraftJob & { job_id: number })>;
  getJob: (jobId: number) => Promise<AsyncDraftJob>;
  reloadMapping: () => Promise<T>;
  onProgress?: (message: string, job: AsyncDraftJob) => void;
  signal?: AbortSignal;
  pollIntervalMs?: number;
  maxPolls?: number;
  sleep?: (ms: number, signal?: AbortSignal) => Promise<void>;
}): Promise<T>;
