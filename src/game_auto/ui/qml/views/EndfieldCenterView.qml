import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import HuskarUI.Basic
import "../components"

// 终末地数据中心 + 森空岛签到
// 抽卡分析已并入统一「抽卡记录」页（GachaView.qml），本页不再重复展示
Item {
    id: root
    readonly property real fs: Application.window ? Application.window.fontScale : 1
    function fsPx(base) { return Math.max(12, Math.round(base * root.fs)) }

    // ── Data center state ──
    property var queryResult: ({})
    property bool showEndfieldRaw: false
    property bool showProtocolPanel: false
    property string efSection: "overview"

    readonly property bool isSklandResult: (root.queryResult.query_type || "") === "skland"
    readonly property var sklandData: root.isSklandResult ? (root.queryResult.data || {}) : ({})
    readonly property var snapshot: root.sklandData.snapshot || ({})
    readonly property bool hasSnapshot: !!(root.snapshot.profile && root.snapshot.profile.name)
    readonly property bool hasResult: root.queryResult.query_type !== undefined
    readonly property string resultTypeLabel: {
        var t = root.queryResult.query_type || ""
        if (t === "skland") return "森空岛"
        return t
    }

    function pickSection(name, protoType) {
        root.efSection = name
        if (root.hasSnapshot) return
        if (protoType) bridge.queryEndfieldCenter(protoType)
    }

    readonly property var sectionGroups: [
        { title: "数据", items: [
            { key: "overview",  label: "便笺总览",   icon: HusIcon.ProfileOutlined,     proto: "note" },
            { key: "chars",     label: "干员练度",   icon: HusIcon.TeamOutlined,        proto: "search_chars" },
            { key: "spaceship", label: "帝江号建设", icon: HusIcon.RocketOutlined,      proto: "spaceship" },
            { key: "domain",    label: "地区建设",   icon: HusIcon.EnvironmentOutlined, proto: "domain" }
        ]},
        { title: "成就", items: [
            { key: "achieve", label: "成就奖章", icon: HusIcon.TrophyOutlined, proto: "achieve" },
            { key: "season",  label: "赛季挑战", icon: HusIcon.FlagOutlined,   proto: "" }
        ]},
        { title: "签到 / 原始", items: [
            { key: "sign", label: "签到日历", icon: HusIcon.CalendarOutlined, proto: "" },
            { key: "raw",  label: "原始数据", icon: HusIcon.CodeOutlined,     proto: "" }
        ]}
    ]

    function sectionBadge(key) {
        if (!root.hasSnapshot) return ""
        var s = root.snapshot
        if (key === "overview") {
            var st = s.stamina || ({})
            return st.total ? ("体力 " + (st.cur || 0) + "/" + st.total) : ""
        }
        if (key === "chars") {
            var chars = s.chars || ({})
            return chars.count ? (chars.count + " 名") : ""
        }
        if (key === "spaceship") {
            var ship = s.spaceship || ({})
            return ship.room_count ? (ship.room_count + " 舱室 · 派驻 " + (ship.char_count || 0)) : ""
        }
        if (key === "domain") {
            var domains = s.domains || []
            return domains.length ? (domains.length + " 个地区") : ""
        }
        if (key === "achieve") {
            var ach = s.achieve || ({})
            return ach.count ? (ach.count + " 枚") : ""
        }
        if (key === "season") {
            var seasons = (s.season || ({})).seasons || []
            return seasons.length ? ("赛季星 " + (seasons[0].stars || 0)) : ""
        }
        if (key === "sign") {
            var att = s.attendance || ({})
            return att.cycle_total > 0 ? ((att.cycle_done || 0) + " / " + att.cycle_total) : ""
        }
        return key === "raw" ? "JSON" : ""
    }

    function sectionDetail(key) {
        if (!root.hasSnapshot) return ""
        var s = root.snapshot
        if (key === "achieve") {
            var ach = s.achieve || ({})
            var parts = []
            if (ach.plated > 0) parts.push("镀层 " + ach.plated)
            parts.push((ach.categories || []).length + " 类奖章")
            return parts.join(" · ")
        }
        if (key === "season") {
            var seasons = (s.season || ({})).seasons || []
            if (!seasons.length) return ""
            var cur = seasons[0]
            return (cur.week || "本周") + " · 本周星 " + (cur.week_stars || 0)
        }
        if (key === "sign") {
            var att = s.attendance || ({})
            if (!att.cycle_total) return ""
            var text = att.has_today ? "今日已签" : "今日未签"
            if (att.latest_reward) text += " · 最近奖励 " + att.latest_reward
            return text
        }
        return key === "raw" ? "接口原文，体积较大" : ""
    }

    Component.onCompleted: {
        bridge.loadCredentials()
        bridge.loadEndfieldSklandCache()
    }

    property double _lastVisibleTs: 0
    onVisibleChanged: {
        if (visible && Date.now() - _lastVisibleTs > 30000) {
            _lastVisibleTs = Date.now()
            bridge.loadCredentials()
            bridge.loadEndfieldSklandCache()
        }
    }

    Connections {
        target: bridge
        function onCredentialsChanged(jsonStr) {
            try {
                var creds = JSON.parse(jsonStr || "{}")
                var proto = creds.endfield_protocol || {}
                if (proto.api_key) apikeyInput.text = proto.api_key
                if (proto.framework_token) frameworkTokenInput.text = proto.framework_token
                if (proto.role_id) roleIdInput.text = proto.role_id
                if (proto.server_id) serverIdInput.text = proto.server_id

                var sk = creds.skendfield_sign || {}
                if (sk.token) skendfieldTokenInput.text = sk.token
                skendfieldStartupCheck.checked = !!sk.startup_sign
                var skBrowser = String(sk.browser || "edge")
                for (var sbi = 0; sbi < skendfieldBrowserSelect.model.count; sbi++) {
                    if (skendfieldBrowserSelect.model.get(sbi).value === skBrowser) {
                        skendfieldBrowserSelect.currentIndex = sbi
                        break
                    }
                }
            } catch (e) { /* ignore */ }
        }
        function onEndfieldQueryResultChanged(jsonStr) {
            try { root.queryResult = JSON.parse(jsonStr || "{}") } catch (e) { root.queryResult = ({}) }
        }
    }

    ScrollView {
        anchors.fill: parent
        clip: true
        contentWidth: availableWidth

        ColumnLayout {
            width: parent.width
            spacing: 14

            // ── 数据中心查询卡 ──
            HusCard {
                Layout.fillWidth: true
                padding: 18

                contentItem: ColumnLayout {
                    spacing: 12

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 12

                        Rectangle {
                            Layout.preferredWidth: 38
                            Layout.preferredHeight: 38
                            Layout.alignment: Qt.AlignVCenter
                            radius: 10
                            color: Theme.bgSelected
                            border.color: "#bbf7d0"
                            border.width: 1

                            HusIconText {
                                anchors.centerIn: parent
                                iconSource: HusIcon.CloudServerOutlined
                                iconSize: 19
                                color: Theme.accent
                            }
                        }

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 2

                            RowLayout {
                                spacing: 8
                                HusText {
                                    text: "终末地数据中心"
                                    font.pixelSize: root.fsPx(20)
                                    font.bold: true
                                    color: Theme.text
                                }
                                HusTag {
                                    visible: root.hasSnapshot
                                    text: "已载入快照"
                                    tagState: HusTag.State_Success
                                }
                            }
                            HusText {
                                text: "默认走森空岛官方 API，复用下方「森空岛签到」Token；一次查询拉回便笺/干员/帝江号/地区/成就/赛季/签到全部数据。"
                                font.pixelSize: root.fsPx(12)
                                color: Theme.textSecondary
                                elide: Text.ElideRight
                                Layout.fillWidth: true
                            }
                        }

                        HusButton {
                            text: "清空结果"
                            type: HusButton.Type_Outlined
                            enabled: root.hasResult
                            onClicked: {
                                root.queryResult = ({})
                                root.efSection = "overview"
                            }
                        }
                        HusButton {
                            text: root.hasSnapshot ? "刷新数据" : "查询每日数据"
                            type: HusButton.Type_Primary
                            enabled: !bridge.isRunning
                            onClicked: bridge.queryEndfieldSkland()
                        }
                    }

                    Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.hairline }

                    // ── 分区入口（官方数据，本地快照）──
                    HusText {
                        text: "分区入口只在已缓存的快照上切换视图，不重复请求；没有快照时，数据类分区会回退到下方第三方协议终端。"
                        font.pixelSize: Math.max(11, root.fsPx(11))
                        color: Theme.textTertiary
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }

                    Repeater {
                        model: root.sectionGroups

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            HusText {
                                Layout.preferredWidth: 68
                                text: modelData.title
                                font.pixelSize: root.fsPx(12)
                                font.bold: true
                                color: Theme.textSecondary
                                verticalAlignment: Text.AlignVCenter
                            }

                            Repeater {
                                model: modelData.items

                                SklandSectionTile {
                                    Layout.fillWidth: true
                                    label: modelData.label
                                    iconSource: modelData.icon
                                    detail: root.sectionDetail(modelData.key)
                                    badge: root.sectionBadge(modelData.key)
                                    selected: root.efSection === modelData.key
                                    enabled: !bridge.isRunning
                                    onClicked: root.pickSection(modelData.key, modelData.proto || "")
                                }
                            }
                        }
                    }

                    // ── 查询结果区 ──
                    Rectangle {
                        Layout.fillWidth: true
                        visible: root.hasResult
                        Layout.preferredHeight: resultColumn.implicitHeight + 22
                        color: root.queryResult.success ? Theme.successSoft : Theme.dangerSoft
                        radius: 10
                        border.color: root.queryResult.success ? "#bbf7d0" : "#fecaca"
                        border.width: 1

                        ColumnLayout {
                            id: resultColumn
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: parent.top
                            anchors.leftMargin: 12
                            anchors.rightMargin: 12
                            anchors.topMargin: 12
                            spacing: 10

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8

                                HusIconText {
                                    iconSource: root.queryResult.success
                                                ? HusIcon.CheckCircleOutlined
                                                : HusIcon.CloseCircleOutlined
                                    iconSize: 15
                                    color: root.queryResult.success ? Theme.success : Theme.danger
                                }
                                HusText {
                                    text: root.resultTypeLabel + (root.queryResult.success ? " 查询成功" : " 查询失败")
                                    font.pixelSize: root.fsPx(14)
                                    font.bold: true
                                    color: root.queryResult.success ? Theme.accentStrong : Theme.danger
                                }
                                HusText {
                                    visible: !!(root.queryResult.cached_at)
                                    text: {
                                        var t = root.queryResult.cached_at
                                        if (!t) return ""
                                        var d = new Date(t * 1000)
                                        var hh = ("0" + d.getHours()).slice(-2)
                                        var mm = ("0" + d.getMinutes()).slice(-2)
                                        return "· 更新于 " + hh + ":" + mm
                                    }
                                    font.pixelSize: Math.max(11, root.fsPx(11))
                                    color: Theme.textSecondary
                                }
                                Item { Layout.fillWidth: true }
                                HusButton {
                                    visible: root.isSklandResult && root.queryResult.success
                                    text: "刷新"
                                    type: HusButton.Type_Text
                                    enabled: !bridge.isRunning
                                    onClicked: bridge.queryEndfieldSkland()
                                }
                            }

                            HusText {
                                text: root.queryResult.message || ""
                                font.pixelSize: root.fsPx(12)
                                color: Theme.text
                                wrapMode: Text.Wrap
                                Layout.fillWidth: true
                                visible: !!(root.queryResult.message) && !root.isSklandResult
                            }

                            // ── 森空岛官方 API：分区面板 ──
                            Rectangle {
                                Layout.fillWidth: true
                                visible: root.isSklandResult && root.queryResult.success === true
                                color: Theme.bgSurface
                                radius: 8
                                border.color: Theme.border
                                border.width: 1
                                Layout.preferredHeight: sklandColumn.implicitHeight + 16

                                ColumnLayout {
                                    id: sklandColumn
                                    anchors.left: parent.left
                                    anchors.right: parent.right
                                    anchors.top: parent.top
                                    anchors.leftMargin: 8
                                    anchors.rightMargin: 8
                                    anchors.topMargin: 8
                                    spacing: 10

                                    EndfieldSklandPanel {
                                        id: sklandPanel
                                        objectName: "efSklandPanel"
                                        Layout.fillWidth: true
                                        visible: root.efSection !== "raw"
                                        snap: root.snapshot
                                        section: root.efSection
                                    }

                                    Loader {
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: 380
                                        active: root.efSection === "raw"
                                        visible: active
                                        sourceComponent: sklandRawView
                                    }
                                    Component {
                                        id: sklandRawView
                                        ScrollView {
                                            anchors.fill: parent
                                            clip: true
                                            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff

                                            HusText {
                                                text: {
                                                    try {
                                                        var d = root.sklandData.raw
                                                        if (d === null || d === undefined) return "无原始数据"
                                                        return JSON.stringify(d, null, 2)
                                                    } catch (e) {
                                                        return String(root.sklandData.raw || "")
                                                    }
                                                }
                                                font.family: "Consolas, Monaco, monospace"
                                                font.pixelSize: Math.max(11, Math.round(11 * root.fs))
                                                color: Theme.text
                                                wrapMode: Text.WrapAnywhere
                                            }
                                        }
                                    }
                                }
                            }

                            // ── 其他查询类型（协议终端）：通用原始结果 ──
                            Loader {
                                Layout.fillWidth: true
                                Layout.preferredHeight: 240
                                active: !root.isSklandResult && root.queryResult.data !== null && root.queryResult.data !== undefined
                                visible: active
                                sourceComponent: genericRawView
                            }
                            Component {
                                id: genericRawView
                                ScrollView {
                                    anchors.fill: parent
                                    clip: true
                                    ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                                    HusText {
                                        text: {
                                            try {
                                                var d = root.queryResult.data
                                                if (d === null || d === undefined) return ""
                                                return JSON.stringify(d, null, 2)
                                            } catch (e) {
                                                return String(root.queryResult.data || "")
                                            }
                                        }
                                        font.family: "Consolas, Monaco, monospace"
                                        font.pixelSize: Math.max(11, Math.round(11 * root.fs))
                                        color: Theme.text
                                        wrapMode: Text.WrapAnywhere
                                    }
                                }
                            }
                        }
                    }
                }
            }

            // ── 双栏：森空岛签到 + 第三方协议终端（折叠）──
            GridLayout {
                Layout.fillWidth: true
                columns: root.width >= 1020 ? 2 : 1
                columnSpacing: 14
                rowSpacing: 14

                // 左：森空岛签到
                HusCard {
                    Layout.fillWidth: true
                    Layout.preferredWidth: 1
                    Layout.alignment: Qt.AlignTop
                    padding: 16

                    contentItem: ColumnLayout {
                        spacing: 10

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 10

                            Rectangle {
                                Layout.preferredWidth: 30
                                Layout.preferredHeight: 30
                                radius: 8
                                color: Theme.bgSelected
                                border.color: "#bbf7d0"
                                border.width: 1

                                HusIconText {
                                    anchors.centerIn: parent
                                    iconSource: HusIcon.CheckCircleOutlined
                                    iconSize: 15
                                    color: Theme.accent
                                }
                            }
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 1
                                HusText {
                                    text: "森空岛签到"
                                    font.pixelSize: root.fsPx(15)
                                    font.bold: true
                                    color: Theme.text
                                }
                                HusText {
                                    text: "凭据同时用于上方官方数据中心查询"
                                    font.pixelSize: Math.max(11, root.fsPx(11))
                                    color: Theme.textSecondary
                                }
                            }
                        }

                        CredentialInput {
                            id: skendfieldTokenInput
                            Layout.fillWidth: true
                            placeholderText: "粘贴 Token..."
                            onEditingFinished: bridge.saveCredential("skendfield_sign", "token", text)
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            HusSelect {
                                id: skendfieldBrowserSelect
                                Layout.preferredWidth: 150
                                clearEnabled: false
                                model: ListModel {
                                    ListElement { label: "Microsoft Edge"; value: "edge" }
                                    ListElement { label: "Google Chrome"; value: "chrome" }
                                    ListElement { label: "Brave"; value: "brave" }
                                }
                                currentIndex: 0
                                onActivated: bridge.saveCredential("skendfield_sign", "browser", model.get(currentIndex).value)
                            }
                            HusButton {
                                text: "打开登录页"
                                type: HusButton.Type_Outlined
                                onClicked: bridge.openSklandLoginPage()
                            }
                            HusButton {
                                text: "从浏览器抓取"
                                type: HusButton.Type_Outlined
                                enabled: !bridge.isRunning
                                onClicked: bridge.fetchSklandToken(
                                    skendfieldBrowserSelect.model.get(skendfieldBrowserSelect.currentIndex).value)
                            }
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            HusSelect {
                                id: skendfieldServerSelect
                                Layout.preferredWidth: 130
                                clearEnabled: false
                                model: ListModel {
                                    ListElement { label: "国服 (CN)"; value: "cn" }
                                    ListElement { label: "国际服"; value: "global" }
                                }
                                currentIndex: 0
                                onActivated: {
                                    var v = model.get(currentIndex).value
                                    bridge.saveCredential("skendfield_sign", "server", v)
                                }
                            }
                            HusButton {
                                text: "执行签到"
                                type: HusButton.Type_Primary
                                enabled: !bridge.isRunning
                                onClicked: {
                                    if (skendfieldTokenInput.text.length > 0) {
                                        bridge.saveCredential("skendfield_sign", "token", skendfieldTokenInput.text)
                                    }
                                    bridge.runSkendfieldSign()
                                }
                            }
                            Item { Layout.fillWidth: true }
                            HusCheckBox {
                                id: skendfieldStartupCheck
                                text: "启动时自动签到"
                                checked: false
                                onClicked: bridge.saveCredentialBool("skendfield_sign", "startup_sign", checked)
                            }
                        }
                    }
                }

                // 右：第三方协议终端（折叠）
                HusCard {
                    Layout.fillWidth: true
                    Layout.preferredWidth: 1
                    Layout.alignment: Qt.AlignTop
                    padding: 16

                    contentItem: ColumnLayout {
                        spacing: 10

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 10

                            Rectangle {
                                Layout.preferredWidth: 30
                                Layout.preferredHeight: 30
                                radius: 8
                                color: Theme.bgSubtle
                                border.color: Theme.border
                                border.width: 1

                                HusIconText {
                                    anchors.centerIn: parent
                                    iconSource: HusIcon.ApiOutlined
                                    iconSize: 15
                                    color: Theme.textSecondary
                                }
                            }

                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 1
                                RowLayout {
                                    spacing: 6
                                    HusText {
                                        text: "第三方协议终端"
                                        font.pixelSize: root.fsPx(15)
                                        font.bold: true
                                        color: Theme.text
                                    }
                                    HusTag {
                                        text: "可选"
                                        tagState: HusTag.State_Default
                                    }
                                }
                                HusText {
                                    text: "end.shallow.ink 备用通道（官方森空岛不可用时使用）"
                                    font.pixelSize: Math.max(11, root.fsPx(11))
                                    color: Theme.textSecondary
                                    elide: Text.ElideRight
                                    Layout.fillWidth: true
                                }
                            }

                            HusButton {
                                text: root.showProtocolPanel ? "收起" : "展开"
                                type: HusButton.Type_Outlined
                                onClicked: root.showProtocolPanel = !root.showProtocolPanel
                            }
                        }

                        ColumnLayout {
                            Layout.fillWidth: true
                            visible: root.showProtocolPanel
                            spacing: 10

                            CredentialInput {
                                id: apikeyInput
                                Layout.fillWidth: true
                                placeholderText: "API Key（协议终端，可选）..."
                                onEditingFinished: bridge.saveCredential("endfield_protocol", "api_key", text)
                            }
                            CredentialInput {
                                id: frameworkTokenInput
                                Layout.fillWidth: true
                                placeholderText: "Framework Token..."
                                onEditingFinished: bridge.saveCredential("endfield_protocol", "framework_token", text)
                            }

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                HusInput {
                                    id: roleIdInput
                                    Layout.fillWidth: true
                                    placeholderText: "Role ID..."
                                    onEditingFinished: bridge.saveCredential("endfield_protocol", "role_id", text)
                                }
                                HusInput {
                                    id: serverIdInput
                                    Layout.fillWidth: true
                                    placeholderText: "Server ID..."
                                    onEditingFinished: bridge.saveCredential("endfield_protocol", "server_id", text)
                                }
                            }

                            GridLayout {
                                Layout.fillWidth: true
                                columns: 4
                                rowSpacing: 6
                                columnSpacing: 6

                                HusButton {
                                    Layout.fillWidth: true
                                    text: "便笺查询"; type: HusButton.Type_Outlined
                                    enabled: !bridge.isRunning
                                    onClicked: bridge.queryEndfieldCenter("note")
                                }
                                HusButton {
                                    Layout.fillWidth: true
                                    text: "理智查询"; type: HusButton.Type_Outlined
                                    enabled: !bridge.isRunning
                                    onClicked: bridge.queryEndfieldCenter("stamina")
                                }
                                HusButton {
                                    Layout.fillWidth: true
                                    text: "干员查询"; type: HusButton.Type_Outlined
                                    enabled: !bridge.isRunning
                                    onClicked: bridge.queryEndfieldCenter("search_chars")
                                }
                                HusButton {
                                    Layout.fillWidth: true
                                    text: "帝江号建设"; type: HusButton.Type_Outlined
                                    enabled: !bridge.isRunning
                                    onClicked: bridge.queryEndfieldCenter("spaceship")
                                }
                                HusButton {
                                    Layout.fillWidth: true
                                    text: "地区建设"; type: HusButton.Type_Outlined
                                    enabled: !bridge.isRunning
                                    onClicked: bridge.queryEndfieldCenter("domain")
                                }
                                HusButton {
                                    Layout.fillWidth: true
                                    text: "抽卡统计"; type: HusButton.Type_Outlined
                                    enabled: !bridge.isRunning
                                    onClicked: bridge.queryEndfieldCenter("gacha_stats")
                                }
                                HusButton {
                                    Layout.fillWidth: true
                                    text: "抽卡账号"; type: HusButton.Type_Outlined
                                    enabled: !bridge.isRunning
                                    onClicked: bridge.queryEndfieldCenter("gacha_accounts")
                                }
                                HusButton {
                                    Layout.fillWidth: true
                                    text: "成就查询"; type: HusButton.Type_Outlined
                                    enabled: !bridge.isRunning
                                    onClicked: bridge.queryEndfieldCenter("achieve")
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
