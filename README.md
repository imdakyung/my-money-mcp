# 투자 일기 MCP

거래내역서에서 주식 거래를 읽어 정리하고, 왜 사고팔았는지 적어 두었다가 돌아보는 MCP 서버와 챗봇입니다.
거래내역서에는 무엇을 언제 샀는지만 있고 **왜 샀는지는 없습니다.** AI도 혼자서는 모르는 나만의 기록이라 만들었습니다.

| 폴더 | 하는 일 |
|---|---|
| `mcp_server/` | 도구를 가진 쪽. 거래를 넣고, 찾고, 돌아보는 도구 여섯 개 |
| `mcp_client/` | 도구를 쓰는 쪽. 서버에 연결해서 AI가 도구를 쓰게 하는 챗봇 |
| `my_data/` | 거래내역서를 넣는 곳. 직접 만들고, GitHub에는 올라가지 않음 |

| 도구 | 하는 일 |
|---|---|
| `import_trades` | `my_data`의 거래내역서에서 구매, 판매, 배당을 읽어 넣는다. 다시 넣어도 겹치지 않는다 |
| `sync_toss` | 토스증권 Open API에서 새 거래를 바로 가져온다. 조회만 하고 주문은 하지 못한다 |
| `find_trades` | 기간, 종목, 종류, 증권사로 거래와 적어 둔 이유를 찾는다 |
| `find_rate` | 거래한 날의 달러 환율을 찾고, 달러 거래가 원화로 얼마였는지 계산한다 |
| `save_note` | 거래 하나에 사고판 이유나 돌아본 생각을 적는다 |
| `review_trades` | 종목별로 판 결과, 배당, 수수료, 세금을 정리한다 |

## 설치

파이썬 3.10 이상이 필요합니다.

Windows (PowerShell)

```powershell
git clone https://github.com/imdakyung/my-money-mcp
cd my-money-mcp
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
mkdir my_data
```

macOS

```bash
git clone https://github.com/imdakyung/my-money-mcp
cd my-money-mcp
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
mkdir my_data
```

거래내역서를 `my_data`에 넣습니다.

| 증권사 | 넣는 방법 |
|---|---|
| 토스증권 | 거래내역서 PDF를 그대로 넣는다 |
| 미래에셋증권 | 거래내역증명서 PDF의 거래 부분을 복사해 `미래에셋_거래내역.txt`에 붙여넣는다. 첫 거래부터 날짜 순서대로 넣는다 |

PDF는 암호가 없는 파일이어야 합니다.

### 토스증권 자동으로 가져오기 (선택)

1. 토스증권 PC 웹의 설정 > Open API에서 키를 발급받고, 허용 IP에 내 IP를 등록합니다.
2. 아래를 실행해 키를 넣습니다. macOS는 `.venv/bin/python mcp_server/toss.py`입니다.

```powershell
.venv\Scripts\python mcp_server\toss.py
```

3. AI에게 "토스에서 새 거래 가져와"라고 말합니다.

키는 파일이 아니라 컴퓨터의 암호 보관함(Windows 자격 증명 관리자, macOS 키체인)에 저장됩니다. **이 키로는 주문도 할 수 있으니 대화창이나 GitHub에 올리지 마세요.** 이 프로그램은 계좌 목록, 거래내역, 종목 이름 조회만 부릅니다. 키를 지우려면 끝에 `--delete`를 붙여 실행합니다.

## 1. 챗봇에서 쓰기

```powershell
.venv\Scripts\python mcp_client\chat.py
```

macOS는 `.venv/bin/python mcp_client/chat.py`입니다. 짓다 AI 키를 붙여넣고 말합니다.

- "거래내역서 넣어 줘"
- "4월에 뭘 샀어?"
- "그중 첫 번째는 실적이 좋아서 샀어. 이유로 적어 줘"
- "판 주식들 결과를 돌아보고 싶어"
- "이 주식 산 날 환율이 얼마였어?"

## 2. Claude Code에서 쓰기

Windows (PowerShell)

```powershell
claude mcp add --scope user my-money -- "$PWD\.venv\Scripts\python.exe" "$PWD\mcp_server\server.py"
```

macOS

```bash
claude mcp add --scope user my-money -- "$PWD/.venv/bin/python" "$PWD/mcp_server/server.py"
```

Claude Code를 껐다 켜고 "내 투자 일기에서 4월에 산 주식을 찾아 줘"라고 물어봅니다.

연결 끊기: `claude mcp remove --scope user my-money`

## 3. HTML 보고서로 보기

```powershell
.venv\Scripts\python mcp_client\report.py
```

macOS는 `.venv/bin/python mcp_client/report.py`입니다. 키가 필요 없습니다.
`my_data/report.html`이 만들어지고, 더블클릭하면 브라우저에서 열립니다. 거래나 이유를 추가한 뒤에는 다시 실행합니다.

## 알아 둘 점

- 토스증권은 달러 거래, 미래에셋증권은 원화 거래로만 확인했습니다. 다른 거래나 다른 증권사 파일은 맞지 않을 수 있습니다.
- 읽지 못했거나 수량, 합계가 맞지 않는 미래에셋 거래는 짐작하지 않고 `실패`로 알려 줍니다.
- 같은 종목도 증권사가 다르면 따로 계산하고, 원과 달러는 더하지 않습니다.
- 판 결과는 평균 구매가로 계산하고 수수료와 세금을 뺀 값입니다. 환율로 생긴 이익과 손해, 주식 분할은 계산하지 않습니다. 세금 신고에는 쓰지 마세요.
- 기준환율은 유럽중앙은행 값([Frankfurter](https://frankfurter.dev))이고, 증권사가 적용한 환율과 조금 다릅니다. 환율을 찾을 때 밖으로 보내는 것은 날짜뿐입니다.
- 토스증권에서 가져온 거래의 날짜는 결제일입니다. 거래내역서로 넣은 거래와는 종목, 수량, 금액으로 맞춰 보고 겹치지 않게 합니다.
- 지난 거래를 돌아보는 용도입니다. 무엇을 사고팔지 추천하지 않습니다.
- 이체와 환전, 이름, 계좌번호는 저장하지 않습니다. 기록은 내 컴퓨터의 `mcp_server/trades.db`에만 저장됩니다.
- 질문하면 찾은 거래의 종목과 금액이 그 AI 서비스로 전달됩니다.

## 참고

[my-mcp-lab](https://github.com/pekopekopekopayo/my-mcp-lab)의 구조를 참고했고, 챗봇 코드는 그 저장소의 것을 고쳐 썼습니다.
