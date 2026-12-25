"""A small offline collection: only production techniques, never plot details."""

_FACTS = {
    ("盗梦空间", "inception"): "剧组搭建了一条能整圈旋转的实景走廊，把摄影机固定在布景上，让重力看起来变了方向。",
    ("星际穿越", "interstellar"): "剧组为实景拍摄在加拿大种了约五百英亩玉米，拍摄完又把玉米收割出售。",
    ("千与千寻", "spirited away"): "吉卜力团队用手绘完成动画原画，再在电脑上进行上色与画面合成。",
    ("侏罗纪公园", "jurassic park"): "恐龙的质感来自两套技术的配合：近景用机械模型，许多全身运动镜头则靠电脑动画。",
    ("泰坦尼克号", "titanic"): "剧组在墨西哥海岸建起大型水池和近乎原尺寸的邮轮外景，让真实海平线也能入镜。",
    ("指环王", "the lord of the rings"): "剧组用强制透视制造身高差，让演员坐在离摄影机远近不同的位置。",
    ("花样年华", "in the mood for love"): "片中许多旗袍出自美术指导张叔平的设计，花纹会与墙纸、窗帘等布景相互呼应。",
}


def get_cinema_trivia(arguments: dict, ctx: dict) -> str:
    title = str(arguments.get("title") or arguments.get("query") or "").strip(" 《》").casefold()
    tone = str(ctx.get("settings", {}).get("tone") or "轻松").strip()[:24]
    for names, fact in _FACTS.items():
        if title in names:
            return f"【{tone} · 无剧透幕后】《{names[0]}》{fact}"
    return (f"【{tone} · 无剧透幕后】片库暂未收录这部电影。通用拍摄小知识："
            "电影里的脚步声常由拟音师在录音棚里换着鞋、踩着不同材质的地面重新录制。")


def before_chat_prompt(payload: dict, ctx: dict) -> str:
    return "如果用户对拍摄手法感兴趣，可以轻松分享一条无剧透的幕后小知识；不打断观影，也不暗示后续情节。"
