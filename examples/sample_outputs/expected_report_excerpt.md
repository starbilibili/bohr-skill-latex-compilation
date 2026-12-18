# 示例报告节选 · ILLUSTRATIVE_SYNTHETIC_EXAMPLE_ONLY

本文件为合成示例节选（ILLUSTRATIVE_SYNTHETIC_EXAMPLE_ONLY），
取自 `examples/run_minimal_demo.py` 实际渲染的 `report.md` 七章结构，
不代表官方测试集结果；完整产物请用 `--keep-out DIR` 自行复跑查看。

## 1. 工程与模板（节选）

repair_and_migrate · 主稿 draft_broken.tex · 模板 article

| 文件 | 直接依赖 |
|---|---|
| draft_broken.tex | sections/methods.tex, refs.bib |
| sections/methods.tex | 无 |
| refs.bib | 无 |

## 2. 导言区与迁移（节选）

加载顺序：amsmath → booktabs → siunitx → hyperref → cleveref

| 宏包 | 来源 | 行 | 选项 |
|---|---|---|---|
| hyperref | draft_broken.tex | 4 | - |
| cleveref | draft_broken.tex | 5 | - |

## 3. 公式、单位与三线表（节选）

表格环境 1，逐项修改见 tex_diagnostics_matrix.csv。

坏 `.tex` 修复前后对照（合成例实测静态诊断 → 修复 → 编译收敛）：

| 修复前（draft_broken.tex 等） | 静态诊断 | 修复后 |
|---|---|---|
| cleveref 先于 hyperref 加载 | cleveref_before_hyperref | hyperref 提前，cleveref 押后 |
| 缺 keywords 模板必填项 | missing_template_field | 导言区补 keywords |
| `\begin{eqnarray}` 对齐公式 | deprecated_eqnarray | 改用 align 按关系符对齐 |
| 表格声明 4 列实排 3 列 | tabular_column_mismatch | 恢复三列三线表 |
| `\scalebox{0.6}` 缩放表格 | forbidden_table_scaling_mask | 移除缩放改重排 |
| label 置于 caption 之前 | label_before_caption | label 移到 caption 后 |
| 数字后裸 `%` 吞行 | suspicious_percent_comment_swallow | 转义为 `\%` |
| 引用键 undefined 未定义 | undefined_citation | 改用书目真实键 guide |

## 4. 引用与书目（节选）

引用键 1，交叉引用 2。

| 位置 | 类别 | 级别 | 摘要 |
|---|---|---|---|
| refs.bib:7 | missing_bib_field | advisory | pending:year |

## 5. 编译与复现（节选）

compiled_converged · pdflatex / bibtex · 3 轮 · 0 错误
复跑：sh build.sh；版本与逐轮哈希见 build_repro_manifest.json。

## 6. 来源、限制与人工确认（节选）

- 试验批次外尚未核实。
- pending: year missing（书目缺年，登记待人工确认）

## 7. 证据链与回滚（节选）

--rollback-verify 详见 tool_trace.json；manuscript_diff.patch 哈希见交付清单。

[C01] 链接宏包后加载智能引用。 draft_broken.tex:5
[C02] 保留质量公式并按关系符对齐。 sections/methods.tex:4
[C03] 正文引用报告指南。 sections/methods.tex:19
[C04] 构建入口为主稿，运行状态以清单为准。 draft_broken.tex:1
[C05] 钠浓度取自测量记录。 lab_measurements.csv:p1:l2
[C06] 适用范围限于试验批次。 source_facts.md:p1:l3
