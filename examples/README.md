# 合成演练

从包根运行以下命令。每次在临时目录完成并清理。

~~~sh
python3 -B examples/run_minimal_demo.py
python3 -B examples/run_minimal_demo.py --stdlib-only
python3 -B examples/run_minimal_demo.py --engine xelatex
~~~

minimal_case 故意保留导言顺序、关键词、数学、宽表、标签、转义与引用错误。
minimal_case_replay.json 提供此例的编辑内容、计划、证据与报告草稿。
CSV 使用 UTF-8 和 GB18030 共有的 ASCII 编码范围，保留 CRLF。
演练先要求原稿审计失败，再重放已知编辑，检查六类结论与八项门禁。
模板允许缺 siunitx 时采用正体表头。pending 的 year 保留空缺。
静态路径报告 skipped_stdlib_only，真实构建依赖本机。sample_outputs 只示意接口。
该例没有使用正式测试数据，不应将其回放文件用于其他稿件。
