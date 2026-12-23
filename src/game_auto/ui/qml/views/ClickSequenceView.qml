import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import HuskarUI.Basic
import "../components"

// 固定点击序列：录制 / 回放 / 步骤时间轴
Item {
    id: root
    readonly property real fs: Application.window ? Application.window.fontScale : 1
    function fsPx(base) { return Math.max(11, Math.round(base * root.fs)) }

    property var sequences: []
    property var detail: ({})
    property var events: []
    property string selectedName: ""
    property int selectedStep: -1
    property string lastClick: ""
    property int loopCount: 1

    // 录制窗口行为偏好（从 app_config.json 的 click_seq_record 段读取）
    property bool prefMinimizeSelf: true
    property bool prefPinTarget: false

    // 目标窗口：下拉里选中的那一个（hwnd 为 0 表示不限窗口）
    property int selHwnd: 0
    property string selTitle: ""
    property string selDesc: ""

    ListModel { id: winModel }

    Component.onCompleted: {
        bridge.refreshClickSequences()
        bridge.refreshWindowList()
        try {
            var prefs = JSON.parse(bridge.getRecordWindowPrefs() || "{}")
            root.prefMinimizeSelf = prefs.minimize_self !== false
            root.prefPinTarget = prefs.pin_target === true
        } catch (e) {
            root.prefMinimizeSelf = true
            root.prefPinTarget = false
        }
    }

    property double _lastRefreshTs: 0
    onVisibleChanged: {
        if (visible && Date.now() - _lastRefreshTs > 30000) {
            _lastRefreshTs = Date.now()
            bridge.refreshClickSequences()
            bridge.refreshWindowList()
        }
    }

    // 重建窗口下拉；刷新后尽量保住原来的选择（先按句柄、再按标题）
    function reloadWindows(jsonStr) {
        var keepHwnd = root.selHwnd
        var keepTitle = root.selTitle
        winModel.clear()
        winModel.append({
            "label": "无 — 记录全屏所有点击",
            "hwnd": 0, "title": "", "desc": "不限制窗口，按屏幕绝对坐标记录"
        })
        var arr = []
        try { arr = JSON.parse(jsonStr || "[]") } catch (e) { arr = [] }
        for (var i = 0; i < arr.length; i++) {
            var w = arr[i]
            var lab = w.title + "  [" + w.width + "×" + w.height + "]"
            if (w.exe) lab += " · " + w.exe
            if (w.minimized) lab += " · 最小化"
            if (w.foreground) lab = "[前台] " + lab
            var d = "位置 (" + w.rect[0] + ", " + w.rect[1] + ") · "
                    + w.width + "×" + w.height
                    + (w.exe ? (" · " + w.exe) : "")
                    + (w.minimized ? " · 已最小化" : "")
            winModel.append({
                "label": lab, "hwnd": w.hwnd, "title": w.title, "desc": d
            })
        }
        var idx = 0
        for (var j = 1; j < winModel.count; j++) {
            var it = winModel.get(j)
            if (keepHwnd && it.hwnd === keepHwnd) { idx = j; break }
            if (!keepHwnd && keepTitle !== "" && it.title === keepTitle) { idx = j; break }
        }
        winSelect.currentIndex = idx
        root.applyWindow(idx)
    }

    function applyWindow(idx) {
        var it = winModel.get(idx)
        if (!it) return
        root.selHwnd = Number(it.hwnd || 0)
        root.selTitle = it.title || ""
        root.selDesc = it.desc || ""
    }

    function windowStatusText() {
        if (root.selHwnd === 0) return "不限窗口：记录屏幕上的所有点击（绝对坐标）"
        return "已选：" + root.selTitle + (root.selDesc ? ("\n" + root.selDesc) : "")
               + "\n只录该窗口内的点击，并记录窗口相对坐标（窗口移动也能回放）"
    }

    // 受保护缺失与删除确认状态
    property bool hasMissingProtected: false
    property string pendingDeleteName: ""
    property bool deleteConfirmOpen: false

    Connections {
        target: bridge
        function onWindowListChanged(jsonStr) {
            root.reloadWindows(jsonStr)
        }
        function onClickSeqListChanged(jsonStr) {
            try { root.sequences = JSON.parse(jsonStr || "[]") } catch (e) { root.sequences = [] }
            var miss = false
            for (var i = 0; i < root.sequences.length; i++) {
                if (root.sequences[i].missing === true) { miss = true; break }
            }
            root.hasMissingProtected = miss
        }
        function onClickSeqDetailChanged(jsonStr) {
            try { root.detail = JSON.parse(jsonStr || "{}") } catch (e) { root.detail = ({}) }
            root.events = root.detail.events || []
            root.selectedName = root.detail.name || ""
            root.selectedStep = -1
        }
        function onClickSeqLastChanged(jsonStr) {
            root.lastClick = jsonStr || ""
        }
    }

    // 连线宽度 ∝ 等待时长（1s ≈ 6px，夹在 [14, 120]）
    function gapWidth(gap) {
        return Math.max(14, Math.min(120, Number(gap || 0) * 6))
    }

    function relText(rx, ry) {
        return (rx === null || rx === undefined) ? "无" : ("(" + rx + ", " + ry + ")")
    }

    function btnText(b) {
        if (b === "right") return "右键"
        if (b === "key") return "键盘"
        if (b === "mark") return "标记"
        return "左键"
    }

    function lastClickText() {
        if (!root.lastClick || root.lastClick === "") return "尚无记录"
        try {
            var o = JSON.parse(root.lastClick)
            var gapText = (o.index === 1) ? "首步" : ("距上步 " + Number(o.gap || 0).toFixed(1) + "s")
            return "第 " + o.index + " 步 · 绝对 (" + o.x + ", " + o.y + ")\n"
                   + "相对 " + root.relText(o.rel_x, o.rel_y) + " · "
                   + root.btnText(o.button) + " · " + gapText
        } catch (e) {
            return "尚无记录"
        }
    }

    function stepDetailText() {
        if (root.selectedStep < 0 || root.selectedStep >= root.events.length)
            return "点击上方节点查看步骤详情"
        var e = root.events[root.selectedStep]
        return "第 " + e.index + " 步 · 绝对 (" + e.x + ", " + e.y + ") · 相对 "
               + root.relText(e.rel_x, e.rel_y) + " · " + root.btnText(e.button)
               + " · 距上步 " + Number(e.gap_before || 0).toFixed(1) + "s"
               + (e.ts ? (" · " + e.ts) : "")
    }

    ScrollView {
        anchors.fill: parent
        clip: true
        contentWidth: availableWidth

        ColumnLayout {
            width: parent.width
            spacing: 14

            // ── 顶部页头 ──
            HusCard {
                Layout.fillWidth: true
                padding: 16

                contentItem: RowLayout {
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
                            iconSource: HusIcon.VideoCameraOutlined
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
                                text: "点击录制"
                                font.pixelSize: root.fsPx(20)
                                font.bold: true
                                color: Theme.text
                            }
                            HusTag {
                                text: bridge.clickSeqRecording ? "录制中"
                                     : (bridge.clickSeqPlaying ? "回放中" : "空闲")
                                tagState: bridge.clickSeqRecording ? HusTag.State_Error
                                        : (bridge.clickSeqPlaying ? HusTag.State_Processing : HusTag.State_Default)
                            }
                            HusTag {
                                text: root.sequences.length + " 条序列"
                                tagState: HusTag.State_Default
                            }
                        }
                        HusText {
                            text: "录制固定点击/按键序列并按原始间隔回放；小键盘 0 停止录制，小键盘 + 打标记，鼠标甩至屏幕角落可紧急停止回放。"
                            font.pixelSize: root.fsPx(12)
                            color: Theme.textSecondary
                            elide: Text.ElideRight
                            Layout.fillWidth: true
                        }
                    }
                }
            }

            // ── 双栏主体：左录制控制 / 右序列与时间轴 ──
            RowLayout {
                Layout.fillWidth: true
                spacing: 14

                // ══════════ 左：录制控制 ══════════
                ColumnLayout {
                    Layout.preferredWidth: 332
                    Layout.alignment: Qt.AlignTop
                    spacing: 12

                    HusCard {
                        Layout.fillWidth: true
                        padding: 16

                        contentItem: ColumnLayout {
                            spacing: 10

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 10

                                Rectangle {
                                    Layout.preferredWidth: 28
                                    Layout.preferredHeight: 28
                                    radius: 7
                                    color: bridge.clickSeqRecording ? Theme.dangerSoft : Theme.bgSubtle
                                    border.color: bridge.clickSeqRecording ? "#fecaca" : Theme.border
                                    border.width: 1

                                    HusIconText {
                                        anchors.centerIn: parent
                                        iconSource: HusIcon.AimOutlined
                                        iconSize: 14
                                        color: bridge.clickSeqRecording ? Theme.danger : Theme.accent
                                    }
                                }
                                HusText {
                                    text: "录制控制"
                                    font.pixelSize: root.fsPx(15)
                                    font.bold: true
                                    color: Theme.text
                                    Layout.fillWidth: true
                                }
                                HusText {
                                    text: "已记 " + bridge.clickSeqCount + " 次"
                                    font.family: "Consolas"
                                    font.pixelSize: root.fsPx(12)
                                    font.bold: true
                                    color: bridge.clickSeqRecording ? Theme.danger : Theme.textSecondary
                                }
                            }

                            Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.hairline }

                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 5
                                HusText {
                                    text: "序列名称"
                                    font.pixelSize: root.fsPx(12)
                                    font.bold: true
                                    color: Theme.textSecondary
                                }
                                HusInput {
                                    id: seqNameInput
                                    Layout.fillWidth: true
                                    placeholderText: "例如：日常签到-甲板"
                                }
                            }

                            // 受保护序列提示
                            Rectangle {
                                visible: ["白荆回廊-日常", "白荆回廊-验证"].indexOf(seqNameInput.text.trim()) !== -1
                                Layout.fillWidth: true
                                Layout.preferredHeight: warnText.implicitHeight + 12
                                radius: 7
                                color: Theme.warningSoft
                                border.color: "#fde68a"
                                border.width: 1

                                HusText {
                                    id: warnText
                                    anchors.left: parent.left
                                    anchors.right: parent.right
                                    anchors.verticalCenter: parent.verticalCenter
                                    anchors.margins: 8
                                    text: "该名称为一条龙内置序列，录制完成将覆盖原文件；删除已被防误删保护。"
                                    font.pixelSize: root.fsPx(11)
                                    color: Theme.warning
                                    wrapMode: Text.Wrap
                                }
                            }

                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 5
                                HusText {
                                    text: "目标窗口"
                                    font.pixelSize: root.fsPx(12)
                                    font.bold: true
                                    color: Theme.textSecondary
                                }
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 6

                                    HusSelect {
                                        id: winSelect
                                        Layout.fillWidth: true
                                        clearEnabled: false
                                        model: winModel
                                        currentIndex: 0
                                        enabled: !bridge.clickSeqRecording
                                        onActivated: root.applyWindow(currentIndex)
                                    }
                                    HusButton {
                                        text: "刷新"
                                        type: HusButton.Type_Outlined
                                        Layout.preferredWidth: 58
                                        enabled: !bridge.clickSeqRecording
                                        onClicked: bridge.refreshWindowList()
                                    }
                                }
                            }

                            Rectangle {
                                Layout.fillWidth: true
                                Layout.preferredHeight: winDescText.implicitHeight + 16
                                radius: 8
                                color: root.selHwnd === 0 ? Theme.bgSubtle : Theme.infoSoft
                                border.color: root.selHwnd === 0 ? Theme.hairline : "#bfdbfe"
                                border.width: 1

                                HusText {
                                    id: winDescText
                                    anchors.left: parent.left
                                    anchors.right: parent.right
                                    anchors.verticalCenter: parent.verticalCenter
                                    anchors.margins: 9
                                    text: root.windowStatusText()
                                    font.pixelSize: root.fsPx(11)
                                    color: root.selHwnd === 0 ? Theme.textSecondary : Theme.info
                                    wrapMode: Text.Wrap
                                }
                            }

                            HusButton {
                                visible: root.selHwnd !== 0
                                text: "把该窗口置前"
                                type: HusButton.Type_Outlined
                                Layout.fillWidth: true
                                enabled: !bridge.clickSeqRecording
                                onClicked: bridge.focusWindow(root.selHwnd)
                            }

                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 4

                                HusCheckBox {
                                    text: "录制时最小化本窗口"
                                    checked: root.prefMinimizeSelf
                                    enabled: !bridge.clickSeqRecording
                                    onClicked: {
                                        root.prefMinimizeSelf = checked
                                        bridge.saveRecordWindowPref("minimize_self", checked)
                                    }
                                }
                                HusCheckBox {
                                    text: "录制时置顶目标窗口（会挡住其他窗口）"
                                    checked: root.prefPinTarget
                                    enabled: !bridge.clickSeqRecording
                                    onClicked: {
                                        root.prefPinTarget = checked
                                        bridge.saveRecordWindowPref("pin_target", checked)
                                    }
                                }
                            }

                            HusButton {
                                Layout.fillWidth: true
                                text: bridge.clickSeqRecording ? "停止录制 (小键盘0)" : "开始录制"
                                type: bridge.clickSeqRecording ? HusButton.Type_Outlined : HusButton.Type_Primary
                                enabled: !bridge.clickSeqPlaying
                                onClicked: {
                                    if (bridge.clickSeqRecording)
                                        bridge.stopClickRecording()
                                    else
                                        bridge.startClickRecording(
                                            seqNameInput.text, root.selTitle, root.selHwnd)
                                }
                            }

                            Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.hairline }

                            // 最近一次点击信息块
                            Rectangle {
                                Layout.fillWidth: true
                                Layout.preferredHeight: lastCol.implicitHeight + 16
                                radius: 8
                                color: Theme.bgSubtle
                                border.color: Theme.hairline
                                border.width: 1

                                ColumnLayout {
                                    id: lastCol
                                    anchors.left: parent.left
                                    anchors.right: parent.right
                                    anchors.verticalCenter: parent.verticalCenter
                                    anchors.margins: 10
                                    spacing: 4

                                    RowLayout {
                                        spacing: 6
                                        Rectangle {
                                            width: 7
                                            height: 7
                                            radius: 4
                                            color: bridge.clickSeqRecording ? Theme.danger : Theme.borderStrong
                                        }
                                        HusText {
                                            text: "最近一次点击"
                                            font.pixelSize: root.fsPx(11)
                                            font.bold: true
                                            color: Theme.textSecondary
                                        }
                                    }
                                    HusText {
                                        Layout.fillWidth: true
                                        text: root.lastClickText()
                                        font.family: root.lastClick === "" ? "" : "Consolas"
                                        font.pixelSize: root.fsPx(12)
                                        color: root.lastClick === "" ? Theme.textTertiary : Theme.text
                                        wrapMode: Text.Wrap
                                        lineHeight: 1.4
                                    }
                                }
                            }
                        }
                    }
                }

                // ══════════ 右：序列列表 + 时间轴 ══════════
                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.alignment: Qt.AlignTop
                    spacing: 12

                    HusCard {
                        Layout.fillWidth: true
                        padding: 16

                        contentItem: ColumnLayout {
                            spacing: 10

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 10

                                Rectangle {
                                    Layout.preferredWidth: 28
                                    Layout.preferredHeight: 28
                                    radius: 7
                                    color: Theme.bgSubtle
                                    border.color: Theme.border
                                    border.width: 1

                                    HusIconText {
                                        anchors.centerIn: parent
                                        iconSource: HusIcon.UnorderedListOutlined
                                        iconSize: 14
                                        color: Theme.accent
                                    }
                                }
                                HusText {
                                    text: "序列列表"
                                    font.pixelSize: root.fsPx(15)
                                    font.bold: true
                                    color: Theme.text
                                    Layout.fillWidth: true
                                }
                                HusButton {
                                    text: "刷新"
                                    type: HusButton.Type_Outlined
                                    onClicked: bridge.refreshClickSequences()
                                }
                            }

                            // 受保护缺失提示 + 恢复按钮
                            Rectangle {
                                visible: root.hasMissingProtected
                                Layout.fillWidth: true
                                Layout.preferredHeight: 44
                                radius: 8
                                color: Theme.warningSoft
                                border.color: "#fde68a"
                                border.width: 1

                                RowLayout {
                                    anchors.fill: parent
                                    anchors.leftMargin: 12
                                    anchors.rightMargin: 10
                                    spacing: 8
                                    HusIconText {
                                        iconSource: HusIcon.WarningOutlined
                                        iconSize: 15
                                        color: Theme.warning
                                    }
                                    HusText {
                                        text: "检测到内置一条龙序列缺失"
                                        font.pixelSize: root.fsPx(12)
                                        font.bold: true
                                        color: Theme.warning
                                        Layout.fillWidth: true
                                    }
                                    HusButton {
                                        text: "恢复内置序列"
                                        type: HusButton.Type_Primary
                                        onClicked: bridge.restoreProtectedSequences()
                                    }
                                }
                            }

                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 6

                                Repeater {
                                    model: root.sequences

                                    delegate: Rectangle {
                                        id: seqCard
                                        required property var modelData
                                        required property int index
                                        readonly property bool isSel: root.selectedName === modelData.name
                                        readonly property bool isProt: modelData.protected === true

                                        Layout.fillWidth: true
                                        Layout.preferredHeight: seqCard.isProt ? 66 : 58
                                        radius: 9
                                        color: seqCard.isSel ? Theme.bgSelected
                                               : (seqCard.isProt ? Theme.infoSoft
                                                  : (seqRowArea.containsMouse ? Theme.bgHover : Theme.bgSurface))
                                        border.color: seqCard.isSel ? Theme.accent
                                                      : (seqCard.isProt ? "#93c5fd"
                                                         : (seqRowArea.containsMouse ? Theme.borderStrong : Theme.border))
                                        border.width: 1

                                        // 左侧语义色条
                                        Rectangle {
                                            anchors.left: parent.left
                                            anchors.leftMargin: 5
                                            anchors.verticalCenter: parent.verticalCenter
                                            width: 3
                                            height: parent.height - 20
                                            radius: 2
                                            color: seqCard.isSel ? Theme.accent
                                                   : (seqCard.isProt ? Theme.info : Theme.borderStrong)
                                        }

                                        RowLayout {
                                            anchors.fill: parent
                                            anchors.leftMargin: 15
                                            anchors.rightMargin: 10
                                            spacing: 8

                                            Item {
                                                Layout.fillWidth: true
                                                Layout.fillHeight: true

                                                ColumnLayout {
                                                    anchors.left: parent.left
                                                    anchors.right: parent.right
                                                    anchors.verticalCenter: parent.verticalCenter
                                                    spacing: 3

                                                    RowLayout {
                                                        spacing: 6
                                                        HusText {
                                                            text: seqCard.modelData.name || "未命名"
                                                            font.pixelSize: root.fsPx(14)
                                                            font.bold: true
                                                            color: Theme.text
                                                            elide: Text.ElideRight
                                                            Layout.fillWidth: true
                                                        }
                                                        HusTag {
                                                            visible: seqCard.isProt
                                                            text: "一条龙"
                                                            tagState: HusTag.State_Processing
                                                        }
                                                    }
                                                    HusText {
                                                        text: (seqCard.modelData.steps || 0) + " 步 · "
                                                              + (seqCard.modelData.created_at || "无时间")
                                                              + (seqCard.modelData.window ? (" · 窗口 " + seqCard.modelData.window) : "")
                                                              + (seqCard.isProt ? " · 防误删" : "")
                                                        font.pixelSize: root.fsPx(11)
                                                        color: Theme.textSecondary
                                                        elide: Text.ElideRight
                                                        Layout.fillWidth: true
                                                    }
                                                }

                                                MouseArea {
                                                    id: seqRowArea
                                                    anchors.fill: parent
                                                    hoverEnabled: true
                                                    cursorShape: Qt.PointingHandCursor
                                                    onClicked: bridge.loadClickSequenceDetail(seqCard.modelData.name)
                                                }
                                            }

                                            HusButton {
                                                text: "回放"
                                                type: HusButton.Type_Outlined
                                                enabled: !bridge.clickSeqPlaying && !bridge.clickSeqRecording
                                                onClicked: bridge.playClickSequence(seqCard.modelData.name, root.loopCount, false)
                                            }
                                            HusButton {
                                                text: "试跑"
                                                type: HusButton.Type_Outlined
                                                enabled: !bridge.clickSeqPlaying && !bridge.clickSeqRecording
                                                onClicked: bridge.playClickSequence(seqCard.modelData.name, 1, true)
                                            }
                                            HusButton {
                                                text: seqCard.isProt ? "受保护" : "删除"
                                                enabled: !bridge.clickSeqRecording && !seqCard.isProt
                                                type: HusButton.Type_Outlined
                                                onClicked: {
                                                    if (seqCard.isProt) return
                                                    root.pendingDeleteName = seqCard.modelData.name
                                                    root.deleteConfirmOpen = true
                                                }
                                            }
                                        }
                                    }
                                }
                            }

                            HusEmpty {
                                Layout.fillWidth: true
                                visible: root.sequences.length === 0
                                description: "暂无序列，先在左侧录制一个"
                            }
                        }
                    }

                    // ── 步骤时间轴 ──
                    HusCard {
                        Layout.fillWidth: true
                        padding: 16
                        visible: root.events.length > 0

                        contentItem: ColumnLayout {
                            spacing: 10

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 10

                                Rectangle {
                                    Layout.preferredWidth: 28
                                    Layout.preferredHeight: 28
                                    radius: 7
                                    color: Theme.bgSelected
                                    border.color: "#bbf7d0"
                                    border.width: 1

                                    HusIconText {
                                        anchors.centerIn: parent
                                        iconSource: HusIcon.NodeIndexOutlined
                                        iconSize: 14
                                        color: Theme.accent
                                    }
                                }
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 1
                                    HusText {
                                        text: root.selectedName ? ("步骤时间轴 · " + root.selectedName) : "步骤时间轴"
                                        font.pixelSize: root.fsPx(15)
                                        font.bold: true
                                        color: Theme.text
                                    }
                                    HusText {
                                        text: "连线长度 ∝ 等待时长；长连线代表加载或过场"
                                        font.pixelSize: root.fsPx(11)
                                        color: Theme.textSecondary
                                    }
                                }
                            }

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                HusText {
                                    text: "循环"
                                    font.pixelSize: root.fsPx(12)
                                    font.bold: true
                                    color: Theme.textSecondary
                                }
                                Repeater {
                                    model: [1, 3, 5]
                                    delegate: HusButton {
                                        required property var modelData
                                        text: String(modelData)
                                        Layout.preferredWidth: 44
                                        type: root.loopCount === modelData ? HusButton.Type_Primary : HusButton.Type_Outlined
                                        onClicked: root.loopCount = modelData
                                    }
                                }
                                HusButton {
                                    text: "回放"
                                    type: HusButton.Type_Primary
                                    enabled: !bridge.clickSeqPlaying && !bridge.clickSeqRecording
                                    onClicked: bridge.playClickSequence(root.selectedName, root.loopCount, false)
                                }
                                HusButton {
                                    text: "试跑（不真点）"
                                    type: HusButton.Type_Outlined
                                    enabled: !bridge.clickSeqPlaying && !bridge.clickSeqRecording
                                    onClicked: bridge.playClickSequence(root.selectedName, 1, true)
                                }
                                HusButton {
                                    text: "停止回放"
                                    type: HusButton.Type_Outlined
                                    enabled: bridge.clickSeqPlaying
                                    onClicked: bridge.stopClickPlayback()
                                }
                                Item { Layout.fillWidth: true }
                            }

                            ScrollView {
                                Layout.fillWidth: true
                                Layout.preferredHeight: 62
                                clip: true

                                Row {
                                    spacing: 0
                                    topPadding: 6

                                    Repeater {
                                        model: root.events

                                        delegate: Row {
                                            spacing: 0
                                            required property var modelData
                                            required property int index

                                            Item {
                                                width: index > 0 ? root.gapWidth(root.events[index - 1].gap_after) : 0
                                                height: 46
                                                visible: index > 0

                                                HusText {
                                                    anchors.top: parent.top
                                                    anchors.topMargin: 2
                                                    anchors.horizontalCenter: parent.horizontalCenter
                                                    text: index > 0
                                                          ? (Number(root.events[index - 1].gap_after || 0).toFixed(1) + "s")
                                                          : ""
                                                    font.family: "Consolas"
                                                    font.pixelSize: Math.max(10, root.fsPx(10))
                                                    color: (index > 0 && Number(root.events[index - 1].gap_after || 0) >= 2)
                                                           ? Theme.warning : Theme.textSecondary
                                                }
                                                Rectangle {
                                                    anchors.bottom: parent.bottom
                                                    anchors.bottomMargin: 16
                                                    width: parent.width
                                                    height: 2
                                                    radius: 1
                                                    color: (index > 0 && Number(root.events[index - 1].gap_after || 0) >= 2)
                                                           ? Theme.warning : Theme.border
                                                }
                                            }

                                            Item {
                                                width: 34
                                                height: 46

                                                Rectangle {
                                                    width: 30
                                                    height: 30
                                                    radius: 15
                                                    anchors.centerIn: parent
                                                    color: root.selectedStep === index ? Theme.accent : Theme.bgSurface
                                                    border.color: Number(modelData.gap_after || 0) >= 2 ? Theme.warning : Theme.accent
                                                    border.width: root.selectedStep === index ? 2 : 1.5

                                                    HusText {
                                                        anchors.centerIn: parent
                                                        text: String(index + 1)
                                                        font.pixelSize: root.fsPx(12)
                                                        font.bold: true
                                                        color: root.selectedStep === index ? "#ffffff" : Theme.accentStrong
                                                    }
                                                }

                                                MouseArea {
                                                    anchors.fill: parent
                                                    cursorShape: Qt.PointingHandCursor
                                                    onClicked: root.selectedStep = index
                                                }
                                            }
                                        }
                                    }
                                }
                            }

                            Rectangle {
                                Layout.fillWidth: true
                                Layout.preferredHeight: stepDetailLbl.implicitHeight + 20
                                radius: 8
                                color: Theme.bgSubtle
                                border.color: Theme.hairline
                                border.width: 1

                                HusText {
                                    id: stepDetailLbl
                                    anchors.left: parent.left
                                    anchors.right: parent.right
                                    anchors.verticalCenter: parent.verticalCenter
                                    anchors.margins: 10
                                    text: root.stepDetailText()
                                    font.family: root.selectedStep < 0 ? "" : "Consolas"
                                    font.pixelSize: root.fsPx(12)
                                    color: root.selectedStep < 0 ? Theme.textSecondary : Theme.text
                                    wrapMode: Text.Wrap
                                }
                            }

                            ListView {
                                id: stepList
                                Layout.fillWidth: true
                                Layout.preferredHeight: Math.min(root.events.length, 8) * 32 + 4
                                clip: true
                                spacing: 3
                                model: root.events

                                delegate: Rectangle {
                                    width: stepList.width
                                    height: 29
                                    radius: 6
                                    required property var modelData
                                    required property int index
                                    color: root.selectedStep === index ? Theme.bgSelected : Theme.bgSurface
                                    border.color: root.selectedStep === index ? Theme.accent : Theme.hairline
                                    border.width: 1

                                    RowLayout {
                                        anchors.fill: parent
                                        anchors.leftMargin: 10
                                        anchors.rightMargin: 10
                                        spacing: 8

                                        HusText {
                                            text: "#" + (index + 1)
                                            Layout.preferredWidth: 36
                                            font.family: "Consolas"
                                            font.pixelSize: root.fsPx(12)
                                            font.bold: true
                                            color: Theme.textSecondary
                                        }
                                        HusText {
                                            text: "(" + modelData.x + ", " + modelData.y + ")"
                                            Layout.preferredWidth: 104
                                            font.family: "Consolas"
                                            font.pixelSize: root.fsPx(12)
                                            color: Theme.text
                                        }
                                        HusText {
                                            text: "相对 " + root.relText(modelData.rel_x, modelData.rel_y)
                                            Layout.preferredWidth: 116
                                            font.family: "Consolas"
                                            font.pixelSize: root.fsPx(11)
                                            color: Theme.textSecondary
                                        }
                                        HusText {
                                            text: root.btnText(modelData.button)
                                            Layout.preferredWidth: 42
                                            font.pixelSize: root.fsPx(12)
                                            color: Theme.text
                                        }
                                        HusText {
                                            text: "前间隔 " + Number(modelData.gap_before || 0).toFixed(1) + "s"
                                            Layout.fillWidth: true
                                            font.family: "Consolas"
                                            font.pixelSize: root.fsPx(11)
                                            color: Number(modelData.gap_before || 0) >= 2 ? Theme.warning : Theme.textSecondary
                                        }
                                        HusText {
                                            text: modelData.ts || ""
                                            font.family: "Consolas"
                                            font.pixelSize: root.fsPx(11)
                                            color: Theme.textTertiary
                                        }
                                    }

                                    MouseArea {
                                        anchors.fill: parent
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: root.selectedStep = index
                                    }
                                }
                            }
                        }
                    }

                    // ── 使用说明（未选序列时显示）──
                    HusCard {
                        Layout.fillWidth: true
                        padding: 16
                        visible: root.events.length === 0

                        contentItem: ColumnLayout {
                            spacing: 10

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 10

                                Rectangle {
                                    Layout.preferredWidth: 28
                                    Layout.preferredHeight: 28
                                    radius: 7
                                    color: Theme.infoSoft
                                    border.color: "#bfdbfe"
                                    border.width: 1

                                    HusIconText {
                                        anchors.centerIn: parent
                                        iconSource: HusIcon.InfoCircleOutlined
                                        iconSize: 14
                                        color: Theme.info
                                    }
                                }
                                HusText {
                                    text: "使用说明"
                                    font.pixelSize: root.fsPx(15)
                                    font.bold: true
                                    color: Theme.text
                                }
                            }

                            Repeater {
                                model: [
                                    {
                                        step: "1",
                                        title: "填序列名，选目标窗口",
                                        body: "选具体窗口只录该窗口内点击（记录相对坐标，窗口移动也能回放）；选“无”则记录全屏所有点击。"
                                    },
                                    {
                                        step: "2",
                                        title: "录制与窗口置顶",
                                        body: "点“开始录制”才会置前目标窗口（默认最小化本窗口让出空间）。点击/按键（含 ESC）均会记录；小键盘 0 停止，小键盘 + 打标记（回放跳过）；停止后自动取消置顶、保存并恢复本窗口。"
                                    },
                                    {
                                        step: "3",
                                        title: "安全回放",
                                        body: "回放会还原每步点击间隔；建议先用“试跑（不真点）”确认坐标无误后再执行正式回放。"
                                    }
                                ]

                                delegate: Rectangle {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    Layout.preferredHeight: guideRow.implicitHeight + 16
                                    radius: 8
                                    color: Theme.bgSubtle
                                    border.color: Theme.hairline
                                    border.width: 1

                                    RowLayout {
                                        id: guideRow
                                        anchors.left: parent.left
                                        anchors.right: parent.right
                                        anchors.verticalCenter: parent.verticalCenter
                                        anchors.leftMargin: 12
                                        anchors.rightMargin: 12
                                        spacing: 10

                                        Rectangle {
                                            Layout.preferredWidth: 22
                                            Layout.preferredHeight: 22
                                            Layout.alignment: Qt.AlignTop
                                            radius: 11
                                            color: Theme.bgSelected
                                            border.color: "#bbf7d0"
                                            border.width: 1

                                            HusText {
                                                anchors.centerIn: parent
                                                text: modelData.step
                                                font.pixelSize: root.fsPx(11)
                                                font.bold: true
                                                color: Theme.accentStrong
                                            }
                                        }

                                        ColumnLayout {
                                            Layout.fillWidth: true
                                            spacing: 2
                                            HusText {
                                                text: modelData.title
                                                font.pixelSize: root.fsPx(12)
                                                font.bold: true
                                                color: Theme.text
                                            }
                                            HusText {
                                                text: modelData.body
                                                font.pixelSize: root.fsPx(11)
                                                color: Theme.textSecondary
                                                wrapMode: Text.Wrap
                                                Layout.fillWidth: true
                                                lineHeight: 1.35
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
    }

    // ── 删除确认弹窗（非受保护序列二次确认，防误删）──
    Rectangle {
        visible: root.deleteConfirmOpen
        anchors.fill: parent
        color: Qt.rgba(0, 0, 0, 0.34)
        z: 999

        MouseArea {
            anchors.fill: parent
            onClicked: root.deleteConfirmOpen = false
        }

        HusCard {
            anchors.centerIn: parent
            width: 390
            padding: 20

            contentItem: ColumnLayout {
                spacing: 14

                RowLayout {
                    spacing: 10
                    Rectangle {
                        Layout.preferredWidth: 32
                        Layout.preferredHeight: 32
                        radius: 8
                        color: Theme.dangerSoft
                        border.color: "#fecaca"
                        border.width: 1

                        HusIconText {
                            anchors.centerIn: parent
                            iconSource: HusIcon.DeleteOutlined
                            iconSize: 16
                            color: Theme.danger
                        }
                    }
                    HusText {
                        text: "确认删除序列？"
                        font.pixelSize: root.fsPx(16)
                        font.bold: true
                        color: Theme.text
                    }
                }

                HusText {
                    text: "将永久删除序列「" + root.pendingDeleteName + "」，此操作不可恢复。"
                    font.pixelSize: root.fsPx(13)
                    color: Theme.textSecondary
                    wrapMode: Text.Wrap
                    Layout.fillWidth: true
                }
                HusText {
                    text: "一条龙内置序列已做防误删保护，不会出现在此确认框中。"
                    font.pixelSize: root.fsPx(11)
                    color: Theme.textTertiary
                    wrapMode: Text.Wrap
                    Layout.fillWidth: true
                    visible: root.pendingDeleteName !== ""
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    Item { Layout.fillWidth: true }
                    HusButton {
                        text: "取消"
                        type: HusButton.Type_Outlined
                        onClicked: root.deleteConfirmOpen = false
                    }
                    HusButton {
                        text: "确认删除"
                        type: HusButton.Type_Primary
                        onClicked: {
                            var name = root.pendingDeleteName
                            root.deleteConfirmOpen = false
                            root.pendingDeleteName = ""
                            if (name) bridge.deleteClickSequence(name)
                        }
                    }
                }
            }
        }
    }
}
