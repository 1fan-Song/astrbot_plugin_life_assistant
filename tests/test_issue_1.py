import ast
import asyncio
import importlib
import logging
import sys
import types
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _decorator(*args, **kwargs):
    return lambda function: function


def _command_group(*args, **kwargs):
    def decorate(function):
        function.command = _decorator
        return function

    return decorate


@pytest.fixture(scope="module")
def plugin():
    with pytest.MonkeyPatch.context() as patch:
        # Stub only the AstrBot boundary; import all plugin modules unchanged.
        names = (
            "astrbot", "astrbot.api", "astrbot.api.event", "astrbot.api.star",
            "astrbot.core", "astrbot.core.message",
            "astrbot.core.message.components",
            "astrbot.core.message.message_event_result",
        )
        modules = {name: types.ModuleType(name) for name in names}
        for name, module in modules.items():
            module.__path__ = []
            patch.setitem(sys.modules, name, module)
            if "." in name:
                parent, attribute = name.rsplit(".", 1)
                setattr(modules[parent], attribute, module)
        modules["astrbot.api"].logger = logging.getLogger(__name__)
        modules["astrbot.api"].AstrBotConfig = dict
        modules["astrbot.api.event"].AstrMessageEvent = types.SimpleNamespace
        modules["astrbot.api.event"].filter = types.SimpleNamespace(
            command=_decorator,
            command_group=_command_group,
            llm_tool=_decorator,
            on_llm_request=_decorator,
            on_llm_response=_decorator,
        )
        modules["astrbot.api.star"].Context = type("Context", (), {})
        modules["astrbot.api.star"].Star = type("Star", (), {})
        modules["astrbot.core.message.components"].Plain = type("Plain", (), {})
        modules["astrbot.core.message.components"].Image = type("Image", (), {})
        modules["astrbot.core.message.message_event_result"].MessageChain = type(
            "MessageChain", (), {},
        )

        # Give relative imports a valid package name despite the directory's '-'.
        package = types.ModuleType("life_assistant_issue_1")
        package.__path__ = [str(ROOT)]
        patch.setitem(sys.modules, package.__name__, package)
        yield importlib.import_module(f"{package.__name__}.main")


@pytest.fixture
def assistant(plugin, tmp_path):
    # Avoid __init__ writing to the real plugin data directory.
    instance = plugin.LifeAssistant.__new__(plugin.LifeAssistant)
    instance.db = plugin.Database(str(tmp_path / "notes.db"))
    try:
        yield instance
    finally:
        instance.db.conn.close()


def test_main_source_parses():
    source = (ROOT / "main.py").read_text(encoding="utf-8")
    assert isinstance(ast.parse(source, filename="main.py"), ast.Module)


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("不存在", '没找到跟"不存在"相关的笔记'),
        ('带"引号', '没找到跟"带"引号"相关的笔记'),
        ("", '没找到跟""相关的笔记'),
    ],
)
def test_search_notes_without_matches(assistant, query, expected):
    event = types.SimpleNamespace(unified_msg_origin="session-1")
    result = asyncio.run(assistant.tool_search_notes(event, query))
    assert result == expected


def test_search_notes_with_matches_and_type_filter(assistant):
    event = types.SimpleNamespace(unified_msg_origin="session-1")

    async def scenario():
        await assistant.db.add_note(
            "session-1", "reading", "测试读书", "原文摘要",
            record_date="2026-04-01",
        )
        await assistant.db.add_note(
            "session-1", "gaming", "测试游戏", "游玩记录",
            record_date="2026-04-02",
        )
        await assistant.db.add_note(
            "session-2", "reading", "测试其他会话", "不应返回",
            record_date="2026-04-03",
        )
        assert await assistant.tool_search_notes(event, "测试") == (
            "找到这些笔记：\n"
            "[游戏] 测试游戏（2026-04-02）\n  游玩记录...\n"
            "[读书] 测试读书（2026-04-01）\n  原文摘要..."
        )
        assert await assistant.tool_search_notes(event, "测试", "reading") == (
            "找到这些笔记：\n"
            "[读书] 测试读书（2026-04-01）\n  原文摘要..."
        )

    asyncio.run(scenario())
