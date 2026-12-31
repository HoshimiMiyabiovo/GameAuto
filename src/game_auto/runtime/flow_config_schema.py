"""flow_configs 流程定义的加载期 schema 校验（2026-12-12）。

**职责**：把执行器里"写死在字符串比对上的隐式契约"显式化成一份可校验的白名单
+ 必填字段表。本模块只读配置、不执行流程、不碰窗口/输入，纯逻辑，便于套件回归。

**为什么需要（改动前实测的四种形态）**：`foreground_flow_runner.run_flow` 按
`step["action"]` 字符串分发（`if/elif` 链 + `_BUILTIN_ACTIONS` + 步骤级分支），
没有枚举类型兜底，写错配置不会当场报错，而是：

1. **action 拼错且配了 template**：模板照样能匹配到，`matched` 判真后只因
   `action in ("click_template", "click_fixed")` 不成立而不点击、不确认，
   步骤计数清零继续下一步 —— 整条流程报成功，实际一次点击都没发（静默错判）。
2. **action 拼错且没配 template**：耗满 `timeout_sec` 才报"未匹配模板/OCR"，
   日志看起来像界面没出现，与真实原因无关。
3. **confirm_type 写错**：`execute_confirm_strategy` 静默降级成"无确认"，
   点了就当成功，确认环节形同虚设。
4. **模板路径不存在 / press_key 键名写错 / 日志核验 source 写错**：分别变成
   "永远匹配不上"、"`_scancode_vk` 抛 ValueError 中途崩"、"跑到那一步才发现
   来源不支持"。

执行层面的语义不做任何改动（那是各流程的既有行为），只在 `run_flow` **启动进程
之前**一次性把配置查完：能确定会在运行期出事或静默错判的列为 error（拒绝执行），
不影响正确性的列为 warning（只记日志）。

**与执行器的单一事实来源**：`BUILTIN_ACTIONS` 由本模块持有，
`foreground_flow_runner._BUILTIN_ACTIONS` 直接引用它；执行侧每个动作的实现规格在
`foreground_flow_runner._STEP_ACTION_SPECS`（2026-12-12 起把 23 段 if/elif 分支
收成一张表），两者键集的一致性由 `tests/suite_flow_config_schema_20261212.py`
直接比对（登记了没实现 / 实现了没登记都判红）。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..settings.paths import BASE_DIR

# ── 契约常量 ──────────────────────────────────────────────────────────────

# 自带内部循环的动作：匹配阶段直接放行，交给 _dispatch_step_action 执行。
# 每个名字都必须在 _dispatch_step_action 里有对应分支（套件扫源码比对）。
BUILTIN_ACTIONS: Tuple[str, ...] = (
    "zzz_shop_buy",
    "monthly_exchange",
    # 异环：商城 → 猎人交易所，随版本把清单商品（环石/三重钥匙/材料自选箱）逐卡买空
    # （数量拉满 → 购买 → 二次确认 → 获得物品；买空的卡片从货架消失）。见
    # runtime/nte_hunter_exchange.py；通用 monthly_exchange 表达不了同名多卡 + 三段式成交
    "nte_hunter_exchange",
    # 异环：主世界 F4 活动 → 环期赠礼，版本更新第 7 天起领完七日签到送十连
    # （见 runtime/nte_version_signin.py；门控 version_cycle:NTE_VERSION_SIGNIN）
    "nte_version_signin",
    # 崩铁：主世界 F1 旅情事记 → 巡星之礼，版本更新第 7 天起领完七日签到送十连
    # （见 runtime/hsr_version_signin.py；门控 version_cycle:HSR_VERSION_SIGNIN）
    "hsr_version_signin",
    "hsr_resin_craft",
    "zzz_notorious_hunt",
    "zzz_enter_main",
    "nikki_enter_game",
    "nikki_calendar",
    "starrail_enter_main",
    "genshin_enter_main",
    "azur_enter_main",
    "qoder_open_campaign",
    "qoder_verify_claim",
    "codearts_claim_daily",
    "astudio_claim_daily",
    "dumate_claim_daily",
    "lingxi_claim_daily",
    "wpslingxi_claim_daily",
    "scnet_claim_daily",
    "raccoon_claim_daily",
    "doubaowork_claim_daily",
    "wool_open_close_app",
    "wool_dismiss_update",
    "wool_verify_log",
    "script_checklist_sync",
    # 逆水寒手游：日课 → 游历 → 小镇收菜（OCR 驱动，任务标记走 color_match 或
    # 逐一验证的候选比例坐标，见 runtime/nshm_youli.py）
    "nshm_youli",
    # 逆水寒手游：日课「青崖书看板」——读推荐区五卡状态 → 逐个领取 → 游历/朋友圈
    # 子任务（无固定先后）→ 不认识的卡点右上角刷新 → 点 100 进度节点
    # （见 runtime/nshm_daily.py；它是游历的上层，单跑游历仍用 nshm_youli）
    "nshm_daily",
    # 逆水寒手游：回赞（主世界 ESC → 主页 → 详情 → 记录 → 逐条当天记录回赞 → 回主世界，
    # 见 runtime/nshm_like_back.py）
    "nshm_like_back",
    "press_key",
    "wait_for_log",
    # 通用「等界面忙态消失」前置闸（2026-12-22）：版本更新日客户端进游戏后还要下
    # 游戏内资源包（鸣潮 4.0 更新日「正在下载 1.28G/6.12G」没等完就进主世界就绪，
    # 一次下载撞 4 轮留 8 张取证图 #998/#999/#1001/#1003）。窗口 OCR 看到 target_text
    # 就轮询等它消失，平时第一轮即过。见 foreground_flow_runner._act_wait_text_absent
    "wait_text_absent",
)

# 走 run_flow 主循环 if/elif 链的动作（不走 _dispatch_step_action）
SIMPLE_ACTIONS: Tuple[str, ...] = (
    "click_template",
    "click_fixed",
    "wait_template",
    "wait_process",
    "self_update_swap",
)

SUPPORTED_ACTIONS: Tuple[str, ...] = SIMPLE_ACTIONS + BUILTIN_ACTIONS

# 会被当模板图去读的字段（含 step.items[] / step.shop_groups[] / step.youli
# 里的同名键）。与 _normalize_flow_paths 锚定的字段保持一致，新增模板字段两处一起改。
# marker_template(s)：游历任务标记（nshm_youli 的 color_match 通道）。2026-12-15
# 补登记——漏了它等于校验器不看这两张图，配置写错图名只能等实机跑到那一步才炸。
TEMPLATE_KEYS: Tuple[str, ...] = (
    "template",
    "confirm_template",
    "confirm_templates",
    "shop_entry_template",
    "tab_template",
    "tab_selected_template",
    "exit_marker_template",
    "limit_template",
    "quantity_max_template",
    "marker_template",
    "marker_templates",
)

# execute_confirm_strategy 认识的确认类型；其他值会静默降级成"无确认"
CONFIRM_TYPES: Tuple[str, ...] = (
    "auto",
    "disappear",
    "text_change",
    "template_match",
    "none",
)

# run_flow 失败分支认识的 on_fail；其他值等同 retry_step（fail 与 retry_step 同义）
ON_FAIL_VALUES: Tuple[str, ...] = ("fail", "retry_step", "retry_prev")

# overlay_guard.actions 的动作类型（foreground_flow_runner._run_overlay_action 认识的
# kind）；写错只会打一行 warning、什么都不做，遮罩照旧挡着流程。
OVERLAY_ACTION_TYPES: Tuple[str, ...] = (
    "key",
    "template",
    "click_frac",
    "anchor_click",
    "uia_close",
)

# 主循环里只区分 window / screen，其他值按 window 处理
SEARCH_SCOPES: Tuple[str, ...] = ("window", "screen")

# wool_claim_logs.verify / wait_log_pattern 认识的日志来源
LOG_VERIFY_SOURCES: Tuple[str, ...] = ("MINIMAX", "TRAE", "WORKBUDDY")

# 必须要有一个定位入口（模板 或 目标文字）的动作：两者都空 = 永远匹配不上
# （wait_text_absent 的 target_text 是「等它消失」的判据本体，2026-12-22）
LOCATOR_REQUIRED_ACTIONS: Tuple[str, ...] = ("click_template", "wait_template", "wait_text_absent")

# 需要 process_name 的动作
PROCESS_REQUIRED_ACTIONS: Tuple[str, ...] = ("wait_process",)

# 需要 source（且必须在白名单里）的动作
LOG_SOURCE_ACTIONS: Tuple[str, ...] = ("wool_verify_log", "wait_for_log")

# 薅羊毛流程集合（与 background_template_runner.WOOL_FLOW_KEYS 同源）
WOOL_FLOW_KEYS: Tuple[str, ...] = (
    "MINIMAX",
    "WORKBUDDY",
    "TRAE",
    "QODER",
    "TELEAGENT",
    "CODEARTS",
    "ASTUDIO",
    "DUMATE",
    "RACCOON",
    "DOUBAOWORK",
    "LINGXI",
    # 2026-12-21：AutoClaw（智谱 AI 桌面端，AutoClaw2.exe）——用户口径「每天打开
    # 5s 关闭即可」，只开合不签到；跨天未重启的复用实例判红（严格每天重新打开）。
    "AUTOCLAW",
    # 2026-12-25：SCNet 计算服务（曙光智算桌面端，计算服务.exe）——每日免费领
    # 3000 万 Tokens；客户端 v4.4.1 走左下铃铛/通知与动态（兼容 v4.2.2 活动福利）。
    "SCNET",
    # 2026-12-28：PhanthyWork（Tauri + WebView2 桌面端，PhanthyWork.exe）——用户口径
    # 「打开 5s 关闭即可」纯开合；它本身是本 Agent 的宿主应用，关闭安全闸必须保持。
    "PHANTHYWORK",
    # 2027-01-01：WPS 灵犀（Electron，WPS 灵犀.exe）——主界面左下角轮播卡「每日登录
    # 领奖励」→ 成长计划窗口「每日登录奖励」立即领取（每日 100 智点）。
    "WPSLINGXI",
)

# 薅羊毛「领取/签到成败核验」动作（非 optional 终验）
WOOL_CLAIM_VERIFY_ACTIONS: Tuple[str, ...] = (
    "wool_verify_log",
    "wait_for_log",
    "qoder_verify_claim",
    "codearts_claim_daily",
    "astudio_claim_daily",
    "dumate_claim_daily",
    "lingxi_claim_daily",
    "wpslingxi_claim_daily",
    "scnet_claim_daily",
    "raccoon_claim_daily",
    "doubaowork_claim_daily",
    "wait_template",
)

# 允许作为薅羊毛最后一步收尾的动作（含「打开即关闭」收尾）
WOOL_TERMINAL_VERIFY_ACTIONS: Tuple[str, ...] = (
    *WOOL_CLAIM_VERIFY_ACTIONS,
    "wool_open_close_app",
)


def wool_required_verify_indices(cfg: Any, flow_key: str) -> List[int]:
    """返回薅羊毛流程必须真实通过（不可 optional 跳过）的结束判定步骤下标。

    非薅羊毛流程返回空列表。若某羊毛流程缺少合格的结束判定（例如最后一步不是
    终验动作、或标记了 optional_if_missing=true、或以 wool_open_close_app 收尾却
    缺少前置领取核验步），返回空列表，由校验器与运行期守卫共同拦截。
    """
    key = str(flow_key or "").strip().upper()
    if key not in WOOL_FLOW_KEYS or not isinstance(cfg, dict):
        return []
    steps = cfg.get("steps")
    if not isinstance(steps, list) or not steps:
        return []
    last_idx = len(steps) - 1
    last_step = steps[last_idx]
    if not isinstance(last_step, dict):
        return []
    last_action = str(last_step.get("action", "click_template")).strip()
    if bool(last_step.get("optional_if_missing", False)):
        return []
    if last_action not in WOOL_TERMINAL_VERIFY_ACTIONS:
        return []
    if last_action == "wool_open_close_app":
        claim_indices = [
            idx
            for idx, s in enumerate(steps[:last_idx])
            if isinstance(s, dict)
            and not bool(s.get("optional_if_missing", False))
            and str(s.get("action", "click_template")).strip() in WOOL_CLAIM_VERIFY_ACTIONS
        ]
        if not claim_indices:
            return []
        return [claim_indices[-1], last_idx]
    return [last_idx]

# 数值型字段：值必须能转成数字，且不能为负（毫秒级误写会变成"永远等不到"）
NUMERIC_FIELDS: Tuple[str, ...] = (
    "timeout_sec",
    "confirm_timeout_sec",
    "post_delay_sec",
    "search_interval_sec",
    "clicks",
    "max_attempts",
    "presses",
    "press_interval_sec",
    "verify_timeout_sec",
    "max_rounds",
    "max_buy_rounds",
)

# 必须是 ≥1 整数的字段（clicks 不在其中：wait_template/click_template 允许写
# clicks=0 表示"只等不点"，仓库里 XM/CJ 的确认步就是这么写的）
POSITIVE_INT_FIELDS: Tuple[str, ...] = (
    "max_attempts",
    "presses",
    "max_rounds",
    "max_buy_rounds",
)

LEVEL_ERROR = "error"
LEVEL_WARNING = "warning"


@dataclass(frozen=True)
class FlowConfigIssue:
    """一条校验结论。

    step_no=0 表示流程级问题；message 是给人看的中文句子（带字段名与期望值），
    直接进日志和流程失败说明，不需要调用方再拼。
    """

    level: str
    flow_key: str
    step_no: int
    step_name: str
    message: str

    def __str__(self) -> str:
        where = f"步骤{self.step_no}「{self.step_name}」" if self.step_no else "流程"
        return f"{where}: {self.message}"


def errors(issues: List[FlowConfigIssue]) -> List[FlowConfigIssue]:
    """从结论清单里挑出阻断项。"""
    return [i for i in issues if i.level == LEVEL_ERROR]


def warnings(issues: List[FlowConfigIssue]) -> List[FlowConfigIssue]:
    """从结论清单里挑出警告项。"""
    return [i for i in issues if i.level == LEVEL_WARNING]


def format_issues(issues: List[FlowConfigIssue], limit: int = 0) -> str:
    """把结论拼成单行说明（limit>0 时只取前 limit 条并注明总数）。"""
    if not issues:
        return ""
    shown = issues if limit <= 0 else issues[:limit]
    text = "；".join(str(i) for i in shown)
    if limit > 0 and len(issues) > limit:
        text += f"；…（共 {len(issues)} 项，完整清单见日志）"
    return text


# ── 小工具 ────────────────────────────────────────────────────────────────

def _as_number(value: Any) -> Optional[float]:
    """把配置值转成 float；bool / 字符串 / None 转不了就返回 None。

    bool 显式排除：JSON 里把 `timeout_sec` 写成 true 是典型笔误，按 1 处理会
    悄悄变成"1 秒超时"，不如报错。
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def _is_positive_int(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return value >= 1
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip()) >= 1
    return False


