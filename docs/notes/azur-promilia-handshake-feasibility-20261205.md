# 蓝色星原抽卡记录：自实现握手可行性复核（2026-12-05 第三轮）

> 承接 [azur-promilia-gacha-research-20261205.md](azur-promilia-gacha-research-20261205.md)
> （通道证伪）与 [azur-promilia-client-reverse-20261205.md](azur-promilia-client-reverse-20261205.md)
> （静态勘察「到此为止」）。
>
> 本篇回答一个具体问题：**「自实现握手」到底能不能做、做了能不能拿到抽卡记录。**
> 本轮对本机客户端 1.0.2.2 做了一轮补充静态取证 + 运行日志取证，
> **修正了上一轮两条关键判断**，把结论从"静态堵死、必须转动态"改成
> "协议层可完全还原，但自实现握手解决不了真正卡住的那一层"。
>
> 涉密口径：不含 token / uid / 会话密钥 / 账号标识，只写结构与机制事实。

## 一句话结论

**能做，但不该做。**

握手层（X25519 + HKDF + AES-GCM）**确实是标准算法、托管层实现、可完全还原**，
技术上没有障碍；但**自实现握手只解决"解密"，解决不了"我是谁"**——
抽卡历史要求已登录会话，登录票据来自 MJSDK 独立鉴权链（设备指纹 + ACE），
自己实现握手等于伪造客户端接入，工作量与风险都远超收益。

**真正值得做的两件事**：① 托管层只读旁路（拿明文，不碰握手）；
② OCR 读抽卡历史页（零协议风险，项目已有成熟 OCR/点击链路）。

## 一、本轮修正的两条判断

上一轮有两个结论，本轮实测**不成立**（或说过强）：

| 上一轮结论 | 本轮实测 | 影响 |
|---|---|---|
| `global-metadata.dat` **已加密**，magic `0x1357FEDA` ≠ `0xFAB11BAF`，字符串区全乱码，Il2CppDumper 路线堵死 | magic 确实异常，但**字符串区基本可读**：只是部分字节被擦除/替换。`manjuu/gate-handshake/v3` 实际存为 `msnj.u/·a7e-hand··ake/v3`（18/24 字节吻合） | 「类型/字段名拿不到」**不成立**。元数据里能读出完整的 `命名空间\|类型` 表和 `Protocol.cs\|CSxxx/SCxxx` 协议清单 |
| 加密编译进 IL2CPP 原生代码，`X25519`/`HKDF` 搜不到符号，只能靠原生指令特征定位 | 元数据里能读到 BouncyCastle 的**托管层**调用特征：`X2·519P·iv·t5KgyP{·aOeters`（`X25519PublicKeyParameters`）、`GcmBlockCipher`、`Org.BouncyCastle.Crypto.Modes`、`_iv.Par·meters`、`GetEncoded`/`GenerateSecret` | 加密在 **C# 托管层**，不在原生汇编。动态调试可以在托管层下断，不必逆 AES-NI 指令簇 |

两条合起来：**协议与密钥流程的静态可读性，比上一轮判断的高一个档次。**

## 二、能确认到什么程度

### 2.1 分层结构（证据充分）

```
MJSDK（union_pcsdk.dll，Qt 原生）        ← 独立鉴权链，设备指纹在这里
   └─ 发登录票据给游戏
Lens.Gameplay.Login.LoginManager          ← 拿票据，连 KCP
   └─ ConnectNextKcpLoginLine / SwitchKcpConvAndEnterGame
Lens.Framework.Managers.KcpSocket         ← kcp2k 封装（开源）
   └─ Azur.Gameplay.Core.Net.{MainChannel,ChannelBase,NetManager}
        └─ 网关加密层（托管层 C#，X25519+HKDF+AES-GCM）
             └─ Protobuf（Protocol.cs 里 CSxxx/SCxxx 消息族）
```

运行日志实证（`Player-prev.log`）：

```
[Error]-[Login]-[KCP] login line timeout. attempt=1/12, timeout=5s,
    lineAddr=prod-gate1-all-p3-cn.manjuu.com, linePort=2001,
    socketLocal=Unavailable, socketRemote=Unavailable, conv=1
```

**这条日志信息量很大**：

- 登录阶段**就走 KCP**（不是先 HTTPS 拿票再切 KCP），`conv=1` 是预登录线；
- 有多条登录线（`gate1`/`gate2`，`ConnectNextKcpLoginLine` 依次切），12 次重试；
- 握手发生在「KCP 连接建立之后、`CSEnterGame` 之前」——
  也就是说握手包是 KCP 上的**第一批应用层消息**，不是独立通道。

