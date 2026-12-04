"""회사 가입 시도 횟수는 가입 트랜잭션보다 먼저 확정한다."""

import hmac
from datetime import datetime, time, timedelta
from ipaddress import IPv6Address, ip_address
from math import ceil

from fastapi import Request
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.clock import SEOUL
from app.config import settings
from app.errors import AppError
from app.models import Company


def normalize_ip(value: str) -> str:
    if "%" in value:  # 인터페이스 식별자는 프록시 IP 목록의 일부가 아니다.
        raise ValueError("scoped IP")
    address = ip_address(value.strip())
    if isinstance(address, IPv6Address) and address.ipv4_mapped:
        return str(address.ipv4_mapped)  # IPv4의 두 표기를 한 주소로 센다.
    return str(address)


def client_ip(request: Request, trusted: int) -> str:
    if trusted:
        headers = request.headers.getlist("x-forwarded-for")
        if len(headers) == 1:  # 중복 헤더는 해석이 모호하다.
            try:
                chain = [normalize_ip(part) for part in headers[0].split(",")]
                return chain[-trusted]  # 오른쪽에서 검증된 홉 수만 거슬러 간다.
            except (ValueError, IndexError):
                pass
    try:
        return normalize_ip(request.client.host) if request.client else "unknown"
    except ValueError:
        return "unknown"  # 소켓 주소를 알 수 없는 요청도 한도를 공유한다.


def check_signup(request: Request, db: Session) -> None:
    if not settings.signup_rate_limit_enabled:
        return
    address = client_ip(request, settings.trusted_proxy_count)
    key = hmac.digest(settings.secret_key.encode(), f"signup:{address}".encode(), "sha256")
    # PK 충돌 시 PostgreSQL이 같은 IP의 갱신을 직렬화한다. 만료 시 새 창의 첫 시도로 바꾼다.
    accepted = db.scalar(text("""
        INSERT INTO signup_rate_limits AS s (ip_hash, attempts, expires_at)
        VALUES (:key, 1, now() + make_interval(secs => :seconds))
        ON CONFLICT (ip_hash) DO UPDATE SET
            attempts = CASE WHEN s.expires_at <= now() THEN 1 ELSE s.attempts + 1 END,
            expires_at = CASE WHEN s.expires_at <= now() THEN EXCLUDED.expires_at ELSE s.expires_at END
        WHERE s.expires_at <= now() OR s.attempts < :maximum
        RETURNING attempts
    """), {"key": key, "seconds": settings.signup_rate_limit_window_seconds,
           "maximum": settings.signup_rate_limit_max_attempts})
    if accepted is None:
        # 충돌 행의 잠금을 가진 동안 실제 만료까지 남은 시간을 읽는다.
        remaining = db.scalar(text("""
            SELECT EXTRACT(EPOCH FROM expires_at - clock_timestamp())
            FROM signup_rate_limits WHERE ip_hash = :key
        """), {"key": key})
        db.rollback()
        raise AppError(429, "TOO_MANY_ATTEMPTS", "가입 요청이 많습니다. 잠시 후 다시 시도해 주세요.",
                       headers={"Retry-After": str(max(1, ceil(remaining)))})
    check_daily_cap(db)  # IP 검사를 통과한 요청만 본다. 막히면 이 IP의 시도도 롤백된다.
    db.commit()  # 뒤에서 회사 생성이 실패해도 가입 시도는 남긴다.


def check_daily_cap(db: Session) -> None:
    """서비스 전체 하루(서울 날짜) 가입 상한. 시도가 아니라 실제로 만들어진 회사 수를 센다.

    실패한 시도(이메일 중복 등)로 상한을 채워 그날 정상 가입을 막을 수 없게 하려는 것이다.
    0은 "끔"이 아니라 "가입 전부 막음"(긴급 차단)이다. 제한을 끄려면 SIGNUP_RATE_LIMIT_ENABLED=false.
    """
    now = datetime.now(SEOUL)
    today = datetime.combine(now.date(), time(), SEOUL)  # 서울 오늘 0시
    # shortcut: 잠금 없이 세므로 동시에 들어온 가입 수만큼 상한을 넘을 수 있다, 정확히 막아야 하면 advisory lock 을 건다
    created = db.scalar(select(func.count()).select_from(Company).where(Company.created_at >= today))
    if created >= settings.signup_rate_limit_daily_max:
        db.rollback()
        wait = ceil((today + timedelta(days=1) - now).total_seconds())  # 서울 자정까지
        raise AppError(429, "TOO_MANY_ATTEMPTS", "오늘 받을 수 있는 가입 신청이 모두 찼습니다. 내일 다시 시도해 주세요.",
                       headers={"Retry-After": str(max(1, wait))})
