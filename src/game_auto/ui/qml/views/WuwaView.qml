import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import HuskarUI.Basic
import "../components"

// Wuthering Waves — Kujiequ sign + daily data
// 抽卡分析已并入统一「抽卡记录」页（GachaView.qml），本页不再重复展示
Item {
    id: root
    readonly property real fs: Application.window ? Application.window.fontScale : 1

    // 库街区每日数据（体力/活跃度/周本/深塔等）
    property var dailyData: ({})
    property bool dailyLoading: false

    // 内置 ok-ww（项目 data/okww 副本）GUI 启停状态
    property var okwwGui: ({})
    readonly property bool okwwGuiInstalled: !!okwwGui.installed
    readonly property bool okwwGuiRunning: !!okwwGui.running
    readonly property bool okwwGuiBusy: !!okwwGui.busy

    // 库街区凭据状态：token/did 已加密存入数据库，界面不回填明文
    property bool tokenConfigured: false
    property bool didConfigured: false

    function refreshBuiltinOkww() {
        var raw = bridge.getBuiltinOkwwState()
        try { root.okwwGui = JSON.parse(raw || "{}") } catch(e) { root.okwwGui = ({}) }
        // 启动/关闭过程中不要被中间态把开关拨回去，结束后再同步真实状态
        if (!root.okwwGuiBusy) builtinOkwwSwitch.checked = root.okwwGuiRunning
    }

    function toggleBuiltinOkww(on) {
        if (!bridge.setBuiltinOkwwEnabled(on)) refreshBuiltinOkww()
    }

    Component.onCompleted: {
        bridge.loadCredentials()
        bridge.loadWuwaDailyCache()
        refreshBuiltinOkww()
    }

    property double _lastVisibleTs: 0
    // 视图从隐藏→显示时按需灌凭据/缓存，30s 节流
    onVisibleChanged: {
        if (visible) {
            refreshBuiltinOkww()
            if (Date.now() - _lastVisibleTs > 30000) {
                _lastVisibleTs = Date.now()
                bridge.loadCredentials()
                bridge.loadWuwaDailyCache()
            }
        }
    }

    Timer {
        id: builtinOkwwTimer
        interval: 2500
        repeat: true
        running: root.visible
        onTriggered: root.refreshBuiltinOkww()
    }

    Connections {
        target: bridge
        function onWuwaDailyChanged(jsonStr) {
            try { root.dailyData = JSON.parse(jsonStr || "{}") } catch(e) { root.dailyData = ({}) }
            root.dailyLoading = false
        }
        function onCredentialsChanged(jsonStr) {
            try {
                var creds = JSON.parse(jsonStr || "{}")
                var wuwa = creds.wuwa_kujiequ || {}
                var profile = wuwa.profile || {}
                // token/did 已迁移到数据库加密存储，这里不回填明文，
                // 只用布尔标志提示"是否已配置"
                root.tokenConfigured = !!profile.token_configured
                root.didConfigured = !!profile.did_configured
                wuwaAutoSign.checked = !!wuwa.auto_sign
                if (wuwa.phone) wuwaPhoneInput.text = wuwa.phone
                wuwaSourceSelect.currentIndex = String(wuwa.source || "") === "h5" ? 1 : 0
            } catch(e) { /* ignore */ }
        }
    }

    ScrollView {
        anchors.fill: parent
        clip: true
        contentWidth: availableWidth

        ColumnLayout {
            width: parent.width
            spacing: 14

            // 内置 ok-ww GUI 启停（直启引擎，跳过 ok-ww.exe 管理器）
            HusCard {
                Layout.fillWidth: true
                title: "内置 ok-ww"
                padding: 16

                contentItem: ColumnLayout {
                    spacing: 10

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10

                        HusSwitch {
                            id: builtinOkwwSwitch
                            text: root.okwwGuiRunning ? "已启动" : "启动"
                            checked: false
                            loading: root.okwwGuiBusy
                            enabled: root.okwwGuiInstalled && !bridge.isRunning && !root.okwwGuiBusy
                            onClicked: root.toggleBuiltinOkww(checked)
                        }

                        HusText {
                            text: {
                                if (!root.okwwGuiInstalled) return "未找到内置安装"
                                if (root.okwwGuiBusy) return "正在处理..."
                                if (root.okwwGuiRunning)
                                    return "运行中" + (root.okwwGui.pid ? "（PID " + root.okwwGui.pid + "）" : "")
                                return "未运行"
                            }
                            font.pixelSize: Math.round(12 * root.fs)
                            color: root.okwwGuiRunning ? "#16a34a" : "#71717a"
                        }

                        Item { Layout.fillWidth: true }

                        HusText {
                            visible: !!root.okwwGui.root
                            text: root.okwwGui.root || ""
                            font.pixelSize: Math.round(11 * root.fs)
                            color: "#a1a1aa"
                            elide: Text.ElideMiddle
                            Layout.maximumWidth: Math.round(420 * root.fs)
                        }
                    }

                    HusText {
                        text: "直接拉起内置副本的 GUI 引擎（跳过 ok-ww.exe 管理器，不触发 UAC 与自动更新）；" +
                              "关闭开关即结束该引擎进程。一条龙运行中不可操作。"
                        font.pixelSize: Math.round(12 * root.fs)
                        color: "#71717a"
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }
                }
            }

            // Kujiequ sign section
            HusCard {
                Layout.fillWidth: true
                title: "🌊 库街区签到"
                padding: 16

                contentItem: ColumnLayout {
                    spacing: 10

                    CredentialInput {
                        id: wuwaTokenInput
                        Layout.fillWidth: true
                        placeholderText: "Token（已加密保存，留空沿用；填写则覆盖）..."
                        onEditingFinished: bridge.saveCredential("wuwa_kujiequ", "profile.token", text)
                    }

                    RowLayout {
                        spacing: 10

                        CredentialInput {
                            id: wuwaPhoneInput
                            Layout.preferredWidth: 170
                            placeholderText: "手机号（验证码登录用）..."
                            onEditingFinished: bridge.saveCredential("wuwa_kujiequ", "phone", text)
                        }
                        CredentialInput {
                            id: wuwaCodeInput
                            Layout.fillWidth: true
                            placeholderText: "验证码（库街区 App / 网页端登录后获取）..."
                        }
                        HusSelect {
                            id: wuwaSourceSelect
                            Layout.preferredWidth: 135
                            clearEnabled: false
                            model: ListModel {
                                ListElement { label: "APP / Android"; value: "android" }
                                ListElement { label: "网页 / H5"; value: "h5" }
                            }
                            currentIndex: 0
                        }
                        HusButton {
                            text: "登录"
                            type: HusButton.Type_Primary
                            enabled: !bridge.isRunning && wuwaPhoneInput.text.length > 0 && wuwaCodeInput.text.length > 0
                            onClicked: bridge.runWuwaKujiequCodeLogin(
                                wuwaPhoneInput.text, wuwaCodeInput.text,
                                wuwaSourceSelect.currentIndex === 1)
                        }
                    }

                    RowLayout {
                        spacing: 10
                        HusButton {
                            text: "刷新信息"
                            type: HusButton.Type_Outlined
                            enabled: !bridge.isRunning
                            onClicked: bridge.refreshWuwaDaily()
                        }
                        HusButton {
                            text: "ADB 抓取 Token"
                            type: HusButton.Type_Outlined
                            enabled: !bridge.isRunning
                            onClicked: bridge.runWuwaKujiequAdbGrab()
                        }
                        HusButton {
                            text: "执行签到"
                            type: HusButton.Type_Outlined
                            enabled: !bridge.isRunning
                            onClicked: {
                                if (wuwaTokenInput.text.length > 0) {
                                    bridge.saveCredential("wuwa_kujiequ", "profile.token", wuwaTokenInput.text)
                                }
                                bridge.runWuwaKujiequSign()
                            }
                        }
                    }

                    HusCheckBox {
                        id: wuwaAutoSign
                        text: "启动时自动签到"
                        checked: false
                        onClicked: bridge.saveCredentialBool("wuwa_kujiequ", "auto_sign", checked)
                    }

                    HusText {
                        text: (root.tokenConfigured ? "Token: 已加密保存" : "Token: 未配置")
                              + "  |  " + (root.didConfigured ? "DID: 已加密保存" : "DID: 未配置")
                        font.pixelSize: Math.round(12 * root.fs)
                        color: (root.tokenConfigured && root.didConfigured) ? "#16a34a" : "#dc2626"
                    }
                }
            }

            // 库街区每日数据（体力 / 活跃度 / 周本 / 深塔）
            HusCard {
                Layout.fillWidth: true
                title: "📅 库街区每日数据"
                padding: 16

                contentItem: ColumnLayout {
                    spacing: 10

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        HusText {
                            text: {
                                var d = root.dailyData || {}
                                if (!d.ok) return "库街区每日数据"
                                var name = d.role_name || ""
                                var srv = d.server_name || ""
                                return (name ? name : "库街区") + (srv ? (" · " + srv) : "")
                            }
                            font.pixelSize: Math.round(14 * root.fs)
                            font.bold: true
                            color: "#18181b"
                            Layout.fillWidth: true
                        }

                        HusButton {
                            text: root.dailyLoading ? "刷新中..." : "刷新"
                            type: HusButton.Type_Outlined
                            enabled: !root.dailyLoading && !bridge.isRunning
                            onClicked: {
                                root.dailyLoading = true
                                bridge.refreshWuwaDaily()
                            }
                        }
                    }

                    // 缓存更新时间提示（与终末地一致）
                    HusText {
                        visible: !!(root.dailyData || {}).cached_at
                        text: {
                            var t = (root.dailyData || {}).cached_at
                            if (!t) return ""
                            var d = new Date(t * 1000)
                            function p(n) { return (n < 10 ? "0" : "") + n }
                            return "📦 更新于 " + p(d.getHours()) + ":" + p(d.getMinutes()) + " · 过期后自动刷新"
                        }
                        font.pixelSize: Math.round(11 * root.fs)
                        color: "#a1a1aa"
                    }

                    // 签到状态
                    HusText {
                        visible: !!(root.dailyData || {}).ok
                        text: {
                            var d = root.dailyData || {}
                            return "签到：" + (d.has_signed ? (d.sign_text || "已签到") : (d.sign_text || "未签到"))
                        }
                        font.pixelSize: Math.round(12 * root.fs)
                        color: (root.dailyData || {}).has_signed ? "#16a34a" : "#dc2626"
                    }

                    // 空态 / 失败提示
                    HusText {
                        visible: !(root.dailyData || {}).ok
                        text: {
                            var d = root.dailyData || {}
                            return d.message ? ("获取失败：" + d.message) : "暂无数据，点击「刷新」获取"
                        }
                        font.pixelSize: Math.round(12 * root.fs)
                        color: "#a1a1aa"
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }

                    // 数据项：名称 + 数值 + 进度条
                    Repeater {
                        model: (root.dailyData || {}).items || []

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 4

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 6

                                HusText {
                                    text: modelData.name || ""
                                    font.pixelSize: Math.round(13 * root.fs)
                                    color: "#18181b"
                                    Layout.fillWidth: true
                                }

                                HusText {
                                    text: {
                                        var cur = modelData.cur
                                        var tot = modelData.total
                                        if (tot !== undefined && tot !== null && tot > 0) {
                                            var pct = Math.round(cur / tot * 100)
                                            return cur + " / " + tot + "  (" + pct + "%)"
                                        }
                                        return (cur !== undefined && cur !== null) ? String(cur) : "-"
                                    }
                                    font.pixelSize: Math.round(12 * root.fs)
                                    color: (modelData.total > 0 && modelData.cur >= modelData.total)
                                           ? "#16a34a" : "#71717a"
                                }
                            }

                            Rectangle {
                                visible: modelData.total !== undefined
                                         && modelData.total !== null
                                         && modelData.total > 0
                                Layout.fillWidth: true
                                Layout.preferredHeight: 4
                                color: "#ececee"
                                radius: 2

                                Rectangle {
                                    property real ratio: {
                                        var cur = modelData.cur || 0
                                        var tot = modelData.total || 1
                                        return tot > 0 ? Math.min(1.0, cur / tot) : 0
                                    }
                                    width: parent.width * ratio
                                    height: parent.height
                                    radius: 2
                                    color: {
                                        var cur = modelData.cur || 0
                                        var tot = modelData.total || 0
                                        return (tot > 0 && cur >= tot) ? "#16a34a" : "#d97706"
                                    }
                                }
                            }
                        }
                    }

                    // 活跃度滞后提示（官方限制：需进游戏才刷新）
                    HusText {
                        visible: !!(root.dailyData || {}).ok
                        text: (root.dailyData || {}).stale_hint || ""
                        font.pixelSize: Math.round(11 * root.fs)
                        color: "#a1a1aa"
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }
                }
            }
        }
    }
}
