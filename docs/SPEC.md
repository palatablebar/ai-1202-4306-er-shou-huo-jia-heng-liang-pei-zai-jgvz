# 二手货架横梁配载接口与数据说明

二手设备库管查询仓储二手货架补梁申领单时，使用 `POST /api/select-beam`。可以在调用之前查看 `GET /healthz` 和 `GET /routes`。

## 查询契约

```json
{
  "at": 1796176800,
  "request": "replay-normal",
  "query": "找 蓝仓梁",
  "facts": {
    "step_mm": 50,
    "holes": 3,
    "clearance_mm": 78,
    "load_kg": 720.0,
    "maker": "wellrack",
    "min_condition": 85
  },
  "limit": 6
}
```

`request` 是同一身份下的幂等键。`at` 使用 UTC Unix 秒，省略时取当前时间。`limit` 范围为 1 至 20。已验证身份可通过 `follows` 指向自己的上一条请求，查询词「还有呢」会沿用原问题，并读取当前词典、目录与授权。相同请求键不能用于不同的输入。批量查询发送到 `POST /api/select-beam/batch`，请求体为 `{"queries":[...]}`，最多 24 条，整批使用同一个发布版号。

| 请求字段 | JSON 类型 | 示例 |
|---|---|---|
| `step_mm` | 整数 | `50` |
| `holes` | 整数 | `3` |
| `clearance_mm` | 整数 | `78` |
| `load_kg` | 数值 | `720.0` |
| `maker` | 字符串 | `"wellrack"` |
| `min_condition` | 整数 | `85` |

查询也接受 ` 孔数=值`，可直接提供 `holes`。同一字段在两处给值时必须一致。

## 写入和发布

| 路由 | 关键字段 | 处理 |
|---|---|---|
| `POST /api/import` | `batch`, `rows` | 暂存待发布记录，返回通过数与隔离行。 |
| `POST /api/publish` | `expected`, `batch` 或 `aliases` | 对发布头做版本比较，生成新快照。 |
| `POST /api/rollback` | `expected`, `target` | 保留持续撤回标记与缩小后的授权范围。 |
| `POST /api/signals` | `event`, `target`, `kind`, `revision`, `at`, `data` | 按目标修订号写入实时事件，重试使用原事件键。 |
| `GET /api/state` | 操作员身份 | 查看版本历史和近期响应汇总。 |

发布响应的 `impact` 下用 `gauge_classes` 展示本版业务目录。运行状态的 `traffic.rated_beams` 汇总近期查询中实际出具的结果和拒绝原因。

来源行具有 `key`、`revision`、`label`、`body`、`market`、`group`、`opens`、`closes`、`audience`、`tags` 和领域专用的 `fields`。词典条目包括 `term`、`target`、`locale`、`from`、`until` 与 `priority`。增量撤单只提交 `key`、`revision` 和 `withdraw: true`。时间窗口采用左闭右开。

## 检索与响应

本服务使用 `稀疏 TF-IDF 余弦` 文本检索和 `character` 辅助路径。每路先确定名次，再加总 `1 / (28 + rank)`。无权限和已停用记录不进入倒排集合。授权变动以当前时间和请求时间中较晚的时间核验，特征观测仍读取请求时点。每个返回结果附业务判定理由、来源和对象修订号。`metrics.considered` 等于 `eligible + withheld`，`rendered` 受结果数量上限约束。

`status=insufficient_evidence` 表示没有可返回的业务结果。常见请求错误包括 `OBJECT_REQUIRED`、`REQUEST_ID_CONFLICT`、`EDITION_ADVANCED`。写请求和读取发布状态要求配置的操作员令牌，匿名查询只能使用读者权限，不能承接其他查询的会话上下文。

## 成对领用梁件榜（M8）

`POST /api/select-beam` 的响应在原有单梁投影 `rows` 之外，新增 `pair_board` 段（同一对象也以顶层 `pairs`/`pairing_board`/`pair_rows`/`pairings` 以及 `business_result.pair_board` 给出；`business_result.pair_summary` 是紧凑摘要）。梁对榜不改变 `rows` 的 M5 单梁裁决契约：`rows` 仍是按业务余量排序的单梁结果，梁对能否发放以 `pair_board` 为准。

