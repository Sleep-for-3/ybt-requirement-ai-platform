"use client";

import { useEffect, useState } from "react";
import { ScrollText } from "lucide-react";
import Link from "next/link";

import { useNavigationAccess } from "@/components/AppShell";
import { WorkspaceHeader } from "@/components/WorkspaceHeader";
import { useAsyncAction } from "@/hooks/useAsyncAction";
import { useUnsavedChanges } from "@/hooks/useUnsavedChanges";
import { apiGet, apiPost } from "@/lib/api";

type PromptVersion = {
  id: number;
  skill_version_id?: number | null;
  prompt_key: string;
  version_no: number;
  system_prompt: string;
  user_prompt_template: string;
  enabled: boolean;
  change_note?: string | null;
  created_at?: string;
  created_by?: string | null;
  runtime_binding?: {
    editable: boolean;
    activation: string;
    system_prompt: string;
    user_prompt_template: string;
    note: string;
  };
};

export default function Page() {
  const access = useNavigationAccess();
  if (!access) return <p role="status" className="p-6">正在核对权限…</p>;
  if (!access.canViewPromptVersions) return <p className="p-6" role="alert">当前账号无权查看提示词版本，需要平台管理员权限。</p>;
  return <AdminPage />;
}

type DefaultPrompt = { key: string; label: string; system_prompt: string };

function isSnapshot(item: PromptVersion) {
  return item.skill_version_id != null || item.prompt_key.startsWith("ai_skill:");
}

