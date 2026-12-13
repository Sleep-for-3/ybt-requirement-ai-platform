"use client";

import { FlaskConical, Play } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState, useCallback } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { statusLabel } from "@/lib/product-language";

import { useProjectWorkspace } from "@/components/ProjectContext";
import { EvaluationCaseForm } from "@/components/EvaluationCaseForm";
import { ModalDialog } from "@/components/feedback/ModalDialog";
import { useProjectPermissions } from "@/lib/project-permissions";
import { WorkspaceHeader } from "@/components/WorkspaceHeader";
import { AsyncActionButton } from "@/components/feedback/AsyncActionButton";
import { useAsyncAction } from "@/hooks/useAsyncAction";
import { apiGet, apiPost } from "@/lib/api";
import { detailHrefWithReturnTo } from "@/lib/navigation-contract.mjs";

type EvaluationCase = {
  source_feedback_id?: number;
  id?: number;
  case_name?: string | null;
  case_type?: string | null;
  query_text?: string | null;
  expected_source_system?: string | null;
  expected_table_name?: string | null;
  expected_field_name?: string | null;
  expected_answer_keywords_json?: string[] | null;
  enabled?: boolean;
};

type FeedbackItem = {
  id: number;
  feedback_type?: string | null;
  target_type?: string | null;
  target_id?: number | null;
  rating?: string | null;
  comment?: string | null;
  execution_kind?: string | null;
  output_hash?: string | null;
};

