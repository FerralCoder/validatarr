"""Tests for validatarr.engine.track_rules.

Every nuance here traces to a specific decision in
docs/design/media-pass-features.md section 2 — see each test's comment.
"""

from __future__ import annotations

from validatarr.engine.track_rules import (
    AudioTrack,
    SubtitleTrack,
    TrackRulesConfig,
    decide_audio_tracks,
    decide_subtitle_tracks,
)

# --- audio: basic language filtering ---------------------------------------


def test_keeps_english_drops_foreign() -> None:
    tracks = [
        AudioTrack(index=1, codec_name="ac3", channels=6, language="eng"),
        AudioTrack(index=2, codec_name="ac3", channels=6, language="fra"),
    ]
    decision = decide_audio_tracks(tracks)
    assert decision.keep == [1]
    assert decision.drop == [2]
    assert decision.default_index == 1
    assert decision.foreign_original_flagged is False


def test_untagged_language_counts_as_keep_candidate() -> None:
    tracks = [AudioTrack(index=1, codec_name="truehd", channels=8, language="und")]
    decision = decide_audio_tracks(tracks)
    assert decision.keep == [1]
    assert decision.foreign_original_flagged is False


def test_keeps_only_the_best_ranked_among_matching_language() -> None:
    # Standing rule: keep only the single best track per file, not every
    # track in a kept language.
    tracks = [
        AudioTrack(index=1, codec_name="ac3", channels=6, language="eng"),
        AudioTrack(index=2, codec_name="truehd", channels=8, language="eng"),
        AudioTrack(index=3, codec_name="aac", channels=2, language="eng"),
    ]
    decision = decide_audio_tracks(tracks)
    assert decision.keep == [2]  # TrueHD 7.1 outranks AC3 5.1 and AAC 2.0
    assert sorted(decision.drop) == [1, 3]
    assert decision.default_index == 2


# --- audio: commentary inherits the general keep-list ----------------------


def test_commentary_dropped_if_language_not_in_keep_list() -> None:
    tracks = [
        AudioTrack(index=1, codec_name="ac3", channels=6, language="eng"),
        AudioTrack(
            index=2, codec_name="ac3", channels=2, language="jpn", is_comment=True
        ),
    ]
    decision = decide_audio_tracks(tracks)
    assert decision.keep == [1]
    assert decision.drop == [2]


def test_commentary_inherits_widened_keep_list_not_fixed_to_english() -> None:
    # Decided explicitly: commentary follows whatever the configured
    # keep-list says, not a hardcoded English-only override — a
    # deliberate behavior change from the original project's rule.
    config = TrackRulesConfig(keep_languages=["eng", "und", "fra"])
    tracks = [
        AudioTrack(index=1, codec_name="ac3", channels=6, language="eng"),
        AudioTrack(
            index=2, codec_name="ac3", channels=2, language="fra", is_comment=True
        ),
    ]
    decision = decide_audio_tracks(tracks, config)
    assert 1 in decision.keep
    assert 2 in decision.keep  # kept now that "fra" is in the widened list
    assert decision.drop == []


def test_commentary_detected_by_title_text_not_only_disposition_flag() -> None:
    tracks = [
        AudioTrack(index=1, codec_name="ac3", channels=6, language="eng"),
        AudioTrack(
            index=2,
            codec_name="ac3",
            channels=2,
            language="jpn",
            title="Director Commentary",
            is_comment=False,  # flag not set; title text alone should be enough
        ),
    ]
    decision = decide_audio_tracks(tracks)
    assert decision.drop == [2]  # jpn commentary, not in default keep-list


# --- audio: accessibility tracks -------------------------------------------


def test_audio_description_dropped_by_default_any_language() -> None:
    tracks = [
        AudioTrack(index=1, codec_name="ac3", channels=6, language="eng"),
        AudioTrack(
            index=2,
            codec_name="aac",
            channels=2,
            language="eng",
            is_visual_impaired=True,
        ),
    ]
    decision = decide_audio_tracks(tracks)
    assert decision.drop == [2]


def test_audio_description_kept_when_opted_in() -> None:
    config = TrackRulesConfig(keep_accessibility_tracks=True)
    tracks = [
        AudioTrack(index=1, codec_name="ac3", channels=6, language="eng"),
        AudioTrack(
            index=2,
            codec_name="aac",
            channels=2,
            language="eng",
            is_visual_impaired=True,
        ),
    ]
    decision = decide_audio_tracks(tracks, config)
    assert 2 in decision.keep


