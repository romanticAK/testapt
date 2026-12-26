# 爬虫模式详解

## 模式总览

| 模式 | 适用 | 关键点 |
|---|---|---|
| ① SPA 路由提取 | 前端路由清单 | `page.evaluate()` 读路由配置 + 正则 |
| ② DOM 内容抓取 | 表格/列表/文本 | CSS 选择器提取结构化 JSON |
| ③ API 拦截 | 动态数据（优先） | `page.on("response")`，goto 前注册 |
| ④ 批量遍历 | URL 列表 | 逐页 goto + 聚合 |
| ⑤ 截图/PDF | 视觉存档 | `page.screenshot()` / `page.pdf()` |
| ⑥ 接口全量抓取 | 页面全部接口清单 | `crawler_templates.capture_page_apis()` |

## 通用约束

- 登录：`auth.launch_logged_context(..., headless=True)`，禁止 UI 登录。
- 请求间隔 ≥1 秒；失败重试 3 次，指数退避。
- 静态资源（js/css/图片/字体）可路由拦截加速。
- 懒加载：滚动到底部后等待再提取。
- 响应体不要在 `page.on` 的 handler 内读取（sync API 可能死锁）：先收集 Response，操作结束后统一读。
- 输出统一 UTF-8，默认 JSON。
- 默认输出目录：`Log/output/`。

## 模式⑥输出结构

```json
{
  "target_url": "...",
  "captured_at": "2026-01-01T10:00:00",
  "total": 12,
  "apis": [
    {
      "method": "POST",
      "url": "...",
      "params": {},
      "request_body": {},
      "status": 200,
      "content_type": "application/json",
      "response_preview": "..."
    }
  ]
}
```
