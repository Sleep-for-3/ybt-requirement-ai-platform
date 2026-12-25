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

test("Q02 第 239 次和第 240 次返回完成时均只刷新一次且不误报超时", async () => {
  for (const targetPoll of [239, 240]) {
    let polls = 0;
    let reloads = 0;
    const result = await runAsyncDraftGeneration({
      submit: async () => ({ job_id: 200 + targetPoll, status: "queued" }),
      getJob: async () => {
        polls += 1;
        return { id: 200 + targetPoll, status: polls >= targetPoll ? "completed" : "running" };
      },
      reloadMapping: async () => {
        reloads += 1;
        return { reloadedAt: polls };
      },
      sleep: async () => {},
    });
    assert.equal(polls, targetPoll);
    assert.equal(reloads, 1);
    assert.deepEqual(result, { reloadedAt: targetPoll });
  }
});

test("Q02 第 240 次仍运行、失败、取消、拦截时返回独立文案且不刷新映射", async () => {
  const cases = [
    {
      name: "still_running",
      finalJob: { id: 301, status: "running" },
      pattern: /任务 #301.*任务中心.*\/jobs\/301/,
    },
    {
      name: "failed",
      finalJob: { id: 302, status: "failed", error_message: "模型网关返回 503" },
      pattern: /模型网关返回 503/,
    },
    {
      name: "cancelled",
      finalJob: { id: 303, status: "cancelled" },
      pattern: /任务 #303 已取消/,
    },
    {
      name: "blocked",
      finalJob: {
        id: 304,
        status: "completed",
        result_summary: { total_count: 1, success_count: 0, blocked_count: 1, blocked_reason: "上下文超过 30 条上限" },
      },
      pattern: /上下文超过 30 条上限/,
    },
  ];

  for (const item of cases) {
    let polls = 0;
    let reloads = 0;
    await assert.rejects(
      () =>
        runAsyncDraftGeneration({
          submit: async () => ({ job_id: item.finalJob.id, status: "queued" }),
          getJob: async () => {
            polls += 1;
            return polls === 240 ? item.finalJob : { id: item.finalJob.id, status: "running" };
          },
          reloadMapping: async () => {
            reloads += 1;
            return {};
          },
          sleep: async () => {},
        }),
      item.pattern,
      item.name
    );
    assert.equal(polls, 240);
    assert.equal(reloads, 0);
  }
});

test("Q02 离开页面或换号时立即中止等待与在途轮询，不触发刷新", async () => {
  let sessionListener = null;
  let unsubscribed = false;
  let reloads = 0;
  const progress = [];
  let releaseGetJob;
  const getJobStarted = new Promise((resolve) => {
    releaseGetJob = resolve;
  });
  let finishGetJob;
  const getJobResponse = new Promise((resolve) => {
    finishGetJob = resolve;
  });

  const runPromise = runAsyncDraftGeneration({
    submit: async () => ({ job_id: 401, status: "queued" }),
    getJob: async () => {
      releaseGetJob();
      return getJobResponse;
    },
    reloadMapping: async () => {
      reloads += 1;
      return { ok: true };
    },
    onProgress: (msg) => progress.push(msg),
    subscribeSessionChange: (fn) => {
      sessionListener = fn;
      return () => {
        unsubscribed = true;
      };
    },
    sleep: async () => {},
  });

  await getJobStarted;
  sessionListener();
  finishGetJob({ id: 401, status: "completed" });

  await assert.rejects(() => runPromise, (err) => err?.name === "AbortError");
  assert.equal(reloads, 0);
  assert.equal(progress.length, 1);
  assert.equal(unsubscribed, true);
});
