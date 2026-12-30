# 용돈 기록 MCP

받은 돈과 쓴 돈을 말로 기록하고, "이번 달에 얼마 썼어?"라고 물어볼 수 있는 MCP 서버와 챗봇입니다.
AI는 내가 돈을 얼마나 썼는지 혼자서는 알 수 없어서 만들었습니다.

| 폴더 | 하는 일 |
|---|---|
| `mcp_server/` | 도구를 가진 쪽. 용돈을 기록하고 찾는 도구 두 개 |
| `mcp_client/` | 도구를 쓰는 쪽. 서버에 연결해서 AI가 도구를 쓰게 하는 챗봇 |

| 도구 | 하는 일 |
|---|---|
| `add_money` | 수입이나 지출 한 건을 저장한다 |
| `find_money` | 기간이나 낱말로 기록을 찾고 합계, 분류별 지출, 남은 돈을 알려 준다 |

기록은 내 컴퓨터의 `mcp_server/money.db`에 저장되고, GitHub에는 올라가지 않습니다.
다만 AI에게 물어보면 찾은 기록이 그 AI 서비스로 전달되니 계좌번호나 비밀번호는 적지 마세요.

## 설치

파이썬 3.10 이상이 필요합니다.

Windows (PowerShell)

```powershell
git clone https://github.com/imdakyung/my-money-mcp
cd my-money-mcp
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

macOS

```bash
git clone https://github.com/imdakyung/my-money-mcp
cd my-money-mcp
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

## 1. 챗봇에서 쓰기

```powershell
.venv\Scripts\python mcp_client\chat.py
```

macOS는 `.venv/bin/python mcp_client/chat.py`입니다.

짓다 AI 키를 붙여넣고 말합니다. 키는 화면에 보이지 않고, 파일에도 저장하지 않습니다.

- "용돈 5만 원 받았어"
- "카페에서 4500원 썼어"
- "이번 달에 얼마 썼고 얼마 남았어?"

## 2. Claude Code에서 쓰기

Windows (PowerShell)

```powershell
claude mcp add --scope user my-money -- "$PWD\.venv\Scripts\python.exe" "$PWD\mcp_server\server.py"
```

macOS

```bash
claude mcp add --scope user my-money -- "$PWD/.venv/bin/python" "$PWD/mcp_server/server.py"
```

Claude Code를 껐다 켜고 `/mcp`에서 `my-money`를 확인한 뒤 "내 용돈 기록에서 이번 달 지출을 찾아 줘"라고 물어봅니다.
챗봇에서 저장한 기록도 함께 나옵니다.

연결 끊기: `claude mcp remove --scope user my-money`

## 참고

[my-mcp-lab](https://github.com/pekopekopekopayo/my-mcp-lab)의 구조를 참고했고, 챗봇 코드는 그 저장소의 것을 고쳐 썼습니다.
