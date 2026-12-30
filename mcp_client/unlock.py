"""암호가 걸린 거래내역서 PDF를 열어, 암호 없는 사본을 my_data에 만든다. 암호는 화면에 보이지 않고 저장하지도 않는다."""

import getpass
import sys
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as raw

OUTPUT = Path(__file__).resolve().parent.parent / "my_data"


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("사용법: python mcp_client/unlock.py 파일.pdf")
    source = Path(sys.argv[1])
    if not source.is_file():
        sys.exit(f"파일이 없습니다: {source}")
    password = getpass.getpass("PDF 암호 (화면에 안 보임): ").strip()
    try:
        pdf = pdfium.PdfDocument(source, password=password)
    except pdfium.PdfiumError:
        sys.exit("열지 못했습니다. 암호가 맞는지 확인하고 다시 실행하세요.")
    OUTPUT.mkdir(exist_ok=True)
    target = OUTPUT / f"{source.stem}_암호없음.pdf"
    pdf.save(target, flags=raw.FPDF_REMOVE_SECURITY)
    pages = len(pdf)
    pdf.close()
    print(f"만들었습니다 ({pages}쪽): {target}")


if __name__ == "__main__":
    main()
