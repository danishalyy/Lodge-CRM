"""The operator CLI honors pending email challenges and never echoes their tokens."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import pytest

spec = importlib.util.spec_from_file_location(
    "runtime_smoke", Path(__file__).resolve().parents[3] / "e2e/runtime_smoke.py"
)
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)


class Reply:
    def __init__(self, code, body):
        self.code, self.body = code, body

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def read(self):
        return json.dumps(self.body).encode()


def transport(monkeypatch, replies):
    requests = []

    def open_request(request, timeout):
        assert timeout == 30
        requests.append(request)
        return Reply(*replies.pop(0))

    monkeypatch.setattr(
        smoke.http.cookiejar,
        "CookieJar",
        lambda: [SimpleNamespace(name="lodge_csrf", value="synthetic-csrf")],
    )
    monkeypatch.setattr(
        smoke.urllib.request,
        "build_opener",
        lambda *_: SimpleNamespace(open=open_request),
    )
    return requests


@pytest.mark.parametrize("email_step", [True, False])
def test_smoke_completes_the_configured_factor_and_signs_out(monkeypatch, email_step):
    replies = [(200, {}), (401, {})]
    if email_step:
        replies.append(
            (
                202,
                {
                    "status": "email_otp_required",
                    "challenge_token": "synthetic-private-challenge",
                },
            )
        )
    replies += [
        (200, {}),
        (200, {"memberships": [], "is_super_admin": not email_step}),
        (422, {}),
        (200, {}),
        (401, {}),
    ]
    requests = transport(monkeypatch, replies)
    result = smoke.run_smoke(
        "http://localhost:8107",
        "qa@example.com",
        "Synthetic test passphrase",
        otp=None if email_step else "123456",
        email_code_provider=lambda: "654321",
    )
    assert result == {"status": "passed", "platform": not email_step}
    sent = [json.loads(r.data) for r in requests if r.data]
    if email_step:
        assert "email_code" not in sent[0]
        assert sent[1]["email_code"] == "654321"
        assert sent[1]["email_challenge"] == "synthetic-private-challenge"
    else:
        assert sent[0]["otp"] == "123456"
    assert requests[-2].full_url.endswith("/auth/logout")
    assert not replies


def test_smoke_does_not_treat_pending_verification_as_a_session(monkeypatch):
    requests = transport(
        monkeypatch,
        [
            (200, {}),
            (401, {}),
            (202, {"status": "email_otp_required", "challenge_token": "private-proof"}),
        ],
    )
    with pytest.raises(RuntimeError, match="Email verification is pending"):
        smoke.run_smoke(
            "http://localhost:8107", "qa@example.com", "Synthetic test passphrase"
        )
    assert len(requests) == 3


def test_smoke_server_failure_does_not_echo_private_response(monkeypatch):
    transport(
        monkeypatch,
        [(200, {}), (401, {}), (503, {"detail": "private-proof-never-echo"})],
    )
    with pytest.raises(RuntimeError) as error:
        smoke.run_smoke(
            "http://localhost:8107", "qa@example.com", "Synthetic test passphrase"
        )
    assert "HTTP 503" in str(error.value)
    assert "private-proof-never-echo" not in str(error.value)
