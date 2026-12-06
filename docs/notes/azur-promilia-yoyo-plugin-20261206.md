# 蓝色星原抽卡记录：yoyo-plugin 仓库对照（2026-12-06）

> 承接 12-05 三篇调研（[通道证伪](azur-promilia-gacha-research-20261205.md) /
> [客户端静态逆向](azur-promilia-client-reverse-20261205.md) /
> [握手可行性](azur-promilia-handshake-feasibility-20261205.md)）。
>
> 本篇回答：**把 yoyo-plugin 仓库拉下来，对昨天的结论有没有帮助？**
> 结论是：协议层没有新帮助，**数据契约层帮助很大**——它把我们最缺的
> 「第三方导出格式」直接公开了，而且字段和我们已有的映射表完全对得上。

## 一句话结论

昨天判断的「别自己重写协议」被这个仓库再次印证：采集器内部
`capture → kcp → reasm → crypto → lz4 → proto → session` 一条龙全做完了，
但**是闭源二进制**；真正能拿来用的是它公开的上传契约
（`yoyo-data` v2，POST 任意 URL + Bearer），也就是说
**P5「导入第三方导出」可以从"人工找文件"升级成"直连回传"**，
我们这边只差一个薄适配层。

## 一、这个仓库是什么

| 项 | 事实 |
|---|---|
| 定位 | 云崽（Yunzai）QQ 机器人插件，蓝色星原图鉴 + 抽卡记录 |
| 版本 | 插件 `0.99-beta.8`；采集器 `.env` 写 `0.99-beta.4` |
| 采集器 | `gate/build/yoyo-gate-inner.exe`（12.5 MB，**仓库内直接提交**） |
| 打包 | `gate/pack.js` 纯 Node 拼 SFX：`[launcher][env][inner exe][MAGIC]` |
| 运行 | `launcher/yoyo_gate_launcher.exe` 解到 `%TEMP%\yoyo-gate-run-<pid>\` 再起内层 exe；清单 `requireAdministrator` |
| 回传 | `POST /yoyo/gate/collect`，`Authorization: Bearer <token>`，body 就是整包 JSON |
| 许可 | 仓库根目录**没有 LICENSE 文件**，仅 `package.json` 写 `"license": "ISC"` |

采集器本体经字符串取证：**PyInstaller + Python 3.13 + pywebview + WinDivert**，
不是昨天笔记里那个 Rust + Tauri + `kcp_bridge.dll` + `--collect --port --nonce`
的工具。两条独立实现，输出格式也不同（今天这个是 `yoyo-data`，昨天那个是 `display-v1`）。

内层模块名（编译进 PYZ，但字符串可见）：

```
gate.capture  gate.kcp   gate.reasm  gate.crypto  gate.lz4
gate.proto    gate.session  gate.bridge  gate.collector
gate.gacha    gate.player  gate.player_data  gate.player_protocol
gate.hero_stats  gate.ui
```

这串名字（配合 `WinDivert64.sys`）指向一条完整链路：
抓包 → KCP 重组 → 解密 → LZ4 解压 → protobuf 解析 → 会话/抽卡。
也就是说**解密这层它已经在本地做完了**，只是代码不在仓库里。
对我们的意义不是"抄"，而是"这条路的工程量已被别人验证"。

## 二、对昨天结论的逐条对照

| 昨天的结论 | 今天的证据 | 判断 |
|---|---|---|
| 抽卡记录是原生 UI，没有带 authkey 的记录页链接 | 采集器只抓 UDP 2001 的 KCP，全程不碰 HTTP/WebView | 成立，且被独立实现印证 |
| 应用层载荷加密，直接按 protobuf 解会在 offset=1 报错 | 模块里有 `gate.crypto` + `gate.lz4`，解密解压后才进 `gate.proto` | 成立；顺序是 crypto → lz4 → proto |
| 自实现握手 = 伪造客户端，成本远超收益 | 别人已经做完，但只给二进制；要管理员、装内核驱动 | 更坚定：不做 P2/P3 |
| P5 导入第三方导出是保底 | 导出格式公开，回传地址/Token 可自定义 | **可升级**，见下节 |
| 那个工具提供 `--collect --port --nonce` 本地回环 | yoyo-gate 无这些字符串/参数，是 POST 到服务端 | 两个工具，方案 D 那套不能直接套 |

## 三、真正能用的东西：`yoyo-data` v2 契约

```json
{
  "format": "yoyo-data",
  "schema_version": 2,
  "account": { "uid": "<uid>", "nickname": "...", "level": 5 },
  "gacha": [
    {
      "record_id": "123377587750174998",
      "category": 9,
      "item_id": 102001,
      "item_type": 1,
      "reward_index": 1,
      "gacha_time_raw": 1795951683,
      "time": "2026-11-29T19:28:03+08:00"
    }
  ],
  "characters": [], "items": [], "equipment": []
}
```

和我们现有代码的吻合度（不是巧合，是同一套社区口径）：

| 项 | yoyo-plugin | 本仓 |
|---|---|---|
| `resource_version` | `2302423` | `azur_promilia_mapping.json` 同值 |
| 分类号 | 1/2/8/9/10 | `categories` 完全同号 |
| 池号示例 | 9001 = 角色常驻，category 9 | `pools["9001"]` 同名同分类 |
| 物品示例 | 102001 莉莉，`rarity_raw` 3 → 4★ | `items["1:102001"]` 逐字段相同 |
| 保底 | 角色 90 / 灵子 80 / 新手 30 | `hub._is_azur_spirit_pool` 已按 80 处理 |

也就是说：**不用改映射、不用改统计口径，写个转换就能进 `gacha_records`。**

### 三个必须注意的坑

1. **唯一键是 `(record_id, reward_index)`，不是 `record_id`。**
   他们十连共用同一个 `record_id`，靠 `reward_index`（1 起）区分第几抽。
   我们的 `gacha_records` 只按 `record_id` 去重，直接导入会把十连压成一条。
   转换时必须合成 `f"{record_id}_{reward_index}"`。
2. **v2 观测行不带名字/星级**（`normalizeGachaRecord` 只保留 7 个字段），
   分析时靠 Wiki 按 `item_id` 回填。我们这边靠静态映射表，
   新角色上线会显示"未知"，需要同步刷新 `azur_promilia_mapping.json`。
3. **他们入库时把 `pool_id` 丢了，只剩 `category`**（`normalizeGachaRecord` 只留 7 个字段）。
   这意味着我们最多恢复到「限定角色池 / 常驻角色池 / 新手池」这一层，
   拿不到「桃笺为契 / 绯影入怀」这种单期池名。现有 `gacha_type` 字段要按分类回填。

## 四、可落地的三条路（按性价比）

| 方案 | 做法 | 成本 | 风险 | 建议 |
|---|---|---|---|---|
| **A 导入适配** | 读 `yoyo-data` JSON → `GachaRecord` → `build_rows` → `upsert_gacha_records`；GUI 加一个"导入悠悠数据"入口 | 小（一个模块 + 套件） | 无 | ✅ 先做 |
| **B 本地回传** | 用他们的 `pack.js` 把我们自己的 `127.0.0.1:<port>/collect` 和随机 Token 注入采集器，GUI 起一个本地 HTTP 收包 | 小 | 中：要管理员 + 内核驱动 + 跑闭源 exe | ⚠️ 可选，默认关闭 |
| **C 解包抄 crypto** | 从 PyInstaller 包里还原协议常量自建客户端 | 大 | 极高（等同伪造客户端 + 许可/法律问题） | ❌ 不做 |

方案 B 的关键事实：`pack.js` 允许把 `YOYO_GATE_SERVER` / `YOYO_GATE_TOKEN`
换成任意值，只改产物不改模板；采集器默认 `SECONDS=3600`、`IDLE=25`，
即"开采集 → 游戏里翻一遍抽卡记录 → 空闲 25 秒自动收尾并上传"。
**但采集器二进制不能进我们的仓库**（无 LICENSE 文件，只有 package.json 声明），
只能让用户自己去上游拿，我们做收包端。

## 五、建议

1. **只做 A**：一个 `azur_promilia_yoyo.py`（解析 + 合成 `record_id` + 分类回填）
   加一个 GUI 导入入口，复用现有 `build_rows` / `upsert_gacha_records` / `hub` 统计。
   这条链路和 OCR、KCP 抓包三路互不影响，失败了也不拖累日常。
2. **B 先不做**，除非用户明确愿意每次开采集器都过 UAC 并信任闭源驱动。
3. **不做 C**。昨天说的"技术能还原，但不该做"依然成立；
   现在只是多了个证据：已经有人做完了，且做得不便宜。
4. 顺手把 `azur_promilia_mapping.json` 的刷新提醒写进维护清单——
   这次对表再次证明：**映射表是本仓所有蓝色星原抽卡路径的共同单点**。

## 六、取证清单

- 仓库：`https://github.com/ZyeAlex/yoyo-plugin`（镜像 `https://gitee.com/yoyo-plugin/yoyo-plugin`），
  本地只拉了关键文件到 `%TEMP%\qwenwork\yoyo-plugin`，未进本仓。
