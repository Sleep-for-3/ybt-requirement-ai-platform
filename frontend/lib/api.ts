/**
 * 轻量 API 客户端：会话令牌管理 + fetch 封装。
 * 领域类型定义见 lib/types.ts，从这里统一重导出。
 */

// `BrowserAuthEnvironment` 只是类型：显式 `type` 修饰符让 Node 的类型抹除正确省略它，
// 否则原生 ESM 会报 “does not provide an export named”。
import { ApiError, type BrowserAuthEnvironment, normalizeRequestError, readApiResponse, shouldRefreshSession, throwApiError } from "./http-response.mjs";
import { clearQueryCache } from "./query-client";
import { DEFAULT_REQUEST_TIMEOUT_MS, requestTimeoutMs } from "./request-timeout.mjs";

export * from "./types";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000/api";
const ACCESS_TOKEN_KEY = "ybt:access-token";
const REFRESH_TOKEN_KEY = "ybt:refresh-token";
const ACCESS_EXPIRES_AT_KEY = "ybt:access-expires-at";
const AUTH_SYNC_CHANNEL = "ybt-auth-session";
const AUTH_SYNC_STORAGE_KEY = "ybt:auth-sync-event";
const DEFAULT_PROACTIVE_LEAD_MS = 20_000;
const MAX_PROACTIVE_LEAD_MS = 60_000;
const MIN_PROACTIVE_LEAD_MS = 5_000;
let developmentRequestSequence = 0;
let proactiveRefreshTimer: ReturnType<typeof setTimeout> | null = null;
let authChannel: BroadcastChannel | null = null;
let authSyncInitialized = false;

/**
 * C01: 会话代次（session epoch）。
 *
 * 每次会话转换（登录写入 / 退出清理 / 401 清理）都会自增代次。任何在代次 N 上发起的请求或续期，
 * 只能在其代次仍然等于当前代次时写回会话；否则就是“旧账号的晚到响应”，必须被丢弃——
 * 既不能用它覆盖新账号的令牌，也不能用它清理新账号的会话。
 */
let sessionEpoch = 0;
let sessionAbortController = new AbortController();
const sessionChangeListeners = new Set<() => void>();

export function currentSessionEpoch(): number {
  return sessionEpoch;
}

export function onSessionChange(listener: () => void): () => void {
  sessionChangeListeners.add(listener);
  return () => {
    sessionChangeListeners.delete(listener);
  };
}

function sessionChangedError(): ApiError {
  return new ApiError("会话已切换或已退出，旧请求已中止", 0, "session_changed");
}

function advanceSessionEpoch() {
  sessionEpoch += 1;
  refreshInFlight = null;
  clearProactiveRefreshTimer();
  const previousController = sessionAbortController;
  sessionAbortController = new AbortController();
  previousController.abort();
  for (const listener of Array.from(sessionChangeListeners)) {
    try {
      listener();
    } catch {
      // 单个监听器异常不得阻断会话切换清理。
    }
  }
}

// C01/R01/D04: 写入令牌与“会话身份是否切换”是两件事，必须分开：
//   * saveSession —— **身份转换**（登录、切换账号）：自增身份代次、中止旧代次在飞请求/轮询、
//     清空查询缓存并作废在飞续期；
//   * writeTokens —— 同一身份内的**令牌轮换**（正常续期）：只条件更新令牌，不动身份代次。
export function saveSession(accessToken: string, refreshToken: string, expiresInSeconds?: number) {
  const prevRefreshToken = readRefreshToken();
  advanceSessionEpoch();
  clearQueryCache();
  ensureAuthSyncListeners();
  writeTokens(accessToken, refreshToken, expiresInSeconds);
  if (prevRefreshToken && prevRefreshToken !== refreshToken) {
    broadcastAuthSync({ type: "session_logged_out", prevRefreshToken });
  }
}

function parseJwtExpiryMs(token: string): number | null {
  try {
    const parts = token.split(".");
    if (parts.length !== 3) return null;
    const base64 = parts[1].replace(/-/g, "+").replace(/_/g, "/");
    const padded = base64.padEnd(base64.length + ((4 - (base64.length % 4)) % 4), "=");
    const decoded =
      typeof atob === "function"
        ? atob(padded)
        : Buffer.from(padded, "base64").toString("utf8");
    const payload = JSON.parse(decoded) as { exp?: unknown };
    return typeof payload?.exp === "number" && Number.isFinite(payload.exp) ? payload.exp * 1000 : null;
  } catch {
    return null;
  }
}

