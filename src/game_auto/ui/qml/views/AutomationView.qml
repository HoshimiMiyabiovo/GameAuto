import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import HuskarUI.Basic
import "../components"

// Automation View — Task selection, run/stop, log output
Item {
    id: root
    readonly property real fs: Application.window ? Application.window.fontScale : 1
    // 12px 物理下限：窗口窄于 1400 时 fs<1，中文在 9~10px 必然发虚
    function fsPx(base) { return Math.max(12, Math.round(base * root.fs)) }

    // ── Local state ──
    property var appList: []          // parsed from bridge.appListJson
    property var queueItems: []       // parsed from bridge.queueListJson
    property bool shutdownAfterFinish: false  // 一条龙：完成后自动关机
    property bool emailAfterFinish: false     // 一条龙：完成后发送每日进度邮件
    property bool forceRerun: false           // 强制重跑：跳过"今日已完成"检查
    property var schedTasks: []               // 定时启动任务列表（bridge.scheduledTasksJson）
    property var periodicFlows: []            // 周期门控流程开关（bridge.getPeriodicFlows，2026-12-12）
    property int enabledCount: 0              // 已勾选任务数（状态卡进度条用）
    property int totalCount: 0                // 任务总数

    // ── 表格列宽 ──
    // 固定列写死、任务列 fillWidth 吃掉剩余宽度：表头与数据行用同一套配置即可逐列对齐，
    // 且不依赖兄弟节点宽度（反推会形成绑定循环）。
    // 「类型」列已删：app_config 里没人配 task_type，16 行全是同一个「常规任务」，零信息。
    readonly property real colOrderW: 92
    readonly property real colCheckW: 40
    readonly property real colLauncherW: Math.round(210 * root.fs)
    // 右栏宽度：窗口越宽越宽（把富余横向空间给日志），左栏任务表封顶 820 不再无限拉伸
    readonly property real rightColW: Math.round(Math.max(340, Math.min(820, root.width - 834)))
    // 页面最小内容宽：窗口窄于此值时整页横向滚动，不再把右栏挤出窗口。
    // 900 = 左栏最小宽 540 + 右栏下限 340 + 间距 14，即窗口宽度 ≥1173 时无需滚动。
    readonly property real pageMinW: 900

    // ── Email config dialog state ──
    property bool emailDialogOpen: false
    property var emailDraft: ({})
    property string emailDialogStatus: ""        // 表单底部提示
    property color emailDialogStatusColor: "#71717a"

    function openEmailConfigDialog() {
        try {
            var raw = bridge.getEmailConfig()
            var cfg = JSON.parse(raw || "{}")
        } catch(e) { cfg = {} }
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
        root.emailDialogStatusColor = "#71717a"
        root.emailDialogOpen = true
        passwordField.clear()
    }

    function submitEmailConfig() {
        // 直接从输入框读值，不依赖 emailDraft 对象内部属性（QML property var 修改内部属性不可靠）
        var smtpHost = smtpHostField.text || ""
        var sender = senderField.text || ""
        var recipientsRaw = recipientsField.text || ""
        var recipients = recipientsRaw.split(/[,，;；\n]/).map(function(s){ return s.trim() }).filter(function(s){ return s.length > 0 })
        var password = passwordField.text || ""
        var smtpPort = parseInt(smtpPortField.text) || 465
        var useSsl = useSslField.checked
        var subjectPrefix = subjectPrefixField.text || "[GameAuto]"

        if (!smtpHost || !sender || recipients.length === 0) {
            root.emailDialogStatus = "SMTP 主机、发件人、收件人不能为空"
            root.emailDialogStatusColor = "#dc2626"
            return
        }
        if (!root.emailDraft.has_password && !password) {
            root.emailDialogStatus = "请填写 SMTP 授权码（或关闭弹窗保持现有配置）"
            root.emailDialogStatusColor = "#dc2626"
            return
        }
        var payload = {
            enabled: true,
            smtp_host: smtpHost,
            smtp_port: smtpPort,
            use_ssl: useSsl,
            sender: sender,
            password: password,  // 空 = 沿用旧密码
            recipients: recipients,
            subject_prefix: subjectPrefix
        }
        bridge.saveEmailConfig(JSON.stringify(payload))
        root.emailDialogOpen = false
    }

    // ── Parse bridge JSON when it changes ──
    Connections {
        target: bridge
        function onAppListChanged(jsonStr) {
            try { root.appList = JSON.parse(jsonStr || "[]") } catch(e) { root.appList = [] }
            // 同步到定时启动的任务下拉框
            schedTaskModel.clear()
            for (var j = 0; j < root.appList.length; j++) {
                schedTaskModel.append({ label: root.appList[j].display_name || root.appList[j].app_key })
            }
            taskListModel.clear()
            for (var i = 0; i < root.appList.length; i++) {
                var app = root.appList[i]
                taskListModel.append({
                    app_key: app.app_key,
                    taskName: app.display_name,
                    enabled: app.enabled,
                    script_choice: app.script_choice,
                    launcherLabelsJson: JSON.stringify(app.launcher_labels || []),
                    launcherValuesJson: JSON.stringify(app.launcher_values || []),
                    taskType: app.task_type || "常规任务",
                    description: app.description || "",
                    iconPath: app.icon_path || "",
                    orderNum: app.order
                })
            }
            root.updateSelectionSummary()
        }
        function onQueueListChanged(jsonStr) {
            try { root.queueItems = JSON.parse(jsonStr || "[]") } catch(e) { root.queueItems = [] }
            queueListModel.clear()
            for (var i = 0; i < root.queueItems.length; i++) {
                var item = root.queueItems[i]
                queueListModel.append({
                    index: i + 1,
                    taskName: item.task_name || "",
                    scriptLabel: item.script_label || "",
                    state: item.state || "待执行"
                })
            }
        }
        function onLogTextChanged() {
            logTextArea.text = bridge.logText
        }
        function onScheduledTasksChanged(jsonStr) {
            try { root.schedTasks = JSON.parse(jsonStr || "[]") } catch(e) { root.schedTasks = [] }
        }
    }

    function updateSelectionSummary() {
        var count = 0
        for (var i = 0; i < taskListModel.count; i++) {
            if (taskListModel.get(i).enabled) count++
        }
        root.enabledCount = count
        root.totalCount = taskListModel.count
        bridge.selectionSummary = count > 0 ? ("已选择 " + count + " 个任务") : "还没有选择任务"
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

    // 当前列表的完整 app_key 顺序（用于持久化任务排序）
    function collectFullOrder() {
        var keys = []
        for (var i = 0; i < taskListModel.count; i++) {
            keys.push(taskListModel.get(i).app_key)
        }
        return JSON.stringify(keys)
    }

    // 上移/下移：交换 ListModel 中相邻任务并重排序号，随后持久化顺序
    function moveTask(index, dir) {
        var j = index + dir
        if (j < 0 || j >= taskListModel.count) return
        taskListModel.move(index, j, 1)
        for (var k = 0; k < taskListModel.count; k++) {
            taskListModel.setProperty(k, "orderNum", k + 1)
        }
        bridge.reorderApps(root.collectFullOrder())
    }

    function _pad2(n) { return (n < 10 ? "0" : "") + n }

    // ── Load app list on startup ──
    Component.onCompleted: {
        bridge.loadAppList()
        try {
            var prefs = JSON.parse(bridge.loadPostRunPrefs() || "{}")
            root.emailAfterFinish = !!prefs.email
            root.shutdownAfterFinish = !!prefs.shutdown
        } catch(e) {}
        try { root.periodicFlows = JSON.parse(bridge.getPeriodicFlows() || "[]") } catch(e) { root.periodicFlows = [] }
        try { root.schedTasks = JSON.parse(bridge.getScheduledTasks() || "[]") } catch(e) { root.schedTasks = [] }
        // 定时启动的小时/分钟下拉：默认选中当前时间，不用手填
        try {
            for (var h = 0; h < 24; h++) schedHourModel.append({ label: root._pad2(h) })
            for (var m = 0; m < 60; m++) schedMinModel.append({ label: root._pad2(m) })
            var now = new Date()
            schedHourSelect.currentIndex = now.getHours()
            schedMinSelect.currentIndex = now.getMinutes()
        } catch(e) {}
    }

    // ── Layout: left (task table) + right (run control / tabs / log) ──
    // 整页包一层双向 ScrollView：窗口窄于 pageMinW 时出横向滚动条（2026-12-08 前右栏会被挤到屏幕外）；
    // 右栏五张卡都是内容高度，实测 1920x1057 下合计 1194px 而可用高度只有 987px，
    // 竖向必须跟着内容长（2026-12-13 前 contentHeight 锁成 availableHeight，
    // 日志卡整张被 clip 到可视区外且滚不到）。
    ScrollView {
        id: pageScroll
        anchors.fill: parent
        clip: true
        contentWidth: Math.max(pageScroll.availableWidth, root.pageMinW)
        contentHeight: Math.max(pageScroll.availableHeight, pageRow.implicitHeight)
        // Basic 样式里两个滚动条的 active 互相绑定，窄窗口下横条会跟着隐身，显式保持 active。
        ScrollBar.horizontal: ScrollBar {
            parent: pageScroll
            x: pageScroll.leftPadding
            y: pageScroll.height - height
            width: pageScroll.availableWidth
            active: true
        }

        Item {
            width: pageScroll.contentWidth
            height: pageScroll.contentHeight

            RowLayout {
                id: pageRow
                anchors.fill: parent
                spacing: 14

                // ============================================================
                // LEFT COLUMN: 任务表
                // ============================================================
                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    Layout.minimumWidth: 540
                    Layout.maximumWidth: 820
                    spacing: 12

                    HusCard {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        padding: 14

                        contentItem: ColumnLayout {
                            spacing: 8

                            // Header row（左右各缩 12，与表头/数据行的内缩一致，避免两套左边缘）
                            RowLayout {
                                Layout.fillWidth: true
                                Layout.leftMargin: 12
                                Layout.rightMargin: 12
                                spacing: 8

                                HusText {
                                    text: "勾选需要运行的任务，可调整顺序和启动方式。"
                                    font.pixelSize: root.fsPx(13)
                                    color: Theme.textSecondary
                                    elide: Text.ElideRight
                                    Layout.fillWidth: true
                                }

                                HusButton { text: "全选"; type: HusButton.Type_Text; onClicked: {
                                    for (var i = 0; i < taskListModel.count; i++) taskListModel.setProperty(i, "enabled", true)
                                    root.updateSelectionSummary()
                                }}
                                HusButton { text: "清空"; type: HusButton.Type_Text; onClicked: {
                                    for (var i = 0; i < taskListModel.count; i++) taskListModel.setProperty(i, "enabled", false)
                                    root.updateSelectionSummary()
                                }}
                                HusButton { text: "保存设置"; type: HusButton.Type_Text; onClicked: bridge.saveLaunchPreferences(root.collectPreferences()) }
                                HusButton { text: "重新读取"; type: HusButton.Type_Text; onClicked: bridge.reloadConfig() }
                            }

                            // Table header
                            Rectangle {
                                Layout.fillWidth: true
                                Layout.preferredHeight: 32
                                color: Theme.bgSubtle
                                radius: 8

                                RowLayout {
                                    anchors.fill: parent
                                    anchors.leftMargin: 12
                                    anchors.rightMargin: 12
                                    spacing: 4

                                    HusText { text: "顺序"; Layout.preferredWidth: root.colOrderW; font.pixelSize: root.fsPx(12); color: Theme.textSecondary }
                                    HusText { text: "启用"; Layout.preferredWidth: root.colCheckW; horizontalAlignment: Text.AlignHCenter; font.pixelSize: root.fsPx(12); color: Theme.textSecondary }
                                    HusText { text: "任务"; Layout.fillWidth: true; Layout.minimumWidth: 140; font.pixelSize: root.fsPx(12); color: Theme.textSecondary }
                                    HusText { text: "启动方式"; Layout.preferredWidth: root.colLauncherW; font.pixelSize: root.fsPx(12); color: Theme.textSecondary }
                                }
                            }

                            // Task rows
                            ListView {
                                id: taskListView
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                clip: true

                                model: ListModel { id: taskListModel }

                                delegate: Rectangle {
                                    id: delegateRect
                                    width: taskListView.width
                                    height: 46
                                    // 2026-11-17 现代化：去隔行变色与逐行描边，改悬停高亮 + 发丝分隔线
                                    color: rowHover.hovered ? Theme.bgSubtle : "transparent"
                                    radius: 8

                                    // 捕获 delegate 数据，避免被 HusSelect.model 遮蔽
                                    property string appKey: model.app_key || ""
                                    property bool isEnabled: model.enabled || false
                                    property string scriptChoice: model.script_choice || ""
                                    property string launcherLabelsJson: model.launcherLabelsJson || "[]"
                                    property string launcherValuesJson: model.launcherValuesJson || "[]"
                                    // 多数应用没配 launcher_options：这些行不该摆一个空下拉框
                                    readonly property bool hasLauncher: launcherLabelsJson !== "[]" && launcherLabelsJson !== ""

                                    // HoverHandler 不拦截子控件（复选/下拉/按钮）的鼠标事件
                                    HoverHandler { id: rowHover }

                                    // 行底分隔线（最后一行不画）
                                    Rectangle {
                                        anchors.bottom: parent.bottom
                                        anchors.left: parent.left
                                        anchors.right: parent.right
                                        anchors.leftMargin: 12
                                        anchors.rightMargin: 12
                                        height: 1
                                        color: Theme.hairline
                                        visible: index < taskListModel.count - 1
                                    }

                                    // 左侧主色竖条：勾选状态不该只靠一个小勾
                                    Rectangle {
                                        anchors.left: parent.left
                                        anchors.leftMargin: 4
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: 3
                                        height: 22
                                        radius: 2
                                        color: delegateRect.isEnabled ? Theme.accent : Theme.border
                                    }

                                    RowLayout {
                                        anchors.fill: parent
                                        anchors.leftMargin: 12
                                        anchors.rightMargin: 12
                                        spacing: 4

                                        // Order number + move buttons（自绘，避免 HusButton Type_Text 在委托内透明不可见）
                                        RowLayout {
                                            Layout.preferredWidth: root.colOrderW
                                            spacing: 3

                                            HusText {
                                                Layout.preferredWidth: 26
                                                text: model.orderNum || (index + 1)
                                                font.pixelSize: root.fsPx(13)
                                                color: Theme.textSecondary
                                            }

                                            Rectangle {
                                                id: upBtn
                                                Layout.preferredWidth: 30
                                                Layout.preferredHeight: 28
                                                radius: 8
                                                color: upArea.containsMouse ? "#e4e4e7" : "#f4f4f5"
                                                enabled: index > 0 && !bridge.isRunning
                                                MouseArea {
                                                    id: upArea
                                                    anchors.fill: parent
                                                    hoverEnabled: true
                                                    enabled: parent.enabled
                                                    onClicked: root.moveTask(index, -1)
                                                }
                                                HusText {
                                                    anchors.centerIn: parent
                                                    text: "↑"
                                                    font.pixelSize: Math.round(14 * root.fs)
                                                    color: (index > 0 && !bridge.isRunning) ? "#52525b" : "#c4c4c8"
                                                }
                                            }

                                            Rectangle {
                                                id: downBtn
                                                Layout.preferredWidth: 30
                                                Layout.preferredHeight: 28
                                                radius: 8
                                                color: downArea.containsMouse ? "#e4e4e7" : "#f4f4f5"
                                                enabled: index < taskListModel.count - 1 && !bridge.isRunning
                                                MouseArea {
                                                    id: downArea
                                                    anchors.fill: parent
                                                    hoverEnabled: true
                                                    enabled: parent.enabled
                                                    onClicked: root.moveTask(index, 1)
                                                }
                                                HusText {
                                                    anchors.centerIn: parent
                                                    text: "↓"
                                                    font.pixelSize: Math.round(14 * root.fs)
                                                    color: (index < taskListModel.count - 1 && !bridge.isRunning) ? "#52525b" : "#c4c4c8"
                                                }
                                            }
                                        }

                                        // Checkbox（列内居中，与表头「启用」对齐）
                                        Item {
                                            Layout.preferredWidth: root.colCheckW
                                            Layout.fillHeight: true

                                            HusCheckBox {
                                                anchors.centerIn: parent
                                                checked: delegateRect.isEnabled
                                                onClicked: {
                                                    taskListModel.setProperty(index, "enabled", checked)
                                                    root.updateSelectionSummary()
                                                }
                                            }
                                        }

                                        // 游戏图标（由 Python 侧从本机 exe 抽好并圆角化）；抽不到才退回首字徽标
                                        RowLayout {
                                            Layout.fillWidth: true
                                            Layout.minimumWidth: 140
                                            Layout.alignment: Qt.AlignVCenter
                                            spacing: 10

                                            Rectangle {
                                                Layout.preferredWidth: 32
                                                Layout.preferredHeight: 32
                                                radius: 8
                                                color: delegateRect.isEnabled ? Theme.bgSelected : Theme.bgSubtle

                                                HusText {
                                                    anchors.centerIn: parent
                                                    visible: (model.iconPath || "") === ""
                                                    text: (model.taskName || "?").charAt(0)
                                                    font.pixelSize: root.fsPx(13)
                                                    font.bold: true
                                                    color: delegateRect.isEnabled ? Theme.accent : Theme.textTertiary
                                                }

                                                Image {
                                                    anchors.fill: parent
                                                    source: model.iconPath || ""
                                                    visible: (model.iconPath || "") !== ""
                                                    fillMode: Image.PreserveAspectCrop
                                                    asynchronous: true
                                                    cache: true
                                                    smooth: true
                                                    mipmap: true
                                                    opacity: delegateRect.isEnabled ? 1 : 0.45
                                                }
                                            }

                                            ColumnLayout {
                                                Layout.fillWidth: true
                                                spacing: 1

                                                HusText {
                                                    Layout.fillWidth: true
                                                    text: model.taskName || ""
                                                    font.pixelSize: Math.round(14 * root.fs)
                                                    elide: Text.ElideRight
                                                }
                                                HusText {
                                                    Layout.fillWidth: true
                                                    visible: (model.description || "") !== ""
                                                    text: model.description || ""
                                                    font.pixelSize: root.fsPx(12)
                                                    color: Theme.textSecondary
                                                    elide: Text.ElideRight
                                                }
                                            }
                                        }

                                        // Launcher：没配启动器选项的行显示灰色「默认启动」，不摆空下拉框
                                        HusSelect {
                                            id: launcherSelect
                                            visible: delegateRect.hasLauncher
                                            Layout.preferredWidth: root.colLauncherW
                                            Layout.preferredHeight: 34
                                            clearEnabled: false
                                            textRole: "label"
                                            model: ListModel { id: launcherModel }
                                            currentIndex: {
                                                var sc = delegateRect.scriptChoice
                                                var vals = JSON.parse(delegateRect.launcherValuesJson)
                                                for (var i = 0; i < vals.length; i++) {
                                                    if (vals[i] === sc) return i
                                                }
                                                return 0
                                            }
                                            Component.onCompleted: {
                                                launcherModel.clear()
                                                var labels = JSON.parse(delegateRect.launcherLabelsJson)
                                                for (var i = 0; i < labels.length; i++) {
                                                    launcherModel.append({label: labels[i]})
                                                }
                                            }
                                            onActivated: {
                                                var vals = JSON.parse(delegateRect.launcherValuesJson)
                                                if (currentIndex >= 0 && currentIndex < vals.length) {
                                                    taskListModel.setProperty(index, "script_choice", vals[currentIndex])
                                                }
                                            }
                                        }

                                        HusText {
                                            visible: !delegateRect.hasLauncher
                                            Layout.preferredWidth: root.colLauncherW
                                            text: "默认启动"
                                            font.pixelSize: root.fsPx(13)
                                            color: Theme.textTertiary
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                // ============================================================
                // RIGHT SIDEBAR: 运行控制 + 选项卡 + 日志
                // ============================================================
                ColumnLayout {
                    Layout.preferredWidth: root.rightColW
                    Layout.minimumWidth: 340
                    Layout.maximumWidth: 820
                    Layout.fillHeight: true
                    spacing: 12

                    // ── Status panel ─────────────────────────────────────
                    StatusPanel {
                        id: statusPanel
                        Layout.fillWidth: true

                        running: bridge.isRunning
                        summaryText: bridge.selectionSummary
                        statusTitleText: bridge.statusTitle
                        statusBodyText: bridge.statusBody
                        badgeLabel: bridge.statusBadge
                        showSpinner: bridge.progressVisible
                        enabledCount: root.enabledCount
                        totalCount: root.totalCount

                        onStartClicked: bridge.startAutomation(root.collectSelectedApps(), root.shutdownAfterFinish, root.emailAfterFinish, root.forceRerun)
                        onStopClicked: bridge.stopAutomation()
                    }

                    // ── 运行选项（强制重跑 + 完成后操作合并成一张卡）─────────
                    HusCard {
                        Layout.fillWidth: true
                        padding: 14

                        contentItem: ColumnLayout {
                            spacing: 8

                            HusText {
                                text: "运行选项"
                                font.pixelSize: root.fsPx(13)
                                font.bold: true
                            }

                            HusCheckBox {
                                text: "强制重跑（忽略\"今日已完成\"）"
                                checked: root.forceRerun
                                enabled: !bridge.isRunning
                                onClicked: root.forceRerun = checked
                            }

                            HusCheckBox {
                                text: "完成后发送每日进度邮件"
                                checked: root.emailAfterFinish
                                enabled: !bridge.isRunning
                                onClicked: {
                                    root.emailAfterFinish = checked
                                    bridge.savePostRunPrefs(root.emailAfterFinish, root.shutdownAfterFinish)
                                }
                            }

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8

                                HusText {
                                    Layout.fillWidth: true
                                    text: bridge.emailConfigured
                                        ? "邮件账号已就绪"
                                        : "邮件未配置，发送会失败"
                                    font.pixelSize: root.fsPx(12)
                                    color: bridge.emailConfigured ? Theme.success : Theme.warning
                                    wrapMode: Text.Wrap
                                }

                                HusButton {
                                    text: "配置邮件"
                                    type: HusButton.Type_Outlined
                                    enabled: !bridge.isRunning && bridge.dpapiAvailable
                                    onClicked: root.openEmailConfigDialog()
                                }
                            }

                            HusText {
                                visible: !bridge.dpapiAvailable
                                text: "当前环境无 win32crypt（DPAPI），无法安全保存密码；请安装 pywin32 后重启 UI。"
                                font.pixelSize: root.fsPx(12)
                                color: Theme.danger
                                wrapMode: Text.Wrap
                                Layout.fillWidth: true
                            }

                            HusCheckBox {
                                text: "完成后自动关机（60 秒延迟，可取消）"
                                checked: root.shutdownAfterFinish
                                enabled: !bridge.isRunning
                                onClicked: {
                                    root.shutdownAfterFinish = checked
                                    bridge.savePostRunPrefs(root.emailAfterFinish, root.shutdownAfterFinish)
                                }
                            }

                            HusButton {
                                text: "取消计划中的关机"
                                type: HusButton.Type_Outlined
                                Layout.fillWidth: true
                                visible: bridge.shutdownScheduled
                                onClicked: bridge.cancelShutdown()
                            }

                            HusText {
                                text: "邮件失败不影响关机；运行中这两项不可改。"
                                font.pixelSize: root.fsPx(12)
                                color: Theme.textSecondary
                                wrapMode: Text.Wrap
                                Layout.fillWidth: true
                            }
                        }
                    }

                    // ── 随日常自动执行（周期门控流程开关，2026-12-12）─────────────
                    PeriodicFlowSwitchesCard {
                        Layout.fillWidth: true
                        visible: root.periodicFlows.length > 0
                        uiScale: root.fs
                        running: bridge.isRunning
                        flows: root.periodicFlows
                        onSwitchesChanged: (payload) => bridge.savePeriodicSwitches(payload)
                        // 「跑完关游戏」（2026-12-13）：把 flow_configs 的
                        // close_process_on_finish/close_process_on_fail 摆到界面上
                        onCloseSwitchesChanged: (payload) => bridge.savePeriodicCloseSwitches(payload)
                    }

                    // ── 定时启动 / 本轮顺序 / 工具箱（选项卡，按内容高度收缩，剩余高度给日志）──
                    HusCard {
                        Layout.fillWidth: true
                        padding: 14

                        contentItem: ColumnLayout {
                            spacing: 8

                            // 自绘下划线选项卡：HusSegmented 的指示块在本主题下是白底压白底，
                            // 选中态看不出来；文字左对齐才能跟卡片正文左边缘对齐。
                            Item {
                                id: rightTabs
                                objectName: "rightTabs"
                                Layout.fillWidth: true
                                Layout.preferredHeight: 30

                                property int currentIndex: 0
                                readonly property var labels: ["定时启动", "本轮顺序", "工具箱"]

                                Row {
                                    anchors.left: parent.left
                                    anchors.top: parent.top
                                    anchors.bottom: parent.bottom
                                    spacing: 22

                                    Repeater {
                                        model: rightTabs.labels

                                        Item {
                                            width: tabLabel.implicitWidth
                                            height: rightTabs.height

                                            HusText {
                                                id: tabLabel
                                                anchors.left: parent.left
                                                anchors.verticalCenter: parent.verticalCenter
                                                text: modelData
                                                font.pixelSize: root.fsPx(13)
                                                font.bold: rightTabs.currentIndex === index
                                                color: rightTabs.currentIndex === index ? Theme.accent : Theme.textSecondary
                                            }

                                            Rectangle {
                                                anchors.left: parent.left
                                                anchors.right: parent.right
                                                anchors.bottom: parent.bottom
                                                height: 2
                                                radius: 1
                                                color: Theme.accent
                                                visible: rightTabs.currentIndex === index
                                            }

                                            MouseArea {
                                                anchors.fill: parent
                                                cursorShape: Qt.PointingHandCursor
                                                onClicked: rightTabs.currentIndex = index
                                            }
                                        }
                                    }
                                }

                                Rectangle {
                                    anchors.left: parent.left
                                    anchors.right: parent.right
                                    anchors.bottom: parent.bottom
                                    height: 1
                                    color: Theme.hairline
                                }
                            }

                            StackLayout {
                                Layout.fillWidth: true
                                currentIndex: rightTabs.currentIndex

                                // ── Tab 0: 定时启动 ──
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 8

                                    HusText {
                                        text: "每天到点自动启动所选任务（GUI 需保持运行）。"
                                        font.pixelSize: root.fsPx(12)
                                        color: Theme.textSecondary
                                        wrapMode: Text.Wrap
                                        Layout.fillWidth: true
                                    }

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6
                                        HusSelect {
                                            id: schedTaskSelect
                                            clearEnabled: false
                                            model: ListModel { id: schedTaskModel }
                                            currentIndex: -1
                                            Layout.fillWidth: true
                                            Layout.minimumWidth: 110
                                        }
                                        HusSelect {
                                            id: schedHourSelect
                                            clearEnabled: false
                                            textRole: "label"
                                            model: ListModel { id: schedHourModel }
                                            Layout.preferredWidth: 62
                                        }
                                        HusText { text: ":"; font.pixelSize: root.fsPx(13) }
                                        HusSelect {
                                            id: schedMinSelect
                                            clearEnabled: false
                                            textRole: "label"
                                            model: ListModel { id: schedMinModel }
                                            Layout.preferredWidth: 62
                                        }
                                        HusButton {
                                            text: "添加"
                                            type: HusButton.Type_Primary
                                            onClicked: {
                                                var idx = schedTaskSelect.currentIndex
                                                if (idx < 0) {
                                                    schedErrorText.text = "请先选择要定时启动的任务"
                                                    return
                                                }
                                                var app = root.appList[idx] || {}
                                                if (!app.app_key) return
                                                var hh = root._pad2(schedHourSelect.currentIndex)
                                                var mm = root._pad2(schedMinSelect.currentIndex)
                                                var okFlag = bridge.addScheduledTask(JSON.stringify({
                                                    name: (app.display_name || app.app_key) + " @ " + hh + ":" + mm,
                                                    time: hh + ":" + mm,
                                                    apps: [{ app_key: app.app_key, script_choice: app.script_choice || null }],
                                                    enabled: true,
                                                    skip_if_done_today: schedSkipDoneCheck.checked
                                                }))
                                                if (okFlag) { schedErrorText.text = "" }
                                            }
                                        }
                                    }

                                    HusCheckBox {
                                        id: schedSkipDoneCheck
                                        text: "仅补跑今日未完成"
                                    }

                                    HusText {
                                        id: schedErrorText
                                        text: ""
                                        visible: text !== ""
                                        font.pixelSize: root.fsPx(12)
                                        color: Theme.danger
                                        wrapMode: Text.Wrap
                                        Layout.fillWidth: true
                                    }

                                    HusText {
                                        visible: root.schedTasks.length === 0
                                        text: "暂无定时任务"
                                        font.pixelSize: root.fsPx(12)
                                        color: Theme.textTertiary
                                    }

                                    ListView {
                                        id: schedList
                                        Layout.fillWidth: true
                                        // 卡片按内容收缩：列表高度跟条目数走，封顶后内部滚动
                                        Layout.preferredHeight: Math.min(200, Math.max(60, schedList.contentHeight))
                                        clip: true
                                        spacing: 6
                                        model: root.schedTasks

                                        delegate: Rectangle {
                                            width: ListView.view.width
                                            height: 52
                                            radius: 8
                                            color: Theme.bgSubtle

                                            ColumnLayout {
                                                anchors.fill: parent
                                                anchors.leftMargin: 10
                                                anchors.rightMargin: 10
                                                anchors.topMargin: 6
                                                anchors.bottomMargin: 6
                                                spacing: 2

                                                RowLayout {
                                                    Layout.fillWidth: true
                                                    spacing: 8
                                                    HusText {
                                                        text: modelData.time
                                                        font.pixelSize: Math.round(15 * root.fs)
                                                        font.bold: true
                                                        color: modelData.enabled ? Theme.text : Theme.textTertiary
                                                    }
                                                    HusText {
                                                        Layout.fillWidth: true
                                                        // name 里常带「@ HH:MM」或「HH:MM」后缀，时间已单独显示，重复一遍是噪音
                                                        text: (modelData.name || "").replace(/\s*@?\s*\d{1,2}:\d{2}$/, "")
                                                        font.pixelSize: root.fsPx(13)
                                                        color: modelData.enabled ? Theme.text : Theme.textTertiary
                                                        elide: Text.ElideRight
                                                    }
                                                }

                                                RowLayout {
                                                    Layout.fillWidth: true
                                                    spacing: 8
                                                    HusText {
                                                        visible: modelData.skip_if_done_today === true
                                                        text: "仅补跑"
                                                        font.pixelSize: root.fsPx(12)
                                                        color: Theme.success
                                                    }
                                                    HusText {
                                                        visible: modelData.last_fired_date === Qt.formatDate(new Date(), "yyyy-MM-dd")
                                                        text: "今日已触发"
                                                        font.pixelSize: root.fsPx(12)
                                                        color: Theme.success
                                                    }
                                                    Item { Layout.fillWidth: true }
                                                    HusCheckBox {
                                                        text: "启用"
                                                        checked: modelData.enabled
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
                                }

                                // ── Tab 1: 本轮顺序 ──
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 6

                                    HusEmpty {
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: 120
                                        visible: queueListModel.count === 0
                                        description: "开始运行后显示本轮任务顺序"
                                    }

                                    ListView {
                                        id: queueListView
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: Math.min(220, Math.max(60, queueListView.contentHeight))
                                        clip: true
                                        spacing: 6
                                        visible: queueListModel.count > 0

                                        model: ListModel { id: queueListModel }

                                        delegate: QueueItem {
                                            width: queueListView.width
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

                                // ── Tab 2: 工具箱 ──
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 8

                                    HusButton { text: "打开配置文件"; type: HusButton.Type_Outlined; Layout.fillWidth: true; onClicked: bridge.openConfigFile() }
                                    HusButton { text: "打开日志目录"; type: HusButton.Type_Outlined; Layout.fillWidth: true; onClicked: bridge.openLogDir() }
                                }
                            }
                        }
                    }

                    // ── Log panel ────────────────────────────────────────
                    HusCard {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        Layout.minimumHeight: 140
                        Layout.preferredHeight: 190
                        padding: 14

                        contentItem: ColumnLayout {
                            spacing: 6

                            HusText {
                                text: "运行日志"
                                font.pixelSize: root.fsPx(13)
                                font.bold: true
                            }

                            ScrollView {
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                clip: true

                                TextArea {
                                    id: logTextArea
                                    readOnly: true
                                    wrapMode: TextArea.Wrap
                                    font.family: "Consolas"
                                    font.pixelSize: root.fsPx(12)
                                    color: Theme.text
                                    background: Rectangle { color: "#ffffff" }
                                    placeholderText: "开始运行后在此输出日志"
                                    text: bridge.logText
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    // ── Email config modal dialog ────────────────────────────
    Item {
        id: emailDialogBackdrop
        anchors.fill: parent
        visible: root.emailDialogOpen
        z: 999
        // 阻止点击穿透到下层控件
        MouseArea { anchors.fill: parent; onWheel: function(w) { w.accepted = true } }

        Rectangle {
            anchors.fill: parent
            color: "#000000"
            opacity: 0.45
        }

        Rectangle {
            id: emailDialogCard
            anchors.centerIn: parent
            width: Math.min(parent.width - 48, 540)
            implicitHeight: emailDialogCol.implicitHeight + 32
            color: "#ffffff"
            radius: 12
            border.color: "#e4e4e7"
            border.width: 1

            ColumnLayout {
                id: emailDialogCol
                anchors.fill: parent
                anchors.margins: 16
                spacing: 10

                HusText {
                    text: "配置邮件账号"
                    font.pixelSize: Math.round(18 * root.fs)
                    font.bold: true
                }

                HusText {
                    text: "密码经 Windows DPAPI 加密后落盘到 app_config.json，跨用户/跨机器不可读。"
                    font.pixelSize: root.fsPx(11)
                    color: Theme.textSecondary
                    wrapMode: Text.Wrap
                    Layout.fillWidth: true
                }

                // SMTP host
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    HusText { text: "SMTP 主机"; Layout.preferredWidth: 96 }
                    HusInput {
                        id: smtpHostField
                        Layout.fillWidth: true
                        text: root.emailDraft.smtp_host || ""
                        placeholderText: "smtp.qq.com"
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    HusText { text: "端口"; Layout.preferredWidth: 96 }
                    HusInput {
                        id: smtpPortField
                        Layout.preferredWidth: 120
                        text: String(root.emailDraft.smtp_port || 465)
                    }
                    HusCheckBox {
                        id: useSslField
                        text: "SSL/TLS"
                        checked: root.emailDraft.use_ssl !== false
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    HusText { text: "发件人"; Layout.preferredWidth: 96 }
                    HusInput {
                        id: senderField
                        Layout.fillWidth: true
                        text: root.emailDraft.sender || ""
                        placeholderText: "your@qq.com"
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    HusText { text: "授权码"; Layout.preferredWidth: 96 }
                    CredentialInput {
                        id: passwordField
                        Layout.fillWidth: true
                        placeholderText: root.emailDraft.has_password
                            ? "（已留空时沿用旧授权码，重新输入则覆盖）"
                            : "SMTP 授权码（非登录密码）"
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    HusText { text: "收件人"; Layout.preferredWidth: 96 }
                    HusInput {
                        id: recipientsField
                        Layout.fillWidth: true
                        text: root.emailDraft.recipients || ""
                        placeholderText: "a@example.com, b@example.com"
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    HusText { text: "主题前缀"; Layout.preferredWidth: 96 }
                    HusInput {
                        id: subjectPrefixField
                        Layout.fillWidth: true
                        text: root.emailDraft.subject_prefix || "[GameAuto]"
                    }
                }

                HusText {
                    text: root.emailDialogStatus
                    font.pixelSize: root.fsPx(11)
                    color: root.emailDialogStatusColor
                    wrapMode: Text.Wrap
                    Layout.fillWidth: true
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Item { Layout.fillWidth: true }
                    HusButton {
                        text: "取消"
                        type: HusButton.Type_Outlined
                        onClicked: root.emailDialogOpen = false
                    }
                    HusButton {
                        text: "保存"
                        type: HusButton.Type_Primary
                        onClicked: root.submitEmailConfig()
                    }
                }
            }
        }
    }
}
