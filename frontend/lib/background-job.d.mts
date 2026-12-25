import type { BackgroundJobSummary } from "./types";

export interface JobOutcomeSummary {
  effectiveStatus: string;
  successCount: number;
  failedCount: number;
  blockedCount: number;
  cancelledCount: number;
  totalCount: number;
  hasBatchCounts: boolean;
  hasNewOutput: boolean;
  breakdownText: string;
  blockedReason: string | null;
  budgetSummaryText: string | null;
  narrowingSuggestions: string[];
  outputNotice: string | null;
}

export function isTerminalJob(job: Pick<BackgroundJobSummary, "status">): boolean;
export function summarizeJobOutcome(
  job: Pick<BackgroundJobSummary, "status" | "error_message" | "result_summary_json"> | null | undefined
): JobOutcomeSummary;
export function describeKnowledgeJob(
  job: Pick<BackgroundJobSummary, "status" | "progress" | "current_step" | "error_message" | "result_summary_json">
): string;
