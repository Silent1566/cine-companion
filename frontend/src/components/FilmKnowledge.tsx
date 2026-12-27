import { useEffect, useId, useRef, useState } from "react";
import { BookOpen, RefreshCw } from "lucide-react";
import { filmApi, readFilmPack, type FilmLocal, type FilmNote, type FilmPack, type FilmPage } from "../api/film";
import "./FilmKnowledge.css";

const pageSize = 30;
const kinds = { pack: "导入资料", extract: "本地提炼", clue: "观影线索", edited: "已纠正" };
const example: FilmPack = { entries: [
  { topic: "长镜头", text: "一次持续拍摄形成的镜头。", source: "个人学习笔记" },
  {
    topic: "车站", text: "站台上的钟停在八点。", source: "个人观影笔记",
    work: { media_type: "tv", title: "示例剧集", year: 2024 }, season: 1, episode: 2, position_ms: 90000,
  },
] };

function message(issue: unknown) {
  return issue instanceof Error ? issue.message : "操作失败，请重试。";
}

export function FilmModelPicker({ local, busy, onAction }: {
  local?: FilmLocal; busy?: boolean; onAction: (model?: string) => void;
}) {
  const [draft, setDraft] = useState<string>();
  const { model, available } = local ?? { model: "", available: [] };
  const missing = model && !available.includes(model);
  const value = draft ?? (missing ? "" : model);
  return <>
    <div className="film-row">
      <label className="film-field">本地影视模型
        <select disabled={busy || !available.length} value={value} onChange={e => setDraft(e.target.value)}>
          <option value="">关闭（默认）</option>
          {available.map(tag => <option value={tag} key={tag}>{tag}</option>)}
        </select>
      </label>
      <button className="button button-secondary" type="button" disabled={busy}
        onClick={() => { setDraft(undefined); onAction(); }}><RefreshCw size={14} aria-hidden />刷新模型</button>
      <button className="button button-primary" type="button" disabled={busy || !local || value === model}
        onClick={() => onAction(value)}>保存模型</button>
    </div>
    {busy ? <p role="status">正在更新本地模型状态…</p> : local && <p role="status">
      当前：{model || "已关闭"}{missing && "（不可用，保存“关闭”可取消选择）"}。
      {!available.length && "本机 Ollama 离线或没有受支持的已安装模型，请检查后刷新。"}
    </p>}
  </>;
}

export function FilmKnowledge() {
  const [open, setOpen] = useState(false);
  const [local, setLocal] = useState<FilmLocal>();
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const request = useRef(0);
  const managerId = useId();

  async function update(model?: string) {
    const id = ++request.current;
    setBusy(true);
    setError("");
    try {
      const result = model === undefined ? await filmApi.local() : await filmApi.saveLocal(model, local?.available ?? []);
      if (id === request.current) setLocal(result);
    } catch (issue) {
      if (id !== request.current) return;
      setLocal(undefined);
      setError(message(issue));
    } finally {
      if (id === request.current) setBusy(false);
    }
  }

  useEffect(() => {
    void update();
    return () => { request.current++; };
  }, []);

  return <section className="local-ai-section film-knowledge" aria-label="影视资料库">
    <h3><BookOpen size={16} aria-hidden />影视资料库</h3>
    <p>开启后，空闲时仅用本机 Ollama 将已看内容提炼成剧情摘要，不替换主对话模型。关闭后仍可查阅和管理资料。</p>
    <FilmModelPicker key={local?.model} local={local} busy={busy} onAction={update} />
    {error && <p className="local-ai-error" role="alert">影视模型状态未确认，请刷新。{error}</p>}
    <div className="film-row">
      <button className="button button-secondary" type="button" aria-expanded={open} aria-controls={managerId}
        onClick={() => setOpen(!open)}>{open ? "收起资料" : "管理影视资料（可能含剧透）"}</button>
    </div>
    <div id={managerId} hidden={!open}>{open && <FilmNotes />}</div>
  </section>;
}

