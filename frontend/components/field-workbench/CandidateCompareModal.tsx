"use client";

import { AlertTriangle, Check, Copy, Sparkles } from "lucide-react";

import { ModalDialog } from "@/components/feedback/ModalDialog";
import { MappingGenerationProvenance } from "@/components/MappingGenerationProvenance";
import { analyzeCandidateDiff } from "@/lib/field-workbench-state.mjs";

export function CandidateCompareModal({
  open,
  onClose,
  side,
  mappingId,
  currentText,
  candidateText,
  editable,
  busy,
  onPreviewIntoEditor,
  onAdoptAndSave,
}: {
  open: boolean;
  onClose: () => void;
  side: "business" | "technical";
  mappingId: number | null;
  currentText: string;
  candidateText: string;
  editable: boolean;
  busy: boolean;
  onPreviewIntoEditor: () => void;
  onAdoptAndSave: () => void;
}) {
  const diff = analyzeCandidateDiff(currentText, candidateText);
  const sideLabel = side === "business" ? "业务口径" : "技术溯源";
  const hasKeyChanges =
    diff.numericChanges.added.length > 0 ||
    diff.numericChanges.removed.length > 0 ||
    diff.negationChanges.added.length > 0 ||
    diff.negationChanges.removed.length > 0 ||
    diff.citationChanges.added.length > 0 ||
    diff.citationChanges.removed.length > 0;

  return (
    <ModalDialog
      description={`AI 候选为只读参考。核对数值、单位、否定词及引文差异后，可先预览填入或直接采用并保存${sideLabel}。`}
      onClose={onClose}
      open={open}
      title={`对比 AI 候选 · ${sideLabel}`}
    >
      <div className="space-y-4 text-sm">
        <div className="rounded-lg border border-[#c5d9ff] bg-[#f3f7ff] px-3 py-2 text-xs text-[#244677]">
          <strong>影响范围：</strong>仅影响当前场景的「{sideLabel} · 人工确认稿（final_content）」，不改动其他结构化属性或已绑定依据。
        </div>

        {hasKeyChanges ? (
          <div className="rounded-lg border border-[#f5dfa8] bg-[#fff8ea] p-3 text-xs text-[#784300]">
            <p className="flex items-center gap-1.5 font-semibold">
              <AlertTriangle aria-hidden size={14} />
              关键合规要素变化提醒（请重点复核）
            </p>
            <ul className="mt-1.5 space-y-1">
              {(diff.numericChanges.added.length > 0 || diff.numericChanges.removed.length > 0) ? (
                <li>
                  <strong>数值/单位：</strong>
                  {diff.numericChanges.removed.length ? <span className="mr-2 line-through text-[#ae3535]">移出：{diff.numericChanges.removed.join("、")}</span> : null}
                  {diff.numericChanges.added.length ? <span className="text-[#14634c]">新增：{diff.numericChanges.added.join("、")}</span> : null}
                </li>
              ) : null}
              {(diff.negationChanges.added.length > 0 || diff.negationChanges.removed.length > 0) ? (
                <li>
                  <strong>否定/限制词：</strong>
                  {diff.negationChanges.removed.length ? <span className="mr-2 line-through text-[#ae3535]">移出：{diff.negationChanges.removed.join("、")}</span> : null}
                  {diff.negationChanges.added.length ? <span className="text-[#14634c]">新增：{diff.negationChanges.added.join("、")}</span> : null}
                </li>
              ) : null}
              {(diff.citationChanges.added.length > 0 || diff.citationChanges.removed.length > 0) ? (
                <li>
                  <strong>条文/版本引文：</strong>
                  {diff.citationChanges.removed.length ? <span className="mr-2 line-through text-[#ae3535]">移出：{diff.citationChanges.removed.join("、")}</span> : null}
                  {diff.citationChanges.added.length ? <span className="text-[#14634c]">新增：{diff.citationChanges.added.join("、")}</span> : null}
                </li>
              ) : null}
            </ul>
          </div>
        ) : null}

        <div className="grid gap-3 md:grid-cols-2">
          <div>
            <p className="mb-1 text-xs font-semibold text-muted">当前编辑内容（人工稿）</p>
            <div className="max-h-52 overflow-y-auto whitespace-pre-wrap break-words rounded-lg border border-line bg-[#f3f6fa] p-3 text-xs leading-6 text-ink">
              {currentText.trim() || "（当前尚未填写人工确认稿）"}
            </div>
          </div>
          <div>
            <p className="mb-1 flex items-center gap-1 text-xs font-semibold text-[#14634c]">
              <Sparkles aria-hidden size={13} />
              AI 候选内容（只读）
            </p>
            <div className="max-h-52 overflow-y-auto whitespace-pre-wrap break-words rounded-lg border border-[#b7e4d4] bg-[#ebf6f2] p-3 text-xs leading-6 text-ink">
              {candidateText.trim() || "（暂无 AI 候选）"}
            </div>
          </div>
        </div>

        {(diff.removedClauses.length > 0 || diff.addedClauses.length > 0) && !diff.identical ? (
          <div className="rounded-lg border border-line bg-white p-3 text-xs">
            <p className="font-semibold text-muted">条款级增删摘要</p>
            {diff.removedClauses.length ? (
              <div className="mt-1.5 space-y-1">
                {diff.removedClauses.slice(0, 4).map((clause, i) => (
                  <p className="rounded bg-[#ffebeb]/70 px-2 py-1 text-[#ae3535] break-words" key={`rm-${i}`}>- {clause}</p>
                ))}
              </div>
            ) : null}
            {diff.addedClauses.length ? (
              <div className="mt-1.5 space-y-1">
                {diff.addedClauses.slice(0, 4).map((clause, i) => (
                  <p className="rounded bg-[#e1f5ed]/70 px-2 py-1 text-[#14634c] break-words" key={`add-${i}`}>+ {clause}</p>
                ))}
              </div>
            ) : null}
          </div>
        ) : null}

        {mappingId ? (
          <div className="rounded-lg border border-line bg-mist/60 p-2.5 text-xs">
            <MappingGenerationProvenance
              draftText={candidateText}
              mappingId={mappingId}
              mappingType={side === "business" ? "scenario_business" : "scenario_technical"}
            />
          </div>
        ) : null}

        <div className="flex flex-wrap items-center justify-end gap-2 border-t border-line pt-3">
          <button className="button-secondary" onClick={onClose} type="button">
            保留当前内容
          </button>
          {editable ? (
            <>
              <button
                className="button-secondary"
                disabled={busy || !candidateText.trim()}
                onClick={onPreviewIntoEditor}
                title="仅填入本地编辑框，保存前可撤销"
                type="button"
              >
                <Copy size={14} />
                填入编辑区预览
              </button>
              <button
                className="button-primary"
                disabled={busy || !mappingId || !candidateText.trim()}
                onClick={onAdoptAndSave}
                title="核验候选摘要与版本锁后立即写入服务端"
                type="button"
              >
                <Check size={14} />
                采用并保存
              </button>
            </>
          ) : null}
        </div>
      </div>
    </ModalDialog>
  );
}
