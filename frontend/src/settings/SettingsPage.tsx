import { Check, LoaderCircle } from "lucide-react";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { api, json, type ModelList, type Provider } from "../api";
import { GlassSelect } from "../GlassSelect";
import {
  AdvancedRuntimeSettings,
  type RuntimeDraft,
} from "./AdvancedRuntimeSettings";

function sameOrigin(left: string, right: string) {
  try {
    return new URL(left).origin === new URL(right).origin;
  } catch {
    return false;
  }
}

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
  const modelInputId = useId();
  const keyInput = useRef<HTMLInputElement>(null);
  const request = useRef<AbortController | null>(null);
  const canReuseKey = provider?.configured && sameOrigin(url, provider.base_url);

  useEffect(() => () => request.current?.abort(), []);
  useEffect(() => {
    if (section !== "appearance") return;
    if (loadingModels) {
      request.current?.abort();
      request.current = null;
      setLoadingModels(false);
    }
    setModelPickerOpen(false);
  }, [section, loadingModels]);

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
    if (request.current) return;
    const controller = new AbortController();
    request.current = controller;
    const { signal } = controller;
    setLoadingModels(true);
    setModelError("");
    try {
      const result = await api<ModelList>("/api/settings/models", {
        ...json("POST", {
          base_url: url,
          api_key: keyInput.current?.value ?? key,
        }),
        signal,
      });
      if (signal.aborted) return;
      setModels([...new Set(result.models)]);
      if (result.models.length) {
        setModelPickerOpen(true);
      } else {
        setModelError("未返回可用模型");
      }
    } catch (e) {
      if (!signal.aborted)
        setModelError(e instanceof Error ? e.message : "获取模型列表失败");
    } finally {
      if (!signal.aborted) {
        request.current = null;
        setLoadingModels(false);
      }
    }
  }
  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (section !== "model" || request.current) return;
    const controller = new AbortController();
    request.current = controller;
    const { signal } = controller;
    setSaving(true);
    setError("");
    try {
      const saved = await api<Provider>("/api/settings", {
        ...json("PUT", {
          model, base_url: url, api_key: keyInput.current?.value ?? key,
          verify_api_key: true, ...runtimeDraft,
        }),
        signal,
      });
      if (signal.aborted) return;
      onSaved(saved);
      setKey("");
      setRuntimeDraft({});
    } catch (e) {
      if (!signal.aborted)
        setError(e instanceof Error ? e.message : "保存模型设置失败");
    } finally {
      if (!signal.aborted) {
        request.current = null;
        setSaving(false);
      }
    }
  }

  async function saveAutoApprove(nextValue: boolean) {
    if (!provider || saving || loadingModels || request.current) return;
    if (provider.auto_approve === nextValue && runtimeDraft.auto_approve === undefined) return;
    const controller = new AbortController();
    request.current = controller;
    const { signal } = controller;
    setSaving(true);
    setError("");
    try {
      const saved = await api<Provider>("/api/settings", {
        ...json("PUT", {
          model: provider.model,
          base_url: provider.base_url,
          api_key: "",
          verify_api_key: false,
          auto_approve: nextValue,
        }),
        signal,
      });
      if (signal.aborted) return;
      onSaved(saved);
      setRuntimeDraft((draft) => {
        const next = { ...draft };
        delete next.auto_approve;
        return next;
      });
    } catch (e) {
      if (!signal.aborted)
        setError(e instanceof Error ? e.message : "保存操作确认设置失败");
    } finally {
      if (!signal.aborted) {
        request.current = null;
        setSaving(false);
      }
    }
  }

  function clearModelList() {
    setModels([]);
    setModelPickerOpen(false);
    setModelError("");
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
                        <Check className="icon-sm" />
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
                onChange={(e) => {
                  setUrl(e.target.value);
                  clearModelList();
                }}
                placeholder="https://api.deepseek.com"
              />
            </label>
            <label>
              API Key
              <input
                ref={keyInput}
                type="password"
                disabled={saving || loadingModels}
                autoComplete="off"
                value={key}
                onChange={(e) => {
                  setKey(e.target.value);
                  clearModelList();
                }}
                placeholder={
                  canReuseKey
                    ? "已保存，留空不变"
                    : provider?.configured
                      ? "请输入新服务商的 API Key"
                      : "sk-..."
                }
              />
              {provider?.configured && !canReuseKey && !key.trim() && (
                <small>留空保存后，使用此服务商的模型任务需要先补充 API Key。</small>
              )}
            </label>
            <div className="settings-model-field">
              <label htmlFor={modelInputId}>模型</label>
              <div className="model-picker">
                <div
                  className="model-combobox"
                  data-has-options={models.length > 0}
                >
                  <input
                    id={modelInputId}
                    required
                    disabled={saving || loadingModels}
                    value={model}
                    onChange={(e) => setModel(e.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === "ArrowDown" && models.length) {
                        event.preventDefault();
                        setModelPickerOpen(true);
                      }
                    }}
                    placeholder="deepseek-chat"
                  />
                  {models.length > 0 && (
                    <GlassSelect
                      label="选择模型"
                      iconOnly
                      disabled={saving || loadingModels}
                      value={model}
                      options={matchingModels.map((item) => ({
                        value: item,
                        label: item,
                      }))}
                      onChange={setModel}
                      openState={{
                        open: modelPickerOpen,
                        onChange: setModelPickerOpen,
                      }}
                    />
                  )}
                </div>
                <button
                  type="button"
                  className="secondary model-fetch"
                  disabled={saving || loadingModels || !url.trim()}
                  onClick={fetchModels}
                >
                  {loadingModels && (
                    <LoaderCircle className="spin icon-sm" />
                  )}
                  {loadingModels ? "获取中…" : "获取列表"}
                </button>
              </div>
            </div>
            {modelError && (
              <p className="inline-error" role="alert">
                {modelError}
              </p>
            )}
            {provider && (
              <div className="appearance-setting">
                <span>操作确认</span>
                <div
                  className="appearance-segments"
                  role="group"
                  aria-label="操作确认"
                >
                  {[
                    { value: false, label: "每次确认" },
                    { value: true, label: "自动批准" },
                  ].map((option) => (
                    <button
                      type="button"
                      key={String(option.value)}
                      disabled={saving || loadingModels}
                      aria-pressed={
                        (runtimeDraft.auto_approve ?? provider.auto_approve) ===
                        option.value
                      }
                      onClick={() => void saveAutoApprove(option.value)}
                    >
                      {option.label}
                    </button>
                  ))}
                </div>
              </div>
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
                <LoaderCircle className="spin icon-md" />
              )}
              {saving ? "保存中…" : "保存"}
            </button>
          </div>
        </>
      )}
    </form>
  );
}
