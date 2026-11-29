from fastapi import Depends, Request
from fastapi.responses import HTMLResponse

from app.dependencies.auth import AdminDep
from app.dependencies.services import get_listing_service
from app.dependencies.session import SessionDep
from app.models.listing import ListingStatus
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
    pending_listings = service.list_pending_for_admin()
    published_listings = sorted(
        (
            listing
            for listing in listings
            if listing.status == ListingStatus.PUBLISHED
        ),
        key=lambda listing: listing.published_at or listing.created_at,
        reverse=True,
    )
    return templates.TemplateResponse(
        request=request,
        name="admin.html",
        context={
            "user": user,
            "pending_count": len(pending_listings),
            "pending_listings": pending_listings,
            "listing_count": len(listings),
            "published_count": len(published_listings),
            "recently_published": published_listings[:5],
        },
    )
