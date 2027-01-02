"""Sensitive-data guardrails (spec 30): detection, masking, scrubbing, retention, scans."""

from masterba.guard.detect import Finding, clean_terms, describe, find, has_secret, preview
from masterba.guard.injection import Injection, find_injections, hidden_text, scan_file, summary
from masterba.guard.mask import GuardedLLM, Masker, masker_for
from masterba.guard.retention import prune_transcripts, transcript_days
from masterba.guard.scrub import scrub
from masterba.guard.upload import UploadScan, scan_text, scan_upload
from masterba.trace_store import InvalidDocumentError


class SecretFoundError(InvalidDocumentError):
    """Text that would be stored or sent holds a secret."""


def refuse_secret(text: str, what: str) -> None:
    """Raise SecretFoundError when `text` holds a secret; the message names no value."""
    found = has_secret(text)
    if found is not None:
        raise SecretFoundError(
            f"{what} contains a secret ({describe(found)}); remove it and try again"
        )


class InjectionFoundError(InvalidDocumentError):
    """Text that would reach a model reads like instructions to it (spec 65)."""


def refuse_injection(findings: list[Injection], what: str, how: str) -> None:
    """Raise InjectionFoundError when there is a finding; `how` says how a person goes on."""
    if findings:
        raise InjectionFoundError(
            f"{what} holds text that reads like instructions to a model: {summary(findings)}. "
            f"Read it, then {how}"
        )


__all__ = [
    "Finding",
    "GuardedLLM",
    "Injection",
    "InjectionFoundError",
    "Masker",
    "SecretFoundError",
    "UploadScan",
    "clean_terms",
    "describe",
    "find",
    "find_injections",
    "has_secret",
    "hidden_text",
    "masker_for",
    "preview",
    "prune_transcripts",
    "refuse_injection",
    "refuse_secret",
    "scan_file",
    "scan_text",
    "scan_upload",
    "scrub",
    "summary",
    "transcript_days",
]
