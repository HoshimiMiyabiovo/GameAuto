# 蓝色星原抽卡记录：通道调研与方案结论（2026-12-05）

> 本文记录一次**失败但有用**的调研：蓝色星原：旅谣的抽卡记录到底怎么取。
> 结论是"原神那套复制链接打接口的办法在这里不成立"，过程里的证伪证据
> 比结论更值钱——省得下次有人再花两小时走一遍。
>
> 涉密口径：本文只写协议结构与实现机制，不含任何真实 token、uid、
> 会话密钥或用户账号标识。

## 一句话结论

抽卡记录走**游戏自研的加密二进制协议**（`manjuu/gate/v3`，KCP over UDP 2001），
不是 WebView 页面、不是 HTTP 接口、也没有可复制的记录页链接。
要自己实现 = 完整重写 X25519 握手 + HKDF 派生 + AES-GCM 解密 + protobuf。

## 一、先证伪：原神那套办法为什么不适用

原神/星铁/鸣潮的通行做法是「WebView 打开记录页 → URL 里带 authkey → 反复请求」。
这套在蓝色星原上逐个排除过：

| 排查项 | 方法 | 结果 |
|---|---|---|
| 浏览器历史里有没有记录页 URL | 查 `Vuplex.WebView/chromium-cache/Default/History` | **没有**。只有问卷页和 B 站外链 |
| 日志里有没有记录接口 | 全文扫 `Player.log` | **没有**。见下方接口全集 |
| 打开记录页时有没有新 HTTP 请求 | 抓 TLS 握手 SNI | 出现了逻辑服域名，但日志不记录其请求 |

打开记录页时被请求的接口全集（`Player.log` 的 `NetSupport` 记录）：

```
prod-version-all-p3-cn.manjuu.com/version/client/v1_0/announce
                                              /gachapooldetail   ← 卡池详情，非历史记录
                                              /getaccount
                                              /getcdn
                                              /patch
                                              /predownloadconf
```

`gachapooldetail` 名字很像但实际是**卡池元数据**（卡池列表、概率、UP 角色），
打开记录页时被调用 3 次，与历史明细无关。

**根本原因**：蓝色星原的抽卡记录是**游戏原生 UI**，不是内嵌网页。
没有网页就没有带 authkey 的 URL，这条路在架构上就不存在。

## 二、真实通道：KCP over UDP 2001

### 抓包事实

用 WinDivert 旁路（过滤器只放行 2001 端口）实测：

```
filter: udp and ((outbound and udp.DstPort == 2001) or (inbound and udp.SrcPort == 2001))
```

- 游戏进程：`AzurPromilia.exe`
- 打开记录页期间持续有流量，分片数随操作增长
- 端口上还混有非 KCP 流量（实测有 `cmd=167`），必须按命令字过滤

### KCP 包头格式（实测确认）

24 字节固定头，小端：

```c
struct kcp_header {
    uint32_t conv;   // 会话号
    uint8_t  cmd;    // 81=PUSH 82=ACK 83=WASK 84=WINS（十进制！不是 0x51）
    uint8_t  frg;    // 分片号，**倒序**：首片 = N-1，末片 = 0
    uint16_t wnd;
    uint32_t ts;
    uint32_t sn;     // 单调递增
    uint32_t una;    // 对端确认号，旁路重组靠它推进窗口
    uint32_t len;    // 载荷长度
};
```

### 应用层载荷是加密的

重组出的消息长这样（68 字节样本）：

```
00000044 | 04 01 f7 | 00000000 00000000 | 0001 | 91 | 00000000 | 7bd27d83 | 00000000 | 0000018e
总长度     版本/标志   保留              会话             类型  序列号      时间戳      保留
```

头部约 34 字节为可读结构，**其后全是高熵密文**。
所以按 protobuf 解会失败——实测每条消息都在 `offset=1` 报「非法字段号 0」。

## 三、那个现成工具是怎么做到的

拆它的主程序（Rust + Tauri）确认，它**本地完成全部解密**，不是靠服务端。

协议标签（它自己的字符串，属于最有价值的发现）：

```
manjuu/gate-handshake/v3     握手信道
manjuu/gate/v3/c2s           客户端 → 服务端
manjuu/gate/v3/s2c           服务端 → 客户端
ephemeral key generation failed
public key generation failed
```

依赖与能力：

```
ring 0.17.14  =  X25519 / HKDF / AES-GCM implementation
hkdf / handshake / derive
WinDivert64.sys + kcp_bridge.dll
```

**机制**：用 X25519 与游戏服务端完成握手，协商共享密钥，HKDF 派生
AES-GCM 密钥，本地解密后按 protobuf 解析。

