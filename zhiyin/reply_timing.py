"""Local cues for the drafting agent. Never return raw chat or example sentences."""

import re
from functools import lru_cache

from zhiyin.resources import resource

ME = re.compile(r"^(?:我|本人|me)\s*[:：]", re.IGNORECASE)
THEM = re.compile(r"^(?:对方|她|他|them)\s*[:：]", re.IGNORECASE)


@lru_cache(maxsize=1)
def cases():
    rows = []
    for line in resource("profiles/reply_cases.md").splitlines():
        if re.match(r"^\|[A-Z]\d{2}\|", line):
            key, scene, _, technique, _ = line.strip("|").split("|")
            rows.append((key, scene, technique))
    return tuple(rows)


def plan(conversation, relationship="其他", stage="reply", step=None):
    lines = [x.strip() for x in conversation[-30:] if x.strip()]

    def choose(signal, action, scenes="", playful=False):
        refs = [
            (key, tip) for scene in scenes.split() for key, tag, tip in cases() if tag == scene
        ][:2]
        if playful and relationship in ("同事", "办事"):
            playful = False
            action = "先回应正事，不调侃对方。"
            refs = []
        if playful:
            action += " 可选一条轻松调侃，借原话中的具体细节，另给自然版。"
            if relationship not in ("朋友", "家人"):
                action += " 关系不明或工作场合只对事，不调侃对方。"
        return {
            "interaction_signal": signal,
            "humor": "optional" if playful else "off",
            "strategy": action,
            "case_ids": [key for key, _ in refs],
            "techniques": [tip for _, tip in refs],
            "guard": "先核对前文、关系和本人偏好。案例仅作技巧，不编造事实、不默认暧昧，不为续聊硬追问。",
        }

    if step in ("check_target", "check_media", "uncertain"):
        return choose("verify", "先核实目标、发言人和附件，暂不起草。")
    if step == "already_replied" or (lines and ME.match(lines[-1])):
        return choose("wait", "本人已发，默认不再追发。", "wait")
    if not lines:
        if stage == "icebreaker":
            return choose(
                "icebreaker", "破冰第一句只取作品中一个真实细节，没线索就不猜。", "opening"
            )
        return choose("verify", "缺少对话，先核实上下文。")
    start = len(lines) - 1
    while start and not ME.match(lines[start - 1]):
        start -= 1
    body = "\n".join(THEM.sub("", x).strip() for x in lines[start:])
    previous = lines[start - 1] if start else ""

    def has(pattern):
        return re.search(pattern, body, re.IGNORECASE)

    if step == "respect_boundary" or has(
        "别再联系|别联系|不要再联系|别烦我|不要打扰|别打扰|不想聊|不要联系|别再找|不想再聊|拒绝聊天|别再发|别找我"
    ):
        return choose("stop", "尊重拒绝，停止联系，不生成追发话术。", "boundary")
    if has("别开玩笑|别闹|别贫|认真点|说正经|笑我|别拿.*开玩笑|不好笑|不要开玩笑"):
        return choose("repair", "停止玩笑，认真回应，必要时简短道歉。", "repair")
    if has("别逗我|别再开|我认真的|别这样|我生气了|你又迟到了[。！!]*$"):
        return choose("repair", "认真回应并承担自己的责任，别用笑话带过。", "repair")
    if has("不同意|不认同|不赞成|我反对"):
        return choose("disagree", "先理解分歧，不反讽。", "disagree")
    if step == "close" or has(
        "先不聊|我先睡|我要睡|晚安$|先去洗澡|待会聊|回头聊|晚点聊|想静静|想一个人静|想一个人待|^在忙[。！]*$|我在忙|我睡了$"
    ):
        return choose("busy_or_pause", "可以不回或体谅一句收住，不另开话题。", "pause")
    if has(
        "被.*骂|挨骂|烦死|很烦|好烦|难过|伤心|委屈|哭了|生病|住院|失恋|崩溃|去世|不开心|焦虑|好痛|好惨|倒霉|病了|心情不好|压力好大"
    ):
        return choose(
            "empathy", "先回应具体遭遇，笑声可能是苦笑。有请求就回应，不硬追问。", "upset"
        )
    if step == "acknowledge" or has("(?<![不积连劳])累(?!积|计)|疲惫|好困|没力气|应酬|加班到"):
        return choose(
            "empathy",
            "体谅辛苦，有具体问题也要答，不追问。",
            "work care" if has("应酬") else "care",
        )
    if has("借钱|差钱|转账|礼物|买包"):
        return choose(
            "boundary", "先核实需求，说明边界，不替本人承诺。", "gift" if has("礼物") else "money"
        )
    if has("睡了吗|睡没|还没睡|还醒着|睡了没"):
        return choose("question", "按真实状态回答，不催睡。", "night" if has("怎么") else "sleep")
    if (
        start >= 2
        and has(r"^(哈哈+|嗯+|没事|好吧)[。！~～]*$")
        and not ME.match(lines[start - 2])
        and re.search("难过|被.*骂|很烦|累|委屈|哭了|生病", lines[start - 2])
    ):
        return choose("empathy", "前文有负面情绪，短答不代表已经好转，可以停下。", "upset")
    if has("^(嗯+|哦+|好[的吧]?|行|哈哈+|[👌👍]|收到)[。！~～]*$"):
        return choose("brief", "看上句是否还有事要确认，否则可以停在这里。")
    if has(
        "你.{0,6}(真宅|挺宅|好宅|又迟到|又来|太宅|真能贫|嘴贫|真能吹)|你[^，。]{0,16}宅.{0,12}哈|调侃你|逗你的"
    ) or (has("^老年机$") and re.search("设备|相机|拍照", previous)):
        return choose(
            "short_tease_or_quip", "先看是不是认真抱怨，若有责任先认，再考虑自嘲。", "tease", True
        )
    if has("记性|记忆力") and has("哈哈|过目不忘"):
        return choose("playful", "接住夸张设定。", "memory", True)
    if has("笑死|太搞笑|笑疯|笑喷|趣事|监工|成精了|哈哈.*猫|猫.*哈哈|😂.+😂"):
        return choose(
            "playful",
            "顺着有趣的画面接梗，不拿对方开涮。",
            "pet fun" if has("猫|狗") else "fun",
            True,
        )
    if has("不会说话|不会聊|不太会聊|不幽默"):
        return choose("detail_share", "不要把否定当赞美，按语境回应。")
    if has("会说话|会聊|穿得.*好看|好幽默"):
        return choose(
            "praise",
            "先排除反话，再自然接下赞美。",
            "verbal praise" if has("会说话") else "praise",
            True,
        )
    if has("多高|身高"):
        return choose(
            "question", "先说实情，不猜目的。", "height_tease" if has("哈哈") else "height"
        )
    if stage == "topic_shift" and not has("[?？]|吗$"):
        return choose("topic_shift", "自然换话题，接住现有细节后轻轻过渡。", "gap")
    signal = "detail_share"
    if has("^(你好|嗨|哈喽|hello|hi|在吗)[呀啊哦~！!。]*$"):
        return choose("greeting", "回应招呼，有共同细节再展开。", "opening")
    if step == "answer" or has("[?？]|吗[呀啊呢]*$|什么|啥|哪里|哪儿|怎么|几点"):
        signal = "question"
    for pattern, scene in [
        ("为什么喜欢我", "affection"),
        ("平时.*干", "hobby"),
        ("衣服|穿搭", "outfit"),
        ("照片|刚拍", "photo"),
        ("美食|好吃|火锅", "food"),
        ("附近|本地", "place"),
        ("无聊", "bored"),
        ("几点|约时间|确认时间", "schedule"),
        ("开心", "happy"),
        ("活动|分享会", "event"),
        ("每天这个点", "routine"),
        ("这么晚", "night"),
        ("好久没聊", "gap"),
    ]:
        if has(pattern):
            return choose(signal, "先答实际问题，再顺着一个细节回应。", scene)
    return choose(
        signal,
        "先直接回答，不必反问。" if signal == "question" else "回应一个真实细节，没必要强行接梗。",
    )


def wechat_plan(messages, relationship, step):
    return plan(
        [("我:" if m["sender"] == "me" else "对方:") + m["text"] for m in messages],
        relationship,
        step=step,
    )
