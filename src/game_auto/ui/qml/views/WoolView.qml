import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import HuskarUI.Basic
import "../components"

// 薅羊毛集合：子流程执行列表勾选 + 一键运行
Item {
    id: root
    readonly property real fs: Application.window ? Application.window.fontScale : 1
    // 12px 物理下限：窗口窄于 1400 时 fs<1，中文在 9~10px 必然发虚
    function fsPx(base) { return Math.max(12, Math.round(base * root.fs)) }

    property var woolFlows: []
    // 当日账本（runtime/wool_progress.py）：{date, flows:{KEY:{status,ts,message}}, pending:[...]}
    property var woolState: ({})
    property int pendingCount: 0

    // 今日状态 → 徽标文案/配色（status 只有 ok/failed/skipped/stopped 四种）
    function flowStatus(key) {
        var f = root.woolState && root.woolState.flows ? root.woolState.flows[key] : null
        return f && f.status ? f.status : ""
    }
    function statusText(key) {
        var s = root.flowStatus(key)
        if (s === "ok") return "今日已成功"
        if (s === "failed") return "今日失败"
        if (s === "skipped") return "更新中跳过"
        if (s === "stopped") return "已停止"
        return "今日未跑"
    }
    function statusState(key) {
        var s = root.flowStatus(key)
        if (s === "ok") return HusTag.State_Success
        if (s === "failed") return HusTag.State_Error
        if (s === "skipped" || s === "stopped") return HusTag.State_Warning
        return HusTag.State_Default
    }
    function pendingText() {
        var n = root.pendingCount
        return n > 0 ? ("↻ 只重跑未完成（" + n + "）") : "↻ 只重跑未完成"
    }

    // 统计（全部由 woolFlows 推导，不新增后端字段）
    property int totalCount: 0
    property int enabledCount: 0
    property int readyCount: 0
    property int closeCount: 0

    // 卡片列数跟着内容区宽度走：宽窗口一行铺满，窄窗口自动降列。
    // 上限 3 列：4 列时路径被截得太碎，反而看不出配的是哪个程序
    readonly property int cols: root.width >= 1100 ? 3 : (root.width >= 720 ? 2 : 1)

    function reload() {
        try {
            root.woolFlows = JSON.parse(bridge.getWoolFlows() || "[]")
        } catch(e) {
            root.woolFlows = []
        }
        // 当日账本：决定「哪个已经跑成、哪个还要重跑」
        try {
            root.woolState = JSON.parse(bridge.getWoolDailyState() || "{}")
        } catch(e2) {
            root.woolState = ({})
        }
        var pending = root.woolState && root.woolState.pending ? root.woolState.pending : []
        root.pendingCount = pending.length
        var en = 0, ready = 0, closing = 0
        for (var i = 0; i < root.woolFlows.length; i++) {
            var f = root.woolFlows[i]
            if (f.enabled) en++
            if (f.exe_ready) ready++
            if (f.close_on_finish) closing++
        }
        root.totalCount = root.woolFlows.length
        root.enabledCount = en
        root.readyCount = ready
        root.closeCount = closing
    }

    property double _lastReloadTs: 0
    Component.onCompleted: { _lastReloadTs = Date.now(); root.reload() }
    onVisibleChanged: { if (visible && Date.now() - _lastReloadTs > 30000) { _lastReloadTs = Date.now(); root.reload() } }

    // 一轮跑完/停止后刷一次账本：卡片上的「今日已成功 / 今日失败」要跟着变，
    // 否则得切页才更新（列表本身不轮询）。
    Connections {
        target: bridge
        function onIsRunningChanged() {
            if (!bridge.isRunning) { root._lastReloadTs = Date.now(); root.reload() }
        }
    }

    ScrollView {
        anchors.fill: parent
        clip: true
        contentWidth: availableWidth

        ColumnLayout {
            width: parent.width
            spacing: 12

            // ── 顶部信息带：标题 + 说明 + 运行按钮 + 三条统计 ──
            HusCard {
                Layout.fillWidth: true
                padding: 14

                contentItem: ColumnLayout {
                    spacing: 12

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 12

                        Rectangle {
                            Layout.preferredWidth: 34
                            Layout.preferredHeight: 34
                            radius: 10
                            color: Theme.bgSelected

                            HusText {
                                anchors.centerIn: parent
                                text: "¥"
                                font.pixelSize: root.fsPx(18)
                                font.bold: true
                                color: Theme.accent
                            }
                        }

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 2

                            HusText {
                                text: "薅羊毛集合"
                                font.pixelSize: root.fsPx(20)
                                font.bold: true
                            }
                            HusText {
                                text: "按顺序执行：启动程序 → 匹配点击 → 确认结果 → 关闭程序；重跑只补今日没跑成的项，已成功的自动跳过。"
                                font.pixelSize: root.fsPx(13)
                                color: Theme.textSecondary
                                elide: Text.ElideRight
                                Layout.fillWidth: true
                            }
                        }

                        HusText {
                            text: bridge.isRunning ? "有任务正在运行…" : "空闲"
                            font.pixelSize: root.fsPx(12)
                            color: bridge.isRunning ? Theme.warning : Theme.textTertiary
                        }

                        HusButton {
                            text: root.pendingText()
                            enabled: !bridge.isRunning && root.pendingCount > 0
                            onClicked: bridge.runWoolFailedOnly()
                        }

                        HusButton {
                            text: "▶ 运行勾选的流程"
                            type: HusButton.Type_Primary
                            enabled: !bridge.isRunning
                            onClicked: bridge.runWoolCollection()
                        }
                    }

                    // 统计条：把「勾了几个 / 配好路径没」变成一眼可读的填充比例
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10

                        Repeater {
                            model: [
                                { kind: "enabled", label: "已启用" },
                                { kind: "ready",   label: "程序就绪" },
                                { kind: "close",   label: "完成后关闭" }
                            ]

                            Rectangle {
                                id: statTile
                                required property var modelData
                                readonly property int val: modelData.kind === "enabled" ? root.enabledCount
                                                        : (modelData.kind === "ready" ? root.readyCount : root.closeCount)
                                // 只有「程序就绪」不满额时才是问题，用警告色；其余保持中性
                                readonly property bool warn: modelData.kind === "ready" && val < root.totalCount

                                Layout.fillWidth: true
                                Layout.preferredHeight: 58
                                radius: 10
                                color: Theme.bgSubtle

                                ColumnLayout {
                                    anchors.fill: parent
                                    anchors.leftMargin: 12
                                    anchors.rightMargin: 12
                                    anchors.topMargin: 9
                                    anchors.bottomMargin: 9
                                    spacing: 7

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8

                                        HusText {
                                            text: statTile.modelData.label
                                            font.pixelSize: root.fsPx(12)
                                            color: Theme.textSecondary
                                        }
                                        Item { Layout.fillWidth: true }
                                        HusText {
                                            text: statTile.val + " / " + root.totalCount
                                            font.pixelSize: root.fsPx(13)
                                            font.bold: true
                                            color: statTile.warn ? Theme.warning : Theme.text
                                        }
                                    }

                                    Rectangle {
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: 6
                                        radius: 3
                                        color: Theme.border

                                        Rectangle {
                                            width: parent.width * (root.totalCount > 0 ? statTile.val / root.totalCount : 0)
                                            height: parent.height
                                            radius: 3
                                            color: statTile.warn ? Theme.warning : Theme.accent
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }

            // ── 执行列表：小卡片按容器宽度平铺 ──
            HusEmpty {
                Layout.fillWidth: true
                Layout.preferredHeight: 160
                visible: root.woolFlows.length === 0
                description: "暂无薅羊毛流程"
            }

            GridLayout {
                Layout.fillWidth: true
                columns: root.cols
                columnSpacing: 10
                rowSpacing: 10
                visible: root.woolFlows.length > 0

                Repeater {
                    model: root.woolFlows

                    Rectangle {
                        Layout.fillWidth: true
                        Layout.preferredHeight: 88
                        radius: 10
                        color: modelData.enabled ? Theme.bgSurface : Theme.bgSubtle
                        border.color: Theme.border
                        border.width: 1

                        // 左侧主色竖条：启用状态不该只靠一个小勾
                        Rectangle {
                            anchors.left: parent.left
                            anchors.leftMargin: 5
                            anchors.verticalCenter: parent.verticalCenter
                            width: 3
                            height: parent.height - 30
                            radius: 2
                            color: modelData.enabled ? Theme.accent : Theme.borderStrong
                        }

                        ColumnLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 16
                            anchors.rightMargin: 12
                            anchors.topMargin: 10
                            anchors.bottomMargin: 10
                            spacing: 8

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8

                                HusCheckBox {
                                    checked: modelData.enabled
                                    onClicked: {
                                        bridge.saveWoolFlowEnabled(modelData.key, checked)
                                        root.reload()
                                    }
                                }

                                Rectangle {
                                    Layout.preferredWidth: 28
                                    Layout.preferredHeight: 28
                                    radius: 8
                                    color: modelData.enabled ? Theme.bgSelected : Theme.bgHover

                                    HusText {
                                        anchors.centerIn: parent
                                        visible: (modelData.icon_path || "") === ""
                                        text: (modelData.name || "?").charAt(0)
                                        font.pixelSize: root.fsPx(13)
                                        font.bold: true
                                        color: modelData.enabled ? Theme.accent : Theme.textTertiary
                                    }

                                    Image {
                                        anchors.fill: parent
                                        source: modelData.icon_path || ""
                                        visible: (modelData.icon_path || "") !== ""
                                        fillMode: Image.PreserveAspectCrop
                                        sourceSize: Qt.size(
                                            Math.round(28 * Math.max(1, Screen.devicePixelRatio)),
                                            Math.round(28 * Math.max(1, Screen.devicePixelRatio))
                                        )
                                        asynchronous: true
                                        cache: true
                                        smooth: true
                                        mipmap: true
                                        opacity: modelData.enabled ? 1 : 0.45
                                    }
                                }

                                HusText {
                                    Layout.fillWidth: true
                                    text: modelData.name
                                    font.pixelSize: root.fsPx(14)
                                    font.bold: true
                                    color: modelData.enabled ? Theme.text : Theme.textSecondary
                                    elide: Text.ElideRight
                                }

                                HusTag {
                                    text: root.statusText(modelData.key)
                                    tagState: root.statusState(modelData.key)
                                }

                                HusTag {
                                    text: modelData.exe_ready ? "程序就绪" : "未配置路径"
                                    tagState: modelData.exe_ready ? HusTag.State_Success : HusTag.State_Warning
                                }
                            }

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8

                                HusText {
                                    Layout.fillWidth: true
                                    text: modelData.key + " · " + (modelData.exe_path || "路径未配置")
                                    font.pixelSize: root.fsPx(12)
                                    font.family: "Consolas"
                                    color: Theme.textSecondary
                                    elide: Text.ElideMiddle
                                }

                                HusCheckBox {
                                    text: "完成后关闭"
                                    font.pixelSize: root.fsPx(12)
                                    checked: modelData.close_on_finish
                                    onClicked: {
                                        bridge.saveWoolFlowCloseOnFinish(modelData.key, checked)
                                        root.reload()
                                    }
                                }

                                // 单项重跑：只跑这一项，不看当日账本
                                HusButton {
                                    text: "单跑"
                                    type: HusButton.Type_Outlined
                                    enabled: !bridge.isRunning
                                    onClicked: bridge.runWoolSingle(modelData.key)
                                }
                            }
                        }
                    }
                }
            }

            // 只在真有流程缺路径时才提示，全员就绪时不摆零信息文字
            HusText {
                visible: root.totalCount > 0 && root.readyCount < root.totalCount
                text: "未配置路径的流程请到「路径配置」页填写程序位置，运行时会被跳过并报错。"
                font.pixelSize: root.fsPx(12)
                color: Theme.textSecondary
                wrapMode: Text.Wrap
                Layout.fillWidth: true
            }
        }
    }
}
