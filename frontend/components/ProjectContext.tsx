"use client";

import { Suspense, createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";

import { Project, apiGet } from "@/lib/api";

type ProjectContextValue = {
  projects: Project[];
  loading: boolean;
  loadError: string;
  projectId: number | null;
  selectedProject: Project | null;
  selectProject: (projectId: number | null) => void;
  refreshProjects: () => Promise<void>;
};

const ProjectContext = createContext<ProjectContextValue | null>(null);
const STORAGE_KEY = "ybt:selected-project-id";

export function ProjectProvider({ children }: { children: React.ReactNode }) {
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const pending = useRef<AbortController | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectId, setProjectId] = useState<number | null>(null);

  const selectProject = useCallback((nextProjectId: number | null) => {
    setProjectId(nextProjectId);
    if (nextProjectId) localStorage.setItem(STORAGE_KEY, String(nextProjectId));
    else localStorage.removeItem(STORAGE_KEY);
  }, []);

  const refreshProjects = useCallback(async () => {
    pending.current?.abort();
    const request = new AbortController();
    pending.current = request;
    setLoading(true);
    setLoadError("");
    let items: Project[];
    try {
      items = await apiGet<Project[]>("/projects", { signal: request.signal });
    } catch {
      if (!request.signal.aborted) setLoadError("项目列表加载失败，请重试");
      return;
    } finally {
      if (!request.signal.aborted) setLoading(false);
    }
    if (request.signal.aborted) return;
    const activeProjects = items.filter((item) => (item.project_status || "active") === "active");
    setProjects(items);
    setProjectId((current) => {
      const pathProject = window.location.pathname.match(/^\/projects\/(\d+)\//)?.[1];
      const requested = Number(pathProject || new URLSearchParams(window.location.search).get("projectId")) || null;
      const stored = Number(localStorage.getItem(STORAGE_KEY)) || null;
      const candidate = requested || current || stored;
      const next = candidate && activeProjects.some((item) => item.id === candidate)
        ? candidate
        : activeProjects[0]?.id || null;
      if (next) localStorage.setItem(STORAGE_KEY, String(next));
      else localStorage.removeItem(STORAGE_KEY);
      return next;
    });
  }, []);

  useEffect(() => { void refreshProjects(); return () => pending.current?.abort(); }, [refreshProjects]);

  const value = useMemo<ProjectContextValue>(() => ({
    projects, loading, loadError,
    projectId,
    selectedProject: projects.find((item) => item.id === projectId) || null,
    selectProject,
    refreshProjects,
  }), [projectId, projects, loading, loadError, refreshProjects, selectProject]);

  return <ProjectContext.Provider value={value}>
    <Suspense fallback={null}><ProjectRouteSync /></Suspense>
    {children}
  </ProjectContext.Provider>;
}

// The provider lives across Next navigations, including deep links and browser history.
function ProjectRouteSync() {
  const pathname = usePathname();
  const query = useSearchParams();
  const { projects, selectProject } = useProjectWorkspace();
  const requested = Number(pathname.match(/^\/projects\/(\d+)\//)?.[1] || query.get("projectId"));
  useEffect(() => {
    if (requested && projects.some(item => item.id === requested && (item.project_status || "active") === "active")) {
      selectProject(requested);
    }
  }, [requested, projects, selectProject]);
  return null;
}

export function useProjectWorkspace() {
  const context = useContext(ProjectContext);
  if (!context) throw new Error("useProjectWorkspace must be used inside ProjectProvider");
  return context;
}

export function ProjectSelector({ className = "w-56" }: { className?: string }) {
  const { projects, projectId, selectProject } = useProjectWorkspace();
  const activeProjects = projects.filter((project) => (project.project_status || "active") === "active");
  const pathname = usePathname();
  const router = useRouter();

  function changeProject(nextProjectId: number | null) {
    // Make the project identity durable in a deep link without discarding
    // page-owned filters, pagination or tab state already held in the URL.
    const next = new URLSearchParams(window.location.search);
    if (nextProjectId) next.set("projectId", String(nextProjectId));
    else next.delete("projectId");
    selectProject(nextProjectId);
    // A detail ID belongs to the old project. Never reload it under a new selector.
    const projectPage = pathname.match(/^\/projects\/\d+\/(dashboard|readiness|members|onboarding|questions)$/);
    if (projectPage) {
      router.replace(nextProjectId ? `/projects/${nextProjectId}/${projectPage[1]}` : "/projects");
      return;
    }
    const list = pathname.match(/^(.+?)\/\d+(?:\/.*)?$/)?.[1];
    if (list) {
      const parents: Record<string,string> = {
        "/uat/findings": "/uat", "/uat/runs": "/uat", "/uat/suites": "/uat",
        "/lineage/impacts": "/lineage/changes", "/lineage/fields": "/lineage", "/target-fields": "/questions"
      };
      router.replace((parents[list] || list) + (nextProjectId ? `?projectId=${nextProjectId}` : ""));
      return;
    }
    next.delete("project_id");
    for (const key of ["tableId", "fieldId", "scenarioId", "requirementId", "returnTo"]) next.delete(key);
    const query = next.toString();
    router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false });
  }

  return (
    <select
      aria-label="当前项目"
      className={`control ${className}`}
      onChange={(event) => changeProject(Number(event.target.value) || null)}
      value={projectId || ""}
    >
      <option value="">选择项目</option>
      {activeProjects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}
    </select>
  );
}
