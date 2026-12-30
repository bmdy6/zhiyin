import pytest

from zhiyin.reply_timing import cases, plan, wechat_plan


@pytest.mark.parametrize(
    "lines,expected",
    [
        (["我好累"], "empathy"),
        (["我很难过", "哈哈"], "empathy"),
        (["我很难过", "我:我在听", "对方:哈哈"], "empathy"),
        (["我不同意哈哈"], "disagree"),
        (["嗯"], "brief"),
        (["别开玩笑"], "repair"),
        (["别联系我", "哈哈"], "stop"),
        (["别拿我开玩笑"], "repair"),
        (["哈哈今天被老板骂了"], "empathy"),
        (["我家猫病了哈哈"], "empathy"),
        (["你真会说话"], "praise"),
        (["我不会说话"], "detail_share"),
        (["我家猫又来监工了哈哈"], "playful"),
        (["睡了吗？"], "question"),
        (["我先睡了"], "busy_or_pause"),
        (["你是不是挺宅的哈哈"], "short_tease_or_quip"),
        (["在吗", "我：在"], "wait"),
        (["老年机"], "detail_share"),
        (["我:什么设备", "对方:老年机"], "short_tease_or_quip"),
        (["今天吃了火锅"], "detail_share"),
        (["你又迟到了"], "repair"),
    ],
)
def test_both_channels(lines, expected):
    messages = [
        {"sender": "me" if x.startswith(("我:", "我：")) else "them", "text": x.split(":")[-1]}
        for x in lines
    ]
    p = plan(lines)
    assert p == wechat_plan(messages, "其他", None)
    assert p["interaction_signal"] == expected
    assert (p["humor"] == "optional") == (expected in {"playful", "short_tease_or_quip", "praise"})
    assert len(p["case_ids"]) <= 2


def test_precedence_and_catalog():
    assert len({k for k, _, _ in cases()}) == len(cases()) == 261
    assert plan(["别联系我"], stage="topic_shift")["interaction_signal"] == "stop"
    assert plan(["笑死了"], step="check_target")["interaction_signal"] == "verify"
    assert plan(["笑死了"], step="check_media")["case_ids"] == []
    assert plan(["笑死了"], "同事")["humor"] == "off"
    assert plan(["猫在监工哈哈"])["case_ids"] == ["L04", "H01"]
    assert "评委" not in str(plan(["猫在监工哈哈"]))


def test_humor_cards_and_reciprocal_context():
    from zhiyin.reply_timing import optional_flirt
    from zhiyin.resources import resource

    for line in resource("profiles/reply_cases.md").splitlines():
        if not line.startswith(("|U", "|R")):
            continue
        key, _, text, _, example = line.strip("|").split("|")
        lines = ["我:今天很开心", "对方:" + text]
        msgs = [{"sender": "me", "text": "今天很开心"}, {"sender": "them", "text": text}]
        for data in [{"target_clues": {"conversation": lines}}, {"messages": msgs}]:
            p = plan(lines, "朋友")
            result = {"reply_plan": p, "relationship": "朋友", **data}
            assert optional_flirt(result, False)["reply_plan"]["flirt"] == "off"
            if key.startswith("U"):
                assert key in p["case_ids"], text
            else:
                assert key not in p["case_ids"]
                optional_flirt(result, True)
                assert p["flirt"] == "optional" and key in p["case_ids"], text
            assert len(p["case_ids"]) <= 2 and example not in str(p)


@pytest.mark.parametrize(
    "lines,rel",
    [
        (["我想你了", "但我们还是只做朋友"], "朋友"),
        (["我想你了"], "同事"),
        (["睡了吗"], "朋友"),
        (["哈哈"], "朋友"),
        (["我想你了"], "家人"),
        (["我想你了"], "其他"),
        (["你真会说话"], "朋友"),
        (["她说我想你了"], "朋友"),
        (["我想你了才怪"], "朋友"),
        (["我想你了", "我:好"], "朋友"),
        (["我想你了", "好难过"], "朋友"),
        (["别再撩我", "我:嗯", "刚想找你"], "朋友"),
        (["跟你聊天没意思"], "朋友"),
        (["不想见你"], "朋友"),
        (["想见你？别误会"], "朋友"),
    ],
)
def test_no_escalation(lines, rel):
    from zhiyin.reply_timing import optional_flirt

    result = {
        "relationship": rel,
        "reply_plan": plan(lines, rel),
        "target_clues": {"conversation": lines},
    }
    assert optional_flirt(result, True)["reply_plan"]["flirt"] == "off"


def test_explicit_preference():
    from zhiyin.reply_timing import optional_flirt

    result = {
        "relationship": "朋友",
        "reply_plan": plan(["我想你了"]),
        "target_clues": {"conversation": ["我想你了"]},
        "reply_preferences": [{"trait": "暧昧", "action": "尽量避免"}],
    }
    assert optional_flirt(result, True)["reply_plan"]["flirt"] == "off"


