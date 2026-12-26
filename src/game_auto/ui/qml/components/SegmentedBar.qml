import QtQuick
import QtQuick.Layouts
import "."

// KPI 进度条：支持单条平滑填充与等宽分段块双模式。
Item {
    id: bar

    property int total: 0
    property int completed: 0
    property int failed: 0
    property bool segmented: false
    property color fillColor: Theme.accent
    property int barHeight: 6

    readonly property bool useSegments: segmented && total > 0 && total <= 12
    readonly property real safeCompletedRatio: total > 0 ? Math.max(0, Math.min(1, completed / total)) : 0
    readonly property real safeFailedRatio: total > 0 ? Math.max(0, Math.min(1 - safeCompletedRatio, failed / total)) : 0

    implicitHeight: barHeight
    Layout.preferredHeight: barHeight

    // 分段模式（如本周/本月周期项）
    RowLayout {
        anchors.fill: parent
        visible: bar.useSegments
        spacing: 4

        Repeater {
            model: bar.useSegments ? bar.total : 0

            delegate: Rectangle {
                required property int index
                Layout.fillWidth: true
                Layout.fillHeight: true
                radius: bar.barHeight / 2
                color: {
                    if (index < bar.completed) return bar.fillColor
                    if (index < bar.completed + bar.failed) return Theme.danger
                    return Theme.hairline
                }
            }
        }
    }

    // 平滑条模式
    Rectangle {
        anchors.fill: parent
        visible: !bar.useSegments
        radius: bar.barHeight / 2
        color: Theme.hairline
        clip: true

        Rectangle {
            id: doneFill
            anchors.left: parent.left
            anchors.top: parent.top
            anchors.bottom: parent.bottom
            width: Math.round(parent.width * bar.safeCompletedRatio)
            radius: bar.barHeight / 2
            color: bar.fillColor

            Behavior on width {
                NumberAnimation { duration: 180; easing.type: Easing.OutCubic }
            }
        }

        Rectangle {
            anchors.left: doneFill.right
            anchors.top: parent.top
            anchors.bottom: parent.bottom
            width: Math.round(parent.width * bar.safeFailedRatio)
            radius: bar.barHeight / 2
            color: Theme.danger
        }
    }
}
