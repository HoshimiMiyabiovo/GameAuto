# 凭据加密、平台协议与 WebUI 安全

> 由 AGENTS.md 拆分；改动相关代码前先读本篇。

## 凭据 DPAPI 加密（2026-10-25 起含 phone）

- `settings/manager.py` 的 `_SENSITIVE_SUBSTRINGS` 决定哪些键落盘自动 DPAPI 加密（token / cookie / password / secret / api_key / **phone**）。登录手机号是 PII（塔吉多、库街区都靠它自动重登），曾以明文落盘，2026-10-25 已纳入清单并自动迁移为密文。
- `load()` 内置自愈迁移：检出盘上明文敏感值 → `save()` 重写为密文，读取方无需兼容分支（`secure_store.resolve` 对无前缀明文原样返回）。新增敏感字段直接让键名命中清单即可，**不要自建加密逻辑**，也不要把新键加进 `_SENSITIVE_EXCLUDE`。
- 注意：运行中的旧 GUI 进程保存配置会把新纳入清单的字段写回明文——重启 GUI 后首次 load 自动再加密，属自愈场景，但改完清单应重启 GUI。
- **`.bak` 参与恢复（2026-11-09 起）**：`save()` 落盘前先写加密副本到 `.bak`；`load()` 遇主文件 JSONDecodeError/OSError 时先读 `.bak` 恢复并回写主文件，恢复不了才回退默认值——直接回退的话下一次任意 save() 会把仅存于 config 的凭据（cookie/token/邮箱密码）用默认值洗掉（审计 P1-7）。`.bak` 内容=加密后的 overrides（02 篇原有约定不变）。
- **凭据值永不进日志（2026-11-09 补两处）**：nikki `_request_bytes` 失败日志只打 `path.split("?",1)[0]`（verify 接口把 Momo Token 拼在 query，401 时曾整串落日志）；mihoyo QR 轮询失败分支只打 tokens 的类型/个数/键名，禁止 `repr(tokens_raw)`（元素含 stoken/game_token 原值）。新增带密 query 的接口一律照 nikki 口径处理，或改 POST body。
- **DPAPI 解密失败返回空串（2026-11-10 起）**：`secure_store.resolve` 解密失败不再把 `dpapi:...` 密文当值返回（下游拿它当 token 请求必败且难排查），改为 ERROR 留痕 + 返回空串，让上层走"未配置"分支。
- **工具脚本凭据传递**：控制 token 类参数走环境变量（如 okww runner 的 `GAMEAUTO_OKWW_TOKEN`），命令行参数对同用户其他进程可读；`debug_github` 等带 token 的工具读 `GITHUB_TOKEN` 环境变量，禁止在源码里留 token 占位模板（诱导提交真值）。
## Mihoyo Cookie Notes

- browser_cookie3 access to Edge cookies may require administrator privileges on this Windows environment.
- Do not swallow RequiresAdminError and then report it as "cookie not found". Surface the real permission problem.
- QML GUI (Flet 已暂停维护) should elevate before attempting Edge cookie extraction.
## WebUI 安全约定 (2026-10-28)

