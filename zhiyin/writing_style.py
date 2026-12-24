"""Opt-in local preferences for an external writing agent. No free text or inference."""

from typing import Literal

from pydantic import TypeAdapter

Scene = Literal["通用", "文章", "技术文章", "个人随笔", "短文案"]
Trait = Literal[
    "保留原句结构",
    "保留自然重复",
    "长短句穿插",
    "具体经历开头",
    "保留不确定性",
    "口语化",
    "自问自答",
    "段段总结",
    "套话",
    "刻意造梗",
    "精简解释",
    "分点说明",
    "先说结论",
    "提供改稿对照",
    "轻松调侃",
    "举例说明",
    "保留个人感受",
    "华丽辞藻",
    "标题夸张",
    "强调实际验证",
]
Rating = Literal["喜欢", "避免", "忘记"]
Schema = TypeAdapter(dict[Scene, dict[Trait, Literal["喜欢", "避免"]]])
FILE = "writing-style.json"


def load(store):
    path = store._path(FILE)
    return Schema.validate_json(path.read_bytes()) if path.exists() else {}


def register_writing_style(server, store):
    @server.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
    def writing_style(scene: Scene) -> dict:
        """写作或润色前读取本人偏好。由当前 Agent 执笔，本工具不读私聊、不生成内容。"""
        data = load(store)
        scopes = ["通用"]
        if scene in ("技术文章", "个人随笔"):
            scopes.append("文章")
        if scene != "通用":
            scopes.append(scene)
        return {
            "scene": scene,
            "preferences": {k: v for scope in scopes for k, v in data.get(scope, {}).items()},
            "guidance": "当前要求优先。区分局部校对和重写，保留事实和原意。偏好不是固定句式，不把聊天习惯套用到长文。",
        }

    @server.tool(
        annotations={
            "readOnlyHint": False,
            "openWorldHint": False,
            "destructiveHint": True,
            "idempotentHint": True,
        }
    )
    def record_writing_style(scene: Scene, trait: Trait, rating: Rating) -> dict:
        """只在本人明确评价文风或确认改法时记录。由 Agent 提炼标签，不传原文，不从文章内容或沉默推定偏好。忘记仅撤销指定场景，恢复继承。"""
        with store._locked():
            data = load(store)
            before = Schema.dump_json(data)
            if rating == "忘记":
                data.get(scene, {}).pop(trait, None)
                if not data.get(scene):
                    data.pop(scene, None)
            else:
                data.setdefault(scene, {})[trait] = rating
            if Schema.dump_json(data) != before:
                store._write_bytes(FILE, Schema.dump_json(data, indent=2))
            if load(store) != data:
                raise ValueError("偏好回读失败")
            return {"verified": True, "scene": scene, "trait": trait, "rating": rating}
