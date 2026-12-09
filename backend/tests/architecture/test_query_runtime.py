"""事件协议不会隐式装载内核；调用者也能使用替代的循环和预算实现。"""
from pathlib import Path
import subprocess
import sys

import runtime_facade


def test_importing_event_does_not_load_query_loop_or_storage():
    backend = Path(__file__).resolve().parents[2]
    code = ("import sys; from query_engine.events import TextDeltaEvent; "
            "assert 'query_engine.engine' not in sys.modules and 'database' not in sys.modules; "
            "from query_engine import QueryEngine; assert QueryEngine.__name__ == 'QueryEngine'")
    subprocess.run([sys.executable, "-c", code], cwd=backend, check=True)


def test_registered_query_factories_receive_each_callers_budget(monkeypatch):
    monkeypatch.setitem(runtime_facade._handlers, "query.budget_factory", lambda **kw: {"remaining": kw["max_turns"]})
    monkeypatch.setitem(runtime_facade._handlers, "query.loop_factory", lambda **kw: kw["budget"])
    budget = runtime_facade.create_query_budget(max_turns=2)
    assert runtime_facade.create_query_loop(budget=budget) is budget
