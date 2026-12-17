const fs = require("fs");
const path = require("path");
const D = require("./dsl");
const { P, card, edge, text, header, svg } = D;

/** lane = vertical band */
function lane(x, y, w, h, label, accent) {
  let out = `<path d="${D.rrect(x, y, w, h, 16)}" fill="${P.panel}" stroke="${P.panelBd}" stroke-width="1.2"/>`;
  out += `<path d="M ${x + 22} ${y + 22} H ${x + w - 22}" stroke="${P.panelBd}" stroke-width="1.2"/>`;
  out += `<path d="M ${x + 6} ${y + 22} h 8" stroke="${accent}" stroke-width="3" stroke-linecap="round"/>`;
  out += text(x + 22, y + 22, label, { size: 12.5, weight: 700, color: accent, anchor: "start", ls: 0.5 });
  return out;
}

function noteBlock(x, y, lines, o = {}) {
  const { size = 11.5, color = P.faint, gap = 17, anchor = "start", weight = 400 } = o;
  return lines.map((l, i) => text(x, y + i * gap, l, { size, color, anchor, weight })).join("");
}

function pill(x, y, label, tone = "pine") {
  const map = { pine: [P.pine, P.pineLt], gold: [P.gold, P.goldLt], coral: [P.coral, P.coralLt] };
  const [c, bg] = map[tone];
  const w = label.length * 7 + 18;
  return `<path d="${D.rrect(x - w / 2, y - 12, w, 24, 12)}" fill="${bg}" stroke="${c}" stroke-width="1" opacity="0.96"/>` +
    text(x, y, label, { size: 11.5, weight: 600, color: c });
}

/* ---------------- 1. 部署拓扑 ---------------- */
function fig1() {
  const W = 1800, H = 880;
  let b = header(W, "1", "总体部署与容器拓扑", "docker-compose.yml 生产拓扑：API / worker / beat 共用同一镜像与同一配置契约");

  const bandTop = 118, bandH = 720;
  b += lane(40, bandTop, 240, bandH, "接入", P.pineMid);
  b += lane(400, bandTop, 450, bandH, "应用 · 同一镜像", P.pine);
  b += lane(970, bandTop, 380, bandH, "中间件与存储", P.pineMid);
  b += lane(1470, bandTop, 290, bandH, "模型与向量 · 可选", P.gold);

  // 接入
  b += card({ x: 62, y: 156, w: 196, h: 70, title: "业务用户", lines: ["浏览器"], titleSize: 13.5, lineSize: 11.5 });
  b += card({ x: 62, y: 262, w: 196, h: 70, title: "TLS 终止代理", lines: ["外部接入 · 可选"], titleSize: 13.5, lineSize: 11.5 });
  b += card({ x: 62, y: 368, w: 196, h: 120, title: "frontend", lines: ["Next.js 15 App Router", "next start :3000"], titleSize: 13.5, lineSize: 11.5, tone: "accent" });
  b += edge([[160, 226], [160, 262]]);
  b += edge([[160, 332], [160, 368]]);

  // 应用
  b += card({ x: 424, y: 152, w: 402, h: 148, tone: "core", title: "backend · FastAPI + Uvicorn :8000", lines: ["REST /api/* · 统一错误契约", "RequestContextMiddleware", "guard_project_resource"], titleSize: 14.5 });
  b += card({ x: 424, y: 330, w: 402, h: 100, title: "worker · Celery", lines: ["execute_background_job", "21 种领域处理器"], titleSize: 14 });
  b += card({ x: 424, y: 460, w: 402, h: 100, title: "beat · Celery", lines: ["血缘监控 · 版本上报", "outbox 未投递重投（60s）"], titleSize: 14 });
  b += card({ x: 424, y: 590, w: 402, h: 92, title: "migrate · 一次性", lines: ["alembic upgrade head", "先于其余服务完成 schema 升级"], titleSize: 14, tone: "ghost", dashed: true });
  b += noteBlock(428, 730, ["四个服务共用同一配置契约，", "靠 SERVICE_COMPONENT 区分运行身份。", "API 与 worker 只读同一份 backend/.env。"], { size: 11.5, gap: 22 });

  // 中间件
  b += card({ x: 994, y: 152, w: 332, h: 88, kind: "db", tone: "data", title: "Redis 7", lines: ["broker / result backend"], titleSize: 14 });
  b += card({ x: 994, y: 276, w: 332, h: 92, kind: "db", tone: "data", title: "PostgreSQL 16", lines: ["业务主库 · 69 个迁移版本"], titleSize: 14 });
  b += card({ x: 994, y: 400, w: 332, h: 120, kind: "db", tone: "data", title: "本地存储 / S3 / MinIO", lines: ["上传件 · 交付物", "UAT 证据包"], titleSize: 14 });
  b += noteBlock(998, 570, ["依赖端口默认不发布到宿主，", "仅前端与 API 绑定 127.0.0.1。", "Redis 只做队列，不当向量库。", "schema 只由 migrate 应用一次。"], { size: 11.5, gap: 22, color: P.faint });

  // 模型
  b += card({ x: 1494, y: 152, w: 242, h: 136, tone: "warn", title: "LLM Gateway", lines: ["LLMService + PromptRuntime", "外发分级 · 脱敏"], titleSize: 14, lineSize: 11.5 });
  b += card({ x: 1494, y: 320, w: 242, h: 128, title: "Provider", lines: ["OpenAI-compatible", "本地 vLLM / Ollama / Mock"], titleSize: 13.5, lineSize: 11 });
  b += card({ x: 1494, y: 480, w: 242, h: 100, kind: "db", tone: "data", title: "Milvus 2.5", lines: ["profile: milvus"], titleSize: 13.5, lineSize: 11.5 });
  b += noteBlock(1498, 620, ["LLM_PROVIDER=mock 时全链路可验收，", "不需要任何真实密钥。"], { size: 11.5, gap: 22, color: P.gold });

  // 跨列连线
  b += edge([[258, 428], [330, 428], [330, 226], [424, 226]]);
  b += pill(330, 300, "API Base URL");
  b += edge([[826, 178], [994, 178]]);
  b += pill(910, 158, "投递任务");
  b += edge([[994, 214], [932, 214], [932, 380], [826, 380]]);
  b += pill(932, 300, "消费");
  b += edge([[826, 320], [994, 320]]);
  b += edge([[826, 486], [880, 486], [880, 196], [994, 196]], { dashed: true, marker: "arrowFaint" });
  b += pill(880, 432, "周期触发", "coral");
  b += edge([[826, 636], [900, 636], [900, 352], [994, 352]]);
  b += pill(900, 560, "schema 一次", "gold");
  b += edge([[826, 250], [1420, 250], [1420, 220], [1494, 220]]);
  b += pill(1220, 250, "PromptRuntime 调用");
  b += edge([[1615, 288], [1615, 320]]);
  b += edge([[1494, 190], [1460, 190], [1460, 530], [1494, 530]], { dashed: true, marker: "arrowFaint" });
  b += pill(1460, 400, "向量召回", "coral");

  return { file: "01-总体部署与容器拓扑", svg: svg(W, H, b) };
}