这一点决定了 MITM 式接管的可行性：握手明文可读，篡改点在 KCP 应用层，不在 TLS。

### 2.2 KCP 层确认是开源 kcp2k（补全类型清单）

元数据结构表里能读出：

```
kcp2k|KcpHeader  kcp2k|KcpClient   kcp2k|KcpServer
kcp2k|KcpConfig  kcp2k|KcpPeer     kcp2k|KcpServerConnection
kcp2k|Segment    kcp2k|KcpUtil     kcp2k|AckItem
```

与上一轮 `Assembly-CSharp:kcp2k.AckItem` 互证。**重写 KCP 这件事完全不用做。**

### 2.3 加密在托管层用的是 BouncyCastle（本轮新增关键证据）

元数据 0x9db740 附近可辨认片段：

```
_parameters  _iv.Par·meters  getSBoxLength  _sBoxLength  _SBox
X2·519P·iv·t5KgyP{·aOeters      → X25519PublicKeyParameters
GgtEnco.ed  Geneeat.Se.r.t  Secr·t.Size  → GetEncoded / GenerateSecret / SecretSize
BlockCipher  Org.BouncyCastle.Crypto.Modes  GcmBlockCipher
ProcessAadBytes  ProcessAadByte  GetOutputSize  GetUpdateOutputSize
```

**含义**：游戏自己封装了一个 Cipher 类（有 `_parameters`/`_iv`/`_sBoxLength` 这些
自定义字段），底层调 BouncyCastle 的 `X25519` + `GcmBlockCipher`。
这解释了为什么 `GameAssembly.dll` 里搜不到 `EVP_*`/`HKDF` 符号——
**根本没用 OpenSSL 做网关加密**（`AzurPromiliaBase.dll` 里的 OpenSSL 是
静态链接的 TLS 库，上一轮的排除结论仍然正确）。

**推论**：A 路线（动态调试）的成本大幅下降——
可以直接在托管层 `GcmBlockCipher.DoFinal` 或 `Cipher.Decrypt` 下断拿明文，
不需要在原生汇编里找 AES-NI 指令簇。但仍受 ACE 检测约束。

### 2.4 协议清单表可读（schema 不是黑盒）

元数据里有成建制的 `Protocol.cs|TypeName` 条目，实测可读片段包括：

```
|CSAbyssDungeonInfoSync     |SCAbyssDungeonEnemyHpSync
|CSBattleCreate             |SCBattleCreate
|CSGrowUpStartData          |SCGrowUpStartData
|CSActivityGrowUpEventSelectReq   |SCActivityGrowUpEventSelectRsp
|RankDetail                 |SCGetRankDetail
```

以及抽卡侧（GameAssembly 类型表）：

```
Azur.Gameplay.Table.TDGacha / TDGachaPool / TDGachaType
Azur.Gameplay.Table.TDGachaProbList / TDGachaGuarantee / TDGachaStep
Azur.Gameplay.Core.Net.ProtoReplay
```

**注意**：上一轮从第三方工具二进制反推的那些字段号（5/6/7/9/11/12/20/21/30/31）
是**它自己的解析口径**，不是官方 schema。本轮证明官方类型名可读，
但**字段号仍需一次真实明文样本对齐**——静态只给到"名字"，给不到"编号"。

### 2.5 本地没有现成的抽卡记录缓存

查过这些位置，全都没有历史记录：

| 位置 | 结果 |
|---|---|
| `%USERPROFILE%\AppData\LocalLow\manjuu\AzurPromilia\` | 只有 `Player.log`、缓存、公告图；无记录文件 |
| `...\Manjuu\GameData\p3GameVoice.dat` | 49 字节，语音配置 |
| `...\photo\gachaInfoRoleV2\*.png` | 只是抽卡展示立绘 |
| `<安装根>\AppData\data\cache.json` | 只有 `bgName/bgUrl/logoName/logoUrl` |
| `<安装根>\AppData\data\setting.json` | 只有一个开关位 |

**结论**：抽卡历史只在服务端 + 内存里，本地不落地。所以「读本地存档」这条捷径不存在。

## 三、为什么"自实现握手"不等于"能拿数据"

这是本轮最重要的判断，也是上一轮方案表里没有讲透的地方。

握手只解决**加密**。抓包抓到的是密文，解开之后是 protobuf。但：

1. **抽卡历史是服务端请求的响应**。要发 `GetGachaHistory`（或对应协议），
   服务端要先知道「你是谁、哪个账号、哪个区」。
2. **身份来自 MJSDK 票据**，不由握手产生。`LoginManager.BuildCsEnterGame(
   MJSDKUserInfo, MJSDKDeviceInfo, ...)` 这个签名说明得很清楚：
   进游戏要带 SDK 用户信息 + **设备信息**。
3. **设备指纹 + ACE 反作弊**：`union_pcsdk.dll` 是 Qt 原生 SDK，做了设备采集；
   游戏侧有 `ACE-BASE.sys` / `ACE-CORE.sys` 内核驱动。伪造客户端要同时骗过两层。
4. **协议是 `CSxxx/SCxxx` 请求-响应 + 服务端会话状态**。握手完还要按顺序发
   登录链（`CSEnterGame` → 场景/角色同步 → 才能开抽卡页），任何一步对不上就断。

所以纯自实现的完整体是：

```
重写 X25519 握手
  + HKDF 派生
  + AES-GCM 加解密
  + protobuf 全量 schema（几十个 CS/SC 消息）
  + MJSDK 登录（账号密码/扫码 + 设备指纹 + 风控对抗）
  + 会话状态机（按序走完进游戏流程）
  + 跟着官方每次改版更新