function resolveExpiresAtMs(accessToken: string, expiresInSeconds?: number): number | null {
  if (typeof expiresInSeconds === "number" && Number.isFinite(expiresInSeconds) && expiresInSeconds > 0) {
    return Date.now() + Math.floor(expiresInSeconds * 1000);
  }
  return parseJwtExpiryMs(accessToken);
}

function proactiveLeadMs(expiresInSeconds?: number): number {
  if (typeof expiresInSeconds === "number" && Number.isFinite(expiresInSeconds) && expiresInSeconds > 0) {
    const quarter = Math.floor(expiresInSeconds * 1000 * 0.25);
    return Math.min(MAX_PROACTIVE_LEAD_MS, Math.max(MIN_PROACTIVE_LEAD_MS, quarter));
  }
  return DEFAULT_PROACTIVE_LEAD_MS;
}

function readAccessExpiresAtMs(): number | null {
  if (typeof window === "undefined") return null;
  const raw = sessionStorage.getItem(ACCESS_EXPIRES_AT_KEY);
  if (raw) {
    const parsed = Number(raw);
    if (Number.isFinite(parsed) && parsed > 0) return parsed;
  }
  const token = sessionStorage.getItem(ACCESS_TOKEN_KEY);
  return token ? parseJwtExpiryMs(token) : null;
}

function clearProactiveRefreshTimer() {
  if (proactiveRefreshTimer !== null) {
    clearTimeout(proactiveRefreshTimer);
    proactiveRefreshTimer = null;
  }
}

function scheduleProactiveRefresh(expiresAtMs: number | null, expiresInSeconds?: number) {
  clearProactiveRefreshTimer();
  if (typeof window === "undefined" || expiresAtMs === null) return;
  const lead = proactiveLeadMs(expiresInSeconds);
  const delayMs = Math.max(0, expiresAtMs - Date.now() - lead);
  const scheduledEpoch = sessionEpoch;
  const timer = setTimeout(() => {
    proactiveRefreshTimer = null;
    if (scheduledEpoch !== sessionEpoch || !readRefreshToken()) return;
    void refreshSession();
  }, delayMs);
  if (typeof timer === "object" && timer !== null && "unref" in timer && typeof timer.unref === "function") {
    timer.unref();
  }
  proactiveRefreshTimer = timer;
}

type AuthSyncMessage =
  | {
      type: "tokens_refreshed";
      prevRefreshToken: string;
      accessToken: string;
      refreshToken: string;
      expiresAtMs: number | null;
      expiresInSeconds?: number;
    }
  | {
      type: "session_logged_out";
      prevRefreshToken: string;
    };

function applyCrossTabAuthSync(message: AuthSyncMessage | null | undefined) {
  if (!message || typeof window === "undefined") return;
  const currentRefresh = readRefreshToken();
  if (!currentRefresh || currentRefresh !== message.prevRefreshToken) return;
  if (message.type === "tokens_refreshed") {
    writeTokens(message.accessToken, message.refreshToken, message.expiresInSeconds, message.expiresAtMs);
  } else if (message.type === "session_logged_out") {
    clearSession();
  }
}

function broadcastAuthSync(message: AuthSyncMessage) {
  if (typeof window === "undefined") return;
  try {
    ensureAuthSyncListeners();
    authChannel?.postMessage(message);
  } catch {
    // 跨标签页通道不可用时忽略，不影响当前标签页。
  }
  try {
    if (typeof window.localStorage !== "undefined") {
      window.localStorage.setItem(AUTH_SYNC_STORAGE_KEY, JSON.stringify({ ...message, ts: Date.now() }));
      window.localStorage.removeItem(AUTH_SYNC_STORAGE_KEY);
    }
  } catch {
    // 无 localStorage 或隐私模式限制时静默降级。
  }
}

