import { useEffect, useState } from "react";
import { Clapperboard, Film, Heart, MessageCircle, Puzzle, Settings2, Sparkles } from "lucide-react";
import { useAppStore, type PageId } from "./stores/appStore";
import { CompanionStagePage } from "./pages/CompanionStagePage";
import { WatchRoomPage } from "./pages/WatchRoomPage";
import { CineHubPage } from "./pages/CineHubPage";
import { MemoryWallPage } from "./pages/MemoryWallPage";
import { PluginHubPage } from "./pages/PluginHubPage";
import { SettingsPage } from "./pages/SettingsPage";

const navigation: Array<{ id: PageId; label: string; detail: string; icon: typeof Sparkles }> = [
  { id: "companion", label: "陪伴舞台", detail: "对话与形象", icon: MessageCircle },
  { id: "watch", label: "陪看影院", detail: "防剧透与多角色共看", icon: Film },
  { id: "cine", label: "影视片单", detail: "搜索与推荐", icon: Clapperboard },
  { id: "memories", label: "共同回忆", detail: "记忆与手账", icon: Heart },
  { id: "plugins", label: "插件生态", detail: "市场、角色与扩展", icon: Puzzle },
  { id: "settings", label: "配置中心", detail: "模型、服务与形象", icon: Settings2 },
];
const titles: Record<PageId, string> = { companion: "陪伴舞台", watch: "陪看影院", cine: "影视片单", memories: "共同回忆", plugins: "插件生态", settings: "配置中心" };

export function App() {
  const page = useAppStore(state => state.page); const setPage = useAppStore(state => state.setPage);
  const connected = useAppStore(state => state.connected); const authenticated = useAppStore(state => state.authenticated);
  const baseUrl = useAppStore(state => state.baseUrl); const activePersona = useAppStore(state => state.personas.find(persona => persona.id === state.activePersonaId));
  const [watchMounted, setWatchMounted] = useState(false);
  useEffect(() => { if (page === "watch") setWatchMounted(true); }, [page]);
  const serviceLabel = connected ? "影伴会话在线" : authenticated ? (baseUrl ? "影伴服务已连接" : "同源服务已连接") : "等待影伴服务";
  const badgeLabel = baseUrl ? "自定义影伴服务" : "同源影伴服务";
  return <div className="app-shell">
    <aside className="app-sidebar"><div className="brand-lockup"><span className="brand-mark"><Clapperboard size={19} strokeWidth={1.8} /></span><div><strong>影伴</strong><small>CINE COMPANION</small></div></div><div className="sidebar-rule" /><div className="nav-caption">你的影厅</div><nav aria-label="主导航">{navigation.map(item => { const Icon = item.icon; return <button className={page === item.id ? "nav-link active" : "nav-link"} key={item.id} onClick={() => setPage(item.id)} aria-current={page === item.id ? "page" : undefined}><span className="nav-icon"><Icon size={18} strokeWidth={1.8} /></span><span className="nav-copy"><strong>{item.label}</strong><small>{item.detail}</small></span>{page === item.id && <span className="nav-indicator" />}</button>; })}</nav><div className="sidebar-spacer" /><div className="sidebar-persona"><span className="persona-light" /><div><small>正在陪伴</small><strong>{activePersona?.name ?? "还没有选择影伴"}</strong></div></div><div className="sidebar-footer"><span className={connected || authenticated ? "service-dot ready" : "service-dot"} />{serviceLabel}</div></aside>
    <main className="app-main"><header className="app-topbar"><div className="mobile-brand"><span className="brand-mark"><Clapperboard size={16} /></span><strong>影伴</strong></div><div className="breadcrumb"><span>影伴空间</span><span className="breadcrumb-divider">/</span><strong>{titles[page]}</strong></div><div className="topbar-right"><span className="local-badge"><i />{badgeLabel}</span><span className="topbar-separator" /><span className="topbar-user"><Sparkles size={15} />{activePersona?.name ?? "影伴"}</span></div></header><div className="page-viewport">{page === "companion" && <CompanionStagePage />}{watchMounted && <div style={{ display: page === "watch" ? "contents" : "none" }} aria-hidden={page !== "watch"}><WatchRoomPage /></div>}{page === "cine" && <CineHubPage />}{page === "memories" && <MemoryWallPage />}{page === "plugins" && <PluginHubPage />}{page === "settings" && <SettingsPage />}</div></main>
  </div>;
}
