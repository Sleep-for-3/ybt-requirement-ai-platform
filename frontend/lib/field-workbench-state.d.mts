export type CalibrationStatusCode = "pending" | "gap" | "in_review" | "confirmed";
export type CalibrationStatusTone = "warning" | "danger" | "info" | "success";

export interface CalibrationStatusResult {
  code: CalibrationStatusCode;
  label: string;
  tone: CalibrationStatusTone;
  gapReason: string | null;
}

export interface EditPermissionResult {
  editable: boolean;
  lockedByGovernance: boolean;
  reason: string | null;
}

export interface NextQueueResolution {
  nextId: number | null;
  needLoadMore: boolean;
  reachedEnd: boolean;
}

export interface CandidateDiffSummary {
  identical: boolean;
  numericChanges: { added: string[]; removed: string[] };
  negationChanges: { added: string[]; removed: string[] };
  citationChanges: { added: string[]; removed: string[] };
  removedClauses: string[];
  addedClauses: string[];
}

export interface ListReturnContext {
  scrollY: number;
  highlightId: number | string | null;
  projectId: number | null;
}

export const PROCESSING_LOGIC_TYPE_OPTIONS: Array<{ value: string; label: string }>;
export const CALIBRATION_STATUS_META: Record<
  CalibrationStatusCode,
  { code: CalibrationStatusCode; label: string; tone: CalibrationStatusTone }
>;

export function computeCalibrationStatus(input?: {
  business?: { business_confirm_status?: string | null; open_questions?: string | null } | null;
  lineage?: { tech_confirm_status?: string | null; open_questions?: string | null } | null;
  reviewPackage?: { status?: string | null } | null;
}): CalibrationStatusResult;

export function resolveFieldEditPermission(input: {
  side: "business" | "technical";
  permissionsReady?: boolean;
  canBusinessEdit?: boolean;
  canTechnicalEdit?: boolean;
  mappingStatus?: string | null;
  reviewPackageStatus?: string | null;
}): EditPermissionResult;

export function resolveNextQueueFieldId(input: {
  orderedIds?: number[];
  currentId: number;
  preSaveOrderedIds?: number[];
  hasMore?: boolean;
}): NextQueueResolution;

export function analyzeCandidateDiff(currentText: string, candidateText: string): CandidateDiffSummary;

export function resolveSafeReturnHref(returnTo?: string | null, fallbackHref?: string): string;
export function returnTargetLabel(returnHref?: string | null): string;

export function saveListReturnContext(listKey: string, state: ListReturnContext): void;
export function readListReturnContext(listKey: string, expectedProjectId?: number | null): ListReturnContext | null;
export function clearListReturnContext(listKey: string): void;
