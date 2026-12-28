import json
from datetime import datetime, timedelta

from test_wechat import export

from zhiyin.context import ChatContext
from zhiyin.wechat import WeChatStore, import_wechat


def make(tmp_path, n):
    start = datetime.fromisoformat("2026-01-01T10:00:00+08:00")

    def row(day, text, who="them"):
        return {
            "time": (start + timedelta(days=day)).isoformat(),
            "text": text,
            "sender": who,
            "type": 1,
            "subtype": None,
        }

    rows = [
        row(0, "我喜欢绘画 13800138000"),
        row(1, "我之前有过旅行延误"),
        row(9, "过期普通内容"),
        row(10, "边界消息"),
    ] + [row(100, "合成内容" + str(i)) for i in range(n)]
    rows.extend(
        [row(100, "我担心考试", "me"), row(100, "我担心迟到"), row(100, "我答应给你寄书", "me")]
    )
    export(tmp_path / "source", {"合成甲": rows, "合成乙": [row(100, "我喜欢别的秘密")]})
    store = WeChatStore(tmp_path / "state")
    import_wechat(store, tmp_path / "source")
    return ChatContext(store)


def test_history_scoped_and_redacted(tmp_path):
    c = make(tmp_path, 1050)
    r = c.reply_context("C1", "旅行")
    h = r["contact_history"]
    assert h["window"]["count"] == 1000
    assert h["first_contact"]["sample_size"] == 30
    assert h["topic_history"][0]["line"] == 2
    assert h["statements"]["concerns"][0]["text"] == "我担心迟到"
    assert len(h["statements"]["concerns"]) == 1
    assert h["statements"]["commitments"][0]["sender"] == "me"
    assert len(r["messages"]) == 40
    assert len(c.contact_brief("C1")["contact_history"]["dialogue"]) == 40
    for x in ("13800138000", "别的秘密", "过期普通内容"):
        assert x not in json.dumps(h, ensure_ascii=False)
    assert c.reply_context("C1", "运动")["contact_history"]["topic_history"] == []


def test_cutoff_and_segments(tmp_path):
    c = make(tmp_path, 2)
    b = c.contact_brief("C1")
    assert b["message_count"] == 9
    h = b["contact_history"]
    assert h["window"]["count"] == 6
    assert h["dialogue"][0]["line"] == 4
    assert len(c.reply_context("C1", "迟到")["messages"]) == 5
    assert not c.contact_brief("missing")["found"]


def test_old_ordinary_exchange_not_reintroduced_by_style_search(tmp_path):
    source = tmp_path / "source"
    records = [
        ("2026-01-01", "them", "合成登山路线"),
        ("2026-01-01", "me", "过去的回答不再适用"),
        ("2026-06-01", "them", "合成登山路线"),
    ]
    export(
        source,
        {
            "合成甲": [
                {
                    "time": t + "T10:00:00+08:00",
                    "sender": who,
                    "text": msg,
                    "type": 1,
                    "subtype": None,
                }
                for t, who, msg in records
            ]
        },
    )
    store = WeChatStore(tmp_path / "state")
    import_wechat(store, source)
    ctx = ChatContext(store)
    r = ctx.reply_context("C1", "合成登山路线")
    assert r["historical_replies"] == []
    assert r["contact_history"]["window"]["count"] == 1
    assert r["contact_history"]["topic_history"] == []
    assert "过去的回答不再适用" not in json.dumps(r, ensure_ascii=False)
    assert ctx.read_window("C1", line=2)["found"]
