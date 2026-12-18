# LaTeX 写作与编译 Skill · 提交说明

**以下效果均为本地合成验证（ILLUSTRATIVE_SYNTHETIC_EXAMPLE_ONLY），不代表官方测试集得分。**

## 好任务

一篇论文改投时，作者需要能继续编辑的源码和一套能复查的修改记录。
导言区里一处宏包顺序变化，可能让引用失效。
漏掉一个百分号的转义，可能让整行实验条件消失。
表格也可能顺利编译，却把两个浓度值放反。
本作品把这些问题放进同一次迁移和交付流程。
输入可以是已有稿件，也可以是撰写新稿所需的原始材料。
交付保留主稿、章节、文献库、模板依赖与来源定位。
目标读者是维护多文件工程的科研作者、合作者与编辑。

## 好作品

在包根目录执行以下命令，全部指向包内，产物保留供评审检查。

~~~sh
python3 -B examples/run_minimal_demo.py --keep-out /tmp/latex_demo
python3 -B scripts/self_check.py
~~~

合成例先检查故障稿，再重放逐文件编辑并复核；附加 --stdlib-only 检查无外部工具路径。
真实任务从 SKILL.md 六步进入：Step 0 先落 schema-valid 的 partial 保底；
Step 1 盘点并生成计划、载荷与短稿骨架；Step 2 填实骨架并静态审计；
Step 3 编译，缺宏包、缺字体、缺引擎或连续 2 轮修复未收敛时硬停止转 partial；
Step 4–6 对账、导出并经八项门禁签发。
盘点按原相对路径保存输入，记录权限和 SHA-256；工单不参加实验表识别。
交付目录含 manuscript_src、六份标准产物、差异补丁和构建清单。
在交付目录运行 sh build.sh 可复跑；复杂宏与版面视觉质量仍需人工核验。

## 好效果

坏 `.tex` → 诊断 → 可编译稿对照（合成例，可用上方演示命令复核）：

|修复前|静态诊断|修复后|
|---|---|---|
|cleveref 先于 hyperref|cleveref_before_hyperref|重排顺序，cleveref 押后|
|eqnarray 对齐公式|deprecated_eqnarray|改用 align 按关系符对齐|
|表格声明 4 列实排 3 列|tabular_column_mismatch|恢复三线三列|
|scalebox 缩放表格|forbidden_table_scaling_mask|移除缩放改重排|
|label 在 caption 之前|label_before_caption|label 移到 caption 后|
|数字后裸 % 吞行|suspicious_percent_comment_swallow|转义为 \%|
|引用键未定义|undefined_citation|改用书目真实键 guide|
|模板缺 keywords|missing_template_field|导言区补齐必填项|

修复后由真实 pdfLaTeX+BibTeX 三遍收敛，compiled_preview 与逐轮哈希见演示产物。
partial 案例：--stdlib-only 或缺引擎时签发 partial，result.json 保留全部编辑与诊断，
uncertainty 明示编译未实测，不伪造编译成功。
八项门禁核查原件、锁、契约、事实、产物、报告、轨迹及状态，缺记录不计通过。
self_check.py 检查 35 份核心文本文件（含单行 GITHUB_URL.txt 共 36 份）。
两种模式的静态报告、编辑源码与来源对账指纹匹配 3/3。
没有 TeX 时只签发 partial，说明缺失环境，不中断可编辑交付。
对照与增益以平台固定案例和可核验记录为准，本文不预填任何榜单分数。
