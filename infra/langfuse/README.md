# 本机隔离部署准备

2026-11-23 更新：六个服务的官方注册表 manifest 摘要已核验并固定于 image-lock.json / images.env；原件 source-lock.json 与镜像锁分别保留。已执行 `pwsh -NoProfile -File infra/langfuse/start-local.ps1 -ValidateOnly`，Compose 静态配置通过。运行 `start-local.ps1` 将先检查 Engine 再启动；尚未验证拉取、服务健康或 trace 回读。随机秘密只在本地 .env.local 中，未打印并已忽略提交。

官方 v4.59.0 Compose 原件及完整提交、SHA256 保存在 source-lock.json；prepare.py 校验原件后生成 compose.local.yaml。SDK 5.2.0 的最低服务端要求使用 4.59.0，运行兼容性仍须健康检查与 trace 回读验证。

本地站点端口 127.0.0.1:3300，媒体端口 127.0.0.1:3900。其他依赖不发布宿主端口。所有持久化卷位于 ./data 下。不可直接运行 upstream 原件，因为含默认密码及外部监听。

后续先核验四个依赖的镜像摘要填入 .env.example 对应本地环境配置，生成随机密码，DATABASE_URL 使用同一 POSTGRES_PASSWORD。空配置会失败关闭。不要将填好的密钥文件上传仓库。然后运行 `docker compose -f compose.local.yaml config --quiet`，Engine 可用后才启动。当前未运行容器，未验证镜像拉取或 Windows bind mount 权限。
