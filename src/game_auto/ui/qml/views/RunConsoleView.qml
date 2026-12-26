import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import HuskarUI.Basic
import "../components"

// 独立运行与日志控制台：承接本轮队列、定时启动、维护补跑队列与全高度日志流。
Item {
    id: root
    objectName: "runConsoleRoot"

    readonly property real fs: Application.window ? Application.window.fontScale : 1
    function fsPx(base) { return Math.max(12, Math.round(base * root.fs)) }

    property var appList: []
    property var queueItems: []
    property var schedTasks: []
    property var pendingRetries: []
    property int leftTab: 0
    property string logFilter: ""
    property bool autoScrollLog: true

    readonly property string statusToneKey: {
        if (bridge.isRunning) return "info"
        var t = String(bridge.statusTitle || "")
        if (t.indexOf("失败") >= 0) return "danger"
        if (t.indexOf("结束") >= 0 || t.indexOf("完成") >= 0) return "success"
        return "accent"
    }

    readonly property string filteredLogText: {
        var raw = String(bridge.logText || "")
        var q = String(root.logFilter || "").trim().toLowerCase()
        if (!q) return raw
        var lines = raw.split("\n")
        var out = []
        for (var i = 0; i < lines.length; i++) {
            if (lines[i].toLowerCase().indexOf(q) >= 0) out.push(lines[i])
        }
        return out.join("\n")
    }

    function _pad2(n) { return (n < 10 ? "0" : "") + n }

    function syncApps(jsonStr) {
        try { root.appList = JSON.parse(jsonStr || "[]") }
        catch (e) { root.appList = [] }
        schedTaskModel.clear()
        for (var i = 0; i < root.appList.length; i++) {
            schedTaskModel.append({ label: root.appList[i].display_name || root.appList[i].app_key })
        }
        if (schedTaskModel.count > 0 && schedTaskSelect.currentIndex < 0) {
            schedTaskSelect.currentIndex = 0
        }
    }

    function syncQueue(jsonStr) {
        try { root.queueItems = JSON.parse(jsonStr || "[]") }
        catch (e) { root.queueItems = [] }
        queueListModel.clear()
        for (var i = 0; i < root.queueItems.length; i++) {
            var it = root.queueItems[i]
            queueListModel.append({
                index: i + 1,
                taskName: it.task_name || "",
                scriptLabel: it.script_label || "",
                state: it.state || "待执行"
            })
        }
    }

    function syncOverviewRetries(jsonStr) {
        try {
            var snap = JSON.parse(jsonStr || "{}")
            root.pendingRetries = (snap.maintenance && snap.maintenance.pending_retries) || []
        } catch (e) {
            root.pendingRetries = []
        }
    }

    function startEnabledBatch() {
        var targets = []
        for (var i = 0; i < root.appList.length; i++) {
            if (root.appList[i].enabled) {
                targets.push({ app_key: root.appList[i].app_key, script_choice: root.appList[i].script_choice || "" })
            }
        }
        if (targets.length > 0) {
            bridge.startAutomation(JSON.stringify(targets), false, false, false)
        } else if (typeof bridge.runPendingApps === "function") {
            bridge.runPendingApps(false, false)
        }
    }

    Component.onCompleted: {
        syncApps(bridge.appListJson)
        syncQueue(bridge.queueListJson)
        if (bridge.overviewSnapshotJson !== undefined) syncOverviewRetries(bridge.overviewSnapshotJson)
        try { root.schedTasks = JSON.parse(bridge.getScheduledTasks() || "[]") } catch (e) { root.schedTasks = [] }
        for (var h = 0; h < 24; h++) schedHourModel.append({ label: root._pad2(h) })
        for (var m = 0; m < 60; m++) schedMinModel.append({ label: root._pad2(m) })
        var now = new Date()
        schedHourSelect.currentIndex = now.getHours()
        schedMinSelect.currentIndex = now.getMinutes()
    }

    Connections {
        target: bridge
        function onAppListChanged(jsonStr) { root.syncApps(jsonStr) }
        function onQueueListChanged(jsonStr) { root.syncQueue(jsonStr) }
        function onScheduledTasksChanged(jsonStr) {
            try { root.schedTasks = JSON.parse(jsonStr || "[]") } catch (e) { root.schedTasks = [] }
        }
        function onOverviewSnapshotChanged(jsonStr) { root.syncOverviewRetries(jsonStr) }
        function onLogTextChanged() {
            if (root.autoScrollLog) {
                Qt.callLater(function() {
                    if (logScroll.ScrollBar.vertical) {
                        logScroll.ScrollBar.vertical.position = Math.max(0, 1 - logScroll.ScrollBar.vertical.size)
                    }
                })
            }
        }
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 12

        // ── 顶部控制栏 ──
        HusCard {
            Layout.fillWidth: true
            padding: 14

            contentItem: RowLayout {
                Layout.fillWidth: true
                spacing: 12

                StatusPill {
                    text: bridge.statusBadge || (bridge.isRunning ? "运行中" : "待命中")
                    tone: root.statusToneKey
                    showDot: true
                }

                HusSpin {
                    visible: bridge.progressVisible
                    Layout.preferredWidth: 18
                    Layout.preferredHeight: 18
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 1
                    HusText {
                        text: bridge.statusTitle || "准备就绪"
                        font.pixelSize: root.fsPx(16)
                        font.bold: true
                        color: Theme.text
                    }
                    HusText {
                        text: bridge.statusBody || "可在此查看实时运行队列、日志输出与定时计划。"
                        font.pixelSize: root.fsPx(12)
                        color: Theme.textSecondary
                        elide: Text.ElideRight
                        Layout.fillWidth: true
                    }
                }

                HusButton {
                    text: "返回总览"
                    type: HusButton.Type_Text
                    onClicked: bridge.switchView("automation")
                }
                HusButton {
                    text: "打开日志目录"
                    type: HusButton.Type_Outlined
                    onClicked: bridge.openLogDir()
                }
                HusButton {
                    text: "打开配置文件"
                    type: HusButton.Type_Outlined
                    onClicked: bridge.openConfigFile()
                }
                HusButton {
                    visible: !bridge.isRunning
                    text: "开始完整运行"
                    type: HusButton.Type_Primary
                    onClicked: root.startEnabledBatch()
                }
                HusButton {
                    visible: bridge.isRunning
                    text: "停止"
                    type: HusButton.Type_Outlined
                    onClicked: bridge.stopAutomation()
                }
            }
        }

        // ── 主体左右分栏（窄屏切换上下）──
        GridLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            columns: root.width >= 900 ? 2 : 1
            columnSpacing: 12
            rowSpacing: 12

            // 左栏：队列 + 定时与补跑
            HusCard {
                Layout.preferredWidth: root.width >= 900 ? 360 : -1
                Layout.fillWidth: root.width < 900
                Layout.fillHeight: root.width >= 900
                Layout.preferredHeight: root.width < 900 ? 320 : -1
                padding: 14

                contentItem: ColumnLayout {
                    spacing: 10

                    // 分段切换
                    Rectangle {
                        Layout.fillWidth: true
                        Layout.preferredHeight: 36
                        radius: 8
                        color: Theme.bgSubtle
                        border.color: Theme.hairline
                        border.width: 1

                        RowLayout {
                            anchors.fill: parent
                            anchors.margins: 3
                            spacing: 4

                            Rectangle {
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                radius: 6
                                color: root.leftTab === 0 ? Theme.bgSurface : "transparent"
                                border.color: root.leftTab === 0 ? Theme.border : "transparent"
                                border.width: 1

                                HusText {
                                    anchors.centerIn: parent
                                    text: "本轮队列 (" + queueListModel.count + ")"
                                    font.pixelSize: root.fsPx(12)
                                    font.bold: root.leftTab === 0
                                    color: root.leftTab === 0 ? Theme.text : Theme.textSecondary
                                }
                                MouseArea {
                                    anchors.fill: parent
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: root.leftTab = 0
                                }
                            }

                            Rectangle {
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                radius: 6
                                color: root.leftTab === 1 ? Theme.bgSurface : "transparent"
                                border.color: root.leftTab === 1 ? Theme.border : "transparent"
                                border.width: 1

                                HusText {
                                    anchors.centerIn: parent
                                    text: "定时与补跑 (" + (root.schedTasks.length + root.pendingRetries.length) + ")"
                                    font.pixelSize: root.fsPx(12)
                                    font.bold: root.leftTab === 1
                                    color: root.leftTab === 1 ? Theme.text : Theme.textSecondary
                                }
                                MouseArea {
                                    anchors.fill: parent
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: root.leftTab = 1
                                }
                            }
                        }
                    }

                    StackLayout {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        currentIndex: root.leftTab

                        // Tab 0: 本轮队列
                        Item {
                            HusEmpty {
                                anchors.centerIn: parent
                                visible: queueListModel.count === 0
                                description: "开始运行后在此显示任务队列与执行状态"
                            }

                            ListView {
                                anchors.fill: parent
                                clip: true
                                spacing: 6
                                visible: queueListModel.count > 0
                                model: ListModel { id: queueListModel }
                                ScrollBar.vertical: ScrollBar {}

                                delegate: QueueItem {
                                    width: ListView.view.width
                                    indexNumber: model.index
                                    taskName: model.taskName || ""
                                    scriptLabel: model.scriptLabel || ""
                                    stateText: model.state || "待执行"
                                    stateColor: {
                                        switch (model.state) {
                                            case "运行中": return Theme.info
                                            case "已完成": return Theme.success
                                            case "失败":   return Theme.danger
                                            case "已停止": return Theme.warning
                                            default:      return Theme.textSecondary
                                        }
                                    }
                                    stateBg: {
                                        switch (model.state) {
                                            case "运行中": return Theme.infoSoft
                                            case "已完成": return Theme.successSoft
                                            case "失败":   return Theme.dangerSoft
                                            case "已停止": return Theme.warningSoft
                                            default:      return Theme.bgSubtle
                                        }
                                    }
                                }
                            }
                        }

                        // Tab 1: 定时与补跑
                        ScrollView {
                            clip: true
                            contentWidth: availableWidth

                            ColumnLayout {
                                width: parent.width
                                spacing: 10

                                HusText {
                                    text: "新增定时启动"
                                    font.pixelSize: root.fsPx(13)
                                    font.bold: true
                                    color: Theme.text
                                }

                                HusSelect {
                                    id: schedTaskSelect
                                    Layout.fillWidth: true
                                    clearEnabled: false
                                    textRole: "label"
                                    model: ListModel { id: schedTaskModel }
                                    currentIndex: -1
                                }

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 6
                                    HusSelect {
                                        id: schedHourSelect
                                        clearEnabled: false
                                        textRole: "label"
                                        model: ListModel { id: schedHourModel }
                                        Layout.preferredWidth: 72
                                    }
                                    HusText { text: ":"; font.pixelSize: root.fsPx(13) }
                                    HusSelect {
                                        id: schedMinSelect
                                        clearEnabled: false
                                        textRole: "label"
                                        model: ListModel { id: schedMinModel }
                                        Layout.preferredWidth: 72
                                    }
                                    Item { Layout.fillWidth: true }
                                    HusButton {
                                        text: "添加"
                                        type: HusButton.Type_Primary
                                        onClicked: {
                                            var idx = schedTaskSelect.currentIndex
                                            if (idx < 0 || idx >= root.appList.length) {
                                                schedErrorText.text = "请先选择任务"
                                                return
                                            }
                                            var app = root.appList[idx]
                                            var hh = root._pad2(schedHourSelect.currentIndex)
                                            var mm = root._pad2(schedMinSelect.currentIndex)
                                            var ok = bridge.addScheduledTask(JSON.stringify({
                                                name: (app.display_name || app.app_key) + " @ " + hh + ":" + mm,
                                                time: hh + ":" + mm,
                                                apps: [{ app_key: app.app_key, script_choice: app.script_choice || null }],
                                                enabled: true,
                                                skip_if_done_today: schedSkipDoneCheck.checked
                                            }))
                                            if (ok) schedErrorText.text = ""
                                        }
                                    }
                                }

                                HusCheckBox {
                                    id: schedSkipDoneCheck
                                    text: "仅补跑今日未完成"
                                    checked: true
                                }

                                HusText {
                                    id: schedErrorText
                                    visible: text !== ""
                                    font.pixelSize: root.fsPx(12)
                                    color: Theme.danger
                                    Layout.fillWidth: true
                                    wrapMode: Text.Wrap
                                }

                                Rectangle {
                                    Layout.fillWidth: true
                                    Layout.preferredHeight: 1
                                    color: Theme.hairline
                                }

                                HusText {
                                    text: "已有定时计划"
                                    font.pixelSize: root.fsPx(13)
                                    font.bold: true
                                    color: Theme.text
                                }

                                HusText {
                                    visible: root.schedTasks.length === 0
                                    text: "暂无定时任务"
                                    font.pixelSize: root.fsPx(12)
                                    color: Theme.textTertiary
                                }

                                Repeater {
                                    model: root.schedTasks

                                    delegate: Rectangle {
                                        required property var modelData
                                        Layout.fillWidth: true
                                        implicitHeight: stCol.implicitHeight + 14
                                        radius: 8
                                        color: Theme.bgSubtle
                                        border.color: Theme.hairline
                                        border.width: 1

                                        ColumnLayout {
                                            id: stCol
                                            anchors.fill: parent
                                            anchors.margins: 8
                                            spacing: 4

                                            RowLayout {
                                                Layout.fillWidth: true
                                                spacing: 8
                                                HusText {
                                                    text: modelData.time || ""
                                                    font.pixelSize: root.fsPx(14)
                                                    font.bold: true
                                                    color: modelData.enabled ? Theme.text : Theme.textTertiary
                                                }
                                                HusText {
                                                    Layout.fillWidth: true
                                                    text: String(modelData.name || "").replace(/\s*@?\s*\d{1,2}:\d{2}$/, "")
                                                    font.pixelSize: root.fsPx(12)
                                                    color: modelData.enabled ? Theme.text : Theme.textTertiary
                                                    elide: Text.ElideRight
                                                }
                                            }
                                            RowLayout {
                                                Layout.fillWidth: true
                                                spacing: 6
                                                StatusPill {
                                                    visible: modelData.skip_if_done_today === true
                                                    text: "仅补跑"
                                                    tone: "success"
                                                    compact: true
                                                    fontSize: 10
                                                }
                                                Item { Layout.fillWidth: true }
                                                HusSwitch {
                                                    checked: !!modelData.enabled
                                                    onClicked: bridge.toggleScheduledTask(modelData.id, checked)
                                                }
                                                HusButton {
                                                    text: "删除"
                                                    type: HusButton.Type_Text
                                                    onClicked: bridge.removeScheduledTask(modelData.id)
                                                }
                                            }
                                        }
                                    }
                                }

                                // 维护补跑队列
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    Layout.topMargin: 6
                                    visible: root.pendingRetries.length > 0
                                    spacing: 6

                                    Rectangle {
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: 1
                                        color: Theme.hairline
                                    }

                                    HusText {
                                        text: "维护补跑队列 (" + root.pendingRetries.length + ")"
                                        font.pixelSize: root.fsPx(13)
                                        font.bold: true
                                        color: Theme.warning
                                    }

                                    Repeater {
                                        model: root.pendingRetries
                                        delegate: Rectangle {
                                            required property var modelData
                                            Layout.fillWidth: true
                                            implicitHeight: retryRow.implicitHeight + 12
                                            radius: 8
                                            color: Theme.warningSoft
                                            border.color: Theme.warningSoftBorder
                                            border.width: 1

                                            RowLayout {
                                                id: retryRow
                                                anchors.fill: parent
                                                anchors.margins: 8
                                                spacing: 8
                                                HusText {
                                                    text: modelData.app_key || ""
                                                    font.pixelSize: root.fsPx(12)
                                                    font.bold: true
                                                    color: Theme.warning
                                                }
                                                HusText {
                                                    Layout.fillWidth: true
                                                    text: modelData.due_at ? ("预计 " + modelData.due_at) : (modelData.reason || "等待补跑")
                                                    font.pixelSize: root.fsPx(11)
                                                    color: Theme.textSecondary
                                                    elide: Text.ElideRight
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

            // 右栏：全高度日志控制台
            HusCard {
                Layout.fillWidth: true
                Layout.fillHeight: true
                padding: 14

                contentItem: ColumnLayout {
                    spacing: 10

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        HusText {
                            text: "实时日志"
                            font.pixelSize: root.fsPx(14)
                            font.bold: true
                            color: Theme.text
                        }

                        Item { Layout.fillWidth: true }

                        HusInput {
                            id: logFilterInput
                            objectName: "runConsoleLogFilter"
                            Layout.preferredWidth: Math.min(240, Math.max(130, Math.round(root.width * 0.2)))
                            Layout.preferredHeight: 30
                            iconSource: HusIcon.SearchOutlined
                            clearEnabled: true
                            placeholderText: "过滤日志关键词"
                            font.pixelSize: root.fsPx(12)
                            onTextChanged: root.logFilter = text
                        }

                        HusCheckBox {
                            text: "自动滚底"
                            checked: root.autoScrollLog
                            onClicked: root.autoScrollLog = checked
                        }

                        HusButton {
                            text: "复制"
                            type: HusButton.Type_Outlined
                            onClicked: {
                                logTextArea.selectAll()
                                logTextArea.copy()
                                logTextArea.deselect()
                            }
                        }

                        HusButton {
                            text: "清空"
                            type: HusButton.Type_Outlined
                            onClicked: bridge.clearLog()
                        }
                    }

                    Rectangle {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        radius: 10
                        color: "#18181b"
                        border.color: "#27272a"
                        border.width: 1
                        clip: true

                        ScrollView {
                            id: logScroll
                            anchors.fill: parent
                            anchors.margins: 10
                            clip: true

                            TextArea {
                                id: logTextArea
                                readOnly: true
                                selectByMouse: true
                                wrapMode: TextArea.Wrap
                                font.family: "Consolas"
                                font.pixelSize: root.fsPx(12)
                                color: "#e4e4e7"
                                selectionColor: "#059669"
                                selectedTextColor: "#ffffff"
                                background: Item {}
                                placeholderText: "开始运行后在此实时输出日志…"
                                placeholderTextColor: "#71717a"
                                text: root.filteredLogText
                            }
                        }
                    }
                }
            }
        }
    }
}
