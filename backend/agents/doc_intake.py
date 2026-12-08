"""Typed observations around the existing transactional document ingester."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from time import perf_counter
from typing import Callable

from ingest.runtime import ingest_new_document


@dataclass(frozen=True)
class IntakeStep:
    name: str
    duration_ms: float
    artifact_id: str | None = None


@dataclass(frozen=True)
class IntakeReport:
    filename: str
    status: str
    outcome: str
    artifact_id: str | None
    reason: str | None
    duration_ms: float
    steps: tuple[IntakeStep, ...]


def process_document(path: Path, *, data=None, embed=None, original_name=None,
                     progress: Callable[[str, str | None], None] | None = None,
                     override_near: bool = False) -> dict:
    """Keep all decisions in the ingester; record only phases it actually reaches."""
    started = perf_counter()
    phase_started = started
    phase_name = 'receive'
    steps: list[IntakeStep] = []

    def observed(phase: str, artifact_id: str | None = None) -> None:
        nonlocal phase_name, phase_started
        now = perf_counter()
        steps.append(IntakeStep(phase_name, round((now - phase_started) * 1000, 3), artifact_id))
        phase_name, phase_started = phase, now
        if progress:
            progress(phase, artifact_id)

    result = ingest_new_document(path, data=data, embed=embed, original_name=original_name,
                                 progress=observed, override_near=override_near)
    ended = perf_counter()
    steps.append(IntakeStep(phase_name, round((ended - phase_started) * 1000, 3), result.get('artifact_id')))
    outcome = result.get('outcome') or ('UNIQUE' if result['status'] == 'added' else
              'EXACT_DUPLICATE' if result['status'] == 'duplicate' and 'Exact PDF' in (result.get('reason') or '') else
              'NEAR_DUPLICATE' if result['status'] == 'duplicate' else 'REJECTED')
    report = IntakeReport(result['filename'], result['status'], outcome, result.get('artifact_id'),
                          result.get('reason'), round((ended - started) * 1000, 3), tuple(steps))
    return {**result, **{key: value for key, value in asdict(report).items() if key not in result}}
