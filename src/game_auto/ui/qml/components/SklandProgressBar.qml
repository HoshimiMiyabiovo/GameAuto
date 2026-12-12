import QtQuick
import QtQuick.Layouts

// 细进度条（终末地数据中心 / 分区视图共用）
// 单独成组件的原因：概览指标卡、地区探索度、据点资金、挑战通关率四处都要画，
// 每个 Repeater 代理里各写一遍颜色/圆角/裁剪太容易走样。
Item {
    id: root
    property real ratio: 0
    property color barColor: "#d97706"
    property color trackColor: "#ececee"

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
