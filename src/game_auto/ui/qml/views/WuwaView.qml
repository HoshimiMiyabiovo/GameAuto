import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import HuskarUI.Basic
import "../components"

// 鸣潮专项：内置 ok-ww 启停 + 库街区签到 + 库街区每日数据
// 抽卡分析已并入统一「抽卡记录」页（GachaView.qml），本页不再重复展示
Item {
    id: root
    readonly property real fs: Application.window ? Application.window.fontScale : 1
    function fsPx(base) { return Math.max(11, Math.round(base * root.fs)) }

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
        try { root.okwwGui = JSON.parse(raw || "{}") } catch (e) { root.okwwGui = ({}) }
        // 启动/关闭过程中不要被中间态把开关拨回去，结束后再同步真实状态
        if (!root.okwwGuiBusy) builtinOkwwSwitch.checked = root.okwwGuiRunning
    }

    function toggleBuiltinOkww(on) {
        if (!bridge.setBuiltinOkwwEnabled(on)) refreshBuiltinOkww()
    }

    function cacheTimeLabel(ts) {
        if (!ts) return ""
        var d = new Date(ts * 1000)
        function p(n) { return (n < 10 ? "0" : "") + n }
        return "更新于 " + p(d.getHours()) + ":" + p(d.getMinutes()) + " · 过期后自动刷新"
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
            try { root.dailyData = JSON.parse(jsonStr || "{}") } catch (e) { root.dailyData = ({}) }
            root.dailyLoading = false
        }
        function onCredentialsChanged(jsonStr) {
            try {
                var creds = JSON.parse(jsonStr || "{}")
                var wuwa = creds.wuwa_kujiequ || {}
                var profile = wuwa.profile || {}
                root.tokenConfigured = !!profile.token_configured
                root.didConfigured = !!profile.did_configured
                wuwaAutoSign.checked = !!wuwa.auto_sign
                if (wuwa.phone) wuwaPhoneInput.text = wuwa.phone
                wuwaSourceSelect.currentIndex = String(wuwa.source || "") === "h5" ? 1 : 0
            } catch (e) { /* ignore */ }
        }
    }

    ScrollView {
        anchors.fill: parent
        clip: true
        contentWidth: availableWidth

        ColumnLayout {
            width: parent.width
            spacing: 14

            // ── 顶部页头 ──
            HusCard {
                Layout.fillWidth: true
                padding: 18

                contentItem: RowLayout {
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
                            iconSource: HusIcon.ThunderboltOutlined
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
                                text: "鸣潮专项"
                                font.pixelSize: root.fsPx(20)
                                font.bold: true
                                color: Theme.text
                            }
                            HusTag {
                                text: root.okwwGuiRunning ? "ok-ww 运行中" : "ok-ww 未运行"
                                tagState: root.okwwGuiRunning ? HusTag.State_Success : HusTag.State_Default
                            }
                            HusTag {
                                text: (root.tokenConfigured && root.didConfigured) ? "凭据已就绪" : "凭据未完整"
                                tagState: (root.tokenConfigured && root.didConfigured)
                                          ? HusTag.State_Success : HusTag.State_Warning
                            }
                        }
                        HusText {
                            text: "管理内置 ok-ww 引擎启停、库街区签到凭据与每日体力/活跃度查询（抽卡记录已并入统一「抽卡记录」页）。"
                            font.pixelSize: root.fsPx(12)
                            color: Theme.textSecondary
                            elide: Text.ElideRight
                            Layout.fillWidth: true
                        }
                    }
                }
            }

            // ── 内置 ok-ww GUI 启停 ──
            HusCard {
                Layout.fillWidth: true
                padding: 16

                contentItem: ColumnLayout {
                    spacing: 12

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10

                        Rectangle {
                            Layout.preferredWidth: 30
                            Layout.preferredHeight: 30
                            radius: 8
                            color: root.okwwGuiRunning ? Theme.successSoft : Theme.bgSubtle
                            border.color: root.okwwGuiRunning ? "#bbf7d0" : Theme.border
                            border.width: 1

                            HusIconText {
                                anchors.centerIn: parent
                                iconSource: HusIcon.PlayCircleOutlined
                                iconSize: 15
                                color: root.okwwGuiRunning ? Theme.success : Theme.textSecondary
                            }
                        }

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 1
                            HusText {
                                text: "内置 ok-ww 引擎"
                                font.pixelSize: root.fsPx(15)
                                font.bold: true
                                color: Theme.text
                            }
                            HusText {
                                text: "直接拉起内置副本 GUI（跳过 ok-ww.exe 管理器，不触发 UAC 与自动更新）"
                                font.pixelSize: root.fsPx(11)
                                color: Theme.textSecondary
                                elide: Text.ElideRight
                                Layout.fillWidth: true
                            }
                        }

                        HusSwitch {
                            id: builtinOkwwSwitch
                            text: root.okwwGuiRunning ? "运行中" : "已停止"
                            checked: false
                            loading: root.okwwGuiBusy
                            enabled: root.okwwGuiInstalled && !bridge.isRunning && !root.okwwGuiBusy
                            onClicked: root.toggleBuiltinOkww(checked)
                        }
                    }

                    Rectangle {
                        Layout.fillWidth: true
                        Layout.preferredHeight: okwwInfoRow.implicitHeight + 16
                        radius: 8
                        color: root.okwwGuiRunning ? Theme.successSoft : Theme.bgSubtle
                        border.color: root.okwwGuiRunning ? "#bbf7d0" : Theme.hairline
                        border.width: 1

                        RowLayout {
                            id: okwwInfoRow
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.verticalCenter: parent.verticalCenter
                            anchors.leftMargin: 12
                            anchors.rightMargin: 12
                            spacing: 8

                            Rectangle {
                                width: 7
                                height: 7
                                radius: 4
                                color: !root.okwwGuiInstalled ? Theme.danger
                                       : (root.okwwGuiRunning ? Theme.success : Theme.borderStrong)
                            }
                            HusText {
                                text: {
                                    if (!root.okwwGuiInstalled) return "未找到内置安装"
                                    if (root.okwwGuiBusy) return "正在处理..."
                                    if (root.okwwGuiRunning)
                                        return "运行中" + (root.okwwGui.pid ? " · PID " + root.okwwGui.pid : "")
                                    return "未运行（关闭开关即结束引擎进程；一条龙运行中不可操作）"
                                }
                                font.pixelSize: root.fsPx(12)
                                color: root.okwwGuiRunning ? Theme.accentStrong : Theme.textSecondary
                                Layout.fillWidth: true
                                elide: Text.ElideRight
                            }
                            HusText {
                                visible: !!(root.okwwGui.root)
                                text: root.okwwGui.root || ""
                                font.family: "Consolas"
                                font.pixelSize: root.fsPx(11)
                                color: Theme.textTertiary
                                elide: Text.ElideMiddle
                                Layout.maximumWidth: Math.round(360 * root.fs)
                            }
                        }
                    }
                }
            }

            // ── 双栏主体：库街区签到 + 库街区每日数据 ──
            GridLayout {
                Layout.fillWidth: true
                columns: root.width >= 1020 ? 2 : 1
                columnSpacing: 14
                rowSpacing: 14

                // 左：库街区签到
                HusCard {
                    Layout.fillWidth: true
                    Layout.preferredWidth: 1
                    Layout.alignment: Qt.AlignTop
                    padding: 16

                    contentItem: ColumnLayout {
                        spacing: 12

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 10

                            Rectangle {
                                Layout.preferredWidth: 30
                                Layout.preferredHeight: 30
                                radius: 8
                                color: Theme.infoSoft
                                border.color: "#bfdbfe"
                                border.width: 1

                                HusIconText {
                                    anchors.centerIn: parent
                                    iconSource: HusIcon.CheckCircleOutlined
                                    iconSize: 15
                                    color: Theme.info
                                }
                            }

                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 1
                                HusText {
                                    text: "库街区签到"
                                    font.pixelSize: root.fsPx(15)
                                    font.bold: true
                                    color: Theme.text
                                }
                                HusText {
                                    text: "Token / DID 经加密保存，界面不回填明文"
                                    font.pixelSize: root.fsPx(11)
                                    color: Theme.textSecondary
                                }
                            }
                        }

                        // 凭据状态胶囊条
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            HusTag {
                                text: root.tokenConfigured ? "Token 已保存" : "Token 未配置"
                                tagState: root.tokenConfigured ? HusTag.State_Success : HusTag.State_Error
                            }
                            HusTag {
                                text: root.didConfigured ? "DID 已保存" : "DID 未配置"
                                tagState: root.didConfigured ? HusTag.State_Success : HusTag.State_Error
                            }
                            Item { Layout.fillWidth: true }
                        }

                        CredentialInput {
                            id: wuwaTokenInput
                            Layout.fillWidth: true
                            placeholderText: "Token（已加密保存，留空沿用；填写则覆盖）..."
                            onEditingFinished: bridge.saveCredential("wuwa_kujiequ", "profile.token", text)
                        }

                        Rectangle {
                            Layout.fillWidth: true
                            Layout.preferredHeight: 1
                            color: Theme.hairline
                        }

                        HusText {
                            text: "手机号验证码登录"
                            font.pixelSize: root.fsPx(12)
                            font.bold: true
                            color: Theme.textSecondary
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            CredentialInput {
                                id: wuwaPhoneInput
                                Layout.preferredWidth: 150
                                placeholderText: "手机号..."
                                onEditingFinished: bridge.saveCredential("wuwa_kujiequ", "phone", text)
                            }
                            CredentialInput {
                                id: wuwaCodeInput
                                Layout.fillWidth: true
                                placeholderText: "验证码（App / 网页端获取）..."
                            }
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            HusSelect {
                                id: wuwaSourceSelect
                                Layout.preferredWidth: 145
                                clearEnabled: false
                                model: ListModel {
                                    ListElement { label: "APP / Android"; value: "android" }
                                    ListElement { label: "网页 / H5"; value: "h5" }
                                }
                                currentIndex: 0
                            }
                            HusButton {
                                text: "验证码登录"
                                type: HusButton.Type_Primary
                                enabled: !bridge.isRunning && wuwaPhoneInput.text.length > 0 && wuwaCodeInput.text.length > 0
                                onClicked: bridge.runWuwaKujiequCodeLogin(
                                    wuwaPhoneInput.text, wuwaCodeInput.text,
                                    wuwaSourceSelect.currentIndex === 1)
                            }
                            Item { Layout.fillWidth: true }
                        }

                        Rectangle {
                            Layout.fillWidth: true
                            Layout.preferredHeight: 1
                            color: Theme.hairline
                        }

                        Flow {
                            Layout.fillWidth: true
                            spacing: 8

                            HusButton {
                                text: "执行签到"
                                type: HusButton.Type_Primary
                                enabled: !bridge.isRunning
                                onClicked: {
                                    if (wuwaTokenInput.text.length > 0) {
                                        bridge.saveCredential("wuwa_kujiequ", "profile.token", wuwaTokenInput.text)
                                    }
                                    bridge.runWuwaKujiequSign()
                                }
                            }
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
                        }

                        HusCheckBox {
                            id: wuwaAutoSign
                            text: "启动时自动签到"
                            checked: false
                            onClicked: bridge.saveCredentialBool("wuwa_kujiequ", "auto_sign", checked)
                        }
                    }
                }

                // 右：库街区每日数据
                HusCard {
                    Layout.fillWidth: true
                    Layout.preferredWidth: 1
                    Layout.alignment: Qt.AlignTop
                    padding: 16

                    contentItem: ColumnLayout {
                        spacing: 12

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
                                    iconSource: HusIcon.CalendarOutlined
                                    iconSize: 15
                                    color: Theme.accent
                                }
                            }

                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 1

                                HusText {
                                    text: {
                                        var d = root.dailyData || {}
                                        if (!d.ok) return "库街区每日数据"
                                        var name = d.role_name || ""
                                        var srv = d.server_name || ""
                                        return (name ? name : "库街区") + (srv ? (" · " + srv) : "")
                                    }
                                    font.pixelSize: root.fsPx(15)
                                    font.bold: true
                                    color: Theme.text
                                    elide: Text.ElideRight
                                    Layout.fillWidth: true
                                }
                                HusText {
                                    text: (root.dailyData || {}).cached_at
                                          ? root.cacheTimeLabel(root.dailyData.cached_at)
                                          : "体力 / 活跃度 / 周本 / 深塔"
                                    font.pixelSize: root.fsPx(11)
                                    color: Theme.textTertiary
                                }
                            }

                            HusTag {
                                visible: !!(root.dailyData || {}).ok
                                text: (root.dailyData || {}).has_signed
                                      ? ((root.dailyData || {}).sign_text || "已签到")
                                      : ((root.dailyData || {}).sign_text || "未签到")
                                tagState: (root.dailyData || {}).has_signed
                                          ? HusTag.State_Success : HusTag.State_Error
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

                        Rectangle {
                            Layout.fillWidth: true
                            Layout.preferredHeight: 1
                            color: Theme.hairline
                        }

                        // 空态 / 失败提示
                        Rectangle {
                            Layout.fillWidth: true
                            visible: !(root.dailyData || {}).ok
                            Layout.preferredHeight: wuwaEmptyCol.implicitHeight + 24
                            radius: 8
                            color: (root.dailyData || {}).message ? Theme.dangerSoft : Theme.bgSubtle
                            border.color: (root.dailyData || {}).message ? "#fecaca" : Theme.hairline
                            border.width: 1

                            ColumnLayout {
                                id: wuwaEmptyCol
                                anchors.left: parent.left
                                anchors.right: parent.right
                                anchors.verticalCenter: parent.verticalCenter
                                anchors.leftMargin: 14
                                anchors.rightMargin: 14
                                spacing: 4

                                HusText {
                                    text: {
                                        var d = root.dailyData || {}
                                        return d.message ? ("获取失败：" + d.message) : "暂无数据，点击右上角「刷新」获取"
                                    }
                                    font.pixelSize: root.fsPx(12)
                                    color: (root.dailyData || {}).message ? Theme.danger : Theme.textSecondary
                                    wrapMode: Text.Wrap
                                    Layout.fillWidth: true
                                }
                            }
                        }

                        // 数据项瓷砖
                        Repeater {
                            model: (root.dailyData || {}).items || []

                            delegate: Rectangle {
                                id: metricTile
                                required property var modelData
                                readonly property bool hasTotal: modelData.total !== undefined
                                                              && modelData.total !== null
                                                              && modelData.total > 0
                                readonly property bool done: hasTotal && (modelData.cur || 0) >= modelData.total
                                readonly property real ratio: hasTotal
                                    ? Math.max(0, Math.min(1, (modelData.cur || 0) / modelData.total)) : 0

                                Layout.fillWidth: true
                                Layout.preferredHeight: metricCol.implicitHeight + 16
                                radius: 8
                                color: Theme.bgSubtle
                                border.color: Theme.hairline
                                border.width: 1

                                ColumnLayout {
                                    id: metricCol
                                    anchors.left: parent.left
                                    anchors.right: parent.right
                                    anchors.verticalCenter: parent.verticalCenter
                                    anchors.leftMargin: 12
                                    anchors.rightMargin: 12
                                    spacing: 6

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8

                                        HusText {
                                            text: metricTile.modelData.name || ""
                                            font.pixelSize: root.fsPx(13)
                                            font.bold: true
                                            color: Theme.text
                                            Layout.fillWidth: true
                                        }

                                        HusText {
                                            text: {
                                                var cur = metricTile.modelData.cur
                                                var tot = metricTile.modelData.total
                                                if (metricTile.hasTotal) {
                                                    var pct = Math.round((cur || 0) / tot * 100)
                                                    return cur + " / " + tot + " (" + pct + "%)"
                                                }
                                                return (cur !== undefined && cur !== null) ? String(cur) : "-"
                                            }
                                            font.family: "Consolas"
                                            font.pixelSize: root.fsPx(12)
                                            font.bold: true
                                            color: metricTile.done ? Theme.success : Theme.textSecondary
                                        }
                                    }

                                    Rectangle {
                                        visible: metricTile.hasTotal
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: 5
                                        color: Theme.border
                                        radius: 3

                                        Rectangle {
                                            width: parent.width * metricTile.ratio
                                            height: parent.height
                                            radius: 3
                                            color: metricTile.done ? Theme.success : Theme.warning
                                        }
                                    }
                                }
                            }
                        }

                        // 活跃度滞后提示（官方限制：需进游戏才刷新）
                        HusText {
                            visible: !!(root.dailyData || {}).ok && !!((root.dailyData || {}).stale_hint)
                            text: (root.dailyData || {}).stale_hint || ""
                            font.pixelSize: root.fsPx(11)
                            color: Theme.textTertiary
                            wrapMode: Text.Wrap
                            Layout.fillWidth: true
                        }
                    }
                }
            }
        }
    }
}
