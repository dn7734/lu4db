import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, Globe, KeyRound, Puzzle, Save, SlidersHorizontal, Smartphone } from "lucide-react";
import { getApiBaseUrl, getSavedApiKey, saveApiBaseUrl, saveApiKey, v2Api } from "../api/client";

export interface EnabledModulesState {
  tavern: boolean;
  maps_spoil: boolean;
  market_signals: boolean;
  raidbosses: boolean;
  guides_extra: boolean;
}

export const DEFAULT_ENABLED_MODULES: EnabledModulesState = {
  tavern: true,
  maps_spoil: true,
  market_signals: true,
  raidbosses: true,
  guides_extra: false,
};

interface SettingsTabProps {
  enabledModules: EnabledModulesState;
  onChangeModules: (next: EnabledModulesState) => void;
  onToast: (msg: string) => void;
}

const MODULE_OPTIONS: Array<{ key: keyof EnabledModulesState; label: string; desc: string }> = [
  { key: "tavern", label: "🍺 Таверна персонажів", desc: "Пошук персонажів, Rare/Will оцінка та мультифільтр" },
  { key: "maps_spoil", label: "🗺️ Карта мобів & Спойл-таблиця", desc: "Інтерактивна мапа спавнів та окремий фільтр спойлера" },
  { key: "market_signals", label: "📦 Ринок & Сигнали навару", desc: "Детальні живі лоти ринку, курс MC та сигнали перепродажу" },
  { key: "raidbosses", label: "🐉 Рейд-Боси & Таймер", desc: "Координати РБ, дроп та живий статус респавну" },
  { key: "guides_extra", label: "📚 Книги, Алхімія, Квести BH та Гайди", desc: "Додаткові довідкові розділи для LU4 Grey" },
];