- **未设置账号不启动**：`webui_auth` 没有账号时 `app/gui.py` 不启动 WebUI；在 GUI 的 WebUI 设置页保存账号后立即后台启动（`ui.webui.app.start_webui_background`）。
- **全接口鉴权**：除 `/api/auth/*` 与 `/api/health`，所有 `/api/*` 以及 `/ws/logs` 都必须校验 token；禁止恢复 `has_account()` 时绕过鉴权的写法。
- **WebUI 会话仅走 HttpOnly Cookie**：`auth_api.login` 只通过 `HttpOnly`、`SameSite=Lax` Cookie 下发会话 token，禁止在响应体返回明文 token 或写入 `localStorage`/WS query；`/ws/logs` 建连前校验 `Origin` 在 `_WEBUI_ORIGINS` 白名单内且不接受 `?token=`。
- **WebUI 并发锁**：`auth.py` 会话/限频字典与 `state.py` 日志缓存字典均加锁读写；所有执行动作（含 `clickseq.play`）入口必须先走 `try_acquire_running` 抢占运行锁并在 `finally` 释放。
- **Agent 网关显式 hwnd 校验**：`agent/desktop.py` 的 `_resolve_window_impl` 对显式传入的 `hwnd` 必须校验 `_window_proc_name(hwnd) in _library_game_processes()`，拒绝向非游戏进程或提权系统窗口跨窗截图/OCR/注入输入。
- **点击序列名**：统一走 `runtime/click_sequence.sequence_path()`（`Path(name).name == name`），禁止再用 `目录 / f"{name}.json"` 直接拼接。
- **配置备份**：`settings/manager.save()` 的 `.bak` 必须写加密后的 persisted；禁止 `shutil.copy2` 旧文件，否则新增敏感字段迁移会把明文留在备份里。
- **前端**：`ui/webui/static/app.js` 所有 innerHTML 动态值必须经 `esc()`，URL 经 `safeUrl()`；禁止用名字拼 inline onclick。
- **CORS**：只允许 `http://localhost:60171` / `http://127.0.0.1:60171`，不要再放开任意 localhost 端口。
## genshin.py 已验证事实 (sourced from site-packages/genshin/)
### 登录方式与 stoken 获取

| 登录方式 | genshin.py 方法 | 返回 stoken? | 备注 |
|---------|-----------------|-------------|------|
| passport-api 扫码 | `login_with_qrcode()` → `QRLoginResult` | **NO (model丢弃)** | QRLoginResult 模型只6字段，但 `client.cookie_manager.cookies` 含完整 Set-Cookie（含 `game_token`）→ 可转 stoken |
| Web 密码登录 | `login_with_password()` → `CNWebLoginResult` | **NO** | CN `loginByPassword` 接口 Set-Cookie 不含 login_ticket/game_token/stoken。JSON body 的 data 被 genshin.py 丢弃 |
| 短信验证码登录 | `login_with_mobile_number()` → `MobileLoginResult` | **NO** | 同上，Set-Cookie 不含可转换成 stoken 的字段 |
| App 密码登录 | `login_with_app_password()` | **YES** | **仅海外** (`@region_specific(OVERSEAS)`)，国服不可用 |
| hk4e-sdk 扫码 | 手写（本项目） | **NO** | 已删除 |
### game_token → stoken 转换

- API: `POST https://passport-api.mihoyo.com/account/ma-cn-session/app/getTokenByGameToken`
- genshin.py 实现: `fetch_stoken_with_game_token()` at `site-packages/genshin/client/manager/cookie.py:L222-L243`
- DS 签名: `generate_passport_ds(body)` with salt `"JwYDpKvLj6MrMqqYU6jTKF17KNO2PXoS"`
- 请求体: `{"account_id": int, "game_token": str}`
- headers: `x-rpc-device_id`, `x-rpc-device_fp`, `x-rpc-app_id: "bll8iq97cem8"`, `DS`
- 返回: `StokenResult(aid, mid, token)` — `token` 就是 stoken 字符串
- **source**: passport-api 扫码的 `queryQRLoginStatus` JSON body (`resp.data["data"]["game_token"]`) 中包含 `game_token`，**不在 Set-Cookie 里**。genshin.py 的 `_check_qrcode()` 丢弃了 body 中除 status 之外的所有字段，所以必须用 `_raw_request` 直接抓
- **已验证失败**: hk4e-sdk 的 game_token 调此接口返回 retcode -100 "登录状态失效"
- **本项目实现**: `complete_qrcode_login()` 中用 `_get_stoken_by_game_token_via_genshin()` 转换
### Geetest 行为验证

- genshin.py 对战迹/便笺 API 触发 `GeetestError` (retcode 10035/5003/10041/1034)
- genshin.py 内部尝试 `create_mmt()` → `solve_geetest()` → 用 `x-rpc-challenge/seccode/validate` 头重试
- **但 `verify_mmt()` 仅海外** (`@region_specific(OVERSEAS)`)，CN 没有 verify 端点
- **结果**: 国服即使走完滑块，重试仍然失败 (retcode=10041 或 5003)
- **已知死路**: 自编 `verifyVerification` URL 不存在 (retcode -1)
- **国服唯一解法**: cookie 中必须包含 stoken，直接跳过 Geetest
- **本项目策略**: `check_games_progress()` 中先 `enrich_cookie_for_record_api()`，无 stoken 则跳过便笺查询，不触发风控
### 战迹/便笺 API 端点 (国服)

