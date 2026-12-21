/**
 * P1-7 回归：到期前主动静默续期（0 次 401）+ 跨标签页共享续期与登出结果。
 */
import assert from "node:assert/strict";
import { register } from "node:module";
import test from "node:test";

register("./support/ts-resolve-hook.mjs", import.meta.url);

const ACCESS_KEY = "ybt:access-token";
const REFRESH_KEY = "ybt:refresh-token";

function memoryStorage() {
  const map = new Map();
  return {
    getItem: (key) => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => map.set(key, String(value)),
    removeItem: (key) => map.delete(key),
  };
}

function jsonResponse(status, body) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
    text: async () => JSON.stringify(body),
    headers: { get: () => null },
  };
}

class FakeBroadcastChannel {
  static peers = new Map();
  constructor(name) {
    this.name = name;
    this.onmessage = null;
    if (!FakeBroadcastChannel.peers.has(name)) FakeBroadcastChannel.peers.set(name, new Set());
    FakeBroadcastChannel.peers.get(name).add(this);
  }
  postMessage(data) {
    for (const peer of FakeBroadcastChannel.peers.get(this.name) || []) {
      if (peer !== this && typeof peer.onmessage === "function") {
        peer.onmessage({ data });
      }
    }
  }
  close() {
    FakeBroadcastChannel.peers.get(this.name)?.delete(this);
  }
}

test("P1-7 到期前主动续期：业务请求全程 0 次 401（ACCESS_TOKEN_MINUTES=1 场景）", async () => {
  const storage = memoryStorage();
  const calls = [];
  const prev = {
    fetch: globalThis.fetch,
    window: globalThis.window,
    sessionStorage: globalThis.sessionStorage,
    BroadcastChannel: globalThis.BroadcastChannel,
  };
  FakeBroadcastChannel.peers.clear();
  globalThis.BroadcastChannel = FakeBroadcastChannel;
  globalThis.sessionStorage = storage;
  globalThis.window = { location: { replace: () => {} }, sessionStorage: storage };
  globalThis.fetch = async (url, init = {}) => {
    const path = String(url).replace(/^https?:\/\/[^/]+/, "").replace(/^\/api(?=\/|$)/, "");
    const auth = (init.headers || {}).Authorization;
    calls.push({ path, auth });
    if (path === "/auth/refresh") {
      return jsonResponse(200, {
        access_token: "fresh-access-2",
        refresh_token: "fresh-refresh-2",
        expires_in: 60,
      });
    }
    // 只有换到新 token 才算 200；若拿旧 token 发请求会返回 401。
    return auth === "Bearer fresh-access-2"
      ? jsonResponse(200, { items: [] })
      : jsonResponse(401, { detail: "expired" });
  };

  try {
    const api = await import(`../lib/api.ts?p17-proactive=${Math.random()}`);
    // 模拟还剩 10 秒到期（进入 20 秒主动续期窗口）。
    api.saveSession("expiring-access-1", "refresh-1", 10);
    const result = await api.apiGet("/projects");
    assert.deepEqual(result, { items: [] });
    assert.equal(calls[0].path, "/auth/refresh", "应在业务请求前先主动续期");
    assert.equal(calls[1].path, "/projects");
    assert.equal(calls[1].auth, "Bearer fresh-access-2");
    assert.equal(calls.filter((c) => c.path === "/projects").length, 1, "全程 0 次 401 重试");
    api.clearSession();
  } finally {
    globalThis.fetch = prev.fetch;
    globalThis.window = prev.window;
    globalThis.sessionStorage = prev.sessionStorage;
    globalThis.BroadcastChannel = prev.BroadcastChannel;
  }
});

test("P1-7 跨标签页共享续期结果：标签页 A 续期后标签页 B 自动同步新令牌且不污染异账号", async () => {
  const storageA = memoryStorage();
  const storageB = memoryStorage();
  const prev = {
    fetch: globalThis.fetch,
    window: globalThis.window,
    sessionStorage: globalThis.sessionStorage,
    BroadcastChannel: globalThis.BroadcastChannel,
  };
  FakeBroadcastChannel.peers.clear();
  globalThis.BroadcastChannel = FakeBroadcastChannel;

  try {
    // 模拟标签页 B 先挂载监听并持有旧令牌 refresh-shared
    globalThis.sessionStorage = storageB;
    globalThis.window = { location: { replace: () => {} }, sessionStorage: storageB };
    const tabB = await import(`../lib/api.ts?p17-tabB=${Math.random()}`);
    tabB.saveSession("shared-access-1", "refresh-shared", 60);

    // 模拟标签页 A 同样持有 refresh-shared 并触发续期
    globalThis.sessionStorage = storageA;
    globalThis.window = { location: { replace: () => {} }, sessionStorage: storageA };
    globalThis.fetch = async (url) => {
      if (String(url).endsWith("/auth/refresh")) {
        return jsonResponse(200, {
          access_token: "shared-access-2",
          refresh_token: "refresh-shared-2",
          expires_in: 60,
        });
      }
      return jsonResponse(200, {});
    };
    const tabA = await import(`../lib/api.ts?p17-tabA=${Math.random()}`);
    tabA.saveSession("shared-access-1", "refresh-shared", 60);

    // A 续期广播时，B 的监听器写入它自己的 storage（这里切到 storageB 触发广播验证同步逻辑）
    const origSetA = storageA.setItem.bind(storageA);
    // 让 BroadcastChannel 触发时临时指向 storageB
    const peers = Array.from(FakeBroadcastChannel.peers.get("ybt-auth-session") || []);
    const peerB = peers[0];
    const origOnMessage = peerB.onmessage;
    peerB.onmessage = (event) => {
      const saved = globalThis.sessionStorage;
      globalThis.sessionStorage = storageB;
      globalThis.window = { location: { replace: () => {} }, sessionStorage: storageB };
      try {
        origOnMessage(event);
      } finally {
        globalThis.sessionStorage = saved;
        globalThis.window = { location: { replace: () => {} }, sessionStorage: saved };
      }
    };

    const ok = await tabA.refreshSession();
    assert.equal(ok, true);
    assert.equal(storageA.getItem(ACCESS_KEY), "shared-access-2");
    assert.equal(storageA.getItem(REFRESH_KEY), "refresh-shared-2");
    assert.equal(storageB.getItem(ACCESS_KEY), "shared-access-2", "标签页 B 应同步拿到新 access token");
    assert.equal(storageB.getItem(REFRESH_KEY), "refresh-shared-2", "标签页 B 应同步拿到新 refresh token");

    // 确认不会污染持有不同刷新令牌的异账号会话
    storageB.setItem(ACCESS_KEY, "other-user-access");
    storageB.setItem(REFRESH_KEY, "other-user-refresh");
    await tabA.logoutSession();
    assert.equal(storageB.getItem(ACCESS_KEY), "other-user-access", "异账号会话不得被其他标签页登出清除");

    tabA.clearSession();
    globalThis.sessionStorage = storageB;
    tabB.clearSession();
    void origSetA;
  } finally {
    globalThis.fetch = prev.fetch;
    globalThis.window = prev.window;
    globalThis.sessionStorage = prev.sessionStorage;
    globalThis.BroadcastChannel = prev.BroadcastChannel;
  }
});
