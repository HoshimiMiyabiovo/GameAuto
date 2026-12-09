import QtQuick
import QtQuick.Layouts
import HuskarUI.Basic
import "."

// Reusable status + action panel for automation view
HusCard {
    id: root
    title: "开始运行"
    padding: 14

    // Public properties (set from outside, bound to bridge)
    property string summaryText: "还没有选择任务"
    property string statusTitleText: "准备就绪"
    property string statusBodyText: "先勾选任务，再点击开始运行。"
    property string badgeLabel: "待命中"
    property string badgeBgColor: "#ecfdf5"
    property string badgeFgColor: "#16a34a"
    property bool showSpinner: false
    property bool running: false
    property int enabledCount: 0
    property int totalCount: 0

    signal startClicked()
    signal stopClicked()

    contentItem: ColumnLayout {
        spacing: 14

        // Selection summary
        HusText {
            text: root.summaryText
            font.pixelSize: 20
            font.bold: true
        }

        HusText {
            text: "按照 app_config.json 中的顺序依次执行。"
            font.pixelSize: 13
            color: "#71717a"
        }

        // 启用进度条：把"勾了几个"变成一眼可读的填充比例，顺带给整卡一点主色
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 4

            RowLayout {
                Layout.fillWidth: true
                HusText {
                    text: "已启用 " + root.enabledCount + " / " + root.totalCount + " 个任务"
                    font.pixelSize: 12
                    color: Theme.textSecondary
                }
                Item { Layout.fillWidth: true }
                HusText {
                    text: root.totalCount > 0 ? Math.round(root.enabledCount * 100 / root.totalCount) + "%" : ""
                    font.pixelSize: 12
                    font.bold: true
                    color: Theme.accent
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 6
                radius: 3
                color: Theme.bgSubtle

                Rectangle {
                    width: parent.width * (root.totalCount > 0 ? root.enabledCount / root.totalCount : 0)
                    height: parent.height
                    radius: 3
                    color: Theme.accent
                }
            }
        }

        // Start / Stop buttons
        RowLayout {
            spacing: 12
            HusButton {
                text: "开始运行"
                type: HusButton.Type_Primary
                enabled: !root.running
                onClicked: root.startClicked()
            }
            HusButton {
                text: "停止"
                type: HusButton.Type_Outlined
                enabled: root.running
                onClicked: root.stopClicked()
            }
        }

        // Status indicator card
        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: statusRow.height + 24
            color: "#eff6ff"
            radius: 12

            RowLayout {
                id: statusRow
                anchors.centerIn: parent
                spacing: 12

                // Badge chip
                HusTag {
                    text: root.badgeLabel
                }

                // Spinner
                HusSpin {
                    visible: root.showSpinner
                    Layout.preferredWidth: 20
                    Layout.preferredHeight: 20
                }

                ColumnLayout {
                    spacing: 2
                    HusText {
                        text: root.statusTitleText
                        font.pixelSize: 16
                        font.bold: true
                    }
                    HusText {
                        text: root.statusBodyText
                        font.pixelSize: 13
                        color: "#71717a"
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                    }
                }
            }
        }
    }
}
