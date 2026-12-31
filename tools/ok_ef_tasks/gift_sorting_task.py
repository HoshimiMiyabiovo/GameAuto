# -*- coding: utf-8 -*-
"""分拣吧！管礼员——ok-ef 独立自定义任务（升级免疫）。

2026-12-31 实机通关初级模式后按实机画面全面纠偏（此前「从右往左 / 0.44 判定线」的
标定是错的，旧版一局按不出正确键）：
- 礼盒实际**从左往右**走；盒心进入右侧黄色分拣区才按（投递窗口默认 0.585W~0.672W）。
  按早/按晚/漏按都扣爱心，3 颗心扣完提前「通关失败」，撑到 120s 计时结束才「通关成功」。
- 三行收货口（图例 J/K/L 行，默认键 J/K/L）会在一局内**换位**（Combo 满进入 COMBO TIME
  时实测换过一次；整局多次换位），所以「颜色→按键」不能写死：每帧读右侧三行图例图标
  （read_legend_mapping），换位动画期间先把映射置空、连续稳定 LEGEND_MIN_FRAMES 帧才采用。
  违禁品回收站在最下方（空格键），不参与换位。
- COMBO TIME 会出现一列**炫彩礼盒**（白/蓝紫渐变、带放射光）：主差分掩码会被放射光连成
  一整块（实测宽 394px，超过 MAX_W_RATIO 被整块丢弃，一串盒子全漏检）。新增冷色盒体
  二次检测（detect_cool_gifts：蓝通道高的白/蓝紫盒体，放射光/黄底都是暖色不会入掩码），
  detect_all_gifts 合并主检测与二次检测（同位置不重复）。炫彩礼盒可投任一普通口，未知色
  也按顶行普通口处理（不再回落空格——那会把炫彩送进回收站扣心）。
- COMBO TIME 期间灰带+黄带双锚点会失效（背景换成庆典图），旧逻辑把「锚点消失 2s」当回合
  结束直接退出。现在锚点只用于**启动判定**（找不到时也可由图例可读/已检出礼盒触发开始），
  回合结束只认**结算页**：detect_result_screen 用内嵌 base64 模板匹配底部按钮
  （「下一关」=通关成功，「重新开始」=通关失败）；结果标记只在结算页=通关成功时落 SUCCESS。
- 结算失败/超时/未检测到结算页都落 FAIL；「轮到结束却一直等不到结算页」由最长运行兜底。

实现（不依赖 OCR，逐帧纯像素）：
- 礼盒检测 detect_gifts（主差分）+ detect_cool_gifts（冷色盒体）+ detect_all_gifts；
- 颜色分类 classify_gift（红/绿/白/违禁品粉色毒蘑菇/暗色/未知）；
- 图例映射 read_legend_mapping + 稳定器 LegendTracker；追踪 SortingTracker（礼盒向右走，
  进入投递窗口时按一次，key_resolver 返回 None 时本帧不按、留在窗口内下一帧重试；
  越过窗口未按记 too_late 不补按；位置最近邻续轨，不因颜色识别抖动拆轨重复按）；
- 失焦保护（2026-12-30/31 实机事故）：以 GetForegroundWindow() 为准判断「游戏窗口家族」
  （Endfield 主窗口 / owner 链根=主窗口的 UIPlatform / 同目录 platform 进程窗口），失焦时
  优先切回可见的游戏自有网页窗口（不隐藏、不盲点网页），UIPlatform 在前台时用桌面抓屏取帧、
  直接向前台发键（绕过 ok-ef 只认主窗口的 EfInteraction），前台不是游戏窗口绝不发键。
- 结果标记：GiftSortingTask:GiftSortingResult:SUCCESS/FAIL（调度层/人工复核用）。

使用：手动进入「分拣吧！管礼员」并开始对局后，在 ok-ef 任务列表单独运行本任务；任务不会
自动进活动。支持**初级（颜色规则）**与**中级（地区规则）**：分拣模式默认「自动」——按
右上三行图例图标自动区分（颜色模式=绿/红/白几何图标；地区模式=兔耳/兽头/树冠徽标）。
地区模式下礼盒按正面徽标分拣：兔耳=谷地、兽头=武陵、树冠=白垩洲，粉色蘑菇/尖刺球=
违禁品（回收站空格）；炫彩礼盒/徽标读不出按顶行普通口。高级（形状）/无尽/联机未接入。

几何比例按 1920x1080 实机截图实测，按帧宽高归一化，16:9 其它分辨率自动缩放。
"""


import base64
import contextlib
import os
import time

import cv2
import numpy as np
from ok import Logger, TaskDisabledException

from src.tasks.mixin.common import Common

logger = Logger.get_logger(__name__)

RESULT_PREFIX = "GiftSortingTask:GiftSortingResult:"


# ── 实机几何标定（2026-12-31 实机复测；比例按 1920x1080 测得）────────────────
# 礼盒：bbox y≈0.50h~0.58h、宽≈0.045W；上方 0.486h~0.493h 一行没有盒子，可作每列背景基准。
REF_Y0 = 0.486
REF_Y1 = 0.493
ITEM_Y0 = 0.498
ITEM_Y1 = 0.590
ITEM_X0 = 0.170  # 左侧机器边界
ITEM_X1 = 0.715  # 右侧传送带末端
# 投递窗口：礼盒从左往右进入右侧黄色分拣区、盒心跨过 press_start 后按键，超过 press_end
# 还没按就算漏按。实测窗口 0.585W~0.672W（2026-12-31 实跑 72 次按键、初级通关时剩 2 心）。
DEFAULT_PRESS_START = 0.585
DEFAULT_PRESS_END = 0.672
# 相邻帧轨迹匹配半径：30fps 下盒子每帧位移约 10~20px，0.045w≈86px 留丢帧余量
MATCH_DX = 0.045
TRACK_TTL = 0.40

# 主差分检测阈值（4 张 12-29 实机帧实测：盒子 6000+ 像素全部命中、无噪点）。
# 浅绿盒在浅黄渐变底上单看通道差可能只有 ~43，所以并联一路色差（G-B / R-G 相对背景）：
# 绿盒色差约 65~70，底色自身不触发。
DIFF_THRESHOLD = 40
CHROMA_THRESHOLD = 40
MIN_AREA_RATIO = 0.0012
MAX_AREA_RATIO = 0.02
MIN_W_RATIO = 0.025
MIN_H_RATIO = 0.035
MAX_W_RATIO = 0.09
MAX_H_RATIO = 0.11

# 画面锚点：左侧灰带（0.17~0.30w, 0.51~0.58h）至少 35% 是 #666666 附近；
# 右侧黄带（0.60~0.70w, 0.51~0.58h）至少 35% 是 ≈(170,156,101)。
# 4 张 12-29 实机帧实测最低值：灰带 0.485 / 黄带 0.611；阈值 0.35 留余量。
# 注意：2026-12-31 实机 COMBO TIME 时锚点会失效（灰带占比掉到 0.01）——只用于启动判定，
# 回合结束只认结算页模板，不能用锚点消失当收尾。
ANCHOR_MIN = 0.35
GRAY_ANCHOR = (0.17, 0.30, 0.51, 0.58)
TAN_ANCHOR = (0.60, 0.70, 0.51, 0.58)

# ── 失焦恢复 / 虚化判定（2026-12-30 实机事故）─────────────────────────────
# 游戏窗口失焦时小游戏自动暂停并把整屏虚化：480 宽缩图灰度拉普拉斯方差从
# 实机小游戏帧 ≈3108 掉到失焦帧 ≈2.8（σ≈8 高斯虚化 ≈17），阈值 30。
BLUR_LAPLACIAN_MAX = 30.0
# 抢前台按 FOCUS_RETRY_INTERVAL 节流；连续 FOCUS_LOG_INTERVAL 秒抢不到才再告警。
FOCUS_RETRY_INTERVAL = 0.5
FOCUS_LOG_INTERVAL = 3.0
# 前台且画面持续虚化 BLUR_RESUME_DELAY 秒后，在屏幕中央真点一次尝试「点击继续」
# （同一窗口 BLUR_CLICK_INTERVAL 内不连点）。
BLUR_RESUME_DELAY = 1.0
BLUR_CLICK_INTERVAL = 3.0
# 抢前台时的真点击落点（客户区比例）：优先顶边/底边等小游戏里没有按钮的空带；
# 落点被别的窗口盖住时 click_window 不会点（防误点桌面/ok-ef）。
ACTIVATE_CLICK_RATIOS = ((0.5, 0.04), (0.5, 0.96), (0.03, 0.5), (0.97, 0.5))
RESUME_CLICK_RATIO = (0.5, 0.5)
# 任何一次抢前台后都必须连续稳定 FOCUS_SETTLE 秒才算成功（防止置前后又被别的窗口顶掉）。
# 同一失焦 episode 里「已切回」日志最多每 RECOVER_LOG_INTERVAL 秒一条（防刷屏）；
FOCUS_SETTLE = 0.35
FOCUS_SETTLE_STEP = 0.05
RECOVER_LOG_INTERVAL = 3.0

# 图例三行图标区（顶/中/底 = J/K/L 行；1920x1080 实测定标，按帧比例缩放）
LEGEND_ROWS = (
    ("top", (0.754167, 0.780208, 0.337037, 0.375926)),
    ("mid", (0.764583, 0.790625, 0.485185, 0.524074)),
    ("bottom", (0.771875, 0.797917, 0.610185, 0.650000)),
)
# 颜色模式图例：图标区里绿/红像素占比；白色=两色都不够；三行必须恰好是红/绿/白排列
LEGEND_COLOR_MIN_RATIO = 0.07
# 换位动画的中间排列不能拿来按：连续这么多帧读到同一排列才采用（25fps 下约 0.2s）
LEGEND_MIN_FRAMES = 5
# 结算页按钮模板（960x540 缩图坐标）：通关成功=右下「下一关」，通关失败=右下「重新开始」
# 模板由 2026-12-31 实机截图裁出（data/artifacts/ref_endfield_gift_sorting_*_20261231.png），
# 以 base64 内嵌使 ok-ef working/ok_tasks 单文件部署可用；实机命中 ≈0.94、非结算帧 ≤0.15。
RESULT_OK_TPL_B64 = (
    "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"
    "Xu6p+6bvOnUP7o+Be2/NEnWuhgETd84JNXvvm9uIEShCFRZj60f+eOr/2X359/bltZ7111We8nLisi6igzSmURISmz5NSVEA1UT2VPMtSRoBDG"
    "NWD3vu69D/ZaA2s23XNfvTXw1PYvfvkzvww0Vpw5dOlb9j71cOfg3hXNSDanwnR7FCVZraUQkOWNS6+5/Sfe/rFaYwWoc3D2oT//N7sevd8uAa"
    "dUdBcuek12w5sbWcYPyDYnI3WdBrtDY7H+rgN7Zt5/61s0OjI8MTmVlTPtiTua8+MGIxYFieNJHOXg9ASLtjzS2rmrte7qt1+3+bdRvmPrF776"
    "x584w8yVccMHPnnlm9+LG5aEcNE+/OwjX/nDb3/t7zi0f2Wtc9Ul6dLhIgtH1FGOlMpSCoUMTh0Fogm1lAopiboR9IShBtq9t3vvg0VrYM2me+"
    "6rtwae2v7FL3/ml7OMEL2CCC56TT56ZT1CfB8GL7SZ+FZ3z/4SUGSrzr7wsp/8R5e99R83VgzOPv9kVmsMnLv24MzuyXv/49Pf/pv2wVkwMLw2"
    "e+tovV4TPwDbvAKp6zTYHRrT+rsOvDC9+dZrtGFkeHxyKitn2hN3NOfHDUYsChLHk6g4OD3BcbY80tq5q3XxG99+/Z2/bbLHJ/7sq3/0GyvNgV"
    "I3fuCTV7z5PbhhMrmY2bl9yxd//9lnvp6pXHtOuvryOPfMjChIpaihHIXLkghJlpw6ElIDwqmHkqgZoUIY14Dde7v3Pli2BtZsuue+emvgqe1f"
    "/PJnfnn1OXH5xfm+mbSiFcNr81Urg1Pz90/2tn2rE3lr4LyLXnvljRe/4X85a+iSiHz2+Se2/vlv1lcMvmXTb5xx5vm9zqE93/3mM9/6m+efHD"
    "84+6yL9sZr6msvyPkB2OYVSF2nwe7QWKy/68DemZ9/143aMDI8PjmVlTPtiTua8+MGIxYFieNJVBycnuAIi6890pp6pnXR6M03vP+3Te2x8S88"
    "8MefHJAOqnbt5l+/4k3vwfW0MPvth/5y+99+Roen81r3ysvidRe5Xq9LgZLLAtVEjpRSqb6w5NSRkOoonDpSwnUj1BOVGrB7b/feLUVrYM2me+"
    "6rtwae2v7FL3/mly9Ynd3ytjooIiROkc3WRzqPPdlbs+6Nb7vjUwPnro0sL7oLu5/4+uS9v7f/mW9Jsfaqm95w66+cNXSJIit7nfnpXV/57K/O"
    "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"
    "lFTkSuQmCC"
)
RESULT_FAIL_TPL_B64 = (
    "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"
)
RESULT_MATCH_THRESHOLD = 0.65
RESULT_SEARCH_X = (430, 720)  # 960x540 坐标系下按钮搜索区
RESULT_SEARCH_Y = (395, 490)

