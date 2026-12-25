"use client";

import type { CalibrationStatusCode } from "@/lib/field-workbench-state.mjs";
import { CALIBRATION_STATUS_META } from "@/lib/field-workbench-state.mjs";

const TONE_CLASS: Record<string, { badge: string; dot: string }> = {
  warning: {
    badge: "bg-[#fff3da] text-[#925001] border-[#f5dfa8]",
    dot: "bg-[#925001]",
  },
  danger: {
    badge: "bg-[#ffebeb] text-[#ae3535] border-[#f5c2c2]",
    dot: "bg-[#ae3535]",
  },
  info: {
    badge: "bg-[#eaf1ff] text-[#2553a3] border-[#c5d9ff]",
    dot: "bg-[#2553a3]",
  },
  success: {
    badge: "bg-[#e1f5ed] text-[#14634c] border-[#b7e4d4]",
    dot: "bg-[#14634c]",
  },
  neutral: {
    badge: "bg-[#f0f3f8] text-[#50647d] border-[#dfe5ef]",
    dot: "bg-[#50647d]",
  },
};

export function StatusPill({
  status,
  label,
  tone,
  size = "sm",
}: {
  status?: CalibrationStatusCode;
  label?: string;
  tone?: "warning" | "danger" | "info" | "success" | "neutral";
  size?: "xs" | "sm";
}) {
  const meta = status ? CALIBRATION_STATUS_META[status] : null;
  const resolvedTone = tone || meta?.tone || "neutral";
  const resolvedLabel = label || meta?.label || "待处理";
  const palette = TONE_CLASS[resolvedTone] || TONE_CLASS.neutral;

  return (
    <span
      className={`inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-[5px] border font-medium ${palette.badge} ${
        size === "xs" ? "px-1.5 py-0.5 text-[11px]" : "px-2 py-0.5 text-xs"
      }`}
    >
      <span aria-hidden className={`h-1.5 w-1.5 rounded-full ${palette.dot}`} />
      {resolvedLabel}
    </span>
  );
}
