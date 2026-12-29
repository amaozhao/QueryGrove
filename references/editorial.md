# 文章和页面的分阶段证据核查

按 [S01–S17 规则](../modules/blog/references/seo-checklist.md) 和 [页面优化指南](../modules/page/guide.md) 实际检查内容。由 Codex 整理已有证据，再用脚本发现漏项、冲突和未核实的保存状态。无需让用户手填 JSON。没有记录的检查保持未核验。任何插件分数都不能替代正文、保存和公开页面证据。

```sh
python3 -B scripts/run.py editorial examples/editorial.json
python3 -B scripts/editorial.py - < batch.json
```

[示例](../examples/editorial.json) 是一份合成的书目指南，模拟本地稿件及一处带片段的链接。不要把里面的核对结论或网址套入实际任务。脚本只读文件或标准输入，不访问网络、不读取凭据、不创建台账、不调用 CMS。退出 0 表示指定阶段记录满足结构要求，1 表示有缺口，2 表示输入无效。它无法确认人工摘录的真伪，也不能替代浏览器、CMS 回读或内容审核。

## 范围与台账

每个文件一站。顶层 `site` 是网站根 URL，包括实际部署子目录，`items` 是本批条目，`previous` 是可选的历史快照。没有目标站点的纯本地稿可省略 site 和 url，S05 仍需记录拟用 slug 与路径依据。不同地区或版本确有独立意图时，在 intent 说明真实差异。

- 每篇填稳定的 `key`（仅字母、数字、点、下划线和连字符）、`title`、独立的读者任务 `intent`、版本标识 `revision` 和目标 `stage`。使用不可变的文件摘要、保存版本号或已核对的修订编号。另有目标路径时，`url` 必须是同一部署路径下无私密参数的正式地址，草稿的拟用 URL 不是上线证明。
- 每项 `checks.S01` 至 `checks.S17` 有 `status`。可用 pass 通过、fix 需修正、unknown 未核验、na 不适用、pending 待上线。pass 需要本次实际检查各子项的 evidence 摘要，例如文件与段落、回读依据或响应字段，不能只填“通过”。na 与允许的 pending 必须给出具体 reason。即使尚未到该阶段，已发现的问题仍须填 fix。
- `previous` 使用相同的 key 并保留当时的 id、url、title、intent、revision、write 等已有字段。任一条 `write` 为 uncertain 或 sending 时优先人工对账，查清后更新当前恢复快照，保留历史原件。脚本不会重发。若源版本变化，逐项重新核验并在每条检查填写当前 revision，不让旧结论自动沿用。

## 证据与检查层次

| 阶段 | 所需规则及 evidence 字段 | 其他证据 |
|---|---|---|
| local 本地稿件 | S01 question、comparison；S02 sources、answer；S03 topic、wording；S04 title、description；S05 slug；S06 heading、outline | `layer` 默认为 source。S01–S10 对各阶段都适用 |
| local 链接与素材 | S07 context；S08 sources；S09 media、alt、placement；S10 social、author_date | 见下方链接规则。S10 要分开说明分享设置和作者日期，未要求并未输出的子项要注明实际核查依据 |
| draft 已保存稿件 | S11 body、fields；S13 state，均为 saved 层。S12 head、render 为 preview 层 | 记录 `id` 与独立重读的 `readback`。如预览只能核对正文，S12 可标 pending，并给 preview 层 render 和未验证最终 head 的原因 |
| published 公开内容 | 保留 S11、S13 保存证据，S12 改用 public 层。S14 http、robots；S15 canonical；S16 discovery；S17 schema 均用 public 层 | 提供已匿名核对的 `public` 对象。S14 不证明已被搜索引擎收录 |

- `readback` 必含 site、id、revision、state；提供 url 时必须回读其确定的正式路径。目标 state 默认与 stage 同名。待审或定时稿可显式填 pending、review、future 或 scheduled，公开内容可用 publish。无 CMS 的静态网站可用稳定的文件标识作 id，记录构建或重新打开文件后的实际读回。媒体、正文、字段和版本分别核对。
- `public` 记录 url、http、anonymous、visible、indexable、soft_404、canonical、schema。必须有匿名 200、可见且可索引、无软 404 的实证。规范地址默认自引用，另有已核实转载等策略时填 canonical_target 和 canonical_reason。只有查明没有结构化数据且不要求提供时，填 schema=false，S17 方可给理由标 na。
- S09 要在 `images.count` 记录实查数量。无图且项目明确 `images.required=false`，S09 才能给理由标 na。有图时核对实际 URL、规格、视觉效果、位置和 alt。涉及页面优化还要按项目检查移动布局、交互和表单，不能以此工具推定通过。

## 链接与恢复

`hrefs` 是从当前版本正文逐处提取的 HTTP(S) 链接原值和片段，保留相同链接的重复位置。再次打开 CMS 后重新采集。每个位置提供一条 `links` 记录，含 href、anchor、final、http、checked（YYYY-MM-DD）、method、proof、visible、soft_404、matches。相对地址按当前文章 URL 解析。若含片段，须记录 fragment_found=true。发生跳转时另记 redirect 解释完整链路，保留查询与片段。只填真实可复核的目标，不要把登录页、预览或失效地址作为成功证据。合法跨域跳转、受限资源或特殊用途需单独人工核验，工具保守拦截，不可为通过验收而删除链接。

若无链接，明确给出两个空数组与全文核对依据。没有外链且已核查清单时，S08 才可给理由标 na。链接验证的日期、方式和证据采用本次实际值，报告中避免私有路径和用户信息。

先看 `resume` 中的未完成 key，再看各条 conflicts、missing、fixes、pending。reconcile 表示先核对上次写入结果，resolve_conflict 表示站内 key、ID、路径、标题、意图或版本冲突，recheck_existing 表示复用既有对象核查。不要直接创建第二份。complete 仅指所选阶段的记录齐备；本地稿的保存项仍未核验，草稿的公开项仍待上线。输出不授予上线、发信或其他外部操作权限。
