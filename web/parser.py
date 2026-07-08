"""
Parses a structured workout prompt string into an IntervalSession.

FORMAT:
    <warmup> // block1, block2, ... // <cooldown>

BLOCK TYPES:
    Xmin@PACE(Ymin)          — single interval + recovery
    NxXmin@PACE(Ymin...)     — repeat group (N reps)
    Xmin@PACE                — single interval, no recovery
    NxXsec                   — repeat group using seconds, no pace target
    Descriptive text within a block (e.g. "hills HARD", "jog down recovery")
    is silently ignored — only the numeric structural tokens are used.

EXAMPLES:
    15mins easy warm up // 5mins@4:45(2mins), 4x1min@4:25(1min jog after each) // 15mins easy cool down
    15mins easy warm up // 3x5mins@4:35(2mins), then 7x40sec hills HARD (jog down recovery) // 15mins easy cool down

SECURITY NOTES:
    - Input length is capped at MAX_INPUT_LEN before any processing.
    - A strict character allowlist is enforced before regex matching.
      Only digits, spaces, and the punctuation required by the format
      are accepted; anything else is rejected with a clear error.
    - All regex patterns are written to be linear — no nested
      quantifiers, no ambiguous alternation — to prevent ReDoS.
    - All parsed numeric values are validated against human-possible
      ranges before being passed to the workout builder.
    - No eval() or exec() is used anywhere in this module.

    NOTE FOR FUTURE MAINTAINERS:
    If this parser is ever replaced or augmented with an LLM (e.g. the
    Claude API), user-supplied input MUST be passed as data, not
    interpolated into the system prompt string.  Use structured tool-
    call schemas or clearly delimited XML sections — never:
        f"Parse this: {user_input}"
    Doing so opens the door to prompt injection attacks where a user
    can override the system prompt or exfiltrate context.
"""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from interval_workout import IntervalSession, SetDef, StepDef, pace_target  # noqa: E402

# ---------------------------------------------------------------------------
# Security limits
# ---------------------------------------------------------------------------
MAX_INPUT_LEN = 600        # characters — bumped slightly to allow descriptive text
MAX_STEP_DURATION_MINS = 60
MAX_REPS = 20
MIN_PACE_TOTAL_SECS = 120  # 2:00/km — faster than any human
MAX_PACE_TOTAL_SECS = 1800 # 30:00/km — slower than walking, likely a typo

# Allowlist: digits, letters, format punctuation, and hyphen (for warm-up / cool-down).
# Uses [ \t] (not \s) so newlines and other control chars are rejected.
# Everything else is rejected before regex matching.
_ALLOWLIST_RE = re.compile(r'^[\d \t@:.,x()/a-zA-Z\-]+$')

# ---------------------------------------------------------------------------
# Block-level patterns
#
# These patterns search for the numeric tokens within a block rather than
# anchoring to the full string.  This lets descriptive text (e.g. "hills HARD",
# "jog down recovery") appear anywhere in the block and be silently ignored.
#
# All patterns are non-overlapping linear regexes (no nested quantifiers).
# ---------------------------------------------------------------------------

# Duration token: "40sec" or "5min" — captures (value, unit)
_DURATION_TOKEN = re.compile(
    r'(\d{1,3})\s*(sec|min)',
    re.IGNORECASE,
)

# Repeat prefix:  "7x" (must appear before the duration token)
_REPEAT_PREFIX = re.compile(r'^(\d{1,2})\s*x\s*', re.IGNORECASE)

# Pace token: "@4:35" somewhere in the block
_PACE_TOKEN = re.compile(r'@(\d{1,2}:\d{2})')

# Recovery token: first duration inside parentheses — "(2min)" or "(40sec)"
_RECOVERY_TOKEN = re.compile(r'\((\d{1,3})\s*(sec|min)', re.IGNORECASE)

# Warmup / cooldown: flexible — "easy" optional, hyphen variants, minute/sec variants
_WARMUP_RE = re.compile(r'^(\d{1,3})\s*(min|sec)\s+(?:easy\s+)?warm', re.IGNORECASE)
_COOLDOWN_RE = re.compile(r'^(\d{1,3})\s*(min|sec)\s+(?:easy\s+)?cool', re.IGNORECASE)


class ParseError(ValueError):
    pass


