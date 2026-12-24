"""本地检查文档目录和页码锚点，不导出手册正文。"""
from pypdf import PdfReader

from .catalog import PROFILE, PROFILES, ROOT


def main():
    source = ROOT / PROFILE["source"]
    total = 0
    files = sorted(source.parent.rglob("*.pdf"))
    for path in files:
        with path.open("rb") as stream:
            total += len(PdfReader(stream).pages)
    print(f"ASR: {len(files)} PDFs, {total} pages")
    for profile in PROFILES:
        source = profile["source"]
        checks = [(source, profile["model_page"], profile.get("document_model", profile["model"]))]
        for cmd, entry in profile["commands"].items():
            anchor = {"AT": "AT 标记", "AT+QICSGP=<contextID>": "AT+QICSGP=<contextID>"}.get(cmd, cmd)
            checks.append((entry.get("source", source), entry["pdf_page"], anchor))
            if "status_pdf_page" in entry:
                checks.append((source, entry["status_pdf_page"], "<stat>"))
        readers = {}
        for document, page, anchor in checks:
            if document not in readers:
                readers[document] = PdfReader(ROOT / document)
            reader = readers[document]
            text = reader.pages[page-1].extract_text()
            if anchor.replace(" ", "") not in "".join(text.split()):
                raise ValueError(f"{profile['model']} PDF {page} 未找到 {anchor}")
            print(f"{profile['model']} PDF {page} OK: {anchor}")


if __name__ == "__main__":
    main()
