"""Test uploading a workout JSON file to Garmin Connect.

Usage:
    python3 test_upload_json.py path/to/workout.json
"""

import json
import sys

from dotenv import load_dotenv
import os

load_dotenv()

from garminconnect import Garmin

def main():
    if len(sys.argv) < 2:
        print("Usage: python3 test_upload_json.py path/to/workout.json")
        sys.exit(1)

    json_path = sys.argv[1]

    with open(json_path) as f:
        workout = json.load(f)

    email = os.environ.get("GARMIN_EMAIL")
    password = os.environ.get("GARMIN_PASSWORD")
    if not email or not password:
        print("Set GARMIN_EMAIL and GARMIN_PASSWORD in .env")
        sys.exit(1)

    print(f"Logging in as {email}...")
    api = Garmin(email=email, password=password)
    api.login()

    print(f"Uploading '{workout.get('workoutName', 'unknown')}'...")
    result = api.upload_workout(workout)
    print(f"Success — workout_id: {result['workoutId']}")

if __name__ == "__main__":
    main()
