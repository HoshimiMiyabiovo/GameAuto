import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import HuskarUI.Basic
import "../components"

// Daily progress check view
Item {
    id: root
    readonly property real fs: Application.window ? Application.window.fontScale : 1

    property var progressData: ({ date_key: "", games: [] })
    property bool isLoading: false

    // ── 历史回看 / 完成率统计 ──
    property var historyData: ({ ok: false, date_key: "", games: [], message: "" })
    property var statsData: ({ ok: false, days: 30, stats: [], date_from: "", date_to: "" })
    property var dateList: []
    property int statsDays: 30
    property bool historyLoading: false

    // ── Game options（从 bridge / games.registry 动态加载，不再写死 8 款旧列表）──
    property var gameOptions: []
    readonly property var apiGameOptions: {
        var out = []
        for (var i = 0; i < root.gameOptions.length; i++) {
            if (root.gameOptions[i].supports_api) out.push(root.gameOptions[i])
        }
        return out
    }
    readonly property var localGameOptions: {
        var out = []
        for (var i = 0; i < root.gameOptions.length; i++) {
            if (!root.gameOptions[i].supports_api) out.push(root.gameOptions[i])
        }
        return out
    }
    // 勾选态映射（key -> bool），仅用于 supports_api 游戏
    property var selectedApiMap: ({})
    // 结果筛选：all | completed | failed | pending | unknown | workflow
    property string statusFilter: "all"

    function loadGameOptions() {
        var list = []
        if (typeof bridge.getDailyGameOptions === "function") {
            try {
                list = JSON.parse(bridge.getDailyGameOptions() || "[]")
            } catch(e) {
                list = []
            }
        }
        root.gameOptions = list
        var map = {}
        for (var i = 0; i < list.length; i++) {
            if (list[i].supports_api) map[list[i].key] = list[i].checked !== false
        }
        root.selectedApiMap = map
    }

    function toggleApiGame(key) {
        var next = Object.assign({}, root.selectedApiMap)
        next[key] = !next[key]
        root.selectedApiMap = next
    }

    function setAllApiGames(flag) {
        var next = {}
        for (var i = 0; i < root.apiGameOptions.length; i++) {
            next[root.apiGameOptions[i].key] = !!flag
        }
        root.selectedApiMap = next
    }

    function isWorkflowItem(game) {
        if (!game) return false
        if (game.is_workflow === true) return true
        return false
    }

    function effectiveState(game) {
        if (!game) return "pending"
        if (game.not_started === true) return "not_started"
        var st = game.completion_state
        if (st === "completed" || st === "failed" || st === "pending" || st === "unknown") return st
        if (game.is_all_success) return "completed"
        if (game.has_failed) return "failed"
        return "pending"
    }

    readonly property var workflowItems: {
        var games = root.progressData.games || []
        var out = []
        for (var i = 0; i < games.length; i++) {
            if (root.isWorkflowItem(games[i])) out.push(games[i])
        }
        return out
    }

    readonly property var statusCounts: {
        var games = root.progressData.games || []
        var c = { all: games.length, completed: 0, failed: 0, pending: 0, unknown: 0, not_started: 0, workflow: 0 }
        for (var i = 0; i < games.length; i++) {
            if (root.isWorkflowItem(games[i])) c.workflow++
            var st = root.effectiveState(games[i])
            if (c[st] !== undefined) c[st]++
        }
        return c
    }

    readonly property var filteredGames: {
        var games = root.progressData.games || []
        var f = root.statusFilter
        if (f === "all") return games
        var out = []
        for (var i = 0; i < games.length; i++) {
            if (f === "workflow") {
                if (root.isWorkflowItem(games[i])) out.push(games[i])
            } else if (root.effectiveState(games[i]) === f) {
                out.push(games[i])
            }
        }
        return out
    }

    readonly property int selectedApiCount: {
        var n = 0
        for (var i = 0; i < root.apiGameOptions.length; i++) {
            if (root.selectedApiMap[root.apiGameOptions[i].key]) n++
        }
        return n
    }

    Connections {
        target: bridge
        function onDailyProgressChanged(jsonStr) {
            try {
                root.progressData = JSON.parse(jsonStr || "{}")
            } catch(e) {
                root.progressData = { date_key: "", games: [] }
            }
            root.isLoading = false
            dailyStatusText.text = root.buildStatusText()
        }
        function onDailyDatesChanged(jsonStr) {
            try {
                var d = JSON.parse(jsonStr || "{}")
                root.dateList = d.dates || []
            } catch(e) {
                root.dateList = []
            }
            dateSelectModel.clear()
            for (var i = 0; i < root.dateList.length; i++) {
                dateSelectModel.append({ label: root.dateList[i] })
            }
            if (dateSelectModel.count > 0 && dateSelect.currentIndex < 0) {
                // 默认选中"昨天"，回看当天没意义（今日数据在主列表里）
                dateSelect.currentIndex = Math.min(1, dateSelectModel.count - 1)
                // 顺手把默认日期回看出来，卡片不留成空壳
                root.queryHistory()
            }
        }
        function onDailyHistoryChanged(jsonStr) {
            try {
                root.historyData = JSON.parse(jsonStr || "{}")
            } catch(e) {
                root.historyData = { ok: false, date_key: "", games: [], message: "解析失败" }
            }
            root.historyLoading = false
        }
        function onDailyStatsChanged(jsonStr) {
            try {
                root.statsData = JSON.parse(jsonStr || "{}")
            } catch(e) {
                root.statsData = { ok: false, days: root.statsDays, stats: [], message: "解析失败" }
            }
        }
        function onFlowFailuresChanged(jsonStr) {
            try {
                root.failuresData = JSON.parse(jsonStr || "{}")
            } catch(e) {
                root.failuresData = { days: root.failuresDays, summary: [], items: [], error: "解析失败: " + e }
            }
            root.failuresLoading = false
        }
        function onStatusTitleChanged() {
            if (bridge.statusTone === "running") {
                root.isLoading = true
                dailyStatusText.text = "正在查询..."
            } else {
                // 任何非 running 的全局状态（成功/失败/空闲）都解除本页的查询锁，
                // 防止异常路径下 isLoading 卡死导致按钮一直禁用。
                root.isLoading = false
            }
        }
    }

    function buildStatusText() {
        var games = root.progressData.games || []
        if (games.length === 0) return "暂无数据，请先刷新"
        // 计数口径与卡片徽标一致：只认 completion_state（关键指标口径），
        // 禁止 is_all_success/has_failed——绝区零"活跃度已满"但 5 个边角任务
        // 失败，旧口径把它计进"失败"不计"完成"；终末地日活跃 100/100 也因
        // "体力 pending"不计完成（2026-10-19 定案：活跃度是唯一准绳，
        // 细枝末节不拖结论）。字段缺失的老数据才回退旧逻辑。
        var done = 0, failed = 0, pending = 0, unknown = 0, notStarted = 0, flowCount = 0
        for (var i = 0; i < games.length; i++) {
            if (root.isWorkflowItem(games[i])) flowCount++
            // 占位卡片（今日没有任何记录，只为提示"还有哪些没做"）单独计，
            // 不能混进「未完成」——没跑过 ≠ 跑了没做完（2026-12-11）。
            if (games[i].not_started === true) { notStarted++; continue }
            var st = games[i].completion_state
            if (st === "completed") done++
            else if (st === "failed") failed++
            else if (st === "pending") pending++
            else if (st === "unknown") unknown++
            else if (games[i].is_all_success) done++
            else if (games[i].has_failed) failed++
            else pending++
        }
        var dateKey = root.progressData.date_key || "今日"
        var recorded = games.length - notStarted
        if (recorded === 0) return dateKey + " 暂无记录：" + notStarted + " 款游戏待执行"
        var scopeTxt = flowCount > 0
            ? ((recorded - flowCount) + " 款游戏 · " + flowCount + " 项流程")
            : (recorded + " 款游戏")
        var txt = dateKey + " 记录：" + scopeTxt + "，" + done + " 完成，" + failed + " 失败"
        if (pending > 0) txt += "，" + pending + " 未完成"
        if (unknown > 0) txt += "，" + unknown + " 未刷新"
        if (notStarted > 0) txt += "，" + notStarted + " 未开始"
        return txt
    }

    // 卡片头部失败计数：status=failed 任务数 + errors 数。
    // 用于替代会误导的"脚本 0%"（失败了却显示 0% 完成度，2026-10-19 薅羊毛集合事故）。
    function failedTaskCount(game) {
        var tasks = (game && game.tasks) || []
        var n = 0
        for (var i = 0; i < tasks.length; i++) {
            if (tasks[i] && tasks[i].status === "failed") n++
        }
        n += ((game && game.errors) || []).length
        return n
    }

    // 找卡片内第一个验证截图 URL（验证截图统一渲染到卡片底部附件位，
    // 不再插在任务清单中间把列表截断）。
    function findVerifyImage(tasks) {
        var list = tasks || []
        for (var i = 0; i < list.length; i++) {
            if (list[i] && list[i].verify_image_url) return list[i].verify_image_url
        }
        return ""
    }

    // 聚合消息（薅羊毛集合的 `KEY ✅` / `KEY ❌` / `KEY ⏭ <原因>` 串）拆成小标签。
    // 格式见 runtime/background_template_runner.run_wool_flow_background：每项「名称在前、
    // 标记在后」，原因跟在标记后、下一项名称之前。整条消息原本会被渲染成一行超长文本，
    // 把任务名挤成 0 宽并冲出卡片右边框（2026-12-11）。
    // 守门：首项必须从消息开头起、且消息里的标记数等于解析出的项数，否则说明这不是
    // 聚合串（普通消息里也可能有 ✅/❌），返回空数组让调用方退回整行文本。
    function parseSummaryChips(msg) {
        var text = String(msg || "")
        var re = /(\S+)\s+(✅|❌|⏭)/g
        var m = re.exec(text)
        if (!m || m.index !== 0) return []
        var items = [{ name: m[1], icon: m[2], note: "" }]
        var prevEnd = re.lastIndex
        while ((m = re.exec(text)) !== null) {
            var gap = text.slice(prevEnd, m.index).trim()
            if (gap) items[items.length - 1].note = gap
            items.push({ name: m[1], icon: m[2], note: "" })
            prevEnd = re.lastIndex
        }
        var tail = text.slice(prevEnd).trim()
        if (tail) items[items.length - 1].note = tail
        var marks = 0
        for (var i = 0; i < text.length; i++) {
            var ch = text.charAt(i)
            if (ch === "✅" || ch === "❌" || ch === "⏭") marks++
        }
        return marks === items.length ? items : []
    }

    function collectSelectedGames() {
        var keys = []
        for (var i = 0; i < root.apiGameOptions.length; i++) {
            var k = root.apiGameOptions[i].key
            if (root.selectedApiMap[k]) keys.push(k)
        }
        return JSON.stringify(keys)
    }

    function queryHistory() {
        if (dateSelect.currentIndex < 0) return
        root.historyLoading = true
        bridge.loadDailyHistory(dateSelect.model.get(dateSelect.currentIndex).label)
    }

    // ── 宽屏多列布局（2026-12-14）──
    // 视口宽度按侧栏 233 + 外边距 40 扣除后的视图宽度估算：
    // 1920 窗口 ≈ 1647 → 3 列；2560 全屏 ≈ 2287 → 4 列；1400 默认 ≈ 1127 → 2 列；
    // 最小窗口 860 ≈ 587 → 1 列。列数跟着内容走，避免宽屏单列横跨全窗、中段大片留白。
    readonly property int cardCols: root.width >= 2000 ? 4
                                     : (root.width >= 1440 ? 3
                                     : (root.width >= 920 ? 2 : 1))
    // 完成率统计 / 历史回看两张全宽卡：内容行再按列铺开，不再半宽并排——
    // 半宽并排 + 等高会把短的一侧拉成大片白板（2026-12-17）
    readonly property int statsCols: root.width >= 1900 ? 4
                                   : (root.width >= 1080 ? 3
                                   : (root.width >= 620 ? 2 : 1))

    readonly property int resultCols: {
        var games = root.filteredGames
        return Math.max(1, Math.min(root.cardCols, games.length))
    }
    readonly property var resultBuckets: root.splitBalanced(
        root.filteredGames, root.resultCols, root.gameWeight)

    readonly property var failureItems: (root.failuresData.items || []).slice(0, 30)
    readonly property int failureCols: Math.max(1, Math.min(root.cardCols, root.failureItems.length))
    readonly property var failureBuckets: root.splitBalanced(
        root.failureItems, root.failureCols, root.failureWeight)

    readonly property var historyGames: root.historyData.games || []
    readonly property int historyCols: Math.max(1, Math.min(root.cardCols, root.historyGames.length))
    readonly property var historyBuckets: root.splitBalanced(
        root.historyGames, root.historyCols, root.historyWeight)

    // 估算卡片相对高度（单位≈一行任务），用于把卡片均衡分到各列，避免长短悬殊的列
    function gameWeight(game) {
        var tasks = (game && game.tasks) || []
        var w = 3
        for (var i = 0; i < tasks.length; i++) {
            var tk = tasks[i] || {}
            w += 1
            if (tk.current !== undefined && tk.current !== null &&
                tk.total !== undefined && tk.total !== null && tk.total > 0) w += 0.35
            if (root.parseSummaryChips(tk.message || "").length > 0) w += 0.8
        }
        w += ((game && game.errors) || []).length * 0.9
        if (root.findVerifyImage(tasks)) w += 9
        return w
    }

    function failureWeight(item) {
        return 4 + (item && item.image_url ? 9 : 0)
    }

    function historyWeight(game) {
        var ts = (game && game.tasks) || []
        var w = 2
        for (var i = 0; i < ts.length; i++) {
            if (ts[i] && ts[i].total > 0) w += 0.7
        }
        return w
    }

    // 均衡分列：按估算高度做 LPT（大卡先放）分列，再用少量移动/交换做局部优化，
    // 避免宽的列过长、短的列大片留白；列内仍保持原列表顺序。
    // 列数 ≤ 1 时整列原样返回；列数 ≤ 卡片数时每列保证至少一张。
    function splitBalanced(items, cols, weightOf) {
        var buckets = []
        for (var c = 0; c < cols; c++) buckets.push([])
        if (cols <= 1) {
            if (items.length > 0) buckets[0] = items.slice()
            return buckets
        }
        var n = items.length
        var weights = []
        var assign = []
        for (var i = 0; i < n; i++) {
            weights.push(weightOf(items[i]))
            assign.push(0)
        }
        // 按权重从大到小依次放进当前最轻的列
        var order = []
        for (var idx = 0; idx < n; idx++) order.push(idx)
        order.sort(function(a, b) { return weights[b] - weights[a] || a - b })
        var loads = []
        for (var k = 0; k < cols; k++) loads.push(0)
        for (var oi = 0; oi < order.length; oi++) {
            var item = order[oi]
            var best = 0
            for (var j = 1; j < cols; j++) {
                if (loads[j] < loads[best]) best = j
            }
            assign[item] = best
            loads[best] += weights[item]
        }
        // 局部优化（最小化各列负载平方和）：整卡搬家 / 两卡交换
        function spread() {
            var s = 0
            for (var q = 0; q < cols; q++) s += loads[q] * loads[q]
            return s
        }
        for (var pass = 0; pass < 6; pass++) {
            var changed = false
            for (var m = 0; m < n; m++) {
                var from = assign[m]
                if (loads[from] <= weights[m]) continue
                var curScore = spread()
                var moveTo = from
                for (var t = 0; t < cols; t++) {
                    if (t === from) continue
                    var trial = spread() - loads[from] * loads[from] - loads[t] * loads[t]
                                + (loads[from] - weights[m]) * (loads[from] - weights[m])
                                + (loads[t] + weights[m]) * (loads[t] + weights[m])
                    if (trial < curScore - 1e-6) {
                        curScore = trial
                        moveTo = t
                    }
                }
                if (moveTo !== from) {
                    loads[from] -= weights[m]
                    loads[moveTo] += weights[m]
                    assign[m] = moveTo
                    changed = true
                }
            }
            for (var p = 0; p < n; p++) {
                for (var q = p + 1; q < n; q++) {
                    var ca = assign[p]
                    var cb = assign[q]
                    if (ca === cb) continue
                    var before = spread()
                    var na = loads[ca] - weights[p] + weights[q]
                    var nb = loads[cb] - weights[q] + weights[p]
                    var after = before - loads[ca] * loads[ca] - loads[cb] * loads[cb] + na * na + nb * nb
                    if (after < before - 1e-6) {
                        loads[ca] = na
                        loads[cb] = nb
                        assign[p] = cb
                        assign[q] = ca
                        changed = true
                    }
                }
            }
            if (!changed) break
        }
        for (var f = 0; f < n; f++) buckets[assign[f]].push(items[f])
        return buckets
    }

    // 卡片左侧状态色条：颜色只跟结论（completion_state）走，与徽标同口径
    function gameStripeColor(game) {
        if (!game) return Theme.textTertiary
        if (game.not_started === true) return Theme.borderStrong
        var st = game.completion_state
        if (st === "completed") return Theme.success
        if (st === "failed") return Theme.danger
        if (st === "pending") return Theme.warning
        if (st === "unknown") return Theme.textTertiary
        if (game.is_all_success) return Theme.success
        if (game.has_failed) return Theme.danger
        return Theme.textTertiary
    }

    // ── Load persisted progress on startup + 切回视图时按需刷新（避免每次切页都重载）──
    property double _lastLoadTs: 0
    // ── 失败诊断记录（flow_failures）──
    property var failuresData: ({ days: 7, summary: [], items: [], error: "" })
    property int failuresDays: 7
    property bool failuresLoading: false
    property double _lastFailuresTs: 0

    // 2026-11-09 审计 P1-5：改纯异步——槽立即返回（不再同步等 3s 冻结主线程），
    // 数据经 bridge.flowFailuresChanged 事件推送（下方 Connections 接收）。
    function loadFailures() {
        if (root.failuresLoading) return
        root.failuresLoading = true
        root._lastFailuresTs = Date.now()
        bridge.loadRecentFlowFailures(root.failuresDays)
    }

    function gameHeaderTint(game) {
        if (!game) return Theme.bgSubtle
        if (game.not_started === true) return Theme.bgSubtle
        var st = root.effectiveState(game)
        if (st === "completed") return Theme.successSoft
        if (st === "failed") return Theme.dangerSoft
        if (st === "pending") return Theme.warningSoft
        return Theme.bgSubtle
    }

    function gameBorderColor(game) {
        if (!game) return Theme.border
        var st = root.effectiveState(game)
        if (st === "completed") return "#bbf7d0"
        if (st === "failed") return "#fecaca"
        if (st === "pending") return "#fde68a"
        return Theme.border
    }

    // 卡片内任务行状态图标辅助（使用 HuskarUI 内置矢量图标，避免不同字体缺字变方框）
    function taskIconSource(task) {
        if (!task) return HusIcon.ClockCircleOutlined
        if (task.is_sign_task === true) {
            if (task.status === "failed") return HusIcon.ExclamationCircleOutlined
            return HusIcon.MailOutlined
        }
        var s = task.status
        var cur = task.current
        var tot = task.total
        if (cur !== undefined && cur !== null &&
            tot !== undefined && tot !== null && tot > 0 &&
            cur < tot && (s === "success" || s === "already")) {
            return HusIcon.ClockCircleOutlined
        }
        if (s === "success" || s === "already") return HusIcon.CheckOutlined
        if (s === "failed") return HusIcon.CloseOutlined
        if (s === "skipped") return HusIcon.DoubleRightOutlined
        return HusIcon.ClockCircleOutlined
    }

    function taskBadgeBg(task) {
        if (!task) return Theme.bgHover
        if (task.is_sign_task === true) {
            if (task.status === "failed") return Theme.dangerSoft
            if (task.status === "success" || task.status === "already") return Theme.successSoft
            return Theme.bgHover
        }
        var s = task.status
        var cur = task.current
        var tot = task.total
        if (cur !== undefined && cur !== null &&
            tot !== undefined && tot !== null && tot > 0 &&
            cur < tot && (s === "success" || s === "already")) {
            return Theme.warningSoft
        }
        if (s === "success" || s === "already") return Theme.successSoft
        if (s === "failed") return Theme.dangerSoft
        if (s === "skipped") return Theme.bgHover
        return Theme.warningSoft
    }

    function taskBadgeColor(task) {
        if (!task) return Theme.textTertiary
        if (task.is_sign_task === true) {
            if (task.status === "failed") return Theme.danger
            if (task.status === "success" || task.status === "already") return Theme.accent
            return Theme.textTertiary
        }
        var s = task.status
        var cur = task.current
        var tot = task.total
        if (cur !== undefined && cur !== null &&
            tot !== undefined && tot !== null && tot > 0 &&
            cur < tot && (s === "success" || s === "already")) {
            return Theme.warning
        }
        if (s === "success" || s === "already") return Theme.success
        if (s === "failed") return Theme.danger
        if (s === "skipped") return Theme.textSecondary
        return Theme.warning
    }

    function taskBadgeBorder(task) {
        if (!task) return "transparent"
        if (task.is_sign_task === true) return Theme.border
        if (task.status === "already") return "#bbf7d0"
        if (task.status === "failed") return "#fecaca"
        if (task.status === "skipped") return Theme.border
        return "transparent"
    }

    function hasMeter(task) {
        if (!task || task.is_sign_task === true) return false
        var cur = task.current
        var tot = task.total
        return cur !== undefined && cur !== null &&
               tot !== undefined && tot !== null && tot > 0
    }

    Component.onCompleted: {
        _lastLoadTs = Date.now()
        root.loadGameOptions()
        bridge.loadDailyProgress()
        bridge.loadDailyDates()
        bridge.loadDailyStats(root.statsDays)
        loadFailures()
    }
    onVisibleChanged: {
        if (visible) {
            var now = Date.now()
            // 60s 内不重复加载，利用已有缓存
            if (now - _lastLoadTs > 60000 || (root.progressData.games || []).length === 0) {
                _lastLoadTs = now
                bridge.loadDailyProgress()
            }
            // 失败记录 60s 节流刷新
            if (now - _lastFailuresTs > 60000) loadFailures()
        }
    }

    ScrollView {
        anchors.fill: parent
        clip: true
        contentWidth: availableWidth

        ColumnLayout {
            width: parent.width
            spacing: 12

            // ── 顶部信息带：标题 + 说明 + 操作按钮 + 查询范围（合并原三张全宽卡片）──
            HusCard {
                Layout.fillWidth: true
                padding: 14

                contentItem: ColumnLayout {
                    spacing: 10

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 12

                        Rectangle {
                            Layout.preferredWidth: 34
                            Layout.preferredHeight: 34
                            Layout.alignment: Qt.AlignTop
                            radius: 10
                            color: Theme.bgSelected

                            HusIconText {
                                anchors.centerIn: parent
                                iconSource: HusIcon.CalendarOutlined
                                iconSize: 18
                                color: Theme.accent
                            }
                        }

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 2

                            HusText {
                                text: "每日进度查询"
                                font.pixelSize: Math.round(20 * root.fs)
                                font.bold: true
                            }
                            HusText {
                                text: root.gameOptions.length > 0
                                    ? ("覆盖 " + root.gameOptions.length + " 款已注册游戏与当日独立流程：勾选接口项可实时刷新便笺，其余自动汇总脚本与本地日志。")
                                    : "统一查询已注册游戏与独立流程的每日完成度（支持验证截图预览）。"
                                font.pixelSize: Math.round(13 * root.fs)
                                color: Theme.textSecondary
                                elide: Text.ElideRight
                                Layout.fillWidth: true
                            }
                        }

                        HusButton {
                            text: "加载上次记录"
                            type: HusButton.Type_Outlined
                            enabled: !root.isLoading
                            Layout.alignment: Qt.AlignTop
                            onClicked: bridge.loadDailyProgress()
                        }
                        HusButton {
                            text: root.selectedApiCount > 0 && root.selectedApiCount < root.apiGameOptions.length
                                  ? ("刷新所选 (" + root.selectedApiCount + ")")
                                  : "刷新每日进度"
                            type: HusButton.Type_Primary
                            enabled: !root.isLoading
                            Layout.alignment: Qt.AlignTop
                            onClicked: {
                                root.isLoading = true
                                bridge.checkDailyProgress(root.collectSelectedGames())
                            }
                        }
                    }

                    Rectangle {
                        visible: root.gameOptions.length > 0 || root.workflowItems.length > 0
                        Layout.fillWidth: true
                        Layout.preferredHeight: 1
                        color: Theme.hairline
                    }

                    // ── 接口查询范围（可勾选刷新）──
                    RowLayout {
                        visible: root.apiGameOptions.length > 0
                        Layout.fillWidth: true
                        spacing: 10

                        HusText {
                            text: "接口刷新"
                            font.pixelSize: Math.round(12 * root.fs)
                            font.bold: true
                            color: Theme.textSecondary
                            Layout.preferredWidth: Math.round(56 * root.fs)
                            Layout.alignment: Qt.AlignTop
                            Layout.topMargin: 5
                        }

                        Flow {
                            id: apiOptionsFlow
                            Layout.fillWidth: true
                            Layout.preferredHeight: implicitHeight
                            spacing: 8

                            Repeater {
                                id: gameOptionsRepeater
                                model: root.apiGameOptions

                                Rectangle {
                                    id: apiPill
                                    readonly property bool isChecked: !!root.selectedApiMap[modelData.key]
                                    width: pillRow.implicitWidth + 18
                                    height: 28
                                    radius: 14
                                    color: apiPill.isChecked ? Theme.bgSelected : Theme.bgSubtle
                                    border.color: apiPill.isChecked ? Theme.accent : Theme.border
                                    border.width: 1

                                    RowLayout {
                                        id: pillRow
                                        anchors.centerIn: parent
                                        spacing: 6

                                        Rectangle {
                                            Layout.preferredWidth: 14
                                            Layout.preferredHeight: 14
                                            radius: 4
                                            color: apiPill.isChecked ? Theme.accent : "transparent"
                                            border.color: apiPill.isChecked ? Theme.accent : Theme.borderStrong
                                            border.width: 1

                                            HusIconText {
                                                anchors.centerIn: parent
                                                visible: apiPill.isChecked
                                                iconSource: HusIcon.CheckOutlined
                                                iconSize: Math.round(9 * root.fs)
                                                color: "white"
                                            }
                                        }

                                        HusText {
                                            text: modelData.name
                                            font.pixelSize: Math.round(12 * root.fs)
                                            color: apiPill.isChecked ? Theme.accentStrong : Theme.textSecondary
                                            font.bold: apiPill.isChecked
                                        }
                                    }

                                    MouseArea {
                                        anchors.fill: parent
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: root.toggleApiGame(modelData.key)
                                    }
                                }
                            }
                        }

                        RowLayout {
                            Layout.alignment: Qt.AlignTop
                            Layout.topMargin: 4
                            spacing: 8

                            HusText {
                                text: "全选"
                                font.pixelSize: Math.round(12 * root.fs)
                                color: Theme.accent
                                MouseArea {
                                    anchors.fill: parent
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: root.setAllApiGames(true)
                                }
                            }
                            HusText {
                                text: "·"
                                font.pixelSize: Math.round(12 * root.fs)
                                color: Theme.textDisabled
                            }
                            HusText {
                                text: "清空"
                                font.pixelSize: Math.round(12 * root.fs)
                                color: Theme.textSecondary
                                MouseArea {
                                    anchors.fill: parent
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: root.setAllApiGames(false)
                                }
                            }
                        }
                    }

                    // ── 日志 / 本地记录游戏（自动同步注册表，无需也不支持接口勾选）──
                    RowLayout {
                        visible: root.localGameOptions.length > 0
                        Layout.fillWidth: true
                        spacing: 10

                        HusText {
                            text: "日志/本地"
                            font.pixelSize: Math.round(12 * root.fs)
                            color: Theme.textTertiary
                            Layout.preferredWidth: Math.round(56 * root.fs)
                            Layout.alignment: Qt.AlignTop
                            Layout.topMargin: 4
                        }

                        Flow {
                            Layout.fillWidth: true
                            Layout.preferredHeight: implicitHeight
                            spacing: 6

                            Repeater {
                                model: root.localGameOptions

                                Rectangle {
                                    width: localChipRow.implicitWidth + 16
                                    height: 24
                                    radius: 12
                                    color: Theme.bgSubtle
                                    border.color: Theme.hairline
                                    border.width: 1

                                    RowLayout {
                                        id: localChipRow
                                        anchors.centerIn: parent
                                        spacing: 5

                                        Rectangle {
                                            Layout.preferredWidth: 5
                                            Layout.preferredHeight: 5
                                            radius: 3
                                            color: modelData.has_parser ? Theme.info : Theme.textDisabled
                                        }
                                        HusText {
                                            text: modelData.name
                                            font.pixelSize: Math.round(11 * root.fs)
                                            color: Theme.textSecondary
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // ── 当日独立流程（非游戏项，仅在今日记录存在时展示，确保上下完全对应）──
                    RowLayout {
                        visible: root.workflowItems.length > 0
                        Layout.fillWidth: true
                        spacing: 10

                        HusText {
                            text: "独立流程"
                            font.pixelSize: Math.round(12 * root.fs)
                            color: Theme.textTertiary
                            Layout.preferredWidth: Math.round(56 * root.fs)
                            Layout.alignment: Qt.AlignTop
                            Layout.topMargin: 4
                        }

                        Flow {
                            Layout.fillWidth: true
                            Layout.preferredHeight: implicitHeight
                            spacing: 6

                            Repeater {
                                model: root.workflowItems

                                Rectangle {
                                    readonly property bool isSelected: root.statusFilter === "workflow"
                                    width: wfChipRow.implicitWidth + 16
                                    height: 24
                                    radius: 12
                                    color: isSelected ? Theme.infoSoft : Theme.bgSurface
                                    border.color: isSelected ? Theme.info : Theme.border
                                    border.width: 1

                                    RowLayout {
                                        id: wfChipRow
                                        anchors.centerIn: parent
                                        spacing: 5

                                        Rectangle {
                                            Layout.preferredWidth: 6
                                            Layout.preferredHeight: 6
                                            radius: 3
                                            color: root.gameStripeColor(modelData)
                                        }
                                        HusText {
                                            text: modelData.game_name || modelData.game_key
                                            font.pixelSize: Math.round(11 * root.fs)
                                            color: Theme.textSecondary
                                        }
                                    }

                                    MouseArea {
                                        anchors.fill: parent
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: root.statusFilter = (root.statusFilter === "workflow" ? "all" : "workflow")
                                    }
                                }
                            }
                        }
                    }
                }
            }

            // ── 查询结果标题行：标题 + 状态摘要 + 可点击状态筛选胶囊 ──
            RowLayout {
                Layout.fillWidth: true
                spacing: 10

                HusText {
                    text: "查询结果"
                    font.pixelSize: Math.round(16 * root.fs)
                    font.bold: true
                    color: Theme.text
                }

                HusText {
                    id: dailyStatusText
                    text: "点击刷新按钮开始查询..."
                    font.pixelSize: Math.round(12 * root.fs)
                    color: root.isLoading ? Theme.info : Theme.textSecondary
                    elide: Text.ElideRight
                    Layout.fillWidth: true
                }

                // 状态筛选胶囊（兼具图例作用；宽屏显示，窄窗口自动隐藏给摘要文字让位）
                RowLayout {
                    objectName: "dailyFilterRow"
                    visible: root.width >= 760 && (root.progressData.games || []).length > 0
                    spacing: 6

                    Repeater {
                        model: {
                            var c = root.statusCounts
                            var items = [
                                { key: "all",       label: "全部",     count: c.all,       color: Theme.text },
                                { key: "completed", label: "全部完成", count: c.completed, color: Theme.success },
                                { key: "failed",    label: "有失败",   count: c.failed,    color: Theme.danger },
                                { key: "pending",   label: "未完成",   count: c.pending,   color: Theme.warning }
                            ]
                            if (c.unknown > 0) items.push({ key: "unknown", label: "未刷新", count: c.unknown, color: Theme.textTertiary })
                            if (c.workflow > 0) items.push({ key: "workflow", label: "独立流程", count: c.workflow, color: Theme.info })
                            return items
                        }

                        Rectangle {
                            id: filterPill
                            readonly property bool active: root.statusFilter === modelData.key
                            // RowLayout 只认 implicitWidth/Layout.preferredWidth；绑定 width 会被布局器覆盖为 0 导致胶囊重叠
                            implicitWidth: filterRow.implicitWidth + 16
                            implicitHeight: 24
                            radius: 12
                            color: filterPill.active ? Theme.text : Theme.bgSurface
                            border.color: filterPill.active ? Theme.text : Theme.border
                            border.width: 1

                            RowLayout {
                                id: filterRow
                                anchors.centerIn: parent
                                spacing: 5

                                Rectangle {
                                    visible: modelData.key !== "all"
                                    Layout.preferredWidth: 7
                                    Layout.preferredHeight: 7
                                    radius: 4
                                    color: filterPill.active ? "white" : modelData.color
                                }
                                HusText {
                                    text: modelData.label + " " + modelData.count
                                    font.pixelSize: Math.round(11 * root.fs)
                                    font.bold: filterPill.active
                                    color: filterPill.active ? "white" : Theme.textSecondary
                                }
                            }

                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: root.statusFilter = (root.statusFilter === modelData.key && modelData.key !== "all" ? "all" : modelData.key)
                            }
                        }
                    }
                }
            }

            // Empty state（无数据）
            HusEmpty {
                Layout.fillWidth: true
                Layout.preferredHeight: 160
                visible: (root.progressData.games || []).length === 0
                description: "暂无数据，请先刷新"
            }

            // 筛选后无匹配卡片时的紧凑提示
            Rectangle {
                visible: (root.progressData.games || []).length > 0 && root.filteredGames.length === 0
                Layout.fillWidth: true
                Layout.preferredHeight: 72
                radius: 10
                color: Theme.bgSurface
                border.color: Theme.border
                border.width: 1

                RowLayout {
                    anchors.centerIn: parent
                    spacing: 10

                    HusText {
                        text: "当前筛选条件下没有记录"
                        font.pixelSize: Math.round(12 * root.fs)
                        color: Theme.textTertiary
                    }
                    HusButton {
                        text: "显示全部"
                        type: HusButton.Type_Outlined
                        onClicked: root.statusFilter = "all"
                    }
                }
            }

            // Game result cards：按列均衡铺开（每列独立堆叠，不强制行对齐）
            RowLayout {
                objectName: "dailyResultsGrid"
                Layout.fillWidth: true
                spacing: 12
                visible: root.filteredGames.length > 0

                Repeater {
                    model: root.resultCols

                    ColumnLayout {
                        id: resultCol
                        Layout.fillWidth: true
                        Layout.preferredWidth: 1
                        Layout.alignment: Qt.AlignTop
                        spacing: 12

                        Repeater {
                            model: root.resultBuckets[index] || []
                            delegate: gameCardComponent
                        }
                    }
                }
            }

            // ── 完成率统计（全宽，行按列铺开）──
            // 注意：标题必须写在 contentItem 里——HusCard 的 title 属性只在默认
            // contentItem 的 titleDelegate 中渲染，自定义 contentItem 会把整个
            // 默认内容（含标题）替换掉，只写 title 标题会凭空消失（2026-12-17）
            HusCard {
                objectName: "dailyStatsCard"
                Layout.fillWidth: true
                padding: 14

                contentItem: ColumnLayout {
                    spacing: 10
                    Layout.fillWidth: true

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10

                        HusText {
                            text: "完成率统计"
                            font.pixelSize: Math.round(14 * root.fs)
                            font.bold: true
                            color: Theme.text
                        }
                        HusText { text: "最近"; font.pixelSize: Math.round(12 * root.fs); color: Theme.textSecondary }
                        HusSelect {
                            id: statsDaysSelect
                            clearEnabled: false
                            model: ListModel {
                                ListElement { label: "7 天";  value: 7 }
                                ListElement { label: "30 天"; value: 30 }
                                ListElement { label: "90 天"; value: 90 }
                            }
                            currentIndex: 1
                            onActivated: {
                                root.statsDays = statsDaysSelect.model.get(currentIndex).value
                                bridge.loadDailyStats(root.statsDays)
                            }
                        }
                        HusText {
                            text: {
                                var s = root.statsData
                                if (!s.ok) return "统计失败"
                                if (!s.date_from) return "暂无记录"
                                return s.date_from + " ~ " + s.date_to
                            }
                            font.pixelSize: Math.round(12 * root.fs)
                            color: Theme.textTertiary
                        }
                        Item { Layout.fillWidth: true }
                    }

                    HusText {
                        visible: !root.statsData.ok || (root.statsData.stats || []).length === 0
                        text: "暂无统计数据"
                        font.pixelSize: Math.round(12 * root.fs)
                        color: Theme.textTertiary
                    }

                    GridLayout {
                        objectName: "dailyStatsGrid"
                        Layout.fillWidth: true
                        visible: (root.statsData.stats || []).length > 0
                        columns: root.statsCols
                        columnSpacing: 24
                        rowSpacing: 10

                        Repeater {
                            model: root.statsData.stats || []
                            ColumnLayout {
                                Layout.fillWidth: true
                                Layout.preferredWidth: 1
                                spacing: 3

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    HusText {
                                        text: modelData.game_name || modelData.game_key
                                        font.pixelSize: Math.round(13 * root.fs)
                                        Layout.preferredWidth: Math.round(120 * root.fs)
                                        elide: Text.ElideRight
                                    }
                                    // 完成率进度条
                                    Rectangle {
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: 8
                                        radius: 4
                                        color: Theme.hairline
                                        Rectangle {
                                            anchors.left: parent.left
                                            anchors.top: parent.top
                                            anchors.bottom: parent.bottom
                                            width: Math.max(0, parent.width * (modelData.completion_rate || 0) / 100)
                                            radius: 4
                                            color: {
                                                var r = modelData.completion_rate || 0
                                                if (r >= 90) return Theme.success
                                                if (r >= 60) return Theme.warning
                                                return Theme.danger
                                            }
                                        }
                                    }
                                    HusText {
                                        text: {
                                            var r = modelData.completion_rate || 0
                                            var unk = modelData.days_unknown || 0
                                            if (unk > 0 && (modelData.days_recorded - unk) <= 0) return "无有效数据"
                                            return r + "%"
                                        }
                                        font.pixelSize: Math.round(12 * root.fs)
                                        color: Theme.textSecondary
                                        Layout.preferredWidth: Math.round(70 * root.fs)
                                    }
                                }
                                HusText {
                                    text: {
                                        var unk = modelData.days_unknown || 0
                                        var eff = modelData.days_recorded - unk
                                        var base = "完成 " + modelData.days_completed + " / 有效 " + eff + " 天"
                                        if (unk > 0) {
                                            base += "　（另 " + unk + " 天未刷新，不计入分母）"
                                        }
                                        return base
                                    }
                                    font.pixelSize: Math.round(11 * root.fs)
                                    color: Theme.textTertiary
                                    // 多列后单元格变窄，不再跟条形对齐缩进——紧贴名称列左缘
                                    // 才能一行放下「另 N 天未刷新」的说明（2026-12-17）
                                    Layout.fillWidth: true
                                    wrapMode: Text.Wrap
                                }
                            }
                        }
                    }
                }
            }

            // ── 历史回看（按日期，全宽，游戏按列铺开）──
            HusCard {
                objectName: "dailyHistoryCard"
                Layout.fillWidth: true
                padding: 14

                contentItem: ColumnLayout {
                    spacing: 8
                    Layout.fillWidth: true

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10

                        HusText {
                            text: "历史回看"
                            font.pixelSize: Math.round(14 * root.fs)
                            font.bold: true
                            color: Theme.text
                        }
                        HusText {
                            visible: !!root.historyData.date_key
                            text: root.historyData.date_key ? (root.historyData.date_key + " 当天") : ""
                            font.pixelSize: Math.round(12 * root.fs)
                            color: Theme.textTertiary
                        }
                        Item { Layout.fillWidth: true }
                    }

                    RowLayout {
                        spacing: 10
                        HusText { text: "日期:"; font.pixelSize: Math.round(13 * root.fs) }
                        HusSelect {
                            id: dateSelect
                            clearEnabled: false
                            model: ListModel { id: dateSelectModel }
                            currentIndex: -1
                        }
                        HusButton {
                            text: root.historyLoading ? "查询中..." : "查看这天"
                            type: HusButton.Type_Primary
                            enabled: !root.historyLoading && dateSelect.currentIndex >= 0
                            onClicked: root.queryHistory()
                        }
                        Item { Layout.fillWidth: true }
                    }

                    HusText {
                        visible: root.historyData.message !== undefined && root.historyData.message !== ""
                        text: root.historyData.message || ""
                        font.pixelSize: Math.round(12 * root.fs)
                        color: Theme.textTertiary
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }

                    // 空态占位：未查询/当天无记录时给一块紧凑提示，不再是一整张被拉高的白板
                    Rectangle {
                        objectName: "dailyHistoryEmpty"
                        visible: root.historyGames.length === 0
                                && (root.historyData.message === undefined || root.historyData.message === "")
                        Layout.fillWidth: true
                        Layout.preferredHeight: 72
                        radius: 8
                        color: Theme.bgSubtle
                        border.color: Theme.hairline
                        border.width: 1

                        HusText {
                            anchors.centerIn: parent
                            text: root.historyLoading ? "正在读取历史记录..." : "选择日期后点击「查看这天」查看当天各游戏完成情况"
                            font.pixelSize: Math.round(12 * root.fs)
                            color: Theme.textTertiary
                        }
                    }

                    RowLayout {
                        objectName: "dailyHistoryGrid"
                        Layout.fillWidth: true
                        spacing: 16
                        visible: root.historyGames.length > 0

                        Repeater {
                            model: root.historyCols

                            ColumnLayout {
                                Layout.fillWidth: true
                                Layout.preferredWidth: 1
                                Layout.alignment: Qt.AlignTop
                                spacing: 10

                                Repeater {
                                    model: root.historyBuckets[index] || []
                                    delegate: historyGameComponent
                                }
                            }
                        }
                    }
                }
            }

            // ── 最近失败记录（失败取证：截图 + 当帧文字，事后定位"哪一步最常失败"）──
            HusCard {
                Layout.fillWidth: true
                padding: 14

                contentItem: ColumnLayout {
                    spacing: 8
                    Layout.fillWidth: true

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10
                        HusText {
                            text: "最近失败记录"
                            font.pixelSize: Math.round(14 * root.fs)
                            font.bold: true
                            color: Theme.text
                        }
                        Item { Layout.fillWidth: true }
                        HusText {
                            text: {
                                var d = root.failuresData
                                if (d && d.error) return d.error
                                var n = (d && d.items) ? d.items.length : 0
                                return n > 0 ? ("共 " + n + " 条") : "最近无失败记录 ✅"
                            }
                            font.pixelSize: Math.round(12 * root.fs)
                            color: Theme.textSecondary
                        }
                    }

                    RowLayout {
                        spacing: 10
                        HusText { text: "最近"; font.pixelSize: Math.round(13 * root.fs) }
                        HusSelect {
                            id: failuresDaysSelect
                            clearEnabled: false
                            model: ListModel {
                                ListElement { label: "7 天";  value: 7 }
                                ListElement { label: "30 天"; value: 30 }
                                ListElement { label: "90 天"; value: 90 }
                            }
                            currentIndex: 0
                            onActivated: {
                                root.failuresDays = failuresDaysSelect.model.get(currentIndex).value
                                root.loadFailures()
                            }
                        }
                        HusButton {
                            text: root.failuresLoading ? "加载中..." : "刷新"
                            enabled: !root.failuresLoading
                            onClicked: root.loadFailures()
                        }
                        HusButton {
                            text: "打开证据目录"
                            type: HusButton.Type_Outlined
                            onClicked: bridge.openFlowFailureDir()
                        }
                        Item { Layout.fillWidth: true }
                    }

                    // 高频失败聚合（次数最多的前几条：最该优化的步骤）：宽屏按列铺开
                    GridLayout {
                        Layout.fillWidth: true
                        visible: (root.failuresData.summary || []).length > 0
                        columns: Math.max(1, Math.min(root.cardCols,
                                                        (root.failuresData.summary || []).length))
                        columnSpacing: 8
                        rowSpacing: 6

                        Repeater {
                            model: (root.failuresData.summary || []).slice(0, 5)
                            Rectangle {
                                Layout.fillWidth: true
                                Layout.preferredHeight: 28
                                radius: 6
                                color: "#fef2f2"
                                border.color: "#fecaca"
                                border.width: 1

                                RowLayout {
                                    anchors.fill: parent
                                    anchors.leftMargin: 8
                                    anchors.rightMargin: 8
                                    spacing: 8

                                    HusTag { text: modelData.fail_count + " 次"; tagState: HusTag.State_Error }
                                    HusText {
                                        text: (modelData.flow_key || "?") + " / " + (modelData.step || "?")
                                        font.pixelSize: Math.round(12 * root.fs)
                                        Layout.fillWidth: true
                                        elide: Text.ElideRight
                                    }
                                    HusText {
                                        text: modelData.has_image ? "有截图" : "无截图"
                                        font.pixelSize: Math.round(11 * root.fs)
                                        color: "#a1a1aa"
                                    }
                                }
                            }
                        }
                    }

                    HusEmpty {
                        visible: root.failureItems.length === 0
                        description: "暂无失败记录"
                    }

                    // 明细：时间 / 流程·步骤 / 错误 / 当帧文字 / 截图（点击开原图）
                    RowLayout {
                        objectName: "dailyFailureGrid"
                        Layout.fillWidth: true
                        spacing: 10
                        visible: root.failureItems.length > 0

                        Repeater {
                            model: root.failureCols

                            ColumnLayout {
                                Layout.fillWidth: true
                                Layout.preferredWidth: 1
                                Layout.alignment: Qt.AlignTop
                                spacing: 10

                                Repeater {
                                    model: root.failureBuckets[index] || []
                                    delegate: failureCardComponent
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    // ── 游戏结果卡片（单张卡片的两种列复用同一个组件）──
    Component {
        id: gameCardComponent

        Rectangle {
            id: gameCard
            readonly property string cardState: root.effectiveState(modelData)
            readonly property int subFailedCount: root.failedTaskCount(modelData)
            readonly property int taskCount: (modelData.tasks || []).length

            Layout.fillWidth: true
            Layout.preferredHeight: gameResultCol.implicitHeight
            // 卡片主体用纯白底提升明细可读性，状态色集中在顶部浅色标题带 + 左侧细色条 + 边框，
            // 避免 20+ 行高卡片整张铺满浅绿/浅红底色造成视觉疲劳（结论口径仍只认 completion_state）。
            color: Theme.bgSurface
            radius: 10
            border.color: root.gameBorderColor(modelData)
            border.width: 1
            clip: true

            ColumnLayout {
                id: gameResultCol
                anchors.fill: parent
                spacing: 0

                // ── 顶部状态色标题带 ──
                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: headerRow.implicitHeight + 18
                    color: root.gameHeaderTint(modelData)

                    // 左侧状态色条
                    Rectangle {
                        anchors.left: parent.left
                        anchors.top: parent.top
                        anchors.bottom: parent.bottom
                        width: 4
                        color: root.gameStripeColor(modelData)
                    }

                    RowLayout {
                        id: headerRow
                        anchors.fill: parent
                        anchors.leftMargin: 16
                        anchors.rightMargin: 12
                        anchors.topMargin: 9
                        anchors.bottomMargin: 9
                        spacing: 8

                        HusText {
                            text: modelData.game_name || modelData.game_key
                            font.pixelSize: Math.round(15 * root.fs)
                            font.bold: true
                            color: Theme.text
                            Layout.fillWidth: true
                            elide: Text.ElideRight
                        }

                        // 独立流程小标记，一眼区分游戏与非游戏流程
                        Rectangle {
                            visible: root.isWorkflowItem(modelData)
                            implicitWidth: wfTagText.implicitWidth + 10
                            implicitHeight: wfTagText.implicitHeight + 4
                            radius: 4
                            color: Theme.bgSurface
                            border.color: Theme.border
                            border.width: 1

                            HusText {
                                id: wfTagText
                                anchors.centerIn: parent
                                text: "流程"
                                font.pixelSize: Math.round(10 * root.fs)
                                color: Theme.textSecondary
                            }
                        }

                        HusTag {
                            // 徽标=卡片结论，只跟 completion_state（关键指标口径，
                            // 如白荆只看活跃度、绝区零只看活跃度奖励）：
                            // 活跃度满→全部完成，未满→未完成；俱乐部每日任务
                            // 失败等细枝末节只留在任务明细，不拖卡片结论
                            // （2026-10-19 定案）。字段缺失的老数据才回退旧逻辑。
                            text: {
                                if (modelData.not_started === true) return "未开始"
                                var st = modelData.completion_state
                                if (st === "completed") return "全部完成"
                                if (st === "failed") return "有失败"
                                if (st === "unknown") return "未刷新"
                                if (st === "pending") return "未完成"
                                return modelData.is_all_success ? "全部完成" : (modelData.has_failed ? "有失败" : "进行中")
                            }
                            tagState: {
                                if (modelData.not_started === true) return HusTag.State_Default
                                var st = modelData.completion_state
                                if (st === "completed") return HusTag.State_Success
                                if (st === "failed") return HusTag.State_Error
                                if (st === "pending") return HusTag.State_Warning
                                if (st === "unknown") return HusTag.State_Warning
                                return modelData.is_all_success ? HusTag.State_Success : (modelData.has_failed ? HusTag.State_Error : HusTag.State_Warning)
                            }
                        }

                        HusText {
                            // 头部右侧数字跟卡片结论分工：
                            // 已完成→只显示完成度；失败→失败计数；未完成→完成度 · 失败 N 项。
                            text: {
                                if (modelData.not_started === true) return "待执行"
                                var st = modelData.completion_state
                                var failed = root.failedTaskCount(modelData)
                                var p = modelData.progress_percent || 0
                                var src = modelData.progress_source
                                var pctTxt = ""
                                if (src === "script_failed") {
                                    pctTxt = "脚本失败"
                                } else if (src && src !== "script") {
                                    pctTxt = p + "%"
                                } else {
                                    pctTxt = "脚本 " + p + "%"
                                }
                                if (st === "completed") return pctTxt
                                if (st === "failed") return "失败 " + failed + " 项"
                                if (st === undefined) {
                                    return failed > 0 ? ("失败 " + failed + " 项") : pctTxt
                                }
                                return failed > 0 ? (pctTxt + " · 失败 " + failed + " 项") : pctTxt
                            }
                            font.pixelSize: Math.round(12 * root.fs)
                            font.bold: true
                            color: {
                                var st = modelData.completion_state
                                if (st === "failed") return Theme.danger
                                if (st === undefined && root.failedTaskCount(modelData) > 0) return Theme.danger
                                return Theme.textSecondary
                            }
                        }
                    }

                    // 标题带底部分隔线
                    Rectangle {
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.bottom: parent.bottom
                        height: 1
                        color: root.gameBorderColor(modelData)
                        opacity: 0.65
                    }
                }

                // ── 卡片主体（任务明细 / 异常 / 验证截图）──
                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.leftMargin: 12
                    Layout.rightMargin: 12
                    Layout.topMargin: 10
                    Layout.bottomMargin: 12
                    spacing: 5

                    // 关键指标已达成但明细存在失败项时给一条温和提示，避免“全部完成”与下方红叉令人困惑
                    Rectangle {
                        visible: gameCard.cardState === "completed" && gameCard.subFailedCount > 0
                        Layout.fillWidth: true
                        Layout.preferredHeight: subWarnText.implicitHeight + 8
                        Layout.bottomMargin: 3
                        radius: 6
                        color: Theme.warningSoft
                        border.color: "#fde68a"
                        border.width: 1

                        HusText {
                            id: subWarnText
                            anchors.verticalCenter: parent.verticalCenter
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.leftMargin: 8
                            anchors.rightMargin: 8
                            text: "关键指标已达成，另有 " + gameCard.subFailedCount + " 项明细失败（不影响完成判定）"
                            font.pixelSize: Math.round(11 * root.fs)
                            color: "#b45309"
                            elide: Text.ElideRight
                        }
                    }

                    // Task details
                    Repeater {
                        model: modelData.tasks || []

                        ColumnLayout {
                            id: taskCol
                            readonly property bool isSign: modelData.is_sign_task === true
                            readonly property bool isStale: !!(modelData.extra && modelData.extra.stale === true)
                            readonly property bool hasBar: root.hasMeter(modelData)
                            readonly property var summaryChips: root.parseSummaryChips(modelData.message || "")
                            readonly property string mainMsg: {
                                var msg = modelData.message || ""
                                var cur = modelData.current
                                var tot = modelData.total
                                if (taskCol.isStale) {
                                    // stale 时右侧只保留简洁数值，原因挪到下方弱化小行
                                    return msg
                                }
                                if (cur !== undefined && cur !== null &&
                                    tot !== undefined && tot !== null && tot > 0) {
                                    var pct = Math.round(cur / tot * 100)
                                    var frac = cur + "/" + tot + " (" + pct + "%)"
                                    if (msg.indexOf(cur + "/" + tot) === -1) {
                                        return msg ? msg + "  " + frac : frac
                                    }
                                    return msg
                                }
                                return msg
                            }

                            Layout.fillWidth: true
                            spacing: 3

                            // 签到附属项上分隔线
                            Rectangle {
                                visible: taskCol.isSign && index > 0
                                Layout.fillWidth: true
                                Layout.topMargin: 2
                                Layout.bottomMargin: 2
                                Layout.preferredHeight: 1
                                color: Theme.hairline
                            }

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 7

                                // 统一圆角状态小徽标（HusIconText 矢量图标，跨字体清晰无方框）
                                Rectangle {
                                    Layout.preferredWidth: 18
                                    Layout.preferredHeight: 18
                                    Layout.alignment: Qt.AlignVCenter
                                    radius: 5
                                    color: root.taskBadgeBg(modelData)
                                    border.color: root.taskBadgeBorder(modelData)
                                    border.width: border.color.a > 0 ? 1 : 0

                                    HusIconText {
                                        anchors.centerIn: parent
                                        iconSource: root.taskIconSource(modelData)
                                        iconSize: Math.round(10 * root.fs)
                                        color: root.taskBadgeColor(modelData)
                                    }
                                }

                                HusText {
                                    text: taskCol.isSign ? "签到" : (modelData.task_name || modelData.task_key)
                                    font.pixelSize: Math.round((taskCol.isSign ? 12 : 13) * root.fs)
                                    color: taskCol.isSign ? Theme.textSecondary : (modelData.status === "failed" ? Theme.danger : Theme.text)
                                    Layout.fillWidth: true
                                    Layout.alignment: Qt.AlignVCenter
                                    elide: Text.ElideRight
                                }

                                // 签到附属小标
                                Rectangle {
                                    visible: taskCol.isSign
                                    implicitWidth: signMetaTxt.implicitWidth + 8
                                    implicitHeight: signMetaTxt.implicitHeight + 2
                                    radius: 4
                                    color: Theme.bgSubtle
                                    border.color: Theme.hairline
                                    border.width: 1
                                    Layout.alignment: Qt.AlignVCenter

                                    HusText {
                                        id: signMetaTxt
                                        anchors.centerIn: parent
                                        text: "附属"
                                        font.pixelSize: Math.round(10 * root.fs)
                                        color: Theme.textTertiary
                                    }
                                }

                                // stale 仅展示小标
                                Rectangle {
                                    visible: taskCol.isStale
                                    implicitWidth: staleTagTxt.implicitWidth + 8
                                    implicitHeight: staleTagTxt.implicitHeight + 2
                                    radius: 4
                                    color: Theme.bgSubtle
                                    border.color: Theme.hairline
                                    border.width: 1
                                    Layout.alignment: Qt.AlignVCenter

                                    HusText {
                                        id: staleTagTxt
                                        anchors.centerIn: parent
                                        text: "仅展示"
                                        font.pixelSize: Math.round(10 * root.fs)
                                        color: Theme.textTertiary
                                    }
                                }

                                HusText {
                                    visible: taskCol.summaryChips.length === 0 && taskCol.mainMsg !== ""
                                    text: taskCol.mainMsg
                                    font.pixelSize: Math.round(12 * root.fs)
                                    font.bold: taskCol.hasBar && !taskCol.isStale
                                    color: modelData.status === "failed"
                                           ? Theme.danger
                                           : (taskCol.isStale ? Theme.textSecondary : Theme.textSecondary)
                                    Layout.alignment: Qt.AlignVCenter
                                    // 多列卡片变窄后限制消息最大占比，超长省略而不是把任务名挤没。
                                    Layout.maximumWidth: Math.max(120, Math.round(root.width / root.resultCols * 0.48))
                                    elide: Text.ElideRight
                                }
                            }

                            // stale 原因单独一行弱化展示，不和右侧数值挤在一起截断
                            HusText {
                                visible: taskCol.isStale && !!(modelData.extra && modelData.extra.stale_reason)
                                text: modelData.extra ? (modelData.extra.stale_reason || "未刷新") : ""
                                font.pixelSize: Math.round(10 * root.fs)
                                color: Theme.textTertiary
                                Layout.fillWidth: true
                                Layout.leftMargin: 24
                                elide: Text.ElideRight
                            }

                            // 聚合消息平铺成小标签：与任务名左缘对齐，去 emoji 改圆点/简洁字形
                            Flow {
                                visible: taskCol.summaryChips.length > 0
                                Layout.fillWidth: true
                                Layout.leftMargin: 24
                                Layout.topMargin: 2
                                Layout.bottomMargin: 2
                                Layout.preferredHeight: implicitHeight
                                spacing: 6

                                Repeater {
                                    model: taskCol.summaryChips

                                    Rectangle {
                                        width: chipRow.implicitWidth + 14
                                        height: chipRow.implicitHeight + 6
                                        radius: 6
                                        color: modelData.icon === "❌" ? Theme.dangerSoft :
                                               (modelData.icon === "✅" ? Theme.successSoft : Theme.bgSubtle)
                                        border.color: modelData.icon === "❌" ? "#fecaca" :
                                                      (modelData.icon === "✅" ? "#bbf7d0" : Theme.border)
                                        border.width: 1

                                        RowLayout {
                                            id: chipRow
                                            anchors.centerIn: parent
                                            spacing: 5

                                            HusIconText {
                                                iconSource: modelData.icon === "❌" ? HusIcon.CloseOutlined
                                                          : (modelData.icon === "✅" ? HusIcon.CheckOutlined : HusIcon.DoubleRightOutlined)
                                                iconSize: Math.round(10 * root.fs)
                                                color: modelData.icon === "❌" ? Theme.danger :
                                                       (modelData.icon === "✅" ? Theme.success : Theme.textSecondary)
                                                Layout.alignment: Qt.AlignVCenter
                                            }
                                            HusText {
                                                text: modelData.name
                                                font.pixelSize: Math.round(11 * root.fs)
                                                font.bold: modelData.icon === "❌"
                                                color: modelData.icon === "❌" ? Theme.danger : Theme.text
                                                Layout.alignment: Qt.AlignVCenter
                                            }
                                            HusText {
                                                visible: modelData.note !== ""
                                                text: modelData.note
                                                font.pixelSize: Math.round(10 * root.fs)
                                                color: Theme.textSecondary
                                                Layout.alignment: Qt.AlignVCenter
                                            }
                                        }
                                    }
                                }
                            }

                            // 进度条：缩进与任务名对齐，避免满宽粗绿线像分隔线一样切断卡片
                            Rectangle {
                                visible: taskCol.hasBar
                                Layout.fillWidth: true
                                Layout.leftMargin: 24
                                Layout.topMargin: 1
                                Layout.bottomMargin: 4
                                Layout.preferredHeight: 4
                                color: Theme.hairline
                                radius: 2

                                Rectangle {
                                    property real ratio: {
                                        var cur = modelData.current || 0
                                        var tot = modelData.total || 1
                                        return tot > 0 ? Math.min(1.0, cur / tot) : 0
                                    }
                                    width: parent.width * ratio
                                    height: parent.height
                                    // stale 数据用中性灰蓝条，避免“未刷新/无日期归属”数据用亮绿条误导完成感
                                    color: taskCol.isStale
                                           ? "#94a3b8"
                                           : (modelData.status === "success" ? Theme.success :
                                              (modelData.status === "failed" ? Theme.danger : Theme.warning))
                                    radius: 2
                                }
                            }

                            // 签到附属项下分隔线
                            Rectangle {
                                visible: taskCol.isSign && index < gameCard.taskCount - 1
                                Layout.fillWidth: true
                                Layout.topMargin: 2
                                Layout.bottomMargin: 2
                                Layout.preferredHeight: 1
                                color: Theme.hairline
                            }
                        }
                    }

                    // Error messages
                    Repeater {
                        model: modelData.errors || []
                        Rectangle {
                            Layout.fillWidth: true
                            Layout.preferredHeight: errTxt.implicitHeight + 10
                            radius: 6
                            color: Theme.dangerSoft
                            border.color: "#fecaca"
                            border.width: 1

                                HusText {
                                    id: errTxt
                                    anchors.verticalCenter: parent.verticalCenter
                                    anchors.left: parent.left
                                    anchors.right: parent.right
                                    anchors.leftMargin: 8
                                    anchors.rightMargin: 8
                                    text: modelData
                                    font.pixelSize: Math.round(11 * root.fs)
                                    color: Theme.danger
                                    wrapMode: Text.Wrap
                                }
                        }
                    }

                    // 验证截图：固定附件位（卡片底部），不再插在任务清单
                    // 中间把列表截断（2026-10-19 排版问题）
                    Rectangle {
                        visible: !!root.findVerifyImage(modelData.tasks || [])
                        Layout.fillWidth: true
                        Layout.topMargin: 4
                        Layout.preferredHeight: visible ? 170 : 0
                        color: Theme.bgSubtle
                        radius: 8
                        border.color: Theme.border
                        border.width: 1
                        clip: true

                        Image {
                            anchors.fill: parent
                            anchors.margins: 4
                            source: root.findVerifyImage(modelData.tasks || [])
                            fillMode: Image.PreserveAspectFit
                            cache: false
                            asynchronous: true
                            smooth: true
                            mipmap: true
                        }
                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: bridge.openBaijingVerifyImage(root.findVerifyImage(modelData.tasks || []))
                        }
                        Rectangle {
                            anchors.top: parent.top
                            anchors.left: parent.left
                            anchors.margins: 6
                            color: Qt.rgba(0,0,0,0.52)
                            radius: 4
                            width: capText.implicitWidth + 12
                            height: capText.implicitHeight + 4
                            visible: parent.visible
                            HusText {
                                id: capText
                                anchors.centerIn: parent
                                text: "验证截图"
                                font.pixelSize: Math.round(10 * root.fs)
                                color: "white"
                            }
                        }
                        Rectangle {
                            anchors.bottom: parent.bottom
                            anchors.right: parent.right
                            anchors.margins: 6
                            color: Qt.rgba(0,0,0,0.52)
                            radius: 4
                            width: tipText.implicitWidth + 12
                            height: tipText.implicitHeight + 4
                            visible: parent.visible
                            HusText {
                                id: tipText
                                anchors.centerIn: parent
                                text: "点击查看原图"
                                font.pixelSize: Math.round(10 * root.fs)
                                color: "white"
                            }
                        }
                    }
                }
            }
        }
    }

    // ── 历史回看单款游戏（多列复用）──
    Component {
        id: historyGameComponent

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 3

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                HusText {
                    text: modelData.game_name || modelData.game_key
                    font.pixelSize: Math.round(13 * root.fs)
                    font.bold: true
                    Layout.fillWidth: true
                    elide: Text.ElideRight
                }
                HusTag {
                    text: {
                        var st = modelData.completion_state
                        if (st === "completed") return "已完成"
                        if (st === "unknown") return "数据未刷新"
                        if (st === "failed") return "有失败"
                        return "未完成"
                    }
                    tagState: {
                        var st = modelData.completion_state
                        if (st === "completed") return HusTag.State_Success
                        if (st === "failed") return HusTag.State_Error
                        return HusTag.State_Warning
                    }
                }
                HusText {
                    text: (modelData.progress_percent || 0) + "%"
                    font.pixelSize: Math.round(12 * root.fs)
                    color: Theme.textSecondary
                }
            }
            // 关键任务明细（只列带数值的，避免刷屏）
            Repeater {
                model: {
                    var out = []
                    var ts = modelData.tasks || []
                    for (var i = 0; i < ts.length; i++) {
                        if (ts[i].total > 0) out.push(ts[i])
                    }
                    return out
                }
                HusText {
                    text: "  · " + modelData.task_name + " " + (modelData.message || "")
                    font.pixelSize: Math.round(11 * root.fs)
                    color: Theme.textSecondary
                    Layout.fillWidth: true
                    elide: Text.ElideRight
                }
            }
        }
    }

    // ── 失败明细卡片（多列复用）──
    Component {
        id: failureCardComponent

        Rectangle {
            id: failureRow
            Layout.fillWidth: true
            Layout.preferredHeight: failCol.implicitHeight + 16
            radius: 8
            color: "#ffffff"
            border.color: "#e4e4e7"
            border.width: 1

            ColumnLayout {
                id: failCol
                anchors.fill: parent
                anchors.margins: 8
                spacing: 4

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    HusText {
                        text: modelData.time_text || ""
                        font.pixelSize: Math.round(11 * root.fs)
                        color: "#a1a1aa"
                    }
                    HusText {
                        text: (modelData.flow_key || "?") + " / " + (modelData.step || "?")
                        font.pixelSize: Math.round(13 * root.fs)
                        font.bold: true
                        Layout.fillWidth: true
                        elide: Text.ElideRight
                    }
                    HusTag { text: modelData.game_key || "-"; tagState: HusTag.State_Warning }
                }

                HusText {
                    text: modelData.error || ""
                    font.pixelSize: Math.round(12 * root.fs)
                    color: "#dc2626"
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                }

                HusText {
                    visible: (modelData.ocr_texts || []).length > 0
                    text: "当帧文字: " + (modelData.ocr_texts || []).join(" ｜ ")
                    font.pixelSize: Math.round(11 * root.fs)
                    color: "#71717a"
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                    maximumLineCount: 2
                    elide: Text.ElideRight
                }

                Rectangle {
                    visible: !!modelData.image_url
                    Layout.fillWidth: true
                    Layout.preferredHeight: visible ? 150 : 0
                    color: "#f4f4f5"
                    radius: 8
                    border.color: "#e4e4e7"
                    border.width: 1
                    clip: true

                    Image {
                        anchors.fill: parent
                        anchors.margins: 4
                        source: modelData.image_url || ""
                        fillMode: Image.PreserveAspectFit
                        cache: false
                        asynchronous: true
                        smooth: true
                        mipmap: true
                    }
                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: bridge.openFlowFailureImage(modelData.image_url || "")
                    }
                    Rectangle {
                        anchors.bottom: parent.bottom
                        anchors.right: parent.right
                        anchors.margins: 4
                        color: Qt.rgba(0,0,0,0.45)
                        radius: 4
                        width: failTip.implicitWidth + 10
                        height: failTip.implicitHeight + 4
                        visible: parent.visible
                        HusText {
                            id: failTip
                            anchors.centerIn: parent
                            text: "点击查看原图"
                            font.pixelSize: Math.round(10 * root.fs)
                            color: "white"
                        }
                    }
                }

                // 无截图时先把原因写清楚：以前这里只给一个「打开证据目录」按钮，
                // 目录里根本没有这张图，看起来像取证丢了（2026-11-22 复盘：
                // 不留证据图）。真正原因是失败当刻拿不到窗口画面——
                // hwnd 无效（测试桩/窗口已关）或窗口最小化。
                RowLayout {
                    visible: !modelData.image_url
                    spacing: 8
                    HusText {
                        text: modelData.hwnd
                              ? ("无截图：失败当刻窗口句柄 " + modelData.hwnd + " 取不到画面")
                              : "无截图：失败当刻没有可用窗口"
                        font.pixelSize: Math.round(11 * root.fs)
                        color: "#a1a1aa"
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                    }
                    HusButton {
                        text: "打开证据目录"
                        type: HusButton.Type_Outlined
                        onClicked: bridge.openFlowFailureDir()
                    }
                }
            }
        }
    }
}