function AdminPage() {
  const [items, setItems] = useState<PromptVersion[]>([]);
  const [defaults, setDefaults] = useState<DefaultPrompt[]>([]);
  const [key, setKey] = useState("");
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [edit, setEdit] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [sample, setSample] = useState("");
  const [output, setOutput] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [loading, setLoading] = useState(true);
  const { run, isRunning } = useAsyncAction({ onError: err => setError(err.message) });
  const busy = loading || isRunning;
  const versions = items.filter(item => !isSnapshot(item) && item.prompt_key === key);
  const active = versions.find(item => item.enabled);
  const current = active?.system_prompt ?? defaults.find(item => item.key === key)?.system_prompt ?? "";
  const selected = versions.find(item => item.id === selectedId) ?? active;
  const original = selected?.system_prompt ?? current;
  const text = edit ?? original;
  const dirty = text !== original || Boolean(note);
  useUnsavedChanges("prompt-version", dirty);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    void Promise.all([
      apiGet<PromptVersion[]>("/prompt-versions", { signal }),
      apiGet<DefaultPrompt[]>("/prompt-versions/defaults", { signal }),
    ]).then(([rows, templates]) => {
      if (signal.aborted) return;
      setItems(rows);
      setDefaults(templates);
      setKey(rows.find(item => !isSnapshot(item) && item.enabled)?.prompt_key ?? templates[0]?.key ?? "");
    }).catch(() => { if (!signal.aborted) setError("版本读取失败，请刷新重试。"); })
      .finally(() => { if (!signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, []);

  function choose(nextKey: string, id: number | null) {
    if (dirty && !window.confirm("放弃未保存的提示词和变更说明？")) return;
    if (nextKey !== key) setSample("");
    setKey(nextKey);
    setSelectedId(id);
    setEdit(null);
    setNote("");
    setOutput("");
    setMessage("");
    setError("");
  }

  async function submit(action: "drafts" | "simulate" | "publish" | "rollback") {
    if (busy || (action !== "drafts" && (!selected || dirty))) return;
    const label = action === "publish" ? "发布" : "回滚至";
    if ((action === "publish" || action === "rollback") &&
        !window.confirm(`确认${label} ${key} v${selected?.version_no}？将生成新版本并立即生效。`)) return;
    await run(async () => {
      setMessage("");
      setError("");
      setOutput("");
      if (action === "simulate") {
        const result = await apiPost<{ output: unknown }>(`/prompt-versions/${selected?.id}/simulate`, { input_text: sample });
        setOutput(JSON.stringify(result.output, null, 2));
        return;
      }
      const expected = { expected_active_id: active?.id ?? null };
      const saved = action === "drafts"
        ? await apiPost<{id: number}>("/prompt-versions/drafts", { ...expected, prompt_key: key, system_prompt: text, change_note: note })
        : await apiPost<{id: number}>(`/prompt-versions/${selected?.id}/${action}`, expected);
      setMessage(action === "drafts" ? "已保存草稿，当前运行版本保持生效。" : "新版本已生效。");
      setEdit(null);
      setNote("");
      try {
        setItems(await apiGet<PromptVersion[]>("/prompt-versions"));
        setSelectedId(saved.id);
      } catch {
        setError("操作已保存，版本列表读取失败，请刷新页面。");
        setKey("");
      }
    });
  }

  const keys = new Map(defaults.map(item => [item.key, item.label]));
  for (const item of items) {
    if (!isSnapshot(item) && item.enabled && !keys.has(item.prompt_key)) keys.set(item.prompt_key, item.prompt_key);
  }
  const field = "mt-1 w-full rounded-md border border-line bg-white p-2 text-sm";
  return (
    <main>
      <WorkspaceHeader title="提示词版本" meta="平台管理员" />
      <div className="mx-auto max-w-5xl space-y-4 p-4 lg:p-6">
        {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
        {message && <p role="status" className="text-sm text-emerald-700">{message}</p>}
        {busy && <p role="status">正在处理…</p>}
        {key && <fieldset disabled={busy} className="panel min-w-0 space-y-3 p-4 text-sm">
          <label className="block">提示词用途
            <select className={field} value={key} onChange={e => choose(e.target.value, null)}>
              {Array.from(keys, ([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </label>
          <div className="grid gap-4 lg:grid-cols-2">
            <div>当前生效 · {active ? `v${active.version_no}` : "内置 v1"}
              <pre className="mt-1 h-44 overflow-auto whitespace-pre-wrap rounded bg-slate-50 p-3">{current}</pre>
            </div>
            <label>系统提示词 · {selected ? `v${selected.version_no}` : "内置 v1"}
              <textarea className={`${field} h-44`} value={text} maxLength={32000}
                onChange={e => { setEdit(e.target.value); setOutput(""); }} />
            </label>
          </div>
          <label className="block">变更说明<input className={field} value={note} maxLength={500} onChange={e => setNote(e.target.value)} /></label>
          <div className="flex flex-wrap gap-2">
            <button className="button-primary" disabled={!text.trim() || !note.trim()} onClick={() => submit("drafts")}>保存草稿</button>
            {selected && selected.id !== active?.id && <button className="button-secondary" disabled={dirty}
              onClick={() => submit(selected.enabled ? "rollback" : "publish")}>{selected.enabled ? "回滚至此版本" : "发布草稿"}</button>}
          </div>
          {selected && <div className="space-y-2 border-t border-line pt-3">
            <label className="block">模拟输入 · v{selected.version_no}（本地 Mock）
              <textarea className={field} value={sample} maxLength={8000} onChange={e => { setSample(e.target.value); setOutput(""); }} />
            </label>
            <button className="button-secondary" disabled={dirty || !sample.trim()} onClick={() => submit("simulate")}>模拟试跑</button>
            {output && <pre aria-label="模拟结果" className="max-h-64 overflow-auto whitespace-pre-wrap bg-slate-50 p-3">{output}</pre>}
          </div>}
        </fieldset>}
        <Link href="/ai-control/skills" className="inline-block text-sm underline">在智能能力配置中心管理技能绑定</Link>
        {items.length ? (
          <section className="space-y-3">
            <div className="panel-header">
              <h2 className="text-[15px] font-semibold text-ink">版本记录</h2>
            </div>
            {items.filter(item => isSnapshot(item) || item.prompt_key === key).map((item) => <article className="panel overflow-hidden" key={item.id}>
              <header className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-3">
                <strong className="text-sm text-ink">{item.prompt_key}</strong>
                <span className="badge-info">v{item.version_no}</span>
                <span className={item.enabled ? "badge-success" : "badge-muted"}>{isSnapshot(item) ? "技能快照 · 依绑定生效" : item.id === active?.id ? "当前生效" : item.enabled ? "历史版本" : "未启用"}</span>
                {!isSnapshot(item) && <button className="button-secondary" disabled={busy || item.id === selected?.id}
                  onClick={() => choose(key, item.id)}>对比 v{item.version_no}</button>}
                <span className="ml-auto text-xs text-slate-500">{item.created_by || "未知创建人"}{item.created_at ? ` · ${new Date(item.created_at).toLocaleString("zh-CN")}` : ""}</span>
              </header>
              <div className="grid gap-3 p-4 text-xs lg:grid-cols-2">
                <div><p className="font-semibold text-slate-500">系统提示词 · {isSnapshot(item) ? "发布快照" : "版本记录"}</p><pre className="mt-1 max-h-64 overflow-auto whitespace-pre-wrap rounded bg-slate-50 p-3 text-slate-700">{item.system_prompt}</pre></div>
                <div><p className="font-semibold text-slate-500">用户提示词模板 · {isSnapshot(item) ? "技能运行时渲染" : "只读，尚未渲染"}</p><pre className="mt-1 max-h-64 overflow-auto whitespace-pre-wrap rounded bg-slate-50 p-3 text-slate-700">{item.user_prompt_template}</pre></div>
              </div>
              {item.change_note ? <p className="border-t border-line px-4 py-3 text-xs text-slate-500">变更说明：{item.change_note}</p> : null}
            </article>)}
          </section>
        ) : (
          !error && !busy ? <div className="empty-state">
            <ScrollText className="text-slate-300" size={28} />
            <p>暂无提示词版本技术记录</p>
          </div> : null
        )}
      </div>
    </main>
  );
}
