import assert from "node:assert/strict";
import test from "node:test";

import {
  describeDraftJobProgress,
  isAsyncDraftJobResponse,
  runAsyncDraftGeneration,
} from "../lib/draft-generation.mjs";

test("P1-6 识别 202 异步提交响应与 200 同步映射响应", () => {
  assert.equal(isAsyncDraftJobResponse({ job_id: 42, status: "queued" }), true);
  assert.equal(isAsyncDraftJobResponse({ id: 7, mapping_status: "draft" }), false);
});

test("P1-6 异步轮询经历 queued → running → completed 后重新拉取映射", async () => {
  const progress = [];
  const pollStates = [
    { id: 88, job_id: 88, status: "running" },
    { id: 88, job_id: 88, status: "completed" },
  ];
  let reloadCalls = 0;

  const result = await runAsyncDraftGeneration({
    submit: async () => ({ job_id: 88, status: "queued" }),
    getJob: async (jobId) => {
      assert.equal(jobId, 88);
      return pollStates.shift();
    },
    reloadMapping: async () => {
      reloadCalls += 1;
      return { id: 12, ai_generated_content: "新生成的草稿" };
    },
    onProgress: (message) => progress.push(message),
    sleep: async () => {},
  });

  assert.equal(reloadCalls, 1);
  assert.equal(result.ai_generated_content, "新生成的草稿");
  assert.equal(progress.length, 3);
  assert.match(progress[0], /排队/);
  assert.match(progress[1], /生成中/);
  assert.match(progress[2], /已生成/);
});

test("P1-6 后台任务失败时抛出包含具体失败原因的中文错误", async () => {
  await assert.rejects(
    () =>
      runAsyncDraftGeneration({
        submit: async () => ({ job_id: 91, status: "queued" }),
        getJob: async () => ({
          id: 91,
          job_id: 91,
          status: "failed",
          error_message: "草稿生成被拦截（generation-blocked）：缺少监管口径证据",
        }),
        reloadMapping: async () => {
          throw new Error("should not reload on failure");
        },
        sleep: async () => {},
      }),
    /缺少监管口径证据/
  );
  assert.match(describeDraftJobProgress({ job_id: 91, status: "cancelled" }), /已取消/);
});

test("P1-6 同步 200 响应直接透传不触发轮询", async () => {
  let polled = false;
  const result = await runAsyncDraftGeneration({
    submit: async () => ({ id: 5, mapping_status: "draft", ai_generated_content: "同步草稿" }),
    getJob: async () => {
      polled = true;
      return {};
    },
    reloadMapping: async () => ({}),
    sleep: async () => {},
  });
  assert.equal(polled, false);
  assert.equal(result.ai_generated_content, "同步草稿");
});
