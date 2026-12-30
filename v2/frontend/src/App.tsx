import { lazy, Suspense, useCallback, useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Sun,
  Moon,
  Coins,
  Zap,
  Crosshair,
  ScrollText,
  Users,
  Settings,
  Pickaxe,
  Skull,
  BookOpen,
  FlaskConical,
  BookMarked,
  Database,
} from "lucide-react";
import { MobItem, v2Api } from "./api/client";
import { useRealtimeStream } from "./hooks/useRealtimeStream";
import { ItemDetailModal } from "./components/ItemDetailModal";
import { SpawnMapModal } from "./components/SpawnMapModal";
import { DEFAULT_ENABLED_MODULES, EnabledModulesState } from "./tabs/SettingsTab";

const BaseTab = lazy(() => import("./tabs/BaseTab").then((m) => ({ default: m.BaseTab })));
const MarketTab = lazy(() => import("./tabs/MarketTab").then((m) => ({ default: m.MarketTab })));
const SignalsTab = lazy(() => import("./tabs/SignalsTab").then((m) => ({ default: m.SignalsTab })));
const SpoilTab = lazy(() => import("./tabs/SpoilTab").then((m) => ({ default: m.SpoilTab })));
const MobMapTab = lazy(() => import("./tabs/MobMapTab").then((m) => ({ default: m.MobMapTab })));
const RaidBossesTab = lazy(() => import("./tabs/RaidBossesTab").then((m) => ({ default: m.RaidBossesTab })));
const BooksTab = lazy(() => import("./tabs/BooksTab").then((m) => ({ default: m.BooksTab })));
const AlchemyTab = lazy(() => import("./tabs/AlchemyTab").then((m) => ({ default: m.AlchemyTab })));
const HuntTab = lazy(() => import("./tabs/HuntTab").then((m) => ({ default: m.HuntTab })));
const QuestsTab = lazy(() => import("./tabs/QuestsTab").then((m) => ({ default: m.QuestsTab })));
const TavernTab = lazy(() => import("./tabs/TavernTab").then((m) => ({ default: m.TavernTab })));
const GuidesTab = lazy(() => import("./tabs/GuidesTab").then((m) => ({ default: m.GuidesTab })));
const SettingsTab = lazy(() => import("./tabs/SettingsTab").then((m) => ({ default: m.SettingsTab })));

type TabId =
  | "base"
  | "market"
  | "signals"
  | "spoil"
  | "mobmap"
  | "raidbosses"
  | "books"
  | "alchemy"
  | "hunt"
  | "quests"
  | "tavern"
  | "guides"
  | "settings";

const MODULES_STORAGE_KEY = "lu4_enabled_modules_v3";

const TAB_PAGE_META: Record<TabId, { title: string; subtitle: string }> = {
  base: { title: "📚 Єдина База LU4", subtitle: "Пошук по предметах, ресурсах, крафту, рідкісних (Rare), мобах і спойлу" },
  market: { title: "📦 Ринок Глудіо", subtitle: "Живі ціни, курс MC, орієнтири @GiranInfo_bot і кристалізація" },
  signals: { title: "🚨 Сигнали Навару", subtitle: "Активні угоди перепродажу, кристалізації та історія" },
  spoil: { title: "⛏️ Спойлер & Вигода", subtitle: "Вибірка мобів за рівнями, ресурсами та очікуваною вигодою" },
  mobmap: { title: "🗺️ Карта Мобів & Підземелля", subtitle: "Усі 888 мобів і 28 планів поверхів підземель на світовій мапі LU4" },
  raidbosses: { title: "🐉 Рейд-Боси & Таймер", subtitle: "Координати, дроп і спільний живий трекер респавну (SSE)" },
  books: { title: "📚 Книги Скілів", subtitle: "Дроп манускриптів за класами та пошук у Таверні" },
  alchemy: { title: "⚗️ Алхімія LU4", subtitle: "Скрині реагентів, компоненти, рецепти та олії з живими цінами" },
  hunt: { title: "🎯 Оцінка спотів (каталог)", subtitle: "Класичний список мобів із базової БД та швидким спавном" },
  quests: { title: "📜 Квести BH", subtitle: "Повторювані та вигідні квести для спойлера" },
  tavern: { title: "🍺 Таверна персонажів", subtitle: "Оцінка Rare/Will/еквіпу та мультифільтр персонажів" },
  guides: { title: "📖 Гайди LU4", subtitle: "Практичні посібники спеціально під механіки LU4 (Grey / MasterWork)" },
  settings: { title: "⚙️ Налаштування", subtitle: "Вибір розділів сайту, перемикач Chrome-віджета Таверни та онлайн-доступ" },
};

