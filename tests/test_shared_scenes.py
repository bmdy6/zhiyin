import re

from zhiyin.reply_timing import cases, plan, shared_scenes, wechat_plan
from zhiyin.resources import resource


def test_index_and_references():
    rows = [
        s.strip("|").split("|")
        for s in resource("profiles/pork_ribs.md").splitlines()
        if s.startswith("|[Z")
    ]
    assert len(rows) == 137
    assert len({row[0].split("/note/")[1] for row in rows}) == len(rows)
    assert sum(int(row[1]) for row in rows) == 751
    active = {key for _, key, _ in shared_scenes()}
    assert len(active) == 118
    known = active | {key for key, _, _ in cases()}
    for i, (link, _, summary, terms, tip) in enumerate(rows, 1):
        assert link.startswith(f"[Z{i:03}]") and summary and tip
        if terms.startswith("="):
            assert set(re.findall(r"[A-Z]\d+", terms)) <= known
        else:
            assert link[1:5] in active


def test_each_scene_reachable_on_both_channels():
    reached = set()
    for text, key, tip in shared_scenes():
        p = plan(["对方:" + text], "朋友")
        assert p == wechat_plan([{"sender": "them", "text": text}], "朋友", None)
        if key in p["case_ids"]:
            assert tip in p["techniques"]
            assert p["flirt"] == "off"
            assert len(p["case_ids"]) == len(p["techniques"]) <= 2
            reached.add(key)
    assert reached == {key for _, key, _ in shared_scenes()}


def test_latest_turn_and_limits():
    line = "我把饺子煮露馅了"
    assert plan([line], "朋友")["case_ids"][0] == "Z002"
    for rel in ["同事", "办事", "其他"]:
        assert "Z002" not in plan([line], rel)["case_ids"]
    for lines in [
        [line, "别开玩笑"],
        ["别联系我", line],
        [line, "我：知道了"],
        ["截图里她说" + line],
        [line, "换个话题"],
        ["我很难过", line],
    ]:
        assert "Z002" not in plan(lines, "朋友")["case_ids"]


def test_boundaries_override_playful_language():
    for line in ["你越界了哈哈", "你已经越界了"]:
        p = plan([line], "朋友")
        assert p["interaction_signal"] == "boundary"
        assert p["humor"] == p["flirt"] == "off"
    assert "Z060" not in plan(["家里有人住院", "刚到家好累"], "朋友")["case_ids"]
    assert "Z060" in plan(["好累哦，刚到家"], "朋友")["case_ids"]
    assert plan(["你越界了", "我真的撑不下去"], "朋友")["case_ids"] == ["T0811"]
