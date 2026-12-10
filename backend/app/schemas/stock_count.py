"""재고 실사 일괄 조정 반영 요청 모양 (#420). 파일은 multipart 로, 아래 설정은 JSON 글자 한 칸(options)으로 받는다."""

from pydantic import BaseModel, ConfigDict, Field  # 모양 정의·검사 도구

from app.schemas.movements import (
    Reason,  # 조정 사유 규칙 (손으로 하는 조정과 같다: 공백만은 안 됨, 500자 이하)
)


class StockCountOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")  # 모르는 칸은 422

    reason: Reason  # 조정 사유 (필수, 예: "2026-12 월말 실사")
    expected_snapshot: str = Field(min_length=1, max_length=128)  # 미리보기에서 받은 재고 지문. 지금 재고와 다르면 아무것도 쓰지 않고 409
    exclude_problems: bool = False  # 문제 행을 빼고 반영할지