/* ---------------- 2. 后端分层 ---------------- */
function fig2() {
  const W = 1620, H = 946;
  let b = header(W, "2", "后端分层与横切能力", "app/api 59 个模块 · app/services 312 个文件 / 32 个子域 · app/models 25 个模型模块");

  b += lane(60, 110, 1500, 172, "接入层 · app/api", P.pine);
  const apiCards = [
    ["认证与治理", ["auth · admin", "governance · audit"]],
    ["需求与交付", ["requirements · workspace", "deliverables · uat"]],
    ["数据资产", ["datasources · catalog", "metadata_* · mart"]],
    ["知识与 AI", ["knowledge_rag · ai_skills", "agent · retrieval"]],
    ["血缘与语义", ["lineage · quality", "semantic · catalog"]],
    ["运维", ["health · jobs", "notifications · files"]],
  ];
  apiCards.forEach(([t, l], i) => {
    b += card({ x: 90 + i * 236, y: 146, w: 220, h: 116, title: t, lines: l, titleSize: 13.5, lineSize: 11.5 });
  });

  b += edge([[560, 282], [560, 340]]);
  b += pill(560, 311, "guard_project_resource · PermissionService · 权限唯一判定点");
  b += edge([[1010, 282], [1010, 340]], { dashed: true, marker: "arrowFaint" });
  b += pill(1010, 311, "agent / data_architecture 自行校验边界", "gold");

  b += lane(60, 340, 1500, 182, "服务层 · app/services", P.pineMid);
  const svc = [
    ["领域服务（60 个 requirement_* 文件）", ["requirement 生成 / 快照 / 渲染 / 交付", "mapping · deliverables · uat · governance"]],
    ["AI 服务", ["llm · ai_skills · agent · rag", "retrieval · embeddings · vector · semantic"]],
    ["支撑服务", ["auth · storage · task_queue", "metadata · connectors · security · export"]],
  ];
  svc.forEach(([t, l], i) => {
    b += card({ x: 90 + i * 495, y: 378, w: 450, h: 122, title: t, lines: l, titleSize: 14 });
  });

  b += lane(60, 558, 1500, 168, "数据层 · app/models", P.pineMid);
  const mdl = [
    ["业务主子表", ["TargetField · MartField · SourceField", "ProductScenario · 双层口径"]],
    ["版本与快照", ["MappingVersion · RequirementRevision", "StructuredRequirementSnapshot"]],
    ["语义 · 血缘 · 质量", ["SemanticConcept · SemanticBinding", "LineageNode · DataQualityExpectation"]],
  ];
  mdl.forEach(([t, l], i) => {
    b += card({ x: 90 + i * 495, y: 594, w: 450, h: 108, kind: "db", tone: "data", title: t, lines: l, titleSize: 13.5 });
  });

  b += lane(60, 758, 1500, 148, "横切能力 · app/core", P.gold);
  const core = [
    ["settings", "配置校验 · 生产拒绝静默降级"],
    ["database", "会话 · 连接池 · 方言适配"],
    ["observability", "请求上下文 · 结构化日志"],
    ["crypto · excel", "字段加密 · 表格读写"],
  ];
  core.forEach(([t, l], i) => {
    b += card({ x: 90 + i * 372, y: 792, w: 340, h: 92, title: t, lines: [l], titleSize: 13, lineSize: 11.5, tone: "ghost" });
  });

  // layer arrows
  b += edge([[780, 500], [780, 594]]);
  b += pill(780, 547, "服务只经由模型层读写数据");
  b += edge([[300, 716], [300, 792]], { dashed: true, marker: "arrowGold" });
  b += edge([[1290, 716], [1290, 792]], { dashed: true, marker: "arrowGold" });
  b += text(1500, 928, "注：实线为调用依赖，金色虚线表示横切能力注入。", { size: 11, color: P.faint, anchor: "end" });

  return { file: "02-后端分层与横切能力", svg: svg(W, H, b) };
}

