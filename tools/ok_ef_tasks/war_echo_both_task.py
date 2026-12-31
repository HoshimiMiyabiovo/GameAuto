# -*- coding: utf-8 -*-
"""战争回响三档（普通+困难+残酷）——ok_tasks 自定义任务，升级免疫。

为什么有这个任务：
- 上游内置「战争回响」(WarEchoTask) 每关只打困难一次（第二颗星判定已通关
  即跳过），而战争回响的 1 星（普通）/2 星（困难）/3 星（残酷）首通奖励
  分开发放——按用户口径（2026-12-12 两档，2026-12-15 补残酷=3 星），
  每关三档各打一次才能拿满。
- 本任务继承上游 WarEchoTask，复用其入口导航（F7/OCR 点活动/前往）、
  按位置遍历轮换关、触碰开战（缓步 W）、自动战斗、结算处理全链，
  仅覆盖「关卡×难度遍历」「跳过判定」「结算后星级复核」「结果标记」四层。

判据校准（2026-12-12 两档实机 / 2026-12-15 截图补第三档）：
- 上游 15 项判据 13 项直接命中；星2 采样框压星偏左但重叠可用（find_color
  占比 >0.8）；奖牌兜底判定偏移失效但方向安全（星判定已兜底，不影响）。
- 星1（普通通关）中心实测 ≈ (0.1286, 0.1631)；星2（困难通关）≈ (0.1581, 0.1631)。
  本任务用居中 10px 采样框重新标定，不再用上游偏左的星2框。
- 星3（残酷通关）中心实测 ≈ (0.1855, 0.1645)@1919x1079，采样框取 10px 居中
  (0.1834, 0.1585)-(0.1886, 0.1677)；空心时框内白色占比 0，实心星填充后显著命中。
- 普通项点击优先 OCR 在难度列表区找「普通」直接点词（列表位置变化免疫），
  失败回落固定坐标 (0.11, 0.28)。
- 普通选中态验证：普通选中条实测与困难条同 x（左缘 0.0146-0.0271），但高度为整项
  （y 0.213-0.278，2026-12-13 失败截图连通块实测），非按困难窄条推算的位置。
  命中率不达阈值时**诚实失败**（不会盲打错难度），失败截图在 ok-ef screenshots/ 留证。
- 残酷项点击优先 OCR 找「残酷」点词，失败回落 (0.11, 0.41)；选中态验证左侧
  青蓝条 (0.016, 0.400)-(0.026, 0.448)（2026-12-15 截图实测条
  (0.0146,0.3892)-(0.0281,0.456)）。未解锁/确认不了就跳过该档，绝不盲打错难度。

结果与失败口径（2026-12-15）：
- 战斗失败/入口失败时上游可能只结束本档或不再抛错；本任务在全部档位跑完后
  _on_activity_completed() 重新逐关点开详情页复核目标星级必须全部点亮，
  缺任何一档都抛 ActivityBattleError 判失败，不再出现「失败也算成功」。
- run() 末尾在 ok-ef 日志落 WarEchoBothTask:WarEchoResult:SUCCESS/FAIL，
  GameAuto 调度层只认本次运行之后的 SUCCESS 才写 14 天标记；ok-ef 单次任务
  失败时仍会以 0 退出并打 Successfully Executed Task，不能只看进程退出。

使用：
- ok-ef 任务列表手动跑「战争回响三档」；每 14 天轮换后跑一次即可。
- 「打普通难度」「打残酷难度」配置可关；只打困难时两项都关（回退上游行为）。
- 战斗走 ok-ef 内置 auto_battle；onetime 任务运行期间 trigger（月咒轴等）
  不会被调度（TaskExecutor onetime 优先），无需手动禁用月咒轴。
- 与上游「战争回响」任务并存，请勿同时跑（同一活动入口会互相抢页面）。
"""

from src.tasks.onetime.WarEchoTask import ActivityBattleError, WarEchoTask

# ok-ef 启动加载 ok_tasks 时顺带装上登录活动页兜底（周年庆典月卡全屏页，2026-12-30）：
# 包在 GameFlowMixin.is_main 上，本任务与上游 DailyTask 都受益。ok_tasks 裸文件模式走
# sys.path 同级 import，插件模式走同包相对 import；离线单测无此文件时跳过不影响任务。
try:
    from .endfield_login_guard import install_login_guard as _install_login_guard
except ImportError:
    try:
        from endfield_login_guard import install_login_guard as _install_login_guard
    except ImportError:  # 兜底模块未同步/离线测试

        _install_login_guard = None
if _install_login_guard is not None:
    _install_login_guard()

WHITE = dict.fromkeys(("r", "g", "b"), (220, 255))  # 实心星亮色
BLUE = {"r": (0, 75), "g": (160, 255), "b": (175, 255)}  # 难度选中青蓝条

