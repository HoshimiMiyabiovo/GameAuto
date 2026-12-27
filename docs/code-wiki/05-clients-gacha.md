# 05 · 外部客户端与抽卡领域

本篇覆盖 `clients/`（官方/社区接口）与 `gacha/`（抽卡导入、分析、统一展示）。
两者都以 `storage/workflow_db.py` 为数据落点。

---

## 1. `clients/` 总览

| 模块 | 对接服务 | 主要入口 | 凭据来源 |
|---|---|---|---|
| `mihoyo_sign.py` | `api-takumi.mihoyo.com`、`passport-api.miyoushe.com`、`webapi.account.mihoyo.com` | `sign_games` / `sign_game` / `fetch_sign_overview` / 各类登录 | `app_config.mihoyo_sign.cookie` / `stoken_cookie` |
| `wuwa_kujiequ.py` | `api.kurobbs.com` | `perform_sign` / `fetch_dashboard` / `fetch_daily_data` / `login_with_code` / `login_with_token` | DB `credentials`（`WuwaKujiequProfile`） |
| `wuwa_kujiequ_adb.py` | ADB + WebView CDP | token 抓取 | 真机 ADB 授权 |
| `tajiduo_sign.py` | `bbs-api.tajiduo.com`、`webstatic.tajiduo.com` | `perform_sign` / `TajiduoClient` | `app_config.tajiduo_sign.token` + `deviceid` |
| `tajiduo_login.py` | 虎 SDK / 塔吉多登录 | 短信/密码重登 | `tajiduo_sign.phone/password` |
| `skendfield_sign.py` | `zonai.skland.com`（国服）/ `zonai.skport.com`（国际服） | `perform_sign` / `SkEndfieldClient` | `app_config.skendfield_sign.token` |
| `skendfield_data.py` | 森空岛官方数据 | `fetch_endfield_data` / `build_endfield_snapshot` | 复用签到 token |
| `nte_data.py` | 塔吉多 H5 游戏名片（roleHome + 6 个分区端点） | `fetch_nte_profile` / `build_nte_snapshot` / `slim_nte_raw` / `format_nte_profile_report` | 复用签到 `tajiduo_sign.token` + `deviceid` |
| `endfield_protocol.py` | `https://end-api.shallow.ink` | `perform_query` / `EndfieldProtocolClient` | `app_config.endfield_protocol.api_key` |
| `endfield_gacha.py` | `as.{provider}.com`、`ef-webview.{provider}.com` | `fetch_gacha_records` | 协议 token 同步 |
| `daily_checker.py` | 上述多家 API | `check_games_progress` / `check_all_games` | 各签到配置节 |

### 1.1 米游社

- 支持游戏：原神/星铁/绝区零（`MihoyoGameDefinition`）；
- 签到：`sign_games(cookie, game_keys)` → 逐账号 `_get_sign_info` / `_post_sign`，DS 签名；
- 登录：扫码（`login_by_qrcode_genshin`/`login_by_qrcode_app`）、短信（`send_mobile_captcha`/`login_by_mobile_captcha`）、
  密码（`login_by_password`）、浏览器 Cookie（`extract_cookie_from_browser`）；
- `enrich_cookie_for_record_api(cookie)`：用 stoken 自动换 cookie_token，保证便笺/记录 API 可用；
- `_ensure_fresh_cookie_token`：stoken 自动刷新；
- 脱敏：`_mask_value` / `_cookie_identity`，日志不写完整凭据。

### 1.2 库街区（鸣潮）

- `WuwaKujiequProfile` 保存 token/did/roleId 等；`profile_from_dict` / `profile_to_dict` 与 DB 序列化互转；
- `login_with_code` / `login_with_token` 返回 profile + 角色列表；
- `fetch_daily_data` 取活跃度/体力等；`_with_fresh_token_on_stale` 在 token 过期时刷新重试；
- `perform_sign` 签到；`fetch_sign_records` 签到记录；
- token 可来自 `wuwa_kujiequ_adb.py`：adb forward + WebSocket 读 WebView localStorage
  （`mc-growth-simulator-user-info` / `role-info`）。