/* ---------------- 3. 需求生成主线 ---------------- */
function fig3() {
  const W = 1620, H = 792;
  let b = header(W, "3", "需求文档生成主线", "字段级业务口径生成到交付验收的唯一主链路；AI 永不覆盖正式内容");

  b += lane(60, 118, 480, 596, "① 准备 · 人工确认输入", P.pine);
  b += lane(570, 118, 480, 596, "② 生成 · 后台任务", P.pineMid);
  b += lane(1080, 118, 480, 596, "③ 采用 · 交付", P.gold);

  const c1 = [
    ["① 选择字段与分区", ["business / lineage", "单次最多 200 个字段"]],
    ["② 冻结生成输入", ["RequirementGenerationInput", "内容摘要 + 幂等键 + 完整性 hash"]],
    ["③ 投递后台任务", ["job_type = requirement_generation"]],
  ];
  c1.forEach(([t, l], i) => {
    b += card({ x: 84, y: 156 + i * 150, w: 432, h: 122, title: t, lines: l, align: "left", titleSize: 14.5 });
  });
  b += edge([[300, 278], [300, 306]]);
  b += edge([[300, 428], [300, 456]]);
  b += noteBlock(88, 640, ["输入与后台摘要分离持久化；", "重复提交按幂等键返回同一行。"]);

  const c2 = [
    ["④ 证据投影", ["按任务 actor 的权限装配", "血缘 · 知识 · 语义 · 口径 · 历史"]],
    ["⑤ 模型结构化输出", ["AI Skill 或 PromptRuntime", "claims / gaps / policy_comparisons"]],
    ["⑥ 候选校验", ["引用校验 + 主张支持校验", "未采用前不改动正式内容"]],
  ];
  c2.forEach(([t, l], i) => {
    b += card({ x: 594, y: 156 + i * 150, w: 432, h: 122, title: t, lines: l, align: "left", titleSize: 14.5, tone: "accent" });
  });
  b += edge([[810, 278], [810, 306]]);
  b += edge([[810, 428], [810, 456]]);
  b += noteBlock(598, 640, ["按 item 租约围栏写入，重试不重复；", "只回写脱敏摘要与进度。"]);

  const c3 = [
    ["⑦ 人工采用 / 驳回", ["adopt：AI 内容进正式字段的唯一入口"]],
    ["⑧ 冻结快照", ["RequirementDelivery · 内容 hash"]],
    ["⑨ 渲染与交付", ["docx / xlsx 产物 · 结构校验"]],
    ["⑩ 交付与 UAT", ["签署 · 证据包 · readiness 判定"]],
  ];
  c3.forEach(([t, l], i) => {
    b += card({ x: 1104, y: 152 + i * 118, w: 432, h: 100, title: t, lines: l, align: "left", titleSize: 14, lineSize: 12, tone: i === 0 ? "warn" : "plain" });
  });
  b += edge([[1320, 252], [1320, 270]]);
  b += edge([[1320, 370], [1320, 388]]);
  b += edge([[1320, 488], [1320, 506]]);
  b += noteBlock(1108, 660, ["导出前计算「有据可查率」软门禁：", "只标记并写审计，不阻断导出。"]);

  // cross-column
  b += edge([[516, 217], [594, 217]]);
  b += pill(555, 197, "入参");
  b += edge([[1026, 556], [1104, 556]]);
  b += pill(1065, 536, "候选");

  return { file: "03-需求文档生成主线", svg: svg(W, H, b) };
}

