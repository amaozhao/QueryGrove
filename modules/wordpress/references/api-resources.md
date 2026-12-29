# 资源与认证

先读 `/wp-json/` 的 namespaces/routes/endpoints，再认证 GET/OPTIONS 当前 schema。未经写测的资源只能写“路由和认证读取已验证”。

| resource | collection path（站点根下） | 身份与字段 |
|---|---|---|
| post | `/wp-json/wp/v2/posts` | slug；title/content/excerpt/status/categories/tags/featured_media |
| post_category | `/wp-json/wp/v2/categories` | slug＋parent；name/description/parent |
| post_tag | `/wp-json/wp/v2/tags` | slug；name/description |
| media | `/wp-json/wp/v2/media` | ID＋文件名＋SHA256；alt_text/caption/description |
| product | `/wp-json/wc/v3/products` | SKU/slug；type/status/description/short_description/categories/tags/images/attributes |
| product_category | `/wp-json/wc/v3/products/categories` | slug＋parent；description/image:{id}/display/menu_order |
| product_tag | `/wp-json/wc/v3/products/tags` | slug；name/description |
| product_attribute | `/wp-json/wc/v3/products/attributes` | slug（返回值注意 pa_）；name/type/order_by/has_archives |
| attribute_term | `/wp-json/wc/v3/products/attributes/{attribute_id}/terms` | 父属性 ID＋slug/name |
| variation | `/wp-json/wc/v3/products/{product_id}/variations` | 父商品 ID＋SKU＋真实属性组合 |

分类是 term，不是 post；普通分类 description 不是 SEO 描述。文章特色图是 featured_media，正文图在 content；商品图库首图是封面，分类图另在 image 对象。不能互相代替。

SiteSEO 产品分类 SEO 当前没有已验证的免 Cookie API。旧版可使用原生分类编辑表单，但它属于登录会话兼容流程，不在 API-only 模式内；见 [分类专用协议](siteseo-terms.md)。普通 taxonomy description 不能冒充 SEO 描述。

全局属性/属性值先存在，商品再引用属性 ID/options；只创建真实可供变体。下载商品的 downloads 需要真实可访问且获准提供的 URL，不能写本地路径。

## WooCommerce 付费文件与免费样章

免费 TXT 样章可用普通媒体 REST 上传；当前 helper 校验 UTF-8、拒绝 NUL，并匿名读取验证哈希。付费完整版不能用相同的公开上传方式再声称已受保护。

在 WooCommerce 已为 REST 加载其 downloadable-product upload filter 的站点，原生 `POST /wp-json/wp/v2/media` 支持受保护上传：必须用 `multipart/form-data`，文件字段为 `file`，同时提供普通字段 **`type=downloadable_product`**。Woo 会将路径改到 `/woocommerce_uploads/`，并按当前设置随机化文件名。仅 raw 二进制上传或把 `type` 放到 JSON 中不会等价地设置 PHP 的该表单上下文。

普通 `content_api.py` media manifest 使用 raw 上传，当前没有“protected”清单参数；需通过其 `Client.request()` 构造上述 multipart，不得虚构一个 CLI 旗标。上传成功先持久记录附件 ID，再回读 `source_url`、MIME 和 filesize：要求受保护路径、ZIP MIME 和本地字节数一致，并用匿名 HEAD 确认直链被拒绝。检查现有 Woo 下载模式为 Force Downloads 或 X-Sendfile；不要为了这次上传自动改全站设置。验证通过后才把返回 URL 写入商品 `downloads`。错误目录、匿名直链可读或不确定写入均不能标为保护成功，且不能盲目重传大文件。

每次分别核验实际下载策略、匿名访问权限和授权文件大小。完整包仅赋给付费下载，公开商品正文只放单独样章链接。不要为验证保护而匿名 GET 整个付费文件。

## SEO 不是单一接口

文章/商品的 SiteSEO 元数据读取与更新走已开放的 Abilities REST API。商品已存分数可从 WooCommerce 商品 `meta_data` 的 `_siteseo_score` 读取；它与 ability 中可能为 null 的 `seo_score` 不同，也不会触发新分析。SiteSEO 1.4.2 没有已验证的应用密码实时重算或 Pro 作者 schema 写入 API。具体字段、命令和能力缺口见 [SiteSEO 适配](siteseo.md)；不能把“不能实时重算”误报成“SEO 字段不能 API 读写”。

## 认证

- HTTPS Application Password + Basic Auth 用于支持的 REST 请求；Woo key/secret 是否也能写 WordPress 媒体分别验证，不放 query string。SEO API-only profile 使用 `rest_auth: "basic"`、`api_only: true` 和 `siteseo_abilities`。
- API-only 不读取 `session_file`，不发送 Cookie，也不访问后台 nonce/AJAX。能力缺口必须报告为未支持；不为补齐缺口采集浏览器会话、新建账号/密钥、安装插件或直接写缓存分数。
- Cookie REST 与后台 AJAX 仅保留为旧兼容通道。它们需要用户对该通道的重新明确授权，且 `api_only: true` 必须拒绝调用。
- 401/403、登录页、验证码或认证失败不是接口成功；不要把 HTML 当 JSON，不绕过访问保护。
- 不自动创建应用密码、账号或扩大权限。使用者需要新凭据时按当前工具和用户授权流程处理；不同域凭据不能复用。

## 批量与恢复

Woo 产品、分类、标签、属性、属性值、变体通常各有 `/batch`，使用 create/update/delete；官方默认上限一般 100，实际仍查站点版本/配置。本辅助 apply 采用逐对象事务，不开放 delete。需要 batch 时逐条读失败，不能整批盲重发。

媒体仍要逐个写 WordPress 二进制上传接口再引用实际 ID。POST/PUT 超时标记 uncertain_write，查实际记录后才补缺项；GET/OPTIONS 对短暂网络问题有限重试。

## 回读细节

- WP edit context 读取 title/content/excerpt 的 raw；rendered 可能增加排版。
- Woo 分类/图片响应有额外字段，比较请求字段的子集与列表完整关系/顺序。
- Gutenberg 块注释 JSON 空白可能被规范化，只容忍这类无语义差异，不容忍丢段/丢图。
- 分类没有 Draft 状态。创建分类会即时创建 taxonomy 对象，不代表已经加菜单、开放索引或完成视觉验收。
- 更新公开对象必须有具体授权；不能默认改为草稿或发布其他对象。

## 官方资料

- [WordPress Posts](https://developer.wordpress.org/rest-api/reference/posts/)
- [WordPress Categories](https://developer.wordpress.org/rest-api/reference/categories/)
- [WordPress Tags](https://developer.wordpress.org/rest-api/reference/tags/)
- [WordPress Media](https://developer.wordpress.org/rest-api/reference/media/)
- [WordPress REST Authentication](https://developer.wordpress.org/rest-api/using-the-rest-api/authentication/)
- [WooCommerce REST API](https://woocommerce.github.io/woocommerce-rest-api-docs/)
