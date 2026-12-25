/**
 * UI-1 Field Calibration Workbench pure state, queue ordering, diff highlight,
 * permission gating, and list-return context restoration contracts.
 */

export const PROCESSING_LOGIC_TYPE_OPTIONS = [
  { value: "direct", label: "直接取值 (direct)" },
  { value: "code_mapping", label: "码值映射 (code_mapping)" },
  { value: "default_value", label: "固定默认值 (default_value)" },
  { value: "concatenate", label: "字段拼接 (concatenate)" },
  { value: "calculate", label: "公式计算 (calculate)" },
  { value: "conditional", label: "条件加工 (conditional)" },
  { value: "manual_supplement", label: "手工补录 (manual_supplement)" },
  { value: "external_data", label: "外部数据引入 (external_data)" },
  { value: "pending_confirmation", label: "待确认 (pending_confirmation)" },
];

export const CALIBRATION_STATUS_META = {
  pending: { code: "pending", label: "待校核", tone: "warning" },
  gap: { code: "gap", label: "待补件", tone: "danger" },
  in_review: { code: "in_review", label: "审核中", tone: "info" },
  confirmed: { code: "confirmed", label: "已确认", tone: "success" },
};

const LOCKED_MAPPING_STATUSES = new Set(["confirmed", "approved", "in_review", "under_review", "submitted", "pending_review"]);
const LOCKED_PACKAGE_STATUSES = new Set(["in_review", "submitted", "under_review", "approved"]);

export function computeCalibrationStatus({ business, lineage, reviewPackage } = {}) {
  const pkgStatus = String(reviewPackage?.status || "").toLowerCase();
  const bizStatus = String(business?.business_confirm_status || "").toLowerCase();
  const techStatus = String(lineage?.tech_confirm_status || "").toLowerCase();

  if (pkgStatus === "approved" || ((bizStatus === "confirmed" || bizStatus === "approved") && (techStatus === "confirmed" || techStatus === "approved"))) {
    return { ...CALIBRATION_STATUS_META.confirmed, gapReason: null };
  }
  if (pkgStatus === "in_review" || pkgStatus === "submitted" || pkgStatus === "under_review") {
    return { ...CALIBRATION_STATUS_META.in_review, gapReason: null };
  }

  const gapReasons = [];
  const bizGap = String(business?.open_questions || "").trim();
  const techGap = String(lineage?.open_questions || "").trim();
  if (bizGap) gapReasons.push(bizGap);
  if (techGap && techGap !== bizGap) gapReasons.push(techGap);
  if (pkgStatus === "returned" || pkgStatus === "rejected") {
    gapReasons.push("审核已退回或驳回，需修订后重新提交");
  }
  if (bizStatus === "rejected" || techStatus === "rejected") {
    gapReasons.push("存在已驳回口径，需核对后修订");
  }
  if (gapReasons.length > 0) {
    return { ...CALIBRATION_STATUS_META.gap, gapReason: gapReasons.join("；") };
  }
  return { ...CALIBRATION_STATUS_META.pending, gapReason: null };
}

/**
 * Determine editability and clear human-readable read-only reason for a task side.
 * Never grants write permission when RBAC denies it or when governance state locks it.
 */
export function resolveFieldEditPermission({
  side,
  permissionsReady = true,
  canBusinessEdit = false,
  canTechnicalEdit = false,
  mappingStatus = "",
  reviewPackageStatus = "",
}) {
  const sideLabel = side === "business" ? "业务口径" : "技术溯源";
  const pkgStatus = String(reviewPackageStatus || "").toLowerCase();
  const mStatus = String(mappingStatus || "").toLowerCase();

  if (LOCKED_PACKAGE_STATUSES.has(pkgStatus)) {
    return {
      editable: false,
      lockedByGovernance: true,
      reason: pkgStatus === "approved"
        ? "当前字段场景已审核通过，内容已锁定只读。"
        : "当前字段场景正在审核流程中，暂不可直接修改；如需调整请先撤回申请或由复核人退回。",
    };
  }

  if (LOCKED_MAPPING_STATUSES.has(mStatus)) {
    return {
      editable: false,
      lockedByGovernance: true,
      reason: `${sideLabel}当前处于已确认/锁定状态，不能直接覆盖编辑。`,
    };
  }

  if (!permissionsReady) {
    return {
      editable: false,
      lockedByGovernance: false,
      reason: "正在校验当前项目编辑权限…",
    };
  }

  const allowed = side === "business" ? canBusinessEdit : canTechnicalEdit;
  if (!allowed) {
    return {
      editable: false,
      lockedByGovernance: false,
      reason: side === "business"
        ? "当前账号在所选项目缺少业务口径编辑权限（business.edit），仅可只读查看。"
        : "当前账号在所选项目缺少技术溯源编辑权限（technical.edit），仅可只读查看。",
    };
  }

  return { editable: true, lockedByGovernance: false, reason: null };
}

