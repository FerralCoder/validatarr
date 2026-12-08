"""Track-selection rule engine: which audio/subtitle streams to keep.

See docs/design/media-pass-features.md section 2 for every decision this
follows. The config (language keep-list, audio-priority ranking,
subtitle policy) is fully user-overridable; the built-in defaults below
are the original project's own rules, not invented ones.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pydantic import BaseModel, Field

# --- probed-stream inputs (a thin view of what ffprobe reports) -----------


@dataclass
class AudioTrack:
    index: int
    codec_name: str
    language: str = "und"
    channels: int = 2
    title: str = ""
    is_comment: bool = False
    is_visual_impaired: bool = False  # audio-description flag
    is_original: bool = False


@dataclass
class SubtitleTrack:
    index: int
    codec_name: str
    language: str = "und"
    title: str = ""
    is_hearing_impaired: bool = False  # SDH flag


# --- configuration (fully user-overridable) --------------------------------

# Ranked best-first. Approximated by (codec_name, channel_count) since
# ffprobe doesn't always distinguish e.g. plain DTS from DTS-HD MA by
# codec_name alone — a known simplification, not a safety-critical value
# (unlike the fixed thresholds in docs/design/media-pass-features.md
# section 4), so it's fine to refine later without redesigning anything.
DEFAULT_AUDIO_PRIORITY: tuple[tuple[str, int], ...] = (
    ("truehd", 8),
    ("truehd", 6),
    ("dts", 8),
    ("dts", 6),
    ("eac3", 6),
    ("dts", 4),
    ("dts", 2),
    ("ac3", 6),
    ("aac", 6),
    ("flac", 2),
    ("flac", 1),
    ("ac3", 4),
    ("dts", 1),
    ("eac3", 2),
    ("ac3", 2),
    ("aac", 2),
    ("ac3", 1),
)

DEFAULT_KEEP_LANGUAGES: tuple[str, ...] = ("eng", "und", "zxx", "mis", "mul")


class TrackRulesConfig(BaseModel):
    keep_languages: list[str] = Field(
        default_factory=lambda: list(DEFAULT_KEEP_LANGUAGES)
    )
    audio_priority: list[tuple[str, int]] = Field(
        default_factory=lambda: list(DEFAULT_AUDIO_PRIORITY)
    )
    # Opt-in toggle to KEEP audio-description/isolated-score tracks
    # instead of the default of always dropping them — decided in
    # media-pass-features.md section 2.
    keep_accessibility_tracks: bool = False


# --- decisions --------------------------------------------------------------


@dataclass
class AudioDecision:
    keep: list[int] = field(default_factory=list)
    drop: list[int] = field(default_factory=list)
    default_index: int | None = None
    # True when no ordinary track matched the keep-language filter and
    # this wasn't an already-reviewed protected title — i.e. a
    # newly-discovered foreign original, worth surfacing in the standing
    # report (media-pass-features.md section 2's auto-flagging feature).
    foreign_original_flagged: bool = False


@dataclass
class SubtitleDecision:
    keep: list[int] = field(default_factory=list)
    drop: list[int] = field(default_factory=list)
    default_index: int | None = None


def _is_commentary(track: AudioTrack) -> bool:
    return track.is_comment or "comment" in track.title.lower()


def _is_extra(track: AudioTrack) -> bool:
    """Audio-description / isolated-score — always dropped by default,
    any language, unless the commentary check already claimed it or the
    accessibility opt-in is on.
    """
    if _is_commentary(track):
        return False
    text = track.title.lower()
    return track.is_visual_impaired or any(
        word in text for word in ("descript", "isolated", "score only", "music only")
    )


def _audio_rank(track: AudioTrack, priority: list[tuple[str, int]]) -> int:
    """Lower is better. Unmatched codec/channel combos rank last, not
    excluded — an unfamiliar track still needs an ordering, not a crash.
    """
    key = (track.codec_name.lower(), track.channels)
    try:
        return priority.index(key)
    except ValueError:
        return len(priority)


def decide_audio_tracks(
    tracks: list[AudioTrack],
    config: TrackRulesConfig | None = None,
    protected: bool = False,
) -> AudioDecision:
    """Decide which audio tracks to keep.

    `protected=True` means this title is on the user-maintained
    exception list (media-pass-features.md section 2) — its real audio
    is never stripped for being foreign. If no *explicitly* protected
    title's ordinary track matches the language filter either, that's
    auto-detected here too (so a newly-discovered foreign original never
    loses its only real audio track), but gets flagged for review rather
    than silently treated the same as an already-reviewed title.
    """
    config = config or TrackRulesConfig()
    decision = AudioDecision()

    extras = [t for t in tracks if _is_extra(t)]
    commentary = [t for t in tracks if not _is_extra(t) and _is_commentary(t)]
    ordinary = [t for t in tracks if t not in extras and t not in commentary]

    # Extras: dropped unless the accessibility opt-in is on.
    for t in extras:
        (decision.keep if config.keep_accessibility_tracks else decision.drop).append(
            t.index
        )

    # Commentary inherits the general keep-list (decided explicitly over
    # a fixed English-only override — section 2).
    for t in commentary:
        (decision.keep if t.language in config.keep_languages else decision.drop).append(
            t.index
        )

    # Ordinary audio: keep only the single best-ranked track among
    # whichever set applies — matching the standing rule of "keep only
    # the best track per file", not every track in a kept language.
    matching = [t for t in ordinary if t.language in config.keep_languages]
    has_match = bool(matching)

    if protected or not has_match:
        candidates = ordinary  # never strip the real (possibly foreign) audio
        if not protected and ordinary:
            decision.foreign_original_flagged = True
    else:
        candidates = matching

    if candidates:
        best = min(candidates, key=lambda t: _audio_rank(t, config.audio_priority))
        decision.default_index = best.index
        for t in ordinary:
            (decision.keep if t is best else decision.drop).append(t.index)
    # If there are no ordinary tracks at all, there's nothing to decide —
    # extras/commentary above already got their own keep/drop.

    return decision


def decide_subtitle_tracks(
    tracks: list[SubtitleTrack],
    config: TrackRulesConfig | None = None,
) -> SubtitleDecision:
    """First non-SDH track matching the keep-language filter is kept
    (and made default); everything else is dropped — including when the
    audio track was protected, since protection is about not losing the
    real *audio*, not about which subtitle language is kept.

    If any track's codec is reported as "unknown", every subtitle track
    on this file is dropped rather than guessed at — the safety default
    from media-pass-features.md section 2.
    """
    config = config or TrackRulesConfig()
    decision = SubtitleDecision()

    if any(t.codec_name.lower() == "unknown" for t in tracks):
        decision.drop = [t.index for t in tracks]
        return decision

    candidates = [
        t
        for t in tracks
        if t.language in config.keep_languages and not t.is_hearing_impaired
    ]
    kept = min(candidates, key=lambda t: t.index) if candidates else None

    for t in tracks:
        if t is kept:
            decision.keep.append(t.index)
        else:
            decision.drop.append(t.index)
    decision.default_index = kept.index if kept else None
    return decision
