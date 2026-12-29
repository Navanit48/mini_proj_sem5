"""
AidFlow AI - Schemes Router
CRUD operations for government welfare schemes.
"""

from fastapi import APIRouter, HTTPException, Depends, Query
from typing import Optional
from app.schemas.scheme import SchemeCreate, SchemeUpdate, SchemeResponse, SchemeListResponse
from app.utils.supabase_client import get_supabase_client, safe_data
from app.dependencies import get_current_user, require_admin
import re
from app.runtime import catalogue

router = APIRouter()


def slugify(text: str) -> str:
    """Convert text to URL-friendly slug."""
    text = text.lower().strip()
    text = re.sub(r'[^\w\s-]', '', text)
    text = re.sub(r'[\s_-]+', '-', text)
    return text


@router.get("", response_model=SchemeListResponse)
def list_schemes(
    page: int = Query(1, ge=1),
    per_page: int = Query(12, ge=1, le=50),
    category: Optional[str] = None,
    search: Optional[str] = Query(None, max_length=100),
    state: Optional[str] = None,
    ministry: Optional[str] = None,
    user=Depends(get_current_user),
):
    """List all active schemes with pagination and filters."""
    cached = catalogue("read", page, per_page) if not any((category, search, state, ministry)) and page <= 50 else None
    if cached and cached[1]:
        try:
            return SchemeListResponse.model_validate_json(cached[1])
        except ValueError:
            pass
    supabase = get_supabase_client()

    query = supabase.table("schemes").select("*", count="exact").eq("is_active", True)

    if category:
        query = query.eq("category", category)
    if search and search.strip():
        query = query.ilike("name", f"%{search.strip()}%")
    if ministry:
        query = query.eq("ministry", ministry)
    if state:
        query = query.contains("target_states", [state])

    # Pagination
    start = (page - 1) * per_page
    end = start + per_page - 1
    query = query.range(start, end).order("created_at", desc=True).order("id")

    response = query.execute()

    result = SchemeListResponse(
        schemes=response.data,
        total=response.count or 0,
        page=page,
        per_page=per_page,
    )
    if cached:
        catalogue("write", cached[0], result.model_dump_json())
    return result


@router.get("/search")
def search_schemes(
    q: str = Query(..., min_length=2, max_length=100),
    user=Depends(get_current_user),
):
    """Full-text search across schemes."""
    supabase = get_supabase_client()
    sanitized = "".join(c if c.isalnum() or c in " -" else " " for c in q).strip()
    if not sanitized:
        return {"results": [], "count": 0}
    response = supabase.table("schemes").select("*").or_(
        f"name.ilike.%{sanitized}%,description.ilike.%{sanitized}%,ministry.ilike.%{sanitized}%"
    ).eq("is_active", True).limit(20).execute()

    return {"results": response.data or [], "count": len(response.data or [])}


@router.get("/{scheme_id}", response_model=SchemeResponse)
def get_scheme(scheme_id: str, user=Depends(get_current_user)):
    """Get single scheme by ID."""
    supabase = get_supabase_client()
    response = supabase.table("schemes").select("*").eq("id", scheme_id).eq("is_active", True).maybe_single().execute()
    scheme = safe_data(response)

    if not scheme:
        raise HTTPException(status_code=404, detail="Scheme not found")

    return scheme


@router.get("/{scheme_id}/required-documents")
def scheme_required_documents(scheme_id: str, user=Depends(get_current_user)):
    """Documents this scheme needs, with the signed-in user's readiness for each."""
    from app.services.required_documents import build_document_gap

    supabase = get_supabase_client()
    scheme = safe_data(supabase.table("schemes").select("id").eq("id", scheme_id).maybe_single().execute())
    if not scheme:
        raise HTTPException(status_code=404, detail="Scheme not found")
    return build_document_gap(supabase, user.id, scheme_id)


@router.post("", response_model=SchemeResponse, status_code=201)
def create_scheme(data: SchemeCreate, admin=Depends(require_admin)):
    """Create a new scheme (Admin only)."""
    supabase = get_supabase_client()

    scheme_data = data.model_dump(mode="json")
    scheme_data["slug"] = slugify(data.name)
    scheme_data["is_active"] = True

    response = supabase.table("schemes").insert(scheme_data).execute()
    catalogue("invalidate")
    return response.data[0]


@router.put("/{scheme_id}", response_model=SchemeResponse)
def update_scheme(scheme_id: str, data: SchemeUpdate, admin=Depends(require_admin)):
    """Update a scheme (Admin only)."""
    supabase = get_supabase_client()

    update_data = data.model_dump(mode="json", exclude_unset=True)
    if "name" in update_data:
        update_data["slug"] = slugify(update_data["name"])

    response = supabase.table("schemes").update(update_data).eq("id", scheme_id).execute()

    if not response.data:
        raise HTTPException(status_code=404, detail="Scheme not found")

    catalogue("invalidate")
    return response.data[0]


@router.delete("/{scheme_id}")
def delete_scheme(scheme_id: str, admin=Depends(require_admin)):
    """Soft-delete a scheme (Admin only)."""
    supabase = get_supabase_client()
    supabase.table("schemes").update({"is_active": False}).eq("id", scheme_id).execute()
    catalogue("invalidate")
    return {"message": "Scheme deactivated"}