export default function Page() {
  const { projectId } = useProjectWorkspace();
  const router = useRouter();
  const canManage = useProjectPermissions(projectId).can("knowledge.manage");
  const [creating, setCreating] = useState(false);
  const closeForm = useCallback(() => setCreating(false), []);
  const [filter, setFilter] = useState("");
  const [feedbackLimit, setFeedbackLimit] = useState(20);
  const caseQuery = useQuery({
    queryKey: ["evaluation-cases", projectId], enabled: Boolean(projectId), staleTime: 0,
    queryFn: ({signal}) => apiGet<EvaluationCase[]>(`/projects/${projectId}/evaluations/cases`, {signal})
  });
  const feedbackQuery = useQuery({
    queryKey: ["evaluation-feedback", projectId], enabled: Boolean(projectId), staleTime: 0,
    queryFn: ({signal}) => apiGet<FeedbackItem[]>(`/projects/${projectId}/feedback`, {signal})
  });
  const history = useQuery({
    queryKey: ["evaluation-history", projectId], enabled: Boolean(projectId), staleTime: 0,
    queryFn: ({signal}) => apiGet<Array<{id:number; run_name:string; status:string; created_at:string}>>(`/projects/${projectId}/evaluations/runs`, {signal}),
    refetchInterval: query => !query.state.error && query.state.data?.some(item => ["pending","running"].includes(item.status)) ? 8000 : false
  });
  const cases = caseQuery.data || [];
  const converted = new Set(cases.map(item => item.source_feedback_id));
  const feedback = (feedbackQuery.data || []).filter(item => !converted.has(item.id));
  const visible = cases.filter(item => [item.case_name,item.query_text,item.expected_field_name].some(value => value?.toLowerCase().includes(filter.trim().toLowerCase())));
  const [retrievalMode, setRetrievalMode] = useState("hybrid");
  const [convertingId, setConvertingId] = useState<number | null>(null);
  const [message, setMessage] = useState("");
  const runAction = useAsyncAction<{ id: number }>({ successMessage: "评测任务已创建" });

  const enabledCount = cases.filter((item) => item?.enabled).length;
  const typeCount = new Set(cases.map((item) => item?.case_type).filter(Boolean)).size;

  async function runAll() {
    if (!projectId || !enabledCount) return;
    const run = await runAction.run(() => apiPost<{ id: number }>(`/projects/${projectId}/evaluations/runs`, {
      run_name: `${retrievalMode}-${Date.now()}`,
      retrieval_config_json: { retrieval_mode: retrievalMode, top_k: 10 }
    }));
    if (run) router.push(detailHrefWithReturnTo(`/evaluations/${run.id}`, "/evaluations", window.location.search.slice(1)));
  }

  async function convertFeedback(feedbackId: number) {
    if (!projectId) return;
    setConvertingId(feedbackId);
    setMessage("");
    try {
      await apiPost(`/projects/${projectId}/feedback/${feedbackId}/evaluation-case`, {});
      setMessage("反馈已转为回归样例");
      await Promise.all([caseQuery.refetch(), feedbackQuery.refetch()]);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "转换失败");
    } finally {
      setConvertingId(null);
    }
  }

  return (
    <main>
      <WorkspaceHeader title="生成与检索评测" meta="查看回归案例，比较知识检索和回答质量" actions={canManage && projectId ? <button type="button" className="button-primary" onClick={() => setCreating(true)}>新建案例</button> : null} />
      {projectId && canManage && <ModalDialog open={creating} onClose={closeForm} title="新建评测案例" description="保存后加入当前项目下一次评测。">
        <EvaluationCaseForm projectId={projectId} onCreated={() => {
          closeForm();
          setMessage("评测案例已创建");
          setFilter("");
          void caseQuery.refetch();
        }}/>
      </ModalDialog>}
      <div className="mx-auto max-w-5xl space-y-4 p-4 lg:p-6">
        {!projectId ? <p className="empty-state">请选择项目后查看评测。</p> :
          caseQuery.isLoading ? <p role="status">正在加载案例…</p> :
          caseQuery.isError ? <p role="alert">评测案例加载失败。<button className="button-secondary" onClick={() => void caseQuery.refetch()}>重试</button></p> : <>
        {message ? <p className="rounded-lg border border-line bg-white px-3 py-2 text-sm text-slate-600">{message}</p> : null}
        <div className="grid gap-3 sm:grid-cols-3">
          <div className="stat-card">
            <div className="stat-label">案例总数</div>
            <div className="stat-value">{cases.length}</div>
          </div>
          <div className="stat-card">
            <div className="stat-label">已启用案例</div>
            <div className="stat-value">{enabledCount}</div>
          </div>
          <div className="stat-card">
            <div className="stat-label">案例类型</div>
            <div className="stat-value">{typeCount}</div>
          </div>
        </div>

        <section className="panel">
          <h2 className="panel-header font-semibold">最近评测</h2>
          {history.isError ? <p className="p-4 text-sm" role="alert">历史记录读取失败。<button className="underline" onClick={() => void history.refetch()}>重试</button></p>
            : history.isLoading ? <p className="p-4 text-sm">正在加载…</p> : history.data?.length ?
            <div className="max-h-56 divide-y divide-line overflow-auto">{history.data.map(run =>
              <Link className="flex flex-wrap items-center gap-3 px-5 py-3 text-sm hover:bg-mist" key={run.id} href={`/evaluations/${run.id}?projectId=${projectId}`}>
                <span className="min-w-0 flex-1 truncate font-medium">{run.run_name}</span>
                <span className="text-xs text-slate-500">{new Date(run.created_at).toLocaleString("zh-CN")}</span>
                <span className="badge-neutral">{statusLabel(run.status)}</span>
              </Link>)}</div> : <p className="p-4 text-sm text-slate-500">暂无运行记录</p>}
        </section>
        <section className="panel">
          <div className="panel-header flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <h2 className="text-[15px] font-semibold text-ink">评测案例</h2>
              <span className="badge-neutral">{cases.length} 条</span>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <select aria-label="检索模式" className="control min-w-36" onChange={(event) => setRetrievalMode(event.target.value)} value={retrievalMode}>
                <option value="keyword_only">仅关键词基线</option>
                <option value="vector_only">仅正式向量</option>
                <option value="hybrid">正式混合检索</option>
              </select>
              <AsyncActionButton disabled={!enabledCount || !canManage} disabledReason={!canManage ? "需要知识管理权限" : !enabledCount ? "暂无启用案例" : undefined} actionStatus={runAction.status} className="button-primary" loadingText="正在创建评测…" onClick={() => void runAll()}>
                <Play size={15} />运行全部已启用案例
              </AsyncActionButton>
            </div>
          </div>
          <div className="p-3"><input type="search" className="control max-w-sm" placeholder="搜索案例、问题或目标字段" aria-label="搜索案例" value={filter} onChange={event => setFilter(event.target.value)}/></div>
          {visible.length ? (
            <div className="overflow-x-auto">
              <div className="min-w-[780px]">
                <div className="grid-head grid grid-cols-[minmax(0,1.3fr)_110px_minmax(0,1.7fr)_minmax(0,1.2fr)_96px] gap-3">
                  <span>案例名称</span>
                  <span>类型</span>
                  <span>查询语句</span>
                  <span>期望命中</span>
                  <span>状态</span>
                </div>
                {visible.map((item, index) => {
                  const expectation = [item?.expected_source_system, item?.expected_table_name, item?.expected_field_name]
                    .filter(Boolean)
                    .join(" / ");
                  const keywordCount = item?.expected_answer_keywords_json?.length ?? 0;
                  return (
                    <div
                      className="grid-row grid grid-cols-[minmax(0,1.3fr)_110px_minmax(0,1.7fr)_minmax(0,1.2fr)_96px] items-center gap-3"
                      key={item?.id ?? index}
                    >
                      <div className="min-w-0">
                        <p className="truncate font-medium text-ink">{item?.case_name || `案例 #${item?.id ?? index + 1}`}</p>
                      </div>
                      <div>
                        {item?.case_type ? <span className="badge-neutral">{item.case_type}</span> : <span className="text-slate-400">—</span>}
                      </div>
                      <p className="truncate text-slate-600">{item?.query_text || "—"}</p>
                      <div className="min-w-0 text-slate-600">
                        <p className="truncate">{expectation || "—"}</p>
                        {keywordCount ? <p className="mt-0.5 text-xs text-slate-400">关键词 {keywordCount} 个</p> : null}
                      </div>
                      <div>
                        {item?.enabled ? <span className="badge-success">已启用</span> : <span className="badge-neutral">已停用</span>}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          ) : (
            <div className="panel-body">
              <div className="empty-state">
                <FlaskConical className="text-slate-300" size={28} />
                <p>{filter ? "未找到匹配的案例" : "暂无评测案例，可将反馈转为回归样例"}</p>
              </div>
            </div>
          )}
        </section>

        <section className="panel">
          <div className="panel-header flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-[15px] font-semibold text-ink">反馈回归队列</h2>
              <p className="mt-1 text-xs text-slate-500">把已关联运行记录的反馈固化为可追溯的评测样例，不覆盖原始反馈。</p>
            </div>
            <span className="badge-neutral">{feedback.length} 条</span>
          </div>
          {feedbackQuery.isError ? <p role="alert" className="p-4">反馈加载失败。<button className="underline" onClick={() => void feedbackQuery.refetch()}>重试</button></p> :
          feedbackQuery.isLoading ? <p className="p-4">正在加载反馈…</p> : feedback.length ? (
            <div className="divide-y divide-line">
              {feedback.slice(0, feedbackLimit).map((item) => (
                <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-3" key={item.id}>
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium text-ink">{item.target_type || "未标记对象"} #{item.target_id ?? "—"}</p>
                    <p className="mt-0.5 truncate text-xs text-slate-500">{item.comment || "无补充说明"} · {item.execution_kind || "执行类型未标记"} · {item.output_hash ? item.output_hash.slice(0, 10) : "无输出哈希"}</p>
                  </div>
                  <button className="button-secondary shrink-0" disabled={convertingId !== null || !canManage} onClick={() => void convertFeedback(item.id)} type="button">
                    <FlaskConical size={15} />{convertingId === item.id ? "转换中…" : "转为评测样例"}
                  </button>
                </div>
              ))}
            </div>
          ) : (
            <div className="panel-body"><p className="text-sm text-slate-500">暂无反馈。业务页面提交反馈后，可在这里转为回归样例。</p></div>
          )}
        </section>

        {feedback.length > feedbackLimit && <button className="button-secondary" onClick={() => setFeedbackLimit(n => n + 20)}>更多反馈</button>}
        <details className="panel">
          <summary className="cursor-pointer select-none px-5 py-3.5 text-sm font-medium text-slate-600 transition hover:text-ink">
            原始数据
          </summary>
          <pre className="overflow-auto border-t border-line bg-mist/60 p-4 text-xs leading-relaxed text-slate-600">
            {JSON.stringify(cases, null, 2)}
          </pre>
        </details>
        </>}
      </div>
    </main>
  );
}
