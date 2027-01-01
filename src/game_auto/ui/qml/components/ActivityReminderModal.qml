import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import HuskarUI.Basic

// 临期活动强提醒弹窗（居中模态，不自动消失，必须手动确认或处理）
Item {
    id: root
    objectName: "activityReminderModal"
    anchors.fill: parent
    visible: open
    z: 998

    property bool open: false
    property var reminderData: ({})
    readonly property real fs: Application.window ? Application.window.fontScale : 1
    function fsPx(base) { return Math.max(12, Math.round(base * root.fs)) }

    readonly property var items: (reminderData && reminderData.items) ? reminderData.items : []
    readonly property int urgentCount: Number((reminderData && reminderData.urgent_count) || 0)
    readonly property int soonCount: Number((reminderData && reminderData.soon_count) || 0)
    readonly property int remindDays: Math.max(1, Number((reminderData && reminderData.remind_days) || 3))
    readonly property bool snoozedToday: !!(reminderData && reminderData.snoozed_today)

    signal closed()
    signal snoozeToday()
    signal goToActivities()
    signal ignoreItem(string key)
    signal openUrl(string url)

    // 拦截底层点击与滚轮，避免误点穿透（不自动关闭：强提醒需手动确认）
    MouseArea {
        anchors.fill: parent
        hoverEnabled: true
        onWheel: function(w) { w.accepted = true }
    }

    Rectangle {
        anchors.fill: parent
        color: "#000000"
        opacity: 0.45
    }

    Rectangle {
        id: dialogCard
        anchors.centerIn: parent
        width: Math.min(parent.width - 56, 700)
        height: Math.min(parent.height - 64, cardLayout.implicitHeight + 36)
        color: Theme.bgSurface
        radius: 12
        border.color: root.urgentCount > 0 ? "#fecaca" : Theme.border
        border.width: 1

        ColumnLayout {
            id: cardLayout
            anchors.fill: parent
            anchors.margins: 18
            spacing: 12

            // ── 头部：标题 + 紧急/临近数量徽标 + 关闭按钮 ──
            RowLayout {
                Layout.fillWidth: true
                spacing: 10

                Rectangle {
                    Layout.preferredWidth: 36
                    Layout.preferredHeight: 36
                    radius: 9
                    color: root.urgentCount > 0 ? Theme.dangerSoft : Theme.warningSoft
                    border.color: root.urgentCount > 0 ? "#fecaca" : "#fde68a"
                    border.width: 1

                    HusIconText {
                        anchors.centerIn: parent
                        iconSource: HusIcon.BellOutlined
                        iconSize: 18
                        color: root.urgentCount > 0 ? Theme.danger : Theme.warning
                    }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 3

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        HusText {
                            text: "活动即将截止提醒"
                            font.pixelSize: root.fsPx(18)
                            font.bold: true
                            color: Theme.text
                        }

                        HusTag {
                            visible: root.urgentCount > 0
                            text: root.urgentCount + " 项 24h 内"
                            tagState: HusTag.State_Error
                        }

                        HusTag {
                            visible: root.soonCount > 0
                            text: root.soonCount + " 项 " + root.remindDays + " 天内"
                            tagState: HusTag.State_Warning
                        }
                    }

                    HusText {
                        text: "以下活动即将截止，可逐条点「已处理」消除提醒，或点「今日已阅」暂不再弹（次日或进入 24h 内再弹）。"
                        font.pixelSize: root.fsPx(12)
                        color: Theme.textSecondary
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }
                }

                HusIconButton {
                    type: HusButton.Type_Text
                    iconSource: HusIcon.CloseOutlined
                    onClicked: root.closed()
                }
            }

            Rectangle {
                Layout.fillWidth: true
                height: 1
                color: Theme.hairline
            }

            // ── 临期活动列表 ──
            ListView {
                id: reminderList
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(400, Math.max(110, reminderList.contentHeight))
                clip: true
                spacing: 8
                model: root.items

                delegate: Rectangle {
                    id: rowCard
                    required property var modelData
                    readonly property bool isUrgent: modelData.tier === "urgent"

                    width: ListView.view.width
                    implicitHeight: rowLayout.implicitHeight + 18
                    radius: 9
                    color: Theme.bgSubtle
                    border.color: isUrgent ? "#fecaca" : Theme.hairline
                    border.width: 1

                    // 左侧紧迫度语义条
                    Rectangle {
                        anchors.left: parent.left
                        anchors.leftMargin: 5
                        anchors.top: parent.top
                        anchors.bottom: parent.bottom
                        anchors.topMargin: 10
                        anchors.bottomMargin: 10
                        width: 3
                        radius: 2
                        color: rowCard.isUrgent ? Theme.danger : Theme.warning
                    }

                    RowLayout {
                        id: rowLayout
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.verticalCenter: parent.verticalCenter
                        anchors.leftMargin: 15
                        anchors.rightMargin: 12
                        spacing: 10

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 4

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 6

                                HusTag {
                                    text: rowCard.modelData.game || "游戏"
                                    tagState: HusTag.State_Processing
                                }

                                HusTag {
                                    visible: !!rowCard.modelData.is_community
                                    text: "社区"
                                    tagState: HusTag.State_Default
                                }

                                HusText {
                                    text: (rowCard.modelData.activity_name
                                           ? (String(rowCard.modelData.activity_name) + " · ") : "")
                                          + (rowCard.modelData.title || "")
                                    font.pixelSize: root.fsPx(13)
                                    font.bold: true
                                    color: Theme.text
                                    wrapMode: Text.Wrap
                                    maximumLineCount: 2
                                    elide: Text.ElideRight
                                    Layout.fillWidth: true
                                }
                            }

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8

                                HusTag {
                                    text: rowCard.modelData.remaining_text || ""
                                    tagState: rowCard.isUrgent ? HusTag.State_Error : HusTag.State_Warning
                                }

                                HusText {
                                    text: "截止 " + (rowCard.modelData.end || "")
                                    font.family: "Consolas"
                                    font.pixelSize: root.fsPx(11)
                                    color: Theme.textSecondary
                                }
                            }
                        }

                        RowLayout {
                            spacing: 6
                            Layout.alignment: Qt.AlignVCenter

                            HusButton {
                                visible: !!(rowCard.modelData.url)
                                text: "公告"
                                type: HusButton.Type_Text
                                topPadding: 3
                                bottomPadding: 3
                                leftPadding: 8
                                rightPadding: 8
                                font.pixelSize: root.fsPx(12)
                                onClicked: root.openUrl(rowCard.modelData.url)
                            }

                            HusButton {
                                text: "已处理"
                                type: HusButton.Type_Outlined
                                topPadding: 3
                                bottomPadding: 3
                                leftPadding: 10
                                rightPadding: 10
                                font.pixelSize: root.fsPx(12)
                                onClicked: root.ignoreItem(rowCard.modelData.key)
                            }
                        }
                    }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                height: 1
                color: Theme.hairline
            }

            // ── 底部操作栏 ──
            RowLayout {
                Layout.fillWidth: true
                spacing: 8

                HusText {
                    text: root.snoozedToday
                          ? ("共 " + root.items.length + " 项（今日已阅，以下为新动态或复查）")
                          : ("共 " + root.items.length + " 项待关注活动")
                    font.pixelSize: root.fsPx(12)
                    color: Theme.textSecondary
                    Layout.fillWidth: true
                    elide: Text.ElideRight
                }

                HusButton {
                    objectName: "modalSnoozeBtn"
                    text: "今日已阅"
                    type: HusButton.Type_Outlined
                    onClicked: root.snoozeToday()
                }

                HusButton {
                    objectName: "modalGoActivitiesBtn"
                    text: "前往活动提醒"
                    type: HusButton.Type_Primary
                    onClicked: root.goToActivities()
                }
            }
        }
    }
}
