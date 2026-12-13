"use client";

import { useQuery } from "@tanstack/react-query";
import {
  ArrowRight,
  BookOpenText,
  ChevronRight,
  ClipboardCheck,
  FileSpreadsheet,
  GitBranch,
  Layers3,
  ListChecks,
  MessagesSquare,
  RefreshCw,
  Table2,
} from "lucide-react";
import Link from "next/link";

import { useNavigationAccess } from "@/components/NavigationAccess";
import { useProjectWorkspace } from "@/components/ProjectContext";
import { apiGet } from "@/lib/api";

type Metric = { numerator: number; denominator: number; value: number | null };
type Dashboard = {
  field_count: number;
  target_table_count: number;
  scenario_count: number;
  knowledge_document_count: number;
  pending_business_review_count: number;
  pending_technical_review_count: number;
  pending_final_review_count: number;
  unreviewed_impact_count: number;
  readiness: { critical_blocker_count: number };
  metric_definitions: Record<string, Metric>;
  as_of: string;
};

const coverage = [
  ["regulatory_coverage", "业务口径确认", "bg-pine"],
  ["technical_lineage_coverage", "技术溯源确认", "bg-sky-600"],
  ["evidence_coverage", "证据覆盖", "bg-indigo-500"],
];

export default function Overview() {
  const { projectId, selectedProject, loading, loadError, refreshProjects } = useProjectWorkspace();
  const { isTechnical } = useNavigationAccess();
  const dashboard = useQuery({
    queryKey: ["overview", projectId],
    enabled: Boolean(projectId),
    queryFn: ({ signal }) => apiGet<Dashboard>(`/projects/${projectId}/dashboard`, { signal }),
    staleTime: 30000,
  });
  const data = dashboard.data;
  const stats = [
    { label: "监管目标表", value: data?.target_table_count, icon: Table2, href: "/templates" },
    { label: "目标字段", value: data?.field_count, icon: FileSpreadsheet, href: "/fields" },
    { label: "业务场景", value: data?.scenario_count, icon: Layers3, href: "/workspace" },
    { label: "知识文档", value: data?.knowledge_document_count, icon: BookOpenText, href: "/knowledge/documents" },
  ];
  const actions = [
    {
      title: "知识问答",
      description: "查阅监管依据和原文",
      icon: MessagesSquare,
      href: "/knowledge/ask?mode=regulatory",
    },
    ...(isTechnical
      ? [
          { title: "脚本与血缘", description: "查看来源和变更影响", icon: GitBranch, href: "/lineage" },
          {
            title: "批量生成需求",
            description: "从跑批脚本提取字段",
            icon: Layers3,
            href: "/resources/reverse-requirements",
          },
        ]
      : [{ title: "历史口径", description: "查看历史映射和定义", icon: Layers3, href: "/historical-calibers" }]),
    { title: "交付成果", description: "校验并查看正式版本", icon: ClipboardCheck, href: "/deliverables" },
  ];
  const tasks = [
    {
      label: "项目阻断项",
      count: data?.readiness?.critical_blocker_count,
      href: `/projects/${projectId}/readiness`,
    },
    {
      label: "业务待审",
      count: data?.pending_business_review_count,
      href: `/work?projectId=${projectId}&q=business_review`,
    },
    {
      label: "技术待审",
      count: data?.pending_technical_review_count,
      href: `/work?projectId=${projectId}&q=technical_review`,
    },
    {
      label: "最终待审",
      count: data?.pending_final_review_count,
      href: `/work?projectId=${projectId}&q=final_review`,
    },
    ...(isTechnical
      ? [{ label: "待复核影响", count: data?.unreviewed_impact_count, href: "/lineage/changes" }]
      : []),
  ];
  if (!projectId)
    return (
      <main className="m-6">
        <section className="panel flex min-h-80 flex-col items-center justify-center gap-4 p-6 text-center">
          <Layers3 className="text-pine" size={32} />
          <h1 className="text-xl font-semibold">{loading ? "正在读取项目…" : loadError || "请选择一个项目"}</h1>
          {loadError && (
            <button className="button-secondary" onClick={() => void refreshProjects()}>
              重试
            </button>
          )}
          {!loading && (
            <Link className="button-primary" href="/projects">
              项目管理 <ArrowRight size={16} />
            </Link>
          )}
        </section>
      </main>
    );

  return (
    <main className="mx-auto max-w-[1500px] space-y-5 p-4 sm:p-6 xl:p-8">
      <header className="relative isolate overflow-hidden rounded-2xl bg-[#103b43] p-6 text-white sm:px-8 sm:py-7">
        <svg
          aria-hidden
          viewBox="0 0 500 220"
          className="pointer-events-none absolute inset-y-0 right-0 -z-10 h-full opacity-30 sm:opacity-80"
        >
          <defs>
            <linearGradient id="thread">
              <stop stopColor="#50ddca" stopOpacity="0" />
              <stop offset="1" stopColor="#6de6d2" />
            </linearGradient>
          </defs>
          {Array.from({ length: 24 }, (_, i) => (
            <path
              key={i}
              fill="none"
              stroke="url(#thread)"
              d={`M0 ${170 + i * 4} C180 ${150 - i * 9} 260 ${280 + i * 2} 530 ${i * 7 - 50}`}
            />
          ))}
        </svg>
        <p className="mb-2 text-xs font-medium tracking-widest text-teal-200">项目首页</p>
        <h1 className="break-words text-2xl font-semibold sm:text-3xl">{selectedProject?.name}</h1>
        <div className="mt-6 flex flex-wrap gap-3">
          <Link href="/workspace" className="button bg-white text-pine-800 hover:bg-teal-50">
            进入需求工作台 <ArrowRight size={16} />
          </Link>
          <Link
            href={`/projects/${projectId}/dashboard`}
            className="button border-white/25 bg-[#103b43] hover:bg-white/10"
          >
            详细看板
          </Link>
        </div>
      </header>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-semibold">项目概况</h2>
        <button
          className="button-ghost h-8 px-1 text-xs"
          onClick={() => void dashboard.refetch()}
          disabled={dashboard.isFetching}
        >
          {data?.as_of && `更新于 ${new Date(data.as_of).toLocaleTimeString("zh-CN")}`}
          <RefreshCw size={14} className={dashboard.isFetching ? "animate-spin" : ""} />
          刷新
        </button>
      </div>
      {dashboard.isError && (
        <p role="alert" className="rounded-lg bg-coral-50 p-3 text-sm text-coral-700">
          项目概况读取失败。{data && "下方为上次读取结果。"}请刷新重试。
        </p>
      )}
      {dashboard.isLoading && (
        <p role="status" className="text-sm text-slate-500">
          正在汇总项目数据…
        </p>
      )}
      <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
        {stats.map(({ label, value, icon: Icon, href }) => (
          <Link
            key={label}
            href={href}
            className="panel flex items-center justify-between gap-1 p-4 hover:border-pine-300 sm:px-5"
          >
            <div>
              <p className="text-sm text-slate-600">{label}</p>
              <p className="mt-1 text-2xl font-semibold tabular-nums">{value?.toLocaleString() ?? "—"}</p>
            </div>
            <Icon size={36} className="hidden rounded-xl bg-pine-50 p-2 text-pine sm:block" />
          </Link>
        ))}
      </div>
      <div className="grid gap-5 xl:grid-cols-[1.35fr_1fr]">
        <section className="panel">
          <div className="panel-header flex items-center justify-between">
            <h2 className="font-semibold">口径与证据覆盖</h2>
            <Link className="text-xs text-pine" href={`/projects/${projectId}/dashboard`}>
              指标定义
            </Link>
          </div>
          <div className="space-y-6 p-5">
            {coverage.map(([key, label, color]) => {
              const metric = data?.metric_definitions?.[key];
              const pct = metric?.value == null ? null : Math.round(metric.value * 1000) / 10;
              return (
                <div key={key}>
                  <div className="mb-2 flex items-baseline gap-2 text-sm">
                    <span>{label}</span>
                    {metric && (
                      <span className="text-xs tabular-nums text-slate-500">
                        {metric.numerator} / {metric.denominator}
                      </span>
                    )}
                    <strong className="ml-auto tabular-nums">{pct == null ? "—" : pct + "%"}</strong>
                  </div>
                  <div className="h-2 overflow-hidden rounded-full bg-slate-100">
                    <div className={`h-full rounded-full ${color}`} style={{ width: (pct ?? 0) + "%" }} />
                  </div>
                </div>
              );
            })}
          </div>
        </section>
        <section className="panel">
          <h2 className="panel-header flex items-center gap-2 font-semibold">
            <ListChecks size={17} className="text-pine" />
            项目待办<span className="ml-auto text-xs font-normal text-slate-500">审核项进入我的队列</span>
          </h2>
          <div className="divide-y divide-slate-100 px-5">
            {tasks.map(({ label, count, href }) => (
              <Link className="flex items-center gap-3 py-3 text-sm hover:text-pine" href={href} key={label}>
                {label}
                <span
                  className={`ml-auto tabular-nums ${count ? "font-semibold text-gold-700" : "text-slate-500"}`}
                >
                  {count ?? "—"}
                </span>
                <ChevronRight size={14} className="text-slate-400" />
              </Link>
            ))}
          </div>
        </section>
      </div>
      <section>
        <h2 className="mb-3 font-semibold">常用操作</h2>
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {actions.map(({ title, description, icon: Icon, href }) => (
            <Link key={href} className="panel group p-4 hover:border-pine-300" href={href}>
              <div className="mb-3 flex items-center justify-between text-pine">
                <Icon size={20} />
                <ArrowRight size={16} className="text-slate-400 group-hover:text-pine" />
              </div>
              <h3 className="text-sm font-semibold">{title}</h3>
              <p className="mt-1 text-xs text-slate-500">{description}</p>
            </Link>
          ))}
        </div>
      </section>
    </main>
  );
}