- 关键文件：`gate/pack.js`、`gate/collect.js`、`docs/13-gacha-record.md`、
  `docs/superpowers/specs/2026-11-30-gacha-record-design.md`、
  `utils/gacha/analyze.js`、`gate/build/.env`、`gate/build/yoyo-gate-inner.exe`。
- 二进制取证：`PYINSTALLER` / `python313.dll` / `pywebview` / `resources\WinDivert64.sys`
  / `gate.crypto` 等模块名，均来自 exe 明文字符串。

## 七、采集器内部核查（2026-12-06，只读解包）

方法：`pyinstxtractor-ng` 解 CArchive（129 文件，PYZ 600 模块），
用 Python 3.13 读 `gate/*.pyc` 的常量与反汇编。**没有导出任何密钥常量**，
只回答"它会不会外传、能不能内嵌"。

### 7.1 网络面：干净，但是"可关"不是"没有"

| 检查项 | 结果 |
|---|---|
| `gate/*` 里有没有硬编码域名/接口 | 没有。全模块只出现 `http://127.0.0.1:`（本地 UI） |
| 有没有遥测/自动更新/授权校验 | 没有对应字符串，也没有相关网络调用 |
| 上传逻辑 | `ui._upload()` 单点 `urllib.request` POST，读 `YOYO_GATE_SERVER`；**为空直接返回 `('skip', '未配置上传地址')`** |
| 认证 | 可选 `YOYO_GATE_TOKEN` → `Authorization: Bearer …` |
| UI 资源 | `resources/ui.html` 无外链，纯本地 |

