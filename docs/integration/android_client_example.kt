// CineCompanion v1 Android (Kotlin) 接入参考（对齐 WebHTV Android Mobile / Leanback）
package com.cinecompanion.sdk.example

import java.net.URLEncoder
import java.nio.charset.StandardCharsets

data class MediaRefPayload(
    val mediaKey: String,
    val mediaType: String, // "movie" | "tv"
    val title: String,
    val year: Int? = null,
    val tmdbId: Int? = null,
    val season: Int? = null,
    val episode: Int? = null,
)

data class SubtitleCuePayload(
    val startMs: Long,
    val endMs: Long,
    val text: String,
)

object CineCompanionAndroidBridge {
    /** 构建供 Android WebView 悬浮窗/侧边栏加载的极简形象页 URL */
    fun buildEmbedAvatarUrl(
        baseUrl: String,
        personaId: String = "persona-default",
        token: String? = null,
        compact: Boolean = true,
    ): String {
        val cleanBase = baseUrl.trimEnd('/')
        val params = mutableListOf(
            "persona_id=${encode(personaId)}",
            "bg=transparent",
        )
        if (compact) params += "compact=1"
        if (!token.isNullOrBlank()) params += "token=${encode(token)}"
        return "$cleanBase/embed/avatar?${params.joinToString("&")}"
    }

    /** 构建多角色共看房间 WebSocket 地址 */
    fun buildWatchRoomWsUrl(baseUrl: String, watchSessionId: String, token: String? = null): String {
        val wsBase = baseUrl.trimEnd('/').replaceFirst(Regex("^http"), "ws")
        val query = if (!token.isNullOrBlank()) "?token=${encode(token)}" else ""
        return "$wsBase/ws/v1/watch/room/${encode(watchSessionId)}$query"
    }

    /** 客户端防剧透过滤：仅发送当前播放进度之前的最近 90 秒字幕 */
    fun filterSpoilerSafeCues(
        cues: List<SubtitleCuePayload>,
        positionMs: Long,
        windowMs: Long = 90_000L,
    ): List<SubtitleCuePayload> {
        val lowerBound = (positionMs - windowMs).coerceAtLeast(0L)
        return cues.filter { cue ->
            cue.startMs <= positionMs && cue.endMs <= positionMs + 2_000L && cue.endMs >= lowerBound
        }
    }

    /** 供 Android WebView evaluateJavascript 调用，免重连直接同步表情 */
    fun buildWebViewAvatarJs(emotion: String, intensity: Double = 0.7, speaking: Boolean = false): String {
        return """
            window.postMessage({
              source: 'cine-host',
              type: 'avatar.command',
              payload: { emotion: '$emotion', intensity: $intensity, gesture: 'nod', look_at: 'screen', speaking: $speaking }
            }, '*');
        """.trimIndent()
    }

    private fun encode(value: String): String = URLEncoder.encode(value, StandardCharsets.UTF_8.name())
}
