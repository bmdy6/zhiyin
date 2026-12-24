import asyncio
import json

from zhiyin.server import create_server


def test_writing_style(context_store):
    _, store = context_store
    store._write("config.toml", "enable_writing_style = true\n")

    def call(name, **args):
        return json.loads(asyncio.run(create_server(store=store).call_tool(name, args))[0].text)

    def read(scene):
        return call("writing_style", scene=scene)["preferences"]

    assert not read("文章")
    for scene, rating in [("通用", "喜欢"), ("文章", "避免"), ("文章", "避免")]:
        assert call("record_writing_style", scene=scene, rating=rating, trait="长短句穿插")[
            "verified"
        ]
    assert read("文章") == {"长短句穿插": "避免"}
    assert read("技术文章") == read("文章")
    assert read("短文案") == {"长短句穿插": "喜欢"}
    call("record_writing_style", scene="文章", rating="忘记", trait="长短句穿插")
    assert read("文章") == read("通用")
    assert store._path("writing-style.json").stat().st_mode & 0o777 == 0o600
