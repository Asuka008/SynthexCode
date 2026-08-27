# 来源：公众号@小林coding
# 后端八股网站：xiaolincoding.com
# Agent网站：xiaolinnote.com
# 简历模版：jianli.xiaolinnote.com

from __future__ import annotations

from synthexcode.commands.handlers.clear import CLEAR_COMMAND
from synthexcode.commands.handlers.compact import COMPACT_COMMAND
from synthexcode.commands.handlers.help import HELP_COMMAND
from synthexcode.commands.handlers.mcp import MCP_COMMAND
from synthexcode.commands.handlers.memory import MEMORY_COMMAND
from synthexcode.commands.handlers.plan import PLAN_COMMAND
from synthexcode.commands.handlers.sandbox import SANDBOX_COMMAND
from synthexcode.commands.handlers.session import SESSION_COMMAND
from synthexcode.commands.handlers.skill import SKILL_COMMAND
from synthexcode.commands.handlers.rewind import REWIND_COMMAND
from synthexcode.commands.handlers.status import STATUS_COMMAND
from synthexcode.commands.registry import CommandRegistry


ALL_COMMANDS = [
    HELP_COMMAND,
    COMPACT_COMMAND,
    CLEAR_COMMAND,
    PLAN_COMMAND,
    SESSION_COMMAND,
    MCP_COMMAND,
    MEMORY_COMMAND,
    SANDBOX_COMMAND,
    REWIND_COMMAND,
    STATUS_COMMAND,
    SKILL_COMMAND,
]


def register_all_commands(registry: CommandRegistry) -> None:
    for cmd in ALL_COMMANDS:
        registry.register_sync(cmd)