# ---------------------------------------------------------------------------
# Normaliser — converts common phrasing variants to the canonical format
# before regex matching.  Keeps the patterns simple.
# ---------------------------------------------------------------------------
def _normalize(s: str) -> str:
    """
    Fold common user-input variations into the canonical gold-standard form.

    Canonical: 15mins easy warm up // 5mins@4:45(2mins), 4x1min@4:25(1min jog after each) // 15mins easy cool down
    """
    # 1. Collapse runs of whitespace (including newlines — they're stripped by
    #    the allowlist check anyway, but belt-and-suspenders here)
    s = re.sub(r'\s+', ' ', s).strip()

    # 2. Normalise section separator: allow extra spaces, missing spaces
    s = re.sub(r'\s*//\s*', ' // ', s)

    # 3. time unit variants → canonical single-char unit
    #    Handle seconds first (longest tokens first to avoid partial match)
    #    "seconds" / "second" / "secs" / "sec" → "sec"
    s = re.sub(r'seconds(?!\w)', 'sec', s, flags=re.IGNORECASE)
    s = re.sub(r'second(?!\w)', 'sec', s, flags=re.IGNORECASE)
    s = re.sub(r'secs(?!\w)', 'sec', s, flags=re.IGNORECASE)
    #    "minutes" / "minute" / "mins" / "min" → "min"
    s = re.sub(r'minutes(?!\w)', 'min', s, flags=re.IGNORECASE)
    s = re.sub(r'minute(?!\w)', 'min', s, flags=re.IGNORECASE)
    s = re.sub(r'mins(?!\w)', 'min', s, flags=re.IGNORECASE)

    # 3b. Strip transition words ("then", "and then") used between blocks
    s = re.sub(r',\s*(?:and\s+)?then\s+', ', ', s, flags=re.IGNORECASE)
    s = re.sub(r'(?:and\s+)?then\s+', '', s, flags=re.IGNORECASE)

    # 4. "warm-up" / "warmup" → "warm up"
    s = re.sub(r'\bwarm[\s\-]*up\b', 'warm up', s, flags=re.IGNORECASE)

    # 5. "cool-down" / "cooldown" → "cool down"
    s = re.sub(r'\bcool[\s\-]*down\b', 'cool down', s, flags=re.IGNORECASE)

    # 6. "5min at 4:45" → "5min@4:45"  (word "at" between duration and pace)
    #    Match: word-char run, whitespace, "at", whitespace, digit
    s = re.sub(r'(\w)\s+at\s+(\d)', r'\1@\2', s, flags=re.IGNORECASE)

    # 7. Spaces around "@": "5min @ 4:45" → "5min@4:45"
    s = re.sub(r'\s*@\s*', '@', s)

    # 8. Spaces in repeat notation: "4 x 1min" / "4 X 1min" → "4x1min"
    s = re.sub(r'(\d)\s*[xX]\s*(\d)', r'\1x\2', s)

    # 9. Spaces inside parentheses: "( 2min )" → "(2min)"
    s = re.sub(r'\(\s*', '(', s)
    s = re.sub(r'\s*\)', ')', s)

    # 10. "(continuous)" / "(continuous pace)" → remove entirely (means no recovery)
    s = re.sub(r'\(\s*continuous(?:\s+pace)?\s*\)', '', s, flags=re.IGNORECASE).strip()

    return s


# ---------------------------------------------------------------------------
# Validators
# ---------------------------------------------------------------------------
def _validate_pace(pace_str: str) -> str:
    """Raise ParseError if pace is not MM:SS or outside human range."""
    if not re.match(r'^\d{1,2}:\d{2}$', pace_str):
        raise ParseError(f"Invalid pace '{pace_str}'. Use MM:SS format, e.g. 4:35.")
    mins, secs = pace_str.split(':')
    total = int(mins) * 60 + int(secs)
    if total < MIN_PACE_TOTAL_SECS:
        raise ParseError(f"Pace {pace_str}/km is unrealistically fast (< 2:00/km).")
    if total > MAX_PACE_TOTAL_SECS:
        raise ParseError(f"Pace {pace_str}/km seems too slow (> 30:00/km). Check your input.")
    return pace_str


def _validate_duration(value: int, unit: str, label: str) -> int:
    """Return duration in seconds. unit is 'min' or 'sec'."""
    secs = value * 60 if unit.lower().startswith('m') else value
    if secs <= 0:
        raise ParseError(f"{label} duration must be greater than 0.")
    max_secs = MAX_STEP_DURATION_MINS * 60
    if secs > max_secs:
        raise ParseError(
            f"{label} duration {value}{unit} exceeds the {MAX_STEP_DURATION_MINS}min limit."
        )
    return secs


def _validate_reps(reps: int) -> int:
    if reps <= 0 or reps > MAX_REPS:
        raise ParseError(f"Repetitions must be between 1 and {MAX_REPS}, got {reps}.")
    return reps