def test_album_retrieval():
    import re

    from zhiyin.reply_timing import optional_flirt
    from zhiyin.resources import resource

    seen = set()
    for row in resource("profiles/reply_cases.md").splitlines():
        if not re.match(r"^\|(?:[MNOQ]\d\d|T\d{4})\|", row):
            continue
        key, scene, text, _, example = row.strip("|").split("|")
        seen.add(key)
        if scene.startswith(("玩笑", "轻松")):
            text += "哈哈"
        messages = [{"sender": "them", "text": text}]
        for args in [{"messages": messages}, {"target_clues": {"conversation": [text]}}]:
            p = wechat_plan(messages, "朋友", None) if "messages" in args else plan([text], "朋友")
            if scene.startswith("双向"):
                assert key not in p["case_ids"]
            optional_flirt({"relationship": "朋友", "reply_plan": p, **args}, True)
            assert key in p["case_ids"], (key, text, p)
            assert example not in str(p)
    assert len(seen) == 148


def test_album_boundary():
    for text, signal in [
        ("别联系我，来摇个骰子哈哈", "stop"),
        ("我感冒了哈哈", "empathy"),
        ("身心俱疲", "empathy"),
        ("不聊了，手机还有99%电", "busy_or_pause"),
        ("我就试探一下", "repair"),
        ("好难过，你这哪学的哈哈", "empathy"),
    ]:
        p = plan([text])
        assert p["interaction_signal"] == signal
        assert p["humor"] == "off"
    assert plan(["那什么时候吃"])["humor"] == "off"
    assert plan(["我:你喜欢玩水吗", "对方:嗯"])["case_ids"] == []


@pytest.mark.parametrize(
    "text",
    [
        "哈哈哈，别叫我宝宝",
        "你又想我啦？我婉拒了哈",
        "昨天没睡好，今天还来问我晴天还是雨天哈哈",
        "别再撩我了，我要当真了",
        "我想跟你聊天，但只做朋友",
        "你这算盘打得响哈哈，再说就烦了",
        "我快撑不下去了，稀客哈哈",
        "我不想跟你聊天",
        "不要喊我宝宝",
        "你比糖甜，但我不考虑恋爱",
    ],
)
def test_cat_mixed_signals(text):
    from zhiyin.reply_timing import optional_flirt

    p = plan([text], "朋友")
    optional_flirt(
        {"relationship": "朋友", "reply_plan": p, "target_clues": {"conversation": [text]}}, True
    )
    assert p["flirt"] == p["humor"] == "off"


def test_source_coverage():
    import re

    from zhiyin.resources import resource

    table = resource("profiles/reply_cases.md").split("## 恋爱猫大师补充篇")[1]
    rows = [row.split("|") for row in table.splitlines() if row.startswith("|[")]
    assert len(rows) == 20
    keys = {key for key, _, _ in cases()}
    total = 0
    for _, link, count, added, refs, _ in rows:
        n = re.search(r"\[(\d+)\]", link)[1]
        items = refs.split(" · ")
        assert len(items) == int(count)
        assert set(items) <= keys | {"×"}
        assert sum(item == f"T{n}{i:02}" for i, item in enumerate(items, 1)) == int(added)
        total += len(items)
    assert total == 204


def test_prior_boundary_and_safety():
    from zhiyin.reply_timing import optional_flirt

    lines = ["别叫我宝宝", "我:明白", "对方:你喜欢什么样的女生呀"]
    p = plan(lines, "朋友")
    optional_flirt(
        {"relationship": "朋友", "reply_plan": p, "target_clues": {"conversation": lines}}, True
    )
    assert p["flirt"] == "off"
    assert plan(["真的撑不下去了", "晚安"])["case_ids"] == ["T0811"]


@pytest.mark.parametrize(
    "text,key",
    [
        ("如果让你用四个字形容我，你会用什么？", "T2601"),
        ("我们的发展是不是有点太快了？", "T2602"),
        ("你对我滤镜会不会有点太重？", "T2603"),
        ("你好像真的很会谈", "T2604"),
        ("如果以后有更好的人出现怎么办？", "T2605"),
    ],
)
def test_meng_album(text, key):
    p = plan([text], "朋友")
    assert p == wechat_plan([{"sender": "them", "text": text}], "朋友", None)
    assert p["case_ids"] == [key]
    assert p["humor"] == ("optional" if key == "T2601" else "off")
    assert p["flirt"] == "off"


def test_meng_riddle_limits():
    text = "用四个字形容我"
    assert "十月十日" in plan([text], "朋友")["strategy"]
    assert "T2601" not in plan([text], "同事")["case_ids"]
    assert "T2601" not in plan([text, "别开玩笑"], "朋友")["case_ids"]
    assert plan([text, "我们是不是太快了"], "朋友")["case_ids"] == ["T2602"]