# ── 地区模式（中级）图例图标 / 礼盒地区徽标模板（2026-12-31 实机帧裁剪，base64）──
# 图例图标：右上三行收货口徽标（兔耳=谷地 / 兽头=武陵 / 树冠=白垩洲），50x42 左右；
# 礼盒徽标：礼盒正面下半部的地区徽标（同一套图标，裁自礼盒正面）。
REGION_ICON_GU_TPL_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAADIAAAAqCAIAAAB+2J8QAAAVeklEQVRYCR3BB2Cc5Zkg4Pf9/u8vM/NPk0Z9JMuWbMm9YBkX4gIYxxiC4Wjx0i"
    "GUhVxIltylELxcdklgOZKlJZTYYAMG4wI2rgGDewF3VUuWrN5H0+cvXzmO58Hk579FIQEkCAGIKEFKgQASAQS41OjyTR1jGvUGqK4DIAARQiAC"
    "IgEAKYExhoiMMZ/PRymNxWKUUsMwEInrugCgqqoQIpfLaZqGP+CcE0KklJTSXDYrpDQMI5VK+Xw+xpjjOJje8TspOUhEKUFKBPk9kAJQASkzaq"
    "iVjndVv2r4qGbYtsUY1zSdEEQk8P+h/AEhxHVdwzByuZxlWR6PBwC/Bz9gjHk8HgCwLEvXddu2fT5fLpdTVdVxHCGEYRhCCM45ABBCML3jd1JK"
    "kJKAlFKgBCklAggJCDCmRtrpeEfxokINj0dKyZjQdZ1SxbYdIQQhCudcSomIjDFd14UQrutKKQGQUoqIjDEppc/nAwDOua7rmUwGABBRSkkIQU"
    "TGWCAQyOVyQghCCGa++IOUHIREkCAEAkgpASQAgpCDWmmXWsGIDlIaXhO4nUmmuMs4wVBegaIZnAshGAABAEQkhIgf8B8YugEAlm0bhiGl1DQt"
    "l8vpupZJJSWApnts29Z+wDnXNE1RFMdxbNvG7BfPSgAUDAGlkAhSCIEgJSAgdiplg3o5oGanYsmRgfhQbzoe5wKQqt5QuLBiQn7JeKp7pITvEU"
    "IURRFCcMaEEFKCpmkA4Liuz+fLpFPx4b5cYjQzNurkMqpueEN5oaJyw5+HhCBiIBCwbdt1XUIIZr94FgCk4CAlgkQJQgiQEhEFKpdp5Yhamo0P"
    "97deGOjuyKaTzGYSVYlAdfCHwqHiaGHF5FBhBVV1ADBNU0rJORecCyE1XQeAbDoZ6++KD/Wmxwbjg33CyjHmEkXRPT5vOL944oz8smozENR1nf"
    "1ACIG53c+BlJJzKSVBQQA5F0hQCslQb9UmdqdYT/P5/o6WnJUTAgB1Ss1sNilkStMkpRiORMsn1ZVMmGp4Td0wKKVCCEppNptlrpsYHRrqvDRw"
    "5VJyZJC5Vi6TRQDmcoUqPq+H81xhRdWkuusi5RMVqgKApmnJZBLtPWuFFCiYEKAgSpAgBABIAVk0GmBcS1tH16VzmVSWAQbzC2onzw6ESq60Xm"
    "q7fCadGqToeFQlHC4bP31+ZNwUrz/s9XqFEISQbCrR29HSc+nC2GBfKpV2mWScaaoWyY8YXm8uk4mNDFBpUeTlU+ZOmrc8VFiay1mmaY6OjqK1"
    "Zy1IyQUDLihVUIIQHCRICTnQj8R8TQ0XRoYGLIZmKH/uwh8VlY4fGcuYmpHNDjeePd7ScDrkU4lwTX94/OxllVPqNI/puq5gdl9bfeuZo/GhXh"
    "e0rFB1wyyLRsdXVpaUlihEkVJ+889dI92tKtiaxztr+V0lVdOBKIQQzjnae9dKIUF8j6uUSsFRCCElARzKsP1tmY7OjpTF0AjMuGp+Ve3UT7Zu"
    "a25pnldXt/iaxWVB/zf791xuPIsio6Hw5RVOXnRTQWWtnc0OtNd3XDg2NtAtgAgt6I2UT6qdMWXKlFQq1dXV2d8/sHDhAh3dbRveELk4gJy65J"
    "bJ864FRRNCUErx2N+fHMtariMsx3U491ECIDM51xVMQTmaFqOJTFbSytoZc65e/O2Fc59u3zRvwbT+nv70iL3m1gfmTZt+cP/ulvqTgmcJOkUV"
    "E6KT53ABHY2nYr2djEtJ9bKJ02fMX+Y1ww31DV8d2J9MJuJjqbJo+ZuvvPj+q3/su3JJJVBSNbl69pKiykmW7UghcNuLD7uMCSZcxpgUCgjJJe"
    "OMg7QtO5VhKZsTb968pSuMUPjDzRurJhU88dRPuzqvbPlg98F95+68ec0dt/7k4w3r2tvOG4ptGCScV5DjPJFKcIFCqhUTJtctuS5h2Vs+3dLX"
    "3143b/q1y244d77xzdfe++zjj0/s23bhxEFFUfwBsyBanl9SAai4toUb/s89kksJgjMuBZdSCCmlkNxlGduyLZnK2JGK2rrlKy51tO//8vOnnl"
    "4zc1aZlJZk6rbNX775ys6X/vRCXrBwy6Z1bqJLJTmVqhYQW5Icx2jl9EVLVw4M9n/40bqyaPjRx2+dMn2iY8t/7jv15KPPb/ng457GM8e+3IMo"
    "DYMGgx7DYwAgSI5fbVgbDPuJolPDVDQjm0wyJ+0L5jmue+H4oXgsZtkiWjO7sKrmyMnDth176n/eEwi5jpNUiMej5/3H2tebG4defulvn2/+pO"
    "/SMWRxSRSH6Lak/kjZsuW3pnLOe++/NWNm2S9/+YA/IBKZmILeI1833n/PC5vXr0/2th7ev1sKZvo9eXk6Afk9AMDec++HwiZRNNAKiGZm0yng"
    "lmboqWTyyO7PBnsHsw4fVzubBMJf7N8dLQs9/auHQIwJsCWg3xvq64n/9M7fv/jCX5yMc2jvxtRYlyCEgSFpaMnyVcGCyLbPNofyld/89jFNzy"
    "bTg5RSgsG9O0/+8qlXt234uLvpzIlv9iuKLIoWX7N0LlE0xoQnVIKxS5sCeRFUNFBMkJwLB0BFxEQsdnTvFz2dPdmsqJg8U88r+vLQP4sKzUef"
    "uCed7mUsU1YaHRwcjkYrnvvdKzUTrqubfc3HH74x3N8mCbhcLSmvWXLdj883nq1vOfHwI3dMrCmKJ7p9PtXKscJI1dt/2/rOGzt2fbrrwM6PG7"
    "875jHU6pkzVtx+e35RVAhUNRUHG97LLyomqgmKCW4cgAMNSfSkE/Fj+7d1NLWmsjxaPbVgXNWhb4/Z1ti//vwBw+OOxQbCodDwyGhJScneXcea"
    "zyfvvuOh7Vs3Dwz2GoaaSKbmX7M4WjHu0PG9pVH/mn+5ZSjWKdFOxkfDoSLTU/qbZ14Y7BcfvfvBmy+uHexqJciv/cnNi3/y03CkCIAgT+NQw7"
    "pIPgXFA3opoi4BASkS6rjizIFtLWcbRxMZX2F05oIl7d39Oz7f/ujjP1m4aFZffwfjbjAQzmRtZnte/vO6Z3//YmGkmEvGGUsm42YoePDw159s"
    "fr+g2Fx18/U1NZV+v+44VsAMXzjb8egjzzz6yDPXzl/y9it/FNmYppJVa+6qu+5Wn98EFgdnFMdaNwVMhkQDTwUqfikZsDTynCR68/nvLpw4Nz"
    "CUtBV9ct2CgrLiDzZ+4Lr2c2sfDIXNzq4rwWCB1xO53Nr372v/5Dcjiqrnci4ARiL5NTUTO7s6W1s6/GZI1UR0XLBu3gzGmT8Q3vrpztOnGk8c"
    "vfjhu+uO7/vMqzBDp6sfvG/Wj270+MNg9aPdhfG2T/xBAxUdaRgUDwgLnBFwU4DK4LD17aHjne3dSUF9hWWz6uZmMql16/8erSh84on7S0qLjx"
    "49vmXrjoaGMX/AoYoiAQUoiVjGsV3GlCmTZ6y568H5C5fVXzz96eZ3LCdbXFpaX3+poaHnb6+/XBgu+e+X/uxxUlTkJk2ftvree6LVM1ELSJ7F"
    "XCuONr4bLsxHtRAUA4CAsIGngTsgncGBzPGDBzvbO7JoJJkWrZi4dOmynv6eV1//i+7Vp04Zd+bChVCY1U6ZNHV6jekxQCocwLGkQr0njzbkUs"
    "rqm+9euHBxLpcaGb7CJCpq6NtTp7/55sjTP//5X/7rRTcxTO2kaZBb1tw155rF3tB4QALggj2Eo/WvhwuCSItBDQJwkAIEB0VhuWTj+YsN350f"
    "GY1lpOovqZo5Z/64ceN6urs3bdpgObnY2ODEKRXXLJ1k+LkkkMtmKVWEQM6JpgSH+sSJwy2TJ82+/96HNB1zubju9WctsnXb57t37fnLyy///b"
    "X/O9DR5OG5imjxff/6s9LxU4mnBEQGMy3AM5hpX+/xUQQDtDwgFEAD4CBlOpU99c2hjqaWRDLtKyyvnbsg41hHjhwwiKytrqqZPvXo14cGkz0r"
    "Vy/I8HjOdV3m6jqRQnBONBKuPz/S1hRfuujGW25eLYSdtcY8AZOhduzEyddfe+3xhx+KD3bv3PxhWIFxFdEHf/mbonE1RDVBWJhtA+lipuNDj6"
    "mhcAE0UANADCkcADEas4/u3d/T1u0wHDdllllc3NRWb5pyQmmksrAonJe/Zcv2kxdP/Y/7bhSaEFRjQhBqAXcZJ5qSv2/X+fxA7b0/fayysiqb"
    "TmStRCAvaHE+ODj8p//6z1tvWpUY7Nvx0Yf5GuSZ3tt/9vTUq+YaXhOIhjwNqGCifas/6EWeBO6CVgiKBtySRB+N5Y7u3tXd1uNwtXraXF9h4c"
    "XW0xMn5i+qm6a5rqLqLS2XD504mMbE9LkzXdSJSkDJoHAEJwiBwwea03HPkkU/DgUi586djSdHFi9bGiktPHr8xIaNH/7iySemTqh59Y/Pm5D1"
    "KKxuybLlq2/PL61E6geRBe5g8spnpt+DyIBzIDooHgCUSFMZeWLPzssNzeksKaiorp45czDRHYu13XX7CntspLO7C0A/9t3Rvnjn4uXXMjSAAC"
    "o5AAckSuGJDYoLp3sH++MEKCJBgja3fWF/d19//YWWupnz3v7rOxvefL317GGf6oYiebfd90DNnGWaGQHhgj2Eia7P/X4TiQISACgAA+GAYmZs"
    "cnzfF63nLqYzMlA8ftq8Bf2xnuMn969cuWCgt725qVH3em2erZ5aXhQtdAUFiYTaUroAUkpKZXhslHV29HLmRsvKFKq2d3XYwvF4w2dPNx3+su"
    "39v70VpNrHb72sQk6CvPX+h69a8mMzrwyAAEvhWMf2oF9FRQMaBOGCOwaSgxIYGU2f+PqrjsaWnEUqaucUV9YcPnX4YvOpWVdNcPiY1+ehlBaW"
    "hMvKQ5abY64AREAGkknCUCogPRoNEkCQQiGCC04NyhC40Dsvx9f+5h83LFr20tr/fOPF5xJDPQTl0lvuXrzqjryCPAAEABxt+kc4zwc0hNQvpY"
    "ucS2ogMdqamk8fOtDX2QvEP+PqxTmhfrR9oyfAFy2drXtlSVkh48wwaM4eY9zSVI8ESSmRyBCElEIKlbkoOBfMYa4lCegeClTJpIXPKHvp+XXx"
    "AbH/s/3r3nz5cuM5XYHJs+pueeCpaHk+IIBi4nDD+rziKBIvogRhASpSDYKk3x0+0PDdyZHBZCBUMnPe4pbuns2fb7xqQfX1Kxdl7aSQXCGgUB"
    "QIiFJT9bH4SDKVSiRSiMI0veFQns9rKoQw5tp2FoAjFQ63OKOGUnjwy/pPNxz+ZOOW00e/Pn3sKxXccCh4/7+trZlSBaiCGsKxy9uDkRIkCE4C"
    "QIKiAaoS6JG9e5ovNo7FrbxIWe30uacbL+0/smfZihkzr5rEhaVqVAGFcZHNOsPDY6Oj6Y72K8OxfuYgc9JU04uLiyoqygoLC0y/z+dVNQMVzW"
    "U867pCI5GuduvfnvrvF/79hZpxRZ9vfl9YKQXYY7/+9bR5S4FoQDwY79gdyM9HyYDFpZIHiMiTgHBw35Hmc/XJjF1cOn7cpBnHzlw8fu74Tbf9"
    "qGZKuWUnLNcaGRjr6030dPVf6eiVYGrUXxb1V00ot61ce8fA8PCY4yQRWSAYKIuW5BeFA2ESCAqPR/cZJWPDys8e+I9777zn6Sfu3fjOq4mRPi"
    "Lcx3/99PQFqwA4AMHRts/C+SEUjgSBRhRAgD0khTj69amGM6eT6WxBaeXEyXNO17ceOH548fVzyyuKzl88PzzSF49lshnN0JTxleOvuWbJ+Moq"
    "x8n09nQFg4GyspJEItna2trY2NjadnkklhiJ5ZjMRAqgIJJXXDTBZxS/9ML6f7nz7j888/h7b/91pO8KBf7Eb9dOW7AChAvCxuHmzfkFIURVEg"
    "WID4kC3JLcPnv8+Llvvx0ZiSseX93C5RbT12/6YDQZUzS9s2Nw0TUzb7v1tvxw0DR9pt80DIUzt+NK+zcHvg6FgnPnzi0qLNJ1nRAlm80Nj450"
    "9Xa3t3e3Xe7etnVvOinD4eDAYOz5Z3+3aum89976q5UcVYl84g8vTbv6WhAuSBfHOnYFIyUABHgaUQJqIDjwVGdr/fFDZ7u6ey0uKyfOmDbzR+"
    "ea295Z/34sPqZrnhU3XP+rX/3CtlO2k0qnYhIdr+GhVD129FjANKfUTiao2rZDVUqpRlRN8/ioap4+0/zoIz+Pj6UdxgryCz7a+G7f5YuHv9wp"
    "rbTPqz/yv56fMnseSBeIiqm+b7zBYoIShAMiCywNwgUQmfjg4UPnmxpbco7jgHdS7bw5C5acbWhYv/6DoeFRj0ZXr77p7jW3uW7SdRKZXNLN2a"
    "2tV0AoyUQqHAzXVNeEw2HBpcsFR0I0vX9o9I03392z55CqqiWFxU8++YuVy5e8+9qfR/vaqbTHT6i667FfjJ9YDcBBMXGs65+BvApCCXAu3VFk"
    "YyAJqEEgaltL28lDB7q623MudZlWWTX1hpU3Gb7QmTPnG5sad+7cPmvO1Mcef6gsmp/JJi+1tHBOysvKraxdf7HBtt2K8oqKaIXPH5REbb/S9d"
    "bb/zhy+MSM6dMnVk186IEHS0ujb7z2StvFU7riUOArVt+5eOUt4UgRIAJqGOs6ECqIAssizwBwkAIkAzUIagSA1p8+cvTAjqHBYWFDzmKeQF51"
    "9bTqmpmVVdWWYz3zv59pamuav3D+8h9fd1XdVUVF+QhEIQohaFmOENx1WFdX964vvty0aZuumc/9/tlbblzlZNJf7d+9d/fWbHrMq4EUzrgJ1X"
    "c88PC4yqjiKQJCwerBVN/XPn8IRQq4I6kfFA2dOBBDqgUIyOxE04VzJw8dHOntERwth6UzQqDqC4RvWHnj3IULGloubd2x4/SFC8MjQ0h4pCAS"
    "CgU8hsdlfDQ2euXKQCIWLy4oWHH9qvvW3KcibP9kU39nezI+pCmu3zSYnQ3l59324MO1NWW6TkEvAcUDmWZM9uz3mQZBBRSvJD4ACc4QSi4VE6"
    "QNoLkY6rzU/O2BLzqbWxzOBBdSSMsRDEj5+Emzrl4YnVCjmf7OnoGm5qa+gaFsLstcjuR7is/0TZpQNWfGHC+hZ48fPnJ4X3ykz6+r3LKpYnDX"
    "Lp8YXX77XZOm1urUIqoJNAhEB6sHY5d3ByOFRPVJyZBogBq4CbAHpMigoktaKGgBZ5nE8EBPW1PHpQv93f2j/YNCguVKV1KXK75wYX5BaUFpWU"
    "FxWWFxacBvci6REARMJBMDfX297Vd62y8nRvsFz3h0wXIZquiRgtKrr108efaUcFGlavgJpYAqgARA4BnsadxXVFGjKAhsBAFA8QJ3pDOEhErq"
    "B+KVQBElZ+i63E72JUeaL9U3nT/TMDqUYkwiqgI0IQEJJVRVdU1VVUTgXAohOHft7+UcEAKBc275vPqE2qkLly4pKh8XzCsxvCrwNCoeNEoAKV"
    "g9wFOgRv4fu7zUSPv2yaAAAAAASUVORK5CYII="
)
REGION_ICON_WU_TPL_B64 = (
    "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"
    "AAAElFTkSuQmCC"
)
REGION_ICON_BAI_TPL_B64 = (
    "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"
)
REGION_BADGE_GU_TPL_B64 = (
    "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"
)
REGION_BADGE_WU_TPL_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAADgAAAAmCAIAAAAeOM+iAAAUZUlEQVRYCY3BeXBc9X0A8O/393vv7X1pJa12pdV9WIct2Rgf2Pi2CYFAwIQrTd"
    "KBHEyTyZQ2R4+ZNJO/O9PMNO2ElhASMOEyGIztYIRtDks+5EOSdVja1bHa1V5aSXvvvvd+v19lQ5uknXb6+eAPnvvngQ/6W711d2/bPjg0NLcU"
    "v3PfrsbOtlxqZfTjwfZaf6XDmVla6mztuHxp6KVXfheLxRsam3/8ox+mllccdutqIXNh5OqOLz1o8PkJJQgIgADImV6IhD5+7dU717Ud2LfzxH"
    "vvWi3Wxx9/cnxscm4+tHfvHovZAgj5Uqn/009HF+Z79+51VnunhkeGznzY6K7YsWXbwMWhmcTyjnsOSk7bwLmzuPPe/V3tbY99+eFaj6/M2fvn"
    "zhz/8IPq+rq+7t7I9JyBUF+tt7utbfrG+HP/9u8WhzOXK1RUVD3zzDPRaLS6ujKVXb08fGXnQw8bfbUCQAAgoBCE63pxMfTJ669v6Wnfse2O5/"
    "71XwKB4KOPPvHoo4+ePXNWlpVt27cJgEKxdG5gcC6ZqO3ouHJ1eCkUevDgvkO7tkuynEiuvvbmifGpKWtDXaFYwL/72d/fe2i/1WjUNZ1IksFs"
    "CgRnjx8/NTV6U8trtfX1DzzyoM1i/vk//ePiYuzuXXsHBi/a7fbvfu+7sVisuqoqlUlfHB7a9fBho69WwGdQCCI4K0YWLh5768D2zV3tLb/4xc"
    "9nZ+eMBuuzf/nshg0977/f39e30VPjyWdyZz88+/v+M6ogrevav/LQAy0d9fnSKhJQJEs5jydOnn7hyKsWo4ITk8MIjHOOQLjgms4ooVyD0Wuj"
    "FwYuuSor9xza399/+uXf/qZnfV9nV8/JU6cQ8Ec/+uHqyqrZZl7NZc9fubLnkcNGnx8IEAQEWSBSzovh8PXfv3do5xaTQn794gseT3Vweq6qyv"
    "PTn/4kGJzJZrN3btnCNX16curmZLClo71rfY9MSBmLnOqMMRCSQq1MFZ8MXiqVShhdnAHBARAAVVVXNZXpDAkFgYHpGZ1zDuLFX/96YT60ecs2"
    "m80xMDgYXgj91bPPOl2OaCyucbg2cePuL3/ZVFvPgBFCKCqIksJBjUZio1d2b+kdu3H1+In3tm3bnl5Jj4yMPfHEY3ffvWNo6Hpbe1t1dTUCUi"
    "pxQMY0xpgADkQgIBAJ0EiALK/mdKZjNBKAWwghFJEwxhnTBUI6nRkfn7Q7HFNT07878ruqSk/HunVUUoKB6YELg3t23X3//ffPhkLhaCyUjO36"
    "8gM2f5OsSAgAghJBsKgWQvNWPd/e6Hvt1ZenA9M7du6kVD79/gd1dbU/+sGP5+bnkeK6zk4A5EIIEIjIOQchENYgUgmIIkAkkqtMCIxGAgCAQB"
    "ApB4GAXAgBfCmVCgaCVqvj7JmzH3/0cWvrOo+3RmesXCqeO3dOU9Wnn3rKV+8/9+lHsdXUpj27TdU+iRJFkmTZpFBZS2dzkcjWjubFUODlIy/V"
    "1NSs39BHJfnypUuxaPSvf/hDh90ejixu6O2VZZkJDp8RAgHhM0QCqgBAcimtc46L4SAiAiAAMM44E1QiAiAWi4fDEaPR9PuTJ8fHJpqa28xWm6"
    "5rBoMyHZgeuT7c0tL82GOPUwOW1ILL59OpsZjJcsZKjJeLZdC0Tn+dhYpXXvpNaGF++7a7ajxeIFIgGLgwOPjU009v3NQXCAQ7u7utVosQAhAE"
    "5wCIgLAGEYiE1IAAyVRaYxyj4SAizWYzC+GFbC6ra0ySJaPJnM8XSsWiy1Vx8sSJ2ZnZ5pZ2Kiuc6YSSdHp1bHx8YSG8sW/D1i2bvN5Kd5VbUm"
    "wKCKvRLBRjSdVkAiYJTxw/dv78J+3rOrrauhTZiFSeWwidfv/9w4cP3/OFQ4FAoLWtze12M64LAUIIRITbEBGIAlQBgORSWmMco5FgJpObmJhI"
    "p1erPdWyLBcKxVyhoKqazWarrqo6+d6JkeERX60/Xygll+LLKyv5fK5YKGTSWdmgOB1Wq91UU+EwGS1mQk0Gg63GW+Op8dd4pyZvDA1drvF7u7"
    "vXmyUT0wWRlWgifvLUyfvX3HdfIBhsbmmpqqrUmS4ECCHwNgFrEIkMVAGA5FJa4xwjoemxsYlUaslX640nEoVCwel0WGw2WVZkSeZcnDt75vT7"
    "p1dWcvlCkQndoChWq8VmtbocDlele2U5EY3PVzqtVRWe5cV4enW1IITNbDNKkqaW2ta19qzfgFRCRhAIR4zG4/39/Q899PDBgwcCwWBrW6vb7d"
    "aZLgQIIfAWAEABiEQCagCA5FJa4xzHR4dGb4xVut3hSPi3L/22WCxYLGarzWYymgFA0/XlpVQ4HBFAGxubW1ua6/x1DodDliXOuM60WDQSDE4a"
    "qbCYzPlMFgEsDnudz5+Ix26MjrR3tHd2dxNJphwFEE2I+dm5Tz79+Ot//tRdd20PBmd6erptVpuma1ys4SDgNuQAQCSgCgAkUmnGBX768QfRaM"
    "xT7Xnz6BuXLl/av39vhdudXk3n83lElCU5FouHF8JEUiwWm8lkooRwznK5XFkt66rKOTMoUqvfIyvS8lLKYDDs3rOnu6uTc/72W28PDV1Z193Z"
    "2NQsSzKVZCHI8PWR6yPXv/2dZ3rW94QXwpvu2GSxWDljHARnjOtMgBCAjHFdoEBJCJFIZRjneOL4UU3ThBC/ev55s9X8rW89XVtbp+sarEEQTE"
    "SjsevXhycnp+LxpVKpyDiTJGoyGE1Go9lsdDhd9XW1fd2tdrttdOQWTdXq6uoaGxtkST7d3z8dCNbX+9ta25wuFxdw5crV4MzMd575zvr1vcMj"
    "I3W3+K02i8lkUiSZ3wYInIPGgQnKOYsvpTWd4fF3XjcaTPPzc7987pcbN/U99tgjNpsdABApIqwhiOViOZ5IrSynVa4JxiRZMsiKJEmKIpuMJp"
    "vFXGE3KRJyIRLx+PDI8NzsHOPMbDYLgHA4nEnnbDars8INSMLhcDwef+Qrj+zbfyidziQScU1VFUWx2uzuiorKykqHw6EoCgAKlBhSIXh8Ka1q"
    "Or577A2jwTQ+PvqrF361Y+dd93/pPrfbRZAyzimhMqWCA+csXyzns0VKCRAQggvOGWeCCwBUZLm6wmI2KpRIiKCW1XgiEU/El5eWstlcsVwuqW"
    "q5VNI0jVKZCx6LxxFJW3t7d1e3p8ZrMCiaqpZK5VK5zDlvbGpsqG+QZQVQBioTwMRyWtc5Hn/nqCwr01M3X/j1813dnYcOHfDUVFvMZkmSkRCK"
    "BDkIwEKxnM5kuWAIAm7D2wCIIlG3w2I1ywBEwGcErBGQzeVy+byq6ewWXWfCqCjFsjo9PT0XCuUyGYvZUrPG6/N5fRUV7nwhn86k29vbW5pbAS"
    "RBJQRMLqd1xvDUe8eEgHQm/fzzz0kyvffeL9R4q81mk8PhBABdVQ2KUVEMZY2trGQ4ZwAcUCASihQRQKBEqdNuspok4ACAAoQAIJIkUQlAcAGI"
    "KAAEoOAcACUJS2V1NZ2Znw9FQpF4Mp5eSZdVtb6+Yc/ePZTSQr6wZetWq9XJkCBAMrWqM47n+k8vr6xYbZY3Xn/tyrXLu3bv7OnpNpvNiqIsLa"
    "VKxWJrS6vT4cwXy9FYUlVVxjUQnFJiUIwGxSBR2WBQKitsNpMCHKhEGec602VFIYRwcQvchkiQEFXVJEo4gKwYOGPFYimbycXjyQsXBoeHR/bv"
    "23/w4MGFhdC6desaW9p0BoC4lFrVGcPrVy5NTwXclRUTE+Mvv/KSLNO+jb2tLc0C4Nq1a5SQnp5uwSGeSM3MhIvlIqKOoAOALBlMRofdZquqcr"
    "c2+xvqPHar3WgyIaXlUklSZAAQCCAECLgFESVJ13QheCFXJITCbUJgoVgaOH/+xMmTvb293/jG1+LxRF1dXWdXj84AAZLLaZ0xnJ+9OT42WSgU"
    "KypcA4MDn57/KJvNdHWt83g8Fy5eLOTzdru1VFIL+VIisWK3W6tr7JIsymVtKZHNZXWJUKNJ9vuqOloam5ubW1pbarw+g8EAFD4nhIDPIZUE5+"
    "VyOZFY0hkDQCFQU7VYNDY4ODg9PbV3776HDz+8sBBuam7q6OjUmQCAZGpVZwyjkdml5NL4xKQsyd5a7/j4+KuvviJJtKmpYXR0dGU5ZbVajAYT"
    "ITRXKFS4rDVel8Vi0nUMzSWWk3lVVTW9KEvgtluAUk9VVXfvhg3re3z+OrPZzBnjQiAAIgIigADEQrGYiCfKqsaYyOcKC/Oh8YnJ+bl5n8/3yC"
    "Nfqa31LS4u3rF5s8frFRwBIJFa0RnDaGSGcxGPx0dHx8xmS43X8+abb1y4MEgpyeUyZqOxyl1lMBg0VjaYiNlMAIREjIzR+OJKLlsGAMZ1q9lg"
    "tyjhxaiqlqt9PrfLeefW7Zs3b3K5XIwxREAkpXKJMR0QNE3LZXO5QlHX9enJwPnzg7l8vqmp+dA997S3dSyEQi6Xa0PvekUxIJEAIJFa0XWG8e"
    "gM5xwAFyPxK1eue301iDB05fLk5Njc3Kwiy25nhUQpY6q/0e2tdSmKAkJWCzAxPhuajTEAEMxsVlCUUyurvb0bNm7eNDI8EgpFunt69u3d7a/3"
    "I2J4YfHm1E1fnVdRZEKIqjNN1ZKJ5MWLl5dTq9u3bd+6bbvT5YouLsqytHHjJpvVyrhAIgFAIrWs6wxjiwEhBAgEkMbHp4IzAZ+vpr7eP3lz7J"
    "UjRzKrKy67k1JJ55rDIXf2NMkykSVFMOXq0OTC/DLngKgXilmm5Xfu3PH4k096a33RaLT/w7Pnzw/W+ryHDz9cW1fb3//h+fOf3vvF+xxOm85Y"
    "IZ9fjMZGR0ZXVtJ79uw7ePBQLptbWko5nY72jo6KigrOOAAikQAgkUrpOsdoJAAAggMiUVU9ODM7PTXZ1NQUjS0eOfKyXi5VOCsIIhCor/dWed"
    "xT09Mmo7G+oWF+NjI5HtI1Bsii0UhPV8v3v/99XdezuZzJbNYZGxsbH7py1V9Xe+DggYsXLw6cH1jX1UUpZtdkcquZVUrpXdt37N6zV1W1leWV"
    "pubmxoYGxWAQQiAAIEGUACCRWtZ1jtFIAAQAIAhAIhXy+cuXL9ts1pmZ4NG33mRMt1utTNO5AK/PWygWZ2cWjAZje2cTY2wmsMA5lNVSLLr4za"
    "e/ev8X7zty5Mjy6gol1Ga19m3alM3lPjxzzu/3p5YSszNzVquNc0Ylyel0Nbc093R3NTU1l8tqNpdraWmpq/NTQuFzAhCBSCBgaTmtajpGIwG4"
    "BREoRZpIJm/cuOFw2i8Mnj/1+5OcMZPRRCkRAnTGs9lCqahzzmSjRIjgmjBbLcV8sVDM/fQf/mbz5juOvvHWtevXJFlqa23ZtWu30WR+8cUXJy"
    "YmKaV9fX2bNm1mOrPZ7Q670+F0ESCrq6sCWENTfa2vjlICiAgItwhAAJQAMF8opbN5jEaC8BlBJCrNzMzMz4dsduuxd966ceNGS1NTXW2d02FX"
    "DIZcoZhJ50vlciabTSYSS8lEOp1hjBVKBZvN8rOf/G1vb18kEh4fHzcYDG1tbdVVVXPzCy/+5jfj4+PVHs93/+J7ba3tyWSKUIkzrutMcLDaLF"
    "6fp7LKRZAIIQAJwmcEoAAggBIApLN5jEZm4DYEIknS8PXh1XSGILz62iuSLN97zz1eT40iSwJJvlDIZPJM6KqqlYtqOpOJRRdn52aCwZlSqfhn"
    "Txw+cGC/u8JdKBWBc1k2lErl/g/733nn3UKhuH379m9+89vhcEwIUuFySLJktVotFovDYTOaDIiCCwG3EITPCAABa5ACUgDAaCQItxGUKCEDgx"
    "c445ls+u23j/r9/t27dylU5pzpTOTyxVw+J1BHJEbFalAMBHkun4ksxqYmJ7he7OrqunvX3f66Ol3Xi8XyyMjIsWPvBoMzFW73177+9b4NGycm"
    "b965eYvTZZMkIssKIQAIAChgDcJtCJ8RcJsAQKSAFKORINxGgHIhBgbOK4oSjcVOvPdeQ0PD+vXrCQgQAIiFYjmXzeigIaBELcotxGIyWi1Wje"
    "nhhZmJiXGTybR7986mpuarV6+fO/vR5MRNitJdd+148qtfW82sSjLZtm0rgFgDiPA5hFsQQMD/DqORINxGgDAhLl24KMlSMpE8duxYjde7sa+X"
    "IMln0/lS2WgwMsZ1oQoBEhqFAM5VgyxbbTaPx+OqsEXjkf4zZ5ZXUi0trWM3RhcXo0KDrvauxx99srLak1hKbOjrrvFWCy4ECACEzyH8P2A0Eo"
    "TbEJBSeWjocj6fR0LeeO0NVS1v27bN5XSG5mcCgZmmpha70yFAlMvl9EoWAJ12q0FWkFKL3dre1uStq4kkY0ePHh26PKSWy0Rgd3vXg/c/1Fjf"
    "vLgYq29saGlvkhUiQMD/gAAC/i8YXQzCGgEIKElyMBCcng54PNWDFwbOnDlb7/dv7Otjujo2PlFd7XFWuBnjgeng9PRUjcfT3dWjyDIhVFak+v"
    "rars72TD77zvHj7777rsVo2nrHli/d/4Dd4Youxr1eX2fXOsUoc+QAAgQAAoBA+E8IAv6IgP8Go4sBWCMQAYWAUql85eoV4NxitZw6derSpUte"
    "j2fD+g0Op9NgNBbyRV1nE5OT2Wy23t9QXV0tSwqVqKbrerlEuDY2PhaKhDyuqi/cd9/WLVtLxdL0zEy9v6Grs1OSKcpEgID/goAg4DaBAv6YQP"
    "hTGI1Mwy0IAoUAAIwn4jdGRhwOu8Fo+OSjjwcGB7Sy6vF66+sbZMVgUIyapklURkJUVS/kC7FkYjESLRayVqNSU+PZtW/f5k2b7XbbjdEbi5Hw"
    "5js2dXV3KZLEgANBuAVhDQoAQPicAAEg4A8QAOEPBEYj03ALAiAIgohMZ+FwKBAMGIzGKrc7FoteOD94MzC1ks5ls3lg3GA0SpKsanqppOo6Z1"
    "yYbZaOjo77vnigo6vDZHWOTd2MJZPRuXlF0555+mmv16PqZUFACAECABDWIOAauEXAGgEg4HMIgPCn/gNf1dQa2aOM4wAAAABJRU5ErkJggg=="
)
REGION_BADGE_BAI_TPL_B64 = (
    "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"
)
REGION_ICON_TPL_B64 = {"gu": REGION_ICON_GU_TPL_B64, "wu": REGION_ICON_WU_TPL_B64, "bai": REGION_ICON_BAI_TPL_B64}
REGION_BADGE_TPL_B64 = {"gu": REGION_BADGE_GU_TPL_B64, "wu": REGION_BADGE_WU_TPL_B64, "bai": REGION_BADGE_BAI_TPL_B64}

