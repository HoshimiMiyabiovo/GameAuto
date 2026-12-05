# 蓝色星原抽卡记录：客户端静态逆向结论（2026-12-05 第二轮）

> 承接 [azur-promilia-gacha-research-20261205.md](azur-promilia-gacha-research-20261205.md)。
> 上一篇是**证伪**（网页路线不成立、旁路看不到明文），本篇是**对着客户端本体做静态勘察**，
> 目的是判断"自己实现后端"到底卡在哪一层、静态分析还能不能往下走。
>
> 涉密口径：不含 token / uid / 会话密钥 / 账号标识，只写结构事实。

## 一句话结论

**静态路线到此为止。** 能确认的只有"加密在 kcp2k 之上的一层自定义协议"，
再往下的密钥派生与 schema，**静态拿不到**——元数据被加密、类型名被混淆、
算法调用不出现在符号表里。要继续必须转动态。

## 一、本轮新增的确定事实

勘察对象：`D:\Program Files\Game\AzurPromilia`，客户端版本 **1.0.2.2**（注册表 `蓝色星原：旅谣`）。

| 项 | 实测结论 | 对逆向的影响 |
|---|---|---|
| KCP 实现 | **开源库 kcp2k**，不是自研 | 关键修正。加密在 `KcpTransport` **之上**，KCP 本身可直接用成熟实现替换 |
| `global-metadata.dat` | **已加密**：magic = `0x1357FEDA`（真实 IL2CPP 应为 `0xFAB11BAF`），字符串区全乱码 | Il2CppDumper 路线直接堵死，拿不到类型/字段/schema |
| `GameAssembly.dll` | 搜不到 `EVP_*` / `X25519` / `HKDF` / `x25519` 调用符号 | 算法名搜不到；加密在 IL2CPP 生成的 C++ 里，只能靠指令特征 + xref 定位 |
| `AzurPromiliaBase.dll` | 连 `Azur.*` 命名空间都不剩（只有 1 处 `Gated`） | 不是网络层，排除 |
| `libcrypto-1_1-x64.dll` / `libssl-1_1-x64.dll` | 标准 OpenSSL 1.1 | 是 TLS 用的，与网关协议无关 |
| `AzurPromiliaBase.dll` / `union_pcsdk.dll` 里的 OpenSSL 符号 | 静态链接进来的 TLS 库（`tls13_hkdf_expand`、`X25519 primitives for x86_64`） | **曾疑似线索，实为误导**。别再把它们当网关加密证据 |
| 协议程序集 | 存在独立 `AzurProto.dll`（`OriginalMetaVersions/AzurProto.mv.bytes` 25 万字节） | 有 proto 层，但类型名混淆到只剩 `Azur.Gameplay.Core.Net.ProtoReplay` 一处 |
| 反作弊 | **ACE**（`AntiCheatExpert`，含 `ACE-BASE.sys` / `ACE-CORE.sys` 内核驱动 + `ACE-BASE64.dll`） | 任何 `ReadProcessMemory` / 调试器挂载都有检测风险 |
| 脚本层 | 有 `xlua.dll`，但资源包（`.r` 文件）里 **搜不到 `\x1bLua` 字节码签名** | 资源加密或压缩，Lua 路线不通 |

`OriginalMetaVersions/*.mv.bytes` 是 **CPMV 格式**（magic `0x564D5043`，版本号 1），
是元数据**版本校验清单**（存 hash 段），**不是类型信息**——别被文件名骗了。

## 二、为什么静态一定卡住

三条互相独立的堵点，任意一条都够致命：

1. **元数据加密** → 没有类型表，protobuf 字段号含义只能靠猜。
   （上一篇笔记里那些字段号 5/6/7/9/11/12/20/21/30/31 都是从**第三方程序**二进制里反推的，
   不是从游戏里拿的。）
2. **符号混淆** → `GameAssembly.dll` 保留的 `Assembly-CSharp:` 类型只有 3409 个，
   网络相关只剩 1 个，找不到 `GateSession` / `Cipher` 之类可下断点的名字。
3. **算法无痕** → 密码学调用没走 P/Invoke 到系统/自带 OpenSSL，
   而是编译进 IL2CPP 原生代码，`EVP_`/`HKDF` 搜出来是 0。

**推论**：想在静态层面往前走，只能反汇编定位 AES-NI 指令簇或 S-box 常量再回溯 xref，
成本高、不确定、而且极易被 ACE 察觉。**性价比低于动态。**

## 三、已有代码资产仍然全部可用

本轮没有改动任何代码。上一篇列的五件资产状态不变：

| 文件 | 状态 |
|---|---|
| `gacha/azur_promilia_kcp.py` | 可用（KCP 重组 + protobuf wire 解码） |
| `gacha/azur_promilia_capture.py` | 可用（WinDivert 旁路，强制回注） |
| `gacha/azur_promilia_sync.py` | 可用（池号映射、星级口径） |
| `gacha/azur_promilia_mapping.json` | 可用（98 条映射） |
| `tests/suite_azur_gacha_kcp_20261205.py` | ALL PASS |

**唯一缺的还是解密。** 拿到明文 protobuf 后，链路立刻通。

## 四、继续做的三条路（风险与成本对照）

| 路线 | 做法 | 成本 | 风险 | 适用前提 |
|---|---|---|---|---|
| **A 动态调试** | x64dbg 挂游戏，在 AES-GCM 解密函数下断，dump 明文 | 中（难在定位函数） | 中（ACE 可能检测调试器） | 能接受账号风险 |
| **B 自实现握手** | 按 `manjuu/gate-handshake/v3` 重写 X25519+HKDF+AES-GCM 做真客户端 | 大 | 高（等同伪造客户端接入） | 只建议小号/测试号 |
| **C 外挂第三方本地接口** | 调现成程序的 `--collect --port --nonce` 回环服务，只换数据源 | 小 | 低（不碰游戏进程） | 愿意装第三方程序 |

上一篇推荐 C，本篇结论不变：**技术上 A 成功率最高，但风险要用户自己定。**

## 五、如果要转动态，最小验证闭环

1. 用现有 `AzurCaptureSession` 抓一次完整会话（覆盖"启动 → 登录 → 开抽卡记录页"），
   确认 KCP 重组产出稳定（`segments_seen` 有值、`messages` 持续增长）
2. 在 `GameAssembly.dll` 里定位握手函数：搜 AES S-box 常量或 AES-NI 指令特征，
   反查调用点，而不是搜算法名
3. 判断客户端是否校验服务端证书（决定能否 MITM）；不能则只能从内存 dump 会话密钥
4. 派生密钥后复算解密，用**已有映射表**校验物品 ID 与池号对不对得上
5. 通了之后，现有 `decode_gacha_record` / `decode_paginated_reply` 直接吃明文

第 2、3 步仍是成败关键，也是上一篇判断"最可能卡住"的地方——**本轮没有改变这个判断**。

## 六、给后来者的提醒（补充三条）

在上一篇的提醒之外，本轮新增：

- **别被 `OriginalMetaVersions/*.mv.bytes` 骗**：CPMV 是版本校验清单，不含类型。
- **别把 `AzurPromiliaBase.dll` 里的 OpenSSL 当线索**：那是静态链接的 TLS 库，
  `X25519` / `HKDF` 字符串来自 TLS 实现，和网关加密无关。这里浪费过时间。
- **先查 KCP 实现是不是开源库**：本案是 kcp2k，意味着"重写 KCP"这件事根本不用做，
  真正的工作量全在加密层。判断错这一层会把工作量估高一个数量级。

> AI生成