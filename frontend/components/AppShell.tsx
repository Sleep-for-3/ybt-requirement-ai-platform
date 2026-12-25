"use client";

import {
  Bell,
  BookOpenCheck,
  Bot,
  BrainCircuit,
  ChartNoAxesCombined,
  ChevronDown,
  ClipboardCheck,
  FileSpreadsheet,
  FileUp,
  FolderKanban,
  GitBranch,
  History,
  Layers3,
  LayoutGrid,
  LibraryBig,
  ListChecks,
  LogOut,
  Menu,
  MessageSquareText,
  PackageCheck,
  PanelsTopLeft,
  ScrollText,
  Settings2,
  ShieldCheck,
  Workflow,
  X
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { createContext, useContext, useEffect, useRef, useState } from "react";

import { ProjectProvider, ProjectSelector, useProjectWorkspace } from "@/components/ProjectContext";
import { GlobalSearch } from "@/components/GlobalSearch";
import { ReleaseIdentityNotice } from "@/components/ReleaseIdentityNotice";
import { resetJobPollingState } from "@/hooks/useJobPolling";
import { ProjectJobsSummary, apiGet, logoutSession } from "@/lib/api";
import {
  isResourcesPath,
  canViewNavigationAudience,
  navigationAccessForProject,
  type NavigationAccess,
  type NavigationAudience
} from "@/lib/navigation-contract.mjs";
import { jobsSummaryPollInterval } from "@/lib/query-policy.mjs";

const AccessContext = createContext<NavigationAccess | null>(null);

export function useNavigationAccess() {
  return useContext(AccessContext);
}

type NavItem = {
  href: string;
  label: string;
  icon: typeof Bell;
  audience?: NavigationAudience;
  match?: string[];
};

const PRIMARY_NAV: NavItem[] = [
  { href: "/work", label: "我的工作", icon: ListChecks, match: ["/work", "/review-tasks"] },
  { href: "/fields", label: "字段校核", icon: PanelsTopLeft, match: ["/fields"] },
  { href: "/workspace", label: "需求文档", icon: FileSpreadsheet, match: ["/workspace"] },
  { href: "/deliverables", label: "交付检查", icon: ShieldCheck, match: ["/deliverables", "/deliverable-templates"] },
];

const WORKSPACE_MODULES: NavItem[] = [
  { href: "/agent", label: "智能体任务台", icon: Bot },
  { href: "/knowledge/ask", label: "监管知识问答", icon: MessageSquareText, match: ["/knowledge"] },
  { href: "/questions", label: "待确认问题", icon: ClipboardCheck },
  { href: "/lineage/nebula", label: "数据血缘", icon: GitBranch, audience: "technical", match: ["/lineage"] },
  { href: "/resources", label: "资料与数据", icon: LibraryBig },
  { href: "/resources/architecture", label: "数据架构与表归属", icon: Layers3, audience: "technical" },
  { href: "/resources/import", label: "统一批量导入", icon: FileUp, audience: "technical" },
  { href: "/projects", label: "项目管理", icon: FolderKanban },
  { href: "/semantics", label: "语义目录", icon: BookOpenCheck },
  { href: "/quality", label: "质量期望", icon: ShieldCheck },
  { href: "/uat", label: "验收管理", icon: PackageCheck, audience: "uat" },
];

const ADMIN_MODULES: NavItem[] = [
  { href: "/jobs", label: "后台任务", icon: History, audience: "technical" },
  { href: "/notifications", label: "通知中心", icon: Bell },
  { href: "/tasks", label: "安全查询", icon: Workflow, audience: "technical" },
  { href: "/evaluations", label: "生成评测", icon: ChartNoAxesCombined, audience: "evaluations" },
  { href: "/cockpit", label: "监管概览", icon: ChartNoAxesCombined, audience: "cockpit" },
  { href: "/audit", label: "操作审计", icon: ScrollText, audience: "audit" },
  { href: "/ai-control/skills", label: "智能能力配置", icon: BrainCircuit, audience: "technical" },
  { href: "/model-profiles", label: "模型配置", icon: BrainCircuit, audience: "admin" },
  { href: "/prompt-versions", label: "提示模板版本", icon: History, audience: "prompt_versions" },
  { href: "/deliverable-templates", label: "交付模板", icon: FileSpreadsheet, audience: "admin" },
  { href: "/admin", label: "系统配置", icon: Settings2, audience: "admin" },
];

function isActive(pathname: string, item: NavItem) {
  if (item.href === "/resources") return isResourcesPath(pathname) && !pathname.startsWith("/fields");
  const prefixes = item.match || [item.href];
  return prefixes.some((prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`));
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  if (pathname === "/login") return <>{children}</>;
  return <ProjectProvider><ShellContent>{children}</ShellContent></ProjectProvider>;
}

function BrandMark() {
  return (
    <Link className="flex shrink-0 items-center gap-2.5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#7ca7ff] rounded-lg" href="/workspace">
      <svg aria-hidden="true" className="h-7 w-7 shrink-0" viewBox="0 0 32 32">
        <rect fill="#2356ce" height="32" rx="8" width="32" />
        <path d="M7 7h18v4H7zM7 14h11v4H7zM7 21h7v4H7z" fill="white" />
        <path d="m18 22 3 3 6-8" fill="none" stroke="#9bf2df" strokeWidth="3" />
      </svg>
      <span className="text-[16px] font-bold tracking-wide text-ink">一表通</span>
      <span className="hidden border-l border-line pl-3 text-[13px] font-normal text-muted 2xl:inline">监管数据工作台</span>
    </Link>
  );
}

function ShellContent({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const { projectId, selectedProject } = useProjectWorkspace();
  const [user, setUser] = useState<{
    display_name?: string | null;
    username: string;
    effective_project_permissions?: Record<string, string[]>;
    institution_memberships?: Array<{ institution_id?: number; role?: string; status?: string }>;
    capabilities?: {
      can_view_admin?: boolean;
      can_view_prompt_versions?: boolean;
      can_view_institution_cockpit?: boolean;
    };
  } | null>(null);
  const [accessLoaded, setAccessLoaded] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);
  const moreRef = useRef<HTMLDivElement>(null);

  const jobsQuery = useQuery({
    queryKey: ["project-jobs-summary", projectId],
    queryFn: ({ signal }) => apiGet<ProjectJobsSummary>(`/projects/${projectId}/jobs/summary`, { signal }),
    enabled: Boolean(projectId),
    staleTime: 5_000,
    refetchInterval: (query) => jobsSummaryPollInterval(
      query.state.data as ProjectJobsSummary | undefined,
      typeof document !== "undefined" && document.hidden
    ),
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true
  });
  const runningJobs = jobsQuery.data?.active_count || 0;

  useEffect(() => {
    let cancelled = false;
    setAccessLoaded(false);
    apiGet<NonNullable<typeof user>>("/auth/me")
      .then((nextUser) => { if (!cancelled) setUser(nextUser); })
      .catch(() => { if (!cancelled) setUser(null); })
      .finally(() => { if (!cancelled) setAccessLoaded(true); });
    return () => { cancelled = true; };
  }, [projectId]);

  useEffect(() => {
    setDrawerOpen(false);
    setMoreOpen(false);
  }, [pathname]);

  useEffect(() => {
    if (!moreOpen) return;
    function onDocClick(event: MouseEvent) {
      if (moreRef.current && !moreRef.current.contains(event.target as Node)) setMoreOpen(false);
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") setMoreOpen(false);
    }
    document.addEventListener("mousedown", onDocClick);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [moreOpen]);

  const displayName = user?.display_name || user?.username || "未登录";
  const navigationAccess = navigationAccessForProject(user, projectId);
  const canSee = (item: NavItem) => canViewNavigationAudience(item.audience, navigationAccess);
  const visiblePrimary = PRIMARY_NAV.filter(canSee);
  const visibleWorkspace = WORKSPACE_MODULES.filter(canSee);
  const visibleAdmin = ADMIN_MODULES.filter(canSee);
  const secondaryActive = [...visibleWorkspace, ...visibleAdmin].some((item) => isActive(pathname, item));

  function logout() {
    resetJobPollingState();
    void logoutSession();
    router.replace("/login");
  }

  return (
    <div className="flex min-h-screen flex-col bg-mist">
      <header className="sticky top-0 z-40 h-14 shrink-0 border-b border-line bg-white">
        <div className="flex h-full items-center justify-between gap-2 px-3 lg:px-5">
          <div className="flex min-w-0 items-center gap-2 lg:gap-4">
            <button
              aria-label="打开导航"
              className="button-ghost min-h-8 w-8 px-0 lg:hidden"
              onClick={() => setDrawerOpen(true)}
              type="button"
            >
              <Menu size={18} />
            </button>
            <BrandMark />
            <nav aria-label="主导航" className="hidden h-14 min-w-0 items-center gap-0.5 lg:flex">
              {visiblePrimary.map((item) => {
                const active = isActive(pathname, item);
                const Icon = item.icon;
                return (
                  <Link
                    aria-current={active ? "page" : undefined}
                    className={`relative flex h-full shrink-0 items-center gap-1.5 whitespace-nowrap px-2.5 text-[13.5px] transition xl:px-3 xl:text-[14px] ${
                      active
                        ? "font-semibold text-brand-600 after:absolute after:bottom-0 after:left-2 after:right-2 after:h-[3px] after:rounded-t after:bg-brand-600"
                        : "font-normal text-[#495e78] hover:text-brand-600"
                    }`}
                    href={item.href}
                    key={item.href}
                  >
                    <Icon aria-hidden className="hidden xl:block" size={16} />
                    <span>{item.label}</span>
                  </Link>
                );
              })}

              {(visibleWorkspace.length > 0 || visibleAdmin.length > 0) ? (
                <div className="relative h-full shrink-0" ref={moreRef}>
                  <button
                    aria-expanded={moreOpen}
                    aria-haspopup="menu"
                    className={`relative flex h-full items-center gap-1 whitespace-nowrap px-2.5 text-[13.5px] transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#7ca7ff] xl:px-3 xl:text-[14px] ${
                      secondaryActive
                        ? "font-semibold text-brand-600 after:absolute after:bottom-0 after:left-2 after:right-2 after:h-[3px] after:rounded-t after:bg-brand-600"
                        : "font-normal text-[#495e78] hover:text-brand-600"
                    }`}
                    onClick={() => setMoreOpen((v) => !v)}
                    type="button"
                  >
                    <LayoutGrid aria-hidden size={15} />
                    <span>更多</span>
                    <ChevronDown aria-hidden className={`transition ${moreOpen ? "rotate-180" : ""}`} size={14} />
                  </button>
                  {moreOpen ? (
                    <div
                      className="absolute left-0 top-[54px] z-50 grid w-[520px] max-w-[calc(100vw-2rem)] grid-cols-2 gap-4 rounded-xl border border-line bg-white p-4 shadow-pop"
                      role="menu"
                    >
                      <div>
                        <p className="mb-2 px-2 text-[11px] font-semibold tracking-wider text-muted">业务与资产</p>
                        <div className="space-y-0.5">
                          {visibleWorkspace.map((item) => {
                            const Icon = item.icon;
                            const active = isActive(pathname, item);
                            return (
                              <Link
                                className={`flex items-center gap-2 rounded-lg px-2.5 py-2 text-[13px] transition ${
                                  active ? "bg-brand-50 font-semibold text-brand-700" : "text-ink hover:bg-mist"
                                }`}
                                href={item.href}
                                key={item.href}
                                onClick={() => setMoreOpen(false)}
                                role="menuitem"
                              >
                                <Icon aria-hidden className={active ? "text-brand-600" : "text-muted"} size={15} />
                                <span className="truncate">{item.label}</span>
                              </Link>
                            );
                          })}
                        </div>
                      </div>
                      {visibleAdmin.length > 0 ? (
                        <div className="border-l border-line pl-4">
                          <p className="mb-2 px-2 text-[11px] font-semibold tracking-wider text-muted">运维与配置</p>
                          <div className="space-y-0.5">
                            {visibleAdmin.map((item) => {
                              const Icon = item.icon;
                              const active = isActive(pathname, item);
                              return (
                                <Link
                                  className={`flex items-center gap-2 rounded-lg px-2.5 py-2 text-[13px] transition ${
                                    active ? "bg-brand-50 font-semibold text-brand-700" : "text-ink hover:bg-mist"
                                  }`}
                                  href={item.href}
                                  key={item.href}
                                  onClick={() => setMoreOpen(false)}
                                  role="menuitem"
                                >
                                  <Icon aria-hidden className={active ? "text-brand-600" : "text-muted"} size={15} />
                                  <span className="truncate">{item.label}</span>
                                  {item.href === "/jobs" && runningJobs > 0 ? (
                                    <span className="ml-auto rounded-full bg-amber-300 px-1.5 text-[10px] font-bold text-amber-950">
                                      {runningJobs > 99 ? "99+" : runningJobs}
                                    </span>
                                  ) : null}
                                </Link>
                              );
                            })}
                          </div>
                        </div>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              ) : null}
            </nav>
          </div>

          <div className="flex min-w-0 items-center gap-2">
            <div className="hidden sm:block" title={selectedProject?.bank_name ? `${selectedProject.bank_name} · ${selectedProject.name}` : undefined}>
              <ProjectSelector className="h-8 w-36 py-1 text-xs md:w-44 xl:w-52" />
            </div>
            <GlobalSearch projectId={projectId} />
            <Link
              aria-label={runningJobs ? `${runningJobs} 个后台任务运行中` : "后台任务正常"}
              className="hidden h-8 items-center gap-1.5 rounded-full border border-line bg-mist px-2.5 text-xs font-medium text-muted transition hover:border-[#b3c7ec] hover:bg-brand-50 hover:text-brand-700 xl:inline-flex"
              href="/jobs"
              title={runningJobs ? `${runningJobs} 个后台任务运行中` : "后台任务正常"}
            >
              <span className={`h-2 w-2 rounded-full ${runningJobs ? "bg-amber-500" : "bg-emerald-500"}`} />
              <span className="hidden 2xl:inline">{runningJobs ? `${runningJobs} 个任务` : "任务正常"}</span>
              {runningJobs > 0 ? <span className="tabular-nums 2xl:hidden">{runningJobs}</span> : null}
            </Link>
            <ReleaseIdentityNotice />
            <div className="flex items-center gap-1.5 border-l border-line pl-2">
              <span
                className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-[#e3eafc] text-xs font-semibold text-[#2d509d]"
                title={displayName}
              >
                {displayName.slice(0, 1)}
              </span>
              <span className="hidden max-w-24 truncate text-xs font-medium text-ink xl:block">{displayName}</span>
              {user ? (
                <button
                  aria-label="退出登录"
                  className="button-ghost min-h-8 w-8 px-0"
                  onClick={logout}
                  title="退出登录"
                  type="button"
                >
                  <LogOut size={15} />
                </button>
              ) : null}
            </div>
          </div>
        </div>
      </header>

      {drawerOpen ? (
        <div aria-modal="true" className="fixed inset-0 z-50 lg:hidden" role="dialog" aria-label="系统导航">
          <div aria-hidden className="absolute inset-0 bg-slate-950/45 backdrop-blur-[1px]" onClick={() => setDrawerOpen(false)} />
          <aside className="absolute inset-y-0 left-0 flex w-72 max-w-[85vw] flex-col bg-white shadow-pop">
            <div className="flex h-14 items-center justify-between border-b border-line px-4">
              <BrandMark />
              <button aria-label="关闭导航" className="button-ghost min-h-8 w-8 px-0" onClick={() => setDrawerOpen(false)} type="button">
                <X size={18} />
              </button>
            </div>
            <div className="border-b border-line p-3 sm:hidden">
              <label className="mb-1 block text-[11px] font-medium text-muted">当前项目</label>
              <ProjectSelector className="w-full" />
            </div>
            <nav className="flex-1 space-y-4 overflow-y-auto p-3">
              <div>
                <p className="mb-1 px-2 text-[11px] font-semibold text-muted">常用工作</p>
                <div className="space-y-0.5">
                  {visiblePrimary.map((item) => {
                    const Icon = item.icon;
                    const active = isActive(pathname, item);
                    return (
                      <Link
                        className={`flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm ${
                          active ? "bg-brand-50 font-semibold text-brand-700" : "text-ink hover:bg-mist"
                        }`}
                        href={item.href}
                        key={item.href}
                        onClick={() => setDrawerOpen(false)}
                      >
                        <Icon aria-hidden size={16} />
                        {item.label}
                      </Link>
                    );
                  })}
                </div>
              </div>
              {visibleWorkspace.length > 0 ? (
                <div>
                  <p className="mb-1 px-2 text-[11px] font-semibold text-muted">业务与资产</p>
                  <div className="space-y-0.5">
                    {visibleWorkspace.map((item) => {
                      const Icon = item.icon;
                      const active = isActive(pathname, item);
                      return (
                        <Link
                          className={`flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm ${
                            active ? "bg-brand-50 font-semibold text-brand-700" : "text-ink hover:bg-mist"
                          }`}
                          href={item.href}
                          key={item.href}
                          onClick={() => setDrawerOpen(false)}
                        >
                          <Icon aria-hidden size={16} />
                          {item.label}
                        </Link>
                      );
                    })}
                  </div>
                </div>
              ) : null}
              {visibleAdmin.length > 0 ? (
                <div>
                  <p className="mb-1 px-2 text-[11px] font-semibold text-muted">运维与配置</p>
                  <div className="space-y-0.5">
                    {visibleAdmin.map((item) => {
                      const Icon = item.icon;
                      const active = isActive(pathname, item);
                      return (
                        <Link
                          className={`flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm ${
                            active ? "bg-brand-50 font-semibold text-brand-700" : "text-ink hover:bg-mist"
                          }`}
                          href={item.href}
                          key={item.href}
                          onClick={() => setDrawerOpen(false)}
                        >
                          <Icon aria-hidden size={16} />
                          {item.label}
                        </Link>
                      );
                    })}
                  </div>
                </div>
              ) : null}
            </nav>
            <div className="border-t border-line px-4 py-2.5 text-[11px] text-muted">
              银行内网业务系统 · 人工确认优先
            </div>
          </aside>
        </div>
      ) : null}

      <AccessContext.Provider value={accessLoaded ? navigationAccess : null}>
        <ProjectContentBoundary>{children}</ProjectContentBoundary>
      </AccessContext.Provider>
    </div>
  );
}

function ProjectContentBoundary({ children }: { children: React.ReactNode }) {
  const { projectId } = useProjectWorkspace();
  // A project switch must never leave the previous project's page state mounted
  // while the next project starts loading. The keyed boundary immediately drops
  // rendered sensitive state; page fetches then begin from their empty state.
  return <div className="flex min-h-0 flex-1 flex-col" key={`project-scope-${projectId ?? "none"}`}>{children}</div>;
}
