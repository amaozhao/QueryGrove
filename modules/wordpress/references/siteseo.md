# SiteSEO 已有接口适配

## 通道选择

| 任务 | API-only 支持 | 已验证通道 |
|---|---|---|
| 文章/商品 SEO 字段读取、保存、回读 | 是 | SiteSEO Abilities REST＋应用密码，`siteseo_abilities.py` |
| 商品已保存的数字分数 | 只读 | WooCommerce REST `meta_data._siteseo_score`；不是实时分 |
| 实时重新计算评分及 checks | 否 | 1.4.2 仅有后台 session/nonce AJAX，没有已验证应用密码 ability |
| SiteSEO Pro 作者/自动 schema | 否 | 当前能力目录无写入 API |
| 商品分类 SEO | 否 | 当前无已验证免 Cookie API；旧表单协议见 [分类适配](siteseo-terms.md) |

默认使用 `rest_auth: "basic"`、`api_only: true`、外部 auth_file 和 `siteseo_abilities`。缺少实时评分、Pro schema 或 term SEO API 不等于普通字段不能读写；准确交付已保存字段与能力缺口。API-only 不读取 Cookie、不采集浏览器会话、不创建账号/密钥，也不直接写 score meta。以下依据已验证 SiteSEO 1.4.2；其他版本重新查能力和 schema。

## Abilities REST API：文章与商品

前提是认证目录实际列出 `siteseo-posts/seo-data-get` 与 `siteseo-posts/seo-data-update`，且权限覆盖目标对象。应用密码沿用现有 profile：`rest_auth: "basic"`、`api_only: true`、外部 `auth_file`；不回退 Cookie。脚本会自动发现并校验能力、严格 schema 和只读标记。WordPress Abilities API 的存在本身不能证明 SiteSEO 能力已启用。

| 方法与路由 | 用途 / 请求 |
|---|---|
| `GET /wp-json/wp-abilities/v1/abilities?per_page=100` | 认证能力发现 |
| `GET /wp-json/wp-abilities/v1/abilities/siteseo-posts/seo-data-get/run?input%5BpostId%5D=8001` | 商品1479的 SEO snapshot；原始参数是 `input[postId]=8001` |
| `POST /wp-json/wp-abilities/v1/abilities/siteseo-posts/seo-data-update/run` | JSON `{"input":{"postId":8001,"title":"...","description":"..."}}`，仅明确的目标字段 |

ability 名称虽含 posts，也支持真实 WooCommerce product ID。商品身份用站点已暴露的 `/wp-json/wp/v2/product/{id}?context=edit`，核对 `type: product`、ID、slug、状态、featured_media；不要误用 `/wp/v2/posts/{商品ID}`，也不要把 term ID 或父商品 ID 当变体 ID。

### 字段映射与边界

| 业务字段 / helper 输入 | Abilities 字段 / SiteSEO meta | 当前 helper 行为 |
|---|---|---|
| `seo_title` | `title` / `_siteseo_titles_title` | 保存、精确回读 |
| `description` | `description` / `_siteseo_titles_desc` | 保存、精确回读 |
| `primary_keyword`＋`related_keywords` | `focus_keyphrase` / `_siteseo_analysis_target_kw` | helper默认1主词＋5关联词；项目可用 `--related-keyword-count 4` 指定4个关联词；合并为无重复、逗号后无空格的字符串 |
| `facebook_title` / `facebook_description` | `social.og_title` / `og_description`，对应 `_siteseo_social_fb_*` | 不传则沿用 SEO 标题/描述 |
| `x_title` / `x_description` | `social.twitter_title` / `twitter_description`，对应 `_siteseo_social_twitter_*` | 不传则沿用 SEO 标题/描述 |
| `use_featured_image: true` | `social.og_image` / `twitter_image` | 两者取当前真实特色图 URL；先读媒体 ID/MIME；不改封面绑定 |
| canonical / robots | `canonical_url` / `robots` | 原生 ability 支持，但当前 helper 不接受写入；读后保留并检查未变 |
| ability `seo_score` | 插件历史缓存字段 | 仅报告；可能为 null，不能由此认定没有 SEO 配置或没有数字分数 |

SEO snapshot 是平面对象，不是 WooCommerce `meta_data[]`。原生 ability 中 null 可能删除对应 meta，不为“补齐字段”把未要求的字段填 null。helper 有意只提交标题、描述、关键词及社交字段，不覆盖 canonical、robots、重定向、封面、状态和 slug。

X 与 Facebook 要求相同配置时，使用相同标题、描述和当前封面。若自定义 Facebook 文案，还需给 X 相同值；helper 的 X 默认值来自 SEO 文案，并非读取 Facebook checkbox。原生 X 沿用 Facebook 开关与字段是独立机制，以实际保存状态及公开 OG/X 输出为准。

