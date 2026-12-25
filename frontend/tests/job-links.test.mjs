import assert from "node:assert/strict";
import test from "node:test";

import { jobDetailsHref } from "../lib/job-links.mjs";
import { isTerminalJob, summarizeJobOutcome } from "../lib/background-job.mjs";

test("task detail links navigate to a dedicated detail route", () => {
  assert.equal(jobDetailsHref(28), "/jobs/28");
});

test("Q01 全部拦截任务不显示已完成，隐藏本次结果入口，并展示拦截原因与旧稿提示", () => {
  const blockedJob = {
    id: 14,
    status: "blocked",
    progress: 100,
    error_message: "生成被拦截（CONTEXT_FACT_LIMIT_EXCEEDED）：事实 53 条（上限 30 条，超出并省略 23 条）；字符 4038 / 6000",
    result_summary_json: {
      success_count: 0,
      failed_count: 0,
      blocked_count: 1,
      total_count: 1,
      blocked_reason: "生成被拦截（CONTEXT_FACT_LIMIT_EXCEEDED）：事实 53 条（上限 30 条，超出并省略 23 条）；字符 4038 / 6000",
      context_budget: {
        facts_available: 53,
        facts_included: 30,
        facts_omitted: 23,
        fact_limit: 30,
        chars_used: 4038,
        char_limit: 6000,
        summary_text: "事实 53 条（上限 30 条，超出并省略 23 条）；字符 4038 / 6000",
        narrowing_suggestions: ["缩小生成范围：按单个字段或单个业务场景分批提交"],
      },
    },
  };
  assert.equal(isTerminalJob(blockedJob), true);
  const outcome = summarizeJobOutcome(blockedJob);
  assert.equal(outcome.effectiveStatus, "blocked");
  assert.equal(outcome.hasNewOutput, false);
  assert.match(outcome.breakdownText, /成功 0/);
  assert.match(outcome.breakdownText, /被拦截 1/);
  assert.match(outcome.breakdownText, /共 1 项/);
  assert.match(outcome.blockedReason, /53 条/);
  assert.match(outcome.outputNotice, /历史旧稿/);
  assert.equal(outcome.narrowingSuggestions.length, 1);

  // Even legacy rows recorded as completed with 0/1 blocked are normalized to blocked
  const legacyBlocked = summarizeJobOutcome({
    id: 15,
    status: "completed",
    result_summary_json: { success_count: 0, failed_count: 0, blocked_count: 1, total_count: 1 },
  });
  assert.equal(legacyBlocked.effectiveStatus, "blocked");
  assert.equal(legacyBlocked.hasNewOutput, false);
});

test("Q01 全部成功、部分拦截、部分失败、混合与取消任务的各项计数之和等于总数", () => {
  const allOk = summarizeJobOutcome({
    id: 20,
    status: "completed",
    result_summary_json: { success_count: 3, failed_count: 0, blocked_count: 0, total_count: 3 },
  });
  assert.equal(allOk.effectiveStatus, "completed");
  assert.equal(allOk.hasNewOutput, true);
  assert.equal(allOk.successCount + allOk.failedCount + allOk.blockedCount + allOk.cancelledCount, allOk.totalCount);

  const partialBlocked = summarizeJobOutcome({
    id: 21,
    status: "partially_completed",
    result_summary_json: { success_count: 2, failed_count: 0, blocked_count: 1, total_count: 3 },
  });
  assert.equal(partialBlocked.effectiveStatus, "partially_completed");
  assert.equal(partialBlocked.hasNewOutput, true);
  assert.equal(partialBlocked.successCount + partialBlocked.blockedCount, partialBlocked.totalCount);
  assert.match(partialBlocked.outputNotice, /被拦截 1/);

  const mixed = summarizeJobOutcome({
    id: 22,
    status: "partially_completed",
    result_summary_json: { success_count: 1, failed_count: 1, blocked_count: 1, cancelled_count: 1, total_count: 4 },
  });
  assert.equal(
    mixed.successCount + mixed.failedCount + mixed.blockedCount + mixed.cancelledCount,
    mixed.totalCount
  );
  assert.match(mixed.breakdownText, /成功 1 · 被拦截 1 · 失败 1 · 已取消 1 · 共 4 项/);

  const cancelled = summarizeJobOutcome({
    id: 23,
    status: "cancelled",
    result_summary_json: { success_count: 0, failed_count: 0, blocked_count: 0, cancelled_count: 2, total_count: 2 },
  });
  assert.equal(cancelled.effectiveStatus, "cancelled");
  assert.equal(cancelled.hasNewOutput, false);
});
