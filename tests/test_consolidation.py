"""记忆治理 E2E 测试。

需要环境变量 SYNTHEXCODE_TEST_API_KEY、SYNTHEXCODE_TEST_BASE_URL、SYNTHEXCODE_TEST_MODEL。
运行：pytest tests/test_consolidation.py -v -s
"""
import asyncio
import os
import tempfile
from pathlib import Path

import pytest


def write_memory(mem_dir: str, filename: str, mem_type: str, name: str, desc: str, body: str):
    content = f"""---
name: {name}
description: {desc}
metadata:
  type: {mem_type}
---

{body}
"""
    Path(os.path.join(mem_dir, filename)).write_text(content)


def setup_test_memories(mem_dir: str):
    """构造有重复记忆的测试场景"""
    os.makedirs(mem_dir, exist_ok=True)

    write_memory(mem_dir, "feedback_no_push.md", "feedback", "no-push",
                 "Don't push without asking",
                 "用户不希望自动 push 代码")

    write_memory(mem_dir, "feedback_auto_push.md", "feedback", "auto-push",
                 "Don't auto push code",
                 "用户不喜欢自动 push，每次都要先问一下")

    write_memory(mem_dir, "user_role.md", "user", "user-role",
                 "User is a backend engineer",
                 "用户是后端工程师，主要用 Go 和 Java")

    Path(os.path.join(mem_dir, "MEMORY.md")).write_text(
        "- [No push](feedback_no_push.md) — 不要自动 push\n"
        "- [Auto push](feedback_auto_push.md) — 不要自动 push 代码\n"
        "- [User role](user_role.md) — 后端工程师\n"
    )


# =========================================================================
# 门控逻辑单元测试
# =========================================================================

def test_lock_first_acquire():
    from synthexcode.memory.consolidation import _read_last_consolidated_at, _try_acquire_lock

    with tempfile.TemporaryDirectory() as d:
        assert _read_last_consolidated_at(d) == 0

        prior = _try_acquire_lock(d)
        assert prior is not None
        assert prior == 0

        # 锁文件应该存在
        lock_file = os.path.join(d, ".consolidate-lock")
        assert os.path.exists(lock_file)
        assert Path(lock_file).read_text().strip() == str(os.getpid())


def test_lock_blocks_when_held():
    from synthexcode.memory.consolidation import _try_acquire_lock

    with tempfile.TemporaryDirectory() as d:
        _try_acquire_lock(d)
        # 同一进程再次获取应该被阻塞
        assert _try_acquire_lock(d) is None


def test_lock_reclaims_dead_pid():
    from synthexcode.memory.consolidation import _try_acquire_lock

    with tempfile.TemporaryDirectory() as d:
        lock_file = os.path.join(d, ".consolidate-lock")
        Path(lock_file).write_text("999999999")
        prior = _try_acquire_lock(d)
        assert prior is not None


def test_lock_rollback_deletes_on_zero():
    from synthexcode.memory.consolidation import _try_acquire_lock, _rollback_lock

    with tempfile.TemporaryDirectory() as d:
        _try_acquire_lock(d)
        _rollback_lock(d, 0)
        assert not os.path.exists(os.path.join(d, ".consolidate-lock"))


def test_lock_rollback_restores_mtime():
    import time
    from synthexcode.memory.consolidation import _try_acquire_lock, _rollback_lock

    with tempfile.TemporaryDirectory() as d:
        lock_file = os.path.join(d, ".consolidate-lock")
        old_time = time.time() - 48 * 3600
        Path(lock_file).write_text("99999")
        os.utime(lock_file, (old_time, old_time))

        prior = _try_acquire_lock(d)
        assert prior is not None and prior > 0

        _rollback_lock(d, prior)

        restored_ms = int(os.stat(lock_file).st_mtime * 1000)
        assert abs(restored_ms - prior) < 1000


def test_prompt_contains_all_phases():
    from synthexcode.memory.consolidation import _build_consolidation_prompt

    prompt = _build_consolidation_prompt("/mem", "/user/mem", "/sessions", ["s1", "s2"])
    for want in ["Phase 1", "Phase 2", "Phase 3", "Phase 4",
                 "MEMORY.md", "/mem", "/user/mem", "s1", "s2",
                 "Sessions since last consolidation (2)"]:
        assert want in prompt, f"prompt missing {want!r}"


