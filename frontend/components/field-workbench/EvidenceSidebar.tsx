"use client";

import {
  ArrowUpRight,
  BookOpen,
  Check,
  Clock3,
  DatabaseZap,
  GitBranch,
  Link2,
  Plus,
  Search,
  Sparkles,
  Table2,
} from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { AsyncActionButton } from "@/components/feedback/AsyncActionButton";
import type { AsyncActionStatus } from "@/hooks/useAsyncAction";
import { FieldCandidateRecall } from "@/components/FieldCandidateRecall";
import { KnowledgeCitations } from "@/components/knowledge/KnowledgeCitations";
import { StatusPill } from "@/components/field-workbench/StatusPill";
import type {
  CandidateSourceRecommendation,
  ColumnProfileSnapshot,
  ColumnProfileTask,
  HybridKnowledgeItem,
  MappingEvidence,
  RegulatoryKnowledgeItem,
  ScenarioBusinessMapping,
  ScenarioReviewPackageView,
  ScenarioTechnicalLineage,
  TargetField,
} from "@/lib/api";
import { aiExecutionPresentation } from "@/lib/ai-execution-label.mjs";
import type { CalibrationStatusResult } from "@/lib/field-workbench-state.mjs";
import type { KnowledgeCitation } from "@/lib/knowledge-types";
import { knowledgeTypeLabel, lineageStatusLabel, statusLabel } from "@/lib/product-language";

export type SidebarTab = "evidence" | "search" | "sources";

