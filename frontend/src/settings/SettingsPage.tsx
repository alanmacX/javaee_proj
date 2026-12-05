import { Check, ChevronDown, LoaderCircle } from "lucide-react";
import { useState, type ReactNode } from "react";
import { api, json, type ModelList, type Provider } from "../api";
import {
  AdvancedRuntimeSettings,
  type RuntimeDraft,
} from "./AdvancedRuntimeSettings";

export function SettingsPage({
  initialSection,
  onSectionChange,
  theme,
  onTheme,
  environment,
  onEnvironment,
  provider,
  onSaved,
  searchAction,
}: {
  initialSection: "appearance" | "model";
  onSectionChange: (section: "appearance" | "model") => void;
  theme: string;
  onTheme: (theme: string) => void;
  environment: string;
  onEnvironment: (environment: string) => void;
  provider: Provider | null;
  onSaved: (p: Provider) => void;
  searchAction: ReactNode;
}) {
  const section = initialSection;
  const [model, setModel] = useState(provider?.model || "deepseek-chat");
  const [url, setUrl] = useState(
    provider?.base_url || "https://api.deepseek.com",
  );
  const [key, setKey] = useState("");
  const [runtimeDraft, setRuntimeDraft] = useState<RuntimeDraft>({});
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [models, setModels] = useState<string[]>([]);
  const [loadingModels, setLoadingModels] = useState(false);
  const [modelError, setModelError] = useState("");
  const [modelPickerOpen, setModelPickerOpen] = useState(false);
  const modelQuery = model.trim().toLocaleLowerCase();
  const matchingModels = [...models].sort((left, right) => {
    const rank = (item: string) => {
      const value = item.toLocaleLowerCase();
      if (!modelQuery) return 1;
      if (value === modelQuery) return 0;
      if (value.startsWith(modelQuery)) return 1;
      if (value.includes(modelQuery)) return 2;
      return 3;
    };
    return rank(left) - rank(right);
  });
  async function fetchModels() {
    setLoadingModels(true);
    setModelError("");
    try {
      const result = await api<ModelList>(
        "/api/settings/models",
        json("POST", { base_url: url, api_key: key }),
      );
      setModels(result.models);
      if (result.models.length) {
        setModelPickerOpen(true);
      } else {
        setModelError("未返回可用模型");
      }
    } catch (e) {
      setModelError(e instanceof Error ? e.message : "获取失败");
    } finally {
      setLoadingModels(false);
    }
  }
  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (section !== "model") return;
    setSaving(true);
    setError("");
    try {
      onSaved(
        await api<Provider>(
          "/api/settings",
          json("PUT", { model, base_url: url, api_key: key, ...runtimeDraft }),
        ),
      );
      setRuntimeDraft({});
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }
  return (
    <form
      className="settings-page page-scroll"
      aria-label="设置"
      onSubmit={save}
    >
      <div className="page-heading">
        <h1>设置</h1>
        {searchAction}
      </div>
      <div className="settings-tabs" role="group" aria-label="设置分类">
        <button
          type="button"
          disabled={saving}
          aria-pressed={section === "appearance"}
          onClick={() => onSectionChange("appearance")}
        >
          外观
        </button>
        <button
          type="button"
          disabled={saving}
          aria-pressed={section === "model"}
          onClick={() => onSectionChange("model")}
        >
          模型
        </button>
      </div>
      {section === "appearance" ? (
        <>
          <div className="settings-fields">
            <div className="appearance-setting">
              <span>主题</span>
              <div
                className="appearance-segments"
                role="group"
                aria-label="主题"
              >
                {[
                  { value: "system", label: "跟随系统" },
                  { value: "light", label: "浅色" },
                  { value: "dark", label: "深色" },
                ].map((option) => (
                  <button
                    type="button"
                    key={option.value}
                    aria-pressed={theme === option.value}
                    onClick={() => onTheme(option.value)}
                  >
                    {option.label}
                  </button>
                ))}
              </div>
            </div>
            <div
              className="environment-picker"
              role="group"
              aria-labelledby="environment-label"
            >
              <span id="environment-label" className="environment-label">
                背景
              </span>
              <div className="environment-options">
                {[
                  {
                    id: "meeting",
                    name: "窗边会议室",
                    image: "/environments/office-lounge.jpg",
                  },
                  {
                    id: "corridor",
                    name: "玻璃办公区",
                    image: "/environments/office-loft.jpg",
                  },
                ].map((scene) => (
                  <button
                    type="button"
                    key={scene.id}
                    aria-pressed={environment === scene.id}
                    onClick={() => onEnvironment(scene.id)}
                  >
                    <img src={scene.image} alt="" />
                    <span>
                      {scene.name}
                      {environment === scene.id && (
                        <Check size="var(--icon-sm)" />
                      )}
                    </span>
                  </button>
                ))}
              </div>
            </div>
          </div>
        </>
      ) : (
        <>
          <div className="settings-fields">
            <label>
              接口地址
              <input
                required
                disabled={saving || loadingModels}
                type="url"
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                placeholder="https://api.deepseek.com"
              />
            </label>
            <label>
              API Key
              <input
                type="password"
                disabled={saving || loadingModels}
                autoComplete="off"
                value={key}
                onChange={(e) => setKey(e.target.value)}
                placeholder={
                  provider?.configured ? "已保存，留空不变" : "sk-..."
                }
              />
            </label>
            <label>
              模型
              <div className="model-picker">
                <div className="model-combobox">
                  <input
                    required
                    disabled={saving || loadingModels}
                    value={model}
                    aria-haspopup={models.length ? "listbox" : undefined}
                    aria-expanded={models.length ? modelPickerOpen : undefined}
                    onFocus={() => models.length && setModelPickerOpen(true)}
                    onBlur={() =>
                      window.setTimeout(() => setModelPickerOpen(false), 120)
                    }
                    onChange={(e) => {
                      setModel(e.target.value);
                    }}
                    placeholder="deepseek-chat"
                  />
                  {models.length > 0 && (
                    <button
                      type="button"
                      className="model-toggle"
                      aria-label="展开模型列表"
                      aria-expanded={modelPickerOpen}
                      disabled={saving || loadingModels}
                      onMouseDown={(event) => event.preventDefault()}
                      onClick={() => setModelPickerOpen((open) => !open)}
                    >
                      <ChevronDown size="var(--icon-sm)" />
                    </button>
                  )}
                  {modelPickerOpen && models.length > 0 && (
                    <div
                      className="model-suggestions"
                      role="listbox"
                      aria-label="可用模型"
                    >
                      {matchingModels.map((item) => (
                        <button
                          type="button"
                          key={item}
                          role="option"
                          aria-selected={
                            item.toLocaleLowerCase() === modelQuery
                          }
                          onMouseDown={(event) => event.preventDefault()}
                          onClick={() => {
                            setModel(item);
                            setModelPickerOpen(false);
                          }}
                        >
                          {item}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
                <button
                  type="button"
                  className="secondary model-fetch"
                  disabled={saving || loadingModels || !url.trim()}
                  onClick={fetchModels}
                >
                  {loadingModels && (
                    <LoaderCircle className="spin" size="var(--icon-sm)" />
                  )}
                  {loadingModels ? "获取中" : "获取列表"}
                </button>
              </div>
            </label>
            {modelError && (
              <p className="inline-error" role="alert">
                {modelError}
              </p>
            )}
            {provider && (
              <AdvancedRuntimeSettings
                provider={provider}
                draft={runtimeDraft}
                disabled={saving || loadingModels}
                onChange={(change) =>
                  setRuntimeDraft((draft) => ({ ...draft, ...change }))
                }
                onReset={() => setRuntimeDraft(provider.runtime_defaults)}
              />
            )}
            {error && (
              <p className="inline-error" role="alert">
                {error}
              </p>
            )}
          </div>
          <div className="dialog-actions">
            <button
              type="submit"
              className="primary"
              disabled={saving || loadingModels}
            >
              {saving && (
                <LoaderCircle size="var(--icon-md)" className="spin" />
              )}
              保存
            </button>
          </div>
        </>
      )}
    </form>
  );
}