def _iter_template_values(step: Dict[str, Any]):
    """遍历步骤里所有模板字段，产出 (字段路径, 模板路径)。

    递归进 items[] / shop_groups[].items[] / youli：`zzz_shop_buy` 的模板深两层
    （shop_groups[i].items[j].template），只查一层会把"永远匹配不上"的采购项
    漏过去；`youli` 是 `nshm_daily` 的游历子步骤，`marker_templates` 就写在它
    下面，不递归等于没登记这两个字段。深度上限 3 只是防配置自引用造成无限递归。
    """

    def walk(node: Dict[str, Any], prefix: str, depth: int):
        if depth > 3:
            return
        for key in TEMPLATE_KEYS:
            if key not in node:
                continue
            value = node.get(key)
            values = value if isinstance(value, list) else [value]
            for path in values:
                if isinstance(path, str) and path.strip():
                    yield prefix + key, path
        for nested in ("items", "shop_groups"):
            seq = node.get(nested)
            if not isinstance(seq, list):
                continue
            for index, item in enumerate(seq):
                if isinstance(item, dict):
                    yield from walk(item, f"{prefix}{nested}[{index}].", depth + 1)
        # 嵌套子步骤（单个 dict，不是列表）
        for nested in ("youli",):
            sub = node.get(nested)
            if isinstance(sub, dict):
                yield from walk(sub, f"{prefix}{nested}.", depth + 1)

    yield from walk(step, "", 0)


