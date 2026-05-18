# Requests 库核心模块架构分析报告

## 1. 文件职责矩阵

| 文件 | 核心职责 | 关键类/函数 | 依赖方向 |
|------|---------|-------------|---------|
| `src/requests/models.py` | 定义 HTTP 请求/响应的核心数据模型 | `Request`, `PreparedRequest`, `Response`, `RequestEncodingMixin` | 依赖 `urllib3`, `.cookies`, `.auth`, `.hooks`, `.structures`, `.utils`, `.exceptions` |
| `src/requests/sessions.py` | 提供会话管理、连接复用、配置持久化 | `Session`, `SessionRedirectMixin`, `merge_setting()`, `merge_hooks()` | 依赖 `models.py`（重导出）、`.adapters`, `.cookies`, `.hooks`, `.auth`, `.utils` |
| `src/requests/api.py` | 提供面向用户的简洁 API 入口 | `request()`, `get()`, `post()`, `put()`, `delete()`, `head()`, `options()`, `patch()` | 依赖 `sessions.py`, `models.py`（仅 `Response`） |

**依赖关系图**：
```
api.py → sessions.py → models.py → urllib3 (底层网络库)
                    ↘ adapters.py (传输层适配)
```

---

## 2. 核心类关系（文字流程图）

```
┌─────────────────────────────────────────────────────────────────┐
│                        api.py                                   │
│  request(method, url, **kwargs)                                 │
│    │                                                            │
│    ▼                                                            │
│  with Session() as session:                                     │
│    session.request(method, url, **kwargs)                       │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                     sessions.py: Session                        │
│                                                                  │
│  Session.request()                                              │
│    │                                                            │
│    ├─ 1. 创建 Request 对象 (models.Request)                     │
│    ├─ 2. 合并 Session 级配置 (merge_setting)                    │
│    ├─ 3. 调用 Session.send(PreparedRequest)                     │
│    │                                                            │
│    ▼                                                            │
│  Session.send()                                                 │
│    │                                                            │
│    ├─ 1. 获取适配器 (get_adapter)                               │
│    ├─ 2. 发送请求 (adapter.send)                                │
│    ├─ 3. 处理重定向 (resolve_redirects)                         │
│    ├─ 4. 触发响应钩子 (dispatch_hook)                           │
│    └─ 5. 返回 Response                                          │
│                                                                  │
│  SessionRedirectMixin (Mixin)                                   │
│    ├─ get_redirect_target()                                     │
│    ├─ resolve_redirects()                                       │
│    └─ rebuild_method() / rebuild_url() / rebuild_proxies()      │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                     models.py                                    │
│                                                                  │
│  Request (用户级请求对象)                                       │
│    ├─ 属性: method, url, headers, data, json, params, auth...   │
│    ├─ 方法: prepare() → PreparedRequest                         │
│    └─ 依赖: RequestEncodingMixin (URL/参数编码)                 │
│                                                                  │
│  PreparedRequest (已预处理请求)                                 │
│    ├─ 属性: method, url, headers, body, hooks                   │
│    ├─ 方法: prepare_* 系列 (body, cookies, headers, auth...)    │
│    └─ 状态: _body_position (支持重放)                           │
│                                                                  │
│  Response (响应对象)                                            │
│    ├─ 属性: status_code, headers, content, text, json()         │
│    ├─ 方法: iter_content(), iter_lines(), raise_for_status()    │
│    ├─ 关联: request (原始请求), elapsed (耗时)                  │
│    └─ 内部: _content (缓存), raw (urllib3.HTTPResponse)        │
│                                                                  │
│  RequestEncodingMixin (Mixin)                                   │
│    ├─ path_url (属性)                                           │
│    └─ _encode_params() (静态方法)                               │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                     adapters.py (外部)                           │
│                                                                  │
│  HTTPAdapter.send()                                             │
│    ├─ 1. 构造 urllib3 连接池                                    │
│    ├─ 2. 发送 HTTP 请求                                         │
│    ├─ 3. 构建 Response 对象                                     │
│    └─ 4. 返回 Response                                          │
└─────────────────────────────────────────────────────────────────┘
```

---

## 3. 请求生命周期（步骤化描述）

### 阶段一：API 入口（api.py）

1. **用户调用** `requests.get('https://example.com')`
2. **api.request()** 创建 `Session` 上下文管理器（`with sessions.Session()`）
3. 调用 `session.request(method='get', url='https://example.com')`

### 阶段二：会话层预处理（sessions.py）

4. **Session.request()** 创建 `Request` 对象（`models.Request(method, url, ...)`）
5. **合并配置**：
   - `merge_setting()` 合并请求级和会话级的 `headers`, `params`, `data`, `cookies`, `auth`, `proxies`, `hooks`, `verify`, `cert`
   - `merge_hooks()` 特殊处理 `response` 钩子列表
6. **准备请求**：调用 `Request.prepare()` → 返回 `PreparedRequest`
7. **环境感知**：`get_environ_proxies()`, `get_netrc_auth()`（若 `trust_env=True`）
8. 调用 `Session.send(prepared_request, **kwargs)`

### 阶段三：发送与重定向（sessions.py）

9. **Session.send()** 获取适配器：`get_adapter(url)` 根据 URL scheme 选择 `HTTPAdapter`
10. **发送请求**：`adapter.send(request, ...)` → 返回 `Response`
11. **钩子触发**：`dispatch_hook('response', hooks, response, **kwargs)`
12. **重定向处理**（`resolve_redirects`）：
    - 检查 `allow_redirects` 和状态码是否在 `REDIRECT_STATI` 中
    - 调用 `get_redirect_target()` 提取 `Location` 头
    - 调用 `rebuild_method()`, `rebuild_url()`, `rebuild_proxies()` 构造新请求
    - 递归发送，直到达到 `max_redirects`（默认30）或不再重定向