function ensureAuthSyncListeners() {
  if (authSyncInitialized || typeof window === "undefined") return;
  authSyncInitialized = true;
  if (typeof BroadcastChannel !== "undefined") {
    try {
      authChannel = new BroadcastChannel(AUTH_SYNC_CHANNEL);
      const refAware = authChannel as BroadcastChannel & { unref?: () => void };
      refAware.unref?.();
      authChannel.onmessage = (event: MessageEvent<AuthSyncMessage>) => {
        applyCrossTabAuthSync(event?.data);
      };
    } catch {
      authChannel = null;
    }
  }
  if (typeof window.addEventListener === "function") {
    window.addEventListener("storage", (event: StorageEvent) => {
      if (event.key !== AUTH_SYNC_STORAGE_KEY || !event.newValue) return;
      try {
        applyCrossTabAuthSync(JSON.parse(event.newValue) as AuthSyncMessage);
      } catch {
        // 忽略格式异常的跨标签页事件。
      }
    });
  }
}

function writeTokens(
  accessToken: string,
  refreshToken: string,
  expiresInSeconds?: number,
  explicitExpiresAtMs?: number | null
) {
  sessionStorage.setItem(ACCESS_TOKEN_KEY, accessToken);
  sessionStorage.setItem(REFRESH_TOKEN_KEY, refreshToken);
  const expiresAtMs =
    explicitExpiresAtMs !== undefined ? explicitExpiresAtMs : resolveExpiresAtMs(accessToken, expiresInSeconds);
  if (expiresAtMs !== null) {
    sessionStorage.setItem(ACCESS_EXPIRES_AT_KEY, String(expiresAtMs));
    scheduleProactiveRefresh(expiresAtMs, expiresInSeconds);
  } else {
    sessionStorage.removeItem(ACCESS_EXPIRES_AT_KEY);
    clearProactiveRefreshTimer();
  }
}

export function clearSession() {
  advanceSessionEpoch();
  sessionStorage.removeItem(ACCESS_TOKEN_KEY);
  sessionStorage.removeItem(REFRESH_TOKEN_KEY);
  sessionStorage.removeItem(ACCESS_EXPIRES_AT_KEY);
  clearQueryCache();
}
export function hasSession() {
  return typeof window !== "undefined" && Boolean(sessionStorage.getItem(ACCESS_TOKEN_KEY));
}

function authHeaders(extra: Record<string, string> = {}): Record<string, string> {
  const token = typeof window !== "undefined" ? sessionStorage.getItem(ACCESS_TOKEN_KEY) : null;
  return token ? { ...extra, Authorization: `Bearer ${token}` } : extra;
}

function browserAuthEnvironment(startedEpoch: number): BrowserAuthEnvironment | undefined {
  if (typeof window === "undefined") return undefined;
  return {
    location: window.location,
    sessionStorage: window.sessionStorage,
    // C01: 401 清理只有在发起该请求的会话代次仍是当前代次时才允许执行。
    isCurrentSession: () => startedEpoch === sessionEpoch
  };
}

function readRefreshToken(): string | null {
  return typeof window !== "undefined" ? sessionStorage.getItem(REFRESH_TOKEN_KEY) : null;
}

/**
 * 并发 401 共享同一次续期，避免刷新令牌被轮换两次后自我失效。
 * C01: 每次续期都固定它所属的会话代次与刷新令牌；晚到的结果不得写回已经不是当前会话的存储。
 */
let refreshInFlight: { epoch: number; promise: Promise<boolean> } | null = null;

async function performSessionRefresh(identityEpoch: number, refreshToken: string): Promise<boolean> {
  try {
    const response = await fetch(`${API_BASE}/auth/refresh`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: refreshToken })
    });
    if (!response.ok) return false;
    const session = (await response.json()) as {
      access_token?: string;
      refresh_token?: string;
      expires_in?: number;
    };
    if (!session?.access_token || !session?.refresh_token) return false;
    // C01 核心：晚到的续期响应不得覆盖已切换/已退出的新会话。
    if (identityEpoch !== sessionEpoch) return false;
    if (readRefreshToken() !== refreshToken) return false;
    // R01: 同一身份内的令牌轮换 —— 不改变身份代次，续期成功后原请求仍可重放。
    const expiresAtMs = resolveExpiresAtMs(session.access_token, session.expires_in);
    writeTokens(session.access_token, session.refresh_token, session.expires_in, expiresAtMs);
    broadcastAuthSync({
      type: "tokens_refreshed",
      prevRefreshToken: refreshToken,
      accessToken: session.access_token,
      refreshToken: session.refresh_token,
      expiresAtMs,
      expiresInSeconds: session.expires_in,
    });
    return true;
  } catch {
    return false;
  }
}

