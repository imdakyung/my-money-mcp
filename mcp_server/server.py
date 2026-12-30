"""투자 일기 MCP 서버. 거래내역서에서 주식 거래를 읽어 정리하고, 왜 사고팔았는지 적어 두고 돌아보게 한다."""

import hashlib
import json
import re
import sqlite3
import urllib.error
import urllib.request
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Literal

import pdfplumber
import toss
from mcp.server.mcpserver import MCPServer

FOLDER = Path(__file__).resolve().parent
DB = FOLDER / "trades.db"
DATA_FOLDER = FOLDER.parent / "my_data"

# 거래내역서의 거래구분 중 저장할 것. 이체와 환전은 저장하지 않는다.
KINDS = {"구매": "구매", "판매": "판매", "외화증권배당금입금": "배당", "배당금입금": "배당"}
COLUMNS = ["환율", "거래수량", "거래대금", "정산금액", "단가", "수수료", "거래세", "제세금"]

server = MCPServer("my-money")


def connect() -> sqlite3.Connection:
    """기록 파일을 연다. 없으면 새로 만든다."""
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    conn.execute(
        "CREATE TABLE IF NOT EXISTS trades ("
        "id INTEGER PRIMARY KEY, key TEXT UNIQUE, broker TEXT, date TEXT, kind TEXT, name TEXT, code TEXT, currency TEXT, "
        "quantity REAL, price REAL, amount REAL, settled REAL, fee REAL, tax REAL, rate REAL)"
    )
    conn.execute("CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY, trade_id INTEGER, date TEXT, text TEXT)")
    conn.execute("CREATE TABLE IF NOT EXISTS rates (day TEXT PRIMARY KEY, published TEXT, rate REAL)")
    return conn


# ---- 토스증권 거래내역서 PDF 읽기 ----


def number(text: str) -> float:
    return float(re.sub(r"[($),]", "", text))


def pick(words: list[dict], edges: dict[str, float]) -> dict[str, float]:
    """숫자는 제목의 오른쪽 끝에 맞춰져 있다. 그 위치로 어느 칸의 숫자인지 찾는다."""
    values = {}
    for column, edge in edges.items():
        for word in words:
            if abs(word["x1"] - edge) < 4 and re.fullmatch(r"[\d,.]+\)?", word["text"]):
                values[column] = number(word["text"])
    return values


def read_pdf(path: Path) -> list[dict]:
    """거래내역서에서 구매, 판매, 배당을 꺼낸다. 달러 거래는 괄호 안의 달러 금액을 쓴다."""
    trades, seen = [], Counter()
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            lines: list[list[dict]] = []
            for word in sorted(page.extract_words(), key=lambda w: (w["top"], w["x0"])):
                if lines and abs(word["top"] - lines[-1][0]["top"]) < 3:
                    lines[-1].append(word)
                else:
                    lines.append([word])
            edges, name_start = {}, 0.0
            for index, line in enumerate(lines):
                line.sort(key=lambda w: w["x0"])
                texts = [word["text"] for word in line]
                if texts[0] == "거래일자":
                    edges = {word["text"]: word["x1"] for word in line if word["text"] in COLUMNS}
                    name_start = next(word["x0"] for word in line if word["text"].startswith("종목명"))
                    continue
                if len(texts) < 3 or not re.fullmatch(r"\d{4}\.\d\d\.\d\d", texts[0]) or texts[1] not in KINDS:
                    continue
                won = pick(line, edges)
                below = lines[index + 1] if index + 1 < len(lines) else []
                dollar = pick(below, edges) if below and below[0]["text"].startswith("($") else {}
                values = {**won, **dollar}
                limit = edges["환율"] - 30
                stock = " ".join(w["text"] for w in line[2:] if w["x0"] > name_start - 4 and w["x1"] < limit)
                match = re.fullmatch(r"(.+)\((\w+)\)", stock)
                if not match or not {"거래수량", "거래대금", "정산금액", "단가"} <= values.keys():
                    raise ValueError(f"{texts[0]} {texts[1]} 거래를 읽지 못함")
                # 같은 파일을 다시 넣어도 겹치지 않게, 줄 내용으로 이름표를 만든다
                raw = " ".join(texts + [word["text"] for word in below if dollar])
                seen[raw] += 1
                trades.append(
                    {
                        "key": hashlib.sha256(f"{raw}#{seen[raw]}".encode()).hexdigest(),
                        "broker": "토스증권",
                        "date": texts[0].replace(".", "-"),
                        "kind": KINDS[texts[1]],
                        "name": match[1],
                        "code": match[2],
                        "currency": "달러" if dollar else "원",
                        "quantity": won["거래수량"],
                        "price": values["단가"],
                        "amount": values["거래대금"],
                        "settled": values["정산금액"],
                        "fee": values.get("수수료", 0),
                        "tax": values.get("거래세", 0) + values.get("제세금", 0),
                        "rate": won.get("환율"),
                    }
                )
    return trades