def _default_path_exists(path: str, base_dir: str) -> bool:
    """模板/配置里写的路径是否存在（相对路径按项目根锚定，与 _normalize_flow_paths 同口径）。"""
    candidates = [path]
    if "\\" in path:
        candidates.append(path.replace("\\", os.sep))
    for cand in candidates:
        full = cand if os.path.isabs(cand) else os.path.join(base_dir, cand)
        if os.path.exists(full):
            return True
    return False


def _known_key_aliases() -> Dict[str, int]:
    """取 press_key 的键名别名表；取不到返回空表（此时只校验"单字符字母数字"）。

    延迟导入：本模块要在套件里被单独导入，不该因为 win32/pyautogui 缺失而失败。
    """
    try:
        from .flow_primitives import SCANCODE_VK_ALIASES

        return dict(SCANCODE_VK_ALIASES)
    except Exception:  # noqa: BLE001 - 导入环境不全时退化为形状校验
        return {}


def _key_configuration_ok(key: str, aliases: Dict[str, int]) -> bool:
    """press_key 的 key 能否被 _scancode_vk 映射（映射不了会抛 ValueError）。

    别名表取不到时（导入环境不全）只要求非空 —— 宁可漏报也不能把正常配置拦死。
    """
    text = str(key or "").strip().lower()
    if not text:
        return False
    if not aliases:
        return True
    if text in aliases:
        return True
    return len(text) == 1 and text.isalnum()