# 炫彩礼盒（白/蓝紫盒体 + 放射光）二次检测：蓝通道高、非暖色、总亮度高；形态学后按
# 面积/宽高比例过滤（比例按 1920x1080 实测，随帧缩放）。
COOL_B_MIN = 155
COOL_SUM_MIN = 420
COOL_AREA_RATIO = (0.0006, 0.03)
COOL_W_RATIO = (0.018, 0.14)
COOL_H_RATIO = (0.042, 0.16)

KIND_RED = "red"
KIND_GREEN = "green"
KIND_WHITE = "white"
KIND_FORBIDDEN = "forbidden"
KIND_UNKNOWN = "unknown"
KIND_GU = "gu"
KIND_WU = "wu"
KIND_BAI = "bai"
REGION_KINDS = (KIND_GU, KIND_WU, KIND_BAI)
KIND_LABELS = {
    KIND_RED: "红色",
    KIND_GREEN: "绿色",
    KIND_WHITE: "白色",
    KIND_FORBIDDEN: "违禁品",
    KIND_UNKNOWN: "未知",
    KIND_GU: "谷地",
    KIND_WU: "武陵",
    KIND_BAI: "白垩洲",
}

# 分拣模式：自动按图例图标判断；颜色/地区可手动锁死（防止换位动画期间误判模式）。
MODE_AUTO = "auto"
MODE_COLOR = "color"
MODE_REGION = "region"
MODE_LABELS = {MODE_AUTO: "自动", MODE_COLOR: "颜色(初级)", MODE_REGION: "地区(中级)"}
MODE_ALIASES = {
    "auto": MODE_AUTO,
    "自动": MODE_AUTO,
    "color": MODE_COLOR,
    "颜色": MODE_COLOR,
    "颜色(初级)": MODE_COLOR,
    "初级": MODE_COLOR,
    "region": MODE_REGION,
    "地区": MODE_REGION,
    "地区(中级)": MODE_REGION,
    "中级": MODE_REGION,
}

