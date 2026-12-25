/**
 * D01: Scenario mapping edit & candidate adoption concurrency guards.
 *
 * Shared pure logic used by both RequirementWorkspace / SelectedFieldEditor and
 * fields/[fieldId]/scenarios/page.tsx so that:
 *   1. Only changed fields are submitted (never overwriting concurrent edits on untouched columns/fields).
 *   2. Read-only `ai_generated_content` is never sent during ordinary save.
 *   3. `expected_record_version` and `expected_draft_hash` are attached to save/adopt requests.
 *   4. Joint edits report per-side outcomes explicitly instead of masking partial failures.
 *   5. 409 conflicts surface structured local-vs-server comparisons while keeping unsaved local input.
 */

export const READONLY_SCENARIO_KEYS = new Set(["ai_generated_content"]);

/**
 * Return only fields whose values changed relative to `initialForm`, excluding read-only keys.
 */
export function diffChangedFields(initialForm, currentForm, { excludeKeys = READONLY_SCENARIO_KEYS } = {}) {
  const excluded = excludeKeys instanceof Set ? excludeKeys : new Set(excludeKeys || []);
  const changed = {};
  const changedKeys = [];
  for (const [key, value] of Object.entries(currentForm || {})) {
    if (excluded.has(key)) continue;
    const before = initialForm ? initialForm[key] : undefined;
    if (before !== value) {
      changed[key] = value;
      changedKeys.push(key);
    }
  }
  return { changed, changedKeys };
}

/**
 * Build an update payload for an existing scenario mapping/lineage.
 * Returns null if no editable field changed.
 */
export function buildScenarioUpdatePayload(initialForm, currentForm, record, extra = {}) {
  const { changed, changedKeys } = diffChangedFields(initialForm, currentForm);
  if (changedKeys.length === 0) return null;
  const payload = { ...changed, ...extra };
  if (record?.record_version) {
    payload.expected_record_version = record.record_version;
  }
  return payload;
}

/**
 * Build a create payload (excluding read-only ai_generated_content when empty/unchanged).
 */
export function buildScenarioCreatePayload(currentForm, extra = {}) {
  const payload = { ...extra };
  for (const [key, value] of Object.entries(currentForm || {})) {
    if (READONLY_SCENARIO_KEYS.has(key)) continue;
    payload[key] = value;
  }
  return payload;
}

/**
 * Build the minimal list of save requests for SelectedFieldEditor.
 * Only sides whose `final_content` actually changed and are unlocked are included.
 */
export function buildWorkspaceSavePlan({
  record,
  businessFinal,
  technicalFinal,
  businessLocked,
  technicalLocked,
}) {
  const plan = [];
  const initialBusiness = record?.business?.final_content || "";
  const initialTechnical = record?.lineage?.final_content || "";

  if (record?.business && !businessLocked && businessFinal !== initialBusiness) {
    plan.push({
      side: "business",
      label: "业务口径",
      path: `/scenario-business-mappings/${record.business.id}`,
      localFinalContent: businessFinal,
      payload: {
        final_content: businessFinal,
        ...(record.business.record_version ? { expected_record_version: record.business.record_version } : {}),
      },
    });
  }

  if (record?.lineage && !technicalLocked && technicalFinal !== initialTechnical) {
    plan.push({
      side: "technical",
      label: "技术溯源",
      path: `/scenario-technical-lineages/${record.lineage.id}`,
      localFinalContent: technicalFinal,
      payload: {
        final_content: technicalFinal,
        ...(record.lineage.record_version ? { expected_record_version: record.lineage.record_version } : {}),
      },
    });
  }

  return plan;
}

/**
 * Build the candidate adoption payload binding both the candidate digest and record version
 * the user actually saw on screen.
 */
export async function buildAdoptDraftPayload(mapping) {
  let expectedDraftHash = mapping?.ai_draft_hash || null;
  if (!expectedDraftHash) {
    const text = mapping?.ai_generated_content || "";
    if (!text.trim()) {
      throw new Error("系统候选内容为空，无法采用。");
    }
    if (!globalThis.crypto?.subtle) {
      throw new Error("当前连接无法核验候选摘要，请刷新页面后重试。");
    }
    const digest = await globalThis.crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
    expectedDraftHash = Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
  }
  const payload = { expected_draft_hash: expectedDraftHash };
  if (mapping?.record_version) {
    payload.expected_record_version = mapping.record_version;
  }
  return payload;
}

/**
 * Extract structured conflict comparison details from a 409 ApiError (or similar error object).
 * Returns null if the error is not a version/draft conflict.
 */
export function extractConflictComparison(error, localSnapshot = {}) {
  const detail = error?.detail;
  const code = detail?.error_code || error?.errorCode || null;
  if (
    error?.status !== 409 ||
    !["mapping_version_conflict", "mapping_draft_changed", "mapping_version_required", "ai_draft_readonly"].includes(code)
  ) {
    return null;
  }
  return {
    code,
    message: detail?.message || detail?.msg || error?.message || "服务端记录已更新，请核对差异后再操作。",
    currentRecordVersion: detail?.current_record_version || detail?.current?.record_version || null,
    currentDraftHash: detail?.current_draft_hash || detail?.current?.ai_draft_hash || null,
    serverAiDraft: detail?.current_ai_generated_content ?? detail?.current?.ai_generated_content ?? "",
    serverFinalContent: detail?.current_final_content ?? detail?.current?.final_content ?? "",
    serverStatus: detail?.current_confirm_status || null,
    serverFields: detail?.current || null,
    localSnapshot,
  };
}

/**
 * Summarize `Promise.allSettled` results for joint business + technical workspace saves.
 */
export function summarizeJointSaveOutcomes(plan, settled) {
  const succeeded = [];
  const failed = [];
  const conflicts = [];

  plan.forEach((step, index) => {
    const outcome = settled[index];
    if (outcome?.status === "fulfilled") {
      succeeded.push({ side: step.side, label: step.label, response: outcome.value });
    } else {
      const reason = outcome?.reason;
      const conflict = extractConflictComparison(reason, {
        final_content: step.localFinalContent,
      });
      if (conflict) {
        conflicts.push({ side: step.side, label: step.label, ...conflict });
      }
      failed.push({ side: step.side, label: step.label, error: reason, conflict });
    }
  });

  return {
    allSucceeded: failed.length === 0 && succeeded.length > 0,
    partialSuccess: succeeded.length > 0 && failed.length > 0,
    succeeded,
    failed,
    conflicts,
  };
}