所以：**SERVER 留空时它确实不外传**。但"不联网"不等于"无网络行为"——
它要开本地 HTTP 服务（127.0.0.1）给界面用，还要用 WinDivert 挂 UDP 2001。

### 7.2 特殊代码：默认是"中间人改包"，不是旁观

- `gate.crypto`：纯 Python 实现 X25519 / HKDF-SHA256 / AES-GCM，不依赖 OpenSSL。
- `gate.proto`：`gate v3` 帧结构 + 静态表 XOR 伪装层 + protobuf 手写解析。
- `gate.bridge` / `gate.collector`：KCP 代理（`KCP-PROXY`），双向 `relay`、`inject`、`patch_field`。
- 关键日志串（自己的措辞）：
  - `[patch] 0x1396 字段7 -> 我方公钥`
  - `[patch] 0x1389 字段43 -> 我方公钥`
  - `[inject] 0x25e9 gacha_type=…`、`[inject] 抽卡第 5 页之后…`
- 另有 `--sniff`（SNIFF 只读）参数；但从"替换握手公钥才能派生会话密钥"的实现看，
  **纯只读模式大概率拿不到明文记录**，它取数依赖 inline 接管。

这条决定了风险性质：它不是"读日志"，而是**站在游戏和服务端中间改包**。
任何 bug 都可能直接断线；ACE 是否认这种行为，不由我们控制。

### 7.3 落盘与清理

