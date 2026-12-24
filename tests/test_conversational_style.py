import asyncio
import json

from zhiyin.server import create_server


def test_conversational_style_is_opt_in(context_store):
    _, store = context_store

    def read(chat="C1"):
        s = create_server(store=store)
        result = asyncio.run(s.call_tool("reply_context", {"chat": chat, "message": "合成"}))
        return json.loads(result[0].text)

    assert "draft_style" not in read()
    store._write("config.toml", "conversational_style = true\n")
    style = read()["draft_style"]
    assert "重复" in style and "错别字" in style and "追问" in style
    assert "draft_style" not in read("C3")
    store._write("config.toml", 'conversational_style = "private"\n')
    assert "draft_style" not in read()