export function SettingsTab({ enabledModules, onChangeModules, onToast }: SettingsTabProps) {
  const qc = useQueryClient();
  const [apiKeyInput, setApiKeyInput] = useState(getSavedApiKey);
  const [apiBaseInput, setApiBaseInput] = useState(getApiBaseUrl);
  const [newKeySecret, setNewKeySecret] = useState("");

  const widgetQ = useQuery({
    queryKey: ["widget-config"],
    queryFn: () => v2Api.getWidgetConfig(),
  });

  const networkQ = useQuery({
    queryKey: ["network-info"],
    queryFn: () => v2Api.getNetworkInfo(),
    retry: false,
  });

  const settingsQ = useQuery({
    queryKey: ["my-settings", apiKeyInput],
    queryFn: () => v2Api.getMySettings(),
    enabled: Boolean(getSavedApiKey()),
    retry: false,
  });

  const [city, setCity] = useState("Глудіо");
  const [onlyCity, setOnlyCity] = useState(false);
  const [maxAgeHours, setMaxAgeHours] = useState(72);
  const [minProfit, setMinProfit] = useState(10000);

  useEffect(() => {
    const s = settingsQ.data?.settings;
    if (!s) return;
    setCity(s.market_city);
    setOnlyCity(s.market_only_city);
    setMaxAgeHours(s.market_max_age_hours);
    setMinProfit(s.min_signal_profit);
  }, [settingsQ.data]);

  const widgetMut = useMutation({
    mutationFn: (enabled: boolean) => v2Api.updateWidgetConfig({ tavern_widget_enabled: enabled }),
    onSuccess: (res) => {
      qc.setQueryData(["widget-config"], res);
      onToast(
        res.tavernWidgetEnabled
          ? "🍺 Віджет Таверни увімкнено — він з'явиться на відкритій вкладці lu4.org"
          : "🛑 Віджет Таверни вимкнено — на lu4.org нічого не працює",
      );
    },
    onError: (err: Error) => onToast(`❌ Не вдалося змінити статус віджета (${err.message})`),
  });

  const saveMut = useMutation({
    mutationFn: () =>
      v2Api.updateMySettings({
        market_city: city,
        market_only_city: onlyCity,
        market_max_age_hours: maxAgeHours,
        min_signal_profit: minProfit,
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["my-settings"] });
      onToast("✅ Персональні налаштування збережено!");
    },
    onError: (err: Error) => onToast(`❌ Помилка: ${err.message}`),
  });

  const keyMut = useMutation({
    mutationFn: (prefix: "lu4_hud" | "lu4_ext") =>
      v2Api.createApiKey({
        name: prefix === "lu4_hud" ? "Мій HUD" : "Мій Chrome-плагін",
        prefix,
        device_id: "web-panel",
        scopes: prefix === "lu4_hud" ? ["market:ingest", "settings:read"] : ["tavern:ingest"],
      }),
    onSuccess: (res) => {
      setNewKeySecret(res.apiKey);
      onToast("🔑 Новий API-ключ випущено (скопіюй зараз)");
    },
    onError: (err: Error) => onToast(`❌ ${err.message}`),
  });

  const widgetEnabled = Boolean(widgetQ.data?.tavernWidgetEnabled);

  const toggleModule = (key: keyof EnabledModulesState) => {
    const next = { ...enabledModules, [key]: !enabledModules[key] };
    onChangeModules(next);
    if (key === "tavern" && !next.tavern && widgetEnabled) {
      widgetMut.mutate(false);
    }
    onToast(next[key] ? "✅ Розділ додано в меню" : "ℹ️ Розділ сховано з меню");
  };

  return (
    <div className="space-y-4">
      <div className="rounded-2xl border p-4" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
        <div className="mb-2 flex items-center gap-2 text-sm font-extrabold">
          <SlidersHorizontal className="h-4 w-4" style={{ color: "var(--gold)" }} />
          Модулі сайту (що показувати у верхньому меню)
        </div>
        <p className="mb-3 text-xs" style={{ color: "var(--text-muted)" }}>
          За замовчуванням увімкнені <b>База</b>, <b>Таверна</b>, <b>Рейд-Боси</b>, <b>Ринок</b> та <b>Спойл / Карта мобів</b>. Додаткові розділи (Книги, Алхімія, Квести та Гайди) можна вмикати чи ховати будь-коли.
        </p>
        <div className="grid gap-2 md:grid-cols-2">
          {MODULE_OPTIONS.map((opt) => (
            <label
              key={opt.key}
              className="flex cursor-pointer items-start gap-2.5 rounded-xl border p-3 text-xs transition-colors hover:bg-white/[0.03]"
              style={{
                borderColor: enabledModules[opt.key] ? "var(--gold)" : "var(--border)",
                backgroundColor: "var(--bg-card)",
              }}
            >
              <input
                type="checkbox"
                checked={Boolean(enabledModules[opt.key])}
                onChange={() => toggleModule(opt.key)}
                className="mt-0.5"
              />
              <div>
                <div className="font-bold">{opt.label}</div>
                <div className="mt-0.5 text-[11px]" style={{ color: "var(--text-muted)" }}>
                  {opt.desc}
                </div>
              </div>
            </label>
          ))}
        </div>
      </div>

      <div className="rounded-2xl border p-4" style={{ backgroundColor: "var(--bg-panel)", borderColor: widgetEnabled ? "var(--green)" : "var(--border)" }}>
        <div className="mb-2 flex items-center gap-2 text-sm font-extrabold">
          <Puzzle className="h-4 w-4" style={{ color: widgetEnabled ? "var(--green)" : "var(--gold)" }} />
          Chrome-віджет Таверни на lu4.org
        </div>
        <label className="flex cursor-pointer items-start gap-3 text-xs">
          <input
            type="checkbox"
            checked={widgetEnabled}
            disabled={widgetMut.isPending}
            onChange={(e) => widgetMut.mutate(e.target.checked)}
            className="mt-0.5"
          />
          <div>
            <div className="font-bold">
              {widgetEnabled
                ? "🟢 Активно: віджет працює на відкритій сторінці Таверни (lu4.org)"
                : "⚪ Вимкнено: при старті на lu4.org нічого не відкривається"}
            </div>
            <p className="mt-1 text-[11px]" style={{ color: "var(--text-muted)" }}>
              Віджет увімкнено за замовчуванням, щоб розширення завжди було видно на сторінці Таверни (lu4.org). Якщо потрібно тимчасово сховати панелі та бейджі на сайті гри — просто зніміть цю галочку.
            </p>
          </div>
        </label>
      </div>

      <div className="rounded-2xl border p-4" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
        <div className="mb-2 flex items-center gap-2 text-sm font-extrabold">
          <Smartphone className="h-4 w-4" style={{ color: "var(--green)" }} />
          Доступ із телефону (Wi-Fi та онлайн)
        </div>
        {networkQ.data?.lanUrl ? (
          <div className="space-y-2 text-xs">
            <p style={{ color: "var(--text-muted)" }}>
              Відкрийте цю адресу в браузері телефону (телефон і ПК мають бути в одній домашній Wi-Fi мережі):
            </p>
            <div className="flex flex-wrap items-center gap-2">
              <code
                className="rounded-lg border px-3 py-1.5 text-xs font-bold select-all"
                style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--gold)", color: "var(--gold)" }}
              >
                {networkQ.data.lanUrl}
              </code>
              <button
                type="button"
                onClick={() => {
                  navigator.clipboard?.writeText(networkQ.data.lanUrl).catch(() => {});
                  onToast("📋 Адресу для телефону скопійовано!");
                }}
                className="inline-flex items-center gap-1 rounded-lg border px-3 py-1.5 font-bold"
                style={{ borderColor: "var(--border)", backgroundColor: "var(--bg-card)" }}
              >
                <Copy className="h-3.5 w-3.5" /> Копіювати
              </button>
            </div>
            <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
              Якщо Windows Firewall один раз попросить дозвіл для Python у приватній мережі — натисніть «Дозволити». Для доступу поза домом через 4G/LTE можна опублікувати готовий Docker-образ на безкоштовному Hugging Face Space.
            </p>
          </div>
        ) : (
          <p className="text-xs" style={{ color: "var(--text-muted)" }}>
            Перезапустіть START_LU4.bat, щоб сервер відкрив локальну Wi-Fi адресу для телефону.
          </p>
        )}
      </div>

      <div className="rounded-2xl border p-4" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
        <div className="mb-2 flex items-center gap-2 text-sm font-extrabold">
          <Globe className="h-4 w-4" style={{ color: "var(--blue)" }} />
          Онлайн-сервер API (для GitHub Pages і сопартійців)
        </div>
        <p className="mb-3 text-xs leading-relaxed" style={{ color: "var(--text-muted)" }}>
          GitHub Pages показує інтерфейс, а живі ціни, Таверна та статуси РБ приходять з вашого безкоштовного сервера (Render або Hugging Face Space). Вкажіть його адресу один раз і поділіться готовим посиланням із командою.
        </p>
        <div className="flex flex-wrap gap-2">
          <input
            type="url"
            value={apiBaseInput}
            onChange={(e) => setApiBaseInput(e.target.value)}
            placeholder="https://your-space.hf.space або https://your-app.onrender.com"
            className="flex-1 min-w-[240px] rounded-xl border px-3 py-2 text-xs outline-none"
            style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)" }}
          />
          <button
            type="button"
            onClick={() => {
              const saved = saveApiBaseUrl(apiBaseInput);
              setApiBaseInput(saved);
              qc.invalidateQueries();
              onToast(saved ? `🌐 Онлайн API підключено: ${saved}` : "ℹ️ Використовується поточний домен");
            }}
            className="rounded-xl border px-4 py-2 text-xs font-bold"
            style={{ backgroundColor: "var(--blue)", color: "#0b0e14", borderColor: "var(--blue)" }}
          >
            Зберегти API
          </button>
          {apiBaseInput.trim() && (
            <button
              type="button"
              onClick={() => {
                const base = saveApiBaseUrl(apiBaseInput);
                if (!base) {
                  onToast("⚠️ Некоректна адреса API (починайте з https://)");
                  return;
                }
                const shareUrl = `${window.location.origin}${window.location.pathname}?api=${encodeURIComponent(base)}`;
                navigator.clipboard?.writeText(shareUrl).catch(() => {});
                onToast("🔗 Посилання для сопартійців скопійовано!");
              }}
              className="inline-flex items-center gap-1 rounded-xl border px-3 py-2 text-xs font-bold"
              style={{ borderColor: "var(--border)", backgroundColor: "var(--bg-card)" }}
            >
              <Copy className="h-3.5 w-3.5" /> Посилання для команди
            </button>
          )}
        </div>
      </div>

      <div className="rounded-2xl border p-4" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
        <div className="mb-2 flex items-center gap-2 text-sm font-bold">
          <KeyRound className="h-4 w-4" style={{ color: "var(--gold)" }} /> Підключення персонального профілю (API-ключ)
        </div>
        <p className="mb-3 text-xs" style={{ color: "var(--text-muted)" }}>
          Вставте свій пристроєвий ключ (`lu4_ext_...` або `lu4_hud_...`), щоб відкрити персональні фільтри, керувати віджетом віддалено та випускати ключі.
        </p>
        <div className="flex flex-wrap gap-2">
          <input
            type="password"
            value={apiKeyInput}
            onChange={(e) => setApiKeyInput(e.target.value)}
            placeholder="lu4_ext_... / lu4_hud_..."
            className="flex-1 min-w-[240px] rounded-xl border px-3 py-2 text-xs outline-none"
            style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)" }}
          />
          <button
            type="button"
            onClick={() => {
              saveApiKey(apiKeyInput);
              qc.invalidateQueries({ queryKey: ["my-settings"] });
              onToast(apiKeyInput.trim() ? "🔐 Ключ підключено" : "🔓 Ключ очищено");
            }}
            className="rounded-xl border px-4 py-2 text-xs font-bold"
            style={{ backgroundColor: "var(--gold)", color: "#0b0e14", borderColor: "var(--gold)" }}
          >
            Застосувати ключ
          </button>
        </div>
      </div>

      {settingsQ.data?.settings && (
        <div className="rounded-2xl border p-4 space-y-3" style={{ backgroundColor: "var(--bg-panel)", borderColor: "var(--border)" }}>
          <h3 className="text-sm font-bold">Персональні фільтри ринку та сигналів</h3>
          <div className="grid gap-3 md:grid-cols-3 text-xs">
            <label className="space-y-1">
              <span style={{ color: "var(--text-muted)" }}>Місто сканування</span>
              <input
                type="text"
                value={city}
                onChange={(e) => setCity(e.target.value)}
                className="w-full rounded-lg border px-2.5 py-1.5"
                style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)" }}
              />
            </label>
            <label className="space-y-1">
              <span style={{ color: "var(--text-muted)" }}>Вік сигналів (макс. 72 год)</span>
              <input
                type="number"
                min={1}
                max={72}
                value={maxAgeHours}
                onChange={(e) => setMaxAgeHours(Math.min(72, Math.max(1, Number(e.target.value) || 72)))}
                className="w-full rounded-lg border px-2.5 py-1.5"
                style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)" }}
              />
            </label>
            <label className="space-y-1">
              <span style={{ color: "var(--text-muted)" }}>Мін. прибуток сигналу (адена)</span>
              <input
                type="number"
                min={0}
                value={minProfit}
                onChange={(e) => setMinProfit(Math.max(0, Number(e.target.value) || 0))}
                className="w-full rounded-lg border px-2.5 py-1.5"
                style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)" }}
              />
            </label>
          </div>
          <label className="inline-flex cursor-pointer items-center gap-2 text-xs">
            <input type="checkbox" checked={onlyCity} onChange={(e) => setOnlyCity(e.target.checked)} />
            <span>Показувати сигнали лише для мого міста</span>
          </label>
          <div className="flex flex-wrap items-center gap-2 pt-2">
            <button
              type="button"
              onClick={() => saveMut.mutate()}
              className="inline-flex items-center gap-1.5 rounded-xl px-4 py-2 text-xs font-bold"
              style={{ backgroundColor: "var(--green)", color: "#0b0e14" }}
            >
              <Save className="h-3.5 w-3.5" /> Зберегти налаштування
            </button>
            <button
              type="button"
              onClick={() => keyMut.mutate("lu4_hud")}
              className="rounded-xl border px-3 py-2 text-xs font-semibold"
              style={{ borderColor: "var(--border)" }}
            >
              + Ключ для HUD
            </button>
            <button
              type="button"
              onClick={() => keyMut.mutate("lu4_ext")}
              className="rounded-xl border px-3 py-2 text-xs font-semibold"
              style={{ borderColor: "var(--border)" }}
            >
              + Ключ для Таверни
            </button>
          </div>
          {newKeySecret && (
            <div className="rounded-lg border p-2.5 text-xs" style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--gold)" }}>
              Новий ключ (показується лише 1 раз): <b className="select-all">{newKeySecret}</b>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
