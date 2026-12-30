"""용돈 기록 MCP 서버. 들어온 돈과 쓴 돈을 저장하고, 기간별로 찾아서 합계를 내 준다."""

import sqlite3
from datetime import date
from pathlib import Path
from typing import Literal

from mcp.server.mcpserver import MCPServer

DB = Path(__file__).resolve().parent / "money.db"

server = MCPServer("my-money")


def connect() -> sqlite3.Connection:
    """기록 파일을 연다. 없으면 새로 만든다."""
    conn = sqlite3.connect(DB)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS money ("
        "id INTEGER PRIMARY KEY, date TEXT, kind TEXT, amount INTEGER, category TEXT, memo TEXT)"
    )
    return conn


def check_date(text: str) -> str:
    """2026-12-30 모양의 날짜인지 확인한다. 비어 있으면 그대로 둔다."""
    return date.fromisoformat(text).isoformat() if text else ""


def total(rows: list[tuple], kind: str) -> int:
    return sum(row[2] for row in rows if row[1] == kind)


@server.tool()
def add_money(kind: Literal["수입", "지출"], amount: int, category: str, memo: str = "", day: str = "") -> str:
    """내 용돈 기록에 들어온 돈이나 쓴 돈을 한 건 저장한다. 돈을 받았거나 썼다고 말하면 쓴다.

    amount는 원 단위 양의 정수다. 예: 4천5백 원이면 4500. 금액을 말하지 않았으면 짐작하지 말고 먼저 물어본다.
    category는 식비, 간식, 교통, 문구, 취미, 용돈, 기타 중에서 고른다.
    memo에는 무엇에 썼는지 짧게 적는다. 계좌번호나 카드번호, 비밀번호는 적지 않는다.
    day는 2026-12-30 모양의 날짜다. 비워 두면 오늘이다.
    """
    if amount <= 0:
        return "저장하지 않음: 금액은 1원 이상이어야 한다."
    try:
        when = check_date(day) or date.today().isoformat()
    except ValueError:
        return "저장하지 않음: 날짜는 2026-12-30 모양이어야 한다."
    conn = connect()
    conn.execute(
        "INSERT INTO money (date, kind, amount, category, memo) VALUES (?, ?, ?, ?, ?)",
        (when, kind, amount, category, memo),
    )
    conn.commit()
    conn.close()
    return f"저장함: {when} {kind} {amount:,}원 ({category}) {memo}".strip()


@server.tool()
def find_money(start: str = "", end: str = "", words: list[str] | None = None) -> dict:
    """내 용돈 기록을 찾고 합계를 낸다. 얼마 썼는지, 어디에 썼는지, 얼마 남았는지 물으면 먼저 쓴다.

    start와 end는 2026-12-30 모양의 날짜이고 두 날짜를 모두 포함한다. 비워 두면 전체 기간이다.
    words를 넣으면 분류나 메모에 그 낱말이 든 기록만 찾는다. 뜻이 비슷한 낱말도 함께 넣는다. 예: ["카페", "커피", "음료"]
    합계는 직접 계산하지 말고 결과의 값을 그대로 쓴다. '남은 돈'은 기간이나 낱말과 상관없이 전체 기록으로 계산한 값이다.
    '기록'에는 최근 30건만 나오지만 합계에는 찾은 기록이 모두 들어간다. 찾은 기록이 0건이면 기록이 없다고 답한다.
    """
    try:
        start, end = check_date(start), check_date(end)
    except ValueError:
        return {"오류": "날짜는 2026-12-30 모양이어야 한다."}
    conn = connect()
    rows = conn.execute("SELECT date, kind, amount, category, memo FROM money ORDER BY date DESC, id DESC").fetchall()
    conn.close()

    words = [word for word in words or [] if word]
    found = [
        row
        for row in rows
        if (not start or row[0] >= start)
        and (not end or row[0] <= end)
        and (not words or any(word in f"{row[3]} {row[4]}" for word in words))
    ]
    by_category: dict[str, int] = {}
    for _, kind, amount, category, _ in found:
        if kind == "지출":
            by_category[category] = by_category.get(category, 0) + amount
    return {
        "오늘": date.today().isoformat(),
        "찾은 기록 수": len(found),
        "수입 합계": total(found, "수입"),
        "지출 합계": total(found, "지출"),
        "분류별 지출": dict(sorted(by_category.items(), key=lambda item: -item[1])),
        "남은 돈": total(rows, "수입") - total(rows, "지출"),
        "기록": [dict(zip(("날짜", "종류", "금액", "분류", "메모"), row)) for row in found[:30]],
    }


if __name__ == "__main__":
    server.run()
