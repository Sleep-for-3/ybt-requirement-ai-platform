"use client";

import { useRef, useEffect, useState } from "react";
import { Package, PackagePlus, RefreshCw } from "lucide-react";

import { useProjectWorkspace } from "@/components/ProjectContext";
import { StatefulLink } from "@/components/StatefulLink";
import { WorkspaceHeader } from "@/components/WorkspaceHeader";
import { DeliverablePackage, DeliverableTemplate, TargetTable, apiGet, apiPost } from "@/lib/api";
import { useUnsavedChanges } from "@/hooks/useUnsavedChanges";
import { useProjectPermissions } from "@/lib/project-permissions";
import { describeError } from "@/lib/user-message.mjs";
import { roleLabel } from "@/lib/product-language";

export default function Page() {
  const { projectId } = useProjectWorkspace();
  const permissions = useProjectPermissions(projectId);
  const [items, setItems] = useState<DeliverablePackage[]>([]);
  const [tables, setTables] = useState<TargetTable[]>([]);
  const [templates, setTemplates] = useState<DeliverableTemplate[]>([]);
  const [tableId, setTableId] = useState("");
  const [versionId, setVersionId] = useState("");
  const [packageName, setPackageName] = useState("");
  const [message, setMessage] = useState("");

  const [saving, setSaving] = useState(false);
  const loadSequence = useRef(0);
  useUnsavedChanges(`deliverables-${projectId}`, Boolean(packageName || tableId || versionId));

  async function load() {
    const sequence = ++loadSequence.current;
    if (!projectId) return;
    try {
      const [packages, targetTables, templateRows] = await Promise.all([
        apiGet<DeliverablePackage[]>(`/projects/${projectId}/deliverables`),
        apiGet<TargetTable[]>(`/target-tables?project_id=${projectId}`),
        apiGet<DeliverableTemplate[]>(`/projects/${projectId}/deliverable-templates`),
      ]);
      if (sequence !== loadSequence.current) return;
      setItems(packages);
      setTables(targetTables);
      setTemplates(templateRows);
    } catch (error) {
      if (sequence === loadSequence.current) setMessage(readError(error));
    }
  }
  useEffect(() => { void load(); }, [projectId]);

  async function create() {
    if (!projectId || !tableId || !versionId) return;
    if (saving) return;
    setSaving(true);
    try {
      await apiPost(`/projects/${projectId}/deliverables`, { package_name:packageName || null, target_table_id:Number(tableId), template_version_id:Number(versionId) });
      setPackageName("");
      setTableId("");
      setVersionId("");
      setMessage("正式交付包已创建。");
      await load();
    } catch (error) {
      setMessage(readError(error));
    } finally {
      setSaving(false);
    }
  }

  return (
    <main>
      <WorkspaceHeader title="正式交付工作台" meta="字段准备度、后台任务、审核与正式版本" />
      <div className="mx-auto max-w-7xl space-y-5 p-4 lg:p-6">
        {permissions.can("deliverable.manage") ? (
          <fieldset disabled={saving} className="panel grid gap-3 p-4 lg:grid-cols-[1fr_1fr_1fr_auto]">
            <input
              className="control"
              onChange={event => setPackageName(event.target.value)}
              placeholder="交付包名称（可选）"
              value={packageName}
            />
            <select className="control" onChange={event => setTableId(event.target.value)} value={tableId}>
              <option value="">选择一表通目标表</option>
              {tables.map(table => (
                <option value={table.id} key={table.id}>
                  {table.table_code} {table.table_name}
                </option>
              ))}
            </select>
            <select className="control" onChange={event => setVersionId(event.target.value)} value={versionId}>
              <option value="">选择已激活模板版本</option>
              {templates.filter(item => item.current_version_status === "active").map(item => (
                <option value={item.current_version_id || ""} key={item.id}>
                  {item.template_name}（v{item.current_version_no}）
                </option>
              ))}
            </select>
            <button className="button-primary" disabled={!tableId || !versionId} onClick={create}>
              <PackagePlus size={16} />
              创建交付包
            </button>
          </fieldset>
        ) : (
          <p className="rounded-lg border border-line bg-white px-3 py-2 text-sm text-slate-600">
            当前角色为 {roleLabel(permissions.role)}，可查看交付状态，但不能创建交付包。
          </p>
        )}

        <div className="flex items-center justify-between">
          <span className="text-sm text-slate-500">共 {items.length} 个交付包</span>
          <button className="button-secondary" onClick={load}>
            <RefreshCw size={15} />
            刷新任务状态
          </button>
        </div>

        {message ? (
          <p className="rounded-lg border border-line bg-white px-3 py-2 text-sm text-slate-600">{message}</p>
        ) : null}

        <section className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {items.map(item => (
            <StatefulLink className="panel p-4 transition hover:border-pine hover:shadow-pop" href={`/deliverables/${item.id}`} key={item.id}>
              <div className="flex justify-between gap-3">
                <b className="text-ink">{item.package_name}</b>
                <Status value={item.status} />
              </div>
              <div className="mt-4 grid grid-cols-2 gap-3 text-sm">
                <Metric label="正式版本" value={`v${item.version_no}`} />
                <Metric label="字段完成度" value={`${item.approved_field_count || 0}/${item.field_count || 0}`} />
                <Metric label="阻断字段" value={String(item.blocking_field_count || 0)} />
                <Metric label="高优问题" value={String(item.high_priority_question_count || 0)} />
                <Metric label="未审核影响" value={String(item.unreviewed_impact_count || 0)} />
                <Metric label="最近更新" value={item.updated_at ? new Date(item.updated_at).toLocaleString() : "-"} />
              </div>
              <div className="mt-4 border-t border-line pt-3 text-xs text-slate-500">
                <div>生成任务：{jobLabel(item.generation_job)}</div>
                <div className="mt-1">渲染任务：{jobLabel(item.render_job)}</div>
              </div>
            </StatefulLink>
          ))}
          {!items.length ? (
            <div className="empty-state md:col-span-2 xl:col-span-3">
              <Package className="text-slate-300" size={28} />
              <p>尚未创建正式交付包，选择目标表与已激活模板版本后即可创建。</p>
            </div>
          ) : null}
        </section>
      </div>
    </main>
  );
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className="stat-label">{label}</div>
      <div className="mt-0.5 text-sm font-medium tabular-nums text-ink">{value}</div>
    </div>
  );
}

function Status({ value }: { value: string }) {
  return <span className={`h-fit ${statusBadgeClass(value)}`}>{statusLabel(value)}</span>;
}

function statusBadgeClass(value: string) {
  if (value === "approved") return "badge-success";
  if (["render_failed","generation_failed","validation_failed","rejected"].includes(value)) return "badge-danger";
  if (["generating","pending_review"].includes(value)) return "badge-warning";
  if (["draft","generated"].includes(value)) return "badge-info";
  return "badge-neutral";
}

function statusLabel(value: string) {
  return ({draft:"草稿",generating:"生成中",generated:"已渲染",pending_review:"审核中",approved:"已批准",render_failed:"渲染失败",generation_failed:"生成失败",validation_failed:"校验失败",cancelled:"已取消",rejected:"已驳回"} as Record<string,string>)[value] || "未知状态";
}

function jobLabel(job: DeliverablePackage["generation_job"]) {
  return job ? `${statusLabel(job.status)} · ${job.progress}%${job.current_step ? ` · ${job.current_step}` : ""}` : "尚未启动";
}

function readError(error: unknown) {
  return describeError(error, "操作未完成，请稍后重试。");
}
