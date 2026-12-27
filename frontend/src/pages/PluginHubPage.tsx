import React, { useEffect, useId, useState } from "react";
import { BadgeCheck, Check, ChevronDown, Download, FileArchive, FolderOpen, RefreshCw, Settings2, ShieldCheck, Trash2, TriangleAlert, X } from "lucide-react";
import { api, type InstalledPlugin, type PluginSettingField } from "../api/client";
import { applyReviewedPlugin, type PluginOffer } from "../api/plugins";
import "./PluginHubPage.css";

const contributionLabels: Record<string, string> = {
  tools: "工具", personas: "角色包", media_sources: "片源", voice_providers: "语音", watch_hooks: "陪看钩子",
};

export function formatContributionLabel(kind: string): string {
  return Object.hasOwn(contributionLabels, kind) ? contributionLabels[kind] : kind;
}

type Settings = Record<string, unknown>;

function settingValue(field: PluginSettingField, settings: Settings) {
  const saved = Object.hasOwn(settings, field.key) ? settings[field.key] : undefined;
  return saved ?? field.default ?? "";
}

export function buildSettingsPatch(schema: PluginSettingField[], draft: Settings, saved: Settings = {}): Settings {
  const patch: Settings = Object.create(null);
  for (const field of schema) {
    const { key, type } = field;
    if (!Object.hasOwn(draft, key)) continue;
    let value = draft[key];
    if (type === "number") {
      if (typeof value === "string" && value.trim()) value = Number(value);
      if (!Number.isFinite(value)) continue;
    } else if (type === "boolean") {
      if (typeof value !== "boolean") continue;
    } else if (typeof value !== "string" || (type === "secret" && !value.trim())) {
      continue;
    }
    if (value !== settingValue(field, saved)) patch[key] = value;
  }
  return patch;
}

type PluginList = Awaited<ReturnType<typeof api.listPlugins>>;
type PluginResult = InstalledPlugin | PluginList | Awaited<ReturnType<typeof api.uninstallPlugin>>;
interface Actions {
  busy: boolean;
  run: (action: () => Promise<PluginResult>, success: string, showInstalled?: boolean) => Promise<boolean>;
}

function PluginSettings({ plugin, busy, run }: Actions & { plugin: InstalledPlugin }) {
  const [draft, setDraft] = useState<Settings>({});
  const schema = plugin.manifest.settings_schema;
  const patch = buildSettingsPatch(schema, draft, plugin.settings);
  const changed = Object.keys(patch).length > 0;

  return (
    <details className="plugin-settings">
      <summary><Settings2 size={15} />插件设置<ChevronDown size={14} /></summary>
      <form onSubmit={async event => {
        event.preventDefault();
        if (!changed || busy) return;
        if (await run(() => api.updatePluginSettings(plugin.id, patch), `已保存「${plugin.name}」的设置`)) setDraft({});
      }}>
        {schema.map(field => {
          const { key, type, label, description } = field;
          const secret = type === "secret";
          const saved = settingValue(field, plugin.settings);
          const hasSecret = secret && Boolean(saved);
          const mask = typeof saved === "string" && /^\*{4}.{0,4}$/.test(saved) ? saved : "已设置";
          const value = Object.hasOwn(draft, key) ? draft[key] : secret ? "" : saved;
          const required = field.required && !hasSecret && type !== "boolean";
          const change = (next: string | boolean) => setDraft(previous => ({ ...previous, [key]: next }));
          return (
            <label key={key}>
              <span>
                {type === "boolean" && (
                  <input type="checkbox" checked={value === true} disabled={busy} onChange={e => change(e.target.checked)} />
                )}
                {label || key}{required && <small>（必填）</small>}
              </span>
              {type !== "boolean" && (
                <input type={secret ? "password" : type === "number" ? "number" : "text"}
                  required={required} disabled={busy} step={type === "number" ? "any" : undefined}
                  placeholder={hasSecret ? `${mask}（留空不修改）` : undefined}
                  autoComplete={secret ? "new-password" : undefined}
                  value={String(value)} onChange={e => change(e.target.value)} />
              )}
              {description && <small>{description}</small>}
            </label>
          );
        })}
        <button className="button button-primary" disabled={busy || !changed}>保存设置</button>
      </form>
    </details>
  );
}