def test_isolated_score_detected_by_title_text() -> None:
    tracks = [
        AudioTrack(index=1, codec_name="ac3", channels=6, language="eng"),
        AudioTrack(
            index=2,
            codec_name="flac",
            channels=2,
            language="zxx",
            title="Isolated Score",
        ),
    ]
    decision = decide_audio_tracks(tracks)
    assert decision.drop == [2]


# --- audio: foreign-original protection and auto-flagging ------------------


def test_protected_title_keeps_real_foreign_audio_unflagged() -> None:
    tracks = [
        AudioTrack(index=1, codec_name="dts", channels=6, language="hin"),
        AudioTrack(
            index=2,
            codec_name="ac3",
            channels=2,
            language="eng",
            is_comment=True,
        ),
    ]
    decision = decide_audio_tracks(tracks, protected=True)
    # The Hindi main track is kept because it's protected; the English
    # commentary is kept independently, on its own ordinary merit (it
    # matches the default keep-list) — both legitimately survive.
    assert sorted(decision.keep) == [1, 2]
    assert decision.drop == []
    assert decision.default_index == 1  # the protected ordinary track
    assert decision.foreign_original_flagged is False  # already-reviewed title


def test_unprotected_foreign_only_file_is_auto_detected_and_flagged() -> None:
    # Not on the protected list, but the only ordinary audio is foreign —
    # auto-detected rather than silently dropped to nothing, and flagged
    # for the standing report so a human can confirm it's not a wrong tag.
    tracks = [AudioTrack(index=1, codec_name="dts", channels=6, language="deu")]
    decision = decide_audio_tracks(tracks, protected=False)
    assert decision.keep == [1]  # never "would remove ALL audio"
    assert decision.foreign_original_flagged is True


def test_never_drops_every_audio_track() -> None:
    # The original tooling's explicit danger case: a file with only one
    # audio track that doesn't match anything must still keep that one
    # track, not end up with zero audio.
    tracks = [AudioTrack(index=5, codec_name="mp3", channels=2, language="kor")]
    decision = decide_audio_tracks(tracks)
    assert decision.keep == [5]
    assert decision.drop == []


# --- subtitles --------------------------------------------------------------


def test_subtitle_keeps_first_non_sdh_english_drops_rest() -> None:
    tracks = [
        SubtitleTrack(index=1, codec_name="subrip", language="eng", is_hearing_impaired=True),
        SubtitleTrack(index=2, codec_name="subrip", language="eng"),
        SubtitleTrack(index=3, codec_name="subrip", language="fra"),
    ]
    decision = decide_subtitle_tracks(tracks)
    assert decision.keep == [2]
    assert sorted(decision.drop) == [1, 3]
    assert decision.default_index == 2


def test_subtitle_first_means_lowest_index_among_candidates() -> None:
    tracks = [
        SubtitleTrack(index=7, codec_name="subrip", language="eng"),
        SubtitleTrack(index=3, codec_name="subrip", language="eng"),
    ]
    decision = decide_subtitle_tracks(tracks)
    assert decision.keep == [3]
    assert decision.default_index == 3


def test_subtitle_no_candidates_drops_everything() -> None:
    tracks = [SubtitleTrack(index=1, codec_name="subrip", language="fra")]
    decision = decide_subtitle_tracks(tracks)
    assert decision.keep == []
    assert decision.drop == [1]
    assert decision.default_index is None


def test_subtitle_unknown_codec_drops_all_tracks_on_the_file() -> None:
    tracks = [
        SubtitleTrack(index=1, codec_name="unknown", language="eng"),
        SubtitleTrack(index=2, codec_name="subrip", language="eng"),
    ]
    decision = decide_subtitle_tracks(tracks)
    assert decision.keep == []
    assert sorted(decision.drop) == [1, 2]


def test_subtitle_widened_keep_list_applies_same_as_audio() -> None:
    config = TrackRulesConfig(keep_languages=["eng", "und", "spa"])
    tracks = [
        SubtitleTrack(index=1, codec_name="subrip", language="spa"),
    ]
    decision = decide_subtitle_tracks(tracks, config)
    assert decision.keep == [1]