配对关系由来源行 `fields.pairing` 认证码标识（与发布影响 `impact.paired_safety_limits` 的分组口径一致）。装配流程：

1. 以 M5 放行的检索命中梁为**锚点**；锚点所在配对码组内的全部当前可见梁（同一 `visible_listing` 谓词：市场、左闭右开窗口、受众授权、实时停用/授权事件）进入搭档扩展通道 `pair_group`。
2. 扩展搭档用与 M5 完全相同的规则裁决（节距/孔数/厂商、净空、成色、折减承载）；未命中词面但合规的搭档照常入榜，构件视图 `recall_channel` 为 `pair_group`。
3. 每个锚点的候选搭档按两个目标分别定名次并做秩融合 `1/(28+rank)`：`query_affinity`（检索融合分）与 `load_margin`（整对最低折减承载相对 `load_kg` 的余量，取锚点/搭档较小值）；融合同分时按整对余量、键兜底。入选搭档与全部候选名次见 `partner_ranking`。
4. 所有梁对 offer 再按同样的双目标秩融合生成榜位，受请求 `limit` 约束（`ranked_pairs`/`omitted_pairs`）。

榜单条目：

```json
{
  "rank": 1,
  "status": "PAIR_COMPLETE_FITS",
  "reason": "PAIR_COMPLETE_FITS",
  "pair_code": "blue-a",
  "group": {"maker": "wellrack", "step_mm": 50, "holes": 3, "pairing": "blue-a"},
  "score": 0.066740823,
  "ranks": {"query_affinity": 1, "load_margin": 2},
  "pair_supported_kg": "810.000",
  "load_margin_kg": "90.000",
  "limiting_component": "pb-mate",
  "anchor": {"key": "pb-a", "recall_channel": "query", "sources": ["lexical", "character", "domain"]},
  "partner": {"key": "pb-mate", "recall_channel": "pair_group", "sources": ["pair-group"]},
  "partner_ranking": [{"key": "pb-mate", "ranks": {}, "score": 0.0, "selected": true}]
}
```

孤梁（锚点凑不成可发放梁对）进入 `pair_board.blocked`（别名 `rejected`），**不出现在 `rows` 榜单中作为梁对发放**，原因码与证据：

| `reason` | 含义 | 关键证据 |
|---|---|---|
| `PAIR_PARTNER_UNAVAILABLE` | 搭档在版但请求时刻/身份下不可售（停用、授权收窄、窗口、市场） | `unavailable_components[].cause`（`service_blocked`/`audience_restricted`/`not_yet_open`/`expired` 等） |
| `PAIR_PARTNER_MISSING` | 配对码组内没有第二个在版构件（未入库或已撤版） | `pair_group_size` |
| `PAIR_LOAD_INSUFFICIENT` | 可见搭档折减后整对最低承载不足 | `blocking_component`、`partner_supported_kg`、`required_load_kg` |
| `PAIR_PARTNER_INCOMPATIBLE` | 搭档几何/净空/成色不合规 | `blocking_component`、`partner_reason`（如 `UPRIGHT_DOES_NOT_MATCH`） |
| `PAIR_PARTNER_UNVERIFIED` | 搭档配对认证或成色字段不可核验 | `partner_reason` |

`pair_board.metrics` 汇总 `seed_anchors`、`seed_groups`、`partner_candidates`、`pair_entries`、`ranked_pairs`、`issued_pairs`、`omitted_pairs`、`orphan_beams`、`pair_group_expansions`、`partner_without_text` 等计数；`recall_paths` 在 M4 三路计数外增加 `pair_group` 扩展条数；`versions` 绑定 `terms/index/policy` 版号。榜单与索引、词典、裁决同快照构造：目录发版换入搭档后，同一 `request` 键再次查询会在新版号下重新装配召回与排位（旧版缓存条目按版号/指纹隔离，不跨版复用），版本不一致时返回 `PAIR_BOARD_VERSION_CHANGED`（409）。

`demo` 输出新增 `pair_showcase` 段，用独立临时台账回放词面外搭档召回、双目标选伴、停用孤梁、承载不足与发版换伴改判五幕，并在 `checks.all_checks_passed` 给出自校验结果。
