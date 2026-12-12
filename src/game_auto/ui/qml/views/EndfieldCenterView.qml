import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import HuskarUI.Basic
import "../components"

// Endfield Data Center + Skendfield Sign view
// 抽卡分析已并入统一「抽卡记录」页（GachaView.qml），本页不再重复展示
//
// 数据来源（2026-12-12 起）：森空岛官方 API 的 card/detail 一次就返回便笺 / 体力 /
// 干员 / 帝江号 / 地区建设 / 成就 / 赛季挑战 / 签到日历全部数据，bridge 把它整理成
// data.snapshot（见 clients/skendfield_data.build_endfield_snapshot）。本页的 8 个
// 分区按钮只在已缓存的快照上切视图，**不发网络请求**；没有快照时才回退到第三方协议
// 终端（需要 api_key，已收进下方「第三方协议终端」折叠卡）。
Item {
    id: root
    readonly property real fs: Application.window ? Application.window.fontScale : 1

    // 中文小字在窄窗口下会被 fontScale 压糊，物理下限钉在 12px
    function fsPx(base) { return Math.max(12, Math.round(base * root.fs)) }

    // ── Data center state ──
    property var queryResult: ({})
    property bool showEndfieldRaw: false      // 旧字段保留（协议终端的原始 JSON 折叠）
    property bool showProtocolPanel: false    // 第三方协议终端是否展开
    property string efSection: "overview"     // overview/chars/spaceship/domain/achieve/season/sign/raw

    readonly property bool isSklandResult: (root.queryResult.query_type || "") === "skland"
    // 始终返回对象（null 改为 {}），避免未查询时子项绑定解引用 null 抛 TypeError；
    // 卡片可见性仍由 isSklandResult 控制，此处只影响数据访问安全性。
    readonly property var sklandData: root.isSklandResult ? (root.queryResult.data || {}) : ({})
    readonly property var snapshot: root.sklandData.snapshot || ({})
    readonly property bool hasSnapshot: !!(root.snapshot.profile && root.snapshot.profile.name)
    readonly property bool hasResult: root.queryResult.query_type !== undefined
    // 结果标题里的来源名：skland 是内部标识，界面上要显示"森空岛"
    readonly property string resultTypeLabel: {
        var t = root.queryResult.query_type || ""
        if (t === "skland") return "森空岛"
        return t
    }

    // 分区切换：有官方快照就切页内视图（离线、秒开）；没有就回退协议终端对应类型。
    // 赛季/签到/原始数据没有协议等价物，无数据时只切视图，面板自己显示空态提示。
    function pickSection(name, protoType) {
        root.efSection = name
        if (root.hasSnapshot) return
        if (protoType) bridge.queryEndfieldCenter(protoType)
    }

    // 分区入口按「数据 / 成就 / 签到」三组平铺；proto 是没有快照时回退的协议终端查询类型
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

    // 分区块右侧的摘要：全部取自已缓存快照，没有快照就留空（别拿 0 误导）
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

    // 宽块（成就 / 签到组）中段的摘要，同样只取快照里已有的数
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
        bridge.loadEndfieldSklandCache()   // 进页面即时展示上次缓存，过期才后台刷新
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
            } catch(e) { /* ignore */ }
        }
        function onEndfieldQueryResultChanged(jsonStr) {
            try { root.queryResult = JSON.parse(jsonStr || "{}") } catch(e) { root.queryResult = ({}) }
        }
    }

    ScrollView {
        anchors.fill: parent
        clip: true
        contentWidth: availableWidth

        ColumnLayout {
            width: parent.width
            spacing: 14

            // ── 数据中心查询 ──
            HusCard {
                Layout.fillWidth: true
                title: "📡 终末地数据中心"
                padding: 16

                contentItem: ColumnLayout {
                    spacing: 10

                    // ── 默认方式：森空岛官方 API ──
                    // 复用下方「森空岛签到」已填的 Token，无需额外注册
                    HusText {
                        text: "默认走森空岛官方 API，复用下方「森空岛签到」已填的 Token，无需额外注册。"
                              + "一次查询会把便笺/体力/干员/帝江号/地区建设/成就/赛季/签到全部拉回来，"
                              + "下方分区按钮直接切换，不再重复请求。"
                        font.pixelSize: Math.round(12 * root.fs)
                        color: "#71717a"
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        HusButton {
                            text: root.hasSnapshot ? "刷新数据（森空岛）" : "查询每日数据（森空岛）"
                            type: HusButton.Type_Primary
                            enabled: !bridge.isRunning
                            onClicked: bridge.queryEndfieldSkland()
                        }
                        HusButton {
                            text: "清空结果"
                            type: HusButton.Type_Text
                            enabled: root.hasResult
                            onClicked: {
                                root.queryResult = ({})
                                root.efSection = "overview"
                            }
                        }
                        Item { Layout.fillWidth: true }
                    }

                    Rectangle { Layout.fillWidth: true; height: 1; color: "#e4e4e7" }

                    // ── 分区入口（官方数据，本地快照；自绘块，按组平铺）──
                    HusText {
                        text: "分区入口只在已缓存的快照上切换视图，不重复请求；"
                              + "没有快照时，数据类分区会回退到下方第三方协议终端。"
                        font.pixelSize: root.fsPx(11)
                        color: "#a1a1aa"
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }

                    Repeater {
                        model: root.sectionGroups

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            HusText {
                                Layout.preferredWidth: 64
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
                        // 注意：本矩形是 HusCard contentItem(ColumnLayout) 的布局子项，
                        // 直接用 height: 会被布局忽略并改用 implicitHeight(矩形默认 0)，
                        // 导致结果卡塌缩、内容溢出到下方签到卡之下。必须用 Layout.preferredHeight。
                        Layout.preferredHeight: resultColumn.implicitHeight + 20
                        color: root.queryResult.success ? "#ecfdf5" : "#fef2f2"
                        radius: 8
                        border.color: root.queryResult.success ? "#16a34a" : "#dc2626"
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

                            // ── 结果标题 ──
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8

                                HusText {
                                    text: root.queryResult.success ? "✓ " + root.resultTypeLabel + " 查询成功"
                                          : "✗ " + root.resultTypeLabel + " 查询失败"
                                    font.pixelSize: Math.round(14 * root.fs); font.bold: true
                                    color: root.queryResult.success ? "#16a34a" : "#dc2626"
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

                            // ── 缓存更新时间提示 ──
                            HusText {
                                Layout.fillWidth: true
                                visible: !!(root.queryResult.cached_at)
                                text: {
                                    var t = root.queryResult.cached_at
                                    if (!t) return ""
                                    var d = new Date(t * 1000)
                                    var hh = ("0" + d.getHours()).slice(-2)
                                    var mm = ("0" + d.getMinutes()).slice(-2)
                                    return "📦 数据更新于 " + hh + ":" + mm + " · 过期后自动刷新，也可点上方「刷新数据」"
                                }
                                font.pixelSize: Math.round(11 * root.fs)
                                color: "#71717a"
                                wrapMode: Text.Wrap
                            }

                            // ── 失败/提示消息 ──
                            HusText {
                                text: root.queryResult.message || ""
                                font.pixelSize: Math.round(12 * root.fs)
                                color: "#27272a"
                                wrapMode: Text.Wrap
                                Layout.fillWidth: true
                                visible: !!(root.queryResult.message) && !root.isSklandResult
                            }

                            // ── 森空岛官方 API：分区面板 ──
                            Rectangle {
                                Layout.fillWidth: true
                                visible: root.isSklandResult && root.queryResult.success === true
                                color: "#ffffff"
                                radius: 6
                                border.color: "#d4d4d8"
                                border.width: 1
                                // 同上：布局子项必须用 Layout.preferredHeight 跟随内容高度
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
                                        objectName: "efSklandPanel"   // 离屏套件用 findChild 定位
                                        Layout.fillWidth: true
                                        visible: root.efSection !== "raw"
                                        snap: root.snapshot
                                        section: root.efSection
                                    }

                                    // 原始数据（分区按钮里的「原始数据」）
                                    // 用 Loader 门控而不是 visible：JSON.stringify 几百 KB 的
                                    // 对象只在真的切到「原始数据」时才算，并把 ScrollBar 附加
                                    // 属性的初始化推迟到可见之后（不可见时 ScrollBar.horizontal
                                    // 还是 null，直接写 policy 会报 "Cannot set properties on
                                    // horizontal as it is null"）。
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
                                                    } catch(e) {
                                                        return String(root.sklandData.raw || "")
                                                    }
                                                }
                                                font.family: "Consolas, Monaco, monospace"
                                                font.pixelSize: Math.round(11 * root.fs)
                                                color: "#27272a"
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
                                            } catch(e) {
                                                return String(root.queryResult.data || "")
                                            }
                                        }
                                        font.family: "Consolas, Monaco, monospace"
                                        font.pixelSize: Math.round(11 * root.fs)
                                        color: "#27272a"
                                        wrapMode: Text.WrapAnywhere
                                    }
                                }
                            }
                        }
                    }
                }
            }

            // ── 第三方协议终端（折叠，默认收起）──
            // 官方 API 已覆盖便笺/体力/干员/帝江号/地区建设/成就；这里保留给
            // end.shallow.ink 的 api_key 用户（抽卡统计/账号等官方 zonai 没有的查询）。
            HusCard {
                Layout.fillWidth: true
                title: "🔧 第三方协议终端（可选）"
                padding: 16

                contentItem: ColumnLayout {
                    spacing: 10

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10

                        HusText {
                            Layout.fillWidth: true
                            text: "第三方协议终端（end.shallow.ink），需自行注册 API Key；"
                                  + "官方森空岛接口不可用时才需要配置。"
                            font.pixelSize: Math.round(12 * root.fs)
                            color: "#a1a1aa"
                            wrapMode: Text.Wrap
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
                            spacing: 10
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

                        // 协议终端查询入口（与 Flet 版 8 个 query_type 对齐）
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

            // ── 森空岛签到 ──
            HusCard {
                Layout.fillWidth: true
                title: "✅ 森空岛签到"
                padding: 16

                contentItem: ColumnLayout {
                    spacing: 10

                    CredentialInput {
                        id: skendfieldTokenInput
                        Layout.fillWidth: true
                        placeholderText: "粘贴 Token..."
                        onEditingFinished: bridge.saveCredential("skendfield_sign", "token", text)
                    }

                    RowLayout {
                        spacing: 10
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
                            text: "从浏览器抓取 Token"
                            type: HusButton.Type_Outlined
                            enabled: !bridge.isRunning
                            onClicked: bridge.fetchSklandToken(
                                skendfieldBrowserSelect.model.get(skendfieldBrowserSelect.currentIndex).value)
                        }
                    }

                    RowLayout {
                        spacing: 10
                        HusSelect {
                            id: skendfieldServerSelect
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
                    }

                    HusCheckBox {
                        id: skendfieldStartupCheck
                        text: "启动时自动签到"
                        checked: false
                        onClicked: bridge.saveCredentialBool("skendfield_sign", "startup_sign", checked)
                    }

                    HusText {
                        text: "状态: 等待操作"
                        font.pixelSize: Math.round(12 * root.fs)
                        color: "#71717a"
                    }
                }
            }
        }
    }
}