| 游戏 | URL |
|------|-----|
| 原神 | `https://api-takumi-record.mihoyo.com/game_record/app/genshin/api/dailyNote?role_id={uid}&server={server}` |
| 星铁 | `https://api-takumi-record.mihoyo.com/game_record/app/hkrpg/api/note?role_id={uid}&server={server}` |
| 绝区零 | `https://api-takumi-record.mihoyo.com/event/game_record_zzz/api/zzz/note?role_id={uid}&server={server}` |

DS 签名: `generate_cn_dynamic_secret(body=None, query=params)` + salt `DS_SALT[CHINESE]`
### Cookie 使用

- `genshin.Client("stoken=xxx; stuid=123; cookie_token=yyy; ...")` **原生支持 cookie 字符串**
- `cookie_manager.cookies` 是 `dict[str, str]`，直接取 `cookies.get("stoken")`
- 国服便笺查询需要 cookie 中包含 stoken，否则必触发 Geetest
### 禁止做的事情

- **禁止编造 API 端点**: 所有端点必须能在 genshin.py 源码或官方文档中找到
- **禁止硬编码 DS salt**: 从 `genshin.constants.DS_SALT` 动态读取
- **禁止用 x-rpc-challenge/seccode/validate 头调战迹 API**: 该方式未在 genshin.py 中出现，是瞎编的
- **禁止假设 hk4e-sdk game_token 能换 stoken**: 已验证失败 (retcode -100)
### CredentialInput 双向同步 (重要)

- `components/CredentialInput.qml` 的 `text` 属性**必须保持双向同步写法**：
  `property string text: ""` + `onTextChanged` 写穿 `__input`，`__input.onTextChanged` 回写
  root.text（带 `!==` 守卫防循环）。**禁止**改回纯绑定 `property string text: __input.text`——
  纯绑定下外部赋值（onCredentialsChanged 回填）只改 property，内部输入框不更新，
  表现为"凭据存了但输入框是空的"。
- 塔吉多/鸣潮/终末地三个页面的所有凭据框（token/password/deviceid/手机号）都用此组件，
  页面内**不允许残留裸 HusInput 接收凭据**。
- 测试注意：HusInput 内部真实 TextInput 在 contentItem（Loader）里，不在 children 链，
  实例化测试直接对 HusInput 自身 `property("text")` 断言。

### 签到凭证获取入口（2026-11-18 补齐 QML）

QML 迁移后凭据获取按钮一度是死的（有按钮无 onClicked），只留下"手动粘贴"。现接线：

| 页面 | 入口 | 后端 | 产物 |
|---|---|---|---|
| 抽卡/米游社 | 打开登录页 | `openMihoyoLoginPage` | 浏览器打开米游社登录页 |
| 抽卡/米游社 | 抓取 Cookie（Edge/Chrome/Brave） | `fetchMihoyoCookie` → `extract_cookie_from_browser` | `mihoyo_sign.cookie`（manager 加密） |
| 抽卡/米游社 | 扫码登录 | `runMihoyoQrLogin` → `complete_qrcode_login` | cookie + `stoken_cookie`（含便笺 stoken） |
| 抽卡/米游社 | 执行签到 | `runMihoyoSign(cookieText)` | 先同步保存输入框 Cookie，再按勾选游戏签到并写 tracker |
| 鸣潮/库街区 | 手机号+验证码登录（APP/H5） | `runWuwaKujiequCodeLogin` → `login_with_code` | token/did 进 DPAPI credentials 表；phone/source/roles/profile(不含密钥) 进配置 |
| 鸣潮/库街区 | ADB 抓取 Token | 已有 | token/did 加密入库 |
| 异环/塔吉多 | 密码登录 | `runTajiduoPasswordLogin` → `complete_password_login` | token/**refresh_token**/deviceid/uid/phone/password 写配置 |
| 异环/塔吉多 | 发送验证码 + 验证码登录 | `sendTajiduoSmsCode` / `runTajiduoSmsLogin` | 同上；验证码登录不覆盖已有密码 |
| 异环/抽卡页 | 塔吉多在线同步（抽卡） | `syncNteGachaOnline` → `nte_fetch.sync_nte_gacha_online` | 官方聚合+稀有明细入库、快照落 `data/cache/nte_tajiduo_gacha/`；token 失效自动轮换/重登并回写配置 |
| 终末地/森空岛 | 打开登录页 + 从浏览器抓取 Token | `openSklandLoginPage` / `fetchSklandToken` → `extract_token_from_browser` | `skendfield_sign.token`（manager 加密） |

