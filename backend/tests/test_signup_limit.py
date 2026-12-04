"""가입 API, 프록시 주소 선택, 실제 독립 DB 연결의 경합을 검사한다."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi import Request
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.auth.signup_limit import check_signup, client_ip
from app.config import Settings, settings
from app.errors import AppError
from tests.test_auth import SIGNUP


def request_with(*values):
    return Request({"type": "http", "client": ("192.0.2.40", 443),
                    "headers": [(b"x-forwarded-for", value.encode()) for value in values]})


@pytest.mark.parametrize(("hops", "values", "expected"), [
    (0, ["198.51.100.9"], "192.0.2.40"),
    (1, [], "192.0.2.40"),
    (2, ["198.51.100.9"], "192.0.2.40"),
    (1, ["bad, 198.51.100.9"], "192.0.2.40"),
    (1, ["198.51.100.9,"], "192.0.2.40"),
    (1, ["198.51.100.9", "2001:db8::1"], "192.0.2.40"),
    (2, ["203.0.113.77, 2001:0db8::1, 192.0.2.1"], "2001:db8::1"),
    (1, ["203.0.113.77, ::ffff:198.51.100.9"], "198.51.100.9"),
])
def test_client_ip(hops, values, expected):
    assert client_ip(request_with(*values), hops) == expected


@pytest.mark.parametrize(("field", "value"), [
    ("signup_rate_limit_enabled", "maybe"), ("signup_rate_limit_window_seconds", 0),
    ("signup_rate_limit_max_attempts", -1), ("trusted_proxy_count", -1),
])
def test_invalid_settings(field, value):
    with pytest.raises(ValidationError):
        Settings(**{field: value})


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(settings, "signup_rate_limit_enabled", True)
    monkeypatch.setattr(settings, "signup_rate_limit_max_attempts", 2)
    monkeypatch.setattr(settings, "signup_rate_limit_window_seconds", 300)
    monkeypatch.setattr(settings, "trusted_proxy_count", 1)


def test_signup_quota(client, session, enabled):
    def post(chain, email):
        return client.post("/api/v1/companies", json={**SIGNUP, "email": email},
                           headers={"X-Forwarded-For": chain})

    first_ip = "2001:db8::1"
    assert post(first_ip, "one@example.org").status_code == 201
    assert post(first_ip, "one@example.org").status_code == 409  # 실패해도 시도 한 번을 쓴다.
    blocked = post("203.0.113.88, " + first_ip, "two@example.org")
    assert blocked.status_code == 429
    assert 1 <= int(blocked.headers["Retry-After"]) <= 300
    assert blocked.json()["error"] == {"code": "TOO_MANY_ATTEMPTS",
                                       "message": "가입 요청이 많습니다. 잠시 후 다시 시도해 주세요.", "details": None}
    assert post("2001:db8::2", "two@example.org").status_code == 201
    session.execute(text("UPDATE signup_rate_limits SET expires_at = now() - interval '1 second'"))
    session.commit()
    assert post(first_ip, "three@example.org").status_code == 201


def test_concurrent_signup_slots(engine, enabled):
    workers = 6
    barrier = Barrier(workers)

    def attempt(_):
        with Session(engine) as session:
            barrier.wait(timeout=15)  # 서로 다른 연결에서 같은 IP의 첫 행을 동시에 만든다.
            try:
                check_signup(request_with("198.51.100.99"), session)
            except AppError as exc:
                return exc.status
            return 200

    with ThreadPoolExecutor(max_workers=workers) as pool:
        assert sorted(pool.map(attempt, range(workers))) == [200, 200, 429, 429, 429, 429]


def post_from(client, chain, email):
    return client.post("/api/v1/companies", json={**SIGNUP, "email": email}, headers={"X-Forwarded-For": chain})


def test_daily_setting_rejects_negative():
    with pytest.raises(ValidationError):
        Settings(signup_rate_limit_daily_max=-1)


def test_spoofed_header_ignored_without_trusted_proxy(client, enabled, monkeypatch):
    monkeypatch.setattr(settings, "trusted_proxy_count", 0)  # 프록시를 믿지 않으면 헤더를 바꿔도 같은 접속자다.
    assert post_from(client, "198.51.100.1", "s1@example.org").status_code == 201
    assert post_from(client, "198.51.100.2", "s2@example.org").status_code == 201
    assert post_from(client, "198.51.100.3", "s3@example.org").status_code == 429


def test_daily_cap(client, session, enabled, monkeypatch):
    # 다른 테스트가 실제로 커밋한 회사가 있을 수 있으므로 오늘 이미 있는 수에 2를 더한 값을 상한으로 둔다.
    existing = session.scalar(text(
        "SELECT count(*) FROM companies"
        " WHERE created_at >= date_trunc('day', now() AT TIME ZONE 'Asia/Seoul') AT TIME ZONE 'Asia/Seoul'"))
    monkeypatch.setattr(settings, "signup_rate_limit_daily_max", existing + 2)
    assert post_from(client, "192.0.2.1", "d1@example.org").status_code == 201
    assert post_from(client, "192.0.2.2", "d1@example.org").status_code == 409  # 실패한 가입은 하루 상한을 쓰지 않는다.
    assert post_from(client, "192.0.2.2", "d2@example.org").status_code == 201
    blocked = post_from(client, "192.0.2.3", "d3@example.org")  # 새 IP지만 오늘 상한을 다 썼다.
    assert blocked.status_code == 429
    assert 1 <= int(blocked.headers["Retry-After"]) <= 86400
    assert blocked.json()["error"]["message"] == "오늘 받을 수 있는 가입 신청이 모두 찼습니다. 내일 다시 시도해 주세요."
    session.execute(text("UPDATE companies SET created_at = created_at - interval '1 day'"))  # 날짜가 바뀐 것처럼
    session.commit()
    assert post_from(client, "192.0.2.3", "d3@example.org").status_code == 201


def test_daily_zero_blocks_all(client, enabled, monkeypatch):
    monkeypatch.setattr(settings, "signup_rate_limit_daily_max", 0)
    blocked = post_from(client, "192.0.2.9", "z@example.org")
    assert blocked.status_code == 429
    assert 1 <= int(blocked.headers["Retry-After"]) <= 86400