export async function refreshSession(): Promise<boolean> {
  if (typeof window === "undefined") return false;
  const refreshToken = readRefreshToken();
  if (!refreshToken) return false;
  const epoch = currentSessionEpoch();
  // 只复用同一代次、同一刷新令牌的飞行中续期；代次变了必须重新发起。
  if (!refreshInFlight || refreshInFlight.epoch !== epoch) {
    const pending = performSessionRefresh(epoch, refreshToken).then((ok) => {
      // R01: 只清理**自己**的飞行记录；若期间已有别的续期在飞，不得把它一起清掉。
      if (refreshInFlight?.promise === pending) refreshInFlight = null;
      return ok;
    });
    refreshInFlight = { epoch, promise: pending };
  }
  return refreshInFlight.promise;
}

/**
 * C01: 退出登录。
 *
 * 本地会话**同步**清理（自增代次，同时作废在飞续期与旧代次响应），因此退出立即生效；
 * 随后再尽力调用服务端 `/auth/logout` 吊销刷新令牌，网络异常不会阻塞或回退本地退出。
 * 未吊销成功时令牌仍会在服务端自然过期，且本地已无任何凭据。
 */
export async function logoutSession(): Promise<void> {
  const refreshToken = readRefreshToken();
  clearSession();
  if (refreshToken) {
    broadcastAuthSync({ type: "session_logged_out", prevRefreshToken: refreshToken });
  }
  if (!refreshToken) return;
  try {
    await fetch(`${API_BASE}/auth/logout`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: refreshToken })
    });
  } catch {
    // 网络异常：本地退出已完成，服务端令牌按既有过期策略失效。
  }
}

function isProactiveRefreshPath(path: string): boolean {
  return path !== "/auth/login" && path !== "/auth/refresh" && path !== "/auth/logout";
}

function shouldProactivelyRefresh(nowMs: number = Date.now()): boolean {
  if (typeof window === "undefined") return false;
  if (!readRefreshToken()) return false;
  const expiresAtMs = readAccessExpiresAtMs();
  if (expiresAtMs === null) return false;
  return expiresAtMs - nowMs <= DEFAULT_PROACTIVE_LEAD_MS;
}

/**
 * 访问令牌默认只有 15 分钟，而一次真实模型生成可能耗时数分钟。
 * P1-7：请求发出前若令牌即将到期，主动静默续期并广播给同源其他标签页，避免出现 401；
 * 若仍遇到 401（例如系统时钟偏差或服务端提前失效），继续走原有静默续期并重放一次的兜底逻辑。
 */
async function fetchWithSessionRetry(path: string, buildInit: () => RequestInit, allowRefresh = true): Promise<Response> {
  ensureAuthSyncListeners();
  const timeoutMs = requestTimeoutMs(path);
  // C01/D04: 本次请求所属的会话代次。续期等待结束、发送、重试与回写前均须核对代次，绝不跨代。
  const epoch = currentSessionEpoch();
  const sessionSignal = isProactiveRefreshPath(path) ? sessionAbortController.signal : undefined;
  if (allowRefresh && isProactiveRefreshPath(path) && shouldProactivelyRefresh()) {
    await refreshSession();
    // D04: 续期等待期间若已切换账号或退出，必须立即中止旧请求，严禁借用新身份或无身份发送。
    if (epoch !== currentSessionEpoch()) {
      throw sessionChangedError();
    }
  }
  if (isProactiveRefreshPath(path) && epoch !== currentSessionEpoch()) {
    throw sessionChangedError();
  }
  const response = await fetchWithTimeout(`${API_BASE}${path}`, buildInit(), timeoutMs, sessionSignal);
  if (allowRefresh && shouldRefreshSession(path, response, Boolean(readRefreshToken()))) {
    // R01: 旧身份（A）发起的请求晚到 401 时，绝不能为此启动新会话（B）的续期。
    if (epoch !== currentSessionEpoch()) return response;
    if (await refreshSession()) {
      // 续期可能因代次变化而失败（已退出/已切账号），此时不得以旧身份重放。
      if (epoch !== currentSessionEpoch()) {
        throw sessionChangedError();
      }
      return fetchWithSessionRetry(path, buildInit, false);
    }
  }
  if (isProactiveRefreshPath(path) && epoch !== currentSessionEpoch() && response.status !== 401) {
    // D04: 会话已变化时丢弃旧请求的晚到正常响应，避免回填新会话缓存/状态。
    throw sessionChangedError();
  }
  return response;
}

