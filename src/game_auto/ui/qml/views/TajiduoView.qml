import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import HuskarUI.Basic
import "../components"

// Tajiduo sign + daily task data view
Item {
    id: root
    readonly property real fs: Application.window ? Application.window.fontScale : 1

    // ── 每日任务数据 ──
    property var dailyData: ({})
    property bool dailyLoading: false

    // ── 异环角色数据（游戏名片）──
    // profileResult 是 bridge 推来的完整载荷：
    //   {ok, success, message, cached_at, warnings,
    //    data: {role_id, role_name, server_name, snapshot}}
    // 面板真正渲染的是 data.snapshot；空值一律落成 ({})，别让子项解引用 undefined
    // （否则会在控制台刷 "TypeError: Cannot read property 'profile' of undefined"）。
    property var profileResult: ({})
    property string nteSection: "overview"
    readonly property var snapshot: {
        var result = root.profileResult || ({})
        if (result.data && result.data.snapshot) return result.data.snapshot
        // 兼容：结果里直接塞快照 / 早期缓存把 snapshot 放在顶层
        if (result.snapshot) return result.snapshot
        if (result.profile) return result
        return ({})
    }
    readonly property bool hasSnapshot: !!(root.snapshot && root.snapshot.profile
                                           && root.snapshot.profile.name)

    // 分区切换只改视图，不发请求——一次查询已经把 8 个分区的数据全拉回来了
    function pickNteSection(name) { root.nteSection = name }
    function nteSectionButtonType(name) {
        return root.nteSection === name ? HusButton.Type_Primary : HusButton.Type_Outlined
    }
    // 缓存时间：cached_at 是秒时间戳；拿不到就返回空串，由 visible 兜住
    function cachedText(ts) {
        var value = Number(ts)
        if (!isFinite(value) || value <= 0) return ""
        var d = new Date(value * 1000)
        var hh = ("0" + d.getHours()).slice(-2)
        var mm = ("0" + d.getMinutes()).slice(-2)
        return (d.getMonth() + 1) + "-" + d.getDate() + " " + hh + ":" + mm
    }

    Component.onCompleted: {
        bridge.loadCredentials()
        bridge.loadNteProfileCache()   // 进页面即时展示上次缓存
    }

    property double _lastCredTs: 0
    property double _lastNteTs: 0
    onVisibleChanged: {
        if (visible && Date.now() - _lastCredTs > 30000) {
            _lastCredTs = Date.now()
            bridge.loadCredentials()
        }
        // 名片缓存与凭据同一套 30s 节流：切回来先给缓存，过期再后台刷新
        if (visible && Date.now() - _lastNteTs > 30000) {
            _lastNteTs = Date.now()
            bridge.loadNteProfileCache()
        }
    }

    Connections {
        target: bridge
        function onCredentialsChanged(jsonStr) {
            try {
                var creds = JSON.parse(jsonStr || "{}")
                var tj = creds.tajiduo_sign || {}
                if (tj.token) tajiduoTokenInput.text = tj.token
                if (tj.deviceid) tajiduoDeviceIdInput.text = tj.deviceid
                if (tj.phone) tajiduoPhoneInput.text = tj.phone
                if (tj.password) tajiduoPasswordInput.text = tj.password
                bbsSignCheck.checked = !!tj.do_bbs_signin
                gameSignCheck.checked = !!tj.do_game_signin
                browseCheck.checked = !!tj.do_browse
                likeCheck.checked = !!tj.do_like
                shareCheck.checked = !!tj.do_share
                tajiduoStartupCheck.checked = !!tj.startup_sign
            } catch(e) { /* ignore */ }
        }
        function onTajiduoDailyChanged(jsonStr) {
            try { root.dailyData = JSON.parse(jsonStr || "{}") }
            catch(e) { root.dailyData = ({}) }
            root.dailyLoading = false
        }
        function onNteProfileChanged(jsonStr) {
            try { root.profileResult = JSON.parse(jsonStr || "{}") }
            catch(e) { root.profileResult = ({}) }
        }
    }

    ScrollView {
        anchors.fill: parent
        clip: true
        contentWidth: availableWidth

        ColumnLayout {
            width: parent.width
            spacing: 14

            HusCard {
                Layout.fillWidth: true
                title: "🎯 塔吉多签到 (异环)"
                padding: 16

                contentItem: ColumnLayout {
                    spacing: 10

                    CredentialInput {
                        id: tajiduoTokenInput
                        Layout.fillWidth: true
                        placeholderText: "Token 或 Cookie..."
                        onEditingFinished: bridge.saveCredential("tajiduo_sign", "token", text)
                    }

                    // Device ID 是签到与数据查询的必需参数（Flet 版有此输入框，QML 之前漏了）
                    CredentialInput {
                        id: tajiduoDeviceIdInput
                        Layout.fillWidth: true
                        placeholderText: "Device ID（必填，抓包或 app_config.json 中已有时会自动带入）..."
                        onEditingFinished: bridge.saveCredential("tajiduo_sign", "deviceid", text)
                    }

                    CredentialInput {
                        id: tajiduoPhoneInput
                        Layout.fillWidth: true
                        placeholderText: "手机号 (Token 失效时用于自动重登)..."
                        onEditingFinished: bridge.saveCredential("tajiduo_sign", "phone", text)
                    }

                    CredentialInput {
                        id: tajiduoPasswordInput
                        Layout.fillWidth: true
                        placeholderText: "密码 (Token 失效时用于自动重登)..."
                        onEditingFinished: bridge.saveCredential("tajiduo_sign", "password", text)
                    }

                    RowLayout {
                        spacing: 10

                        CredentialInput {
                            id: tajiduoSmsCodeInput
                            Layout.fillWidth: true
                            placeholderText: "短信验证码（点「发送验证码」后填入）..."
                        }
                        HusButton {
                            text: "发送验证码"
                            type: HusButton.Type_Outlined
                            enabled: !bridge.isRunning && tajiduoPhoneInput.text.length === 11
                            onClicked: bridge.sendTajiduoSmsCode(tajiduoPhoneInput.text)
                        }
                        HusButton {
                            text: "验证码登录"
                            type: HusButton.Type_Primary
                            enabled: !bridge.isRunning && tajiduoPhoneInput.text.length === 11
                                     && tajiduoSmsCodeInput.text.length >= 4
                            onClicked: bridge.runTajiduoSmsLogin(
                                tajiduoPhoneInput.text, tajiduoSmsCodeInput.text)
                        }
                        HusButton {
                            text: "密码登录"
                            type: HusButton.Type_Outlined
                            enabled: !bridge.isRunning && tajiduoPhoneInput.text.length === 11
                                     && tajiduoPasswordInput.text.length > 0
                            onClicked: bridge.runTajiduoPasswordLogin(
                                tajiduoPhoneInput.text, tajiduoPasswordInput.text)
                        }
                    }

                    RowLayout {
                        spacing: 10
                        HusButton {
                            text: "执行签到"
                            type: HusButton.Type_Primary
                            enabled: !bridge.isRunning
                            onClicked: {
                                if (tajiduoTokenInput.text.length > 0) {
                                    bridge.saveCredential("tajiduo_sign", "token", tajiduoTokenInput.text)
                                }
                                if (tajiduoPhoneInput.text.length > 0) {
                                    bridge.saveCredential("tajiduo_sign", "phone", tajiduoPhoneInput.text)
                                }
                                if (tajiduoPasswordInput.text.length > 0) {
                                    bridge.saveCredential("tajiduo_sign", "password", tajiduoPasswordInput.text)
                                }
                                bridge.runTajiduoSign()
                            }
                        }
                    }

                    Flow {
                        spacing: 10
                        Layout.fillWidth: true
                        HusCheckBox {
                            id: bbsSignCheck
                            text: "BBS 签到"
                            checked: true
                            onClicked: bridge.saveCredentialBool("tajiduo_sign", "do_bbs_signin", checked)
                        }
                        HusCheckBox {
                            id: gameSignCheck
                            text: "游戏签到"
                            checked: true
                            onClicked: bridge.saveCredentialBool("tajiduo_sign", "do_game_signin", checked)
                        }
                        HusCheckBox {
                            id: browseCheck
                            text: "浏览任务"
                            checked: false
                            onClicked: bridge.saveCredentialBool("tajiduo_sign", "do_browse", checked)
                        }
                        HusCheckBox {
                            id: likeCheck
                            text: "点赞任务"
                            checked: false
                            onClicked: bridge.saveCredentialBool("tajiduo_sign", "do_like", checked)
                        }
                        HusCheckBox {
                            id: shareCheck
                            text: "分享任务"
                            checked: false
                            onClicked: bridge.saveCredentialBool("tajiduo_sign", "do_share", checked)
                        }
                        HusCheckBox {
                            id: tajiduoStartupCheck
                            text: "启动时签到"
                            checked: true
                            onClicked: bridge.saveCredentialBool("tajiduo_sign", "startup_sign", checked)
                        }
                    }

                    HusText {
                        text: "状态: 等待操作"
                        font.pixelSize: Math.round(12 * root.fs)
                        color: "#71717a"
                    }
                }
            }

            // ── 异环角色数据（游戏名片：一次查询拉全量，页内切分区）──
            // 数据来自 bridge 的 nteProfileChanged（复用签到卡已填的 Token + Device ID），
            // 8 个分区按钮只在已拿到的快照上切视图，**不再发网络请求**。
            HusCard {
                Layout.fillWidth: true
                title: "🎮 异环角色数据"
                padding: 16

                contentItem: ColumnLayout {
                    spacing: 10

                    HusText {
                        Layout.fillWidth: true
                        text: "复用签到的 Token + Device ID 查询异环官方游戏名片（角色练度 / 城市探索 /"
                              + "成就 / 房产 / 载具 / 抽卡），一次查询把 8 个分区全拉回来，"
                              + "下方按钮只切视图、不重复请求。"
                        font.pixelSize: Math.max(11, Math.round(12 * root.fs))
                        color: "#71717a"
                        wrapMode: Text.Wrap
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10

                        HusButton {
                            text: root.hasSnapshot ? "刷新数据" : "查询数据"
                            type: root.hasSnapshot ? HusButton.Type_Outlined : HusButton.Type_Primary
                            enabled: !bridge.isRunning
                            onClicked: bridge.queryNteProfile()
                        }
                        HusButton {
                            text: "清空结果"
                            type: HusButton.Type_Outlined
                            onClicked: {
                                root.profileResult = ({})
                                root.nteSection = "overview"
                            }
                        }
                        Item { Layout.fillWidth: true }
                        HusText {
                            visible: root.cachedText(root.profileResult.cached_at) !== ""
                            text: "📦 数据缓存于 " + root.cachedText(root.profileResult.cached_at)
                            font.pixelSize: Math.max(11, Math.round(11 * root.fs))
                            color: "#a1a1aa"
                        }
                    }

                    // ── 分区按钮（primary=当前分区，outlined=其余）──
                    GridLayout {
                        Layout.fillWidth: true
                        columns: 4
                        rowSpacing: 6
                        columnSpacing: 6

                        HusButton {
                            Layout.fillWidth: true
                            text: "总览"; type: root.nteSectionButtonType("overview")
                            onClicked: root.pickNteSection("overview")
                        }
                        HusButton {
                            Layout.fillWidth: true
                            text: "角色"; type: root.nteSectionButtonType("chars")
                            onClicked: root.pickNteSection("chars")
                        }
                        HusButton {
                            Layout.fillWidth: true
                            text: "探索"; type: root.nteSectionButtonType("areas")
                            onClicked: root.pickNteSection("areas")
                        }
                        HusButton {
                            Layout.fillWidth: true
                            text: "成就"; type: root.nteSectionButtonType("achieve")
                            onClicked: root.pickNteSection("achieve")
                        }
                        HusButton {
                            Layout.fillWidth: true
                            text: "房产"; type: root.nteSectionButtonType("estate")
                            onClicked: root.pickNteSection("estate")
                        }
                        HusButton {
                            Layout.fillWidth: true
                            text: "载具"; type: root.nteSectionButtonType("vehicles")
                            onClicked: root.pickNteSection("vehicles")
                        }
                        HusButton {
                            Layout.fillWidth: true
                            text: "抽卡"; type: root.nteSectionButtonType("gacha")
                            onClicked: root.pickNteSection("gacha")
                        }
                        HusButton {
                            Layout.fillWidth: true
                            text: "原始数据"; type: root.nteSectionButtonType("raw")
                            onClicked: root.pickNteSection("raw")
                        }
                    }

                    // ── 失败态 ──
                    Rectangle {
                        Layout.fillWidth: true
                        visible: root.profileResult.ok === false
                        Layout.preferredHeight: nteErrorColumn.implicitHeight + 20
                        color: "#fef2f2"
                        radius: 6
                        border.color: "#dc2626"
                        border.width: 1

                        ColumnLayout {
                            id: nteErrorColumn
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: parent.top
                            anchors.margins: 10
                            spacing: 4

                            HusText {
                                text: "✗ 查询失败"
                                font.pixelSize: Math.max(11, Math.round(13 * root.fs))
                                font.bold: true
                                color: "#dc2626"
                            }
                            HusText {
                                Layout.fillWidth: true
                                text: root.profileResult.message
                                      || "接口没有返回数据（Token 可能过期，或 Device ID 不对）"
                                font.pixelSize: Math.max(11, Math.round(12 * root.fs))
                                color: "#27272a"
                                wrapMode: Text.Wrap
                            }
                        }
                    }

                    // ── 结果区 ──
                    // 注意：本矩形是 HusCard contentItem(ColumnLayout) 的布局子项，
                    // 用 height: 会被布局忽略（矩形 implicitHeight 默认 0）导致内容溢出，
                    // 必须用 Layout.preferredHeight 跟随面板 implicitHeight。
                    Rectangle {
                        Layout.fillWidth: true
                        Layout.preferredHeight: nteProfilePanel.implicitHeight + 16
                        color: "#ffffff"
                        radius: 6
                        border.color: "#e4e4e7"
                        border.width: 1

                        NteProfilePanel {
                            id: nteProfilePanel
                            objectName: "nteProfilePanel"   // 离屏套件用 findChild 定位
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: parent.top
                            anchors.margins: 8
                            snap: root.snapshot
                            section: root.nteSection
                        }
                    }
                }
            }

            // ── 每日任务数据（复用签到 token + deviceid）──
            HusCard {
                Layout.fillWidth: true
                title: "📊 每日任务数据"
                padding: 16

                contentItem: ColumnLayout {
                    spacing: 10

                    HusText {
                        text: "复用签到的 Token + Device ID 查询社区每日任务进度，无需额外凭据。"
                        font.pixelSize: Math.round(12 * root.fs)
                        color: "#71717a"
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }

                    HusButton {
                        Layout.fillWidth: true
                        text: root.dailyLoading ? "查询中..." : "查询每日任务"
                        type: HusButton.Type_Primary
                        enabled: !bridge.isRunning && !root.dailyLoading
                        onClicked: {
                            root.dailyLoading = true
                            bridge.queryTajiduoDaily()
                        }
                    }

                    // 失败提示
                    Rectangle {
                        Layout.fillWidth: true
                        visible: root.dailyData.ok === false
                        height: errColumn.height + 20
                        color: "#fef2f2"
                        radius: 6
                        border.color: "#dc2626"
                        border.width: 1
                        ColumnLayout {
                            id: errColumn
                            anchors.fill: parent
                            anchors.margins: 10
                            spacing: 4
                            HusText {
                                text: "✗ 查询失败"
                                font.pixelSize: Math.round(13 * root.fs)
                                font.bold: true
                                color: "#dc2626"
                            }
                            HusText {
                                text: root.dailyData.message || ""
                                font.pixelSize: Math.round(12 * root.fs)
                                color: "#27272a"
                                wrapMode: Text.Wrap
                                Layout.fillWidth: true
                            }
                        }
                    }

                    // 任务列表（带进度条）
                    Repeater {
                        model: root.dailyData.ok === true ? (root.dailyData.items || []) : []

                        delegate: ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 4
                            required property var modelData

                            RowLayout {
                                Layout.fillWidth: true
                                HusText {
                                    text: (modelData.done ? "✓ " : "○ ") + modelData.name
                                    font.pixelSize: Math.round(13 * root.fs)
                                    color: modelData.done ? "#16a34a" : "#27272a"
                                    Layout.fillWidth: true
                                }
                                HusText {
                                    text: modelData.current + "/" + modelData.total
                                    font.pixelSize: Math.round(13 * root.fs)
                                    font.bold: true
                                    color: modelData.done ? "#16a34a" : "#d97706"
                                }
                            }

                            Rectangle {
                                Layout.fillWidth: true
                                height: 6
                                radius: 3
                                color: "#ececee"
                                Rectangle {
                                    width: modelData.total > 0
                                           ? parent.width * modelData.current / modelData.total
                                           : 0
                                    height: parent.height
                                    radius: 3
                                    color: modelData.done ? "#16a34a" : "#d97706"
                                }
                            }
                        }
                    }

                    HusText {
                        visible: root.dailyData.ok === true
                                 && (root.dailyData.items || []).length === 0
                        text: "未获取到每日任务（可能未配置或接口无数据）"
                        font.pixelSize: Math.round(12 * root.fs)
                        color: "#a1a1aa"
                    }

                    HusText {
                        visible: root.dailyData.ok === true && root.dailyData.all_done === true
                        text: "每日任务已全部完成"
                        font.pixelSize: Math.round(13 * root.fs)
                        font.bold: true
                        color: "#16a34a"
                    }
                }
            }
        }
    }
}
