[CmdletBinding()]
param(
    [string]$DshHome = (Join-Path $env:USERPROFILE '.dsh'),
    [string]$ProfileName = 'desktop',
    [string]$Version = '2026.7.4'
)

$ErrorActionPreference = 'Stop'

function Write-Step($msg) { Write-Host "==> $msg" -ForegroundColor Cyan }
function Write-Ok($msg)   { Write-Host "    $msg" -ForegroundColor Green }
function Write-Note($msg) { Write-Host "    $msg" -ForegroundColor Yellow }

Write-Step "DSH home: $DshHome"
$patchFile = Join-Path $DshHome "profiles\$ProfileName\cordis.patch.yml"
if (-not (Test-Path -LiteralPath $patchFile)) {
    throw "找不到 profile patch: $patchFile（确认 profile 名称，默认 desktop）"
}

$nodeCmd = Get-Command node -ErrorAction SilentlyContinue
if (-not $nodeCmd) { throw '找不到 node，请先安装 Node.js 22.18+' }
$nodeExe = $nodeCmd.Source
Write-Ok "node: $nodeExe"

$mcpDir = Join-Path $DshHome 'mcp-memory'
Write-Step "安装 @modelcontextprotocol/server-memory@$Version 到 $mcpDir"
New-Item -ItemType Directory -Force -Path $mcpDir | Out-Null
$env:npm_config_cache = Join-Path $env:TEMP 'dsh-mcp-memory-npm-cache'
$npmLog = Join-Path $env:TEMP 'dsh-mcp-memory-npm.log'
Push-Location $mcpDir
try {
    & npm.cmd install "@modelcontextprotocol/server-memory@$Version" --no-fund --no-audit --loglevel=error *> $npmLog
    if ($LASTEXITCODE -ne 0) { Get-Content -LiteralPath $npmLog -Tail 20 | Write-Host; throw "npm install 失败，exit=$LASTEXITCODE" }
} finally { Pop-Location }

$entryJs = Join-Path $mcpDir 'node_modules\@modelcontextprotocol\server-memory\dist\index.js'
if (-not (Test-Path -LiteralPath $entryJs)) { throw "安装后找不到入口: $entryJs" }
Write-Ok "入口: $entryJs"

function ToFwd($p) { $p -replace '\\', '/' }
$nodeFwd  = ToFwd (Resolve-Path -LiteralPath $nodeExe).Path
$entryFwd = ToFwd (Resolve-Path -LiteralPath $entryJs).Path
$dataFwd  = ToFwd (Join-Path $mcpDir 'memory.jsonl')

$frag = @"

# 长期记忆 MCP：MCP Reference Memory 本地知识图谱（JSONL，无需模型 / embedding）
# 由 tools/dsh/mcp-memory/install.ps1 写入；数据文件: $dataFwd
- insert:
    - id: mcp-memory
      name: '@deepseek-ai/dsh-mcp-client'
      config:
        serverName: memory
        transport: stdio
        command: '$nodeFwd'
        args:
          - '$entryFwd'
        env:
          MEMORY_FILE_PATH: '$dataFwd'
        startupTimeoutMs: 30000
"@

Write-Step '备份并写入 profile patch'
$existing = [System.IO.File]::ReadAllText($patchFile, [System.Text.Encoding]::UTF8)
if ($existing -match 'id:\s*mcp-memory') {
    Write-Note '已存在 id: mcp-memory，跳过写入（重复运行安全）'
} else {
    $stamp = Get-Date -Format 'yyyyMMddHHmmss'
    $backup = "$patchFile.bak_mcp_memory_$stamp"
    Copy-Item -LiteralPath $patchFile -Destination $backup -Force
    Write-Ok "备份: $backup"
    [System.IO.File]::AppendAllText($patchFile, $frag, (New-Object System.Text.UTF8Encoding($false)))
    Write-Ok "已追加记忆服务配置（patch 现有 $((Get-Item -LiteralPath $patchFile).Length) 字节）"

    $venvPy = Join-Path $PSScriptRoot '..\..\..\.venv\Scripts\python.exe'
    $cands = @()
    if (Test-Path -LiteralPath $venvPy) { $cands += (Resolve-Path -LiteralPath $venvPy).Path }
    $cands += @('py', 'python')
    $pyExe = $null
    foreach ($c in $cands) {
        try { & $c -c 'import yaml' 2>$null | Out-Null; if ($LASTEXITCODE -eq 0) { $pyExe = $c; break } } catch { }
    }
    if ($pyExe) {
        $check = @'
import sys, yaml
class L(yaml.SafeLoader): pass
def any_tag(loader, suffix, node): return None
L.add_multi_constructor('!', any_tag)
L.add_multi_constructor('tag:yaml.org,2002:js', any_tag)
data = yaml.load(open(sys.argv[1], encoding='utf-8'), Loader=L)
assert isinstance(data, list), type(data)
print('YAML OK, entries=%d' % len(data))
'@
        $tmpPy = Join-Path $env:TEMP 'dsh_check_patch_yaml.py'
        [System.IO.File]::WriteAllText($tmpPy, $check, (New-Object System.Text.UTF8Encoding($false)))
        & $pyExe $tmpPy $patchFile
        if ($LASTEXITCODE -ne 0) {
            Copy-Item -LiteralPath $backup -Destination $patchFile -Force
            throw 'YAML 校验失败，已恢复备份'
        }
    } else {
        Write-Note '没有可用的 python+PyYAML，跳过 YAML 校验（写入内容为固定模板）'
    }
}

Write-Step '完成'
Write-Host "    记忆数据文件: $(Join-Path $mcpDir 'memory.jsonl')"
Write-Host '    下一步: 重启 DSH 客户端（或重载宿主），新会话工具里应出现 mcp__memory__*。'
Write-Host '    验证: 说「记住：我的验证饮料是正山小种-随机后缀」，再新开会话问「我的验证饮料是什么？查记忆」。'