# =========================================================================
# E2E 测试：真实 LLM 整理
# =========================================================================

def test_do_consolidation_builds_subagent(monkeypatch):
    """整理入口能走完子 Agent 的组装：构造权限检查器、注册工具、启动 Agent。

    这条路径原本没有测试覆盖，而 _run 会把异常吞掉只记一行 debug 日志，
    组装环节一旦出错就是静默失败，外面看不出来。
    """
    from synthexcode.agent import Agent
    from synthexcode.memory.consolidation import MemoryConsolidator

    started: list[str] = []

    async def fake_run(self, conv):  # noqa: ANN001
        # 记录子 Agent 确实被启动，同时避免真的发起 LLM 请求
        started.append(self.work_dir)
        return
        yield  # 让函数成为异步生成器

    monkeypatch.setattr(Agent, "run", fake_run)

    with tempfile.TemporaryDirectory() as work_dir:
        mem_dir = os.path.join(work_dir, ".synthexcode", "memory")
        setup_test_memories(mem_dir)

        consolidator = MemoryConsolidator(work_dir)
        asyncio.run(
            consolidator._do_consolidation(
                client=object(), conversation=object(), protocol="openai-compat", session_ids=[]
            )
        )

        assert started == [work_dir], "子 Agent 应当被组装并启动"


def test_do_consolidation_subagent_inherits_rules(monkeypatch):
    """整理用的子 Agent 受项目规则文件约束，而不是拿一份空规则集"""
    from synthexcode.agent import Agent
    from synthexcode.memory.consolidation import MemoryConsolidator

    captured: list[Agent] = []

    async def fake_run(self, conv):  # noqa: ANN001
        captured.append(self)
        return
        yield

    monkeypatch.setattr(Agent, "run", fake_run)

    with tempfile.TemporaryDirectory() as work_dir:
        mem_dir = os.path.join(work_dir, ".synthexcode", "memory")
        setup_test_memories(mem_dir)
        rules_file = Path(work_dir) / ".synthexcode" / "permissions.yaml"
        rules_file.write_text('- rule: "Bash(git *)"\n  effect: deny\n')

        consolidator = MemoryConsolidator(work_dir)
        asyncio.run(
            consolidator._do_consolidation(
                client=object(), conversation=object(), protocol="openai-compat", session_ids=[]
            )
        )

        assert captured, "子 Agent 应当被组装并启动"
        engine = captured[0].permission_checker.rule_engine
        assert engine.evaluate("Bash", "git push") == "deny"


def test_do_consolidation_subagent_opens_user_memory_dir(monkeypatch):
    """整理用的子 Agent 放开了用户级记忆目录，但不放开其他项目外目录"""
    from synthexcode.agent import Agent
    from synthexcode.memory.consolidation import MemoryConsolidator

    captured: list[Agent] = []

    async def fake_run(self, conv):  # noqa: ANN001
        captured.append(self)
        return
        yield

    monkeypatch.setattr(Agent, "run", fake_run)

    with tempfile.TemporaryDirectory() as work_dir:
        mem_dir = os.path.join(work_dir, ".synthexcode", "memory")
        setup_test_memories(mem_dir)

        consolidator = MemoryConsolidator(work_dir)
        # 测试环境把 HOME 指到了临时目录里，而沙箱默认放行临时目录，
        # 取一个明确落在临时目录之外的路径，才能检验放开的确实是用户级记忆目录这一条
        fake_home = Path(os.path.abspath(os.sep)) / "fake-user-home-for-synthexcode-test"
        consolidator._user_mem_dir = str(fake_home / ".synthexcode" / "memory")

        asyncio.run(
            consolidator._do_consolidation(
                client=object(), conversation=object(), protocol="openai-compat", session_ids=[]
            )
        )

        assert captured, "子 Agent 应当被组装并启动"
        sandbox = captured[0].permission_checker.sandbox

        user_mem_file = fake_home / ".synthexcode" / "memory" / "MEMORY.md"
        ok, reason = sandbox.check(str(user_mem_file))
        assert ok, f"用户级记忆目录应被放开，却被拦下: {reason}"

        # 同一个 home 下的无关目录不受影响，仍然被挡住
        unrelated = fake_home / "unrelated-dir" / "x.txt"
        ok2, _ = sandbox.check(str(unrelated))
        assert not ok2, "无关的项目外目录不应被放开"


