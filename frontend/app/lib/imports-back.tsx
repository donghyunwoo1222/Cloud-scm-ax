import Link from "next/link"; // 화면 이동 링크

// 가져오기 3개 화면 맨 위의 "← 가져오기" 돌아가기 링크 (허브 /imports 로). 터치 영역 44px 이상
export function ImportsBack() {
  return (
    <p style={{ margin: 0 }}>
      <Link href="/imports" style={{ display: "inline-flex", alignItems: "center", minHeight: 44 }}>← 가져오기</Link>
    </p>
  );
}
