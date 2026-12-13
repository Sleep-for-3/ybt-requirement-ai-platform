"use client";

import { useQuery } from "@tanstack/react-query";
import { Activity, ArrowUpRight, BrainCircuit, FlaskConical, History } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { WorkspaceHeader } from "@/components/WorkspaceHeader";
import { useNavigationAccess } from "@/components/NavigationAccess";
import { apiGet } from "@/lib/api";

type Version = { id: number; prompt_key: string; enabled: boolean; version_no: number; change_note?: string };
type Runtime = {
  llm: { provider: string; model?: string; is_mock: boolean };
  embedding: { provider: string; model?: string };
  vector_store: { provider: string };
  issues: Array<{ component: string; message: string }>;
};

const labels: Record<string, string> = {
  requirement_field_candidate: "需求字段候选",
  scenario_business_mapping: "场景业务口径",
  scenario_technical_lineage: "场景技术溯源",
  source_to_mart_mapping: "业务系统到监管集市",
  mart_to_ybt_mapping: "监管集市到一表通",
  source_recommendation_explanation: "来源字段推荐",
  regulatory_field_explanation: "监管字段解释",
  lineage_edge_explanation: "血缘关系业务解释",
};

const tools = [
  { name: "模型配置", href: "/model-profiles", icon: BrainCircuit, hint: "连接测试、供应商与模型策略" },
  { name: "提示词版本", href: "/prompt-versions", icon: History, hint: "核对系统提示词和变更记录" },
  { name: "生成与检索评测", href: "/evaluations", icon: FlaskConical, hint: "将反馈转为用例，查看历史结果" },
];

export default function AiCenter() {
  const { isAdmin } = useNavigationAccess();
  const [filter, setFilter] = useState("");
  const runtime = useQuery({
    queryKey: ["ai-center-runtime"],
    enabled: isAdmin,
    gcTime: 0,
    queryFn: ({ signal }) => apiGet<Runtime>("/ai-runtime/status", { signal }),
  });
  const versions = useQuery({
    queryKey: ["ai-center-versions"],
    enabled: isAdmin,
    gcTime: 0,
    queryFn: ({ signal }) => apiGet<Version[]>("/prompt-versions", { signal }),
  });
  const groups = new Map<string, Version[]>();
  for (const row of versions.data || []) {
    const key = row.prompt_key;
    if ((key + " " + (labels[key] || "")).toLowerCase().includes(filter.trim().toLowerCase())) {
      const rows = groups.get(key) || [];
      rows.push(row);
      groups.set(key, rows);
    }
  }
  const data = runtime.data;
  return (
    <main>
      <WorkspaceHeader title="AI 能力中心" meta="模型运行配置、业务提示词与质量评测" />
      {!isAdmin ? (
        <p className="m-6 panel p-5">此页面需要管理权限。</p>
      ) : (
        <div className="mx-auto max-w-6xl space-y-5 p-4 lg:p-6">
          <div className="grid gap-4 md:grid-cols-3">
            {tools.map(({ name, href, icon: Icon, hint }) => (
              <Link key={href} className="panel group p-5 hover:border-pine-300" href={href}>
                <div className="flex items-center gap-3">
                  <Icon className="text-pine" size={19} />
                  <h2 className="font-semibold">{name}</h2>
                  <ArrowUpRight className="ml-auto text-slate-400 group-hover:text-pine" size={17} />
                </div>
                <p className="mt-3 text-sm text-slate-500">{hint}</p>
              </Link>
            ))}
          </div>
          <section className="panel">
            <h2 className="panel-header flex items-center gap-2 font-semibold">
              <Activity size={17} className="text-pine" />
              运行配置
            </h2>
            {runtime.isError ? (
              <p role="alert" className="p-4 text-sm">
                无法读取运行配置，请检查平台权限。
                <button onClick={() => void runtime.refetch()} className="underline">
                  重试
                </button>
              </p>
            ) : !data ? (
              <p role="status" className="p-4">
                正在读取…
              </p>
            ) : (
              <div className="panel-body">
                <dl className="grid gap-4 text-sm sm:grid-cols-3">
                  {[
                    ["生成模型", data.llm.model || data.llm.provider],
                    ["向量模型", data.embedding.model || data.embedding.provider],
                    ["向量库", data.vector_store.provider],
                  ].map(([name, value]) => (
                    <div key={name}>
                      <dt className="mb-1 text-xs text-slate-500">{name}</dt>
                      <dd className="break-words font-medium">{value || "未配置"}</dd>
                    </div>
                  ))}
                </dl>
                {data.llm.is_mock && <p className="mt-3 text-sm text-gold-700">当前使用模拟生成模型。</p>}
                {data.issues?.map((issue, i) => (
                  <p key={i} className="mt-2 text-xs text-gold-700">
                    {issue.component} · {issue.message}
                  </p>
                ))}
              </div>
            )}
          </section>
          <section className="panel">
            <div className="panel-header flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="font-semibold">业务能力与提示词</h2>
                <p className="mt-1 text-xs text-slate-500">按业务类型显示最新启用版本，未启用时使用内置默认值。</p>
              </div>
              <input
                type="search"
                className="control max-w-xs"
                aria-label="搜索能力"
                placeholder="按名称或标识搜索"
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
              />
            </div>
            {versions.isError ? (
              <p role="alert" className="p-5 text-sm">
                提示词版本需要平台管理员权限。
                <button className="underline" onClick={() => void versions.refetch()}>
                  重试
                </button>
              </p>
            ) : versions.isLoading ? (
              <p className="p-5" role="status">
                正在加载版本…
              </p>
            ) : groups.size ? (
              Array.from(groups, ([key, rows]) => {
                const active = rows.filter((row) => row.enabled).sort((a, b) => b.version_no - a.version_no)[0];
                return (
                  <Link
                    key={key}
                    className="grid-row flex flex-wrap items-center gap-3"
                    href={`/prompt-versions?skill=${encodeURIComponent(key)}`}
                  >
                    <div className="min-w-0 flex-1">
                      <h3 className="font-medium">{labels[key] || key}</h3>
                      <p className="mt-1 truncate font-mono text-xs text-slate-500">{key}</p>
                    </div>
                    <span className={active ? "badge-success" : "badge-neutral"}>
                      {active ? "v" + active.version_no : "内置默认"}
                    </span>
                    <span className="text-xs text-slate-500">{rows.length} 个版本</span>
                    <ArrowUpRight size={16} />
                  </Link>
                );
              })
            ) : (
              <p className="p-5 text-sm text-slate-500">{filter ? "没有匹配的业务能力" : "暂无版本记录"}</p>
            )}
          </section>
        </div>
      )}
    </main>
  );
}
