# 公式、表格和引用

多行等式把对齐符放在关系符之前。仅需一个编号时用 equation 套 split。逐行核对符号、上下标、负号、量纲、定义域与引用；删除编号前查找所有 eqref。声明 theorem、lemma 和 proof 的来源。公式的来源绑定应指向同一行的符号表达式。

~~~tex
\begin{align}
  y &= f(x) \label{eq:model}\\
  z &= g(y) \notag
\end{align}
~~~

以上仅示范语法。变量用数学斜体，算子用 \sin 或 \operatorname，单位用 siunitx 或 \mathrm。记录换算倍率和有效数字。表格先核对列语义，再数未转义的 &，跨列按 multicolumn 的宽度计。booktabs 的 top、mid、bottom 三线分别界定表头和数据。避免竖线与双横线。

优先缩短表头、将单位提至列名、用 tabularx 自动折行。双栏跨栏用 table*，跨页考虑 longtable 的重复表头。不要用缩放遮盖溢出。浮动体内先 caption 再 label，正文首次提及时核对引用对象和页码。

传统 BibTeX 核对 bibliography 与 bibliographystyle。biblatex 核对 addbibresource、backend 和 printbibliography。每个 cite 键应指向唯一来源，每个 ref 键应只有一个 label。专名如 {DNA} 用局部大括号保护。缺年或缺作者在待核清单写 key 和字段，禁止凭上下文猜 DOI。

数据行按来源列位置核验。选列或重排使位置改变时，每个移动的数值都在 provenance_bindings 中用 tex_column 指定目标列（从 1 起），并写 column_mapping_reason。例，原行 Na | 12.5 | 15.2 | 20 只展示终值和初值，TeX 行为 15.2 & 12.5，绑定如下。

~~~json
[
  {"item_type":"number","source_anchor":"lab_measurements.csv:p1:l2","quote":"15.2","tex_location":"main.tex:8","tex_value_or_citation":"15.2","tex_column":1,"column_mapping_reason":"省略离子和体积，终值从第3列移至第1列"},
  {"item_type":"number","source_anchor":"lab_measurements.csv:p1:l2","quote":"12.5","tex_location":"main.tex:8","tex_value_or_citation":"12.5","tex_column":2}
]
~~~

从底稿新建书目时，逐字段核对参考区原文。参考区的年份不能为实验指标作证。用 \includegraphics{fig.pdf} 引入原始插图，静态审计会从快照复制并核验文件。BibTeX 返回 1 时须有警告、无阻断错误且生成有效书目，随后仍需通过收敛和预览检查。
