import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import QtQuick.Dialogs
import HuskarUI.Basic
import "../components"

// 首次运行 / 路径配置向导
Item {
    id: root
    objectName: "setupWizardRoot"
    readonly property real fs: Application.window ? Application.window.fontScale : 1
    function fsPx(base) { return Math.max(11, Math.round(base * root.fs)) }

    property var setupItems: []
    property var scriptVersions: []
    property int currentEditIndex: -1

    readonly property int configuredCount: {
        var n = 0
        for (var i = 0; i < setupItems.length; i++) {
            if (setupItems[i].current_value || "") n++
        }
        return n
    }

    readonly property int requiredMissingCount: {
        var n = 0
        for (var i = 0; i < setupItems.length; i++) {
            if (setupItems[i].required && !(setupItems[i].current_value || "")) n++
        }
        return n
    }

    readonly property int updateCount: {
        var n = 0
        for (var i = 0; i < scriptVersions.length; i++) {
            if (scriptVersions[i].status === "update" || scriptVersions[i].has_update) n++
        }
        return n
    }

    Component.onCompleted: {
        var json = bridge.getSetupItems()
        try {
            root.setupItems = JSON.parse(json)
        } catch (e) {
            root.setupItems = []
        }
        loadScriptVersions()
    }

    onVisibleChanged: if (visible) loadScriptVersions()

    // 后台检查（手动按钮 / 启动静默检查）完成后的推送
    Connections {
        target: bridge
        function onScriptVersionsChanged(json) {
            try {
                root.scriptVersions = JSON.parse(json)
            } catch (e) {
                root.scriptVersions = []
            }
        }
    }

    function loadScriptVersions() {
        var json = bridge.getScriptVersions()
        try {
            root.scriptVersions = JSON.parse(json)
        } catch (e) {
            root.scriptVersions = []
        }
    }

    // status → 状态 Tag 的文案与颜色（stale 时外面再追加"（缓存）"）。
    // HusTag 只有 Default/Success/Processing/Error/Warning 五种状态（无 State_Info）。
    function statusMeta(row) {
        switch (row.status) {
            case "update":        return { text: "有更新",       state: HusTag.State_Warning }
            case "latest":        return { text: "已是最新",     state: HusTag.State_Success }
            case "local_unknown": return { text: "本地版本未知", state: HusTag.State_Default }
            case "date_unknown":  return { text: "远端日期未知", state: HusTag.State_Default }
            case "no_release":    return { text: "无发布版",     state: HusTag.State_Default }
            case "no_repo":       return { text: "仅本地版本",   state: HusTag.State_Default }
            case "no_path":       return { text: "未配置路径",   state: HusTag.State_Default }
        }
        return { text: "未知", state: HusTag.State_Default }
    }

    function groupStats(groupName) {
        var done = 0, total = 0
        for (var i = 0; i < root.setupItems.length; i++) {
            if (root.setupItems[i].group === groupName) {
                total++
                if (root.setupItems[i].current_value || "") done++
            }
        }
        return { done: done, total: total }
    }

    function filePathFromUrl(url) {
        var s = url.toString()
        if (s.startsWith("file:///")) s = s.substring(8)
        return decodeURIComponent(s)
    }

    function collectAndSave() {
        var results = []
        for (var i = 0; i < pathRepeater.count; i++) {
            var item = pathRepeater.itemAt(i)
            if (!item) continue
            var data = root.setupItems[i]
            results.push({
                app_key: data.app_key,
                field: data.field,
                value: item.pathValue
            })
        }
        var ok = bridge.saveSetupPaths(JSON.stringify(results))
        if (ok) bridge.switchView("automation")
    }

    FileDialog {
        id: fileDialog
        title: "选择启动器文件"
        nameFilters: ["可执行文件 (*.exe *.bat)", "所有文件 (*)"]
        onAccepted: {
            if (root.currentEditIndex >= 0 && root.currentEditIndex < pathRepeater.count) {
                var item = pathRepeater.itemAt(root.currentEditIndex)
                if (item) {
                    item.pathValue = root.filePathFromUrl(fileDialog.selectedFile)
                    item.fileValid = bridge.checkFileExists(item.pathValue)
                }
            }
            root.currentEditIndex = -1
        }
    }

    // 目录类条目（module 脚本的工程根，如 ok-hna）：用文件夹选择器，
    // 校验也按目录走（checkPathExists(path, true)）
    FolderDialog {
        id: folderDialog
        title: "选择目录"
        onAccepted: {
            if (root.currentEditIndex >= 0 && root.currentEditIndex < pathRepeater.count) {
                var item = pathRepeater.itemAt(root.currentEditIndex)
                if (item) {
                    item.pathValue = root.filePathFromUrl(folderDialog.selectedFolder)
                    item.fileValid = bridge.checkPathExists(item.pathValue, true)
                }
            }
            root.currentEditIndex = -1
        }
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 12

        ScrollView {
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            contentWidth: availableWidth

            ColumnLayout {
                width: parent.width
                spacing: 14

                // ── 顶部向导卡片 ──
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
                                    iconSource: HusIcon.FolderOpenOutlined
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
                                        text: "路径配置向导"
                                        font.pixelSize: root.fsPx(20)
                                        font.bold: true
                                        color: Theme.text
                                    }
                                    HusTag {
                                        text: "已配置 " + root.configuredCount + " / " + root.setupItems.length
                                        tagState: root.configuredCount >= root.setupItems.length
                                                  ? HusTag.State_Success : HusTag.State_Warning
                                    }
                                    HusTag {
                                        visible: root.requiredMissingCount > 0
                                        text: "必填缺 " + root.requiredMissingCount + " 项"
                                        tagState: HusTag.State_Error
                                    }
                                }
                                HusText {
                                    text: "配置各游戏启动器及独立/月度流程的程序路径；带脚本名的行选该脚本启动器，其余选官方启动器或游戏本体。标红点为必填，其余可留空。"
                                    font.pixelSize: root.fsPx(12)
                                    color: Theme.textSecondary
                                    wrapMode: Text.Wrap
                                    Layout.fillWidth: true
                                }
                            }
                        }

                        // 配置完成度进度条
                        Rectangle {
                            Layout.fillWidth: true
                            Layout.preferredHeight: 6
                            radius: 3
                            color: Theme.hairline

                            Rectangle {
                                width: parent.width * (root.setupItems.length > 0
                                       ? root.configuredCount / root.setupItems.length : 0)
                                height: parent.height
                                radius: 3
                                color: root.requiredMissingCount > 0 ? Theme.warning : Theme.accent
                            }
                        }
                    }
                }

                // ── 工具路径列表 ──
                HusCard {
                    Layout.fillWidth: true
                    padding: 16

                    contentItem: ColumnLayout {
                        spacing: 8
                        Layout.fillWidth: true

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 10

                            Rectangle {
                                Layout.preferredWidth: 30
                                Layout.preferredHeight: 30
                                radius: 8
                                color: Theme.bgSubtle
                                border.color: Theme.border
                                border.width: 1

                                HusIconText {
                                    anchors.centerIn: parent
                                    iconSource: HusIcon.SettingOutlined
                                    iconSize: 15
                                    color: Theme.accent
                                }
                            }

                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 1
                                HusText {
                                    text: "工具与程序路径"
                                    font.pixelSize: root.fsPx(15)
                                    font.bold: true
                                    color: Theme.text
                                }
                                HusText {
                                    text: "输入框右侧绿色勾表示路径存在，红色叉表示路径无效"
                                    font.pixelSize: root.fsPx(11)
                                    color: Theme.textSecondary
                                }
                            }
                        }

                        Rectangle {
                            Layout.fillWidth: true
                            Layout.preferredHeight: 1
                            color: Theme.hairline
                        }

                        Repeater {
                            id: pathRepeater
                            model: root.setupItems

                            delegate: ColumnLayout {
                                id: pathItem
                                Layout.fillWidth: true
                                spacing: 6

                                property string pathValue: modelData.current_value || ""
                                // want_dir = 目录类条目（module 脚本工程根）：按目录校验 + 文件夹选择器
                                property bool wantDir: modelData.want_dir === true
                                property bool fileValid: pathValue !== ""
                                                        && bridge.checkPathExists(pathValue, wantDir)
                                readonly property bool isGroupStart: index === 0 || root.setupItems[index - 1].group !== modelData.group

                                // 分组标题条：本行 group 与上一行不同时显示
                                Rectangle {
                                    visible: pathItem.isGroupStart
                                    Layout.fillWidth: true
                                    Layout.topMargin: index === 0 ? 2 : 10
                                    Layout.preferredHeight: 30
                                    radius: 7
                                    color: Theme.bgSubtle

                                    RowLayout {
                                        anchors.fill: parent
                                        anchors.leftMargin: 10
                                        anchors.rightMargin: 10
                                        spacing: 8

                                        Rectangle {
                                            width: 3
                                            height: 14
                                            radius: 2
                                            color: Theme.accent
                                        }
                                        HusText {
                                            text: modelData.group || "其它"
                                            font.pixelSize: root.fsPx(13)
                                            font.bold: true
                                            color: Theme.text
                                        }
                                        Item { Layout.fillWidth: true }
                                        HusText {
                                            readonly property var st: root.groupStats(modelData.group)
                                            text: st.done + " / " + st.total + " 已配置"
                                            font.pixelSize: root.fsPx(11)
                                            font.bold: true
                                            color: st.done >= st.total ? Theme.success : Theme.textSecondary
                                        }
                                    }
                                }

                                RowLayout {
                                    Layout.fillWidth: true
                                    Layout.leftMargin: 4
                                    Layout.rightMargin: 4
                                    spacing: 8

                                    RowLayout {
                                        Layout.preferredWidth: Math.round(255 * root.fs)
                                        Layout.maximumWidth: Math.round(270 * root.fs)
                                        spacing: 6

                                        Rectangle {
                                            visible: !!modelData.required
                                            width: 6
                                            height: 6
                                            radius: 3
                                            color: Theme.danger
                                        }
                                        HusText {
                                            text: {
                                                var disp = modelData.display_name || ""
                                                var label = modelData.label || ""
                                                if (!label) return disp
                                                if (!disp || label.indexOf(disp) >= 0) return label
                                                return disp + " · " + label
                                            }
                                            font.pixelSize: root.fsPx(13)
                                            color: Theme.text
                                            elide: Text.ElideRight
                                            Layout.fillWidth: true
                                        }
                                    }

                                    HusInput {
                                        Layout.fillWidth: true
                                        text: pathItem.pathValue
                                        placeholderText: pathItem.wantDir
                                                         ? "点击右侧浏览按钮选择目录..."
                                                         : "点击右侧浏览按钮选择文件..."
                                        onTextEdited: {
                                            pathItem.pathValue = text
                                            pathItem.fileValid = bridge.checkPathExists(text, pathItem.wantDir)
                                        }
                                    }

                                    HusButton {
                                        text: "浏览"
                                        type: HusButton.Type_Outlined
                                        onClicked: {
                                            root.currentEditIndex = index
                                            if (pathItem.wantDir) folderDialog.open()
                                            else fileDialog.open()
                                        }
                                    }

                                    Rectangle {
                                        Layout.preferredWidth: 26
                                        Layout.preferredHeight: 26
                                        radius: 13
                                        color: pathItem.fileValid ? Theme.successSoft
                                               : (pathItem.pathValue !== "" ? Theme.dangerSoft : "transparent")

                                        HusIconText {
                                            anchors.centerIn: parent
                                            visible: pathItem.fileValid || pathItem.pathValue !== ""
                                            iconSource: pathItem.fileValid
                                                        ? HusIcon.CheckCircleOutlined
                                                        : HusIcon.CloseCircleOutlined
                                            iconSize: 15
                                            color: pathItem.fileValid ? Theme.success : Theme.danger
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                // ── 脚本版本 / 更新检查 ──
                HusCard {
                    Layout.fillWidth: true
                    padding: 16

                    contentItem: ColumnLayout {
                        spacing: 10
                        Layout.fillWidth: true

                        RowLayout {
                            spacing: 10
                            Layout.fillWidth: true

                            Rectangle {
                                Layout.preferredWidth: 30
                                Layout.preferredHeight: 30
                                radius: 8
                                color: Theme.infoSoft
                                border.color: "#bfdbfe"
                                border.width: 1

                                HusIconText {
                                    anchors.centerIn: parent
                                    iconSource: HusIcon.CloudSyncOutlined
                                    iconSize: 15
                                    color: Theme.info
                                }
                            }

                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 1
                                RowLayout {
                                    spacing: 8
                                    HusText {
                                        text: "脚本版本 / 更新"
                                        font.pixelSize: root.fsPx(15)
                                        font.bold: true
                                        color: Theme.text
                                    }
                                    HusTag {
                                        visible: root.updateCount > 0
                                        text: root.updateCount + " 个有更新"
                                        tagState: HusTag.State_Warning
                                    }
                                }
                                HusText {
                                    text: "对照 GitHub 最新 Release 检测第三方脚本是否落后（每 24 小时自动检查，也可手动刷新）。"
                                    font.pixelSize: root.fsPx(11)
                                    color: Theme.textSecondary
                                    elide: Text.ElideRight
                                    Layout.fillWidth: true
                                }
                            }

                            HusButton {
                                text: bridge.scriptCheckRunning ? "检查中..." : "检查更新"
                                type: HusButton.Type_Outlined
                                enabled: !bridge.scriptCheckRunning
                                onClicked: bridge.checkScriptUpdates()
                            }
                        }

                        Rectangle {
                            Layout.fillWidth: true
                            Layout.preferredHeight: 1
                            color: Theme.hairline
                        }

                        HusText {
                            visible: root.scriptVersions.length === 0
                            text: bridge.scriptCheckRunning ? "正在检查..." : "未获取到脚本信息"
                            font.pixelSize: root.fsPx(12)
                            color: Theme.textTertiary
                        }

                        Repeater {
                            model: root.scriptVersions

                            delegate: Rectangle {
                                id: verRow
                                required property var modelData
                                readonly property var meta: root.statusMeta(modelData)

                                Layout.fillWidth: true
                                Layout.preferredHeight: verInner.implicitHeight + 14
                                radius: 8
                                color: verRow.modelData.has_update ? Theme.warningSoft : Theme.bgSubtle
                                border.color: verRow.modelData.has_update ? "#fde68a" : Theme.hairline
                                border.width: 1

                                RowLayout {
                                    id: verInner
                                    anchors.left: parent.left
                                    anchors.right: parent.right
                                    anchors.verticalCenter: parent.verticalCenter
                                    anchors.leftMargin: 12
                                    anchors.rightMargin: 10
                                    spacing: 10

                                    HusText {
                                        text: {
                                            var disp = verRow.modelData.display_name || ""
                                            var label = verRow.modelData.label || ""
                                            if (!label) return disp
                                            if (!disp || label.indexOf(disp) >= 0) return label
                                            return disp + " · " + label
                                        }
                                        font.pixelSize: root.fsPx(13)
                                        font.bold: true
                                        color: Theme.text
                                        Layout.preferredWidth: Math.round(230 * root.fs)
                                        elide: Text.ElideRight
                                    }
                                    HusText {
                                        text: verRow.modelData.local ? ("本地 v" + verRow.modelData.local) : "本地版本未知"
                                        font.family: verRow.modelData.local ? "Consolas" : ""
                                        font.pixelSize: root.fsPx(12)
                                        color: verRow.modelData.local ? Theme.textSecondary : Theme.textTertiary
                                        Layout.preferredWidth: Math.round(140 * root.fs)
                                        elide: Text.ElideRight
                                    }
                                    HusText {
                                        text: verRow.modelData.latest ? ("最新 " + verRow.modelData.latest) : "—"
                                        font.family: verRow.modelData.latest ? "Consolas" : ""
                                        font.pixelSize: root.fsPx(12)
                                        font.bold: !!verRow.modelData.has_update
                                        color: verRow.modelData.has_update ? Theme.warning : Theme.textSecondary
                                        Layout.preferredWidth: Math.round(120 * root.fs)
                                        elide: Text.ElideRight
                                    }
                                    HusTag {
                                        text: verRow.modelData.stale ? (verRow.meta.text + "（缓存）") : verRow.meta.text
                                        tagState: verRow.meta.state
                                    }
                                    Item { Layout.fillWidth: true }
                                    HusText {
                                        id: installHint
                                        visible: false
                                        text: "安装中，见「脚本管理」页"
                                        font.pixelSize: root.fsPx(11)
                                        color: Theme.accentStrong
                                    }
                                    HusButton {
                                        visible: verRow.modelData.downloadable === true && (verRow.modelData.path || "") === ""
                                        text: "一键安装"
                                        type: HusButton.Type_Primary
                                        onClicked: {
                                            bridge.installTool(verRow.modelData.tool_key)
                                            installHint.visible = true
                                        }
                                    }
                                    HusButton {
                                        visible: (verRow.modelData.repo_url || "") !== ""
                                        text: "发布页"
                                        type: HusButton.Type_Outlined
                                        onClicked: Qt.openUrlExternally(verRow.modelData.repo_url)
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        // ── 底部固定操作栏 ──
        HusCard {
            Layout.fillWidth: true
            padding: 12

            contentItem: RowLayout {
                spacing: 12

                HusText {
                    text: "已配置 " + root.configuredCount + " / " + root.setupItems.length + " 项"
                          + (root.requiredMissingCount > 0 ? ("（缺 " + root.requiredMissingCount + " 个必填）") : "")
                    font.pixelSize: root.fsPx(12)
                    color: root.requiredMissingCount > 0 ? Theme.warning : Theme.textSecondary
                    Layout.fillWidth: true
                }

                HusButton {
                    text: "跳过（稍后配置）"
                    type: HusButton.Type_Outlined
                    onClicked: bridge.skipSetup()
                }
                HusButton {
                    text: "保存并继续"
                    type: HusButton.Type_Primary
                    onClicked: root.collectAndSave()
                }
            }
        }
    }
}
