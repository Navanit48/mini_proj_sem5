"""
AidFlow AI - Supabase Client
Singleton client for Supabase interactions.
"""

import httpx
from supabase import create_client, Client, ClientOptions
from functools import lru_cache
from app.config import get_settings


@lru_cache()
def get_supabase_client() -> Client:
    """Create and return a cached Supabase client instance."""
    settings = get_settings()
    # Avoid retaining disconnected HTTP/2 streams across long native OCR jobs.
    transport = httpx.Client(http2=False, timeout=30.0, limits=httpx.Limits(keepalive_expiry=3))
    return create_client(settings.SUPABASE_URL, settings.SUPABASE_SERVICE_ROLE_KEY,
                         options=ClientOptions(auto_refresh_token=False, persist_session=False, httpx_client=transport))


def get_supabase_anon_client() -> Client:
    """Create a Supabase client with anon key (for auth operations)."""
    settings = get_settings()
    return create_client(settings.SUPABASE_URL, settings.SUPABASE_ANON_KEY,
                         options=ClientOptions(auto_refresh_token=False, persist_session=False))


@lru_cache()
def get_token_verifier():
    """Pool verification connections only. Sign-in and refresh use separate clients."""
    settings = get_settings()
    client = create_client(
        settings.SUPABASE_URL,
        settings.SUPABASE_ANON_KEY,
        options=ClientOptions(auto_refresh_token=False, persist_session=False,
                              httpx_client=httpx.Client(timeout=5.0)),
    )
    return client.auth.get_user


def safe_data(response):
    """Return response.data safely when postgrest maybe_single() returns None."""
    return response.data if response is not None else None