# ---- 미래에셋증권 거래내역 텍스트 읽기 ----

MIRAE_KINDS = {"주식매수입고": "구매", "주식매도출고": "판매", "ETF/상장클래스 분배금입금": "배당"}
MIRAE_TOTALS = {"주식매수출금": "구매", "주식매도입금": "판매"}  # 하루 동안 사고판 합계
MIRAE_SKIP = ("이체입금", "이체출금", "이체송금", "예탁금이용료입금")
MIRAE_FIRST = re.compile(r"(\d{4}/\d\d/\d\d)(ETF/상장클래스 분배금입금|[가-힣]+)([A-Z][0-9A-Z]{6})?([\d, ]*)")
MIRAE_TRADE = re.compile(r"(\d+) \d+ ([\d,]+) (\d{1,3}(?:,\d{3})*)(\D.*)", re.DOTALL)
MIRAE_DIVIDEND = re.compile(r"(\d+) \d+(\D.*)\n([\d,]+)", re.DOTALL)


def mirae_blocks(text: str) -> list[list[str]]:
    """거래 하나씩 나눈다. 날짜로 시작하는 줄부터 다음 날짜 앞까지가 거래 하나다."""
    text = "\n" + text.replace("\r", "").replace("거래일자거래종류", "\n거래일자거래종류")
    blocks, seen = [], set()
    for block in re.split(r"\n(?=\d{4}/\d\d/\d\d)", text)[1:]:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        # 쪽이 바뀌면 제목 줄이 끼어든다
        lines = [line for line in lines if not line.startswith(("거래일자거래종류", "거래번호원번호"))]
        # 거래번호는 하루 안에서 겹치지 않는다. 같은 부분을 두 번 붙여넣었으면 하나만 쓴다
        name = (lines[0][:10], lines[1].split()[0] if len(lines) > 1 else lines[0])
        if name not in seen:
            seen.add(name)
            blocks.append(lines)
    return blocks


def read_mirae(path: Path) -> tuple[list[dict], list[str]]:
    """PDF에서 복사한 글에서 구매, 판매, 배당을 꺼낸다. 확실하지 않은 거래는 짐작하지 않고 실패로 알린다."""
    trades, failed = [], []
    held: Counter = Counter()  # 종목별로 지금까지 남은 수량
    sums: Counter = Counter()  # 날짜와 종류별 정산금액 합계
    for lines in mirae_blocks(path.read_text(encoding="utf-8")):
        first = MIRAE_FIRST.fullmatch(lines[0])
        label = first[2] if first else "알 수 없는 거래"
        where = f"{lines[0][:10]} {label}"
        numbers = [number(text) for text in first[4].split()] if first else []
        if label.startswith(MIRAE_SKIP) or (label == "배당세출금" and not numbers):
            continue
        day = lines[0][:10].replace("/", "-")
        body = "\n".join(lines[1:])
        if label in MIRAE_TOTALS:
            total = number(lines[1].split()[-1])
            if abs(sums[day, MIRAE_TOTALS[label]] - total) > 0.5:
                failed.append(f"{where}의 하루 합계가 거래와 맞지 않음. 빠진 거래가 있을 수 있음")
            continue
        if label not in MIRAE_KINDS or not first[3]:
            failed.append(f"{where}을 읽지 못함")
            continue
        kind, code = MIRAE_KINDS[label], first[3]
        quantity = price = fee = tax = 0.0
        if kind == "배당":
            match = MIRAE_DIVIDEND.fullmatch(body)
            if not match or len(numbers) != 2:
                failed.append(f"{where}을 읽지 못함")
                continue
            name = match[2]
            amount, settled = numbers[0], number(match[3])
            tax = amount - settled
        else:
            match = MIRAE_TRADE.fullmatch(body)
            if not match or len(numbers) not in (1, 2):
                failed.append(f"{where}를 읽지 못함")
                continue
            quantity, price, amount = number(match[2]), number(match[3]), numbers[-1]
            fee = numbers[0] if len(numbers) == 2 else 0.0
            if abs(quantity * price - amount) > 1:
                failed.append(f"{where}의 수량, 단가, 금액이 서로 맞지 않음")
                continue
            # 이름 뒤에 세금과 남은 수량이 붙어 있다. 0이면 비어 있다
            left = held[code] + (quantity if kind == "구매" else -quantity)
            name = match[4]
            shown = f"{left:,.0f}"
            if left > 0 and name.endswith(shown):
                name = name[: -len(shown)]
            elif left != 0:
                failed.append(f"{where} {code}의 남은 수량이 맞지 않음. 앞의 거래가 빠졌을 수 있음")
                continue
            if kind == "판매" and (paid := re.search(r"[\d,]+$", name.strip())):
                tax = number(paid[0])
                name = name.strip()[: -len(paid[0])]
            held[code] = left
            settled = amount + fee if kind == "구매" else amount - fee - tax
            sums[day, kind] += settled
        trades.append(
            {
                "key": f"미래에셋증권 {day} {match[1]} {code}",
                "broker": "미래에셋증권",
                "date": day,
                "kind": kind,
                "name": name.replace("\n", "").strip(),
                "code": code,
                "currency": "원",
                "quantity": quantity,
                "price": price,
                "amount": amount,
                "settled": settled,
                "fee": fee,
                "tax": tax,
                "rate": None,
            }
        )
    return trades, failed