森空岛官方登录接口是存在的（手机号密码 `as.hypergryph.com/user/auth/v1/token_by_phone_password`、
短信 `send_phone_code` + `token_by_phone_code`、扫码 `gen_scan/login` + `scan_status` +
`token_by_scan_code`），但自建登录要过数美 `dId` 设备指纹和 Geetest 风控。本工具
不自造指纹，改走**官方网页正常登录**后的 `ACCOUNT` Cookie，调用
`web-api.skland.com/account/info/hg` 换 token，等价于用户本人在浏览器登录。
库街区验证码仍需先在库街区 App/网页端取得（官方没有开放发送短信验证码接口）；
塔吉多 deviceid 留空时会自动生成并回填。
`mihoyo_sign` 的 `stoken_cookie` 在浏览器抓取未带回 stoken 时保留旧值，避免把扫码得到的
便笺登录态覆盖掉。

### 森空岛 zonai 数据端点事实（2026-12-12 实测 + 上游源码核对）

- **终末地在 zonai 上只有 3 个端点**：`/game/player/binding`（角色绑定）、
  `/game/endfield/card/detail`（全部游戏数据）、`/game/endfield/attendance`
  （GET 查签到日历 / POST 签到）。`card/assist`、`spaceship`、`domain`、`char`、
  `achievement`、`gacha` 这些看起来该有的路径**不存在**（全库检索 0 命中，实测 404），
  想加字段先看 card/detail 是不是已经有了。
- `card/detail` 的 `data.detail` 一次给 17 个块：`base` / `chars[]` / `achieve` /
  `spaceShip` / `domain[]` / `dungeon` / `bpSystem` / `dailyMission` /
  `weeklyMission` / `credit` / `warEchoes` / `indieHard` / `seekSuspicion` 等。
  **体力 `dungeon` 与基建 `spaceShip` 是 `detail` 的直接子键**——skland-kit 的
  `types/player.ts` 把它们错挂在 `domain[]` 元素下，照抄类型声明会取不到体力。
- 签名串是 `path + query + body + timestamp + headerJson`，**query 段不能漏**
  （`skendfield_sign._generate_sign` 只拼 path+body，带 query 的接口要用
  `skendfield_data._sign_with_query`，否则 `code=10000`）。headerJson 的键序固定
  `platform,timestamp,dId,vName`。
- 业务码：`10000` cred/token 过期或签名不匹配、`10001` 需重新登录/未绑定、
  `10002` 未登录、`10003` 签名或本地时间异常。`skendfield_data._RESPONSE_CODE_HINTS`
  把这几个码翻成"下一步该干什么"写进返回 message。
- `attendance` 的 `data` 除 `calendar[]` 外还有 `hasToday`（今天签没签）与
  `resourceInfoMap{awardId:{name,count,icon}}`（奖励名靠它翻译，别自己编）。
  `calendar[]` 是按天推进的前缀（前 N 格 done），第 N 格即最近奖励、第 N+1 格是下一格；
  前缀不连续时不要猜。
- card/detail 整包约 1.2MB（28 名干员 × 4 技能 × 12 级参数表），展示/缓存前先过
  `slim_card_detail_raw` 裁掉长描述（约降到 0.35MB），键结构保留便于排查。
