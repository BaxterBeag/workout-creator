"""
Tests for web/parser.py — covers canonical format, phrasing variations,
edge cases, and security rejections.
"""
import pytest
import sys
from pathlib import Path

# Ensure project root is on the path so interval_workout can be imported
sys.path.insert(0, str(Path(__file__).parent.parent))

from web.parser import parse_workout_prompt, ParseError, _normalize

# ---------------------------------------------------------------------------
# Gold-standard (canonical) input
# ---------------------------------------------------------------------------
GOLD = (
    "15mins easy warm up"
    " // "
    "5mins@4:45(2mins), 4x1min@4:25(1min jog after each)"
    " // "
    "15mins easy cool down"
)


def test_gold_standard_parses():
    session = parse_workout_prompt(GOLD, "Test")
    assert session.warmup_secs == 15 * 60
    assert session.cooldown_secs == 15 * 60
    assert len(session.sets) == 2


# ---------------------------------------------------------------------------
# Minute-unit variations
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("variant", [
    "15min easy warm up // 5min@4:45(2min), 4x1min@4:25(1min jog after each) // 15min easy cool down",
    "15minute easy warm up // 5minutes@4:45(2minutes), 4x1minute@4:25(1minute jog after each) // 15minutes easy cool down",
    "15 mins easy warm up // 5 mins@4:45(2 mins), 4x1min@4:25(1min jog after each) // 15 mins easy cool down",
])
def test_minute_variants(variant):
    session = parse_workout_prompt(variant)
    assert session.warmup_secs == 15 * 60
    assert session.cooldown_secs == 15 * 60


# ---------------------------------------------------------------------------
# Warmup / cooldown phrasing variations
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("variant", [
    "15mins warmup // 5mins@4:45 // 15mins cooldown",
    "15mins warm-up // 5mins@4:45 // 15mins cool-down",
    "15mins warm up // 5mins@4:45 // 15mins cool down",
    "15mins easy warmup // 5mins@4:45 // 15mins easy cooldown",
    "15mins easy warm-up // 5mins@4:45 // 15mins easy cool-down",
])
def test_warmup_cooldown_variants(variant):
    session = parse_workout_prompt(variant)
    assert session.warmup_secs == 15 * 60
    assert session.cooldown_secs == 15 * 60


# ---------------------------------------------------------------------------
# "@" / "at" pace notation
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("variant", [
    "15min easy warm up // 5min @ 4:45(2min) // 15min easy cool down",
    "15min easy warm up // 5min at 4:45(2min) // 15min easy cool down",
])
def test_pace_notation_variants(variant):
    session = parse_workout_prompt(variant)
    assert len(session.sets) == 1


# ---------------------------------------------------------------------------
# Repeat-group "x" spacing
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("variant", [
    "15min easy warm up // 4 x 1min@4:25(1min) // 15min easy cool down",
    "15min easy warm up // 4X1min@4:25(1min) // 15min easy cool down",
    "15min easy warm up // 4 X 1min@4:25(1min) // 15min easy cool down",
])
def test_repeat_x_spacing(variant):
    session = parse_workout_prompt(variant)
    assert session.sets[0].reps == 4


# ---------------------------------------------------------------------------
# Section-separator spacing
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("variant", [
    "15min easy warm up//5min@4:45//15min easy cool down",
    "15min easy warm up //5min@4:45// 15min easy cool down",
])
def test_separator_spacing(variant):
    session = parse_workout_prompt(variant)
    assert session.warmup_secs == 15 * 60


# ---------------------------------------------------------------------------
# Spaces inside parentheses
# ---------------------------------------------------------------------------
def test_continuous_pace():
    """(continuous) means no recovery — treated as a plain interval."""
    session = parse_workout_prompt(
        "20mins easy warm up//25mins@4:45(continuous)//15mins easy cool down"
    )
    assert session.warmup_secs == 20 * 60
    assert session.cooldown_secs == 15 * 60
    assert len(session.sets) == 1
    assert len(session.sets[0].steps) == 1  # no recovery step


def test_continuous_pace_variant():
    session = parse_workout_prompt(
        "20mins easy warm up // 25mins@4:45(continuous pace) // 15mins easy cool down"
    )
    assert len(session.sets[0].steps) == 1


    s = "15min easy warm up // 5min@4:45( 2min ) // 15min easy cool down"
    session = parse_workout_prompt(s)
    assert len(session.sets) == 1


# ---------------------------------------------------------------------------
# _normalize() unit tests
# ---------------------------------------------------------------------------
def test_normalize_minutes():
    assert "5min" in _normalize("5minutes")
    assert "5min" in _normalize("5minute")
    assert "5min" in _normalize("5mins")


def test_normalize_warmup():
    assert "warm up" in _normalize("warmup")
    assert "warm up" in _normalize("warm-up")


def test_normalize_cooldown():
    assert "cool down" in _normalize("cooldown")
    assert "cool down" in _normalize("cool-down")


def test_normalize_at():
    assert "@" in _normalize("5min at 4:45")
    result = _normalize("5min @ 4:45")
    assert " " not in result.split("@")[1][:1]  # no space after @


def test_normalize_repeat():
    assert "4x1" in _normalize("4 x 1min")
    assert "4x1" in _normalize("4 X 1min")