/* ---------------- 4. AI 运行时 ---------------- */
function fig4() {
  const W = 1620, H = 700;
  let b = header(W, "4", "AI 运行时与模型网关", "业务代码只依赖 LLMService 抽象；Prompt、外发分级与日志集中在网关内");

  b += lane(60, 118, 380, 400, "业务调用方", P.pine);
  const callers = [
    ["口径草稿生成", "mapping/*_generator"],
    ["需求文档生成", "requirement_generation_worker"],
    ["知识问答", "rag/grounded_answer"],
    ["Agent 规划", "agent/planner"],
  ];
  callers.forEach(([t, l], i) => {
    b += card({ x: 84, y: 156 + i * 92, w: 332, h: 76, title: t, lines: [l], titleSize: 13.5, lineSize: 11.5 });
  });

  b += card({ x: 500, y: 156, w: 330, h: 156, tone: "core", title: "PromptRuntime", lines: ["Prompt 版本 + 有效 ModelProfile", "外发分级 · 脱敏", "统一成功 / 失败记录"], titleSize: 15 });
  b += card({ x: 500, y: 356, w: 330, h: 118, tone: "accent", title: "Retrieval", lines: ["混合检索注入证据", "citation 校验"], titleSize: 14.5 });
  b += card({ x: 890, y: 156, w: 300, h: 156, title: "LLM Factory", lines: ["Provider 归一化", "严格配置校验", "只有 mock 才构造 Mock"], titleSize: 14.5 });
  b += card({ x: 890, y: 356, w: 300, h: 118, kind: "db", tone: "data", title: "Provider", lines: ["OpenAI-compatible", "本地 vLLM / Ollama / Mock"] });

  b += card({ x: 1240, y: 156, w: 320, h: 156, tone: "warn", title: "Structured Output", lines: ["JSON Mode + Pydantic", "一次格式修复", "超时与有界重试"], titleSize: 14.5 });
  b += card({ x: 1240, y: 356, w: 320, h: 118, tone: "ghost", title: "ModelCallLog", lines: ["模型 · 状态 · 延迟 · token", "仅存 request_hash 与摘要"] });

  b += edge([[416, 234], [500, 234]]);
  b += edge([[416, 326], [470, 326], [470, 410], [500, 410]]);
  b += edge([[665, 312], [665, 356]]);
  b += edge([[830, 234], [890, 234]]);
  b += edge([[1040, 312], [1040, 356]]);
  b += edge([[1190, 234], [1240, 234]]);
  b += edge([[1400, 312], [1400, 356]]);

  b += card({ x: 500, y: 536, w: 480, h: 96, title: "AI 草稿（ai_generated_content）", lines: ["不写入 final_content"], tone: "ghost", dashed: true });
  b += card({ x: 1010, y: 536, w: 550, h: 96, tone: "core", title: "人工采用 → 正式审核", lines: ["adopt-ai-draft 后进入既有审核与交付流程"] });
  b += edge([[1400, 474], [1400, 512], [740, 512], [740, 536]], { dashed: true, marker: "arrowFaint" });
  b += edge([[980, 584], [1010, 584]]);
  b += noteBlock(64, 570, ["安全边界：", "· 目录结构外发需项目白名单", "· 日志不保存完整 Prompt 与知识正文"], { size: 11.5, color: P.faint, gap: 19 });

  return { file: "04-AI运行时与模型网关", svg: svg(W, H, b) };
}

/* ---------------- 5. 知识库与 RAG ---------------- */
function fig5() {
  const W = 1620, H = 830;
  let b = header(W, "5", "知识库与 RAG 检索链路", "上传即刻返回任务，worker 批处理入库；在线检索按权限与作用域过滤");

  b += lane(60, 118, 640, 666, "写入链路 · 后台任务", P.pine);
  b += lane(760, 118, 800, 666, "查询链路 · 在线", P.gold);

  const ing = [
    ["上传", "xlsx · docx · pdf · txt · md · sql"],
    ["存储服务", "local 或 S3/MinIO"],
    ["BackgroundJob", "job_type = knowledge_ingestion"],
    ["解析与归一化", "保留 sheet / 单元格 / 标题 / 页码"],
    ["KnowledgeUnit", "+ KnowledgeKeywordIndex"],
    ["Embedding 服务", "FastEmbed 512 维 / OpenAI / Mock"],
    ["向量索引", "Milvus 或 MockVectorStore"],
  ];
  ing.forEach(([t, l], i) => {
    const db = i === 6 || i === 2;
    b += card({ x: 84, y: 152 + i * 88, w: 592, h: 72, kind: db && i === 6 ? "db" : "rect", tone: i === 6 ? "data" : i === 2 ? "ghost" : "plain", title: t, lines: [l], align: "left", titleSize: 13.5, lineSize: 11.5 });
    if (i < 6) b += edge([[380, 224 + i * 88], [380, 240 + i * 88]]);
  });

  const q = [
    ["提问 / 检索请求", ["关键词 · 向量 · 混合三种模式"]],
    ["HybridRetriever", ["BM25 关键词 + 向量召回 RRF 融合", "作用域 / 版本 pin / 可见性过滤"]],
    ["Rerank", ["规则重排 · 模型重排", "权威等级加权（监管正式件优先）"]],
    ["Context Assembly", ["固定 token 预算内装配证据", "冲突检测 → 待确认问题"]],
    ["Grounded Answer", ["逐条引用校验 + 信任分级", "不足时明确返回缺口，不编造"]],
    ["RAG 评测", ["用例 / 运行 / 结果 / 用户反馈", "回归用例反哺检索"]],
  ];
  q.forEach(([t, l], i) => {
    b += card({ x: 784, y: 152 + i * 108, w: 752, h: 92, tone: i === 4 ? "core" : "plain", title: t, lines: l, align: "left", titleSize: 14, lineSize: 11.8 });
    if (i < 5) b += edge([[1160, 244 + i * 108], [1160, 260 + i * 108]]);
  });

  b += edge([[676, 596], [720, 596], [720, 300], [784, 300]], { dashed: true, marker: "arrowGold" });
  b += pill(720, 460, "关键词索引", "gold");
  b += edge([[676, 640], [700, 640], [700, 410], [784, 410]], { dashed: true, marker: "arrowGold" });
  b += pill(700, 540, "向量召回", "gold");
  b += edge([[1540, 760], [1580, 760], [1580, 130], [795, 130], [795, 152]], { dashed: true, marker: "arrowFaint" });
  b += pill(1180, 130, "评测回归用例 → 检索策略", "coral");

  return { file: "05-知识库与RAG检索链路", svg: svg(W, H, b) };
}

