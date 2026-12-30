"""Server-side OAuth and narrowly scoped Gmail REST transport."""
import base64
import hashlib
import secrets
from time import monotonic
from urllib.parse import urlencode, urlsplit

import httpx
from cryptography.fernet import Fernet

from app.services.gmail_sources import SCOPE

GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"


class GoogleFailure(Exception):
    def __init__(self, kind, retry_after=0):
        super().__init__(kind)
        self.kind = kind
        self.retry_after = retry_after


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def configured(settings):
    try:
        Fernet(settings.GMAIL_TOKEN_ENCRYPTION_KEY)
    except (ValueError, TypeError):
        return False
    for url in (settings.GOOGLE_REDIRECT_URI, settings.GMAIL_FRONTEND_ORIGIN):
        try:
            parts = urlsplit(url)
            if parts.port == 0 or any(c.isspace() or c == "\\" for c in url):
                return False
        except ValueError:
            return False
        if not parts.hostname or parts.query or parts.fragment or parts.username is not None:
            return False
        if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in {"localhost", "127.0.0.1"}):
            return False
        if url == settings.GMAIL_FRONTEND_ORIGIN and parts.path not in {"", "/"}:
            return False
    return bool(settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET)


def seal(settings, value):
    return Fernet(settings.GMAIL_TOKEN_ENCRYPTION_KEY).encrypt(value.encode()).decode()


def unseal(settings, value):
    return Fernet(settings.GMAIL_TOKEN_ENCRYPTION_KEY).decrypt(value.encode()).decode()


def begin(settings):
    state, binding, verifier = (secrets.token_urlsafe(48) for _ in range(3))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
        "client_id": settings.GOOGLE_CLIENT_ID, "redirect_uri": settings.GOOGLE_REDIRECT_URI,
        "response_type": "code", "scope": SCOPE, "access_type": "offline", "prompt": "consent",
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
    })
    return state, binding, verifier, url


class Google:
    def __init__(self, http, settings):
        self.http = http
        self.settings = settings
        self._tokens = {}

    def access(self, encrypted, force=False):
        key = digest(encrypted)
        current = monotonic()
        self._tokens = {k: v for k, v in self._tokens.items() if v[0] > current}
        if not force and key in self._tokens:
            return self._tokens[key][1], None
        grant = self.grant(grant_type="refresh_token", refresh_token=unseal(self.settings, encrypted))
        rotated = seal(self.settings, grant["refresh_token"]) if grant.get("refresh_token") else None
        expiry = current + max(0, int(grant.get("expires_in", 3600)) - 60)
        self._tokens[digest(rotated or encrypted)] = (expiry, grant["access_token"])
        return grant["access_token"], rotated

    def request(self, method, url, **kwargs):
        try:
            response = self.http.request(method, url, **kwargs)
        except httpx.TransportError:
            raise GoogleFailure("network") from None
        if response.is_success:
            return response.json() if response.content else {}
        try:
            error = response.json().get("error")
        except ValueError:
            error = None
        if error == "invalid_grant":
            raise GoogleFailure("reconnect")
        if response.status_code == 404:
            raise GoogleFailure("missing")
        if response.status_code == 401:
            raise GoogleFailure("unauthorized")
        reason = str(error.get("errors", [])) if isinstance(error, dict) else ""
        if response.status_code == 429 or any(x in reason for x in ("rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded")):
            delay = response.headers.get("retry-after", "")
            raise GoogleFailure("rate_limited", int(delay) if delay.isdigit() else 0)
        raise GoogleFailure("provider_error")

    def grant(self, **data):
        return self.request("POST", GOOGLE_TOKEN, data={
            "client_id": self.settings.GOOGLE_CLIENT_ID, "client_secret": self.settings.GOOGLE_CLIENT_SECRET,
            **data,
        })

    def exchange(self, code, verifier):
        tokens = self.grant(grant_type="authorization_code", code=code, code_verifier=verifier,
                            redirect_uri=self.settings.GOOGLE_REDIRECT_URI)
        if set(tokens.get("scope", "").split()) != {SCOPE} or not tokens.get("refresh_token"):
            raise GoogleFailure("consent_required")
        return tokens

    def get(self, token, path, params=None):
        return self.request("GET", GMAIL + "/" + path, params=params,
                            headers={"Authorization": "Bearer " + token})

    def revoke(self, token):
        try:
            response = self.http.post("https://oauth2.googleapis.com/revoke", data={"token": token})
            return response.is_success
        except httpx.TransportError:
            return False

