---
gsd_state_version: 1.0
milestone: v2.1
milestone_name: Business Answer Accuracy & Release Readiness
current_phase: "phase-5-complete"
current_phase_name: full-upgrade-plan-completed
status: completed
stopped_at: "2026-12-20 升级计划阶段 0–5 全部工程项完成验收：阶段 0 清理与第 18 轮提交；阶段 1 冻结 60 题 business_verified 数据集并达标（Top-5 100%、Top-1 100%、引用支持 100%、回答正确率 86.67%）；阶段 2 P1-6 异步草稿、P1-7 主动续期、P1-4 PG16 兼容测试、P0-3 全量权限矩阵与 runtime_helpers 拆分；阶段 3 Prometheus 直方图、RAG 5 阶段 Trace、三类故障注入与 P0-2 实测压测基线；阶段 4 P0-6 PG16 迁移与回滚指纹全一致（160 表/940 索引，SHA256 128ffec0...）、P0-1 1050 脚本单 revision 同步演练通过、P0-5 上线与密钥轮换手册落盘；阶段 5 完成 ADR-001（状态机 vs LangGraph 对比决策）与 Agent 端到端评测契约模块"
last_updated: "2026-12-20T00:40:00+08:00"
last_activity: 2026-12-20
last_activity_desc: >-
  实际分支 codex/nightly-20261214-2330。
  本文件下方 Phase 11 段落是 2026-08-25 历史快照，保留不改；
  最新规划与验收依据以 docs/upgrade/17-*、18-* 及 docs/release/生产发布检查清单.md 为准。
progress:
  total_phases: 4
  completed_phases: 4
  total_plans: 24
  completed_plans: 24
---

# Project State

## Project Reference

See: `.planning/PROJECT.md` (updated 2026-08-20)

**Core value:** 监管语义、口径、证据、血缘和治理关系是核心资产，AI 不能越过人工确认。
**Current focus (2026-10-21 修正):** VNext 银行监管数据智能平台升级（分支 dsh/banking-semantic-agent-v2，HEAD 7495676）。
下文 Phase 11 段落是 2026-08-25 历史状态，保留作为历史存档。

## Current Position（历史快照，2026-08-25）

Phase: 11 (semantic-catalog-ui) — EXECUTING
Plan: 9 of 9
Status: Phase complete — ready for verification
Last activity: 2026-08-25 — Phase 11 execution started

Progress: [██████████] 100%

## Performance Metrics

**Velocity:**

- Total plans completed: 8
- Average duration: 54m
- Total execution time: 7h 14m

**Per-Plan Metrics:**

| Plan | Duration | Tasks | Files |
|------|----------|-------|-------|
| Phase 09 P01 | 40m | 3 tasks | 15 files |
| Phase 09 P02 | 23m | 2 tasks | 4 files |
| Phase 09 P03 | 1h 2m | 3 tasks | 9 files |
| Phase 09 P04 | 35min | 3 tasks | 5 files |
| Phase 10 P01 | 45min | 3 tasks | 6 files |
| Phase 10 P02 | 57min | 3 tasks | 4 files |
| Phase 10 P03 | 1h 22m | 3 tasks | 7 files |
| Phase 10 P04 | 1h 30m | 3 tasks | 10 files |
| Phase 10 P05 | 38 min | 2 tasks | 7 files |
| Phase 10 P07 | 9 min | 2 tasks | 5 files |
| Phase 10 P06 | 16 min | 2 tasks | 5 files |
| Phase 11-semantic-catalog-ui P01 | 16min | 2 tasks | 7 files |
| Phase 11-semantic-catalog-ui P02 | 27min | 3 tasks | 14 files |
| Phase 11-semantic-catalog-ui P04 | 26min | 3 tasks | 4 files |
| Phase 11-semantic-catalog-ui P03 | 29min | 3 tasks | 14 files |
| Phase 11 P07 | 47min | 3 tasks | 7 files |
| Phase 11 P08 | 49 min | 2 tasks | 2 files |
| Phase 11 P09 | 45 min | 3 tasks | 1 files |

## Accumulated Context

### Decisions