# ---------------------------------------------------------------------------
# Valid workout structure (full session like the gold standard)
# ---------------------------------------------------------------------------
def test_full_complex_session():
    prompt = (
        "15min easy warm up"
        " // "
        "5min@4:45(2min), 4x1min@4:25(1min jog after each), "
        "5min@4:45(2min), 4x1min@4:25(1min jog after each), 5min@4:45"
        " // "
        "15min easy cool down"
    )
    session = parse_workout_prompt(prompt, "Tuesday Intervals")
    assert session.name == "Tuesday Intervals"
    assert len(session.sets) == 5
    assert session.sets[1].reps == 4
    assert session.sets[3].reps == 4



# ---------------------------------------------------------------------------
# Seconds-based intervals and descriptive text
# ---------------------------------------------------------------------------
def test_seconds_interval_no_pace():
    """7x40sec hills HARD (jog down recovery) — sec unit, no pace, descriptive text ignored.
    '(jog down recovery)' has no digits so no recovery step is created."""
    session = parse_workout_prompt(
        "15mins easy warm up // 7x40sec hills HARD (jog down recovery) // 15mins easy cool down"
    )
    assert len(session.sets) == 1
    s = session.sets[0]
    assert s.reps == 7
    assert s.steps[0].duration_secs == 40
    assert s.steps[0].target is None
    assert len(s.steps) == 1  # no numeric recovery duration given


def test_seconds_interval_with_pace():
    """3x30sec@4:00(30sec) — sec unit with pace target."""
    session = parse_workout_prompt(
        "10mins easy warm up // 3x30sec@4:00(30sec) // 10mins easy cool down"
    )
    s = session.sets[0]
    assert s.reps == 3
    assert s.steps[0].duration_secs == 30
    assert s.steps[0].target is not None
    assert s.steps[1].duration_secs == 30


def test_mixed_min_and_sec_blocks():
    """3x5min@4:35(2min) followed by 7x40sec hills HARD (jog down recovery)."""
    prompt = (
        "15mins easy warm up"
        " // "
        "3x5mins@4:35(2mins), then 7x40sec hills HARD (jog down recovery)"
        " // "
        "15mins easy cool down"
    )
    session = parse_workout_prompt(prompt)
    assert len(session.sets) == 2

    tempo = session.sets[0]
    assert tempo.reps == 3
    assert tempo.steps[0].duration_secs == 5 * 60
    assert tempo.steps[1].duration_secs == 2 * 60

    hills = session.sets[1]
    assert hills.reps == 7
    assert hills.steps[0].duration_secs == 40
    assert hills.steps[0].target is None


def test_then_connector_stripped():
    """'then' between blocks should not cause a parse error."""
    session = parse_workout_prompt(
        "10mins easy warm up // 2x5min@4:35(2min), then 3x1min@4:00(1min) // 10mins easy cool down"
    )
    assert len(session.sets) == 2


def test_descriptive_text_in_block_ignored():
    """Descriptive words inside a block are silently ignored."""
    session = parse_workout_prompt(
        "10mins easy warm up // 5x1min@4:25 FAST effort (1min easy jog) // 10mins easy cool down"
    )
    s = session.sets[0]
    assert s.reps == 5
    assert s.steps[0].duration_secs == 60
def test_empty_input():
    with pytest.raises(ParseError, match="empty"):
        parse_workout_prompt("")


def test_missing_sections():
    with pytest.raises(ParseError, match="section"):
        parse_workout_prompt("5min@4:45")


def test_too_many_sections():
    with pytest.raises(ParseError, match="section"):
        parse_workout_prompt("a // b // c // d")


def test_bad_warmup():
    with pytest.raises(ParseError, match="warmup"):
        parse_workout_prompt("garbage // 5min@4:45 // 15min easy cool down")


def test_bad_cooldown():
    with pytest.raises(ParseError, match="cooldown"):
        parse_workout_prompt("15min easy warm up // 5min@4:45 // garbage")


def test_bad_block():
    with pytest.raises(ParseError):
        parse_workout_prompt("15min easy warm up // notablock // 15min easy cool down")


# ---------------------------------------------------------------------------
# Error cases — value ranges
# ---------------------------------------------------------------------------
def test_pace_too_fast():
    with pytest.raises(ParseError, match="fast"):
        parse_workout_prompt("15min easy warm up // 5min@1:30(2min) // 15min easy cool down")


def test_pace_too_slow():
    with pytest.raises(ParseError, match="slow"):
        parse_workout_prompt("15min easy warm up // 5min@31:00(2min) // 15min easy cool down")


def test_duration_too_long():
    with pytest.raises(ParseError, match="exceeds"):
        parse_workout_prompt("15min easy warm up // 99min@4:45 // 15min easy cool down")


def test_reps_too_many():
    with pytest.raises(ParseError, match="Repetitions"):
        parse_workout_prompt("15min easy warm up // 25x1min@4:25(1min) // 15min easy cool down")


# ---------------------------------------------------------------------------
# Security — input length
# ---------------------------------------------------------------------------
def test_input_too_long():
    with pytest.raises(ParseError, match="too long"):
        parse_workout_prompt("a" * 601)


# ---------------------------------------------------------------------------
# Security — character allowlist
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("bad_char", [
    "15min easy warm up // 5min@4:45 // 15min <script>",
    "15min easy warm up // 5min@4:45 // 15min; DROP TABLE",
    "15min easy warm up // 5min@4:45 // 15min cool down\x00",
    "15min easy warm up // 5min@4:45 // 15min cool down\n",
])
def test_disallowed_characters(bad_char):
    with pytest.raises(ParseError, match="unexpected characters"):
        parse_workout_prompt(bad_char)
