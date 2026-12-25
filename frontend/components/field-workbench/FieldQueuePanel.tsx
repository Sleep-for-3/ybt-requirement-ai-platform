"use client";

import { AlertCircle, RefreshCw, Search } from "lucide-react";
import { useEffect, useRef } from "react";

import { StatusPill } from "@/components/field-workbench/StatusPill";
import type { CalibrationStatusCode } from "@/lib/field-workbench-state.mjs";

export type QueueFieldItem = {
  id: number;
  project_id: number;
  target_table_id: number;
  table_code?: string | null;
  table_name?: string | null;
  field_code: string;
  field_name: string;
  data_format?: string | null;
  data_category?: string | null;
  regulatory_summary?: string | null;
  calibration_status: CalibrationStatusCode;
  gap_reason?: string | null;
  business_confirm_status?: string | null;
  tech_confirm_status?: string | null;
  review_status?: string | null;
  business_owner?: string | null;
  tech_owner?: string | null;
  has_ai_draft?: boolean;
};

export type QueueCounts = {
  all: number;
  pending: number;
  gap: number;
  in_review: number;
  confirmed: number;
};

export type QueueFilter = "all" | "pending" | "gap" | "in_review" | "confirmed";

export function FieldQueuePanel({
  title,
  items,
  total,
  counts,
  activeFieldId,
  query,
  filter,
  loading,
  loadingMore,
  hasMore,
  error,
  onQueryChange,
  onFilterChange,
  onClearFilters,
  onSelectField,
  onLoadMore,
  onRetry,
  autoFocusSearch = false,
}: {
  title: string;
  items: QueueFieldItem[];
  total: number;
  counts: QueueCounts;
  activeFieldId: number;
  query: string;
  filter: QueueFilter;
  loading: boolean;
  loadingMore: boolean;
  hasMore: boolean;
  error: string;
  onQueryChange: (value: string) => void;
  onFilterChange: (value: QueueFilter) => void;
  onClearFilters: () => void;
  onSelectField: (fieldId: number) => void;
  onLoadMore: () => void;
  onRetry: () => void;
  autoFocusSearch?: boolean;
}) {
  const activeItemRef = useRef<HTMLButtonElement | null>(null);
  const searchInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (autoFocusSearch) {
      searchInputRef.current?.focus();
    }
  }, [autoFocusSearch]);

  useEffect(() => {
    activeItemRef.current?.scrollIntoView({ block: "nearest" });
  }, [activeFieldId]);

  const filterChips: Array<{ key: QueueFilter; label: string; count: number }> = [
    { key: "all", label: "全部", count: counts.all },
    { key: "pending", label: "待校核", count: counts.pending },
    { key: "gap", label: "待补件", count: counts.gap },
  ];

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="shrink-0 px-3.5 pb-2.5 pt-3.5">
        <div className="flex items-center justify-between gap-2">
          <h2 className="truncate text-[15px] font-semibold text-ink">{title}</h2>
          <span className="shrink-0 text-xs tabular-nums text-muted">{counts.all} 个字段</span>
        </div>

        <label className="relative mt-2.5 flex items-center">
          <Search aria-hidden className="pointer-events-none absolute left-2.5 text-[#7386a0]" size={15} />
          <span className="sr-only">搜索字段名称或编码</span>
          <input
            aria-label="搜索字段"
            className="w-full rounded-[6px] border border-[#d9e2ee] bg-[#f9fbfe] py-1.5 pl-8 pr-2.5 text-[13px] text-ink placeholder:text-slate-400 focus:border-brand-500 focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#7ca7ff]/40"
            onChange={(event) => onQueryChange(event.target.value)}
            placeholder="搜索名称或编码"
            ref={searchInputRef}
            type="search"
            value={query}
          />
        </label>

        <div className="mt-2 flex gap-1" role="group" aria-label="按校核状态筛选">
          {filterChips.map((chip) => {
            const active = filter === chip.key;
            return (
              <button
                aria-pressed={active}
                className={`min-h-7 flex-1 rounded-[6px] px-1.5 text-xs transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#7ca7ff] ${
                  active
                    ? "bg-brand-50 font-semibold text-brand-700"
                    : "text-muted hover:bg-mist hover:text-ink"
                }`}
                key={chip.key}
                onClick={() => onFilterChange(chip.key)}
                type="button"
              >
                {chip.label}
                {chip.count > 0 ? <span className="ml-1 tabular-nums opacity-75">{chip.count}</span> : null}
              </button>
            );
          })}
        </div>
        {(counts.in_review > 0 || counts.confirmed > 0) ? (
          <div className="mt-1 flex gap-1">
            {(["in_review", "confirmed"] as const).map((key) => {
              const active = filter === key;
              const label = key === "in_review" ? "审核中" : "已确认";
              const count = counts[key];
              return (
                <button
                  aria-pressed={active}
                  className={`min-h-6 flex-1 rounded-[5px] px-1.5 text-[11px] transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#7ca7ff] ${
                    active
                      ? "bg-brand-50 font-semibold text-brand-700"
                      : "text-muted hover:bg-mist hover:text-ink"
                  }`}
                  key={key}
                  onClick={() => onFilterChange(key)}
                  type="button"
                >
                  {label} <span className="tabular-nums opacity-75">{count}</span>
                </button>
              );
            })}
          </div>
        ) : null}
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-2 pb-2" data-testid="field-queue-list">
        {error ? (
          <div className="mx-1 my-2 rounded-lg border border-[#f5c2c2] bg-[#ffebeb] p-3 text-xs text-[#ae3535]" role="alert">
            <p className="flex items-start gap-1.5 font-medium">
              <AlertCircle aria-hidden className="mt-0.5 shrink-0" size={14} />
              <span>{error}</span>
            </p>
            <button className="button-secondary mt-2 min-h-7 px-2.5 text-xs" onClick={onRetry} type="button">
              <RefreshCw size={12} />
              重试加载
            </button>
          </div>
        ) : null}

        {loading && !items.length ? (
          <p className="px-3 py-6 text-center text-xs text-muted" role="status">正在加载字段队列…</p>
        ) : null}

        {!loading && !error && !items.length ? (
          <div className="px-3 py-8 text-center text-xs text-muted">
            没有匹配字段，请调整关键词或状态筛选。
          </div>
        ) : null}

        {items.map((item) => {
          const active = item.id === activeFieldId;
          return (
            <button
              aria-current={active ? "true" : undefined}
              className={`group relative flex w-full items-start justify-between gap-2 rounded-[7px] px-2.5 py-2.5 text-left transition after:absolute after:bottom-0 after:left-2.5 after:right-2.5 after:h-px after:bg-[#edf0f6] last:after:hidden focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#7ca7ff] ${
                active
                  ? "bg-[#eaf1ff] text-[#174ab6] shadow-[inset_3px_0_0_#2a5cd5]"
                  : "text-ink hover:bg-[#f5f8ff]"
              }`}
              data-field-id={item.id}
              key={item.id}
              onClick={() => onSelectField(item.id)}
              ref={active ? activeItemRef : null}
              type="button"
            >
              <span className="min-w-0 flex-1">
                <span className={`block truncate text-[13px] leading-5 ${active ? "font-bold text-[#174ab6]" : "font-medium text-ink"}`}>
                  {item.field_name}
                </span>
                <span className="mt-0.5 block truncate font-mono text-[11px] text-[#53637c]">
                  {item.field_code}
                </span>
              </span>
              <StatusPill size="xs" status={item.calibration_status} />
            </button>
          );
        })}

        {hasMore ? (
          <div className="px-2 py-2">
            <button
              className="button-secondary min-h-8 w-full text-xs"
              disabled={loadingMore}
              onClick={onLoadMore}
              type="button"
            >
              {loadingMore ? "加载更多中…" : `加载更多（已显示 ${items.length} / ${total}）`}
            </button>
          </div>
        ) : null}
      </div>

      <div className="flex shrink-0 items-center justify-between gap-2 border-t border-line px-3.5 py-2 text-xs text-muted">
        <span className="tabular-nums">显示 {items.length} / {total} 项</span>
        {(query || filter !== "all") ? (
          <button
            className="font-medium text-brand-600 hover:text-brand-700 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#7ca7ff] rounded px-1"
            onClick={onClearFilters}
            type="button"
          >
            清除筛选
          </button>
        ) : null}
      </div>
    </div>
  );
}
