# 已生效页面的效果复盘

用于复核新内容、旧页改动和 URL 迁移。用户只询问结果时，按其已授权范围读现有资料并报告；脚本全程离线，不发请求、不改站、不建调度。单独的上线后技术告警可按[审计和监测指南](../modules/audit/guide.md)执行。

## 先核实时间和范围

只针对已确认公开的版本记录实际生效时间。公开 URL、版本或核验记录、真实时间三者缺一时写待核。不要用文章撰写、提交、排期、送审、创建 CMS 草稿或抓取时间替代。仅有用户任务已完成、队列已投递或 `published` 标记时，脚本返回 `not_confirmed`。URL 可访问也不意味着已收录。

由 Codex 整理输入，不要求用户填 JSON。以 [合成样例](../examples/impact.json) 的结构为准，路径相对于 QueryGrove 根目录。也可从标准输入 `-` 读取。

```sh
python3 -B scripts/impact.py examples/impact.json
```

- 一次输入限一个 site（正式主机名）、property（GSC 资源，省略表示同域 sc-domain）、country 和 device。明确全站及全设备才写 GLOBAL、all。没有可核对的范围写 UNKNOWN。scope 可填同一组过滤条件的稳定标识。只比较同口径的 Web 搜索网页数据，按 page、byPage 和 America/Los_Angeles（PT）计算。查询与联合明细不得充当网页统计。
- as_of 是复核日，final_through 是 GSC 实际确认的最近完整截止日，均为 PT。无确证可省略 final_through，保留提醒，不能推测数据已到齐。
- changes 每条使用唯一 id、url、status、kind、effective_at、proof。url 使用已人工核对的同主机规范 URL，不带凭据、查询串或片段；若参数决定内容身份，保留原始区分，分开人工核查，不能强行去参数合并。proof 用不含隐私的版本号、公开核验记录号或站主确认依据。仅明确核对后填 status=live。effective_at 填有时区的 ISO 时间，如 `2026-11-02T07:30:00+08:00`，或已经确认的 PT 日期 `2026-11-01`。只有其他时区的日期而缺时刻，且可能跨 PT 日界时先核实。
- kind 为 update、new 或 migration。迁移需填 previous_url，旧页与新页分别展示，不计算直接增长。跨站迁移各做一份报告并保留迁移关系，避免混用资源。每次版本变更单独一条，保留旧版基线。confounders 可填同期活动、季节、其他改动等简短说明。脚本会标出同 URL 在前后 28 天内的其他已确认改动。

## 窗口与提醒

以实际生效日 T 为准。前窗 before 为 T−28 至 T−1，后窗 after 为 T+1 至 T+28，后续窗 followup 为 T+29 至 T+56，均含首尾，排除 T。提醒的 due 代表日历已到，未自动执行。

| 时间 | 人工检查 |
|---|---|
| T+7 | 核对访问、canonical、可索引性与关键链接。需核实收录时另取同 URL 的 GSC 索引记录 |
| T+28 | 确认窗内日期已齐、范围可比，再看曝光、点击、CTR、均位及同页目标事件 |
| T+56 | 可选复查第二个独立 28 天窗口，记录是否持续、是否出现新变化 |

只需要日程时可省略 windows。available_after_days 仅为截止日允许的后窗日历跨度，最多 28 天，不说明每一天都取到了数据。不能把已有滚动 28 天报告按比例折算为变更窗口。取数要严格命中各窗的 start、end。

## 指标与解释

- 在每条变更的 windows 下填写 before、after、followup，均可缺省。各窗需有 start、end、impressions、clicks 和 complete。只有已核实整窗无缺日、未截断、未混合筛选且不超 final_through 才填 complete=true。完整页面快照可取自 [GSC 文件流程](gsc.md) 的 page 行；需人工核实时间边界和完整性，page 或 url 与目标一致。未传的范围字段沿用顶层已确认口径。平均排名 position 按有效展示加权，只有部分展示有排名时另填 ranked_impressions，不完整不报均位改善。
- 后窗未满、缺失或口径不符返回 waiting_for_data，不推算增长。新页只展示上线后数据，无零基线。任一窗口展示少于 100 时标 low_sample，仅看绝对量、CTR 百分点和可比均位差；基数为零也不报对应增长百分比。样例从 200 展示和 10 点击变为 250 展示和 20 点击，CTR 从 5% 到 8%，改善 3 个百分点，均位从 16 到 12，改善 4 位。
- events 按一条页面变更、一个 period、一个 source、一个已定义的事件名、一个时区提供已核实的去重汇总。仅计 confirmed=true；source=ga4 只接受 channel 为 Organic Search，source=manual 用于人工确认的事件。若 GA4 资源时区不同，保留其时间边界并提示，不能直接配对到 PT 的同一次访问。不要把支付、试读、询盘、点击等相加或将它们归因到某个词。仅输出非敏感事件名称和数值。无 GSC 时同样可展示日期范围已经结束的已核实事件。
- 展示增加、点击未同步时检查查询结构与标题；点击增加但无业务记录时核对事件采集和下一步入口。出现 confounded 时先看同期改动。报告写清日期、指标覆盖、网页变化、支持证据、局限和下一步，不能宣称改稿造成了全部变化。没有新缺口就保持观察。

## 自然搜索落地页对账

从已授权的 GSC 网页汇总和 GA4 落地页汇总整理为[示例格式](../examples/landing-pages.json)，运行 `python3 -B scripts/run.py impact --landing-pages examples/landing-pages.json`。只读本地 JSON，支持标准输入。这个模式不登录、不读取个人用户记录。

1. 先按[关联规则](../modules/audit/local/audit/references/conversion/url-join-rules.md)核实站点、资源、日期、地区、设备、事件定义和数据完整性。两侧都有记录时，仅双方均已对齐到 PT 才填 confirmed。若无法对齐，分别查看原表或使用上文的独立事件复盘。每次一个事件，先按原始完整落地 URL 和渠道去重汇总。GA4 仅有路径时必须先确认真实主机和协议，无法确认时用 `(not set)` 保留未匹配会话。
2. pages 是按页面统计的点击，禁止使用查询词明细。landings 只计 Organic Search，key_event_sessions 是发生过所选事件的去重会话数，不能填事件总次数。缺一侧时传空数组，不能伪造零。仅有 GA4 时可省略 property，保留真实资源时区。没有 GA4 时可省略 ga4_property 和 event。每行用不含个人信息的唯一短编号，结果仅回传编号供本地查表。
3. 去除片段和已知跟踪字段，统一主机与百分号编码大小写。保留语言、路径大小写、结尾斜杠、协议、保留字符和业务参数。不同域或口径冲突时停止。仅在有重定向或规范页证据时预先归并别名。报告两侧未匹配总量及各自最多十条记录。未匹配自然搜索会话超过 10% 时 review_mapping 为真，先修正映射再推荐页面。示例为 18 个匹配会话，其中 3 个完成课程，另有 2 个无法定位，40 个直接访问排除。该比例不代表某个查询词的贡献。

4. coverage 为 both、analytics_only、search_only 或 empty。只有 GA4 时仍报告自然搜索会话数、含目标事件的会话数及其比例。样例全口径为 3/20，与已匹配页面的 3/18 分开。缺 GSC 时没有对应的搜索记录，未关联仅代表缺表，不触发映射警告；缺 GA4 时这些指标为 null。不得将课节完成当作整门课程完成。