async function request<T>(path: string, buildInit: () => RequestInit): Promise<T> {
  const performanceMark = beginDevelopmentMeasurement(path);
  try {
    const epoch = currentSessionEpoch();
    const response = await fetchWithSessionRetry(path, buildInit);
    const data = await readApiResponse<T>(response, path, browserAuthEnvironment(epoch));
    if (isProactiveRefreshPath(path) && epoch !== currentSessionEpoch()) {
      throw sessionChangedError();
    }
    return data;
  } catch (error) {
    throw normalizeRequestError(error);
  } finally {
    endDevelopmentMeasurement(path, performanceMark);
  }
}

function beginDevelopmentMeasurement(path: string): string | undefined {
  if (process.env.NODE_ENV !== "development" || typeof window === "undefined" || !window.performance) return undefined;
  developmentRequestSequence += 1;
  const mark = `api-request-${developmentRequestSequence}`;
  window.performance.mark(mark);
  return mark;
}

function endDevelopmentMeasurement(path: string, mark: string | undefined) {
  if (!mark || typeof window === "undefined" || !window.performance) return;
  window.performance.measure(`api ${path}`, mark);
  window.performance.clearMarks(mark);
}

async function fetchWithTimeout(
  url: string,
  init?: RequestInit,
  timeoutMs: number = DEFAULT_REQUEST_TIMEOUT_MS,
  sessionSignal?: AbortSignal
): Promise<Response> {
  const controller = new AbortController();
  const externalSignal = init?.signal;
  const forwardAbort = () => controller.abort();
  externalSignal?.addEventListener("abort", forwardAbort, { once: true });
  sessionSignal?.addEventListener("abort", forwardAbort, { once: true });
  if (externalSignal?.aborted || sessionSignal?.aborted) controller.abort();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, { ...init, signal: controller.signal });
  } finally {
    clearTimeout(timer);
    externalSignal?.removeEventListener("abort", forwardAbort);
    sessionSignal?.removeEventListener("abort", forwardAbort);
  }
}

export async function apiGet<T>(path: string, init?: { signal?: AbortSignal; cache?: RequestCache }): Promise<T> {
  return request<T>(path, () => ({ cache: init?.cache || "no-store", headers: authHeaders(), signal: init?.signal }));
}

export async function apiPost<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, () => ({
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify(body)
  }));
}

export async function apiPatch<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, () => ({
    method: "PATCH",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify(body)
  }));
}

export async function apiPut<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, () => ({
    method: "PUT",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify(body)
  }));
}

export async function apiDelete<T>(path: string): Promise<T> {
  return request<T>(path, () => ({ method: "DELETE", headers: authHeaders() }));
}

export async function uploadForm<T>(path: string, formData: FormData): Promise<T> {
  return request<T>(path, () => ({ method: "POST", headers: authHeaders(), body: formData }));
}

export async function apiDownload(path: string): Promise<{ blob: Blob; fileName: string }> {
  const epoch = currentSessionEpoch();
  try {
    const response = await fetchWithSessionRetry(path, () => ({ headers: authHeaders() }));
    if (!response.ok) {
      return throwApiError(response, path, browserAuthEnvironment(epoch));
    }
    const disposition = response.headers.get("content-disposition") || "";
    const encodedName = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
    const plainName = disposition.match(/filename="?([^";]+)"?/i)?.[1];
    const fallback = response.headers.get("content-type")?.includes("application/zip") ? "uat-evidence.zip" : "业务口径及技术溯源表.xlsx";
    return { blob: await response.blob(), fileName: encodedName ? decodeURIComponent(encodedName) : plainName || fallback };
  } catch (error) {
    throw normalizeRequestError(error);
  }
}