- **帝江号舱室不给干员名**：`spaceShip.rooms[].chars[].charId` 只有 `chr_0005_chen`
  这类代号 + 头像。名字不用维护 id→名 静态表——同一个响应里 `detail.chars[]` 的
  天赋/技能节点 id（`talent.attrNodes`、`latestSpaceshipSkillNodes`、
  `charData.{ability,combat,cultivation}Talents[].id`）都是 `<charId>_<后缀>`，
  按前缀认领即可（`_resolve_space_char_names`，实测 15/15 命中）。注意只接受
  "完全相等"或"charId + '_' 开头"，否则 `chr_0001_tes` 会误吞 `chr_0001_test`。

### 塔吉多协议事实（2026-11-29 实测，抽卡在线直拉时逆向确认）

- **请求头风格决定 token 权限范围**：`/usercenter/api/login` 换 BBS token 时，iOS/
  HTAssistant 风格头签出的 accessToken 对 `/apihub/awapi/yh/*`（gacha/characters）
  一律 401；android okhttp 风格头（okhttp/4.12.0 + `platform: android` + `deviceId` +
  `debug-uid: 3`，appVersion 1.2.8 + 同版本 ds）签出的 token 全端点可用，对签到
  （native iOS 头）与 roleHome（H5 头）无副作用。换 token 必须保持 android 风格头。
- **refreshToken 轮换（V1）**：`POST /usercenter/api/refreshToken`，
  **Authorization 放 refreshToken 本身**（不是 accessToken），appVersion 固定 legacy
  1.2.5、ds 同按 1.2.5 算，无 body；返回新 accessToken+refreshToken。
  `/usercenter/api/refreshTokenV2` 对 V1 签发的 refreshToken 返回 402。
  **refreshToken 是轮换制**：刷新一次旧值立即作废，返回的新对必须马上落盘
  （`persist_tajiduo_token`，键含 "token" 自动 DPAPI）；落盘失败下次自动走账密重登兜底。
- **gacha 接口口径**（协议逆向参考 nte-assistant，MIT）：`GET /apihub/awapi/yh/gacha?roleId=`
  返回**每池聚合**（tab 池名/drawCount/rareCount/average/m=保底上限/playerOver）+
  **稀有出货明细**（charid/rareCount=距上次出货抽数/luckyType/timeStamp 毫秒），
  **不是逐抽流水**；明细 `time` 字段恒为抓取日，出货时间必须用 timeStamp 还原；
  记录疑有约 180 天滚动期，明细之和小于 drawCount 时垫数估算只是上界。
- **抽卡物品图标官方 CDN**（2026-12-27 从名片 H5 bundle `Ne` 常量核对并实测 200，无需鉴权）：
  `https://webstatic.tajiduo.com/bbs/yh-game-records-web-source`；角色方形头像
  `/character/tall/<数字id>.PNG`（**大写** `.PNG`，200×200）、弧盘图标
  `/character/fork/<fork_xxx>.png`（**小写** `.png`，256×256）。导出器 `core.json` 里
  `category=character` 全是纯数字 ID、`category=fork` 全是 `fork_` 前缀（时装/滑翔翼/骰子
  为 `Fashion_*`/`Dice*` 等，不命中这两条规则）。官网 CSS `role-tab` 只覆盖部分老角色，
  环世全鉴（`wiki.mysqil.com`）对新角色/弧盘收录滞后时，用官方 CDN 兜底最稳。
- **凭据红线沿用**：塔吉多 token/refresh_token/password/phone 全在 `tajiduo_sign`
  配置段（键名命中 manager 敏感清单自动 DPAPI），日志只打 uid/布尔值，凭据值永不进日志。

### 米哈游抽卡 URL 协议事实（2026-11-29 实测，崩铁 2.54）

- **记录页 URL 只落 data_1**：2.54+ 记录页换 UI（页面迁 `act.mihoyo.com/sr/event/xxx`，
  e20260928wishrate 系，路径随活动变），带 authkey 的 URL 作为 Chromium blockfile
  entry key 落进 `data_1`；响应体因 `Cache-Control: no-store` 不落盘。只扫 data_2
  的旧写法从此全盲（原神/绝区零未验证，建议同口径处理）。
