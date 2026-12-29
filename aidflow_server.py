"""Production entry point for the combined AidFlow API and built React app."""
import os
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.main import app

WEB = Path(__file__).resolve().parent / "web"
INDEX = WEB / "index.html"

for required in ("SUPABASE_URL", "SUPABASE_ANON_KEY", "SUPABASE_SERVICE_ROLE_KEY"):
    if not os.getenv(required, "").strip():
        raise RuntimeError(f"Configure the Railway service variable {required}.")
if not INDEX.is_file():
    raise RuntimeError("Missing Vite build in /srv/web.")

# Existing FastAPI endpoints have precedence. Keep API errors out of the SPA.
@app.api_route("/api", methods=["GET", "HEAD"], include_in_schema=False)
@app.api_route("/api/{missing:path}", methods=["GET", "HEAD"], include_in_schema=False)
async def missing_api_route():
    raise HTTPException(status_code=404, detail="API route not found")


async def react_page(application_id: str = ""):
    return FileResponse(INDEX, headers={"Cache-Control": "no-cache"})


# This list mirrors frontend/src/router/index.jsx. Add new deep links here.
for route in (
    "/", "/login", "/register", "/dashboard", "/schemes", "/eligibility",
    "/documents", "/applications", "/applications/new", "/applications/{application_id}",
    "/checklists", "/assistant", "/analytics",
):
    app.add_api_route(route, react_page, methods=["GET", "HEAD"], include_in_schema=False)

app.mount("/", StaticFiles(directory=WEB), name="aidflow_assets")
