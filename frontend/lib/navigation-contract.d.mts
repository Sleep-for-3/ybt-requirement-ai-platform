export type NavigationAudience = "technical" | "admin" | "evaluations" | "prompt_versions" | "cockpit" | "uat" | "audit";

export type NavigationAccess = {
  isAdmin: boolean;
  canEvaluate: boolean;
  canViewPromptVersions: boolean;
  canViewCockpit: boolean;
  isTechnical: boolean;
  canViewUat: boolean;
  canViewAudit: boolean;
};

export type NavigationAuth = {
  capabilities?: {
    can_view_admin?: boolean;
    can_view_prompt_versions?: boolean;
    can_view_institution_cockpit?: boolean;
  };
  effective_project_permissions?: Record<string, string[]>;
  institution_memberships?: Array<{
    institution_id?: number;
    role?: string;
    status?: string;
  }>;
};

export function navigationAccessForProject(
  auth: NavigationAuth | null | undefined,
  projectId: number | null | undefined
): NavigationAccess;

export function canViewNavigationAudience(
  audience: NavigationAudience | undefined,
  access: NavigationAccess
): boolean;

export function navigationTrailForPath(pathname: string, queryString?: string): {
  parentHref: string | null;
  parentLabel?: string;
  sectionHref: string | null;
  sectionLabel: string | null;
};

export function parentReturnHref(parentHref: string | null, queryString?: string): string | null;
export function detailHrefWithReturnTo(detailHref: string, listPath: string, listQuery?: string): string;

export function isResourcesPath(pathname: string): boolean;
export const RESOURCE_MODULES: Record<string, string>;