/**
 * Resolve the next field ID after saving, strictly obeying UI-1 Section 2.1:
 * 1. Follow current filtered list order when currentId is still present.
 * 2. If status change removed currentId from filtered list, advance to the first
 *    remaining item that appeared after currentId in `preSaveOrderedIds`.
 * 3. When at the end of loaded items and `hasMore` is true, signal `needLoadMore: true`.
 * 4. When truly at the end, return `reachedEnd: true` (never silently wrap around).
 */
export function resolveNextQueueFieldId({
  orderedIds = [],
  currentId,
  preSaveOrderedIds = [],
  hasMore = false,
}) {
  const idx = orderedIds.indexOf(currentId);
  if (idx >= 0) {
    if (idx + 1 < orderedIds.length) {
      return { nextId: orderedIds[idx + 1], needLoadMore: false, reachedEnd: false };
    }
    if (hasMore) {
      return { nextId: null, needLoadMore: true, reachedEnd: false };
    }
    return { nextId: null, needLoadMore: false, reachedEnd: true };
  }

  // Current item was removed by filter after status update; find the nearest following sibling from pre-save order.
  const preIdx = preSaveOrderedIds.indexOf(currentId);
  if (preIdx >= 0) {
    const remainingSet = new Set(orderedIds);
    for (let i = preIdx + 1; i < preSaveOrderedIds.length; i += 1) {
      if (remainingSet.has(preSaveOrderedIds[i])) {
        return { nextId: preSaveOrderedIds[i], needLoadMore: false, reachedEnd: false };
      }
    }
  }

  if (hasMore) {
    return { nextId: null, needLoadMore: true, reachedEnd: false };
  }
  return { nextId: null, needLoadMore: false, reachedEnd: true };
}

const NUMBER_UNIT_RE = /(?:\d[\d,]*(?:\.\d+)?(?:\s*(?:分|元|万元|亿元|%|bp|BP|个百分点|天|日|月|年))?)/g;
const NEGATION_RE = /(?:不得|禁止|严禁|不能|不可|不以|不应|非|无|不含|剔除|除外|免于)/g;
const CITATION_RE = /\[\d+\]|第\s*\d+(?:\.\d+)*\s*(?:条|款|节|行|页)|V\d+(?:\.\d+)*/gi;

function extractMatches(text, regex) {
  const matches = String(text || "").match(regex) || [];
  return Array.from(new Set(matches.map((m) => m.trim()).filter(Boolean)));
}

/**
 * Analyze key financial/regulatory differences between current human text and AI candidate text:
 * - Numeric/unit changes
 * - Negation/prohibition wording changes
 * - Citation/version reference changes
 * - Line/clause additions & removals
 */
