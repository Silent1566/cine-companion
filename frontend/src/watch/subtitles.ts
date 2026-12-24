import type { SubtitleCue } from "../api/watchTypes";

export type SubtitleFormat = "srt" | "ass" | "vtt";

export function detectSubtitleFormat(filename: string, content: string): SubtitleFormat {
  if (/\.(ass|ssa)$/i.test(filename)) return "ass";
  if (/\.vtt$/i.test(filename)) return "vtt";
  if (/\.srt$/i.test(filename)) return "srt";
  if (/^\uFEFF?\s*WEBVTT(?:\s|$)/i.test(content)) return "vtt";
  if (/^\s*\[Events\]|^\s*Dialogue:/im.test(content)) return "ass";
  return "srt";
}

function timestampMs(value: string): number | null {
  const match = value.trim().match(/^(?:(\d+):)?(\d{2}):(\d{2})[.,](\d{1,3})$/);
  if (!match || Number(match[2]) >= 60 || Number(match[3]) >= 60) return null;
  const ms = ((Number(match[1] ?? 0) * 60 + Number(match[2])) * 60 + Number(match[3])) * 1000 + Number(match[4].padEnd(3, "0"));
  return Number.isSafeInteger(ms) ? ms : null;
}

function captionText(text: string): string {
  const entities: Record<string, string> = { "&amp;": "&", "&lt;": "<", "&gt;": ">", "&nbsp;": " ", "&quot;": '"', "&#39;": "'" };
  return text.replace(/<[^>]*>/g, "").replace(/&(?:amp|lt|gt|nbsp|quot|#39);/g, entity => entities[entity]).trim();
}

function cue(start: string, end: string, text: string): SubtitleCue | null {
  const start_ms = timestampMs(start);
  const end_ms = timestampMs(end);
  const normalized = captionText(text);
  return start_ms !== null && end_ms !== null && end_ms >= start_ms && normalized ? { start_ms, end_ms, text: normalized } : null;
}

function parseTimestampBlocks(content: string): SubtitleCue[] {
  const result: SubtitleCue[] = [];
  for (const block of content.split(/\n\s*\n/)) {
    if (/^(?:WEBVTT|NOTE(?:\s|$)|STYLE(?:\s|$)|REGION(?:\s|$))/i.test(block.trimStart())) continue;
    const lines = block.split("\n");
    const timingIndex = lines.findIndex(line => /^\s*(?:\d+:)?\d{2}:\d{2}[.,]\d{1,3}\s*-->/.test(line));
    if (timingIndex < 0) continue;
    const timing = lines[timingIndex].match(/^\s*((?:\d+:)?\d{2}:\d{2}[.,]\d{1,3})\s*-->\s*((?:\d+:)?\d{2}:\d{2}[.,]\d{1,3})(?:\s|$)/);
    if (!timing) continue;
    const parsed = cue(timing[1], timing[2], lines.slice(timingIndex + 1).join("\n"));
    if (parsed) result.push(parsed);
  }
  return result;
}

function parseAss(content: string): SubtitleCue[] {
  let format = ["layer", "start", "end", "style", "name", "marginl", "marginr", "marginv", "effect", "text"];
  let inEvents = !/\[Events\]/i.test(content);
  const result: SubtitleCue[] = [];
  for (const line of content.split("\n")) {
    if (/^\s*\[.*\]\s*$/.test(line)) { inEvents = /^\s*\[Events\]\s*$/i.test(line); continue; }
    if (!inEvents) continue;
    const formatMatch = line.match(/^\s*Format:\s*(.*)$/i);
    if (formatMatch) { format = formatMatch[1].split(",").map(field => field.trim().toLowerCase()); continue; }
    const dialogue = line.match(/^\s*Dialogue:\s*(.*)$/i);
    if (!dialogue) continue;
    const textIndex = format.indexOf("text");
    const raw = dialogue[1].split(",");
    if (textIndex < 0 || raw.length < format.length) continue;
    const textEnd = raw.length - (format.length - textIndex - 1);
    const values = [...raw.slice(0, textIndex), raw.slice(textIndex, textEnd).join(","), ...raw.slice(textEnd)];
    const start = values[format.indexOf("start")];
    const end = values[format.indexOf("end")];
    if (!start || !end) continue;
    const text = values[textIndex].replace(/\{[^}]*\}/g, "").replace(/\\N/g, "\n").replace(/\\n/g, " ").replace(/\\h/g, " ");
    const parsed = cue(start, end, text);
    if (parsed) result.push(parsed);
  }
  return result;
}

/** Parse captions without reading ahead or mutating their millisecond timestamps. */
export function parseSubtitles(content: string, format?: SubtitleFormat): SubtitleCue[] {
  const normalized = content.replace(/^\uFEFF/, "").replace(/\r\n?/g, "\n");
  return ((format ?? detectSubtitleFormat("", normalized)) === "ass" ? parseAss(normalized) : parseTimestampBlocks(normalized))
    .sort((a, b) => a.start_ms - b.start_ms);
}

export function getActiveSubtitleText(cues: SubtitleCue[], positionMs: number): string {
  if (!Number.isFinite(positionMs) || positionMs < 0) return "";
  return cues.filter(item => item.start_ms <= positionMs && positionMs < item.end_ms)
    .sort((a, b) => a.start_ms - b.start_ms).map(item => item.text).join("\n");
}

/** Only history and captions already on screen are eligible; future starts NEVER pass. */
export function getSpoilerSafeWindow(cues: SubtitleCue[], positionMs: number, windowMs = 90_000, maxCues = 20): SubtitleCue[] {
  if (!Number.isFinite(positionMs) || positionMs < 0 || !Number.isFinite(windowMs) || windowMs < 0 || !Number.isFinite(maxCues) || maxCues < 1) return [];
  return cues.filter(item => item.start_ms <= positionMs && item.end_ms <= positionMs + 2000 && item.end_ms >= Math.max(0, positionMs - windowMs))
    .sort((a, b) => a.start_ms - b.start_ms).slice(-Math.floor(maxCues));
}