| 文件 | 内容 | 生命周期 |
|---|---|---|
| `data.json` | account（uid/昵称）、characters、items、equipment、gacha | 保留 |
| `data/frames.jsonl` | 解密帧 hex + protobuf 摘要，**包含 LOGIN / ENTER 帧** | 每次启动以 `w` 清空 |
| `data/collector.log` / `trace.jsonl` | 运行日志与链路 trace | 每次启动清空 |
| `%LOCALAPPDATA%\yoyo-gate\resources\` | WinDivert.dll / .sys 持久副本 | 长期保留 |

`player_protocol` 的注释声明"login tokens are never parsed"（不解析），
但 `dump_frame` 对 `MSG_LOGIN` 会把**明文帧 hex 写进 frames.jsonl**。
不外传，但这是本地留痕；内嵌就必须改成不落盘或在退出时删除。

### 7.4 许可与供应链

- `resources/THIRD-PARTY-NOTICES.md`：WinDivert 为 **LGPL-3.0**、未修改二进制随包分发；
  本项目自身代码只写"协议互操作性研究目的的独立实现"，**没有给出任何许可证**；
  并明确"与游戏厂商无关，未获其授权"。
- `WinDivert64.sys` 版本信息是 WinDivert 2.2，签名主体为**成都密思听科技有限公司**
  （Sectigo EV，证书 2023-05 到期、靠时间戳保持有效）。后来比对官方 2.2.2 发布包，
  `sys` 是同一签名——**这是官方发布者的签名，不是来源不明**，此前判断有误，特此更正。
- 运行需要管理员（清单 `requireAdministrator`），每次采集都会弹 UAC。

### 7.5 结论

| 问题 | 答案 |
|---|---|
| 会不会偷偷上传？ | 不会。无硬编码外联、无遥测，SERVER 空即 skip |
| 能不能完全离线？ | 能采集、能出 data.json；但驱动、管理员、本地 HTTP 一样不少 |
| 能不能内嵌进我们仓库/安装包？ | **不能**。无授权许可 + 闭源 + 内核驱动 + 主动改包 + 落盘明文帧 |
| 能不能"用户自备、我们只导入"？ | 可以，这正是方案 A |

一句话：**它是干净的"离线工具"，但不是可以拿来分发的"库"。**
想省事就走"用户自己下、我们只读 data.json"；想彻底不求人，就等我们自己的协议实现，
而不是把别人的闭源内核驱动塞进产品。

## 八、实机验证（2026-12-06）

环境：Windows 10.0.26200，采集器 `0.99-beta.4`，`YOYO_GATE_SERVER` 留空（不上传）。

### 8.1 启动与驱动故障

- 首次启动 `WinDivertOpen` 报 `Errno 1450`（ERROR_NO_SYSTEM_RESOURCES），
  服务 `WinDivert` 处于 STOPPED、退出码 1450。
- 用官方 2.2.2 包里的 `test.exe` 复现同样的 1450 → 不是采集器自身的问题。
- `sc delete WinDivert` 清掉残留服务后，`test.exe` 自测 100% 通过、驱动进入 RUNNING。
- 结论：**1450 是残留服务注册损坏，不是驱动与系统不兼容**；重装前先删旧服务。

### 8.2 采集结果

- 一次成功会话：5 个观测批次、61 条记录；
- 分池：限定角色 10、新手池 30、常驻角色 21；
- 五星 2 个；星级分布 3★ 51 / 4★ 8 / 5★ 2；
- 时间范围 2026-11-27 ~ 2026-11-28（等级 26 的账号）；
- 上传状态 `skip`，数据只落本机。

### 8.3 结构与映射

- `format=yoyo-data`、`schema_version=2`；
- 每条只有 7 个字段：
  `record_id / category / item_id / item_type / reward_index / gacha_time_raw / time`；
- 十连共用 `record_id`，`reward_index` 从 10 倒序到 1（对应 `GachaHistoryItem` 的 repeated item）；
- 61 条覆盖 30 个物品 ID，**全部命中 `azur_promilia_mapping.json`**（resource_version 2302423）。

### 8.4 结论

数据源可用，A 方案只差一层格式转换：合成 `record_id_reward_index`、
按 `category` 回填池名、按 `item_type:item_id` 回填名字/星级。
收尾必须关采集器、卸掉临时驱动服务、删除 `frames.jsonl` / `trace.jsonl`
（含登录/进游戏明文帧），只留 `data.json` 当夹具。

> AI生成