- [Phase 8]: Semantic scope is project-first and institution-aware; global sharing is deferred.
- [Phase 8]: formal semantic index remains untouched and separate.
- [Phase 8]: PostgreSQL/SQLite adjacency tables and bounded traversal; no graph database.
- [Phase 8]: Existing entities become binding targets; no duplicate Metadata/Lineage/Knowledge models.
- [Phase 9]: Rejected/deprecated semantic rows are audit-only and never trusted or candidate business facts.
- [Phase 9]: SemanticConcept is stable identity; SemanticConceptVersion is canonical governed temporal meaning, with legacy Concept fields as a same-transaction compatibility projection.
- [Phase 9]: RegulatoryContext is a projection-only contract with separate authority/state/provenance and deterministic conflicts/open questions.
- [Phase 9]: Trusted semantic reads remain confirmed-only; candidate mode explicitly adds draft and ai_suggested while rejected/deprecated remain audit-only.
- [Phase 9]: SemanticConceptVersion is canonical temporal meaning and legacy Concept fields are a same-transaction compatibility projection.
- [Phase 9]: The additive effective version route is declared before the dynamic version-id route and uses inclusive date intervals.
- [Phase 9]: Migration 202608200016 bootstraps one version_no=1 per legacy Concept using created_at or fixed 2026-08-20 fallback without fabricated history.
- [Phase 9]: RegulatoryContext requests exclude institution_id; output facts must match the derived project and institution scope.
- [Phase 9]: Formal and human-confirmed sources share the highest authority tier; authority and FactState remain independent.
- [Phase 9]: Retrieved facts require RetrievalLog provenance and matching knowledge confidentiality.
- [Phase 9]: CTX spec-less records remain test-only planning metadata and never enter runtime context output.
- [Phase 9]: RegulatoryContextBuilder accepts only a PermissionService-authorized Project and derives institution scope only from it.
- [Phase 9]: Raw lineage and persisted mapping/scenario lineage use distinct verification predicates based only on real model fields.
- [Phase 9]: Context candidates use seven explicit ranking tiers with caps after stable full sorting; the acceptance collector budget is 21 SQL statements.
- [Phase 9]: Institution-scoped and restricted knowledge fail closed to their owner project; bank_name is never an authorization identity.
- [Phase 9]: Mapping audit rows stay absent, while draft and ai_suggested rows remain explicit state-preserving candidates only.
- [Phase 9]: Effective semantic versions resolve in one batched query using the same inclusive trusted policy as the single resolver.
- [Phase 09]: RegulatoryContext API uses explicit project.view authorization and the canonical authorized-Project builder handoff.
- [Phase 09]: Existing semantic.py mode propagation remains unchanged; regression coverage proves Phase 8 route compatibility.
- [Phase 09]: PostgreSQL 016 offline compilation passes, but live PostgreSQL remains a mandatory staging gate because localhost was unavailable.
- [Phase 10]: Shared RegulatoryContext is the sole generator shared-fact seam; each task builds it exactly once in candidate mode with no legacy fallback.
- [Phase 10]: CatalogColumn projection is limited to enabled same-project evidence or verified-lineage links with one fixed query.
- [Phase 10]: Physical output accepts only exact Context-whitelisted tuples or the unchanged canonical task tuple.
- [Phase 10]: Question merge preserves the human prefix byte-for-byte and appends stable CTX and AI provenance markers.
- [Phase 10]: Both double-layer generators use one immutable RegulatoryContext projection and no legacy shared-fact fallback.
- [Phase 10]: Model attempts commit before a fresh short actor-PermissionService-Project-task snapshot transaction applies any draft.
- [Phase 10]: Mart-to-YBT approved upstream rules are point-in-time Context facts and are not part of the local stale snapshot.
- [Phase 10]: Generation never mutates final_content or formal review state; explicit adoption and review remain human governance boundaries.
- [Phase 10]: Scenario business and technical generation share only the authorized RegulatoryContext seam while retaining distinct snapshots, prompts, outputs, renderers, and apply policies.
- [Phase 10]: Queued authority is reconstructed only from an active persisted User as an explicitly non-legacy frozen Principal; missing, zero, disabled, and revoked identities fail closed.
- [Phase 10]: Scenario generation performs Context and model work without row locks, then revalidates actor and permission before fixed Project-to-task locks and complete snapshot comparison.
- [Phase 10]: Technical physical identifiers require an exact current or same-Context tuple; refused tuples preserve current physical fields and add a stable governed question.
- [Phase 10]: Queued security, readiness, governance, and stale outcomes use bounded blocked codes and per-item commits rather than content-bearing failures or legacy retry paths.
- [Phase 10]: Query regression uses a positive post-warm-up measured baseline, exact +1 Catalog enrichment delta, and invariant growth; historical 21/22 counts are comparison data, not ceilings.
- [Phase 10]: Scenario technical profile evidence remains bounded resolver-candidate provenance frozen into the current-lineage typed projection; it never becomes trusted evidence or a shared-fact fallback.
- [Phase 10]: Only the two exact documented Windows node IDs with matching signatures qualify as pre-existing; the maximum backend suite may deselect those nodes and nothing broader.
- [Phase 10]: SQLite qualification does not imply PostgreSQL parity; live production-driver row-lock and concurrent-commit behavior remains an explicit staging gate while PostgreSQL is unavailable.
- [Phase 11]: Resolve canonical confirmed versions once for the project-scoped population, then derive search, filters, facets, and pagination from that same population.
- [Phase 11]: Require audit.read before audit DTO construction and replace unreadable binding targets with a type-only restricted union before serialization.
- [Phase 11]: Keep lifecycle status, review workflow state, and open-question counts as separate catalog fields.
- [Phase 11]: Keep the browser URL as durable catalog state: search commits on submit while filters, view, audit, and pagination update canonically.
- [Phase 11]: Include every server-affecting parameter in request identity, abort superseded work, and reject late responses before state commit.
- [Phase 11]: Keep server totals and facets authoritative while lifecycle, pending review, and explicit server-confirmed audit mode remain separate UI signals.
- [Phase 11]: Resolve semantic detail formal meaning only from canonical SemanticConceptVersion; keep missing confirmed meaning null and candidates separate.
- [Phase 11]: Authorize optional semantic detail regions independently and preserve safe visible-project 403 versus hidden-project 404 behavior.
- [Phase 11]: Construct type-only restricted semantic references before serialization so protected identifiers and metadata never enter response DTOs.
- [Phase 11]: Keep rejected and deprecated semantic rows audit-only behind audit.read and mark audit events non-current.
- [Phase 11]: Retain existing semantic indexes because the measured 701-concept SQLite plan used an existing project index with seven statements and sub-threshold latency.
- [Phase 11]: Keep formal meaning exclusively on the server-selected confirmed SemanticConceptVersion; candidate and AI content render only in explicit non-formal regions.
- [Phase 11]: Bind every shell and region response to project, concept, date, audit mode, and region identity before committing or rendering it.
- [Phase 11]: Use the backend discriminated restricted reference as a type-only render branch so protected identifiers and metadata never enter links or accessibility text.
- [Phase 11]: Share tab, panel, retry, disclosure, redaction, and chain contracts between production React components and direct Node tests.
- [Phase ?]: Phase 11: Exact /lineage query authorization requires one selector plus from=semantics and a matching semanticConceptId, with approved href bytes preserved unchanged.
- [Phase ?]: Phase 11: Restricted detail references render from entity_type and restricted=true only; readable unsupported destinations remain separate nonnavigable text.
- [Phase ?]: Phase 11: Conflict and evidence disclosures derive stable IDs from domain keys and keep independent component-local expansion state with exact expanded text.
- [Phase 11]: Phase 11 Plan 08 uses a dependency-free CDP harness over the real /semantics and /semantics/42 routes with intercepted deferred API responses.
- [Phase 11]: Phase 11 Plan 08 treats browser lifecycle cleanup as correctness: bounded CDP commands, child exits, profile removal, and signal cleanup.
- [Phase ?]: Phase 11 Plan 09 keeps the executor-owned qualification ledger separate from the canonical security and UI review workflows.
- [Phase ?]: Phase 11 Plan 09 records the exact relative-PYTHONPATH high-risk command failure and the repository-root environment-only correction without changing source.
- [Phase ?]: Phase 11 Plan 09 requires exactly 43 PASS evidence rows with existing production paths, named commands/tests, and anchored evidence artifacts.

### Pending Todos

None.

### Blockers/Concerns

- v1.0 frontend changes are still uncommitted and must be preserved during backend work.
- No PostgreSQL service is guaranteed locally; dialect correctness must be covered by migration construction and SQLite execution, with PostgreSQL runtime verification documented if unavailable.
- The final unfiltered backend suite has 404 passing tests and only the same two pre-existing Windows-only failures (ACL inspection and interactive lifecycle-script timeout); the maximum suite passes 404 tests when exactly those two nodes are deselected.

## Deferred Items

| Category | Item | Status | Deferred At |
|----------|------|--------|-------------|
| SQL | Full SQL Generator | future | v2.0 start |
| Scope | Institution/global shared concept publication | future | v2.0 start |

## Session Continuity

Last session: 2026-08-25T12:44:22.866Z
Stopped at: Completed 11-09-PLAN.md
Resume file: None
