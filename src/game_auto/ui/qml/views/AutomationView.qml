import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import HuskarUI.Basic
import "../components"

// 总览仪表盘（原 AutomationView）：Hero 执行预测 + 4 张 KPI 指标卡 + 预计执行预览 + 上次运行/快捷启动/建议检查。
// 实时日志流与完整队列/定时管理已拆至独立 RunConsoleView.qml；周期流程开关仍在「一条龙配置」页。
Item {
    id: root
    objectName: "automationOverviewRoot"

    readonly property real fs: Application.window ? Application.window.fontScale : 1
    function fsPx(base) { return Math.max(12, Math.round(base * root.fs)) }

    // ── 数据状态 ──
    property var appList: []
    property var overviewData: ({})
    property var lastRunData: ({})
    property var queueItems: []
    property var schedTasks: []
    property bool shutdownAfterFinish: false
    property bool emailAfterFinish: false
    property bool forceRerun: false
    property bool reorderMode: false
    property bool singleRunMenuOpen: false
    property bool _pendingMoveReload: false
    property var savedDefaults: ({})
    property int pendingDraftChanges: 0
    property double _lastOverviewLoadTs: 0

    // ── 邮件弹窗状态 ──
    property bool emailDialogOpen: false
    property var emailDraft: ({})
    property string emailDialogStatus: ""
    property color emailDialogStatusColor: Theme.textSecondary

    // ── 定时弹窗状态 ──
    property bool scheduleDialogOpen: false

    readonly property var dailySummary: root.overviewData.today_daily || ({})
    readonly property var appStatesMap: root.dailySummary.app_states || ({})
    readonly property var maintenanceMap: (root.overviewData.maintenance && root.overviewData.maintenance.by_app) || ({})
    readonly property var pendingRetries: (root.overviewData.maintenance && root.overviewData.maintenance.pending_retries) || []
    readonly property var periodicSummary: root.overviewData.periodic || ({})
    readonly property var scheduleSummary: root.overviewData.schedule || ({})
    readonly property var healthChecks: root.overviewData.checks || []
    readonly property var woolSummary: root.overviewData.wool || ({})

    readonly property var enabledApps: {
        var out = []
        for (var i = 0; i < root.appList.length; i++) {
            if (root.appList[i] && root.appList[i].enabled) out.push(root.appList[i])
        }
        return out
    }

    function appDataFor(appKey) {
        for (var i = 0; i < root.appList.length; i++) {
            if (root.appList[i] && root.appList[i].app_key === appKey) return root.appList[i]
        }
        return { app_key: appKey, enabled: false }
    }

    readonly property var runPrediction: {
        var willRun = 0, done = 0, maint = 0, failed = 0
        for (var i = 0; i < root.enabledApps.length; i++) {
            var a = root.enabledApps[i]
            var m = root.maintenanceMap[a.app_key]
            var st = root.appStatesMap[a.app_key]
            if (m && m.in_maintenance) {
                maint++
            } else if (!root.forceRerun && st && st.state === "completed") {
                done++
            } else {
                willRun++
                if (st && st.state === "failed") failed++
            }
        }
        return { willRun: willRun, done: done, maint: maint, failed: failed, total: root.enabledApps.length }
    }

    readonly property string greetingText: {
        var h = new Date().getHours()
        if (h < 6) return "夜深了，注意休息"
        if (h < 11) return "早上好"
        if (h < 14) return "中午好"
        if (h < 18) return "下午好"
        return "晚上好"
    }

    readonly property string heroStatusTone: {
        if (bridge.isRunning) return "info"
        var t = String(bridge.statusTitle || "")
        if (t.indexOf("失败") >= 0) return "danger"
        if (t.indexOf("结束") >= 0 || t.indexOf("完成") >= 0) return "success"
        return "accent"
    }

    readonly property string heroStatusLabel: {
        if (bridge.isRunning) return "运行中"
        var t = String(bridge.statusTitle || "")
        if (t.indexOf("失败") >= 0) return "运行异常"
        if (t.indexOf("结束") >= 0 || t.indexOf("完成") >= 0) return "已完成"
        return "就绪"
    }

    readonly property var displayLastRunItems: {
        if (bridge.isRunning && root.queueItems.length > 0) {
            return root.queueItems.map(function(q) {
                return {
                    app_key: q.app_key || "",
                    display_name: q.task_name || q.app_key || "",
                    state: q.state || "待执行",
                    elapsed_sec: -1
                }
            })
        }
        return (root.lastRunData && root.lastRunData.items) || []
    }

    readonly property string lastRunTone: {
        if (bridge.isRunning) return "info"
        var st = String((root.lastRunData && root.lastRunData.status) || "")
        if (st === "failed") return "danger"
        if (st === "partial") return "warning"
        if (st === "success") return "success"
        return "muted"
    }

    readonly property string lastRunLabel: {
        if (bridge.isRunning) return "执行中"
        var st = String((root.lastRunData && root.lastRunData.status) || "")
        if (st === "failed") return "异常结束"
        if (st === "partial") return "部分失败"
        if (st === "success") return "全部成功"
        return "暂无记录"
    }

    function appPillInfo(app) {
        var key = app ? app.app_key : ""
        var m = root.maintenanceMap[key]
        if (m && m.in_maintenance) {
            return { text: "维护中", tone: "warning" }
        }
        var st = root.appStatesMap[key]
        if (root.forceRerun) {
            return { text: "将强制重跑", tone: "warning" }
        }
        if (st && st.state === "completed") {
            return { text: "今日已完成", tone: "success" }
        }
        if (st && st.state === "failed") {
            return { text: "上次失败", tone: "danger" }
        }
        if (st && st.state === "unknown") {
            return { text: "将执行", tone: "info" }
        }
        return { text: "将执行", tone: "accent" }
    }

    function scriptLabelFor(app) {
        if (!app) return "默认启动"
        var vals = app.launcher_values || []
        var labels = app.launcher_labels || []
        for (var i = 0; i < vals.length; i++) {
            if (vals[i] === app.script_choice) return labels[i] || vals[i]
        }
        return labels.length > 0 ? labels[0] : "默认启动"
    }

    function appSubtitle(app) {
        var parts = []
        var sLabel = root.scriptLabelFor(app)
        if (sLabel && sLabel !== "默认启动") parts.push(sLabel)
        var m = root.maintenanceMap[app.app_key]
        if (m && m.in_maintenance && m.open_at) {
            parts.push("预计 " + m.open_at + " 开服后补跑")
        } else {
            var st = root.appStatesMap[app.app_key]
            if (st && st.progress_text) parts.push("进度 " + st.progress_text)
            else if (app.description) parts.push(app.description)
        }
        return parts.join(" · ") || "常规自动化任务"
    }

    function formatElapsed(sec) {
        var n = Number(sec)
        if (!isFinite(n) || n < 0) return ""
        if (n === 0) return ""
        if (n < 60) return "不到 1 分钟"
        return Math.round(n / 60) + " 分钟"
    }

    function updateSelectionSummary() {
        var count = 0
        for (var i = 0; i < taskListModel.count; i++) {
            if (taskListModel.get(i).enabled) count++
        }
        bridge.selectionSummary = count > 0 ? ("已选择 " + count + " 个任务") : "还没有选择任务"
    }

    function rebuildTaskModel(apps, preserveEdits) {
        var saved = {}
        for (var s = 0; s < apps.length; s++) {
            var sa = apps[s]
            if (!sa || !sa.app_key) continue
            saved[sa.app_key] = {
                enabled: !!sa.enabled,
                script_choice: sa.script_choice || ""
            }
        }
        root.savedDefaults = saved
        var draftMap = {}
        if (preserveEdits) {
            for (var d = 0; d < taskListModel.count; d++) {
                var oldItem = taskListModel.get(d)
                draftMap[oldItem.app_key] = {
                    enabled: !!oldItem.enabled,
                    script_choice: oldItem.script_choice || ""
                }
            }
        }
        taskListModel.clear()
        schedTaskModel.clear()
        for (var i = 0; i < apps.length; i++) {
            var app = apps[i]
            var draft = draftMap[app.app_key]
            schedTaskModel.append({ label: app.display_name || app.app_key })
            taskListModel.append({
                app_key: app.app_key,
                taskName: app.display_name,
                enabled: draft ? draft.enabled : !!app.enabled,
                script_choice: draft ? draft.script_choice : (app.script_choice || ""),
                launcherLabelsJson: JSON.stringify(app.launcher_labels || []),
                launcherValuesJson: JSON.stringify(app.launcher_values || []),
                description: app.description || "",
                iconPath: app.icon_path || "",
                orderNum: app.order || (i + 1)
            })
        }
        if (schedTaskModel.count > 0 && schedTaskSelect.currentIndex < 0) {
            schedTaskSelect.currentIndex = 0
        }
        if (preserveEdits) root.syncAppListFromModel()
        root._recomputeDraftDirty()
        root.updateSelectionSummary()
    }

    function syncAppListFromModel() {
        var byKey = {}
        for (var i = 0; i < root.appList.length; i++) {
            var src = root.appList[i]
            if (src && src.app_key) byKey[src.app_key] = src
        }
        var nextList = []
        for (var j = 0; j < taskListModel.count; j++) {
            var row = taskListModel.get(j)
            var base = byKey[row.app_key]
            var merged = base ? Object.assign({}, base) : { app_key: row.app_key, display_name: row.taskName }
            merged.enabled = !!row.enabled
            merged.script_choice = row.script_choice || ""
            merged.order = j + 1
            nextList.push(merged)
        }
        root.appList = nextList
    }

    function collectSelectedApps() {
        var targets = []
        for (var i = 0; i < taskListModel.count; i++) {
            var item = taskListModel.get(i)
            if (item.enabled) {
                targets.push({ app_key: item.app_key, script_choice: item.script_choice || "" })
            }
        }
        return JSON.stringify(targets)
    }

    function collectPreferences() {
        var prefs = []
        for (var i = 0; i < taskListModel.count; i++) {
            var item = taskListModel.get(i)
            prefs.push({ app_key: item.app_key, enabled: item.enabled, script_choice: item.script_choice || "" })
        }
        return JSON.stringify(prefs)
    }

    function _recomputeDraftDirty() {
        var count = 0
        for (var i = 0; i < taskListModel.count; i++) {
            var row = taskListModel.get(i)
            var base = root.savedDefaults[row.app_key]
            if (!base) continue
            if (!!row.enabled !== !!base.enabled
                    || String(row.script_choice || "") !== String(base.script_choice || "")) {
                count++
            }
        }
        root.pendingDraftChanges = count
    }

    function toggleAppEnabled(appKey, nextEnabled) {
        var val = !!nextEnabled
        for (var j = 0; j < taskListModel.count; j++) {
            if (taskListModel.get(j).app_key === appKey) {
                taskListModel.setProperty(j, "enabled", val)
                break
            }
        }
        var nextList = []
        for (var i = 0; i < root.appList.length; i++) {
            var a = Object.assign({}, root.appList[i])
            if (a.app_key === appKey) a.enabled = val
            nextList.push(a)
        }
        root.appList = nextList
        root.updateSelectionSummary()
        root._recomputeDraftDirty()
    }

    function setAllAppsEnabled(nextEnabled) {
        var val = !!nextEnabled
        for (var i = 0; i < taskListModel.count; i++) {
            taskListModel.setProperty(i, "enabled", val)
        }
        root.syncAppListFromModel()
        root.updateSelectionSummary()
        root._recomputeDraftDirty()
    }

    function saveDefaultSelection() {
        root.syncAppListFromModel()
        bridge.saveLaunchPreferences(root.collectPreferences())
    }

    function restoreDefaultSelection() {
        for (var i = 0; i < taskListModel.count; i++) {
            var row = taskListModel.get(i)
            var base = root.savedDefaults[row.app_key]
            if (!base) continue
            taskListModel.setProperty(i, "enabled", !!base.enabled)
            taskListModel.setProperty(i, "script_choice", base.script_choice || "")
        }
        root.syncAppListFromModel()
        root.updateSelectionSummary()
        root._recomputeDraftDirty()
    }

    function moveTask(index, dir) {
        var j = index + dir
        if (j < 0 || j >= taskListModel.count) return
        taskListModel.move(index, j, 1)
        var keys = []
        for (var k = 0; k < taskListModel.count; k++) {
            taskListModel.setProperty(k, "orderNum", k + 1)
            keys.push(taskListModel.get(k).app_key)
        }
        root._pendingMoveReload = true
        bridge.reorderApps(JSON.stringify(keys))
    }

    function refreshOverview(force) {
        if (typeof bridge.loadOverviewSnapshot !== "function") return
        var nowMs = Date.now()
        if (!force && nowMs - root._lastOverviewLoadTs < 15000) return
        root._lastOverviewLoadTs = nowMs
        bridge.loadOverviewSnapshot()
    }

    function handleHealthCheckAction(item) {
        if (!item) return
        if (item.action_type === "open_email_dialog") {
            root.openEmailConfigDialog()
        } else if (item.action_type === "open_schedule_modal") {
            root.scheduleDialogOpen = true
        } else if (item.action_type === "switch_view" && item.target) {
            bridge.switchView(item.target)
        }
    }

    function openEmailConfigDialog() {
        var cfg = {}
        try {
            var raw = bridge.getEmailConfig()
            cfg = JSON.parse(raw || "{}")
        } catch (e) { cfg = {} }
        root.emailDraft = {
            smtp_host: cfg.smtp_host || "",
            smtp_port: cfg.smtp_port || 465,
            use_ssl: cfg.use_ssl !== false,
            sender: cfg.sender || "",
            password: "",
            has_password: !!cfg.has_password,
            recipients: (cfg.recipients || []).join(", "),
            subject_prefix: cfg.subject_prefix || "[GameAuto]"
        }
        root.emailDialogStatus = cfg.has_password
            ? "已保存授权码（加密）；如需更换请在下方重新输入"
            : "首次配置：QQ/163/Gmail 等需在邮箱后台开启 SMTP 并使用授权码"
        root.emailDialogStatusColor = Theme.textSecondary
        root.emailDialogOpen = true
        passwordField.clear()
    }

    function submitEmailConfig() {
        var smtpHost = smtpHostField.text || ""
        var sender = senderField.text || ""
        var recipientsRaw = recipientsField.text || ""
        var recipients = recipientsRaw.split(/[,，;；\n]/).map(function(s) { return s.trim() }).filter(function(s) { return s.length > 0 })
        var password = passwordField.text || ""
        var smtpPort = parseInt(smtpPortField.text) || 465
        var useSsl = useSslField.checked
        var subjectPrefix = subjectPrefixField.text || "[GameAuto]"

        if (!smtpHost || !sender || recipients.length === 0) {
            root.emailDialogStatus = "SMTP 主机、发件人、收件人不能为空"
            root.emailDialogStatusColor = Theme.danger
            return
        }
        if (!root.emailDraft.has_password && !password) {
            root.emailDialogStatus = "请填写 SMTP 授权码（或关闭弹窗保持现有配置）"
            root.emailDialogStatusColor = Theme.danger
            return
        }
        bridge.saveEmailConfig(JSON.stringify({
            enabled: true,
            smtp_host: smtpHost,
            smtp_port: smtpPort,
            use_ssl: useSsl,
            sender: sender,
            password: password,
            recipients: recipients,
            subject_prefix: subjectPrefix
        }))
        root.emailDialogOpen = false
        root.refreshOverview(true)
    }

    function _pad2(n) { return (n < 10 ? "0" : "") + n }

    ListModel { id: taskListModel }
    ListModel { id: schedTaskModel }
    ListModel { id: schedHourModel }
    ListModel { id: schedMinModel }

    Connections {
        target: bridge
        function onAppListChanged(jsonStr) {
            var hadDraft = root.pendingDraftChanges > 0
            var preserve = (root.reorderMode && root._pendingMoveReload) || hadDraft
            root._pendingMoveReload = false
            try { root.appList = JSON.parse(jsonStr || "[]") } catch (e) { root.appList = [] }
            root.rebuildTaskModel(root.appList, preserve)
        }
        function onOverviewSnapshotChanged(jsonStr) {
            try { root.overviewData = JSON.parse(jsonStr || "{}") } catch (e) { root.overviewData = ({}) }
        }
        function onLastRunSummaryChanged(jsonStr) {
            try { root.lastRunData = JSON.parse(jsonStr || "{}") } catch (e) { root.lastRunData = ({}) }
        }
        function onQueueListChanged(jsonStr) {
            try { root.queueItems = JSON.parse(jsonStr || "[]") } catch (e) { root.queueItems = [] }
        }
        function onScheduledTasksChanged(jsonStr) {
            try { root.schedTasks = JSON.parse(jsonStr || "[]") } catch (e) { root.schedTasks = [] }
            root.refreshOverview(true)
        }
    }

    onVisibleChanged: {
        if (visible) root.refreshOverview(false)
    }

    Component.onCompleted: {
        bridge.loadAppList()
        if (bridge.overviewSnapshotJson) {
            try { root.overviewData = JSON.parse(bridge.overviewSnapshotJson || "{}") } catch (e) { root.overviewData = ({}) }
        }
        if (bridge.lastRunSummaryJson) {
            try { root.lastRunData = JSON.parse(bridge.lastRunSummaryJson || "{}") } catch (e) { root.lastRunData = ({}) }
        }
        if (bridge.queueListJson) {
            try { root.queueItems = JSON.parse(bridge.queueListJson || "[]") } catch (e) { root.queueItems = [] }
        }
        try {
            var prefs = JSON.parse(bridge.loadPostRunPrefs() || "{}")
            root.emailAfterFinish = !!prefs.email
            root.shutdownAfterFinish = !!prefs.shutdown
        } catch (e) {}
        try { root.schedTasks = JSON.parse(bridge.getScheduledTasks() || "[]") } catch (e) { root.schedTasks = [] }
        for (var h = 0; h < 24; h++) schedHourModel.append({ label: root._pad2(h) })
        for (var m = 0; m < 60; m++) schedMinModel.append({ label: root._pad2(m) })
        var now = new Date()
        schedHourSelect.currentIndex = now.getHours()
        schedMinSelect.currentIndex = now.getMinutes()
        root.refreshOverview(true)
    }

    // ── 内联小组件：KPI 指标卡 ──
    component KpiCard: Rectangle {
        id: kpi
        property string label: ""
        property string valueText: ""
        property string subText: ""
        property string actionText: ""
        property color valueColor: Theme.text
        property int barTotal: 0
        property int barDone: 0
        property int barFailed: 0
        property bool barSegmented: false
        property color barColor: Theme.accent
        property bool showBar: true
        signal cardClicked()

        Layout.fillWidth: true
        Layout.preferredWidth: 1
        implicitHeight: kpiCol.implicitHeight + 28
        radius: 12
        color: Theme.bgSurface
        border.color: kpiHover.containsMouse ? Theme.borderStrong : Theme.hairline
        border.width: 1

        MouseArea {
            id: kpiHover
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: kpi.cardClicked()
        }

        ColumnLayout {
            id: kpiCol
            anchors.fill: parent
            anchors.margins: 14
            spacing: 8

            RowLayout {
                Layout.fillWidth: true
                spacing: 6
                HusText {
                    Layout.fillWidth: true
                    text: kpi.label
                    font.pixelSize: root.fsPx(12)
                    font.bold: true
                    color: Theme.textSecondary
                    elide: Text.ElideRight
                }
                HusIconText {
                    iconSource: HusIcon.RightOutlined
                    iconSize: 11
                    color: kpiHover.containsMouse ? Theme.accent : Theme.textTertiary
                }
            }

            HusText {
                text: kpi.valueText
                font.pixelSize: Math.max(20, Math.round(22 * root.fs))
                font.bold: true
                color: kpi.valueColor
                elide: Text.ElideRight
                Layout.fillWidth: true
            }

            SegmentedBar {
                visible: kpi.showBar
                Layout.fillWidth: true
                total: kpi.barTotal
                completed: kpi.barDone
                failed: kpi.barFailed
                segmented: kpi.barSegmented
                fillColor: kpi.barColor
                barHeight: 6
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 6
                HusText {
                    Layout.fillWidth: true
                    text: kpi.subText
                    font.pixelSize: root.fsPx(11)
                    color: Theme.textTertiary
                    elide: Text.ElideRight
                }
                HusText {
                    visible: kpi.actionText !== ""
                    text: kpi.actionText
                    font.pixelSize: root.fsPx(11)
                    font.bold: true
                    color: Theme.accent
                }
            }
        }
    }

    // ── 内联小组件：2×2 快捷启动按钮 ──
    component QuickTile: Rectangle {
        id: qt
        property string label: ""
        property var iconSource: HusIcon.PlayCircleOutlined
        property int badgeCount: 0
        property bool enabledTile: true
        signal triggered()

        Layout.fillWidth: true
        Layout.preferredWidth: 1
        Layout.preferredHeight: 46
        radius: 10
        opacity: enabledTile ? 1.0 : 0.55
        color: qtHover.containsMouse && enabledTile ? Theme.bgSelected : Theme.bgSubtle
        border.color: qtHover.containsMouse && enabledTile ? Theme.accentSoftBorder : Theme.hairline
        border.width: 1

        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 12
            anchors.rightMargin: 10
            spacing: 7

            HusIconText {
                iconSource: qt.iconSource
                iconSize: 15
                color: qtHover.containsMouse && qt.enabledTile ? Theme.accentStrong : Theme.textSecondary
            }
            HusText {
                Layout.fillWidth: true
                text: qt.label
                font.pixelSize: root.fsPx(12)
                font.bold: true
                color: qtHover.containsMouse && qt.enabledTile ? Theme.accentStrong : Theme.text
                elide: Text.ElideRight
            }
            Rectangle {
                visible: qt.badgeCount > 0
                implicitWidth: Math.max(18, qtBadge.implicitWidth + 8)
                implicitHeight: 18
                radius: 9
                color: Theme.warning
                HusText {
                    id: qtBadge
                    anchors.centerIn: parent
                    text: String(qt.badgeCount)
                    font.pixelSize: 10
                    font.bold: true
                    color: "#ffffff"
                }
            }
        }

        MouseArea {
            id: qtHover
            anchors.fill: parent
            hoverEnabled: true
            enabled: qt.enabledTile
            cursorShape: Qt.PointingHandCursor
            onClicked: qt.triggered()
        }
    }

    // ── 主体垂直滚动内容 ──
    ScrollView {
        id: pageScroll
        anchors.fill: parent
        clip: true
        contentWidth: availableWidth

        ColumnLayout {
            width: pageScroll.availableWidth
            spacing: 14

            // ── 1) Hero 总览执行卡 ──
            Rectangle {
                id: overviewHeroCard
                objectName: "overviewHeroCard"
                Layout.fillWidth: true
                implicitHeight: heroCol.implicitHeight + 36
                radius: 14
                border.color: Theme.heroBorder
                border.width: 1
                gradient: Gradient {
                    orientation: Gradient.Horizontal
                    GradientStop { position: 0.0; color: Theme.heroStart }
                    GradientStop { position: 1.0; color: Theme.heroEnd }
                }

                ColumnLayout {
                    id: heroCol
                    anchors.fill: parent
                    anchors.leftMargin: 22
                    anchors.rightMargin: 22
                    anchors.topMargin: 18
                    anchors.bottomMargin: 16
                    spacing: 12

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 12

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 6

                            RowLayout {
                                spacing: 8
                                StatusPill {
                                    text: root.heroStatusLabel
                                    tone: root.heroStatusTone
                                    showDot: true
                                }
                                HusSpin {
                                    visible: bridge.progressVisible
                                    Layout.preferredWidth: 16
                                    Layout.preferredHeight: 16
                                }
                                HusText {
                                    visible: bridge.isRunning && !!bridge.statusBody
                                    text: bridge.statusBody
                                    font.pixelSize: root.fsPx(12)
                                    color: Theme.textSecondary
                                    elide: Text.ElideRight
                                }
                            }

                            HusText {
                                text: root.greetingText + "，自动化已准备就绪"
                                font.pixelSize: Math.max(20, Math.round(23 * root.fs))
                                font.bold: true
                                color: Theme.text
                            }

                            HusText {
                                Layout.fillWidth: true
                                text: {
                                    if (root.enabledApps.length === 0) {
                                        return "当前尚未勾选任何任务，请在下方勾选本次要运行的任务。"
                                    }
                                    var p = root.runPrediction
                                    var msg = "本次完整运行预计执行 " + p.willRun + " 项"
                                    var extra = []
                                    if (p.done > 0) extra.push(p.done + " 项今日已完成跳过")
                                    if (p.maint > 0) extra.push(p.maint + " 项维护中将排队补跑")
                                    if (p.failed > 0) extra.push(p.failed + " 项上次失败")
                                    if (extra.length > 0) msg += "（" + extra.join("，") + "）"
                                    return msg + "。"
                                }
                                font.pixelSize: root.fsPx(13)
                                color: Theme.textSecondary
                                wrapMode: Text.Wrap
                            }

                            RowLayout {
                                Layout.topMargin: 4
                                spacing: 10

                                HusButton {
                                    visible: !bridge.isRunning
                                    objectName: "overviewStartBtn"
                                    text: "开始完整运行"
                                    type: HusButton.Type_Primary
                                    onClicked: bridge.startAutomation(
                                        root.collectSelectedApps(),
                                        root.shutdownAfterFinish,
                                        root.emailAfterFinish,
                                        root.forceRerun
                                    )
                                }

                                HusButton {
                                    visible: bridge.isRunning
                                    text: "停止运行"
                                    type: HusButton.Type_Outlined
                                    onClicked: bridge.stopAutomation()
                                }

                                HusButton {
                                    id: singleRunBtn
                                    text: "运行单项 ▾"
                                    type: HusButton.Type_Outlined
                                    enabled: root.appList.length > 0
                                    onClicked: singleRunPopup.open()

                                    Popup {
                                        id: singleRunPopup
                                        y: singleRunBtn.height + 6
                                        width: 260
                                        height: Math.min(340, root.appList.length * 40 + 16)
                                        padding: 6
                                        modal: false
                                        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside

                                        background: Rectangle {
                                            radius: 10
                                            color: Theme.bgSurface
                                            border.color: Theme.border
                                            border.width: 1
                                        }

                                        contentItem: ListView {
                                            clip: true
                                            model: root.appList
                                            spacing: 2
                                            ScrollBar.vertical: ScrollBar {}

                                            delegate: Rectangle {
                                                required property var modelData
                                                width: ListView.view.width
                                                height: 38
                                                radius: 7
                                                color: srHover.containsMouse ? Theme.bgSelected : "transparent"

                                                RowLayout {
                                                    anchors.fill: parent
                                                    anchors.leftMargin: 10
                                                    anchors.rightMargin: 8
                                                    spacing: 8

                                                    HusText {
                                                        Layout.fillWidth: true
                                                        text: modelData.display_name || modelData.app_key
                                                        font.pixelSize: 12
                                                        color: Theme.text
                                                        elide: Text.ElideRight
                                                    }
                                                    StatusPill {
                                                        readonly property var info: root.appPillInfo(modelData)
                                                        text: info.text
                                                        tone: info.tone
                                                        compact: true
                                                        fontSize: 10
                                                    }
                                                }

                                                MouseArea {
                                                    id: srHover
                                                    anchors.fill: parent
                                                    hoverEnabled: true
                                                    cursorShape: Qt.PointingHandCursor
                                                    onClicked: {
                                                        singleRunPopup.close()
                                                        if (typeof bridge.runSingleApp === "function") {
                                                            bridge.runSingleApp(modelData.app_key, modelData.script_choice || "", root.forceRerun)
                                                        } else {
                                                            bridge.startAutomation(
                                                                JSON.stringify([{ app_key: modelData.app_key, script_choice: modelData.script_choice || "" }]),
                                                                false, false, root.forceRerun
                                                            )
                                                        }
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }

                                HusButton {
                                    text: "查看运行控制台 >"
                                    type: HusButton.Type_Text
                                    onClicked: bridge.switchView("run_console")
                                }
                            }
                        }
                    }

                    // 紧凑一行运行选项条
                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: optRow.implicitHeight + 12
                        radius: 9
                        color: "#ffffff"
                        opacity: 0.9
                        border.color: Theme.heroBorder
                        border.width: 1

                        Flow {
                            id: optRow
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.verticalCenter: parent.verticalCenter
                            anchors.leftMargin: 12
                            anchors.rightMargin: 12
                            spacing: 16

                            HusCheckBox {
                                text: "强制重跑（忽略今日已完成）"
                                checked: root.forceRerun
                                enabled: !bridge.isRunning
                                onClicked: root.forceRerun = checked
                            }

                            HusCheckBox {
                                text: "完成后发送邮件日报"
                                checked: root.emailAfterFinish
                                enabled: !bridge.isRunning
                                onClicked: {
                                    root.emailAfterFinish = checked
                                    bridge.savePostRunPrefs(root.emailAfterFinish, root.shutdownAfterFinish)
                                }
                            }

                            HusCheckBox {
                                text: "完成后自动关机（60s）"
                                checked: root.shutdownAfterFinish
                                enabled: !bridge.isRunning
                                onClicked: {
                                    root.shutdownAfterFinish = checked
                                    bridge.savePostRunPrefs(root.emailAfterFinish, root.shutdownAfterFinish)
                                }
                            }

                            HusButton {
                                text: bridge.emailConfigured ? "邮件已就绪" : "配置邮件"
                                type: HusButton.Type_Text
                                enabled: !bridge.isRunning && bridge.dpapiAvailable
                                onClicked: root.openEmailConfigDialog()
                            }

                            HusButton {
                                visible: bridge.shutdownScheduled
                                text: "取消计划关机"
                                type: HusButton.Type_Outlined
                                onClicked: bridge.cancelShutdown()
                            }
                        }
                    }
                }
            }

            // ── 2) 临期活动提醒条（保持既定 objectName: "activityAlertBanner" 契约）──
            Rectangle {
                id: activityAlertBanner
                objectName: "activityAlertBanner"
                Layout.fillWidth: true
                visible: bridge.activityAlertCount > 0
                implicitHeight: bannerRow.implicitHeight + 16
                radius: 10
                color: bridge.activityUrgentCount > 0 ? Theme.dangerSoft : Theme.warningSoft
                border.color: bridge.activityUrgentCount > 0 ? Theme.dangerSoftBorder : Theme.warningSoftBorder
                border.width: 1

                property var reminderDoc: ({})
                readonly property string summaryText: (reminderDoc && reminderDoc.summary_text)
                    ? reminderDoc.summary_text
                    : ("有 " + bridge.activityAlertCount + " 项活动即将截止")

                Connections {
                    target: bridge
                    function onActivityReminderChanged(jsonStr) {
                        try { activityAlertBanner.reminderDoc = JSON.parse(jsonStr || "{}") }
                        catch (e) { activityAlertBanner.reminderDoc = ({}) }
                    }
                }
                Component.onCompleted: {
                    try { reminderDoc = JSON.parse(bridge.activityReminderJson || "{}") }
                    catch (e) { reminderDoc = ({}) }
                }

                RowLayout {
                    id: bannerRow
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    anchors.leftMargin: 14
                    anchors.rightMargin: 14
                    spacing: 10

                    Rectangle {
                        Layout.preferredWidth: 28
                        Layout.preferredHeight: 28
                        radius: 7
                        color: bridge.activityUrgentCount > 0 ? "#fee2e2" : "#fef3c7"
                        HusIconText {
                            anchors.centerIn: parent
                            iconSource: HusIcon.BellOutlined
                            iconSize: 15
                            color: bridge.activityUrgentCount > 0 ? Theme.danger : Theme.warning
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 1
                        HusText {
                            text: bridge.activityUrgentCount > 0 ? "活动紧急提醒" : "近期活动提醒"
                            font.pixelSize: root.fsPx(12)
                            font.bold: true
                            color: bridge.activityUrgentCount > 0 ? Theme.danger : Theme.warning
                        }
                        HusText {
                            text: activityAlertBanner.summaryText
                            font.pixelSize: root.fsPx(12)
                            color: Theme.text
                            elide: Text.ElideRight
                            Layout.fillWidth: true
                        }
                    }
                    HusButton {
                        text: "弹窗查看"
                        type: HusButton.Type_Outlined
                        topPadding: 5; bottomPadding: 5; leftPadding: 10; rightPadding: 10
                        font.pixelSize: root.fsPx(12)
                        onClicked: bridge.openActivityReminderModal()
                    }
                    HusButton {
                        text: "前往处理"
                        type: HusButton.Type_Primary
                        topPadding: 5; bottomPadding: 5; leftPadding: 12; rightPadding: 12
                        font.pixelSize: root.fsPx(12)
                        onClicked: bridge.switchView("activities")
                    }
                }
            }

            // ── 3) 4 张 KPI 指标卡 ──
            GridLayout {
                Layout.fillWidth: true
                columns: root.width >= 900 ? 4 : 2
                columnSpacing: 12
                rowSpacing: 12

                KpiCard {
                    label: "今日完成度"
                    valueText: (root.dailySummary.completed || 0) + " / " + (root.dailySummary.enabled_games || 0) + " 款"
                    subText: (root.dailySummary.failed || 0) > 0
                        ? (root.dailySummary.failed + " 款有失败项，建议检查")
                        : ((root.dailySummary.pending || 0) > 0 ? ("还有 " + root.dailySummary.pending + " 款待执行") : "已启用游戏全部完成")
                    barTotal: root.dailySummary.enabled_games || 0
                    barDone: root.dailySummary.completed || 0
                    barFailed: root.dailySummary.failed || 0
                    barColor: Theme.accent
                    onCardClicked: bridge.switchView("daily")
                }

                KpiCard {
                    label: "周期任务"
                    valueText: (root.periodicSummary.done || 0) + " / " + (root.periodicSummary.total || 0) + " 项"
                    subText: (root.periodicSummary.attention || 0) > 0
                        ? (root.periodicSummary.attention + " 项月商店/周常待处理")
                        : "本周期均已完成或等待中"
                    barTotal: root.periodicSummary.total || 0
                    barDone: root.periodicSummary.done || 0
                    barSegmented: true
                    barColor: Theme.info
                    onCardClicked: {
                        if (Application.window && typeof Application.window.openStaminaConfigFor === "function") {
                            Application.window.openStaminaConfigFor("", 1)
                        } else {
                            bridge.switchView("stamina_config")
                        }
                    }
                }

                KpiCard {
                    label: "临期活动"
                    valueText: bridge.activityAlertCount + " 项"
                    valueColor: bridge.activityUrgentCount > 0 ? Theme.danger : (bridge.activityAlertCount > 0 ? Theme.warning : Theme.text)
                    subText: bridge.activityAlertCount > 0
                        ? ("24h 内 " + bridge.activityUrgentCount + " 项 · 临近 " + bridge.activitySoonCount + " 项")
                        : "当前提醒窗口内无临期活动"
                    barTotal: Math.max(1, bridge.activityAlertCount)
                    barDone: bridge.activityUrgentCount > 0 ? bridge.activityUrgentCount : bridge.activitySoonCount
                    barColor: bridge.activityUrgentCount > 0 ? Theme.danger : Theme.warning
                    onCardClicked: bridge.switchView("activities")
                }

                KpiCard {
                    label: "下次定时运行"
                    valueText: String(root.scheduleSummary.next_label || "未安排")
                    subText: root.pendingRetries.length > 0
                        ? ("另有 " + root.pendingRetries.length + " 项维护补跑等待中")
                        : String(root.scheduleSummary.next_name || "还没有定时运行")
                    actionText: "管理定时"
                    showBar: false
                    onCardClicked: root.scheduleDialogOpen = true
                }
            }

            // ── 4) 双栏主体：左预计执行预览 + 右上次运行/快捷启动/建议检查 ──
            GridLayout {
                Layout.fillWidth: true
                columns: root.width >= 960 ? 2 : 1
                columnSpacing: 14
                rowSpacing: 14

                // 左栏：完整运行将执行
                HusCard {
                    id: overviewRunPreviewCard
                    objectName: "overviewRunPreviewCard"
                    Layout.fillWidth: true
                    Layout.preferredWidth: root.width >= 960 ? 18 : 1
                    Layout.alignment: Qt.AlignTop
                    padding: 16

                    contentItem: ColumnLayout {
                        spacing: 10

                        // 标题栏
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 1
                                RowLayout {
                                    spacing: 8
                                    HusText {
                                        text: "完整运行将执行"
                                        font.pixelSize: root.fsPx(15)
                                        font.bold: true
                                        color: Theme.text
                                    }
                                    HusText {
                                        visible: taskListModel.count > 0
                                        text: "已选 " + root.enabledApps.length + " / " + taskListModel.count
                                        font.pixelSize: root.fsPx(12)
                                        color: Theme.textTertiary
                                    }
                                }
                                HusText {
                                    Layout.fillWidth: true
                                    wrapMode: Text.Wrap
                                    text: root.reorderMode
                                        ? "调整执行顺序或切换启动方式，完成后点「完成调整」保存。"
                                        : "直接勾选本次要运行的任务（仅本次生效，不改默认勾选）；要改默认请点「保存为默认勾选」。点击行进入对应配置。"
                                    font.pixelSize: root.fsPx(12)
                                    color: Theme.textSecondary
                                }
                            }

                            HusButton {
                                text: "刷新"
                                type: HusButton.Type_Text
                                onClicked: {
                                    bridge.reloadConfig()
                                    root.refreshOverview(true)
                                }
                            }

                            HusButton {
                                objectName: "toggleReorderModeBtn"
                                text: root.reorderMode ? "完成调整" : "排序与启动方式"
                                type: root.reorderMode ? HusButton.Type_Primary : HusButton.Type_Outlined
                                onClicked: {
                                    if (root.reorderMode) {
                                        root.syncAppListFromModel()
                                        bridge.saveLaunchPreferences(root.collectPreferences())
                                    }
                                    root.reorderMode = !root.reorderMode
                                }
                            }
                        }

                        // 快捷勾选工具条（主列表与编辑态共用，方便临时挑几项运行）
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            HusButton {
                                text: "全选"
                                type: HusButton.Type_Outlined
                                enabled: !bridge.isRunning && taskListModel.count > 0
                                onClicked: root.setAllAppsEnabled(true)
                            }
                            HusButton {
                                text: "清空"
                                type: HusButton.Type_Outlined
                                enabled: !bridge.isRunning && taskListModel.count > 0
                                onClicked: root.setAllAppsEnabled(false)
                            }
                            HusText {
                                objectName: "selectionDraftHint"
                                visible: root.pendingDraftChanges > 0
                                Layout.fillWidth: true
                                text: root.reorderMode
                                    ? ("有 " + root.pendingDraftChanges + " 项未保存改动，点「完成调整」保存")
                                    : ("已临时修改 " + root.pendingDraftChanges + " 项（仅本次运行生效，未保存为默认）")
                                font.pixelSize: root.fsPx(12)
                                color: Theme.warning
                                elide: Text.ElideRight
                            }
                            Item {
                                visible: root.pendingDraftChanges === 0
                                Layout.fillWidth: true
                            }
                            HusButton {
                                objectName: "restoreDefaultSelectionBtn"
                                visible: !root.reorderMode && root.pendingDraftChanges > 0
                                text: "还原默认"
                                type: HusButton.Type_Text
                                enabled: !bridge.isRunning
                                onClicked: root.restoreDefaultSelection()
                            }
                            HusButton {
                                objectName: "saveDefaultSelectionBtn"
                                visible: !root.reorderMode && root.pendingDraftChanges > 0
                                text: "保存为默认勾选"
                                type: HusButton.Type_Primary
                                enabled: !bridge.isRunning
                                onClicked: root.saveDefaultSelection()
                            }
                            HusButton {
                                visible: root.reorderMode
                                text: "保存勾选与启动方式"
                                type: HusButton.Type_Text
                                onClicked: {
                                    root.syncAppListFromModel()
                                    bridge.saveLaunchPreferences(root.collectPreferences())
                                }
                            }
                        }

                        Rectangle {
                            Layout.fillWidth: true
                            Layout.preferredHeight: 1
                            color: Theme.hairline
                        }

                        // ── 预览模式：按顺序展示全部任务，原位勾选、取消不折叠 ──
                        ColumnLayout {
                            visible: !root.reorderMode
                            Layout.fillWidth: true
                            spacing: 2

                            HusEmpty {
                                visible: taskListModel.count === 0
                                Layout.fillWidth: true
                                Layout.preferredHeight: 110
                                description: "暂无可用任务，请点击「刷新」重试"
                            }

                            Repeater {
                                model: taskListModel

                                delegate: Rectangle {
                                    id: previewRow
                                    readonly property bool isChecked: !!model.enabled
                                    readonly property var appObj: root.appDataFor(model.app_key)
                                    readonly property var pill: previewRow.isChecked
                                        ? root.appPillInfo(previewRow.appObj)
                                        : { text: "未勾选", tone: "muted" }

                                    Layout.fillWidth: true
                                    Layout.preferredHeight: 54
                                    radius: 9
                                    color: pHover.containsMouse ? Theme.bgSubtle : "transparent"

                                    Rectangle {
                                        anchors.bottom: parent.bottom
                                        anchors.left: parent.left
                                        anchors.right: parent.right
                                        anchors.leftMargin: 76
                                        height: 1
                                        color: Theme.hairline
                                        visible: index < taskListModel.count - 1
                                    }

                                    // 跳页 MouseArea 放在 RowLayout 下方，避免吞掉左侧勾选框点击
                                    MouseArea {
                                        id: pHover
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            if (model.app_key === "WoolFlow") {
                                                bridge.switchView("wool")
                                            } else if (Application.window && typeof Application.window.openStaminaConfigFor === "function") {
                                                Application.window.openStaminaConfigFor(model.app_key, 0)
                                            } else {
                                                bridge.switchView("stamina_config")
                                            }
                                        }
                                    }

                                    RowLayout {
                                        anchors.fill: parent
                                        anchors.leftMargin: 8
                                        anchors.rightMargin: 8
                                        spacing: 10

                                        HusCheckBox {
                                            objectName: "previewCheck_" + model.app_key
                                            checked: previewRow.isChecked
                                            enabled: !bridge.isRunning
                                            onClicked: root.toggleAppEnabled(model.app_key, checked)
                                        }

                                        Rectangle {
                                            Layout.preferredWidth: 32
                                            Layout.preferredHeight: 32
                                            radius: 8
                                            color: previewRow.isChecked ? Theme.bgSelected : Theme.bgSubtle
                                            opacity: previewRow.isChecked ? 1.0 : 0.55

                                            HusText {
                                                anchors.centerIn: parent
                                                visible: !(model.iconPath)
                                                text: String(model.taskName || "?").charAt(0)
                                                font.pixelSize: 13
                                                font.bold: true
                                                color: previewRow.isChecked ? Theme.accentStrong : Theme.textTertiary
                                            }
                                            Image {
                                                anchors.fill: parent
                                                visible: !!(model.iconPath)
                                                source: model.iconPath || ""
                                                fillMode: Image.PreserveAspectCrop
                                                asynchronous: true
                                                cache: true
                                                smooth: true
                                                mipmap: true
                                            }
                                        }

                                        ColumnLayout {
                                            Layout.fillWidth: true
                                            spacing: 1
                                            opacity: previewRow.isChecked ? 1.0 : 0.55
                                            HusText {
                                                Layout.fillWidth: true
                                                text: model.taskName || model.app_key
                                                font.pixelSize: root.fsPx(13)
                                                font.bold: true
                                                color: previewRow.isChecked ? Theme.text : Theme.textSecondary
                                                elide: Text.ElideRight
                                            }
                                            HusText {
                                                Layout.fillWidth: true
                                                text: root.appSubtitle(previewRow.appObj)
                                                font.pixelSize: root.fsPx(11)
                                                color: Theme.textSecondary
                                                elide: Text.ElideRight
                                            }
                                        }

                                        StatusPill {
                                            text: previewRow.pill.text
                                            tone: previewRow.pill.tone
                                        }

                                        HusIconText {
                                            iconSource: HusIcon.RightOutlined
                                            iconSize: 12
                                            color: Theme.textTertiary
                                        }
                                    }
                                }
                            }
                        }

                        // ── 排序编辑模式 ──
                        ListView {
                            visible: root.reorderMode
                            Layout.fillWidth: true
                            Layout.preferredHeight: Math.min(540, Math.max(120, taskListModel.count * 50))
                            clip: true
                            model: taskListModel
                            ScrollBar.vertical: ScrollBar {}

                            delegate: Rectangle {
                                id: editRow
                                width: ListView.view.width
                                height: 48
                                radius: 8
                                color: editHover.hovered ? Theme.bgSubtle : "transparent"

                                property string launcherLabelsJson: model.launcherLabelsJson || "[]"
                                property string launcherValuesJson: model.launcherValuesJson || "[]"
                                readonly property bool hasLauncher: launcherLabelsJson !== "[]" && launcherLabelsJson !== ""

                                HoverHandler { id: editHover }

                                Rectangle {
                                    anchors.bottom: parent.bottom
                                    anchors.left: parent.left
                                    anchors.right: parent.right
                                    height: 1
                                    color: Theme.hairline
                                    visible: index < taskListModel.count - 1
                                }

                                RowLayout {
                                    anchors.fill: parent
                                    anchors.leftMargin: 6
                                    anchors.rightMargin: 6
                                    spacing: 6

                                    HusText {
                                        Layout.preferredWidth: 22
                                        text: model.orderNum || (index + 1)
                                        font.pixelSize: 12
                                        color: Theme.textTertiary
                                    }
                                    Rectangle {
                                        Layout.preferredWidth: 26; Layout.preferredHeight: 26; radius: 6
                                        color: upArea.containsMouse ? "#e4e4e7" : Theme.bgSubtle
                                        enabled: index > 0 && !bridge.isRunning
                                        HusText { anchors.centerIn: parent; text: "↑"; font.pixelSize: 13; color: parent.enabled ? Theme.text : Theme.textDisabled }
                                        MouseArea { id: upArea; anchors.fill: parent; hoverEnabled: true; enabled: parent.enabled; onClicked: root.moveTask(index, -1) }
                                    }
                                    Rectangle {
                                        Layout.preferredWidth: 26; Layout.preferredHeight: 26; radius: 6
                                        color: dnArea.containsMouse ? "#e4e4e7" : Theme.bgSubtle
                                        enabled: index < taskListModel.count - 1 && !bridge.isRunning
                                        HusText { anchors.centerIn: parent; text: "↓"; font.pixelSize: 13; color: parent.enabled ? Theme.text : Theme.textDisabled }
                                        MouseArea { id: dnArea; anchors.fill: parent; hoverEnabled: true; enabled: parent.enabled; onClicked: root.moveTask(index, 1) }
                                    }
                                    HusCheckBox {
                                        checked: !!model.enabled
                                        enabled: !bridge.isRunning
                                        onClicked: {
                                            taskListModel.setProperty(index, "enabled", checked)
                                            root.updateSelectionSummary()
                                            root._recomputeDraftDirty()
                                        }
                                    }
                                    HusText {
                                        Layout.fillWidth: true
                                        text: model.taskName || ""
                                        font.pixelSize: root.fsPx(13)
                                        elide: Text.ElideRight
                                    }
                                    HusSelect {
                                        visible: editRow.hasLauncher
                                        Layout.preferredWidth: 165
                                        Layout.preferredHeight: 32
                                        clearEnabled: false
                                        textRole: "label"
                                        model: ListModel { id: editLauncherModel }
                                        currentIndex: {
                                            var vals = JSON.parse(editRow.launcherValuesJson)
                                            for (var i = 0; i < vals.length; i++) if (vals[i] === model.script_choice) return i
                                            return 0
                                        }
                                        Component.onCompleted: {
                                            editLauncherModel.clear()
                                            var labels = JSON.parse(editRow.launcherLabelsJson)
                                            for (var i = 0; i < labels.length; i++) editLauncherModel.append({ label: labels[i] })
                                        }
                                        onActivated: {
                                            var vals = JSON.parse(editRow.launcherValuesJson)
                                            if (currentIndex >= 0 && currentIndex < vals.length) {
                                                taskListModel.setProperty(index, "script_choice", vals[currentIndex])
                                                root._recomputeDraftDirty()
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                // 右栏：上次运行 + 快捷启动 + 建议检查
                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.preferredWidth: root.width >= 960 ? 10 : 1
                    Layout.alignment: Qt.AlignTop
                    spacing: 14

                    // 上次运行摘要卡
                    HusCard {
                        id: lastRunCard
                        objectName: "lastRunCard"
                        Layout.fillWidth: true
                        padding: 16

                        contentItem: ColumnLayout {
                            spacing: 10

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                HusText {
                                    text: bridge.isRunning ? "当前运行" : "上次运行"
                                    font.pixelSize: root.fsPx(14)
                                    font.bold: true
                                    color: Theme.text
                                }
                                StatusPill {
                                    text: root.lastRunLabel
                                    tone: root.lastRunTone
                                    showDot: true
                                    compact: true
                                }
                                Item { Layout.fillWidth: true }
                                HusButton {
                                    text: "查看日志 >"
                                    type: HusButton.Type_Text
                                    onClicked: bridge.switchView("run_console")
                                }
                            }

                            HusText {
                                visible: !!(root.lastRunData && (root.lastRunData.started_at || root.lastRunData.trigger))
                                text: {
                                    var t = String((root.lastRunData && root.lastRunData.started_at) || "")
                                    var src = String((root.lastRunData && root.lastRunData.trigger) || "")
                                    return [t, src].filter(function(x) { return x !== "" }).join(" · ")
                                }
                                font.pixelSize: root.fsPx(11)
                                color: Theme.textTertiary
                            }

                            HusText {
                                visible: root.displayLastRunItems.length === 0
                                text: "还没有运行记录，点击上方「开始完整运行」开始。"
                                font.pixelSize: root.fsPx(12)
                                color: Theme.textSecondary
                                wrapMode: Text.Wrap
                                Layout.fillWidth: true
                            }

                            Repeater {
                                model: root.displayLastRunItems.slice(0, 6)

                                delegate: ColumnLayout {
                                    id: lastRunRow
                                    required property var modelData
                                    Layout.fillWidth: true
                                    spacing: 2

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8

                                        HusIconText {
                                            iconSource: {
                                                var s = lastRunRow.modelData.state || ""
                                                if (s === "已完成") return HusIcon.CheckCircleOutlined
                                                if (s === "失败") return HusIcon.CloseCircleOutlined
                                                if (s === "运行中") return HusIcon.SyncOutlined
                                                return HusIcon.ClockCircleOutlined
                                            }
                                            iconSize: 13
                                            color: {
                                                var s = lastRunRow.modelData.state || ""
                                                if (s === "已完成") return Theme.success
                                                if (s === "失败") return Theme.danger
                                                if (s === "运行中") return Theme.info
                                                return Theme.textTertiary
                                            }
                                        }
                                        HusText {
                                            Layout.fillWidth: true
                                            text: lastRunRow.modelData.display_name || lastRunRow.modelData.app_key || ""
                                            font.pixelSize: root.fsPx(12)
                                            color: Theme.text
                                            elide: Text.ElideRight
                                        }
                                        HusText {
                                            text: root.formatElapsed(lastRunRow.modelData.elapsed_sec) || (lastRunRow.modelData.state || "")
                                            font.pixelSize: root.fsPx(11)
                                            color: lastRunRow.modelData.state === "失败" ? Theme.danger : Theme.textTertiary
                                        }
                                    }

                                    // 失败原因人话（services/failure_digest 生成；聚合任务每个失败站一行）
                                    HusText {
                                        objectName: "lastRunReason_" + (lastRunRow.modelData.app_key || "")
                                        visible: !!(lastRunRow.modelData.reason)
                                        text: lastRunRow.modelData.reason || ""
                                        font.pixelSize: root.fsPx(11)
                                        color: Theme.textSecondary
                                        wrapMode: Text.Wrap
                                        Layout.fillWidth: true
                                        Layout.leftMargin: 21
                                    }

                                    // 失败当刻截图：点开用系统看图器看原图（不用翻日志）
                                    RowLayout {
                                        visible: (lastRunRow.modelData.shots || []).length > 0
                                        spacing: 4
                                        Layout.leftMargin: 21

                                        Repeater {
                                            model: lastRunRow.modelData.shots || []

                                            delegate: HusButton {
                                                required property var modelData
                                                required property int index
                                                objectName: "lastRunShot_" + (lastRunRow.modelData.app_key || "") + "_" + index
                                                text: modelData.label ? (modelData.label + " 截图") : "看当时截图"
                                                type: HusButton.Type_Text
                                                onClicked: bridge.openFlowFailureImage(modelData.image || "")
                                            }
                                        }
                                    }
                                }
                            }

                            HusText {
                                visible: root.displayLastRunItems.length > 6
                                text: "以及另外 " + (root.displayLastRunItems.length - 6) + " 项"
                                font.pixelSize: root.fsPx(11)
                                color: Theme.textTertiary
                            }
                        }
                    }

                    // 快捷启动 2×2
                    HusCard {
                        id: quickLaunchCard
                        objectName: "quickLaunchCard"
                        Layout.fillWidth: true
                        padding: 16

                        contentItem: ColumnLayout {
                            spacing: 10

                            HusText {
                                text: "快捷启动"
                                font.pixelSize: root.fsPx(14)
                                font.bold: true
                                color: Theme.text
                            }

                            GridLayout {
                                Layout.fillWidth: true
                                columns: 2
                                columnSpacing: 8
                                rowSpacing: 8

                                QuickTile {
                                    label: "仅跑未完成"
                                    iconSource: HusIcon.RocketOutlined
                                    enabledTile: !bridge.isRunning
                                    onTriggered: {
                                        if (typeof bridge.runPendingApps === "function") {
                                            bridge.runPendingApps(root.emailAfterFinish, root.shutdownAfterFinish)
                                        }
                                    }
                                }
                                QuickTile {
                                    label: "一键全部签到"
                                    iconSource: HusIcon.CheckCircleOutlined
                                    enabledTile: !bridge.isRunning
                                    onTriggered: {
                                        if (typeof bridge.runAllStartupSign === "function") {
                                            bridge.runAllStartupSign()
                                        }
                                    }
                                }
                                QuickTile {
                                    label: "薅羊毛集合"
                                    iconSource: HusIcon.WalletOutlined
                                    badgeCount: Number(root.woolSummary.pending_count || 0)
                                    onTriggered: bridge.switchView("wool")
                                }
                                QuickTile {
                                    label: "刷新全部进度"
                                    iconSource: HusIcon.SyncOutlined
                                    onTriggered: {
                                        bridge.loadDailyProgress()
                                        root.refreshOverview(true)
                                    }
                                }
                            }
                        }
                    }

                    // 建议检查
                    HusCard {
                        id: healthChecksCard
                        objectName: "healthChecksCard"
                        Layout.fillWidth: true
                        padding: 16

                        contentItem: ColumnLayout {
                            spacing: 8

                            HusText {
                                text: "建议检查"
                                font.pixelSize: root.fsPx(14)
                                font.bold: true
                                color: Theme.text
                            }

                            Rectangle {
                                visible: root.healthChecks.length === 0
                                Layout.fillWidth: true
                                implicitHeight: okRow.implicitHeight + 16
                                radius: 9
                                color: Theme.successSoft
                                border.color: "#bbf7d0"
                                border.width: 1

                                RowLayout {
                                    id: okRow
                                    anchors.fill: parent
                                    anchors.margins: 10
                                    spacing: 8
                                    HusIconText {
                                        iconSource: HusIcon.SafetyCertificateOutlined
                                        iconSize: 15
                                        color: Theme.success
                                    }
                                    HusText {
                                        text: "所有关键配置与脚本状态均正常"
                                        font.pixelSize: root.fsPx(12)
                                        color: Theme.accentStrong
                                        Layout.fillWidth: true
                                    }
                                }
                            }

                            Repeater {
                                model: root.healthChecks

                                delegate: Rectangle {
                                    required property var modelData
                                    readonly property bool isWarn: modelData.tone === "warning"
                                    Layout.fillWidth: true
                                    implicitHeight: chkRow.implicitHeight + 16
                                    radius: 9
                                    color: isWarn ? Theme.warningSoft : Theme.infoSoft
                                    border.color: isWarn ? Theme.warningSoftBorder : Theme.infoSoftBorder
                                    border.width: 1

                                    RowLayout {
                                        id: chkRow
                                        anchors.fill: parent
                                        anchors.margins: 10
                                        spacing: 8

                                        HusIconText {
                                            Layout.alignment: Qt.AlignTop
                                            iconSource: isWarn ? HusIcon.WarningOutlined : HusIcon.InfoCircleOutlined
                                            iconSize: 14
                                            color: isWarn ? Theme.warning : Theme.info
                                        }

                                        ColumnLayout {
                                            Layout.fillWidth: true
                                            spacing: 1
                                            HusText {
                                                text: modelData.title || ""
                                                font.pixelSize: root.fsPx(12)
                                                font.bold: true
                                                color: Theme.text
                                                Layout.fillWidth: true
                                                wrapMode: Text.Wrap
                                            }
                                            HusText {
                                                text: modelData.detail || ""
                                                font.pixelSize: root.fsPx(11)
                                                color: Theme.textSecondary
                                                Layout.fillWidth: true
                                                wrapMode: Text.Wrap
                                            }
                                        }

                                        HusButton {
                                            text: modelData.action_label || "查看"
                                            type: HusButton.Type_Text
                                            onClicked: root.handleHealthCheckAction(modelData)
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    // ── 邮件配置弹窗（保留 CredentialInput 掩码契约）──
    Item {
        anchors.fill: parent
        visible: root.emailDialogOpen
        z: 999
        MouseArea { anchors.fill: parent; onWheel: function(w) { w.accepted = true } }
        Rectangle { anchors.fill: parent; color: "#000000"; opacity: 0.4 }

        Rectangle {
            anchors.centerIn: parent
            width: Math.min(parent.width - 48, 520)
            implicitHeight: emailDialogCol.implicitHeight + 32
            color: Theme.bgSurface
            radius: 12
            border.color: Theme.border
            border.width: 1

            ColumnLayout {
                id: emailDialogCol
                anchors.fill: parent
                anchors.margins: 16
                spacing: 10

                HusText {
                    text: "配置每日进度邮件"
                    font.pixelSize: root.fsPx(16)
                    font.bold: true
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    HusText { text: "SMTP 主机"; Layout.preferredWidth: 88 }
                    HusInput { id: smtpHostField; Layout.fillWidth: true; text: root.emailDraft.smtp_host || ""; placeholderText: "smtp.qq.com" }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    HusText { text: "端口"; Layout.preferredWidth: 88 }
                    HusInput { id: smtpPortField; Layout.preferredWidth: 110; text: String(root.emailDraft.smtp_port || 465) }
                    HusCheckBox { id: useSslField; text: "SSL/TLS"; checked: root.emailDraft.use_ssl !== false }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    HusText { text: "发件人"; Layout.preferredWidth: 88 }
                    HusInput { id: senderField; Layout.fillWidth: true; text: root.emailDraft.sender || ""; placeholderText: "your@qq.com" }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    HusText { text: "授权码"; Layout.preferredWidth: 88 }
                    CredentialInput {
                        id: passwordField
                        Layout.fillWidth: true
                        placeholderText: root.emailDraft.has_password
                            ? "（留空沿用旧授权码）"
                            : "SMTP 授权码（非登录密码）"
                    }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    HusText { text: "收件人"; Layout.preferredWidth: 88 }
                    HusInput { id: recipientsField; Layout.fillWidth: true; text: root.emailDraft.recipients || ""; placeholderText: "a@example.com, b@example.com" }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    HusText { text: "主题前缀"; Layout.preferredWidth: 88 }
                    HusInput { id: subjectPrefixField; Layout.fillWidth: true; text: root.emailDraft.subject_prefix || "[GameAuto]" }
                }
                HusText {
                    text: root.emailDialogStatus
                    font.pixelSize: root.fsPx(11)
                    color: root.emailDialogStatusColor
                    wrapMode: Text.Wrap
                    Layout.fillWidth: true
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    Item { Layout.fillWidth: true }
                    HusButton { text: "取消"; type: HusButton.Type_Outlined; onClicked: root.emailDialogOpen = false }
                    HusButton { text: "保存"; type: HusButton.Type_Primary; onClicked: root.submitEmailConfig() }
                }
            }
        }
    }

    // ── 快速管理定时运行弹窗 ──
    Item {
        anchors.fill: parent
        visible: root.scheduleDialogOpen
        z: 999
        MouseArea { anchors.fill: parent; onWheel: function(w) { w.accepted = true } }
        Rectangle { anchors.fill: parent; color: "#000000"; opacity: 0.4 }

        Rectangle {
            anchors.centerIn: parent
            width: Math.min(parent.width - 48, 500)
            implicitHeight: schedDlgCol.implicitHeight + 32
            color: Theme.bgSurface
            radius: 12
            border.color: Theme.border
            border.width: 1

            ColumnLayout {
                id: schedDlgCol
                anchors.fill: parent
                anchors.margins: 16
                spacing: 10

                RowLayout {
                    Layout.fillWidth: true
                    HusText { text: "定时运行计划"; font.pixelSize: root.fsPx(16); font.bold: true; Layout.fillWidth: true }
                    HusButton { text: "打开运行控制台"; type: HusButton.Type_Text; onClicked: { root.scheduleDialogOpen = false; bridge.switchView("run_console") } }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    HusSelect { id: schedTaskSelect; Layout.fillWidth: true; clearEnabled: false; textRole: "label"; model: schedTaskModel; currentIndex: -1 }
                    HusSelect { id: schedHourSelect; Layout.preferredWidth: 66; clearEnabled: false; textRole: "label"; model: schedHourModel }
                    HusText { text: ":" }
                    HusSelect { id: schedMinSelect; Layout.preferredWidth: 66; clearEnabled: false; textRole: "label"; model: schedMinModel }
                    HusButton {
                        text: "添加"
                        type: HusButton.Type_Primary
                        onClicked: {
                            var idx = schedTaskSelect.currentIndex
                            if (idx < 0 || idx >= root.appList.length) return
                            var app = root.appList[idx]
                            var hh = root._pad2(schedHourSelect.currentIndex)
                            var mm = root._pad2(schedMinSelect.currentIndex)
                            bridge.addScheduledTask(JSON.stringify({
                                name: (app.display_name || app.app_key) + " @ " + hh + ":" + mm,
                                time: hh + ":" + mm,
                                apps: [{ app_key: app.app_key, script_choice: app.script_choice || null }],
                                enabled: true,
                                skip_if_done_today: schedSkipDone.checked
                            }))
                        }
                    }
                }
                HusCheckBox { id: schedSkipDone; text: "仅补跑今日未完成"; checked: true }

                ListView {
                    Layout.fillWidth: true
                    Layout.preferredHeight: Math.min(220, Math.max(48, root.schedTasks.length * 48))
                    clip: true
                    spacing: 6
                    model: root.schedTasks
                    ScrollBar.vertical: ScrollBar {}
                    delegate: Rectangle {
                        required property var modelData
                        width: ListView.view.width
                        height: 42
                        radius: 8
                        color: Theme.bgSubtle
                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 10; anchors.rightMargin: 8
                            spacing: 8
                            HusText { text: modelData.time || ""; font.bold: true; font.pixelSize: 13 }
                            HusText { Layout.fillWidth: true; text: String(modelData.name || "").replace(/\s*@?\s*\d{1,2}:\d{2}$/, ""); font.pixelSize: 12; elide: Text.ElideRight }
                            HusSwitch { checked: !!modelData.enabled; onClicked: bridge.toggleScheduledTask(modelData.id, checked) }
                            HusButton { text: "删除"; type: HusButton.Type_Text; onClicked: bridge.removeScheduledTask(modelData.id) }
                        }
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    Item { Layout.fillWidth: true }
                    HusButton { text: "关闭"; type: HusButton.Type_Outlined; onClicked: root.scheduleDialogOpen = false }
                }
            }
        }
    }
}