13. **返回最终 Response**

### 阶段四：模型层构建（models.py）

14. **Request 构造**：存储原始参数，不进行任何处理
15. **PreparedRequest 准备**（`prepare()` 方法）：
    - `prepare_method()`: 规范化 HTTP 方法（大写）
    - `prepare_url()`: URL 编码、参数拼接、相对路径处理
    - `prepare_headers()`: 设置默认头（User-Agent, Accept-Encoding, Connection）
    - `prepare_body()`: 处理 `data`, `json`, `files`，编码 multipart/form-data
    - `prepare_auth()`: 处理 Basic/Digest/Custom Auth
    - `prepare_cookies()`: 合并 CookieJar，生成 Cookie 头
    - `prepare_hooks()`: 注册钩子函数
16. **Response 构建**（由适配器填充）：
    - `elapsed`: 记录请求耗时（`datetime.timedelta`）
    - `_content`: 惰性加载，首次访问 `content` 属性时解码
    - `iter_content()`: 分块迭代响应体（支持流式）
    - `iter_lines()`: 按行迭代（基于 `iter_content`）
    - `raise_for_status()`: 4xx/5xx 时抛出 `HTTPError`

### 阶段五：传输层（adapters.py，外部）

17. **HTTPAdapter.send()**：
    - 从连接池获取连接（`urllib3.PoolManager`）
    - 发送 HTTP 请求
    - 接收响应，构建 `Response` 对象
    - 处理连接错误、超时、SSL 错误，转换为 Requests 异常

### 阶段六：资源清理

18. **Session 上下文退出**：`Session.close()` 释放连接池资源

---

## 4. 设计评价

### 架构优点

| 维度 | 具体表现 |
|------|---------|
| **分层清晰** | `api.py`（用户接口）→ `sessions.py`（会话管理）→ `models.py`（数据模型）→ `adapters.py`（传输层），每层职责单一 |
| **配置合并策略** | `merge_setting()` 采用"请求级优先，会话级兜底"策略，支持字典深度合并，`None` 值可删除键，设计灵活 |
| **惰性求值** | `Response.content` 首次访问才解码，`Response.text` 自动检测编码，避免不必要的计算 |
| **Mixin 模式** | `RequestEncodingMixin` 和 `SessionRedirectMixin` 将可复用逻辑抽离为 Mixin，避免继承链过深 |
| **上下文管理** | `Session` 实现 `__enter__`/`__exit__`，确保资源释放，防止 socket 泄漏 |
| **钩子系统** | 支持 `response` 钩子，可在请求完成后执行自定义逻辑，扩展性强 |
| **重定向透明** | `resolve_redirects()` 自动处理 301/302/303/307/308，用户无感知 |
| **异常封装** | 将 `urllib3` 异常（`SSLError`, `ProtocolError` 等）封装为 Requests 异常，隔离底层依赖 |

### 潜在改进点

| 问题 | 具体表现 | 改进建议 |
|------|---------|---------|
| **Session 状态可变性** | `Session` 对象在请求间共享 `cookies`, `headers` 等可变状态，多线程不安全 | 提供不可变配置快照机制，或明确文档说明线程安全边界 |
| **重定向历史内存** | `resolve_redirects()` 将所有中间 `Response` 保存在 `history` 列表中，大量重定向时内存占用高 | 可提供 `max_history` 参数限制保存数量，或支持流式丢弃 |
| **配置合并性能** | `merge_setting()` 每次请求都创建 `OrderedDict` 并 `update`，高频调用有性能开销 | 可缓存合并结果，或使用更轻量的合并策略（如 `ChainMap`） |
| **类型提示不完整** | 虽然已迁移到 `__future__.annotations`，但部分内部方法仍使用 `cast()` 绕过类型检查 | 完善泛型类型标注，减少 `cast` 使用 |
| **重定向方法重建** | `rebuild_method()` 对 POST 转 GET 的处理（303 强制转 GET）逻辑分散在多个方法中 | 可集中到 `RedirectMixin` 的策略类中，便于测试和扩展 |
| **异常层次过浅** | `ConnectionError` 同时覆盖 DNS 失败、连接拒绝、网络不可达等多种场景 | 可细分异常类型，如 `DNSResolutionError`, `ConnectionRefusedError` |
| **Cookie 合并复杂度** | `merge_cookies()` 和 `extract_cookies_to_jar()` 逻辑分散在 `cookies.py` 和 `sessions.py` | 可统一到 `CookieJar` 子类的方法中，减少跨模块耦合 |
| **流式响应资源管理** | 流式读取时若用户未读完 `iter_content()`，底层 socket 可能未及时释放 | 可提供 `Response.close()` 的显式调用提示，或使用 `contextlib.closing` 包装 |

### 设计模式总结

| 模式 | 应用位置 | 说明 |
|------|---------|------|
| **工厂方法** | `Session.request()` | 创建 `Request` 对象并 `prepare()` 为 `PreparedRequest` |
| **策略模式** | `get_adapter()` | 根据 URL scheme 选择不同的传输适配器 |
| **模板方法** | `Session.send()` | 定义请求发送骨架，子类可重写特定步骤 |
| **Mixin** | `SessionRedirectMixin`, `RequestEncodingMixin` | 将横切关注点组合到类中 |
| **适配器** | `HTTPAdapter` | 将 `urllib3` 的接口适配为 Requests 的统一接口 |
| **惰性初始化** | `Response.content` | 延迟解码直到首次访问 |
| **上下文管理器** | `Session` | 确保资源释放 |
| **钩子/观察者** | `dispatch_hook()` | 允许在请求生命周期中插入自定义逻辑 |