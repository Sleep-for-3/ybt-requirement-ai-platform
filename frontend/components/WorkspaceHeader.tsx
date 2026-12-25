"use client";

import { ArrowLeft, ChevronRight } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { navigationTrailForPath, parentReturnHref } from "@/lib/navigation-contract.mjs";

export function WorkspaceHeader({
  title,
  meta,
  actions,
  compact = false,
}: {
  title: string;
  meta?: string;
  actions?: React.ReactNode;
  compact?: boolean;
}) {
  const pathname = usePathname();
  const [retainedQuery, setRetainedQuery] = useState("");
  useEffect(() => { setRetainedQuery(window.location.search.slice(1)); }, [pathname]);
  const trail = navigationTrailForPath(pathname, retainedQuery);
  const parentHref = parentReturnHref(trail.parentHref, retainedQuery);

  return (
    <div className="border-b border-line bg-white">
      <div className={`mx-auto flex max-w-[1600px] flex-wrap items-center justify-between gap-3 px-4 lg:px-6 ${compact ? "py-2.5" : "py-3.5"}`}>
        <div className="min-w-0">
          <div className="mb-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted">
            {parentHref ? (
              <Link
                className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 font-medium text-brand-600 transition hover:bg-brand-50 hover:text-brand-700"
                href={parentHref}
              >
                <ArrowLeft aria-hidden size={13} />
                返回{trail.parentLabel || trail.sectionLabel || "上级"}
              </Link>
            ) : null}
            <nav aria-label="当前位置" className="flex min-w-0 items-center gap-1">
              {trail.sectionHref !== "/resources" ? <Link className="hover:text-brand-600" href="/workspace">工作台</Link> : null}
              {trail.sectionHref && trail.sectionHref !== "/workspace" ? (
                <>
                  {trail.sectionHref !== "/resources" ? <ChevronRight aria-hidden size={12} /> : null}
                  <Link className="truncate hover:text-brand-600" href={trail.sectionHref}>{trail.sectionLabel}</Link>
                </>
              ) : null}
              {trail.parentHref && trail.parentHref !== trail.sectionHref ? (
                <>
                  <ChevronRight aria-hidden size={12} />
                  <Link className="truncate hover:text-brand-600" href={parentHref || trail.parentHref}>{trail.parentLabel || "上级"}</Link>
                </>
              ) : null}
              {trail.parentHref ? (
                <>
                  <ChevronRight aria-hidden size={12} />
                  <span aria-current="page" className="truncate font-medium text-ink">{title}</span>
                </>
              ) : null}
            </nav>
          </div>
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5">
            <h1 className="truncate text-[20px] font-semibold leading-snug tracking-tight text-ink">{title}</h1>
            {meta ? <p className="truncate text-[13px] text-muted">{meta}</p> : null}
          </div>
        </div>
        {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
      </div>
    </div>
  );
}
