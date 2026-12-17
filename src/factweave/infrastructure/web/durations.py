"""How durations and import stages are written in the UI (spec: docs/specs/ui.md)."""

from factweave.application.progress import ImportProgress, ImportStage
from factweave.infrastructure.web.i18n import t

_MINUTE = 60
_HOUR = 60 * _MINUTE


def format_duration(seconds: int) -> str:
    """`45 s`, `5 min 13 s`, `1 h 2 min`."""
    if seconds < _MINUTE:
        return t("durations.seconds", seconds=seconds)
    if seconds < _HOUR:
        return t("durations.minutes", minutes=seconds // _MINUTE, seconds=seconds % _MINUTE)
    return t("durations.hours", hours=seconds // _HOUR, minutes=seconds % _HOUR // _MINUTE)


def format_progress(progress: ImportProgress) -> str:
    elapsed = format_duration(progress.elapsed_seconds)
    if progress.stage is ImportStage.WAITING:
        if progress.queue_position is None:
            return t("progress.waiting", elapsed=elapsed)
        return t("progress.waiting_position", position=progress.queue_position, elapsed=elapsed)
    if progress.stage is ImportStage.CONVERTING:
        return t("progress.converting", elapsed=elapsed)
    if progress.stage is ImportStage.CUTTING:
        return t("progress.cutting", elapsed=elapsed)
    return t(f"progress.{progress.stage.value}")
