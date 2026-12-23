import { FormEvent, useEffect, useMemo, useState } from "react";
import { ArrowRight, Bookmark, Clapperboard, Compass, Search, Star, X } from "lucide-react";
import { api, type MediaItem, type MediaRef } from "../api/client";
import { useAppStore } from "../stores/appStore";

type WatchStatus = "none" | "watchlist" | "watching" | "watched" | "dropped";
type RatingResult = Record<string, unknown>;
const statusLabels: Record<WatchStatus, string> = { none: "未标记", watchlist: "想看", watching: "在看", watched: "看过", dropped: "弃剧" };
const numeric = (value: unknown): string => typeof value === "number" && Number.isFinite(value) ? value.toFixed(1) : "—";

function MediaPoster({ item }: { item: MediaItem }) {
  return <div className="media-poster">{item.poster_url ? <img src={item.poster_url} alt={`${item.title} 海报`} loading="lazy" referrerPolicy="no-referrer" /> : <div className="poster-fallback"><Clapperboard size={25} /><span>{item.media_type === "tv" ? "SERIES" : "FILM"}</span></div>}<span className="poster-type">{item.media_type === "tv" ? "剧集" : "电影"}</span></div>;
}

export function CineHubPage() {
  const activePersonaId = useAppStore(state => state.activePersonaId); const personas = useAppStore(state => state.personas);
  const [query, setQuery] = useState(""); const [kind, setKind] = useState<"all" | "movie" | "tv">("all");
  const [results, setResults] = useState<MediaItem[]>([]); const [library, setLibrary] = useState<MediaItem[]>([]);
  const [recommendations, setRecommendations] = useState<MediaItem[]>([]); const [ratings, setRatings] = useState<RatingResult[]>([]);
  const [mood, setMood] = useState("想看一部节奏舒服、看完心里亮一点的片子"); const [limit, setLimit] = useState(3);
  const [selected, setSelected] = useState<MediaItem | null>(null); const [userScore, setUserScore] = useState(8); const [userNote, setUserNote] = useState("");
  const [comparison, setComparison] = useState<RatingResult | null>(null); const [busy, setBusy] = useState(false); const [error, setError] = useState<string | null>(null);
  const [section, setSection] = useState<"search" | "library">("search");
  const activePersona = useMemo(() => personas.find(persona => persona.id === activePersonaId), [personas, activePersonaId]);

  async function loadLibrary(): Promise<void> {
    try { setLibrary(await api.get<MediaItem[]>("/api/v1/cine/media?limit=100")); } catch (issue) { setError(issue instanceof Error ? issue.message : "片单暂不可用"); }
  }
  async function loadRatings(): Promise<void> {
    if (!activePersonaId) return; try { setRatings(await api.get<RatingResult[]>(`/api/v1/cine/ratings?persona_id=${encodeURIComponent(activePersonaId)}&limit=100`)); } catch { setRatings([]); }
  }
  useEffect(() => { void loadLibrary(); void loadRatings(); }, [activePersonaId]);

  async function search(event?: FormEvent): Promise<void> {
    event?.preventDefault(); if (!query.trim()) { setError("输入片名后再搜索。"); return; }
    setBusy(true); setError(null); setSection("search");
    try { const params = new URLSearchParams({ q: query.trim() }); if (kind !== "all") params.set("media_type", kind); setResults(await api.get<MediaItem[]>(`/api/v1/cine/search?${params.toString()}`)); }
    catch (issue) { setError(issue instanceof Error ? issue.message : "影视检索失败，请稍后重试。"); setResults([]); } finally { setBusy(false); }
  }

  async function recommend(event: FormEvent): Promise<void> {
    event.preventDefault(); if (!activePersonaId) { setError("请先在陪伴舞台创建或选择一位影伴。"); return; }
    setBusy(true); setError(null);
    try { setRecommendations(await api.post<MediaItem[]>("/api/v1/cine/recommend", { persona_id: activePersonaId, mood_prompt: mood.trim() || "今晚想看一部好片", limit: Math.min(5, Math.max(1, limit)) })); }
    catch (issue) { setError(issue instanceof Error ? issue.message : "推荐暂时没有回应，请调整心情再试。"); } finally { setBusy(false); }
  }

  async function updateStatus(item: MediaItem, watchStatus: WatchStatus): Promise<void> {
    setError(null);
    const body = { media_key: item.media_key, media_type: item.media_type, title: item.title, original_title: item.original_title ?? null, year: item.year ?? null, tmdb_id: item.tmdb_id ?? null, imdb_id: item.imdb_id ?? null, douban_id: item.douban_id ?? null, season: item.season ?? null, episode: item.episode ?? null, source_ref: item.source_ref ?? null, watch_status: watchStatus, external_ratings: item.external_ratings ?? null, poster_url: item.poster_url ?? null, genres: item.genres ?? null };
    try { await api.put<MediaItem>(`/api/v1/cine/media/${encodeURIComponent(item.media_key)}`, body); await loadLibrary(); setResults(current => current.map(result => result.media_key === item.media_key ? { ...result, watch_status: watchStatus } : result)); setRecommendations(current => current.map(result => result.media_key === item.media_key ? { ...result, watch_status: watchStatus } : result)); }
    catch (issue) { setError(issue instanceof Error ? issue.message : "片单状态没有保存。"); }
  }

  async function submitRating(event: FormEvent): Promise<void> {
    event.preventDefault(); if (!selected || !activePersonaId) { setError("先选择一部作品和一位影伴。"); return; }
    const mediaRef: MediaRef = { media_key: selected.media_key, media_type: selected.media_type, title: selected.title, original_title: selected.original_title, year: selected.year, tmdb_id: selected.tmdb_id, imdb_id: selected.imdb_id, douban_id: selected.douban_id, season: selected.season, episode: selected.episode, source_ref: selected.source_ref };
    setBusy(true); setError(null);
    try { const response = await api.post<RatingResult>("/api/v1/cine/ratings", { persona_id: activePersonaId, media_ref: mediaRef, user_score: userScore, user_note: userNote, season: selected.season ?? null, episode: selected.episode ?? null }); setComparison(response); await loadRatings(); }
    catch (issue) { setError(issue instanceof Error ? issue.message : "评分没有提交成功。"); } finally { setBusy(false); }
  }

  function renderMedia(item: MediaItem, key: string) {
    return <article className="media-item" key={`${key}-${item.media_key}`}><button className="media-select" onClick={() => { setSelected(item); setComparison(null); }} aria-label={`给《${item.title}》评分`}><MediaPoster item={item} /><span className="media-copy"><strong>{item.title}</strong><small>{item.year ?? "年份未知"} · {item.media_type === "tv" ? "剧集" : "电影"}</small><span className="media-description">{item.overview || (item.genres?.length ? item.genres.join(" · ") : "选择它，写下你们的共同观影状态。")}</span></span></button><div className="media-item-actions"><label className="status-select"><Bookmark size={14} /><select aria-label={`${item.title} 观看状态`} value={(item.watch_status ?? "none") as WatchStatus} onChange={event => void updateStatus(item, event.target.value as WatchStatus)}>{Object.entries(statusLabels).map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select></label><button className="text-button" onClick={() => { setSelected(item); setComparison(null); }}>评分 <ArrowRight size={13} /></button></div></article>;
  }

  return <div className="page-content cine-page">
    <header className="page-heading cine-heading"><div><h1>片单，留给下一次相逢</h1><p>搜一部片、标记看过，或者让影伴按今晚的心情挑一部。</p></div><div className="page-heading-mark"><Clapperboard size={21} /><span>共同片库</span></div></header>
    {error && <div className="notice notice-error" role="alert"><span>{error}</span><button onClick={() => setError(null)} aria-label="关闭提示"><X size={14} /></button></div>}
    <div className="cine-layout"><section className="cine-main">
      <section className="recommend-panel"><div className="recommend-copy"><span className="section-icon"><Compass size={19} /></span><div><h2>今晚的选片灵感</h2><p>{activePersona ? `让 ${activePersona.name} 顺着你的心情找。` : "先选择影伴，推荐会结合你们的共同记忆。"}</p></div></div><form className="recommend-form" onSubmit={event => void recommend(event)}><textarea value={mood} rows={2} onChange={event => setMood(event.target.value)} aria-label="描述今晚心情" placeholder="今晚想看什么样的故事？" /><div><label>推荐数量<select value={limit} onChange={event => setLimit(Number(event.target.value))}>{[1,2,3,4,5].map(value => <option key={value} value={value}>{value} 部</option>)}</select></label><button className="button button-primary" disabled={busy || !activePersonaId}><Compass size={15} />为我挑片</button></div></form>{recommendations.length > 0 && <div className="recommend-results"><div className="inline-heading"><h3>这一轮的影伴推荐</h3><span>{recommendations.length} 部</span></div><div className="media-list compact">{recommendations.map(item => renderMedia(item, "rec"))}</div></div>}</section>
      <section className="catalog-panel panel"><div className="catalog-heading"><div className="section-tabs"><button className={section === "search" ? "active" : ""} onClick={() => setSection("search")}>影视搜索</button><button className={section === "library" ? "active" : ""} onClick={() => { setSection("library"); void loadLibrary(); }}>我的片单 <span>{library.length}</span></button></div><span className="catalog-source">TMDB · 豆瓣聚合</span></div>
        {section === "search" && <form className="cine-search" onSubmit={event => void search(event)}><div className="search-input"><Search size={17} /><input value={query} onChange={event => setQuery(event.target.value)} placeholder="搜索电影、剧集或原名" aria-label="搜索影视" /><button className="button button-primary" disabled={busy}>{busy ? "查找中…" : "搜索"}</button></div><select value={kind} onChange={event => setKind(event.target.value as typeof kind)} aria-label="影视类型"><option value="all">全部类型</option><option value="movie">电影</option><option value="tv">剧集</option></select></form>}
        {section === "search" ? results.length > 0 ? <div className="media-list">{results.map(item => renderMedia(item, "search"))}</div> : <div className="empty-state inline-empty"><span className="empty-mark"><Search size={18} /></span><h3>{busy ? "正在找一部好故事" : "搜一部片，再把它留在片单里"}</h3><p>搜索结果会同时带回片名、年份和外部评分。</p></div> : library.length > 0 ? <div className="media-list">{library.map(item => renderMedia(item, "library"))}</div> : <div className="empty-state inline-empty"><span className="empty-mark"><Bookmark size={18} /></span><h3>片单还空着</h3><p>把想看、在看和看过的作品放进这里。</p><button className="text-button" onClick={() => setSection("search")}>去搜一部片 <ArrowRight size={13} /></button></div>}
      </section>
      <section className="rating-history panel"><div className="inline-heading"><div><h2>最近的评分</h2><p>你的感受会慢慢变成更贴近你的推荐。</p></div><span className="history-count">{ratings.length} 条</span></div>{ratings.slice(0,3).length ? ratings.slice(0,3).map((rating,index) => <div className="history-row" key={String(rating.id ?? index)}><Star size={15} /><strong>{String(rating.title ?? (rating.media_ref as MediaRef | undefined)?.title ?? "一部作品")}</strong><span>你打了 {numeric(rating.user_score)} 分</span></div>) : <p className="quiet-empty">还没有评分记录。点开一部作品，记下你的第一句感受。</p>}</section>
    </section>
    <aside className="rating-aside panel"><div className="aside-heading"><h2>{selected ? selected.title : "选一部作品"}</h2><p>{selected ? "你的分数先落下，影伴的意见随后抵达。" : "电影和剧集都可以打分，单集也能留下记录。"}</p></div>{selected ? <form className="rating-form" onSubmit={event => void submitRating(event)}><label>我的评分 <strong>{userScore.toFixed(1)} <small>/ 10</small></strong><input type="range" min="0" max="10" step="0.5" value={userScore} onChange={event => setUserScore(Number(event.target.value))} /></label><label>这次的短评<textarea rows={3} value={userNote} onChange={event => setUserNote(event.target.value)} placeholder="节奏、角色，或某个让你停下来的一幕…" /></label><button className="button button-primary" disabled={busy || !activePersonaId}><Star size={15} />保存评分</button></form> : <div className="rating-empty"><span className="rating-mark"><Star size={17} /></span><p>在片单中选择作品，和影伴比一比你们的观影感受。</p></div>}{comparison && <div className="score-comparison"><h3>三方评分</h3><div><span>你</span><strong>{numeric(comparison.user_score ?? comparison.score)}</strong></div><div><span>影伴</span><strong>{numeric(comparison.companion_score ?? comparison.companion_rating)}</strong></div>{Object.entries((comparison.external_ratings as Record<string, unknown> | undefined) ?? selected?.external_ratings ?? {}).map(([source,value]) => <div key={source}><span>{source}</span><strong>{numeric(typeof value === "object" && value ? (value as { score?: unknown }).score : value)}</strong></div>)}{typeof comparison.companion_review === "string" && <blockquote>{comparison.companion_review}</blockquote>}</div>}</aside>
    </div>
  </div>;
}
