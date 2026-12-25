"use client";

import { Suspense } from "react";

import { PageState } from "@/components/feedback/PageState";
import { FieldCalibrationWorkbench } from "@/components/field-workbench/FieldCalibrationWorkbench";

export default function FieldScenarioPage() {
  return (
    <Suspense
      fallback={
        <main className="mx-auto max-w-3xl p-6">
          <PageState description="正在初始化字段校核工作台…" kind="loading" title="正在加载" />
        </main>
      }
    >
      <FieldCalibrationWorkbench />
    </Suspense>
  );
}