/* ---------------- 6. Agent 运行时 ---------------- */
function fig6() {
  const W = 1600, H = 812;
  let b = header(W, "6", "Agent 智能体运行时", "受约束规划 + 逐步权限复核 + 只追加工具调用记录；人工闸门必须是真实 ReviewTask");

  b += lane(60, 118, 470, 648, "执行状态机", P.pine);
  const st = [
    ["AgentTask", "项目 + 主体 + 场景"],
    ["Planner（受约束）", "只能选注册工具 · 声明依赖"],
    ["Plan / Step", "计划哈希固化，可重放"],
    ["Tool Registry", "schema 校验入参"],
    ["权限复核", "按任务 actor，逐工具复核"],
    ["AgentToolCall", "append-only 调用记录"],
    ["Human Gate / Artifact", "waiting_human → 产物"],
  ];
  st.forEach(([t, l], i) => {
    b += card({ x: 84, y: 152 + i * 86, w: 422, h: 70, title: t, lines: [l], align: "left", titleSize: 13.5, lineSize: 11.5, tone: i === 6 ? "core" : "plain" });
    if (i < 6) b += edge([[295, 222 + i * 86], [295, 238 + i * 86]]);
  });

  b += lane(560, 118, 480, 648, "受控工具清单 · 18 个", P.pineMid);
  const groups = [
    ["内置查询与分析 · 11 个", P.pineMid, ["search_regulatory_knowledge", "search_metadata", "answer_knowledge_question", "get_lineage", "analyze_lineage_impact", "inspect_sql_rule", "create_gap_report", "summarize_evidence", "request_human_confirmation", "compare_policy_and_implementation", "compare_sql_versions"]],
    ["Skill 生成 · 6 个（只到候选/草稿）", P.gold, ["recall_field_candidates", "rerank_field_candidates", "prepare_field_candidate", "generate_mapping_draft", "generate_requirement_candidate", "generate_requirement_document"]],
    ["历史决策案例 · 1 个", P.coral, ["search_decision_cases"]],
  ];
  let cy = 152, n = 0;
  groups.forEach(([label, color, items]) => {
    b += text(584, cy + 8, label, { size: 10.5, weight: 700, color, anchor: "start", ls: 0.3 });
    cy += 20;
    items.forEach((t) => {
      n += 1;
      b += `<path d="${D.rrect(584, cy, 432, 24, 6)}" fill="${P.white}" stroke="#cfe0da" stroke-width="1.1"/>`;
      b += text(596, cy + 12, `${String(n).padStart(2, "0")}`, { size: 9.5, color: P.pineMid, anchor: "start", weight: 700 });
      b += text(618, cy + 12, t, { size: 10.8, color: P.ink, anchor: "start" });
      cy += 28;
    });
    cy += 6;
  });

  b += lane(1070, 118, 470, 648, "约束与审计", P.gold);
  b += card({ x: 1094, y: 156, w: 422, h: 132, tone: "warn", title: "规划器不能做的事", lines: ["发出 shell / SQL / HTTP 请求", "新增工具或改动已生效的人工决策"], align: "left", titleSize: 14, lineSize: 12 });
  b += card({ x: 1094, y: 304, w: 422, h: 132, title: "违规处理", lines: ["拒绝计划并回落到确定性场景计划", "拒绝原因写入计划记录"], align: "left", titleSize: 14, lineSize: 12 });
  b += card({ x: 1094, y: 452, w: 422, h: 140, tone: "core", title: "暂停与恢复", lines: ["等待人工 = 真实 ReviewTask", "恢复重入同一持久化状态", "已完成步骤不重跑，不重复副作用"], align: "left", titleSize: 14, lineSize: 12 });
  b += noteBlock(1098, 636, ["每步留可追溯记录；写类工具（6 个 Skill 生成）", "只写到候选/草稿，且需人工确认。"], { size: 11.5 });

  b += edge([[530, 187], [560, 187]], { dashed: true, marker: "arrowFaint" });
  b += edge([[530, 445], [560, 445]], { dashed: true, marker: "arrowFaint" });

  return { file: "06-Agent智能体运行时", svg: svg(W, H, b) };
}

