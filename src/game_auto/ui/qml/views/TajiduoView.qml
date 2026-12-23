import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import HuskarUI.Basic
import "../components"

// 塔吉多签到 + 异环角色数据 + 社区每日任务
Item {
    id: root
    readonly property real fs: Application.window ? Application.window.fontScale : 1
    function fsPx(base) { return Math.max(11, Math.round(base * root.fs)) }

    // ── 每日任务数据 ──
    property var dailyData: ({})
    property bool dailyLoading: false

    // ── 异环角色数据（游戏名片）──
    property var profileResult: ({})
    property string nteSection: "overview"
    readonly property var snapshot: {
        var result = root.profileResult || ({})
        if (result.data && result.data.snapshot) return result.data.snapshot
        if (result.snapshot) return result.snapshot
        if (result.profile) return result
        return ({})
    }
    readonly property bool hasSnapshot: !!(root.snapshot && root.snapshot.profile
                                           && root.snapshot.profile.name)

    readonly property var nteSections: [
        { key: "overview", label: "总览" },
        { key: "chars",    label: "角色" },
        { key: "areas",    label: "探索" },
        { key: "achieve",  label: "成就" },
        { key: "estate",   label: "房产" },
        { key: "vehicles", label: "载具" },
        { key: "gacha",    label: "抽卡" },
        { key: "raw",      label: "原始数据" }
    ]

    function pickNteSection(name) { root.nteSection = name }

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
        bridge.loadNteProfileCache()
    }

    property double _lastCredTs: 0
    property double _lastNteTs: 0
    onVisibleChanged: {
        if (visible && Date.now() - _lastCredTs > 30000) {
            _lastCredTs = Date.now()
            bridge.loadCredentials()
        }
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
            } catch (e) { /* ignore */ }
        }
        function onTajiduoDailyChanged(jsonStr) {
            try { root.dailyData = JSON.parse(jsonStr || "{}") }
            catch (e) { root.dailyData = ({}) }
            root.dailyLoading = false
        }
        function onNteProfileChanged(jsonStr) {
            try { root.profileResult = JSON.parse(jsonStr || "{}") }
            catch (e) { root.profileResult = ({}) }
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
                            iconSource: HusIcon.CheckCircleOutlined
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
                                text: "塔吉多签到（异环）"
                                font.pixelSize: root.fsPx(20)
                                font.bold: true
                                color: Theme.text
                            }
                            HusTag {
                                visible: root.hasSnapshot
                                text: "已载入名片"
                                tagState: HusTag.State_Success
                            }
                            HusTag {
                                visible: root.dailyData.ok === true && root.dailyData.all_done === true
                                text: "每日任务完成"
                                tagState: HusTag.State_Success
                            }
                        }
                        HusText {
                            text: "配置塔吉多 Token / Device ID 执行 BBS 与游戏签到，并复用同一套凭据查询异环官方角色名片与社区每日任务。"
                            font.pixelSize: root.fsPx(12)
                            color: Theme.textSecondary
                            elide: Text.ElideRight
                            Layout.fillWidth: true
                        }
                    }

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
            }

            // ── 双栏：凭据与签到 + 社区每日任务 ──
            GridLayout {
                Layout.fillWidth: true
                columns: root.width >= 1040 ? 2 : 1
                columnSpacing: 14
                rowSpacing: 14

                // 左：签到凭据与选项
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
                                    iconSource: HusIcon.KeyOutlined
                                    iconSize: 15
                                    color: Theme.accent
                                }
                            }
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 1
                                HusText {
                                    text: "凭据与签到选项"
                                    font.pixelSize: root.fsPx(15)
                                    font.bold: true
                                    color: Theme.text
                                }
                                HusText {
                                    text: "Device ID 与 Token 为签到与查询的必需参数"
                                    font.pixelSize: root.fsPx(11)
                                    color: Theme.textSecondary
                                }
                            }
                        }

                        CredentialInput {
                            id: tajiduoTokenInput
                            Layout.fillWidth: true
                            placeholderText: "Token 或 Cookie..."
                            onEditingFinished: bridge.saveCredential("tajiduo_sign", "token", text)
                        }
                        CredentialInput {
                            id: tajiduoDeviceIdInput
                            Layout.fillWidth: true
                            placeholderText: "Device ID（必填，抓包或配置已有时自动带入）..."
                            onEditingFinished: bridge.saveCredential("tajiduo_sign", "deviceid", text)
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            CredentialInput {
                                id: tajiduoPhoneInput
                                Layout.fillWidth: true
                                placeholderText: "手机号（自动重登用）..."
                                onEditingFinished: bridge.saveCredential("tajiduo_sign", "phone", text)
                            }
                            CredentialInput {
                                id: tajiduoPasswordInput
                                Layout.fillWidth: true
                                placeholderText: "密码（自动重登用）..."
                                onEditingFinished: bridge.saveCredential("tajiduo_sign", "password", text)
                            }
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            CredentialInput {
                                id: tajiduoSmsCodeInput
                                Layout.fillWidth: true
                                placeholderText: "短信验证码..."
                            }
                            HusButton {
                                text: "发验证码"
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

                        Rectangle {
                            Layout.fillWidth: true
                            Layout.preferredHeight: 1
                            color: Theme.hairline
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
                    }
                }

                // 右：社区每日任务数据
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
                                color: Theme.infoSoft
                                border.color: "#bfdbfe"
                                border.width: 1

                                HusIconText {
                                    anchors.centerIn: parent
                                    iconSource: HusIcon.BarChartOutlined
                                    iconSize: 15
                                    color: Theme.info
                                }
                            }
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 1
                                HusText {
                                    text: "社区每日任务"
                                    font.pixelSize: root.fsPx(15)
                                    font.bold: true
                                    color: Theme.text
                                }
                                HusText {
                                    text: "复用签到的 Token + Device ID 查询每日进度"
                                    font.pixelSize: root.fsPx(11)
                                    color: Theme.textSecondary
                                }
                            }

                            HusButton {
                                text: root.dailyLoading ? "查询中..." : "查询任务"
                                type: HusButton.Type_Primary
                                enabled: !bridge.isRunning && !root.dailyLoading
                                onClicked: {
                                    root.dailyLoading = true
                                    bridge.queryTajiduoDaily()
                                }
                            }
                        }

                        Rectangle {
                            Layout.fillWidth: true
                            Layout.preferredHeight: 1
                            color: Theme.hairline
                        }

                        // 失败提示（修正：用 Layout.preferredHeight 避免溢出）
                        Rectangle {
                            Layout.fillWidth: true
                            visible: root.dailyData.ok === false
                            Layout.preferredHeight: errColumn.implicitHeight + 20
                            color: Theme.dangerSoft
                            radius: 8
                            border.color: "#fecaca"
                            border.width: 1

                            ColumnLayout {
                                id: errColumn
                                anchors.left: parent.left
                                anchors.right: parent.right
                                anchors.verticalCenter: parent.verticalCenter
                                anchors.leftMargin: 12
                                anchors.rightMargin: 12
                                spacing: 4
                                RowLayout {
                                    spacing: 6
                                    HusIconText {
                                        iconSource: HusIcon.CloseCircleOutlined
                                        iconSize: 14
                                        color: Theme.danger
                                    }
                                    HusText {
                                        text: "查询失败"
                                        font.pixelSize: root.fsPx(13)
                                        font.bold: true
                                        color: Theme.danger
                                    }
                                }
                                HusText {
                                    text: root.dailyData.message || ""
                                    font.pixelSize: root.fsPx(12)
                                    color: Theme.text
                                    wrapMode: Text.Wrap
                                    Layout.fillWidth: true
                                }
                            }
                        }

                        // 任务列表瓷砖
                        Repeater {
                            model: root.dailyData.ok === true ? (root.dailyData.items || []) : []

                            delegate: Rectangle {
                                id: taskTile
                                required property var modelData
                                readonly property real ratio: modelData.total > 0
                                    ? Math.max(0, Math.min(1, (modelData.current || 0) / modelData.total)) : 0

                                Layout.fillWidth: true
                                Layout.preferredHeight: taskCol.implicitHeight + 16
                                radius: 8
                                color: modelData.done ? Theme.successSoft : Theme.bgSubtle
                                border.color: modelData.done ? "#bbf7d0" : Theme.hairline
                                border.width: 1

                                ColumnLayout {
                                    id: taskCol
                                    anchors.left: parent.left
                                    anchors.right: parent.right
                                    anchors.verticalCenter: parent.verticalCenter
                                    anchors.leftMargin: 12
                                    anchors.rightMargin: 12
                                    spacing: 6

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6
                                        HusIconText {
                                            iconSource: taskTile.modelData.done
                                                        ? HusIcon.CheckCircleOutlined
                                                        : HusIcon.ClockCircleOutlined
                                            iconSize: 13
                                            color: taskTile.modelData.done ? Theme.success : Theme.warning
                                        }
                                        HusText {
                                            text: taskTile.modelData.name || ""
                                            font.pixelSize: root.fsPx(13)
                                            font.bold: !!taskTile.modelData.done
                                            color: taskTile.modelData.done ? Theme.accentStrong : Theme.text
                                            Layout.fillWidth: true
                                        }
                                        HusText {
                                            text: (taskTile.modelData.current || 0) + "/" + (taskTile.modelData.total || 0)
                                            font.family: "Consolas"
                                            font.pixelSize: root.fsPx(12)
                                            font.bold: true
                                            color: taskTile.modelData.done ? Theme.success : Theme.warning
                                        }
                                    }

                                    Rectangle {
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: 5
                                        radius: 3
                                        color: Theme.border
                                        Rectangle {
                                            width: parent.width * taskTile.ratio
                                            height: parent.height
                                            radius: 3
                                            color: taskTile.modelData.done ? Theme.success : Theme.warning
                                        }
                                    }
                                }
                            }
                        }

                        HusText {
                            visible: root.dailyData.ok !== true && root.dailyData.ok !== false
                            text: "点击右上角「查询任务」获取当日社区任务进度。"
                            font.pixelSize: root.fsPx(12)
                            color: Theme.textTertiary
                        }

                        HusText {
                            visible: root.dailyData.ok === true
                                     && (root.dailyData.items || []).length === 0
                            text: "未获取到每日任务（可能未配置或接口无数据）"
                            font.pixelSize: root.fsPx(12)
                            color: Theme.textTertiary
                        }

                        Rectangle {
                            visible: root.dailyData.ok === true && root.dailyData.all_done === true
                            Layout.fillWidth: true
                            Layout.preferredHeight: 34
                            radius: 8
                            color: Theme.successSoft
                            border.color: "#bbf7d0"
                            border.width: 1

                            RowLayout {
                                anchors.centerIn: parent
                                spacing: 6
                                HusIconText {
                                    iconSource: HusIcon.CheckCircleOutlined
                                    iconSize: 14
                                    color: Theme.success
                                }
                                HusText {
                                    text: "每日任务已全部完成"
                                    font.pixelSize: root.fsPx(13)
                                    font.bold: true
                                    color: Theme.accentStrong
                                }
                            }
                        }
                    }
                }
            }

            // ── 异环角色数据（游戏名片：一次查询拉全量，页内切分区）──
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
                            color: Theme.bgSelected
                            border.color: "#bbf7d0"
                            border.width: 1

                            HusIconText {
                                anchors.centerIn: parent
                                iconSource: HusIcon.IdcardOutlined
                                iconSize: 15
                                color: Theme.accent
                            }
                        }

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 1
                            HusText {
                                text: "异环角色数据"
                                font.pixelSize: root.fsPx(15)
                                font.bold: true
                                color: Theme.text
                            }
                            HusText {
                                text: "一次查询拉回 8 个分区数据（练度/探索/成就/房产/载具/抽卡），下方胶囊只切视图不重复请求。"
                                font.pixelSize: root.fsPx(11)
                                color: Theme.textSecondary
                                elide: Text.ElideRight
                                Layout.fillWidth: true
                            }
                        }

                        HusText {
                            visible: root.cachedText(root.profileResult.cached_at) !== ""
                            text: "缓存于 " + root.cachedText(root.profileResult.cached_at)
                            font.pixelSize: root.fsPx(11)
                            color: Theme.textTertiary
                        }

                        HusButton {
                            text: "清空结果"
                            type: HusButton.Type_Outlined
                            enabled: root.hasSnapshot || root.profileResult.ok === false
                            onClicked: {
                                root.profileResult = ({})
                                root.nteSection = "overview"
                            }
                        }

                        HusButton {
                            text: root.hasSnapshot ? "刷新数据" : "查询数据"
                            type: root.hasSnapshot ? HusButton.Type_Outlined : HusButton.Type_Primary
                            enabled: !bridge.isRunning
                            onClicked: bridge.queryNteProfile()
                        }
                    }

                    // 分区胶囊栏
                    Flow {
                        Layout.fillWidth: true
                        spacing: 6

                        Repeater {
                            model: root.nteSections

                            delegate: Rectangle {
                                id: secPill
                                required property var modelData
                                readonly property bool active: root.nteSection === modelData.key

                                width: secText.implicitWidth + 24
                                height: 30
                                radius: 15
                                color: active ? Theme.bgSelected : (secMouse.containsMouse ? Theme.bgHover : Theme.bgSurface)
                                border.color: active ? Theme.accent : (secMouse.containsMouse ? Theme.borderStrong : Theme.border)
                                border.width: 1

                                HusText {
                                    id: secText
                                    anchors.centerIn: parent
                                    text: secPill.modelData.label
                                    font.pixelSize: root.fsPx(12)
                                    font.bold: secPill.active
                                    color: secPill.active ? Theme.accentStrong : Theme.text
                                }

                                MouseArea {
                                    id: secMouse
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: root.pickNteSection(secPill.modelData.key)
                                }
                            }
                        }
                    }

                    // ── 失败态 ──
                    Rectangle {
                        Layout.fillWidth: true
                        visible: root.profileResult.ok === false
                        Layout.preferredHeight: nteErrorColumn.implicitHeight + 20
                        color: Theme.dangerSoft
                        radius: 8
                        border.color: "#fecaca"
                        border.width: 1

                        ColumnLayout {
                            id: nteErrorColumn
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: parent.top
                            anchors.margins: 10
                            spacing: 4

                            RowLayout {
                                spacing: 6
                                HusIconText {
                                    iconSource: HusIcon.CloseCircleOutlined
                                    iconSize: 14
                                    color: Theme.danger
                                }
                                HusText {
                                    text: "查询失败"
                                    font.pixelSize: root.fsPx(13)
                                    font.bold: true
                                    color: Theme.danger
                                }
                            }
                            HusText {
                                Layout.fillWidth: true
                                text: root.profileResult.message
                                      || "接口没有返回数据（Token 可能过期，或 Device ID 不对）"
                                font.pixelSize: root.fsPx(12)
                                color: Theme.text
                                wrapMode: Text.Wrap
                            }
                        }
                    }

                    // ── 结果区 ──
                    Rectangle {
                        Layout.fillWidth: true
                        Layout.preferredHeight: nteProfilePanel.implicitHeight + 16
                        color: Theme.bgSurface
                        radius: 8
                        border.color: Theme.border
                        border.width: 1

                        NteProfilePanel {
                            id: nteProfilePanel
                            objectName: "nteProfilePanel"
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
        }
    }
}
