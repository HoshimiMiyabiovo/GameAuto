import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import QtQuick.Dialogs
import HuskarUI.Basic
import "../components"

// 磁盘管理：游戏本体 / 第三方脚本 / 本工具 data 三组占用统计。
// 打开即显上次缓存（getDiskManagerData），点扫描后台线程逐目标扫，
// 行级结果经 onDiskScanChanged 渐进刷新（bridge disk_scan 事件）。
Item {
    id: root
    objectName: "diskManagerRoot"
    readonly property real fs: Application.window ? Application.window.fontScale : 1
    function fsPx(base) { return Math.max(11, Math.round(base * root.fs)) }

    property var scanData: ({ items: [], scanned_at: "", overview: [] })
    // 扫描中 = starting/item 阶段；done/idle/error 回空闲
    property bool scanning: false
    property var scanProgress: ({ done: 0, total: 0 })

    readonly property var sections: [
        { key: "games",   label: "游戏本体",   icon: HusIcon.DesktopOutlined,  barColor: Theme.accent,  softBg: Theme.bgSelected,  borderColor: "#bbf7d0" },
        { key: "scripts", label: "第三方脚本", icon: HusIcon.AppstoreOutlined, barColor: Theme.info,    softBg: Theme.infoSoft,    borderColor: "#bfdbfe" },
        { key: "data",    label: "本工具数据", icon: HusIcon.DatabaseOutlined, barColor: Theme.warning, softBg: Theme.warningSoft, borderColor: "#fde68a" }
    ]

    Component.onCompleted: reloadData()
    onVisibleChanged: if (visible) reloadData()

    Connections {
        target: bridge
        function onDiskScanChanged(json) {
            try {
                var d = JSON.parse(json)
                switch (d.phase) {
                    case "starting":
                        root.scanning = true
                        root.scanProgress = { done: 0, total: 0 }
                        break
                    case "item":
                        root.scanning = true
                        root.scanProgress = { done: d.done, total: d.total }
                        root.applyItem(d.item)
                        break
                    case "done":
                        root.scanning = false
                        root.scanData = { items: d.items || [], scanned_at: d.scanned_at || "",
                                          overview: d.overview || [] }
                        break
                    case "idle":
                    case "error":
                        root.scanning = false
                        break
                }
            } catch (e) { root.scanning = false }
        }
    }

    function reloadData() {
        try {
            root.scanData = JSON.parse(bridge.getDiskManagerData())
        } catch (e) {
            root.scanData = { items: [], scanned_at: "", overview: [] }
        }
    }

    function applyItem(item) {
        if (!item || !item.key) return
        var items = root.scanData.items || []
        for (var i = 0; i < items.length; i++) {
            if (items[i].key === item.key) {
                items[i].size = item.size
                items[i].exists = item.exists
                root.scanData.items = items.slice()  // 触发绑定刷新
                return
            }
        }
    }

    function itemsFor(groupKey) {
        return (root.scanData.items || []).filter(function(it) { return it.group === groupKey })
    }

    // 行副标题只陈述「有路径」或「data 根散文件」两种事实。游戏/脚本没有路径时
    // 留空，由标题的「路径待发现」与「改目录」按钮交代。
    function pathSubtitle(item) {
        if (!item) return ""
        if (item.path) return String(item.path)
        return item.group === "data" ? "（散文件，无目录）" : ""
    }

    function groupMax(groupKey) {
        var m = 0
        var arr = itemsFor(groupKey)
        for (var i = 0; i < arr.length; i++) m = Math.max(m, Number(arr[i].size || 0))
        return m
    }

    function groupTotal(groupKey) {
        var s = 0
        var arr = itemsFor(groupKey)
        for (var i = 0; i < arr.length; i++) s += Number(arr[i].size || 0)
        return s
    }

    function grandTotal() {
        var s = 0
        var arr = root.scanData.items || []
        for (var i = 0; i < arr.length; i++) s += Number(arr[i].size || 0)
        return s
    }

    function driveUsedRatio(drv) {
        var total = Number((drv && drv.total) || 0)
        var free = Number((drv && drv.free) || 0)
        if (total <= 0) return 0
        return Math.max(0, Math.min(1, (total - free) / total))
    }

    function fmtSize(bytes) {
        var n = Number(bytes || 0)
        if (n >= 1073741824) return (n / 1073741824).toFixed(2) + " GB"
        if (n >= 1048576) return (n / 1048576).toFixed(1) + " MB"
        if (n >= 1024) return (n / 1024).toFixed(1) + " KB"
        return n + " B"
    }

    function filePathFromUrl(url) {
        var s = url.toString()
        if (s.startsWith("file:///")) s = s.substring(8)
        return decodeURIComponent(s)
    }

    FolderDialog {
        id: overrideDialog
        property string gameKey: ""
        title: "选择该游戏的扫描目录"
        onAccepted: {
            bridge.setDiskScanOverride(gameKey, root.filePathFromUrl(selectedFolder))
            root.reloadData()
        }
    }

    ScrollView {
        anchors.fill: parent
        clip: true
        contentWidth: availableWidth

        ColumnLayout {
            width: parent.width
            spacing: 14

            // ── 头部：标题 + 扫描控制 + 总览 + 盘符卡片 ──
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
                                iconSource: HusIcon.HddOutlined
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
                                    text: "磁盘管理"
                                    font.pixelSize: root.fsPx(20)
                                    font.bold: true
                                    color: Theme.text
                                }
                                HusTag {
                                    text: "只读统计"
                                    tagState: HusTag.State_Default
                                }
                            }
                            HusText {
                                text: "统计各游戏本体、第三方脚本与本工具数据的磁盘占用（不删除任何文件）；游戏目录按 exe 自动推导，可点对应行「改目录」修正。"
                                font.pixelSize: root.fsPx(12)
                                color: Theme.textSecondary
                                elide: Text.ElideRight
                                Layout.fillWidth: true
                            }
                        }

                        HusText {
                            visible: root.scanData.scanned_at !== "" && !root.scanning
                            text: "上次扫描 " + root.scanData.scanned_at
                            font.pixelSize: root.fsPx(11)
                            color: Theme.textTertiary
                        }
                        HusButton {
                            text: root.scanning ? "扫描中..." : "开始扫描"
                            type: HusButton.Type_Primary
                            enabled: !root.scanning
                            onClicked: bridge.startDiskScan()
                        }
                        HusButton {
                            visible: root.scanning
                            text: "停止"
                            type: HusButton.Type_Outlined
                            onClicked: bridge.cancelDiskScan()
                        }
                    }

                    // 扫描进度条
                    Rectangle {
                        visible: root.scanning
                        Layout.fillWidth: true
                        Layout.preferredHeight: scanCol.implicitHeight + 16
                        radius: 8
                        color: Theme.successSoft
                        border.color: "#bbf7d0"
                        border.width: 1

                        ColumnLayout {
                            id: scanCol
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.verticalCenter: parent.verticalCenter
                            anchors.leftMargin: 12
                            anchors.rightMargin: 12
                            spacing: 6

                            RowLayout {
                                Layout.fillWidth: true
                                HusText {
                                    text: "正在扫描磁盘占用…"
                                    font.pixelSize: root.fsPx(12)
                                    font.bold: true
                                    color: Theme.accentStrong
                                    Layout.fillWidth: true
                                }
                                HusText {
                                    text: root.scanProgress.done + " / " + root.scanProgress.total
                                    font.family: "Consolas"
                                    font.pixelSize: root.fsPx(12)
                                    font.bold: true
                                    color: Theme.accentStrong
                                }
                            }

                            Rectangle {
                                Layout.fillWidth: true
                                Layout.preferredHeight: 6
                                radius: 3
                                color: "#d1fae5"

                                Rectangle {
                                    width: parent.width * (root.scanProgress.total > 0
                                           ? root.scanProgress.done / root.scanProgress.total : 0)
                                    height: parent.height
                                    radius: 3
                                    color: Theme.accent
                                }
                            }
                        }
                    }

                    // 汇总 KPI + 盘符剩余空间瓷砖
                    GridLayout {
                        Layout.fillWidth: true
                        columns: Math.max(1, Math.min(4, Math.max(1, (root.scanData.overview || []).length + 1)))
                        columnSpacing: 10
                        rowSpacing: 10

                        // 合计占用瓷砖
                        Rectangle {
                            Layout.fillWidth: true
                            Layout.preferredWidth: 1
                            Layout.preferredHeight: 62
                            radius: 10
                            color: Theme.bgSubtle
                            border.color: Theme.hairline
                            border.width: 1
                            clip: true

                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: 12
                                anchors.rightMargin: 12
                                spacing: 10

                                Rectangle {
                                    width: 3
                                    height: 30
                                    radius: 2
                                    color: Theme.accent
                                }
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 2
                                    HusText {
                                        text: "合计占用"
                                        font.pixelSize: root.fsPx(11)
                                        color: Theme.textSecondary
                                    }
                                    HusText {
                                        text: root.fmtSize(root.grandTotal())
                                        font.pixelSize: root.fsPx(17)
                                        font.bold: true
                                        color: Theme.text
                                    }
                                }
                            }
                        }

                        // 各盘符剩余空间瓷砖
                        Repeater {
                            model: root.scanData.overview || []
                            delegate: Rectangle {
                                id: drvTile
                                required property var modelData
                                readonly property real usedRatio: root.driveUsedRatio(modelData)
                                readonly property bool tight: usedRatio >= 0.9

                                Layout.fillWidth: true
                                Layout.preferredWidth: 1
                                Layout.preferredHeight: 62
                                radius: 10
                                color: Theme.bgSubtle
                                border.color: drvTile.tight ? "#fecaca" : Theme.hairline
                                border.width: 1
                                clip: true

                                ColumnLayout {
                                    anchors.fill: parent
                                    anchors.leftMargin: 12
                                    anchors.rightMargin: 12
                                    anchors.topMargin: 9
                                    anchors.bottomMargin: 9
                                    spacing: 6

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6
                                        HusText {
                                            text: drvTile.modelData.drive || ""
                                            font.family: "Consolas"
                                            font.pixelSize: root.fsPx(13)
                                            font.bold: true
                                            color: Theme.text
                                        }
                                        Item { Layout.fillWidth: true }
                                        HusText {
                                            text: "剩 " + root.fmtSize(drvTile.modelData.free) + " / " + root.fmtSize(drvTile.modelData.total)
                                            font.pixelSize: root.fsPx(11)
                                            color: drvTile.tight ? Theme.danger : Theme.textSecondary
                                        }
                                    }

                                    Rectangle {
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: 5
                                        radius: 3
                                        color: Theme.border

                                        Rectangle {
                                            width: parent.width * drvTile.usedRatio
                                            height: parent.height
                                            radius: 3
                                            color: drvTile.tight ? Theme.danger : (drvTile.usedRatio >= 0.78 ? Theme.warning : Theme.info)
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }

            // ── 三组清单 ──
            Repeater {
                model: root.sections

                delegate: HusCard {
                    id: groupCard
                    required property var modelData
                    readonly property string groupKey: modelData.key
                    readonly property real groupMax: root.groupMax(groupKey)
                    readonly property var groupItems: root.itemsFor(groupKey)
                    readonly property real groupSum: root.groupTotal(groupKey)
                    Layout.fillWidth: true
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
                                color: groupCard.modelData.softBg
                                border.color: groupCard.modelData.borderColor
                                border.width: 1

                                HusIconText {
                                    anchors.centerIn: parent
                                    iconSource: groupCard.modelData.icon
                                    iconSize: 15
                                    color: groupCard.modelData.barColor
                                }
                            }

                            HusText {
                                text: groupCard.modelData.label
                                font.pixelSize: root.fsPx(15)
                                font.bold: true
                                color: Theme.text
                            }
                            HusTag {
                                text: groupCard.groupItems.length + " 项"
                                tagState: HusTag.State_Default
                            }
                            Item { Layout.fillWidth: true }
                            HusText {
                                text: root.fmtSize(groupCard.groupSum)
                                font.family: "Consolas"
                                font.pixelSize: root.fsPx(14)
                                font.bold: true
                                color: Theme.text
                            }
                        }

                        Rectangle {
                            Layout.fillWidth: true
                            Layout.preferredHeight: 1
                            color: Theme.hairline
                        }

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 6

                            Repeater {
                                model: groupCard.groupItems

                                delegate: Rectangle {
                                    id: rowCard
                                    required property var modelData
                                    readonly property bool exists: !!modelData.exists
                                    readonly property real ratio: groupCard.groupMax > 0
                                        ? Number(modelData.size || 0) / groupCard.groupMax : 0
                                    readonly property string subText: root.pathSubtitle(modelData)

                                    Layout.fillWidth: true
                                    Layout.preferredHeight: rowInner.implicitHeight + 16
                                    radius: 8
                                    color: rowHover.containsMouse ? Theme.bgHover : Theme.bgSubtle
                                    border.color: rowHover.containsMouse ? Theme.borderStrong : Theme.hairline
                                    border.width: 1

                                    MouseArea {
                                        id: rowHover
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        acceptedButtons: Qt.NoButton
                                    }

                                    ColumnLayout {
                                        id: rowInner
                                        anchors.left: parent.left
                                        anchors.right: parent.right
                                        anchors.verticalCenter: parent.verticalCenter
                                        anchors.leftMargin: 12
                                        anchors.rightMargin: 10
                                        spacing: 4

                                        RowLayout {
                                            spacing: 10
                                            Layout.fillWidth: true

                                            RowLayout {
                                                Layout.preferredWidth: Math.round(230 * root.fs)
                                                Layout.maximumWidth: Math.round(250 * root.fs)
                                                spacing: 6

                                                Rectangle {
                                                    width: 6
                                                    height: 6
                                                    radius: 3
                                                    color: rowCard.exists ? groupCard.modelData.barColor : Theme.borderStrong
                                                }

                                                HusText {
                                                    text: rowCard.modelData.name +
                                                          (rowCard.modelData.group === "games" && !rowCard.exists
                                                           ? "（路径待发现）" : "")
                                                    font.pixelSize: root.fsPx(13)
                                                    font.bold: rowCard.exists
                                                    color: rowCard.exists ? Theme.text : Theme.textTertiary
                                                    elide: Text.ElideRight
                                                    Layout.fillWidth: true
                                                }
                                            }

                                            Rectangle {
                                                Layout.fillWidth: true
                                                Layout.preferredHeight: 7
                                                radius: 4
                                                color: Theme.border

                                                Rectangle {
                                                    width: parent.width * rowCard.ratio
                                                    height: parent.height
                                                    radius: 4
                                                    color: rowCard.exists ? groupCard.modelData.barColor : Theme.textDisabled
                                                }
                                            }

                                            HusText {
                                                text: rowCard.exists ? root.fmtSize(rowCard.modelData.size) : "—"
                                                font.family: "Consolas"
                                                font.pixelSize: root.fsPx(13)
                                                font.bold: true
                                                color: rowCard.exists ? Theme.text : Theme.textTertiary
                                                Layout.preferredWidth: Math.round(92 * root.fs)
                                                horizontalAlignment: Text.AlignRight
                                            }

                                            HusButton {
                                                visible: (rowCard.modelData.path || "") !== ""
                                                text: "打开"
                                                type: HusButton.Type_Outlined
                                                onClicked: Qt.openUrlExternally(
                                                    "file:///" + rowCard.modelData.path.replace(/\\/g, "/"))
                                            }
                                            HusButton {
                                                visible: rowCard.modelData.group === "games"
                                                text: "改目录"
                                                type: HusButton.Type_Outlined
                                                enabled: !root.scanning
                                                onClicked: {
                                                    overrideDialog.gameKey = rowCard.modelData.key
                                                    overrideDialog.open()
                                                }
                                            }
                                        }

                                        HusText {
                                            objectName: "diskSubtitle_" + rowCard.modelData.key
                                            text: rowCard.subText
                                            visible: rowCard.subText !== ""
                                            font.family: rowCard.modelData.path ? "Consolas" : ""
                                            font.pixelSize: root.fsPx(11)
                                            color: Theme.textTertiary
                                            elide: Text.ElideMiddle
                                            Layout.fillWidth: true
                                            leftPadding: 12
                                        }
                                    }
                                }
                            }
                        }

                        HusText {
                            visible: groupCard.groupItems.length === 0
                            text: "暂无项目，点击右上角「开始扫描」统计占用。"
                            font.pixelSize: root.fsPx(12)
                            color: Theme.textTertiary
                        }
                    }
                }
            }

            Item { Layout.preferredHeight: 4 }
        }
    }
}
