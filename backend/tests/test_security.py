"""Local defensive checks. No network or real credentials."""
import logging
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from cryptography.fernet import Fernet, InvalidToken
from fastapi.testclient import TestClient
from PIL import Image

from app import runtime
from app.config import Settings
from app.dependencies import get_current_user
from app.main import create_app
from app.routers.documents import _owned_path
from app.security import origin
from app.services.gmail_client import configured, seal, unseal
from app.utils.image_limits import validate_raster
from app.utils.supabase_client import get_supabase_client


@pytest.fixture
def app(monkeypatch):
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.delenv("OCR_QUEUE_URL", raising=False)
    settings = Settings(_env_file=None, SUPABASE_URL="https://project.invalid",
                        CORS_ORIGINS="https://ui.invalid", GMAIL_SYNC_ENABLED=False)
    monkeypatch.setattr("app.main.get_settings", lambda: settings)
    return create_app()


def test_headers_and_cors(app):
    client = TestClient(app, base_url="https://app.invalid")
    res = client.get("/health")
    assert res.headers["strict-transport-security"] == "max-age=31536000"
    assert res.headers["x-frame-options"] == "DENY"
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["referrer-policy"] == "no-referrer"
    csp = res.headers["content-security-policy"]
    assert "script-src 'self';" in csp and "frame-ancestors 'none'" in csp
    assert "connect-src 'self' https://project.invalid" in csp
    assert "strict-transport-security" not in TestClient(app).get("/health").headers
    path = "/api/v1/auth/login"
    allowed = {"Origin": "https://ui.invalid"}
    preflight = client.options(path, headers={**allowed, "Access-Control-Request-Method": "POST",
                                             "Access-Control-Request-Headers": "authorization,content-type"})
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == allowed["Origin"]
    for source in ["https://app.invalid", "https://ui.invalid"]:
        assert client.post(path, headers={"Origin": source}, json={}).status_code == 422
    for source in ["null", "https://other.invalid"]:
        blocked = client.post(path, headers={"Origin": source}, json={})
        assert blocked.status_code == 403
        assert "access-control-allow-origin" not in blocked.headers
        assert "no-store" in blocked.headers["cache-control"]
    for value in ["*", "https://*.invalid", "https://ui.invalid/path"]:
        with pytest.raises(ValueError):
            origin(value)


def test_unexpected_exception_privacy(app, caplog):
    @app.get("/api/v1/test-error")
    def broken():
        raise RuntimeError("synthetic-private-value")

    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        result = TestClient(app).get("/api/v1/test-error")
    assert result.status_code == 500
    assert "no-store" in result.headers["cache-control"]
    assert "request_failure" in caplog.text
    assert "synthetic-private-value" not in caplog.text + result.text


def test_owner_and_admin_checks(app):
    client = TestClient(app)
    assert client.get("/api/v1/documents").status_code == 401
    user = SimpleNamespace(id="owner", user_metadata={"role": "admin"})
    app.dependency_overrides[get_current_user] = lambda: user
    with patch("app.dependencies.get_supabase_client") as get_db:
        query = get_db.return_value.table.return_value.select.return_value
        profile = query.eq.return_value.maybe_single.return_value.execute.return_value
        profile.data = {"role": "citizen"}
        assert client.get("/api/v1/admin/latency").status_code == 403
        query.eq.assert_called_with("user_id", user.id)
        profile.data = {"role": "admin"}
        assert client.get("/api/v1/admin/latency").status_code == 200
    with patch("app.routers.auth.get_supabase_client") as db:
        assert client.put("/api/v1/auth/profile", json={"role": "admin"}).status_code == 422
        assert client.put("/api/v1/auth/profile", json={"user_id": "other"}).status_code == 422
        db.assert_not_called()
    for path in ["other/test.png", "owner/../test.png", "owner/invalid?data", "owner/test%20.png"]:
        assert _owned_path({"storage_path": path}, "owner") is None
    assert _owned_path({"storage_path": "owner/test.png"}, "owner") == "owner/test.png"


@pytest.mark.parametrize("queued", ["", "configured"])
def test_bounded_body_before_storage(app, monkeypatch, queued):
    monkeypatch.setenv("OCR_QUEUE_URL", queued)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id="body-test")
    client = TestClient(app)
    with patch("app.routers.documents.upload_file") as store:
        res = client.post("/api/v1/documents/upload", content=b"", headers={"content-length": "6000000"})
        assert res.status_code == 413
        chunks = (b"x" * 65536 for _ in range(17))
        res = client.post("/api/v1/auth/login", content=chunks, headers={"content-type": "application/json"})
        assert res.status_code == 413
        for name, data in [("bad.png", b"\x89PNG\r\n\x1a\n"), ("folder/name.png", b"empty")]:
            res = client.post("/api/v1/documents/upload", data={"doc_type": "photo"},
                              files={"file": (name, data, "image/png")})
            assert res.status_code == 400
        store.assert_not_called()


