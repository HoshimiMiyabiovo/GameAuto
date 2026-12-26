import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import HuskarUI.Basic
import "."

// Ctrl+K 全局命令面板：按中文名、英文 key 或简称即时搜索页面、游戏配置与常用动作。
Item {
    id: root
    objectName: "commandPalette"

    property bool open: false
    property var navItems: []     // [{ key, label, group, iconSource, keywords }]
    property var appItems: []     // [{ app_key, display_name, script_choice, enabled, description }]
    property int selectedIndex: 0
    property string query: ""

    signal closed()
    signal navigateRequested(string viewKey)
    signal openGameConfigRequested(string appKey)
    signal runSingleRequested(string appKey, string scriptChoice)
    signal actionRequested(string actionId)

    anchors.fill: parent
    visible: open
    z: 998

    readonly property var quickActions: [
        { id: "run_all",        label: "开始完整运行",   sub: "按当前顺序执行所有已启用任务",   keywords: "kaishi yunxing run all start", icon: HusIcon.PlayCircleOutlined },
        { id: "run_pending",    label: "仅跑未完成任务", sub: "跳过今日已完成项，补跑剩余游戏", keywords: "weishang weiwangcheng pending",  icon: HusIcon.RocketOutlined },
        { id: "run_sign",       label: "一键全部签到",   sub: "米游社 / 库街区 / 塔吉多 / 森空岛", keywords: "qiandao sign all",              icon: HusIcon.CheckCircleOutlined },
        { id: "refresh_daily",  label: "刷新今日进度",   sub: "从数据库与接口同步最新完成状态", keywords: "shuaxin jindu daily refresh",    icon: HusIcon.SyncOutlined },
        { id: "stop_run",       label: "停止当前任务",   sub: "中止运行并暂停后续自动补跑",     keywords: "tingzhi stop pause",             icon: HusIcon.PauseCircleOutlined },
        { id: "open_config",    label: "打开配置文件",   sub: "用系统编辑器打开 app_config.json", keywords: "peizhi config json",           icon: HusIcon.FileTextOutlined },
        { id: "open_logs",      label: "打开日志目录",   sub: "查看 data/logs 历史日志",        keywords: "rizhi log dir folder",           icon: HusIcon.FolderOpenOutlined }
    ]

    function gameAliases(label) {
        var s = String(label || "")
        if (s.indexOf("原神") >= 0) return "ys gs genshin"
        if (s.indexOf("星穹") >= 0 || s.indexOf("崩铁") >= 0) return "sr hsr bt xingtie starrail"
        if (s.indexOf("绝区零") >= 0) return "zzz nap jql"
        if (s.indexOf("鸣潮") >= 0) return "ww wuwa mc"
        if (s.indexOf("终末地") >= 0) return "ef endfield zmd"
        if (s.indexOf("异环") >= 0) return "nte yh"
        if (s.indexOf("暖暖") >= 0) return "nikki nn"
        if (s.indexOf("白荆") >= 0) return "bj baijing"
        if (s.indexOf("蓝色星原") >= 0 || s.indexOf("星原") >= 0) return "ap azur"
        if (s.indexOf("因缘") >= 0) return "hna nexus"
        if (s.indexOf("逆水寒") >= 0) return "nshm"
        if (s.indexOf("白银之城") >= 0) return "sp silver"
        if (s.indexOf("薅羊毛") >= 0) return "wool hym"
        return ""
    }

    readonly property var filteredEntries: {
        var q = String(root.query || "").trim().toLowerCase()
        var out = []

        function pushMatch(entry, hay) {
            if (!q || hay.indexOf(q) >= 0) out.push(entry)
        }

        for (var i = 0; i < (root.navItems || []).length; i++) {
            var n = root.navItems[i]
            if (!n || !n.key) continue
            var nhay = (String(n.label || "") + " " + String(n.group || "") + " " + String(n.key || "") + " " + String(n.keywords || "")).toLowerCase()
            pushMatch({
                kind: "nav",
                badge: "页面",
                badgeTone: "info",
                title: n.label || n.key,
                sub: (n.group ? n.group + " · " : "") + "跳转至 " + (n.label || n.key),
                key: n.key,
                scriptChoice: "",
                iconSource: n.iconSource || HusIcon.RightOutlined
            }, nhay)
        }

        for (var j = 0; j < root.quickActions.length; j++) {
            var act = root.quickActions[j]
            var ahay = (act.label + " " + act.sub + " " + act.keywords).toLowerCase()
            pushMatch({
                kind: "action",
                badge: "操作",
                badgeTone: "accent",
                title: act.label,
                sub: act.sub,
                key: act.id,
                scriptChoice: "",
                iconSource: act.icon
            }, ahay)
        }

        for (var k = 0; k < (root.appItems || []).length; k++) {
            var app = root.appItems[k]
            if (!app || !app.app_key) continue
            var dn = String(app.display_name || app.app_key)
            var ghay = (dn + " " + String(app.app_key) + " " + root.gameAliases(dn) + " " + String(app.description || "")).toLowerCase()
            pushMatch({
                kind: "game_cfg",
                badge: "配置",
                badgeTone: "muted",
                title: dn,
                sub: "打开「一条龙配置」",
                key: app.app_key,
                scriptChoice: String(app.script_choice || ""),
                iconSource: HusIcon.SettingOutlined
            }, ghay)
            if (q.length >= 1) {
                pushMatch({
                    kind: "game_run",
                    badge: "单跑",
                    badgeTone: "success",
                    title: "立即运行 · " + dn,
                    sub: "单独执行该任务",
                    key: app.app_key,
                    scriptChoice: String(app.script_choice || ""),
                    iconSource: HusIcon.PlayCircleOutlined
                }, ghay)
            }
        }

        return out.slice(0, 24)
    }

    onOpenChanged: {
        if (open) {
            root.query = ""
            root.selectedIndex = 0
            searchBox.text = ""
            Qt.callLater(function() {
                searchBox.forceActiveFocus()
            })
        }
    }

    onFilteredEntriesChanged: {
        if (root.selectedIndex >= root.filteredEntries.length) {
            root.selectedIndex = Math.max(0, root.filteredEntries.length - 1)
        }
    }

    function activateEntry(entry) {
        if (!entry) return
        root.closed()
        if (entry.kind === "nav") {
            root.navigateRequested(entry.key)
        } else if (entry.kind === "game_cfg") {
            root.openGameConfigRequested(entry.key)
        } else if (entry.kind === "game_run") {
            root.runSingleRequested(entry.key, entry.scriptChoice || "")
        } else if (entry.kind === "action") {
            root.actionRequested(entry.key)
        }
    }

    // 半透明遮罩
    Rectangle {
        anchors.fill: parent
        color: "#0f172a"
        opacity: 0.32

        MouseArea {
            anchors.fill: parent
            onClicked: root.closed()
            onWheel: function(w) { w.accepted = true }
        }
    }

    readonly property int targetListHeight: root.filteredEntries.length > 0
        ? Math.min(360, root.filteredEntries.length * 46 + 12)
        : 110

    // 居中命令面板卡片
    Rectangle {
        id: panelCard
        anchors.horizontalCenter: parent.horizontalCenter
        y: Math.max(56, Math.round(parent.height * 0.14))
        width: Math.min(parent.width - 48, 600)
        height: Math.min(parent.height - y - 40, 54 + 1 + root.targetListHeight + 1 + 34)
        radius: 14
        color: Theme.bgSurface
        border.color: Theme.border
        border.width: 1
        clip: true

        // 吞掉内部点击，避免穿透关闭
        MouseArea {
            anchors.fill: parent
            acceptedButtons: Qt.AllButtons
            onWheel: function(w) { w.accepted = true }
        }

        ColumnLayout {
            anchors.fill: parent
            spacing: 0

            // 顶部搜索框
            RowLayout {
                id: headerRow
                Layout.fillWidth: true
                Layout.preferredHeight: 54
                Layout.leftMargin: 16
                Layout.rightMargin: 14
                spacing: 10

                HusIconText {
                    iconSource: HusIcon.SearchOutlined
                    iconSize: 16
                    color: Theme.textSecondary
                }

                TextInput {
                    id: searchBox
                    objectName: "commandPaletteInput"
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    verticalAlignment: TextInput.AlignVCenter
                    font.pixelSize: 14
                    font.family: "Microsoft YaHei UI"
                    color: Theme.text
                    clip: true
                    selectByMouse: true

                    onTextChanged: {
                        root.query = text
                        root.selectedIndex = 0
                    }

                    Keys.onEscapePressed: root.closed()
                    Keys.onDownPressed: {
                        if (root.filteredEntries.length > 0) {
                            root.selectedIndex = (root.selectedIndex + 1) % root.filteredEntries.length
                            resultList.positionViewAtIndex(root.selectedIndex, ListView.Contain)
                        }
                    }
                    Keys.onUpPressed: {
                        if (root.filteredEntries.length > 0) {
                            root.selectedIndex = (root.selectedIndex - 1 + root.filteredEntries.length) % root.filteredEntries.length
                            resultList.positionViewAtIndex(root.selectedIndex, ListView.Contain)
                        }
                    }
                    Keys.onReturnPressed: {
                        if (root.filteredEntries.length > 0 && root.selectedIndex >= 0 && root.selectedIndex < root.filteredEntries.length) {
                            root.activateEntry(root.filteredEntries[root.selectedIndex])
                        }
                    }
                    Keys.onEnterPressed: {
                        if (root.filteredEntries.length > 0 && root.selectedIndex >= 0 && root.selectedIndex < root.filteredEntries.length) {
                            root.activateEntry(root.filteredEntries[root.selectedIndex])
                        }
                    }

                    HusText {
                        anchors.fill: parent
                        verticalAlignment: Text.AlignVCenter
                        visible: !searchBox.text
                        text: "搜索页面、游戏配置或快捷操作（如：星铁 / 签到 / 日志）…"
                        color: Theme.textTertiary
                        font.pixelSize: 14
                    }
                }

                Rectangle {
                    implicitWidth: escText.implicitWidth + 12
                    implicitHeight: 22
                    radius: 5
                    color: Theme.bgSubtle
                    border.color: Theme.border
                    border.width: 1

                    HusText {
                        id: escText
                        anchors.centerIn: parent
                        text: "ESC"
                        font.pixelSize: 10
                        font.bold: true
                        color: Theme.textSecondary
                    }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: root.closed()
                    }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 1
                color: Theme.hairline
            }

            // 结果列表
            Item {
                id: listViewArea
                Layout.fillWidth: true
                Layout.preferredHeight: root.targetListHeight
                Layout.fillHeight: true

                ListView {
                    id: resultList
                    anchors.fill: parent
                    anchors.margins: 6
                    clip: true
                    spacing: 2
                    visible: root.filteredEntries.length > 0
                    model: root.filteredEntries

                    delegate: Rectangle {
                        required property var modelData
                        required property int index
                        width: resultList.width
                        height: 44
                        radius: 8
                        color: index === root.selectedIndex ? Theme.bgSelected : (rowMouse.containsMouse ? Theme.bgSubtle : "transparent")

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 10
                            anchors.rightMargin: 10
                            spacing: 10

                            Rectangle {
                                Layout.preferredWidth: 28
                                Layout.preferredHeight: 28
                                radius: 7
                                color: index === root.selectedIndex ? "#d1fae5" : Theme.bgSubtle

                                HusIconText {
                                    anchors.centerIn: parent
                                    iconSource: modelData.iconSource || HusIcon.RightOutlined
                                    iconSize: 14
                                    color: index === root.selectedIndex ? Theme.accentStrong : Theme.textSecondary
                                }
                            }

                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 0

                                HusText {
                                    text: modelData.title || ""
                                    font.pixelSize: 13
                                    font.bold: index === root.selectedIndex
                                    color: index === root.selectedIndex ? Theme.accentStrong : Theme.text
                                    elide: Text.ElideRight
                                    Layout.fillWidth: true
                                }

                                HusText {
                                    text: modelData.sub || ""
                                    font.pixelSize: 11
                                    color: Theme.textTertiary
                                    elide: Text.ElideRight
                                    Layout.fillWidth: true
                                }
                            }

                            StatusPill {
                                text: modelData.badge || ""
                                tone: modelData.badgeTone || "muted"
                                compact: true
                                fontSize: 10
                            }
                        }

                        MouseArea {
                            id: rowMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onEntered: root.selectedIndex = index
                            onClicked: root.activateEntry(modelData)
                        }
                    }
                }

                ColumnLayout {
                    anchors.centerIn: parent
                    visible: root.filteredEntries.length === 0
                    spacing: 4

                    HusText {
                        Layout.alignment: Qt.AlignHCenter
                        text: "没有找到匹配项"
                        font.pixelSize: 13
                        font.bold: true
                        color: Theme.textSecondary
                    }
                    HusText {
                        Layout.alignment: Qt.AlignHCenter
                        text: "试试输入页面名、游戏简称（如 ys / sr / ww）或操作词"
                        font.pixelSize: 11
                        color: Theme.textTertiary
                    }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 1
                color: Theme.hairline
            }

            // 底部键位提示
            RowLayout {
                id: footerRow
                Layout.fillWidth: true
                Layout.preferredHeight: 34
                Layout.leftMargin: 16
                Layout.rightMargin: 16
                spacing: 14

                HusText {
                    text: "↑↓ 选择   Enter 执行   ESC 关闭"
                    font.pixelSize: 11
                    color: Theme.textTertiary
                }
                Item { Layout.fillWidth: true }
                HusText {
                    text: root.filteredEntries.length + " 条结果"
                    font.pixelSize: 11
                    color: Theme.textTertiary
                }
            }
        }
    }
}