# 地区模式图例/徽标模板匹配参数（2026-12-31 实机帧实测：地区/教学帧命中 0.99+，
# 颜色模式帧 ≤0.48；礼盒徽标正确项 0.60~0.84、错误项 ≤0.48、违禁品尖刺球 ≤0.21）
REGION_ICON_SEARCH_PAD = 0.006  # 图例行 ROI 四周外扩（屏宽比例）
REGION_LEGEND_MIN_SCORE = 0.68
REGION_BADGE_SCALES = (0.7, 0.8, 0.9, 1.0, 1.1, 1.25, 1.4, 1.55)
REGION_BADGE_MIN_SCORE = 0.38
REGION_BADGE_MARGIN = 0.05
# 地区来件里礼盒盒体都有青色丝带（实机帧 teal 占比 0.09~0.16）；违禁品（粉色毒蘑菇/
# 灰色尖刺球）没有青色丝带（0.00），据此在徽标读不出时区分「白盒/炫彩」与「违禁品」。
REGION_TEAL_MIN_RATIO = 0.03
REGION_PINK_MIN_RATIO = 0.08

# ── 任务配置键 ─────────────────────────────────────────────────────────────
CFG_PRESS_START = "投递窗口起点(屏宽比例)"
CFG_PRESS_END = "投递窗口终点(屏宽比例)"
CFG_KEY_TOP = "顶行对应按键"
CFG_KEY_MID = "中间行对应按键"
CFG_KEY_BOTTOM = "底行对应按键"
CFG_KEY_RECYCLE = "违禁品回收站按键"
CFG_KEY_DOWN = "按键按下时长(秒)"
CFG_MAX_SECONDS = "最长运行(秒)"
CFG_FIRST_GIFT_TIMEOUT = "等待首个礼盒超时(秒)"
CFG_SCREEN_TIMEOUT = "未进小游戏超时(秒)"
CFG_ACTIVATE = "自动把游戏窗口切到前台"
CFG_MODE = "分拣模式"

DEFAULT_KEYS = {
    "top": "j",
    "mid": "k",
    "bottom": "l",
    "space": "space",
}
MODE_DEFAULT = "自动"


def normalize_mode(value):
    """配置里的分拣模式（自动/颜色/地区/auto/color/region）→ 内部常量。"""
    raw = str(value if value is not None else "").strip()
    key = raw.lower()
    if key in MODE_ALIASES:
        return MODE_ALIASES[key]
    if raw in MODE_ALIASES:
        return MODE_ALIASES[raw]
    raise ValueError(f"{CFG_MODE} 不支持 {value!r}（可选：自动 / 颜色 / 地区）")


def _round_odd(value):
    """形态学核必须是正奇数；按帧高缩放后至少 3。"""
    k = max(3, int(round(value)))
    return k if k % 2 == 1 else k + 1


def screen_anchor_fractions(frame):
    """返回画面两个锚点区域的命中占比 (灰带, 黄带)；帧不可用时给 (0.0, 0.0)。

    锚点用区域像素占比而不是单点取色：有礼盒/特效压在上面时占比仍够高（实测最低
    0.485/0.611）。拆出来是给失败诊断用：超时日志能直接看到当时帧的锚点占比。
    """
    if frame is None or not hasattr(frame, "shape") or frame.ndim != 3 or frame.size == 0:
        return 0.0, 0.0
    h, w = frame.shape[:2]
    if h <= 0 or w <= 0:
        return 0.0, 0.0

    def _frac(box, matcher):
        x0, x1, y0, y1 = box
        roi = frame[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)].astype(np.int16)
        if roi.size == 0:
            return 0.0
        return float(matcher(roi).mean())

    def _gray(roi):
        mx = roi.max(axis=2)
        mn = roi.min(axis=2)
        return (mx - mn <= 14) & (mx >= 82) & (mx <= 122)

    def _tan(roi):
        blue, green, red = roi[..., 0], roi[..., 1], roi[..., 2]
        return (
            (red - green >= 8) & (red - green <= 30)
            & (green - blue >= 40) & (green - blue <= 70)
            & (red >= 150) & (red <= 190)
        )

    return _frac(GRAY_ANCHOR, _gray), _frac(TAN_ANCHOR, _tan)


def is_sorting_screen(frame):
    """当前帧是否是「分拣吧！管礼员」小游戏画面（灰带 + 黄带双锚点都够才认）。"""
    gray, tan = screen_anchor_fractions(frame)
    return gray >= ANCHOR_MIN and tan >= ANCHOR_MIN


