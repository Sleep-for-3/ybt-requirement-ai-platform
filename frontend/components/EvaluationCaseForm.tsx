"use client";

import { useState, type FormEvent } from "react";
import { apiPost } from "@/lib/api";

export function EvaluationCaseForm({ projectId, onCreated }: { projectId: number; onCreated: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const data = new FormData(event.currentTarget);
    const text = (key: string) => String(data.get(key) || "").trim();
    const keywords = Array.from(
      new Set(
        text("keywords")
          .split(/[,，、\n]/)
          .map((item) => item.trim())
          .filter(Boolean),
      ),
    );
    const ids = text("ids")
      .split(/[,，、\s]+/)
      .filter(Boolean)
      .map(Number);
    if (!text("name") || !text("query") || !keywords.length) {
      setError("请填写案例名称、原始问题和至少一个期望关键词。");
      return;
    }
    if (ids.some((id) => !Number.isSafeInteger(id) || id < 1)) {
      setError("知识单元编号应为正整数，多个编号用逗号分隔。");
      return;
    }
    setBusy(true);
    setError("");
    try {
      await apiPost(`/projects/${projectId}/evaluations/cases`, {
        case_name: text("name"),
        query_text: text("query"),
        expected_knowledge_unit_ids_json: Array.from(new Set(ids)),
        expected_answer_keywords_json: keywords,
        expected_source_system: text("system") || null,
        expected_table_name: text("table") || null,
        expected_field_name: text("field") || null,
      });
      onCreated();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "保存案例失败，请稍后再试。");
    } finally {
      setBusy(false);
    }
  }
  return (
    <form onSubmit={create} className="space-y-4 text-sm">
      <label className="block">
        案例名称
        <input className="control mt-1" name="name" required maxLength={255} />
      </label>
      <label className="block">
        原始业务问题
        <textarea className="control mt-1" required name="query" rows={3} />
      </label>
      <label className="block">
        回答应包含的关键词
        <input className="control mt-1" required name="keywords" placeholder="多个关键词用逗号分隔" />
      </label>
      <label className="block">
        期望知识单元编号
        <input className="control mt-1" name="ids" placeholder="可选，多个编号用逗号分隔" />
      </label>
      <div className="grid gap-3 sm:grid-cols-3">
        {[
          ["system", "来源系统"],
          ["table", "来源表"],
          ["field", "来源字段"],
        ].map(([key, label]) => (
          <label key={key}>
            {label}
            <input name={key} className="control mt-1" placeholder="可选" />
          </label>
        ))}
      </div>
      {error && (
        <p role="alert" className="text-coral-700">
          {error}
        </p>
      )}
      <button disabled={busy} type="submit" className="button-primary">
        {busy ? "正在保存…" : "保存并启用"}
      </button>
    </form>
  );
}
