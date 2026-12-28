# 本地观测部署准备

2026-11-21 再次核验：Docker CLI 29.9.2 / Compose 5.6.1 存在，Engine named pipe 不存在。未启动容器、未安装系统组件、未调用模型。

LiteLLM 配置来源：https://docs.litellm.ai/docs/proxy/configs 。日志去正文配置来源：https://docs.litellm.ai/docs/proxy/logging 。本目录配置只包含空模型清单，默认禁止正文日志与自动重试，密钥只通过环境变量提供，不包含真实密钥。

Langfuse v4 需要 web/worker、PostgreSQL、ClickHouse、Redis、MinIO；官方来源 https://github.com/langfuse/langfuse/blob/main/docker-compose.yml 。环境详情见 ../langfuse/environment-check.json。源码和镜像固定摘要尚未下载核验，因此未创建虚假的可用 compose/版本锁。后续需获取官方固定版本原件与哈希，端口绑定127.0.0.1，数据绑定本目录下，再完成健康检查及无正文trace写入回读。配置存在不代表已部署。