### Abilities helper CLI：读取、计划、执行

以下路径相对 skill 目录。`read` 不保存 SEO 或刷新评分；`apply` 不带 `--execute` 只返回计划。更新公开商品仍需来自用户授权，`--allow-update-published` 只是防误操作参数。

```bash
python3 scripts/siteseo_abilities.py --profile /private/site.json --post-id 8001 --post-type product --output /work/product-seo-read.json read
python3 scripts/siteseo_abilities.py --profile /private/site.json --post-id 8001 --post-type product --output /work/product-seo-plan.json apply --data /work/product-seo.json
python3 scripts/siteseo_abilities.py --profile /private/site.json --post-id 8001 --post-type product --output /work/product-seo-result.json apply --data /work/product-seo.json --execute --allow-update-published
```

文章使用相同命令并省略 `--post-type product`。商品 seo.json 使用真实内容，例如：

```json
{
  "primary_keyword": "watercolor techniques",
  "related_keywords": ["watercolor brush basics", "color mixing", "watercolor landscapes", "watercolor ebook", "Watercolor book in english"],
  "seo_title": "Watercolor Techniques: A Reader’s Guide | Example Press",
  "description": "Read Watercolor Techniques: A Reader’s Guide in English. Compare reading formats and check the sample chapters before choosing an edition.",
  "use_featured_image": true
}
```

以下约束以当前项目的已核对要求为准。Abilities helper默认5个关联词，需要四个关联词时在 apply 命令中传 `--related-keyword-count 4`。该参数只控制输入验证，不修改插件。不要用旧 AJAX helper 的 profile 规则混入 API-only。

保存后 helper GET 逐字段比较，并确认商品 ID/type/slug/status/封面及 canonical/robots 未变。随后匿名核对正式页 title、description、canonical、robots、OG/X 和封面；不要只看返回200或后台占位符。遇保存超时先读实际字段确认，不能盲重发 POST。

需要证明价格与下载未变时，还应在写前、写后各读取 Woo 商品，比较 `price`、`regular_price`、`sale_price`、`virtual`、`downloadable`、`downloads`、分类和图库。SEO helper 的字段回读不能替代这些商业字段快照；输出仅保存到本地工作记录，不公开完整下载链接。

```bash
python3 scripts/content_api.py --profile /private/site.json get --resource product --id 8001 > /work/product-before.json
```

更新后同样读取到独立的 `/work/product-after.json` 再比较。仅授权元数据时不自行重写商品正文；达分所需修改仍受用户本次授权范围约束。

## 商品数字分数：API 可读，不代表实时重算

认证 `GET /wp-json/wc/v3/products/{id}?_fields=id,meta_data`，在 `meta_data[]` 中按 **key** 找 `_siteseo_score`（不要硬编码 meta 记录 ID）。数字字符串如 `"92"` 是该商品上次分析保存的分数；缺失、不具备 Woo 权限或非法值不能解释成0分。

商品 helper `read --post-type product` 会额外返回 `analysis.stored_score` 和 `analysis.stored_score_source: "woocommerce_rest.meta_data._siteseo_score"`；`analysis.fresh` 仍为 false、`analysis_verification_required` 仍为 true。ability 的 `seo_score` 可能同时为 null，这是两套历史存储口径，不要混用。缺权限、重复key、非法数字或商品ID不符时保留SEO读取结果，并以 `analysis.stored_score_error` 报具体错误码；缺失/null与真实0分区别对待。博客读取不借用 WooCommerce 商品接口。

当前没有应用密码可调用的 fresh 分析 REST ability。`seo-data-update` 和 WooCommerce 商品保存均不自动重新评分。API-only 报告此缺口，不手写 `_siteseo_score`、`_siteseo_analysis_data`，不采集会话或修改评分器来达标。

用户只要求字段配置时，API 保存＋回读＋公开输出核对即可交付。用户要求90+或100时，API-only 只有存在经验证的 fresh ability 才能验收；旧分数或 null 都不能当作实时结果。当前1.4.2应完成合法字段优化，并明确“无法通过免 Cookie API实时重算”，不得自行安装/修改插件或新增评分路由。

不要把应用密码 profile 当作 `siteseo.py refresh` 的后台会话配置，也不要为此生成重复密钥或账号。`api_only: true` 必须拒绝 `siteseo.py` 的 session read/apply/refresh。

## 旧后台 AJAX 兼容通道（非 API-only）

本节仅保留旧协议参考。`scripts/siteseo.py` 不是应用密码 REST；只有用户未来明确重新授权非 API-only 通道且已有同站会话时才可使用。API-only profile 必须拒绝它，不能自动采集 Cookie/nonce 或借此补分。

