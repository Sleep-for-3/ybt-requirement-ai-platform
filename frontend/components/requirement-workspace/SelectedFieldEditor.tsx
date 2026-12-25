"use client";

import { FieldTraceSummary } from "@/components/requirement-workspace/FieldTraceSummary";
import { Check, RefreshCw, Save, ShieldAlert } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import type { FieldWorkspaceRecord, SaveState } from "@/components/requirement-workspace/types";
import { apiPut } from "@/lib/api";
import { MappingGenerationProvenance } from "@/components/MappingGenerationProvenance";
import {
  buildWorkspaceSavePlan,
  summarizeJointSaveOutcomes
} from "@/lib/scenario-edit-guard.mjs";
import { isMappingLocked, mappingStatusLabel, mappingStatusTone } from "@/lib/workspace-view-model.mjs";
import { describeError } from "@/lib/user-message.mjs";

type ConflictItem = {
  side: "business" | "technical";
  label: string;
  code: string;
  message: string;
  serverFinalContent: string;
  serverAiDraft: string;
  localSnapshot: { final_content?: string; ai_generated_content?: string };
};

export function SelectedFieldEditor({
  record,
  detailReady,
  adoptConflict,
  onClearAdoptConflict,
  onAdoptBusiness,
  onAdoptTechnical,
  onDirtyChange,
  onError,
  onNotice,
  onSaved
}: {
  record: FieldWorkspaceRecord;
  detailReady: boolean;
  adoptConflict?: ConflictItem | null;
  onClearAdoptConflict?: () => void;
  onAdoptBusiness: () => void;
  onAdoptTechnical: () => void;
  onDirtyChange: (dirty: boolean) => void;
  onError: (message: string) => void;
  onNotice: (message: string) => void;
  onSaved: () => void;
}) {
  const initialBusinessFinal = record.business?.final_content || "";
  const initialTechnicalFinal = record.lineage?.final_content || "";
  const [businessFinal, setBusinessFinal] = useState(initialBusinessFinal);
  const [technicalFinal, setTechnicalFinal] = useState(initialTechnicalFinal);
  const [saveState, setSaveState] = useState<SaveState>("idle");
  const [saveConflicts, setSaveConflicts] = useState<ConflictItem[]>([]);
  const saveStateRef = useRef(saveState);
  saveStateRef.current = saveState;
  const businessLocked = isMappingLocked(record.business?.business_confirm_status);
  const technicalLocked = isMappingLocked(record.lineage?.tech_confirm_status);

  useEffect(() => {
    if (saveStateRef.current === "dirty" || saveStateRef.current === "saving" || saveStateRef.current === "error") return;
    setBusinessFinal(initialBusinessFinal);
    setTechnicalFinal(initialTechnicalFinal);
  }, [initialBusinessFinal, initialTechnicalFinal]);

  useEffect(() => {
    setSaveConflicts([]);
  }, [record.field.id, record.business?.id, record.lineage?.id]);

  useEffect(() => {
    const beforeUnload = (event: BeforeUnloadEvent) => {
      if (saveState !== "dirty") return;
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", beforeUnload);
    return () => window.removeEventListener("beforeunload", beforeUnload);
  }, [saveState]);

  function updateDirtyState(nextBusinessFinal: string, nextTechnicalFinal: string) {
    const dirty = nextBusinessFinal !== initialBusinessFinal || nextTechnicalFinal !== initialTechnicalFinal;
    setSaveState(dirty ? "dirty" : "idle");
    onDirtyChange(dirty);
  }

  async function save() {
    if (!detailReady) {
      onError("当前字段完整口径仍在加载，请稍后再保存。");
      return;
    }
    if ((businessLocked || !record.business) && (technicalLocked || !record.lineage)) {
      onError("当前内容已进入确认或审核流程，不能在工作台直接修改。请进入字段场景审核任务处理。");
      return;
    }
    const plan = buildWorkspaceSavePlan({
      record,
      businessFinal,
      technicalFinal,
      businessLocked,
      technicalLocked,
    });
    if (!plan.length) {
      onNotice("当前没有改动需要保存。");
      return;
    }

    setSaveState("saving");
    setSaveConflicts([]);
    onClearAdoptConflict?.();
    onError("");
    try {
      const settled = await Promise.allSettled(
        plan.map((step) => apiPut(step.path, step.payload))
      );
      const summary = summarizeJointSaveOutcomes(plan, settled);

      if (summary.allSucceeded) {
        setSaveState("saved");
        onDirtyChange(false);
        const savedLabels = summary.succeeded.map((item) => item.label).join("、");
        onNotice(`${savedLabels}人工最终内容已保存。AI 草稿仍独立保留。`);
        onSaved();
        return;
      }

      if (summary.conflicts.length) {
        setSaveConflicts(summary.conflicts as ConflictItem[]);
      }

      const okLabels = summary.succeeded.map((item) => item.label).join("、");
      const failParts = summary.failed.map((item) =>
        `${item.label}：${item.conflict ? item.conflict.message : describeError(item.error, "保存失败")}`
      );
      setSaveState("error");
      onDirtyChange(true);
      if (summary.partialSuccess) {
        onNotice(`${okLabels}已保存；其余分栏未覆盖服务端内容，本地输入仍保留。`);
        onError(`联合保存部分完成——已保存：${okLabels}；未完成：${failParts.join("；")}`);
        onSaved();
      } else {
        onError(`${failParts.join("；")}（本地输入已保留，未覆盖其他窗口修改。）`);
      }
    } catch (cause) {
      setSaveState("error");
      onDirtyChange(true);
      onError(describeError(cause, "保存失败，当前输入仍保留在页面中。"));
    }
  }

  const allConflicts: ConflictItem[] = [
    ...saveConflicts,
    ...(adoptConflict ? [adoptConflict] : []),
  ];

  return (
    <section aria-label="当前字段编辑器" className="rounded-lg border border-line bg-slate-50/70 p-3">
      <div className="mb-3 flex items-center justify-between gap-3">
        <div><h3 className="text-xs font-semibold text-ink">AI 草稿与人工最终口径</h3><p className="mt-1 text-[10px] text-slate-500">仅提交本次改动分栏并校验记录版本，不覆盖另一窗口的并发修改。</p></div>
        <SaveStateText state={saveState} />
      </div>
      {allConflicts.length ? (
        <div className="mb-3 space-y-2 rounded-lg border border-amber-300 bg-amber-50 p-3 text-xs text-amber-950" role="alert">
          <div className="flex items-center justify-between gap-2">
            <strong className="flex items-center gap-1.5"><ShieldAlert size={14} />检测到并发版本或候选变化（本地输入已保留，审核状态未改变）</strong>
            <button
              className="button-secondary h-7 px-2 text-[11px]"
              onClick={() => {
                setSaveConflicts([]);
                onClearAdoptConflict?.();
                setSaveState("idle");
                onDirtyChange(false);
                onSaved();
              }}
              type="button"
            >
              <RefreshCw size={12} />刷新采用最新服务端版本
            </button>
          </div>
          {allConflicts.map((item, idx) => (
            <div className="rounded border border-amber-200 bg-white p-2" key={`${item.side}-${item.code}-${idx}`}>
              <p className="font-semibold text-ink">{item.label}：{item.message}</p>
              <div className="mt-2 grid gap-2 md:grid-cols-2">
                <div>
                  <p className="text-[10px] font-semibold text-slate-500">
                    {item.code === "mapping_draft_changed" ? "当前窗口看到的系统候选" : "当前窗口未保存输入"}
                  </p>
                  <pre className="mt-1 whitespace-pre-wrap break-words rounded bg-slate-50 p-2 text-[11px] text-slate-700">
                    {item.code === "mapping_draft_changed"
                      ? (item.localSnapshot.ai_generated_content || "（空）")
                      : (item.localSnapshot.final_content || "（空）")}
                  </pre>
                </div>
                <div>
                  <p className="text-[10px] font-semibold text-slate-500">
                    {item.code === "mapping_draft_changed" ? "服务端最新系统候选 / 当前人工稿" : "服务端最新人工最终内容"}
                  </p>
                  <pre className="mt-1 whitespace-pre-wrap break-words rounded bg-amber-50/70 p-2 text-[11px] text-slate-800">
                    {item.code === "mapping_draft_changed"
                      ? `最新候选：\n${item.serverAiDraft || "（空）"}\n\n当前人工稿：\n${item.serverFinalContent || "（空）"}`
                      : (item.serverFinalContent || "（空）")}
                  </pre>
                </div>
              </div>
            </div>
          ))}
        </div>
      ) : null}
      <div className="grid gap-3 lg:grid-cols-2">
        <MappingEditor
          aiDraft={record.business?.ai_generated_content || ""}
          finalContent={businessFinal}
          label="业务口径"
          locked={businessLocked}
          onAdopt={onAdoptBusiness}
          onChange={(value) => {
            setBusinessFinal(value);
            updateDirtyState(value, technicalFinal);
          }}
          status={record.business?.business_confirm_status || "未维护"}
        />
        <MappingEditor
          aiDraft={record.lineage?.ai_generated_content || ""}
          finalContent={technicalFinal}
          label="技术溯源"
          locked={technicalLocked}
          onAdopt={onAdoptTechnical}
          onChange={(value) => {
            setTechnicalFinal(value);
            updateDirtyState(businessFinal, value);
          }}
          status={record.lineage?.tech_confirm_status || "未维护"}
        />
      </div>
      {detailReady && <div className="mt-3 grid gap-3 lg:grid-cols-2">
        {record.business && <div><p className="mb-1 text-xs font-semibold">业务草稿来源</p><MappingGenerationProvenance mappingType="scenario_business" mappingId={record.business.id} draftText={record.business.ai_generated_content}/></div>}
        {record.lineage && <div><p className="mb-1 text-xs font-semibold">技术草稿来源</p><MappingGenerationProvenance mappingType="scenario_technical" mappingId={record.lineage.id} draftText={record.lineage.ai_generated_content}/></div>}
      </div>}
      <FieldTraceSummary record={record} />
      <div className="mt-3 flex justify-end">
        <button className="button-primary" disabled={saveState === "saving" || (businessLocked && technicalLocked) || (!record.business && !record.lineage)} onClick={() => void save()} type="button"><Save size={15} />保存人工最终内容</button>
      </div>
    </section>
  );
}


function MappingEditor({ label, status, aiDraft, finalContent, locked, onAdopt, onChange }: { label: string; status: string; aiDraft: string; finalContent: string; locked: boolean; onAdopt: () => void; onChange: (value: string) => void }) {
  return <div className="rounded-lg border border-line bg-white p-3"><div className="flex items-center gap-2"><strong className="text-xs text-ink">{label}</strong><StatusBadge tone={mappingStatusTone(status)} value={mappingStatusLabel(status)} />{locked ? <span className="ml-auto flex items-center gap-1 text-[10px] text-gold-700"><ShieldAlert size={13} />治理态保护</span> : null}</div><label className="mt-3 block text-[10px] font-semibold text-slate-500">系统候选（只读，来源以运行标签为准）</label><textarea className="control mt-1 min-h-24 resize-y bg-pine-50/40 text-xs leading-5" readOnly value={aiDraft} placeholder="尚未生成系统候选" /><button className="button-secondary mt-2 h-8 text-xs" disabled={!aiDraft || locked} onClick={onAdopt} type="button"><Check size={14} />采用系统候选</button><label className="mt-3 block text-[10px] font-semibold text-slate-500">人工最终内容</label><textarea className="control mt-1 min-h-28 resize-y text-xs leading-5" disabled={locked} onChange={(event) => onChange(event.target.value)} value={finalContent} placeholder="输入经人工校核的最终内容" /></div>;
}

function StatusBadge({ tone, value }: { tone: string; value: string }) {
  const className = tone === "success" ? "badge-success" : tone === "danger" ? "badge-danger" : tone === "warning" ? "badge-warning" : tone === "info" ? "badge-info" : "badge-neutral";
  return <span className={`${className} whitespace-normal text-center text-[9px]`}>{value}</span>;
}

function SaveStateText({ state }: { state: SaveState }) {
  const copy = state === "saving" ? "保存中…" : state === "dirty" ? "有未保存修改" : state === "saved" ? "已保存" : state === "error" ? "保存失败，人工内容未丢失" : "当前内容与服务器一致";
  const tone = state === "error" ? "text-coral-700" : state === "dirty" ? "text-gold-700" : state === "saved" ? "text-pine-700" : "text-slate-500";
  return <span className={`flex items-center gap-1.5 text-xs ${tone}`}>{state === "saved" ? <Check size={14} /> : state === "error" ? <ShieldAlert size={14} /> : <Save size={14} />}{copy}</span>;
}
