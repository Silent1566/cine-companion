import { FormEvent, useEffect, useMemo, useState } from "react";
import { BookOpen, Check, Clock3, Heart, Pencil, Plus, Search, Sparkles, Trash2, X } from "lucide-react";
import { api, type Diary, type Memory, type Persona } from "../api/client";
import { useAppStore } from "../stores/appStore";

interface Trait { id: string; category?: string; label: string; confidence?: number; evidence_count?: number }
interface Milestone { id: string; code?: string; title: string; description?: string; achieved_at?: string }
interface Bond { bond_stage?: string; total_watch_minutes?: number; completed_titles_count?: number; active_memory_count?: number; milestones?: Milestone[]; taste_traits?: Trait[] }
const stageLabels: Record<string, string> = { acquaintance: "初识同好", watch_buddy: "固定搭子", close_friend: "默契老友", soulmate_critic: "灵魂影伴" };
const kindLabels: Record<string, string> = { episodic: "共同片段", preference: "观影偏好", disliked: "不喜欢", fact: "关于你", inside_joke: "只有你们懂", prediction: "剧情猜测" };
const dateLabel = (value?: string | null): string => value ? new Date(value).toLocaleDateString("zh-CN", { year: "numeric", month: "short", day: "numeric" }) : "日期未记录";

