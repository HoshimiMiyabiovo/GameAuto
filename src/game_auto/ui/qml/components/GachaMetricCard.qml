import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import HuskarUI.Basic
import "."

// 抽卡总览指标卡（中性浅色 + 语义色条）
HusCard {
    id: root
    property string title: ""
    property string value: "-"
    property string note: ""
    property color accent: Theme.accent
    readonly property real fs: Application.window ? Application.window.fontScale : 1

    function fsPx(base) { return Math.max(11, Math.round(base * root.fs)) }

    Layout.fillWidth: true
    Layout.minimumWidth: 140
    padding: 13

    contentItem: RowLayout {
        spacing: 11

        Rectangle {
            Layout.fillHeight: true
            Layout.minimumHeight: 40
            Layout.preferredWidth: 3
            radius: 2
            color: root.accent
        }

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 4

            RowLayout {
                Layout.fillWidth: true
                spacing: 6
                HusText {
                    text: root.title
                    font.pixelSize: root.fsPx(12)
                    font.bold: true
                    color: Theme.textSecondary
                }
                HusText {
                    text: root.note
                    font.pixelSize: root.fsPx(11)
                    color: Theme.textTertiary
                    Layout.fillWidth: true
                    horizontalAlignment: Text.AlignRight
                    elide: Text.ElideRight
                }
            }
            HusText {
                text: root.value
                font.pixelSize: root.fsPx(22)
                font.bold: true
                color: Theme.text
                elide: Text.ElideRight
                Layout.fillWidth: true
            }
        }
    }
}