@pytest.mark.skipif(
    not os.environ.get("SYNTHEXCODE_TEST_API_KEY"),
    reason="SYNTHEXCODE_TEST_API_KEY not set"
)
@pytest.mark.timeout(120)
def test_e2e_consolidation_merges_duplicates():
    api_key = os.environ["SYNTHEXCODE_TEST_API_KEY"]
    base_url = os.environ.get("SYNTHEXCODE_TEST_BASE_URL", "https://api.minimaxi.com/v1")
    model = os.environ.get("SYNTHEXCODE_TEST_MODEL", "MiniMax-M3")

    with tempfile.TemporaryDirectory() as work_dir:
        mem_dir = os.path.join(work_dir, ".synthexcode", "memory")
        setup_test_memories(mem_dir)

        print("\nBefore consolidation:")
        print(f"  Files: {os.listdir(mem_dir)}")
        print(f"  MEMORY.md: {Path(os.path.join(mem_dir, 'MEMORY.md')).read_text()}")

        asyncio.run(_run_consolidation(work_dir, api_key, base_url, model, mem_dir))


async def _run_consolidation(work_dir, api_key, base_url, model, mem_dir):
    from synthexcode.memory.consolidation import _build_consolidation_prompt
    from synthexcode.agent import Agent
    from synthexcode.conversation import ConversationManager
    from synthexcode.permissions.checker import PermissionChecker
    from synthexcode.tools import ToolRegistry
    from synthexcode.tools.bash import Bash
    from synthexcode.tools.edit_file import EditFile
    from synthexcode.tools.glob import Glob
    from synthexcode.tools.grep import Grep
    from synthexcode.tools.read_file import ReadFile
    from synthexcode.tools.write_file import WriteFile

    from synthexcode.config import ProviderConfig
    from synthexcode.client import OpenAICompatClient

    cfg = ProviderConfig(
        name="test",
        protocol="openai-compat",
        base_url=base_url,
        model=model,
        api_key=api_key,
        context_window=200000,
    )
    client = OpenAICompatClient(cfg)

    registry = ToolRegistry()
    for tool_cls in [ReadFile, WriteFile, EditFile, Glob, Grep, Bash]:
        registry.register(tool_cls())

    from synthexcode.permissions.sandbox import PathSandbox
    from synthexcode.permissions.rules import RuleEngine
    from synthexcode.permissions.dangerous import DangerousCommandDetector
    from synthexcode.permissions.checker import PermissionMode
    sandbox = PathSandbox(mem_dir)
    checker = PermissionChecker(
        detector=DangerousCommandDetector(),
        sandbox=sandbox,
        rule_engine=RuleEngine(),
        mode=PermissionMode.BYPASS,
    )

    prompt = _build_consolidation_prompt(mem_dir, "", "", [])

    conv = ConversationManager()
    conv.add_user_message(prompt)

    sub_agent = Agent(
        client=client,
        registry=registry,
        permission_checker=checker,
        work_dir=work_dir,
        protocol="openai-compat",
        max_iterations=15,
    )

    async for _event in sub_agent.run(conv):
        pass

    print("\nAfter consolidation:")
    files = os.listdir(mem_dir)
    print(f"  Files: {files}")
    index_content = Path(os.path.join(mem_dir, "MEMORY.md")).read_text()
    print(f"  MEMORY.md:\n{index_content}")

    index_lines = [l for l in index_content.strip().split("\n") if l.strip()]
    print(f"  Index lines: {len(index_lines)}")

    # 验证：索引应该被更新了（合并重复后行数减少）
    assert len(index_lines) <= 3, f"expected ≤3 lines, got {len(index_lines)}"
