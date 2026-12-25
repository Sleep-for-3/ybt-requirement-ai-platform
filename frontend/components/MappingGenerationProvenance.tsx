"use client";
import { useEffect, useState } from "react";
import { apiGet } from "@/lib/api";
import { SkillRunProvenance, type CandidateExecution } from "@/components/SkillRunProvenance";

type Provenance = {
  status: "unavailable" | "historical_unverified" | "current_text" | "text_changed";
  audit_id?: number;
  generated_at?: string;
  current_draft_hash?: string;
  displayed_matches?: boolean;
  execution_metadata: CandidateExecution | null;
};

type BudgetPreview = {
  facts_available: number;
  facts_included: number;
  facts_omitted: number;
  fact_limit: number;
  chars_used: number;
  char_limit: number;
  over_budget: boolean;
  summary_text: string;
  blocked_reason?: string | null;
  narrowing_suggestions?: string[];
};

export function MappingGenerationProvenance({ mappingType, mappingId, draftText }: {
  mappingType: "scenario_business" | "scenario_technical" | "source_to_mart" | "mart_to_ybt";
  mappingId: number; draftText?: string | null;
}) {
  const [data, setData] = useState<Provenance | null>(null);
  const [budget, setBudget] = useState<BudgetPreview | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setData(null); setBudget(null); setFailed(false);
    apiGet<Provenance>(`/mappings/${mappingType}/${mappingId}/generation-provenance`, { signal: controller.signal })
      .then(async value => {
        let displayedMatches = false;
        if (globalThis.crypto?.subtle && value.current_draft_hash) {
          const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(draftText || ""));
          displayedMatches = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("") === value.current_draft_hash;
        }
        if (!controller.signal.aborted) setData({ ...value, displayed_matches: displayedMatches });
      })
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    apiGet<BudgetPreview>(`/mappings/${mappingType}/${mappingId}/generation-budget`, { signal: controller.signal })
      .then((preview) => {
        if (!controller.signal.aborted) setBudget(preview);
      })
      .catch(() => {
        // Optional pre-submission budget preview; ignore if unavailable.
      });
    return () => controller.abort();
  }, [mappingType, mappingId, draftText, attempt]);

  const budgetBanner = budget ? (
    <div
      className={`rounded-lg border px-2.5 py-2 text-xs ${budget.over_budget ? "border-amber-300 bg-amber-50 text-amber-900" : "border-line bg-mist/40 text-slate-600"}`}
      role="status"
    >
      <p className="font-medium">
        提交前上下文预算：{budget.summary_text}
        {budget.over_budget ? "（超出上限，直接提交将被拦截）" : "（在预算内）"}
      </p>
      {budget.over_budget && budget.narrowing_suggestions?.length ? (
        <ul className="mt-1 list-disc pl-4 space-y-0.5">
          {budget.narrowing_suggestions.map((hint, idx) => (
            <li key={idx}>{hint}</li>
          ))}
        </ul>
      ) : null}
    </div>
  ) : null;

  if (failed) return <div className="space-y-2">{budgetBanner}<p className="text-xs text-amber-800">生成来源读取失败。<button className="ml-2 underline" onClick={() => setAttempt(value => value + 1)}>重试读取来源</button></p></div>;
  if (!data) return <div className="space-y-2">{budgetBanner}<p className="text-xs text-slate-500">正在读取生成来源…</p></div>;
  if (!data.execution_metadata) return <div className="space-y-2">{budgetBanner}<p className="text-xs text-slate-500">没有可核验的生成来源记录。</p></div>;
  const shortVersion = data.current_draft_hash ? `版本 ${data.current_draft_hash.slice(0, 8)}` : null;
  const auditTag = data.audit_id ? `记录 #${data.audit_id}` : null;
  return <div className="space-y-2">
    {budgetBanner}
    <p className="text-xs text-slate-600">
      最近成功生成记录（历史候选）{data.generated_at ? ` · 生成时间 ${new Date(data.generated_at).toLocaleString("zh-CN", { hour12: false })}` : ""}
      {shortVersion ? ` · ${shortVersion}` : ""}{auditTag ? ` · ${auditTag}` : ""}
    </p>
    {data.status === "current_text" && data.displayed_matches ? <p className="text-xs text-emerald-800">当前 AI 草稿正文与此历史生成记录一致（如最近任务被拦截或取消，此处仍为旧稿）。</p> : <p className="text-xs text-amber-800">{data.status === "text_changed" ? "当前草稿正文已变化，此记录仅供历史追溯。" : data.status === "current_text" ? "尚未确认页面正文与服务端一致，请刷新草稿后核验。" : "历史记录未保存正文关联哈希，无法核验当前草稿来源。"}</p>}
    <SkillRunProvenance metadata={data.execution_metadata}/>
  </div>;
}
