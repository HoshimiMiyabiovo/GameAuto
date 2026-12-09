# DSH 长期记忆插件（MCP Reference Memory）

给 DSH 客户端接一个**跨会话的长期记忆**：模型通过 `mcp__memory__*` 工具把事实写进本地知识图谱
（JSONL），新会话再检索回来。

## 为什么需要手动跑一次

DSH 的文件沙箱只允许写会话工作区，而配置在 `%USERPROFILE%\.dsh`（沙箱外）。AI 会话里提权写入
需要用户在弹窗里批准，这次会话没有应答方，所以安装动作落成这个脚本，由你执行一次即可。

脚本做的事：

1. `npm install @modelcontextprotocol/server-memory@2026.7.4` 到 `~/.dsh/mcp-memory`；
2. 备份 `~/.dsh/profiles/desktop/cordis.patch.yml`，在末尾追加一段 `- insert:` 配置；
3. 用 PyYAML 校验整份 patch（校验失败自动回滚备份）；
4. 重复运行安全：已存在 `id: mcp-memory` 时跳过写入。

## 运行

在仓库根目录：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\dsh\mcp-memory\install.ps1
```

或双击 `install.cmd`。脚本默认 profile 名为 `desktop`，可用 `-ProfileName` 覆盖。

## 装完怎么生效

**重启 DSH 客户端**（新增的插件行在宿主启动时装载）。之后：

- 工具列表里出现 `mcp__memory__create_entities` / `search_nodes` / `read_graph` 等；
- 记忆数据在 `~/.dsh/mcp-memory/memory.jsonl`。

三步验证：

1. 会话 A 说「记住：我的验证饮料是正山小种-abc123」；
2. 新开会话 B（不要带 A 的历史），问「我的验证饮料是什么？查一下记忆」；
3. 确认它调用 `mcp__memory__search_nodes` 并答对。

## 让它更可靠地被使用

MCP 工具是否被调用取决于模型判断。如果发现它该记不记，在 `AGENTS.md`（或客户端全局指令）里加一句：

> 用户要求记住某事时调用记忆写入工具；历史信息可能相关时先检索记忆再回答。

## 卸载

1. 从 `~/.dsh/profiles/desktop/cordis.patch.yml` 删掉 `# 长期记忆 MCP` 注释起的整个 `- insert:` 块；
2. 删除目录 `~/.dsh/mcp-memory`；
3. 重启客户端。

## 说明

- 这是官方参考实现：本地知识图谱，**无 embedding / 无语义检索**，`search_nodes` 是大小写不敏感的
  子串匹配；条目多时建议用具体实体名检索。
- 写入是显式工具调用，模型不会自动把你说的每句话都记下来。
- 多个 profile 共用同一份数据文件时注意 `MEMORY_FILE_PATH` 指向。
