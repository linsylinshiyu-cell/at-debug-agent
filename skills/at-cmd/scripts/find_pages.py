"""Find candidate PDF pages for an exact AT command; rebuild locally after manual updates."""

import argparse
import logging
import re
import sys
from pathlib import Path

from catalog import CATALOG, file_digest, load_json, validate, write_atomic


AT_COMMAND = re.compile(
    r"\bAT(?P<name>\s*[+%$^][A-Z][A-Z0-9_]{0,31}\b"
    r"|&[A-Z](?=\b|[0-9])|S[0-9]{1,3}\b|S(?=\s*<)"
    r"|D(?=\b|[0-9+*#<]|[PTW](?=[0-9+*#<]))|[AEHIOQVXZ](?=\b|[0-9]))",
    re.IGNORECASE | re.ASCII,
)
HEADINGS = re.compile(r"^\s*(?:\d+\.)+\d*\.?\s+")
TOC_ENTRY = re.compile(r"\.{4,}\s*\d+\s*$")
BARE_AT = re.compile(
    r"(?:只输入(?:了)?\s*AT\s*(?:标记|前缀)|(?:if\s+)?only\s+(?:the\s+)?[\x22']?AT\b)",
    re.IGNORECASE,
)
OPTION = re.compile(r'^\s*=\s*"([A-Za-z][A-Za-z0-9_./-]{0,40})"\s*(?=,|\?|\W|$)')
QUERY_OPTION = re.compile(r"^\s*=\s*([A-Za-z][A-Za-z0-9_./-]{0,40})\s*(?:,|\?|$)")
OPTION_COMMANDS = {
    "AT+QAUDCFG", "AT+QCFG", "AT+QESIM", "AT+QGPSCFG", "AT+QHTTPCFG",
    "AT+QICFG", "AT+QIMSXML", "AT+QMTCFG", "AT+QNWCFG", "AT+QSSLCFG",
}
QUOTES = str.maketrans({"“": '"', "”": '"', "＂": '"'})


def command_keys(text, match):
    command = "AT" + match["name"].upper().strip()
    yield command
    if command in OPTION_COMMANDS:
        option = OPTION.match(text[match.end():match.end() + 64])
        if option:
            yield f'{command}="{option[1].lower()}"'


def doc_key(document):
    return f"{document['document_id']}@{document['version']}"


def index_pdf(reader):
    commands = {}
    for page_number, page in enumerate(reader.pages, 1):
        text = page.extract_text().translate(QUOTES)
        matching = {
            key for match in AT_COMMAND.finditer(text) for key in command_keys(text, match)
        }
        if BARE_AT.search(text):
            matching.add("AT")
        headings = set()
        for line in text.splitlines():
            if line.strip().upper() == "AT":
                matching.add("AT")
            heading = HEADINGS.match(line)
            if not heading or TOC_ENTRY.search(line):
                continue
            token = AT_COMMAND.match(line, heading.end())
            if token:
                headings.update(command_keys(line, token))
        matching.update(headings)
        for command in matching:
            hit = commands.setdefault(command, {"sections": [], "pages": []})
            if command in headings:
                hit["sections"].append(page_number)
            hit["pages"].append(page_number)
    return dict(sorted(commands.items()))


def load_index(path):
    if not path.exists():
        return {"schema_version": 1, "documents": {}}
    index = load_json(path)
    if index.get("schema_version") != 1:
        raise ValueError("命令页码索引须使用 schema_version 1")
    return index


def select(records, args):
    return [doc for doc in records if (
        (not args.document_id or args.document_id == doc["document_id"])
        and (not args.version or args.version == doc["version"])
    )]


def build(records, index, root):
    from pypdf import PdfReader

    logging.getLogger("pypdf").setLevel(logging.ERROR)
    for doc in records:
        source = root / doc["file_name"]
        if file_digest(source) != doc["sha256"]:
            raise ValueError(f"PDF 内容与登记不符: {source.name}")
        reader = PdfReader(source)
        if doc["page_count"] is not None and len(reader.pages) != doc["page_count"]:
            raise ValueError(f"PDF 页数与登记不符: {source.name}")
        commands = index_pdf(reader)
        index["documents"][doc_key(doc)] = {
            "sha256": doc["sha256"],
            "commands": commands,
        }
        print(f"{doc_key(doc)}: {len(reader.pages)} 页，{len(commands)} 个候选指令名", flush=True)


def find(records, index, query):
    cleaned = query.strip().translate(QUOTES)
    match = AT_COMMAND.match(cleaned)
    if cleaned.upper() == "AT":
        command = "AT"
    elif match:
        keys = list(command_keys(cleaned, match))
        command = keys[-1]
        if len(keys) == 1 and command in OPTION_COMMANDS:
            option = QUERY_OPTION.match(cleaned[match.end():])
            if option:
                command = f'{command}="{option[1].lower()}"'
    else:
        raise ValueError('请提供指令名，例如 AT+QIOPEN 或 AT+QCFG="band"')
    hits = 0
    for doc in records:
        entry = index["documents"].get(doc_key(doc))
        if not entry or entry["sha256"] != doc["sha256"]:
            continue
        hit = entry["commands"].get(command)
        if hit:
            headings = ", ".join(map(str, hit["sections"])) or "无"
            pages = ", ".join(map(str, hit["pages"]))
            print(f"{doc_key(doc)} | {doc['file_name']} | {command} | "
                  f"候选章节页 {headings} | 出现页 {pages}")
            hits += 1
    if not hits:
        print(f"没有找到 {command} 的已索引页面；可按主命令或手册原文查找。")
    return 0 if hits else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=CATALOG)
    sub = parser.add_subparsers(dest="action", required=True)
    scan = sub.add_parser("build", help="重新提取指令名与候选页码，需要 pypdf")
    scan.add_argument("--pdf-dir", type=Path, required=True)
    lookup = sub.add_parser("find", help="查指定 AT 指令在手册出现的 PDF 页")
    lookup.add_argument("command")
    for command in (scan, lookup):
        command.add_argument("--document-id")
        command.add_argument("--version")
    args = parser.parse_args()
    records = validate(load_json(args.catalog / "documents.json"))
    filtered = select(records, args)
    if not filtered:
        raise ValueError("没有匹配所指定 ID 和版本的资料")
    path = args.catalog / "command-pages.json"
    index = load_index(path)
    if args.action == "find":
        return find(filtered, index, args.command)
    build(filtered, index, args.pdf_dir)
    write_atomic(path, index)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ModuleNotFoundError as exc:
        if exc.name != "pypdf":
            raise
        print("重建索引需要 pypdf，可使用项目已安装的 .venv Python。", file=sys.stderr)
        sys.exit(1)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"页码索引操作失败: {exc}", file=sys.stderr)
        sys.exit(1)