### 1.3 塔吉多（异环）

- `TajiduoClient` 封装 BBS/游戏两类签到（`do_bbs_signin` / `do_game_signin`），可选浏览/点赞/分享；
- token 失效判定 `_is_token_expired`，携带手机号+密码时自动重登；
- `token_rotated_cb` 回调把新 token 写回 `app_config`（`persist_tajiduo_token`）；
- 请求头分 `_build_native_headers` / `_build_bbs_auth_headers` / `_build_h5_headers`，DS 由 `_make_ds` 生成。
- `nte_data` 复用同一 token/deviceid 调 H5 游戏名片 7 个端点：`roleHome` 是必需的总览
  （猎人/鉴定/大亨等级、活跃天数、本性像素、都市活力、`weekcopiesremainCnt` 周本次数、
  内嵌的角色/探索/资产/成就汇总），另 6 个详情端点（`characters` / `achieveProgress` /
  `areaProgress` / `realestate` / `vehicles` / `gacha`）best-effort 补齐分区明细，
  单个失败只记 warning，面板对应分区显示空态；gacha 走 android 认证头（见 `gacha/nte_fetch`）。
- `build_nte_snapshot` 把原始响应整理成「中文标签/百分比/时间串都算好」的展示快照
  （`profile` / `metrics` / 角色练度 / 城市探索 / 成就 / 房产 / 载具 / 抽卡），异环术语按社区
  口径：`suit` = 空幕、`suit_level` = 混频等级、`awakenLev` = 觉醒、`likeabilitylev` = 羁遇；
  `rarity_label` 展示 S/A/B（键仍是 `orange`/`purple`/`blue`）。房产条目只带 `chars` 角色 id，
  快照内翻成 `char_names`，QML 不再维护 id→名字映射。
- `slim_nte_raw` 裁掉技能长描述与属性全表（`characters` 整包约 300KB），供「原始数据」折叠区
  与缓存落盘；`snapshot.stale_note` 原样透出官方脚注「所有数据以当日 0 点读取值为准」，
  不把名片数值包装成实时数据。

### 1.4 森空岛（终末地）

- OAuth 链路：token → `grant` → `cred` → 绑定角色 → 签到；
- `_generate_sign(sign_token, path, body)` 生成 HMAC 签名；
- 国服/国际服由 `server` 参数切换 base URL；
- `skendfield_data` 复用同一 token 查 card/detail 与签到日历，`build_endfield_snapshot` 输出
  便笺/理智/干员/帝江号/地区建设/成就/赛季/签到等分区快照，供 `EndfieldCenterView.qml` 渲染。

### 1.5 终末地第三方协议终端

- `endfield_protocol.perform_query(api_key, framework_token, role_id, server_id, query_type)`；
- 作为官方森空岛数据的补充（抽卡统计/账号信息等官方未覆盖项）。

### 1.6 终末地抽卡 token

`endfield_gacha`：

1. 从 `%USERPROFILE%` 下终末地日志读 token（`read_endfield_token_from_log`）；
2. `as.{provider}.com/user/oauth2/v2/grant` 换 u8Token；
3. 绑定账号 → 分页拉角色/武器记录；
4. 返回 `{char: [...], weapon: [...]}` 供 `gacha/endfield_analysis` 归一化。

---

## 2. `daily_checker.py` —— 每日进度 API 汇总

### 2.1 数据结构

| 类型 | 字段 |
|---|---|
| `DailyTaskItem` | `name/current/total/is_completed`，`progress_percent` |
| `GameDailyStatus` | `game_key/game_name/uid/nickname/is_daily_completed/tasks/extra/raw/errors` |
| `DailyCheckResult` | `games/errors/...`，`is_script_success` / `format_daily_result` |

### 2.2 `check_games_progress(config=None, game_keys=None, tracker=None)`

