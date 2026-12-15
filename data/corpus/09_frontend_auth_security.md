# 前端安全与鉴权开发规范

## 1. 双 Token 无感刷新鉴权架构

星云平台所有 Web 工作台统一采用「短效 Access Token + HttpOnly Refresh Token」双令牌鉴权机制，兼顾无状态水平扩展与抗 XSS 窃取能力：

| 令牌类型 | 有效期 | 存储位置 | 安全属性与轮换策略 |
| :--- | :---: | :--- | :--- |
| **Access Token (JWT)** | **15 分钟** | 仅存前端内存状态变量（React State / 闭包） | **严禁写入 `localStorage` 或 `sessionStorage`**，防止 XSS 一次性窃取 |
| **Refresh Token** | **7 天** | `HttpOnly; Secure; SameSite=Lax` Cookie | 每次调用 `/api/auth/refresh` 强制单次轮换（Rotation），旧令牌立即作废并写入 Redis 黑名单 |

安全防重放机制：若服务端检测到已作废的旧 Refresh Token 再次被提交（疑似令牌遭盗用重放），立即吊销该用户同一会话家族下的全部令牌，强制重新登录并推送安全告警。

## 2. XSS、CSRF 与内容安全策略（CSP）红线

AI 对话产品（如知识库问答与代码生成）需要频繁渲染大模型输出的 Markdown、表格和代码块，极易成为存储型或反射型 XSS 攻击面。前端工程必须执行以下安全编码红线：

1. **禁止未消毒的 `dangerouslySetInnerHTML`**：Markdown 渲染优先采用 React AST 节点渲染（零原生 HTML 拼接）；若确需渲染富文本 HTML，必须通过 `DOMPurify` 白名单过滤所有 `<script>`、`<iframe>`、`on*` 事件属性与 `javascript:` 伪协议链接。
2. **严格 CSP 响应头**：生产 Nginx 必须下发 `Content-Security-Policy`，禁止 `script-src 'unsafe-inline'` 与 `unsafe-eval`，阻止未知外域脚本注入执行。
3. **CSRF 双重校验**：所有状态变更请求（`POST` / `PUT` / `DELETE`）除依赖 `SameSite=Lax` Cookie 外，后端必须校验 `Origin` / `Referer` 白名单，并对高危管理动作（删知识库、改权限）强制校验请求头 `X-CSRF-Token`。
4. **敏感信息脱敏展示**：前端严禁在浏览器 `console.log`、埋点上报或 URL Query 参数中打印用户手机号、Token、API Key 等 L3/L4 敏感信息。

## 3. 常见高危前端缺陷修复对照表

| 安全缺陷类型 | 违规高危写法 | 标准合规修复方案 |
| :--- | :--- | :--- |
| 令牌持久化泄露 | `localStorage.setItem('token', jwt)` | Access Token 仅放内存变量，刷新页后靠 HttpOnly Cookie 静默换取 |
| Markdown 链接 XSS | 直接把模型输出的 `[点我](javascript:alert(1))` 渲染为 `<a href>` | 仅允许 `https://`、`http://`、`mailto:` 协议白名单，其余降级为纯文本 |
| 开放重定向 | `window.location.href = query.next` | 校验跳转路径必须以单斜杠 `/` 开头或属于白名单内部域名 |
| SSE 流断连泄露 | 组件卸载未中断 `fetch` 流导致内存与连接句柄持续占用 | 绑定 `AbortController`，组件 `unmount` 或切换对话时立即 `abort()` |
