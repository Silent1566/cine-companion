export type WatchClientType = "web_local" | "web_capture" | "webhtv_pc" | "webhtv_android";
export type WatchStatus = "active" | "paused" | "completed" | "abandoned";
export type ProactiveMode = "quiet" | "balanced" | "chatty";
export type ChatTurnStage = "thinking" | "tooling" | "streaming";

export interface ChatStatusEvent {
  turn_id: string;
  persona_id?: string;
  persona_name?: string;
  stage: ChatTurnStage;
  message?: string;
}

export interface SubtitleCue {
  start_ms: number;
  end_ms: number;
  text: string;
}

export interface WatchParticipant {
  persona_id: string;
  name: string;
  avatar_asset_id: string;
  tagline?: string;
  watch_chattiness?: ProactiveMode;
  role_order: number;
}

export interface WatchMediaRef {
  media_key: string;
  media_type: "movie" | "tv";
  title: string;
  original_title?: string | null;
  year?: number | null;
  tmdb_id?: number | null;
  imdb_id?: string | null;
  douban_id?: string | null;
  season?: number | null;
  episode?: number | null;
}

export interface WatchSession {
  id: string;
  persona_id: string;
  client_type: WatchClientType;
  media_ref: WatchMediaRef;
  status: WatchStatus;
  max_position_ms: number;
  duration_watched_ms: number;
  proactive_mode: ProactiveMode;
  subtitle_count?: number;
  participants: WatchParticipant[];
  started_at: string;
  ended_at?: string | null;
}

export interface WatchSessionCreatePayload {
  persona_id: string;
  persona_ids?: string[];
  client_type: WatchClientType;
  media_ref: WatchMediaRef;
  proactive_mode?: ProactiveMode;
  subtitles_text?: string;
  subtitles_format?: "srt" | "ass" | "vtt";
}

export interface WatchSessionEndPayload {
  status?: "completed" | "abandoned";
  user_rating?: number | null;
  notes?: string;
  duration_watched_ms?: number;
}

export interface WatchDiaryResult {
  id: string;
  persona_id: string;
  watch_session_id?: string | null;
  title: string;
  episode_label?: string | null;
  watched_date: string;
  summary: string;
  highlights: string[];
  user_rating?: number | null;
  companion_rating?: number | null;
  companion_review?: string | null;
}

export interface WatchSessionEndResponse {
  session: WatchSession;
  diaries: WatchDiaryResult[];
  bond_updates: Record<string, unknown>[];
}

export interface DanmakuItem {
  id: string;
  watch_session_id: string;
  persona_id?: string;
  persona_name?: string;
  text: string;
  emotion: string;
  playback_ms: number;
  style?: string;
  createdAt: number;
}

export interface WatchControlSuggestion {
  watch_session_id: string;
  persona_id?: string;
  persona_name?: string;
  action: "pause" | "seek_relative";
  delta_ms?: number;
  reason: string;
}