- **新旧端点共用同一枚 authkey**：新端点 `getBlindBoxLog`（page/size/max_id 分页）
  是 `getGachaLog` 的继任者；`auth_appid=webview_gacha` 的 key 在两个端点通用。
  webview 活动页（回归活动/出率公示等）也带同源 webview_gacha key，光靠
  auth_appid 区分不出记录页——靠探测 retcode 兜底，不要按 URL 路径猜。
- **getAuthKey 铸 key 端点已下线**：`common/gacha_record/api/getAuthKey`、
  `common/hkrpg_gacha_record/api/getAuthKey` 均 404（stoken+DS 签名正确也 404），
  stoken 现铸 authkey 的社区老做法已死。内存读取路线被 mhyprot 拦（OpenProcess
  winerror 5），代理抓包是剩余选项但成本高。
- **缓存文件会被游戏独占，但能带 DELETE 共享读**（2026-12-18 更正）：记录页开着时
  webview 以 `FILE_SHARE_DELETE` 握 Cache_Data 文件，Python 的 `open()` 只申请共享
  读写、不申请删除共享 → CreateFileW 直接拒绝，报 PermissionError（ACL 是 Users
  FullControl，不是权限问题；同一文件用 `FileShare.ReadWrite` 也失败，补上
  `FileShare.Delete` 立刻可读）。实测原神开着时 4 个 `data_*` 按 60 次/6s 全失败，
  换成 `FILE_SHARE_READ|WRITE|DELETE` 后能读到当次页面刚写进去的 authkey。
  旧结论「关掉记录页才释放」只在 `open()` 口径下成立，已在 `_read_cache_bytes`
  统一按删除共享读，游戏开着也能同步。data_2 的 URL 按 offset 追加写（rfind 取
  最新），但环形覆盖后 offset 不再等价新鲜度，多候选 + 探测才是稳态。
- **2001 是「请求太密」不是「key 坏了」**（2026-12-18 实测）：原来只有同池翻页
  之间 sleep 3s，池与池之间、探 key 之间是连着发的 → 点一次同步会在 1 秒内打
  3 个请求，第三个直接 `2001 visit too frequently`，整次同步中断。改成池内
  `HOYO_PAGE_GAP`、池间 `HOYO_POOL_GAP`（均 3s）后，一次 25 个请求、71.8s 跑完
  零限流；「2s 一拉」仍在危险区，不要为了快调回去。撞上 2001 用
  `HOYO_RATE_LIMIT_BACKOFFS`(20/60/180s) 重试**同一请求**，不换 key、不连点
  （换 key 会扩大限流面，连点只延长冷却）。
- **凭据红线**：authkey 等价于一段有效期的抽卡记录凭证，永不进日志/落库
  （`sync_hoyo_gacha` 只落记录行，与「账号表不存 gachaUrl」同一口径）。

### 蓝色星原抽卡协议事实（2026-12-05 调研，**含证伪结论**）

> 完整调研记录见 [notes/azur-promilia-gacha-research-20261205.md](../notes/azur-promilia-gacha-research-20261205.md)。
> 这里只留最容易重复踩的判断口径。

- **没有"记录页链接"这条路**：抽卡记录是**游戏原生 UI**，不是 WebView。
  浏览器历史（`LocalLow/manjuu/AzurPromilia/Vuplex.WebView/.../History`）里
  只有问卷与 B 站外链；`Player.log` 的 `NetSupport` 接口全集里也没有记录接口
  （`gachapooldetail` 是**卡池元数据**，不是历史明细）。别照搬原神那套
  「复制 authkey URL」的做法。
- **真实通道**：KCP over UDP **2001**，`manjuu/gate/v3` 自研加密协议。
  包头 24 字节 `conv/cmd/frg/wnd/ts/sn/una/len`（小端）；`cmd` 是**十进制
  81~84**（不是 0x51）；`frg` 倒序分片。端口上混有非 KCP 流量，必须按
  `cmd` 过滤。载荷头部约 34 字节可读，**其后为 AES-GCM 密文**。