/* ---------------- 7. 数据血缘 ---------------- */
function fig7() {
  const W = 1620, H = 740;
  let b = header(W, "7", "数据血缘与影响分析", "脚本入库 → 不可变血缘版本 → 路径解析 → 变更影响 → 需求与审核任务");

  b += lane(60, 118, 1500, 250, "入库与建图", P.pine);
  const flow = [
    ["脚本来源", ["上传 · ZIP · Git 仓库同步"]],
    ["预处理与解析", ["SQL（sqlglot）· Shell"]],
    ["血缘图", ["LineageNode / LineageEdge"]],
    ["不可变版本", ["LineageRevision + 图 Diff"]],
    ["路径解析", ["Source → 数仓 → 集市 → 一表通"]],
  ];
  flow.forEach(([t, l], i) => {
    b += card({ x: 84 + i * 296, y: 158, w: 272, h: 106, title: t, lines: l, titleSize: 13.5, lineSize: 11.2 });
    if (i < 4) b += edge([[356 + i * 296, 211], [380 + i * 296, 211]]);
  });
  b += noteBlock(88, 292, ["血缘版本不可变：所有 Diff 都基于版本快照，而不是实时表。"]);

  b += lane(60, 392, 950, 310, "变更与影响", P.pineMid);
  b += card({ x: 84, y: 430, w: 260, h: 110, title: "ScriptChangeSet", lines: ["ScriptChangeItem", "变更类型与版本区间"], titleSize: 13.5, lineSize: 11.5 });
  b += card({ x: 396, y: 430, w: 260, h: 110, title: "ImpactAnalysis", lines: ["结构化 scope", "→ 语义 → 需求 → 审核"], titleSize: 13.5, lineSize: 11.5, tone: "accent" });
  b += card({ x: 708, y: 430, w: 278, h: 110, title: "审核任务", lines: ["ReviewTask / ReviewDecision", "严重度分级与通知"], titleSize: 13.5, lineSize: 11.5, tone: "warn" });
  b += edge([[344, 485], [396, 485]]);
  b += edge([[656, 485], [708, 485]]);
  b += noteBlock(88, 600, ["影响分析产出结构化 scope，供需求与审核直接消费；", "不另造一套血缘模型，避免两套口径互相打架。"], { size: 11.8 });
  b += edge([[560, 336], [560, 430]]);
  b += pill(560, 382, "脚本变更事件");

  b += lane(1044, 392, 516, 310, "展示与消费", P.gold);
  b += card({ x: 1068, y: 430, w: 468, h: 110, title: "血缘星云 / 传统分层 DAG", lines: ["方向 · 深度 · 视图参数", "@xyflow/react + dagre 布局"], align: "left", titleSize: 13.5, lineSize: 11.5, tone: "accent" });
  b += card({ x: 1068, y: 560, w: 468, h: 106, title: "变更详情 / 未解析清单", lines: ["evidence 与待确认问题同屏", "监控任务按 60s 巡检仓库"], align: "left", titleSize: 13.5, lineSize: 11.5 });
  b += edge([[986, 485], [1068, 485]]);

  return { file: "07-数据血缘与影响分析", svg: svg(W, H, b) };
}

/* ---------------- 8. 后台任务队列 ---------------- */
function fig8() {
  const W = 1600, H = 772;
  let b = header(W, "8", "后台任务队列", "事务内落 BackgroundJob（outbox），再由 broker 投递；进程崩溃也不丢任务");

  b += card({ x: 84, y: 140, w: 300, h: 100, title: "API 请求", lines: ["业务动作 + 任务提交同事务"], titleSize: 14, tone: "plain" });
  b += card({ x: 452, y: 140, w: 330, h: 100, tone: "core", title: "submission", lines: ["幂等键去重", "事务内写 BackgroundJob"], titleSize: 14 });
  b += card({ x: 850, y: 140, w: 330, h: 100, kind: "db", tone: "data", title: "BackgroundJob", lines: ["状态 · 进度 · current_step", "correlation_id 关联审计"], titleSize: 14 });
  b += edge([[384, 190], [452, 190]]);
  b += edge([[782, 190], [850, 190]]);

  b += card({ x: 1200, y: 320, w: 320, h: 120, tone: "warn", title: "Celery + Redis", lines: ["生产：worker 消费队列"], titleSize: 14 });
  b += card({ x: 1200, y: 470, w: 320, h: 120, title: "InlineTaskQueue", lines: ["开发 / 测试：进程内执行"], titleSize: 14, tone: "ghost" });
  b += card({ x: 838, y: 400, w: 300, h: 110, title: "task_queue_provider", lines: ["配置决定走哪条路径"], titleSize: 13.5, tone: "plain" });
  b += text(990, 600, "两条路径共用同一个处理器注册表", { size: 11.5, color: P.faint });

  b += card({ x: 452, y: 392, w: 320, h: 126, tone: "accent", title: "resolve_job_handler", lines: ["按 job_type 解析处理器", "重启后仍可继续"], titleSize: 14 });
  b += card({ x: 84, y: 392, w: 300, h: 126, title: "领域处理器", lines: ["21 种已注册作业类型"], titleSize: 14 });
  b += edge([[1015, 190], [1015, 300], [1360, 300], [1360, 320]], { dashed: true, marker: "arrowFaint" });
  b += edge([[1015, 240], [1015, 400]]);

  b += edge([[1200, 380], [1138, 380], [1138, 455]]);
  b += edge([[1200, 530], [1160, 530], [1160, 455]]);
  b += edge([[838, 455], [772, 455]]);
  b += edge([[452, 455], [384, 455]]);

  b += lane(84, 590, 720, 130, "回写与兜底", P.pineMid);
  b += noteBlock(108, 650, ["· 处理器把 progress / current_step 写回 BackgroundJob，前端轮询展示", "· beat 每 60s 扫描未投递行并重新投递（outbox 兜底）"], { size: 11.8, gap: 22 });

  b += lane(838, 590, 682, 130, "已注册作业类型（部分）", P.gold);
  b += noteBlock(862, 646, ["requirement_generation · knowledge_ingestion · metadata_sync", "column_profile · lineage_export · uat_run_execute · agent_task_run"], { size: 11.5, gap: 21, color: P.sub });

  return { file: "08-后台任务队列", svg: svg(W, H, b) };
}

