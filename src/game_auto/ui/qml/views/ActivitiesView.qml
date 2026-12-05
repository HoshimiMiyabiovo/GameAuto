import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import HuskarUI.Basic
import "../components"

// 活动提醒页：展示各游戏官方公告里进行中/未来的活动与截止倒计时。
// 数据由 bridge.loadGameActivities() 回灌缓存 + refreshGameActivities() 后台抓取，
// 完整抓取一轮 2~4 分钟（米游社限速 0.75s/请求），刷新按钮按 activitiesRefreshing 防重入。
Item {
    id: root
    readonly property real fs: Application.window ? Application.window.fontScale : 1

    property var doc: ({})
    property bool loaded: false

    // 跨年安全解析 "2026-12-14 03:59"（后端保证 ISO 风格，补 T 走 JS Date）
    function parseEnd(s) {
        try { return new Date(String(s).replace(" ", "T") + ":00") } catch (e) { return null }
    }

    // 剩余天数文案：截至今日 24h 内用小时/天级紧急文案
    function remainingLabel(endStr) {
        var end = parseEnd(endStr)
        if (!end || isNaN(end.getTime())) return { text: "?", level: 0 }
        var diffMs = end.getTime() - Date.now()
        if (diffMs <= 0) return { text: "已截止", level: 0 }
        var hours = diffMs / 3600000
        if (hours <= 24) return { text: hours < 1 ? "1 小时内截止" : Math.round(hours) + " 小时后截止", level: 3 }
        var days = Math.ceil(hours / 24)
        if (days <= 3) return { text: days + " 天后截止", level: 2 }
        return { text: "剩 " + days + " 天", level: 1 }
    }

    function tagState(level) {
        // HusTag 只有 5 个枚举（无 State_Info）：紧急红 Error、临近橙 Warning、宽裕绿 Success
        if (level === 3) return HusTag.State_Error
        if (level === 2) return HusTag.State_Warning
        return HusTag.State_Success
    }

    Component.onCompleted: {
        if (!loaded) {
            loaded = true
            bridge.loadGameActivities()
        }
    }

    Connections {
        target: bridge
        function onGameActivitiesChanged(jsonStr) {
            try { root.doc = JSON.parse(jsonStr || "{}") }
            catch (e) { root.doc = ({}) }
        }
    }

    ScrollView {
        anchors.fill: parent
        clip: true
        contentWidth: availableWidth

        ColumnLayout {
            width: parent.width
            spacing: 14

            // ── 顶部：说明 + 刷新 ──
            HusCard {
                Layout.fillWidth: true
                title: "📅 活动提醒"
                padding: 16
                contentItem: ColumnLayout {
                    spacing: 8

                    HusText {
                        text: "自动抓取米游社（原神/星穹铁道/绝区零）、无限暖暖、终末地、异环（塔吉多官方号）、鸣潮（库洛官网+长图OCR）公告中的活动截止时间，按紧急程度排序。完整抓取一轮约 2~4 分钟，数据每天更新即可。"
                        font.pixelSize: Math.round(12 * root.fs)
                        color: "#71717a"
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }

                    RowLayout {
                        spacing: 10
                        HusButton {
                            text: bridge.activitiesRefreshing ? "抓取中（需 2~4 分钟）..."
                                 : (bridge.activitiesLastRequest !== "" ? "重新抓取" : "立即抓取")
                            type: HusButton.Type_Primary
                            enabled: !bridge.activitiesRefreshing
                            onClicked: bridge.refreshGameActivities()
                        }
                        HusText {
                            text: {
                                var f = root.doc.fetched_at || ""
                                if (!f) return root.doc && root.doc.sources ? "尚未抓取" : ""
                                return "更新于 " + f.replace("T", " ")
                            }
                            font.pixelSize: Math.round(12 * root.fs)
                            color: "#a1a1aa"
                        }
                    }

                    // 各来源抓取状态（failed 时附原因前 60 字）
                    Flow {
                        spacing: 6
                        Layout.fillWidth: true
                        visible: !!(root.doc.sources && Object.keys(root.doc.sources).length)

                        Repeater {
                            model: {
                                var s = root.doc.sources || {}
                                var out = []
                                for (var k in s) out.push({ name: k, status: String(s[k]) })
                                return out
                            }

                            delegate: HusTag {
                                required property var modelData
                                text: {
                                    var ok = modelData.status === "ok"
                                    return modelData.name + (ok ? " ✓" : " ✗")
                                }
                                tagState: modelData.status === "ok"
                                          ? HusTag.State_Success : HusTag.State_Error
                            }
                        }
                    }
                }
            }

            // ── 活动列表（后端已按截止时间升序）──
            Repeater {
                model: root.doc.activities || []

                delegate: HusCard {
                    required property var modelData
                    Layout.fillWidth: true
                    padding: 14

                    contentItem: ColumnLayout {
                        spacing: 6

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            HusTag {
                                text: modelData.game
                                tagState: HusTag.State_Processing
                            }

                            HusText {
                                text: modelData.title
                                font.pixelSize: Math.round(14 * root.fs)
                                font.bold: true
                                color: "#18181b"
                                elide: Text.ElideRight
                                Layout.fillWidth: true
                            }

                            HusTag {
                                text: root.remainingLabel(modelData.end).text
                                tagState: root.tagState(root.remainingLabel(modelData.end).level)
                            }
                        }

                        HusText {
                            text: {
                                var s = modelData.start || "版本更新后"
                                return "⏱ " + s + "  ~  " + modelData.end
                            }
                            font.pixelSize: Math.round(12 * root.fs)
                            color: "#52525b"
                        }

                        HusText {
                            visible: !!modelData.context
                            text: modelData.context || ""
                            font.pixelSize: Math.round(11 * root.fs)
                            color: "#a1a1aa"
                            wrapMode: Text.Wrap
                            Layout.fillWidth: true
                            maximumLineCount: 2
                            elide: Text.ElideRight
                        }
                    }
                }
            }

            // ── 空态 ──
            HusCard {
                Layout.fillWidth: true
                visible: !(root.doc.activities || []).length
                          && !bridge.activitiesRefreshing
                padding: 24
                contentItem: ColumnLayout {
                    spacing: 8
                    HusText {
                        text: "暂无进行中的活动数据"
                        font.pixelSize: Math.round(14 * root.fs)
                        color: "#52525b"
                        Layout.alignment: Qt.AlignHCenter
                    }
                    HusText {
                        text: "点上方「立即抓取」拉取官方公告（米游社限速，需 2~4 分钟）；部分游戏公告为图片，文字提取拿不到时会留空。"
                        font.pixelSize: Math.round(12 * root.fs)
                        color: "#a1a1aa"
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                        Layout.alignment: Qt.AlignHCenter
                    }
                }
            }

            // 抓取中占位
            HusCard {
                Layout.fillWidth: true
                visible: bridge.activitiesRefreshing
                padding: 24
                contentItem: HusText {
                    text: "正在抓取各游戏公告（米游社限速保护，约 2~4 分钟）…完成或失败会以通知提示。"
                    font.pixelSize: Math.round(13 * root.fs)
                    color: "#52525b"
                    wrapMode: Text.Wrap
                    Layout.fillWidth: true
                }
            }
        }
    }
}
