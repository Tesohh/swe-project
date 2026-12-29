"""The audio gate: decides what happens with a song after its download."""

from typing import NamedTuple

NOT_MUSIC = "This does not sound like music"


class Verdict(NamedTuple):
    """The next state of a downloading entry. reject_reason is the text for the guest, only for rejected."""

    state: str
    reject_reason: str | None = None


def audio_gate(song: dict) -> Verdict:
    """Verdict for a downloaded song, from its tagger result."""
    result = song["tagger_result"]
    if result is None:
        return Verdict("requested")  # the host decides with temp_accept
    if result["quality"] == "good":
        return Verdict("queued")
    return Verdict("rejected", NOT_MUSIC)
