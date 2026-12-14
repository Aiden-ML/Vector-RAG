# Vector RAG 网页应用开发规范

沿用项目根目录的开发和发布规范。网页入口在 `client/`，网关进程入口在
`api/server/index.js`，共享组件和依赖位于 `packages/`。

保持工作区包之间的现有接口。改动网页或网关时先运行相关测试，发布前从项目根目录
执行 `tests/delivery/check-compose.sh` 验证部署和浏览器流程。
