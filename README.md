# 柚见AI

柚见AI 提供自托管的 AI 对话、图片、文件与语音服务，并兼容常见的 OpenAI API 调用格式。

## Docker 部署

从本地项目目录启动：

```bash
cp config.example.yaml config.yaml
```

编辑 `config.yaml` 设置 `api-key`，然后启动：

```bash
docker compose up -d
```

默认面板地址为 `http://localhost:3000`，API 地址为 `http://localhost:3000/v1`。请持久保存 `config.yaml` 和 `data/`。

仅允许本机访问时，将端口映射改为 `127.0.0.1:3000:80`。更多代理、数据库与反向代理选项见 [部署说明](docs/deployment.md)。

## 许可

本软件依据 MIT License 发布，许可条款见 [LICENSE](LICENSE)。