```

**成本远超"3 人月"，且必然触发风控。** 这不是工程问题，是产品问题。

## 四、四条路径（本轮更新）

| 路径 | 做法 | 成本 | 稳定性 | 风险 | 结论 |
|---|---|---|---|---|---|
| **P1 托管层只读旁路** | IL2CPP 层 hook 解密函数，只读拿明文 → 喂现有 `collect_records` | 中 | 中 | 中（ACE 可能检测 hook） | ⚠️ 技术上最优，但仍在游戏进程内 |
| **P2 MITM 式握手接管** | 握手阶段替换 X25519 公钥，两端分别协商，透明解密 | 大 | 中 | 高（要改包、要驱动、官方改版要跟） | ❌ 这是第三方工具的做法，不建议自建 |
| **P3 纯自实现** | 完整重写 gate/v3 + MJSDK 登录 | 极大 | 低 | 极高（等同伪造客户端） | ❌ 明确不做 |
| **P4 OCR 读抽卡历史页** | 游戏原生 UI 截图 → OCR/模板识别 → 入库 | **小** | **高** | **无** | ✅ **推荐** |
| P5 导入第三方导出文件 | 用户装第三方工具导出 `display-v1` JSON，本仓只做导入 | 小 | 好 | 低 | ✅ 保底（需用户自行安装） |

**P4 值得重点说**：抽卡历史是**游戏原生 UI**（这是第一轮就证实的），
说明它**本来就以明文渲染在屏幕上**。项目里 `azur_enter_main`（主世界识别）、
`monthly_exchange`（商店 OCR）已经有成熟的 OCR + 点击 + 场景识别链路，
复用成本很低。识别对象只有四类：卡池名、物品名、星级、时间，
且十连一次显示 10 条，版面固定。

代价是需要滚动翻页（历史几百条要滚几十次），以及 OCR 误识别要人工兜底。
但**零协议风险、不受官方改版影响**（UI 改版比协议改版频率低得多）。

## 五、建议

1. **不要做 P2/P3**。收益（一份抽卡记录）与成本（伪造客户端）严重不匹配，
   且触碰用户协议红线。
2. **P1 作为技术储备**。托管控件已定位（BouncyCastle `GcmBlockCipher` +
   自定义 Cipher 类），如果将来要做，只读 hook 比改包安全。
3. **P4 作为主线**。在现有 `azur_promilia_capture` 之外并行做一条 OCR 链路，
   两者失败互补：抓包通了走抓包（快、全），抓包解不了密走 OCR（慢、稳）。
4. **P5 作为兜底**。用户愿意装第三方工具时，只做导入适配，不打包第三方二进制。

## 六、给后来者的提醒（本轮新增）

- **别被"元数据加密"这个结论劝退**。magic 不对 ≠ 内容不可读；
  本例是「部分字节擦除」，用近似匹配（Hamming 距离 ≤ 2）能还原大量类型名。
- **别在 `GameAssembly.dll` 里搜算法名找网关加密**。网关用的是 BouncyCastle
  托管层；`X25519`/`HKDF` 搜出来的都在 `AzurPromiliaBase.dll` 的静态 TLS 库里，
  是误导（上一轮已排除，本轮再次确认）。
- **先看 `Player.log`，再逆二进制**。IL2CPP 的运行时符号（完整类名+方法名+参数类型）
  在崩溃栈里是明文，比反汇编便宜一个数量级。本轮的分层结构就是从日志读出来的。
- **区分"能解密"和"能取数"**。前者是密码学问题，后者是身份问题。
  任何"自实现协议"的方案都要先回答：登录票据从哪来。

> AI生成