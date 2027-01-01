"""Placeholders a customer's template asks for (specs/58-template-placeholder-analysis.md)."""

from masterba.calibration.placeholders.classify import (
    classify_by_code,
    counts_of,
    validate_classification,
)
from masterba.calibration.placeholders.models import (
    Classification,
    PlaceholderCandidate,
    PlaceholderClass,
    PlaceholderKind,
    PlaceholderReport,
    Signal,
    TokenUse,
)
from masterba.calibration.placeholders.report import (
    analyze_template,
    report_markdown,
    write_report,
)

__all__ = [
    "Classification",
    "PlaceholderCandidate",
    "PlaceholderClass",
    "PlaceholderKind",
    "PlaceholderReport",
    "Signal",
    "TokenUse",
    "analyze_template",
    "classify_by_code",
    "counts_of",
    "report_markdown",
    "validate_classification",
    "write_report",
]
