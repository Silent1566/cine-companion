# WebHTV 陪看浮层与同帧观众线索

已选：右侧聊天与动态头像，手调底色不透明度和面板位置宽度；短飘字可选。分享与显示彼此独立，观众弹幕只作线索，不复制到右栏。
假设：每次开始重新同意，默认不分享。复用 watch.state 快照，不另设异步消息，避免切集、跳播后错配；不增加数据库、MCP 字段、第三方资源或站源请求。
排除：文件路径和原始文件名、未来字幕、未匹配弹幕、视觉隐式回退、播放器写控制和 DSH 资产。
验收：两仓红绿回归、关停与换集隔离、同场景截图、隔离发行与真实 Dart 对临时库的离线验证。

1. 冻结 `WatchStateUpdate.matched_danmaku`、`CompanionSession.start` 和全屏透明父布局契约，测试旧端兼容。
2. 并行实现 `watch/session.py` 同帧提示、`companion_panel.dart` 提示和互动、`player_page.dart` 匹配传输；各自测试。
3. 复核两个快照的媒体键、当前时间、延时和主动发言。用 `puro -e webhtv flutter test --no-pub` 和隔离 pytest 复验。
4. 核对构建源码、运行库、app.so；不启动播放器或改动已有版本。
