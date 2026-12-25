"use client";

/**
 * B18 / UI-1: surface a mixed-version release cleanly in a compact pill so it
 * stays visible without forcing the top navigation header onto a second row.
 */

import { AlertTriangle } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { apiGet } from "@/lib/api";
import { frontendIdentity, identityMismatches, type ReleaseIdentity } from "@/lib/build-info";

export function ReleaseIdentityNotice() {
  const [open, setOpen] = useState(false);
  const versionQuery = useQuery({
    queryKey: ["release-identity"],
    queryFn: ({ signal }) => apiGet<ReleaseIdentity>("/version", { signal }),
    staleTime: 60_000,
  });
  if (!versionQuery.data) return null;
  const mismatches = identityMismatches(frontendIdentity(), versionQuery.data);
  if (mismatches.length === 0) return null;
  const fullText = `前后端发布标识不一致（${mismatches.join("；")}），请联系运维核对本次发布。`;

  return (
    <div className="relative shrink-0" data-testid="release-identity-mismatch" role="status">
      <button
        aria-expanded={open}
        aria-label={fullText}
        className="inline-flex h-8 items-center gap-1.5 rounded-full border border-[#f5dfa8] bg-[#fff3da] px-2.5 text-xs font-medium text-[#925001] transition hover:bg-[#ffebc2] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#7ca7ff]"
        onClick={() => setOpen((value) => !value)}
        title={fullText}
        type="button"
      >
        <AlertTriangle aria-hidden size={14} />
        <span className="hidden 2xl:inline">发布标识异常</span>
      </button>
      {open ? (
        <div
          className="absolute right-0 top-10 z-50 w-72 rounded-xl border border-[#f5dfa8] bg-white p-3 text-xs leading-5 text-[#784300] shadow-pop"
          role="dialog"
          aria-label="发布标识不一致详情"
        >
          <p className="font-semibold text-[#925001]">前后端发布标识不一致</p>
          <p className="mt-1 break-words text-slate-600">{fullText}</p>
          <div className="mt-2 flex justify-end">
            <button className="button-ghost min-h-7 px-2 text-xs" onClick={() => setOpen(false)} type="button">
              知道了
            </button>
          </div>
        </div>
      ) : null}
    </div>
  );
}
