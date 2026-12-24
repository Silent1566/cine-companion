import { describe, expect, it } from "vitest";
import type { SubtitleCue } from "../api/watchTypes";
import { detectSubtitleFormat, getActiveSubtitleText, getSpoilerSafeWindow, parseSubtitles } from "./subtitles";

describe("subtitle formats and timestamps", () => {
  it("parses SRT millisecond timestamps, multiline captions and sorts cues", () => {
    const text = ["2", "00:10:02,500 --> 00:10:04,000", "后来的一幕", "", "1", "00:09:59,050 --> 00:10:01,100", "第一行", "第二行"].join("\n");
    expect(parseSubtitles(text, "srt")).toEqual([
      { start_ms: 599050, end_ms: 601100, text: "第一行\n第二行" },
      { start_ms: 602500, end_ms: 604000, text: "后来的一幕" },
    ]);
  });

  it("strips ASS overrides while preserving text commas and normalizing escapes", () => {
    const text = ["[Script Info]", "Title: 测试", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text", "Dialogue: 0,0:10:00.25,0:10:02.00,Default,,0,0,0,,{\\an8}{\\i1}你好, 世界\\N第二行\\n小声一点{\\i0}"].join("\n");
    expect(parseSubtitles(text, "ass")).toEqual([{ start_ms: 600250, end_ms: 602000, text: "你好, 世界\n第二行 小声一点" }]);
  });

  it("honors an ASS Events Format with a nonstandard field order", () => {
    expect(parseSubtitles("[Events]\nFormat: Start, End, Text\nDialogue: 0:00:01.00,0:00:03.50,一句, 两句", "ass")).toEqual([{ start_ms: 1000, end_ms: 3500, text: "一句, 两句" }]);
  });

  it("parses VTT cue settings and short timestamps but excludes metadata blocks", () => {
    const text = ["﻿WEBVTT", "", "NOTE 不要显示", "这是一段注释", "", "STYLE", "::cue { color: white; }", "", "scene-1", "10:00.500 --> 10:01.750 align:start", "<v 小影><b>眼前的光</b></v>", "", "00:10:02.000 --> 00:10:04.000", "风吹过了"].join("\n");
    expect(parseSubtitles(text, "vtt")).toEqual([{ start_ms: 600500, end_ms: 601750, text: "眼前的光" }, { start_ms: 602000, end_ms: 604000, text: "风吹过了" }]);
  });

  it("detects filename extensions and content signatures without case sensitivity", () => {
    expect(detectSubtitleFormat("字幕.SSA", "")).toBe("ass");
    expect(detectSubtitleFormat("字幕.VTT", "")).toBe("vtt");
    expect(detectSubtitleFormat("字幕.txt", "WEBVTT\n")).toBe("vtt");
    expect(detectSubtitleFormat("", "[Events]\nDialogue: 0,0:00:00.00,0:00:01.00,字幕")).toBe("ass");
    expect(detectSubtitleFormat("字幕.SRT", "")).toBe("srt");
    expect(parseSubtitles("WEBVTT\n\n00:01.000 --> 00:02.000\n现在")).toEqual([{ start_ms: 1000, end_ms: 2000, text: "现在" }]);
  });

  it("skips malformed, negative, backwards and empty cues", () => {
    expect(parseSubtitles("1\n00:00:03,000 --> 00:00:01,000\n倒退\n\n2\n-00:00:01,000 --> 00:00:02,000\n负数\n\n3\n00:00:01,000 --> 00:00:02,000\n\n4\nnot a timestamp\n坏字幕", "srt")).toEqual([]);
  });
});

describe("strict subtitle synchronization and spoiler lock", () => {
  const cues: SubtitleCue[] = [
    { start_ms: 1000, end_ms: 2000, text: "先前" },
    { start_ms: 509000, end_ms: 509500, text: "窗口之外" },
    { start_ms: 590000, end_ms: 591000, text: "刚刚" },
    { start_ms: 599000, end_ms: 601000, text: "正在说的话" },
    { start_ms: 600000, end_ms: 602000, text: "当前重叠字幕" },
    { start_ms: 600000, end_ms: 602001, text: "持续太久的字幕" },
    { start_ms: 601000, end_ms: 601800, text: "尚未发生" },
    { start_ms: 602000, end_ms: 603000, text: "10:02 的秘密" },
    { start_ms: 603000, end_ms: 605000, text: "之后的结局" },
  ];

  it("displays only active cues with an inclusive start and exclusive end", () => {
    expect(getActiveSubtitleText(cues, 1000)).toBe("先前");
    expect(getActiveSubtitleText(cues, 2000)).toBe("");
    expect(getActiveSubtitleText(cues, 599500)).toBe("正在说的话");
    expect(getActiveSubtitleText(cues, 600000)).toBe("正在说的话\n当前重叠字幕\n持续太久的字幕");
  });

  it("at 10:00 strictly excludes all future starts including 10:02+ and overly long ends", () => {
    const safe = getSpoilerSafeWindow(cues, 600000);
    expect(safe.map(cue => cue.text)).toEqual(["刚刚", "正在说的话", "当前重叠字幕"]);
    expect(safe.every(cue => cue.start_ms <= 600000 && cue.end_ms <= 602000)).toBe(true);
    expect(safe.some(cue => cue.start_ms >= 602000)).toBe(false);
  });

  it("limits the recent window and handles zero cue budgets or invalid positions safely", () => {
    expect(getSpoilerSafeWindow(cues, 600000, 90000, 2).map(cue => cue.text)).toEqual(["正在说的话", "当前重叠字幕"]);
    expect(getSpoilerSafeWindow(cues, 600000, 90000, 0)).toEqual([]);
    expect(getSpoilerSafeWindow(cues, Number.NaN)).toEqual([]);
    expect(getActiveSubtitleText(cues, -1)).toBe("");
  });
});
