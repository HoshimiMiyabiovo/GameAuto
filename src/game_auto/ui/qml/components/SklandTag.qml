import QtQuick
import QtQuick.Layouts
import HuskarUI.Basic

// 小标签（稀有度 / 等级 / 状态 / 分类芯片）
// tone 只有四档，和 skendfield_data.build_endfield_snapshot 里 metrics[].tone 对齐：
// ok=绿 warn=琥珀 info=蓝 muted=灰。别在这里加新色，不然快照里的 tone 映射会失配。
Rectangle {
    id: root
    property string text: ""
    property string tone: "info"
    readonly property real fs: Application.window ? Application.window.fontScale : 1

    readonly property var palette: ({
        ok:    { bg: "#ecfdf5", fg: "#16a34a", bd: "#bbf7d0" },
        warn:  { bg: "#fffbeb", fg: "#d97706", bd: "#fde68a" },
        info:  { bg: "#eff6ff", fg: "#2563eb", bd: "#dbeafe" },
        muted: { bg: "#f4f4f5", fg: "#71717a", bd: "#e4e4e7" }
    })
    readonly property var current: root.palette[root.tone] || root.palette.info

    implicitWidth: label.implicitWidth + 14
    implicitHeight: label.implicitHeight + 6
    radius: 4
    color: root.current.bg
    border.color: root.current.bd
    border.width: 1

    HusText {
        id: label
        anchors.centerIn: parent
        text: root.text
        font.pixelSize: Math.max(10, Math.round(11 * root.fs))
        color: root.current.fg
    }
}
