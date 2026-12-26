# 登录方式详解：自动发现登录接口 → 纯接口重放 → 注入浏览器

## 硬性规则

- **日常登录禁止打开登录页做 UI 登录**：一律接口取 Cookie → `context.add_cookies()` → 访问业务页面。
- 用户只需要维护 `config/accounts.local.yaml`（账号密码），并在会话里给域名（如 `<域名>`）。
- 不需要用户配置 `sso_url`、Cookie 名，也不需要准备登录脚本。
- 账号按「环境 + 角色」读取，禁止写死密码。

## 默认流程（`builtin:auto`）

1. **首次 / SSO 改版**：`login_discover` 用无头浏览器真实走一次登录，抓出：
   - 登录页地址、表单 action、提交方法
   - 用户名/密码字段名、隐藏字段名与值（`execution` 等）
   - 登录 POST 与登录后 Cookie 名，识别主 Cookie
2. **配方落盘**：`Log/login_profile/<域名>.json`（不进版本库）。
3. **日常登录**：`login_replay` 用 requests 重放：GET 登录页拿最新隐藏字段 → POST 账号密码 → 收集 Cookie。
4. **注入浏览器**：`auth.launch_logged_context()` 把 Cookie 加到 Playwright context，后续页面操作全部复用。

## 推荐写法

```python
from playwright.sync_api import sync_playwright
from common import auth

with sync_playwright() as p:
    browser, context = auth.launch_logged_context(
        p, env="uat", role="default", domain="<域名>"
    )
    page = context.new_page()
    page.goto("https://<域名>")
```

不传 `headless` 即按配置 `browser.headless`（默认 `true`，后台运行）。

## CLI

```bash
# 首次：抓登录接口（只在需要时跑，自动无头）
python WebTools/common/login_discover.py --domain <域名> --env uat

# 日常：纯接口重放，输出 Cookie（不开浏览器）
python WebTools/common/login_replay.py --domain <域名> --env uat

# 重放失败或 SSO 改版：强制重抓
python WebTools/common/login_replay.py --domain <域名> --force-discover

# 登录自检：Cookie 注入后打开首页
python WebTools/common/verify_login.py --domain <域名> --env uat
```

## 配方结构（`Log/login_profile/<域名>.json`）

```json
{
  "domain": "<域名>",
  "base_url": "https://<域名>",
  "sso_url": "https://<登录域名>/login?service=...",
  "action": "https://<登录域名>/login?service=...",
  "method": "POST",
  "user_field": "username",
  "pass_field": "password",
  "submit_field": "_eventId",
  "submit_value": "submit",
  "hidden_fields": ["execution", "bVisitorId", "...", "authType", "geolocation"],
  "hidden_values": {"authType": "sms123", "execution": "e1s1"},
  "primary_cookie": "<主Cookie名>",
  "cookie_domain": ".<主域>",
  "cookie_names": ["<主Cookie名>", "SESSION", "MOD_AUTH_CAS", "..."],
  "captured_at": "<抓取时间>"
}
```

## 验证码 / MFA

- 无头模式检测到验证码或二次认证：**自动切换有头**，提示人工完成后继续抓取，不需要用户改配置。
- 若系统长期需要 MFA，可保留有头人工登录一次，后续仍复用 Cookie 重放。

## 其他适配器

- `builtin:cas`：已知 CAS 且配置了 `sso_url` / `cookie` 时使用；缺 `sso_url` 会自动回退到 `builtin:auto`。
- `project:<相对路径>.py`：**兜底**。自动发现 + 重放都失败（密码前端加密、验签、客户端证书等）时，才由 agent 现场生成到 `config/login/`，契约：
  ```python
  def get_cookies(env=None, role="default"):
      return [{"name": "...", "value": "...", "domain": "...", "path": "/"}]
  ```
  示例见 `WebTools/common/testapt-engine/references/login_provider.example.py`。

## 常见坑

- 内网 SSO 需绕系统代理：`requests.Session().trust_env = False`；浏览器直连。
- 登录页可能存在 `display:none` 的隐藏密码框，定位要加 `:visible`，否则会抓到假输入框。
- `execution` / `bVisitorId` 会刷新：每次重放必须重新 GET 登录页，不能复用旧值。
- Cookie 域带前导点（`.<主域>`）才能覆盖子域；多 Cookie 系统全部返回，主 Cookie 只用于校验。
- 登录成功后业务页会发大量 POST，抓登录接口时按「密码字段名或 login 域名」过滤，别把业务请求当登录请求。
- 配方含临时隐藏值与 Cookie 名，只落 `Log/`，不外发、不进版本库。
