const LOCAL_API = "http://127.0.0.1:5000";
const V2_CFG_KEY = "lu4_v2_cfg";
const DEFAULT_V2_CFG = {
  v2Enabled: true,
  v2ApiUrl: "http://127.0.0.1:8000",
  v2ApiKey: "",
};

function normalizeV2Url(raw) {
  const s = String(raw || "").trim().replace(/\/+$/, "");
  if (!s) return "";
  try {
    const u = new URL(s);
    if (u.protocol !== "http:" && u.protocol !== "https:") return "";
    return u.origin + u.pathname.replace(/\/+$/, "");
  } catch (_e) {
    return "";
  }
}

function normalizeV2Config(raw) {
  const src = raw && typeof raw === "object" ? raw : {};
  const url = normalizeV2Url(src.v2ApiUrl) || DEFAULT_V2_CFG.v2ApiUrl;
  return {
    v2Enabled: src.v2Enabled === undefined ? DEFAULT_V2_CFG.v2Enabled : Boolean(src.v2Enabled),
    v2ApiUrl: url,
    v2ApiKey: String(src.v2ApiKey || "").trim().slice(0, 160),
  };
}

function getV2Config() {
  return new Promise((resolve) => {
    try {
      chrome.storage.local.get([V2_CFG_KEY], (res) => {
        resolve(normalizeV2Config(res && res[V2_CFG_KEY]));
      });
    } catch (_e) {
      resolve(Object.assign({}, DEFAULT_V2_CFG));
    }
  });
}

function setV2Config(nextRaw) {
  const cfg = normalizeV2Config(nextRaw);
  return new Promise((resolve) => {
    try {
      chrome.storage.local.set({ [V2_CFG_KEY]: cfg }, () => resolve(cfg));
    } catch (_e) {
      resolve(cfg);
    }
  });
}

function clampInt(val, lo, hi, fallback) {
  const n = parseInt(val, 10);
  if (!Number.isFinite(n)) return fallback;
  return Math.max(lo, Math.min(hi, n));
}