export function analyzeCandidateDiff(currentText, candidateText) {
  const before = String(currentText || "").trim();
  const after = String(candidateText || "").trim();

  const beforeNums = extractMatches(before, NUMBER_UNIT_RE);
  const afterNums = extractMatches(after, NUMBER_UNIT_RE);
  const numAdded = afterNums.filter((v) => !beforeNums.includes(v));
  const numRemoved = beforeNums.filter((v) => !afterNums.includes(v));

  const beforeNegs = extractMatches(before, NEGATION_RE);
  const afterNegs = extractMatches(after, NEGATION_RE);
  const negAdded = afterNegs.filter((v) => !beforeNegs.includes(v));
  const negRemoved = beforeNegs.filter((v) => !afterNegs.includes(v));

  const beforeCites = extractMatches(before, CITATION_RE);
  const afterCites = extractMatches(after, CITATION_RE);
  const citeAdded = afterCites.filter((v) => !beforeCites.includes(v));
  const citeRemoved = beforeCites.filter((v) => !afterCites.includes(v));

  const splitClauses = (s) =>
    s
      .split(/[\n。；;]+/)
      .map((part) => part.trim())
      .filter(Boolean);
  const beforeClauses = splitClauses(before);
  const afterClauses = splitClauses(after);
  const beforeSet = new Set(beforeClauses);
  const afterSet = new Set(afterClauses);

  return {
    identical: before === after,
    numericChanges: { added: numAdded, removed: numRemoved },
    negationChanges: { added: negAdded, removed: negRemoved },
    citationChanges: { added: citeAdded, removed: citeRemoved },
    removedClauses: beforeClauses.filter((c) => !afterSet.has(c)),
    addedClauses: afterClauses.filter((c) => !beforeSet.has(c)),
  };
}

/**
 * Sanitize and validate a `returnTo` path for safe same-origin list return.
 * Only permits `/work`, `/review-tasks`, `/fields`, `/workspace`, `/deliverables`, `/projects/...`.
 */
const SAFE_RETURN_PREFIXES = ["/work", "/review-tasks", "/fields", "/workspace", "/deliverables", "/projects"];

export function resolveSafeReturnHref(returnTo, fallbackHref = "/fields") {
  if (!returnTo || typeof returnTo !== "string") return fallbackHref;
  const trimmed = returnTo.trim();
  if (!trimmed.startsWith("/") || trimmed.startsWith("//") || trimmed.includes("://")) {
    return fallbackHref;
  }
  const pathOnly = trimmed.split("?")[0].split("#")[0];
  const allowed = SAFE_RETURN_PREFIXES.some((prefix) => pathOnly === prefix || pathOnly.startsWith(`${prefix}/`));
  return allowed ? trimmed : fallbackHref;
}

export function returnTargetLabel(returnHref) {
  const pathOnly = String(returnHref || "").split("?")[0];
  if (pathOnly === "/work" || pathOnly === "/review-tasks") return "返回我的工作";
  if (pathOnly === "/workspace") return "返回需求文档";
  if (pathOnly.startsWith("/deliverables")) return "返回交付检查";
  if (pathOnly.startsWith("/projects")) return "返回项目页";
  return "返回字段列表";
}

const LIST_CONTEXT_STORAGE_PREFIX = "ybt:list-return-context:";

export function saveListReturnContext(listKey, state) {
  if (typeof window === "undefined") return;
  try {
    window.sessionStorage.setItem(
      `${LIST_CONTEXT_STORAGE_PREFIX}${listKey}`,
      JSON.stringify({
        scrollY: Number(state?.scrollY || 0),
        highlightId: state?.highlightId ?? null,
        projectId: state?.projectId ?? null,
        savedAt: Date.now(),
      })
    );
  } catch {
    // sessionStorage unavailable
  }
}

export function readListReturnContext(listKey, expectedProjectId = null) {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.sessionStorage.getItem(`${LIST_CONTEXT_STORAGE_PREFIX}${listKey}`);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") return null;
    if (expectedProjectId != null && parsed.projectId != null && Number(parsed.projectId) !== Number(expectedProjectId)) {
      return null;
    }
    return {
      scrollY: Number(parsed.scrollY || 0),
      highlightId: parsed.highlightId ?? null,
      projectId: parsed.projectId ?? null,
    };
  } catch {
    return null;
  }
}

export function clearListReturnContext(listKey) {
  if (typeof window === "undefined") return;
  try {
    window.sessionStorage.removeItem(`${LIST_CONTEXT_STORAGE_PREFIX}${listKey}`);
  } catch {
    // ignore
  }
}
