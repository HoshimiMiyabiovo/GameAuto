import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import HuskarUI.Basic
import "../components"

// 活动提醒页：展示各游戏官方公告里进行中/未来的活动与截止倒计时。
// 数据由 bridge.loadGameActivities() 回灌缓存 + refreshGameActivities() 后台抓取，
// 完整抓取一轮 2~4 分钟（米游社限速 0.75s/请求），刷新按钮按 activitiesRefreshing 防重入。
Item {
    id: root
    readonly property real fs: Application.window ? Application.window.fontScale : 1
    function fsPx(base) { return Math.max(11, Math.round(base * root.fs)) }

    property var doc: ({})
    property bool loaded: false
    // 筛选：all / urgent / soon / game:<name>
    property string urgencyFilter: "all"

    readonly property var allActivities: root.doc.activities || []

    // 跨年安全解析 "2026-12-14 03:59"（后端保证 ISO 风格，补 T 走 JS Date）
    function parseEnd(s) {
        try { return new Date(String(s).replace(" ", "T") + ":00") } catch (e) { return null }
    }

    // 剩余天数文案：截至今日 24h 内用小时/天级紧急文案
    function remainingLabel(endStr) {
        var end = parseEnd(endStr)
        if (!end || isNaN(end.getTime())) return { text: "?", level: 0 }
        var diffMs = end.getTime() - Date.now()
        if (diffMs <= 0) return { text: "已截止", level: 0 }
        var hours = diffMs / 3600000
        if (hours <= 24) return { text: hours < 1 ? "1 小时内截止" : Math.round(hours) + " 小时后截止", level: 3 }
        var days = Math.ceil(hours / 24)
        if (days <= 3) return { text: days + " 天后截止", level: 2 }
        return { text: "剩 " + days + " 天", level: 1 }
    }

    function tagState(level) {
        // HusTag 只有 5 个枚举（无 State_Info）：紧急红 Error、临近橙 Warning、宽裕绿 Success
        if (level === 3) return HusTag.State_Error
        if (level === 2) return HusTag.State_Warning
        if (level === 0) return HusTag.State_Default
        return HusTag.State_Success
    }

    function levelAccent(level) {
        if (level === 3) return Theme.danger
        if (level === 2) return Theme.warning
        if (level === 0) return Theme.textTertiary
        return Theme.accent
    }

    readonly property var summary: {
        var list = root.allActivities
        var urgent = 0, soon = 0, normal = 0
        for (var i = 0; i < list.length; i++) {
            var lv = root.remainingLabel(list[i].end).level
            if (lv === 3) urgent++
            else if (lv === 2) soon++
            else if (lv === 1) normal++
        }
        return { total: list.length, urgent: urgent, soon: soon, normal: normal }
    }

    readonly property var sourceList: {
        var s = root.doc.sources || {}
        var out = []
        for (var k in s) out.push({ name: k, status: String(s[k]) })
        return out
    }

    readonly property var filteredActivities: {
        var list = root.allActivities
        var f = root.urgencyFilter
        if (f === "all") return list
        var out = []
        for (var i = 0; i < list.length; i++) {
            var lv = root.remainingLabel(list[i].end).level
            if (f === "urgent" && lv === 3) out.push(list[i])
            else if (f === "soon" && lv === 2) out.push(list[i])
            else if (f === "normal" && lv === 1) out.push(list[i])
        }
        return out
    }

    readonly property int cols: root.width >= 1040 ? 2 : 1

    component FilterPill: Rectangle {
        id: fp
        property string filterKey: "all"
        property string label: ""
        property int count: 0
        property color dotColor: "transparent"
        readonly property bool active: root.urgencyFilter === filterKey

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
            onClicked: root.urgencyFilter = fp.filterKey
        }
    }

    Component.onCompleted: {
        if (!loaded) {
            loaded = true
            bridge.loadGameActivities()
        }
    }

    Connections {
        target: bridge
        function onGameActivitiesChanged(jsonStr) {
            try { root.doc = JSON.parse(jsonStr || "{}") }
            catch (e) { root.doc = ({}) }
        }
    }

    ScrollView {
        anchors.fill: parent
        clip: true
        contentWidth: availableWidth

        ColumnLayout {
            width: parent.width
            spacing: 14

            // ── 顶部：标题 + 说明 + 刷新 + 来源状态 ──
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
                                iconSource: HusIcon.BellOutlined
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
                                    text: "活动提醒"
                                    font.pixelSize: root.fsPx(20)
                                    font.bold: true
                                    color: Theme.text
                                }
                                HusTag {
                                    visible: root.summary.urgent > 0
                                    text: root.summary.urgent + " 项紧急"
                                    tagState: HusTag.State_Error
                                }
                            }
                            HusText {
                                text: "自动抓取米游社（原神/星铁/绝区零）、无限暖暖、终末地、异环、鸣潮官方公告中的活动截止时间，按紧急程度排序。"
                                font.pixelSize: root.fsPx(12)
                                color: Theme.textSecondary
                                wrapMode: Text.Wrap
                                Layout.fillWidth: true
                            }
                        }

                        HusText {
                            visible: !bridge.activitiesRefreshing
                            text: {
                                var f = root.doc.fetched_at || ""
                                if (!f) return root.sourceList.length > 0 ? "尚未抓取" : ""
                                return "更新于 " + f.replace("T", " ")
                            }
                            font.pixelSize: root.fsPx(11)
                            color: Theme.textTertiary
                        }

                        HusButton {
                            text: bridge.activitiesRefreshing ? "抓取中..."
                                 : (bridge.activitiesLastRequest !== "" ? "重新抓取" : "立即抓取")
                            type: HusButton.Type_Primary
                            enabled: !bridge.activitiesRefreshing
                            onClicked: bridge.refreshGameActivities()
                        }
                    }

                    // 摘要 KPI 条
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10
                        visible: root.allActivities.length > 0

                        Repeater {
                            model: [
                                { label: "进行中", value: root.summary.total, accent: Theme.accent },
                                { label: "24 小时内截止", value: root.summary.urgent, accent: Theme.danger },
                                { label: "3 天内截止", value: root.summary.soon, accent: Theme.warning },
                                { label: "时间宽裕", value: root.summary.normal, accent: Theme.success }
                            ]

                            delegate: Rectangle {
                                required property var modelData
                                Layout.fillWidth: true
                                Layout.preferredHeight: 54
                                radius: 10
                                color: Theme.bgSubtle
                                border.color: Theme.hairline
                                border.width: 1

                                RowLayout {
                                    anchors.fill: parent
                                    anchors.leftMargin: 12
                                    anchors.rightMargin: 12
                                    spacing: 10

                                    Rectangle {
                                        width: 3
                                        height: 26
                                        radius: 2
                                        color: modelData.accent
                                    }
                                    HusText {
                                        text: modelData.label
                                        font.pixelSize: root.fsPx(12)
                                        color: Theme.textSecondary
                                        Layout.fillWidth: true
                                        elide: Text.ElideRight
                                    }
                                    HusText {
                                        text: String(modelData.value)
                                        font.pixelSize: root.fsPx(18)
                                        font.bold: true
                                        color: modelData.value > 0 && modelData.accent === Theme.danger
                                               ? Theme.danger : Theme.text
                                    }
                                }
                            }
                        }
                    }

                    // 来源抓取状态胶囊（用矢量图标替代 ✓/✗ 防缺字）
                    Rectangle {
                        Layout.fillWidth: true
                        Layout.preferredHeight: sourceFlow.implicitHeight + 14
                        radius: 8
                        color: Theme.bgSubtle
                        border.color: Theme.hairline
                        border.width: 1
                        visible: root.sourceList.length > 0

                        Flow {
                            id: sourceFlow
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.verticalCenter: parent.verticalCenter
                            anchors.leftMargin: 10
                            anchors.rightMargin: 10
                            spacing: 6

                            HusText {
                                text: "数据源"
                                font.pixelSize: root.fsPx(11)
                                font.bold: true
                                color: Theme.textSecondary
                                height: 22
                                verticalAlignment: Text.AlignVCenter
                            }

                            Repeater {
                                model: root.sourceList

                                delegate: Rectangle {
                                    required property var modelData
                                    readonly property bool ok: modelData.status === "ok"
                                    width: srcRow.implicitWidth + 14
                                    height: 22
                                    radius: 11
                                    color: ok ? Theme.successSoft : Theme.dangerSoft
                                    border.color: ok ? "#bbf7d0" : "#fecaca"
                                    border.width: 1

                                    Row {
                                        id: srcRow
                                        anchors.centerIn: parent
                                        spacing: 4
                                        HusIconText {
                                            anchors.verticalCenter: parent.verticalCenter
                                            iconSource: ok ? HusIcon.CheckCircleOutlined : HusIcon.CloseCircleOutlined
                                            iconSize: 11
                                            color: ok ? Theme.success : Theme.danger
                                        }
                                        HusText {
                                            anchors.verticalCenter: parent.verticalCenter
                                            text: modelData.name
                                            font.pixelSize: root.fsPx(11)
                                            color: ok ? Theme.accentStrong : Theme.danger
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }

            // ── 紧急度筛选胶囊栏 ──
            Flow {
                Layout.fillWidth: true
                spacing: 8
                visible: root.allActivities.length > 0

                FilterPill { filterKey: "all";    label: "全部";       count: root.summary.total }
                FilterPill { filterKey: "urgent"; label: "24h 内截止"; count: root.summary.urgent; dotColor: Theme.danger }
                FilterPill { filterKey: "soon";   label: "3 天内截止"; count: root.summary.soon;   dotColor: Theme.warning }
                FilterPill { filterKey: "normal"; label: "宽裕";       count: root.summary.normal; dotColor: Theme.success }
            }

            // ── 抓取中占位 ──
            HusCard {
                Layout.fillWidth: true
                visible: bridge.activitiesRefreshing
                padding: 20

                contentItem: RowLayout {
                    spacing: 12
                    Rectangle {
                        Layout.preferredWidth: 34
                        Layout.preferredHeight: 34
                        radius: 9
                        color: Theme.infoSoft
                        border.color: "#bfdbfe"
                        border.width: 1

                        HusIconText {
                            anchors.centerIn: parent
                            iconSource: HusIcon.SyncOutlined
                            iconSize: 16
                            color: Theme.info
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        HusText {
                            text: "正在抓取各游戏公告…"
                            font.pixelSize: root.fsPx(14)
                            font.bold: true
                            color: Theme.text
                        }
                        HusText {
                            text: "受米游社限速保护（0.75s/请求），完整一轮约 2~4 分钟，完成或失败后会以通知提示。"
                            font.pixelSize: root.fsPx(12)
                            color: Theme.textSecondary
                            wrapMode: Text.Wrap
                            Layout.fillWidth: true
                        }
                    }
                }
            }

            // ── 活动列表网格（后端已按截止时间升序）──
            GridLayout {
                Layout.fillWidth: true
                columns: root.cols
                columnSpacing: 12
                rowSpacing: 12
                visible: root.filteredActivities.length > 0

                Repeater {
                    model: root.filteredActivities

                    delegate: Rectangle {
                        id: actCard
                        required property var modelData
                        readonly property var rem: root.remainingLabel(modelData.end)
                        readonly property color accent: root.levelAccent(rem.level)

                        Layout.fillWidth: true
                        Layout.preferredWidth: 1
                        Layout.fillHeight: true
                        implicitHeight: actContent.implicitHeight + 24
                        radius: 10
                        color: actHover.containsMouse ? "#fcfcfd" : Theme.bgSurface
                        border.color: rem.level === 3 ? "#fecaca"
                                    : (actHover.containsMouse ? Theme.borderStrong : Theme.border)
                        border.width: 1

                        // 左侧紧急度语义色条
                        Rectangle {
                            anchors.left: parent.left
                            anchors.leftMargin: 5
                            anchors.top: parent.top
                            anchors.bottom: parent.bottom
                            anchors.topMargin: 12
                            anchors.bottomMargin: 12
                            width: 3
                            radius: 2
                            color: actCard.accent
                        }

                        MouseArea {
                            id: actHover
                            anchors.fill: parent
                            hoverEnabled: true
                            acceptedButtons: Qt.NoButton
                        }

                        ColumnLayout {
                            id: actContent
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: parent.top
                            anchors.leftMargin: 16
                            anchors.rightMargin: 14
                            anchors.topMargin: 12
                            spacing: 7

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8

                                HusTag {
                                    text: actCard.modelData.game || "游戏"
                                    tagState: HusTag.State_Processing
                                }

                                HusText {
                                    text: actCard.modelData.title || ""
                                    font.pixelSize: root.fsPx(14)
                                    font.bold: true
                                    color: Theme.text
                                    elide: Text.ElideRight
                                    Layout.fillWidth: true
                                }

                                HusTag {
                                    text: actCard.rem.text
                                    tagState: root.tagState(actCard.rem.level)
                                }
                            }

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 6

                                HusIconText {
                                    iconSource: HusIcon.ClockCircleOutlined
                                    iconSize: 12
                                    color: Theme.textTertiary
                                }
                                HusText {
                                    text: {
                                        var s = actCard.modelData.start || "版本更新后"
                                        return s + "  ~  " + actCard.modelData.end
                                    }
                                    font.family: "Consolas"
                                    font.pixelSize: root.fsPx(11)
                                    color: Theme.textSecondary
                                    elide: Text.ElideRight
                                    Layout.fillWidth: true
                                }
                            }

                            HusText {
                                visible: !!actCard.modelData.context
                                text: actCard.modelData.context || ""
                                font.pixelSize: root.fsPx(11)
                                color: Theme.textTertiary
                                wrapMode: Text.Wrap
                                Layout.fillWidth: true
                                maximumLineCount: 2
                                elide: Text.ElideRight
                            }
                        }
                    }
                }
            }

            // ── 空态 / 筛选空态 ──
            HusCard {
                Layout.fillWidth: true
                visible: root.filteredActivities.length === 0 && !bridge.activitiesRefreshing
                padding: 24

                contentItem: ColumnLayout {
                    spacing: 8
                    HusEmpty {
                        Layout.alignment: Qt.AlignHCenter
                        description: root.allActivities.length === 0
                                     ? "暂无进行中的活动数据"
                                     : "当前筛选条件下没有活动"
                    }
                    HusText {
                        visible: root.allActivities.length === 0
                        text: "点上方「立即抓取」拉取官方公告（米游社限速，需 2~4 分钟）；部分游戏公告为图片，文字提取拿不到时会留空。"
                        font.pixelSize: root.fsPx(12)
                        color: Theme.textTertiary
                        wrapMode: Text.Wrap
                        horizontalAlignment: Text.AlignHCenter
                        Layout.fillWidth: true
                    }
                    HusButton {
                        visible: root.allActivities.length > 0 && root.urgencyFilter !== "all"
                        Layout.alignment: Qt.AlignHCenter
                        text: "显示全部活动"
                        type: HusButton.Type_Outlined
                        onClicked: root.urgencyFilter = "all"
                    }
                }
            }
        }
    }
}
