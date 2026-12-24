// CineCompanion v1 Flutter 接入参考（对齐 webhtv-pc，本文件为独立参考示例，不修改 webhtv-pc 仓库）
import 'dart:async';
import 'dart:convert';
import 'dart:io';

class CineMediaRef {
  final String mediaKey;
  final String mediaType; // 'movie' | 'tv'
  final String title;
  final int? year;
  final int? tmdbId;
  final String? doubanId;
  final int? season;
  final int? episode;

  const CineMediaRef({
    required this.mediaKey,
    required this.mediaType,
    required this.title,
    this.year,
    this.tmdbId,
    this.doubanId,
    this.season,
    this.episode,
  });

  Map<String, dynamic> toJson() => {
        'media_key': mediaKey,
        'media_type': mediaType,
        'title': title,
        if (year != null) 'year': year,
        if (tmdbId != null) 'tmdb_id': tmdbId,
        if (doubanId != null) 'douban_id': doubanId,
        if (season != null) 'season': season,
        if (episode != null) 'episode': episode,
      };
}

class CineCompanionClient {
  final String baseUrl; // 例如 http://127.0.0.1:8765
  final String? token;
  WebSocket? _socket;

  CineCompanionClient({required this.baseUrl, this.token});

  Uri embedAvatarUri({String personaId = 'persona-default', bool compact = true}) {
    final uri = Uri.parse('$baseUrl/embed/avatar');
    return uri.replace(queryParameters: {
      'persona_id': personaId,
      'bg': 'transparent',
      if (compact) 'compact': '1',
      if (token != null && token!.isNotEmpty) 'token': token!,
    });
  }

  Future<Map<String, dynamic>> startWatchRoom({
    required String primaryPersonaId,
    required List<String> personaIds,
    required CineMediaRef mediaRef,
    String proactiveMode = 'balanced',
  }) async {
    final client = HttpClient();
    try {
      final req = await client.postUrl(Uri.parse('$baseUrl/api/v1/watch/sessions'));
      req.headers.contentType = ContentType.json;
      if (token != null && token!.isNotEmpty) {
        req.headers.set('Authorization', 'Bearer $token');
      }
      req.write(jsonEncode({
        'persona_id': primaryPersonaId,
        'persona_ids': personaIds,
        'client_type': 'webhtv_pc',
        'media_ref': mediaRef.toJson(),
        'proactive_mode': proactiveMode,
      }));
      final res = await req.close();
      final body = await utf8.decodeStream(res);
      if (res.statusCode < 200 || res.statusCode >= 300) {
        throw HttpException('CineCompanion HTTP ${res.statusCode}: $body');
      }
      return jsonDecode(body) as Map<String, dynamic>;
    } finally {
      client.close();
    }
  }

  Future<Stream<Map<String, dynamic>>> connectWatchRoom(String watchSessionId) async {
    final wsBase = baseUrl.replaceFirst(RegExp(r'^http'), 'ws');
    final query = token != null && token!.isNotEmpty ? '?token=${Uri.encodeQueryComponent(token!)}' : '';
    _socket = await WebSocket.connect('$wsBase/ws/v1/watch/room/$watchSessionId$query');
    return _socket!.map((raw) => jsonDecode(raw as String) as Map<String, dynamic>);
  }

  void sendEnvelope(String type, Map<String, dynamic> payload, {String? id}) {
    final envelope = {
      'type': type,
      'id': id ?? DateTime.now().microsecondsSinceEpoch.toString(),
      'ts': DateTime.now().millisecondsSinceEpoch,
      'payload': payload,
    };
    _socket?.add(jsonEncode(envelope));
  }

  /// 仅推送已播字幕窗口（end_ms <= positionMs），与服务端防剧透闸门双重保障。
  void pushSpoilerSafeSubtitles({
    required String watchSessionId,
    required int positionMs,
    required List<Map<String, dynamic>> allCues,
  }) {
    final safe = allCues.where((cue) {
      final start = (cue['start_ms'] as num).toInt();
      final end = (cue['end_ms'] as num).toInt();
      return start <= positionMs && end <= positionMs + 2000 && end >= positionMs - 90000;
    }).toList();
    sendEnvelope('watch.subtitle_window', {
      'watch_session_id': watchSessionId,
      'position_ms': positionMs,
      'cues': safe,
    });
  }

  Future<void> close() async {
    await _socket?.close();
    _socket = null;
  }
}
