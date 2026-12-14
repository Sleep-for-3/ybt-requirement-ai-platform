"use client";

import { Download, Filter, Inbox, Send } from "lucide-react";
import { useRef, useEffect, useMemo, useState } from "react";

import { useProjectWorkspace } from "@/components/ProjectContext";
import { WorkspaceHeader } from "@/components/WorkspaceHeader";
import { PendingQuestion, ProjectMembership, TargetField, TargetTable, apiDownload, apiGet, apiPatch, apiPost } from "@/lib/api";
import { useUnsavedChanges } from "@/hooks/useUnsavedChanges";
import { useProjectPermissions } from "@/lib/project-permissions";
import { describeError } from "@/lib/user-message.mjs";
import { priorityLabel, projectRoleLabel, questionTypeLabel, sourceTypeLabel, statusLabel } from "@/lib/product-language";

const ROLES = ["business_analyst","technical_analyst","business_reviewer","technical_reviewer","final_reviewer","project_manager","auditor"];

function priorityBadge(priority: string) {
  if (priority === "high") return "badge-danger";
  if (priority === "medium") return "badge-warning";
  return "badge-neutral";
}

function statusBadge(status: string) {
  if (status === "accepted") return "badge-success";
  if (status === "rejected") return "badge-danger";
  if (["open", "answered"].includes(status)) return "badge-warning";
  if (status === "assigned") return "badge-info";
  return "badge-neutral";
}

// 产品契约（backend/app/services/requirement_scope.py 与 requirement_delivery_safety.py）：
// 只有“关闭/已解决 + 填写解决依据”才解除阻断；accepted 只表示有人接手，rejected 表示问题本身
// 不成立，两者都仍需补写解决依据并结案，否则会继续阻断送审与正式交付。
function statusMeaning(status: string) {
  if (status === "open") return "待处理：尚未分派，会阻断送审与正式交付";
  if (status === "assigned") return "已分派：已有责任人接手，但仍未解决";
  if (status === "answered") return "已回答：需确认回答是否可作为解决依据并关闭";
  if (status === "accepted") return "已接收处理：仅表示接手，尚未结案，仍阻断交付";
  if (status === "rejected") return "已驳回：问题本身不成立，仍需写明依据并关闭后才解除阻断";
  if (status === "closed") return "已结案：需确认已填写解决依据，否则仍阻断交付";
  return statusLabel(status);
}

function blocksDelivery(question: PendingQuestion) {
  const resolved = ["resolved", "closed", "rejected"].includes(question.question_status);
  const hasBasis = Boolean((question.resolution_text || "").trim());
  return !resolved || !hasBasis;
}

