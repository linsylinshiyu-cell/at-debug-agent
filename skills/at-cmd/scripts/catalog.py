"""Maintain the Skill's local document catalog. Uses only the Python standard library."""

import argparse
import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path


CATALOG = Path(__file__).resolve().parents[1] / "catalog"
FIELDS = {
    "document_id", "version", "file_name", "title", "topics", "language",
    "page_count", "sha256", "status", "applicability", "previous_version",
}
UPDATABLE = {"title", "topics", "language", "status", "applicability"}


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def file_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate(data):
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise ValueError("资料目录须使用 schema_version 1")
    records = data.get("documents")
    if not isinstance(records, list):
        raise ValueError("documents 必须为列表")
    keys = set()
    file_names = set()
    for record in records:
        if not isinstance(record, dict) or set(record) != FIELDS:
            raise ValueError("文档字段不完整或包含未知字段")
        doc_id, version = record["document_id"], record["version"]
        if not isinstance(doc_id, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", doc_id):
            raise ValueError(f"无效 document_id: {doc_id!r}")
        if not isinstance(version, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)+", version):
            raise ValueError(f"无效版本号: {version!r}")
        key = (doc_id, version)
        if key in keys:
            raise ValueError(f"文档 ID 和版本重复: {key}")
        keys.add(key)
        name = record["file_name"]
        if (not isinstance(name, str) or any(char in name for char in '/\\:\x00')
                or not name.lower().endswith(".pdf") or name.casefold() in file_names):
            raise ValueError(f"PDF 文件名无效或重复: {name!r}")
        file_names.add(name.casefold())
        if not isinstance(record["title"], str) or not record["title"].strip():
            raise ValueError(f"缺少标题: {key}")
        topics = record["topics"]
        if not isinstance(topics, list) or not topics or not all(
            isinstance(topic, str) and topic.strip() for topic in topics
        ):
            raise ValueError(f"至少填写一个功能标签: {key}")
        if record["language"] not in ("zh", "en", "other"):
            raise ValueError(f"无效语言: {key}")
        count = record["page_count"]
        if count is not None and (type(count) is not int or count < 1):
            raise ValueError(f"无效页数: {key}")
        if not isinstance(record["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", record["sha256"]):
            raise ValueError(f"无效 SHA-256: {key}")
        app = record["applicability"]
        if not isinstance(app, dict) or set(app) != {"models", "pdf_pages"}:
            raise ValueError(f"适用范围必须填写 models 与 pdf_pages: {key}")
        models, pages = app["models"], app["pdf_pages"]
        if not isinstance(models, list) or not all(isinstance(m, str) and m.strip() for m in models):
            raise ValueError(f"无效适用型号: {key}")
        if not isinstance(pages, list) or not all(
            type(p) is int and p >= 1 and (count is None or p <= count) for p in pages
        ):
            raise ValueError(f"无效适用表页码: {key}")
        if record["status"] not in ("registered", "scope-reviewed"):
            raise ValueError(f"无效文档状态: {key}")
        if record["status"] == "scope-reviewed" and (not models or not pages):
            raise ValueError(f"已核对适用范围的条目须提供型号和页码: {key}")
        previous = record["previous_version"]
        if previous is not None and not isinstance(previous, str):
            raise ValueError(f"无效前一版本: {key}")
    for record in records:
        version, previous = record["version"], record["previous_version"]
        if previous is not None and (
            (record["document_id"], previous) not in keys
            or tuple(map(int, previous.split("."))) >= tuple(map(int, version.split(".")))
        ):
            raise ValueError(f"前一版本不存在或版本顺序错误: {record['document_id']} {version}")
    return records


def verify_files(records, root):
    if not root.is_dir():
        raise ValueError(f"本地资料目录不存在: {root}")
    local_pdfs = {path.name for path in root.glob("*") if path.is_file() and path.suffix.lower() == ".pdf"}
    names = {record["file_name"] for record in records}
    missing = names - local_pdfs
    changed = {
        record["file_name"] for record in records
        if record["file_name"] in local_pdfs
        and file_digest(root / record["file_name"]) != record["sha256"]
    }
    extra = local_pdfs - names
    for title, group in (("缺少本机 PDF", missing), ("内容与登记不符", changed), ("尚未登记", extra)):
        for name in sorted(group):
            print(f"{title}: {name}")
    print(f"本机已匹配 {len(names) - len(missing) - len(changed)}/{len(names)} 份登记资料")
    return not (missing or changed or extra)


def verify_references(records, catalog):
    keys = {(doc["document_id"], doc["version"]): doc for doc in records}
    for file_name, collection in (("models.json", "models"), ("workflows.json", "workflows")):
        data = load_json(catalog / file_name)
        if data.get("schema_version") != 1:
            raise ValueError(f"{file_name} 的 schema_version 必须为 1")
        for item in data[collection]:
            for source in item["sources"]:
                key = (source["document_id"], source["version"])
                doc = keys.get(key)
                if doc is None or doc["status"] != "scope-reviewed":
                    raise ValueError(f"{file_name} 引用的版本缺失或适用范围未核对: {key}")
                for page in source["pdf_pages"]:
                    if type(page) is not int or page < 1 or (
                        doc["page_count"] is not None and page > doc["page_count"]
                    ):
                        raise ValueError(f"{file_name} 引用页码无效: {key}, {page}")
            if collection == "workflows":
                root = catalog.parent.resolve()
                guide = (root / item["reference"]).resolve()
                if not guide.is_relative_to(root / "references") or not guide.is_file():
                    raise ValueError(f"流程文件无效: {item['reference']}")
                section = item.get("section")
                if section and section not in guide.read_text(encoding="utf-8"):
                    raise ValueError(f"流程章节不存在: {item['reference']} / {section}")


def write_atomic(path, data):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as stream:
            temporary = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=CATALOG, help="存放三个目录 JSON 的路径")
    sub = parser.add_subparsers(dest="action", required=True)
    check = sub.add_parser("check", help="校验目录、流程引用及可选的本机 PDF")
    check.add_argument("--pdf-dir", type=Path)
    for action, help_text in (
        ("add", "给新文档 ID 登记首个版本"),
        ("upgrade", "给已有文档 ID 追加新版本，保留旧版本和原有引用"),
    ):
        command = sub.add_parser(action, help=help_text)
        command.add_argument("document_id")
        command.add_argument("version")
        command.add_argument("pdf", type=Path)
        command.add_argument("--title")
        command.add_argument("--topic", action="append")
        command.add_argument("--language", choices=("zh", "en", "other"))
        command.add_argument("--pages", type=int)
        if action == "upgrade":
            command.add_argument("--from-version", required=True)
    update = sub.add_parser("update", help="用 JSON 补丁修正标题、主题、语言或适用范围")
    update.add_argument("document_id")
    update.add_argument("version")
    update.add_argument("patch", type=Path)
    args = parser.parse_args()
    path = args.catalog / "documents.json"
    data = load_json(path)
    records = validate(data)
    if args.action == "check":
        verify_references(records, args.catalog)
        print(f"目录有效：{len(records)} 个文档版本")
        return 0 if args.pdf_dir is None or verify_files(records, args.pdf_dir) else 1

    versions = {record["version"]: record for record in records if record["document_id"] == args.document_id}
    if args.action == "update":
        if args.version not in versions:
            raise ValueError("待修正的文档版本不存在")
        patch = load_json(args.patch)
        if not isinstance(patch, dict) or not patch or set(patch) - UPDATABLE:
            raise ValueError("补丁仅接受 title、topics、language、status、applicability")
        versions[args.version].update(patch)
    else:
        if args.version in versions:
            raise ValueError("该版本已登记；修正元数据请用 update")
        parent = None
        if args.action == "add":
            if versions:
                raise ValueError("该文档 ID 已登记；登记新版本请用 upgrade")
            if not args.title or not args.topic:
                raise ValueError("add 需要 --title 和至少一个 --topic")
        else:
            parent = versions.get(args.from_version)
            if parent is None:
                raise ValueError("--from-version 未登记")
        if args.pdf.suffix.lower() != ".pdf":
            raise ValueError("资料文件必须为 PDF")
        with args.pdf.open("rb") as stream:
            if not stream.read(5).startswith(b"%PDF-"):
                raise ValueError("文件没有有效的 PDF 文件头")
        records.append({
            "document_id": args.document_id,
            "version": args.version,
            "file_name": args.pdf.name,
            "title": args.title if args.title is not None else parent["title"],
            "topics": args.topic if args.topic is not None else parent["topics"],
            "language": args.language or (parent["language"] if parent else "zh"),
            "page_count": args.pages,
            "sha256": file_digest(args.pdf),
            "status": "registered",
            "applicability": {"models": [], "pdf_pages": []},
            "previous_version": parent["version"] if parent else None,
        })
    validate(data)
    verify_references(records, args.catalog)
    write_atomic(path, data)
    print(f"{args.action}: {args.document_id} V{args.version}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"目录操作失败: {exc}", file=sys.stderr)
        sys.exit(1)
