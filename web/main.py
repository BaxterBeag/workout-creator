"""FastAPI web app for Garmin interval workout creation."""

import json
import logging

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool

from web.garmin_service import WorkoutError, login_and_upload
from web.parser import ParseError, parse_workout_prompt

# build_workout is only needed for JSON serialisation
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
from interval_workout import build_workout  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

app = FastAPI(title="Garmin Workout Creator")
app.mount("/static", StaticFiles(directory="web/static"), name="static")
templates = Jinja2Templates(directory="web/templates")

_DEFAULT_PROMPT = (
    "15mins easy warm up"
    " // "
    "5mins@4:45(2mins), 4x1min@4:25(1min jog after each), "
    "5mins@4:45(2mins), 4x1min@4:25(1min jog after each), 5mins@4:45"
    " // "
    "15mins easy cool down"
)


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse(request, "index.html", {
        "error": None,
        "prompt": _DEFAULT_PROMPT,
        "name": "",
        "schedule_date": "",
    })


@app.post("/create", response_class=HTMLResponse)
async def create(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    name: str = Form(""),
    schedule_date: str = Form(""),
    prompt: str = Form(...),
):
    ctx = {"prompt": prompt, "name": name, "schedule_date": schedule_date}

    try:
        session = parse_workout_prompt(prompt, workout_name=name.strip() or "My Workout")
        session.schedule = schedule_date or None
        result = await run_in_threadpool(login_and_upload, email, password, session)
        workout_json = json.dumps(build_workout(session).to_dict(), indent=2)
        log.info("WORKOUT_CREATED name=%r scheduled=%r blocks=%d", result["name"], result["scheduled"], len(session.sets))
    except (ParseError, WorkoutError) as exc:
        log.warning("WORKOUT_FAILED reason=%r", exc.message if hasattr(exc, "message") else str(exc))
        return templates.TemplateResponse(request, "index.html", {
            **ctx, "error": exc.message if hasattr(exc, "message") else str(exc),
        })

    return templates.TemplateResponse(request, "result.html", {
        "name": result["name"],
        "workout_id": result["workout_id"],
        "scheduled": result["scheduled"],
        "workout_json": workout_json,
    })


@app.post("/preview")
async def preview(
    request: Request,
    name: str = Form(""),
    schedule_date: str = Form(""),
    prompt: str = Form(...),
):
    """Build the workout and return it as a downloadable JSON file — no Garmin login needed."""
    ctx = {"prompt": prompt, "name": name, "schedule_date": schedule_date}

    try:
        session = parse_workout_prompt(prompt, workout_name=name.strip() or "My Workout")
        log.info("PREVIEW_DOWNLOADED name=%r blocks=%d", session.name, len(session.sets))
    except ParseError as exc:
        return templates.TemplateResponse(request, "index.html", {**ctx, "error": str(exc)})

    workout_dict = build_workout(session).to_dict()
    filename = (name.strip().replace(" ", "_") or "workout") + ".json"
    return Response(
        content=json.dumps(workout_dict, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/health")
async def health():
    return {"status": "ok"}
