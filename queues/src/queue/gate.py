"""The audio gate: decides what happens with a song after its download."""

from typing import NamedTuple

NOT_MUSIC = "This does not sound like music"
DOES_NOT_FIT = "This song does not fit this room"


class Verdict(NamedTuple):
    """The next state of a downloading entry. reject_reason is the text for the guest, only for rejected.
    by_gate is True if the gate rejected a downloaded song, so the host can accept it. It is False for a failed download.
    """

    state: str
    reject_reason: str | None = None
    by_gate: bool = False


def audio_gate(song: dict) -> Verdict:
    """Verdict for a downloaded song, from its tagger result."""
    result = song["tagger_result"]
    if result is None:
        return Verdict("requested")  # the host decides with temp_accept
    if result["quality"] == "good":
        return Verdict("queued")
    return Verdict("rejected", NOT_MUSIC, by_gate=True)


def decision_gate(fits: bool | None) -> Verdict:
    """Verdict for a song that passed audio_gate, from the answer of the decision model. None is no answer, and never blocks a song."""
    if fits is False:
        return Verdict("rejected", DOES_NOT_FIT, by_gate=True)
    return Verdict("queued")