export function MemoryWallPage() {
  const activePersonaId = useAppStore(state => state.activePersonaId); const personas = useAppStore(state => state.personas);
  const [bond, setBond] = useState<Bond | null>(null); const [memories, setMemories] = useState<Memory[]>([]); const [diaries, setDiaries] = useState<Diary[]>([]);
  const [search, setSearch] = useState(""); const [query, setQuery] = useState(""); const [error, setError] = useState<string | null>(null);
  const [editingMemory, setEditingMemory] = useState<Memory | null>(null); const [memoryForm, setMemoryForm] = useState({ kind: "episodic", summary: "", detail: "", importance: 3 });
  const [editingDiary, setEditingDiary] = useState<Diary | null>(null); const [diaryForm, setDiaryForm] = useState({ title: "", summary: "", watched_date: new Date().toISOString().slice(0, 10) });
  const [saving, setSaving] = useState(false); const activePersona = useMemo(() => personas.find(persona => persona.id === activePersonaId), [personas, activePersonaId]);

  async function load(): Promise<void> {
    if (!activePersonaId) { setBond(null); setMemories([]); setDiaries([]); return; }
    try {
      const [nextBond, nextMemories, nextDiaries] = await Promise.all([
        api.get<Bond>(`/api/v1/personas/${encodeURIComponent(activePersonaId)}/bond`),
        api.get<Memory[]>(`/api/v1/personas/${encodeURIComponent(activePersonaId)}/memories?limit=100`),
        api.get<Diary[]>(`/api/v1/personas/${encodeURIComponent(activePersonaId)}/diaries?limit=100`),
      ]); setBond(nextBond); setMemories(nextMemories); setDiaries(nextDiaries); setError(null);
    } catch (issue) { setError(issue instanceof Error ? issue.message : "共同记忆暂时无法载入"); }
  }
  useEffect(() => { void load(); }, [activePersonaId]);

  async function searchMemories(event: FormEvent): Promise<void> {
    event.preventDefault(); if (!activePersonaId) return; setQuery(search.trim());
    try { const params = new URLSearchParams({ limit: "100" }); if (search.trim()) params.set("query", search.trim()); setMemories(await api.get<Memory[]>(`/api/v1/personas/${encodeURIComponent(activePersonaId)}/memories?${params.toString()}`)); }
    catch (issue) { setError(issue instanceof Error ? issue.message : "记忆检索失败"); }
  }

  function openNewMemory(): void { setEditingMemory(null); setMemoryForm({ kind: "episodic", summary: "", detail: "", importance: 3 }); }
  function editMemory(memory: Memory): void { setEditingMemory(memory); setMemoryForm({ kind: memory.kind, summary: memory.summary, detail: memory.detail ?? "", importance: memory.importance ?? 3 }); }
  async function saveMemory(event: FormEvent): Promise<void> {
    event.preventDefault(); if (!activePersonaId || !memoryForm.summary.trim()) return; setSaving(true);
    try {
      const payload = { kind: memoryForm.kind, summary: memoryForm.summary.trim(), detail: memoryForm.detail.trim(), importance: memoryForm.importance };
      if (editingMemory) await api.patch<Memory>(`/api/v1/memories/${encodeURIComponent(editingMemory.id)}`, payload);
      else await api.post<Memory>(`/api/v1/personas/${encodeURIComponent(activePersonaId)}/memories`, payload);
      await load(); openNewMemory();
    } catch (issue) { setError(issue instanceof Error ? issue.message : "记忆没有保存成功"); } finally { setSaving(false); }
  }
  async function deleteMemory(memory: Memory): Promise<void> {
    try { await api.delete(`/api/v1/memories/${encodeURIComponent(memory.id)}`); setMemories(current => current.filter(item => item.id !== memory.id)); if (editingMemory?.id === memory.id) openNewMemory(); } catch (issue) { setError(issue instanceof Error ? issue.message : "记忆没有删除"); }
  }
  async function deleteTrait(trait: Trait): Promise<void> {
    try { await api.delete(`/api/v1/taste-traits/${encodeURIComponent(trait.id)}`); setBond(current => current ? { ...current, taste_traits: current.taste_traits?.filter(item => item.id !== trait.id) } : current); } catch (issue) { setError(issue instanceof Error ? issue.message : "品味标签没有删除"); }
  }
  function editDiary(diary: Diary): void { setEditingDiary(diary); setDiaryForm({ title: diary.title, summary: diary.summary ?? "", watched_date: diary.watched_date?.slice(0, 10) ?? new Date().toISOString().slice(0, 10) }); }
  function createDiary(): void { setEditingDiary(null); setDiaryForm({ title: "", summary: "", watched_date: new Date().toISOString().slice(0, 10) }); }
  async function saveDiary(event: FormEvent): Promise<void> {
    event.preventDefault(); if (!activePersonaId || !diaryForm.title.trim()) return; setSaving(true);
    try {
      const payload = { title: diaryForm.title.trim(), summary: diaryForm.summary.trim(), watched_date: diaryForm.watched_date };
      if (editingDiary) await api.patch<Diary>(`/api/v1/diaries/${encodeURIComponent(editingDiary.id)}`, payload);
      else await api.post<Diary>(`/api/v1/personas/${encodeURIComponent(activePersonaId)}/diaries`, payload);
      await load(); createDiary();
    } catch (issue) { setError(issue instanceof Error ? issue.message : "手账没有保存成功"); } finally { setSaving(false); }
  }
  async function deleteDiary(diary: Diary): Promise<void> {
    try { await api.delete(`/api/v1/diaries/${encodeURIComponent(diary.id)}`); setDiaries(current => current.filter(item => item.id !== diary.id)); if (editingDiary?.id === diary.id) createDiary(); } catch (issue) { setError(issue instanceof Error ? issue.message : "手账没有删除"); }
  }

  const milestones = bond?.milestones ?? []; const traits = bond?.taste_traits ?? [];
  return <div className="page-content memory-page">
    <header className="page-heading"><div><h1>一起看过的，都在这里</h1><p>{activePersona ? `和 ${activePersona.name} 的观影记忆，不只停在片尾。` : "记忆会和你选择的影伴一起生长。"}</p></div><div className="memory-heading-art"><Heart size={21} /><span>共同回忆墙</span></div></header>
    {error && <div className="notice notice-error" role="alert"><span>{error}</span><button onClick={() => setError(null)} aria-label="关闭提示"><X size={14} /></button></div>}
    {!activePersonaId ? <div className="empty-state page-empty"><span className="empty-mark"><Heart size={19} /></span><h2>先选一位影伴</h2><p>创建影伴或回到陪伴舞台选择角色，再查看共同记忆。</p></div> : <div className="memory-layout">
      <main className="memory-main">
        <section className="bond-card panel"><div className="bond-card-top"><div><h2>{stageLabels[bond?.bond_stage ?? "acquaintance"] ?? "初识同好"}</h2><p>关系会从真实的对话和共同观影里慢慢长出来。</p></div><span className="bond-stamp"><Heart size={20} />{bond?.active_memory_count ?? 0}<small>条共同记忆</small></span></div><div className="bond-stats"><div><strong>{bond?.total_watch_minutes ?? 0}<small> 分钟</small></strong><span>一起停留的时间</span></div><div><strong>{bond?.completed_titles_count ?? 0}</strong><span>看完的作品</span></div><div><strong>{milestones.length}</strong><span>共同里程碑</span></div></div></section>
        <section className="milestone-section"><div className="inline-heading"><div><h2>关系时间线</h2><p>每个小小的共同经历，都在变成新的默契。</p></div><span className="timeline-count">{milestones.length} 个瞬间</span></div>{milestones.length ? <div className="milestone-list">{milestones.map((milestone,index) => <article className="milestone" key={milestone.id ?? index}><span className="timeline-dot"><Sparkles size={13} /></span><div><h3>{milestone.title}</h3><p>{milestone.description}</p></div><time>{dateLabel(milestone.achieved_at)}</time></article>)}</div> : <div className="empty-state timeline-empty"><span className="empty-mark"><Sparkles size={18} /></span><h3>第一段共同记忆还在路上</h3><p>继续聊天、一起观影，里程碑会由真实的相处自然留下。</p></div>}</section>
        <section className="traits-section panel"><div className="inline-heading"><div><h2>影伴记住的观影口味</h2><p>如果哪条不对，可以随时移除。</p></div><span className="trait-total">{traits.length} 个线索</span></div>{traits.length ? <div className="trait-list">{traits.map(trait => <div className="trait-chip" key={trait.id}><span>{trait.label}</span><small>{trait.category ?? "观影偏好"}</small><button onClick={() => void deleteTrait(trait)} aria-label={`删除品味标签 ${trait.label}`}><X size={12} /></button></div>)}</div> : <p className="quiet-empty">还没有足够的线索。你的评分和聊天会帮助影伴找到喜欢与不喜欢的故事。</p>}</section>
        <section className="memories-section"><div className="inline-heading"><div><h2>记忆片段</h2><p>你可以修正、补充或删除任何一条。</p></div><button className="button button-secondary" onClick={openNewMemory}><Plus size={15} />补一段记忆</button></div><form className="memory-search" onSubmit={event => void searchMemories(event)}><Search size={16} /><input value={search} onChange={event => setSearch(event.target.value)} placeholder="搜索某个片段、偏好或关键词" aria-label="搜索共同记忆" /><button className="text-button">查找</button></form><div className="memory-editor panel"><div className="inline-heading"><h3>{editingMemory ? "修改这段记忆" : "添加一条记忆"}</h3>{editingMemory && <button className="text-button" type="button" onClick={openNewMemory}>取消编辑</button>}</div><form onSubmit={event => void saveMemory(event)}><div className="memory-form-row"><label>记忆类型<select value={memoryForm.kind} onChange={event => setMemoryForm({ ...memoryForm, kind: event.target.value })}>{Object.entries(kindLabels).map(([kind,label]) => <option value={kind} key={kind}>{label}</option>)}</select></label><label>重要程度 <strong>{memoryForm.importance} / 5</strong><input type="range" min="1" max="5" value={memoryForm.importance} onChange={event => setMemoryForm({ ...memoryForm, importance: Number(event.target.value) })} /></label></div><label>一句话摘要<input required value={memoryForm.summary} onChange={event => setMemoryForm({ ...memoryForm, summary: event.target.value })} placeholder="例如：你喜欢结尾留一点余味" /></label><label>补充细节<textarea rows={2} value={memoryForm.detail} onChange={event => setMemoryForm({ ...memoryForm, detail: event.target.value })} placeholder="这条记忆是怎么发生的？" /></label><button className="button button-primary" disabled={saving || !memoryForm.summary.trim()}><Check size={15} />{saving ? "保存中…" : editingMemory ? "更新记忆" : "保存记忆"}</button></form></div><div className="memory-list">{memories.length ? memories.map(memory => <article className="memory-entry" key={memory.id}><div className="memory-entry-copy"><span className="memory-kind">{kindLabels[memory.kind] ?? memory.kind}</span><h3>{memory.summary}</h3>{memory.detail && <p>{memory.detail}</p>}<small><Clock3 size={12} /> {dateLabel(memory.created_at)}</small></div><div className="entry-actions"><button className="icon-button" onClick={() => editMemory(memory)} aria-label="编辑记忆"><Pencil size={15} /></button><button className="icon-button danger" onClick={() => void deleteMemory(memory)} aria-label="删除记忆"><Trash2 size={15} /></button></div></article>) : <div className="empty-state inline-empty"><span className="empty-mark"><Clock3 size={18} /></span><h3>{query ? "没有找到匹配的记忆" : "记忆墙还很安静"}</h3><p>{query ? "试试更短的关键词。" : "第一次聊天或观影后，重要的瞬间会来到这里。"}</p></div>}</div></section>
      </main>
      <aside className="diary-panel panel"><div className="inline-heading"><div><h2>观影手账</h2></div><button className="icon-button" onClick={createDiary} aria-label="新建观影手账"><Plus size={17} /></button></div><p className="diary-intro">一起看完的故事，也值得慢慢写下来。</p><div className="diary-editor"><h3>{editingDiary ? "编辑手账" : "记下新的一页"}</h3><form onSubmit={event => void saveDiary(event)}><label>片名<input required value={diaryForm.title} onChange={event => setDiaryForm({ ...diaryForm, title: event.target.value })} placeholder="作品名称" /></label><label>日期<input type="date" value={diaryForm.watched_date} onChange={event => setDiaryForm({ ...diaryForm, watched_date: event.target.value })} /></label><label>共同感受<textarea rows={3} value={diaryForm.summary} onChange={event => setDiaryForm({ ...diaryForm, summary: event.target.value })} placeholder="这一集 / 这部片留下了什么？" /></label><button className="button button-secondary full" disabled={saving || !diaryForm.title.trim()}><BookOpen size={15} />{editingDiary ? "更新手账" : "保存手账"}</button>{editingDiary && <button className="text-button cancel-edit" type="button" onClick={createDiary}>取消编辑</button>}</form></div><div className="diary-list">{diaries.length ? diaries.map(diary => <article className="diary-entry" key={diary.id}><div className="diary-date">{dateLabel(diary.watched_date)}</div><h3>{diary.title || diary.media_ref?.title || "没有标题的手账"}</h3>{diary.episode_label && <span className="episode-label">{diary.episode_label}</span>}{diary.summary && <p>{diary.summary}</p>}{typeof diary.companion_review === "string" && <blockquote>{diary.companion_review}</blockquote>}<div className="diary-ratings">{diary.user_rating != null && <span>你 {diary.user_rating.toFixed(1)}</span>}{diary.companion_rating != null && <span>影伴 {diary.companion_rating.toFixed(1)}</span>}</div><div className="entry-actions"><button className="icon-button" onClick={() => editDiary(diary)} aria-label="编辑手账"><Pencil size={14} /></button><button className="icon-button danger" onClick={() => void deleteDiary(diary)} aria-label="删除手账"><Trash2 size={14} /></button></div></article>) : <div className="empty-state diary-empty"><BookOpen size={21} /><h3>还没有观影手账</h3><p>在这里留下一段对故事的回想。</p></div>}</div></aside>
    </div>}</div>;
}
