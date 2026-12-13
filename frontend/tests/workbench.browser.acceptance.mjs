// Run against a production build served on YBT_TEST_ORIGIN. All data is synthetic.
import assert from "node:assert/strict";
import { chromium } from "playwright";

const origin = process.env.YBT_TEST_ORIGIN || "http://127.0.0.1:3091";
const browser = await chromium.launch({ executablePath: process.env.YBT_TEST_BROWSER || undefined });
const page = await browser.newPage({ viewport: { width: 1440, height: 960 } });
page.setDefaultTimeout(12000);
const errors = [];
page.on("pageerror", (error) => errors.push(error.message));
page.on("console", (msg) => {
  if (msg.type() === "error") console.error(msg.text().slice(0, 650));
});
const projects = [
  { id: 1, name: "一表通监管报送项目", bank_name: "示例银行" },
  { id: 2, name: "零售业务报送项目", bank_name: "示例银行" },
];
const fields = ["贷款余额", "合同编号", "客户编号", "产品期限"].map((field_name, i) => ({
  id: i + 1,
  project_id: 1,
  target_table_id: 1,
  field_name,
  field_code: "E01000" + (i + 1),
  required_flag: true,
}));
const sample = (field) => ({ field, mart_mappings: [], source_mappings: {}, evidence_count: 0, question_count: 0 });
const metric = (numerator) => ({ numerator, denominator: 100, value: numerator / 100 });
let polls = 0;
const fixture = (path) => {
  if (path === "/auth/me")
    return {
      username: "项目管理员",
      capabilities: { can_view_admin: true, can_view_platform_health: true },
      effective_project_permissions: { 1: ["lineage.view", "knowledge.manage"], 2: [] },
      project_memberships: [],
    };
  if (path === "/projects") return projects;
  if (path.endsWith("/dashboard"))
    return {
      target_table_count: 21,
      field_count: path.includes("/2/") ? 52 : 862,
      scenario_count: 12,
      knowledge_document_count: 36,
      pending_business_review_count: 7,
      pending_technical_review_count: 5,
      pending_final_review_count: 0,
      unreviewed_impact_count: 2,
      readiness: { critical_blocker_count: 3 },
      as_of: "2026-09-20T12:36:00Z",
      metric_definitions: {
        regulatory_coverage: metric(85),
        technical_lineage_coverage: metric(64),
        evidence_coverage: metric(71),
      },
    };
  if (path.endsWith("/jobs/summary")) return { active_count: 2 };
  if (path.endsWith("/requirement-workspace"))
    return {
      project_id: 1,
      selected_target_table_id: 1,
      selected_scenario_id: 1,
      tables: [{ id: 1, table_code: "E01", table_name: "贷款信息" }],
      scenarios: [{ id: 1, scenario_name: "个人贷款" }],
      records: fields.map(sample),
      recent_jobs: [],
      question_summaries: [],
      mart_tables: [],
      mart_fields: [],
    };
  if (path.includes("/requirement-workspace/fields/") && !path.endsWith("/evidence"))
    return sample(fields[Number(path.split("/").pop()) - 1]);
  if (path === "/ai-runtime/status")
    return {
      llm: { provider: "mock", is_mock: true },
      embedding: { provider: "local" },
      vector_store: { provider: "milvus" },
      issues: [],
    };
  if (path === "/prompt-versions")
    return [1, 2].map((version_no) => ({
      id: version_no,
      prompt_key: "scenario_business_mapping",
      enabled: true,
      version_no,
    }));
  if (path.endsWith("/evaluations/runs"))
    return [{ id: 5, run_name: "样例评测", status: "completed", created_at: "2026-09-20T12:00:00Z" }];
  if (path === "/evaluation-runs/5")
    return {
      id: 5,
      project_id: 1,
      status: ++polls > 1 ? "completed" : "running",
      summary_metrics_json: polls > 1 ? { case_count: 1, degraded_count: 1, answer_correctness: 0 } : {},
    };
  if (path === "/health/details")
    return {
      checks: {
        application: { status: "healthy" },
        alembic_revision: { status: "healthy", current_revision: "202609200041" },
      },
    };
  return [];
};
await page.route("**/api/**", (route) =>
  route.fulfill({
    headers: { "access-control-allow-origin": "*", "access-control-allow-headers": "*" },
    json: fixture(new URL(route.request().url()).pathname.replace(/^\/api/, "")),
  }),
);
await page.addInitScript(() => sessionStorage.setItem("ybt:access-token", "test-only"));
async function checkView(name) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  if (process.env.YBT_SCREENSHOTS)
    await page.screenshot({ path: process.env.YBT_SCREENSHOTS + "/" + name + ".png" });
  assert.ok(overflow <= 1, name + " overflows by " + overflow + "px");
  console.log(name + " ok");
}
try {
  await page.goto(origin);
  await page.getByText("862", { exact: true }).waitFor();
  await checkView("overview");
  const selector = page.getByLabel("当前项目");
  await selector.selectOption("2");
  await page.getByText("52", { exact: true }).waitFor();
  assert.equal(await page.getByText("862", { exact: true }).count(), 0);
  assert.equal(await page.locator("nav a[href='/lineage/nebula']").count(), 0);
  await selector.selectOption("1");
  await page.getByText("862", { exact: true }).waitFor();
  await page.getByText("进入需求工作台").click();
  await page.getByLabel("搜索目标字段").waitFor();
  await page.waitForLoadState("networkidle");
  await checkView("workspace");
  await page.getByLabel("搜索目标字段").fill("E010002");
  await page
    .locator("#analysis-panel")
    .getByRole("button", { name: /E010002/ })
    .click();
  await page.getByRole("button", { name: "范围生成", exact: true }).click();
  await page.getByRole("button", { name: "目标字段", exact: true }).click();
  assert.equal(await page.getByLabel("搜索目标字段").inputValue(), "E010002");
  await page.setViewportSize({ width: 375, height: 810 });
  await page.getByText("收起分析栏", { exact: true }).click();
  await page.getByText("展开分析栏", { exact: true }).click();
  await page.getByLabel("搜索目标字段").waitFor();
  await checkView("mobile-workspace");
  await page.getByLabel("打开导航").click();
  await page.getByRole("dialog").getByText("项目首页").click();
  await page.getByText("862", { exact: true }).waitFor();
  await checkView("mobile-overview");
  await page.goto(origin + "/ai");
  await page.getByText("场景业务口径").waitFor();
  await checkView("mobile-ai");
  await page.getByText("生成与检索评测").click();
  await page.getByText("样例评测").waitFor();
  await page.getByRole("button", { name: "新建案例" }).click();
  await page.getByLabel("案例名称").fill("客户类型检查");
  await page.getByLabel("原始业务问题").fill("如何确定客户类型？");
  await page.getByLabel("回答应包含的关键词").fill("客户类型，编码");
  const request = page.waitForRequest((req) => req.method() === "POST" && req.url().endsWith("/evaluations/cases"));
  await page.getByText("保存并启用").click();
  assert.deepEqual((await request).postDataJSON().expected_answer_keywords_json, ["客户类型", "编码"]);
  await page.getByText("评测案例已创建").waitFor();
  await page.getByText("样例评测").click();
  await page.getByText("生成质量").waitFor();
  assert.equal(polls, 2);
  await checkView("mobile-evaluation");
  await page.goto(origin + "/admin/system-health");
  await page.getByText("202609200041").waitFor();
  assert.equal(new URL(page.url()).pathname, "/admin/health");
  await checkView("mobile-health");
  await page.goto(origin + "/review-tasks?status=returned");
  await page.getByRole("heading", { name: "我的审核" }).waitFor();
  assert.equal(new URL(page.url()).pathname, "/work");
  await page.goto(origin + "/projects/2/questions");
  await page.waitForFunction(() => document.querySelector('select[aria-label="当前项目"]')?.value === "2");
  assert.equal(new URL(page.url()).pathname, "/questions");
  assert.deepEqual(errors, []);
} catch (error) {
  console.error(errors, (await page.locator("body").innerText()).slice(0, 550));
  throw error;
} finally {
  await browser.close();
}
