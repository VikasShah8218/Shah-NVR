"""Never let application-lifespan tests connect to the developer's configured database."""
import os

# Set before test modules import settings/database.config/main.
os.environ["DATABASE_URL"] = "sqlite://:memory:"
# Tests start with auth off, whatever the developer's .env says; auth tests switch it on themselves.
os.environ["AUTH_ENABLED"] = "false"
# Same for the provider: tests/test_auth.py tests the old Auth Server, test_auth_oidc.py builds its own OidcProvider.
os.environ["AUTH_PROVIDER"] = "legacy"

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _evidence_key(tmp_path, monkeypatch):
    """Evidence signing (E2) never touches the real data/evidence_key.pem: each test gets its own key file."""
    from app.exports import evidence
    from settings.settings import settings

    monkeypatch.setattr(settings, "EVIDENCE_SIGNING_KEY_FILE", str(tmp_path / "evidence_key.pem"))
    evidence.reset_for_tests()
    yield
    evidence.reset_for_tests()
