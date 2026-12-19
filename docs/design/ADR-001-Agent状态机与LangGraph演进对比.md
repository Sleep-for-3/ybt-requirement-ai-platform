# ADR-001：自研 Agent 状态机与 LangGraph 演进对比决策

- **状态**：已采纳（2026-12-20）
- **背景**：平台当前已完成基于自研纯状态机（`app/services/agent/state_machine.py`）、人工确认门禁策略（`gate_policy.py`）、持久化 Outbox 续跑（`runtime.py` + `runtime_helpers.py`）和工具注册表（`tools/registry.py`）的受治理 Agent 运行时。进入阶段 5 需要评估：是否把自研状态机迁移到 LangGraph，还是继续保留自研核心并仅借鉴其设计模式。

---

## 1. 现状与核心约束（银行监管场景）

本平台并非通用聊天机器人，而是面向**银行一表通监管报送**的强治理协作平台，具备 4 项不可妥协的工程约束：

1. **强数据库事务一致性（Outbox 语义）**：人工决策（`AgentHumanDecision`）与后续恢复作业（`BackgroundJob`）必须在同一个 PostgreSQL 事务内原子提交（见 `runtime.py::_stage_continuation`），断电/Broker 断连不能丢任务也不能重复执行。
2. **细粒度多机构 RBAC + 租约栅栏**：每个步骤与工具调用都受 `PermissionService`、机构停用 fail-closed 与任务租约（`AttemptAuthority`）约束；人工审核人批准门禁时，续跑作业仍归属任务发起人责任链。
3. **审计可回放与严格状态合法性**：7 态步骤状态机（`STEP_TRANSITIONS`）与 8 态任务状态机（`TASK_TRANSITIONS`）对非法跃迁直接抛 `AgentStateError`，并保留每步 `input_hash`、`context_hash`、`evidence_refs_json`、`model_execution` 与 `token_usage_json`（脱敏）。
4. **低依赖与内网可控**：银行内网部署要求依赖锁定（`requirements.lock.txt`）与零黑盒升级风险。

---

## 2. 方案对比：自研状态机 vs 全面迁移 LangGraph

| 维度 | 保留自研状态机 + 吸收 LangGraph 模式（推荐） | 全面迁移至 LangGraph |
| --- | --- | --- |
| **PostgreSQL 事务与 Outbox 集成** | ✅ 原生复用 SQLAlchemy Session 与 `BackgroundJob` 同事务提交 | ⚠️ LangGraph Checkpointer 独立维护 checkpoint 表，与业务 `AgentHumanDecision` 跨表一致性需额外封装 |
| **人工确认门禁（Human-in-the-Loop）** | ✅ 已有 `waiting_human` + 4 类决策（`approve`/`reject`/`edit_and_approve`/`request_reanalysis`）+ 独立工作流审核 | ✅ 原生 `interrupt()` / `Command(resume=...)` 语义优雅，但仍需映射回平台 RBAC 与审核流 |
| **多机构隔离与合规审计** | ✅ 现有 300+ 测试与 CI 门禁已锁死；全链路无第三方黑盒状态序列化（pickle/msgpack 安全审查压力小） | ⚠️ 需审查 Checkpointer 序列化内容是否夹带敏感字段、租户隔离字段与密级策略 |
| **迁移成本与回归风险** | ✅ 低；增量拆分 `runtime.py`（已抽出 `runtime_helpers.py`）即可持续降低复杂度 | ❌ 高；重写 `runtime.py`（1900+ 行）+ 全部 Agent 集成测试，易引入权限/租约回归 |
| **图编排扩展能力** | 🟡 当前为线性/重规划计划（`MAX_REPLANS_PER_TASK=3`），如需复杂并行子图需补 DAG 调度器 | ✅ 原生支持条件边、并行分支（Send API）、子图与 Studio 可视化 |

---

## 3. 架构决策（Decision）

**决策：不进行全量框架替换；继续以自研 `state_machine.py` + `gate_policy.py` + SQLAlchemy Outbox 为生产运行时核心，同时定向吸收 LangGraph 的 3 项优秀工程模式：**

1. **标准化 Checkpoint 快照与轨迹回放视图**：基于现有 `AgentStep`、`AgentToolCall`、`AgentHumanDecision` 持久化记录，提供按 `plan_version` 与 `step_id` 的确定性只读时间线回放（不依赖框架私有序列化）。
2. **显式中断/恢复契约统一**：保持 `waiting_human` + `DECISION_STEP_TARGET` 作为唯一人机协同边界，继续将 `runtime.py` 按职责拆分为 `runtime_helpers.py`（已完成）、`runtime_continuation.py` 与 `runtime_trace.py`。
3. **Agent 级端到端评测门禁**：引入 `app/services/evaluation/agent_accuracy.py`（任务成功率 ≥85%、工具调用准确率 ≥90%、拒答与人工门禁质量 ≥95%），与阶段 1 的 RAG 准确率门禁形成双层质量护栏。

---

## 4. 触发重评条件

仅当未来出现以下业务诉求时，再重新评估引入 LangGraph 作为子图编排引擎：
- 需要跨 5 个以上异构专家 Agent 的动态并行协商与长周期多轮子图协作；
- 且 LangGraph Postgres Checkpointer 支持原生关系型字段级密级脱敏与业务事务共享连接。
