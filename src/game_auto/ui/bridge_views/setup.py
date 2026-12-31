"""首次启动配置向导视图的槽。"""

import json
import threading
from typing import Dict

from PySide6.QtCore import Slot

from .common import logger


class SetupWizardView:
    """配置向导：路径探测、保存、跳过。"""
    # ── Setup wizard slots ─────────────────────────────────────────

    # 注意：QML 会使用这几个方法的返回值，@Slot 必须声明 result 类型，
    # 否则 Qt 按 void slot 处理，QML 拿到 undefined
    # （2026-09-29 事故：@Slot() 丢返回值 → 向导列表全空、保存后不跳转）
    @Slot(result=str)
    def getSetupItems(self) -> str:
        """返回需要配置的路径项清单（JSON 字符串）。"""
        from ...games import iter_profiles
        from ...settings import QBITTORRENT, get_apps
        items = []
        apps_snapshot = get_apps()

        # 游戏启动器条目由 games 注册表生成（2026-12-12）
        # 这里曾经是手写的 6 个游戏清单，之后新接入的游戏（因缘精灵 / 蓝色星原 /
        # 逆水寒手游 / 星布谷地 / 白银之城）只登记进了 games/ 注册表、忘了同步这份
        # 清单 → 向导页少了 5 个游戏的路径输入框，而本页是 GUI 里唯一能写
        # apps[<key>].launcher 的入口（saveSetupPaths），漏了就只能手改
        # app_config.json。改成 iter_profiles() 驱动后，games/ 下加一个模块
        # 向导页就自动多一行，不需要再回来改这里（与 AGENTS.md 插件式约定一致）。
        for profile in iter_profiles():
            cfg = apps_snapshot.get(profile.app_key, {})
            # 「★ 必填」= 跑自动化必须要路径：给了第三方脚本（BetterGI / ok-* /
            # whimbox / March7th / OneDragon…）或 module 模式脚本（ok-hna）才打星；
            # 只有直启或纯监控的游戏（白荆回廊、星布谷地、白银之城、逆水寒手游）
            # 留空也能靠 _discovery 自动发现，标可选。
            required = bool(profile.script_tools or profile.module_script)
            # 行标签只写「这条是哪个工具」，不带「启动器 / 脚本 / 游戏程序」后缀
            # （2026-12-12 用户反馈：同列里 8 行写「启动器」、5 行写「游戏程序」，
            # 看着像两套口径）。本来也概括不住：第三方脚本填的是脚本 exe（ok-ww /
            # BetterGI），逆水寒 / 白银之城填的是官方 Launcher.exe，白荆 / 星布谷地 /
            # 因缘精灵填的是直接拉起的游戏本体 exe ——填什么文件由页面说明与 ★ 交代，
            # 行标签只负责区分「这一行是哪个游戏 / 哪个脚本」。
            launcher_label = "、".join(t.label for t in profile.script_tools)
            # 多方案游戏（崩铁 March7th / 一条龙、绝区零 ScriptChainer / 一条龙）：
            # 每个方案一行，各写各自的 launcher_options[i].launcher
            options = cfg.get("launcher_options") or []
            if options:
                for i, opt in enumerate(options):
                    items.append({
                        "app_key": profile.app_key,
                        "display_name": profile.display_name,
                        "field": f"launcher_options[{i}].launcher",
                        "label": opt.get("display_name", f"选项{i}"),
                        "current_value": opt.get("launcher", ""),
                        "required": required,
                    })
            else:
                items.append({
                    "app_key": profile.app_key,
                    "display_name": profile.display_name,
                    "field": "launcher",
                    "label": launcher_label,
                    "current_value": cfg.get("launcher", ""),
                    "required": required,
                })

            # module 模式脚本（因缘精灵的 ok-hna）：没有启动器 exe 可填，路径是
            # 「工程根目录 + python.exe」两个值，按档案里的 module_script 声明
            # 逐个字段生成条目，写到 apps.<key>.module_mode.<键>（2026-12-12）
            module_spec = profile.module_script
            if module_spec is not None:
                mode_cfg = cfg.get("module_mode") or {}
                for mode_key, suffix, kind in module_spec.fields:
                    items.append({
                        "app_key": profile.app_key,
                        "display_name": profile.display_name,
                        "field": f"module_mode.{mode_key}",
                        "label": f"{module_spec.label} {suffix}",
                        "current_value": mode_cfg.get(mode_key, "") or "",
                        "required": required,
                        # 目录类路径（工程根）要用文件夹选择器 + 按目录校验
                        "want_dir": kind == "dir",
                    })

        items.append({
            "app_key": "",
            "display_name": "下载工具",
            "field": "qbittorrent.path",
            "label": "qBittorrent（可选）",
            "current_value": QBITTORRENT.get("path", ""),
            "required": False,
        })

        # 独立/每月流程的 exe 路径：
        # - 崩铁/绝区零每月流程直接复用 apps 里该游戏的启动路径（apps[app_key].launcher），
        #   向导里编辑的是同一份数据，无默认值，未配置显示为空
        # - MiniMax 等独立程序走 flow_exe_paths（GUI 覆盖，无默认值）
        from ...settings import manager as _cm
        config = _cm.load()
        flow_overrides = config.get("flow_exe_paths") or {}
        for app_key, flow_label in (
            ("HonkaiStarRail", "崩铁游戏程序（每月商店流程）"),
            ("ZenlessZoneZero", "绝区零游戏程序（每月商店流程）"),
        ):
            items.append({
                "app_key": app_key,
                "display_name": "",
                "field": "launcher",
                "label": flow_label,
                "current_value": (apps_snapshot.get(app_key) or {}).get("launcher", ""),
                "required": False,
            })
        items.append({
            "app_key": "",
            "display_name": "",
            "field": "flow_exe.MINIMAX",
            "label": "MiniMax Code 程序（薅羊毛集合）",
            "current_value": flow_overrides.get("MINIMAX", ""),
            "required": False,
        })
        items.append({
            "app_key": "",
            "display_name": "",
            "field": "flow_exe.WORKBUDDY",
            "label": "WorkBuddy 程序（薅羊毛集合）",
            "current_value": flow_overrides.get("WORKBUDDY", ""),
            "required": False,
        })
        items.append({
            "app_key": "",
            "display_name": "",
            "field": "flow_exe.TRAE",
            "label": "Trae CN 程序（薅羊毛集合）",
            "current_value": flow_overrides.get("TRAE", ""),
            "required": False,
        })
        items.append({
            "app_key": "",
            "display_name": "",
            "field": "flow_exe.QODER",
            "label": "Qoder 启动器程序（薅羊毛集合）",
            "current_value": flow_overrides.get("QODER", ""),
            "required": False,
        })
        # 2026-12-05 补齐：TELEAGENT/CODEARTS/ASTUDIO/DUMATE 四个羊毛流程接入时
        # 曾漏了向导页条目（当时 WOOL_FLOW_KEYS 10 个、这里只有 6 个，想改路径只能
        # 手改 app_config.json）。当天补全这四条，之后 RACCOON/DOUBAOWORK/LINGXI/
        # AUTOCLAW/SCNET/PHANTHYWORK 接入时同步加条目，随 WOOL_FLOW_KEYS 增长保持
        # 全覆盖——漏接由 wool_config_contract.setup_wizard_flow_exe_checks 判红，
        # 顺序与 WOOL_FLOW_KEYS 对齐。
        items.append({
            "app_key": "",
            "display_name": "",
            "field": "flow_exe.TELEAGENT",
            "label": "TeleAgent 程序（薅羊毛集合）",
            "current_value": flow_overrides.get("TELEAGENT", ""),
            "required": False,
        })
        items.append({
            "app_key": "",
            "display_name": "",
            "field": "flow_exe.CODEARTS",
            "label": "码道Agent Space 程序（薅羊毛集合）",
            "current_value": flow_overrides.get("CODEARTS", ""),
            "required": False,
        })
        items.append({
            "app_key": "",
            "display_name": "",
            "field": "flow_exe.ASTUDIO",
            "label": "AStudio 程序（薅羊毛集合）",
            "current_value": flow_overrides.get("ASTUDIO", ""),
            "required": False,
        })
        items.append({
            "app_key": "",
            "display_name": "",
            "field": "flow_exe.DUMATE",
            "label": "DuMate（百度搭子）程序（薅羊毛集合，可填 .lnk）",
            "current_value": flow_overrides.get("DUMATE", ""),
            "required": False,
        })
        items.append({
            "app_key": "",
            "display_name": "",
            "field": "flow_exe.RACCOON",
            "label": "商汤小浣熊 程序或快捷方式（薅羊毛集合，可填 .lnk）",
            "current_value": flow_overrides.get("RACCOON", ""),
            "required": False,
        })
        items.append({
            "app_key": "",
            "display_name": "",
            "field": "flow_exe.DOUBAOWORK",
            "label": "豆包工作 程序（薅羊毛集合）",
            "current_value": flow_overrides.get("DOUBAOWORK", ""),
            "required": False,
        })
        items.append({
            "app_key": "",
            "display_name": "",
            "field": "flow_exe.LINGXI",
            "label": "灵犀AI助手 程序（薅羊毛集合）",
            "current_value": flow_overrides.get("LINGXI", ""),
            "required": False,
        })
        items.append({
            "app_key": "",
            "display_name": "",
            "field": "flow_exe.AUTOCLAW",
            "label": "AutoClaw 程序（薅羊毛集合）",
            "current_value": flow_overrides.get("AUTOCLAW", ""),
            "required": False,
        })
        items.append({
            "app_key": "",
            "display_name": "",
            "field": "flow_exe.SCNET",
            "label": "SCNet 计算服务 程序（薅羊毛集合）",
            "current_value": flow_overrides.get("SCNET", ""),
            "required": False,
        })
        items.append({
            "app_key": "",
            "display_name": "",
            "field": "flow_exe.PHANTHYWORK",
            "label": "PhanthyWork 程序（薅羊毛集合）",
            "current_value": flow_overrides.get("PHANTHYWORK", ""),
            "required": False,
        })
        items.append({
            "app_key": "",
            "display_name": "",
            "field": "flow_exe.WPSLINGXI",
            "label": "WPS 灵犀 程序（薅羊毛集合）",
            "current_value": flow_overrides.get("WPSLINGXI", ""),
            "required": False,
        })
        for flow_key, flow_label in (
            ("XM", "XM 脱机程序（XM 独立流程，可含 * 通配符）"),
            ("CJ", "重聚脱机程序（重聚独立流程，可含 * 通配符）"),
        ):
            items.append({
                "app_key": "",
                "display_name": "",
                "field": f"flow_exe.{flow_key}",
                "label": flow_label,
                "current_value": flow_overrides.get(flow_key, ""),
                "required": False,
            })

        # ── 分组 + 排序：让页面按「游戏启动器 → 独立/每月流程 → 其它工具」分区展示 ──
        # 之前 18 项混排且行 label 不带游戏名，复盘反馈分不清哪行是哪个游戏（2026-09-29）。
        def _group_of(it: Dict) -> str:
            label = it.get("label") or ""
            if "薅羊毛" in label:
                return "薅羊毛集合"
            if it.get("field", "").startswith("flow_exe.") or "每月任务" in label or "每月商店" in label:
                return "独立 / 每月流程"
            if it.get("app_key") == "" or "qBittorrent" in label:
                return "其它工具"
            return "游戏启动器 / 自动化工具"

        for it in items:
            it["group"] = _group_of(it)
        group_order = {"游戏启动器 / 自动化工具": 0, "独立 / 每月流程": 1,
                       "薅羊毛集合": 2, "其它工具": 3}
        items.sort(key=lambda it: (group_order.get(it["group"], 9),
                                   0 if it.get("required") else 1))

        return json.dumps(items, ensure_ascii=False)

    @Slot(str, result=bool)
    def checkFileExists(self, path: str) -> bool:
        import os
        return bool(path) and os.path.isfile(path)

    @Slot(str, bool, result=bool)
    def checkPathExists(self, path: str, want_dir: bool) -> bool:
        """目录类路径（module 脚本工程根）按目录校验，其余按文件校验。"""
        import os
        if not path:
            return False
        return os.path.isdir(path) if want_dir else os.path.isfile(path)

    @Slot(str, result=bool)
    def saveSetupPaths(self, json_paths: str) -> bool:
        """保存路径配置到 app_config.json，标记 setup 已完成。"""
        try:
            items = json.loads(json_paths)
        except json.JSONDecodeError:
            logger.warning("[Bridge] saveSetupPaths 参数解析失败")
            return False

        from ...settings import manager as cm

        def _mutate(config: Dict) -> None:
            apps = config.setdefault("apps", {})

            for item in items:
                app_key = item.get("app_key", "")
                field = item.get("field", "")
                value = item.get("value", "").strip()

                if not field:
                    continue

                if field == "qbittorrent.path":
                    config.setdefault("qbittorrent", {})["path"] = value
                    continue

                if field.startswith("flow_exe."):
                    # 独立/每月流程的 exe 路径（GUI 覆盖 flow_configs.json 默认值）
                    flow_key = field.split(".", 1)[1]
                    if flow_key:
                        config.setdefault("flow_exe_paths", {})[flow_key] = value
                    continue

                if not app_key:
                    continue

                app_cfg = apps.setdefault(app_key, {})

                if field.startswith("module_mode."):
                    # module 模式脚本（ok-hna）的工程根目录 / python.exe：只落
                    # apps.<key>.module_mode.<键>，不碰 _discovery（那是启动器探测
                    # 缓存）；也不动 enabled——是否启用 module 模式是另一件事，
                    # 不因为填了路径就悄悄改运行方式。
                    mode_key = field.split(".", 1)[1]
                    if mode_key:
                        app_cfg.setdefault("module_mode", {})[mode_key] = value
                    continue

                discovery = app_cfg.setdefault("_discovery", {})

                if field == "launcher":
                    # 同时写 apps 顶层覆盖与 _discovery 缓存：
                    # 顶层覆盖保证 defaults 里有写死路径的游戏（白荆回廊）
                    # 在 GUI 修改后也能生效；清空时两者同空，回落 defaults。
                    app_cfg["launcher"] = value
                    discovery["launcher"] = value
                elif field.startswith("launcher_options["):
                    import re
                    m = re.match(r"launcher_options\[(\d+)\]\.launcher", field)
                    if m:
                        idx = int(m.group(1))
                        opts = app_cfg.setdefault("launcher_options", [])
                        while len(opts) <= idx:
                            opts.append({})
                        opts[idx]["launcher"] = value
                        opt_name = opts[idx].get("name", f"option_{idx}")
                        discovery.setdefault("launcher_options", {})
                        discovery["launcher_options"][opt_name] = {"launcher": value}

            config["setup_completed"] = True

        # 向导保存与后台安装/发现线程并发写 app_config：整段读-改-写必须在
        # manager 锁内，不能 load→save 两段式整文档覆盖别人的写入。
        cm.update_config(_mutate)

        from ...settings import refresh_runtime_config
        refresh_runtime_config(force=True)

        logger.info("[Bridge] 路径配置已保存，setup 已完成")
        self._request_toast("路径配置已保存", "#3b7d3b")
        return True

    @Slot()
    def skipSetup(self):
        """跳过向导，标记 setup 已完成。"""
        from ...settings.manager import mark_setup_completed
        mark_setup_completed()
        logger.info("[Bridge] 用户跳过路径配置向导")
        self.switchView("automation")

    # ── 第三方脚本版本检测 ─────────────────────────────────────────

    @Slot(result=str)
    def getScriptVersions(self) -> str:
        """脚本版本报告（JSON 字符串）。只读缓存不联网，供页面进入时立即渲染。"""
        try:
            from ...services.script_version_check import check_all
            rows, _toasts = check_all(allow_network=False)
            return json.dumps(rows, ensure_ascii=False)
        except Exception as exc:
            logger.warning("[Bridge] 读取脚本版本缓存失败: %s", exc)
            return "[]"

    @Slot()
    def checkScriptUpdates(self):
        """手动在线检查（后台线程），完成后经 script_versions 事件推送结果。"""
        if self._script_checking:
            return
        self._script_checking = True
        self.emit_event("script_versions", running=True,
                        rows=self._script_versions_json, toasts=[])
        threading.Thread(target=self._script_check_worker, daemon=True).start()

    def _auto_check_script_versions(self):
        """GUI 启动 5s 后的静默检查（bridge.__init__ 定时触发）。

        与手动检查同一worker：TTL 内直接用缓存不联网；本次真正取到数据且
        发现有更新时，由 script_versions 事件分支弹 toast（同版本只提醒一次）。
        """
        self.checkScriptUpdates()

    def _script_check_worker(self):
        """后台执行 check_all(force=True)；异常只记日志 + toast，不打断 GUI。"""
        try:
            from ...services.script_version_check import check_all
            rows, toasts = check_all(force=True)
            self.emit_event("script_versions",
                            rows=json.dumps(rows, ensure_ascii=False),
                            running=False, toasts=toasts)
        except Exception as exc:
            logger.warning("[Bridge] 脚本版本检查失败: %s", exc)
            self.emit_event("script_versions", running=False, toasts=[])
            self.emit_event("toast", message=f"脚本版本检查失败: {exc}",
                            color="#b04b44")
        finally:
            self._script_checking = False
