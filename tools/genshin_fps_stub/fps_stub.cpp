// GameAuto 原神自研帧率解锁 Stub DLL（WH_GETMESSAGE + 共享内存）
// 原理参考 MIT 开源项目 34736384/genshin-fps-unlock（UnlockerStub/dllmain.cpp）。
// 仅保留纯解帧能力：无 Zydis Hook、无联网、无 UID/封禁鉴权、无阻塞弹窗。
//
// 数据流：
// 宿主（Python）创建命名共享内存 Local\GameAutoGenshinFpsStub_v1 → LoadLibraryW 加载本 DLL
// → SetWindowsHookExW(WH_GETMESSAGE, WndProc, hMod, gameThreadId) → PostThreadMessageW(WM_NULL)
// → 本 DLL 被系统加载进 YuanShen.exe → LdrAddRefDll 自固定 → 扫描 il2cpp 定位 targetFrameRate
// → 每 62ms 写目标帧率并递增 Heartbeat，宿主读共享内存确认就绪后立即 UnhookWindowsHookEx。

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdint.h>
#include <wchar.h>
#include <string.h>

namespace {

constexpr wchar_t kSharedMemoryName[] = L"Local\\GameAutoGenshinFpsStub_v1";
constexpr int32_t kMinFps = 10;
constexpr int32_t kMaxFps = 1000;
constexpr int32_t kPowerSaveFps = 10;
constexpr DWORD kPollIntervalMs = 62;
constexpr int kMaxJmpHops = 8;

enum IPCStatus : int32_t {
    STATUS_NONE   = 0,
    STATUS_ERROR  = 1,
    STATUS_READY  = 2,
    STATUS_EXITED = 3,
};

enum IPCError : int32_t {
    ERR_OK                = 0,
    ERR_BAD_PROCESS       = 1,
    ERR_NO_FILE_MAPPING   = 2,
    ERR_NO_MAP_VIEW       = 3,
    ERR_NO_IL2CPP_SECTION = 4,
    ERR_PATTERN_NOT_FOUND = 5,
    ERR_ADDR_NOT_WRITABLE = 6,
};

struct alignas(8) IPCData {
    volatile int32_t Status;       // offset 0
    volatile int32_t ErrorCode;    // offset 4
    volatile int32_t TargetFps;    // offset 8
    volatile uint8_t PowerSave;    // offset 12
    volatile uint8_t StopFlag;     // offset 13
    volatile uint8_t Reserved[2];  // offset 14
    volatile uint32_t Heartbeat;   // offset 16
    volatile int32_t AppliedFps;   // offset 20
    volatile uint32_t GamePid;     // offset 24
    volatile uint32_t Reserved2;   // offset 28
    volatile uint64_t FpsVarAddr;  // offset 32
    volatile uint64_t FpsVarRva;   // offset 40
};

static_assert(sizeof(IPCData) == 48, "IPCData layout must stay 48 bytes");

using LdrAddRefDllFn = LONG(NTAPI*)(ULONG Flags, PVOID BaseAddress);

HWND g_gameWindow = nullptr;

bool IsTargetGameProcess() {
    wchar_t path[MAX_PATH] = {};
    DWORD len = GetModuleFileNameW(nullptr, path, MAX_PATH);
    if (len == 0 || len >= MAX_PATH) {
        return false;
    }
    const wchar_t* name = wcsrchr(path, L'\\');
    name = name ? (name + 1) : path;
    return _wcsicmp(name, L"YuanShen.exe") == 0 ||
           _wcsicmp(name, L"GenshinImpact.exe") == 0;
}

void PinSelf(HMODULE moduleBase) {
    HMODULE ntdll = GetModuleHandleW(L"ntdll.dll");
    if (!ntdll) return;
    auto fn = reinterpret_cast<LdrAddRefDllFn>(GetProcAddress(ntdll, "LdrAddRefDll"));
    if (fn) {
        fn(1 /* LDR_ADDREF_DLL_PIN */, moduleBase);
    }
}

BOOL CALLBACK EnumGameWindowProc(HWND hwnd, LPARAM /*lParam*/) {
    char className[64] = {};
    int len = GetClassNameA(hwnd, className, sizeof(className));
    if (len <= 0) return TRUE;
    DWORD pid = 0;
    GetWindowThreadProcessId(hwnd, &pid);
    if (pid == GetCurrentProcessId() && strcmp(className, "UnityWndClass") == 0) {
        g_gameWindow = hwnd;
        return FALSE;
    }
    return TRUE;
}

HWND FindGameWindow() {
    g_gameWindow = nullptr;
    EnumWindows(EnumGameWindowProc, 0);
    return g_gameWindow;
}

bool IsWritableProtect(DWORD protect) {
    DWORD base = protect & 0xFF;
    return base == PAGE_READWRITE ||
           base == PAGE_WRITECOPY ||
           base == PAGE_EXECUTE_READWRITE ||
           base == PAGE_EXECUTE_WRITECOPY;
}

bool IsRangeReadable(const uint8_t* addr, size_t size) {
    if (!addr || size == 0) return false;
    MEMORY_BASIC_INFORMATION mbi = {};
    if (VirtualQuery(addr, &mbi, sizeof(mbi)) == 0) return false;
    if (mbi.State != MEM_COMMIT) return false;
    if (mbi.Protect & (PAGE_NOACCESS | PAGE_GUARD)) return false;
    const uint8_t* regionEnd = static_cast<const uint8_t*>(mbi.BaseAddress) + mbi.RegionSize;
    return (addr + size) <= regionEnd;
}

bool FindTargetFpsPointer(uint8_t*& outAddr, uint64_t& outRva, IPCError& outErr) {
    outAddr = nullptr;
    outRva = 0;
    outErr = ERR_OK;

    const auto imageBase = reinterpret_cast<uint8_t*>(GetModuleHandleW(nullptr));
    if (!imageBase) {
        outErr = ERR_NO_IL2CPP_SECTION;
        return false;
    }

    const auto dos = reinterpret_cast<const IMAGE_DOS_HEADER*>(imageBase);
    if (dos->e_magic != IMAGE_DOS_SIGNATURE) {
        outErr = ERR_NO_IL2CPP_SECTION;
        return false;
    }
    const auto nt = reinterpret_cast<const IMAGE_NT_HEADERS*>(imageBase + dos->e_lfanew);
    if (nt->Signature != IMAGE_NT_SIGNATURE) {
        outErr = ERR_NO_IL2CPP_SECTION;
        return false;
    }

    const IMAGE_SECTION_HEADER* sections = IMAGE_FIRST_SECTION(nt);
    const WORD numSections = nt->FileHeader.NumberOfSections;

    uint8_t* il2cppStart = nullptr;
    size_t il2cppSize = 0;
    for (WORD i = 0; i < numSections; ++i) {
        char secName[9] = {};
        memcpy(secName, sections[i].Name, 8);
        if (strcmp(secName, "il2cpp") == 0) {
            il2cppStart = imageBase + sections[i].VirtualAddress;
            il2cppSize = sections[i].Misc.VirtualSize;
            break;
        }
    }
    if (!il2cppStart || il2cppSize < 16) {
        outErr = ERR_NO_IL2CPP_SECTION;
        return false;
    }

    // 扫描 B9 3C 00 00 00 E8 (mov ecx, 60; call rel32)
    static const uint8_t kPat[6] = { 0xB9, 0x3C, 0x00, 0x00, 0x00, 0xE8 };
    const uint8_t* end = il2cppStart + il2cppSize - sizeof(kPat);

    for (const uint8_t* p = il2cppStart; p <= end; ++p) {
        if (p[0] != 0xB9) continue;
        if (memcmp(p, kPat, sizeof(kPat)) != 0) continue;

        const uint8_t* rip = p + 5;
        if (!IsRangeReadable(rip, 5)) continue;
        int32_t disp = 0;
        memcpy(&disp, rip + 1, sizeof(disp));
        const uint8_t* cur = rip + disp + 5;
        if (!IsRangeReadable(cur, 1) || cur[0] != 0xE9) continue;

        bool matched = false;
        for (int hop = 0; hop < kMaxJmpHops; ++hop) {
            if (!IsRangeReadable(cur, 8)) break;
            if (cur[0] == 0xE8 || cur[0] == 0xE9) {
                int32_t hopDisp = 0;
                memcpy(&hopDisp, cur + 1, sizeof(hopDisp));
                cur = cur + hopDisp + 5;
                continue;
            }
            // 终点指令必须是 mov [rip+disp32], ecx; ret (89 0D xx xx xx xx C3)
            if (cur[0] == 0x89 && cur[1] == 0x0D && cur[6] == 0xC3) {
                int32_t varDisp = 0;
                memcpy(&varDisp, cur + 2, sizeof(varDisp));
                uint8_t* target = const_cast<uint8_t*>(cur + varDisp + 6);
                MEMORY_BASIC_INFORMATION mbi = {};
                if (VirtualQuery(target, &mbi, sizeof(mbi)) == 0 || !IsWritableProtect(mbi.Protect)) {
                    outErr = ERR_ADDR_NOT_WRITABLE;
                    return false;
                }
                outAddr = target;
                outRva = static_cast<uint64_t>(target - imageBase);
                matched = true;
            }
            break;
        }
        if (matched) {
            return true;
        }
    }

    outErr = ERR_PATTERN_NOT_FOUND;
    return false;
}

int32_t ClampFps(int32_t value) {
    if (value < kMinFps) return kMinFps;
    if (value > kMaxFps) return kMaxFps;
    return value;
}

DWORD WINAPI StubThreadProc(LPVOID lpParameter) {
    if (!IsTargetGameProcess()) {
        return 0;
    }

    // 自固定 DLL：宿主在收到 Ready 后可以立刻 UnhookWindowsHookEx 而不被卸载
    PinSelf(static_cast<HMODULE>(lpParameter));

    HANDLE hMap = OpenFileMappingW(FILE_MAP_READ | FILE_MAP_WRITE, FALSE, kSharedMemoryName);
    if (!hMap) {
        return ERR_NO_FILE_MAPPING;
    }
    void* view = MapViewOfFile(hMap, FILE_MAP_READ | FILE_MAP_WRITE, 0, 0, sizeof(IPCData));
    if (!view) {
        CloseHandle(hMap);
        return ERR_NO_MAP_VIEW;
    }

    auto* ipc = static_cast<IPCData*>(view);
    ipc->GamePid = GetCurrentProcessId();

    uint8_t* fpsPtr = nullptr;
    uint64_t fpsRva = 0;
    IPCError err = ERR_OK;
    if (!FindTargetFpsPointer(fpsPtr, fpsRva, err)) {
        ipc->ErrorCode = err;
        ipc->Status = STATUS_ERROR;
        UnmapViewOfFile(view);
        CloseHandle(hMap);
        return err;
    }

    auto* pFramerate = reinterpret_cast<volatile int32_t*>(fpsPtr);
    ipc->FpsVarAddr = reinterpret_cast<uint64_t>(fpsPtr);
    ipc->FpsVarRva = fpsRva;
    ipc->ErrorCode = ERR_OK;
    ipc->Status = STATUS_READY;

    HWND gameWindow = FindGameWindow();
    uint32_t beats = 0;

    while (ipc->StopFlag == 0) {
        int32_t target = ipc->TargetFps;
        if (!gameWindow || !IsWindow(gameWindow)) {
            gameWindow = FindGameWindow();
        }
        if (gameWindow && ipc->PowerSave != 0) {
            if (GetForegroundWindow() != gameWindow) {
                target = kPowerSaveFps;
            }
        }
        target = ClampFps(target);
        *pFramerate = target;
        ipc->AppliedFps = target;
        ipc->Heartbeat = ++beats;
        Sleep(kPollIntervalMs);
    }

    ipc->Status = STATUS_EXITED;
    UnmapViewOfFile(view);
    CloseHandle(hMap);
    return 0;
}

} // namespace

BOOL WINAPI DllMain(HINSTANCE hInstance, DWORD fdwReason, LPVOID /*lpReserved*/) {
    if (fdwReason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(hInstance);
        // 仅在目标游戏进程内启动线程，宿主 LoadLibraryW 取 WndProc 时不会误触发
        if (IsTargetGameProcess()) {
            HANDLE hThread = CreateThread(nullptr, 0, StubThreadProc, hInstance, 0, nullptr);
            if (hThread) {
                CloseHandle(hThread);
            }
        }
    }
    return TRUE;
}

extern "C" __declspec(dllexport) LRESULT CALLBACK WndProc(int code, WPARAM wParam, LPARAM lParam) {
    return CallNextHookEx(nullptr, code, wParam, lParam);
}
