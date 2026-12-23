import QtQuick
import QtQuick.Layouts
import HuskarUI.Basic
import "."

// 任务执行队列单项
Rectangle {
    id: root
    width: parent ? parent.width : 200
    height: rowLayout.height + 16
    color: Theme.bgSubtle
    radius: 10
    border.color: Theme.hairline
    border.width: 1

    property int indexNumber: 1
    property string taskName: ""
    property string scriptLabel: ""
    property string stateText: "待执行"
    property string stateColor: Theme.textSecondary
    property string stateBg: Theme.bgHover

    RowLayout {
        id: rowLayout
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        anchors.leftMargin: 12
        anchors.rightMargin: 12
        spacing: 10

        // 序号圆角徽标
        Rectangle {
            Layout.preferredWidth: 24
            Layout.preferredHeight: 24
            radius: 7
            color: Theme.bgSurface
            border.color: Theme.border
            border.width: 1

            HusText {
                anchors.centerIn: parent
                text: String(root.indexNumber)
                font.pixelSize: 12
                font.bold: true
                color: Theme.textSecondary
            }
        }

        // 任务名 + 脚本名
        ColumnLayout {
            spacing: 2
            Layout.fillWidth: true
            HusText {
                text: root.taskName
                font.pixelSize: 13
                font.bold: true
                color: Theme.text
                Layout.fillWidth: true
                elide: Text.ElideRight
            }
            HusText {
                visible: root.scriptLabel !== ""
                text: root.scriptLabel
                font.pixelSize: 11
                color: Theme.textSecondary
                Layout.fillWidth: true
                elide: Text.ElideRight
            }
        }

        // 状态胶囊
        Rectangle {
            radius: 9
            color: root.stateBg
            Layout.preferredWidth: stateTag.implicitWidth + 14
            Layout.preferredHeight: stateTag.implicitHeight + 6

            HusText {
                id: stateTag
                anchors.centerIn: parent
                text: root.stateText
                font.pixelSize: 11
                font.bold: true
                color: root.stateColor
            }
        }
    }
}
