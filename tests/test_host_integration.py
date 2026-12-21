"""Run with the application dependencies and an isolated MaiBot instance."""

import pytest

pytest.importorskip("src")

from plugin import CHAT_CUE
from src.config.config import global_config
from src.llm_models.payload_content.context_item import ContextItemBuilder, RoleType, get_item_text
from src.plugin_runtime.hook_payloads import deserialize_prompt_items, serialize_prompt_items


@pytest.mark.asyncio
async def test_real_host_prompt_builder_has_no_trailing_planner_draft(monkeypatch, plugin):
    from src.maisaka.builtin_tool.reply import get_tool_spec

    fields = get_tool_spec().parameters_schema["properties"]
    if "chat_anlyze" in fields:
        from datetime import datetime
        from types import SimpleNamespace

        from src.chat.replyer.maisaka_generator import MaisakaReplyGenerator
        from src.maisaka.context.messages import ContentContextMessage, MessageSequence, TextComponent

        chat = SimpleNamespace(session_id="chat", is_group_session=True)
        generator = MaisakaReplyGenerator(chat_stream=chat, llm_client_cls=lambda **kw: None)
        monkeypatch.setattr(generator, "_is_replyer_filtered_history_message", lambda message: False)
        history = [ContentContextMessage(
            raw_message=MessageSequence([TextComponent(text="查到了吗？")]),
            visible_text="查到了吗？", timestamp=datetime.now(),
        )]
        args = {"chat_anlyze": "Found demo_handle"}
        if "reply_intent" in fields:
            args["reply_intent"] = "Share the link"
        definitions = [{"function": {"name": "reply", "parameters": {"properties": fields}}}]
        captured = await plugin.capture_tool_facts([{
            "item_type": "FunctionCallOutputItem", "tool_name": "search", "output": "https://example.org/post/1",
        }], 1, "chat", definitions)
        schema = captured["modified_kwargs"]["tool_definitions"][0]["function"]["parameters"]["properties"]
        assert all(schema[key]["description"] != fields[key]["description"] for key in args)
        prepared = (await plugin.isolate_planner_notes(args))["modified_kwargs"]["reply_tool_args"]
        assert prepared["chat_anlyze"] == "" and "reply_intent" not in prepared
        assert (await plugin.isolate_planner_notes(prepared))["modified_kwargs"]["reply_tool_args"] == prepared
        original = generator._build_request_messages(history, None, "", reply_tool_args=prepared)
        result = await plugin.inject_planner_facts(serialize_prompt_items(original), 1, "chat", prepared)
        restored = deserialize_prompt_items(result["modified_kwargs"]["items"], item_schema_version=1, original_items=original)
        texts = [get_item_text(item) for item in restored]
        assert "https://example.org/post/1" in texts[2]
        for value in args.values():
            assert value in texts[2] and "\n".join(texts).count(value) == 1
        assert "查到了吗？" in texts[3] and texts[-1] == CHAT_CUE
        assert all("reply-integrity:" not in t and "Legacy summary" not in t for t in texts)
        return

    from src.chat.replyer.maisaka_generator_base import BaseMaisakaReplyGenerator

    for section in ("experimental", "debug"):
        config = getattr(global_config, section, None)
        if hasattr(config, "replyer_retro_prompt"):
            monkeypatch.setattr(config, "replyer_retro_prompt", False)
    history = [ContextItemBuilder().set_role(RoleType.User).add_text_content("查到了吗？").build()]
    generator = object.__new__(BaseMaisakaReplyGenerator)
    for name, value in {
        "_uses_retro_prompt": False, "_build_keyword_reaction_prompt": "",
        "_build_system_prompt": "Persona", "_build_final_user_message": "Answer the question",
        "_select_temporary_reply_style": "", "_build_history_messages": history,
    }.items():
        monkeypatch.setattr(generator, name, lambda *a, _value=value, **kw: _value, raising=name != "_uses_retro_prompt")
    await plugin.capture_tool_facts([{
        "item_type": "FunctionCallOutputItem", "tool_name": "x_search_result", "call_id": "test-call",
        "output": "Found demo_handle https://example.org/post/1", "success": True,
        "meta": {"timestamp": "2026-01-01T00:00:00+00:00"},
    }], 1, "chat")
    prepared = (await plugin.isolate_planner_notes(
        {"reply_reference": "The available evidence indicates demo_handle."}, "Legacy summary",
    ))["modified_kwargs"]["reply_tool_args"]
    original = generator._build_request_messages([], None, "Legacy summary", reply_tool_args=prepared)
    assert prepared["reply_reference"] in "\n".join(get_item_text(item) for item in original)
    result = await plugin.inject_planner_facts(serialize_prompt_items(original), 1, "chat", prepared, "Legacy summary")
    restored = deserialize_prompt_items(result["modified_kwargs"]["items"], item_schema_version=1, original_items=original)
    texts = [get_item_text(item) for item in restored]
    assert restored[0] is original[0] and restored[3] is history[0]
    assert "The available evidence" in texts[2]
    assert not any("Legacy summary" in t for t in texts)
    assert "https://example.org/post/1" in texts[2]
    assert not any("The available evidence" in t or "Legacy summary" in t for t in texts[3:])
    assert texts[-1] == CHAT_CUE and prepared["reply_reference"] not in "\n".join(texts)
