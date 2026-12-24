import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import QtQuick.Dialogs
import HuskarUI.Basic
import "../components"

// 脚本管理：版本状态 + 托管目录一键安装/更新 + 根目录与每工具路径自定义
Item {
    id: root
    objectName: "toolManagerRoot"
    readonly property real fs: Application.window ? Application.window.fontScale : 1
    function fsPx(base) { return Math.max(11, Math.round(base * root.fs)) }

    property var tools: []
    // 当前安装任务 {tool_key, phase, received, total, message}；空 = 无任务
    property var installState: ({})
    // 独立 ok-script 工程（因缘精灵 ok-hna / 白银之城 ok-sp）GUI 启停状态：key → 状态对象
    property var moduleGuis: ({})
    // 原神 FufuLauncher.UnlockerIsland 插件状态与配置
    property var genshinUnlocker: ({})
    property bool showTips: false
    // 筛选：all / update / latest / auto / manual
    property string statusFilter: "all"

    // 统计与筛选结果（保留 root.tools 完整清单供回归与进度逻辑读取）
    readonly property var summary: {
        var total = tools.length
        var updates = 0
        var latest = 0
        var autoCount = 0
        var manualCount = 0
        for (var i = 0; i < tools.length; i++) {
            var r = tools[i]
            if (!r) continue
            if (r.status === "update" || r.has_update) updates++
            if (r.status === "latest") latest++
            if (r.downloadable) autoCount++
            else manualCount++
        }
        return {
            total: total,
            updates: updates,
            latest: latest,
            autoCount: autoCount,
            manualCount: manualCount
        }
    }

    readonly property var filteredTools: {
        var f = root.statusFilter
        if (f === "all") return tools
        var out = []
        for (var i = 0; i < tools.length; i++) {
            var r = tools[i]
            if (!r) continue
            if (f === "update" && (r.status === "update" || r.has_update)) out.push(r)
            else if (f === "latest" && r.status === "latest") out.push(r)
            else if (f === "auto" && r.downloadable) out.push(r)
            else if (f === "manual" && !r.downloadable) out.push(r)
        }
        return out
    }

    readonly property int moduleRunningCount: {
        var n = 0
        for (var k in moduleGuis) {
            if (moduleGuis[k] && moduleGuis[k].running) n++
        }
        return n
    }

    readonly property bool isCheckingUpdates: {
        return !!(bridge && bridge.scriptCheckRunning)
    }

    Component.onCompleted: loadTools()
    onVisibleChanged: if (visible) loadTools()

    Connections {
        target: bridge
        function onToolInstallChanged(json) {
            try {
                root.installState = JSON.parse(json)
            } catch(e) {
                root.installState = {}
            }
            if (root.installState && root.installState.phase === "done") {
                loadTools()
            }
        }
        function onScriptVersionsChanged(json) {
            loadTools()  // 版本检查完成后同步本地/最新版本
        }
    }

    function loadTools() {
        var json = bridge.getToolManagerData()
        try {
            root.tools = JSON.parse(json)
        } catch(e) {
            root.tools = []
        }
        refreshModuleGuis()
        loadGenshinUnlocker()
    }

    function loadGenshinUnlocker() {
        if (!bridge || !bridge.getGenshinUnlockerState) return
        try {
            root.genshinUnlocker = JSON.parse(bridge.getGenshinUnlockerState() || "{}")
        } catch(e) {
            root.genshinUnlocker = {}
        }
    }

    function saveGenshinUnlocker(patch) {
        if (!bridge || !bridge.saveGenshinUnlockerConfig) return
        var cur = root.genshinUnlocker || ({})
        var payload = {
            enabled: !!cur.enabled,
            mode: cur.mode || "external",
            dll_path: cur.dll_path || "",
            fps_unlock: cur.fps_unlock !== false,
            target_fps: Number(cur.target_fps || 120),
            power_save: !!cur.power_save,
            prevent_detection_popup: cur.prevent_detection_popup !== false,
            vsync_override: cur.vsync_override !== false,
            disable_char_fade: cur.disable_char_fade !== false,
            remove_team_anim: cur.remove_team_anim !== false,
            game_args: cur.game_args || ""
        }
        if (patch) {
            for (var k in patch) payload[k] = patch[k]
        }
        if (bridge.saveGenshinUnlockerConfig(JSON.stringify(payload))) {
            loadGenshinUnlocker()
        }
    }

    function refreshModuleGuis() {
        var map = {}
        try {
            var arr = JSON.parse(bridge.getModuleScriptGuiStates() || "[]")
            for (var i = 0; i < arr.length; i++) map[arr[i].key] = arr[i]
        } catch(e) { map = {} }
        root.moduleGuis = map
        // 启动/关闭过程中不要被中间态把开关拨回去，结束后再同步真实状态
        for (var j = 0; j < moduleGuiRepeater.count; j++) {
            var item = moduleGuiRepeater.itemAt(j)
            if (!item) continue
            var st = map[item.scriptKey] || ({})
            if (!st.busy) item.syncChecked(!!st.running)
        }
    }

    function toggleModuleGui(key, on) {
        if (!bridge.setModuleScriptGuiEnabled(key, on)) refreshModuleGuis()
    }

    function checkUpdates() {
        if (bridge && typeof bridge.checkScriptUpdates === "function") {
            bridge.checkScriptUpdates()
        }
    }

    Timer {
        id: moduleGuiTimer
        interval: 2500
        repeat: true
        running: root.visible
        onTriggered: root.refreshModuleGuis()
    }

    function statusMeta(row) {
        switch (row.status) {
            case "update":
                return {
                    text: "有更新", state: HusTag.State_Warning,
                    accent: Theme.warning, headerBg: Theme.warningSoft,
                    border: "#fde68a", textColor: Theme.warning
                }
            case "latest":
                return {
                    text: "已是最新", state: HusTag.State_Success,
                    accent: Theme.success, headerBg: Theme.successSoft,
                    border: "#bbf7d0", textColor: Theme.success
                }
            case "local_unknown":
                return {
                    text: "本地版本未知", state: HusTag.State_Default,
                    accent: Theme.info, headerBg: Theme.infoSoft,
                    border: "#bfdbfe", textColor: Theme.info
                }
            case "date_unknown":
                return {
                    text: "远端日期未知", state: HusTag.State_Default,
                    accent: Theme.info, headerBg: Theme.infoSoft,
                    border: "#bfdbfe", textColor: Theme.info
                }
            case "no_release":
                return {
                    text: "无发布版", state: HusTag.State_Default,
                    accent: Theme.borderStrong, headerBg: Theme.bgSubtle,
                    border: Theme.border, textColor: Theme.textSecondary
                }
            case "no_repo":
                return {
                    text: "仅本地版本", state: HusTag.State_Default,
                    accent: Theme.borderStrong, headerBg: Theme.bgSubtle,
                    border: Theme.border, textColor: Theme.textSecondary
                }
            case "no_path":
                return {
                    text: "未安装", state: HusTag.State_Default,
                    accent: Theme.textTertiary, headerBg: Theme.bgSubtle,
                    border: Theme.border, textColor: Theme.textSecondary
                }
        }
        return {
            text: "未知", state: HusTag.State_Default,
            accent: Theme.borderStrong, headerBg: Theme.bgSubtle,
            border: Theme.border, textColor: Theme.textSecondary
        }
    }

    function splitTitle(row) {
        var disp = String((row && row.display_name) || "").trim()
        var label = String((row && row.label) || "").trim()
        if (!disp) return { main: label || "未知脚本", sub: "" }
        if (!label || label === disp || label.indexOf(disp) >= 0) {
            return { main: label || disp, sub: "" }
        }
        return { main: disp, sub: label }
    }

    function moduleFallbackName(key) {
        if (key === "ok-hna") return "因缘精灵"
        if (key === "ok-sp") return "白银之城"
        return key
    }

    function moduleMainName(state, key) {
        if (state && state.label) return String(state.label)
        var t = String((state && state.title) || "")
        var idx = t.indexOf("（")
        if (idx > 0) return t.slice(0, idx).trim()
        return moduleFallbackName(key)
    }

    function phaseText(state) {
        switch (state.phase) {
            case "starting":    return "准备中..."
            case "downloading": return "下载中 " + fmtMB(state.received) + " / " + fmtMB(state.total)
            case "extracting":  return "解压中..."
            case "installing":  return "换血替换中..."
            case "registering": return "写入配置..."
            case "done":        return state.message || "安装完成"
            case "error":       return "失败: " + state.message
        }
        return state.message || ""
    }

    function fmtMB(bytes) {
        var n = Number(bytes || 0)
        if (n >= 1048576) return (n / 1048576).toFixed(1) + "MB"
        return Math.round(n / 1024) + "KB"
    }

    function isInstalling(toolKey) {
        return root.installState.tool_key === toolKey
               && root.installState.phase !== "idle"
               && root.installState.phase !== "done"
               && root.installState.phase !== "error"
    }

    function installBusy() {
        var p = root.installState.phase || ""
        return p !== "" && p !== "idle" && p !== "done" && p !== "error"
    }

    function filePathFromUrl(url) {
        var s = url.toString()
        if (s.startsWith("file:///")) s = s.substring(8)
        return decodeURIComponent(s)
    }

    // 轻量筛选胶囊组件（对齐 DailyView / StaminaConfigView 语法）
    component FilterPill: Rectangle {
        id: fp
        property string filterKey: "all"
        property string label: ""
        property int count: 0
        property color dotColor: "transparent"
        readonly property bool active: root.statusFilter === filterKey

        implicitWidth: fpRow.implicitWidth + 20
        implicitHeight: 30
        radius: 15
        color: active ? Theme.bgSelected : (fpArea.containsMouse ? Theme.bgHover : Theme.bgSurface)
        border.color: active ? Theme.accent : (fpArea.containsMouse ? Theme.borderStrong : Theme.border)
        border.width: 1

        Row {
            id: fpRow
            anchors.centerIn: parent
            spacing: 6

            Rectangle {
                visible: fp.dotColor !== "transparent" && fp.count > 0
                width: 6
                height: 6
                radius: 3
                anchors.verticalCenter: parent.verticalCenter
                color: fp.dotColor
            }
            HusText {
                anchors.verticalCenter: parent.verticalCenter
                text: fp.label
                font.pixelSize: root.fsPx(12)
                font.bold: fp.active
                color: fp.active ? Theme.accentStrong : Theme.text
            }
            Rectangle {
                anchors.verticalCenter: parent.verticalCenter
                implicitWidth: Math.max(18, cntText.implicitWidth + 10)
                implicitHeight: 18
                radius: 9
                color: fp.active ? "#d1fae5" : Theme.bgSubtle

                HusText {
                    id: cntText
                    anchors.centerIn: parent
                    text: String(fp.count)
                    font.pixelSize: Math.max(10, root.fsPx(10))
                    font.bold: true
                    color: fp.active ? Theme.accentStrong : Theme.textSecondary
                }
            }
        }

        MouseArea {
            id: fpArea
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: root.statusFilter = fp.filterKey
        }
    }

    // 圆角游戏图标（无图回退首字母徽标）
    component AppBadgeIcon: Rectangle {
        id: badgeIcon
        property string iconUri: ""
        property string fallbackText: "?"
        property int boxSize: 36
        property int cornerRadius: 9
        property color fallbackBg: Theme.bgSelected
        property color fallbackFg: Theme.accentStrong
        property color fallbackBorder: "#bbf7d0"

        Layout.preferredWidth: boxSize
        Layout.preferredHeight: boxSize
        implicitWidth: boxSize
        implicitHeight: boxSize
        radius: cornerRadius
        color: iconUri !== "" ? "transparent" : fallbackBg
        border.color: iconUri !== "" ? "transparent" : fallbackBorder
        border.width: iconUri !== "" ? 0 : 1

        HusText {
            anchors.centerIn: parent
            visible: badgeIcon.iconUri === ""
            text: (badgeIcon.fallbackText || "?").charAt(0)
            font.pixelSize: Math.round(badgeIcon.boxSize * 0.44)
            font.bold: true
            color: badgeIcon.fallbackFg
        }

        Image {
            anchors.fill: parent
            visible: badgeIcon.iconUri !== ""
            source: badgeIcon.iconUri
            fillMode: Image.PreserveAspectCrop
            sourceSize: Qt.size(
                Math.round(badgeIcon.boxSize * Math.max(1, Screen.devicePixelRatio)),
                Math.round(badgeIcon.boxSize * Math.max(1, Screen.devicePixelRatio))
            )
            asynchronous: true
            cache: true
            smooth: true
            mipmap: true
        }
    }

    FolderDialog {
        id: rootDirDialog
        title: "选择脚本安装根目录"
        onAccepted: {
            bridge.setToolInstallRoot(root.filePathFromUrl(selectedFolder))
            root.loadTools()
        }
    }

    FolderDialog {
        id: toolDirDialog
        property string toolKey: ""
        title: "选择该工具的安装目录"
        onAccepted: {
            bridge.setToolOverridePath(toolKey, root.filePathFromUrl(selectedFolder))
            root.loadTools()
        }
    }

    FileDialog {
        id: unlockerDllDialog
        title: "选择 FufuLauncher.UnlockerIsland.dll"
        nameFilters: ["DLL 文件 (*.dll)", "所有文件 (*)"]
        onAccepted: {
            root.saveGenshinUnlocker({ dll_path: root.filePathFromUrl(selectedFile) })
        }
    }

    ScrollView {
        anchors.fill: parent
        clip: true
        contentWidth: availableWidth

        ColumnLayout {
            width: parent.width
            spacing: 14

            // ── 顶部信息与安装根目录卡 ──
            HusCard {
                Layout.fillWidth: true
                padding: 18

                contentItem: ColumnLayout {
                    spacing: 12

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 12

                        Rectangle {
                            Layout.preferredWidth: 38
                            Layout.preferredHeight: 38
                            Layout.alignment: Qt.AlignVCenter
                            radius: 10
                            color: Theme.bgSelected
                            border.color: "#bbf7d0"
                            border.width: 1

                            HusIconText {
                                anchors.centerIn: parent
                                iconSource: HusIcon.AppstoreOutlined
                                iconSize: 19
                                color: Theme.accent
                            }
                        }

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 2

                            RowLayout {
                                spacing: 8
                                HusText {
                                    text: "脚本管理"
                                    font.pixelSize: root.fsPx(20)
                                    font.bold: true
                                    color: Theme.text
                                }
                                HusTag {
                                    visible: root.summary.updates > 0
                                    text: root.summary.updates + " 项有更新"
                                    tagState: HusTag.State_Warning
                                }
                                HusTag {
                                    visible: root.summary.total > 0 && root.summary.updates === 0
                                    text: "暂无待更新"
                                    tagState: HusTag.State_Success
                                }
                            }
                            HusText {
                                text: "集中管理脚本版本状态、托管目录一键更新，以及独立 ok-script 工程启停。"
                                font.pixelSize: root.fsPx(13)
                                color: Theme.textSecondary
                                elide: Text.ElideRight
                                Layout.fillWidth: true
                            }
                        }

                        // 折叠说明按钮
                        Rectangle {
                            implicitWidth: tipsToggleRow.implicitWidth + 18
                            implicitHeight: 32
                            radius: 8
                            color: root.showTips ? Theme.bgHover : Theme.bgSurface
                            border.color: root.showTips ? Theme.borderStrong : Theme.border
                            border.width: 1

                            Row {
                                id: tipsToggleRow
                                anchors.centerIn: parent
                                spacing: 5

                                HusText {
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: root.showTips ? "收起说明" : "说明"
                                    font.pixelSize: root.fsPx(12)
                                    color: Theme.textSecondary
                                }
                                HusIconText {
                                    anchors.verticalCenter: parent.verticalCenter
                                    iconSource: root.showTips ? HusIcon.UpOutlined : HusIcon.DownOutlined
                                    iconSize: 10
                                    color: Theme.textSecondary
                                }
                            }
                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: root.showTips = !root.showTips
                            }
                        }

                        HusButton {
                            text: root.isCheckingUpdates ? "检查中..." : "检查更新"
                            type: HusButton.Type_Outlined
                            enabled: !root.isCheckingUpdates && !root.installBusy()
                            onClicked: root.checkUpdates()
                        }
                    }

                    // 可展开说明条
                    Rectangle {
                        visible: root.showTips
                        Layout.fillWidth: true
                        implicitHeight: tipsBody.implicitHeight + 16
                        radius: 8
                        color: Theme.bgSubtle
                        border.color: Theme.border
                        border.width: 1

                        HusText {
                            id: tipsBody
                            anchors.fill: parent
                            anchors.margins: 10
                            text: "支持一键下载安装/更新的脚本：ok-ww / ok-ef / ok-nte / March7th / BetterGI；其余项目请按发布页指引手动安装。自动安装只写入托管目录，已检测到的外部安装不会被改动；脚本或游戏运行中时拒绝安装。"
                            font.pixelSize: root.fsPx(12)
                            color: Theme.textSecondary
                            wrapMode: Text.Wrap
                        }
                    }

                    // 嵌套安装根目录设置条
                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: rootDirRow.implicitHeight + 16
                        radius: 10
                        color: Theme.bgSubtle
                        border.color: Theme.hairline
                        border.width: 1

                        RowLayout {
                            id: rootDirRow
                            anchors.fill: parent
                            anchors.leftMargin: 12
                            anchors.rightMargin: 12
                            anchors.topMargin: 8
                            anchors.bottomMargin: 8
                            spacing: 10

                            HusIconText {
                                iconSource: HusIcon.FolderOutlined
                                iconSize: 15
                                color: Theme.textSecondary
                            }
                            HusText {
                                text: "安装根目录"
                                font.pixelSize: root.fsPx(13)
                                font.bold: true
                                color: Theme.text
                            }
                            HusInput {
                                Layout.fillWidth: true
                                readOnly: true
                                text: (root.tools.length > 0 ? root.tools[0].install_root : "") || "(解析失败)"
                                placeholderText: "data/script_tools"
                            }
                            HusButton {
                                text: "浏览"
                                type: HusButton.Type_Outlined
                                onClicked: rootDirDialog.open()
                            }
                            HusButton {
                                text: "恢复默认"
                                type: HusButton.Type_Outlined
                                onClicked: {
                                    bridge.setToolInstallRoot("")
                                    root.loadTools()
                                }
                            }
                        }
                    }
                }
            }

            // ── 独立 ok-script 工程（因缘精灵 ok-hna / 白银之城 ok-sp）GUI 启停 ──
            HusCard {
                Layout.fillWidth: true
                padding: 16

                contentItem: ColumnLayout {
                    spacing: 12

                    // HusCard.title 只在默认 contentItem 里渲染；自定义 contentItem 时标题要自己写
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        Rectangle {
                            Layout.preferredWidth: 26
                            Layout.preferredHeight: 26
                            radius: 7
                            color: Theme.infoSoft
                            border.color: "#bfdbfe"
                            border.width: 1

                            HusIconText {
                                anchors.centerIn: parent
                                iconSource: HusIcon.RocketOutlined
                                iconSize: 14
                                color: Theme.info
                            }
                        }
                        HusText {
                            text: "独立脚本启动"
                            font.pixelSize: root.fsPx(15)
                            font.bold: true
                            color: Theme.text
                        }
                        HusTag {
                            text: root.moduleRunningCount > 0
                                  ? (root.moduleRunningCount + " 个运行中")
                                  : "均未运行"
                            tagState: root.moduleRunningCount > 0
                                      ? HusTag.State_Success : HusTag.State_Default
                        }
                        Item { Layout.fillWidth: true }
                        HusText {
                            visible: bridge.isRunning
                            text: "一条龙运行中，暂不可操作"
                            font.pixelSize: root.fsPx(12)
                            color: Theme.warning
                        }
                    }

                    GridLayout {
                        Layout.fillWidth: true
                        columns: root.width >= 820 ? 2 : 1
                        columnSpacing: 12
                        rowSpacing: 10
                        uniformCellWidths: true

                        Repeater {
                            id: moduleGuiRepeater
                            model: ["ok-hna", "ok-sp"]

                            delegate: Rectangle {
                                id: moduleGuiRow
                                required property string modelData
                                readonly property string scriptKey: modelData
                                readonly property var state: root.moduleGuis[scriptKey] || ({})
                                readonly property bool isRunning: !!state.running
                                readonly property bool isInstalled: !!state.installed
                                readonly property bool isBusy: !!state.busy
                                property alias switchChecked: moduleGuiSwitch.checked
                                property alias switchLoading: moduleGuiSwitch.loading

                                function syncChecked(v) {
                                    moduleGuiSwitch.checked = v
                                }

                                Layout.fillWidth: true
                                implicitHeight: moduleTileLayout.implicitHeight + 24
                                radius: 10
                                color: isRunning ? Theme.successSoft : Theme.bgSubtle
                                border.color: isRunning ? "#bbf7d0" : Theme.border
                                border.width: 1

                                RowLayout {
                                    id: moduleTileLayout
                                    anchors.fill: parent
                                    anchors.margins: 12
                                    spacing: 12

                                    AppBadgeIcon {
                                        iconUri: String(moduleGuiRow.state.icon_path || "")
                                        fallbackText: root.moduleMainName(moduleGuiRow.state, moduleGuiRow.scriptKey)
                                        boxSize: 38
                                        cornerRadius: 9
                                        fallbackBg: moduleGuiRow.isRunning ? "#d1fae5" : Theme.bgSurface
                                        fallbackBorder: moduleGuiRow.isRunning ? "#86efac" : Theme.border
                                        fallbackFg: moduleGuiRow.isRunning ? Theme.accentStrong : Theme.textSecondary
                                    }

                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 3

                                        RowLayout {
                                            spacing: 6
                                            HusText {
                                                text: root.moduleMainName(moduleGuiRow.state, moduleGuiRow.scriptKey)
                                                font.pixelSize: root.fsPx(14)
                                                font.bold: true
                                                color: Theme.text
                                            }
                                            Rectangle {
                                                implicitWidth: keyLabel.implicitWidth + 10
                                                implicitHeight: 18
                                                radius: 4
                                                color: moduleGuiRow.isRunning ? "#d1fae5" : Theme.bgSurface
                                                border.color: moduleGuiRow.isRunning ? "#86efac" : Theme.border
                                                border.width: 1

                                                HusText {
                                                    id: keyLabel
                                                    anchors.centerIn: parent
                                                    text: moduleGuiRow.scriptKey
                                                    font.pixelSize: Math.max(10, root.fsPx(10))
                                                    color: moduleGuiRow.isRunning ? Theme.accentStrong : Theme.textSecondary
                                                }
                                            }
                                        }

                                        RowLayout {
                                            spacing: 6
                                            Rectangle {
                                                width: 6
                                                height: 6
                                                radius: 3
                                                color: {
                                                    if (!moduleGuiRow.isInstalled) return Theme.textTertiary
                                                    if (moduleGuiRow.isBusy) return Theme.warning
                                                    return moduleGuiRow.isRunning ? Theme.success : Theme.textTertiary
                                                }
                                            }
                                            HusText {
                                                text: {
                                                    var st = moduleGuiRow.state
                                                    if (!st.installed) return "未找到工程"
                                                    if (st.busy) return "正在处理..."
                                                    if (st.running)
                                                        return "运行中" + (st.pid ? "（PID " + st.pid + "）" : "")
                                                    return "未运行"
                                                }
                                                font.pixelSize: root.fsPx(12)
                                                color: moduleGuiRow.isRunning
                                                       ? Theme.success
                                                       : (moduleGuiRow.isBusy ? Theme.warning : Theme.textSecondary)
                                            }
                                        }

                                        HusText {
                                            visible: !!moduleGuiRow.state.root
                                            text: moduleGuiRow.state.root || ""
                                            font.pixelSize: Math.max(10, root.fsPx(11))
                                            color: Theme.textTertiary
                                            elide: Text.ElideMiddle
                                            Layout.fillWidth: true

                                            MouseArea {
                                                id: modPathHover
                                                anchors.fill: parent
                                                hoverEnabled: true
                                                acceptedButtons: Qt.NoButton
                                            }
                                            ToolTip.visible: modPathHover.containsMouse && !!moduleGuiRow.state.root
                                            ToolTip.delay: 400
                                            ToolTip.text: moduleGuiRow.state.root || ""
                                        }
                                    }

                                    HusSwitch {
                                        id: moduleGuiSwitch
                                        text: moduleGuiRow.state.running ? "已启动" : "启动"
                                        checked: false
                                        loading: !!moduleGuiRow.state.busy
                                        enabled: !!moduleGuiRow.state.installed && !bridge.isRunning && !moduleGuiRow.state.busy
                                        onClicked: root.toggleModuleGui(moduleGuiRow.scriptKey, checked)
                                    }
                                }
                            }
                        }
                    }

                    HusText {
                        text: "直接拉起工程自带 .venv 运行 start_gui.py（非管理员会请求 UAC 提权）；关闭开关即结束该脚本进程。"
                        font.pixelSize: root.fsPx(12)
                        color: Theme.textTertiary
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }
                }
            }

            // ── 原神解帧（默认 WH_GETMESSAGE Stub，可选离线内联 / 芙芙插件 DLL） ──
            HusCard {
                Layout.fillWidth: true
                padding: 16

                contentItem: ColumnLayout {
                    id: unlockerCardCol
                    readonly property string mode: root.genshinUnlocker.mode || "external"
                    readonly property bool isExternal: mode === "external"
                    readonly property bool isIslandLite: mode === "island_lite"
                    readonly property bool isFufuPlugin: mode === "fufu_plugin"
                    readonly property var ext: root.genshinUnlocker.external || ({})
                    spacing: 12

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        Rectangle {
                            Layout.preferredWidth: 26
                            Layout.preferredHeight: 26
                            radius: 7
                            color: Theme.infoSoft
                            border.color: "#bfdbfe"
                            border.width: 1

                            HusIconText {
                                anchors.centerIn: parent
                                iconSource: HusIcon.ThunderboltOutlined
                                iconSize: 14
                                color: Theme.info
                            }
                        }
                        HusText {
                            text: "原神解帧与增强"
                            font.pixelSize: root.fsPx(15)
                            font.bold: true
                            color: Theme.text
                        }
                        HusTag {
                            text: unlockerCardCol.isExternal
                                  ? (unlockerCardCol.ext.running
                                     ? "Stub 解帧运行中"
                                     : (unlockerCardCol.ext.stub_dll_found ? "WH_GETMESSAGE Stub" : "未找到 Stub DLL"))
                                  : (unlockerCardCol.isIslandLite
                                     ? (root.genshinUnlocker.island_lite_dll_found ? "离线内联 DLL 就绪" : "未编译离线 DLL")
                                     : (root.genshinUnlocker.dll_found ? "已找到 DLL" : "未找到 DLL"))
                            tagState: unlockerCardCol.isExternal
                                      ? (unlockerCardCol.ext.running
                                         ? HusTag.State_Success
                                         : (unlockerCardCol.ext.stub_dll_found ? HusTag.State_Processing : HusTag.State_Warning))
                                      : (unlockerCardCol.isIslandLite
                                         ? (root.genshinUnlocker.island_lite_dll_found ? HusTag.State_Success : HusTag.State_Warning)
                                         : (root.genshinUnlocker.dll_found ? HusTag.State_Success : HusTag.State_Warning))
                        }
                        Item { Layout.fillWidth: true }
                        HusSwitch {
                            id: unlockerEnableSwitch
                            text: root.genshinUnlocker.enabled ? "已启用" : "未启用"
                            checked: !!root.genshinUnlocker.enabled
                            onClicked: root.saveGenshinUnlocker({ enabled: checked })
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        HusText {
                            text: "模式"
                            font.pixelSize: root.fsPx(12)
                            color: Theme.textSecondary
                        }
                        HusButton {
                            text: "自研解帧（Stub）"
                            type: unlockerCardCol.isExternal ? HusButton.Type_Primary : HusButton.Type_Outlined
                            onClicked: root.saveGenshinUnlocker({ mode: "external" })
                        }
                        HusButton {
                            text: "离线内联（去加载条）"
                            type: unlockerCardCol.isIslandLite ? HusButton.Type_Primary : HusButton.Type_Outlined
                            onClicked: root.saveGenshinUnlocker({ mode: "island_lite" })
                        }
                        HusButton {
                            text: "芙芙插件 DLL（可选）"
                            type: unlockerCardCol.isFufuPlugin ? HusButton.Type_Primary : HusButton.Type_Outlined
                            onClicked: root.saveGenshinUnlocker({ mode: "fufu_plugin" })
                        }
                        Item { Layout.fillWidth: true }
                        HusButton {
                            visible: unlockerCardCol.isExternal
                            text: "启动并解帧"
                            type: HusButton.Type_Primary
                            onClicked: bridge.launchGenshinWithUnlocker()
                        }
                        HusButton {
                            visible: unlockerCardCol.isIslandLite
                            text: "注入启动原神"
                            type: HusButton.Type_Primary
                            enabled: !!root.genshinUnlocker.island_lite_dll_found
                            onClicked: bridge.launchGenshinWithUnlocker()
                        }
                        HusButton {
                            visible: unlockerCardCol.isExternal
                            text: "附加已运行"
                            type: HusButton.Type_Outlined
                            onClicked: {
                                bridge.attachGenshinFpsUnlocker()
                                root.loadGenshinUnlocker()
                            }
                        }
                        HusButton {
                            visible: unlockerCardCol.isExternal && !!unlockerCardCol.ext.running
                            text: "停止解帧"
                            type: HusButton.Type_Outlined
                            onClicked: {
                                bridge.stopGenshinFpsUnlocker()
                                root.loadGenshinUnlocker()
                            }
                        }
                    }

                    Flow {
                        Layout.fillWidth: true
                        spacing: 16

                        HusCheckBox {
                            id: unlockerFpsCheck
                            text: "解锁帧率限制"
                            checked: root.genshinUnlocker.fps_unlock !== false
                            onClicked: root.saveGenshinUnlocker({ fps_unlock: checked })
                        }
                        RowLayout {
                            spacing: 6
                            HusText {
                                text: "目标帧率"
                                font.pixelSize: root.fsPx(12)
                                color: Theme.textSecondary
                            }
                            HusInputInteger {
                                id: unlockerFpsSpin
                                from: 30
                                to: 360
                                stepSize: 10
                                suffix: " FPS"
                                value: Number(root.genshinUnlocker.target_fps || 120)
                                onValueModified: root.saveGenshinUnlocker({ target_fps: value })
                            }
                        }
                        HusCheckBox {
                            id: unlockerPowerSaveCheck
                            visible: unlockerCardCol.isExternal
                            text: "后台降帧（10 FPS）"
                            checked: !!root.genshinUnlocker.power_save
                            onClicked: root.saveGenshinUnlocker({ power_save: checked })
                        }
                        HusCheckBox {
                            id: unlockerPopupCheck
                            visible: !unlockerCardCol.isExternal
                            text: "解帧防弹窗"
                            checked: root.genshinUnlocker.prevent_detection_popup !== false
                            onClicked: root.saveGenshinUnlocker({ prevent_detection_popup: checked })
                        }
                        HusCheckBox {
                            id: unlockerVsyncCheck
                            visible: !unlockerCardCol.isExternal
                            text: "禁用垂直同步"
                            checked: root.genshinUnlocker.vsync_override !== false
                            onClicked: root.saveGenshinUnlocker({ vsync_override: checked })
                        }
                        HusCheckBox {
                            id: unlockerFadeCheck
                            visible: unlockerCardCol.isFufuPlugin
                            text: "反角色虚化"
                            checked: root.genshinUnlocker.disable_char_fade !== false
                            onClicked: root.saveGenshinUnlocker({ disable_char_fade: checked })
                        }
                        HusCheckBox {
                            id: unlockerTeamAnimCheck
                            visible: !unlockerCardCol.isExternal
                            text: "移除队伍打开加载条"
                            checked: root.genshinUnlocker.remove_team_anim !== false
                            onClicked: root.saveGenshinUnlocker({ remove_team_anim: checked })
                        }
                    }

                    HusText {
                        visible: unlockerCardCol.isExternal && (
                                     !!unlockerCardCol.ext.running || !!unlockerCardCol.ext.last_error
                                 )
                        text: {
                            var e = unlockerCardCol.ext
                            if (e.last_error) return "状态：" + e.last_error
                            return "状态：PID " + e.pid
                                   + (e.rva_hex ? " · RVA " + e.rva_hex : "")
                                   + " · 已写入 " + (e.write_count || 0) + " 次"
                                   + (e.last_written_fps ? "（当前 " + e.last_written_fps + " FPS）" : "")
                        }
                        font.pixelSize: root.fsPx(12)
                        color: unlockerCardCol.ext.last_error ? Theme.danger : Theme.success
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }

                    Rectangle {
                        visible: unlockerCardCol.isFufuPlugin
                        Layout.fillWidth: true
                        implicitHeight: unlockerDllRow.implicitHeight + 16
                        radius: 10
                        color: Theme.bgSubtle
                        border.color: Theme.hairline
                        border.width: 1

                        RowLayout {
                            id: unlockerDllRow
                            anchors.fill: parent
                            anchors.leftMargin: 12
                            anchors.rightMargin: 12
                            anchors.topMargin: 8
                            anchors.bottomMargin: 8
                            spacing: 8

                            HusText {
                                text: "插件 DLL"
                                font.pixelSize: root.fsPx(13)
                                font.bold: true
                                color: Theme.text
                            }
                            HusInput {
                                Layout.fillWidth: true
                                readOnly: true
                                text: root.genshinUnlocker.dll_path || root.genshinUnlocker.resolved_dll_path || ""
                                placeholderText: "留空自动探测本机芙芙启动器 FufuLauncher.UnlockerIsland.dll"
                            }
                            HusButton {
                                text: "浏览"
                                type: HusButton.Type_Outlined
                                onClicked: unlockerDllDialog.open()
                            }
                            HusButton {
                                text: "自动探测"
                                type: HusButton.Type_Outlined
                                onClicked: root.saveGenshinUnlocker({ dll_path: "" })
                            }
                            HusButton {
                                text: "注入启动原神"
                                type: HusButton.Type_Primary
                                enabled: !!root.genshinUnlocker.dll_found
                                onClicked: bridge.launchGenshinWithUnlocker()
                            }
                        }
                    }

                    HusText {
                        text: unlockerCardCol.isExternal
                              ? "自研 WH_GETMESSAGE Stub DLL + 共享内存解帧（参考 MIT 开源项目 34736384/genshin-fps-unlock，源码在 tools/genshin_fps_stub/fps_stub.cpp）：零联网、无鉴权、无阻塞弹窗，可绕开新版反作弊对外部 WriteProcessMemory 的拦截；支持运行中实时改帧率与失焦降帧。去队伍加载条请切到「离线内联（去加载条）」模式。"
                              : (unlockerCardCol.isIslandLite
                                 ? "自研离线 MinHook 内联 DLL（源码在 tools/genshin_island_lite/island_lite.cpp）：零联网、无 UID/封禁鉴权、无弹窗；仅挂钩 ChangeFOV（解帧+关VSync）、GetFrameCount（防弹窗钳制）与 OpenTeam（移除队伍打开加载条），强校验 7.3 CN/OS 指纹并支持 config.ini 热重载（HOME 键）。"
                                 : "复用本机芙芙启动器的 FufuLauncher.UnlockerIsland.dll，同步同目录 config.ini 中的上述配置（其余插件设置保持不变），启动 YuanShen.exe 时以挂起模式注入。")
                        font.pixelSize: root.fsPx(12)
                        color: Theme.textTertiary
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }
                }
            }

            // ── 脚本列表标题 + 状态筛选胶囊 ──
            RowLayout {
                Layout.fillWidth: true
                Layout.topMargin: 2
                spacing: 12

                RowLayout {
                    spacing: 6
                    HusText {
                        text: "脚本清单"
                        font.pixelSize: root.fsPx(15)
                        font.bold: true
                        color: Theme.text
                    }
                    HusText {
                        visible: root.summary.total > 0
                        text: "共 " + root.summary.total + " 项"
                        font.pixelSize: root.fsPx(12)
                        color: Theme.textTertiary
                    }
                }

                Item { Layout.fillWidth: true }

                Flow {
                    Layout.alignment: Qt.AlignRight
                    spacing: 8

                    FilterPill {
                        filterKey: "all"
                        label: "全部"
                        count: root.summary.total
                    }
                    FilterPill {
                        filterKey: "update"
                        label: "有更新"
                        count: root.summary.updates
                        dotColor: Theme.warning
                    }
                    FilterPill {
                        filterKey: "latest"
                        label: "已是最新"
                        count: root.summary.latest
                        dotColor: Theme.success
                    }
                    FilterPill {
                        filterKey: "auto"
                        label: "自动更新"
                        count: root.summary.autoCount
                    }
                    FilterPill {
                        filterKey: "manual"
                        label: "手动维护"
                        count: root.summary.manualCount
                    }
                }
            }

            // ── 筛选空态 ──
            HusCard {
                visible: root.tools.length > 0 && root.filteredTools.length === 0
                Layout.fillWidth: true
                padding: 24

                contentItem: ColumnLayout {
                    spacing: 10
                    Layout.fillWidth: true

                    HusEmpty {
                        Layout.alignment: Qt.AlignHCenter
                        description: "当前筛选条件下没有匹配的脚本"
                    }
                    HusButton {
                        Layout.alignment: Qt.AlignHCenter
                        text: "显示全部"
                        type: HusButton.Type_Outlined
                        onClicked: root.statusFilter = "all"
                    }
                }
            }

            // ── 工具卡片网格（宽屏 2 列，窄屏 1 列）──
            GridLayout {
                Layout.fillWidth: true
                columns: root.width >= 980 ? 2 : 1
                columnSpacing: 12
                rowSpacing: 12
                uniformCellWidths: true

                Repeater {
                    model: root.filteredTools

                    delegate: HusCard {
                        id: toolCard
                        required property var modelData
                        readonly property var meta: root.statusMeta(modelData)
                        readonly property var titleParts: root.splitTitle(modelData)
                        readonly property bool installing: root.isInstalling(modelData.tool_key)
                        readonly property bool needsAction: !!modelData.has_update || !modelData.path
                        readonly property real progress: {
                            var st = root.installState
                            if (!installing || !st.total) return 0
                            return Math.min(1.0, Number(st.received) / Number(st.total))
                        }

                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        padding: 0
                        topPadding: 0
                        bottomPadding: 0
                        leftPadding: 0
                        rightPadding: 0
                        implicitHeight: cardInner.implicitHeight + 26
                        colorBg: Theme.bgSurface
                        colorBorder: installing ? Theme.accent : (modelData.has_update ? "#fcd34d" : Theme.border)

                        contentItem: Item {
                            // 加上下左右边距，确保 HusCard 外框完整包裹底部操作行
                            implicitWidth: cardInner.implicitWidth + 30
                            implicitHeight: cardInner.implicitHeight + 26

                            // 左侧语义色条（安装中翡翠 / 有更新琥珀 / 已最新绿 / 未知蓝 / 未安装灰）
                            Rectangle {
                                width: 4
                                radius: 2
                                anchors.left: parent.left
                                anchors.top: parent.top
                                anchors.bottom: parent.bottom
                                anchors.topMargin: 12
                                anchors.bottomMargin: 12
                                color: toolCard.installing ? Theme.accent : toolCard.meta.accent
                            }

                            ColumnLayout {
                                id: cardInner
                                anchors.fill: parent
                                anchors.leftMargin: 16
                                anchors.rightMargin: 14
                                anchors.topMargin: 14
                                anchors.bottomMargin: 12
                                spacing: 10

                                // 头部：游戏图标 + 名称/脚本徽章 + 状态标签
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 10

                                    AppBadgeIcon {
                                        iconUri: String(toolCard.modelData.icon_path || "")
                                        fallbackText: toolCard.titleParts.main
                                        boxSize: 40
                                        cornerRadius: 10
                                        fallbackBg: toolCard.meta.headerBg
                                        fallbackBorder: toolCard.meta.border
                                        fallbackFg: toolCard.meta.textColor
                                    }

                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 3

                                        RowLayout {
                                            spacing: 6
                                            Layout.fillWidth: true

                                            HusText {
                                                text: toolCard.titleParts.main
                                                font.pixelSize: root.fsPx(15)
                                                font.bold: true
                                                color: Theme.text
                                                elide: Text.ElideRight
                                                Layout.maximumWidth: Math.round(210 * root.fs)
                                            }
                                            Rectangle {
                                                visible: toolCard.titleParts.sub !== ""
                                                implicitWidth: subLabelText.implicitWidth + 10
                                                implicitHeight: 19
                                                radius: 5
                                                color: Theme.bgSubtle
                                                border.color: Theme.border
                                                border.width: 1

                                                HusText {
                                                    id: subLabelText
                                                    anchors.centerIn: parent
                                                    text: toolCard.titleParts.sub
                                                    font.pixelSize: Math.max(10, root.fsPx(11))
                                                    color: Theme.textSecondary
                                                    elide: Text.ElideRight
                                                    maximumLineCount: 1
                                                }
                                            }
                                            Item { Layout.fillWidth: true }
                                        }

                                        // 辅助属性小标行：自动/手动 + 托管/外部
                                        RowLayout {
                                            spacing: 6

                                            HusText {
                                                text: toolCard.modelData.downloadable ? "支持自动更新" : "手动维护"
                                                font.pixelSize: Math.max(10, root.fsPx(11))
                                                color: toolCard.modelData.downloadable ? Theme.accentStrong : Theme.textTertiary
                                            }
                                            HusText {
                                                visible: !!toolCard.modelData.path
                                                text: "·"
                                                font.pixelSize: Math.max(10, root.fsPx(11))
                                                color: Theme.textTertiary
                                            }
                                            HusText {
                                                visible: !!toolCard.modelData.path
                                                text: toolCard.modelData.managed ? "托管目录" : "外部安装"
                                                font.pixelSize: Math.max(10, root.fsPx(11))
                                                color: Theme.textSecondary
                                            }
                                        }
                                    }

                                    HusTag {
                                        Layout.alignment: Qt.AlignTop
                                        text: {
                                            if (toolCard.installing) {
                                                return toolCard.modelData.path ? "更新中" : "安装中"
                                            }
                                            return toolCard.modelData.stale
                                                   ? (toolCard.meta.text + "（缓存）")
                                                   : toolCard.meta.text
                                        }
                                        tagState: toolCard.installing
                                                  ? HusTag.State_Processing
                                                  : toolCard.meta.state
                                    }
                                }

                                // 版本对比条
                                Rectangle {
                                    Layout.fillWidth: true
                                    implicitHeight: 32
                                    radius: 7
                                    color: toolCard.modelData.has_update ? Theme.warningSoft : Theme.bgSubtle
                                    border.color: toolCard.modelData.has_update ? "#fde68a" : Theme.hairline
                                    border.width: 1

                                    RowLayout {
                                        anchors.fill: parent
                                        anchors.leftMargin: 10
                                        anchors.rightMargin: 10
                                        spacing: 8

                                        HusText {
                                            text: "本地"
                                            font.pixelSize: root.fsPx(11)
                                            color: Theme.textTertiary
                                        }
                                        HusText {
                                            text: toolCard.modelData.local
                                                  ? ("v" + toolCard.modelData.local)
                                                  : "未知"
                                            font.pixelSize: root.fsPx(12)
                                            font.bold: !!toolCard.modelData.local
                                            color: toolCard.modelData.local ? Theme.text : Theme.textTertiary
                                        }

                                        HusText {
                                            text: "→"
                                            font.pixelSize: root.fsPx(12)
                                            color: toolCard.modelData.has_update ? Theme.warning : Theme.textTertiary
                                        }

                                        HusText {
                                            text: "最新"
                                            font.pixelSize: root.fsPx(11)
                                            color: toolCard.modelData.has_update ? Theme.warning : Theme.textTertiary
                                        }
                                        HusText {
                                            text: toolCard.modelData.latest || "—"
                                            font.pixelSize: root.fsPx(12)
                                            font.bold: !!toolCard.modelData.has_update || !!toolCard.modelData.latest
                                            color: toolCard.modelData.has_update
                                                   ? Theme.warning
                                                   : (toolCard.modelData.latest ? Theme.text : Theme.textTertiary)
                                        }

                                        Item { Layout.fillWidth: true }

                                        HusText {
                                            visible: !!toolCard.modelData.checked_at
                                            text: String(toolCard.modelData.checked_at || "").slice(5, 16).replace("T", " ")
                                            font.pixelSize: Math.max(10, root.fsPx(10))
                                            color: Theme.textTertiary
                                        }
                                    }
                                }

                                // 路径行（带悬浮完整路径提示）
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8

                                    HusIconText {
                                        iconSource: HusIcon.FolderOutlined
                                        iconSize: 13
                                        color: toolCard.modelData.path ? Theme.textTertiary : Theme.textDisabled
                                    }
                                    HusText {
                                        id: pathLabel
                                        text: toolCard.modelData.path || "尚未安装到本机"
                                        font.pixelSize: root.fsPx(12)
                                        color: toolCard.modelData.path ? Theme.textSecondary : Theme.textTertiary
                                        elide: Text.ElideMiddle
                                        Layout.fillWidth: true

                                        MouseArea {
                                            id: pathHover
                                            anchors.fill: parent
                                            hoverEnabled: true
                                            acceptedButtons: Qt.NoButton
                                        }
                                        ToolTip.visible: pathHover.containsMouse && !!toolCard.modelData.path
                                        ToolTip.delay: 400
                                        ToolTip.text: toolCard.modelData.path || ""
                                    }
                                    HusButton {
                                        visible: toolCard.modelData.tool_key !== ""
                                        text: "自定义目录"
                                        type: HusButton.Type_Outlined
                                        onClicked: {
                                            toolDirDialog.toolKey = toolCard.modelData.tool_key
                                            toolDirDialog.open()
                                        }
                                    }
                                }

                                // 安装进度条（进行中显示）
                                Rectangle {
                                    visible: toolCard.installing
                                    Layout.fillWidth: true
                                    implicitHeight: progCol.implicitHeight + 14
                                    radius: 7
                                    color: Theme.bgSelected
                                    border.color: "#bbf7d0"
                                    border.width: 1

                                    ColumnLayout {
                                        id: progCol
                                        anchors.fill: parent
                                        anchors.margins: 8
                                        spacing: 5

                                        Rectangle {
                                            Layout.fillWidth: true
                                            Layout.preferredHeight: Math.round(6 * root.fs)
                                            radius: 3
                                            color: "#d1fae5"

                                            Rectangle {
                                                width: parent.width * toolCard.progress
                                                height: parent.height
                                                radius: 3
                                                color: Theme.accent
                                            }
                                        }
                                        RowLayout {
                                            Layout.fillWidth: true
                                            HusText {
                                                text: root.phaseText(root.installState)
                                                font.pixelSize: root.fsPx(12)
                                                color: Theme.accentStrong
                                            }
                                            Item { Layout.fillWidth: true }
                                            HusText {
                                                visible: !!root.installState.total
                                                text: Math.round(toolCard.progress * 100) + "%"
                                                font.pixelSize: root.fsPx(11)
                                                font.bold: true
                                                color: Theme.accentStrong
                                            }
                                        }
                                    }
                                }

                                // 把操作栏压到卡片底部，确保同行卡片按钮齐平
                                Item { Layout.fillHeight: true }

                                Rectangle {
                                    Layout.fillWidth: true
                                    Layout.preferredHeight: 1
                                    color: Theme.hairline
                                }

                                // 底部操作行
                                RowLayout {
                                    Layout.fillWidth: true
                                    Layout.minimumHeight: 32
                                    spacing: 8

                                    HusButton {
                                        visible: !!toolCard.modelData.downloadable
                                        text: {
                                            if (toolCard.installing) return "安装中..."
                                            if (!toolCard.modelData.path) {
                                                return "下载安装" + (toolCard.modelData.latest ? " " + toolCard.modelData.latest : "")
                                            }
                                            if (toolCard.modelData.has_update) {
                                                return "更新到 " + (toolCard.modelData.latest || "最新")
                                            }
                                            return "重新安装" + (toolCard.modelData.latest ? " " + toolCard.modelData.latest : "")
                                        }
                                        // 有更新/未安装时突出主按钮，已是最新时退为描边按钮降低视觉噪音
                                        type: toolCard.needsAction ? HusButton.Type_Primary : HusButton.Type_Outlined
                                        enabled: !!toolCard.modelData.downloadable && !root.installBusy()
                                        onClicked: bridge.installTool(toolCard.modelData.tool_key)
                                    }
                                    HusButton {
                                        visible: toolCard.installing
                                        text: "取消"
                                        type: HusButton.Type_Outlined
                                        onClicked: bridge.cancelInstall(toolCard.modelData.tool_key)
                                    }
                                    HusButton {
                                        visible: toolCard.modelData.repo_url !== ""
                                        text: "打开发布页"
                                        type: HusButton.Type_Outlined
                                        onClicked: Qt.openUrlExternally(toolCard.modelData.repo_url)
                                    }
                                    Item { Layout.fillWidth: true }
                                    HusText {
                                        visible: !toolCard.modelData.downloadable && toolCard.modelData.tool_key !== ""
                                        text: "请按发布页指引手动安装"
                                        font.pixelSize: Math.max(10, root.fsPx(11))
                                        color: Theme.textTertiary
                                    }
                                }
                            }
                        }
                    }
                }
            }

            Item { Layout.preferredHeight: 6 }
        }
    }
}
