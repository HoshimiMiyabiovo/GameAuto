import QtQuick
import QtQuick.Layouts
import HuskarUI.Basic
import "."

// 终末地数据中心的分区入口块。
// 自绘而不是 HusButton/HusSegmented：本主题下它们的选中态与卡片同底色，看不出当前分区。
// 内容排两行：标题（可带中段摘要）+ 徽标。单行在窄窗口（块宽 ~125px）必然挤爆。
Rectangle {
    id: root
    property string label: ""
    property string detail: ""
    property string badge: ""
    property var iconSource: 0
    property bool selected: false
    property bool enabled: true
    signal clicked()

    readonly property real fs: Application.window ? Application.window.fontScale : 1
    function fsPx(base) { return Math.max(12, Math.round(base * root.fs)) }

    implicitHeight: 50
    radius: 6
    color: root.selected ? Theme.bgSelected : (hover.hovered ? Theme.bgHover : Theme.bgSubtle)
    border.color: root.selected ? "#a7f3d0" : Theme.hairline
    border.width: 1
    opacity: root.enabled ? 1 : 0.5

    RowLayout {
        anchors.fill: parent
        anchors.leftMargin: 10
        anchors.rightMargin: 10
        spacing: 8

        HusIconText {
            Layout.alignment: Qt.AlignVCenter
            iconSource: root.iconSource
            iconSize: root.fsPx(16)
            color: root.selected ? Theme.accent : Theme.textTertiary
        }

        ColumnLayout {
            Layout.fillWidth: true
            Layout.alignment: Qt.AlignVCenter
            spacing: 2

            RowLayout {
                Layout.fillWidth: true
                spacing: 7

                HusText {
                    text: root.label
                    font.pixelSize: root.fsPx(13)
                    font.bold: root.selected
                    color: root.selected ? Theme.accent : Theme.textSecondary
                }
                HusText {
                    Layout.fillWidth: true
                    visible: root.detail !== ""
                    text: root.detail
                    font.pixelSize: root.fsPx(11)
                    color: Theme.textTertiary
                    elide: Text.ElideRight
                    verticalAlignment: Text.AlignVCenter
                }
            }

            HusText {
                Layout.fillWidth: true
                visible: root.badge !== ""
                text: root.badge
                font.pixelSize: root.fsPx(11)
                font.bold: root.selected
                color: root.selected ? Theme.accent : Theme.textTertiary
                elide: Text.ElideRight
            }
        }
    }

    Rectangle {
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.leftMargin: 8
        anchors.rightMargin: 8
        height: 2
        radius: 1
        color: Theme.accent
        visible: root.selected
    }

    MouseArea {
        id: hover
        anchors.fill: parent
        hoverEnabled: true
        enabled: root.enabled
        cursorShape: Qt.PointingHandCursor
        onClicked: root.clicked()
    }
}
