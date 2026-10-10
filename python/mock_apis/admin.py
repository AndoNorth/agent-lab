from fastapi import APIRouter, Request

router = APIRouter(prefix="/_admin")


@router.post("/reset")
def reset(request: Request):
    db = request.app.state.db
    db.reset()
    return {"status": "reset", "tickets": db.count()}


@router.get("/config")
def config(request: Request):
    return {"tickets": request.app.state.db.count()}