def _fraction_box_ok(value: Any) -> bool:
    """4 个 0~1 的比例数（区域框 band/region/detect_region）。"""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return False
    parsed = [_as_number(v) for v in value]
    if any(p is None for p in parsed):
        return False
    return all(0.0 <= float(p) <= 1.0 for p in parsed)


def _validate_overlay_guard(  # noqa: C901
    add: Callable[[str, int, str, str], None],
    guard: Any,
    *,
    step_no: int,
    display: str,
    exists: Callable[[str], bool],
    aliases: Dict[str, int],
    check_templates: bool,
) -> None:
    """校验遮罩兜底配置（一组 dict，或多组列表；流程级 / 步骤级共用）。

    这类配置的失效方式全是**静默**的：识别条件写空、动作类型拼错、关闭模板路径
    不存在，运行期最多一行 warning，然后照常走到「步骤未匹配」再报失败——事后只能
    从失败帧猜。2026-12-23 TRAE 年度报告卡片（#1011）就是弹窗压根没进该流程的判据
    （texts 只列了双12/会员促销文案），三次重试全打在「用户面板没展开」的空页面上。
    """
    groups = guard if isinstance(guard, (list, tuple)) else [guard]
    multi = isinstance(guard, (list, tuple))
    if not groups:
        add(
            LEVEL_ERROR,
            step_no,
            display,
            "overlay_guard 是空列表，等于没配（遮罩永不兜底），删掉该键或用 null 表达「不启用」",
        )
        return
    for index, one in enumerate(groups):
        label = f"overlay_guard[{index}]" if multi else "overlay_guard"
        if not isinstance(one, dict):
            add(
                LEVEL_ERROR,
                step_no,
                display,
                f"{label} 必须是对象，实际是 {type(one).__name__}",
            )
            continue
        texts = one.get("texts")
        raw_texts = texts if isinstance(texts, (list, tuple)) else [texts]
        text_list = [str(t or "").strip() for t in raw_texts]
        text_list = [t for t in text_list if t]
        detect = str(one.get("detect_template") or "").strip()
        if not text_list and not detect:
            add(
                LEVEL_ERROR,
                step_no,
                display,
                f"{label} 既没有 texts 也没有 detect_template，运行期识别不到任何遮罩（静默失效）",
            )
        if detect and check_templates and not exists(detect):
            add(
                LEVEL_ERROR,
                step_no,
                display,
                f"{label}.detect_template 指向的模板不存在: {detect}",
            )
        if one.get("require") is not None and not _is_positive_int(one.get("require")):
            add(
                LEVEL_ERROR,
                step_no,
                display,
                f"{label}.require={one.get('require')!r} 必须是 ≥1 的整数（遮罩特征命中阈值）",
            )
        for box_key in ("band", "detect_region"):
            if one.get(box_key) is not None and not _fraction_box_ok(one.get(box_key)):
                add(
                    LEVEL_ERROR,
                    step_no,
                    display,
                    f"{label}.{box_key}={one.get(box_key)!r} 必须是 4 个 0~1 的比例数 (x0,y0,x1,y1)",
                )
        actions = one.get("actions")
        if actions is None:
            continue  # 缺省动作由执行器兜底成「按 ESC」
        if not isinstance(actions, list) or not actions:
            add(
                LEVEL_ERROR,
                step_no,
                display,
                f"{label}.actions 必须是非空列表（要「只按 ESC」请显式写 [{{\"type\": \"key\", \"key\": \"escape\"}}]）",
            )
            continue
        for a_index, action in enumerate(actions):
            alabel = f"{label}.actions[{a_index}]"
            if not isinstance(action, dict):
                add(
                    LEVEL_ERROR,
                    step_no,
                    display,
                    f"{alabel} 必须是对象，实际是 {type(action).__name__}",
                )
                continue
            kind = str(action.get("type") or "key").strip().lower()
            if kind not in OVERLAY_ACTION_TYPES:
                add(
                    LEVEL_ERROR,
                    step_no,
                    display,
                    f"{alabel}.type={action.get('type')!r} 不认识（运行期只告警不执行）；"
                    f"可用：{', '.join(OVERLAY_ACTION_TYPES)}",
                )
                continue
            if kind == "template":
                path = str(action.get("template") or "").strip()
                if not path:
                    add(LEVEL_ERROR, step_no, display, f"{alabel} 缺 template（关闭图标路径）")
                elif check_templates and not exists(path):
                    add(
                        LEVEL_ERROR,
                        step_no,
                        display,
                        f"{alabel}.template 指向的模板不存在: {path}",
                    )
                if action.get("region") is not None and not _fraction_box_ok(action.get("region")):
                    add(
                        LEVEL_ERROR,
                        step_no,
                        display,
                        f"{alabel}.region={action.get('region')!r} 必须是 4 个 0~1 的比例数",
                    )
            elif kind == "click_frac":
                for axis in ("x", "y"):
                    value = _as_number(action.get(axis))
                    if value is None or not 0.0 <= value <= 1.0:
                        add(
                            LEVEL_ERROR,
                            step_no,
                            display,
                            f"{alabel}.{axis}={action.get(axis)!r} 必须是 0~1 的窗口比例",
                        )
            elif kind == "key":
                if not _key_configuration_ok(action.get("key") or "escape", aliases):
                    add(
                        LEVEL_ERROR,
                        step_no,
                        display,
                        f"{alabel}.key={action.get('key')!r} 无法映射成虚拟键码",
                    )


