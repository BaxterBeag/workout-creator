"""
Garmin interval workout creator.

Defines running interval sessions with specific pace targets and uploads
them to Garmin Connect, optionally scheduling to a calendar date.

Usage:
    python interval_workout.py

Edit the SESSIONS list below to define your workouts.
"""

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()

from garminconnect import Garmin
from garminconnect.workout import (
    ConditionType,
    ExecutableStep,
    RunningWorkout,
    StepType,
    TargetType,
    WorkoutSegment,
    create_cooldown_step,
    create_repeat_group,
    create_warmup_step,
)

# ---------------------------------------------------------------------------
# Pace target helper
# Converts a "M:SS" or "MM:SS" pace (min/km) to a speed target dict.
# A ±5 sec/km tolerance band is applied so the watch doesn't beep too aggressively.
# ---------------------------------------------------------------------------
def pace_target(pace_str: str, tolerance_secs: int = 5) -> dict:
    """
    Build a Garmin pace target from a pace string like "4:35" (min:sec per km).

    Garmin's pace.zone type uses m/s values where:
      targetValueOne = fast end (higher m/s, lower pace)
      targetValueTwo = slow end (lower m/s, higher pace)

    Args:
        pace_str:       Pace in "M:SS" or "MM:SS" format (per km).
        tolerance_secs: ±tolerance band in seconds/km (default ±5 sec).
    """
    parts = pace_str.strip().split(":")
    total_secs = int(parts[0]) * 60 + int(parts[1])
    fast = 1000.0 / (total_secs - tolerance_secs)  # faster bound (higher m/s)
    slow = 1000.0 / (total_secs + tolerance_secs)  # slower bound (lower m/s)
    return {
        "workoutTargetTypeId": 6,
        "workoutTargetTypeKey": "pace.zone",
        "displayOrder": 6,
        "targetValueOne": round(fast, 7),
        "targetValueTwo": round(slow, 7),
    }


OPEN_TARGET = {
    "workoutTargetTypeId": TargetType.NO_TARGET,
    "workoutTargetTypeKey": "no.target",
    "displayOrder": 1,
}


# ---------------------------------------------------------------------------
# Session data model
#
# StepDef   – a single step inside a set (interval or recovery)
# SetDef    – one full set with N repetitions
# IntervalSession – the full workout
# ---------------------------------------------------------------------------
@dataclass
class StepDef:
    duration_secs: int
    step_kind: str          # "interval" or "recovery"
    target: dict | None = None   # None → open/no target


@dataclass
class SetDef:
    steps: list[StepDef]
    reps: int = 1           # how many times to repeat this set


@dataclass
class IntervalSession:
    name: str
    warmup_secs: int
    cooldown_secs: int
    sets: list[SetDef]
    description: str = ""
    schedule: str | None = None   # "YYYY-MM-DD" or None

    @property
    def estimated_duration_secs(self) -> int:
        total = self.warmup_secs + self.cooldown_secs
        for s in self.sets:
            total += s.reps * sum(step.duration_secs for step in s.steps)
        return total


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------
SESSIONS: list[IntervalSession] = [
    # ------------------------------------------------------------------
    # 15min warmup
    # 5min@4:45 / 2min jog
    # 4×(1min@4:25 + 1min jog)
    # 5min@4:45 / 2min jog
    # 4×(1min@4:25 + 1min jog)
    # 5min@4:45
    # 15min cooldown
    # Total: 15 + (5+2) + 4×(1+1) + (5+2) + 4×(1+1) + 5 + 15 = 65 min
    # ------------------------------------------------------------------
    IntervalSession(
        name=f"Test workout automation {__import__('datetime').date.today()}",
        description="5min@4:45(2min), 4×1min@4:25(1min), 5min@4:45(2min), 4×1min@4:25(1min), 5min@4:45",
        warmup_secs=900,    # 15 min
        cooldown_secs=900,  # 15 min
        sets=[
            SetDef(reps=1, steps=[
                StepDef(300, "interval", pace_target("4:45")),  # 5min @ 4:45/km
                StepDef(120, "recovery", None),                  # 2min jog
            ]),
            SetDef(reps=4, steps=[
                StepDef(60, "interval", pace_target("4:25")),   # 1min @ 4:25/km
                StepDef(60, "recovery", None),                   # 1min jog
            ]),
            SetDef(reps=1, steps=[
                StepDef(300, "interval", pace_target("4:45")),  # 5min @ 4:45/km
                StepDef(120, "recovery", None),                  # 2min jog
            ]),
            SetDef(reps=4, steps=[
                StepDef(60, "interval", pace_target("4:25")),   # 1min @ 4:25/km
                StepDef(60, "recovery", None),                   # 1min jog
            ]),
            SetDef(reps=1, steps=[
                StepDef(300, "interval", pace_target("4:45")),  # 5min @ 4:45/km (final, into cooldown)
            ]),
        ],
        schedule=None,
    ),
]


