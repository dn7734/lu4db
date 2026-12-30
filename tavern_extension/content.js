/* LU4 Grey Tavern Online Scanner — strictly read-only on https://lu4.org/panel/market/* */

(() => {
  if (window.__LU4_TAVERN_SCANNER_LOADED__) return;
  window.__LU4_TAVERN_SCANNER_LOADED__ = true;

  const TAB_TYPE_MAP = {
    "монети": "coins",
    "coins": "coins",
    "зброя": "weapon",
    "weapon": "weapon",
    "weapons": "weapon",
    "обладунки": "armor",
    "armor": "armor",
    "біжутерія": "accessory",
    "jewelry": "accessory",
    "accessory": "accessory",
    "головні убори": "accessory",
    "інше": "other",
    "other": "other",
    "ресурс": "resource",
    "resources": "resource",
    "resource": "resource",
    "квестовий": "quest",
    "quest": "quest",
  };

  let monitorTimer = null;
  let countdownTimer = null;
  let nextActionTs = 0;
  let nextActionLabel = "";
  let isScanning = false;
  let monitorActive = false;
  let activeAutoPageUrl = "";
  let visitedAutoPages = new Set();
  let evalByShopId = {};
  let activeBaseUrl = "http://127.0.0.1:8000";
  let widgetMounted = false;
  let widgetWatcherTimer = null;
  let passiveObserver = null;
  let baseInvDelayMs = 1400; // brisk polite lu4.org spacing (~1.4-2.0s, auto-widens on 429)

  function escapeHtml(raw) {
    return String(raw == null ? "" : raw)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }
  let consecutive429s = 0;
  let cooldownUntilTs = 0;
  let lastClickedRow = null;
  let lastPassiveModalKey = "";
  let tavernSoundEnabled = true;
  const alertedJackpotIds = new Set();
  const sessionFailCounts = {};

  function playTavernBell() {
    if (!tavernSoundEnabled) return;
    try {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      const ctx = new Ctx();
      const now = ctx.currentTime;
      [660, 880].forEach((freq, i) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = "sine";
        osc.frequency.setValueAtTime(freq, now + i * 0.11);
        gain.gain.setValueAtTime(0.08, now + i * 0.11);
        gain.gain.exponentialRampToValueAtTime(0.001, now + i * 0.11 + 0.18);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(now + i * 0.11);
        osc.stop(now + i * 0.11 + 0.2);
      });
    } catch (_e) {}
  }

  function maybeBeepOnJackpots(evs) {
    if (!tavernSoundEnabled || !evs) return;
    let ring = false;
    Object.entries(evs).forEach(([sid, ev]) => {
      if (ev && ev.verdictCode === "jackpot" && !alertedJackpotIds.has(String(sid))) {
        alertedJackpotIds.add(String(sid));
        ring = true;
      }
    });
    if (ring) playTavernBell();
  }

  function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }

  function fmtMmSs(ms) {
    const totalSec = Math.max(0, Math.ceil(ms / 1000));
    const m = Math.floor(totalSec / 60);
    const s = totalSec % 60;
    return m > 0 ? `${m}:${String(s).padStart(2, "0")}` : `${s}с`;
  }

  function clearCountdown() {
    if (countdownTimer) {
      clearInterval(countdownTimer);
      countdownTimer = null;
    }
    nextActionTs = 0;
    nextActionLabel = "";
  }

  function startCountdown(targetTs, labelPrefix, isWarn = false) {
    clearCountdown();
    nextActionTs = targetTs;
    nextActionLabel = labelPrefix;
    const tick = () => {
      const rem = nextActionTs - Date.now();
      if (rem <= 0) {
        clearCountdown();
        return;
      }
      updatePanelStatus(`${nextActionLabel} (${fmtMmSs(rem)})`, !isWarn);
    };
    tick();
    countdownTimer = setInterval(tick, 1000);
  }

  function parseRetryAfterSec(resp, fallbackSec) {
    try {
      const ra = resp?.headers?.get("Retry-After");
      if (ra) {
        const asNum = parseInt(ra, 10);
        if (!isNaN(asNum) && asNum > 0) return Math.min(300, Math.max(15, asNum + 5));
        const asDate = Date.parse(ra);
        if (!isNaN(asDate)) {
          const diff = Math.ceil((asDate - Date.now()) / 1000);
          if (diff > 0) return Math.min(300, Math.max(15, diff + 5));
        }
      }
    } catch (_e) {}
    return fallbackSec;
  }

  function sendBg(msg) {
    return new Promise((resolve) => {
      try {
        chrome.runtime.sendMessage(msg, (resp) => {
          if (chrome.runtime.lastError) {
            resolve({ ok: false, error: chrome.runtime.lastError.message });
          } else {
            resolve(resp || { ok: false, error: "empty response" });
          }
        });
      } catch (e) {
        resolve({ ok: false, error: String(e) });
      }
    });
  }

  function getActiveServerName(doc = document) {
    const btn = doc.querySelector("#dropdown-default-primary");
    return (btn?.textContent || "").replace(/\s+/g, " ").trim() || "Lu4 - Grey";
  }

  function parseClassesText(rawText) {
    const clean = (rawText || "").replace(/\s+/g, " ").trim();
    const segments = clean.split("·").map((s) => s.trim()).filter(Boolean);
    const parsed = segments.map((seg) => {
      const m = seg.match(/^(.+?)(?:,?\s*\(?Lv\.?\s*(\d+)\)?)$/i);
      if (m) {
        return { cls: m[1].replace(/[,\s]+$/, "").trim(), lvl: parseInt(m[2], 10) || 52 };
      }
      return { cls: seg, lvl: 52 };
    });
    const main = parsed[0] || { cls: clean || "Персонаж", lvl: 52 };
    const subs = parsed.slice(1);
    const maxLvl = parsed.reduce((mx, p) => Math.max(mx, p.lvl || 0), main.lvl || 52);
    return { mainClass: main.cls, mainLvl: main.lvl, maxLvl, subclasses: subs, raw: clean };
  }

  function parseMcPrice(text) {
    const cleaned = (text || "").replace(/\s+/g, "").replace(/,/g, ".");
    const m = cleaned.match(/(\d+(?:\.\d+)?)/);
    return m ? parseFloat(m[1]) : 0;
  }

  const TAB_SUFFIX_MAP = {
    "1": "coins",
    "2": "weapon",
    "3": "armor",
    "4": "accessory",
    "5": "accessory",
    "6": "accessory",
    "7": "other",
    "8": "other",
    "9": "resource",
    "10": "quest",
  };

  function parseInventoryDocument(rootDoc) {
    const tabLabels = {};
    rootDoc.querySelectorAll("[data-market-tabs] a[data-bs-target]").forEach((a) => {
      const target = (a.getAttribute("data-bs-target") || "").replace(/^#/, "").trim();
      const lbl = (a.textContent || "").replace(/\s+/g, " ").trim().toLowerCase();
      if (target) tabLabels[target] = TAB_TYPE_MAP[lbl] || lbl || target;
    });

    const items = [];
    // Select leaf category panes ONLY (trailing hyphen on character-inventory- avoids matching outer #character-inventory wrapper!)
    const panes = rootDoc.querySelectorAll(
      '.tab-content .tab-pane[id^="character-inventory-"], .tab-content .tab-pane[id^="type-"]'
    );
    const paneList = panes.length ? Array.from(panes) : [rootDoc];

    paneList.forEach((pane) => {
      const paneId = pane.id || "";
      const sfxMatch = paneId.match(/-(\d+)$/);
      const sfx = sfxMatch ? sfxMatch[1] : "";
      const fallbackTab = TAB_SUFFIX_MAP[sfx] || "";
      const tab = tabLabels[paneId] || fallbackTab;

      pane.querySelectorAll("tbody tr").forEach((tr) => {
        const pItem = tr.querySelector("p.l2-item");
        if (!pItem) return;
        const nameEl = pItem.querySelector(".l2-name");
        if (!nameEl) return;

        // Extract base item text excluding child .l2-add SA span
        let baseName = "";
        nameEl.childNodes.forEach((node) => {
          if (node.nodeType === Node.TEXT_NODE) {
            baseName += node.textContent || "";
          }
        });
        baseName = baseName.replace(/\s+/g, " ").trim();
        const sa = (nameEl.querySelector(".l2-add")?.textContent || "").replace(/\s+/g, " ").trim();
        const grade = (pItem.querySelector("span.badge.bg-black")?.textContent || "").replace(/\s+/g, " ").trim().toUpperCase();
        const enchTxt = (pItem.querySelector("span.badge.bg-success")?.textContent || "").trim();
        const enchM = enchTxt.match(/\+(\d+)/);
        const enchant = enchM ? parseInt(enchM[1], 10) : 0;

        // Quantity from right td or (x123) span
        const tdQty = (tr.querySelector("td.text-end")?.textContent || "").replace(/[^\d]/g, "");
        let qty = tdQty ? parseInt(tdQty, 10) : 1;
        if (!qty || isNaN(qty)) {
          const spanQ = (pItem.querySelector("span.ms-2")?.textContent || "").match(/x\s*(\d+)/i);
          qty = spanQ ? parseInt(spanQ[1], 10) : 1;
        }

        const attrEl = tr.querySelector(".item-attribute-list");
        const augment = (attrEl?.textContent || "").replace(/\s+/g, " ").trim();
        const isPersonal =
          baseName.toLowerCase().startsWith("personal ") ||
          tab === "quest";

        const warnBadgeTxt = (pItem.querySelector("span.badge.bg-warning")?.textContent || "")
          .replace(/\s+/g, " ")
          .trim()
          .toLowerCase();
        let rarity = "";
        if (
          ["рідкий", "рідкісний", "rare", "masterwork", "foundation"].includes(warnBadgeTxt) &&
          ["weapon", "armor", "accessory"].includes(tab) &&
          sfx !== "6" &&
          !isPersonal &&
          ["D", "C", "B", "A", "S"].includes(grade) &&
          !/^\d+\s*days?$/i.test(sa) &&
          !/^tier\s+[a-z0-9]+$/i.test(sa)
        ) {
          rarity = "Rare";
        }

        const imgSrc = pItem.querySelector(".l2-icon img")?.getAttribute("src") || "";
        const iconFile = imgSrc ? imgSrc.split("/").pop() : "";

        if (!baseName) return;
        items.push({
          name: baseName,
          sa,
          grade: grade || "NG",
          enchant,
          qty: Math.max(1, qty),
          tab,
          isPersonal,
          augment,
          rarity,
          iconFile,
        });
      });
    });

    return items;
  }

  function parseSkillsDocument(rootDoc) {
    if (!rootDoc) return [];
    const subjobMeta = {};
    rootDoc.querySelectorAll('[data-bs-target^="#character-subjob-"]').forEach((btn) => {
      const target = (btn.getAttribute("data-bs-target") || "").replace(/^#/, "").trim();
      const txt = (btn.textContent || "").replace(/\s+/g, " ").trim();
      const clsNm = txt.split(/\b(?:Main|Subjob)\s*[·•]/i)[0].trim();
      const isMain = !/\bsubjob\b/i.test(txt);
      if (target) subjobMeta[target] = { cls: clsNm || "Main", isMain };
    });

    const panes = rootDoc.querySelectorAll('.tab-pane[id^="character-skills-"]');
    const skills = [];
    const seen = new Set();
    panes.forEach((pane) => {
      const pid = pane.id || "";
      const pm = pid.match(/^character-skills-(\d+)-(\d+)$/i);
      const kind = pm && pm[2] === "1" ? "passive" : "active";
      const subPane = pane.closest('.tab-pane[id^="character-subjob-"]');
      const subId = subPane ? subPane.id : "";
      const meta = subId && subjobMeta[subId] ? subjobMeta[subId] : { cls: "Main", isMain: true };

      pane.querySelectorAll("ul.character-skill-list li.l2-item, li.l2-item").forEach((li) => {
        const nameWrap = li.querySelector(".l2-name") || li;
        const blocks = Array.from(nameWrap.querySelectorAll(".d-block, span")).map((el) =>
          (el.textContent || "").replace(/\s+/g, " ").trim()
        ).filter(Boolean);
        let name = "";
        let metaTxt = "";
        for (const blk of blocks) {
          if (/^Lv\.?\s*\d+/i.test(blk)) metaTxt = `${metaTxt} ${blk}`.trim();
          else if (!name) name = blk;
          else metaTxt = `${metaTxt} ${blk}`.trim();
        }
        if (!name) name = (nameWrap.textContent || "").replace(/\s+/g, " ").trim();
        if (!name) return;

        const lvlM = metaTxt.match(/Lv\.?\s*(\d+)/i);
        const lvl = lvlM ? Math.max(1, parseInt(lvlM[1], 10) || 1) : 1;
        const enchM = `${name} ${metaTxt}`.match(/\+(\d{1,2})\b/);
        const enchant = enchM ? Math.max(0, parseInt(enchM[1], 10) || 0) : 0;
        const cleanName = name.replace(/\s*\+\d{1,2}\b/g, "").trim() || name;

        const imgSrc = li.querySelector(".l2-icon img")?.getAttribute("src") || li.querySelector("img")?.getAttribute("src") || "";
        const iconFile = imgSrc ? imgSrc.split("/").pop() : "";
        const sidM = iconFile.match(/skill0*(\d+)/i);
        const skillId = sidM ? parseInt(sidM[1], 10) || 0 : 0;

        const dKey = `${meta.cls.toLowerCase()}|${kind}|${skillId > 0 ? skillId : cleanName.toLowerCase()}`;
        if (seen.has(dKey)) return;
        seen.add(dKey);

        skills.push({
          name: cleanName,
          lvl,
          enchant,
          kind,
          subjob: meta.cls,
          isMain: meta.isMain,
          skillId,
          iconFile,
        });
      });
    });
    return skills;
  }

  function parsePurchasePageMeta(doc = document, fallbackShopId = 0) {
    let shopId = fallbackShopId || 0;
    if (!shopId) {
      const formAct = doc.querySelector("#purchase-form")?.getAttribute("action") || "";
      const mAct = formAct.match(/shop_id=(\d+)/i);
      if (mAct) shopId = parseInt(mAct[1], 10);
    }
    const server = getActiveServerName(doc);

    // New layout: #character-summary-title + subtitle ("Людина · Lv. 67") + subjob tabs [data-bs-target^="#character-subjob-"]
    const sumTitleEl = doc.querySelector("#character-summary-title");
    let mainClass = (sumTitleEl?.textContent || "").replace(/\s+/g, " ").trim();
    let race = "";
    let mainLvl = 52;
    if (sumTitleEl) {
      const subP = sumTitleEl.parentElement?.querySelector("p.text-muted, p.fs-sm");
      const subTxt = (subP?.textContent || "").replace(/\s+/g, " ").trim();
      if (subTxt) {
        const parts = subTxt.split("·").map((s) => s.trim()).filter(Boolean);
        if (parts.length) race = parts[0];
        const lm = subTxt.match(/Lv\.?\s*(\d+)/i);
        if (lm) mainLvl = parseInt(lm[1], 10) || 52;
      }
    }

    const subjobBtns = Array.from(doc.querySelectorAll('[data-bs-target^="#character-subjob-"]'));
    let subclasses = [];
    let maxLvl = mainLvl;
    let classesChain = "";
    if (subjobBtns.length) {
      const entries = subjobBtns
        .map((btn) => {
          const target = btn.getAttribute("data-bs-target") || "";
          const idxM = target.match(/character-subjob-(\d+)/);
          const idx = idxM ? parseInt(idxM[1], 10) : 0;
          const cls = (btn.querySelector(".fw-semibold")?.textContent || btn.textContent || "")
            .replace(/\s+/g, " ")
            .trim();
          const lm = (btn.textContent || "").match(/Lv\.?\s*(\d+)/i);
          const lvl = lm ? parseInt(lm[1], 10) : mainLvl;
          return { idx, cls, lvl };
        })
        .sort((a, b) => a.idx - b.idx);
      if (!mainClass && entries[0]) mainClass = entries[0].cls;
      if (entries[0]) mainLvl = entries[0].lvl;
      subclasses = entries.slice(1).map((e) => ({ cls: e.cls, lvl: e.lvl }));
      maxLvl = entries.reduce((mx, e) => Math.max(mx, e.lvl || 0), mainLvl);
      classesChain = entries.map((e) => `${e.cls} (Lv. ${e.lvl})`).join(" · ");
    } else {
      // Legacy fallback
      if (!race) {
        race = (doc.querySelector(".block-content p.fw-semibold")?.textContent || "").replace(/\s+/g, " ").trim();
      }
      const clsEl = doc.querySelector(".block-content p.fs-sm:not(.fw-semibold)");
      if (clsEl && !mainClass) {
        const clsInfo = parseClassesText(clsEl.textContent || "");
        mainClass = clsInfo.mainClass;
        maxLvl = clsInfo.maxLvl;
        subclasses = clsInfo.subclasses;
        classesChain = clsInfo.raw;
      } else {
        classesChain = mainClass ? `${mainClass} (Lv. ${mainLvl})` : `Персонаж #${shopId}`;
      }
    }

    // Price in MC: new #purchase-form .item-price or submit button, fallback #total-price
    let mcPrice = parseMcPrice(doc.querySelector("#purchase-form .item-price, .item-price")?.textContent || "0");
    if (!mcPrice) {
      const btnTxt = doc.querySelector('#purchase-form button[type="submit"]')?.textContent || "";
      const bm = btnTxt.match(/Purchase\s+for\s+([\d\s.,]+)\s*MC/i);
      if (bm) mcPrice = parseMcPrice(bm[1]);
    }
    if (!mcPrice) {
      mcPrice = parseMcPrice(doc.getElementById("total-price")?.textContent || "0");
    }

    const title = race ? `${race} — ${classesChain}` : classesChain;
    const picEl = doc.querySelector("img.item-picture") || doc.querySelector('img[src*="/chibi/"]');
    const chibiMeta = parseChibiGender(picEl?.getAttribute("src") || picEl?.getAttribute("style") || "");
    return {
      shopId,
      server,
      race,
      gender: chibiMeta.gender,
      chibi: chibiMeta.chibi,
      title,
      mainClass,
      lvl: maxLvl,
      subclasses,
      mcPrice,
    };
  }

  function parseChibiGender(rawStr) {
    const txt = String(rawStr || "").trim();
    if (!txt) return { gender: "", chibi: "" };
    const m = txt.match(/(?:^|[/\\(\s"'])(\d+)_(\d+)_(\d+)\.(?:jpg|jpeg|png|webp)/i);
    if (!m) return { gender: "", chibi: "" };
    const sIdx = m[3];
    const gender = sIdx === "0" ? "male" : (sIdx === "1" ? "female" : "");
    return { gender, chibi: `${m[1]}_${m[2]}_${sIdx}.jpg` };
  }

  function parseListRows(doc = document) {
    const server = getActiveServerName(doc);
    const rows = [];
    doc.querySelectorAll("table.table-striped tbody tr").forEach((tr) => {
      const invLink = tr.querySelector('a[href*="get-inventory?shop_id="]');
      const buyLink = tr.querySelector('a[href*="/purchase-character/"]');
      const hrefRef = invLink?.getAttribute("href") || buyLink?.getAttribute("href") || "";
      const idM = hrefRef.match(/(?:shop_id=|purchase-character\/)(\d+)/);
      if (!idM) return;
      const shopId = parseInt(idM[1], 10);
      const tds = tr.querySelectorAll("td");
      const race = (tds[0]?.querySelector("p.fw-semibold")?.textContent || "").replace(/\s+/g, " ").trim();
      const clsEl = tds[0]?.querySelector("p.fs-sm:not(.fw-semibold)");
      const clsInfo = parseClassesText(clsEl?.textContent || "");

      // New 3-column layout places MC price in tds[1]; legacy 4-column layout places it in tds[2]
      let mcPrice = 0;
      for (let idx = 1; idx < tds.length; idx++) {
        const cell = tds[idx];
        if (cell.querySelector('a[href*="/purchase-character/"], a[href*="get-inventory"]')) continue;
        const cand = parseMcPrice(cell.textContent || "0");
        if (cand > 0) {
          mcPrice = cand;
          break;
        }
      }
      const purchaseUrl = `https://lu4.org/panel/market/purchase-character/${shopId}`;
      const inventoryUrl = invLink?.getAttribute("href") || purchaseUrl;
      const heroEl = tds[0]?.querySelector(".hero-image, img.item-picture, img[src*='/chibi/']");
      const chibiRaw = heroEl?.getAttribute("style") || heroEl?.getAttribute("src") || tds[0]?.innerHTML || "";
      const chibiMeta = parseChibiGender(chibiRaw);

      rows.push({
        shopId,
        server,
        race,
        gender: chibiMeta.gender,
        chibi: chibiMeta.chibi,
        title: race ? `${race} — ${clsInfo.raw}` : clsInfo.raw,
        mainClass: clsInfo.mainClass,
        lvl: clsInfo.maxLvl,
        subclasses: clsInfo.subclasses,
        mcPrice,
        purchaseUrl,
        inventoryUrl,
        rowEl: tr,
      });
    });
    return rows;
  }

  function fmtNum(n) {
    return Math.round(Number(n || 0)).toLocaleString("uk-UA");
  }

  function injectRowBadge(tr, ev) {
    if (!tr || !ev) return;
    const td = tr.querySelector("td");
    if (!td) return;
    let badge = td.querySelector(".lu4-ai-tavern-badge");
    if (!badge) {
      badge = document.createElement("div");
      badge.className = "lu4-ai-tavern-badge";
      badge.style.cssText =
        "margin-top:4px; padding:3px 7px; border-radius:5px; font-size:11px; font-weight:700; display:inline-block; line-height:1.35;";
      td.appendChild(badge);
    }
    const isJackpot = ev.verdictCode === "jackpot";
    const bg =
      isJackpot ? "rgba(16,185,129,0.28)" :
      ev.verdictCode === "profit" ? "rgba(34,197,94,0.18)" :
      ev.verdictCode === "cheap_body" ? "rgba(56,189,248,0.16)" :
      "rgba(148,163,184,0.14)";
    const color =
      isJackpot || ev.verdictCode === "profit" ? "#4ade80" :
      ev.verdictCode === "cheap_body" ? "#7dd3fc" : "#cbd5e1";
    badge.style.background = bg;
    badge.style.color = color;
    badge.style.border = `1px solid ${color}${isJackpot ? "99" : "55"}`;

    const bodyMc = Math.round(Number(ev.netBodyMcEst ?? ev.netBodyMcConfirmed ?? 0));
    const itemCnt = Number(ev.itemsCount ?? (Array.isArray(ev.items) ? ev.items.length : (ev.unpricedCount || 0)));
    const jackpotIcon = isJackpot ? (ev.hasRareGear ? "💎 " : (ev.hasWillSkillOrBook ? "⚡ " : "🔥 ")) : "";
    badge.textContent = `${jackpotIcon}${bodyMc} MC · ${itemCnt} предм.`;
    badge.title = `${ev.verdict || ""} | Підтв: ${fmtNum(ev.confirmedAdena)}a (${ev.confirmedRecoveryPct}%) | Оцінка: ${fmtNum(ev.estimatedAdena)}a`;

    const hasEnch = Boolean(ev.hasEnchantedGear) || Number(ev.enchantedGearCount || 0) > 0;
    let plusEl = td.querySelector(".lu4-enchant-plus");
    if (hasEnch) {
      if (!plusEl) {
        plusEl = document.createElement("span");
        plusEl.className = "lu4-enchant-plus";
        plusEl.style.cssText =
          "display:inline-block; margin-left:7px; font-size:18px; font-weight:900; color:#fbbf24; " +
          "line-height:1; vertical-align:middle; text-shadow:0 0 6px rgba(251,191,36,0.45); cursor:help;";
        plusEl.textContent = "+";
        badge.insertAdjacentElement("afterend", plusEl);
      }
      const preview = ev.enchantedGearPreview ? `: ${ev.enchantedGearPreview}` : "";
      plusEl.title = `В інвентарі є заточений армор/біжа/зброя (${ev.enchantedGearCount || 1} шт.)${preview}`;
    } else if (plusEl) {
      plusEl.remove();
    }

    const hasRare = Boolean(ev.hasRareGear) || Number(ev.rareGearCount || 0) > 0;
    let rareEl = td.querySelector(".lu4-rare-badge");
    if (hasRare) {
      if (!rareEl) {
        rareEl = document.createElement("span");
        rareEl.className = "lu4-rare-badge";
        rareEl.style.cssText =
          "display:inline-block; margin-left:6px; padding:2px 6px; border-radius:5px; font-size:10px; font-weight:800; " +
          "background:rgba(168,85,247,0.32); color:#f3e8ff; border:1px solid #c084fc; cursor:help; vertical-align:middle;";
        rareEl.textContent = "💎 RARE";
        td.appendChild(rareEl);
      }
      rareEl.title = `В інвентарі є Rare-еквіп: ${ev.rareGearPreview || "Rare"}`;
    } else if (rareEl) {
      rareEl.remove();
    }

    const hasWill = Boolean(ev.hasWillSkillOrBook);
    let willEl = td.querySelector(".lu4-will-badge");
    if (hasWill) {
      if (!willEl) {
        willEl = document.createElement("span");
        willEl.className = "lu4-will-badge";
        willEl.style.cssText =
          "display:inline-block; margin-left:6px; padding:2px 6px; border-radius:5px; font-size:10px; font-weight:800; " +
          "background:rgba(14,165,233,0.28); color:#e0f2fe; border:1px solid #38bdf8; cursor:help; vertical-align:middle;";
        willEl.textContent = "⚡ WILL";
        td.appendChild(willEl);
      }
      willEl.title = `Є Archer's / Fighter's / Magician's Will: ${ev.willPreview || "Will"}`;
    } else if (willEl) {
      willEl.remove();
    }
  }

  function updatePanelStatus(text, ok = true) {
    const el = document.getElementById("lu4-scanner-status");
    if (el) {
      el.textContent = text;
      el.style.color = ok ? "#4ade80" : "#fbbf24";
    }
  }

  function isPurchasePageNotFound(doc = document) {
    if (!doc) return false;
    const hasCharUi = Boolean(
      doc.querySelector("#purchase-form, #character-summary-title, [data-bs-target^=\"#character-subjob-\"]")
    );
    if (hasCharUi) return false;
    const inv = parseInventoryDocument(doc);
    const sk = parseSkillsDocument(doc);
    if (inv.length > 0 || sk.length > 0) return false;
    const bodyTxt = (doc.body?.textContent || "").replace(/\s+/g, " ").trim().toLowerCase();
    const titleTxt = (doc.title || "").trim().toLowerCase();
    return (
      bodyTxt.includes("сторінка не знайдена") ||
      bodyTxt.includes("page not found") ||
      bodyTxt.includes("страница не найдена") ||
      /\b404\b/.test(bodyTxt) ||
      /\b404\b/.test(titleTxt)
    );
  }

  function isUnfilteredTavernListUrl(urlStr = location.href) {
    try {
      const u = new URL(urlStr, location.origin);
      if (!u.pathname.includes("/panel/market/8")) return false;
      const p = u.searchParams;
      const clsId = (p.get("class_id") || "").trim();
      const lvlMin = (p.get("level_min") || "").trim();
      const lvlMax = (p.get("level_max") || "").trim();
      const transfer = (p.get("class_transfer_type") || "").trim();
      const q = (p.get("q") || p.get("search") || "").trim();
      if (clsId && clsId !== "-1") return false;
      if (lvlMin || lvlMax || q) return false;
      if (transfer && transfer !== "-1") return false;
      return true;
    } catch (_e) {
      return false;
    }
  }

  async function scanCurrentPurchasePage() {
    const m = location.pathname.match(/purchase-character\/(\d+)/);
    const fallbackId = m ? parseInt(m[1], 10) : 0;
    if (fallbackId > 0 && isPurchasePageNotFound(document)) {
      updatePanelStatus(`🚫 Лот #${fallbackId} повернув 404 — позначаю як «Продано» в базі...`, false);
      const soldResp = await sendBg({
        type: "LU4_SYNC_TAVERN",
        payload: {
          server: getActiveServerName(document),
          source: "purchase_404",
          soldIds: [fallbackId],
          lots: [],
        },
      });
      if (soldResp.ok && soldResp.data?.ok) {
        updatePanelStatus(`🚫 Лот #${fallbackId} продано/видалено (404) — прибрано з активних!`, false);
      } else {
        updatePanelStatus(`🚫 Лот #${fallbackId} недоступний (404), але сервер БД не відповів.`, false);
      }
      return;
    }
    const meta = parsePurchasePageMeta(document, fallbackId);
    if (!meta.shopId) return;
    const shopId = meta.shopId;
    const inventoryItems = parseInventoryDocument(document);
    const skills = parseSkillsDocument(document);
    if (!meta.mcPrice && inventoryItems.length === 0 && skills.length === 0) return;

    updatePanelStatus(`Сканую лот #${shopId} (${inventoryItems.length} предм., ${skills.length} скілів)...`, true);
    const resp = await sendBg({
      type: "LU4_SYNC_TAVERN",
      payload: {
        server: meta.server,
        source: "purchase_page",
        lots: [
          {
            shopId,
            server: meta.server,
            race: meta.race,
            gender: meta.gender,
            chibi: meta.chibi,
            title: meta.title,
            mainClass: meta.mainClass,
            lvl: meta.lvl,
            subclasses: meta.subclasses,
            mcPrice: meta.mcPrice,
            purchaseUrl: location.href,
            inventoryItems,
            skills,
          },
        ],
      },
    });
    if (resp.ok && resp.data?.ok) {
      const ev = resp.data.evaluations?.[String(shopId)];
      if (ev) {
        updatePanelStatus(
          `#${shopId}: ${ev.verdict} · Підтв ${fmtNum(ev.confirmedAdena)}a + Оцінка ${fmtNum(ev.estimatedAdena)}a · Завдань HUD: ${resp.data.tasksCount || 0}`,
          true
        );
      }
    } else {
      updatePanelStatus("Немає зв'язку з 127.0.0.1:5000 (запустіть START_HUD.bat)", false);
    }
  }

  function stopOnlineMonitor(reason) {
    monitorActive = false;
    activeAutoPageUrl = "";
    visitedAutoPages.clear();
    clearCountdown();
    if (monitorTimer) {
      clearTimeout(monitorTimer);
      monitorTimer = null;
    }
    const btn = document.getElementById("lu4-btn-monitor");
    if (btn) {
      btn.textContent = "▶ Авто (2-3с)";
      btn.style.background = "#1e293b";
    }
    if (reason) updatePanelStatus(reason, false);
  }

  function getPageNumberFromUrl(urlStr) {
    try {
      const u = new URL(urlStr || location.href, location.origin);
      const p = parseInt(u.searchParams.get("page") || "1", 10);
      return Number.isFinite(p) && p > 0 ? p : 1;
    } catch (_e) {
      return 1;
    }
  }

  function parseNextPageUrl(doc, currentUrl) {
    if (!doc) return "";
    const curPage = getPageNumberFromUrl(currentUrl);
    const links = Array.from(doc.querySelectorAll('.pagination a[href], a.page-link[href], a[rel="next"][href]'));
    const resolveValid = (a) => {
      if (!a) return "";
      if (a.classList.contains("disabled") || a.closest("li.disabled")) return "";
      const href = (a.getAttribute("href") || "").trim();
      if (!href || href === "#" || href.startsWith("javascript:")) return "";
      try {
        const u = new URL(href, currentUrl || location.href);
        if (u.origin !== location.origin) return "";
        const target = u.toString();
        const nextP = getPageNumberFromUrl(target);
        if (nextP > 60 || nextP <= curPage) return "";
        if (target === currentUrl || visitedAutoPages.has(target)) return "";
        return target;
      } catch (_e) {
        return "";
      }
    };

    const relNext = doc.querySelector('a.page-link[rel="next"][href], a[rel="next"][href]');
    const relUrl = resolveValid(relNext);
    if (relUrl) return relUrl;

    for (const a of links) {
      const cand = resolveValid(a);
      if (cand && getPageNumberFromUrl(cand) === curPage + 1) return cand;
    }
    for (const a of links) {
      const txt = (a.textContent || "").trim();
      if (txt === "»" || txt === "›" || txt === ">" || txt.toLowerCase().includes("next")) {
        const cand = resolveValid(a);
        if (cand) return cand;
      }
    }
    return "";
  }

  function countSkippedFailures() {
    return Object.values(sessionFailCounts).filter((cnt) => Number(cnt) >= 3).length;
  }

  function formatDoneLabel() {
    const skippedFailCnt = countSkippedFailures();
    if (skippedFailCnt > 0) {
      return `⚠️ Завершено з пропусками (${skippedFailCnt} чарів не збереглися — перевірте server.log) · повтор через`;
    }
    return "🟢 Усі сторінки пройдено · перевірка новинок через";
  }

  function scheduleNextPoll(customDelayMs = 0, labelPrefix = "", isQueueContinue = false, targetUrl = "") {
    if (!monitorActive) return;
    if (monitorTimer) clearTimeout(monitorTimer);
    const delayMs =
      customDelayMs > 0
        ? customDelayMs
        : 60000 + Math.floor(Math.random() * 15000); // 60–75s idle monitor interval once all pages are complete
    const lbl = labelPrefix || "🟢 Авто-монітор: наступна перевірка через";
    startCountdown(Date.now() + delayMs, lbl, customDelayMs > 0 && !isQueueContinue);
    monitorTimer = setTimeout(async () => {
      clearCountdown();
      if (!monitorActive) return;
      const needFetch = !isQueueContinue || Boolean(targetUrl && targetUrl !== location.href);
      const result = await scanTavernList(needFetch, targetUrl);
      if (monitorActive) {
        if (result && result.retryAfterMs > 0) {
          scheduleNextPoll(result.retryAfterMs, "⏳ Ліміт lu4.org (429): авто-продовження через", true, activeAutoPageUrl);
        } else if (result && result.remaining > 0) {
          const queueDelay = 2200 + Math.floor(Math.random() * 1000);
          const pgLabel = result.curPageNum > 1 ? ` (стор. ${result.curPageNum}, у черзі ${result.remaining})` : ` (у черзі ще ${result.remaining})`;
          scheduleNextPoll(queueDelay, `🟢 Авто-скан${pgLabel}: наступні 4 через`, true, activeAutoPageUrl);
        } else if (result && result.nextPageUrl) {
          visitedAutoPages.add(activeAutoPageUrl || location.href);
          activeAutoPageUrl = result.nextPageUrl;
          const nextP = getPageNumberFromUrl(result.nextPageUrl);
          const pageDelay = 2200 + Math.floor(Math.random() * 1000);
          scheduleNextPoll(pageDelay, `🟢 Стор. ${result.curPageNum || 1} готова → стор. ${nextP} через`, true, activeAutoPageUrl);
        } else {
          activeAutoPageUrl = "";
          visitedAutoPages.clear();
          scheduleNextPoll(0, formatDoneLabel(), false, "");
        }
      }
    }, delayMs);
  }

  async function scanTavernList(fromBackgroundRefresh = false, overridePageUrl = "") {
    if (isScanning) return { ok: false, remaining: 0, retryAfterMs: 0, nextPageUrl: "", curPageNum: 1 };
    const nowMs = Date.now();
    if (!fromBackgroundRefresh && cooldownUntilTs > nowMs) {
      const remSec = Math.ceil((cooldownUntilTs - nowMs) / 1000);
      updatePanelStatus(`⏳ Ліміт lu4.org (429) ще активний — зачекайте ${remSec}с`, false);
      return { ok: false, remaining: 0, retryAfterMs: cooldownUntilTs - nowMs, nextPageUrl: "", curPageNum: getPageNumberFromUrl(overridePageUrl || location.href) };
    }

    clearCountdown();
    isScanning = true;
    let retryAfterMs = 0;
    let remainingCount = 0;
    const effectiveUrl =
      overridePageUrl ||
      (location.pathname.includes("/panel/market/") && !location.pathname.includes("/purchase-character/")
        ? location.href
        : "https://lu4.org/panel/market/8?class_id=-1&level_min=&level_max=&class_transfer_type=-1");
    const curPageNum = getPageNumberFromUrl(effectiveUrl);
    try {
      let targetDoc = document;
      if (fromBackgroundRefresh || (overridePageUrl && overridePageUrl !== location.href)) {
        updatePanelStatus(
          curPageNum > 1
            ? `🔄 Завантажую стор. ${curPageNum} Таверни...`
            : "🔄 Перевіряю нові ID на 1-й сторінці Таверни...",
          true
        );
        const r = await fetch(effectiveUrl, { credentials: "same-origin", cache: "no-store" });
        if (r.status === 429) {
          consecutive429s = Math.min(4, consecutive429s + 1);
          baseInvDelayMs = Math.min(20000, baseInvDelayMs + 3000);
          const waitSec = parseRetryAfterSec(r, Math.min(180, 60 * consecutive429s));
          retryAfterMs = waitSec * 1000;
          cooldownUntilTs = Date.now() + retryAfterMs;
          if (!monitorActive) {
            startCountdown(cooldownUntilTs, "⏳ Ліміт lu4.org (429): зачекайте", true);
          }
          return { ok: false, remaining: 0, retryAfterMs, nextPageUrl: "", curPageNum };
        }
        if (r.status === 403) {
          stopOnlineMonitor("⛔ Доступ обмежено (HTTP 403) — моніторинг зупинено");
          return { ok: false, remaining: 0, retryAfterMs: 0, nextPageUrl: "", curPageNum };
        }
        if (!r.ok) {
          updatePanelStatus(`Помилка завантаження Таверни (HTTP ${r.status})`, false);
          return { ok: false, remaining: 0, retryAfterMs: 0, nextPageUrl: "", curPageNum };
        }
        const html = await r.text();
        if (html.includes("/profile/login")) {
          stopOnlineMonitor("⚠️ Сесія закінчилась — перезайдіть на lu4.org");
          return { ok: false, remaining: 0, retryAfterMs: 0, nextPageUrl: "", curPageNum };
        }
        targetDoc = new DOMParser().parseFromString(html, "text/html");
      }

      const nextPageUrl = parseNextPageUrl(targetDoc, effectiveUrl);

      const activeSrv = getActiveServerName(targetDoc);
      const srvLow = activeSrv.toLowerCase();
      if (!srvLow.includes("grey") && !srvLow.includes("gray")) {
        stopOnlineMonitor(`⚠️ Вибрано «${activeSrv}» замість Lu4 - Grey — скан призупинено`);
        return { ok: false, remaining: 0, retryAfterMs: 0, nextPageUrl: "", curPageNum };
      }

      const rows = parseListRows(targetDoc);
      if (!rows.length) {
        updatePanelStatus("На цій сторінці персонажів не знайдено.", false);
        return { ok: false, remaining: 0, retryAfterMs: 0, nextPageUrl, curPageNum };
      }

      const knownResp = await sendBg({ type: "LU4_GET_KNOWN_IDS" });
      if (!knownResp.ok && !knownResp.v2Enabled) {
        updatePanelStatus("⚠️ Немає зв'язку з сервером (запустіть START_LU4.bat)", false);
        return { ok: false, remaining: 0, retryAfterMs: 0, nextPageUrl: "", curPageNum };
      }

      const knownData = knownResp.data && typeof knownResp.data === "object" ? knownResp.data : {};
      const knownIds = new Set((knownData.knownIds || []).map((x) => Number(x)));
      const missingSkillsIds = new Set((knownData.missingSkillsIds || []).map((x) => Number(x)));
      evalByShopId = Object.assign(evalByShopId, knownData.evaluations || {});

      // Render already-known badges immediately on current page
      if (!overridePageUrl && !fromBackgroundRefresh) {
        rows.forEach((r) => {
          if (evalByShopId[String(r.shopId)]) injectRowBadge(r.rowEl, evalByShopId[String(r.shopId)]);
        });
      }

      const newRows = rows.filter((r) => !knownIds.has(r.shopId));
      const skillBackfillRows = rows.filter((r) => knownIds.has(r.shopId) && missingSkillsIds.has(r.shopId));
      const allCandidateRows = newRows.concat(skillBackfillRows);
      const candidateRows = allCandidateRows.filter((r) => (sessionFailCounts[r.shopId] || 0) < 3);
      // Scan 4 inventories+skills per batch in both auto & manual modes (with auto-backoff on 429)
      const batchCap = 4;
      let batch = candidateRows.slice(0, batchCap);
      if (candidateRows.length > 0 && knownResp.v2Enabled) {
        const claimResp = await sendBg({
          type: "LU4_CLAIM_TAVERN",
          shopIds: candidateRows.slice(0, 40).map((r) => r.shopId),
          maxClaim: batchCap,
          ttlSec: 30,
        });
        if (claimResp && claimResp.ok && !claimResp.skipped && Array.isArray(claimResp.claimed)) {
          const claimedSet = new Set(claimResp.claimed.map((x) => Number(x)));
          batch = candidateRows.filter((r) => claimedSet.has(r.shopId)).slice(0, batchCap);
        }
      }
      remainingCount = Math.max(0, candidateRows.length - batch.length);

      const visibleIds = rows.map((r) => r.shopId);
      const visibleMeta = rows
        .filter((r) => r.gender || r.chibi)
        .map((r) => ({ shopId: r.shopId, gender: r.gender || "", chibi: r.chibi || "" }));
      const isUnfilteredList = isUnfilteredTavernListUrl(effectiveUrl);
      const isDefaultP1 = isUnfilteredList && curPageNum === 1 && !overridePageUrl;
      const syncedLots = [];
      const soldIds = [];
      const failedIds = [];
      let lastSyncData = null;
      let hit429 = false;
      let hardStopped = false;
      for (let i = 0; i < batch.length; i++) {
        const row = batch[i];
        const delaySec = (baseInvDelayMs / 1000).toFixed(1);
        const isBackfill = knownIds.has(row.shopId);
        updatePanelStatus(
          isBackfill
            ? `⚡ Доскан скілів ${i + 1}/${batch.length} (#${row.shopId} · пауза ~${delaySec}с)...`
            : `🔍 Скан інвентарю та скілів ${i + 1}/${batch.length} (#${row.shopId} · пауза ~${delaySec}с)...`,
          true
        );
        try {
          const targetFetchUrl = row.purchaseUrl || row.inventoryUrl;
          const fetchOpts = { credentials: "same-origin" };
          if (targetFetchUrl.includes("get-inventory")) {
            fetchOpts.headers = { "X-Requested-With": "XMLHttpRequest" };
          }
          let invResp = null;
          for (let attempt = 0; attempt < 2; attempt++) {
            try {
              const candResp = await fetch(targetFetchUrl, fetchOpts);
              if (candResp.ok || candResp.status === 404 || candResp.status === 429 || candResp.status === 403) {
                invResp = candResp;
                break;
              }
              invResp = candResp;
            } catch (_fetchErr) {
              invResp = null;
            }
            if (attempt === 0) {
              await sleep(1200);
            }
          }
          if (!invResp) {
            failedIds.push(row.shopId);
            sessionFailCounts[row.shopId] = (sessionFailCounts[row.shopId] || 0) + 1;
            continue;
          }
          if (invResp.status === 404) {
            soldIds.push(row.shopId);
            delete sessionFailCounts[row.shopId];
            if (row.rowEl) row.rowEl.style.opacity = "0.45";
            continue;
          }
          if (invResp.status === 429) {
            hit429 = true;
            consecutive429s = Math.min(4, consecutive429s + 1);
            baseInvDelayMs = Math.min(20000, baseInvDelayMs + 3500);
            const waitSec = parseRetryAfterSec(invResp, Math.min(180, 60 * consecutive429s));
            retryAfterMs = waitSec * 1000;
            cooldownUntilTs = Date.now() + retryAfterMs;
            break;
          }
          if (invResp.status === 403) {
            hardStopped = true;
            stopOnlineMonitor("⛔ Доступ обмежено (HTTP 403) — моніторинг зупинено");
            break;
          }
          if (invResp.ok) {
            const invHtml = await invResp.text();
            if (invHtml.includes("/profile/login")) {
              hardStopped = true;
              stopOnlineMonitor("⚠️ Сесія закінчилась — перезайдіть на lu4.org");
              break;
            }
            const invDoc = new DOMParser().parseFromString(invHtml, "text/html");
            if (isPurchasePageNotFound(invDoc)) {
              soldIds.push(row.shopId);
              delete sessionFailCounts[row.shopId];
              if (row.rowEl) row.rowEl.style.opacity = "0.45";
              continue;
            }
            const inventoryItems = parseInventoryDocument(invDoc);
            const skills = parseSkillsDocument(invDoc);
            const lotObj = {
              shopId: row.shopId,
              server: row.server,
              race: row.race,
              gender: row.gender || "",
              chibi: row.chibi || "",
              title: row.title,
              mainClass: row.mainClass,
              lvl: row.lvl,
              subclasses: row.subclasses,
              mcPrice: row.mcPrice,
              purchaseUrl: row.purchaseUrl,
              inventoryItems,
              skills,
            };
            // Stream each character immediately to local server so verdict badge paints in <50ms!
            const stepResp = await sendBg({
              type: "LU4_SYNC_TAVERN",
              payload: {
                server: row.server,
                source: fromBackgroundRefresh ? "online_poll" : "page_scan",
                visibleIds: i === batch.length - 1 ? visibleIds : [],
                visibleMeta: i === batch.length - 1 ? visibleMeta : [],
                soldIds: i === batch.length - 1 ? soldIds : [],
                isDefaultPage1: i === batch.length - 1 ? isDefaultP1 : false,
                isUnfilteredList: i === batch.length - 1 ? isUnfilteredList : false,
                lots: [lotObj],
              },
            });
            if (stepResp && stepResp.ok && stepResp.data?.ok) {
              syncedLots.push(lotObj);
              delete sessionFailCounts[row.shopId];
              lastSyncData = stepResp.data;
              evalByShopId = Object.assign(evalByShopId, stepResp.data.evaluations || {});
              if (!fromBackgroundRefresh && row.rowEl && evalByShopId[String(row.shopId)]) {
                injectRowBadge(row.rowEl, evalByShopId[String(row.shopId)]);
              }
            } else {
              failedIds.push(row.shopId);
              sessionFailCounts[row.shopId] = (sessionFailCounts[row.shopId] || 0) + 1;
            }
          } else {
            failedIds.push(row.shopId);
            sessionFailCounts[row.shopId] = (sessionFailCounts[row.shopId] || 0) + 1;
          }
        } catch (_err) {
          failedIds.push(row.shopId);
          sessionFailCounts[row.shopId] = (sessionFailCounts[row.shopId] || 0) + 1;
        }
        if (i < batch.length - 1) {
          const jitterMs = Math.floor(Math.random() * 800);
          await sleep(baseInvDelayMs + jitterMs);
        }
      }

      // Always recompute remainingCount after loop so transiently failed rows are retried instead of skipped!
      remainingCount = Math.max(
        0,
        allCandidateRows
          .filter((r) => (sessionFailCounts[r.shopId] || 0) < 3)
          .length - syncedLots.length - soldIds.length
      );

      if (!hit429 && !hardStopped && batch.length > 0 && syncedLots.length === batch.length) {
        // Clean pass! Slowly relax consecutive 429 counter
        consecutive429s = Math.max(0, consecutive429s - 1);
      }

      if (hardStopped && !syncedLots.length) {
        return { ok: false, remaining: remainingCount, retryAfterMs: 0, nextPageUrl: "", curPageNum };
      }

      // If batch was empty (only checking sold status on page 1) or last lot didn't send visibleIds/soldIds yet, sync cleanly
      let syncResp = lastSyncData ? { ok: true, data: lastSyncData } : null;
      if (!batch.length || hit429 || soldIds.length > 0 || !syncResp) {
        syncResp = await sendBg({
          type: "LU4_SYNC_TAVERN",
          payload: {
            server: rows[0].server,
            source: fromBackgroundRefresh ? "online_poll" : "page_scan",
            visibleIds,
            visibleMeta,
            soldIds,
            isDefaultPage1: isDefaultP1,
            isUnfilteredList,
            lots: [],
          },
        });
      }

      if (syncResp.ok && syncResp.data?.ok) {
        if (typeof syncResp.data.tavernSoundEnabled === "boolean") {
          tavernSoundEnabled = syncResp.data.tavernSoundEnabled;
        }
        const evs = syncResp.data.evaluations || {};
        evalByShopId = Object.assign(evalByShopId, evs);
        maybeBeepOnJackpots(evs);
        // Update inline badges on visible DOM rows (when viewing current document)
        if (!overridePageUrl || overridePageUrl === location.href) {
          parseListRows(document).forEach((domRow) => {
            if (evalByShopId[String(domRow.shopId)]) {
              injectRowBadge(domRow.rowEl, evalByShopId[String(domRow.shopId)]);
            }
          });
        }
        const remTxt = remainingCount > 0 ? ` (ще ${remainingCount} у черзі)` : "";
        const pgTag = curPageNum > 1 ? ` · Стор. ${curPageNum}` : "";
        const v2Tag = syncResp.v2
          ? (syncResp.v2.ok ? " · v2 ✅" : ` · v2 ⚠️ ${syncResp.v2.status || "offline"}`)
          : "";
        if (hit429) {
          const savedPrefix = syncedLots.length > 0 ? `Збережено +${syncedLots.length} · ` : "";
          if (!monitorActive) {
            startCountdown(
              cooldownUntilTs,
              `⏳ ${savedPrefix}Ліміт lu4.org (429): зачекайте`,
              true
            );
          }
        } else if (!hardStopped && candidateRows.length > 0 && batch.length === 0) {
          updatePanelStatus(
            `⏳ Зайнято іншим сканом (ще ${remainingCount}) — повтор...${pgTag}`,
            false
          );
        } else if (!hardStopped && failedIds.length > 0 && syncedLots.length === 0) {
          updatePanelStatus(
            `⚠️ Помилка завантаження (#${failedIds.join(", #")})${remTxt}${pgTag} · Всього: ${syncResp.data.totalTracked || 0}${v2Tag}`,
            false
          );
        } else if (!hardStopped) {
          const failTag = failedIds.length > 0 ? ` · ⚠️ повтор #${failedIds.join(", #")}` : "";
          updatePanelStatus(
            `✅ +${syncedLots.length} нових${remTxt}${failTag}${pgTag} · Всього: ${syncResp.data.totalTracked || 0}${v2Tag} · 🎯 Завд. HUD: ${syncResp.data.tasksCount || 0}`,
            true
          );
        }
        return { ok: true, remaining: remainingCount, retryAfterMs, nextPageUrl, curPageNum };
      } else {
        updatePanelStatus("⚠️ Помилка синхронізації з локальним сервером", false);
        return { ok: false, remaining: remainingCount, retryAfterMs, nextPageUrl, curPageNum };
      }
    } finally {
      isScanning = false;
    }
  }

  function toggleOnlineMonitor() {
    if (monitorActive) {
      stopOnlineMonitor("⏸ Авто-моніторинг на паузі.");
      return;
    }
    monitorActive = true;
    activeAutoPageUrl = location.href;
    visitedAutoPages.clear();
    Object.keys(sessionFailCounts).forEach((k) => delete sessionFailCounts[k]);
    const btn = document.getElementById("lu4-btn-monitor");
    if (btn) {
      btn.textContent = "⏸ Пауза авто";
      btn.style.background = "#16a34a";
    }
    scanTavernList(false, "").then((res) => {
      if (!monitorActive) return;
      if (res && res.retryAfterMs > 0) {
        scheduleNextPoll(res.retryAfterMs, "⏳ Ліміт lu4.org (429): авто-продовження через", true, activeAutoPageUrl);
      } else if (res && res.remaining > 0) {
        const queueDelay = 2200 + Math.floor(Math.random() * 1000);
        scheduleNextPoll(queueDelay, `🟢 Авто-скан (у черзі ще ${res.remaining}): наступні 4 через`, true, activeAutoPageUrl);
      } else if (res && res.nextPageUrl) {
        visitedAutoPages.add(activeAutoPageUrl || location.href);
        activeAutoPageUrl = res.nextPageUrl;
        const nextP = getPageNumberFromUrl(res.nextPageUrl);
        const pageDelay = 2200 + Math.floor(Math.random() * 1000);
        scheduleNextPoll(pageDelay, `🟢 Стор. ${res.curPageNum || 1} готова → стор. ${nextP} через`, true, activeAutoPageUrl);
      } else {
        activeAutoPageUrl = "";
        visitedAutoPages.clear();
        scheduleNextPoll(0, formatDoneLabel(), false, "");
      }
    });
  }

  // Zero-request passive capture: whenever the user clicks 'Інвентар' themselves on lu4.org,
  // capture the already-loaded Bootstrap modal without sending ANY extra HTTP request!
  function installPassiveModalCapture() {
    document.addEventListener(
      "click",
      (ev) => {
        const link = ev.target?.closest?.('a[href*="get-inventory?shop_id="]');
        if (!link) return;
        const tr = link.closest("tr");
        if (!tr) return;
        const parsed = parseListRows(document).find((r) => r.rowEl === tr);
        if (parsed) lastClickedRow = parsed;
      },
      true
    );

    const observer = new MutationObserver(() => {
      if (!lastClickedRow) return;
      const modal = document.querySelector(".modal.show [data-market-tabs], .modal [data-market-tabs]");
      if (!modal) return;
      const panes = modal.querySelectorAll('.tab-pane[id^="character-inventory-"], .tab-pane[id^="type-"]');
      if (!panes.length) return;
      const items = parseInventoryDocument(modal);
      if (!items.length) return;
      const key = `${lastClickedRow.shopId}|${items.length}`;
      if (key === lastPassiveModalKey) return;
      lastPassiveModalKey = key;

      const rowSnap = lastClickedRow;
      const modalSrvLow = String(rowSnap.server || "").toLowerCase();
      if (!modalSrvLow.includes("grey") && !modalSrvLow.includes("gray")) return;
      sendBg({
        type: "LU4_SYNC_TAVERN",
        payload: {
          server: rowSnap.server,
          source: "passive_modal",
          lots: [
            {
              shopId: rowSnap.shopId,
              server: rowSnap.server,
              race: rowSnap.race,
              title: rowSnap.title,
              mainClass: rowSnap.mainClass,
              lvl: rowSnap.lvl,
              subclasses: rowSnap.subclasses,
              mcPrice: rowSnap.mcPrice,
              purchaseUrl: rowSnap.purchaseUrl,
              inventoryItems: items,
            },
          ],
        },
      }).then((resp) => {
        if (resp.ok && resp.data?.ok) {
          const ev = resp.data.evaluations?.[String(rowSnap.shopId)];
          if (ev) {
            evalByShopId[String(rowSnap.shopId)] = ev;
            injectRowBadge(rowSnap.rowEl, ev);
            if (!monitorActive && !isScanning) {
              updatePanelStatus(
                `👁 Захоплено #${rowSnap.shopId} (без дод. запитів!) · 🎯 Завд. HUD: ${resp.data.tasksCount || 0}`,
                true
              );
            }
          }
        }
      });
    });

    passiveObserver = observer;
    observer.observe(document.body, { childList: true, subtree: true });
  }

  function unmountControlBar() {
    if (!widgetMounted) return;
    stopOnlineMonitor("");
    const bar = document.getElementById("lu4-tavern-floating-bar");
    if (bar) bar.remove();
    document
      .querySelectorAll(".lu4-ai-tavern-badge, .lu4-enchant-plus, .lu4-rare-badge, .lu4-will-badge")
      .forEach((el) => el.remove());
    if (passiveObserver) {
      try {
        passiveObserver.disconnect();
      } catch (_e) {}
      passiveObserver = null;
    }
    widgetMounted = false;
  }

  function mountControlBar() {
    if (widgetMounted || document.getElementById("lu4-tavern-floating-bar")) return;
    widgetMounted = true;
    const bar = document.createElement("div");
    bar.id = "lu4-tavern-floating-bar";
    bar.style.cssText =
      "position:fixed; bottom:14px; right:14px; z-index:99999; background:#0f172a; color:#f1f5f9; " +
      "border:1px solid #d4a03d; border-radius:10px; padding:10px 12px; box-shadow:0 8px 28px rgba(0,0,0,0.55); " +
      "font-family:Segoe UI,system-ui,sans-serif; font-size:12px; max-width:460px;";

    const isPurchase = location.pathname.includes("/purchase-character/");
    let extVer = "";
    try {
      const mf = chrome.runtime?.getManifest?.();
      extVer = mf ? (mf.version_name || mf.version || "") : "";
    } catch (_e) {}
    const verBadge = extVer
      ? `<span id="lu4-ext-version" style="font-size:10px; color:#94a3b8; background:#1e293b; border:1px solid #334155; border-radius:4px; padding:1px 5px; font-weight:600;" title="Активна версія розширення Chrome">v${escapeHtml(extVer)}</span>`
      : "";
    bar.innerHTML = `
      <div style="display:flex; align-items:center; justify-content:space-between; gap:8px; margin-bottom:6px;">
        <div style="display:flex; align-items:center; gap:6px;">
          <b style="color:#f5c542;">🍺 LU4 Сканер Таверни (${escapeHtml(getActiveServerName())})</b>
          ${verBadge}
        </div>
        <a href="${escapeHtml(activeBaseUrl)}/#tavern" target="_blank" style="color:#38bdf8; text-decoration:none; font-weight:700;">🌐 Відкрити базу ↗</a>
      </div>
      <div id="lu4-scanner-status" style="color:#94a3b8; margin-bottom:8px; line-height:1.3;">Готово до сканування (паузи 2.2–3.0с, миттєвий стрім у базу).</div>
      <div style="display:flex; gap:6px; flex-wrap:wrap;">
        <button id="lu4-btn-scan" style="background:#d4a03d; color:#0b0e14; border:none; border-radius:6px; padding:5px 10px; font-weight:700; cursor:pointer;">
          ${isPurchase ? "🔍 Оцінити цього чара" : "🔍 Скан (до 4)"}
        </button>
        ${
          isPurchase
            ? ""
            : '<button id="lu4-btn-monitor" style="background:#1e293b; color:#f1f5f9; border:1px solid #334155; border-radius:6px; padding:5px 10px; font-weight:700; cursor:pointer;" title="Автоматично доскановує чергу по 4 чари з паузою 2-3с, а коли сторінка готова — перевіряє новинки раз на хвилину">▶ Авто (2-3с)</button>'
        }
        <button id="lu4-btn-v2" title="Налаштування синхронізації з LU4 Grey" style="background:#172030; color:#cbd5e1; border:1px solid #334155; border-radius:6px; padding:5px 8px; font-weight:700; cursor:pointer;">
          ⚙ v2
        </button>
      </div>
      <div id="lu4-v2-box" style="display:none; flex-direction:column; gap:5px; margin-top:8px; padding-top:6px; border-top:1px solid #1e293b;">
        <label style="display:flex; align-items:center; gap:6px; font-size:11px; color:#cbd5e1;">
          <input id="lu4-v2-enabled" type="checkbox" /> Увімкнути v2 sync + claim
        </label>
        <input id="lu4-v2-url" type="url" placeholder="http://127.0.0.1:8000" style="background:#111827; color:#e5e7eb; border:1px solid #334155; border-radius:4px; padding:4px 6px; font-size:11px;" />
        <input id="lu4-v2-key" type="password" placeholder="API Key (lu4_...)" style="background:#111827; color:#e5e7eb; border:1px solid #334155; border-radius:4px; padding:4px 6px; font-size:11px;" />
        <button id="lu4-v2-save" style="background:#2563eb; color:#fff; border:none; border-radius:5px; padding:4px 8px; font-size:11px; font-weight:700; cursor:pointer;">
          Зберегти v2
        </button>
      </div>
    `;
    document.body.appendChild(bar);

    document.getElementById("lu4-btn-v2")?.addEventListener("click", () => {
      const box = document.getElementById("lu4-v2-box");
      if (!box) return;
      const open = box.style.display !== "none";
      box.style.display = open ? "none" : "flex";
      if (!open) {
        sendBg({ type: "LU4_GET_V2_CONFIG" }).then((res) => {
          const cfg = (res && res.config) || {};
          const chk = document.getElementById("lu4-v2-enabled");
          const urlIn = document.getElementById("lu4-v2-url");
          const keyIn = document.getElementById("lu4-v2-key");
          if (chk) chk.checked = Boolean(cfg.v2Enabled);
          if (urlIn) urlIn.value = String(cfg.v2ApiUrl || "http://127.0.0.1:8000");
          if (keyIn) keyIn.value = String(cfg.v2ApiKey || "");
        });
      }
    });

    document.getElementById("lu4-v2-save")?.addEventListener("click", () => {
      const chk = document.getElementById("lu4-v2-enabled");
      const urlIn = document.getElementById("lu4-v2-url");
      const keyIn = document.getElementById("lu4-v2-key");
      sendBg({
        type: "LU4_SET_V2_CONFIG",
        payload: {
          v2Enabled: Boolean(chk && chk.checked),
          v2ApiUrl: String(urlIn ? urlIn.value : "http://127.0.0.1:8000"),
          v2ApiKey: String(keyIn ? keyIn.value : ""),
        },
      }).then((res) => {
        const box = document.getElementById("lu4-v2-box");
        if (box) box.style.display = "none";
        const cfg = (res && res.config) || {};
        const on = Boolean(cfg.v2Enabled && cfg.v2ApiKey);
        if (!on) {
          updatePanelStatus("ℹ️ v2 sync вимкнено.", true);
          return;
        }
        updatePanelStatus("⏳ Перевіряю з'єднання з сервером v2...", true);
        sendBg({ type: "LU4_TEST_V2_CONFIG", payload: cfg }).then((testRes) => {
          if (testRes && testRes.ok && !testRes.skipped) {
            updatePanelStatus("✅ v2 підключено (ключ підтверджено!).", true);
          } else {
            updatePanelStatus(
              `⚠️ v2 збережено, але сервер не відповів (${testRes?.error || "перевірте :8000"}).`,
              false
            );
          }
        });
      });
    });

    document.getElementById("lu4-btn-scan")?.addEventListener("click", () => {
      if (isPurchase) scanCurrentPurchasePage();
      else {
        Object.keys(sessionFailCounts).forEach((k) => delete sessionFailCounts[k]);
        scanTavernList(false);
      }
    });
    document.getElementById("lu4-btn-monitor")?.addEventListener("click", toggleOnlineMonitor);
    if (!isPurchase) installPassiveModalCapture();

    // Auto-evaluate current purchase page OR paint cached badges on list page immediately
    if (isPurchase) {
      scanCurrentPurchasePage();
    } else {
      sendBg({ type: "LU4_GET_KNOWN_IDS" }).then((resp) => {
        if (resp.ok && resp.data?.ok) {
          if (typeof resp.data.tavernSoundEnabled === "boolean") {
            tavernSoundEnabled = resp.data.tavernSoundEnabled;
          }
          evalByShopId = resp.data.evaluations || {};
          let painted = 0;
          parseListRows(document).forEach((r) => {
            if (evalByShopId[String(r.shopId)]) {
              injectRowBadge(r.rowEl, evalByShopId[String(r.shopId)]);
              painted++;
            }
          });
          updatePanelStatus(
            `Підключено до ${activeBaseUrl} · У базі: ${(resp.data.knownIds || []).length} чарів (на сторінці оцінено: ${painted})`,
            true
          );
        } else {
          updatePanelStatus("Запустіть START_LU4.bat для підключення до єдиної бази.", false);
        }
      });
    }
  }

  async function pollWidgetActivation() {
    const res = await sendBg({ type: "LU4_CHECK_WIDGET_ENABLED" });
    if (res && res.apiUrl) {
      activeBaseUrl = String(res.apiUrl).replace(/\/+$/, "");
    }
    if (res && res.ok && res.enabled === false) {
      if (widgetMounted) unmountControlBar();
      return;
    }
    if (!widgetMounted) {
      mountControlBar();
    }
    if (res && (res.offline || !res.ok)) {
      updatePanelStatus(
        "⚠️ Сервер не запущено — натисніть START_LU4.bat або вкажіть онлайн-адресу в ⚙ v2",
        false
      );
    }
  }

  // Visible by default (including when server is offline so user can open ⚙ v2); hides only if explicitly disabled in website Settings.
  pollWidgetActivation();
  widgetWatcherTimer = setInterval(pollWidgetActivation, 5000);
})();
