"""Never let application-lifespan tests connect to the developer's configured database."""
import os

# Set before test modules import settings/database.config/main.
os.environ["DATABASE_URL"] = "sqlite://:memory:"
# Tests start with auth off, whatever the developer's .env says; auth tests switch it on themselves.
os.environ["AUTH_ENABLED"] = "false"
# Same for the provider: tests/test_auth.py tests the old Auth Server, test_auth_oidc.py builds its own OidcProvider.
os.environ["AUTH_PROVIDER"] = "legacy"
# Node security off too (a developer .env with NODE_AUTH=enforce broke every node test); test_nodeauth.py sets its own.
os.environ["NODE_AUTH"] = "off"
os.environ["NODE_AUTH_SECRET"] = ""
os.environ["NODE_ENROLL_SECRET"] = ""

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


@pytest.fixture(autouse=True)
def _license(request):
    """Every existing test runs as a Large, never-expiring license (docs/LICENSING_PLAN.md L2), so licensing changes
    nothing for them. tests/test_license.py marks itself `real_license` to test the real rules."""
    from app.license import service

    if request.node.get_closest_marker("real_license"):
        service.set_override(None)
    else:
        service.set_override(service.large_unlimited())
    service.reset_for_tests()
    yield
    service.set_override(None)
    service.reset_for_tests()


def pytest_configure(config):
    config.addinivalue_line("markers", "real_license: test the real license rules (no Large override)")
