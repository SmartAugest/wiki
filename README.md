# 拾页 Wiki

React 和 TypeScript 前端使用 Cloudflare Workers Static Assets 提供。Python FastAPI 在同一个 Worker 中处理 API 请求。文章保存在绑定到 Worker 的 D1 数据库中。

## 运行

需要 Node.js、npm、Python 3.13 和 uv。

~~~powershell
npm install
uv sync
npm run build
uv run pywrangler dev
~~~

本地访问终端显示的地址。首次调用 API 时会在 D1 中自动创建 articles 表。Cloudflare 本地开发使用本地模拟数据库。

## Cloudflare 配置

wrangler.jsonc 已配置 D1 绑定 DB，并使用现有数据库 wiki 的 ID。Worker 名称是 wiki。部署时，Worker 项目需要用 Python Workers 支持构建和部署 backend/main.py。前端构建命令为 npm run build，部署命令为 uv run pywrangler deploy。

本版本只使用 D1。附件、文件导出、R2、KV 和 Queues 暂未启用。

## 文章 API

- GET /api/health 检查 Worker 和 D1 连接
- GET /api/articles 支持 q 和 category 参数
- POST /api/articles 新建文章
- GET /api/articles/{id} 读取文章
- PUT /api/articles/{id} 更新文章
- DELETE /api/articles/{id} 删除文章

旧版文章保存在每个浏览器的 localStorage。首页侧栏的「导入本机旧文章」会把当前浏览器的旧文章写入 D1。每台设备需要分别导入一次。导入不会清除旧数据，请避免重复导入。

当前没有用户账户或编辑权限限制。部署到公开域名后，任何能打开页面的人都可以新增、修改和删除文章。

