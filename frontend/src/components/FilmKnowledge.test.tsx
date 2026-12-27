import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "../api/client";
import { filmApi, readFilmPack, type FilmNote } from "../api/film";
import { FilmModelPicker, FilmNoteInfo, confirmFilmDelete } from "./FilmKnowledge";
import { LocalAiPanel } from "./LocalAiPanel";

afterEach(() => { vi.restoreAllMocks(); });

describe("film knowledge settings", () => {
  it("appends an independent picker and keeps the spoiler-bearing manager unmounted", () => {
    const html = renderToStaticMarkup(<LocalAiPanel />);
    expect(html).toContain("影视资料库");
    expect(html.indexOf("影视资料库")).toBeGreaterThan(html.indexOf("下载诊断报告"));
    expect(html).toContain("不替换主对话模型");
    expect(html).toContain("空闲");
    expect(html).toContain("保存模型");
    expect(html).toContain('aria-expanded="false"');
    expect(html).toContain("剧透");
    expect(html).not.toContain('type="search"');
    expect(html).not.toContain('type="file"');
    expect(renderToStaticMarkup(<LocalAiPanel serviceConnected={false} />)).not.toContain("保存模型");
  });

  it("does not offer a missing saved tag, but allows switching it off", () => {
    const html = renderToStaticMarkup(<FilmModelPicker local={{ model: "missing", available: [] }} onAction={vi.fn()} />);
    expect(html).toContain("离线");
    expect(html).toContain("missing");
    expect(html).not.toContain('value="missing"');
    expect(html).toContain('value=""');
    expect(html).toMatch(/<button(?![^>]*disabled)[^>]*>保存模型/);
  });

  it("only saves verified tags or off, and never activates the chat model", async () => {
    const local = { model: "", available: ["installed:1"] };
    const get = vi.spyOn(api, "get").mockResolvedValue(local);
    const put = vi.spyOn(api, "put").mockResolvedValue(local);
    const data = await filmApi.local();
    const html = renderToStaticMarkup(<FilmModelPicker local={data} onAction={vi.fn()} />);
    expect(html).toContain('value="installed:1"');
    expect(html).toMatch(/<option value="" selected="">关闭/);
    expect(get).toHaveBeenCalledWith("/api/v1/film/local");
    expect(put).not.toHaveBeenCalled();
    await expect(filmApi.saveLocal("unlisted", data.available)).rejects.toThrow("本机");
    await filmApi.saveLocal("installed:1", data.available);
    await filmApi.saveLocal("", []);
    expect(put.mock.calls).toEqual([
      ["/api/v1/film/local", { model: "installed:1" }], ["/api/v1/film/local", { model: "" }],
    ]);
  });
});

const general = { topic: "样例", text: "通识要点", source: "示例笔记" };
const work = { media_type: "tv", title: "示例作品", tmdb_id: 123 } as const;
const scoped = { ...general, work, season: 2, episode: 3, position_ms: 62005 };
const note: FilmNote = { ...scoped, id: "A/B", kind: "extract" };
const json = (value: unknown) => new File([JSON.stringify(value)], "sample.json");

describe("structured film import", () => {
  it("checks UTF-8 locally, then sends entries as JSON only on import", async () => {
    const post = vi.spyOn(api, "post").mockResolvedValue({ added: 1 });
    const pack = { entries: [general, scoped, { ...scoped, work: { ...work, tmdb_id: null, year: 2020 } }] };
    const parsed = await readFilmPack(new File(["\uFEFF", JSON.stringify(pack)], "notes.JSON"));
    expect(post).not.toHaveBeenCalled();
    await expect(filmApi.importPack(parsed)).resolves.toEqual({ added: 1 });
    expect(post.mock.calls).toEqual([["/api/v1/film/import", pack]]);
  });

  it("rejects documents, malformed bytes, and malformed JSON without echoing their contents", async () => {
    await expect(readFilmPack(new File([""], "doc.txt"))).rejects.toThrow(".json");
    await expect(readFilmPack(new File([new Uint8Array([255])], "bad.json"))).rejects.toThrow("UTF-8");
    await expect(readFilmPack(new File(["not-JSON"], "bad.json"))).rejects.not.toThrow("not-JSON");
    await expect(readFilmPack(json({ entries: [] }))).rejects.toThrow("300");
    await expect(readFilmPack(json({ entries: Array(301).fill(general) }))).rejects.toThrow("300");
  });

  it("requires provenance and complete, unambiguous plot scope instead of importing unstructured data", async () => {
    for (const bad of [
      { ...general, source: " " }, { ...general, text: "a\nb" }, { ...general, document: "extra" },
      { ...general, episode: 1 }, { ...scoped, work: { ...work, tmdb_id: null } },
      { ...scoped, position_ms: null }, { ...scoped, work: { ...work, media_type: "movie" } },
    ]) await expect(readFilmPack(json({ entries: [general, bad] }))).rejects.toThrow("第 2 条");
  });
});

describe("film note management", () => {
  it("shows provenance, kind and earliest progress with milliseconds and zero", () => {
    const html = renderToStaticMarkup(<FilmNoteInfo note={note} />);
    for (const label of ["示例笔记", "本地提炼", "示例作品", "TMDB 123", "第 2 季第 3 集", "00:01:02.005"]) {
      expect(html).toContain(label);
    }
    expect(renderToStaticMarkup(<FilmNoteInfo note={{ ...note, position_ms: 0 }} />)).toContain("00:00:00");
    expect(renderToStaticMarkup(<FilmNoteInfo note={{ ...general, kind: "pack", id: "1" }} />)).toContain("通识");
  });

  it("encodes search terms, page offsets, IDs and sends only the corrected text", async () => {
    const get = vi.spyOn(api, "get").mockResolvedValue({ items: [note], total: 31 });
    const patch = vi.spyOn(api, "patch").mockResolvedValue({ ...note, kind: "edited" });
    const remove = vi.spyOn(api, "delete").mockResolvedValue({ deleted: true });
    expect((await filmApi.notes("x&y", 30)).total).toBe(31);
    expect(get).toHaveBeenCalledWith("/api/v1/film/notes?q=x%26y&offset=30");
    await filmApi.correct(note.id, "  修订  ");
    expect(patch.mock.calls).toEqual([["/api/v1/film/notes/A%2FB", { text: "修订" }]]);
    const confirm = vi.fn().mockReturnValueOnce(false).mockReturnValueOnce(true);
    await confirmFilmDelete(note.id, confirm);
    expect(remove).not.toHaveBeenCalled();
    await confirmFilmDelete(note.id, confirm);
    expect(remove.mock.calls).toEqual([["/api/v1/film/notes/A%2FB"]]);
  });

  it("propagates the client error detail without misreporting success", async () => {
    vi.spyOn(api, "patch").mockRejectedValue(new ApiError("条目已不存在", 404));
    await expect(filmApi.correct(note.id, "修订")).rejects.toThrow("条目已不存在");
  });
});