export function EvidenceSidebar({
  activeSideTab,
  onChangeSideTab,
  activeTaskTab,
  field,
  scenarioId,
  business,
  lineage,
  reviewPackage,
  calibrationStatus,
  businessEvidences,
  technicalEvidences,
  canEditBusiness,
  canEditTechnical,
  busy,
  onOpenReader,
  onBindBusinessEvidence,
  onBindTechnicalEvidence,
  knowledge,
  ragKnowledge,
  groundedAnswer,
  rated,
  savingFeedback,
  onSearchKnowledge,
  onSearchRagKnowledge,
  onExplainField,
  onSubmitFeedback,
  recommendations,
  recommendationExecution,
  selectedRecommendationId,
  profileTask,
  profileHistory,
  profileActionStatus,
  onRecommend,
  onSelectCandidate,
  onProfileCandidate,
  onAdoptCandidate,
  onShowProfileHistory,
  onCandidatePrepared,
}: {
  activeSideTab: SidebarTab;
  onChangeSideTab: (tab: SidebarTab) => void;
  activeTaskTab: "business" | "technical" | "review";
  field: TargetField;
  scenarioId: number | null;
  business: ScenarioBusinessMapping | null;
  lineage: ScenarioTechnicalLineage | null;
  reviewPackage: ScenarioReviewPackageView | null;
  calibrationStatus: CalibrationStatusResult;
  businessEvidences: MappingEvidence[];
  technicalEvidences: MappingEvidence[];
  canEditBusiness: boolean;
  canEditTechnical: boolean;
  busy: boolean;
  onOpenReader: (doc: { title: string; subtitle: string; body: string }) => void;
  onBindBusinessEvidence: (text: string) => Promise<boolean>;
  onBindTechnicalEvidence: (text: string) => Promise<boolean>;
  knowledge: RegulatoryKnowledgeItem[];
  ragKnowledge: HybridKnowledgeItem[];
  groundedAnswer: Record<string, unknown> | null;
  rated: Record<number, string>;
  savingFeedback: boolean;
  onSearchKnowledge: () => void;
  onSearchRagKnowledge: (types?: string[]) => void;
  onExplainField: () => void;
  onSubmitFeedback: (targetId: number, rating: "correct" | "partially_correct" | "incorrect") => void;
  recommendations: CandidateSourceRecommendation[];
  recommendationExecution: Record<string, unknown> | null;
  selectedRecommendationId: number | null;
  profileTask: ColumnProfileTask;
  profileHistory: { columnId: number; items: ColumnProfileSnapshot[] } | null;
  profileActionStatus: AsyncActionStatus;
  onRecommend: () => void;
  onSelectCandidate: (item: CandidateSourceRecommendation) => void;
  onProfileCandidate: (item: CandidateSourceRecommendation) => void;
  onAdoptCandidate: (item: CandidateSourceRecommendation) => void;
  onShowProfileHistory: (item: CandidateSourceRecommendation) => void;
  onCandidatePrepared: (item: CandidateSourceRecommendation) => void;
}) {
  const [showBindForm, setShowBindForm] = useState(false);
  const [evidenceInput, setEvidenceInput] = useState("");
  const [datasourceFilter, setDatasourceFilter] = useState("");
  const [schemaFilter, setSchemaFilter] = useState("");

  const isTechContext = activeTaskTab === "technical";
  const currentEvidences = isTechContext ? technicalEvidences : businessEvidences;
  const canBindCurrent = isTechContext ? Boolean(lineage && canEditTechnical) : Boolean(business && canEditBusiness);
  const totalEvidenceCount = businessEvidences.length + technicalEvidences.length;
  const regOriginal = field.regulatory_original_definition || field.regulatory_description || "暂无监管原始口径";

  async function handleBindSubmit() {
    if (!evidenceInput.trim()) return;
    const ok = isTechContext
      ? await onBindTechnicalEvidence(evidenceInput.trim())
      : await onBindBusinessEvidence(evidenceInput.trim());
    if (ok) {
      setEvidenceInput("");
      setShowBindForm(false);
    }
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex shrink-0 border-b border-line px-2" role="tablist" aria-label="辅助核验工具">
        {([
          { key: "evidence", label: "核验依据", count: totalEvidenceCount },
          { key: "search", label: "检索问答", count: ragKnowledge.length + knowledge.length },
          { key: "sources", label: "来源推荐", count: recommendations.length },
        ] as const).map((item) => {
          const active = activeSideTab === item.key;
          return (
            <button
              aria-selected={active}
              className={`relative flex h-10 flex-1 items-center justify-center gap-1 whitespace-nowrap px-1.5 text-xs transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#7ca7ff] ${
                active
                  ? "font-semibold text-brand-600 after:absolute after:bottom-0 after:left-2 after:right-2 after:h-[2.5px] after:rounded-t after:bg-brand-600"
                  : "text-muted hover:text-ink"
              }`}
              key={item.key}
              onClick={() => onChangeSideTab(item.key)}
              role="tab"
              type="button"
            >
              <span>{item.label}</span>
              {item.count > 0 ? (
                <span className="rounded-full bg-[#f1f4fa] px-1.5 text-[10px] tabular-nums text-[#526580]">
                  {item.count}
                </span>
              ) : null}
            </button>
          );
        })}
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain p-4" data-testid="evidence-sidebar-body">
        {activeSideTab === "evidence" ? (
          <div className="space-y-4">
            <section>
              <div className="flex items-center justify-between gap-2">
                <h3 className="flex items-center gap-2 text-[14px] font-semibold text-ink">
                  <BookOpen aria-hidden className="text-[#486282]" size={15} />
                  监管原始口径
                </h3>
                <button
                  className="text-xs font-medium text-brand-600 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#7ca7ff] rounded px-1"
                  onClick={() =>
                    onOpenReader({
                      title: `${field.field_name} · 监管原文`,
                      subtitle: `${field.report_name || "监管报送表"} · ${field.field_code}`,
                      body: [
                        `【监管原始口径】\n${regOriginal}`,
                        field.regulatory_refined_definition ? `【监管定义细化】\n${field.regulatory_refined_definition}` : "",
                        field.east_definition ? `【EAST 同源映射】\n${field.east_definition}` : "",
                        field.internal_definition || field.field_definition
                          ? `【行内业务定义】\n${field.internal_definition || field.field_definition}`
                          : "",
                      ]
                        .filter(Boolean)
                        .join("\n\n"),
                    })
                  }
                  type="button"
                >
                  阅读全文
                </button>
              </div>
              <p className="mt-2 line-clamp-4 break-words text-[13px] leading-6 text-[#172c45]">
                {regOriginal}
              </p>
              {field.regulatory_refined_definition ? (
                <p className="mt-1.5 line-clamp-3 break-words text-xs leading-5 text-muted">
                  细化：{field.regulatory_refined_definition}
                </p>
              ) : null}
            </section>

            <section className="border-t border-line pt-3.5">
              <div className="flex items-center justify-between gap-2">
                <h3 className="flex items-center gap-1.5 text-[14px] font-semibold text-ink">
                  <Link2 aria-hidden className="text-[#486282]" size={15} />
                  {isTechContext ? "技术溯源依据" : "业务口径依据"}
                  <span className="rounded-full bg-[#f1f4fa] px-1.5 text-[11px] font-normal tabular-nums text-[#526580]">
                    {currentEvidences.length}
                  </span>
                </h3>
                {canBindCurrent ? (
                  <button
                    className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs font-medium text-brand-600 hover:bg-brand-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#7ca7ff]"
                    onClick={() => setShowBindForm((v) => !v)}
                    type="button"
                  >
                    <Plus size={13} />
                    绑定证据
                  </button>
                ) : null}
              </div>

              {showBindForm && canBindCurrent ? (
                <div className="mt-2.5 rounded-lg border border-[#c5d9ff] bg-[#f7faff] p-2.5">
                  <label className="block text-xs font-medium text-muted" htmlFor="sidebar-evidence-input">
                    人工证据说明（脱敏）
                  </label>
                  <textarea
                    className="control mt-1 min-h-20 text-xs leading-5"
                    id="sidebar-evidence-input"
                    onChange={(event) => setEvidenceInput(event.target.value)}
                    placeholder={isTechContext ? "填写脱敏的来源依据、访谈结论或待核实说明" : "填写脱敏的业务访谈结论或监管答疑依据"}
                    value={evidenceInput}
                  />
                  <div className="mt-2 flex justify-end gap-2">
                    <button className="button-ghost min-h-7 px-2 text-xs" onClick={() => setShowBindForm(false)} type="button">
                      取消
                    </button>
                    <button
                      className="button-primary min-h-7 px-2.5 text-xs"
                      disabled={!evidenceInput.trim() || busy}
                      onClick={() => void handleBindSubmit()}
                      type="button"
                    >
                      确认绑定
                    </button>
                  </div>
                </div>
              ) : null}

              <div className="mt-2 space-y-2">
                {currentEvidences.length ? (
                  currentEvidences.map((item) => (
                    <button
                      className="block w-full rounded-[8px] border border-[#d5deeb] bg-white p-2.5 text-left transition hover:border-[#b3c7ec] hover:bg-[#f2f6ff] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#7ca7ff]"
                      key={item.id}
                      onClick={() =>
                        onOpenReader({
                          title: item.source_name || "核验依据详情",
                          subtitle: item.location_text || item.evidence_type,
                          body: item.quoted_content || item.evidence_summary || "暂无摘录正文",
                        })
                      }
                      type="button"
                    >
                      <span className="flex items-center justify-between gap-2 text-[13px] font-medium text-ink">
                        <span className="truncate">{item.source_name}</span>
                        <ArrowUpRight aria-hidden className="shrink-0 text-[#55759e]" size={14} />
                      </span>
                      <span className="mt-1 block truncate text-xs text-muted">
                        {item.location_text || item.evidence_summary || item.quoted_content || "-"}
                      </span>
                    </button>
                  ))
                ) : (
                  <p className="rounded-lg border border-dashed border-line bg-mist/60 px-3 py-3 text-xs text-muted">
                    当前{isTechContext ? "技术溯源" : "业务口径"}尚未绑定人工或条文依据。
                  </p>
                )}
              </div>
            </section>

            <section className="border-t border-line pt-3.5">
              <h3 className="flex items-center gap-2 text-[14px] font-semibold text-ink">
                <Table2 aria-hidden className="text-[#486282]" size={15} />
                字段属性
              </h3>
              <dl className="mt-2.5 grid grid-cols-[78px_minmax(0,1fr)] gap-y-2 text-[13px]">
                <dt className="text-muted">目标表</dt>
                <dd className="break-words font-mono text-xs text-ink">{field.report_name || "-"}</dd>
                <dt className="text-muted">数据类型</dt>
                <dd className="break-words font-mono text-xs text-ink">{field.data_format || field.field_type || "待确认"}</dd>
                <dt className="text-muted">数据分类</dt>
                <dd className="break-words text-ink">{field.data_category || "未分类"}</dd>
                <dt className="text-muted">EAST 映射</dt>
                <dd className="break-words font-mono text-xs text-ink">{field.east_definition || "-"}</dd>
                <dt className="text-muted">行内定义</dt>
                <dd className="break-words text-xs leading-5 text-ink">{field.internal_definition || field.field_definition || "-"}</dd>
              </dl>
            </section>

            <section className="border-t border-line pt-3.5">
              <h3 className="flex items-center gap-2 text-[14px] font-semibold text-ink">
                <GitBranch aria-hidden className="text-[#486282]" size={15} />
                审核与血缘进度
              </h3>
              <div className="mt-2 flex items-center justify-between gap-2">
                <StatusPill status={calibrationStatus.code} />
                <span className="truncate text-xs text-muted">
                  {reviewPackage
                    ? `${statusLabel(reviewPackage.status)} · v${reviewPackage.current_version_no}`
                    : "尚未提交审核"}
                </span>
              </div>
              <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
                <span>血缘：{lineage ? lineageStatusLabel(lineage.lineage_status) : lineageStatusLabel("not_linked")}</span>
                <Link className="font-medium text-brand-600 hover:underline" href={`/lineage/fields/${field.id}`}>
                  查看上下游血缘 →
                </Link>
              </div>
            </section>
          </div>
        ) : null}

        {activeSideTab === "search" ? (
          <div className="space-y-3.5">
            <div className="grid grid-cols-2 gap-2">
              <button className="button-secondary min-h-8 px-2 text-xs" onClick={() => onSearchRagKnowledge(["regulatory_qa"])} type="button">
                <Search size={13} />
                检索监管答疑
              </button>
              <button className="button-secondary min-h-8 px-2 text-xs" onClick={() => onSearchRagKnowledge(["historical_mapping", "historical_traceability"])} type="button">
                <Search size={13} />
                检索历史口径
              </button>
              <button className="button-secondary min-h-8 px-2 text-xs" onClick={onSearchKnowledge} type="button">
                <Search size={13} />
                检索历史知识
              </button>
              <button className="button-secondary min-h-8 px-2 text-xs" onClick={onExplainField} type="button">
                <Sparkles size={13} />
                解释字段含义
              </button>
            </div>

            {groundedAnswer ? (
              <div className="rounded-lg border border-[#c5d9ff] bg-[#f7faff] p-3 text-xs">
                <h4 className="font-semibold text-ink">字段解释与引用</h4>
                <p className="mt-1.5 whitespace-pre-wrap break-words leading-5 text-ink">
                  {String(groundedAnswer.answer || "结论待确认。")}
                </p>
                {Array.isArray(groundedAnswer.citations) ? (
                  <div className="mt-2">
                    <KnowledgeCitations items={groundedAnswer.citations as KnowledgeCitation[]} projectId={field.project_id} />
                  </div>
                ) : null}
                {Array.isArray(groundedAnswer.open_questions) && groundedAnswer.open_questions.length ? (
                  <ul className="mt-2 list-inside list-disc space-y-1 text-[#784300]">
                    {groundedAnswer.open_questions.map((q, i) => (
                      <li key={i}>{String(q)}</li>
                    ))}
                  </ul>
                ) : null}
              </div>
            ) : null}

            {ragKnowledge.length ? (
              <div className="space-y-2.5">
                <h4 className="text-xs font-semibold text-muted">带出处检索结果（{ragKnowledge.length}）</h4>
                {ragKnowledge.map((item) => (
                  <article className="rounded-lg border border-line bg-white p-2.5 text-xs" key={item.knowledge_unit_id}>
                    <div className="flex items-start justify-between gap-2">
                      <strong className="break-words text-ink">{item.title || knowledgeTypeLabel(item.knowledge_type)}</strong>
                      <span className="shrink-0 font-semibold tabular-nums text-brand-600">{Math.round(item.rerank_score * 100)}%</span>
                    </div>
                    <p className="mt-1.5 whitespace-pre-wrap break-words leading-5 text-slate-600">{item.content}</p>
                    <div className="mt-1.5">
                      <KnowledgeCitations items={[item]} projectId={field.project_id} />
                    </div>
                    <p className="mt-1 break-all text-[11px] text-muted">
                      {item.source_file_name} / {item.source_sheet_name || "-"} / {item.source_cell_range || (item.source_page_no ? `第 ${item.source_page_no} 页` : "-")}
                    </p>
                    {rated[item.knowledge_unit_id] ? (
                      <p className="mt-2 text-xs font-medium text-[#14634c]">已反馈 · {rated[item.knowledge_unit_id]}</p>
                    ) : (
                      <fieldset className="mt-2 flex flex-wrap gap-1.5" disabled={savingFeedback}>
                        <button className="button-secondary min-h-7 px-2 text-[11px]" onClick={() => onSubmitFeedback(item.knowledge_unit_id, "correct")} type="button">正确</button>
                        <button className="button-secondary min-h-7 px-2 text-[11px]" onClick={() => onSubmitFeedback(item.knowledge_unit_id, "partially_correct")} type="button">部分正确</button>
                        <button className="button-danger min-h-7 px-2 text-[11px]" onClick={() => onSubmitFeedback(item.knowledge_unit_id, "incorrect")} type="button">错误</button>
                      </fieldset>
                    )}
                  </article>
                ))}
              </div>
            ) : null}

            {knowledge.length ? (
              <div className="space-y-2">
                <h4 className="text-xs font-semibold text-muted">历史结构化知识（{knowledge.length}）</h4>
                {knowledge.map((item) => (
                  <article className="rounded-lg border border-line bg-white p-2.5 text-xs" key={item.id}>
                    <strong className="text-ink">{knowledgeTypeLabel(item.knowledge_type)}</strong>
                    <p className="mt-1 break-words text-slate-600">{item.business_explanation || "-"}</p>
                    <p className="mt-1 break-all text-[11px] text-muted">
                      {item.source_document_name} / {item.source_sheet_name} / {item.source_cell_range}
                    </p>
                  </article>
                ))}
              </div>
            ) : null}

            {!groundedAnswer && !ragKnowledge.length && !knowledge.length ? (
              <p className="rounded-lg border border-dashed border-line bg-mist/60 px-3 py-6 text-center text-xs text-muted">
                点击上方按钮按需检索监管答疑、历史口径或生成带引用的字段解释，不会打断当前编辑位置。
              </p>
            ) : null}
          </div>
        ) : null}

        {activeSideTab === "sources" ? (
          <div className="space-y-3.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <button className="button-secondary min-h-8 flex-1 text-xs" onClick={onRecommend} type="button">
                <DatabaseZap size={14} />
                推荐来源字段 / 搜索数据目录
              </button>
            </div>

            {recommendations.length ? (
              <div className="space-y-2.5">
                <div className="flex items-center justify-between gap-2 text-xs">
                  <span className="font-semibold text-ink">候选来源（{recommendations.length}）</span>
                  <span className="rounded bg-slate-100 px-2 py-0.5 text-[10px] text-slate-700">
                    {aiExecutionPresentation(recommendationExecution).label}
                  </span>
                </div>
                <div className="grid grid-cols-2 gap-1.5">
                  <select aria-label="按数据源筛选" className="control py-1 text-xs" onChange={(e) => setDatasourceFilter(e.target.value)} value={datasourceFilter}>
                    <option value="">全部数据源</option>
                    {Array.from(new Set(recommendations.map((item) => item.recommended_source_system || ""))).filter(Boolean).map((value) => (
                      <option key={value}>{value}</option>
                    ))}
                  </select>
                  <select aria-label="按模式筛选" className="control py-1 text-xs" onChange={(e) => setSchemaFilter(e.target.value)} value={schemaFilter}>
                    <option value="">全部模式</option>
                    {Array.from(new Set(recommendations.map((item) => item.recommended_schema_name || ""))).filter(Boolean).map((value) => (
                      <option key={value}>{value}</option>
                    ))}
                  </select>
                </div>

                {recommendations
                  .filter((item) => (!datasourceFilter || item.recommended_source_system === datasourceFilter) && (!schemaFilter || item.recommended_schema_name === schemaFilter))
                  .map((item) => (
                    <article className="rounded-lg border border-line bg-white p-2.5 text-xs" key={item.id}>
                      <div className="flex items-start justify-between gap-2">
                        <strong className="break-all text-ink">
                          {item.recommended_source_system} / {item.recommended_database_name || "-"} / {item.recommended_schema_name}.{item.recommended_table_name}.{item.recommended_field_name}
                        </strong>
                        <span className="shrink-0 font-semibold tabular-nums text-brand-600">{Math.round(item.score * 100)}%</span>
                      </div>
                      <p className="mt-1 text-[11px] text-muted">
                        {item.data_type || "类型待确认"} · {item.nullable === false ? "非空" : "可空或未知"} · 探查：{item.profile_status || "未探查"}
                      </p>
                      <p className="mt-1 break-words text-slate-600">{item.recommend_reason}</p>
                      {item.citation_summary_json?.length ? (
                        <div className="mt-1.5 rounded border border-line bg-mist/60 p-1.5">
                          <KnowledgeCitations items={item.citation_summary_json} projectId={field.project_id} />
                        </div>
                      ) : null}
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        <button className="button-secondary min-h-7 px-2 text-[11px]" disabled={busy || !canEditTechnical} onClick={() => onSelectCandidate(item)} type="button">
                          <Check size={12} />选择候选
                        </button>
                        {item.catalog_column_id ? (
                          <button className="button-secondary min-h-7 px-2 text-[11px]" onClick={() => onShowProfileHistory(item)} type="button">
                            <Clock3 size={12} />探查历史
                          </button>
                        ) : null}
                        {item.catalog_column_id ? (
                          <AsyncActionButton
                            actionStatus={profileActionStatus}
                            className="button-secondary min-h-7 px-2 text-[11px]"
                            disabled={!canEditTechnical || selectedRecommendationId !== item.id}
                            disabledReason={!canEditTechnical ? "缺少技术编辑权限" : selectedRecommendationId !== item.id ? "请先选择该候选字段" : undefined}
                            onClick={() => onProfileCandidate(item)}
                          >
                            <DatabaseZap size={12} />安全探查
                          </AsyncActionButton>
                        ) : null}
                        {item.catalog_column_id ? (
                          <button
                            className="button-primary min-h-7 px-2 text-[11px]"
                            disabled={
                              busy ||
                              !canEditTechnical ||
                              selectedRecommendationId !== item.id ||
                              !profileTask ||
                              profileTask.catalog_column_id !== item.catalog_column_id ||
                              !["completed", "partially_completed"].includes(profileTask.status) ||
                              profileTask.profile_result_json.total_count == null
                            }
                            onClick={() => onAdoptCandidate(item)}
                            type="button"
                          >
                            <Check size={12} />采用为技术来源
                          </button>
                        ) : null}
                      </div>
                      {profileTask?.catalog_column_id === item.catalog_column_id ? (
                        <pre className="mt-2 max-h-36 overflow-auto rounded border border-line bg-mist/60 p-2 text-[11px]">
                          {JSON.stringify(profileTask.profile_result_json, null, 2)}
                        </pre>
                      ) : null}
                      {profileHistory && profileHistory.columnId === item.catalog_column_id ? (
                        <div className="mt-2 rounded border border-line bg-mist/60 p-2 text-[11px]">
                          {profileHistory.items.length
                            ? profileHistory.items.map((snapshot) => (
                                <div key={snapshot.id}>
                                  {new Date(snapshot.profile_date).toLocaleString()} · total {snapshot.total_count ?? "-"} · null {snapshot.null_rate ?? "-"}
                                </div>
                              ))
                            : "暂无探查历史"}
                        </div>
                      ) : null}
                    </article>
                  ))}
              </div>
            ) : null}

            <div className="border-t border-line pt-3">
              <FieldCandidateRecall
                fieldId={field.id}
                key={`${field.project_id}:${field.id}:${scenarioId}`}
                onPrepared={onCandidatePrepared}
                projectId={field.project_id}
                scenarioId={scenarioId}
              />
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
}
