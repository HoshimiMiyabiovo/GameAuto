// GameAuto 原神离线增强插件 DLL（MinHook 内联挂钩：解帧 + 防弹窗钳制 + 关垂直同步 + 移除队伍加载条）
//
// 参考 FufuLauncher.UnlockerIsland（AGPL-3.0）的 7.3 挂钩与去队伍加载条逻辑，
// 并使用 MinHook v1.3.4（BSD-2-Clause，源码随目录内编译）：
// - 零联网：不含 wininet / Crypt32 / fufu.skin / Unlock.json / dialog.json；
// - 零鉴权：不读取 uids.json、不做封禁检查、不会调用 TerminateProcess 强退游戏；
// - 零遥测：不枚举注入模块、不写 heartbeat.log；
// - 仅挂载 3 个钩子：ChangeFOV（写帧率 + 关 VSync）、GetFrameCount（防弹窗钳制）、
//   OpenTeam（移除队伍打开加载条）；
// - 仅在 YuanShen.exe / GenshinImpact.exe 进程内启动工作线程，宿主 LoadLibraryW 安全。
//
// 注意：本实现强校验原神 7.3（CN / OS）PE 指纹（SizeOfImage + TimeDateStamp）
// 与唯一字节特征；若游戏大版本更新后不匹配，将自动安全跳过挂钩，绝不盲写内存。

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <psapi.h>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

#include "minhook/include/MinHook.h"

namespace {

constexpr int32_t kMinFps = 10;
constexpr int32_t kMaxFps = 1000;
constexpr DWORD kConfigPollMs = 500;

struct AtomicConfig {
    std::atomic<bool> fps_unlock{true};
    std::atomic<int32_t> target_fps{120};
    std::atomic<bool> prevent_detection_popup{true};
    std::atomic<bool> disable_vsync{true};
    std::atomic<bool> remove_team_anim{true};
    std::atomic<int> toggle_key{VK_HOME};
    std::atomic<bool> debug_console{false};
};

AtomicConfig g_cfg;
bool g_isOS = false;
std::wstring g_dllDir;
std::wstring g_configPath;
std::atomic<bool> g_stopWorker{false};

// ── 7.3 CN / OS 结构体偏移 ─────────────────────────────────────────────────

struct RegionalOffset {
    uint32_t cn73;
    uint32_t os73;
    uint32_t Get() const { return g_isOS ? os73 : cn73; }
};

namespace TeamOffsets {
    constexpr uint32_t IteratorOwner = 0x10;
    constexpr uint32_t IteratorState = 0x20;
    constexpr RegionalOffset LoadingDuration{0x670, 0x6B8};
    constexpr RegionalOffset LoadingElapsed{0x768, 0x6D8};
    constexpr RegionalOffset PageTransition{0x1D0, 0x200};
    constexpr RegionalOffset PageState{0x1B8, 0x1E0};
    constexpr int PageReady = 3;
}

// ── PE 指纹与唯一特征校验 ──────────────────────────────────────────────────

struct ImageFingerprint {
    uint32_t size;
    uint32_t timestamp;

    bool Matches() const {
        const auto base = reinterpret_cast<const uint8_t*>(GetModuleHandleW(nullptr));
        if (!base) return false;
        const auto dos = reinterpret_cast<const IMAGE_DOS_HEADER*>(base);
        if (dos->e_magic != IMAGE_DOS_SIGNATURE || dos->e_lfanew < 0) return false;
        const auto nt = reinterpret_cast<const IMAGE_NT_HEADERS64*>(base + dos->e_lfanew);
        if (nt->Signature != IMAGE_NT_SIGNATURE ||
            nt->FileHeader.Machine != IMAGE_FILE_MACHINE_AMD64) {
            return false;
        }
        return nt->OptionalHeader.SizeOfImage == size &&
               nt->FileHeader.TimeDateStamp == timestamp;
    }
};

constexpr ImageFingerprint kImageCN{0x164BE000, 0x6B0FE040};
constexpr ImageFingerprint kImageOS{0x164CB000, 0x6B0FEFC5};

const ImageFingerprint& SelectedImage() {
    return g_isOS ? kImageOS : kImageCN;
}

struct Location {
    uint32_t rva;
    uint32_t length;
    const char* bytes;

