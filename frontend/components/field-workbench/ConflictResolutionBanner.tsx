"use client";

import { RefreshCw, ShieldAlert } from "lucide-react";

export type ScenarioConflictDiff = {
  side: "business" | "technical";
  label: string;
  code: string;
  message: string;
  serverAiDraft: string;
  serverFinalContent: string;
  localSnapshot: Record<string, unknown>;
};

export function ConflictResolutionBanner({
  conflict,
  onReloadServer,
  onKeepLocalDismiss,
}: {
  conflict: ScenarioConflictDiff;
  onReloadServer: () => void;
  onKeepLocalDismiss: () => void;
}) {
  const isDraftChanged = conflict.code === "mapping_draft_changed";

  return (
    <section
      aria-label="并发版本与候选冲突对照"
      className="mb-3 rounded-[10px] border border-[#f0c36d] bg-[#fff8ea] p-3.5 text-xs text-[#6f3f00]"
      data-testid="scenario-conflict-banner"
      role="alert"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex items-start gap-2">
          <ShieldAlert aria-hidden className="mt-0.5 shrink-0 text-[#a46714]" size={16} />
          <div>
            <p className="text-[13px] font-semibold text-[#784300]">
              {conflict.label}发生并发版本或候选冲突（本地未保存输入已完整保留，未静默覆盖）
            </p>
            <p className="mt-0.5 text-xs leading-5 text-[#784300]/90">{conflict.message}</p>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            className="button-secondary min-h-8 px-2.5 text-xs"
            onClick={onKeepLocalDismiss}
            type="button"
          >
            先保留本地内容核对
          </button>
          <button
            className="button-primary min-h-8 px-2.5 text-xs"
            onClick={onReloadServer}
            type="button"
          >
            <RefreshCw size={13} />
            刷新加载服务端最新版本
          </button>
        </div>
      </div>

      <div className="mt-3 grid gap-2.5 md:grid-cols-2">
        <div className="rounded-lg border border-[#eed6a7] bg-white p-2.5">
          <p className="font-semibold text-muted">
            {isDraftChanged ? "当前窗口看到的 AI 候选" : "当前窗口未保存的本地内容"}
          </p>
          <pre className="mt-1.5 max-h-40 overflow-y-auto whitespace-pre-wrap break-words font-sans text-xs leading-5 text-ink">
            {isDraftChanged
              ? String(conflict.localSnapshot.ai_generated_content || "（空）")
              : `人工确认稿：${String(conflict.localSnapshot.final_content || "（空）")}${
                  conflict.localSnapshot.remarks ? `\n备注：${String(conflict.localSnapshot.remarks)}` : ""
                }`}
          </pre>
        </div>
        <div className="rounded-lg border border-[#b7e4d4] bg-[#f4fbf8] p-2.5">
          <p className="font-semibold text-[#14634c]">服务端最新内容</p>
          <pre className="mt-1.5 max-h-40 overflow-y-auto whitespace-pre-wrap break-words font-sans text-xs leading-5 text-ink">
            {isDraftChanged
              ? `最新 AI 候选：${conflict.serverAiDraft || "（空）"}\n当前人工稿：${conflict.serverFinalContent || "（空）"}`
              : `人工确认稿：${conflict.serverFinalContent || "（空）"}${
                  conflict.serverAiDraft ? `\n最新 AI 候选：${conflict.serverAiDraft}` : ""
                }`}
          </pre>
        </div>
      </div>
    </section>
  );
}
