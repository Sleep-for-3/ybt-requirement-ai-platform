"use client";

import { FileCode2, GitBranch, TriangleAlert, Unlink } from "lucide-react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";

import { useProjectWorkspace } from "@/components/ProjectContext";
import { WorkspaceHeader } from "@/components/WorkspaceHeader";
import { apiGet, ImpactAnalysis, LineageGraph, ScriptFile } from "@/lib/api";
import { describeTraversal } from "@/lib/lineage-graph.mjs";

export default function Page() {
  const { projectId } = useProjectWorkspace();
  const summary = useQuery({
    queryKey: ["lineage-overview", projectId],
    enabled: Boolean(projectId),
    queryFn: ({signal}) => Promise.all([
      apiGet<ScriptFile[]>(`/projects/${projectId}/scripts`, {signal}),
      apiGet<ImpactAnalysis[]>(`/projects/${projectId}/lineage/impacts?limit=10`, {signal}),
      apiGet<LineageGraph>(`/projects/${projectId}/lineage/graph?limit=200`, {signal})
    ])
  });
  const [scripts, impacts, graph] = summary.data || [[], [], null];
  const traversalInfo = describeTraversal(graph);

  return (
    <main>
      <WorkspaceHeader title="脚本血缘与变更影响" meta="SQL / Shell 版本、字段血缘、差异与人工复核" actions={<>
        <Link className="button-secondary" href="/lineage/changes">版本变化</Link>
        <Link className="button-secondary" href="/lineage/unresolved">解析绑定</Link>
        <Link className="button-secondary" href="/lineage/scripts">脚本仓库</Link>
        <Link className="button-primary" href="/lineage/nebula">血缘图谱</Link>
      </>} />
      <div className="mx-auto max-w-7xl space-y-5 p-4 lg:p-6">
        {!projectId ? <p className="empty-state">请先选择项目</p> : summary.isError ?
          <p role="alert" className="panel p-4">血缘概况读取失败，请确认项目权限。<button className="button-secondary" onClick={() => void summary.refetch()}>重试</button></p> :
          summary.isLoading ? <p role="status">正在汇总脚本和血缘…</p> :
          <div className="grid grid-cols-2 gap-4 xl:grid-cols-4">
          <Card icon={FileCode2} label="脚本" value={scripts.length} href="/lineage/scripts" />
          <Card icon={GitBranch} label="图中节点" value={graph?.nodes.length || 0} href="/lineage/nebula" />
          <Card
            icon={TriangleAlert}
            label="最近 10 条中未复核"
            value={impacts.filter((i) => !["reviewed","approved","closed"].includes(i.status)).length}
            href="/lineage/changes"
          />
          <Card
            icon={Unlink}
            label="图中未解析节点"
            value={graph?.nodes.filter((i) => i.unresolved_flag).length || 0}
            href="/lineage/unresolved"
          />
        </div>}

        <section className="panel">
          <div className="panel-header">
            <h2 className="text-[15px] font-semibold text-ink">安全边界</h2>
          </div>
          <div className="panel-body space-y-3">
            <p className="text-sm leading-relaxed text-slate-600">
              平台只读取和静态解析脚本，不执行 SQL、Shell、Git hooks 或仓库程序。高风险变化必须通过 影响分析、技术审核及最终审核，才能重新标记为已核验。
            </p>
            {graph ? (
              <div className="flex flex-wrap items-center gap-2 text-xs" data-testid="lineage-traversal">
                <span className={traversalInfo.tone === "warning" ? "badge-warning" : "badge-neutral"}>
                  {traversalInfo.label}
                </span>
                <span className="text-slate-500">{traversalInfo.detail}</span>
                {traversalInfo.truncationReason ? (
                  <span className="badge-warning">{traversalInfo.truncationReason}</span>
                ) : null}
              </div>
            ) : null}
          </div>
        </section>

      </div>
    </main>
  );
}

function Card({ icon: Icon, label, value, href }: { icon: typeof GitBranch; label: string; value: number; href: string }) {
  return (
    <Link className="stat-card block transition hover:shadow-pop" href={href}>
      <span className="flex h-9 w-9 items-center justify-center rounded-lg bg-pine-50 text-pine-600">
        <Icon size={18} />
      </span>
      <div className="stat-label mt-3">{label}</div>
      <div className="stat-value">{value}</div>
    </Link>
  );
}