# ---------------------------------------------------------------------------
# Workout builder
# ---------------------------------------------------------------------------
def _make_step(step: StepDef, step_order: int) -> ExecutableStep:
    target = step.target or OPEN_TARGET

    # targetValueOne/Two belong at step level, not inside targetType
    target_type = {k: v for k, v in target.items() if k not in ("targetValueOne", "targetValueTwo")}
    extra = {k: target[k] for k in ("targetValueOne", "targetValueTwo") if k in target}

    is_interval = step.step_kind == "interval"
    return ExecutableStep(
        stepOrder=step_order,
        stepType={
            "stepTypeId": StepType.INTERVAL if is_interval else StepType.RECOVERY,
            "stepTypeKey": "interval" if is_interval else "recovery",
            "displayOrder": 3 if is_interval else 4,
        },
        endCondition={
            "conditionTypeId": ConditionType.TIME,
            "conditionTypeKey": "time",
            "displayOrder": 2,
            "displayable": True,
        },
        endConditionValue=float(step.duration_secs),
        targetType=target_type,
        **extra,
    )


def build_workout(session: IntervalSession) -> RunningWorkout:
    steps: list = []
    step_order = 1

    steps.append(create_warmup_step(float(session.warmup_secs), step_order=step_order))
    step_order += 1

    for s in session.sets:
        inner_steps = [_make_step(step, step_order=i + 1) for i, step in enumerate(s.steps)]
        if s.reps > 1:
            steps.append(create_repeat_group(iterations=s.reps, workout_steps=inner_steps, step_order=step_order))
        else:
            for inner in inner_steps:
                inner.stepOrder = step_order
                steps.append(inner)
                step_order += 1
            step_order -= 1  # will be incremented below
        step_order += 1

    steps.append(create_cooldown_step(float(session.cooldown_secs), step_order=step_order))

    return RunningWorkout(
        workoutName=session.name,
        description=session.description,
        estimatedDurationInSecs=session.estimated_duration_secs,
        workoutSegments=[
            WorkoutSegment(
                segmentOrder=1,
                sportType={"sportTypeId": 1, "sportTypeKey": "running", "displayOrder": 1},
                workoutSteps=steps,
            )
        ],
    )


# ---------------------------------------------------------------------------
# Auth helpers
# ---------------------------------------------------------------------------
def get_credentials() -> tuple[str, str]:
    email = os.environ.get("GARMIN_EMAIL")
    password = os.environ.get("GARMIN_PASSWORD")
    if not email or not password:
        raise ValueError("Set GARMIN_EMAIL and GARMIN_PASSWORD environment variables before running.")
    return email, password


def login() -> Garmin:
    email, password = get_credentials()
    api = Garmin(email=email, password=password)
    api.login()
    print(f"Logged in as {email}")
    return api


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    api = login()

    for session in SESSIONS:
        workout = build_workout(session)
        result = api.upload_running_workout(workout)
        workout_id = result["workoutId"]
        print(f"Uploaded: '{session.name}' → workout_id={workout_id}")

        if session.schedule:
            api.schedule_workout(workout_id, session.schedule)
            print(f"  Scheduled for {session.schedule}")


if __name__ == "__main__":
    main()
