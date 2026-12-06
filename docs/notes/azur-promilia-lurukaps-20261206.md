# 蓝色星原协议：LurukaPS 对照（2026-12-06）

> 承接 [yoyo-plugin 对照](azur-promilia-yoyo-plugin-20261206.md)。
> 本篇回答：**有了 AGPL 的服务端模拟器，是不是可以自己写协议、不用抄闭源采集器了？**
>
> 结论：协议层可以，官服数据层不行；许可从"不能碰"变成"能碰但有传染性"。

## 一句话结论

LurukaPS 把 `gate v3` 的帧格式、XOR 伪装表、LZ4/RC4/GCM、X25519 握手、
以及 `Gacha.proto` 全量 schema 都公开了，**写自己的客户端不再需要逆 yoyo 的字节码**；
但它是**服务端模拟器 + 改客户端启动器**，解决的是"让客户端连私服"，
不解决"以官方账号读官服记录"——那一层仍然是登录票据 + MITM。

## 一、它公开了什么（实读源码）

| 文件 | 内容 |
|---|---|
| `src/wire.js` | 25 字节帧头：`size(4) flag(1) id(2) error(2) seq(4) pushSeq(4) signature(8)`；`flag` 位：1=LZ4、2=RC4、4=GCM；XOR 伪装从偏移 7 起 |
| `configs/wire-key.json` | 127 字节静态 XOR 表（yoyo `proto.py` 用的是同一张） |
| `src/wire-crypto.js` | RC4 KSA + 每包新 PRGA（`strongTransform`） |
| `src/wire-ecdh.js` | X25519；94 字节 transcript（域名 `manjuu/gate-handshake/v3` + 双方公钥）；`SHA256(transcript)` 当 salt，HKDF-SHA256 出 40 字节（c2s/s2c 各 20） |
| `src/wire-gcm.js` | AES-GCM；40 字节材料 = 每方向 16 字节 key + 4 字节 nonce 前缀；24 字节开销 |
| `proto/lua/proto/Gacha.proto` | `CSGetGachaHistoryReq`（gacha_type/cursor/select_num）、`SCGachaHistoryNtf`（items/total/next_cursor/has_more）、`GachaHistoryItem`（record_id + repeated item + pool_id + gacha_time） |

这解释了 yoyo 数据里的 `record_id` + `reward_index`：**一次十连是一条 `GachaHistoryItem`，
里面 `item` 是十条奖励**，所以它必须用 `record_id + 下标` 才能唯一。
我们导入时的合成键，方向是对的。

## 二、它没解决什么

| 目标 | 能不能 |
|---|---|
| 看懂协议、自己写编解码/加密库 | ✅ 可以，照着公开实现重写即可 |
| 起一个私服，客户端连进来 | ✅ 官方路径：`LurukaPS.exe` 替换 API/禁 SDK/重定向数据目录 |
| 读**官服**真实抽卡记录 | ❌ 仍要官方登录票据（MJSDK + 设备指纹）+ 会话密钥 |

关键点：ECDH 的会话密钥在客户端和服务端各自手里，**旁观者拿不到**。
要读官服流量，还是得在握手阶段替换公钥（yoyo 的 `[patch] 字段 -> 我方公钥` 就是干这个），
或者 hook 客户端内存。LurukaPS 的启动器是"把客户端骗到私服"，性质上同样是改客户端，
不是"旁观"。

另外传输层不是同一条：它监听 **TCP 20002 + HTTP 20001**，
yoyo 抓的是 **UDP 2001 的 KCP**。帧和加密一致，但"官服 KCP 旁路"这块它没有覆盖。

## 三、许可：从"不能碰"变成"能碰，但会传染"

- 仓库是 **AGPL-3.0**，有完整 LICENSE。
- 如果把它的 `src/` 或 `.proto` 拷进 game_auto 并分发，整个组合作品要按 AGPL-3.0 发布；
  AGPL 还多一条"网络使用也要提供源码"。
- 我们项目现在没有许可证，吸收 AGPL 代码等于被迫开源全部。
- 只"读事实、自己重写"更干净，但 `.proto` 是它的表达（且是从 `FileDescriptorSet` 还原的），
  照抄同样是衍生；真要基于它，正确做法是独立仓库、独立进程、AGPL 发布。

## 四、结论

1. **不用抄 yoyo 了**：要写协议，LurukaPS 是公开、可审计、有测试的参考实现。
2. **但"自己写"不等于"能拿官服记录"**：身份和密钥那两关没变。
3. **对我们最有价值的不是代码，是 schema**：`Gacha.proto` 证实了入库口径，
   `yoyo-data` 的 `record_id + reward_index` 也有了官方解释。
4. **项目路线不变**：抽卡记录走 OCR / 导入 `data.json`；
   自研协议要单独立项，先解决身份与合规，不要顺手接进导入适配。

> AI生成