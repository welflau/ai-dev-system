"""Adapt the production routing and ContextVars to the application model contract."""
from contextlib import contextmanager

from llm.calls import AuditIdentity, ModelHost


def build_model_host(*, default, effective, context, set_call, set_skill):
    fields = ("ticket_id", "requirement_id", "project_id", "agent_type", "action", "turn_id", "session_id")

    def identity():
        ctx = context()
        return AuditIdentity(ctx.project_id, ctx.ticket_id, ctx.agent_type)

    @contextmanager
    def call_scope(**values):
        ctx = context()
        previous = {name: getattr(ctx, name) for name in fields}
        set_call(**values)
        try:
            yield
        finally:
            # Restoring an outer call must not clear its live stream as a new call would.
            for name, value in previous.items():
                setattr(ctx, name, value)

    @contextmanager
    def skill_scope(**options):
        ctx = context()
        previous = ctx.skill_io
        set_skill(**options)
        try:
            yield
        finally:
            ctx.skill_io = previous

    return ModelHost(default, effective, identity, call_scope, skill_scope)