export default function Page() {
  const { projectId } = useProjectWorkspace();
  const permissions = useProjectPermissions(projectId);
  const [items, setItems] = useState<PendingQuestion[]>([]);
  const [tables, setTables] = useState<TargetTable[]>([]);
  const [fields, setFields] = useState<TargetField[]>([]);
  const [members, setMembers] = useState<ProjectMembership[]>([]);
  const [tableId, setTableId] = useState("");
  const [fieldId, setFieldId] = useState("");
  const [text, setText] = useState("");
  const [priority, setPriority] = useState("medium");
  const [filtersReady, setFiltersReady] = useState(false);
  const [statusFilter, setStatusFilter] = useState("");
  const [priorityFilter, setPriorityFilter] = useState("");
  const [tableFilter, setTableFilter] = useState("");
  const [fieldFilter, setFieldFilter] = useState("");
  const [answers, setAnswers] = useState<Record<number, string>>({});
  const [message, setMessage] = useState("");

  const [saving, setSaving] = useState(false);
  const loadSequence = useRef(0);
  useUnsavedChanges(`questions-${projectId}`, Boolean(text || Object.values(answers).some(Boolean)));

  async function load() {
    const sequence = ++loadSequence.current;
    if (!projectId) return;
    try {
      const [questions, targetTables, targetFields, projectMembers] = await Promise.all([
        apiGet<PendingQuestion[]>(`/projects/${projectId}/questions`),
        apiGet<TargetTable[]>(`/target-tables?project_id=${projectId}`),
        apiGet<TargetField[]>(`/fields?project_id=${projectId}`),
        apiGet<ProjectMembership[]>(`/projects/${projectId}/members`),
      ]);
      if (sequence !== loadSequence.current) return;
      setItems(questions);
      setTables(targetTables);
      setFields(targetFields);
      setMembers(projectMembers.filter(item => item.status === "active"));
    } catch (error) {
      if (sequence === loadSequence.current) setMessage(readError(error));
    }
  }

  useEffect(() => { void load(); }, [projectId]);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    setStatusFilter(params.get("status") || "");
    setPriorityFilter(params.get("priority") || "");
    setTableFilter(params.get("tableId") || "");
    setFieldFilter(params.get("fieldId") || "");
    setFiltersReady(true);
  }, []);

  useEffect(() => {
    if (!filtersReady) return;
    const url = new URL(window.location.href);
    const filters = { status: statusFilter, priority: priorityFilter, tableId: tableFilter, fieldId: fieldFilter };
    for (const [key, value] of Object.entries(filters)) {
      if (value) url.searchParams.set(key, value);
      else url.searchParams.delete(key);
    }
    window.history.replaceState(window.history.state, "", url);
  }, [filtersReady, statusFilter, priorityFilter, tableFilter, fieldFilter]);

  const visible = useMemo(
    () =>
      items.filter(
        item =>
          (!statusFilter || item.question_status === statusFilter) &&
          (!priorityFilter || item.priority === priorityFilter) &&
          (!tableFilter || item.target_table_id === Number(tableFilter)) &&
          (!fieldFilter || item.target_field_id === Number(fieldFilter))
      ),
    [items, statusFilter, priorityFilter, tableFilter, fieldFilter]
  );

  async function create() {
    if (!projectId || !tableId || !text.trim()) return;
    if (saving) return;
    setSaving(true);
    try {
      await apiPost(`/projects/${projectId}/questions`, {
        target_table_id: Number(tableId),
        target_field_id: fieldId ? Number(fieldId) : null,
        question_type: "other",
        question_text: text.trim(),
        priority
      });
      setText("");
      setMessage("问题已创建。");
      await load();
    } catch (error) {
      setMessage(readError(error));
    } finally {
      setSaving(false);
    }
  }

  async function answer(id: number) {
    const resolution = answers[id]?.trim();
    if (!resolution) {
      setMessage("请先输入真实回答内容。");
      return;
    }
    if (saving) return;
    setSaving(true);
    try {
      await apiPost(`/questions/${id}/answer`, { resolution_text: resolution });
      setAnswers(current => ({ ...current, [id]: "" }));
      setMessage("回答已提交，等待接受或驳回。");
      await load();
    } catch (error) {
      setMessage(readError(error));
    } finally {
      setSaving(false);
    }
  }

  async function decide(id: number, decision: string) {
    if (saving) return;
    setSaving(true);
    try {
      await apiPost(`/questions/${id}/${decision}`, {});
      setMessage("问题状态已更新。");
      await load();
    } catch (error) {
      setMessage(readError(error));
    } finally {
      setSaving(false);
    }
  }

  async function assign(id: number, patch: Record<string, unknown>) {
    if (saving) return;
    setSaving(true);
    try {
      await apiPatch(`/questions/${id}`, patch);
      await load();
    } catch (error) {
      setMessage(readError(error));
    } finally {
      setSaving(false);
    }
  }

  async function exportExcel() {
    if (!projectId) return;
    try {
      const file = await apiDownload(`/projects/${projectId}/questions/export`);
      saveBlob(file.blob, file.fileName);
    } catch (error) {
      setMessage(readError(error));
    }
  }

  return (
    <main>
      <WorkspaceHeader title="待确认问题工作台" meta="真实回答、分派、筛选与闭环" />
      <div className="mx-auto max-w-7xl space-y-5 p-4 lg:p-6">
        {permissions.can("question.manage") ? (
          <fieldset disabled={saving} className="panel grid gap-3 p-4 lg:grid-cols-[240px_240px_1fr_140px_auto]">
            <select
              className="control"
              value={tableId}
              onChange={event => {
                setTableId(event.target.value);
                setFieldId("");
              }}
            >
              <option value="">选择目标表</option>
              {tables.map(table => (
                <option value={table.id} key={table.id}>{table.table_name}</option>
              ))}
            </select>
            <select className="control" value={fieldId} onChange={event => setFieldId(event.target.value)}>
              <option value="">目标字段（可选）</option>
              {fields
                .filter(field => !tableId || field.target_table_id === Number(tableId))
                .map(field => (
                  <option value={field.id} key={field.id}>{field.field_code} {field.field_name}</option>
                ))}
            </select>
            <input
              className="control"
              value={text}
              onChange={event => setText(event.target.value)}
              placeholder="输入需要确认的具体问题"
            />
            <select className="control" value={priority} onChange={event => setPriority(event.target.value)}>
              <option value="low">低优先级</option>
              <option value="medium">中优先级</option>
              <option value="high">高优先级</option>
            </select>
            <button className="button-primary" disabled={!tableId || !text.trim()} onClick={create}>
              创建问题
            </button>
          </fieldset>
        ) : null}

        <section className="panel flex flex-wrap items-center gap-2 p-4">
          <Filter className="text-slate-400" size={16} />
          <select className="control max-w-44" value={priorityFilter} onChange={event => setPriorityFilter(event.target.value)}>
            <option value="">全部优先级</option>
            <option value="high">高</option>
            <option value="medium">中</option>
            <option value="low">低</option>
          </select>
          <select className="control max-w-44" value={statusFilter} onChange={event => setStatusFilter(event.target.value)}>
            <option value="">全部状态</option>
            {["open","assigned","answered","accepted","rejected","closed"].map(value => (
              <option key={value}>{value}</option>
            ))}
          </select>
          <select
            className="control max-w-52"
            value={tableFilter}
            onChange={event => {
              setTableFilter(event.target.value);
              setFieldFilter("");
            }}
          >
            <option value="">全部目标表</option>
            {tables.map(table => (
              <option value={table.id} key={table.id}>{table.table_name}</option>
            ))}
          </select>
          <select className="control max-w-52" value={fieldFilter} onChange={event => setFieldFilter(event.target.value)}>
            <option value="">全部目标字段</option>
            {fields
              .filter(field => !tableFilter || field.target_table_id === Number(tableFilter))
              .map(field => (
                <option value={field.id} key={field.id}>{field.field_code}</option>
              ))}
          </select>
          {permissions.can("deliverable.export") ? (
            <button className="button-secondary ml-auto" onClick={exportExcel}>
              <Download size={15} />
              导出 Excel
            </button>
          ) : null}
        </section>

        {message ? (
          <p className="rounded-lg border border-line bg-white px-3 py-2 text-sm text-slate-600">{message}</p>
        ) : null}

        <section className="panel divide-y divide-line">
          {visible.map(question => (
            <div className="p-4" key={question.id}>
              <div className="flex flex-wrap justify-between gap-3">
                <div>
                  <b className="text-sm text-ink">{question.question_text}</b>
                  <p className="mt-1 text-xs text-slate-500">
                    {questionTypeLabel(question.question_type)} · 表 #{question.target_table_id} · 字段 #{question.target_field_id || "-"} · 来源 {question.source_type ? sourceTypeLabel(question.source_type) : "人工"} #{question.source_id || "-"}
                  </p>
                </div>
                <div className="flex items-start gap-1.5">
                  <span className={priorityBadge(question.priority)}>{priorityLabel(question.priority)}</span>
                  <span className={statusBadge(question.question_status)}>{statusLabel(question.question_status)}</span>
                </div>
              </div>
              {question.resolution_text ? (
                <p className="mt-3 rounded-lg border border-pine-200 bg-pine-50 px-3 py-2 text-sm text-pine-800">
                  当前回答：{question.resolution_text}
                </p>
              ) : null}
              <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
                <span className="text-slate-600">{statusMeaning(question.question_status)}</span>
                <span className="text-slate-500">
                  责任人：{question.assigned_user_id ? `用户 #${question.assigned_user_id}` : "未分派"}
                  {question.assigned_role ? ` · ${projectRoleLabel(question.assigned_role)}` : ""}
                </span>
                {blocksDelivery(question) ? (
                  <span className="rounded bg-amber-50 px-2 py-0.5 text-amber-800">
                    阻断中：请提交真实回答后关闭（缺解决依据仍会阻断）
                  </span>
                ) : (
                  <span className="rounded bg-pine-50 px-2 py-0.5 text-pine-800">已解除阻断</span>
                )}
              </div>
              <div className="mt-3 grid gap-2 lg:grid-cols-[1fr_auto_auto_auto]">
                {permissions.can("question.answer") ? (
                  <>
                    <textarea disabled={saving}
                      className="control min-h-10"
                      value={answers[question.id] || ""}
                      onChange={event => setAnswers(current => ({ ...current, [question.id]: event.target.value }))}
                      placeholder="输入真实回答，不会使用固定占位内容"
                    />
                    <button className="button-secondary" disabled={saving || !answers[question.id]?.trim()} onClick={() => answer(question.id)}>
                      <Send size={14} />
                      提交回答
                    </button>
                  </>
                ) : (
                  <div />
                )}
                {permissions.can("question.manage") ? (
                  <select
                    className="control"
                    disabled={saving}
                    value={question.assigned_role || ""}
                    onChange={event => assign(question.id, { assigned_role: event.target.value || null })}
                  >
                    <option value="">分派角色</option>
                    {ROLES.map(role => (
                      <option key={role}>{role}</option>
                    ))}
                  </select>
                ) : null}
                {permissions.can("question.manage") ? (
                  <select
                    className="control"
                    disabled={saving}
                    value={question.assigned_user_id || ""}
                    onChange={event => assign(question.id, { assigned_user_id: Number(event.target.value) || null })}
                  >
                    <option value="">分派项目成员</option>
                    {members.map(member => (
                      <option value={member.user_id} key={member.id}>用户 #{member.user_id} · {projectRoleLabel(member.project_role)}</option>
                    ))}
                  </select>
                ) : null}
              </div>
              {permissions.can("question.manage") ? (
                <div className="mt-3 flex flex-wrap items-center gap-2">
                  <button
                    className="button-secondary"
                    disabled={saving || question.question_status !== "answered"}
                    title="接受表示接手处理，不等于已解决；结案仍需关闭并填写解决依据"
                    onClick={() => decide(question.id, "accept")}
                  >
                    接受
                  </button>
                  <button
                    className="button-danger" disabled={saving}
                    title="驳回表示问题本身不成立；请在回答中写明依据后再关闭，否则仍会阻断交付"
                    onClick={() => decide(question.id, "reject")}
                  >
                    驳回
                  </button>
                  <button
                    className="button-secondary"
                    disabled={saving || !question.resolution_text?.trim()}
                    title={question.resolution_text?.trim() ? "关闭表示结案并解除阻断" : "请先提交回答作为解决依据再关闭"}
                    onClick={() => decide(question.id, "close")}
                  >
                    关闭
                  </button>
                  {!question.resolution_text?.trim() ? (
                    <span className="text-xs text-slate-500">关闭前请先提交回答作为解决依据，否则关闭后仍会阻断。</span>
                  ) : null}
                </div>
              ) : null}
            </div>
          ))}
          {!visible.length ? (
            <div className="p-4">
              <div className="empty-state">
                <Inbox className="text-slate-300" size={28} />
                <p>没有符合当前筛选条件的问题，可调整筛选条件或新建问题</p>
              </div>
            </div>
          ) : null}
        </section>
      </div>
    </main>
  );
}

function saveBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}

function readError(error: unknown) {
  return describeError(error, "操作未完成，请稍后重试。");
}