/** Fallback file name when a download response carries no Content-Disposition. */
function defaultDownloadName(contentType: string): string {
  if (contentType.includes("spreadsheetml")) return "\u9700\u6c42\u6587\u6863.xlsx";
  if (contentType.includes("wordprocessingml")) return "\u9700\u6c42\u6587\u6863.docx";
  return "\u9700\u6c42\u6587\u6863.bin";
}

/** Multipart upload whose response is the rendered file itself (customer templates). */
export type DownloadIdentityHeaders = Record<string, string>;

// 只透出"交付身份"相关的响应头：前端要用它们告诉评审"这份文件的快照号/产物号/hash"，
// 而不是把任意响应头都塞进页面。
const DOWNLOAD_IDENTITY_HEADERS = [
  "x-requirement-render-artifact-id",
  "x-requirement-rendered-file-sha256",
  "x-requirement-renderer-version",
  "x-requirement-snapshot-id",
  "x-requirement-snapshot-created",
  "x-requirement-snapshot-hash",
  // 批量导出的身份头：CORS 已经 expose，这里如果不再透出，
  // 页面只能显示"本次新建快照 未返回"（真实事故：下载成功但结果区一片"未返回"）。
  "x-requirement-batch-items",
  "x-requirement-batch-snapshots-created",
  "x-requirement-batch-file-sha256",
  // 有据率软门禁：导出时后端按冻结内容算出的"有多少字段的正文被证据支撑"。
  // 它只标记、不阻断导出；不在这里透出，页面就看不到这条结论。
  "x-requirement-quality-gate",
  "x-requirement-grounding-coverage",
  "x-requirement-grounding-reason-count",
];

function downloadIdentityHeaders(response: Response): DownloadIdentityHeaders {
  const headers: DownloadIdentityHeaders = {};
  for (const name of DOWNLOAD_IDENTITY_HEADERS) {
    const value = response.headers.get(name);
    if (value) headers[name] = value;
  }
  return headers;
}

export async function uploadFormDownload(path: string, formData: FormData): Promise<{ blob: Blob; fileName: string; headers: DownloadIdentityHeaders }> {
  const epoch = currentSessionEpoch();
  try {
    const response = await fetchWithSessionRetry(path, () => ({ method: "POST", headers: authHeaders(), body: formData }));
    if (!response.ok) return throwApiError(response, path, browserAuthEnvironment(epoch));
    const disposition = response.headers.get("content-disposition") || "";
    const encodedName = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
    const plainName = disposition.match(/filename="?([^";]+)"?/i)?.[1];
    const blob = await response.blob();
    return {
      blob,
      // 没有 Content-Disposition 时按响应类型给扩展名：调用方可能是 xlsx（一表通调研表式）
      // 或 docx（内置版式），固定写成 .docx 会让用户拿到"打不开的 Word"。
      fileName: encodedName ? decodeURIComponent(encodedName) : plainName || defaultDownloadName(blob.type),
      headers: downloadIdentityHeaders(response),
    };
  } catch (error) {
    throw normalizeRequestError(error);
  }
}

export async function apiPostDownload(path: string, body: unknown = {}): Promise<{ blob: Blob; fileName: string }> {
  const epoch = currentSessionEpoch();
  try {
    const response = await fetchWithSessionRetry(path, () => ({ method: "POST", headers: authHeaders({ "Content-Type": "application/json" }), body: JSON.stringify(body) }));
    if (!response.ok) return throwApiError(response, path, browserAuthEnvironment(epoch));
    const disposition = response.headers.get("content-disposition") || "";
    const name = disposition.match(/filename=([^;]+)/i)?.[1] || "preview.xlsx";
    return { blob: await response.blob(), fileName: name.replaceAll('"', "") };
  } catch (error) {
    throw normalizeRequestError(error);
  }
}

/** Authenticated original-file fetch; caller owns and revokes its Blob URL. */
export async function apiBlob(path: string, signal?: AbortSignal): Promise<Blob> {
  const epoch = currentSessionEpoch();
  const response = await fetchWithSessionRetry(path, () => ({ cache: "no-store", headers: authHeaders(), signal }));
  if (!response.ok) return throwApiError(response, path, browserAuthEnvironment(epoch));
  return response.blob();
}