const trustNotice = "Python 插件拥有影伴后端的权限，没有沙箱。请先审查代码和依赖。";

function confirmTrust(source: string) {
  return window.confirm(`${source}\n\n${trustNotice}\n已审查并信任这个版本，继续操作？`);
}

export function PluginCard({ plugin, busy, run }: Actions & { plugin: InstalledPlugin | PluginOffer }) {
  const [confirming, setConfirming] = useState(false);
  const installed = "manifest" in plugin;
  const info = installed ? plugin.manifest : plugin;
  const { name, version, id, enabled } = plugin;

  return (
    <article className="panel plugin-card">
      <header>
        <div>
          <h2>{name}</h2>
          <p className="plugin-byline">v{version} · {info.author || "匿名作者"}</p>
        </div>
        {installed ? (
          <button className="plugin-switch" role="switch" aria-checked={enabled} aria-label={`启用「${name}」`}
            title={enabled ? "停用插件" : "启用插件"} disabled={busy}
            onClick={() => run(() => enabled ? api.disablePlugin(id) : api.enablePlugin(id),
              `已${enabled ? "停用" : "启用"}「${name}」`)}>
            {enabled ? "已启用" : "已停用"}<span aria-hidden="true" />
          </button>
        ) : plugin.official ? (
          <span className="plugin-official"><BadgeCheck size={15} />官方</span>
        ) : <span className="plugin-community">社区</span>}
      </header>
      {info.description && <p className="plugin-description">{info.description}</p>}
      {info.contribution_kinds.length > 0 && (
        <div className="plugin-badges" aria-label="扩展能力">
          {info.contribution_kinds.map(kind => <span key={kind}>{formatContributionLabel(kind)}</span>)}
        </div>
      )}
      <div className="plugin-permissions">
        <ShieldCheck size={14} />权限
        {info.permissions.length ? info.permissions.map(permission => <code key={permission}>{permission}</code>) : "：未声明"}
      </div>
      {installed && plugin.load_error && (
        <p className="plugin-warning" role="alert"><TriangleAlert size={15} />加载失败：{plugin.load_error}</p>
      )}
      <footer>
        {installed ? (
          <>
            {plugin.manifest.settings_schema.length > 0 && <PluginSettings plugin={plugin} busy={busy} run={run} />}
            {confirming ? (
              <div className="plugin-confirm">
                <span>卸载「{name}」？</span>
                <button className="button button-secondary" disabled={busy} onClick={() => setConfirming(false)}>取消</button>
                <button className="button plugin-danger" disabled={busy}
                  onClick={() => run(() => api.uninstallPlugin(id), `已卸载「${name}」`)}>确认卸载</button>
              </div>
            ) : (
              <button className="button plugin-remove" disabled={busy} onClick={() => setConfirming(true)}>
                <Trash2 size={14} />卸载
              </button>
            )}
          </>
        ) : plugin.compatible === false ? (
          <span className="plugin-warning">{plugin.compatibility_error || "此插件版本不兼容"}</span>
        ) : plugin.installed && !plugin.update_available ? (
          <span className="plugin-installed"><Check size={16} />已安装</span>
        ) : !plugin.official ? (
          <button className="button button-primary" disabled={busy || !plugin.compatible || !plugin.digest}
            onClick={() => {
              const { digest, update_available } = plugin;
              if (!digest || !confirmTrust(`${name} v${version}\ncommunity-plugins/${id}\nSHA-256: ${digest}`)) return;
              void run(() => applyReviewedPlugin({ catalog_id: id, digest }, update_available ? id : undefined),
                `已${update_available ? "升级" : "安装"}「${name}」`, true);
            }}>
            {plugin.update_available ? "审查并升级" : "审查并安装"}
          </button>
        ) : (
          <button className="button button-primary" disabled={busy}
            onClick={() => run(() => api.installPlugin({ catalog_id: id, enable: true }), `已安装并启用「${name}」`)}>
            <Download size={15} />一键安装并启用
          </button>
        )}
      </footer>
    </article>
  );
}

const exampleManifest = {
  id: "weekend-list", name: "周末片单", version: "1.0.0", api_version: "1",
  description: "推荐周末电影", entrypoint: "plugin.py", permissions: [],
  contributes: { tools: [{ name: "recommend", description: "推荐一部电影", handler: "recommend" }] },
};