def test_raster_bounds():
    for width in [32, 10001]:
        image = BytesIO()
        Image.new("RGB", (width, 1)).save(image, "PNG")
        if width == 32:
            validate_raster(image.getvalue(), "image/png")
        else:
            with pytest.raises(ValueError):
                validate_raster(image.getvalue(), "image/png")


def test_gmail_key_and_endpoints():
    settings = Settings(_env_file=None, GOOGLE_REDIRECT_URI="https://app.invalid/api/v1/gmail/callback",
                        GMAIL_FRONTEND_ORIGIN="https://app.invalid", GOOGLE_CLIENT_ID="demo",
                        GOOGLE_CLIENT_SECRET="test", GMAIL_TOKEN_ENCRYPTION_KEY=Fernet.generate_key().decode())
    assert configured(settings) and not settings.GMAIL_SYNC_ENABLED
    ciphertext = seal(settings, "synthetic")
    assert unseal(settings, ciphertext) == "synthetic"
    settings.GMAIL_TOKEN_ENCRYPTION_KEY = Fernet.generate_key().decode()
    with pytest.raises(InvalidToken):
        unseal(settings, ciphertext)
    for url in ["http://app.invalid", "https://app.invalid/private", "https://app.invalid:bad"]:
        settings.GMAIL_FRONTEND_ORIGIN = url
        assert not configured(settings)


def test_sync_throttle_precedes_provider_call(app, monkeypatch):
    monkeypatch.setattr(runtime, "_windows", runtime.OrderedDict())
    monkeypatch.setattr(runtime, "time", SimpleNamespace(time=lambda: 120.0, perf_counter=lambda: 0))
    user = SimpleNamespace(id="owner")
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_supabase_client] = lambda: MagicMock()
    client = TestClient(app)
    with patch("app.routers.gmail.ready"), patch("app.routers.gmail.connection", return_value=None) as lookup:
        for _ in range(5):
            assert client.post("/api/v1/gmail/sync").status_code == 409
        limited = client.post("/api/v1/gmail/sync")
        assert limited.status_code == 429 and limited.headers["retry-after"] == "60"
        assert lookup.call_count == 5
        user.id = "second"
        assert client.post("/api/v1/gmail/sync").status_code == 409


def test_qr_limits_and_pdf_scale():
    from app.services.authenticity import _image_from_bytes, parse_aadhaar_qr
    assert parse_aadhaar_qr("0" * 8200) is None
    with patch("pypdfium2.PdfDocument") as pdf:
        pdf.return_value.__len__.return_value = 1
        page = pdf.return_value.__getitem__.return_value
        page.get_size.return_value = (4000, 5120)
        page.render.return_value.to_pil.return_value = Image.new("RGB", (4, 4))
        assert _image_from_bytes(b"synthetic", "application/pdf").shape == (4, 4, 3)
        page.render.assert_called_once_with(scale=0.5)


def test_backup_publication(tmp_path):
    """Stub the external tools. No network, databases, real credentials or key material."""
    from pathlib import Path
    from subprocess import run

    script = Path(__file__).resolve().parents[2] / "ops/backup.sh"
    if not script.exists():
        pytest.skip("Requires the full checkout including ops/backup.sh")
    folder = tmp_path / "archives"
    tools = {"pg_dump": 'echo "$SAMPLE"; exit "$RESULT"', "age": "cat", "date": "echo fixed"}
    for name, body in tools.items():
        tool = tmp_path / name
        tool.write_text("#!/bin/sh\n" + body + "\n")
        tool.chmod(0o700)

    def backup(value, result=0):
        env = dict(PATH=f"{tmp_path}:/bin:/usr/bin", BACKUP_DIR=str(folder), AGE_RECIPIENT="fixture",
                   PGHOST="fixture.invalid", PGDATABASE="fixture", SAMPLE=value, RESULT=str(result))
        return run(["bash", str(script)], env=env, capture_output=True).returncode

    assert backup("failed", 1) != 0
    assert not list(folder.iterdir())
    assert backup("original") == 0
    assert backup("collision") != 0
    archive, = folder.iterdir()
    assert archive.stat().st_mode & 0o777 == 0o600
    assert archive.read_text().strip() == "original"