流程：

1. 归一化 `game_keys`（支持 `genshin/hsr/zzz/wuwa/nikki` 别名）；
2. 米哈游三款：
   - `enrich_cookie_for_record_api` 确保 stoken；
   - `ensure_device_headers` 注入设备指纹（降低便笺 1034/10041 风控）；
   - `check_genshin_daily` / `check_hsr_daily` / `check_zzz_daily`；
   - 结果逐条 `tracker.record_task(source=community, extra={current,total})`；
   - 无论是否勾选，绝区零都额外 `_record_zzz_script_tasks`（「活跃度奖励」只在 OneDragon 日志里）；
3. 鸣潮：`check_wuwa_daily_with_retry`（stale 时 8s/20s 重试），`_record_wuwa_to_tracker`；
4. 异环：`check_tajiduo_daily`，roleHome 数值只展示（`stale`），不作完成依据；
5. 终末地：`_check_endfield_via_skland`（官方）或协议终端；
6. 错误逐游戏 `tracker.record_error`，不中断其他游戏。

**设计要点**：API 只负责"补数据"，不负责最终裁决；最终裁决统一走
`GameDailyRecord.completion_state()`（见 04 篇）。

---

## 3. `gacha/` 抽卡领域

### 3.1 统一架构

```mermaid
flowchart LR
    subgraph Sources["数据源"]
        UIGF["UIGF JSON"]
        HGY["HoYo.Gacha SQLite"]
        WWX["鸣潮 XLSX / pool.json"]
        EFJ["终末地 JSON / Token"]
        NIKKI["暖暖共鸣 JSON / Pearpal"]
        NTE["异环塔吉多快照"]
        AZUR["蓝色星原 OCR / 悠悠导入"]
    end

    subgraph Import["导入层"]
        HI["hoyo_importer"]
        SY["gacha/sync"]
        WA["wuwa_analysis"]
        EA["endfield_analysis"]
        NF["nikki_resonance_fetch"]
        AS["azur_promilia_sync / yoyo"]
    end

    DB[("workflow.sqlite3<br/>gacha_imports + gacha_records")]
    HUB["gacha/hub.py<br/>统一 payload"]
    UI["GachaView.qml"]

    UIGF --> HI
    HGY --> HI
    WWX --> WA
    EFJ --> SY --> EA
    NIKKI --> NF
    NTE --> HUB
    AZUR --> AS
    HI --> DB
    WA --> DB
    EA --> DB
    NF --> DB
    AS --> DB
    DB --> HUB
    HUB --> UI
```

### 3.2 `hub.py` —— 统一门面

- `GACHA_GAME_DEFS`：各游戏 `label` / 高稀有度标准 / 保底上限 / 图标分组；
- `build_hub_payload(db, selected_game, selected_uid="", catalog=None)`：
  - `_account_rows` / `_game_counts`：账号与记录数；
  - 按游戏分派 `_build_hoyo` / `_build_wuwa` / `_build_endfield` / `_build_nikki` / `_build_nte` / `_build_azur_promilia`；
  - `_assemble` 统一 `overview/pools/recent/top_items/breakdown/luck`；
  - 失败返回空壳 + `error`，UI 显示空态而不是整页报错；
- `build_high_rarity_records(...)`：按卡池/稀有度取明细（`_records_hoyo` / `_records_wuwa` / …）；
- 异环：`_load_nte_snapshot` / `_merge_nte_snapshot` 合并塔吉多官方快照；
- 蓝色星原：`_azur_pool_name` / `_azur_pool_category` 处理池分类。

**原则**：hub 不复制各游戏统计逻辑，只做"适配 + 汇总 + 展示口径"。

### 3.3 导入与分析模块

