export const READONLY_SCENARIO_KEYS: Set<string>;

export interface WorkspaceSaveStep {
  side: "business" | "technical";
  label: string;
  path: string;
  localFinalContent: string;
  payload: Record<string, unknown>;
}

export interface ConflictComparison {
  code: string;
  message: string;
  currentRecordVersion: string | null;
  currentDraftHash: string | null;
  serverAiDraft: string;
  serverFinalContent: string;
  serverStatus: string | null;
  serverFields: Record<string, unknown> | null;
  localSnapshot: Record<string, unknown>;
}

export interface SideConflictComparison extends ConflictComparison {
  side: "business" | "technical";
  label: string;
}

export interface JointSaveOutcomeSummary {
  allSucceeded: boolean;
  partialSuccess: boolean;
  succeeded: Array<{ side: "business" | "technical"; label: string; response: unknown }>;
  failed: Array<{ side: "business" | "technical"; label: string; error: unknown; conflict: ConflictComparison | null }>;
  conflicts: SideConflictComparison[];
}

export function diffChangedFields(
  initialForm: Record<string, unknown> | null | undefined,
  currentForm: Record<string, unknown> | null | undefined,
  options?: { excludeKeys?: Set<string> | string[] }
): { changed: Record<string, unknown>; changedKeys: string[] };

export function buildScenarioUpdatePayload(
  initialForm: Record<string, unknown> | null | undefined,
  currentForm: Record<string, unknown> | null | undefined,
  record?: { record_version?: string | null } | null,
  extra?: Record<string, unknown>
): Record<string, unknown> | null;

export function buildScenarioCreatePayload(
  currentForm: Record<string, unknown> | null | undefined,
  extra?: Record<string, unknown>
): Record<string, unknown>;

export function buildWorkspaceSavePlan(options: {
  record?: {
    business?: { id: number; final_content?: string | null; record_version?: string | null } | null;
    lineage?: { id: number; final_content?: string | null; record_version?: string | null } | null;
  } | null;
  businessFinal: string;
  technicalFinal: string;
  businessLocked: boolean;
  technicalLocked: boolean;
}): WorkspaceSaveStep[];

export function buildAdoptDraftPayload(mapping?: {
  ai_draft_hash?: string | null;
  ai_generated_content?: string | null;
  record_version?: string | null;
} | null): Promise<{ expected_draft_hash: string; expected_record_version?: string }>;

export function extractConflictComparison(
  error: unknown,
  localSnapshot?: Record<string, unknown>
): ConflictComparison | null;

export function summarizeJointSaveOutcomes(
  plan: WorkspaceSaveStep[],
  settled: PromiseSettledResult<unknown>[]
): JointSaveOutcomeSummary;