    template <size_t N>
    constexpr Location(uint32_t addr, const char (&pattern)[N])
        : rva(addr), length(N / 3), bytes(pattern) {
        static_assert(N % 3 == 0, "Pattern must be space-separated two-digit hex bytes");
    }
};

struct Site {
    Location cn;
    Location os;
    constexpr Site(Location cnLoc, Location osLoc) : cn(cnLoc), os(osLoc) {}
    const Location& Selected() const { return g_isOS ? os : cn; }
};

std::vector<int> ParsePattern(const char* sig) {
    std::vector<int> pat;
    const char* p = sig;
    while (*p) {
        while (*p == ' ' || *p == '\t') ++p;
        if (!*p) break;
        if (*p == '?') {
            pat.push_back(-1);
            while (*p == '?') ++p;
            continue;
        }
        char* end = nullptr;
        long val = std::strtol(p, &end, 16);
        if (end == p) break;
        pat.push_back(static_cast<int>(val & 0xFF));
        p = end;
    }
    return pat;
}

bool MatchesMemoryAt(const uint8_t* addr, const std::vector<int>& pat) {
    if (!addr || pat.empty()) return false;
    MEMORY_BASIC_INFORMATION mbi{};
    if (!VirtualQuery(addr, &mbi, sizeof(mbi))) return false;
    if (mbi.State != MEM_COMMIT) return false;
    if (mbi.Protect & (PAGE_NOACCESS | PAGE_GUARD)) return false;
    const DWORD execMask = PAGE_EXECUTE | PAGE_EXECUTE_READ | PAGE_EXECUTE_READWRITE | PAGE_EXECUTE_WRITECOPY;
    if (!(mbi.Protect & execMask)) return false;
    const uint8_t* regionEnd = static_cast<const uint8_t*>(mbi.BaseAddress) + mbi.RegionSize;
    if (addr + pat.size() > regionEnd) return false;
    for (size_t i = 0; i < pat.size(); ++i) {
        if (pat[i] != -1 && addr[i] != static_cast<uint8_t>(pat[i])) {
            return false;
        }
    }
    return true;
}

uint8_t* ResolveSite(const Site& site) {
    const auto& img = SelectedImage();
    const auto& loc = site.Selected();
    if (!img.Matches()) return nullptr;
    if (loc.rva >= img.size || loc.length > img.size - loc.rva) return nullptr;
    auto* base = reinterpret_cast<uint8_t*>(GetModuleHandleW(nullptr));
    auto* addr = base + loc.rva;
    const auto pat = ParsePattern(loc.bytes);
    if (pat.size() != loc.length) return nullptr;
    return MatchesMemoryAt(addr, pat) ? addr : nullptr;
}

uint8_t* ResolveEntry(const Site& site) {
    auto* addr = ResolveSite(site);
    if (!addr) return nullptr;
    auto* base = reinterpret_cast<uint8_t*>(GetModuleHandleW(nullptr));
    DWORD64 imageBase = 0;
    auto* fn = RtlLookupFunctionEntry(reinterpret_cast<DWORD64>(addr), &imageBase, nullptr);
    if (!fn || imageBase != reinterpret_cast<DWORD64>(base) ||
        fn->BeginAddress != site.Selected().rva) {
        return nullptr;
    }
    return addr;
}

namespace Game73 {
    inline constexpr Site GetFrameCount{
        {0x004D24D0, "E9 6B 8F D4 00 CC CC CC"},
        {0x004CEF30, "E9 4B 43 D4 00 CC CC CC"}};
    inline constexpr Site SetFrameCount{
        {0x004EBD70, "E9 DB F6 D2 00 CC CC CC"},
        {0x004E6E20, "E9 6B C4 D2 00 CC CC CC"}};
    inline constexpr Site SetSyncCount{
        {0x004E46C0, "40 53 48 83 EC 20 8B D9 E8 A3 78 E3 00 8B D3 48 8B C8 48 83 C4 20 5B E9"},
        {0x004DB930, "40 53 48 83 EC 20 8B D9 E8 73 84 E3 00 8B D3 48 8B C8 48 83 C4 20 5B E9"}};
    inline constexpr Site ChangeFOV{
        {0x01514310, "40 53 48 83 EC 60 0F 29 74 24 50 48 8B D9 0F 28 F1 E8 2A C9 D4 FF 48 85"},
        {0x0150C150, "40 53 48 83 EC 60 0F 29 74 24 50 48 8B D9 0F 28 F1 E8 2A C9 D4 FF 48 85"}};
    inline constexpr Site OpenTeam{
        {0x1010CD10, "56 57 53 48 83 EC 40 0F 29 74 24 30 48 89 CE 80 3D 32 D7 90 F5 00 0F 84 F2 01 00 00 8B 46 20 48 8B 7E 10 83 F8 01"},
        {0x10100540, "56 57 53 48 83 EC 40 0F 29 74 24 30 48 89 CE 80 3D 49 34 91 F5 00 0F 84 F2 01 00 00 8B 46 20 48 8B 7E 10 83 F8 01"}};
    inline constexpr Site TeamTimers{
        {0x1010CE15, "F3 0F 10 87 70 06 00 00 F3 0F 10 B7 68 07 00 00 0F 2E C6 76 5F E8 91 C3 3B F0 F3 0F 58 F0 F3 0F 11 B7 68 07 00 00"},
        {0x10100645, "F3 0F 10 87 B8 06 00 00 F3 0F 10 B7 D8 06 00 00 0F 2E C6 76 5F E8 71 08 3C F0 F3 0F 58 F0 F3 0F 11 B7 D8 06 00 00"}};
    inline constexpr Site TeamReady{
        {0x0A270E90, "83 BA D0 01 00 00 00 75 0F 83 BA B8 01 00 00 03 0F 94 C0"},
        {0x0A267890, "83 BA 00 02 00 00 00 75 0F 83 BA E0 01 00 00 03 0F 94 C0"}};
}

// ── 指针安全辅助（兼容 MinGW 与 MSVC） ─────────────────────────────────────

bool IsReadableRange(const void* ptr, size_t size) {
    if (!ptr || size == 0) return false;
    MEMORY_BASIC_INFORMATION mbi{};
    if (!VirtualQuery(ptr, &mbi, sizeof(mbi))) return false;
    if (mbi.State != MEM_COMMIT) return false;
    if (mbi.Protect & (PAGE_NOACCESS | PAGE_GUARD)) return false;
    const auto base = static_cast<const uint8_t*>(mbi.BaseAddress);
    const auto end = base + mbi.RegionSize;
    const auto p = static_cast<const uint8_t*>(ptr);
    return p >= base && (p + size) <= end;
}

bool IsWritableRange(const void* ptr, size_t size) {
    if (!ptr || size == 0) return false;
    MEMORY_BASIC_INFORMATION mbi{};
    if (!VirtualQuery(ptr, &mbi, sizeof(mbi))) return false;
    if (mbi.State != MEM_COMMIT) return false;
    if (mbi.Protect & (PAGE_NOACCESS | PAGE_GUARD)) return false;
    const DWORD prot = mbi.Protect & 0xFF;
    const bool writable = prot == PAGE_READWRITE || prot == PAGE_WRITECOPY ||
                          prot == PAGE_EXECUTE_READWRITE || prot == PAGE_EXECUTE_WRITECOPY;
    if (!writable) return false;
    const auto base = static_cast<const uint8_t*>(mbi.BaseAddress);
    const auto end = base + mbi.RegionSize;
    const auto p = static_cast<const uint8_t*>(ptr);
    return p >= base && (p + size) <= end;
}

struct RestoreFloatGuard {
    float* target = nullptr;
    float saved = 0.0f;
    ~RestoreFloatGuard() {
        if (target && IsWritableRange(target, sizeof(float))) {
            *target = saved;
        }
    }
};

// ── 日志（仅调试控制台开启时打印） ──────────────────────────────────────────

void LogLine(const char* msg) {
    if (g_cfg.debug_console.load(std::memory_order_relaxed)) {
        std::printf("%s\n", msg);
        std::fflush(stdout);
    }
}

void OpenDebugConsole() {
    if (!AllocConsole()) return;
    FILE* f = nullptr;
    freopen_s(&f, "CONOUT$", "w", stdout);
    freopen_s(&f, "CONOUT$", "w", stderr);
    SetConsoleTitleA("GameAuto Island Lite (Offline)");
    LogLine("[IslandLite] Offline debug console ready (no network / no auth).");
}

// ── 进程校验与配置加载 ─────────────────────────────────────────────────────

bool DetectTargetProcess(bool& outIsOS) {
    wchar_t path[MAX_PATH] = {};
    DWORD len = GetModuleFileNameW(nullptr, path, MAX_PATH);
    if (len == 0 || len >= MAX_PATH) return false;
    const wchar_t* name = wcsrchr(path, L'\\');
    name = name ? (name + 1) : path;
    if (_wcsicmp(name, L"YuanShen.exe") == 0) {
        outIsOS = false;
        return true;
    }
    if (_wcsicmp(name, L"GenshinImpact.exe") == 0) {
        outIsOS = true;
        return true;
    }
    return false;
}

FILETIME GetFileWriteTime(const std::wstring& path) {
    FILETIME ft{0, 0};
    WIN32_FILE_ATTRIBUTE_DATA data{};
    if (GetFileAttributesExW(path.c_str(), GetFileExInfoStandard, &data)) {
        ft = data.ftLastWriteTime;
    }
    return ft;
}

int32_t ClampFps(int32_t fps) {
    if (fps < kMinFps) return kMinFps;
    if (fps > kMaxFps) return kMaxFps;
    return fps;
}

void LoadConfig() {
    const wchar_t* file = g_configPath.c_str();
    const bool debugConsole = GetPrivateProfileIntW(L"DebugConsole", L"Value", 0, file) != 0;
    const bool fpsUnlock = GetPrivateProfileIntW(L"FpsUnlock", L"Value", 1, file) != 0;
    const int32_t targetFps = ClampFps(GetPrivateProfileIntW(L"TargetFps", L"Value", 120, file));
    const bool preventPopup = GetPrivateProfileIntW(L"PreventDetectionPopup", L"Value", 1, file) != 0;
    const bool disableVsync = GetPrivateProfileIntW(L"VSync", L"Value", 1, file) != 0;
    const bool removeTeamAnim = GetPrivateProfileIntW(L"RemoveTeamAnim", L"Value", 1, file) != 0;
    const int toggleKey = GetPrivateProfileIntW(L"ToggleKey", L"Value", VK_HOME, file);

    g_cfg.debug_console.store(debugConsole, std::memory_order_relaxed);
    g_cfg.fps_unlock.store(fpsUnlock, std::memory_order_relaxed);
    g_cfg.target_fps.store(targetFps, std::memory_order_relaxed);
    g_cfg.prevent_detection_popup.store(preventPopup, std::memory_order_relaxed);
    g_cfg.disable_vsync.store(disableVsync, std::memory_order_relaxed);
    g_cfg.remove_team_anim.store(removeTeamAnim, std::memory_order_relaxed);
    g_cfg.toggle_key.store(toggleKey > 0 && toggleKey < 256 ? toggleKey : VK_HOME, std::memory_order_relaxed);
}

bool IsCurrentProcessFocused() {
    HWND hwnd = GetForegroundWindow();
    if (!hwnd) return false;
    DWORD pid = 0;
    GetWindowThreadProcessId(hwnd, &pid);
    return pid == GetCurrentProcessId();
}

// ── 游戏函数指针与钩子实现 ─────────────────────────────────────────────────

using GetFrameCountFn = int32_t(__fastcall*)();
using SetFrameCountFn = void(__fastcall*)(int32_t);
using SetSyncCountFn = void(__fastcall*)(int32_t);
using ChangeFovFn = void(__fastcall*)(void*, float);
using OpenTeamFn = bool(__fastcall*)(void*, void*);

std::atomic<GetFrameCountFn> o_GetFrameCount{nullptr};
std::atomic<SetFrameCountFn> p_SetFrameCount{nullptr};
std::atomic<SetSyncCountFn> p_SetSyncCount{nullptr};
std::atomic<ChangeFovFn> o_ChangeFOV{nullptr};
std::atomic<OpenTeamFn> o_OpenTeam{nullptr};

int32_t __fastcall hk_GetFrameCount() {
    auto orig = o_GetFrameCount.load(std::memory_order_relaxed);
    if (!orig) return 60;
    int32_t ret = orig();
    if (!g_cfg.prevent_detection_popup.load(std::memory_order_relaxed)) {
        return ret;
    }
    // 防检测弹窗：将游戏内部读到的 targetFrameRate 钳制回官方档位
    if (ret >= 60) return 60;
    if (ret >= 45) return 45;
    if (ret >= 30) return 30;
    return ret;
}

void __fastcall hk_ChangeFOV(void* self, float value) {
    if (g_cfg.disable_vsync.load(std::memory_order_relaxed)) {
        auto setSync = p_SetSyncCount.load(std::memory_order_relaxed);
        if (setSync) setSync(0);
    }
    if (g_cfg.fps_unlock.load(std::memory_order_relaxed)) {
        auto setFps = p_SetFrameCount.load(std::memory_order_relaxed);
        if (setFps) setFps(g_cfg.target_fps.load(std::memory_order_relaxed));
    }
    auto orig = o_ChangeFOV.load(std::memory_order_relaxed);
    if (orig) orig(self, value);
}

bool __fastcall hk_OpenTeam(void* iterator, void* method) {
    auto orig = o_OpenTeam.load(std::memory_order_relaxed);
    if (!orig) return false;

    // 仅在状态机完成前（state==1、过渡已结束且 PageState==3）临时将加载时长置 0，
    // 调用返回时无论正常与否都由 RAII RestoreFloatGuard 还原原值。
    RestoreFloatGuard guard;
    if (iterator && g_cfg.remove_team_anim.load(std::memory_order_relaxed)) {
        auto* it = static_cast<uint8_t*>(iterator);
        if (IsReadableRange(it + TeamOffsets::IteratorOwner, sizeof(void*)) &&
            IsReadableRange(it + TeamOffsets::IteratorState, sizeof(int))) {
            auto* owner = *reinterpret_cast<uint8_t**>(it + TeamOffsets::IteratorOwner);
            const int state = *reinterpret_cast<int*>(it + TeamOffsets::IteratorState);
            if (owner && state == 1) {
                const auto transOff = TeamOffsets::PageTransition.Get();
                const auto pageOff = TeamOffsets::PageState.Get();
                const auto durOff = TeamOffsets::LoadingDuration.Get();
                const auto elapOff = TeamOffsets::LoadingElapsed.Get();
                if (IsReadableRange(owner + transOff, sizeof(int)) &&
                    IsReadableRange(owner + pageOff, sizeof(int)) &&
                    IsWritableRange(owner + durOff, sizeof(float)) &&
                    IsReadableRange(owner + elapOff, sizeof(float))) {
                    const int transition = *reinterpret_cast<int*>(owner + transOff);
                    const int pageState = *reinterpret_cast<int*>(owner + pageOff);
                    if (transition == 0 && pageState == TeamOffsets::PageReady) {
                        auto* field = reinterpret_cast<float*>(owner + durOff);
                        const float elapsed = *reinterpret_cast<float*>(owner + elapOff);
                        if (std::isfinite(*field) && *field >= 0.0f &&
                            std::isfinite(elapsed) && elapsed >= 0.0f) {
                            guard.target = field;
                            guard.saved = *field;
                            *field = 0.0f;
                        }
                    }
                }
            }
        }
    }
    return orig(iterator, method);
}

bool InstallHook(const char* name, void* addr, void* detour, void** origOut) {
    if (!addr) {
        char buf[128];
        std::snprintf(buf, sizeof(buf), "[IslandLite][WARN] %s signature/RVA mismatch, skipped.", name);
        LogLine(buf);
        return false;
    }
    MH_STATUS st = MH_CreateHook(addr, detour, origOut);
    if (st != MH_OK) {
        char buf[128];
        std::snprintf(buf, sizeof(buf), "[IslandLite][ERR] %s MH_CreateHook failed: %d", name, static_cast<int>(st));
        LogLine(buf);
        return false;
    }
    char buf[128];
    std::snprintf(buf, sizeof(buf), "[IslandLite][OK] %s hook ready @ %p", name, addr);
    LogLine(buf);
    return true;
}

DWORD WINAPI InitWorker(LPVOID lpParam) {
    auto hMod = static_cast<HMODULE>(lpParam);
    std::vector<wchar_t> pathBuf(MAX_PATH, L'\0');
    DWORD len = 0;
    while (true) {
        len = GetModuleFileNameW(hMod, pathBuf.data(), static_cast<DWORD>(pathBuf.size()));
        if (len == 0 || len < pathBuf.size() - 1 || pathBuf.size() >= 32768) {
            break;
        }
        pathBuf.resize(pathBuf.size() * 2, L'\0');
    }
    if (len > 0 && len < pathBuf.size()) {
        std::wstring full(pathBuf.data(), len);
        size_t pos = full.find_last_of(L"\\/");
        g_dllDir = (pos != std::wstring::npos) ? full.substr(0, pos) : L".";
    } else {
        g_dllDir = L".";
    }
    g_configPath = g_dllDir + L"\\config.ini";

    LoadConfig();
    if (g_cfg.debug_console.load(std::memory_order_relaxed)) {
        OpenDebugConsole();
    }

    if (!SelectedImage().Matches()) {
        LogLine("[IslandLite][ERR] Executable PE fingerprint does not match Genshin 7.3 CN/OS. Skipping hooks.");
        return 1;
    }

    if (MH_Initialize() != MH_OK) {
        LogLine("[IslandLite][ERR] MH_Initialize failed.");
        return 2;
    }

    void* addrGetFps = ResolveSite(Game73::GetFrameCount);
    void* addrSetFps = ResolveSite(Game73::SetFrameCount);
    void* addrSetSync = ResolveEntry(Game73::SetSyncCount);
    void* addrChangeFov = ResolveEntry(Game73::ChangeFOV);
    void* addrOpenTeam = ResolveEntry(Game73::OpenTeam);
    void* addrTeamTimers = ResolveSite(Game73::TeamTimers);
    void* addrTeamReady = ResolveSite(Game73::TeamReady);

    p_SetFrameCount.store(reinterpret_cast<SetFrameCountFn>(addrSetFps), std::memory_order_relaxed);
    p_SetSyncCount.store(reinterpret_cast<SetSyncCountFn>(addrSetSync), std::memory_order_relaxed);

    bool anyHook = false;
    void* origGetFps = nullptr;
    if (InstallHook("GetFrameCount", addrGetFps, reinterpret_cast<void*>(&hk_GetFrameCount), &origGetFps)) {
        o_GetFrameCount.store(reinterpret_cast<GetFrameCountFn>(origGetFps), std::memory_order_relaxed);
        anyHook = true;
    }
    void* origChangeFov = nullptr;
    if (InstallHook("ChangeFOV", addrChangeFov, reinterpret_cast<void*>(&hk_ChangeFOV), &origChangeFov)) {
        o_ChangeFOV.store(reinterpret_cast<ChangeFovFn>(origChangeFov), std::memory_order_relaxed);
        anyHook = true;
    }
    if (addrTeamTimers && addrTeamReady) {
        void* origOpenTeam = nullptr;
        if (InstallHook("OpenTeam", addrOpenTeam, reinterpret_cast<void*>(&hk_OpenTeam), &origOpenTeam)) {
            o_OpenTeam.store(reinterpret_cast<OpenTeamFn>(origOpenTeam), std::memory_order_relaxed);
            anyHook = true;
        }
    } else {
        LogLine("[IslandLite][WARN] TeamTimers/TeamReady check failed; OpenTeam hook skipped.");
    }

    if (!anyHook) {
        LogLine("[IslandLite][ERR] No hooks installed.");
        MH_Uninitialize();
        return 3;
    }

    if (MH_EnableHook(MH_ALL_HOOKS) != MH_OK) {
        LogLine("[IslandLite][ERR] MH_EnableHook failed.");
        MH_Uninitialize();
        return 4;
    }
    LogLine("[IslandLite] All hooks enabled.");

    FILETIME lastWrite = GetFileWriteTime(g_configPath);
    while (!g_stopWorker.load(std::memory_order_relaxed)) {
        const int toggleKey = g_cfg.toggle_key.load(std::memory_order_relaxed);
        if (IsCurrentProcessFocused() && (GetAsyncKeyState(toggleKey) & 0x8000)) {
            LoadConfig();
            LogLine("[IslandLite] Config reloaded by hotkey.");
            Sleep(500);
        }

        FILETIME curWrite = GetFileWriteTime(g_configPath);
        if (CompareFileTime(&lastWrite, &curWrite) != 0) {
            Sleep(100);
            LoadConfig();
            lastWrite = GetFileWriteTime(g_configPath);
            LogLine("[IslandLite] Config auto-reloaded.");
        }
        Sleep(kConfigPollMs);
    }
    return 0;
}

} // namespace

BOOL WINAPI DllMain(HINSTANCE hInstance, DWORD fdwReason, LPVOID /*lpReserved*/) {
    if (fdwReason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(hInstance);
        bool isOS = false;
        if (DetectTargetProcess(isOS)) {
            g_isOS = isOS;
            HANDLE hThread = CreateThread(nullptr, 0, InitWorker, hInstance, 0, nullptr);
            if (hThread) CloseHandle(hThread);
        }
    } else if (fdwReason == DLL_PROCESS_DETACH) {
        g_stopWorker.store(true, std::memory_order_relaxed);
    }
    return TRUE;
}

extern "C" __declspec(dllexport) const char* GameAutoIslandLiteVersion() {
    return "1.0.0-offline";
}
