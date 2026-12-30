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
        if re.match(r"^\|(?:[A-Z]\d{2}|T\d{4})\|", line):
            key, scene, _, technique, _ = line.strip("|").split("|")
            rows.append((key, scene, technique))
    return tuple(rows)


def _base_plan(conversation, relationship="其他", stage="reply", step=None):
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
            "flirt": "off",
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
    if has(
        "只做朋友|只是朋友|就做朋友|只想做朋友|别撩|不要撩|不想暧昧|别暧昧|没感觉|不合适|不喜欢你|别这样"
    ):
        return choose("boundary", "尊重关系边界，不调侃也不升级关系。")
    if has("别开玩笑|别闹|别贫|认真点|说正经|笑我|别拿.*开玩笑|不好笑|不要开玩笑"):
        return choose("repair", "停止玩笑，认真回应，必要时简短道歉。", "repair")
    if has("别逗我|别再开|我认真的|别这样|我生气了|你又迟到了[。！!]*$"):
        return choose("repair", "认真回应并承担自己的责任，别用笑话带过。", "repair")
    if has("不同意|不认同|不赞成|我反对"):
        return choose("disagree", "先理解分歧，不反讽。", "disagree")
    if step == "close" or has(
        "先不聊|不聊了|先不说了|我先睡|我要睡|晚安$|先去洗澡|待会聊|回头聊|晚点聊|想静静|想一个人静|想一个人待|^在忙[。！]*$|我在忙|我睡了$"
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
    if has(
        "心情不好|不舒服|不高兴|不想说|不想理|别再|害怕|出事了|别笑|着急|很急|救命啊|失眠|吵架|伤心|分手|不想见|不想你|不想我"
    ):
        return choose("serious", "先理解对方当下的需要，不把负面情绪当玩笑。")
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
    if stage != "topic_shift" and has(
        "哈哈|笑死|笑喷|😂|🤣|你猜|嘴真甜|嘴巴真甜|嘴太甜|梦见你|梦到你|真自恋|刚想找你|心有灵犀"
    ):
        hits = matching(body, "U")
        if hits:
            decision = choose("playful", "先回应实际问题，确认对方在玩笑再接梗。", playful=True)
            if decision["humor"] == "optional":
                decision["case_ids"] = [k for k, _ in hits]
                decision["techniques"] = [t for _, t in hits]
            return decision
    if has("白羊座|不讲假话|在干嘛|我想你了"):
        hits = matching(body, "U")
        if hits:
            decision = choose(
                "question" if has("在干嘛") else "detail_share", "先自然回应，不主动升级关系。"
            )
            decision["case_ids"] = [k for k, _ in hits]
            decision["techniques"] = [t for _, t in hits]
            return decision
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


@lru_cache(maxsize=1)
def shared_scenes():
    """Ignore source summaries and cross-references when building the cue index."""
    rows = []
    for line in resource("profiles/pork_ribs.md").splitlines():
        if line.startswith("|[Z"):
            link, _, _, terms, tip = line.strip("|").split("|")
            if not terms.startswith("="):
                rows.extend((term, link[1:5], tip) for term in terms.split("、") if term)
    return sorted(rows, key=lambda row: len(row[0]), reverse=True)


def _supplement(result, last, relationship):
    if relationship != "朋友" or result["interaction_signal"] not in {
        "detail_share",
        "question",
        "praise",
        "playful",
        "empathy",
    }:
        return result
    if re.search("转发|他说|她说|截图|别再|不要再|不愿意|别叫我|别喊我|别问|不想|算了", last):
        return result
    for term, key, tip in shared_scenes():
        if key == "Z055" or term not in last:
            continue
        if result["interaction_signal"] == "empathy" and (
            key not in {"Z014", "Z060"} or last.strip("啊哦呀。！!～~") != term
        ):
            return result
        result["case_ids"] = [key] + result["case_ids"][:1]
        result["techniques"] = [tip] + result["techniques"][:1]
        break
    return result


def _album(text, reciprocal=False):
    matches = []
    for key, scene, tip in cases():
        kind, sep, terms = scene.partition(":")
        if not sep or (kind == "双向") != reciprocal:
            continue
        for term in terms.split("、"):
            if term in text:
                matches.append((len(term), kind, key, tip))
    priority = {"收尾": 5, "澄清": 4, "共情": 3, "认真": 2}
    return max(matches, key=lambda m: (m[2] == "T0811", priority.get(m[1], 1), m[0]), default=None)


def plan(conversation, relationship="其他", stage="reply", step=None):
    result = _base_plan(conversation, relationship, stage, step)
    signal = result["interaction_signal"]
    if signal in {
        "stop",
        "verify",
        "wait",
        "repair",
        "disagree",
        "boundary",
        "serious",
        "topic_shift",
    }:
        return result
    incoming = []
    for line in reversed(conversation[-30:]):
        if ME.match(line.strip()):
            break
        incoming.append(THEM.sub("", line.strip()))
    text = "\n".join(reversed(incoming))
    if not text:
        return result
    if re.search(
        "别再撩|不要再撩|不许叫我|别叫我|不准叫我|别再叫|别喊我|不想跟你聊|不要叫我|不想和你聊",
        text,
    ):
        result.update(
            interaction_signal="boundary",
            humor="off",
            strategy="尊重明确边界，停止调侃和亲昵称呼。",
            case_ids=[],
            techniques=[],
        )
        return result
    if re.search("不是不聊了|没有感冒|不用加班|没发烧|没压力|不是没空", text):
        return result
    hit = _album(text)
    if (not hit or hit[2] != "T0811") and re.search(r"(?m)^你(?:已经)?越界了", text):
        result.update(
            interaction_signal="boundary",
            humor="off",
            case_ids=[],
            techniques=[],
            strategy="立即停下，尊重对方指出的边界。",
        )
        if relationship == "朋友":
            for term, key, tip in shared_scenes():
                if key == "Z055" and incoming[0].startswith(term):
                    result.update(case_ids=[key], techniques=[tip])
                    break
        return result
    if not hit:
        if signal == "empathy" and len(incoming) > 1:
            return result
        return _supplement(result, incoming[0], relationship)
    _, kind, key, tip = hit
    if signal == "busy_or_pause" and kind != "收尾" and key != "T0811":
        return result
    if signal == "empathy" and kind not in ("共情", "收尾"):
        return result
    if kind in ("玩笑", "轻松"):
        if relationship in ("同事", "办事") or (
            kind == "轻松" and not re.search("哈哈|笑死|😂", text)
        ):
            return result
        if key in ("M01", "M02", "O02", "Q01", "Q06", "Q08") and not re.search(
            "哈哈|笑死|😂|🤣", text
        ):
            return result
    mode = {"共情": "empathy", "收尾": "busy_or_pause", "澄清": "repair", "认真": "respond"}.get(
        kind, "playful"
    )
    if key == "T0801":
        mode = "praise"
    result.update(
        interaction_signal=mode,
        humor="optional" if mode == "playful" else "off",
        strategy=tip + (" 先回应正事，玩笑仅作备选。" if mode == "playful" else "。"),
        case_ids=[key],
        techniques=[tip],
    )
    return result


def wechat_plan(messages, relationship, step):
    return plan(
        [("我:" if m["sender"] == "me" else "对方:") + m["text"] for m in messages],
        relationship,
        step=step,
    )


def matching(body, kind):
    hits = []
    for key, terms, tip in cases():
        if key.startswith(kind):
            size = max((len(term) for term in terms.split("、") if term in body), default=0)
            if size:
                hits.append((size, key, tip))
    hits.sort(key=lambda hit: -hit[0])
    return [(key, tip) for _, key, tip in hits[:2]]


def optional_flirt(result, mutual):
    """Only an explicit agent assessment of reciprocal interest enables a second style."""
    decision = result.get("reply_plan", {})
    if (
        not mutual
        or result.get("relationship") != "朋友"
        or decision.get("interaction_signal")
        not in {"detail_share", "question", "playful", "praise"}
    ):
        return result
    if any(
        p.get("trait") == "暧昧" and p.get("action") == "尽量避免"
        for p in result.get("reply_preferences", [])
    ):
        return result
    messages = result.get("messages", [])
    if messages:
        if any("member" in m for m in messages) or messages[-1]["sender"] != "them":
            return result
        lines = [m["text"] for m in messages]
    else:
        lines = result.get("target_clues", {}).get("conversation", [])
    lines = [
        str(result.get("goal") or ""),
        str(result.get("profile") or ""),
        *[m["text"] for m in result.get("previous_session", [])],
        *lines,
    ]
    if not lines or re.search(
        "别叫我|别喊我|不许叫我|不要叫我|不准叫我|不考虑恋爱|不愿意|心领了|别说了|婉拒|别再撩|不处对象|只.{0,3}朋友|普通朋友|朋友而已|不撩|避免暧昧|不要调情|不调情|不升级|做朋友|不暧昧|别撩|不要撩|不想|别再|没感觉|不喜欢|别这样|不合适|开玩笑而已|说着玩|别误会|别当真|拒绝|不方便|别联系|不太想|别开玩笑|不要暧昧",
        "\n".join(lines),
    ):
        return result
    last = THEM.sub("", lines[-1].strip()).strip()
    if re.search(
        "他说|她说|朋友说|台词|截图|转发|[“”「」：:]|如果|假如|其实不|才不|(?<!有)没有想|没想|不敢|做梦都|想你了才怪",
        last,
    ):
        return result
    if re.search(
        "不可以|不可能|开玩笑的|不想|别叫|不准|不要|禁止|别把|反感|讨厌|别误会|不感兴趣|别追|没兴趣",
        last,
    ):
        return result
    album = _album(last, True)
    hits = [(album[2], album[3])] if album else matching(last, "R")
    if not hits:
        return result
    key, tip = hits[0]
    decision["flirt"] = "optional"
    decision["case_ids"] = decision["case_ids"][:1] + [key]
    decision["techniques"] = decision["techniques"][:1] + [tip]
    decision["strategy"] += " 先给自然版，确认双方接得住才另给一句轻暧昧；不替本人表白、不施压。"
    if "reply_signals" in result:
        result["reply_signals"].update(decision)
    return result
