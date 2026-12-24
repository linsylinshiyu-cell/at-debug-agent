# 本地目录维护

Skill 使用包内三个 JSON 文件。WorkBuddy 阅读目录和流程时无需运行维护脚本。目录维护者可用 Python 3.10 或更高版本运行脚本（不需要安装额外库）。

| 文件 | 用途 |
|---|---|
| `catalog/documents.json` | 按稳定的 `document_id` 和 `version` 登记 PDF。含相对根目录的文件名、主题、语言、页数、SHA-256、适用型号及页码和核对状态。 |
| `catalog/models.json` | 记录型号回包别名、系列、已观察固件、实际验证过的功能和资料引用。新增别名时以真实回包或已有资料为依据。 |
| `catalog/workflows.json` | 绑定功能、前置条件、流程说明及明确的文档版本和页码。实测结果单独记录。 |
| `catalog/command-pages.json` | 按文档 ID、版本和源 PDF 校验值记录指令名及候选页码。可随资料更新重新生成。 |

原始 PDF 由资料持有者保存在获准使用的本地目录。脚本读取 PDF 计算校验值，只写入目录元数据。三个 JSON 的 `schema_version` 当前为 1。

## 在 PowerShell 使用

以下均从 `skills/at-cmd` 运行。路径按实际资料位置替换。

```powershell
# 检查结构与引用。给出资料路径时，也检查缺失文件、未登记 PDF 和哈希变动。
python scripts/catalog.py check --pdf-dir ..\..\ASR

# 首次登记新资料。--topic 可重复，--pages 是可选的已确认 PDF 页数。
python scripts/catalog.py add quectel-example 1.0 "D:\资料\Example_V1.0.pdf" --title "示例手册" --topic "示例功能" --pages 20

# 修正某版本的可编辑元数据。补丁文件只包含实际需要修改的字段。
python scripts/catalog.py update quectel-example 1.0 "D:\资料\review.json"

# 新版本单独入库。旧版和原有流程引用保留。
python scripts/catalog.py upgrade quectel-example 1.1 "D:\资料\Example_V1.1.pdf" --from-version 1.0 --pages 22
```

`update` 允许修改 `title`、`topics`、`language`、`status`、`applicability`。扩展或修正适用范围后，补丁例如：

```json
{
  "status": "scope-reviewed",
  "applicability": {
    "models": ["从手册适用表核对的完整型号或系列"],
    "pdf_pages": [8, 9]
  }
}
```

页码以 PDF 封面为第 1 页。登记及升级默认状态是 `registered`，只表示资料可定位。核对适用表后才改为 `scope-reviewed`。基础目录录有部分篇目的适用表所在页，可从该页开始核对；空型号列表表示尚未登记经核对的适用型号。

升级后先比对适用型号、私有指令兼容性、回包与页码，再改需要升级的 `workflows.json` 来源引用与对应 Markdown 的具体步骤。仍依赖旧固件的流程可以继续引用旧版，并保留其原件。交付更新的 Skill 时，用这整个目录重新打包并导入 WorkBuddy。

## 更新指令页码

查询已生成的索引不需要原始 PDF 或额外 Python 库。扫描 PDF 需要本项目已使用的 `pypdf`，可改用项目根目录的虚拟环境 Python。索引存的是候选位置，查到命令后仍需核对适用原文。

```powershell
python scripts/find_pages.py find "AT+QIOPEN" --document-id quectel-lte-standard-a-tcpip --version 1.7
python scripts/find_pages.py find AT+QCFG=band --document-id quectel-ec200t-cn-at --version 1.0
python scripts/find_pages.py build --pdf-dir ..\..\ASR --document-id quectel-lte-standard-a-tcpip --version 1.7
```

构建命令可以省略 ID 和版本，重建所有登记版本的索引。按单一版本构建会保留其他版本的索引。源文件哈希不符时停止构建，避免把不同版本的页码混用。