这也解释了为什么它必须带 **内核驱动**：要在握手阶段接管流量，
而不只是旁观。

> 曾一度推测它用 `ReadProcessMemory` 读游戏内存里的会话密钥。
> **已排除**——那是 `sysinfo` 库的通用代码，不是密钥提取。

## 四、我们已落的代码资产（可保留）

| 文件 | 状态 | 说明 |
|---|---|---|
| `gacha/azur_promilia_kcp.py` | ✅ 可用 | KCP 重组（含 una 滑动窗口）、protobuf wire-format 解码 |
| `gacha/azur_promilia_capture.py` | ✅ 可用 | WinDivert 旁路封装，强制 recv→send 回注 |
| `gacha/azur_promilia_sync.py` | ✅ 可用 | 池号→分类两级映射、星级口径、转 DB 行 |
| `gacha/azur_promilia_mapping.json` | ✅ 可用 | 98 条映射（角色 23 + 灵子 75） |
| `tests/suite_azur_gacha_kcp_20261205.py` | ✅ ALL PASS | 26 组纯逻辑回归 |
| `tools/azur_capture_elevated.py` | ✅ 可用 | 提权采集入口 |
| `hub.GACHA_GAME_DEFS["azur_promilia"]` | ✅ 已登记 | 记录可进抽卡页统计 |

**缺失的唯一一环**：解密。上游拿到明文 protobuf 后，现有代码直接可用。

### 已修掉的坑（都是实机暴露的）

1. `pydivert 2.0.5` 的 `recv()` **没有 timeout 参数**，是纯阻塞的
   → 改了独立线程 + 队列，停止时靠 close 句柄打断阻塞
2. KCP 重组最初要求 sn 从 0 严格连续 → 旁路从会话中途开始，永远交付不出
   → 改为按对端 `una` 推进滑动窗口
3. `cmd` 是**十进制 81~84**，不是 `0x51`（踩过）
4. 无条件删除 `sn < una` 的分片会拆散正在拼的消息 → 删分片只交给 `_drain` 判断
5. 采样起步时的半截消息会永久堵住队首 → 加 `STALE_PENDING_SEC=8` 超时清理

## 五、可选方案对比

| 方案 | 工作量 | 稳定性 | 结论 |
|---|---|---|---|
| A. 调它的 HTTP 接口 | 小 | 未知 | ❌ 已否。`/api/gacha/` 是它自己的业务后端，不解密 |
| B. 把它的包整体塞进仓库 | 小 | 差 | ❌ 未见签名、会抢驱动、联网功能需改二进制 |
| C. 自己重写 gate/v3 | **大** | 中 | ⚠️ X25519+HKDF+AES-GCM+握手+schema，官方改版要跟 |
| D. 调它的 CLI（`--collect --port --nonce`） | 小 | 好 | ✅ **推荐**。它自带本地回环服务，外挂调用，零改它的代码 |
| E. 只做导入它的导出文件 | 小 | 最好 | ✅ 保底。`exporter.rs` / `display-v1` 格式 |

方案 D 的证据（它自己的字符串）：

```
--collect --port .. --nonce .
127.0.0.1:0
collection already active
collection is not active
missing executable directory
```

与原神生态的 BetterGI / 三月七 同构：外部工具干活，我们只对接本地接口。
映射层、入库、抽卡页统计全部复用现有代码，**只换数据源**。

### 方案 D 待验证

- `--collect` 的输出是推 JSON 到指定 port，还是写文件？（需实机跑一次）
- nonce 的作用（防重放/鉴权？）
- 装它需要用户自己完成，仓库不打包第三方二进制

## 六、如果以后要走 C（自己重写协议）

前提：接受「官方改版要跟」的成本。最小验证路径：

1. 抓一次完整握手，确认 X25519 公钥交换的字段布局
2. 定位 HKDF 的 salt/info 常量（通常在客户端二进制里硬编码）
3. 确认 AES-GCM 的 nonce 构造方式（从头部序列号推？）
4. 解密后 dump 明文，反推 protobuf schema
5. 用映射表（已就绪）校验物品 ID 与池号是否对得上

第 2、3 步是成败关键，也是最可能卡住的地方。

## 七、给后来者的提醒

- **不要**假设游戏通信是明文 protobuf。见到 `offset=1 非法字段号 0`
  就往「加密/自定义协议」方向想，别怀疑字段号。
- **不要**假设存在记录页链接。先查浏览器历史，没有就是没有。
- KCP 旁路重组必须处理 `una`，否则从会话中途观察必然 0 产出。
- 端口上会混非 KCP 流量，必须按 `cmd ∈ {81,82,83,84}` 过滤。

> AI生成