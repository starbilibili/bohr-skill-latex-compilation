# 可复核的 LaTeX 写作与编译 · 1.0

在包根目录执行 `python3 -B examples/run_minimal_demo.py`。合成回放自动清理临时目录，输出三份 SHA-256 和实际状态。附加 `--keep-out /tmp/latex_demo` 可保留 `work/` 与 `output/` 全部产物并打印关键路径，供评审检查 report.md、result.json、CSV 与 compiled_preview。附加 --stdlib-only 可禁用本次回放的外部程序。自检见 scripts/self_check.py，它会主动对照两条路径。

## 3 步替换自己的输入数据

1. 把自己的工单与材料放进独立输入目录（如 `/input`）：`case.json`（含 case_id 与 output_contract）、`task.md`、稿件 `.tex/.bib` 或底稿、数据表与说明文件；不要改动包内示例。
2. 按 SKILL.md Step 0–1 运行 `tex_project_inventory.py --bootstrap` 与 `--emit-skeleton --scaffold-draft`，把生成的 `*_skeleton.json` 复制为终稿计划与载荷，只填真实值；Step 2 编辑 `edited_src` 工作副本。
3. 依次执行静态审计、编译、对账、回滚校验、导出与签发（下方流水线）；每步先看退出码，退 2 查对应工作报告，环境缺失按硬停止规则签发 partial。

## 依赖与边界

Python 3.10+，标准库即可进行静态核验。构建需 PATH 内有 TeX Live 的 pdflatex、xelatex 或 lualatex，按模板安装相应包和字体。使用 BibTeX 或 Biber 时也需安装对应程序。实际版本由每次探针记录。可选 Poppler 工具提供 PDF 文字与首页图，fc-list 提供字体清单。PDF 读取按 PyMuPDF、Poppler、pypdf、pdfminer.six、pdfplumber、内置解析器尝试。可用发行版软件管理器按需安装这些工具，运行时不会联网安装。两份 config 文件为 JSON 形式的 YAML 1.2，调整后重新审计。

工程副本隔离中间文件，禁止 shell escape。只对可信源码在独立低权限容器运行真实 TeX。工作目录隔离不提供操作系统安全沙箱。tool_runner.py 仅用于操作者给出的可信命令。输入、工作、输出使用不同目录。首次盘点会重建 edited_src 与快照，迭代时从静态审计继续。

## 从工单到交付

~~~sh
S=$PWD
D=$S/scripts
I=/input
W=/app/work
O=/app/output
C=$I/case.json
python3 -B "$D/tex_project_inventory.py" --bootstrap --input "$I" --case "$C" --work "$W" --output "$O"
python3 -B "$D/tex_project_inventory.py" --input "$I" --case "$C" --work "$W" --output "$O"
python3 -B "$D/tex_project_inventory.py" --work "$W" --emit-skeleton --scaffold-draft
python3 -B "$D/inspect_tex_source.py" --work "$W" --sources --limit 20
# 依据实际材料编辑工作副本与计划
python3 -B "$D/tex_structure_and_bib_auditor.py" --work "$W" --src "$W/edited_src" --plan "$W/edit_and_build_plan.json"
python3 -B "$D/tex_compiler_runner.py" --work "$W" --output "$O"
# 记录实际来源映射与短稿
python3 -B "$D/source_fact_reconciler.py" --work "$W" --payload "$W/tex_audit_payload.json"
python3 -B "$D/tex_compiler_runner.py" --work "$W" --rollback-verify
python3 -B "$D/contract_compiler.py" --case "$C" --work "$W" --output "$O" --append-missing-claims
python3 -B "$D/consistency_auditor.py" --case "$C" --work "$W" --output "$O"
~~~

先读 SKILL.md，再查 schemas 与 examples/minimal_case_replay.json 的键。步骤间由 Agent 负责语义写作和迭代。缺模板、缺字体、扫描件或无读取权限时在限制中明示。若只有底稿，补写主文件及真实书目。保留相对路径，避免动态输入。用 --projection 传 JSON 对象或文件补充专用字段。支持本地引用和常用 2020-12 约束，外部引用及自定义断言需人工处理。每一步先确认退出码，退 2 先查对应工作报告。

## 输出

|文件|用途|
|---|---|
|result.json|原契约及允许的扩展字段|
|report.md|七章说明与证据链|
|tex_diagnostics_matrix.csv|问题、根因与修复|
|fact_and_citation_audit.csv|逐项来源和待核字段|
|tool_trace.json|指令、哈希与还原结果|
|final_reply_brief.md|回复提要|

另交 manuscript_src/、build_repro_manifest.json、build.sh、manuscript_diff.patch。进入输出目录执行 sh build.sh，第一行打印新的临时构建目录。真实构建成功时检查 compiled_preview/。八门禁详见 work/gate_report.json，退 0 可能是环境受限的 partial。退 2 时保留富内容，修复根因后重新导出。运行期文件独立于本包。

标准库分词不展开任意 TeX 宏。复杂列类型、跨文件未配对环境、宏展开生成的数字和标签需逐项复核。对照锚点不能代替专业判断。复现须使用相同引擎、宏包、字体和输入。MIT 许可，外部软件及来稿沿用各自许可。