/* ---------------- 9. 数据分层 ---------------- */
function fig9() {
  const W = 1620, H = 862;
  let b = header(W, "9", "业务数据分层：源 → 集市 → 一表通", "一表通字段由监管模板给定；集市是业务系统与一表通之间的中间层，双层口径分别落在两个缝里");

  const cols = [
    { x: 60, w: 288, label: "业务系统来源层", accent: P.pineMid },
    { x: 368, w: 268, label: "第一层口径", accent: P.pine },
    { x: 656, w: 288, label: "监管集市层", accent: P.pineMid },
    { x: 964, w: 268, label: "第二层口径", accent: P.pine },
    { x: 1252, w: 308, label: "一表通目标层", accent: P.pineMid },
  ];
  cols.forEach((c) => (b += lane(c.x, 118, c.w, 424, c.label, c.accent)));

  b += card({ x: 84, y: 156, w: 240, h: 76, title: "BusinessSystem", lines: ["ECIF · 信贷 · 核心 · 卡 · 票据"], titleSize: 13, lineSize: 10.8 });
  b += card({ x: 84, y: 252, w: 240, h: 76, title: "SourceTable", lines: ["可关联命名数据源"], titleSize: 13, lineSize: 10.8 });
  b += card({ x: 84, y: 348, w: 240, h: 118, title: "SourceField", lines: ["物理表名 / 字段名允许为空", "支持先做业务需求设计"], titleSize: 13, lineSize: 10.8 });
  b += edge([[204, 232], [204, 252]]);
  b += edge([[204, 328], [204, 348]]);

  b += card({ x: 392, y: 252, w: 220, h: 168, tone: "core", title: "SourceToMartMapping", lines: ["来源系统 · 表字段", "过滤 · 关联 · 优先级", "多系统合并 · 码值转换", "空值 · 异常 · 质量校验", "待确认问题"], align: "left", titleSize: 13, lineSize: 11.2, pad: 16 });
  b += text(502, 452, "业务口径 · 第一层", { size: 11.5, color: P.pine, weight: 600 });

  b += card({ x: 680, y: 156, w: 240, h: 76, title: "MartTable", lines: ["中间层表设计"], titleSize: 13, lineSize: 10.8, tone: "accent" });
  b += card({ x: 680, y: 252, w: 240, h: 168, title: "MartField", lines: ["标记「已有」", "或「建议新增」", "双层口径的枢纽", "可关联数据目录字段"], titleSize: 13, lineSize: 10.8, tone: "accent" });
  b += edge([[800, 232], [800, 252]]);

  b += card({ x: 988, y: 252, w: 220, h: 168, tone: "core", title: "MartToYbtMapping", lines: ["集市字段 · 取数口径", "过滤 · 关联", "码值转换 · 空值处理", "报送限制 · 校验规则", "待确认问题"], align: "left", titleSize: 13, lineSize: 11.2, pad: 16 });
  b += text(1098, 452, "业务口径 · 第二层", { size: 11.5, color: P.pine, weight: 600 });

  b += card({ x: 1276, y: 156, w: 260, h: 76, title: "TargetTable", lines: ["监管模板给定"], titleSize: 13, lineSize: 10.8 });
  b += card({ x: 1276, y: 252, w: 260, h: 168, title: "TargetField", lines: ["平台不发明目标字段", "需求文档目标清单", "字段级口径的最终落点"], titleSize: 13, lineSize: 10.8 });
  b += edge([[1406, 232], [1406, 252]]);

  // pipeline arrows through the gaps
  b += edge([[324, 407], [358, 407], [358, 336], [392, 336]]);
  b += edge([[612, 336], [680, 336]]);
  b += edge([[920, 336], [988, 336]]);
  b += edge([[1208, 336], [1276, 336]]);

  b += lane(60, 570, 700, 156, "场景与口径状态", P.pineMid);
  b += card({ x: 84, y: 604, w: 196, h: 96, title: "ProductScenario", lines: ["借记卡 · 信用卡 · 存款"], titleSize: 12.5, lineSize: 11 });
  b += card({ x: 296, y: 604, w: 200, h: 96, title: "业务口径", lines: ["ScenarioBusinessMapping"], titleSize: 12.5, lineSize: 11 });
  b += card({ x: 512, y: 604, w: 224, h: 96, title: "技术溯源", lines: ["ScenarioTechnicalLineage"], titleSize: 12.5, lineSize: 11 });
  b += edge([[280, 652], [296, 652]]);
  b += edge([[496, 652], [512, 652]]);

  b += lane(788, 570, 772, 156, "证据与版本 · 口径可审核的前提", P.gold);
  b += noteBlock(812, 616, ["· MappingEvidenceReference：26 种 evidence_type 直接挂双层口径，而非旧草稿", "· MappingVersion：审核通过时自动快照，删除口径同步清理", "· 审核门槛：final_content 非空且至少绑定一条证据"], { size: 11.8, gap: 25 });

  b += lane(60, 754, 1500, 78, "AI 边界", P.gold);
  b += text(84, 800, "AI 只写 ai_generated_content 与结构化草稿字段，绝不自动覆盖 final_content；只有显式 adopt-ai-draft 才进入正式口径。", { size: 12, color: P.sub, anchor: "start" });

  return { file: "09-业务数据分层", svg: svg(W, H, b) };
}

