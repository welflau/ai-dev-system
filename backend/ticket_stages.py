"""Dynamic SOP stage names share these suffixes; ticket and requirement terminal states are separate."""
_RUNNING = "_in_progress"


def stage_is_running(status: str) -> bool:
    return status.endswith(_RUNNING)


def stage_is_ready(status: str) -> bool:
    return status.endswith("_ready")


def stage_is_complete(status: str) -> bool:
    return status.endswith(("_passed", "_done"))


def stage_is_failed(status: str) -> bool:
    return status.endswith(("_failed", "_rejected"))


def running_stage_id(status: str) -> str | None:
    return status.removesuffix(_RUNNING) if stage_is_running(status) else None
