# 产品分类 SiteSEO 兼容适配（非 API-only）

## 能力与边界

SiteSEO 1.4.2 当前没有已验证的免 Cookie 产品分类 SEO API。普通分类 description 与 SEO description 不同，不能用 Woo REST description 代替插件 SEO 字段。

以下内容记录旧后台表单协议，供兼容或诊断使用；它不是 REST/AJAX API。`api_only: true` 必须拒绝 `scripts/siteseo_terms.py` 的在线 read/apply，不读取 Cookie、不采集 nonce。只有用户以后明确重新授权非 API-only 通道且配置提供同站会话时，才能使用；不得为了补齐分类字段自动回退。

分类没有 Draft 状态，更新后即时生效。创建本 skill 或探测接口不授权线上修改；用户已要求更新具体分类时正常执行，不另加重复确认。

SiteSEO 分类没有 `siteseo_analysis_target_kw` 和 content-analysis tab，也没有 term 实时评分接口。不要写不存在的主词/4关联字段，不调用 post 的 refresh_analysis 来给分类打分。普通 taxonomy description 与 SEO 描述仍是不同字段。

## 旧兼容协议：读取和提交

1. 用 Woo REST 读取真实分类 ID、name、slug、parent、description、image、display、menu_order。
2. 同一站点会话 `GET /wp-admin/term.php?taxonomy=product_cat&tag_ID={id}&post_type=product`，只解析 `form#edittag`。核心 `_wpnonce` 对应 `update-tag_{id}`，另有 SiteSEO 的 `siteseo_metabox_nonce`。
3. 收集该 form 的成功控件：隐藏/文本字段、textarea、选中的 option、checked checkbox/radio；保留同名字段。不发送 disabled、未选 checkbox、file 或 submit 控件。
4. 合并明确请求的 SEO 字段；相应 tab 中未修改的字段原样保留。只选 `title-settings`、`social-settings` 中本次所需部分，不选 advanced-settings 或 redirect。
5. 向同源 `/wp-admin/edit-tags.php` 提交 URL-encoded POST，保留核心分类字段和 Woo 的 `display_type`、`product_cat_thumbnail_id` 等，以免清空分类封面或改变基础数据。
6. 保存可能返回同源 302/303。客户端只接收严格符合本次分类的 `message=3` 成功位置，不自动跟随；这也不证明成功，必须重新 GET 分类表单和 REST 基础数据逐项核对。

核心提交结构：

```text
action=editedtag
tag_ID=<actual term id>
taxonomy=product_cat
post_type=product
_wpnonce=<current core nonce>
siteseo_metabox_nonce=<current SiteSEO nonce>
name / slug / parent / description / display_type / product_cat_thumbnail_id = 原值
analysis_tabs=["title-settings","social-settings"]  # 仅选择本次实际修改的 tabs
```

title tab：`siteseo_titles_title`、`siteseo_titles_desc`。

social tab：`siteseo_social_fb_title/desc/img`、`siteseo_social_twitter_title/desc/img`。已选 tab 中省略字段或空值可能删除原 term meta，不能只 POST 一项而丢掉同 tab 的其他值。空字符串仅在明确要清空该字段时提交。

`siteseo_social_use_og_settings` 是由 X 的三个字段是否全部为空推导出的界面复选框，不是独立保存的 term meta。显式填写 X 信息后它取消勾选属于正常变化，不能据此误报保存失败；仍须逐项核验实际 X 字段。

双 nonce 仅保留在内存，请求和完整 HTML 不进入台账或报告。只有实际 SEO 值、分类身份、差异及能力状态可以输出。403、登录/认证页、nonce 缺失或意外跳转都不能当保存成功。

## CLI 与数据

以下命令仅适用于明确获准的非 API-only profile；API-only 调用必须失败并报告“分类 SEO 无已验证免 Cookie API”。

```bash
python3 scripts/siteseo_terms.py --profile /private/site.json --term-id 8010 read
python3 scripts/siteseo_terms.py --profile /private/site.json --term-id 8010 apply --data /work/category-seo.json
python3 scripts/siteseo_terms.py --profile /private/site.json --term-id 8010 apply --data /work/category-seo.json --execute
```

默认 taxonomy 为 product_cat。apply 默认只计划；已有具体分类修改授权后才加 --execute。不同站点/分类不得照抄 8010。

category-seo.json 示例：

```json
{
  "expected_slug": "portable-studio-lights",
  "seo_title": "Portable Studio Lights | Example Studio",
  "description": "An accurate category description supported by the actual series.",
  "copy_seo_to_social": true,
  "use_category_image": true
}
```

仅修改标题时只提供 seo_title；其余值从最新表单保留。facebook_title/facebook_description、x_title/x_description 可以显式设置。使用分类图时核对当前 image.id 后读取媒体实际 URL/尺寸；也可用 social_media_id 指定已上传且经验证的图片，与 use_category_image 互斥。未提供图片选项时保留原图，不默认为空。

本适配器不改分类 name/slug/parent/description/thumbnail/display/menu_order，不改 robots、canonical 或重定向，不处理文章/商品，不提供虚构评分。若操作期间身份或内容被其他人改变，停止而不覆盖；请求超时记录 uncertain，不盲目重试或回滚。

## 验收与来源

当前实现的写入验证使用离线真实协议模拟，不为测试在线上更改分类；真实站点只读验证 form、nonce 结构和现有字段。未来执行时每条仍需真实保存回读。Coming Soon 或模板输出差异可能使公开 head 尚未反映预期业务页，保存值正确不代替前台/视觉验收。

- [SiteSEO taxonomy hooks](https://plugins.svn.wordpress.org/siteseo/tags/1.4.2/main/admin.php)
- [SiteSEO term renderer/save_meta_terms](https://plugins.svn.wordpress.org/siteseo/tags/1.4.2/main/metaboxes/settings.php)
- [WordPress term form](https://core.svn.wordpress.org/tags/7.1/wp-admin/edit-tag-form.php)
- [WordPress editedtag handler](https://core.svn.wordpress.org/tags/7.1/wp-admin/edit-tags.php)
- [WordPress application-password scope](https://core.svn.wordpress.org/tags/7.1/wp-includes/user.php)
