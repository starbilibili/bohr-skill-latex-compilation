# 迁移清单

先确认实际投稿版本、主文件目录和编译引擎。用 --tree 找入口，核对源文件中的 documentclass、input、include、subfile 和书目路径。主稿集中加载宏包并定义命令。子文件按方法、结果、讨论组织，使用相对路径。不要删除模板版权与许可。

|目标类|逐项检查|
|---|---|
|article / ctexart|题名、作者、摘要及工单自定义关键词|
|IEEEtran|作者块、摘要、IEEEkeywords、双栏宽度，避免 geometry 与 caption 重写样式|
|acmart|匿名选项、作者与单位、摘要、keywords、会议字段和 CCS 要求|
|elsarticle|frontmatter、地址、abstract、keyword、期刊指定书目样式|
|revtex4-2|作者单位关联、摘要、分栏选项、期刊子样式|
|学位论文|本地类版本、封面、声明、中英文摘要、目录深度与字体|

## 顺序与互斥

~~~mermaid
graph LR
 Class --> Fonts --> Math --> Tables --> Links --> Cleveref
 Bibliography --> Links
~~~

pdfLaTeX 按模板选编码，XeLaTeX 与 LuaLaTeX 采用原生字体接口。避免叠加 inputenc 与 fontspec。先读类文件已加载的依赖，合并同名包选项。natbib 与 biblatex 分开选型。子图栈只选一种。hyperref 通常晚载，cleveref 放其后。minted 如需外部命令，应登记安全与复现限制。

plan 的 template_required_fields 使用命令名或环境名，单独记录模板要求的说明文字。源文件在 edited_src 下，主文件名用相对路径。只有当 safe_fixes 含 escape_percent 且显式传 --apply-safe-fixes 时才机械转义，先检查上下文。每次迁移核对标题层级、图表与书目出现顺序。
