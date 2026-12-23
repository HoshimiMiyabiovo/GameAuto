import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import HuskarUI.Basic
import "../components"

// WebUI 远程控制设置页
Item {
    id: root
    readonly property real fs: Application.window ? Application.window.fontScale : 1
    function fsPx(base) { return Math.max(11, Math.round(base * root.fs)) }

    property var status: ({ has_account: false, username: "", port: 60171, url: "http://127.0.0.1:60171", running: false })

    function refresh() {
        try {
            var j = JSON.parse(bridge.getWebUIStatus() || "{}")
            root.status = j
        } catch (e) {
            root.status = { has_account: false, username: "", port: 60171, url: "http://127.0.0.1:60171", running: false }
        }
    }

    property double _lastRefreshTs: 0
    Component.onCompleted: { _lastRefreshTs = Date.now(); refresh() }
    onVisibleChanged: if (visible && Date.now() - _lastRefreshTs > 30000) { _lastRefreshTs = Date.now(); refresh() }

    Connections {
        target: bridge
        function onWebUIStatusChanged(jsonStr) {
            try { root.status = JSON.parse(jsonStr || "{}") } catch (e) {}
        }
    }

    ScrollView {
        anchors.fill: parent
        clip: true
        contentWidth: availableWidth

        ColumnLayout {
            width: parent.width
            spacing: 14

            // ── 顶部概览与运行控制卡 ──
            HusCard {
                Layout.fillWidth: true
                padding: 18

                contentItem: ColumnLayout {
                    spacing: 14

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
                                iconSource: HusIcon.LinkOutlined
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
                                    text: "WebUI 远程控制"
                                    font.pixelSize: root.fsPx(20)
                                    font.bold: true
                                    color: Theme.text
                                }
                                HusTag {
                                    text: root.status.running ? "运行中" : "未运行"
                                    tagState: root.status.running ? HusTag.State_Success : HusTag.State_Warning
                                }
                            }
                            HusText {
                                text: "与桌面 GUI 共用同一自动化内核，仅监听本机回环端口；设置账号后所有接口均需登录。"
                                font.pixelSize: root.fsPx(12)
                                color: Theme.textSecondary
                                elide: Text.ElideRight
                                Layout.fillWidth: true
                            }
                        }

                        HusButton {
                            text: "刷新状态"
                            type: HusButton.Type_Outlined
                            onClicked: root.refresh()
                        }
                        HusButton {
                            text: "打开浏览器"
                            type: HusButton.Type_Primary
                            enabled: !!root.status.running
                            onClicked: bridge.openWebUIInBrowser()
                        }
                    }

                    // 服务状态摘要条
                    Rectangle {
                        Layout.fillWidth: true
                        Layout.preferredHeight: statusBarRow.implicitHeight + 18
                        radius: 10
                        color: root.status.running ? Theme.successSoft : Theme.warningSoft
                        border.color: root.status.running ? "#bbf7d0" : "#fde68a"
                        border.width: 1

                        RowLayout {
                            id: statusBarRow
                            anchors.fill: parent
                            anchors.leftMargin: 14
                            anchors.rightMargin: 14
                            spacing: 12

                            Rectangle {
                                width: 8
                                height: 8
                                radius: 4
                                color: root.status.running ? Theme.success : Theme.warning
                            }

                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 2

                                RowLayout {
                                    spacing: 8
                                    HusText {
                                        text: "访问地址"
                                        font.pixelSize: root.fsPx(12)
                                        color: Theme.textSecondary
                                    }
                                    HusText {
                                        text: root.status.url || ("http://127.0.0.1:" + (root.status.port || 60171))
                                        font.family: "Consolas"
                                        font.pixelSize: root.fsPx(13)
                                        font.bold: true
                                        color: root.status.running ? Theme.info : Theme.text
                                        elide: Text.ElideRight
                                        Layout.fillWidth: true
                                    }
                                }

                                HusText {
                                    visible: !root.status.running
                                    text: root.status.has_account
                                          ? "提示：WebUI 随桌面 GUI 自动启动（127.0.0.1:" + (root.status.port || 60171) + "），若未运行请检查端口占用或重启 GUI。"
                                          : "尚未设置账号：WebUI 未启动。在下方保存账号后将立即启动，无需重启 GUI。"
                                    font.pixelSize: root.fsPx(11)
                                    color: Theme.warning
                                    wrapMode: Text.Wrap
                                    Layout.fillWidth: true
                                }
                            }

                            Rectangle {
                                Layout.preferredWidth: portText.implicitWidth + 16
                                Layout.preferredHeight: 24
                                radius: 12
                                color: Theme.bgSurface
                                border.color: Theme.border
                                border.width: 1

                                HusText {
                                    id: portText
                                    anchors.centerIn: parent
                                    text: "端口 " + (root.status.port || 60171)
                                    font.family: "Consolas"
                                    font.pixelSize: root.fsPx(11)
                                    color: Theme.textSecondary
                                }
                            }
                        }
                    }
                }
            }

            // ── 双栏主体：账号设置 + 安全说明 ──
            GridLayout {
                Layout.fillWidth: true
                columns: root.width >= 900 ? 2 : 1
                columnSpacing: 14
                rowSpacing: 14

                // 左：账号设置卡
                HusCard {
                    Layout.fillWidth: true
                    Layout.preferredWidth: 1
                    Layout.alignment: Qt.AlignTop
                    padding: 18

                    contentItem: ColumnLayout {
                        spacing: 12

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
                                    iconSource: HusIcon.LockOutlined
                                    iconSize: 15
                                    color: Theme.accent
                                }
                            }

                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 1
                                HusText {
                                    text: "账号设置"
                                    font.pixelSize: root.fsPx(15)
                                    font.bold: true
                                    color: Theme.text
                                }
                                HusText {
                                    text: "所有 /api/* 与 /ws/logs 接口均需登录"
                                    font.pixelSize: root.fsPx(11)
                                    color: Theme.textSecondary
                                }
                            }

                            HusTag {
                                text: root.status.has_account ? "已启用保护" : "未设置"
                                tagState: root.status.has_account ? HusTag.State_Success : HusTag.State_Warning
                            }
                        }

                        // 当前账号状态条
                        Rectangle {
                            Layout.fillWidth: true
                            Layout.preferredHeight: 38
                            radius: 8
                            color: Theme.bgSubtle
                            border.color: Theme.hairline
                            border.width: 1

                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: 12
                                anchors.rightMargin: 12
                                spacing: 8

                                HusText {
                                    text: "当前账号"
                                    font.pixelSize: root.fsPx(12)
                                    color: Theme.textSecondary
                                }
                                Item { Layout.fillWidth: true }
                                HusText {
                                    text: root.status.has_account ? (root.status.username || "已配置") : "未设置"
                                    font.pixelSize: root.fsPx(13)
                                    font.bold: true
                                    color: root.status.has_account ? Theme.success : Theme.warning
                                }
                            }
                        }

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 6
                            HusText {
                                text: "账号"
                                font.pixelSize: root.fsPx(12)
                                font.bold: true
                                color: Theme.textSecondary
                            }
                            HusInput {
                                id: webUser
                                Layout.fillWidth: true
                                placeholderText: "3-32 字符，例：admin"
                            }
                        }

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 6
                            HusText {
                                text: "密码"
                                font.pixelSize: root.fsPx(12)
                                font.bold: true
                                color: Theme.textSecondary
                            }
                            CredentialInput {
                                id: webPass
                                Layout.fillWidth: true
                                placeholderText: "6-64 字符，WebUI 登录用"
                            }
                        }

                        HusText {
                            text: "密码经 Windows DPAPI 加密后存 app_config.json 的 webui_auth 段，跨用户不可解密；忘记可在本页重设。"
                            font.pixelSize: root.fsPx(11)
                            color: Theme.textTertiary
                            wrapMode: Text.Wrap
                            Layout.fillWidth: true
                        }

                        Rectangle {
                            Layout.fillWidth: true
                            Layout.preferredHeight: 1
                            color: Theme.hairline
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            HusButton {
                                text: "保存账号"
                                type: HusButton.Type_Primary
                                onClicked: {
                                    if (!webUser.text.trim() || !webPass.text) {
                                        bridge.emit_event("toast", { message: "请填写账号与密码", color: "#dc2626" })
                                        return
                                    }
                                    bridge.saveWebUIAccount(webUser.text, webPass.text)
                                    webPass.text = ""
                                }
                            }
                            HusButton {
                                text: "清空"
                                type: HusButton.Type_Outlined
                                onClicked: { webUser.text = ""; webPass.text = "" }
                            }
                            Item { Layout.fillWidth: true }
                        }
                    }
                }

                // 右：网络安全说明卡
                HusCard {
                    Layout.fillWidth: true
                    Layout.preferredWidth: 1
                    Layout.alignment: Qt.AlignTop
                    padding: 18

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
                                    iconSource: HusIcon.SafetyCertificateOutlined
                                    iconSize: 15
                                    color: Theme.info
                                }
                            }

                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 1
                                HusText {
                                    text: "网络安全说明"
                                    font.pixelSize: root.fsPx(15)
                                    font.bold: true
                                    color: Theme.text
                                }
                                HusText {
                                    text: "本机回环隔离与访问控制机制"
                                    font.pixelSize: root.fsPx(11)
                                    color: Theme.textSecondary
                                }
                            }
                        }

                        Repeater {
                            model: [
                                {
                                    icon: HusIcon.ApiOutlined,
                                    title: "仅本机回环监听",
                                    desc: "默认绑定 127.0.0.1:60171，CORS 仅放行同端口来源，避免局域网未授权访问。"
                                },
                                {
                                    icon: HusIcon.ClockCircleOutlined,
                                    title: "限速与会话过期",
                                    desc: "登录 60 秒内最多 5 次尝试（超出返回 429）；会话 12 小时自动过期，支持 Bearer 与 HttpOnly Cookie 双通道。"
                                },
                                {
                                    icon: HusIcon.ClusterOutlined,
                                    title: "单实例互斥保护",
                                    desc: "WebUI 与桌面 GUI 共用 AutomationController 单例并受 instance_lock 保护，不会发生任务抢占。"
                                }
                            ]

                            delegate: Rectangle {
                                required property var modelData
                                Layout.fillWidth: true
                                Layout.preferredHeight: secRow.implicitHeight + 18
                                radius: 10
                                color: Theme.bgSubtle
                                border.color: Theme.hairline
                                border.width: 1

                                RowLayout {
                                    id: secRow
                                    anchors.left: parent.left
                                    anchors.right: parent.right
                                    anchors.verticalCenter: parent.verticalCenter
                                    anchors.leftMargin: 12
                                    anchors.rightMargin: 12
                                    spacing: 10

                                    Rectangle {
                                        Layout.preferredWidth: 28
                                        Layout.preferredHeight: 28
                                        Layout.alignment: Qt.AlignTop
                                        radius: 7
                                        color: Theme.bgSurface
                                        border.color: Theme.border
                                        border.width: 1

                                        HusIconText {
                                            anchors.centerIn: parent
                                            iconSource: modelData.icon
                                            iconSize: 14
                                            color: Theme.textSecondary
                                        }
                                    }

                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 2

                                        HusText {
                                            text: modelData.title
                                            font.pixelSize: root.fsPx(13)
                                            font.bold: true
                                            color: Theme.text
                                        }
                                        HusText {
                                            text: modelData.desc
                                            font.pixelSize: root.fsPx(11)
                                            color: Theme.textSecondary
                                            wrapMode: Text.Wrap
                                            Layout.fillWidth: true
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
