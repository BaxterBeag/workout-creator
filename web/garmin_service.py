"""Garmin login + workout upload logic with user-friendly error translation."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from interval_workout import IntervalSession, build_workout  # noqa: E402

from garminconnect import Garmin
from garminconnect.exceptions import (
    GarminConnectAuthenticationError,
    GarminConnectConnectionError,
    GarminConnectTooManyRequestsError,
)


class WorkoutError(Exception):
    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


def login_and_upload(email: str, password: str, session: IntervalSession) -> dict:
    """
    Authenticate with Garmin Connect, upload the workout, optionally schedule it.
    Returns dict with workout_id, name, scheduled.
    Raises WorkoutError with a user-friendly message on any failure.
    """
    try:
        api = Garmin(email=email.strip(), password=password)
        api.login()
    except GarminConnectAuthenticationError:
        raise WorkoutError(
            "Login failed. Check your email and password. "
            "If you have two-factor authentication enabled on Garmin Connect, "
            "you must disable it before using this app."
        )
    except GarminConnectTooManyRequestsError:
        raise WorkoutError(
            "Garmin is rate-limiting logins right now (too many attempts). "
            "Please wait 15–30 minutes and try again."
        )
    except GarminConnectConnectionError:
        raise WorkoutError(
            "Could not reach Garmin Connect. "
            "The service may be temporarily unavailable — please try again shortly."
        )

    try:
        workout = build_workout(session)
        result = api.upload_running_workout(workout)
        workout_id = result["workoutId"]

        if session.schedule:
            api.schedule_workout(workout_id, session.schedule)

        return {
            "workout_id": workout_id,
            "name": session.name,
            "scheduled": session.schedule,
        }
    except GarminConnectConnectionError as exc:
        raise WorkoutError(
            f"The workout was rejected by Garmin Connect. "
            f"Check your pace values are valid (e.g. 4:35). Detail: {exc}"
        )
    except Exception as exc:
        raise WorkoutError(f"An unexpected error occurred: {exc}")
