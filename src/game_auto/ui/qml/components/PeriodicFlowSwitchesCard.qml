import QtQuick
import QtQuick.Layouts
import HuskarUI.Basic

// 「随日常自动执行」卡片（2026-12-12）：周期门控流程的可视化开关。
// 数据由父级传入（flows），开关点击只发 switchesChanged(payload) 信号、
// 不直接调 bridge——组件可独立离屏实例化测试，持久化由父级接线。
HusCard {
    id: root
    padding: 14

    // [{flow_key, label, cycle, game, enabled}]，来自 bridge.getPeriodicFlows()
    property var flows: []
    property bool running: false      // 一条龙运行中禁止改动
    property real uiScale: 1.0        // 窗口字号缩放（AutomationView root.fs）

    // 用户切换任一开关后发出：payload = JSON 数组 [{flow_key, enabled}]
    signal switchesChanged(string payload)

    // 已渲染的开关行数（测试锚定：离屏实例化后断言 == flows.length）
    readonly property int renderedCount: rep.count

    function fsPx(base) {
        return Math.max(12, Math.round(base * root.uiScale))
    }

    function _collectPayload() {
        var rows = []
        for (var i = 0; i < root.flows.length; i++) {
            rows.push({
                flow_key: root.flows[i].flow_key,
                enabled: root.flows[i].enabled,
            })
        }
        return JSON.stringify(rows)
    }

    // 程序化设置某个流程的开关（测试与脚本入口）：命中返回 true。
    // 注意：flows 来自 QVariantList 时元素是值语义，改元素属性不写回，
    // 必须整体重建数组再赋值（否则开关看起来切换了、payload 还是旧状态）。
    function setSwitch(flowKey, enabled) {
        var next = []
        var hit = false
        for (var i = 0; i < root.flows.length; i++) {
            var row = root.flows[i]
            if (row.flow_key === flowKey) {
                hit = true
                row.enabled = enabled
            }
            next.push(row)
        }
        if (hit) {
            root.flows = next
            root.switchesChanged(root._collectPayload())
        }
        return hit
    }

    contentItem: ColumnLayout {
        spacing: 8

        HusText {
            text: "随日常自动执行"
            font.pixelSize: root.fsPx(13)
            font.bold: true
            visible: root.flows.length > 0
        }

        HusText {
            text: "对应游戏的日常跑完后自动补跑的月度/每周/版本/周期任务；关闭后调度层直接跳过，不会计失败，已跑过的周期记录不受影响。"
            font.pixelSize: root.fsPx(12)
            color: Theme.textSecondary
            wrapMode: Text.Wrap
            Layout.fillWidth: true
        }

        Repeater {
            id: rep
            model: root.flows

            HusCheckBox {
                required property var modelData
                objectName: "periodicSwitch_" + modelData.flow_key
                Layout.fillWidth: true
                elide: Text.ElideRight
                text: "[" + modelData.cycle + "] " + modelData.label + "（" + modelData.game + "）"
                checked: modelData.enabled
                enabled: !root.running
                onClicked: {
                    // QVariantList 元素值语义：必须整体重建数组（同 setSwitch）
                    var next = []
                    for (var i = 0; i < root.flows.length; i++) {
                        var row = root.flows[i]
                        if (row.flow_key === modelData.flow_key) {
                            row.enabled = checked
                        }
                        next.push(row)
                    }
                    root.flows = next
                    root.switchesChanged(root._collectPayload())
                }
            }
        }
    }
}