# ---- 저장하기 ----


def twin(conn: sqlite3.Connection, trade: dict, used: set[int]) -> int | None:
    """거래내역서와 토스 API에 똑같이 있는 거래를 찾는다. 날짜 기준이 달라 며칠 어긋날 수 있다."""
    from_api = trade["key"].startswith("토스API")
    rows = conn.execute(
        "SELECT * FROM trades WHERE broker = '토스증권' AND kind = ? AND code = ? AND currency = ? "
        "AND (key LIKE '토스API%') != ? ORDER BY abs(julianday(date) - julianday(?)), id",
        (trade["kind"], trade["code"], trade["currency"], from_api, trade["date"]),
    )
    for row in rows:
        days = abs((date.fromisoformat(row["date"]) - date.fromisoformat(trade["date"])).days)
        if row["id"] in used or days > 7:
            continue
        if trade["kind"] == "배당":  # 세금을 빼기 전과 뺀 뒤 중 어느 금액인지 자료마다 다를 수 있다
            same = any(abs(a - b) < 0.011 for a in (row["amount"], row["settled"]) for b in (trade["amount"], trade["settled"]))
        else:
            same = abs(row["quantity"] - trade["quantity"]) < 1e-6 and abs(row["settled"] - trade["settled"]) < 0.011
        if same:
            return row["id"]
    return None


def add_trades(conn: sqlite3.Connection, trades: list[dict]) -> int:
    """새 거래만 넣고, 몇 건을 넣었는지 돌려준다."""
    added, used, matched = 0, set(), set()
    for trade in trades:
        if trade["key"] in matched or conn.execute("SELECT 1 FROM trades WHERE key = ?", (trade["key"],)).fetchone():
            continue
        if trade["broker"] == "토스증권" and (row_id := twin(conn, trade, used)):
            used.add(row_id)
            matched.add(trade["key"])
            continue
        conn.execute(
            "INSERT INTO trades (key, broker, date, kind, name, code, currency, quantity, price, amount, "
            "settled, fee, tax, rate) VALUES (:key, :broker, :date, :kind, :name, :code, :currency, :quantity, :price, "
            ":amount, :settled, :fee, :tax, :rate)",
            trade,
        )
        added += 1
    conn.commit()
    return added


# ---- 환율 ----


