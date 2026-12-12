"""GastroWise AI Nutrition service (AI Nutrition milestone N2b).

A FastAPI app separate from `main.py` (business A: `/predict-food`,
recommendation, copilot...). It serves only `/nutrition/*` from the
source-tracked dataset in `data/nutrition/` and does not load MongoDB, YOLO,
`best.pt` or any model.

Deployed (only after approval) as its own Modal app, `modal_nutrition_app.py`.
Local run:
    INTERNAL_AI_KEY=... python nutrition_main.py   # http://127.0.0.1:5001
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.nutrition.router import router as nutrition_router
from app.nutrition.service import cached_dataset, recipe_provenance_blockers


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Fail fast: an invalid dataset must stop startup instead of serving.
    cached_dataset()
    yield


app = FastAPI(
    title="GastroWise AI Nutrition",
    description="Source-tracked nutrition lookup (recipe_derived / reference_proxy / no_data).",
    version="0.1.0",
    lifespan=lifespan,
)
app.include_router(nutrition_router)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(_request: Request, exc: RequestValidationError):
    # FastAPI's default 422 echoes the raw input, which cannot be JSON-encoded
    # for NaN/Infinity and turns a client error into a 500. Return the same
    # shape (detail: [{type, loc, msg}]) without the input.
    detail = [{"type": e.get("type"), "loc": list(e.get("loc", ())), "msg": e.get("msg")} for e in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(detail)})


@app.get("/")
def root():
    dataset = cached_dataset()
    return {
        "status": "GastroWise AI Nutrition Running",
        "dishes": len(dataset.dishes),
        "ingredients": len(dataset.ingredients),
        "recipe_provenance_verified": not recipe_provenance_blockers(dataset),
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("nutrition_main:app", host="127.0.0.1", port=5001, reload=False)
