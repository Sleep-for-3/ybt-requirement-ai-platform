# 监控、告警与容量压测 Runbook（阶段 3）

## 1. 指标抓取与面板（Prometheus / Grafana）

后端原生暴露 OpenMetrics/Prometheus `text/plain; version=0.0.4` 端点 `GET /metrics`（`ENVIRONMENT=production` 时需平台管理员 Bearer Token）：

| 指标名 | 类型 | 说明 |
| --- | --- | --- |
| `ybt_http_requests_total{method,route,status}` | counter | 按方法/路由/状态码统计 HTTP 请求数（计算 QPS 与 5xx 错误率） |
| `ybt_http_request_duration_seconds_bucket{method,route,le}` | histogram | HTTP 响应延迟直方图（PromQL `histogram_quantile(0.50/0.95/0.99, ...)`） |
| `ybt_rag_stage_duration_seconds_bucket{stage,le}` | histogram | RAG 全链路分阶段耗时：`query_plan`、`retrieval`、`llm_generate`、`citation_judge`、`total` |
| `ybt_llm_calls_total{provider,model,outcome}` | counter | 模型调用结果计数（`ok`/`degraded`/`error`），用于监控降级率 |
| `ybt_rag_answers_total{status,verification}` | counter | 问答状态与引用裁判校验分布（`grounded`/`needs_confirmation`/`degraded`） |
| `ybt_background_jobs_total{status}` | gauge | 按状态统计后台任务数 |
| `ybt_background_jobs_queue_depth` | gauge | 当前活跃队列深度（`queued + running`） |

此外，每次 `grounded_answer()` 均在 `execution_metadata.stage_timings_ms` 与 `app.rag.trace` 结构化日志中输出同一次 `request_id` 关联的 5 阶段耗时（毫秒），可直接对接 ELK/Loki 或 OpenTelemetry Collector。

## 2. 告警规则与多进程汇总

多进程部署（例如 `uvicorn --workers 4`）时，配置环境变量 `YBT_METRICS_DIR`（或 `PROMETHEUS_MULTIPROC_DIR`）指向共享临时目录，各 worker 进程会将计数器和直方图原子落盘并在 `/metrics` 渲染时合并输出；部署前请清空该目录中遗留的旧 PID 文件。PromQL 告警全部使用 `sum by (...)` / `max(...)` 聚合以兼容多实例抓取。

标准 Prometheus 告警规则已固化于 [prometheus-alerts.yml](prometheus-alerts.yml)：
- `YbtHighHttp5xxRate`：5 分钟内 HTTP 5xx > 2%（critical；含显式 5xx 与未捕获 500 异常，均携带 `X-Request-ID`）
- `YbtHighSearchP95Latency`：混合检索 P95 > 3.0s（warning）
- `YbtHighAskP95Latency`：有据问答 P95 > 15.0s（warning）
- `YbtHighAskDegradationRate`：问答降级率 > 5%（critical）
- `YbtHighLlmDegradationRate`：模型降级/异常率 > 5%（critical）
- `YbtBackgroundJobQueueBacklog`：队列深度 > 50 持续 10 分钟（warning）
- `YbtCitationJudgeStageSlow`：引用裁判阶段 P95 > 30s（warning）

## 3. 故障注入与值班处置 SOP

1. **LLM 网关超时 / 503**：
   - 预期行为：问答接口返回 `HTTP 200` + `answer_status="degraded"` + `trustworthiness.grade="D"`，绝不抛出 500，且评测链路严格按 0 分处理，不计入已验证正确分母。
   - 处置：检查 `LLM_BASE_URL` 连通性与配额；必要时切换备用模型 Profile。
2. **Milvus 宕机 / 不可达**：
   - 预期行为：`/health/ready` 返回 `HTTP 503`；混合检索显式失败或按降级策略可观测，绝不静默返回错误数据。
   - 处置：检查 `ybt-dev-milvus-1` / `etcd` / `minio` 容器健康并验证 active 索引集合。
3. **Redis / Celery Broker 断连**：
   - 预期行为：`CeleryTaskQueue.stage()` 保证作业行先落库（`status="queued"`, `dispatched_at=NULL`），断连期间不丢任务；Broker 恢复后由补偿扫描 `dispatch_undelivered()` 自动重投。
   - 处置：恢复 Redis 后观察 `ybt_background_jobs_queue_depth` 消化趋势。

所有三类故障均已固化为自动化回归测试 `backend/tests/test_fault_injection_resilience.py`。

## 4. 容量压测执行（P0-2 / Q04）

检索（`hybrid_search`）与问答（`grounded_ask`）分别执行独立的 P95、错误率与降级率门禁，任何一项超标或出现 100% 降级均返回非零退出码 `2`。压测须通过 `--cache-state cold|warm` 区分冷启动与预热后的观测结果：

```bash
cd ai-platform
export YBT_TEST_TOKEN="<access-token>"
python3 scripts/load_test_capacity.py \
  --base-url http://127.0.0.1:8011 \
  --project-id 9 \
  --mode all \
  --cache-state warm \
  --requests 30 \
  --concurrency 6 \
  --max-p95-ms 3000 \
  --max-error-rate 0.02 \
  --max-degraded-rate 0.05 \
  --max-ask-p95-ms 15000 \
  --max-ask-error-rate 0.02 \
  --max-ask-degraded-rate 0.05 \
  --output .local-run/capacity-report.json
```

退出码 `0` 表示检索与问答的延迟、错误率与降级率均达标，`2` 表示触发容量门禁阈值。

## 5. 首轮实测容量基线（2026-12-20，单 Uvicorn 进程 + 隔离 PG16 + 真实 BGE + 真实 Milvus）

| 场景 | 请求数 | 并发度 | 错误率 | 降级率 | RPS | P50 (ms) | P95 (ms) | 结论与建议 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `health_live` | 30 | 6 | 0.00% | 0.00% | 31.41 | 12.47 | 881.21 | 达标（≤ 3000 ms） |
| `hybrid_search` | 24 | 6 | 0.00% | 0.00% | 2.12 | 655.45 | 9209.77 | 零错误；单进程首轮冷连接推高 P95，生产建议 `--workers 4`、Milvus 连接预热与多实例水平扩展 |

同时实测 `/metrics` 端点在真实请求后正常输出 `ybt_http_request_duration_seconds_bucket` 与 `ybt_background_jobs_queue_depth`。
