"""HTTP API of code-ingest (spec: docs/specs/documents.md, Code archives; ADR 0013).

Stateless: an archive is read in memory, cut, answered, and nothing is kept.

Run with: uvicorn code_ingest.app:app --host 0.0.0.0 --port 5002
"""

from typing import Annotated

from fastapi import FastAPI, File, Form, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from code_ingest.archive import CutError
from code_ingest.cutting import CutOptions, cut_archive, known_languages
from code_ingest.patterns import IncludeRule


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class IncludeIn(_Strict):
    pattern: str = Field(min_length=1)
    language: str = Field(min_length=1)


class OptionsIn(_Strict):
    include: list[IncludeIn] = Field(min_length=1)
    exclude: list[str] = Field(default_factory=list)
    max_files: int = Field(gt=0)
    max_mb: int = Field(gt=0)


class FragmentOut(BaseModel):
    language: str
    path: str
    line_start: int
    line_end: int
    headings: list[str]
    text: str


class CutOut(BaseModel):
    fragments: list[FragmentOut]
    file_count: int
    error_count: int
    skipped_count: int


class HealthOut(BaseModel):
    status: str


app = FastAPI(title="code-ingest")


def _refused(message: str) -> JSONResponse:
    return JSONResponse(status_code=422, content={"error": message})


@app.get("/health")
def health() -> HealthOut:
    return HealthOut(status="ok")


@app.get("/v1/languages")
def languages() -> list[str]:
    return known_languages()


@app.post("/v1/cut", response_model=CutOut)
async def cut(
    archive: Annotated[UploadFile, File()], options: Annotated[str, Form()]
) -> CutOut | JSONResponse:
    try:
        parsed = OptionsIn.model_validate_json(options)
    except ValidationError as error:
        return _refused(f"Invalid options: {error.errors()[0]['msg']}")
    data = await archive.read()
    cut_options = CutOptions(
        include=[IncludeRule(rule.pattern, rule.language) for rule in parsed.include],
        exclude=parsed.exclude,
        max_files=parsed.max_files,
        max_mb=parsed.max_mb,
    )
    try:
        result = await run_in_threadpool(cut_archive, data, cut_options)
    except CutError as error:
        return _refused(error.message)
    return CutOut(
        fragments=[
            FragmentOut(
                language=fragment.language,
                path=fragment.path,
                line_start=fragment.line_start,
                line_end=fragment.line_end,
                headings=list(fragment.headings),
                text=fragment.text,
            )
            for fragment in result.fragments
        ],
        file_count=result.file_count,
        error_count=result.error_count,
        skipped_count=result.skipped_count,
    )
