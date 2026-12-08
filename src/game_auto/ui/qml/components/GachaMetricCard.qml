import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import HuskarUI.Basic

// Reusable metric card for gacha overview stats
HusCard {
    id: root
    property string title: ""
    property string value: "-"
    property string note: ""
    property color accent: "#d4a017"
    readonly property real fs: Application.window ? Application.window.fontScale : 1

    // 与 GachaView 同口径：窄窗口下 fs 会把 11px 小字压到 9px，中文笔画糊成一团
    function fsPx(base) { return Math.max(12, Math.round(base * root.fs)) }

    Layout.fillWidth: true
    Layout.minimumWidth: 140
    padding: 12

    contentItem: RowLayout {
        spacing: 10

        Rectangle {
            Layout.fillHeight: true
            Layout.preferredWidth: 4
            radius: 2
            color: root.accent
        }

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 4
            // 标题与备注同一行：卡片宽度大半是空的，备注右对齐能把这一行填满，
            // 卡片也能从三行压成两行。
            RowLayout {
                Layout.fillWidth: true
                spacing: 6
                HusText {
                    text: root.title
                    font.pixelSize: root.fsPx(12)
                    color: "#71717a"
                }
                HusText {
                    text: root.note
                    font.pixelSize: root.fsPx(11)
                    color: "#71717a"
                    Layout.fillWidth: true
                    horizontalAlignment: Text.AlignRight
                    elide: Text.ElideRight
                }
            }
            HusText {
                text: root.value
                font.pixelSize: root.fsPx(24)
                font.bold: true
                color: "#18181b"
            }
        }
    }
}
