"""Candidates found at the same place are one candidate (spec 58 section 4)."""

from dataclasses import dataclass, field

from masterba.calibration.placeholders.models import PlaceholderCandidate, Signal, cut


@dataclass
class _Found:
    location: str
    label: str
    sample: str
    context: str
    signals: list[Signal] = field(default_factory=list)


class Collector:
    """Candidates in the order first found; a second find at a location adds its signal."""

    def __init__(self) -> None:
        self._found: dict[str, _Found] = {}

    def __contains__(self, location: str) -> bool:
        return location in self._found

    def add(
        self, location: str, signal: Signal, *, label: str = "", sample: str = "", context: str = ""
    ) -> None:
        known = self._found.get(location)
        if known is None:
            self._found[location] = _Found(location, label, sample, context, [signal])
            return
        if signal not in known.signals:
            known.signals.append(signal)
        known.label = known.label or label
        known.sample = known.sample or sample

    def candidates(self) -> list[PlaceholderCandidate]:
        return [
            PlaceholderCandidate(
                id=f"C-{n:03d}",
                location=f.location,
                label=cut(f.label, 80),
                sample=cut(f.sample),
                signals=f.signals,
                context=cut(f.context, 120),
            )
            for n, f in enumerate(self._found.values(), start=1)
        ]
