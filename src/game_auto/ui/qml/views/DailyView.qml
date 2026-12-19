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

    // ── Game options ──
    property var gameOptions: [
        { key: "genshin",   name: "原神",       checked: true },
        { key: "honkai_sr", name: "星穹铁道",   checked: true },
        { key: "zzz",       name: "绝区零",     checked: true },
        { key: "wuwa",      name: "鸣潮",       checked: true },
        { key: "nikki",     name: "无限暖暖",   checked: true },
        { key: "endfield",  name: "终末地",     checked: true },
        { key: "nte",       name: "异环",       checked: true },
        { key: "baijing",   name: "白荆回廊",   checked: true }
    ]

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
        var done = 0, failed = 0, pending = 0, unknown = 0, notStarted = 0
        for (var i = 0; i < games.length; i++) {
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
        var txt = dateKey + " 记录：" + recorded + " 款游戏，" + done + " 完成，" + failed + " 失败"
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
        for (var i = 0; i < gameOptionsRepeater.count; i++) {
            var item = gameOptionsRepeater.itemAt(i)
            if (item && item.checked) keys.push(gameOptions[i].key)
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
        var games = root.progressData.games || []
        return Math.max(1, Math.min(root.cardCols, games.length))
    }
    readonly property var resultBuckets: root.splitBalanced(
        root.progressData.games || [], root.resultCols, root.gameWeight)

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

    Component.onCompleted: {
        _lastLoadTs = Date.now()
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
                                text: "统一查询原神 / 星铁 / 绝区零 / 鸣潮 / 暖暖 / 终末地 / 异环 / 白荆回廊的每日完成度（含白荆验证截图）。"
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
                            text: "刷新每日进度"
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
                        Layout.fillWidth: true
                        Layout.preferredHeight: 1
                        color: Theme.hairline
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10

                        HusText {
                            text: "查询范围"
                            font.pixelSize: Math.round(12 * root.fs)
                            color: Theme.textSecondary
                            Layout.alignment: Qt.AlignTop
                            Layout.topMargin: 5
                        }

                        // 勾选项按列铺满整行：宽屏 8 列一行排开，窄屏自动降列换行
                        GridLayout {
                            Layout.fillWidth: true
                            columns: root.width >= 1240 ? 8 : (root.width >= 760 ? 4 : 2)
                            columnSpacing: 12
                            rowSpacing: 6

                            Repeater {
                                id: gameOptionsRepeater
                                model: root.gameOptions
                                HusCheckBox {
                                    text: modelData.name
                                    checked: modelData.checked
                                    Layout.fillWidth: true
                                    Layout.preferredWidth: 1
                                }
                            }
                        }
                    }
                }
            }

            // ── 查询结果标题行：标题 + 状态摘要 + 底色图例 ──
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

                // 状态色条图例：解释卡片左侧色条，窄窗口隐藏给摘要文字让位
                RowLayout {
                    visible: root.width >= 820
                    spacing: 10

                    Repeater {
                        model: [
                            { label: "全部完成", color: Theme.success },
                            { label: "有失败", color: Theme.danger },
                            { label: "未完成", color: Theme.warning },
                            { label: "未开始", color: Theme.textTertiary }
                        ]

                        RowLayout {
                            spacing: 4

                            Rectangle {
                                Layout.preferredWidth: 8
                                Layout.preferredHeight: 8
                                radius: 4
                                color: modelData.color
                            }
                            HusText {
                                text: modelData.label
                                font.pixelSize: Math.round(11 * root.fs)
                                color: Theme.textTertiary
                            }
                        }
                    }
                }
            }

            // Empty state
            HusEmpty {
                Layout.fillWidth: true
                Layout.preferredHeight: 160
                visible: (root.progressData.games || []).length === 0
                description: "暂无数据，请先刷新"
            }

            // Game result cards：按列均衡铺开（每列独立堆叠，不强制行对齐）
            RowLayout {
                objectName: "dailyResultsGrid"
                Layout.fillWidth: true
                spacing: 12
                visible: (root.progressData.games || []).length > 0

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
                                        color: "#ececee"
                                        Rectangle {
                                            anchors.left: parent.left
                                            anchors.top: parent.top
                                            anchors.bottom: parent.bottom
                                            width: Math.max(0, parent.width * (modelData.completion_rate || 0) / 100)
                                            radius: 4
                                            color: {
                                                var r = modelData.completion_rate || 0
                                                if (r >= 90) return "#16a34a"
                                                if (r >= 60) return "#d97706"
                                                return "#dc2626"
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
            Layout.fillWidth: true
            Layout.preferredHeight: gameResultCol.implicitHeight + 24
            // 卡片底色只跟 completion_state（关键指标口径）走：
            // 完成=绿、关键指标失败=红、活跃度未满/未刷新=米白。
            // 俱乐部每日任务失败等细枝末节不染红、不漂绿
            // （白荆 15/100+俱乐部失败曾被染成红底"有失败"，
            // 2026-10-19 定案：结论只认活跃度）。
            // 字段缺失的老数据才回退旧逻辑。
            color: {
                var st = modelData.completion_state
                if (st === "completed") return Theme.successSoft
                if (st === "failed") return Theme.dangerSoft
                if (st === "pending") return Theme.bgSurface
                if (st === "unknown") return Theme.bgSurface
                return modelData.is_all_success ? Theme.successSoft
                                                : (modelData.has_failed ? Theme.dangerSoft : Theme.bgSurface)
            }
            radius: 10
            border.color: Theme.border
            border.width: 1

            // 左侧状态色条：宽屏多列后卡片变小，只靠底色浅色差不够一眼分辨结论
            Rectangle {
                anchors.left: parent.left
                anchors.leftMargin: 5
                anchors.verticalCenter: parent.verticalCenter
                width: 3
                height: Math.max(0, parent.height - 24)
                radius: 2
                color: root.gameStripeColor(modelData)
            }

            ColumnLayout {
                id: gameResultCol
                anchors.fill: parent
                anchors.margins: 12
                anchors.leftMargin: 16
                spacing: 6

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8

                    HusText {
                        text: modelData.game_name || modelData.game_key
                        font.pixelSize: Math.round(16 * root.fs)
                        font.bold: true
                        Layout.fillWidth: true
                        elide: Text.ElideRight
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
                        // 已完成→只显示完成度。边角失败不翻旧账——绝区零
                        // 活跃度已满但 5 个边角任务失败，头顶"失败 5 项"
                        // 会自己打脸（2026-10-19 定案：细枝末节
                        // 只在任务明细里看）。
                        // 失败→失败计数（如"失败 3 项"），替代会误导的
                        // "脚本 0%"（薅羊毛集合事故）。
                        // 未完成→完成度为主，失败计数作后缀。
                        // progress_source 标明百分比口径：有真实计数
                        // （如白荆活跃度 15/100）时是游玩进度，
                        // 否则是脚本子任务完成比例，加 "脚本" 前缀避免误读。
                        text: {
                            if (modelData.not_started === true) return "待执行"
                            var st = modelData.completion_state
                            var failed = root.failedTaskCount(modelData)
                            var p = modelData.progress_percent || 0
                            var src = modelData.progress_source
                            var pctTxt = ""
                            if (src === "script_failed") {
                                // 本次脚本没跑完：不能显示上一次 run 的 100%
                                pctTxt = "脚本失败"
                            } else if (src && src !== "script") {
                                pctTxt = p + "%"
                            } else {
                                pctTxt = "脚本 " + p + "%"
                            }
                            if (st === "completed") return pctTxt
                            if (st === "failed") return "失败 " + failed + " 项"
                            if (st === undefined) {
                                // 老数据无 completion_state：保持旧行为
                                return failed > 0 ? ("失败 " + failed + " 项") : pctTxt
                            }
                            // pending / unknown：完成度为主，失败计数作后缀
                            return failed > 0 ? (pctTxt + " · 失败 " + failed + " 项") : pctTxt
                        }
                        font.pixelSize: Math.round(13 * root.fs)
                        color: {
                            // 只有"失败"结论才染红；未完成卡片的失败计数
                            // 只是明细提示，不抢结论的颜色
                            var st = modelData.completion_state
                            if (st === "failed") return "#dc2626"
                            if (st === undefined && root.failedTaskCount(modelData) > 0) return "#dc2626"
                            return "#71717a"
                        }
                    }
                }

                // Task details
                Repeater {
                    model: modelData.tasks || []

                    ColumnLayout {
                        id: taskCol
                        Layout.fillWidth: true
                        spacing: 3
                        // 聚合消息拆出的小标签；空数组表示按整行文本显示
                        property var summaryChips: root.parseSummaryChips(modelData.message || "")
                        // 签到任务走附属样式：左侧加边条 + 任务名前加 📬
                        Rectangle {
                            visible: modelData.is_sign_task === true
                            Layout.fillWidth: true
                            Layout.leftMargin: 4
                            Layout.preferredHeight: 1
                            color: "#e4e4e7"
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 6

                            HusText {
                                text: {
                                    if (modelData.is_sign_task === true) {
                                        if (modelData.status === "success") return "📬"
                                        if (modelData.status === "failed") return "📭"
                                        return "📨"
                                    }
                                    var s = modelData.status
                                    // 有真实计数且未满（如日常任务 2/15、活跃度 15/100）：
                                    // 显示部分完成 ◐，不打 ✅——2026-10-19 白荆日常
                                    // 2/15 被打成 ✅，用户以为做完了。
                                    var cur = modelData.current
                                    var tot = modelData.total
                                    if (cur !== undefined && cur !== null &&
                                        tot !== undefined && tot !== null && tot > 0 &&
                                        cur < tot && (s === "success" || s === "already")) {
                                        return "◐"
                                    }
                                    if (s === "success") return "✅"
                                    if (s === "failed") return "❌"
                                    if (s === "already") return "✔"
                                    if (s === "skipped") return "⏭"
                                    return "⏳"
                                }
                                font.pixelSize: Math.round(14 * root.fs)
                            }
                            HusText {
                                text: (modelData.is_sign_task === true ? "签到" : (modelData.task_name || modelData.task_key)) + (modelData.is_sign_task === true ? "（附属项，不计入完成度）" : "")
                                font.pixelSize: Math.round(13 * root.fs)
                                color: modelData.is_sign_task === true ? "#a1a1aa" : "#18181b"
                                font.italic: modelData.is_sign_task === true
                                Layout.fillWidth: true
                                elide: Text.ElideRight
                            }
                            HusText {
                                // 拆成小标签后不再重复整行消息（那条串本来就是子流程汇总）
                                visible: taskCol.summaryChips.length === 0
                                text: {
                                    var msg = modelData.message || ""
                                    var cur = modelData.current
                                    var tot = modelData.total
                                    // 官方 API 未刷新（如鸣潮活跃度需进游戏才更新）
                                    // 时 cur 为 0，不能当真实进度展示
                                    var ex = modelData.extra
                                    if (ex && ex.stale === true) {
                                        // 有具体原因就显示原因（如「脚本未完成，活跃度未采集」）
                                        return msg + "  （" + (ex.stale_reason || "未刷新") + "）"
                                    }
                                    if (cur !== undefined && cur !== null &&
                                        tot !== undefined && tot !== null && tot > 0) {
                                        var pct = Math.round(cur / tot * 100)
                                        var frac = cur + "/" + tot + " (" + pct + "%)"
                                        // 消息里已含该分数（如"活跃度 15/100"）则不重复拼接
                                        if (msg.indexOf(cur + "/" + tot) === -1) {
                                            return msg ? msg + "  " + frac : frac
                                        }
                                        return msg
                                    }
                                    return msg
                                }
                                font.pixelSize: Math.round(12 * root.fs)
                                color: modelData.status === "failed" ? "#dc2626" : "#71717a"
                                // 多列卡片变窄后限制消息最大占比，超长省略而不是把任务名挤没。
                                // 不用 parent.width：布局尺寸依赖自身宽度会触发 recursive rearrange。
                                Layout.maximumWidth: Math.max(140, Math.round(root.width / root.resultCols * 0.46))
                                elide: Text.ElideRight
                            }
                        }

                        // 聚合消息平铺成小标签：放不下自动换行，失败子项染红一眼可见，
                        // 不再靠一行超长文本撑爆卡片（2026-12-11）。
                        Flow {
                            visible: taskCol.summaryChips.length > 0
                            Layout.fillWidth: true
                            Layout.preferredHeight: implicitHeight
                            spacing: 6

                            Repeater {
                                model: taskCol.summaryChips

                                Rectangle {
                                    width: chipRow.implicitWidth + 16
                                    height: chipRow.implicitHeight + 8
                                    radius: 6
                                    color: modelData.icon === "❌" ? "#fef2f2" :
                                           (modelData.icon === "✅" ? "#ecfdf5" : "#f4f4f5")
                                    border.color: modelData.icon === "❌" ? "#fecaca" :
                                                  (modelData.icon === "✅" ? "#bbf7d0" : "#e4e4e7")
                                    border.width: 1

                                    RowLayout {
                                        id: chipRow
                                        anchors.centerIn: parent
                                        spacing: 4

                                        HusText {
                                            text: modelData.icon
                                            font.pixelSize: Math.round(12 * root.fs)
                                            Layout.alignment: Qt.AlignVCenter
                                        }
                                        HusText {
                                            text: modelData.name
                                            font.pixelSize: Math.round(12 * root.fs)
                                            font.bold: modelData.icon === "❌"
                                            color: modelData.icon === "❌" ? "#dc2626" : "#18181b"
                                            Layout.alignment: Qt.AlignVCenter
                                        }
                                        HusText {
                                            visible: modelData.note !== ""
                                            text: modelData.note
                                            font.pixelSize: Math.round(11 * root.fs)
                                            color: "#71717a"
                                            Layout.alignment: Qt.AlignVCenter
                                        }
                                    }
                                }
                            }
                        }

                        // 进度条：仅有 current/total 的任务显示（签到不显示进度条）
                        Rectangle {
                            visible: {
                                if (modelData.is_sign_task === true) return false
                                var cur = modelData.current
                                var tot = modelData.total
                                return cur !== undefined && cur !== null &&
                                       tot !== undefined && tot !== null && tot > 0
                            }
                            Layout.fillWidth: true
                            Layout.preferredHeight: 4
                            color: "#ececee"
                            radius: 2

                            Rectangle {
                                property real ratio: {
                                    var cur = modelData.current || 0
                                    var tot = modelData.total || 1
                                    return tot > 0 ? Math.min(1.0, cur / tot) : 0
                                }
                                width: parent.width * ratio
                                height: parent.height
                                color: modelData.status === "success" ? "#16a34a" :
                                       (modelData.status === "failed" ? "#dc2626" : "#d97706")
                                radius: 2
                            }
                        }

                    }
                }

                // Error messages
                Repeater {
                    model: modelData.errors || []
                    HusText {
                        text: "⚠ " + modelData
                        font.pixelSize: Math.round(12 * root.fs)
                        color: "#dc2626"
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                    }
                }

                // 验证截图：固定附件位（卡片底部），不再插在任务清单
                // 中间把列表截断（2026-10-19 排版问题）
                Rectangle {
                    visible: !!root.findVerifyImage(modelData.tasks || [])
                    Layout.fillWidth: true
                    Layout.preferredHeight: visible ? 170 : 0
                    color: "#f4f4f5"
                    radius: 8
                    border.color: "#e4e4e7"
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
                    }
                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: bridge.openBaijingVerifyImage(root.findVerifyImage(modelData.tasks || []))
                    }
                    // 左上角附件说明
                    Rectangle {
                        anchors.top: parent.top
                        anchors.left: parent.left
                        anchors.margins: 4
                        color: Qt.rgba(0,0,0,0.45)
                        radius: 4
                        width: capText.implicitWidth + 10
                        height: capText.implicitHeight + 4
                        visible: parent.visible
                        HusText {
                            id: capText
                            anchors.centerIn: parent
                            text: "📎 验证截图"
                            font.pixelSize: Math.round(10 * root.fs)
                            color: "white"
                        }
                    }
                    // 右下角提示
                    Rectangle {
                        anchors.bottom: parent.bottom
                        anchors.right: parent.right
                        anchors.margins: 4
                        color: Qt.rgba(0,0,0,0.45)
                        radius: 4
                        width: tipText.implicitWidth + 10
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