def get_rate(conn: sqlite3.Connection, day: str) -> tuple[str, float]:
    """그날의 1달러가 몇 원인지 찾는다. 쉬는 날이면 바로 앞 영업일 것이다. 밖으로 보내는 것은 날짜뿐이다."""
    if saved := conn.execute("SELECT published, rate FROM rates WHERE day = ?", (day,)).fetchone():
        return saved["published"], saved["rate"]
    request = urllib.request.Request(
        f"https://api.frankfurter.dev/v1/{day}?base=USD&symbols=KRW", headers={"User-Agent": "python-mcp-client"}
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        found = json.load(response)
    published, rate = found["date"], float(found["rates"]["KRW"])
    # 최근 날짜는 환율이 아직 안 나왔을 수 있어 저장해 두지 않는다
    if published == day or (date.today() - date.fromisoformat(day)).days > 7:
        conn.execute("INSERT OR REPLACE INTO rates VALUES (?, ?, ?)", (day, published, rate))
        conn.commit()
    return published, rate


# ---- 찾기와 계산 ----


def check_date(text: str) -> str:
    """2026-12-30 모양의 날짜인지 확인한다. 비어 있으면 그대로 둔다."""
    return date.fromisoformat(text).isoformat() if text else ""


def matches(row: sqlite3.Row, words: list[str] | None) -> bool:
    words = [word.lower() for word in words or [] if word]
    return not words or any(word in f"{row['name']} {row['code']}".lower() for word in words)


def same_broker(row: sqlite3.Row, broker: str) -> bool:
    return broker.replace("증권", "").strip() in row["broker"]


def in_period(row: sqlite3.Row, start: str, end: str) -> bool:
    return (not start or row["date"] >= start) and (not end or row["date"] <= end)


def tidy(value: float) -> float:
    return round(value, 6) + 0.0  # 0을 더하면 -0.0이 0.0이 된다


def money(value: float, currency: str) -> str:
    if currency == "환율":
        return f"{value:,.2f}원"
    return f"{value:,.2f}달러" if currency == "달러" else f"{value:,.0f}원"


def review(rows: list[sqlite3.Row], start: str, end: str) -> dict:
    """한 종목의 거래를 날짜순으로 따라가며 평균 구매가로 판 결과를 계산한다."""
    held = cost = result = 0.0
    skipped = 0
    count, sums = Counter(), Counter()
    for row in rows:
        inside = in_period(row, start, end)
        if inside:
            count[row["kind"]] += 1
            sums[row["kind"]] += row["settled"]
            sums["수수료"] += row["fee"]
            sums["세금"] += row["tax"]
        if row["kind"] == "구매":
            held += row["quantity"]
            cost += row["settled"]
        elif row["kind"] == "판매":
            if row["quantity"] > held + 1e-6:
                skipped += inside  # 산 기록이 없어 얼마에 샀는지 모르므로 결과에서 뺀다
                held = cost = 0.0
                continue
            part = cost * row["quantity"] / held
            held, cost = held - row["quantity"], cost - part
            if inside:
                result += row["settled"] - part
    currency = rows[0]["currency"]
    if not count["판매"]:
        outcome = "이 기간에 판 기록 없음"
    elif skipped == count["판매"]:
        outcome = "계산할 수 없음: 산 기록이 없음"
    else:
        outcome = money(result, currency)
        if skipped:
            outcome += f" (산 기록이 없는 판매 {skipped}번은 뺌)"
    return {
        "증권사": rows[0]["broker"],
        "종목": rows[-1]["name"],
        "구매": f"{count['구매']}번, {money(sums['구매'], currency)}",
        "판매": f"{count['판매']}번, {money(sums['판매'], currency)}",
        "판 결과": outcome,
        "받은 배당": money(sums["배당"], currency),
        "수수료": money(sums["수수료"], currency),
        "세금": money(sums["세금"], currency),
        "기록상 남은 수량": tidy(held),
    }


# ---- 도구 ----


@server.tool()
def import_trades() -> dict:
    """my_data 폴더의 거래내역서를 읽어 내 투자 일기에 넣는다. 거래내역서를 넣어 달라거나 새 파일을 추가했다고 하면 쓴다.

    PDF는 토스증권, 이름이 '미래에셋'으로 시작하는 txt는 미래에셋증권 거래내역으로 읽는다.
    구매, 판매, 배당만 저장한다. '실패'가 있으면 어떤 거래가 빠졌는지 꼭 알려 준다. 같은 파일을 여러 번 넣어도 겹치지 않는다.
    """
    files = sorted([*DATA_FOLDER.glob("*.pdf"), *DATA_FOLDER.glob("미래에셋*.txt")])
    if not files:
        return {"오류": "my_data 폴더에 거래내역서가 없다."}
    batch, found, failed = [], 0, []
    conn = connect()
    for number_, path in enumerate(files, 1):
        try:
            if path.suffix == ".txt":
                trades, missed = read_mirae(path)
                failed += [f"{number_}번째 파일: {reason}" for reason in missed]
            else:
                trades = read_pdf(path)
        except Exception as error:  # 한 파일이 잘못돼도 나머지는 넣는다
            failed.append(f"{number_}번째 파일: {error or type(error).__name__}")
            continue
        if not trades:
            failed.append(f"{number_}번째 파일: 구매, 판매, 배당 기록을 찾지 못함")
        found += len(trades)
        batch += trades
    added = add_trades(conn, batch)
    conn.close()
    return {"읽은 파일": len(files), "찾은 거래": found, "새로 넣은 거래": added, "이미 있던 거래": found - added, "실패": failed}


@server.tool()
def sync_toss() -> dict:
    """토스증권에서 새 거래를 바로 가져와 내 투자 일기에 넣는다. 토스 거래를 가져오거나 새로 고쳐 달라고 하면 쓴다.

    조회만 한다. 주식을 사고파는 기능은 없으니 주문을 부탁받으면 할 수 없다고 답한다.
    거래내역서로 이미 넣은 거래와는 겹치지 않는다. 날짜는 결제일이라 주문한 날보다 며칠 늦을 수 있다.
    키가 없다고 나오면 터미널에서 직접 저장하라고 알려 준다. 키를 대화창에 적어 달라고 하지 않는다.
    """
    try:
        trades, skipped = toss.fetch_trades()
    except toss.TossError as error:
        return {"오류": str(error)}
    conn = connect()
    added = add_trades(conn, trades)
    conn.close()
    return {"찾은 거래": len(trades), "새로 넣은 거래": added, "이미 있던 거래": len(trades) - added, "건너뜀": dict(skipped)}


@server.tool()
def find_rate(day: str = "", trade_id: int = 0) -> dict:
    """거래한 날의 달러 환율을 찾는다. 그날 환율이 얼마였는지, 달러 거래가 원화로 얼마였는지 물으면 쓴다.

    trade_id는 find_trades 결과의 '번호'다. 거래를 두고 물으면 trade_id를, 날짜만 물으면 day를 2026-12-30 모양으로 넣는다.
    '기준환율'은 유럽중앙은행이 하루 한 번 내는 값이다. 쉬는 날이면 바로 앞 영업일 값이고 '환율 날짜'에 나온다.
    '증권사 환율'은 거래내역에 적힌 값이다. 둘은 조금 다를 수 있으니 어느 환율인지 함께 말한다.
    """
    conn = connect()
    try:
        trade = conn.execute("SELECT * FROM trades WHERE id = ?", (trade_id,)).fetchone() if trade_id else None
        if trade_id and not trade:
            return {"오류": f"{trade_id}번 거래가 없다. find_trades로 번호를 확인한다."}
        day = trade["date"] if trade else check_date(day)
        if not day:
            return {"오류": "날짜나 거래 번호가 필요하다."}
        if not "1999-01-04" <= day <= date.today().isoformat():
            return {"오류": "1999년 1월 4일부터 오늘까지의 환율만 찾을 수 있다."}
        published, rate = get_rate(conn, day)
        written = conn.execute("SELECT DISTINCT rate FROM trades WHERE date = ? AND rate IS NOT NULL", (day,)).fetchall()
    except ValueError:
        return {"오류": "날짜는 2026-12-30 모양이어야 한다."}
    except (urllib.error.URLError, TimeoutError, KeyError):
        return {"오류": "환율을 가져오지 못했다. 인터넷을 확인하고 잠시 뒤에 다시 한다."}
    finally:
        conn.close()
    result = {
        "날짜": day,
        "환율 날짜": published,
        "기준환율": f"1달러 = {money(rate, '환율')}",
        "증권사 환율": [money(row["rate"], "환율") for row in written] or "거래내역에 없음",
    }
    if trade:
        result["거래"] = f"{trade['name']} {trade['kind']} {money(trade['settled'], trade['currency'])}"
        if trade["currency"] == "달러":
            used = trade["rate"] or rate
            result["원화로"] = f"약 {money(trade['settled'] * used, '원')} ({'증권사 환율' if trade['rate'] else '기준환율'}로 계산)"
    return result


@server.tool()
def find_trades(
    start: str = "",
    end: str = "",
    words: list[str] | None = None,
    kind: Literal["", "구매", "판매", "배당"] = "",
    broker: str = "",
) -> dict:
    """내 투자 일기에서 주식 거래와 적어 둔 이유를 찾는다. 언제 무엇을 사고팔았는지, 왜 샀는지 물으면 먼저 쓴다.

    start와 end는 2026-12-30 모양의 날짜이고 두 날짜를 모두 포함한다. 비워 두면 전체 기간이다.
    words에는 종목 이름을 넣는다. 한글과 영어 이름을 함께 넣는다. 예: ["애플", "Apple"]
    broker에는 증권사를 말했을 때만 이름을 넣는다. 예: 토스증권, 미래에셋증권
    최신 거래부터 50건까지 나온다. '메모'가 비어 있으면 이유를 적은 적이 없다고 답하고 짐작하지 않는다.
    """
    try:
        start, end = check_date(start), check_date(end)
    except ValueError:
        return {"오류": "날짜는 2026-12-30 모양이어야 한다."}
    conn = connect()
    rows = conn.execute("SELECT * FROM trades ORDER BY date DESC, id DESC").fetchall()
    found = [
        row
        for row in rows
        if in_period(row, start, end)
        and matches(row, words)
        and same_broker(row, broker)
        and (not kind or row["kind"] == kind)
    ]
    trades = [
        {
            "번호": row["id"],
            "날짜": row["date"],
            "증권사": row["broker"],
            "종류": row["kind"],
            "종목": row["name"],
            "수량": tidy(row["quantity"]) if row["quantity"] else "-",
            "단가": money(row["price"], row["currency"]) if row["price"] else "-",
            "정산금액": money(row["settled"], row["currency"]),
            "거래 때 환율": money(row["rate"], "환율") if row["rate"] else "-",
            "메모": [
                f"{note['date']}: {note['text']}"
                for note in conn.execute("SELECT date, text FROM notes WHERE trade_id = ? ORDER BY id", (row["id"],))
            ],
        }
        for row in found[:50]
    ]
    conn.close()
    return {"오늘": date.today().isoformat(), "찾은 거래 수": len(found), "거래": trades}


@server.tool()
def save_note(trade_id: int, text: str) -> str:
    """내 투자 일기의 거래 하나에 사고판 이유나 돌아본 생각을 적는다.

    trade_id는 find_trades 결과의 '번호'다. 번호를 모르면 먼저 find_trades로 찾는다.
    어느 거래인지 여러 개라 헷갈리면 사용자에게 물어본다. text에는 사용자가 말한 이유만 적고 지어내지 않는다.
    """
    if not text.strip():
        return "저장하지 않음: 적을 내용이 없다."
    conn = connect()
    row = conn.execute("SELECT * FROM trades WHERE id = ?", (trade_id,)).fetchone()
    if row:
        conn.execute(
            "INSERT INTO notes (trade_id, date, text) VALUES (?, ?, ?)", (trade_id, date.today().isoformat(), text)
        )
        conn.commit()
    conn.close()
    if not row:
        return f"저장하지 않음: {trade_id}번 거래가 없다. find_trades로 번호를 확인한다."
    return f"저장함: {row['date']} {row['name']} {row['kind']} - {text}"


@server.tool()
def review_trades(start: str = "", end: str = "", words: list[str] | None = None, broker: str = "") -> dict:
    """내 투자 일기를 종목별로 정리해 돌아본다. 얼마 벌고 잃었는지, 배당, 수수료, 세금이 얼마인지 물으면 쓴다.

    start와 end는 2026-12-30 모양의 날짜이고 두 날짜를 모두 포함한다. 비워 두면 전체 기간이다. words에는 종목 이름을 넣는다.
    broker에는 증권사를 말했을 때만 이름을 넣는다. 같은 종목도 증권사가 다르면 따로 계산한다. 원과 달러는 더하지 않는다.
    '판 결과'는 평균 구매가로 계산한 값이고 수수료와 세금은 이미 뺐다. 환율로 생긴 이익과 손해는 들어 있지 않다.
    산 기록이 없는 판매를 뺐다고 나오면 그 사실도 함께 알려 준다.
    아직 팔지 않은 주식의 지금 가격은 알 수 없다. 숫자는 직접 계산하지 말고 결과를 그대로 쓴다.
    지난 거래를 돌아보는 용도다. 무엇을 사거나 팔라고 추천하지 않는다.
    """
    try:
        start, end = check_date(start), check_date(end)
    except ValueError:
        return {"오류": "날짜는 2026-12-30 모양이어야 한다."}
    conn = connect()
    rows = conn.execute("SELECT * FROM trades ORDER BY date, id").fetchall()
    conn.close()
    stocks: dict[tuple, list[sqlite3.Row]] = {}
    for row in rows:
        stocks.setdefault((row["broker"], row["code"], row["currency"]), []).append(row)
    chosen = [
        group
        for group in stocks.values()
        if same_broker(group[0], broker)
        and any(matches(row, words) for row in group)
        and any(in_period(row, start, end) for row in group)
    ]
    return {"종목 수": len(chosen), "종목별": [review(group, start, end) for group in chosen]}


if __name__ == "__main__":
    server.run()
