import pytest

from factweave.application.progress import ImportProgress, ImportStage
from factweave.infrastructure.web.durations import format_duration, format_progress


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(0, "0 s"), (45, "45 s"), (60, "1 min 0 s"), (313, "5 min 13 s"), (3720, "1 h 2 min")],
)
def test_durations_are_written_for_a_reader(seconds: int, text: str) -> None:
    assert format_duration(seconds) == text


@pytest.mark.parametrize(
    ("progress", "text"),
    [
        (ImportProgress(ImportStage.SENDING, None, 3), "sending"),
        (ImportProgress(ImportStage.WAITING, 2, 12), "waiting (position 2) · 12 s"),
        (ImportProgress(ImportStage.WAITING, None, 12), "waiting · 12 s"),
        (ImportProgress(ImportStage.CONVERTING, None, 192), "converting · 3 min 12 s"),
        (ImportProgress(ImportStage.CUTTING, None, 4), "cutting · 4 s"),
        (ImportProgress(ImportStage.STORING, None, 1), "storing"),
    ],
)
def test_the_stage_of_an_import_is_written_with_its_elapsed_time(
    progress: ImportProgress, text: str
) -> None:
    assert format_progress(progress) == text
