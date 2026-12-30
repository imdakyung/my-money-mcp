"""토스증권 Open API에서 거래내역을 가져온다. 조회만 하고, 주문하는 기능은 넣지 않는다.

키 저장: python mcp_server/toss.py
키 삭제: python mcp_server/toss.py --delete
"""

import getpass
import hashlib
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter

import keyring

BASE_URL = "https://openapi.tossinvest.com"
KEY_NAME = "my-money-mcp-toss"  # 컴퓨터의 암호 보관함(Windows 자격 증명 관리자, macOS 키체인)에 적히는 이름
# 이 키로는 주문도 할 수 있다. 그래서 아래 세 가지 조회 말고는 부르지 못하게 막는다
ALLOWED = {"/api/v1/accounts", "/api/v1/transactions", "/api/v1/stocks"}
KINDS = {"BUY": "구매", "SELL": "판매", "DIVIDEND": "배당"}


class TossError(Exception):
    """사용자에게 그대로 보여 줘도 되는 오류. 키는 절대 넣지 않는다."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """다른 주소로 넘어가면서 키가 새지 않게 한다."""

    def redirect_request(self, *args):
        return None


def send(request: urllib.request.Request) -> dict:
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=20) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        reasons = {
            400: "요청이 잘못됐다",
            401: "키가 맞지 않거나 만료됐다. 키를 다시 저장한다",
            403: "허용되지 않았다. 토스증권 PC 웹의 설정 > Open API > 허용 IP 관리에 지금 IP가 있는지 확인한다",
            429: "너무 자주 불렀다. 잠시 뒤에 다시 한다",
        }
        raise TossError(f"토스증권 응답 {error.code}: {reasons.get(error.code, '잠시 뒤에 다시 한다')}") from None
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        raise TossError("토스증권에 연결하지 못했다. 인터넷을 확인한다") from None


def get_token() -> str:
    client_id = keyring.get_password(KEY_NAME, "client_id")
    client_secret = keyring.get_password(KEY_NAME, "client_secret")
    if not client_id or not client_secret:
        raise TossError("토스증권 키가 없다. 터미널에서 mcp_server/toss.py를 실행해 키를 저장한다. 키를 대화창에 적으면 안 된다")
    form = {"grant_type": "client_credentials", "client_id": client_id, "client_secret": client_secret}
    return send(urllib.request.Request(f"{BASE_URL}/oauth2/token", urllib.parse.urlencode(form).encode()))["access_token"]


def get(token: str, path: str, account: int | None = None, **params) -> dict | list:
    if path not in ALLOWED:
        raise TossError("허용하지 않은 기능이다")
    headers = {"Authorization": f"Bearer {token}"}
    if account is not None:
        headers["X-Tossinvest-Account"] = str(account)
    query = urllib.parse.urlencode({key: value for key, value in params.items() if value})
    return send(urllib.request.Request(f"{BASE_URL}{path}?{query}", headers=headers, method="GET"))["result"]


def fetch_trades() -> tuple[list[dict], Counter]:
    """결제가 끝난 주식 구매, 판매, 배당을 오래된 것부터 돌려준다. 건너뛴 것은 이유별로 센다."""
    token = get_token()
    items, skipped = [], Counter()
    for account in get(token, "/api/v1/accounts"):
        cursor = None
        while True:
            page = get(
                token, "/api/v1/transactions", account["accountSeq"], transactionTypes=",".join(KINDS), limit=100, cursor=cursor
            )
            items += [(account["accountSeq"], item) for item in page["transactions"]]
            cursor = page["nextCursor"]
            if not page["hasNext"] or not cursor:
                break
    chosen = []
    for account, item in items:
        if not item["settled"]:
            skipped["아직 결제되지 않은 거래"] += 1
        elif item["isCancellation"]:
            skipped["취소된 거래"] += 1
        elif item["assetClass"] != "STOCK" or item["transactionType"] not in KINDS:
            skipped["주식이 아닌 거래"] += 1
        else:
            chosen.append((account, item))
    chosen.sort(key=lambda pair: (pair[1]["settlementDate"], pair[1]["transactionTime"] or ""))

    names = {}
    symbols = sorted({item["symbol"] for _, item in chosen if item["symbol"]})
    for start in range(0, len(symbols), 50):
        for stock in get(token, "/api/v1/stocks", symbols=",".join(symbols[start : start + 50])):
            names[stock["symbol"]] = stock["name"] or stock["englishName"]

    trades, seen = [], Counter()
    for account, item in chosen:
        # 거래마다 붙는 번호가 없어서, 바뀌지 않는 내용으로 이름표를 만든다
        fields = ("transactionType", "isinCode", "settlementDate", "transactionTime", "quantity", "amount", "netAmount")
        raw = "|".join([str(account), *(str(item[field]) for field in fields)])
        seen[raw] += 1
        trades.append(
            {
                "key": "토스API " + hashlib.sha256(f"{raw}#{seen[raw]}".encode()).hexdigest(),
                "broker": "토스증권",
                "date": item["settlementDate"],
                "kind": KINDS[item["transactionType"]],
                "name": names.get(item["symbol"]) or item["symbol"] or item["isinCode"],
                "code": item["isinCode"] or item["symbol"],
                "currency": "달러" if item["currency"] == "USD" else "원",
                "quantity": float(item["quantity"] or 0),
                "price": float(item["filledPrice"] or 0),
                "amount": float(item["amount"]),
                "settled": float(item["netAmount"]),
                "fee": float(item["commission"] or 0),
                "tax": float(item["tax"] or 0),
                "rate": float(item["exchangeRate"]) if item["exchangeRate"] else None,
            }
        )
    return trades, skipped


def main() -> None:
    if "--delete" in sys.argv:
        for name in ("client_id", "client_secret"):
            if keyring.get_password(KEY_NAME, name):
                keyring.delete_password(KEY_NAME, name)
        print("이 컴퓨터에 저장한 키를 지웠습니다. 토스증권에서도 키를 삭제하면 더 안전합니다.")
        return
    print("토스증권 PC 웹의 설정 > Open API에서 받은 키를 붙여넣으세요. 화면에는 보이지 않습니다.")
    client_id = getpass.getpass("client_id: ").strip()
    client_secret = getpass.getpass("client_secret: ").strip()
    if not client_id or not client_secret:
        sys.exit("저장하지 않았습니다. 두 값을 모두 넣어야 합니다.")
    keyring.set_password(KEY_NAME, "client_id", client_id)
    keyring.set_password(KEY_NAME, "client_secret", client_secret)
    try:
        get(get_token(), "/api/v1/accounts")
    except TossError as error:
        sys.exit(f"키는 저장했지만 연결하지 못했습니다. {error}")
    print("저장했고, 토스증권에 연결되는 것도 확인했습니다.")


if __name__ == "__main__":
    main()