function mapPayloadForV2Sync(payload) {
  const src = payload && typeof payload === "object" ? payload : {};
  const lots = Array.isArray(src.lots) ? src.lots : [];
  const mappedLots = lots
    .filter((l) => l && Number(l.shopId) > 0 && Number(l.mcPrice) > 0 && String(l.title || "").trim())
    .map((l) => {
      const rawItems = Array.isArray(l.inventoryItems) ? l.inventoryItems : [];
      const inventoryItems = rawItems
        .filter((it) => it && String(it.name || "").trim())
        .map((it) => ({
          name: String(it.name).trim().slice(0, 220),
          qty: clampInt(it.qty, 1, 1000000000, 1),
          grade: String(it.grade || "NG").trim().slice(0, 8) || "NG",
          tab: String(it.tab || "other").trim().slice(0, 32) || "other",
          enchant: clampInt(it.enchant, 0, 25, 0),
          sa: String(it.sa || "").trim().slice(0, 64),
          augment: String(it.augment || "").trim().slice(0, 120),
          rarity: String(it.rarity || "").trim().slice(0, 24),
          isPersonal: Boolean(it.isPersonal),
          iconFile: String(it.iconFile || "").trim().slice(0, 255),
        }));
      const rawSkills = Array.isArray(l.skills) ? l.skills : [];
      const skills = rawSkills
        .filter((sk) => sk && String(sk.name || "").trim())
        .map((sk) => ({
          name: String(sk.name).trim().slice(0, 160),
          lvl: clampInt(sk.lvl, 1, 999, 1),
          enchant: clampInt(sk.enchant, 0, 99, 0),
          kind: String(sk.kind || "").trim().toLowerCase() === "passive" ? "passive" : "active",
          subjob: String(sk.subjob || "").trim().slice(0, 80),
          isMain: sk.isMain === undefined ? true : Boolean(sk.isMain),
          skillId: clampInt(sk.skillId, 0, 10000000, 0),
          iconFile: String(sk.iconFile || "").trim().slice(0, 120),
        }));
      return {
        shopId: Number(l.shopId),
        title: String(l.title).trim().slice(0, 220),
        mcPrice: Math.min(1000000, Number(l.mcPrice)),
        lvl: clampInt(l.lvl, 0, 99, 0),
        race: String(l.race || "").trim().slice(0, 48),
        mainClass: String(l.mainClass || "").trim().slice(0, 64),
        subclasses: Array.isArray(l.subclasses) ? l.subclasses : [],
        server: String(l.server || "Lu4 - Grey").trim().slice(0, 64) || "Lu4 - Grey",
        gender: l.gender === "male" || l.gender === "female" ? l.gender : "",
        chibi: String(l.chibi || "").trim().slice(0, 64),
        status: l.status === "sold" ? "sold" : "active",
        inventoryItems,
        skills,
      };
    });
  const vis = Array.isArray(src.visibleIds)
    ? src.visibleIds.map((x) => parseInt(x, 10)).filter((n) => Number.isFinite(n) && n > 0)
    : [];
  const visMeta = Array.isArray(src.visibleMeta)
    ? src.visibleMeta
        .filter((m) => m && Number(m.shopId) > 0 && (m.gender === "male" || m.gender === "female" || m.chibi))
        .slice(0, 100)
        .map((m) => ({
          shopId: Number(m.shopId),
          gender: m.gender === "male" || m.gender === "female" ? m.gender : "",
          chibi: String(m.chibi || "").slice(0, 64),
        }))
    : [];
  const sold = Array.isArray(src.soldIds)
    ? src.soldIds.map((x) => parseInt(x, 10)).filter((n) => Number.isFinite(n) && n > 0)
    : [];
  return {
    lots: mappedLots,
    visible_ids: vis,
    visible_meta: visMeta,
    sold_ids: sold,
    is_default_page1: Boolean(src.isDefaultPage1),
    is_unfiltered_list: Boolean(src.isUnfilteredList),
  };
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!sender || sender.id !== chrome.runtime.id) return false;
  if (!msg || !msg.type) return false;

  if (msg.type === "LU4_GET_V2_CONFIG") {
    getV2Config().then((config) => sendResponse({ ok: true, config }));
    return true;
  }

  if (msg.type === "LU4_SET_V2_CONFIG") {
    setV2Config(msg.payload).then((config) => sendResponse({ ok: true, config }));
    return true;
  }

  if (msg.type === "LU4_TEST_V2_CONFIG") {
    (msg.payload ? Promise.resolve(normalizeV2Config(msg.payload)) : getV2Config()).then(async (cfg) => {
      if (!cfg.v2Enabled || !cfg.v2ApiUrl || !cfg.v2ApiKey) {
        sendResponse({ ok: true, skipped: true });
        return;
      }
      try {
        const r = await fetch(`${cfg.v2ApiUrl}/api/v2/me/settings`, {
          method: "GET",
          cache: "no-store",
          headers: { Authorization: `Bearer ${cfg.v2ApiKey}` },
        });
        sendResponse({ ok: r.ok, status: r.status, error: r.ok ? "" : `HTTP ${r.status}` });
      } catch (err) {
        sendResponse({ ok: false, status: 0, error: String(err) });
      }
    });
    return true;
  }

  if (msg.type === "LU4_CHECK_WIDGET_ENABLED") {
    getV2Config().then(async (cfg) => {
      const apiUrl = cfg.v2ApiUrl || DEFAULT_V2_CFG.v2ApiUrl;
      try {
        const r = await fetch(`${apiUrl}/api/v2/widget/config`, { cache: "no-store" });
        if (!r.ok) {
          sendResponse({ ok: false, enabled: true, offline: true, apiUrl });
          return;
        }
        const data = await r.json().catch(() => ({}));
        sendResponse({ ok: true, enabled: data && data.tavernWidgetEnabled !== false, apiUrl });
      } catch (_err) {
        sendResponse({ ok: false, enabled: true, offline: true, apiUrl });
      }
    });
    return true;
  }

  if (msg.type === "LU4_GET_KNOWN_IDS") {
    getV2Config().then(async (cfg) => {
      const apiUrl = cfg.v2ApiUrl || DEFAULT_V2_CFG.v2ApiUrl;
      try {
        const r = await fetch(`${apiUrl}/api/v2/tavern/known-ids`, { cache: "no-store" });
        if (r.ok) {
          const data = await r.json();
          sendResponse({ ok: true, data, v2Enabled: Boolean(cfg.v2Enabled && cfg.v2ApiKey), source: "unified" });
          return;
        }
      } catch (_err) {
        // fallback to legacy :5000 if unified server is down
      }
      try {
        const rLegacy = await fetch(`${LOCAL_API}/api/tavern/known_ids`, { cache: "no-store" });
        const dataLegacy = await rLegacy.json();
        sendResponse({ ok: true, data: dataLegacy, v2Enabled: Boolean(cfg.v2Enabled && cfg.v2ApiKey), source: "legacy" });
      } catch (err) {
        sendResponse({ ok: false, error: String(err), v2Enabled: Boolean(cfg.v2Enabled && cfg.v2ApiKey) });
      }
    });
    return true;
  }

  if (msg.type === "LU4_CLAIM_TAVERN") {
    const rawIds = Array.isArray(msg.shopIds) ? msg.shopIds : [];
    const shopIds = rawIds.map((x) => parseInt(x, 10)).filter((n) => Number.isFinite(n) && n > 0).slice(0, 100);
    const maxClaim = Math.max(1, Math.min(20, parseInt(msg.maxClaim || 4, 10) || 4));
    const ttlSec = Math.max(5, Math.min(120, parseInt(msg.ttlSec || 30, 10) || 30));
    getV2Config().then(async (cfg) => {
      if (!cfg.v2Enabled || !cfg.v2ApiUrl || !cfg.v2ApiKey || !shopIds.length) {
        sendResponse({ ok: true, skipped: true, claimed: shopIds.slice(0, maxClaim) });
        return;
      }
      try {
        const r = await fetch(`${cfg.v2ApiUrl}/api/v2/tavern/claim`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${cfg.v2ApiKey}`,
          },
          body: JSON.stringify({
            shop_ids: shopIds,
            max_claim: maxClaim,
            ttl_sec: ttlSec,
          }),
        });
        const data = await r.json().catch(() => ({}));
        if (!r.ok) {
          sendResponse({ ok: false, error: `HTTP ${r.status}`, claimed: shopIds.slice(0, maxClaim) });
          return;
        }
        sendResponse({
          ok: true,
          skipped: false,
          claimed: Array.isArray(data.claimed) ? data.claimed : [],
          skippedIds: Array.isArray(data.skipped) ? data.skipped : [],
        });
      } catch (err) {
        sendResponse({ ok: false, error: String(err), claimed: shopIds.slice(0, maxClaim) });
      }
    });
    return true;
  }

  if (msg.type === "LU4_SYNC_TAVERN") {
    const payload = msg.payload || {};
    getV2Config().then(async (cfg) => {
      const apiUrl = cfg.v2ApiUrl || DEFAULT_V2_CFG.v2ApiUrl;
      let v2Res = null;
      if (cfg.v2Enabled && apiUrl && cfg.v2ApiKey) {
        const v2Body = mapPayloadForV2Sync(payload);
        v2Res = await fetch(`${apiUrl}/api/v2/tavern/sync`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${cfg.v2ApiKey}`,
          },
          body: JSON.stringify(v2Body),
        })
          .then((r) => r.json().then((d) => ({ ok: r.ok, status: r.status, data: d })))
          .catch((err) => ({ ok: false, status: 0, error: String(err) }));
      }
      if (v2Res && v2Res.ok) {
        // Hydrate fresh evaluations/counts directly from unified server
        let knownMeta = null;
        try {
          const rk = await fetch(`${apiUrl}/api/v2/tavern/known-ids`, { cache: "no-store" });
          if (rk.ok) knownMeta = await rk.json();
        } catch (_e) {}
        const dUnified = Object.assign(
          {
            ok: true,
            evaluations: (knownMeta && knownMeta.evaluations) || {},
            totalTracked: (knownMeta && knownMeta.totalTracked) || 0,
            tasksCount: (knownMeta && knownMeta.tasksCount) || Number(v2Res.data?.tasks || 0),
          },
          v2Res.data || {}
        );
        sendResponse({ ok: true, data: dUnified, v2: v2Res });
        return;
      }

      // Optional legacy fallback if unified API key is not configured yet
      try {
        const lr = await fetch(`${LOCAL_API}/api/tavern/sync`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        const lData = await lr.json();
        sendResponse({ ok: lr.ok, data: lData, v2: v2Res });
      } catch (err) {
        sendResponse({
          ok: false,
          error: (v2Res && v2Res.error) || String(err),
          v2Status: v2Res ? v2Res.status : 0,
          v2: v2Res,
        });
      }
    });
    return true;
  }

  return false;
});
