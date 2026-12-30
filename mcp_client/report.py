"""투자 일기를 HTML 보고서로 만든다. 챗봇처럼 MCP 서버에 연결하지만, AI 없이 도구를 직접 부른다."""

import asyncio
import json
import sys
from html import escape
from pathlib import Path

from mcp import Client, StdioServerParameters

FOLDER = Path(__file__).resolve().parent.parent
SERVER = FOLDER / "mcp_server" / "server.py"
REPORT = FOLDER / "my_data" / "report.html"  # 실제 거래가 들어가므로 GitHub에 올리지 않는 폴더에 둔다

PAGE = """<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>투자 일기</title>
<style>
:root { color-scheme: light dark; --line: light-dark(#d9dde3, #3a3f47); --soft: light-dark(#5b6470, #a4acb8);
  --head: light-dark(#f3f5f8, #23272e); }
body { font: 15px/1.6 "Malgun Gothic", "Apple SD Gothic Neo", sans-serif; max-width: 1100px; margin: 0 auto;
  padding: 32px 20px 64px; background: light-dark(#fff, #17191d); color: light-dark(#1b1f24, #e8eaed); }
h1 { font-size: 26px; margin: 0; }
h2 { font-size: 19px; margin: 40px 0 8px; }
p { color: var(--soft); margin: 4px 0 12px; }
.wrap { overflow-x: auto; }
table { border-collapse: collapse; width: 100%; font-variant-numeric: tabular-nums; }
th, td { padding: 8px 10px; border-bottom: 1px solid var(--line); text-align: left; vertical-align: top; white-space: nowrap; }
th { background: var(--head); font-size: 13px; }
.num { text-align: right; }
.text { white-space: normal; min-width: 150px; }
input { font: inherit; padding: 8px 12px; width: 100%; max-width: 320px; box-sizing: border-box; margin-bottom: 12px;
  border: 1px solid var(--line); border-radius: 8px; background: transparent; color: inherit; }
</style>
</head>
<body>
<h1>투자 일기</h1>
<p>__SUMMARY__</p>
<h2>종목별로 돌아보기</h2>
<p>판 결과는 평균 구매가로 계산하고 수수료와 세금을 뺀 값입니다. 환율로 생긴 이익과 손해는 들어 있지 않습니다.</p>
<div class="wrap">__STOCKS__</div>
<h2>거래 내역</h2>
<input id="search" type="search" placeholder="종목, 증권사, 날짜, 이유로 찾기" aria-label="거래 찾기">
<p id="shown" aria-live="polite"></p>
<div class="wrap">__TRADES__</div>
<script>
const search = document.getElementById("search");
const rows = [...document.querySelectorAll("#trades tbody tr")];
function filter() {
  const word = search.value.trim().toLowerCase();
  let count = 0;
  for (const row of rows) {
    row.hidden = !row.textContent.toLowerCase().includes(word);
    if (!row.hidden) count++;
  }
  document.getElementById("shown").textContent = count + "건";
}
search.addEventListener("input", filter);
filter();
</script>
</body>
</html>
"""


def plain(quantity: float) -> str:
    """1.500000은 1.5로, 2.000000은 2로 적는다."""
    return f"{quantity:.6f}".rstrip("0").rstrip(".")


def table(name: str, columns: list[str], rows: list[dict], numbers: set[str], texts: set[str]) -> str:
    def style(column: str) -> str:
        return ' class="num"' if column in numbers else ' class="text"' if column in texts else ""

    head = "".join(f"<th{style(column)}>{escape(column)}</th>" for column in columns)
    body = "".join(
        "<tr>" + "".join(f"<td{style(column)}>{escape(str(row[column]))}</td>" for column in columns) + "</tr>"
        for row in rows
    )
    return f'<table id="{name}"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


async def call(mcp: Client, name: str, **arguments) -> dict:
    result = await mcp.call_tool(name, arguments)
    text = "\n".join(part.text for part in result.content if part.type == "text")
    if result.is_error:
        raise RuntimeError(text)
    return json.loads(text)


async def all_trades(mcp: Client) -> list[dict]:
    """find_trades는 한 번에 50건까지 준다. 더 있으면 가장 오래된 날짜부터 이어서 받는다."""
    trades: dict[int, dict] = {}
    total, end = None, ""
    while True:
        page = await call(mcp, "find_trades", end=end)
        total = page["찾은 거래 수"] if total is None else total
        before = len(trades)
        trades.update({trade["번호"]: trade for trade in page["거래"]})
        if len(trades) >= total or len(trades) == before:
            break
        end = page["거래"][-1]["날짜"]
    if len(trades) < total:
        print(f"주의: 하루 거래가 너무 많아 {total}건 중 {len(trades)}건만 담았습니다.")
    return list(trades.values())


async def main() -> None:
    async with Client(StdioServerParameters(command=sys.executable, args=[str(SERVER)])) as mcp:
        trades = await all_trades(mcp)
        stocks = (await call(mcp, "review_trades"))["종목별"]
    if not trades:
        print("거래가 없습니다. 먼저 AI에게 '거래내역서 넣어 줘'라고 말하세요.")
        return
    for trade in trades:
        trade["이유와 생각"] = " / ".join(trade["메모"])
        trade["수량"] = plain(trade["수량"]) if trade["수량"] != "-" else "-"
    for stock in stocks:
        stock["기록상 남은 수량"] = plain(stock["기록상 남은 수량"])
    summary = f"{trades[-1]['날짜']} ~ {trades[0]['날짜']} · 종목 {len(stocks)}개 · 거래 {len(trades)}건"
    money = {"구매", "판매", "받은 배당", "수수료", "세금", "기록상 남은 수량"}
    html = PAGE.replace("__SUMMARY__", escape(summary))
    html = html.replace("__STOCKS__", table("stocks", list(stocks[0]), stocks, money, {"종목", "판 결과"}))
    columns = ["날짜", "증권사", "종류", "종목", "수량", "단가", "정산금액", "이유와 생각"]
    html = html.replace("__TRADES__", table("trades", columns, trades, {"수량", "단가", "정산금액"}, {"종목", "이유와 생각"}))
    REPORT.parent.mkdir(exist_ok=True)
    REPORT.write_text(html, encoding="utf-8")
    print(f"만들었습니다: {REPORT}")


if __name__ == "__main__":
    asyncio.run(main())
