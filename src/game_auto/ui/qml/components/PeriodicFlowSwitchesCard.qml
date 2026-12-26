import QtQuick
import QtQuick.Layouts
import HuskarUI.Basic

// 「随日常自动执行」卡片（2026-12-12）：周期门控流程的可视化开关。
// 数据由父级传入（flows），开关点击只发 switchesChanged / closeSwitchesChanged
// 信号、不直接调 bridge——组件可独立离屏实例化测试，持久化由父级接线。
//
// 每行两个开关（2026-12-13）：
//   左：是否随日常自动执行（flow_configs.enabled 回落 app_config 显式开关）
//   右：「跑完关游戏」——该流程结束后（成功或失败）是否把游戏收掉，对应
//       flow_configs 的 close_process_on_finish + close_process_on_fail。
// 为什么要把它摆到界面上：这两个键此前只存在于 flow_configs.json 和代码默认值里，
// GUI 完全看不到，结果蓝原月商店两个键都是 false、每天跑完游戏和官方启动器都留着
// （2026-12-13 复盘）。开关必须在用户看得见的地方，而不是 JSON 注释里。
HusCard {
    id: root
    padding: 14

    // [{flow_key, label, cycle, game, enabled, close_on_finish,
    //   status_icon, status_text, status_kind}]
    // 来自 bridge.getPeriodicFlows()
    property var flows: []
    // 纯外部脚本负责的只读周期监控（如 ok-sp 白银之城每月商店、三月七/OneDragon 周常）
    // [{key, label, cycle, status, status_icon, status_text, status_kind, attention}]
    // 来自 bridge.getExternalPeriodicStatus()
    property var externalItems: []
    property bool running: false      // 一条龙运行中禁止改动
    property real uiScale: 1.0        // 窗口字号缩放（AutomationView root.fs）

    // 用户切换启用开关后发出：payload = JSON 数组 [{flow_key, enabled}]
    signal switchesChanged(string payload)
    // 用户切换「跑完关游戏」后发出：payload = JSON 数组 [{flow_key, close_on_finish}]
    signal closeSwitchesChanged(string payload)

    // 已渲染的开关行数（测试锚定：离屏实例化后断言 == flows.length）
    readonly property int renderedCount: rep.count
    // 已渲染的只读外部周期监控行数
    readonly property int renderedExternalCount: extRep.count

    function fsPx(base) {
        return Math.max(12, Math.round(base * root.uiScale))
    }

    // 进度行文案：「✅ 本月 4/4 已完成（12-01 08:42）」这类。
    // 判定在 Python 侧（periodic_status / external_handoff），这里只拼图标与文字；
    // 老数据没有 status 字段时不显示（不占位、不显示「undefined」）。
    function statusTextFor(row) {
        if (!row)
            return ""
        var icon = row.status_icon === undefined ? "" : String(row.status_icon)
        var text = row.status_text === undefined ? "" : String(row.status_text)
        if (text === "")
            return ""
        return icon === "" ? text : icon + " " + text
    }

    // status_kind → 颜色：ok 绿 / warn 琥珀 / muted 次要文字
    function statusColor(kind) {
        if (kind === "ok")
            return "#2f7d4a"
        if (kind === "warn")
            return "#b8860b"
        return Theme.textSecondary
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

    function _collectClosePayload() {
        var rows = []
        for (var i = 0; i < root.flows.length; i++) {
            rows.push({
                flow_key: root.flows[i].flow_key,
                close_on_finish: root.flows[i].close_on_finish === true,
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

    // 程序化设置某个流程的「跑完关游戏」（同上：整体重建数组）
    function setCloseSwitch(flowKey, closeOnFinish) {
        var next = []
        var hit = false
        for (var i = 0; i < root.flows.length; i++) {
            var row = root.flows[i]
            if (row.flow_key === flowKey) {
                hit = true
                row.close_on_finish = closeOnFinish
            }
            next.push(row)
        }
        if (hit) {
            root.flows = next
            root.closeSwitchesChanged(root._collectClosePayload())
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
            text: "对应游戏的日常跑完后自动补跑的月度/每周/版本/周期任务；关闭后调度层直接跳过，不会计失败，已跑过的周期记录不受影响。右侧「跑完关游戏」= 该流程结束后（成功或失败）把游戏与启动器一起收掉；关掉则保留进程。"
            font.pixelSize: root.fsPx(12)
            color: Theme.textSecondary
            wrapMode: Text.Wrap
            Layout.fillWidth: true
        }

        Repeater {
            id: rep
            model: root.flows

            // 每行 = 开关行 + 进度行（2026-12-21）。进度行显示本周期到底做没做
            // （status_icon/status_text 来自 bridge.getPeriodicFlows，判定在
            // periodic_status / external_handoff 里，界面只负责显示与配色）。
            ColumnLayout {
                id: rowBox
                required property var modelData
                Layout.fillWidth: true
                spacing: 2

                RowLayout {
                    id: rowDelegate
                    Layout.fillWidth: true
                    spacing: 10

                    HusCheckBox {
                        objectName: "periodicSwitch_" + rowBox.modelData.flow_key
                        Layout.fillWidth: true
                        elide: Text.ElideRight
                        text: "[" + rowBox.modelData.cycle + "] " + rowBox.modelData.label + "（" + rowBox.modelData.game + "）"
                        checked: rowBox.modelData.enabled
                        enabled: !root.running
                        onClicked: {
                            // QVariantList 元素值语义：必须整体重建数组（同 setSwitch）
                            var next = []
                            for (var i = 0; i < root.flows.length; i++) {
                                var row = root.flows[i]
                                if (row.flow_key === rowBox.modelData.flow_key) {
                                    row.enabled = checked
                                }
                                next.push(row)
                            }
                            root.flows = next
                            root.switchesChanged(root._collectPayload())
                        }
                    }

                    HusCheckBox {
                        objectName: "periodicCloseSwitch_" + rowBox.modelData.flow_key
                        text: "跑完关游戏"
                        checked: rowBox.modelData.close_on_finish === true
                        enabled: !root.running
                        onClicked: {
                            var next = []
                            for (var i = 0; i < root.flows.length; i++) {
                                var row = root.flows[i]
                                if (row.flow_key === rowBox.modelData.flow_key) {
                                    row.close_on_finish = checked
                                }
                                next.push(row)
                            }
                            root.flows = next
                            root.closeSwitchesChanged(root._collectClosePayload())
                        }
                    }
                }

                HusText {
                    objectName: "periodicStatus_" + rowBox.modelData.flow_key
                    Layout.fillWidth: true
                    Layout.leftMargin: 28      // 与上面的勾选框文字对齐
                    visible: root.statusTextFor(rowBox.modelData) !== ""
                    text: root.statusTextFor(rowBox.modelData)
                    color: root.statusColor(rowBox.modelData.status_kind)
                    font.pixelSize: root.fsPx(11)
                    wrapMode: Text.Wrap
                }
            }
        }

        // ── 外部脚本周期监控（只读，2026-12-26）──
        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 1
            Layout.topMargin: 6
            Layout.bottomMargin: 2
            color: Theme.hairline
            visible: root.flows.length > 0 && root.externalItems.length > 0
        }

        HusText {
            objectName: "externalPeriodicHeader"
            text: "外部脚本周期监控（只读）"
            font.pixelSize: root.fsPx(13)
            font.bold: true
            visible: root.externalItems.length > 0
        }

        HusText {
            text: "由外部脚本（三月七 / OneDragon / ok-sp）在各自一条龙中执行，此处只读状态并与批次巡检/日报同源；开关请在「游戏一条龙配置」页调整。"
            font.pixelSize: root.fsPx(12)
            color: Theme.textSecondary
            wrapMode: Text.Wrap
            Layout.fillWidth: true
            visible: root.externalItems.length > 0
        }

        Repeater {
            id: extRep
            model: root.externalItems

            ColumnLayout {
                id: extBox
                required property var modelData
                Layout.fillWidth: true
                spacing: 2

                HusText {
                    objectName: "externalPeriodic_" + extBox.modelData.key
                    Layout.fillWidth: true
                    elide: Text.ElideRight
                    text: "[" + (extBox.modelData.cycle || "外部") + "] " + (extBox.modelData.label || "")
                    font.pixelSize: root.fsPx(13)
                    color: Theme.text
                }

                HusText {
                    objectName: "externalPeriodicStatus_" + extBox.modelData.key
                    Layout.fillWidth: true
                    Layout.leftMargin: 14
                    visible: root.statusTextFor(extBox.modelData) !== ""
                    text: root.statusTextFor(extBox.modelData)
                    color: root.statusColor(extBox.modelData.status_kind)
                    font.pixelSize: root.fsPx(11)
                    wrapMode: Text.Wrap
                }
            }
        }
    }
}