function position(ms: number) {
  const parts = [Math.floor(ms / 3600000), Math.floor(ms / 60000) % 60, Math.floor(ms / 1000) % 60];
  return parts.map(n => String(n).padStart(2, "0")).join(":") + "." + String(ms % 1000).padStart(3, "0");
}

export function FilmNoteInfo({ note }: { note: FilmNote }) {
  const { work, season, episode, position_ms } = note;
  return <>
    <strong>{note.topic}</strong>
    <p>{kinds[note.kind]} · 来源：{note.source}</p>
    <p>{work ? <>
      《{work.title}》{work.year && `（${work.year}）`}{work.tmdb_id && ` TMDB ${work.tmdb_id}`}
      {work.media_type === "tv" ? ` · 第 ${season} 季第 ${episode} 集` : " · 电影"}
      {position_ms != null && ` · 最早可知 ${position(position_ms)}`}
    </> : "通识 · 不涉及剧情"}</p>
  </>;
}

export async function confirmFilmDelete(id: string, confirm = (text: string) => window.confirm(text)) {
  if (!confirm("确认删除这条影视资料？删除后无法恢复。")) return;
  await filmApi.remove(id);
  return "已删除 1 条资料。";
}

function PackExample() {
  return <details>
    <summary>查看 JSON 格式与示例</summary>
    <p>每包 1 至 300 条。主题、正文、来源分别限 64、320、96 字，只用单行纯文本，不要填链接或路径。</p>
    <p>不填 work 只适用于不涉及剧情的通识，不可标进度。作品资料须填片名、年份 year 或 tmdb_id，并注明季、集及最早可知时点 position_ms（毫秒）。剧集用 tv，电影用 movie，电影的季、集都填 1。</p>
    <pre>{JSON.stringify(example, null, 2)}</pre>
  </details>;
}