- **解密要握手，但握手不是瓶颈**：`manjuu/gate-handshake/v3` + X25519 + HKDF +
  AES-GCM。三条口径（2026-12-05 第三轮复核，见
  [notes/azur-promilia-handshake-feasibility-20261205.md](../notes/azur-promilia-handshake-feasibility-20261205.md)）：
  ① 加密在**托管层**，用 BouncyCastle（`X25519PublicKeyParameters` /
  `GcmBlockCipher` / 自定义 Cipher 类有 `_parameters`/`_iv`/`_sBoxLength`），
  **不在** `GameAssembly.dll` 的原生汇编里——别再去搜 AES-NI 指令簇；
  ② `global-metadata.dat` magic 异常但**字符串区可读**（部分字节擦除），
  `manjuu/gate-handshake/v3` 存为 `msnj.u/·a7e-hand··ake/v3`（24 字节里 18 字节吻合），
  `命名空间|类型` 表和 `Protocol.cs|CSxxx/SCxxx` 清单都能捞出来；
  ③ 登录阶段**就走 KCP**（`login line timeout ... linePort=2001, conv=1`），
  握手是 KCP 上的第一批应用层消息，不是独立通道。
- **"能解密" ≠ "能取数"**：抽卡历史是服务端响应，要带 MJSDK 票据 + 设备指纹
  （`BuildCsEnterGame(MJSDKUserInfo, MJSDKDeviceInfo, ...)`）+ 走完进游戏会话链，
  且游戏侧有 ACE 内核驱动。**纯自实现 = 伪造客户端接入**，不做。
- **红线**：会话密钥、握手私钥同等凭据，永不进日志/落库/进仓库。
  自己重写 gate/v3 属长期维护负担，官方改版必须跟。
- **落地形态（2026-12-05，2026-12-27 停用）**：走「本地旁路抓包」，不实现握手、不解密：
  WinDivert 只读 UDP 2001 并把包原样回注（`gacha/azur_promilia_capture.py`
  把 recv+send 绑成原子步骤，任何异常路径都不允许吞包）。**载荷在抓到时就
  解不了**（34 字节头之后是 AES-GCM 密文），线上流量从未产出过可入库记录；
  旧脚本 `idle-stop` 只在 `records > 0` 时生效，每轮白等满 600 秒——2026-12-27
  起抽卡页撤下提权采集入口，桥接旧槽位立即拒绝，工具收到 KCP 消息 20 秒仍
  0 条记录即报错收尾；代码保留作协议诊断，绝不伪造数据。
- **身份**：提权抓包链路的落库 uid 只取回包里的 `player_id`，抓包侧不读账号
  配置、不落任何 token；现行 OCR/悠悠导入的账号 uid 来自 `yoyo-data` 的
  `account.uid`（OCR 从已有账号列表取，不读 `player_id`）。
- **抽卡历史不落地**：本地没有历史记录缓存（`LocalLow\manjuu\AzurPromilia`、
  `Manjuu\GameData`、安装根 `AppData\data` 都查过），只在服务端 + 内存。
  所以「读本地存档」这条捷径不存在；能走的路只有 OCR 读原生 UI、导入第三方
 导出文件（悠悠 `data.json`）、托管层只读 hook（有 ACE 风险，不做）、抓包
 （已停用，解不了密）四类。**推荐 OCR + 悠悠导入**：UI 本来就明文渲染，项目
 已有成熟的 OCR/点击/场景识别链路，零协议风险，不受协议改版影响；首次用
 OCR 前先导入一次悠悠 data.json 建立账号（带 uid）。
- **外部悠悠采集器开关（2026-12-27）**：yoyo-gate 闭源、需管理员、含 WinDivert
  且在握手层改包（核查见 notes/azur-promilia-yoyo-plugin-20261206.md）；本仓**不下载、
  不分发**，只按用户自备 exe 路径拉起并导入其 `data.json`。开关默认停、每次启动
  过 UAC、只按本次 PID 停止；不读取/不落盘它的 `frames.jsonl`、`trace.jsonl`
  （可能含登录明文帧）。

> AI生成