/* ---------------- 10. 前端结构 ---------------- */
function fig10() {
  const W = 1620, H = 848;
  let b = header(W, "10", "前端应用结构", "Next.js 15 App Router · 77 个页面 · 视图模型与轮询策略下沉为可测试的纯函数契约");

  b += lane(60, 118, 1500, 148, "应用外壳", P.pine);
  b += card({ x: 84, y: 152, w: 400, h: 96, title: "app/layout.tsx", lines: ["QueryProvider → ToastProvider", "AppShell → UnsavedChangesGuard"], titleSize: 13.5, lineSize: 11.5 });
  b += card({ x: 510, y: 152, w: 430, h: 96, title: "AppShell", lines: ["侧边栏分组导航 + 项目选择器", "顶栏用户会话 + 全局搜索"], titleSize: 13.5, lineSize: 11.5, tone: "accent" });
  b += card({ x: 966, y: 152, w: 570, h: 96, title: "navigation-contract.mjs", lines: ["按 capabilities + 项目权限过滤导航（technical · admin · uat · cockpit · audit）", "权限判定仍在后端，前端只控制可见性"], titleSize: 13.5, lineSize: 11.5, tone: "warn" });
  b += edge([[484, 200], [510, 200]]);
  b += edge([[940, 200], [966, 200]]);

  b += lane(60, 292, 1500, 236, "路由页面 · 77 个 page.tsx", P.pineMid);
  const pages = [
    ["核心任务", ["/workspace · /agent", "/lineage/nebula · /resources"]],
    ["需求与口径", ["/fields · /mart", "/semantics · /business-systems"]],
    ["数据资产", ["/catalog · /datasources", "/tasks · /quality"]],
    ["智能与知识", ["/knowledge/* · /ai-control/skills", "/model-profiles · /prompt-versions"]],
    ["交付与验收", ["/deliverables · /uat", "/work · /cockpit · /questions"]],
    ["系统", ["/projects · /admin", "/audit · /jobs · /notifications"]],
  ];
  pages.forEach(([t, l], i) => {
    const col = i % 3, row = Math.floor(i / 3);
    b += card({ x: 84 + col * 500, y: 326 + row * 92, w: 460, h: 78, title: t, lines: l, titleSize: 13, lineSize: 11, tone: "plain" });
  });

  b += lane(60, 554, 940, 200, "组件层 · frontend/components（68 个）", P.pine);
  const comps = [
    ["需求工作台 24 个", "生成 · 证据 · 快照 · 交付"],
    ["语义目录 13 个", "版本 · 绑定 · 关系"],
    ["通用反馈", "PageState · Toast · Modal"],
    ["图谱组件", "LineageGraph · Nebula"],
  ];
  comps.forEach(([t, l], i) => {
    const col = i % 2, row = Math.floor(i / 2);
    b += card({ x: 84 + col * 470, y: 588 + row * 78, w: 440, h: 66, title: t, lines: [l], titleSize: 12.5, lineSize: 11 });
  });

  b += lane(1026, 554, 534, 200, "契约层 · lib + hooks", P.gold);
  b += noteBlock(1050, 602, ["· api.ts：会话代次 + 401 续期复用 + 超时", "· *.mjs：视图模型 / 轮询 / 权限语言纯函数", "· hooks：useJobPolling · useAsyncAction", "· 契约可被 Node 原生测试直接覆盖"], { size: 11.8, gap: 30, color: P.sub });

  b += lane(60, 770, 1500, 60, "调用边界", P.pineMid);
  b += text(84, 810, "前端与 API 不同源：导出文件名与产物身份头必须在后端 expose_headers 中显式暴露，否则浏览器读不到 → 静默缺陷。", { size: 12, color: P.sub, anchor: "start" });

  b += edge([[780, 266], [780, 292]], { dashed: true, marker: "arrowFaint" });
  b += edge([[780, 528], [780, 554]], { dashed: true, marker: "arrowFaint" });

  return { file: "10-前端应用结构", svg: svg(W, H, b) };
}

const OUT = process.argv[2];
fs.mkdirSync(OUT, { recursive: true });
for (const f of [fig1, fig2, fig3, fig4, fig5, fig6, fig7, fig8, fig9, fig10]) {
  const { file, svg: s } = f();
  fs.writeFileSync(path.join(OUT, `${file}.svg`), s);
  console.log("wrote", file, s.length);
}
