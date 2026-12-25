from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from fastapi import Depends, FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from api.routers.api_hts import router as hts_router
from api.routers.api_update import router as update_router
from api.routers.login import login

# no /docs: they would be open to anyone
app = FastAPI(title="HTS Platform", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/fonts", StaticFiles(directory=Path(__file__).parent / "api/routers/fonts"))
app.include_router(hts_router, prefix="/api/hts")
app.include_router(update_router, prefix="/api/hts/update")


@app.get("/", response_class=FileResponse, dependencies=[Depends(login("APP_PASSWORD", "HTS"))])
def page():
    return FileResponse(Path(__file__).parent / "api/routers/app_page.html", media_type="text/html")


@app.get("/app.css", response_class=FileResponse)  # no login: the two pages have different ones
def style():
    return FileResponse(Path(__file__).parent / "api/routers/app.css", media_type="text/css", headers={"Cache-Control": "no-cache"})


@app.get("/opening.js", response_class=FileResponse)
def opening():
    return FileResponse(Path(__file__).parent / "api/routers/opening.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/favicon.svg", response_class=FileResponse)
def favicon():
    return FileResponse(Path(__file__).parent / "api/routers/favicon.svg", media_type="image/svg+xml")