| 模块 | 输入 | 输出/关键函数 |
|---|---|---|
| `hoyo_importer.py` | UIGF JSON / HoYo.Gacha SQLite | `import_uigf` / `import_hoyogacha_db`；`_normalize_record`、SHA256 去重 |
| `hoyo_analysis.py` / `genshin_analysis.py` | DB 记录 | 总览/卡池/五星历史/保底/命座/精炼 |
| `endfield_analysis.py` | 终末地 gachaData JSON | `load_endfield_gacha` / `build_overview` / `build_six_star_history` / `build_pity_analysis` |
| `wuwa_analysis.py` | 库街区 XLSX / whimbox pool JSON | `load_wuwa_gacha` / `load_wuwa_pool_json` / `build_wuwa_*` / `db_to_wuwa_records` |
| `sync.py` | 游戏本地缓存/日志 | `sync_hoyo_gacha`（API URL 提取）、`sync_wuwa_gacha`（elog 解密）、`sync_endfield_gacha_from_log` |
| `catalog.py` | 米哈游活动配置/观测枢、库街区、终末地官网、异环名称表/wiki、暖暖 gongeo CDN、蓝色星原 BWIKI | `Catalog` 单例、`get_catalog()`、元数据 24h 缓存（旧缓存缺蓝原桶自动单源补刷）、图标按 URL 哈希长期缓存 |
| `luck_analysis.py` | DB 记录 | `build_hoyo_luck` / `build_wuwa_luck` / `pool_up_stats` / 欧非度 |
| `nikki_resonance_fetch.py` | Pearpal/ClickHouse | JWT/momoToken、snappy 解码、`fetch_all_records` |
| `nikki_resonance_analysis.py` | 共鸣 JSON | 归一化/统计 |
| `nikki_item_catalog.py` | GitHub/jsdelivr locale JSON | item_id → 中文名/类型，7 天缓存 |
| `azur_promilia_kcp.py` | 抓包数据（诊断） | KCP 重组 + protobuf 解码，不碰网卡/驱动；线上载荷是 AES-GCM 密文，解不出记录 |
| `azur_promilia_capture.py` / `_job.py` | 提权子进程（已停用） | 采集任务、文件握手、进度；2026-12-27 起仅作协议诊断，收到 KCP 消息 20 秒 0 记录即报错 |
| `azur_promilia_ocr.py` / `_sync.py` / `_yoyo.py` | OCR/映射表/第三方工具（现行） | 记录归一化、池分类、字段适配 |
| `azur_promilia_yoyo_runner.py` | 外部 yoyo-gate exe（自备，不提供下载） | 校验 exe、`ShellExecuteExW(runas)` 启停、监视 `data.json`（稳定两轮）后交给 `_yoyo.py` 入库 |

### 3.4 数据落库约定

`gacha_records` 业务键去重：

| 游戏 | 记录 ID 口径 |
|---|---|
| 米哈游系 | `uid + gacha_time + item_id + gacha_type`（由 importer 规范化） |
| 鸣潮 | `wuwa_{uid}_{time_compact}_{resource_id}` |
| 终末地 | `endfield_{uid}_{time}_{pool}_{item}` 类口径 |
| 蓝色星原 | `azur_{uid}_{time}_{item}`（映射表缺失时报错而非猜测） |

`gacha_imports` 记录每次导入的源文件、SHA256、时间、条数；重复导入靠业务键幂等。
`migrate_gacha_uid` 支持把临时 UID 记录迁移到正式 UID。

### 3.5 新增抽卡数据源清单

1. 解析器放 `gacha/`，输出统一 `gacha_records` 行（含 `game_code/uid/record_id/time/item_id/item_name/rarity/pool_name`）；
2. 用 `db.upsert_gacha_records` 落库，重复导入必须幂等；
3. 在 `hub.GACHA_GAME_DEFS` 登记展示口径（高稀有度、保底上限）；
4. 在 `hub.build_hub_payload` 增加 `_build_<game>` 分支；
5. 图鉴项在 `catalog.py` 增加来源（可选）；
6. UI 的 `bridge_views/gacha.py` 增加导入/同步 Slot（如需要）。

> AI生成
