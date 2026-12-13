"""How durations and import stages are written in the UI (spec: docs/specs/ui.md)."""

from factweave.application.progress import ImportProgress, ImportStage

_MINUTE = 60
_HOUR = 60 * _MINUTE


def format_duration(seconds: int) -> str:
    """`45 s`, `5 min 13 s`, `1 h 2 min`."""
    if seconds < _MINUTE:
        return f"{seconds} s"
    if seconds < _HOUR:
        return f"{seconds // _MINUTE} min {seconds % _MINUTE} s"
    return f"{seconds // _HOUR} h {seconds % _HOUR // _MINUTE} min"


def format_progress(progress: ImportProgress) -> str:
    elapsed = format_duration(progress.elapsed_seconds)
    if progress.stage is ImportStage.WAITING:
        if progress.queue_position is None:
            return f"waiting · {elapsed}"
        return f"waiting (position {progress.queue_position}) · {elapsed}"
    if progress.stage is ImportStage.CONVERTING:
        return f"converting · {elapsed}"
    return progress.stage.value
