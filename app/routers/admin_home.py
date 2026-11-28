from fastapi import Depends, Request
from fastapi.responses import HTMLResponse

from app.dependencies.auth import AdminDep
from app.dependencies.services import get_listing_service
from app.dependencies.session import SessionDep
from app.repositories.listing import ListingRepository
from app.services.listings import ListingService

from . import router, templates


@router.get("/admin", response_class=HTMLResponse)
def admin_home_view(
    request: Request,
    user: AdminDep,
    db: SessionDep,
    service: ListingService = Depends(get_listing_service),
):
    listings = ListingRepository(db).for_graduates()
    return templates.TemplateResponse(
        request=request,
        name="admin.html",
        context={
            "user": user,
            "pending_count": len(service.list_pending_for_admin()),
            "listing_count": len(listings),
        },
    )
