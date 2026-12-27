import { api } from "./client";

interface FilmEntry {
  topic: string;
  text: string;
  source: string;
  work?: { media_type: "movie" | "tv"; title: string; year?: number | null; tmdb_id?: number | null } | null;
  season?: number | null;
  episode?: number | null;
  position_ms?: number | null;
}
export interface FilmNote extends FilmEntry { id: string; kind: "pack" | "extract" | "clue" | "edited" }
export interface FilmPack { entries: FilmEntry[] }
export interface FilmLocal { model: string; available: string[] }
export interface FilmPage { items: FilmNote[]; total: number }

const root = "/api/v1/film";
const notePath = (id: string) => `${root}/notes/${encodeURIComponent(id)}`;

export const filmApi = {
  local: () => api.get<FilmLocal>(`${root}/local`),
  async saveLocal(model: string, available: string[]) {
    if (model && !available.includes(model)) throw new Error("请选择本机已安装且受支持的模型。");
    return api.put<FilmLocal>(`${root}/local`, { model });
  },
  notes: (q: string, offset: number) =>
    api.get<FilmPage>(`${root}/notes?${new URLSearchParams({ q, offset: String(offset) })}`),
  importPack: (pack: FilmPack) => api.post<{ added: number }>(`${root}/import`, pack),
  correct: (id: string, text: string) => api.patch<FilmNote>(notePath(id), { text: text.trim() }),
  remove: (id: string) => api.delete<{ deleted: true }>(notePath(id)),
};

// Check the film_types.py structure before sending any file content to the service.
function record(value: unknown, fields: string[]): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value) && Object.keys(value).every(key => fields.includes(key));
}

function plain(value: unknown, max: number): value is string {
  return typeof value === "string" && !!value.trim() && [...value.trim()].length <= max
    && !/[\x00-\x1f\x7f]|:\/\/|[A-Za-z]:[\\/]|data:image|image_base64/i.test(value);
}

function integer(value: unknown, min: number, max = Number.MAX_SAFE_INTEGER) {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= min && value <= max;
}

function validEntry(entry: unknown): entry is FilmEntry {
  if (!record(entry, ["topic", "text", "source", "work", "season", "episode", "position_ms"])
    || !plain(entry.topic, 64) || !plain(entry.text, 320) || !plain(entry.source, 96)) return false;
  const { work, season, episode, position_ms } = entry;
  if (work == null) return season == null && episode == null && position_ms == null;
  return record(work, ["media_type", "title", "year", "tmdb_id"]) && plain(work.title, 150) && work.title.trim() !== "当前影片"
    && (work.year != null || work.tmdb_id != null)
    && (work.year == null || integer(work.year, 1800, 9999)) && (work.tmdb_id == null || integer(work.tmdb_id, 1))
    && integer(position_ms, 0) && integer(season, 1, 100000) && integer(episode, 1, 100000)
    && (work.media_type === "tv" || (work.media_type === "movie" && season === 1 && episode === 1));
}

export async function readFilmPack(file: File): Promise<FilmPack> {
  if (!/\.json$/i.test(file.name) || file.size > 4 * 1024 * 1024) throw new Error("请选择不超过 4 MB 的 .json 资料包。");
  let pack: unknown;
  try {
    pack = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer()));
  } catch {
    throw new Error("无法读取资料包，请检查 UTF-8 编码和 JSON 格式。");
  }
  if (!record(pack, ["entries"]) || !Array.isArray(pack.entries) || !pack.entries.length || pack.entries.length > 300) {
    throw new Error("资料包须包含 entries 数组（1 至 300 条），不支持文档。");
  }
  const invalid = pack.entries.findIndex(entry => !validEntry(entry));
  if (invalid >= 0) throw new Error(`第 ${invalid + 1} 条格式不符，请对照示例检查单行文本、来源和作品进度。`);
  return { entries: pack.entries };
}
