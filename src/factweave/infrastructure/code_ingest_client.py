"""code-ingest client: cuts a code archive into fragments (ADR 0013; spec:
docs/specs/documents.md, Code archives)."""

import json

import httpx
from pydantic import BaseModel, ValidationError

from factweave.domain.documents import (
    ArchiveCounts,
    ArchiveCut,
    CodeLocation,
    CodeSources,
    ConversionFailedError,
    ConversionProgress,
    ConverterUnavailableError,
    DocumentFileName,
    Fragment,
)
from factweave.infrastructure.docling_serve import DEFAULT_TIMEOUT_MINUTES, TIMED_OUT_MESSAGE

CUT_PATH = "/v1/cut"


class _FragmentIn(BaseModel):
    language: str
    path: str
    line_start: int
    line_end: int
    headings: list[str]
    text: str


class _CutIn(BaseModel):
    fragments: list[_FragmentIn]
    file_count: int
    error_count: int
    skipped_count: int


class _Refusal(BaseModel):
    error: str


class CodeIngestCutter:
    def __init__(
        self,
        base_url: str,
        *,
        max_files: int,
        max_mb: int,
        timeout_minutes: int = DEFAULT_TIMEOUT_MINUTES,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._client = httpx.Client(
            base_url=base_url, timeout=timeout_minutes * 60, transport=transport
        )
        self._max_files = max_files
        self._max_mb = max_mb
        self._timeout_minutes = timeout_minutes

    def options(self, sources: CodeSources) -> dict[str, object]:
        """The options sent with an archive: the profile's sources and the limits."""
        return {
            "include": [
                {"pattern": rule.pattern, "language": rule.language} for rule in sources.include
            ],
            "exclude": list(sources.exclude),
            "max_files": self._max_files,
            "max_mb": self._max_mb,
        }

    def cut(
        self,
        file_name: DocumentFileName,
        content: bytes,
        sources: CodeSources,
        progress: ConversionProgress | None = None,
    ) -> ArchiveCut:
        if progress is not None:
            progress.converting()  # code-ingest answers once the archive is cut
        try:
            response = self._client.post(
                CUT_PATH,
                files={"archive": (file_name.value, content, "application/zip")},
                data={"options": json.dumps(self.options(sources))},
            )
        except httpx.TimeoutException as error:
            raise ConversionFailedError(
                TIMED_OUT_MESSAGE.format(minutes=self._timeout_minutes)
            ) from error
        except httpx.TransportError as error:
            raise ConverterUnavailableError from error
        if response.is_server_error:
            raise ConverterUnavailableError
        if response.status_code == httpx.codes.UNPROCESSABLE_ENTITY:
            raise ConversionFailedError(self._refusal(response))
        if response.is_client_error:
            raise ConversionFailedError(f"code-ingest answered {response.status_code}")
        try:
            result = _CutIn.model_validate_json(response.content)
        except ValidationError as error:
            raise ConverterUnavailableError from error
        return ArchiveCut(
            fragments=[
                Fragment(
                    position=position,
                    text=fragment.text,
                    headings=tuple(fragment.headings),
                    pages=(),
                    item_refs=(),
                    code=CodeLocation(
                        fragment.language, fragment.path, fragment.line_start, fragment.line_end
                    ),
                )
                for position, fragment in enumerate(result.fragments)
            ],
            counts=ArchiveCounts(result.file_count, result.error_count, result.skipped_count),
        )

    @staticmethod
    def _refusal(response: httpx.Response) -> str:
        try:
            return _Refusal.model_validate_json(response.content).error
        except ValidationError:
            return f"code-ingest answered {response.status_code}"
