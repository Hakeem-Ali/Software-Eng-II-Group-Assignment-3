from fastapi.responses import RedirectResponse

from app.dependencies.auth import AuthDep

from . import router


@router.get("/app")
def user_home_view(user: AuthDep):
    destination = "/employer" if user.role == "employer" else "/jobs"
    return RedirectResponse(destination, status_code=303)