export function PluginImport({ busy, run }: Actions) {
  const [directory, setDirectory] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const validZip = file && /\.zip$/i.test(file.name);
  return (
    <div className="plugin-import">
      <p>{trustNotice}</p>
      <div className="plugin-grid">
        <form className="panel" onSubmit={e => {
          e.preventDefault();
          if (file && validZip && confirmTrust(file.name)) {
            void run(() => applyReviewedPlugin({ zip: file }), "已导入 ZIP 插件", true);
          }
        }}>
          <label>
            <span><FileArchive size={17} />ZIP 插件包</span>
            <input type="file" accept=".zip,application/zip" required disabled={busy}
              onChange={e => setFile(e.target.files?.[0] ?? null)} />
          </label>
          {file && !validZip && <p role="alert" className="plugin-warning">请选择 .zip 格式的压缩包。</p>}
          <button className="button button-primary" disabled={busy || !validZip}>上传并安装</button>
        </form>
        <form className="panel" onSubmit={e => {
          e.preventDefault();
          const local_dir = directory.trim();
          if (local_dir && confirmTrust(local_dir)) {
            void run(() => applyReviewedPlugin({ local_dir }), "已安装并启用本地插件", true);
          }
        }}>
          <label>
            <span><FolderOpen size={17} />本地目录</span>
            <input type="text" placeholder="填写包含 manifest.json 的目录路径" required value={directory}
              disabled={busy} onChange={e => setDirectory(e.target.value)} />
          </label>
          <button className="button button-primary" disabled={busy || !directory.trim()}>安装并启用</button>
        </form>
      </div>
      <section className="plugin-example">
        <h2>开发示例 · manifest.json</h2>
        <p>在同一目录的 <code>plugin.py</code> 中实现 <code>recommend(arguments, ctx)</code>，然后导入目录或打包为 ZIP。</p>
        <pre><code>{JSON.stringify(exampleManifest, null, 2)}</code></pre>
      </section>
    </div>
  );
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "插件服务请求失败，请重试。";
}

function PluginCatalog({ plugins, ...actions }: Actions & { plugins?: InstalledPlugin[] }) {
  const [catalog, setCatalog] = useState<PluginOffer[]>();
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let ignore = false;
    api.getPluginCatalog().then(
      data => { if (!ignore) setCatalog(data.catalog); },
      reason => { if (!ignore) setError(errorMessage(reason)); },
    );
    return () => { ignore = true; };
  }, [retry]);

  if (error) return (
    <div className="notice" role="alert">
      <span>{error}</span>
      <button onClick={() => { setError(""); setRetry(retry + 1); }}>重试</button>
    </div>
  );
  if (!catalog) return <p role="status">正在加载生态市场…</p>;
  if (!catalog.length) return <p className="page-empty">暂无可安装的插件。</p>;
  const installed = new Set(plugins?.map(plugin => plugin.id));
  return (
    <div className="plugin-grid">
      {catalog.map(item => (
        <PluginCard key={item.id} plugin={{ ...item, installed: item.installed || installed.has(item.id) }} {...actions} />
      ))}
    </div>
  );
}

const tabs = [
  { id: "installed", label: "已安装插件" },
  { id: "catalog", label: "生态市场" },
  { id: "install", label: "导入本地 / ZIP 插件" },
] as const;