def is_blurred_frame(frame):
    """画面是否整体虚化（失焦暂停/加载）。

    480 宽缩图 + 灰度拉普拉斯方差：实机小游戏帧 ≈3108，失焦虚化帧 ≈2.8；
    阈值 30 同时容下中度虚化（σ≈8 高斯 ≈17）。帧不可用时返回 False。
    """
    if frame is None or not hasattr(frame, "shape") or frame.ndim != 3 or frame.size == 0:
        return False
    try:
        h, w = frame.shape[:2]
        if h <= 0 or w <= 0:
            return False
        target_h = max(1, int(round(h * 480.0 / float(w))))
        small = cv2.resize(frame, (480, target_h), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        return float(cv2.Laplacian(gray, cv2.CV_64F).var()) < BLUR_LAPLACIAN_MAX
    except Exception:
        return False


# ── 前景（前台窗口）恢复 ─────────────────────────────────────────────────
def _load_win32():
    """延迟导入 pywin32：离线单测不装 pywin32 也能导入本模块，测试可整体替换本函数。"""
    import win32api
    import win32con
    import win32gui
    import win32process
    return win32api, win32con, win32gui, win32process


def get_foreground_hwnd():
    """当前前台窗口句柄；取不到返回 0。"""
    try:
        _, _, gui, _ = _load_win32()
        return int(gui.GetForegroundWindow() or 0)
    except Exception:
        return 0


def describe_window(hwnd):
    """给日志用的窗口标识：hwnd/class/title/process，取不到就省略，绝不抛异常。"""
    if not hwnd:
        return "无"
    parts = []
    try:
        parts.append(f"hwnd=0x{int(hwnd):X}")
    except Exception:
        parts.append(f"hwnd={hwnd!r}")
    try:
        _, _, gui, _ = _load_win32()
        parts.append(f"class={gui.GetClassName(hwnd)}")
        title = gui.GetWindowText(hwnd)
        if title:
            parts.append(f"title={str(title)[:40]!r}")
    except Exception:
        pass
    try:
        import psutil
        import win32process
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        if pid:
            try:
                parts.append(f"process={psutil.Process(pid).name()}")
            except Exception:
                parts.append(f"pid={pid}")
    except Exception:
        pass
    try:
        _, con, gui, _ = _load_win32()
        left, top, right, bottom = gui.GetWindowRect(int(hwnd))
        parts.append(f"rect={int(left)},{int(top)},{int(right - left)}x{int(bottom - top)}")
        owner = int(gui.GetWindow(int(hwnd), con.GW_OWNER) or 0)
        if owner:
            parts.append(f"owner=0x{owner:X}")
        root = get_root_owner(hwnd)
        if root and root != int(hwnd):
            parts.append(f"root_owner=0x{root:X}")
    except Exception:
        pass
    return " ".join(parts)


def click_window(hwnd, ratios):
    """在窗口客户区比例点真点一次鼠标左键；落点被别的窗口盖住时不点、并还原光标。

    ratios 可给单个 (x, y) 或候选列表；只在 WindowFromPoint 命中的顶层窗口
    （GetAncestor(..., GA_ROOT)）就是目标窗口本身时才发点击——点到游戏自有的平台
    窗口（如终末地 UIPlatform）只会把它激活、不能把主窗口设为前台，所以不放行。
    返回是否真的发出了点击。
    """
    try:
        api, con, gui, _ = _load_win32()
    except Exception:
        return False
    hwnd = int(hwnd or 0)
    if not hwnd:
        return False
    if isinstance(ratios, tuple) and ratios and not isinstance(ratios[0], (tuple, list)):
        ratios = [ratios]
    try:
        if not gui.IsWindow(hwnd):
            return False
        left, top, right, bottom = gui.GetClientRect(hwnd)
        cw, ch = int(right - left), int(bottom - top)
        if cw <= 0 or ch <= 0:
            return False
    except Exception:
        return False
    original_cursor = None
    with contextlib.suppress(Exception):
        original_cursor = api.GetCursorPos()
    for rx, ry in ratios:
        try:
            sx, sy = gui.ClientToScreen(hwnd, (int(cw * rx), int(ch * ry)))
            under = gui.WindowFromPoint((sx, sy))
            root = gui.GetAncestor(under, con.GA_ROOT) if under else 0
            if root != hwnd:
                continue
            api.SetCursorPos((sx, sy))
            time.sleep(0.02)
            api.mouse_event(con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
            time.sleep(0.03)
            api.mouse_event(con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
            time.sleep(0.02)
            if original_cursor is not None:
                with contextlib.suppress(Exception):
                    api.SetCursorPos(original_cursor)
            return True
        except Exception:
            continue
    return False


def _is_foreground_hwnd(gui, hwnd):
    """以 GetForegroundWindow() == hwnd 为准判断是否已在前台。"""
    try:
        return int(gui.GetForegroundWindow() or 0) == hwnd
    except Exception:
        return False


def _fg_attempt_plain(con, gui, hwnd):
    """步骤1：恢复最小化 + BringWindowToTop + SetForegroundWindow。"""
    if gui.IsIconic(hwnd):
        gui.ShowWindow(hwnd, con.SW_RESTORE)
        time.sleep(0.15)
    gui.BringWindowToTop(hwnd)
    gui.SetForegroundWindow(hwnd)


def _fg_attempt_alt(api, con, gui, hwnd):
    """步骤2：Alt 轻敲绕过前台锁（按下后必须抬起，否则后续按键会变 Alt 组合键）。"""
    api.keybd_event(con.VK_MENU, 0, 0, 0)
    try:
        time.sleep(0.02)
        gui.SetForegroundWindow(hwnd)
    finally:
        api.keybd_event(con.VK_MENU, 0, con.KEYEVENTF_KEYUP, 0)


def _fg_attempt_topmost(con, gui, hwnd):
    """步骤3：HWND_TOPMOST→HWND_NOTOPMOST 抬升（不留在置顶态）+ 置前。"""
    flags = con.SWP_NOMOVE | con.SWP_NOSIZE | con.SWP_SHOWWINDOW
    gui.SetWindowPos(hwnd, con.HWND_TOPMOST, 0, 0, 0, 0, flags)
    gui.SetWindowPos(hwnd, con.HWND_NOTOPMOST, 0, 0, 0, 0, flags)
    gui.BringWindowToTop(hwnd)
    gui.SetForegroundWindow(hwnd)


def _fg_attempt_attach(api, gui, proc, hwnd):
    """步骤4：AttachThreadInput 挂到前台线程/目标线程后置前 + SetFocus。"""
    cur = api.GetCurrentThreadId()
    fg = gui.GetForegroundWindow()
    fg_tid = proc.GetWindowThreadProcessId(fg)[0] if fg else 0
    target_tid = proc.GetWindowThreadProcessId(hwnd)[0]
    attached = []
    try:
        for tid in (fg_tid, target_tid):
            if tid and tid != cur and tid not in attached and proc.AttachThreadInput(cur, tid, True):
                attached.append(tid)
        gui.BringWindowToTop(hwnd)
        gui.SetForegroundWindow(hwnd)
        with contextlib.suppress(Exception):
            gui.SetFocus(hwnd)
    finally:
        for tid in attached:
            with contextlib.suppress(Exception):
                proc.AttachThreadInput(cur, tid, False)


def get_window_owner(hwnd):
    """窗口的 GW_OWNER（无 owner 返回 0），取不到也返回 0，绝不抛异常。"""
    try:
        _, con, gui, _ = _load_win32()
        return int(gui.GetWindow(int(hwnd or 0), con.GW_OWNER) or 0)
    except Exception:
        return 0


def get_root_owner(hwnd):
    """沿 GW_OWNER 链走到顶（最多 32 层，防 owner 成环）；无 owner 返回自身。

    终末地 PC 的平台窗口 UIPlatform（PlatformProcess.exe，Qt5158QWindowToolSaveBits）
    是游戏主窗口的 owned 窗口（MaaFramework #1646/#1706 同款结论）。不能改用
    GetAncestor(GA_ROOTOWNER)：无 WS_POPUP 的 owned 窗口 GA_ROOTOWNER 会停在自身。
    """
    cur = int(hwnd or 0)
    seen = set()
    for _ in range(32):
        if not cur or cur in seen:
            break
        seen.add(cur)
        owner = get_window_owner(cur)
        if not owner:
            break
        cur = owner
    return cur


def is_game_owned_window(hwnd, game_hwnd):
    """hwnd 是否是游戏主窗口自有的顶层窗口（owner 链根 == 游戏主窗口）。"""
    hwnd, game_hwnd = int(hwnd or 0), int(game_hwnd or 0)
    if not hwnd or not game_hwnd or hwnd == game_hwnd:
        return False
    return get_root_owner(hwnd) == get_root_owner(game_hwnd)


def get_window_exe_path(hwnd):
    """窗口所属进程的 exe 全路径；取不到返回空串。"""
    try:
        import psutil
        import win32process
        _, pid = win32process.GetWindowThreadProcessId(int(hwnd or 0))
        if pid:
            return psutil.Process(pid).exe() or ""
    except Exception:
        pass
    return ""


def is_game_platform_window(hwnd, game_hwnd):
    """hwnd 的进程是否是游戏目录里的平台辅助进程（终末地 PlatformProcess.exe 等）。

    只认 exe 在游戏目录（或子目录）且文件名含 platform 的进程，避免把崩溃弹窗
    （UnityCrashHandler64.exe）之类也当成游戏窗口（游戏内网页 overlay）。
    """
    a = get_window_exe_path(hwnd)
    b = get_window_exe_path(game_hwnd)
    if not a or not b:
        return False
    norm_a = os.path.normcase(a)
    dir_a = os.path.dirname(norm_a)
    dir_b = os.path.dirname(os.path.normcase(b))
    if not (dir_a == dir_b or dir_a.startswith(dir_b + os.sep)):
        return False
    return "platform" in os.path.basename(norm_a)


def is_game_window(hwnd, game_hwnd):
    """hwnd 是否属于游戏窗口家族：主窗口本身 / 游戏 owns 的窗口 / 游戏目录 platform 进程窗口。

    终末地「活动」等游戏内网页由 PlatformProcess.exe 的 UIPlatform 承载（owner 链根=游戏
    主窗口）。它在前台时游戏就是在前台，不能当成抢焦点的外来窗口去隐藏或顶掉。
    """
    hwnd, game_hwnd = int(hwnd or 0), int(game_hwnd or 0)
    if not hwnd or not game_hwnd:
        return False
    if hwnd == game_hwnd:
        return True
    if is_game_owned_window(hwnd, game_hwnd):
        return True
    return is_game_platform_window(hwnd, game_hwnd)


def find_game_overlay_hwnds(game_hwnd):
    """枚举可见的游戏自有顶层窗口（owner 链根=游戏主窗口或同目录 platform 进程），新到旧（z 序）。"""
    game_hwnd = int(game_hwnd or 0)
    found = []
    if not game_hwnd:
        return found
    try:
        _, _, gui, _ = _load_win32()
    except Exception:
        return found

    def _collect(hwnd, _extra):
        try:
            hwnd = int(hwnd or 0)
            if (
                hwnd and hwnd != game_hwnd and gui.IsWindowVisible(hwnd) and hwnd not in found
                and (is_game_owned_window(hwnd, game_hwnd) or is_game_platform_window(hwnd, game_hwnd))
            ):
                found.append(hwnd)
        except Exception:
            pass
        return True

    with contextlib.suppress(Exception):
        gui.EnumWindows(_collect, None)
    return found


def grab_screen_frame(hwnd=None):
    """桌面抓屏取 hwnd 客户区（所见即所得）：游戏内网页（UIPlatform）内容不在主窗口 WGC 里，
    只能抓屏幕。返回 BGR ndarray；任何失败返回 None 由调用方回退 next_frame()。"""
    try:
        from PIL import ImageGrab
    except Exception:
        return None
    try:
        _, _, gui, _ = _load_win32()
        hwnd = int(hwnd or 0)
        if not hwnd or not gui.IsWindow(hwnd):
            return None
        left, top = gui.ClientToScreen(hwnd, (0, 0))
        cr = gui.GetClientRect(hwnd)
        width, height = int(cr[2] - cr[0]), int(cr[3] - cr[1])
        if width <= 0 or height <= 0:
            return None
        screen = ImageGrab.grab(all_screens=True)
        try:
            import ctypes
            vx = int(ctypes.windll.user32.GetSystemMetrics(76))
            vy = int(ctypes.windll.user32.GetSystemMetrics(77))
        except Exception:
            vx = vy = 0
        cropped = screen.crop((left - vx, top - vy, left - vx + width, top - vy + height))
        arr = np.asarray(cropped.convert("RGB"))[:, :, ::-1]
        return np.ascontiguousarray(arr)
    except Exception:
        return None


def _vk_for_key(key):
    """把任务配置里的按键名转成 Windows 虚拟键码（只支持单字符字母数字与常见键）。"""
    k = str(key).strip().lower()
    names = {
        "space": 0x20,
        "enter": 0x0D,
        "esc": 0x1B,
        "escape": 0x1B,
        "tab": 0x09,
    }
    if k in names:
        return names[k]
    if len(k) == 1 and k.isalnum():
        return ord(k.upper())
    raise ValueError(f"不支持的按键: {key!r}")


def press_key_foreground(key, down_time=0.03):
    """直接对当前前台窗口发键盘（不经过 ok-ef EfInteraction 的「主窗口必须在前台」校验）。

    调用前必须已确认当前前台是游戏窗口家族（主窗口或 UIPlatform 这类游戏自有网页窗口），
    否则按键会落到别的程序上。返回 True 表示已发出。
    """
    api, con, _, _ = _load_win32()
    vk = _vk_for_key(key)
    scan = 0
    try:
        scan = int(api.MapVirtualKey(vk, 0) or 0)
    except Exception:
        scan = 0
    api.keybd_event(vk, scan, 0, 0)
    time.sleep(max(0.01, float(down_time)))
    api.keybd_event(vk, scan, con.KEYEVENTF_KEYUP, 0)
    return True


def _foreground_holds(gui, hwnd, duration=FOCUS_SETTLE, step=FOCUS_SETTLE_STEP):
    """duration 秒内 GetForegroundWindow() 一直等于 hwnd 才算稳定在前台。"""
    deadline = time.monotonic() + max(0.0, float(duration))
    while True:
        try:
            if int(gui.GetForegroundWindow() or 0) != hwnd:
                return False
        except Exception:
            return False
        if time.monotonic() >= deadline:
            return True
        time.sleep(step)


def activate_window(hwnd, allow_click=True, click_ratios=None):
    """把窗口稳定切到前台，以「连续 FOCUS_SETTLE 秒 GetForegroundWindow()==hwnd」为准。

    2026-12-30 23:06 实机复跑教训：终末地有游戏自有的网页窗口 UIPlatform（PlatformProcess.exe，
    活动页/小游戏画在里面），游戏主窗口被切到前台后约 0.2s 又会被它顶掉；旧代码只校验调用后
    瞬间状态，误以为切回成功，任务整局空转、0 次按键。因此这个函数只负责把「指定的游戏
    窗口」稳定切到前台（现在调用方会优先选 UIPlatform 这类可见游戏窗口，而不是硬切主窗口）：
      1) 先走用户同款激活——在客户区安全空带真点一下（点中的是主窗口本身）；
      2) 不行再逐级 API：恢复 + BringWindowToTop + SetForegroundWindow →
         Alt 轻敲 → HWND_TOPMOST 抬升 → AttachThreadInput + SetFocus；
      3) 每次尝试后都用 _foreground_holds 连续校验，中途被抢走判失败；
      4) API 后仍不稳时再真点一次兜底（API 可能把主窗口拉起又立刻被自有窗口顶掉）。
    ok-ef 的 HwndWindow.bring_to_front 在 SetForegroundWindow 被前台锁拦下时也返回
    True，所以不能信它的返回值，只认这里的稳定性校验。
    """
    try:
        api, con, gui, proc = _load_win32()
    except Exception:
        return False
    hwnd = int(hwnd or 0)
    if not hwnd:
        return False
    try:
        if not gui.IsWindow(hwnd):
            return False
        if gui.IsIconic(hwnd):
            gui.ShowWindow(hwnd, con.SW_RESTORE)
            time.sleep(0.15)
    except Exception:
        return False
    if _is_foreground_hwnd(gui, hwnd):
        return True
    ratios = click_ratios or ACTIVATE_CLICK_RATIOS
    if allow_click and click_window(hwnd, ratios) and _foreground_holds(gui, hwnd):
        return True
    steps = (
        lambda: _fg_attempt_plain(con, gui, hwnd),
        lambda: _fg_attempt_alt(api, con, gui, hwnd),
        lambda: _fg_attempt_topmost(con, gui, hwnd),
        lambda: _fg_attempt_attach(api, gui, proc, hwnd),
    )
    for step in steps:
        with contextlib.suppress(Exception):
            step()
        if _foreground_holds(gui, hwnd):
            return True
    if allow_click and click_window(hwnd, ratios) and _foreground_holds(gui, hwnd):
        return True
    return _is_foreground_hwnd(gui, hwnd)


def classify_gift(median_bgr):
    """按礼盒区域 BGR 中位数分类 → red/green/white/forbidden/unknown。

    实测各色中位数（RGB）：
    - 红（粉红波点圆盒/方盒）：(222,89,108)/(227,100,116)/(216,96,106)
    - 绿（浅绿橙结圆盒）：(181,177,64)/(177,175,64)
    - 白（白盒蓝结/浅青珠光盒）：(210,218,224)/(176,196,208)/(137,205,215)
    - 违禁品：粉色毒蘑菇箱，(222,156,181) 实测中位色（2026-12-30 实机截图），
      R > B > G 的粉紫、红蓝差远小于红色礼盒（~110）；另保留暗色(mx<165)兜底；
      其余归未知（未知同样回落按违禁品键，不漏按）。
    """
    blue, green, red = (float(v) for v in median_bgr[:3])
    mx = max(red, green, blue)
    # 违禁品（粉色毒蘑菇）：必须先于红色判断——同是红高，但蓝通道高于绿（偏粉紫）、
    # 红-蓝差 15~70 远小于红色礼盒（110 上下）。实机中位色 (222,156,181)。
    if (
        red >= 180
        and red > blue > green
        and blue - green >= 12
        and 15 <= red - blue <= 70
        and red - green >= 45
    ):
        return KIND_FORBIDDEN
    # 红色：高亮粉红（mx>=195）且红显著高于绿蓝；门槛收紧避免把棕色违禁品/黄底误判红
    if mx >= 195 and red >= 185 and red - green >= 60 and red - blue >= 50:
        return KIND_RED
    # 绿色（黄绿）：蓝通道很低，绿蓝差/红蓝差都 >=75（浅黄底色只有 ~55/70，不会误中）
    if mx >= 140 and green >= 130 and green - blue >= 75 and red - blue >= 75 and abs(red - green) <= 70:
        return KIND_GREEN
    # 白色/浅青珠光盒：高亮、偏冷（蓝≥红）且三通道差都不大；紫/杂色落未知
    if mx >= 180 and blue >= red and abs(red - green) <= 80 and abs(green - blue) <= 80:
        return KIND_WHITE
    if mx < 165:
        return KIND_FORBIDDEN
    return KIND_UNKNOWN


def detect_gifts(frame):
    """从一帧里检出传送带上的礼盒列表（按盒心 x 从左到右排序）。

    返回每项：{"cx","cy"(屏宽/高比例), "bbox"(px), "area", "rgb"(中位数 RGB), "kind"}。
    以礼盒上方一行逐列做背景基准，能同时压住深灰段与浅黄渐变段两种底色；
    形态学 + 面积/宽高门槛把传送带线条、特效碎片滤掉。
    """
    if frame is None or not hasattr(frame, "shape") or frame.ndim != 3 or frame.size == 0:
        return []
    h, w = frame.shape[:2]
    ref_y0 = int(REF_Y0 * h)
    ref_y1 = max(ref_y0 + 1, int(REF_Y1 * h))
    # 每列背景色：竖直方向取中位数，抗单行噪声
    ref = np.median(frame[ref_y0:ref_y1].astype(np.int16), axis=0).astype(np.int16)

    x0, x1 = int(ITEM_X0 * w), int(ITEM_X1 * w)
    y0, y1 = int(ITEM_Y0 * h), int(ITEM_Y1 * h)
    if x1 <= x0 or y1 <= y0:
        return []
    roi = frame[y0:y1, x0:x1].astype(np.int16)
    ref_roi = ref[None, x0:x1, :]
    diff = np.abs(roi - ref_roi).max(axis=2)
    chroma = np.maximum(
        np.abs((roi[..., 1] - roi[..., 0]) - (ref_roi[..., 1] - ref_roi[..., 0])),
        np.abs((roi[..., 2] - roi[..., 1]) - (ref_roi[..., 2] - ref_roi[..., 1])),
    )
    mask = ((diff > DIFF_THRESHOLD) | (chroma > CHROMA_THRESHOLD)).astype(np.uint8)

    close_k = _round_odd(0.0065 * h)  # 1079p 下 7x7
    open_k = _round_odd(0.0045 * h)   # 1079p 下 5x5
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((close_k, close_k), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((open_k, open_k), np.uint8))

    count, labels, stats, centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)
    frame_area = float(h * w)
    gifts = []
    for label in range(1, count):
        x, y, bw, bh, area = (int(v) for v in stats[label])
        if area < MIN_AREA_RATIO * frame_area or area > MAX_AREA_RATIO * frame_area:
            continue
        if bw < MIN_W_RATIO * w or bh < MIN_H_RATIO * h:
            continue
        if bw > MAX_W_RATIO * w or bh > MAX_H_RATIO * h:
            continue
        ys, xs = np.where(labels == label)
        pixels = frame[y0 + ys, x0 + xs]
        med_bgr = np.median(pixels, axis=0)
        gifts.append({
            "cx": float(x0 + centroids[label][0]) / float(w),
            "cy": float(y0 + centroids[label][1]) / float(h),
            "bbox": (x0 + x, y0 + y, bw, bh),
            "area": area,
            "rgb": (int(med_bgr[2]), int(med_bgr[1]), int(med_bgr[0])),
            "kind": classify_gift(med_bgr),
        })
    gifts.sort(key=lambda item: item["cx"])
    return gifts


def detect_cool_gifts(frame):
    """二次检测：白色/炫彩礼盒的「冷色盒体」（蓝通道高的白/蓝紫像素）。

    2026-12-31 实机 COMBO TIME：一列炫彩礼盒的放射光把主差分掩码连成一个宽 394px 的大块
    （超过 MAX_W_RATIO 被整块丢掉），三只盒子全部漏检。这里单独按盒体颜色取连通域：
    放射光/黄底都是暖色（B 低），盒体白/蓝紫（B>=155 且 B>=R）被完整留下。
    """
    if frame is None or not hasattr(frame, "shape") or frame.ndim != 3 or frame.size == 0:
        return []
    h, w = frame.shape[:2]
    if h <= 0 or w <= 0:
        return []
    x0, x1 = int(ITEM_X0 * w), int(ITEM_X1 * w)
    y0, y1 = int(ITEM_Y0 * h), int(ITEM_Y1 * h)
    if x1 <= x0 or y1 <= y0:
        return []
    roi = frame[y0:y1, x0:x1].astype(np.int16)
    blue, green, red = roi[..., 0], roi[..., 1], roi[..., 2]
    mask = ((blue >= COOL_B_MIN) & (blue >= red) & (red + green + blue >= COOL_SUM_MIN)).astype(np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    count, labels, stats, centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)
    frame_area = float(h * w)
    out = []
    for label in range(1, count):
        x, y, bw, bh, area = (int(v) for v in stats[label])
        if area < COOL_AREA_RATIO[0] * frame_area or area > COOL_AREA_RATIO[1] * frame_area:
            continue
        if bw < COOL_W_RATIO[0] * w or bw > COOL_W_RATIO[1] * w:
            continue
        if bh < COOL_H_RATIO[0] * h or bh > COOL_H_RATIO[1] * h:
            continue
        ys, xs = np.where(labels == label)
        pixels = frame[y0 + ys, x0 + xs]
        med_bgr = np.median(pixels, axis=0)
        kind = classify_gift(med_bgr)
        if kind == KIND_FORBIDDEN:
            continue
        out.append({
            "cx": float(x0 + centroids[label][0]) / float(w),
            "cy": float(y0 + centroids[label][1]) / float(h),
            "bbox": (x0 + x, y0 + y, bw, bh),
            "area": area,
            "rgb": (int(med_bgr[2]), int(med_bgr[1]), int(med_bgr[0])),
            "kind": kind,
            "source": "cool",
        })
    out.sort(key=lambda item: item["cx"])
    return out


_REGION_TEMPLATES = None


def _decode_png_b64(raw):
    data = np.frombuffer(base64.b64decode(raw), np.uint8)
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


def _region_templates():
    """懒解码内嵌的地区图例图标模板与礼盒徽标模板（键 gu/wu/bai）。"""
    global _REGION_TEMPLATES
    if _REGION_TEMPLATES is None:
        _REGION_TEMPLATES = {
            "icon": {k: _decode_png_b64(raw) for k, raw in REGION_ICON_TPL_B64.items()},
            "badge": {k: _decode_png_b64(raw) for k, raw in REGION_BADGE_TPL_B64.items()},
        }
    return _REGION_TEMPLATES


def _mapping_mode(mapping):
    """图例映射属于哪种模式：值全是地区 → region；全是颜色 → color；否则 None。"""
    if not mapping:
        return None
    kinds = set(mapping.values())
    if kinds <= set(REGION_KINDS):
        return MODE_REGION
    if kinds <= {KIND_RED, KIND_GREEN, KIND_WHITE}:
        return MODE_COLOR
    return None


def _region_legend_mapping(frame):
    """读地区模式图例（三行图标 → 谷地/武陵/白垩洲），读不出返回 None。

    地区模式三行图标是带棕边的地区徽标（兔耳/兽头/树冠），不是颜色模式的纯色几何图标；
    用内嵌徽标模板在 LEGEND_ROWS 图例区做 TM_CCOEFF_NORMED（ROI 四周外扩允许行内位移），
    三行必须恰好是 gu/wu/bai 各一个且都够置信，否则视为图例换位动画/遮挡/不是地区模式。
    """
    if frame is None or not hasattr(frame, "shape") or frame.ndim != 3 or frame.size == 0:
        return None
    h, w = frame.shape[:2]
    if h <= 0 or w <= 0:
        return None
    templates = _region_templates()["icon"]
    scale = float(w) / 1920.0
    pad = max(2, int(round(REGION_ICON_SEARCH_PAD * w)))
    mapping = {}
    for row, (fx0, fx1, fy0, fy1) in LEGEND_ROWS:
        x0, x1 = int(round(fx0 * w)), int(round(fx1 * w))
        y0, y1 = int(round(fy0 * h)), int(round(fy1 * h))
        rx0, ry0 = max(0, x0 - pad), max(0, y0 - pad)
        rx1, ry1 = min(w, x1 + pad), min(h, y1 + pad)
        roi = frame[ry0:ry1, rx0:rx1]
        if roi.size == 0:
            return None
        best_kind, best_score = None, -1.0
        for kind, tpl in templates.items():
            if tpl is None:
                continue
            tw = max(4, int(round(tpl.shape[1] * scale)))
            th = max(4, int(round(tpl.shape[0] * scale)))
            if tw > roi.shape[1] or th > roi.shape[0]:
                continue
            t = cv2.resize(tpl, (tw, th), interpolation=cv2.INTER_AREA)
            score = float(cv2.matchTemplate(roi, t, cv2.TM_CCOEFF_NORMED).max())
            if score > best_score:
                best_kind, best_score = kind, score
        if best_kind is None or best_score < REGION_LEGEND_MIN_SCORE:
            return None
        mapping[row] = best_kind
    if sorted(mapping.values()) != sorted(REGION_KINDS):
        return None
    return mapping


def _region_legend_color_mapping(frame):
    """颜色模式图例：绿/红像素占比，其余为白；三行必须恰好 {red, green, white}。"""
    if frame is None or not hasattr(frame, "shape") or frame.ndim != 3 or frame.size == 0:
        return None
    h, w = frame.shape[:2]
    if h <= 0 or w <= 0:
        return None
    mapping = {}
    for row, (fx0, fx1, fy0, fy1) in LEGEND_ROWS:
        x0, x1 = int(round(fx0 * w)), int(round(fx1 * w))
        y0, y1 = int(round(fy0 * h)), int(round(fy1 * h))
        if x1 <= x0 or y1 <= y0:
            return None
        roi = frame[y0:y1, x0:x1].astype(np.int16)
        if roi.size == 0:
            return None
        blue, green, red = roi[..., 0], roi[..., 1], roi[..., 2]
        area = float(roi.shape[0] * roi.shape[1])
        green_px = int(
            ((green > 140) & (red > 130) & (blue < 115) & ((green - blue) > 55) & ((red - blue) > 55)).sum()
        )
        red_px = int(((red > 170) & (green < 140) & (blue < 140) & ((red - green) > 50)).sum())
        if green_px >= LEGEND_COLOR_MIN_RATIO * area:
            mapping[row] = KIND_GREEN
        elif red_px >= LEGEND_COLOR_MIN_RATIO * area:
            mapping[row] = KIND_RED
        else:
            mapping[row] = KIND_WHITE
    if sorted(mapping.values()) != sorted((KIND_RED, KIND_GREEN, KIND_WHITE)):
        return None
    return mapping


def read_legend_mapping(frame, mode=MODE_AUTO):
    """读三行收货口图例图标 → {"top": kind, ...}；读不出/重复时返回 None。

    2026-12-31 实机：三行（J/K/L）会在一局内换位（Combo 满后），所以必须在每次按键的
    同一帧读图例，不能把「颜色→按键」写死。
    - mode="color"：只读颜色模式（绿/红像素占比 + 其余为白）；
    - mode="region"：只读地区模式（兔耳/兽头/树冠徽标模板匹配）；
    - mode="auto"（默认）：先试地区徽标（颜色模式帧对地区模板 ≤0.48，不会误中），
      读不出再按颜色模式读。
    """
    if frame is None or not hasattr(frame, "shape") or frame.ndim != 3 or frame.size == 0:
        return None
    if mode == MODE_REGION:
        return _region_legend_mapping(frame)
    if mode == MODE_COLOR:
        return _region_legend_color_mapping(frame)
    region = _region_legend_mapping(frame)
    if region is not None:
        return region
    return _region_legend_color_mapping(frame)


def _region_gift_stats(frame, bbox):
    """礼盒 bbox 内的青色丝带占比 / 粉色占比（读不出徽标时区分礼盒与违禁品）。"""
    h, w = frame.shape[:2]
    bx, by, bw, bh = (float(v) for v in bbox[:4])
    x0 = max(0, int(round(bx)))
    y0 = max(0, int(round(by)))
    x1 = min(w, int(round(bx + bw)))
    y1 = min(h, int(round(by + bh)))
    if x1 <= x0 or y1 <= y0:
        return 0.0, 0.0
    roi = frame[y0:y1, x0:x1].astype(np.int16)
    blue, green, red = roi[..., 0], roi[..., 1], roi[..., 2]
    teal = float(((blue > 140) & (blue > red + 15) & (green > red + 5)).mean())
    pink = float(((red > 150) & (red > blue + 12) & (red > green + 15) & (blue > 80)).mean())
    return teal, pink


def classify_region_badge(frame, bbox):
    """在礼盒 bbox 内找地区徽标（多尺度模板匹配）→ (kind, score)；不置信返回 (None, best)。

    徽标在礼盒正面下半部（实机/教学帧：徽标中心 ≈ 盒宽 0.52 / 盒高 0.70），在 bbox 的
    x 0.02~0.98、y 0.28~1.04 区域里用内嵌三张徽标模板逐尺度匹配；取最高分且与第二名
    拉开 REGION_BADGE_MARGIN 才认，防止徽标被特效/丝带遮住时乱按。
    """
    if frame is None or not hasattr(frame, "shape") or frame.ndim != 3 or frame.size == 0:
        return None, 0.0
    h, w = frame.shape[:2]
    if h <= 0 or w <= 0:
        return None, 0.0
    try:
        bx, by, bw, bh = (float(v) for v in bbox[:4])
    except (TypeError, ValueError):
        return None, 0.0
    if bw <= 0 or bh <= 0:
        return None, 0.0
    x0 = max(0, int(round(bx + 0.02 * bw)))
    x1 = min(w, int(round(bx + 0.98 * bw)))
    y0 = max(0, int(round(by + 0.28 * bh)))
    y1 = min(h, int(round(by + 1.04 * bh)))
    if x1 - x0 < 8 or y1 - y0 < 8:
        return None, 0.0
    roi = frame[y0:y1, x0:x1]
    scale = float(w) / 1920.0
    scores = {}
    for kind, tpl in _region_templates()["badge"].items():
        if tpl is None:
            continue
        best = -1.0
        for s in REGION_BADGE_SCALES:
            tw = max(4, int(round(tpl.shape[1] * scale * s)))
            th = max(4, int(round(tpl.shape[0] * scale * s)))
            if tw > roi.shape[1] or th > roi.shape[0]:
                continue
            t = cv2.resize(tpl, (tw, th), interpolation=cv2.INTER_AREA)
            best = max(best, float(cv2.matchTemplate(roi, t, cv2.TM_CCOEFF_NORMED).max()))
        scores[kind] = best
    if not scores:
        return None, 0.0
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    best_kind, best_score = ranked[0]
    second = ranked[1][1] if len(ranked) > 1 else -1.0
    if best_score >= REGION_BADGE_MIN_SCORE and best_score - second >= REGION_BADGE_MARGIN:
        return best_kind, best_score
    return None, max(0.0, best_score)


def classify_region_gift(frame, gift):
    """地区模式礼盒分类 → (kind, score)。

    1) 先按礼盒正面地区徽标模板匹配 → gu/wu/bai；
    2) 徽标读不出：有青色丝带（盒体/炫彩）→ unknown（按顶行普通口，炫彩可投任一普通口）；
       无青色丝带（粉色毒蘑菇/灰色尖刺球等违禁品）→ forbidden（回收站空格）。
    """
    bbox = gift.get("bbox")
    kind, score = classify_region_badge(frame, bbox)
    if kind is not None:
        return kind, score
    try:
        teal, pink = _region_gift_stats(frame, bbox)
    except Exception:  # noqa: BLE001 - bbox/帧异常按未知处理，不抛
        return KIND_UNKNOWN, 0.0
    if pink >= REGION_PINK_MIN_RATIO:
        return KIND_FORBIDDEN, 0.0
    if teal >= REGION_TEAL_MIN_RATIO:
        return KIND_UNKNOWN, 0.0
    return KIND_FORBIDDEN, 0.0


def detect_all_gifts(frame, mode=MODE_COLOR):
    """主差分检测 + 冷色盒体二次检测合并（同位置只保留主检测结果）。

    mode="region" 时再按礼盒正面地区徽标改写 kind（gu/wu/bai/forbidden/unknown）。
    """
    if frame is None or not hasattr(frame, "shape") or frame.ndim != 3 or frame.size == 0:
        return []
    gifts = detect_gifts(frame)
    for gift in gifts:
        gift["source"] = "main"
    for extra in detect_cool_gifts(frame):
        if not any(abs(extra["cx"] - gift["cx"]) < 0.035 for gift in gifts):
            gifts.append(extra)
    if mode == MODE_REGION:
        for gift in gifts:
            kind, score = classify_region_gift(frame, gift)
            gift["kind"] = kind
            gift["region_score"] = round(float(score), 3)
    gifts.sort(key=lambda item: item["cx"])
    return gifts


class LegendTracker:
    """把逐帧读到的图例映射收敛成稳定映射；换位动画中先把稳定映射清空。

    - 单帧 None（图例被遮挡/按钮特效）不破坏已稳定映射；
    - 读到合法但与当前稳定映射不同的排列 → 立即清空（动画中间排列不能拿来按），
      连续 min_frames 帧一致后才换上新映射；
    - changes 记录换位次数，供日志/测试观察。
    """

    def __init__(self, min_frames=LEGEND_MIN_FRAMES):
        self.min_frames = max(1, int(min_frames))
        self.stable = None
        self.last = None
        self.streak = 0
        self.changes = 0
        self.mode = None

    def update(self, mapping):
        if mapping is None:
            self.last = None
            self.streak = 0
            return self.stable
        if mapping == self.last:
            self.streak += 1
        else:
            self.last = mapping
            self.streak = 1
            if mapping != self.stable:
                self.stable = None
        if self.streak >= self.min_frames and mapping != self.stable:
            self.stable = dict(mapping)
            self.streak = 0
            self.changes += 1
            self.mode = _mapping_mode(self.stable)
        return self.stable


_RESULT_TEMPLATES = None


def _result_templates():
    """懒解码内嵌的结算页按钮模板（960x540 坐标）；返回 {"success": img, "failure": img}。"""
    global _RESULT_TEMPLATES
    if _RESULT_TEMPLATES is None:
        templates = {}
        for name, raw in (("success", RESULT_OK_TPL_B64), ("failure", RESULT_FAIL_TPL_B64)):
            data = np.frombuffer(base64.b64decode(raw), np.uint8)
            templates[name] = cv2.imdecode(data, cv2.IMREAD_COLOR)
        _RESULT_TEMPLATES = templates
    return _RESULT_TEMPLATES


def detect_result_screen(frame):
    """识别结算页：返回 "success"（通关成功）/"failure"（通关失败）/ None。

    结算页右下按钮：通关成功是「下一关」，通关失败是「重新开始」；把整帧缩到 960x540，
    在底部按钮搜索区与两张内嵌模板做 TM_CCOEFF_NORMED（实机命中 ≈0.94，非结算帧 ≤0.15）。
    通关后不再用锚点/空场收尾——COMBO TIME 时灰+黄锚点本身就会失效。
    """
    if frame is None or not hasattr(frame, "shape") or frame.ndim != 3 or frame.size == 0:
        return None
    try:
        small = cv2.resize(frame, (960, 540), interpolation=cv2.INTER_AREA)
        area = small[RESULT_SEARCH_Y[0]:RESULT_SEARCH_Y[1], RESULT_SEARCH_X[0]:RESULT_SEARCH_X[1]]
        scores = {}
        for name, template in _result_templates().items():
            if template is None or area.shape[0] < template.shape[0] or area.shape[1] < template.shape[1]:
                continue
            scores[name] = float(cv2.matchTemplate(area, template, cv2.TM_CCOEFF_NORMED).max())
    except Exception:  # noqa: BLE001 - 帧异常按非结算处理，主循环继续
        return None
    if not scores:
        return None
    best = max(scores, key=scores.get)
    if scores[best] < RESULT_MATCH_THRESHOLD:
        return None
    return best


class SortingTracker:
    """把逐帧检出的礼盒连成轨迹，礼盒进入投递窗口时按一次。

    2026-12-31 实机：礼盒从左往右走，盒心进入右侧黄色分拣区（press_start..press_end）才按；
    - 盒心 < press_start：还没到，不按；
    - press_start <= cx <= press_end：发 press（每轨一次）；key_resolver 返回 None 时本帧
      不按也不标记，下一帧仍在窗口内会重试（图例换位动画中不拿旧映射乱按）；
    - cx > press_end 且还没按：记 too_late 跳过（不补按，晚按同样扣心）；
    - 轨迹匹配按位置最近邻（同色/异色都能续轨，避免识别抖动拆成两条轨重复按）；
    - 超过 ttl 没再出现 → 丢弃轨迹。
    """

    def __init__(self, press_start=DEFAULT_PRESS_START, press_end=DEFAULT_PRESS_END,
                 match_dx=MATCH_DX, ttl=TRACK_TTL):
        self.press_start = float(press_start)
        self.press_end = float(press_end)
        self.match_dx = float(match_dx)
        self.ttl = float(ttl)
        self._next_id = 1
        self.tracks = []
        self.total_presses = 0

    def update(self, gifts, now, key_resolver=None):
        events = []
        self.tracks = [t for t in self.tracks if now - t["last_seen"] <= self.ttl]
        used = set()
        # 从右往左处理：优先按最靠右（最接近离开传送带）的那件
        for gift in sorted(gifts, key=lambda g: -g["cx"]):
            best = None
            best_dx = None
            for track in self.tracks:
                if id(track) in used:
                    continue
                dx = abs(gift["cx"] - track["cx"])
                if dx > self.match_dx:
                    continue
                if best_dx is None or dx < best_dx:
                    best, best_dx = track, dx
            if best is not None:
                used.add(id(best))
                best.update(cx=gift["cx"], cy=gift["cy"], kind=gift["kind"], rgb=gift["rgb"],
                            bbox=gift["bbox"], last_seen=now, source=gift.get("source"))
                track = best
            else:
                track = {
                    "id": self._next_id,
                    "cx": gift["cx"],
                    "cy": gift["cy"],
                    "kind": gift["kind"],
                    "rgb": gift["rgb"],
                    "bbox": gift["bbox"],
                    "source": gift.get("source"),
                    "pressed": False,
                    "skipped": False,
                    "created": now,
                    "last_seen": now,
                }
                self._next_id += 1
                self.tracks.append(track)
                used.add(id(track))
            if track["pressed"] or track["skipped"]:
                continue
            if track["cx"] >= self.press_start:
                if track["cx"] <= self.press_end:
                    key = key_resolver(track["kind"]) if key_resolver is not None else None
                    if key_resolver is not None and key is None:
                        continue
                    track["pressed"] = True
                    self.total_presses += 1
                    events.append({
                        "event": "press",
                        "track_id": track["id"],
                        "kind": track["kind"],
                        "key": key,
                        "cx": track["cx"],
                        "rgb": track["rgb"],
                        "bbox": track["bbox"],
                        "source": track.get("source"),
                    })
                else:
                    track["skipped"] = True
                    events.append({
                        "event": "too_late",
                        "track_id": track["id"],
                        "kind": track["kind"],
                        "cx": track["cx"],
                        "rgb": track["rgb"],
                        "bbox": track["bbox"],
                        "source": track.get("source"),
                    })
        return events


class GiftSortingTask(Common):
    """「分拣吧！管礼员」小游戏自动分拣（初级·颜色规则 / 中级·地区规则）。

    2026-12-31 实机：礼盒从左往右走，进入右侧黄色分拣区（默认 0.585W~0.672W）才按；
    三行收货口 J/K/L 会在一局内换位（Combo 满后），每帧读右侧图例图标，因此任务配置的
    是「行→按键」而不是「颜色→按键」；违禁品回收站固定最下方空格。COMBO TIME 的炫彩礼盒
    列车由冷色盒体二次检测拆开，未知色/炫彩按顶行普通口。中级地区模式：右上三行图例
    换成兔耳=谷地/兽头=武陵/树冠=白垩洲徽标（同样会换位），礼盒按正面徽标分类，粉色蘑菇/
    灰色尖刺球=违禁品（回收站空格）；分拣模式默认「自动」按图例图标自动区分颜色/地区。
    回合结束只认结算页（按钮模板），通关成功落 SUCCESS、通关失败落 FAIL。
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "分拣吧！管礼员"
        self.description = (
            "「幸运萝卜」的妙趣游乐→分拣吧！管礼员小游戏（初级·颜色规则 / 中级·地区规则）："
            "礼盒从左往右走，盒心进入右侧黄色分拣区时按对应按键；每帧读取右侧三行图例"
            "（行会在一局内换位），分拣模式默认自动区分颜色/地区（地区按礼盒正面徽标："
            "谷地/武陵/白垩洲，违禁品走回收站）；自动识别通关/失败结算页。请先手动进入"
            "小游戏并开始对局再运行本任务；不在小游戏画面时绝不发分拣按键"
            "（游戏失焦会自动切回游戏窗口；画面虚化时点击一次尝试继续）。"
        )
        self.group_name = "趣味活动"
        self.default_config = {
            CFG_MODE: MODE_DEFAULT,
            CFG_PRESS_START: DEFAULT_PRESS_START,
            CFG_PRESS_END: DEFAULT_PRESS_END,
            CFG_KEY_TOP: DEFAULT_KEYS["top"],
            CFG_KEY_MID: DEFAULT_KEYS["mid"],
            CFG_KEY_BOTTOM: DEFAULT_KEYS["bottom"],
            CFG_KEY_RECYCLE: DEFAULT_KEYS["space"],
            CFG_KEY_DOWN: 0.03,
            CFG_MAX_SECONDS: 160,
            CFG_FIRST_GIFT_TIMEOUT: 20.0,
            CFG_SCREEN_TIMEOUT: 15.0,
            CFG_ACTIVATE: True,
        }
        self.config_description = {
            CFG_MODE: "分拣模式：自动（按右上图例图标自动区分颜色/地区，默认）/ 颜色（初级）/ 地区（中级）。",
            CFG_PRESS_START: "礼盒盒心（x/屏宽）进入右侧黄色分拣区的起点，默认 0.585W；早于该值不按。",
            CFG_PRESS_END: "投递窗口终点，默认 0.672W；盒心超过它仍未按会记漏按（不补按）。",
            CFG_KEY_TOP: "顶行收货口按键（图例最上面一行），默认 j。",
            CFG_KEY_MID: "中间行收货口按键，默认 k。",
            CFG_KEY_BOTTOM: "底行收货口按键，默认 l。",
            CFG_KEY_RECYCLE: "最下方违禁品回收站按键，默认 space（不参与换位）。",
            CFG_KEY_DOWN: "每次按键按下的持续时间（秒），太短游戏可能收不到。",
            CFG_MAX_SECONDS: "单次运行最长时间（秒），需覆盖 120s 对局 + 倒计时 + 结算页。",
            CFG_FIRST_GIFT_TIMEOUT: "检测到小游戏画面后多少秒还没出现礼盒则判失败（防止没开始对局空转）。",
            CFG_SCREEN_TIMEOUT: "启动后多少秒内没检测到小游戏画面/图例则判失败（失焦/加载期间会自动抢回前台并等待）。",
            CFG_ACTIVATE: "自动把终末地窗口切回前台并保持在前台（失焦时小游戏会暂停/虚化，按键也收不到）；关闭后不抢前台、不点恢复。",
        }
        self._pressed = {}
        self._problems = []
        self._last_game_fg = 0

    # ── 配置读取 ─────────────────────────────────────────────
    def _read_settings(self):
        mode = normalize_mode(self.config.get(CFG_MODE, MODE_DEFAULT))
        press_start = float(self.config.get(CFG_PRESS_START, DEFAULT_PRESS_START))
        press_end = float(self.config.get(CFG_PRESS_END, DEFAULT_PRESS_END))
        if not (0.20 <= press_start < press_end <= 0.80):
            raise ValueError(
                f"{CFG_PRESS_START}/{CFG_PRESS_END} 必须满足 0.20<=起点<终点<=0.80，"
                f"当前 {press_start}~{press_end}"
            )
        keys = {
            "top": str(self.config.get(CFG_KEY_TOP, DEFAULT_KEYS["top"])).strip().lower(),
            "mid": str(self.config.get(CFG_KEY_MID, DEFAULT_KEYS["mid"])).strip().lower(),
            "bottom": str(self.config.get(CFG_KEY_BOTTOM, DEFAULT_KEYS["bottom"])).strip().lower(),
            "space": str(self.config.get(CFG_KEY_RECYCLE, DEFAULT_KEYS["space"])).strip().lower(),
        }
        empty = [name for name, key in keys.items() if not key]
        if empty:
            raise ValueError(f"按键配置为空: {empty}")
        down_time = max(0.01, float(self.config.get(CFG_KEY_DOWN, 0.03)))
        max_seconds = max(10.0, float(self.config.get(CFG_MAX_SECONDS, 160)))
        first_gift_timeout = max(3.0, float(self.config.get(CFG_FIRST_GIFT_TIMEOUT, 20.0)))
        screen_timeout = max(1.0, float(self.config.get(CFG_SCREEN_TIMEOUT, 15.0)))
        return {
            "mode": mode,
            "press_start": press_start,
            "press_end": press_end,
            "keys": keys,
            "down_time": down_time,
            "max_seconds": max_seconds,
            "first_gift_timeout": first_gift_timeout,
            "screen_timeout": screen_timeout,
        }

    def _resolve_sort_key(self, kind, mapping, settings):
        """把礼盒类别 + 当前图例映射解析成按键；映射未就绪返回 None（调用方本帧不按）。"""
        keys = settings["keys"]
        if kind == KIND_FORBIDDEN:
            return keys["space"]
        if kind in (KIND_RED, KIND_GREEN, KIND_WHITE) or kind in REGION_KINDS:
            if not mapping:
                return None
            for row, mapped in mapping.items():
                if mapped == kind:
                    return keys.get(row)
            return None
        # 未知/炫彩礼盒：任一普通口都行，按顶行（2026-12-31 实机：炫彩投普通口不扣心）
        return keys["top"]

    def _send_sort_key(self, kind, settings, mapping=None):
        key = self._resolve_sort_key(kind, mapping, settings)
        if key is None:
            return None
        self._press_key_foreground(key, settings["down_time"])
        return key

    def _press_key_foreground(self, key, down_time):
        """直接向前台游戏窗口发按键；前台不是游戏窗口家族时跳过（避免误按到 ok-ef/桌面）。

        不用 ok-ef 的 self.send_key：EfInteraction 只认主窗口 (Endfield hwnd) 在前台，
        而活动页/小游戏画在 UIPlatform（游戏自有网页窗口）时按键会被它拒掉
        （key_down_rejections），所以改为校验「前台是游戏窗口家族」后直接发键。
        """
        game_hwnd = self._game_hwnd()
        fg = get_foreground_hwnd()
        if not game_hwnd or not fg or not is_game_window(fg, game_hwnd):
            self.log_warning(
                f"按键 {key!r} 跳过：前台不是游戏窗口（当前前台: {describe_window(fg)}）"
            )
            return False
        try:
            return press_key_foreground(key, down_time)
        except Exception as exc:  # noqa: BLE001 - 按键失败记日志不抛
            self.log_warning(f"按键 {key!r} 发送失败: {exc}")
            return False

    def _grab_frame(self):
        """取一帧：前台是主窗口走 ok-ef WGC；前台是游戏自有网页窗口（UIPlatform）用桌面抓屏。

        UIPlatform 内容不在主窗口 WGC 帧里（主窗口只有背后虚化的活动页），必须抓屏幕上的
        实际画面；抓屏失败再回退 ok-ef 帧。
        """
        game_hwnd = self._game_hwnd()
        fg = get_foreground_hwnd()
        if game_hwnd and fg and fg != game_hwnd and is_game_window(fg, game_hwnd):
            try:
                frame = grab_screen_frame(fg)
            except Exception:
                frame = None
            if frame is not None:
                return frame
        return self.next_frame()

    # ── 窗口前台（失焦恢复）─────────────────────────────────────
    def _game_hwnd(self):
        """游戏窗口句柄（int）；拿不到返回 0。"""
        info = getattr(self, "hwnd", None)
        if info is None:
            return 0
        if isinstance(info, int):
            return info
        try:
            return int(getattr(info, "hwnd", 0) or 0)
        except Exception:
            return 0

    def _game_is_foreground(self):
        """游戏是否在前台：前台窗口属于游戏窗口家族（主窗口 / 游戏自有网页窗口等）。

        终末地「活动」等游戏内网页由 PlatformProcess.exe 的 UIPlatform 承载（owner 链根=
        游戏主窗口）；它在前台就是游戏在前台，不能当抢焦点的外来窗口处理。
        """
        hwnd = self._game_hwnd()
        if hwnd:
            fg = get_foreground_hwnd()
            if is_game_window(fg, hwnd):
                self._last_game_fg = fg
                return True
            return False
        info = getattr(self, "hwnd", None)
        checker = getattr(info, "is_foreground", None)
        if callable(checker):
            with contextlib.suppress(Exception):
                return bool(checker())
        return False

    def _game_activation_targets(self, main_hwnd):
        """切前台的目标顺序：上次在前台的游戏窗口 → 可见的游戏自有窗口 → 游戏主窗口。"""
        targets = []
        last = int(getattr(self, "_last_game_fg", 0) or 0)
        if last and is_game_window(last, main_hwnd):
            targets.append(last)
        for overlay in find_game_overlay_hwnds(main_hwnd):
            if overlay not in targets:
                targets.append(overlay)
        if main_hwnd not in targets:
            targets.append(main_hwnd)
        return targets

    def _bring_game_to_foreground(self):
        """把游戏窗口稳定切回前台；返回是否已稳定在前台。

        以「GetForegroundWindow() 是游戏窗口家族」为准（UIPlatform 这类游戏自有网页窗口
        也算游戏在前台）。失焦时按 _game_activation_targets 顺序切回：优先上次在前台的
        游戏窗口/可见的游戏自有窗口（如 UIPlatform，不盲点网页），最后才是主窗口
        （可用真实点击激活）。**绝不隐藏任何游戏窗口**。每次以连续 FOCUS_SETTLE 秒为准，
        不信 bring_to_front 的返回值。
        """
        hwnd = self._game_hwnd()
        if not hwnd:
            return False
        if self._game_is_foreground():
            return True
        for target in self._game_activation_targets(hwnd):
            try:
                if activate_window(target, allow_click=(target == hwnd)) and self._game_is_foreground():
                    return True
            except Exception:
                continue
        try:
            self.ensure_in_front()
        except Exception as exc:  # noqa: BLE001 - 切前台失败继续走 win32 兜底
            self.log_warning(f"ensure_in_front 失败（继续 win32 兜底）: {exc}")
        if self._game_foreground_holds(hwnd):
            return True
        return self._game_is_foreground()

    def _game_foreground_holds(self, hwnd, duration=None):
        """duration 秒内 GetForegroundWindow() 是否一直是游戏窗口家族。"""
        try:
            _, _, gui, _ = _load_win32()
        except Exception:
            return False
        deadline = time.monotonic() + (FOCUS_SETTLE if duration is None else float(duration))
        while True:
            try:
                fg = int(gui.GetForegroundWindow() or 0)
                if not is_game_window(fg, hwnd):
                    return False
            except Exception:
                return False
            if time.monotonic() >= deadline:
                return True
            time.sleep(FOCUS_SETTLE_STEP)

    def _click_to_resume(self):
        """失焦暂停后画面虚化：在主窗口中央真点一次尝试「点击继续」。

        前台是游戏自有网页窗口（UIPlatform 活动页）时不盲点：网页内容不是失焦暂停，
        乱点可能点到活动页按钮。
        """
        hwnd = self._game_hwnd()
        if not hwnd:
            return False
        fg = get_foreground_hwnd()
        if fg and fg != hwnd and is_game_window(fg, hwnd):
            return False
        return click_window(hwnd, RESUME_CLICK_RATIO)

    def _log_start_focus(self):
        """启动时把游戏切回前台并记日志（含切前的前台窗口，便于事后定位谁抢了焦点）。"""
        before = get_foreground_hwnd()
        if self._bring_game_to_foreground():
            if before == self._game_hwnd() or is_game_window(before, self._game_hwnd()):
                self.log_info("游戏窗口已在前台")
            else:
                self.log_info(f"已把游戏窗口切到前台（切前前台: {describe_window(before)}）")
            return
        self.log_warning(
            f"切前台失败：游戏窗口未成为前台（当前前台: {describe_window(get_foreground_hwnd())}）；"
            "游戏失焦时小游戏会自动暂停/虚化，运行中继续重试"
        )

    def _try_refocus(self, now, state, screen_timeout):
        """失焦时按 FOCUS_RETRY_INTERVAL 节流抢前台。

        返回 "recovered"（已切回前台）/ "timeout"（持续失焦超过 screen_timeout）/ "wait"。
        """
        if state["unfocused_since"] is None:
            state["unfocused_since"] = now
        if now - state["last_focus_try"] >= FOCUS_RETRY_INTERVAL:
            state["last_focus_try"] = now
            before = get_foreground_hwnd()
            if self._bring_game_to_foreground():
                if now - state["last_recover_log"] >= RECOVER_LOG_INTERVAL:
                    state["last_recover_log"] = now
                    self.log_info(f"游戏窗口不在前台（当前前台: {describe_window(before)}），已切回游戏窗口")
                state["unfocused_since"] = None
                return "recovered"
            if now - state["last_focus_log"] >= FOCUS_LOG_INTERVAL:
                state["last_focus_log"] = now
                current = get_foreground_hwnd()
                self.log_warning(
                    f"游戏窗口无法稳定切到前台（当前前台: {describe_window(current)}），"
                    f"已失焦 {now - state['unfocused_since']:.1f}s；失焦时小游戏会自动暂停/虚化"
                )
        if now - state["unfocused_since"] >= screen_timeout:
            return "timeout"
        return "wait"

    def _fail_unfocused(self, seconds):
        """持续失焦超时的失败落地（带当前前台窗口信息 + 截图）。"""
        self.log_error(
            f"游戏窗口连续 {seconds:.1f}s 不在前台（当前前台: {describe_window(get_foreground_hwnd())}），"
            "点击激活/API 抢前台都没能让游戏窗口稳定保持在前台，"
            "无法识别小游戏画面；游戏失焦时小游戏会自动暂停/虚化，请保持游戏窗口在前台再运行",
            screenshot=True,
        )

    def _maybe_click_resume(self, now, state):
        """前台但整屏虚化：持续 BLUR_RESUME_DELAY 后在中央点一次尝试「点击继续」（节流）。"""
        if state["blur_since"] is None:
            state["blur_since"] = now
            return
        if (now - state["blur_since"] < BLUR_RESUME_DELAY
                or now - state["last_resume_click"] < BLUR_CLICK_INTERVAL):
            return
        state["last_resume_click"] = now
        clicked = self._click_to_resume()
        self.log_info(
            "游戏窗口在前台但画面严重虚化（疑似暂停/加载），"
            + ("已在屏幕中央点击一次尝试继续" if clicked else "点击恢复未执行（落点被遮挡或前台是游戏网页窗口）")
        )

    def _fail_no_screen(self, waited, frame, frames):
        """超时未见小游戏画面：按真实原因给诊断（别一律误报「请先手动进入小游戏」）。"""
        game_hwnd = self._game_hwnd()
        game_fg = self._game_is_foreground()
        gray, tan = screen_anchor_fractions(frame)
        blurred = is_blurred_frame(frame)
        if not game_hwnd:
            hint = "未找到游戏窗口（请确认终末地已启动）"
        elif not game_fg:
            hint = (
                f"游戏窗口不在前台（当前前台: {describe_window(get_foreground_hwnd())}）；"
                "游戏失焦时小游戏会自动暂停/虚化，请保持游戏窗口在前台再运行"
            )
        elif blurred:
            hint = (
                "游戏窗口在前台，但画面严重虚化（疑似失焦暂停/加载），已尝试点击恢复仍未出现小游戏画面；"
                "请确认已手动进入「分拣吧！管礼员」并开始对局"
            )
        else:
            hint = "游戏窗口在前台，但画面不是「分拣吧！管礼员」小游戏（失焦可能让对局退出/结算）；请重新进入小游戏并开始对局"
        self.log_error(
            f"启动 {waited:.1f}s 仍未检测到「分拣吧！管礼员」小游戏画面：{hint}"
            f"（锚点 灰={gray:.2f}/黄={tan:.2f}，已处理 {frames} 帧）",
            screenshot=True,
        )

    def _refocus_step(self, now, focus_state, blur_state, screen_state, settings, auto_activate):
        """失焦时按节流抢前台，返回 "focused"/"skip"/"wait"/"failed"。

        "failed" 已记「游戏窗口不在前台」问题；"skip"/"wait" 由主循环 sleep 后 continue。
        """
        if not auto_activate or self._game_is_foreground():
            focus_state["unfocused_since"] = None
            return "focused"
        action = self._try_refocus(now, focus_state, settings["screen_timeout"])
        if action == "recovered":
            blur_state["blur_since"] = None
            if screen_state["seen_screen"]:
                screen_state["last_screen_ok"] = now
            return "skip"
        if action == "timeout":
            self._fail_unfocused(now - focus_state["unfocused_since"])
            self._problems.append("游戏窗口不在前台")
            return "failed"
        return "wait"

    def _blur_click_step(self, frame, now, blur_state, screen_state, sorting, mapping, auto_activate):
        """前台但整屏虚化（失焦暂停/加载）时点击恢复；返回 True 表示本帧已处理。

        图例还能读（mapping 非空）说明画面不是失焦虚化（COMBO TIME 等），不要误点。
        """
        if not (auto_activate and not sorting and mapping is None and is_blurred_frame(frame)):
            blur_state["blur_since"] = None
            return False
        self._maybe_click_resume(now, blur_state)
        if screen_state["seen_screen"]:
            screen_state["last_screen_ok"] = now
        return True

    def _log_settlement(self, result):
        """结算页日志：通关成功 / 通关失败（文本供复核与调度层 grep）。"""
        if result == "success":
            self.log_info("检测到结算页：通关成功")
        else:
            self.log_warning("检测到结算页：通关失败")

    def _dispatch_events(self, events, tracker, settings, mapping):
        """执行 SortingTracker 的事件（一帧可能有多条，如 COMBO 列车多盒同屏）。"""
        for event in events:
            if event["event"] == "press":
                kind = event["kind"]
                key = event["key"]
                self._press_key_foreground(key, settings["down_time"])
                self._pressed[kind] = self._pressed.get(kind, 0) + 1
                self.log_info(
                    f"分拣 #{tracker.total_presses}: {KIND_LABELS.get(kind, kind)} "
                    f"进入投递窗口 x={event['cx']:.3f}W -> 按键 {key!r} "
                    f"(RGB={event['rgb']}, bbox={event['bbox']}, 图例={mapping})"
                )
            elif event["event"] == "too_late":
                self.log_warning(
                    f"礼盒越过投递窗口仍未按下（{KIND_LABELS.get(event['kind'], event['kind'])}，"
                    f"x={event['cx']:.3f}W），不补按"
                )

    def _settle_result(self, result_status, screen_state):
        """结算判定：只有「通关成功」结算页才返回 True；失败/没等到结算页都写进 _problems。"""
        if result_status == "success":
            return bool(screen_state["seen_screen"]) and not self._problems
        if result_status == "failure":
            self._problems.append("本局通关失败（生命耗尽）")
        elif not self._problems:
            self._problems.append("未检测到结算页")
        return False

    # ── 主循环 ───────────────────────────────────────────────
    def run(self):  # noqa: C901 - 主循环状态机（失焦/虚化/结算/双模式）集中在一处便于诊断
        self._pressed = {}
        self._problems = []
        self._last_game_fg = 0
        self.info_set("current_task", "gift_sorting")
        ok = False
        stopped_manually = False
        started = time.monotonic()
        frames = 0
        tracker = None
        settings = None
        auto_activate = True
        result_status = None
        legend = LegendTracker()
        screen_state = {
            "seen_screen": False,
            "seen_gift": False,
            "first_screen_time": None,
            "last_screen_ok": started,
        }
        focus_state = {
            "unfocused_since": None,
            "last_focus_try": started - FOCUS_RETRY_INTERVAL,
            "last_focus_log": started - FOCUS_LOG_INTERVAL,
            "last_recover_log": started - RECOVER_LOG_INTERVAL,
        }
        blur_state = {"blur_since": None, "last_resume_click": started - BLUR_CLICK_INTERVAL}

        def resolve_key(kind):
            return self._resolve_sort_key(kind, legend.stable, settings)

        try:
            settings = self._read_settings()
            tracker = SortingTracker(press_start=settings["press_start"], press_end=settings["press_end"])
            auto_activate = bool(self.config.get(CFG_ACTIVATE, True))
            if auto_activate:
                self._log_start_focus()
                self.sleep(0.2)
            self.log_info(
                f"分拣吧！管礼员开始：模式={MODE_LABELS.get(settings['mode'], settings['mode'])}，"
                f"投递窗口={settings['press_start']:.2f}~{settings['press_end']:.2f}W，"
                f"顶行={settings['keys']['top']} 中间行={settings['keys']['mid']} "
                f"底行={settings['keys']['bottom']} 回收站={settings['keys']['space']}；"
                "图例每帧读取（会换位），自动识别颜色/地区模式，结算页自动识别"
            )

            while True:
                now = time.monotonic()
                if now - started >= settings["max_seconds"]:
                    self.log_warning(f"达到最长运行 {settings['max_seconds']:.0f}s，自动停止")
                    self._problems.append("达到最长运行")
                    break

                frame = self._grab_frame()
                if frame is None:
                    continue
                now = time.monotonic()
                frames += 1

                result = detect_result_screen(frame)
                if result is not None:
                    result_status = result
                    self._log_settlement(result)
                    break

                focus_result = self._refocus_step(
                    now, focus_state, blur_state, screen_state, settings, auto_activate
                )
                if focus_result == "failed":
                    break
                if focus_result != "focused":
                    self.sleep(0.05)
                    continue

                # 自动模式：一旦图例稳定出过模式就锁定它（换位动画/遮挡期间不会误判回另一种模式）
                read_mode = settings["mode"]
                if read_mode == MODE_AUTO and legend.mode:
                    read_mode = legend.mode
                mapping = read_legend_mapping(frame, read_mode)
                before_changes = legend.changes
                legend.update(mapping)
                if legend.changes != before_changes:
                    self.log_info(
                        f"图例换位：{legend.stable}（模式={MODE_LABELS.get(legend.mode, legend.mode)}）"
                    )
                sorting = is_sorting_screen(frame)

                # 前台但整屏虚化（失焦暂停/加载）：锚点必不命中，点击恢复；不当作回合结束
                if self._blur_click_step(
                    frame, now, blur_state, screen_state, sorting, mapping, auto_activate
                ):
                    self.sleep(0.05)
                    continue

                gift_mode = settings["mode"]
                if gift_mode == MODE_AUTO:
                    gift_mode = legend.mode or MODE_COLOR
                gifts = detect_all_gifts(frame, gift_mode)
                if not screen_state["seen_screen"]:
                    if sorting or mapping is not None:
                        screen_state["seen_screen"] = True
                        screen_state["first_screen_time"] = now
                        self.log_info("检测到分拣小游戏画面，开始分拣")
                    else:
                        if now - started >= settings["screen_timeout"]:
                            self._fail_no_screen(now - started, frame, frames)
                            self._problems.append("未检测到小游戏画面")
                            break
                        self.sleep(0.1)
                        continue
                screen_state["last_screen_ok"] = now

                if (not screen_state["seen_gift"]
                        and now - screen_state["first_screen_time"] >= settings["first_gift_timeout"]):
                    self.log_error(
                        f"检测到小游戏画面后 {now - screen_state['first_screen_time']:.1f}s 仍未看到礼盒，"
                        "可能对局还没开始；不空转，判失败退出"
                    )
                    self._problems.append("未出现礼盒")
                    break
                if gifts:
                    screen_state["seen_gift"] = True
                events = tracker.update(gifts, now, resolve_key)
                self._dispatch_events(events, tracker, settings, legend.stable)
                self.sleep(0.004)

            ok = self._settle_result(result_status, screen_state)
        except TaskDisabledException:
            stopped_manually = True
            self.log_warning("任务被手动停止")
            raise
        except Exception as exc:  # noqa: BLE001 - 任务异常必须落 FAIL 标记并保留日志
            self.log_error(f"分拣吧！管礼员异常: {exc}", screenshot=True)
            self._problems.append(str(exc))
        finally:
            total = sum(self._pressed.values()) if self._pressed else 0
            detail = "，".join(
                f"{KIND_LABELS.get(kind, kind)}={count}" for kind, count in self._pressed.items()
            ) or "无"
            if self._problems:
                self.log_error(f"分拣吧！管礼员未完成: {'；'.join(self._problems)}")
            self.log_info(
                f"分拣统计: 共按键 {total} 次（{detail}），运行 {time.monotonic() - started:.1f}s，"
                f"处理 {frames} 帧，图例换位 {legend.changes} 次，结算="
                f"{'通关成功' if result_status == 'success' else ('通关失败' if result_status == 'failure' else '未检测到')}"
            )
            if not stopped_manually:
                self.log_info(RESULT_PREFIX + ("SUCCESS" if ok else "FAIL"))
        return ok