DIFF_LIST_BOX = (0.02, 0.16, 0.22, 0.46)  # 难度列表区域（OCR 找普通/残酷点词）
NORMAL_CLICK_FALLBACK = (0.11, 0.28)  # 普通项中心回落坐标（视觉实测换算）
CRUEL_CLICK_FALLBACK = (0.11, 0.41)  # 残酷项中心回落坐标（2026-12-15 截图换算）
NORMAL_BAR_BOX = (0.0155, 0.216, 0.0262, 0.2748)  # 普通选中条（2026-12-13 实测校准：失败截图
# 20261213_194800_fail_UnknownTask_original.png 全图 BLUE 连通块 = (0.0146,0.213,0.0271,0.2778)，
# 该框像素命中 1.0；旧假设框 (0.017,0.262,0.024,0.299) 只压到条底部（命中 0.475），
# 导致 wait_color 永远失败（#802 系列运行时间过短的根因）。条高为整项高度，非困难条的 0.037 窄条。
HARD_BAR_BOX = (0.017, 0.315, 0.024, 0.352)  # 困难选中条（上游原值，实测 1.0 命中）
CRUEL_BAR_BOX = (0.016, 0.400, 0.026, 0.448)  # 残酷选中条（2026-12-15 截图实测连通块
# (0.0146,0.3892)-(0.0281,0.456)，取内部安全框）
STAR_BOXES = {
    1: (0.1259, 0.1585, 0.1311, 0.1677),  # 星1 中心实测 (244,176)@1898x1079
    2: (0.1554, 0.1585, 0.1607, 0.1677),  # 星2 中心实测 (300,176)
    3: (0.1834, 0.1585, 0.1886, 0.1677),  # 星3 中心实测 ≈(357,178)@1919x1079
}
TIER_STAR = {"normal": 1, "hard": 2, "cruel": 3}
RESULT_PREFIX = "WarEchoBothTask:WarEchoResult:"


class WarEchoBothTask(WarEchoTask):
    """每关普通/困难/残酷各打一次的战争回响任务。

    类名沿用 WarEchoBothTask：GameAuto 调度层用 `-t WarEchoBothTask -e` 点名，
    改名会打断跨仓库契约。
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "战争回响三档"
        self.description = (
            "每关普通/困难/残酷各打一次（1星/2星/3星首通奖励分开拿），已达成星级的档自动跳过。"
            "「打普通难度」「打残酷难度」可关；每14天轮换后跑一次；与上游「战争回响」勿同时跑。"
        )
        self.stage_skip_checks = [self._is_tier_cleared]
        self.default_config.update({"打普通难度": True, "打残酷难度": True})
        self.config_description["打普通难度"] = (
            "每关先打普通（1星首通奖励）再打困难（2星首通奖励）；"
            "关闭后只打困难/残酷（回退上游行为）。若实机发现打困难也点亮第1颗星"
            "（高难度自动达成低星级），可关闭此项避免普通档被误跳过。"
        )
        self.config_description["打残酷难度"] = (
            "困难之后打残酷（3星首通奖励）；残酷未解锁或选不中时自动跳过该档。"
            "关闭后不打残酷。"
        )
        self._skipped_tiers = set()

    def run(self):
        self._skipped_tiers = set()
        ok = super().run()
        self.log_info(RESULT_PREFIX + ("SUCCESS" if ok else "FAIL"))
        return ok

    def _activity_stages(self):  # 关卡×难度两层遍历，难度递增（普通→困难→残酷）
        tiers = []
        if bool(self.config.get("打普通难度", True)):
            tiers.append("normal")
        tiers.append("hard")
        if bool(self.config.get("打残酷难度", True)):
            tiers.append("cruel")
        return [(index, tier) for index in (1, 2, 3) for tier in tiers]

    def _select_stage_for_battle(self, stage):  # stage=(关卡位置, 难度)
        index, tier = stage
        if not self._select_stage(index):
            raise ActivityBattleError("未能进入关卡详情")
        if tier == "hard":
            self._select_hard_difficulty()
        elif tier == "cruel":
            if not self._select_cruel_difficulty():
                self._skipped_tiers.add(stage)
                return False  # 未解锁/选不中：跳过该档，继续后续关卡
        else:
            self._select_normal_difficulty()
        return True

    def _is_tier_cleared(self, stage):  # 对应难度星级已点亮则跳过该档
        _, tier = stage
        star = TIER_STAR[tier]
        return self.find_color(WHITE, self.box_of_screen(*STAR_BOXES[star]))

    def _select_normal_difficulty(self):  # 选普通并确认选中态
        clicked = self.wait_click_ocr(
            match="普通", box=self.box_of_screen(*DIFF_LIST_BOX),
            time_out=5, raise_if_not_found=False,
        )
        if not clicked:  # OCR 未命中（遮挡/布局变化）时按实测中心回落一次
            self.click_relative(*NORMAL_CLICK_FALLBACK)
        if not self.wait_color(
            BLUE, self.box_of_screen(*NORMAL_BAR_BOX),
            time_out=5, raise_if_not_found=False,
        ):  # 选中条样式与假设不符时诚实失败，绝不盲打错难度
            raise ActivityBattleError("未能确认普通难度已选中（选中条未出现）")

    def _select_cruel_difficulty(self):  # 选残酷并确认选中态；不可选返回 False 跳过
        clicked = self.wait_click_ocr(
            match="残酷", box=self.box_of_screen(*DIFF_LIST_BOX),
            time_out=5, raise_if_not_found=False,
        )
        if not clicked:
            self.click_relative(*CRUEL_CLICK_FALLBACK)
        if not self.wait_color(
            BLUE, self.box_of_screen(*CRUEL_BAR_BOX),
            time_out=5, raise_if_not_found=False,
        ):
            self.log_info("残酷档不可选（未解锁/未确认选中），跳过该档")
            return False
        return True

    def _on_activity_completed(self):  # 全部档位跑完后逐关复核星级必须全部点亮
        missing = []
        checked_stage = None
        stage_ready = False
        for stage in self._activity_stages():
            index, tier = stage
            if stage in self._skipped_tiers:
                continue
            if index != checked_stage:
                stage_ready = bool(self._select_stage(index))
                checked_stage = index
            if not stage_ready:
                missing.append("关卡%d(无法进入详情)" % index)
                continue
            if not self._is_tier_cleared(stage):
                missing.append("关卡%d-%s" % (index, tier))
        if missing:
            raise ActivityBattleError("结算后仍未点亮目标星级: " + "、".join(missing))
        self.log_info("本轮战争回响目标档位已全部点亮", notify=True)
