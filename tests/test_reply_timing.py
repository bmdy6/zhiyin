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
    assert len({k for k, _, _ in cases()}) == len(cases()) == 41
    assert plan(["别联系我"], stage="topic_shift")["interaction_signal"] == "stop"
    assert plan(["笑死了"], step="check_target")["interaction_signal"] == "verify"
    assert plan(["笑死了"], step="check_media")["case_ids"] == []
    assert plan(["笑死了"], "同事")["humor"] == "off"
    assert plan(["猫在监工哈哈"])["case_ids"] == ["L04", "H01"]
    assert "评委" not in str(plan(["猫在监工哈哈"]))