function readInitialTabFromHash(): TabId {
  const h = (typeof window !== "undefined" ? window.location.hash : "").replace(/^#/, "").toLowerCase();
  if (
    h === "market" ||
    h === "signals" ||
    h === "spoil" ||
    h === "mobmap" ||
    h === "raidbosses" ||
    h === "books" ||
    h === "alchemy" ||
    h === "hunt" ||
    h === "quests" ||
    h === "tavern" ||
    h === "guides" ||
    h === "settings"
  ) {
    return h;
  }
  return "base";
}

function readInitialModules(): EnabledModulesState {
  try {
    const raw = localStorage.getItem(MODULES_STORAGE_KEY);
    if (!raw) return DEFAULT_ENABLED_MODULES;
    const parsed = JSON.parse(raw);
    return {
      tavern: Boolean(parsed?.tavern),
      maps_spoil: Boolean(parsed?.maps_spoil),
      market_signals: Boolean(parsed?.market_signals),
      raidbosses: Boolean(parsed?.raidbosses),
      guides_extra: Boolean(parsed?.guides_extra),
    };
  } catch {
    return DEFAULT_ENABLED_MODULES;
  }
}

export function App() {
  const [tab, setTab] = useState<TabId>(readInitialTabFromHash);
  const [enabledModules, setEnabledModules] = useState<EnabledModulesState>(readInitialModules);
  const [theme, setTheme] = useState<"dark" | "light">(() => {
    try {
      return localStorage.getItem("lu4_v2_theme") === "light" ? "light" : "dark";
    } catch {
      return "dark";
    }
  });
  const [toast, setToast] = useState<string | null>(null);
  const [openItemId, setOpenItemId] = useState<number | null>(null);
  const [openMob, setOpenMob] = useState<MobItem | null>(null);
  const [mobMapQuery, setMobMapQuery] = useState("");
  const [tavernQuery, setTavernQuery] = useState("");

  const handleChangeModules = useCallback((next: EnabledModulesState) => {
    setEnabledModules(next);
    try {
      localStorage.setItem(MODULES_STORAGE_KEY, JSON.stringify(next));
    } catch {
      // ignore storage errors
    }
  }, []);

  const navigateToMobMap = useCallback((q: string) => {
    setMobMapQuery(q);
    setTab("mobmap");
  }, []);

  const navigateToTavern = useCallback((q: string) => {
    setTavernQuery(q);
    setTab("tavern");
  }, []);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
  }, []);

  useEffect(() => {
    if (!toast) return;
    const t = window.setTimeout(() => setToast(null), 2600);
    return () => window.clearTimeout(t);
  }, [toast]);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    try {
      localStorage.setItem("lu4_v2_theme", theme);
    } catch {
      // ignore
    }
  }, [theme]);

  useEffect(() => {
    const meta = TAB_PAGE_META[tab] || TAB_PAGE_META.base;
    document.title = `${meta.title} — LU4 Grey`;
    try {
      const targetHash = tab === "base" ? "" : `#${tab}`;
      if (window.location.hash !== targetHash) {
        window.history.replaceState(null, "", targetHash || `${window.location.pathname}${window.location.search}`);
      }
    } catch {
      // ignore history errors
    }
  }, [tab]);

  const { status: sseStatus, seq } = useRealtimeStream(showToast);

  const statsQ = useQuery({
    queryKey: ["stats"],
    queryFn: () => v2Api.getStats(),
  });

  const navItems: Array<{ id: TabId; label: string; Icon: typeof Coins }> = [
    { id: "base", label: "База", Icon: Database },
  ];
  if (enabledModules.tavern) {
    navItems.push({ id: "tavern", label: "Таверна", Icon: Users });
  }
  if (enabledModules.raidbosses) {
    navItems.push({ id: "raidbosses", label: "Рейд-Боси", Icon: Skull });
  }
  if (enabledModules.market_signals) {
    navItems.push({ id: "market", label: "Ринок", Icon: Coins });
    navItems.push({ id: "signals", label: `Сигнали (${statsQ.data?.activeSignalsCount || 0})`, Icon: Zap });
  }
  if (enabledModules.maps_spoil) {
    navItems.push({ id: "spoil", label: "Спойл", Icon: Pickaxe });
    navItems.push({ id: "mobmap", label: "Карта мобів", Icon: Crosshair });
  }
  if (enabledModules.guides_extra) {
    navItems.push({ id: "books", label: "Книги", Icon: BookOpen });
    navItems.push({ id: "alchemy", label: "Алхімія", Icon: FlaskConical });
    navItems.push({ id: "quests", label: "Квести BH", Icon: ScrollText });
    navItems.push({ id: "guides", label: "Гайди LU4", Icon: BookMarked });
  }
  navItems.push({ id: "settings", label: "Налаштування", Icon: Settings });

  const activeMeta = TAB_PAGE_META[tab] || TAB_PAGE_META.base;

  return (
    <div className="min-h-screen">
      <header
        className="sticky top-0 z-30 border-b px-3 py-2.5 sm:px-4 sm:py-3"
        style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}
      >
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-2 sm:gap-3">
          <div className="flex flex-wrap items-center gap-2 sm:gap-3">
            <span
              className="rounded-lg px-2.5 py-1 text-xs font-black tracking-wide"
              style={{ backgroundColor: "var(--gold)", color: "#0b0e14" }}
            >
              LU4 GREY
            </span>
            <div className="flex flex-col">
              <div className="flex items-center gap-2">
                <span className="text-sm font-extrabold" data-testid="v2-active-page-title">
                  {activeMeta.title}
                </span>
                <span
                  className="hidden rounded-md border px-2 py-0.5 text-[11px] font-semibold sm:inline-block"
                  style={{ borderColor: "var(--gold)", color: "var(--gold)" }}
                >
                  Поточна сторінка
                </span>
              </div>
              <span className="text-[11px]" style={{ color: "var(--text-muted)" }}>
                {activeMeta.subtitle}
              </span>
            </div>
          </div>

          <div className="flex items-center gap-2 text-xs">
            <span
              className="rounded-full border px-2.5 py-1 font-semibold"
              style={{
                borderColor: "var(--border)",
                color: sseStatus === "live" ? "var(--green)" : "var(--gold)",
              }}
            >
              {sseStatus === "live" ? `🟢 Live · #${seq}` : sseStatus === "connecting" ? "🟡 Підключення..." : "🔴 Повтор..."}
            </span>
            <button
              type="button"
              onClick={() => setTheme((t) => (t === "dark" ? "light" : "dark"))}
              className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 font-semibold"
              style={{ borderColor: "var(--border)" }}
            >
              {theme === "dark" ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
              {theme === "dark" ? "Світла" : "Темна"}
            </button>
          </div>
        </div>

        <nav className="mx-auto mt-3 flex max-w-7xl flex-wrap gap-1.5">
          {navItems.map(({ id, label, Icon }) => {
            const active = tab === id;
            return (
              <button
                key={id}
                type="button"
                onClick={() => setTab(id)}
                className="inline-flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs font-bold transition-opacity hover:opacity-90"
                style={{
                  backgroundColor: active ? "var(--gold)" : "var(--bg-subtle)",
                  color: active ? "#0b0e14" : "var(--text-main)",
                  borderColor: active ? "var(--gold)" : "var(--border)",
                }}
              >
                <Icon className="h-3.5 w-3.5" />
                {label}
              </button>
            );
          })}
        </nav>
      </header>

      <main className="mx-auto max-w-7xl px-3 py-4 sm:px-4 sm:py-5">
        <Suspense fallback={<div className="py-12 text-center text-sm">Завантаження розділу...</div>}>
          {tab === "base" && (
            <BaseTab
              onOpenItem={setOpenItemId}
              onOpenMobMap={navigateToMobMap}
              onToast={showToast}
            />
          )}
          {tab === "market" && <MarketTab stats={statsQ.data} onOpenItem={setOpenItemId} onToast={showToast} />}
          {tab === "signals" && <SignalsTab onToast={showToast} />}
          {tab === "spoil" && <SpoilTab onOpenMobOnMap={navigateToMobMap} onToast={showToast} />}
          {tab === "mobmap" && <MobMapTab initialQuery={mobMapQuery} onToast={showToast} />}
          {tab === "raidbosses" && <RaidBossesTab onToast={showToast} />}
          {tab === "books" && <BooksTab onOpenMobOnMap={navigateToMobMap} onSearchTavern={navigateToTavern} />}
          {tab === "alchemy" && <AlchemyTab />}
          {tab === "hunt" && <HuntTab onOpenMobMap={setOpenMob} />}
          {tab === "quests" && <QuestsTab onToast={showToast} />}
          {tab === "tavern" && <TavernTab initialQuery={tavernQuery} />}
          {tab === "guides" && <GuidesTab />}
          {tab === "settings" && (
            <SettingsTab
              enabledModules={enabledModules}
              onChangeModules={handleChangeModules}
              onToast={showToast}
            />
          )}
        </Suspense>
      </main>

      <ItemDetailModal itemId={openItemId} onClose={() => setOpenItemId(null)} onToast={showToast} />
      <SpawnMapModal mob={openMob} onClose={() => setOpenMob(null)} onToast={showToast} />

      {toast && (
        <div
          className="fixed bottom-4 right-4 z-50 rounded-xl border px-4 py-2.5 text-xs font-bold shadow-xl"
          style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--gold)", color: "var(--text-main)" }}
        >
          {toast}
        </div>
      )}
    </div>
  );
}

export default App;
