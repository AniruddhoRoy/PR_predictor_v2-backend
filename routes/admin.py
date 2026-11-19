from pathlib import Path

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse

from routes.auth import UserResponse, get_current_user, require_admin

router = APIRouter()
ADMIN_FILES = Path(__file__).resolve().parent.parent / "admin_web"


@router.get("", include_in_schema=False)
def admin_page():
    return FileResponse(ADMIN_FILES / "index.html")


@router.get("/me", response_model=UserResponse, dependencies=[Depends(require_admin)])
def admin_user(user=Depends(get_current_user)):
    return user
