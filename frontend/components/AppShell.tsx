"use client";

import {
  Bell, BookOpenCheck, BrainCircuit, ChartNoAxesCombined, ClipboardCheck, FileOutput,
  FileSpreadsheet, FolderKanban, GitBranch, History, Landmark, LayoutGrid, LibraryBig,
  LogOut, Menu, MessageSquareText, ScrollText, Settings2, ShieldCheck, Workflow, X
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { ProjectProvider, ProjectSelector, useProjectWorkspace } from "@/components/ProjectContext";
import { GlobalSearch } from "@/components/GlobalSearch";
import { NavigationContext } from "@/components/NavigationAccess";
import { ProjectJobsSummary, apiGet, clearSession } from "@/lib/api";
import {
  isResourcesPath,
  canViewNavigationAudience,
  navigationAccessForProject,
  type NavigationAccess,
  type NavigationAudience
} from "@/lib/navigation-contract.mjs";
import { jobsSummaryPollInterval } from "@/lib/query-policy.mjs";

type NavItem = {
  href: string;
  label: string;
  icon: typeof Bell;
  audience?: NavigationAudience;
  match?: string;
};

type NavGroup = { label: string; items: NavItem[] };

const NAV_GROUPS: NavGroup[] = [
  { label: "项目协作", items: [
    { href: "/overview", label: "项目首页", icon: LayoutGrid },
    { href: "/workspace", label: "需求工作台", icon: FileSpreadsheet },
    { href: "/work", label: "我的审核", icon: ClipboardCheck },
    { href: "/questions", label: "待确认问题", icon: MessageSquareText },
    { href: "/deliverables", label: "交付成果", icon: FileOutput }
  ] },
  { label: "数据治理", items: [
    { href: "/resources", label: "资料与数据", icon: LibraryBig },
    { href: "/lineage/nebula", match: "/lineage", label: "数据血缘", icon: GitBranch, audience: "technical" },
    { href: "/semantics", label: "语义目录", icon: BookOpenCheck },
    { href: "/quality", label: "质量期望", icon: ShieldCheck },
    { href: "/tasks", label: "安全查询", icon: Workflow, audience: "technical" }
  ] },
  { label: "管理与运行", items: [
    { href: "/projects", label: "项目管理", icon: FolderKanban },
    { href: "/jobs", label: "后台任务", icon: History, audience: "technical" },
    { href: "/ai", label: "AI 能力中心", icon: BrainCircuit, audience: "admin" },
    { href: "/cockpit", label: "监管概览", icon: ChartNoAxesCombined, audience: "cockpit" },
    { href: "/uat", label: "验收管理", icon: ShieldCheck, audience: "admin" },
    { href: "/audit", label: "操作审计", icon: ScrollText, audience: "admin" },
    { href: "/admin", label: "系统管理", icon: Settings2, audience: "admin" }
  ] }
];

function isActive(pathname: string, item: NavItem) {
  if (item.href === "/resources") return isResourcesPath(pathname);
  if (item.href === "/ai" && /^\/(model-profiles|prompt-versions|evaluations)(\/|$)/.test(pathname)) return true;
  if (item.href === "/deliverables" && /^\/(export|deliverable-templates)(\/|$)/.test(pathname)) return true;
  const prefix = item.match || item.href;
  return pathname === prefix || pathname.startsWith(`${prefix}/`);
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  if (pathname === "/login") return <>{children}</>;
  return <ProjectProvider><ShellContent>{children}</ShellContent></ProjectProvider>;
}

function SidebarNav({ access, pathname, runningJobs = 0 }: { access: NavigationAccess; pathname: string; runningJobs?: number }) {
  const canSee = (item: NavItem) => canViewNavigationAudience(item.audience, access);
  const primaryGroups = NAV_GROUPS.map((group) => ({ ...group, items: group.items.filter(canSee) })).filter((group) => group.items.length);
  return (
    <nav aria-label="主导航" className="flex-1 space-y-5 overflow-y-auto px-3 py-5">
      {primaryGroups.map(group => (
        <section key={group.label}>
          <h2 className="mb-2 px-3 text-xs font-medium tracking-widest text-slate-400">{group.label}</h2>
          <div className="space-y-1">
            {group.items.map(item => {
              const active = isActive(pathname, item);
              const Icon = item.icon;
              return <Link aria-current={active ? "page" : undefined} key={item.href} href={item.href}
                className={`flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm transition-colors ${active
                  ? "bg-[#185353] font-semibold text-white ring-1 ring-inset ring-teal-200/10"
                  : "text-slate-300 hover:bg-white/10 hover:text-white"}`}>
                <Icon size={17} className={active ? "text-teal-200" : "text-slate-400"} />
                {item.label}
                {item.href === "/jobs" && runningJobs > 0 ? <span className="ml-auto rounded bg-amber-200 px-1.5 text-xs text-amber-950">{runningJobs}</span> : null}
              </Link>;
            })}
          </div>
        </section>
      ))}
    </nav>
  );
}

function SidebarBrand() {
  return (
    <Link className="flex h-16 items-center gap-3 border-b border-white/[0.06] px-5" href="/overview">
      <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-pine-500 text-white shadow-md shadow-pine-950/40">
        <Landmark size={18} />
      </span>
      <span className="min-w-0">
        <span className="block truncate text-sm font-semibold text-white">一表通</span>
        <span className="block text-[11px] text-emerald-100/50">监管数据智能治理平台</span>
      </span>
    </Link>
  );
}

function SidebarFooter() {
  return (
    <div className="border-t border-white/5 px-5 py-3 text-[11px] leading-relaxed text-slate-400">
      银行内网业务系统 · 人工确认优先
    </div>
  );
}

function ShellContent({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const { projectId, selectedProject, loadError, refreshProjects } = useProjectWorkspace();
  const [user, setUser] = useState<{
    display_name?: string | null;
    username: string;
    effective_project_permissions?: Record<string, string[]>;
    institution_memberships?: Array<{ institution_id?: number; role?: string; status?: string }>;
    capabilities?: {
      can_view_admin?: boolean;
      can_view_institution_cockpit?: boolean;
    };
  } | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const drawer = useRef<HTMLDialogElement>(null);
  const jobsQuery = useQuery({
    queryKey:["project-jobs-summary",projectId],
    queryFn:({signal})=>apiGet<ProjectJobsSummary>(`/projects/${projectId}/jobs/summary`,{signal}),
    enabled:Boolean(projectId),
    staleTime:5_000,
    refetchInterval:(query)=>jobsSummaryPollInterval(
      query.state.data as ProjectJobsSummary | undefined,
      typeof document !== "undefined" && document.hidden
    ),
    refetchIntervalInBackground:false,
    refetchOnWindowFocus:true
  });
  const runningJobs = jobsQuery.data?.active_count || 0;

  useEffect(() => {
    let cancelled = false;
    // Project permissions are scoped by project. Refresh them whenever the
    // selected project changes so a newly-created project cannot inherit the
    // previous project's stale navigation permissions.
    apiGet<NonNullable<typeof user>>("/auth/me")
      .then((nextUser) => { if (!cancelled) setUser(nextUser); })
      .catch(() => { if (!cancelled) setUser(null); });
    return () => { cancelled = true; };
  }, [projectId]);

  useEffect(() => {
    drawer.current?.close();
  }, [pathname]);
  const displayName = user?.display_name || user?.username || "未登录";
  const navigationAccess = navigationAccessForProject(user, projectId);

  function logout() {
    clearSession();
    router.replace("/login");
  }

  return (
    <div className="flex min-h-screen bg-mist">
      <aside className="sticky top-0 hidden h-screen w-[218px] shrink-0 flex-col bg-[#112432] lg:flex">
        <SidebarBrand />
        <SidebarNav access={navigationAccess} pathname={pathname} runningJobs={runningJobs} />
        <SidebarFooter />
      </aside>

      <dialog ref={drawer} aria-label="移动导航" className="fixed inset-y-0 left-0 m-0 h-dvh max-h-none w-64 bg-[#112432] backdrop:bg-slate-950/50"
        onClose={() => setDrawerOpen(false)} onClick={event => {
          if (event.target === drawer.current || (event.target as Element).closest("a")) drawer.current?.close();
        }}>
        {drawerOpen && <div className="flex h-full flex-col">
          <div className="flex items-center justify-between pr-3">
            <SidebarBrand />
            <button aria-label="关闭导航" className="p-2 text-white" onClick={() => drawer.current?.close()} type="button"><X size={18} /></button>
          </div>
          <SidebarNav access={navigationAccess} pathname={pathname} runningJobs={runningJobs} />
          <SidebarFooter />
        </div>}
      </dialog>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-40 border-b border-line bg-white/95 backdrop-blur">
          <div className="flex h-16 items-center gap-1 px-2 sm:gap-3 sm:px-4 lg:px-6">
            <button aria-label="打开导航" className="button-ghost h-9 w-9 px-0 lg:hidden" onClick={() => { setDrawerOpen(true); drawer.current?.showModal(); }} type="button">
              <Menu size={18} />
            </button>
            <div className="hidden min-w-0 items-baseline gap-2 xl:flex">
              <span className="truncate text-sm font-medium text-ink">{selectedProject?.bank_name || "未选择机构"}</span>
              {selectedProject ? <span className="truncate text-xs text-slate-400">{selectedProject.name}</span> : null}
            </div>
            <div className="flex-1" />
            <GlobalSearch projectId={projectId} />
            <Link href="/notifications" aria-label="通知" className="button-ghost w-9 px-0"><Bell size={17}/></Link>
            <ProjectSelector className="min-w-0 max-w-[35vw] sm:w-52" />
            <div className="flex items-center gap-1 sm:gap-2 sm:border-l sm:border-line sm:pl-3">
              <span className="hidden h-8 w-8 shrink-0 items-center justify-center rounded-full bg-pine-100 text-sm font-semibold text-pine-700 sm:flex">
                {displayName.slice(0, 1)}
              </span>
              <span className="hidden max-w-32 truncate text-sm font-medium text-ink sm:block">{displayName}</span>
              {user ? (
                <button aria-label="退出登录" className="button-ghost h-9 w-9 px-0" onClick={logout} title="退出登录" type="button">
                  <LogOut size={16} />
                </button>
              ) : null}
            </div>
          </div>
        </header>
        {loadError && pathname !== "/overview" && <div role="alert" className="flex items-center justify-between bg-coral-50 px-4 py-2 text-sm text-coral-700">
          {loadError}<button className="underline" onClick={() => void refreshProjects()}>重新加载</button>
        </div>}
        <NavigationContext.Provider value={navigationAccess}><ProjectContentBoundary>{children}</ProjectContentBoundary></NavigationContext.Provider>
      </div>
    </div>
  );
}

function ProjectContentBoundary({ children }: { children: React.ReactNode }) {
  const { projectId } = useProjectWorkspace();
  const pathname = usePathname();
  const pathId = Number(pathname.match(/^\/projects\/(\d+)\//)?.[1]);
  // A project switch must never leave the previous project's page state mounted
  // while the next project starts loading. The keyed boundary immediately drops
  // rendered sensitive state; page fetches then begin from their empty state.
  if (pathId && pathId !== projectId) return <p role="status" className="p-6">请选择有权访问的项目。</p>;
  return <div className="flex-1" key={`project-scope-${projectId ?? "none"}`}>{children}</div>;
}
