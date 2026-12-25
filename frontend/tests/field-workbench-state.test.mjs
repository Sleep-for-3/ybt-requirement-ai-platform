import assert from "node:assert/strict";
import test from "node:test";

import {
  analyzeCandidateDiff,
  computeCalibrationStatus,
  resolveFieldEditPermission,
  resolveNextQueueFieldId,
  resolveSafeReturnHref,
  returnTargetLabel,
} from "../lib/field-workbench-state.mjs";

test("computeCalibrationStatus prioritizes confirmed, in_review, gap, then pending", () => {
  assert.equal(
    computeCalibrationStatus({
      business: { business_confirm_status: "confirmed" },
      lineage: { tech_confirm_status: "confirmed" },
    }).code,
    "confirmed"
  );
  assert.equal(
    computeCalibrationStatus({
      business: { business_confirm_status: "draft" },
      reviewPackage: { status: "in_review" },
    }).code,
    "in_review"
  );
  const gap = computeCalibrationStatus({
    business: { business_confirm_status: "draft", open_questions: "缺少脱敏规则核准记录" },
  });
  assert.equal(gap.code, "gap");
  assert.match(gap.gapReason, /缺少脱敏规则核准记录/);

  const pending = computeCalibrationStatus({
    business: { business_confirm_status: "draft", open_questions: "" },
    lineage: { tech_confirm_status: "draft", open_questions: "" },
  });
  assert.equal(pending.code, "pending");
  assert.equal(pending.gapReason, null);
});

test("resolveFieldEditPermission strictly separates business/technical roles and governance locks", () => {
  const bizAnalystOnBiz = resolveFieldEditPermission({
    side: "business",
    permissionsReady: true,
    canBusinessEdit: true,
    canTechnicalEdit: false,
    mappingStatus: "draft",
  });
  assert.equal(bizAnalystOnBiz.editable, true);

  const bizAnalystOnTech = resolveFieldEditPermission({
    side: "technical",
    permissionsReady: true,
    canBusinessEdit: true,
    canTechnicalEdit: false,
    mappingStatus: "draft",
  });
  assert.equal(bizAnalystOnTech.editable, false);
  assert.match(bizAnalystOnTech.reason, /technical\.edit/);

  const viewer = resolveFieldEditPermission({
    side: "business",
    permissionsReady: true,
    canBusinessEdit: false,
    canTechnicalEdit: false,
    mappingStatus: "draft",
  });
  assert.equal(viewer.editable, false);
  assert.match(viewer.reason, /只读/);

  const lockedInReview = resolveFieldEditPermission({
    side: "business",
    permissionsReady: true,
    canBusinessEdit: true,
    canTechnicalEdit: true,
    mappingStatus: "draft",
    reviewPackageStatus: "in_review",
  });
  assert.equal(lockedInReview.editable, false);
  assert.equal(lockedInReview.lockedByGovernance, true);

  const lockedConfirmed = resolveFieldEditPermission({
    side: "business",
    permissionsReady: true,
    canBusinessEdit: true,
    canTechnicalEdit: true,
    mappingStatus: "confirmed",
  });
  assert.equal(lockedConfirmed.editable, false);
  assert.equal(lockedConfirmed.lockedByGovernance, true);
});

test("resolveNextQueueFieldId advances deterministically, handles filter removal, pagination, and never wraps", () => {
  assert.deepEqual(
    resolveNextQueueFieldId({ orderedIds: [10, 20, 30], currentId: 10 }),
    { nextId: 20, needLoadMore: false, reachedEnd: false }
  );

  // When saving removes item 20 from filtered queue, continue to pre-save sibling 30
  assert.deepEqual(
    resolveNextQueueFieldId({ orderedIds: [10, 30], currentId: 20, preSaveOrderedIds: [10, 20, 30] }),
    { nextId: 30, needLoadMore: false, reachedEnd: false }
  );

  // At end of current page with hasMore=true -> trigger next page fetch
  assert.deepEqual(
    resolveNextQueueFieldId({ orderedIds: [10, 20], currentId: 20, hasMore: true }),
    { nextId: null, needLoadMore: true, reachedEnd: false }
  );

  // At true end -> reachedEnd=true, never silently wraps to 10
  assert.deepEqual(
    resolveNextQueueFieldId({ orderedIds: [10, 20], currentId: 20, hasMore: false }),
    { nextId: null, needLoadMore: false, reachedEnd: true }
  );
});

test("analyzeCandidateDiff detects numeric, unit, negation, and citation changes", () => {
  const diff = analyzeCandidateDiff(
    "按 100 万元以上余额填报，参考 V2.0。",
    "按 96,000,000 分填报，不得以证件号码推断类型，参考 V3.1 第 3 行 [12]。"
  );
  assert.equal(diff.identical, false);
  assert.ok(diff.numericChanges.removed.includes("100 万元"));
  assert.ok(diff.numericChanges.added.includes("96,000,000 分"));
  assert.ok(diff.negationChanges.added.includes("不得"));
  assert.ok(diff.citationChanges.added.includes("[12]"));
  assert.ok(diff.citationChanges.removed.includes("V2.0"));
});

test("resolveSafeReturnHref blocks open redirects and labels return targets cleanly", () => {
  assert.equal(resolveSafeReturnHref("/work?tab=queue&qstatus=pending"), "/work?tab=queue&qstatus=pending");
  assert.equal(resolveSafeReturnHref("/fields?projectId=17&q=CERT&page=2"), "/fields?projectId=17&q=CERT&page=2");
  assert.equal(resolveSafeReturnHref("https://evil.example/steal", "/fields"), "/fields");
  assert.equal(resolveSafeReturnHref("//evil.example/steal", "/fields"), "/fields");
  assert.equal(resolveSafeReturnHref("/admin/users", "/fields"), "/fields");
  assert.equal(returnTargetLabel("/work?status=returned"), "返回我的工作");
  assert.equal(returnTargetLabel("/fields?q=CERT"), "返回字段列表");
});