### 会话与即时 nonce

REST 应用密码用于读取文章/商品/媒体；后台 AJAX 另外使用已有登录 Cookie。每次从以下页面读取即时 nonce，绝不输出或复制进报告：

`GET /wp-admin/admin.php?page=siteseo-metabox-wizard&post={id}`

- 隐藏 security 对应 universal nonce。
- 隐藏 siteseo_metabox_nonce 对应 metabox 保存。
- siteseoAdminAjax.nonce 对应 analysis refresh。

页面为登录/认证挑战、缺少 token、401/403 时返回 authentication_required。不要因 Basic Auth 成功就声称后台会话也有效。

### 原生保存与实时刷新

保存：`POST /wp-admin/admin-ajax.php`，URL-encoded 表单：

```text
action=siteseo_save_universal_metabox
security=<current universal nonce>
siteseo_metabox_nonce=<current metabox nonce>
post_id=<actual post or product ID>
analysis_tabs=["title-settings","social-settings","content-analysis"]
```

选中的 tab 中，字段遗漏/空值可能删除原值。因此适配器一次完整提供 title、description、target keywords、FB/X title/desc/img 及实际图片 ID/宽高；不提交 advanced/redirect tabs，避免删除 canonical、robots 和重定向。

SiteSEO 1.4.2 对标题中的后续关键词存在未 trim 空白的匹配问题；关键词存为 `primary,related1,related2`，逗号后不加空格，不用重复正文或伪造关键词解决解析差异。

保存返回空值/0 不是证明。重新读取 metabox 的正常字段逐项比较，图片来源必须等于实际媒体 URL。辅助图片 ID/宽高的 hidden input 在旧版本模板会固定渲染为空，不能把这些输入当真实回读；图片本体从媒体 REST 核验。

刷新同一 AJAX 地址：

```text
action=siteseo_refresh_analysis
nonce=<current analysis nonce>
post_id=<actual ID>
post_type=post 或 product
target_keywords=<本次从站点读取的实际存储字符串>
```

刷新会更新分析缓存和同一组目标关键词，不发布对象。只使用响应 `data.analysis_data.total_score` 作为即时评分；别用 Abilities 的历史缓存字段或手工写 score meta。checks 可能有无 status 的辅助项，不能 KeyError，也不能把辅助项自动计为失败。

### AJAX helper CLI

以下命令只适用于明确获准的非 API-only profile；默认常规 SEO 工作使用上面的 `siteseo_abilities.py`。

```bash
python3 scripts/siteseo.py --profile /private/site.json --post-id 123 --post-type post read
python3 scripts/siteseo.py --profile /private/site.json --post-id 123 --post-type post refresh --min-score 95
python3 scripts/siteseo.py --profile /private/site.json --post-id 456 --post-type product apply --data /work/seo.json
python3 scripts/siteseo.py --profile /private/site.json --post-id 456 --post-type product apply --data /work/seo.json --execute --min-score 95
```

apply 默认只计划；refresh 命令本身明确请求刷新分析，并非零写入读取。使用前需符合用户授权。read 永不刷新。apply/refresh 后核对对象状态和封面绑定未改变。

seo.json 仅保存业务字段：

```json
{
  "primary_keyword": "actual primary phrase",
  "related_keywords": ["related one", "related two", "related three", "related four"],
  "seo_title": "Accurate title based on actual content",
  "description": "An accurate description of this actual article or product.",
  "use_featured_image": true
}
```

此 AJAX helper 的 profile seo.related_keyword_count 按项目设置。可显式给 featured_media_id 用于校验，但适配器不会改封面绑定；先用内容 API 绑定图片。facebook_title/facebook_description、x_title/x_description 可覆盖对应文字，否则沿用 SEO 标题/描述。

--min-score 是 `>=`。用户要求严格大于某值时，对返回 total_score 再作 `>` 比较，不靠四舍五入或旗标伪造通过。未要求分数且 profile 无阈值时仅记录分数，不添加默认 95 门槛。未通过的内容留存，记录实际扣分，不自动改正文/价格/索引或发布。

## 原始来源

- [SiteSEO 1.4.2 AJAX](https://plugins.svn.wordpress.org/siteseo/tags/1.4.2/main/ajax.php)
- [Metabox settings](https://plugins.svn.wordpress.org/siteseo/tags/1.4.2/main/metaboxes/settings.php)
- [SEO analysis](https://plugins.svn.wordpress.org/siteseo/tags/1.4.2/main/metaboxes/analysis.php)
- [Abilities](https://plugins.svn.wordpress.org/siteseo/tags/1.4.2/main/abilitiesregister.php)

如果站点日后更换版本或插件，重新验证适配器；不把历史字段名当所有 SEO 插件的通用标准。