export function PluginHubPage() {
  const prefix = useId();
  const [tab, setTab] = useState<typeof tabs[number]["id"]>("installed");
  const [inventory, setInventory] = useState<PluginList>();
  const [busy, setBusy] = useState(true);
  const [message, setMessage] = useState<{ text: string; error?: boolean }>();

  useEffect(() => {
    let ignore = false;
    api.listPlugins().then(
      data => { if (!ignore) setInventory(data); },
      error => { if (!ignore) setMessage({ error: true, text: errorMessage(error) }); },
    ).finally(() => { if (!ignore) setBusy(false); });
    return () => { ignore = true; };
  }, []);

  const run: Actions["run"] = async (action, success, showInstalled) => {
    if (busy) return false;
    setBusy(true);
    setMessage(undefined);
    try {
      const result = await action();
      if ("deleted" in result && !result.deleted) throw new Error("未能卸载插件，请刷新列表后重试。");
      if (showInstalled) setTab("installed");
      if ("load_error" in result && result.load_error) {
        setMessage({ error: true, text: `「${result.name}」加载失败：${result.load_error}` });
      } else {
        setMessage({ text: success });
      }
      // A failed refresh must not invite a second install or resubmit a saved secret.
      try {
        setInventory("plugins" in result ? result : await api.listPlugins());
      } catch (error) {
        setInventory(undefined);
        setTab("installed");
        setMessage({ error: true, text: `操作已完成，但无法刷新列表：${errorMessage(error)}` });
      }
      return true;
    } catch (error) {
      setMessage({ error: true, text: errorMessage(error) });
      return false;
    } finally {
      setBusy(false);
    }
  };

  function moveTab(event: React.KeyboardEvent<HTMLButtonElement>, index: number) {
    const next = { ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: tabs.length - 1 };
    if (!Object.hasOwn(next, event.key)) return;
    event.preventDefault();
    const target = tabs[(next[event.key as keyof typeof next] + tabs.length) % tabs.length];
    setTab(target.id);
    document.getElementById(`${prefix}-${target.id}`)?.focus();
  }

  return (
    <div className="page-content plugin-hub">
      <header className="page-heading">
        <div>
          <h1>插件生态</h1>
          <p>开发者指南：DSH 风格 manifest.json 规范见 <code>docs/plugins/plugin-sdk.md</code></p>
        </div>
        <button className="button button-secondary" disabled={busy} onClick={() => run(api.reloadPlugins, "插件已热重载")}>
          <RefreshCw size={15} />热重载插件
        </button>
      </header>
      <dl className="plugin-summary tabular" aria-label="插件运行概览">
        <div><dt>已安装插件</dt><dd>{inventory?.plugins.length ?? "—"}</dd></div>
        <div><dt>已启用工具</dt><dd>{inventory?.tool_count ?? "—"}</dd></div>
        <div><dt>陪看钩子</dt><dd>{inventory?.hook_count ?? "—"}</dd></div>
      </dl>
      <div className="plugin-tabs" role="tablist" aria-label="插件生态">
        {tabs.map(({ id, label }, index) => (
          <button key={id} id={`${prefix}-${id}`} role="tab" aria-selected={id === tab}
            aria-controls={`${prefix}-${id}-panel`} tabIndex={id === tab ? 0 : -1}
            onClick={() => setTab(id)} onKeyDown={event => moveTab(event, index)}>{label}</button>
        ))}
      </div>
      {busy && inventory && <p role="status" className="plugin-pending">正在更新插件…</p>}
      {message && (
        <div className={message.error ? "notice" : "notice notice-success"} role={message.error ? "alert" : "status"}>
          <span>{message.text}</span>
          <button aria-label="关闭提示" onClick={() => setMessage(undefined)}><X size={15} /></button>
        </div>
      )}
      <section id={`${prefix}-installed-panel`} role="tabpanel" aria-labelledby={`${prefix}-installed`}
        hidden={tab !== "installed"} aria-busy={busy}>
        {!inventory ? (
          busy ? <p role="status">正在读取插件…</p> : (
            <button className="button button-secondary" onClick={() => run(api.listPlugins, "插件列表已刷新")}>重新读取插件</button>
          )
        ) : inventory.plugins.length ? (
          <div className="plugin-grid">
            {inventory.plugins.map(plugin => <PluginCard key={plugin.id} plugin={plugin} busy={busy} run={run} />)}
          </div>
        ) : (
          <div className="page-empty">
            <h2>还没有安装插件</h2>
            <p>从生态市场挑选工具和角色包，或导入自己的插件。</p>
            <button className="button button-primary" onClick={() => setTab("catalog")}>浏览生态市场</button>
          </div>
        )}
      </section>
      <section id={`${prefix}-catalog-panel`} role="tabpanel" aria-labelledby={`${prefix}-catalog`} hidden={tab !== "catalog"}>
        {tab === "catalog" && <PluginCatalog plugins={inventory?.plugins} busy={busy} run={run} />}
      </section>
      <section id={`${prefix}-install-panel`} role="tabpanel" aria-labelledby={`${prefix}-install`} hidden={tab !== "install"}>
        {tab === "install" && <PluginImport busy={busy} run={run} />}
      </section>
    </div>
  );
}
