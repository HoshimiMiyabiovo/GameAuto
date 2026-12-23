import QtQuick
import QtQuick.Layouts
import "."

// 细进度条（终末地数据中心 / 分区视图共用）
Item {
    id: root
    property real ratio: 0
    property color barColor: Theme.warning
    property color trackColor: Theme.hairline

    implicitHeight: 6

    Rectangle {
        anchors.fill: parent
        radius: height / 2
        color: root.trackColor

        Rectangle {
            width: parent.width * Math.max(0, Math.min(1, root.ratio || 0))
            height: parent.height
            radius: height / 2
            color: root.barColor
        }
    }
}