function FilmNotes() {
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState({ q: "", offset: 0 });
  const [page, setPage] = useState<FilmPage>();
  const [loadError, setLoadError] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState<{ id?: string; detail: string }>();
  const [edit, setEdit] = useState<{ id: string; text: string }>();
  const [pack, setPack] = useState<FilmPack>();
  const fileInput = useRef<HTMLInputElement>(null);
  const { q, offset } = query;

  useEffect(() => {
    let cancelled = false;
    const { q, offset } = query;
    filmApi.notes(q, offset).then(result => {
      if (cancelled) return;
      if (offset && offset >= result.total) {
        // Correcting or deleting the last match may have removed the entire page.
        setQuery({ q, offset: Math.floor(Math.max(0, result.total - 1) / pageSize) * pageSize });
      } else setPage(result);
    }).catch(issue => { if (!cancelled) setLoadError(message(issue)); });
    return () => { cancelled = true; };
  }, [query]);

  function cancelEdit() {
    setEdit(undefined);
    setError(undefined);
  }

  function show(q: string, offset: number, result = "") {
    setSearch(q);
    setQuery({ q, offset });
    setPage(undefined);
    setLoadError("");
    cancelEdit();
    setNotice(result);
  }

  async function change(action: () => Promise<string | undefined>, id?: string) {
    setBusy(true);
    setNotice("");
    setError(undefined);
    try {
      const result = await action();
      if (result) show(q, offset, result);
    } catch (issue) {
      setError({ id, detail: message(issue) });
    } finally { setBusy(false); }
  }

  function selectFile(file?: File) {
    setPack(undefined);
    void change(async () => {
      if (file) {
        try { setPack(await readFilmPack(file)); }
        catch (issue) {
          if (fileInput.current) fileInput.current.value = "";
          throw issue;
        }
      }
      return undefined;
    });
  }

  function importPack(pack: FilmPack) {
    void change(async () => {
      const { added } = await filmApi.importPack(pack);
      if (fileInput.current) fileInput.current.value = "";
      setPack(undefined);
      return `共提交 ${pack.entries.length} 条，新增 ${added} 条。`;
    });
  }

  return <fieldset className="film-manager" aria-label="管理影视资料" disabled={busy}>
    <div className="film-row">
      <label className="film-field">UTF-8 JSON 资料包（最多 4 MB）
        <input type="file" accept=".json,application/json" ref={fileInput} disabled={!!edit}
          onChange={e => selectFile(e.target.files?.[0])} />
      </label>
      <button type="button" className="button button-secondary" disabled={!pack || !!edit}
        onClick={() => pack && importPack(pack)}>{pack ? `导入 ${pack.entries.length} 条` : "导入资料"}</button>
    </div>
    <p>只导入带来源的结构化要点，不接受文档、整段字幕或剧本。</p>
    {error && !error.id && <p role="alert" className="local-ai-error">{error.detail}</p>}
    <PackExample />
    <form className="film-row" onSubmit={e => { e.preventDefault(); show(search.trim(), 0); }}>
      <label className="film-field">搜索影视资料
        <input type="search" maxLength={120} value={search} disabled={!!edit} onChange={e => setSearch(e.target.value)} />
      </label>
      <button className="button button-secondary" type="submit" disabled={!!edit}>搜索</button>
      <button className="button button-secondary" type="button" disabled={!!edit} onClick={() => show("", 0)}>显示全部</button>
    </form>
    {busy ? <p role="status">正在处理…</p> : notice && <p role="status">{notice}</p>}
    {loadError ? <div className="film-row">
      <p role="alert" className="local-ai-error">{loadError}</p>
      <button type="button" className="button button-secondary" onClick={() => show(q, offset)}>重试</button>
    </div> : !page ? <p role="status">正在读取资料…</p> : !page.total ?
      <p role="status">{q ? "未找到匹配资料。" : "暂无资料，可先导入资料包。"}</p> : <>
      <div className="film-row">
        <p role="status">共 {page.total} 条 · 第 {offset / pageSize + 1} / {Math.ceil(page.total / pageSize)} 页</p>
        <button type="button" className="button button-secondary" disabled={!!edit || !offset}
          onClick={() => show(q, offset - pageSize)}>上一页</button>
        <button type="button" className="button button-secondary" disabled={!!edit || offset + pageSize >= page.total}
          onClick={() => show(q, offset + pageSize)}>下一页</button>
      </div>
      <ul aria-label="资料列表">
        {page.items.map(note => <li key={note.id}>
          <FilmNoteInfo note={note} />
          {edit?.id === note.id ? <>
            <label>纠正正文（单行，最多 320 字）
              <textarea rows={3} maxLength={320} autoFocus value={edit.text}
                onChange={e => setEdit({ id: note.id, text: e.target.value })}
                onKeyDown={e => { if (e.key === "Escape" && !e.nativeEvent.isComposing) cancelEdit(); }} />
            </label>
            <div className="film-row">
              <button className="button button-primary" type="button"
                disabled={!edit.text.trim() || /[\r\n]/.test(edit.text) || edit.text.trim() === note.text}
                onClick={() => void change(async () => {
                  await filmApi.correct(note.id, edit.text);
                  return "已纠正 1 条资料。";
                }, note.id)}>保存纠正</button>
              <button className="button button-secondary" type="button"
                onClick={cancelEdit}>取消</button>
            </div>
          </> : <>
            <div>{note.text}</div>
            <div className="film-row">
              <button className="button button-secondary" type="button" disabled={!!edit}
                aria-label={`纠正：${note.topic}`} onClick={() => setEdit({ id: note.id, text: note.text })}>纠正</button>
              <button className="button button-secondary film-delete" type="button" disabled={!!edit}
                aria-label={`删除：${note.topic}`} onClick={() => void change(() => confirmFilmDelete(note.id), note.id)}>删除</button>
            </div>
          </>}
          {error?.id === note.id && <p role="alert" className="local-ai-error">{error.detail}</p>}
        </li>)}
      </ul>
    </>}
  </fieldset>;
}
