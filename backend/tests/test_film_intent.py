"""Held-out questions for the offline film metadata intent model."""

import pytest


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("这部剧的女主是谁", "female_lead"),
        ("片中女一号由哪位出演？", "female_lead"),
        ("电影里的女主角是哪位演员啊？", "female_lead"),
        ("本剧由谁担任女主？", "female_lead"),
        ("电影的男主角是哪位演员？", "male_lead"),
        ("男一号是哪个人演的呀？", "male_lead"),
        ("剧里的男一由谁扮演？", "male_lead"),
        ("能看一下这剧的演职员表吗？", "cast"),
        ("这片有哪些演员出演？", "cast"),
        ("全剧演员都有谁？", "cast"),
        ("主要演员名单能发一下吗？", "cast"),
        ("谁执导了这部电影呀？", "director"),
        ("能告诉我本剧的导演是谁么？", "director"),
        ("电影的剧本出自哪位编剧？", "writer"),
        ("请问是谁写的这部剧的剧本？", "writer"),
        ("青竹是谁演的？", "role"),
        ("片里的顾山由哪位演员饰演？", "role"),
        ("谁扮演了小铃这个人物？", "role"),
        ("魏掌柜这个角色是谁演的？", "role"),
        ("演阿秋的那位演员叫什么？", "role"),
        ("这个电影在豆瓣上多少分啊？", "rating"),
        ("想知道这部片的观众打分", "rating"),
        ("剧在ＴＭＤＢ上评分多少？", "rating"),
        ("女一号是谁？", "female_lead"),
        ("男主角是谁？", "male_lead"),
        ("这部剧的男主是谁？", "male_lead"),
        ("这部剧的演员有哪些？", "cast"),
        ("导演是谁？", "director"),
        ("船长是谁演的？", "role"),
        ("谁演青竹？", "role"),
        ("评分是多少？", "rating"),
        ("刚才那段录音里提到的本剧评分呢？", "rating"),
        ("这部剧的年份是多少？", "year"),
        ("这片是哪一年公映的？", "year"),
        ("能查查这剧首播是在哪一年吗？", "year"),
    ],
)
def test_classifies_unseen_metadata_questions(question, expected):
    from app.cine.film_intent import classify_field

    assert classify_field(question) == expected


@pytest.mark.parametrize(
    "question",
    [
        "女主为什么要走",
        "男女主什么时候在一起",
        "下一季的女主是谁？",
        "女主是谁杀的？",
        "男主角最后去哪儿了？",
        "男一号以后会跟谁结婚？",
        "演员的表演怎么样？",
        "这片的导演为什么选他？",
        "猜猜编剧会让她离开吗？",
        "剧本写得好不好？",
        "你会给这部剧打几分？",
        "这部剧几岁适合看？",
        "下一季什么时候首播？",
        "什么时候第三集播出？",
        "女主和导演分别是谁？",
        "这部剧里的演员挺眼熟的。",
        "这个角色是谁？",
        "下一季女主什么时候出现？",
        "主演为什么要离开呢？",
        "男主是谁的儿子？",
        "女主会死吗？",
        "导演和编剧是谁？",
        "这片的豆瓣评分为什么这么高？",
        "下季导演是谁？",
        "这剧副导演是谁",
        "谁给青竹配音？",
        "电影的执行导演是哪位？",
        "这部戏的编剧助理是谁？",
        "本片英文版的配音演员是谁？",
        "女主角拍过哪些片子？",
        "男主演最近又演了哪些戏？",
        "想看看执导这部剧的人还拍过什么？",
        "这部戏是谁主演的？",
        "是谁？",
        "谁演的？",
        "好看吗？",
        "晚上吃点什么？",
        "ЩъœüΩδ",
        "  ？。\t",
        "",
    ],
)
def test_abstains_on_plot_predictions_opinions_and_unclear_fields(question):
    from app.cine.film_intent import classify_field

    assert classify_field(question) == "other"
