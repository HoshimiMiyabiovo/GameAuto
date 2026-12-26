import QtQuick
import HuskarUI.Basic
import "."

// 语义软底胶囊（取代只有 5 态的 HusTag，区分「将执行/今日已完成/维护中/已修改」等状态）。
// 在 RowLayout/GridLayout 中一律使用 implicitWidth/implicitHeight，避免被压成 0 宽重叠。
Rectangle {
    id: pill

    property string text: ""
    // "accent" | "success" | "warning" | "danger" | "info" | "muted"
    property string tone: "muted"
    property bool showDot: false
    property bool compact: false
    property int fontSize: 11

    readonly property color bgColor: {
        switch (tone) {
            case "accent":  return Theme.successSoft
            case "success": return Theme.successSoft
            case "warning": return Theme.warningSoft
            case "danger":  return Theme.dangerSoft
            case "info":    return Theme.infoSoft
            default:        return Theme.bgSubtle
        }
    }
    readonly property color fgColor: {
        switch (tone) {
            case "accent":  return Theme.accentStrong
            case "success": return Theme.success
            case "warning": return Theme.warning
            case "danger":  return Theme.danger
            case "info":    return Theme.info
            default:        return Theme.textSecondary
        }
    }
    readonly property color bdColor: {
        switch (tone) {
            case "accent":  return Theme.accentSoftBorder
            case "success": return "#bbf7d0"
            case "warning": return Theme.warningSoftBorder
            case "danger":  return Theme.dangerSoftBorder
            case "info":    return Theme.infoSoftBorder
            default:        return Theme.border
        }
    }
    readonly property color dotColor: {
        switch (tone) {
            case "accent":  return Theme.accent
            case "success": return Theme.success
            case "warning": return Theme.warning
            case "danger":  return Theme.danger
            case "info":    return Theme.info
            default:        return Theme.textTertiary
        }
    }

    implicitWidth: pillRow.implicitWidth + (compact ? 12 : 16)
    implicitHeight: compact ? 20 : 24
    radius: implicitHeight / 2
    color: bgColor
    border.color: bdColor
    border.width: 1

    Row {
        id: pillRow
        anchors.centerIn: parent
        spacing: 5

        Rectangle {
            visible: pill.showDot
            width: 6
            height: 6
            radius: 3
            anchors.verticalCenter: parent.verticalCenter
            color: pill.dotColor
        }

        HusText {
            anchors.verticalCenter: parent.verticalCenter
            text: pill.text
            font.pixelSize: Math.max(10, pill.fontSize)
            font.bold: true
            color: pill.fgColor
            elide: Text.ElideRight
        }
    }
}
