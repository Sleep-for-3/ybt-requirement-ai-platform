import assert from "node:assert/strict";
import test from "node:test";

import {
  buildAdoptDraftPayload,
  buildScenarioUpdatePayload,
  buildWorkspaceSavePlan,
  diffChangedFields,
  extractConflictComparison,
  summarizeJointSaveOutcomes,
} from "../lib/scenario-edit-guard.mjs";

test("D01 字段场景页仅提交改动字段，且绝不提交只读 ai_generated_content", () => {
  const initial = {
    business_definition: "初始业务定义",
    final_content: "人工初稿",
    remarks: "待确认",
    ai_generated_content: "候选 A",
  };
  const current = {
    ...initial,
    remarks: "窗口 A 仅改备注",
    ai_generated_content: "被误改的候选",
  };
  const { changed, changedKeys } = diffChangedFields(initial, current);
  assert.deepEqual(changedKeys, ["remarks"]);
  assert.deepEqual(changed, { remarks: "窗口 A 仅改备注" });
  assert.equal("ai_generated_content" in changed, false);
  assert.equal("final_content" in changed, false);

  const payload = buildScenarioUpdatePayload(initial, current, { record_version: "a".repeat(64) });
  assert.deepEqual(payload, {
    remarks: "窗口 A 仅改备注",
    expected_record_version: "a".repeat(64),
  });

  // No editable field changed -> null (no redundant PUT).
  assert.equal(buildScenarioUpdatePayload(initial, { ...initial }, { record_version: "a".repeat(64) }), null);
});

test("D01 工作台联合编辑器仅提交改动分栏并携带各自版本", () => {
  const record = {
    business: { id: 10, final_content: "业务初稿", record_version: "b".repeat(64) },
    lineage: { id: 20, final_content: "技术初稿", record_version: "c".repeat(64) },
  };
  // Only technical edited -> only technical PUT is planned, business untouched!
  const techOnly = buildWorkspaceSavePlan({
    record,
    businessFinal: "业务初稿",
    technicalFinal: "技术新稿",
    businessLocked: false,
    technicalLocked: false,
  });
  assert.equal(techOnly.length, 1);
  assert.equal(techOnly[0].side, "technical");
  assert.deepEqual(techOnly[0].payload, {
    final_content: "技术新稿",
    expected_record_version: "c".repeat(64),
  });

  // Both edited -> joint plan with independent versions.
  const both = buildWorkspaceSavePlan({
    record,
    businessFinal: "业务新稿",
    technicalFinal: "技术新稿",
    businessLocked: false,
    technicalLocked: false,
  });
  assert.equal(both.length, 2);
  assert.deepEqual(both.map((item) => item.side), ["business", "technical"]);
});

test("D01 联合编辑一栏成功一栏冲突时逐项明示结果并保留冲突差异", () => {
  const plan = [
    { side: "business", label: "业务口径", path: "/scenario-business-mappings/10", localFinalContent: "本地业务稿" },
    { side: "technical", label: "技术溯源", path: "/scenario-technical-lineages/20", localFinalContent: "本地技术稿" },
  ];
  const conflictError = {
    status: 409,
    errorCode: null,
    message: "记录冲突",
    detail: {
      error_code: "mapping_version_conflict",
      message: "技术溯源已被其他窗口更新",
      current_record_version: "d".repeat(64),
      current_final_content: "另一窗口的技术新稿",
      current_ai_generated_content: "候选 B",
    },
  };
  const summary = summarizeJointSaveOutcomes(plan, [
    { status: "fulfilled", value: { id: 10 } },
    { status: "rejected", reason: conflictError },
  ]);
  assert.equal(summary.allSucceeded, false);
  assert.equal(summary.partialSuccess, true);
  assert.equal(summary.succeeded.length, 1);
  assert.equal(summary.succeeded[0].side, "business");
  assert.equal(summary.failed.length, 1);
  assert.equal(summary.conflicts.length, 1);
  assert.equal(summary.conflicts[0].serverFinalContent, "另一窗口的技术新稿");
  assert.equal(summary.conflicts[0].localSnapshot.final_content, "本地技术稿");
});

test("D01 采用候选绑定候选摘要和记录版本，409 冲突提取最新候选与人工稿对比", async () => {
  const payload = await buildAdoptDraftPayload({
    ai_generated_content: "候选 A",
    ai_draft_hash: "e".repeat(64),
    record_version: "f".repeat(64),
  });
  assert.deepEqual(payload, {
    expected_draft_hash: "e".repeat(64),
    expected_record_version: "f".repeat(64),
  });

  const conflict = extractConflictComparison(
    {
      status: 409,
      detail: {
        error_code: "mapping_draft_changed",
        message: "系统候选草稿已变化",
        current_draft_hash: "1".repeat(64),
        current_record_version: "2".repeat(64),
        current_ai_generated_content: "候选 B",
        current_final_content: "人工新稿",
      },
    },
    { ai_generated_content: "候选 A" }
  );
  assert.ok(conflict);
  assert.equal(conflict.code, "mapping_draft_changed");
  assert.equal(conflict.serverAiDraft, "候选 B");
  assert.equal(conflict.serverFinalContent, "人工新稿");
  assert.equal(conflict.localSnapshot.ai_generated_content, "候选 A");
});