# ---------------------------------------------------------------------------
# Block parsers
# ---------------------------------------------------------------------------
def _parse_block(raw: str) -> SetDef:
    """
    Parse one comma-separated block into a SetDef.

    Strategy: extract the numeric tokens we care about (repeat count, duration,
    pace, recovery) and ignore everything else.  This lets descriptive phrases
    like "hills HARD" or "jog down recovery" appear freely in the block.
    """
    block = raw.strip()

    # --- repeat count (optional) ------------------------------------------
    reps = 1
    rest = block
    rp = _REPEAT_PREFIX.match(rest)
    if rp:
        reps = _validate_reps(int(rp.group(1)))
        rest = rest[rp.end():]

    # --- interval duration ------------------------------------------------
    dm = _DURATION_TOKEN.search(rest)
    if not dm:
        raise ParseError(
            f"Could not find a duration in block: '{block}'. "
            "Expected e.g. '5min', '40sec'."
        )
    interval_secs = _validate_duration(int(dm.group(1)), dm.group(2), "Interval")

    # --- pace (optional) --------------------------------------------------
    pm = _PACE_TOKEN.search(rest)
    target = pace_target(_validate_pace(pm.group(1))) if pm else None

    # --- recovery (optional, inside parentheses) --------------------------
    rm = _RECOVERY_TOKEN.search(rest)
    if rm:
        recovery_secs = _validate_duration(int(rm.group(1)), rm.group(2), "Recovery")
        return SetDef(reps=reps, steps=[
            StepDef(interval_secs, "interval", target),
            StepDef(recovery_secs, "recovery", None),
        ])

    return SetDef(reps=reps, steps=[
        StepDef(interval_secs, "interval", target),
    ])


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------
def parse_workout_prompt(raw: str, workout_name: str = "My Workout") -> IntervalSession:
    """
    Parse a workout prompt string into an IntervalSession.

    Args:
        raw:          The raw prompt string from the user.
        workout_name: Name for the workout (validated separately).

    Returns:
        IntervalSession ready to be passed to build_workout().

    Raises:
        ParseError: With a user-friendly message on any validation failure.
    """
    # 1. Length check — before any other processing
    if len(raw) > MAX_INPUT_LEN:
        raise ParseError(
            f"Input too long ({len(raw)} chars). Maximum is {MAX_INPUT_LEN} characters."
        )

    stripped = raw.strip()
    if not stripped:
        raise ParseError("Workout prompt cannot be empty.")

    # 2. Character allowlist — reject anything outside the expected set.
    #    Run on `raw` (before strip) so embedded newlines / control chars are caught.
    if not _ALLOWLIST_RE.match(raw.strip()) or re.search(r'[\r\n\x00-\x08\x0b-\x1f\x7f]', raw):
        raise ParseError(
            "Input contains unexpected characters. "
            "Only letters, digits, spaces, and the following are allowed: @ : . , x ( ) / -"
        )
    # 3. Normalise phrasing variants before regex matching
    normalised = _normalize(stripped)

    # 4. Structure: expect exactly <warmup> // <main> // <cooldown>
    parts = [p.strip() for p in normalised.split('//')]
    if len(parts) != 3:
        raise ParseError(
            "Expected format: '<warmup> // <intervals> // <cooldown>'. "
            f"Found {len(parts)} section(s) separated by '//'."
        )

    warmup_raw, main_raw, cooldown_raw = parts

    # 5. Parse warmup
    wm = _WARMUP_RE.match(warmup_raw)
    if not wm:
        raise ParseError(
            f"Could not parse warmup: '{warmup_raw}'. Expected e.g. '15min easy warm up'."
        )
    warmup_secs = _validate_duration(int(wm.group(1)), wm.group(2), "Warmup")

    # 6. Parse cooldown
    cm = _COOLDOWN_RE.match(cooldown_raw)
    if not cm:
        raise ParseError(
            f"Could not parse cooldown: '{cooldown_raw}'. Expected e.g. '15min easy cool down'."
        )
    cooldown_secs = _validate_duration(int(cm.group(1)), cm.group(2), "Cooldown")

    # 7. Parse main blocks
    raw_blocks = [b.strip() for b in main_raw.split(',') if b.strip()]
    if not raw_blocks:
        raise ParseError("No interval blocks found between the '//' separators.")

    sets = [_parse_block(b) for b in raw_blocks]

    return IntervalSession(
        name=workout_name,
        warmup_secs=warmup_secs,
        cooldown_secs=cooldown_secs,
        sets=sets,
    )