# ── 主校验入口 ────────────────────────────────────────────────────────────
def validate_flow_config(  # noqa: C901
    cfg: Any,
    flow_key: str = "",
    *,
    base_dir: Optional[str] = None,
    path_exists: Optional[Callable[[str], bool]] = None,
    check_templates: bool = True,
) -> List[FlowConfigIssue]:
    """校验单个流程配置，返回结论清单（不抛异常、不改入参）。

    契约：
    - error 级 = 现在不拦就一定会在运行期出事或静默错判（拒绝执行）；
      warning 级 = 能跑但语义大概率不是配置者想要的（只记日志）。
    - `path_exists` / `base_dir` 供套件注入（合成配置、临时模板目录）；
      默认按项目根 + 真实文件系统判断。
    - `check_templates=False` 用于只关心结构与字段名的调用方（如快速自检）。

    失败模式：入参不是 dict、steps 不是 list 等结构性错误都以 error 返回，
    本函数自身不抛异常（校验器崩掉会把正常流程也拦死，得不偿失）。
    """
    issues: List[FlowConfigIssue] = []
    root = str(base_dir or BASE_DIR)
    exists = path_exists or (lambda p: _default_path_exists(p, root))
    aliases = _known_key_aliases()

    def add(level: str, step_no: int, step_name: str, message: str) -> None:
        issues.append(
            FlowConfigIssue(
                level=level,
                flow_key=flow_key,
                step_no=step_no,
                step_name=step_name,
                message=message,
            )
        )

    if not isinstance(cfg, dict):
        add(LEVEL_ERROR, 0, "", f"流程配置必须是对象，实际是 {type(cfg).__name__}")
        return issues

    steps = cfg.get("steps")
    if not isinstance(steps, list) or not steps:
        add(LEVEL_ERROR, 0, "", "steps 缺失或为空列表（流程没有任何步骤）")
        return issues

    if not cfg.get("window_title_keywords") and not cfg.get("window_process_names"):
        add(
            LEVEL_WARNING,
            0,
            "",
            "window_title_keywords 与 window_process_names 都为空，窗口等待没有过滤条件",
        )

    # 流程级遮罩兜底（步骤级可在下面覆盖）：允许一组或多组
    if cfg.get("overlay_guard") is not None:
        _validate_overlay_guard(
            add,
            cfg.get("overlay_guard"),
            step_no=0,
            display="",
            exists=exists,
            aliases=aliases,
            check_templates=check_templates,
        )

    seen_names: Dict[str, int] = {}
    for index, step in enumerate(steps):
        step_no = index + 1
        if not isinstance(step, dict):
            add(LEVEL_ERROR, step_no, "", f"步骤必须是对象，实际是 {type(step).__name__}")
            continue

        name = str(step.get("name") or "").strip()
        display = name or f"step{step_no}"
        if not name:
            add(
                LEVEL_WARNING,
                step_no,
                display,
                "步骤没有 name，日志/失败取证只能用 stepN 指代，"
                "since_step / stop_after_step 也无法引用它",
            )
        elif name in seen_names:
            add(
                LEVEL_ERROR,
                step_no,
                display,
                f"步骤名与步骤{seen_names[name]}重复；steps_hit / since_step / "
                "stop_after_step 都按名字定位，重名会串到错误的步骤",
            )
        else:
            seen_names[name] = step_no

        # ── action 白名单 ──────────────────────────────────────────────
        raw_action = step.get("action", "click_template")
        action = str(raw_action).strip() if isinstance(raw_action, str) else ""
        if action not in SUPPORTED_ACTIONS:
            add(
                LEVEL_ERROR,
                step_no,
                display,
                f"未知 action {raw_action!r}（拼写错误会被当成无动作步骤："
                "配了模板就静默匹配-不点击报成功，没配模板则耗满超时）；"
                f"可用：{', '.join(SUPPORTED_ACTIONS)}",
            )
            # action 不认识时后续按动作区分的规则都不适用，只继续查模板存在性
            if check_templates:
                for key_label, path in _iter_template_values(step):
                    if not exists(path):
                        add(
                            LEVEL_ERROR,
                            step_no,
                            display,
                            f"{key_label} 指向的模板文件不存在: {path}",
                        )
            continue

        # ── 定位入口 / 关键必填字段 ────────────────────────────────────
        if action in LOCATOR_REQUIRED_ACTIONS:
            template = str(step.get("template") or "").strip()
            target_text = step.get("target_text")
            texts = target_text if isinstance(target_text, list) else [target_text]
            has_text = any(str(t or "").strip() for t in texts)
            if not template and not has_text:
                add(
                    LEVEL_ERROR,
                    step_no,
                    display,
                    f"{action} 同时缺 template 与 target_text，没有任何定位入口"
                    "（运行期只能耗满超时后报未匹配）",
                )

        if action in PROCESS_REQUIRED_ACTIONS and not str(step.get("process_name") or "").strip():
            add(
                LEVEL_ERROR,
                step_no,
                display,
                "wait_process 缺 process_name，永远等不到目标进程",
            )

        if action == "click_fixed":
            for axis in ("x_frac", "y_frac"):
                value = _as_number(step.get(axis))
                if value is None:
                    add(
                        LEVEL_ERROR,
                        step_no,
                        display,
                        f"click_fixed 缺 {axis} 或不是数字（实际 {step.get(axis)!r}）",
                    )
                elif not 0.0 <= value <= 1.0:
                    add(
                        LEVEL_ERROR,
                        step_no,
                        display,
                        f"click_fixed 的 {axis}={value} 越界，必须是 0~1 的窗口比例",
                    )

        if action in LOG_SOURCE_ACTIONS:
            source = str(step.get("source") or "").strip().upper()
            if source not in LOG_VERIFY_SOURCES:
                add(
                    LEVEL_ERROR,
                    step_no,
                    display,
                    f"{action} 的 source={step.get('source')!r} 不被日志核验支持；"
                    f"可用：{', '.join(LOG_VERIFY_SOURCES)}",
                )
            # pattern 可选：没配就按 source 走各自的领取证据核验
            # （wool_claim_logs.verify 的既有分支）；配了就必须是合法正则，
            # 否则运行期只会得到「日志等待正则无效」。
            pattern = str(step.get("pattern") or "")
            if pattern.strip():
                try:
                    re.compile(pattern)
                except re.error as exc:
                    add(
                        LEVEL_ERROR,
                        step_no,
                        display,
                        f"wait_for_log 的 pattern 不是合法正则: {exc}",
                    )

        if action == "press_key" and not _key_configuration_ok(step.get("key") or "escape", aliases):
            add(
                LEVEL_ERROR,
                step_no,
                display,
                f"press_key 的 key={step.get('key')!r} 无法映射成虚拟键码"
                "（_scancode_vk 会抛 ValueError 打断流程）",
            )

        # ── 枚举字段 ───────────────────────────────────────────────────
        if "confirm_type" in step:
            confirm_type = step.get("confirm_type")
            if str(confirm_type or "").strip().lower() not in CONFIRM_TYPES:
                add(
                    LEVEL_ERROR,
                    step_no,
                    display,
                    f"confirm_type={confirm_type!r} 不认识，execute_confirm_strategy "
                    f"会静默降级成「无确认」；可用：{', '.join(CONFIRM_TYPES)}",
                )

        if "on_fail" in step:
            on_fail = str(step.get("on_fail") or "").strip().lower()
            if on_fail not in ON_FAIL_VALUES:
                add(
                    LEVEL_ERROR,
                    step_no,
                    display,
                    f"on_fail={step.get('on_fail')!r} 不认识（实际按 retry_step 处理）；"
                    f"可用：{', '.join(ON_FAIL_VALUES)}",
                )

        if "search_scope" in step:
            scope = str(step.get("search_scope") or "").strip().lower()
            if scope not in SEARCH_SCOPES:
                add(
                    LEVEL_ERROR,
                    step_no,
                    display,
                    f"search_scope={step.get('search_scope')!r} 不认识（实际按 window 处理）；"
                    f"可用：{', '.join(SEARCH_SCOPES)}",
                )

        # ── 数值与比例字段 ─────────────────────────────────────────────
        for field in NUMERIC_FIELDS:
            if field not in step:
                continue
            if field in POSITIVE_INT_FIELDS:
                if not _is_positive_int(step.get(field)):
                    add(
                        LEVEL_ERROR,
                        step_no,
                        display,
                        f"{field}={step.get(field)!r} 必须是 ≥1 的整数",
                    )
                continue
            value = _as_number(step.get(field))
            if value is None:
                add(
                    LEVEL_ERROR,
                    step_no,
                    display,
                    f"{field}={step.get(field)!r} 不是数字",
                )
            elif value < 0:
                add(
                    LEVEL_ERROR,
                    step_no,
                    display,
                    f"{field}={value} 为负数",
                )

        for field, value in step.items():
            if not str(field).endswith("_frac"):
                continue
            if field in ("x_frac", "y_frac"):
                continue  # click_fixed 已单独校验
            if isinstance(value, dict):
                continue  # item_grid_frac 这类结构化比例框，由各自模块解释
            if isinstance(value, (list, tuple)):
                parsed = [_as_number(v) for v in value]
                if len(parsed) not in (2, 4) or any(p is None for p in parsed):
                    add(
                        LEVEL_ERROR,
                        step_no,
                        display,
                        f"{field}={value!r} 必须是 2 个（点）或 4 个（框）数字",
                    )
                    continue
                out_of_range = [p for p in parsed if not 0.0 <= float(p) <= 1.0]
                if out_of_range:
                    add(
                        LEVEL_ERROR,
                        step_no,
                        display,
                        f"{field}={value!r} 含越界比例（必须是 0~1）",
                    )
            elif value is not None and not isinstance(value, bool):
                parsed = _as_number(value)
                if parsed is None or not 0.0 <= parsed <= 1.0:
                    add(
                        LEVEL_ERROR,
                        step_no,
                        display,
                        f"{field}={value!r} 必须是 0~1 的窗口比例",
                    )

        # ── 模板文件存在性 ─────────────────────────────────────────────
        if check_templates:
            for key_label, path in _iter_template_values(step):
                if not exists(path):
                    add(
                        LEVEL_ERROR,
                        step_no,
                        display,
                        f"{key_label} 指向的模板文件不存在: {path}",
                    )

        # 步骤级遮罩兜底（覆盖流程级）
        if step.get("overlay_guard") is not None:
            _validate_overlay_guard(
                add,
                step.get("overlay_guard"),
                step_no=step_no,
                display=display,
                exists=exists,
                aliases=aliases,
                check_templates=check_templates,
            )

        # ── 嵌套清单结构 ───────────────────────────────────────────────
        for nested in ("items", "shop_groups"):
            if nested not in step:
                continue
            value = step.get(nested)
            if not isinstance(value, list):
                add(
                    LEVEL_ERROR,
                    step_no,
                    display,
                    f"{nested} 必须是列表，实际是 {type(value).__name__}",
                )
                continue
            for item_index, item in enumerate(value):
                if not isinstance(item, dict):
                    add(
                        LEVEL_ERROR,
                        step_no,
                        display,
                        f"{nested}[{item_index}] 必须是对象，实际是 {type(item).__name__}",
                    )

    # ── 跨步骤引用（名字定位的隐式依赖）──────────────────────────────
    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            continue
        step_no = index + 1
        display = str(step.get("name") or "").strip() or f"step{step_no}"
        for field in ("since_step", "require_step_hit"):
            ref = str(step.get(field) or "").strip()
            if ref and ref not in seen_names:
                add(
                    LEVEL_ERROR,
                    step_no,
                    display,
                    f"{field}={ref!r} 在本流程里找不到同名步骤（名字必须逐字一致）",
                )

    # ── 薅羊毛强制结束成败判定（2026-12-13）────────────────────────────
    # 防止任何薅羊毛流程最后一步写成 optional / 未核验点击 / 仅关闭进程，导致
    # 没领到也静默报「流程执行成功」（假成功）。
    upper_key = str(flow_key or "").strip().upper()
    if upper_key in WOOL_FLOW_KEYS:
        last_idx = len(steps) - 1
        last_step = steps[last_idx]
        if isinstance(last_step, dict):
            last_name = str(last_step.get("name") or "").strip() or f"step{last_idx + 1}"
            last_action = str(last_step.get("action", "click_template")).strip()
            if bool(last_step.get("optional_if_missing", False)):
                add(
                    LEVEL_ERROR,
                    last_idx + 1,
                    last_name,
                    "薅羊毛流程结束判定步骤不允许设为 optional_if_missing=true（必须强制核验成败）",
                )
            elif last_action not in WOOL_TERMINAL_VERIFY_ACTIONS:
                add(
                    LEVEL_ERROR,
                    last_idx + 1,
                    last_name,
                    f"薅羊毛流程最后一步动作 {last_action!r} 不能作为强制结束成败判定"
                    f"（允许：{', '.join(WOOL_TERMINAL_VERIFY_ACTIONS)}）",
                )
            elif last_action == "wool_open_close_app":
                has_claim_verify = any(
                    isinstance(s, dict)
                    and not bool(s.get("optional_if_missing", False))
                    and str(s.get("action", "click_template")).strip() in WOOL_CLAIM_VERIFY_ACTIONS
                    for s in steps[:last_idx]
                )
                if not has_claim_verify:
                    add(
                        LEVEL_ERROR,
                        last_idx + 1,
                        last_name,
                        "薅羊毛流程以 wool_open_close_app 收尾时，前面必须有非 optional 的领取/签到核验步骤",
                    )

    return issues


def validate_flow_config_file(
    all_cfg: Any,
    *,
    base_dir: Optional[str] = None,
    path_exists: Optional[Callable[[str], bool]] = None,
    check_templates: bool = True,
) -> Dict[str, List[FlowConfigIssue]]:
    """校验整份 flow_configs.json（顶层是 {flow_key: 流程配置}）。

    返回 {flow_key: 结论清单}，只包含有结论的流程。供自检工具/GUI 一次查全；
    执行期仍走 per-flow 的 `validate_flow_config`（run_flow 只关心当前流程）。
    """
    result: Dict[str, List[FlowConfigIssue]] = {}
    if not isinstance(all_cfg, dict):
        result[""] = [FlowConfigIssue(LEVEL_ERROR, "", 0, "", "配置文件顶层必须是对象")]
        return result
    for flow_key, cfg in all_cfg.items():
        issues = validate_flow_config(
            cfg,
            str(flow_key),
            base_dir=base_dir,
            path_exists=path_exists,
            check_templates=check_templates,
        )
        if issues:
            result[str(flow_key)] = issues
    return result
