> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# 二手货架横梁配载

二手设备库管处理仓储二手货架补梁申领单，服务给出禁售后仍满足节距和核准荷载的梁件。适用记录、词典及运营事件存放在本地 SQLite 文件中。查询响应包含对象修订号与处置原因。

## 运行与核对

```bash
PYTHONPATH=src python3 -m beamfit demo
python3 -m unittest
```

`demo` 使用临时台账，输出 `normal`、`degraded`、`updated` 与 `restored` 四个阶段，并追加 `pair_showcase` 梁对榜自校验回放。`initial_import.quarantine` 给出异常行号。`versions` 对应本次使用的词典、索引和业务裁决版号。`business_result` 是二手设备库管需要读取的结果；其中 `business_result.pair_board`（与响应顶层 `pair_board` 同对象）是能成对领用的梁件榜：锚点命中后按认证配对码扩展搭档召回，双目标秩融合兼顾查询贴近与货重余量，搭档禁售或整对最低承载不足时孤梁进入 `blocked` 而非榜单，发版换伴后同入口按新版号同步改判。字段与原因码见 [接口与数据说明](docs/SPEC.md) 的「成对领用梁件榜」。

## 常用命令

```bash
PYTHONPATH=src python3 -m beamfit bootstrap
PYTHONPATH=src python3 -m beamfit status
```

`bootstrap` 把随附数据写入空台账。`select-beam --input 文件` 读取一条 JSON 查询，`import`、`publish`、`rollback`、`signal` 接受同样的输入方式。`--input -` 从标准输入读取。请求结构见 [接口与数据说明](docs/SPEC.md)。

## 启动服务

```bash
docker compose up -d --build
docker compose exec -T app python3 -m beamfit bootstrap
curl -fsS http://127.0.0.1:18205/healthz
curl -fsS http://127.0.0.1:18205/routes
```

本机可执行 `PYTHONPATH=src python3 -m beamfit serve`。HTTP 维护端点使用环境变量 `SERVICE_OPERATOR_TOKEN`，其他已配置身份使用各自的令牌。示例查询存于 `sample_data/beam-batches.json` 的 `normal` 字段。测试可用 Python 3.11 自带的 `unittest`，已有 pytest 的环境也可直接执行 `pytest -q`。
