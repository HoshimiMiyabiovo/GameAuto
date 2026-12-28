import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import QtQuick.Dialogs
import HuskarUI.Basic
import "../components"

// 统一抽卡记录：原神 / 星铁 / 绝区零 / 鸣潮 / 终末地 / 无限暖暖 / 异环 / 蓝色星原
Item {
    id: root
    objectName: "gachaView"
    readonly property real fs: Application.window ? Application.window.fontScale : 1

    // 字号下限：窗口变窄时 fs 会把小字压糊
    function fsPx(base) { return Math.max(12, Math.round(base * root.fs)) }

    readonly property int padMinCell: 200
    readonly property int recentMinW: 168
    readonly property int recentMaxW: 268

    readonly property real statTotal: Math.max(640, root.width - 60)
    function statNameW() { return Math.max(180, Math.min(380, Math.round(root.statTotal * 0.26))) }
    function statNumW() { return Math.max(60, (root.statTotal - 20 - root.statNameW() - 8 * 6) / 6) }

    property var hub: ({})
    property string selectedGame: "hk4e"
    property string selectedUid: ""

    // 出金明细（卡池行内联展开）
    property var recordPayload: ({})
    property bool recordsLoading: false
    property bool recordsReady: false
    property string recordsForGame: ""
    property string recordsForUid: ""
    property string expandedPool: ""
    property string recordFocusName: ""
    property string recordFocusTime: ""
    property string pendingScrollPool: ""

    property var fallbackGames: [
        { code: "hk4e", label: "原神", high_label: "5★", record_count: 0 },
        { code: "hkrpg", label: "星穹铁道", high_label: "5★", record_count: 0 },
        { code: "nap", label: "绝区零", high_label: "S级", record_count: 0 },
        { code: "wuwa", label: "鸣潮", high_label: "5★", record_count: 0 },
        { code: "endfield", label: "终末地", high_label: "6★", record_count: 0 },
        { code: "nikki", label: "无限暖暖", high_label: "5★", record_count: 0 },
        { code: "nte", label: "异环", high_label: "S级", record_count: 0 },
        { code: "azur_promilia", label: "蓝色星原", high_label: "5★", record_count: 0 }
    ]

    readonly property var gameDefs: (hub.games && hub.games.length > 0) ? hub.games : fallbackGames
    readonly property var overview: hub.overview || ({})
    readonly property var pools: hub.pools || []
    readonly property var recent: hub.recent || []
    readonly property var topItems: hub.top_items || []
    readonly property var luckHead: (hub.luck && hub.luck.headline) ? hub.luck.headline : ({})
    readonly property string highLabel: hub.high_label || "5★"
    readonly property bool pageActive: bridge.currentView === "gacha"

    // 蓝色星原外部悠悠采集器（用户自备 exe，本程序不提供下载）
    property var azurYoyo: ({})
    readonly property bool azurYoyoRunning: !!azurYoyo.running
    readonly property bool azurYoyoBusy: !!azurYoyo.busy
    readonly property bool azurYoyoInstalled: !!azurYoyo.installed

    function refreshAzurYoyo() {
        var raw = bridge.getAzurYoyoState()
        try { root.azurYoyo = JSON.parse(raw || "{}") } catch (e) { root.azurYoyo = ({}) }
        if (!root.azurYoyoBusy && azurYoyoSwitch) azurYoyoSwitch.checked = root.azurYoyoRunning
    }

    function toggleAzurYoyo(on) {
        if (!bridge.setAzurYoyoEnabled(on)) {
            root.refreshAzurYoyo()
            // 没选过程序时点「启动」：除了提示，直接把选程序对话框打开，
            // 避免开关弹回、用户以为点击无响应。
            if (on && !root.azurYoyoInstalled && !root.azurYoyoBusy && !root.azurYoyoRunning)
                azurYoyoExeDialog.open()
        }
    }

    Component.onCompleted: {
        bridge.loadGachaHub(root.selectedGame)
        bridge.loadCredentials()
        root.refreshAzurYoyo()
    }

    function categoryLabel(cat) {
        if (cat === "character") return "角色"
        if (cat === "weapon") return "武器"
        if (cat === "standard") return "常驻"
        if (cat === "bangboo") return "邦布"
        if (cat === "outfit") return "套装"
        return cat || "其他"
    }

    function categoryColor(cat) {
        if (cat === "weapon") return Theme.warning
        if (cat === "standard") return Theme.info
        if (cat === "bangboo") return "#7c3aed"
        if (cat === "outfit") return "#db2777"
        return Theme.success
    }

    function fmtRate(value) {
        if (value === undefined || value === null || value === "") return "0%"
        if (typeof value === "number") return value.toFixed(1) + "%"
        var text = String(value)
        if (text.indexOf("%") >= 0) return text
        var n = Number(text)
        return isNaN(n) ? text : n.toFixed(1) + "%"
    }

    function fmtNum1(value) {
        if (value === undefined || value === null || value === "") return "0"
        var n = Number(value)
        if (isNaN(n)) return String(value)
        var rounded = Math.round(n * 10) / 10
        return rounded === Math.floor(rounded) ? String(rounded) : rounded.toFixed(1)
    }

    function fmtTime(value) {
        var text = String(value || "")
        return text.length > 16 ? text.substring(0, 16) : text
    }

    function recordsForPool(name) {
        var rows = (root.recordPayload && root.recordPayload.records) ? root.recordPayload.records : []
        var out = []
        for (var i = 0; i < rows.length; i++) {
            if (String(rows[i].pool_name || "") === String(name || "")) out.push(rows[i])
        }
        return out
    }

    function isFocusedRecord(row) {
        if (!root.recordFocusName && !root.recordFocusTime) return false
        return (!root.recordFocusName || String(row.name || "") === root.recordFocusName)
               && (!root.recordFocusTime || String(row.time || "") === root.recordFocusTime)
    }

    function luckBadgeColors(tag) {
        if (tag === "欧") return [Theme.successSoft, "#15803d"]
        if (tag === "非") return [Theme.dangerSoft, "#b91c1c"]
        return [Theme.warningSoft, "#b45309"]
    }

    function pityBarColor(tag) {
        if (tag === "欧") return Theme.success
        if (tag === "正常") return Theme.warning
        if (tag === "非") return Theme.danger
        return Theme.textTertiary
    }

    function upStatsFor(poolName) {
        var all = (root.recordPayload && root.recordPayload.pool_stats) ? root.recordPayload.pool_stats : ({})
        var stats = all[String(poolName || "")]
        if (!stats) {
            return { total: 0, up: 0, lost: 0, guaranteed: 0, fifty_fifty_total: 0, off_rate_text: "", state_text: "" }
        }
        return stats
    }

    function clearRecordCache() {
        root.expandedPool = ""
        root.recordsReady = false
        root.recordsForGame = ""
        root.recordsForUid = ""
        root.recordPayload = ({})
        root.recordFocusName = ""
        root.recordFocusTime = ""
        root.pendingScrollPool = ""
        root.recordsLoading = false
    }

    function ensureRecords() {
        if (root.recordsReady && root.recordsForGame === root.selectedGame
                && root.recordsForUid === root.selectedUid) return
        root.recordsReady = false
        root.recordsLoading = true
        root.recordPayload = ({})
        bridge.loadGachaRecords(root.selectedGame, root.selectedUid, "")
    }

    function togglePool(poolName) {
        var name = String(poolName || "")
        if (root.expandedPool === name) {
            root.expandedPool = ""
            root.recordFocusName = ""
            root.recordFocusTime = ""
            return
        }
        root.expandedPool = name
        root.recordFocusName = ""
        root.recordFocusTime = ""
        root.pendingScrollPool = ""
        root.ensureRecords()
    }

    function expandPoolFromRecent(poolName, focusName, focusTime) {
        var name = String(poolName || "")
        if (!name) return
        root.expandedPool = name
        root.recordFocusName = String(focusName || "")
        root.recordFocusTime = String(focusTime || "")
        root.ensureRecords()
        root.pendingScrollPool = root.recordsReady ? "" : name
        scrollTimer.targetPool = name
        scrollTimer.precise = root.recordFocusName !== "" || root.recordFocusTime !== ""
        scrollTimer.restart()
    }

    function scrollToPool(poolName, precise) {
        if (!mainScroll || !mainScroll.contentItem || !poolRowRepeater) return
        var list = root.pools || []
        var index = -1
        for (var i = 0; i < list.length; i++) {
            if (String(list[i].pool_name || "") === String(poolName)) { index = i; break }
        }
        if (index < 0) return
        var item = poolRowRepeater.itemAt(index)
        if (!item) return
        var y = item.mapToItem(scrollColumn, 0, 0).y
        if (precise) {
            var rows = root.recordsForPool(poolName)
            for (var j = 0; j < rows.length; j++) {
                if (root.isFocusedRecord(rows[j])) {
                    y += 42 + 4 + j * 44
                    break
                }
            }
        }
        var maxY = Math.max(0, mainScroll.contentItem.contentHeight - mainScroll.contentItem.height)
        mainScroll.contentItem.contentY = Math.max(0, Math.min(y - 8, maxY))
    }

    function applyRecords(jsonStr) {
        var payload = ({})
        try { payload = JSON.parse(jsonStr || "{}") } catch (e) { payload = ({}) }
        if (String(payload.game_code || "") !== String(root.selectedGame)
                || String(payload.uid || "") !== String(root.selectedUid)) return
        root.recordPayload = payload
        root.recordsLoading = false
        root.recordsReady = true
        root.recordsForGame = String(payload.game_code || root.selectedGame)
        root.recordsForUid = String(payload.uid || root.selectedUid)
        var pool = root.pendingScrollPool
        root.pendingScrollPool = ""
        if (pool) {
            scrollTimer.targetPool = pool
            scrollTimer.precise = root.recordFocusName !== "" || root.recordFocusTime !== ""
            scrollTimer.restart()
        }
    }

    function applyHub(h) {
        root.hub = h || ({})
        uidModel.clear()
        var accounts = root.hub.accounts || []
        for (var i = 0; i < accounts.length; i++) {
            uidModel.append({
                label: accounts[i].uid + "  (" + (accounts[i].total_records || 0) + " 条)",
                uid: String(accounts[i].uid || "")
            })
        }
        var uid = String(root.hub.uid || "")
        if (uid !== root.selectedUid) root.clearRecordCache()
        var index = -1
        for (var j = 0; j < uidModel.count; j++) {
            if (String(uidModel.get(j).uid) === uid) { index = j; break }
        }
        uidSelect.currentIndex = index
        root.selectedUid = uid
        if (root.hub.game_code) root.selectedGame = root.hub.game_code
        root.updateDisplay()
    }

    function updateDisplay() {
        var ov = root.overview
        totalCard.value = ov.total_pulls || 0
        highCard.value = ov.high_rarity_count || 0
        rateCard.value = root.fmtRate(ov.high_rarity_rate)
        avgCard.value = root.fmtNum1(ov.average_pity)
        pityCard.value = ov.current_pity || 0
        var from = ov.earliest_time ? root.fmtTime(ov.earliest_time).substring(0, 10) : ""
        var to = ov.latest_time ? root.fmtTime(ov.latest_time).substring(0, 10) : ""
        rangeCard.value = from && to ? (from.substring(0, 7) + " ~ " + to.substring(0, 7)) : (ov.latest_import ? root.fmtTime(ov.latest_import).substring(0, 10) : "-")
        rangeCard.note = ov.latest_import ? ("最近导入 " + root.fmtTime(ov.latest_import)) : "等待导入"

        totalCard.note = "账号 " + (ov.account_count || 0) + " 个 · 导入 " + (ov.import_count || 0) + " 次"
        highCard.note = root.highLabel + " 出货"
        rateCard.note = "每 100 抽"
        avgCard.note = "按出金记录计算"
        pityCard.note = "当前最大垫数"

        if (luckHead.off_rate_text && luckHead.off_rate_text !== "-") {
            luckCard.value = luckHead.off_rate_text
            luckCard.note = luckHead.state_text || ""
        } else {
            luckCard.value = "-"
            luckCard.note = "该游戏暂不统计歪率"
        }
        var catalog = root.hub.catalog || ({})
        catalogCard.value = catalog.updated_at ? root.fmtTime(new Date(catalog.updated_at * 1000).toISOString()).replace("T", " ") : "-"
        catalogCard.note = (catalog.errors && catalog.errors.length > 0)
            ? ("图鉴有 " + catalog.errors.length + " 项更新失败")
            : "头像/名称图鉴"
    }

    function selectGame(code) {
        if (root.selectedGame === code && String(root.hub.game_code || "") === code) return
        root.selectedGame = code
        root.selectedUid = ""
        root.clearRecordCache()
        uidModel.clear()
        bridge.loadGachaHub(code)
    }

    // 卡片小标题组件（图标 + 粗体标题 + 右侧副标）
    component SectionHeader: RowLayout {
        property var iconSource: HusIcon.AppstoreOutlined
        property string titleText: ""
        property string subText: ""
        property color iconColor: Theme.accent
        property color iconBg: Theme.bgSelected
        property color iconBorder: "#bbf7d0"

        Layout.fillWidth: true
        spacing: 10

        Rectangle {
            Layout.preferredWidth: 28
            Layout.preferredHeight: 28
            radius: 7
            color: iconBg
            border.color: iconBorder
            border.width: 1

            HusIconText {
                anchors.centerIn: parent
                iconSource: parent.parent.iconSource
                iconSize: 14
                color: iconColor
            }
        }
        HusText {
            text: titleText
            font.pixelSize: root.fsPx(15)
            font.bold: true
            color: Theme.text
        }
        HusText {
            visible: subText !== ""
            text: subText
            font.pixelSize: Math.max(11, root.fsPx(11))
            color: Theme.textSecondary
            Layout.fillWidth: true
            elide: Text.ElideRight
        }
        Item { visible: subText === ""; Layout.fillWidth: true }
    }

    ListModel { id: uidModel }

    Timer {
        id: scrollTimer
        interval: 60
        repeat: false
        property string targetPool: ""
        property bool precise: false
        onTriggered: root.scrollToPool(targetPool, precise)
    }

    Timer {
        id: azurYoyoTimer
        interval: 1500
        repeat: true
        running: root.visible && root.selectedGame === "azur_promilia"
        onTriggered: root.refreshAzurYoyo()
    }

    Connections {
        target: bridge
        function onGachaHubChanged(jsonStr) {
            try { root.applyHub(JSON.parse(jsonStr || "{}")) } catch (e) { root.applyHub({}) }
        }
        function onGachaRecordsChanged(jsonStr) {
            root.applyRecords(jsonStr)
        }
        function onCredentialsChanged(jsonStr) {
            try {
                var creds = JSON.parse(jsonStr || "{}")
                var mihoyo = creds.mihoyo_sign || {}
                if (mihoyo.cookie) mihoyoCookieInput.text = mihoyo.cookie
                var browser = String(mihoyo.browser || "edge")
                for (var bi = 0; bi < mihoyoBrowserSelect.model.count; bi++) {
                    if (mihoyoBrowserSelect.model.get(bi).value === browser) {
                        mihoyoBrowserSelect.currentIndex = bi
                        break
                    }
                }
                genshinSignCheck.checked = !!(mihoyo.enabled_games && mihoyo.enabled_games.genshin)
                honkaiSrSignCheck.checked = !!(mihoyo.enabled_games && mihoyo.enabled_games.honkai_sr)
                zzzSignCheck.checked = !!(mihoyo.enabled_games && mihoyo.enabled_games.zzz)
                mihoyoStartupCheck.checked = !!mihoyo.startup_sign
                var dev = mihoyo.device || null
                if (dev && (dev.fp || dev.deviceFingerprint)) {
                    var parts = ["已绑定"]
                    parts.push(dev.fp ? ("fp " + dev.fp.substring(0, 8) + "…") : "fp 待生成")
                    if (dev.deviceModel) parts.push(dev.deviceModel)
                    if (dev.registered) parts.push("已注册设备")
                    mihoyoDeviceStatus.text = parts.join(" · ")
                    mihoyoDeviceStatus.color = Theme.success
                } else {
                    mihoyoDeviceStatus.text = "未绑定"
                    mihoyoDeviceStatus.color = Theme.textSecondary
                }

                var eg = creds.endfield_gacha || {}
                if (eg.token) endfieldGachaTokenInput.text = eg.token
                if (eg.uid) endfieldGachaUidInput.text = eg.uid
                if (eg.server_id) endfieldGachaServerInput.text = eg.server_id
                var egProvider = eg.provider || "hypergryph"
                for (var i = 0; i < endfieldGachaProviderSelect.model.count; i++) {
                    if (endfieldGachaProviderSelect.model.get(i).value === egProvider) {
                        endfieldGachaProviderSelect.currentIndex = i
                        break
                    }
                }

                var wuwaGacha = creds.wuwa_gacha || {}
                if (wuwaGacha.link) wuwaManualLinkInput.text = wuwaGacha.link
            } catch (e) { /* ignore */ }
        }
    }

    // ── 文件选择器 ──
    FileDialog {
        id: hoyoFileDialog
        title: "选择 UIGF JSON 文件"
        nameFilters: ["JSON 文件 (*.json)", "所有文件 (*)"]
        onAccepted: {
            var path = decodeURIComponent(selectedFile.toString().replace(/^file:\/\/\//, ""))
            bridge.importGachaFile(path)
        }
    }
    FileDialog {
        id: hoyoDbDialog
        title: "选择 HoYo.Gacha 数据库（HoYo.Gacha.v1.db）"
        nameFilters: ["SQLite 数据库 (*.db)", "所有文件 (*)"]
        onAccepted: {
            var path = decodeURIComponent(selectedFile.toString().replace(/^file:\/\/\//, ""))
            bridge.importHoyogachaDb(path, root.hub.label || root.selectedGame)
        }
    }
    FileDialog {
        id: wuwaFileDialog
        title: "选择 WutheringWavesTool 的 pool.json（可多选）"
        nameFilters: ["JSON 文件 (*.json)", "所有文件 (*)"]
        fileMode: FileDialog.OpenFiles
        onAccepted: {
            var paths = []
            for (var i = 0; i < selectedFiles.length; i++) {
                paths.push(decodeURIComponent(selectedFiles[i].toString().replace(/^file:\/\/\//, "")))
            }
            bridge.importWuwaGachaFromJson(JSON.stringify(paths))
        }
    }
    FileDialog {
        id: endfieldFileDialog
        title: "选择终末地抽卡 JSON 文件"
        nameFilters: ["JSON 文件 (*.json)", "所有文件 (*)"]
        onAccepted: {
            var path = decodeURIComponent(selectedFile.toString().replace(/^file:\/\/\//, ""))
            bridge.importEndfieldGacha(path)
        }
    }
    FileDialog {
        id: nteFileDialog
        title: "选择绝区零 NTE_Gacha_Exporter 导出的 JSON"
        nameFilters: ["JSON 文件 (*.json)", "所有文件 (*)"]
        onAccepted: {
            var path = decodeURIComponent(selectedFile.toString().replace(/^file:\/\/\//, ""))
            bridge.importNteGacha(path)
        }
    }
    FileDialog {
        id: azurYoyoFileDialog
        title: "选择悠悠采集器导出的 data.json"
        nameFilters: ["JSON 文件 (*.json)", "所有文件 (*)"]
        onAccepted: {
            var path = decodeURIComponent(selectedFile.toString().replace(/^file:\/\/\//, ""))
            bridge.importAzurYoyo(path)
        }
    }
    FileDialog {
        id: azurYoyoExeDialog
        title: "选择悠悠采集器程序（自行下载，本程序不提供下载）"
        nameFilters: ["可执行文件 (*.exe)", "所有文件 (*)"]
        onAccepted: {
            var path = decodeURIComponent(selectedFile.toString().replace(/^file:\/\/\//, ""))
            bridge.setAzurYoyoExe(path)
            root.refreshAzurYoyo()
        }
    }

    ScrollView {
        id: mainScroll
        objectName: "gachaMainScroll"
        anchors.fill: parent
        clip: true
        contentWidth: availableWidth

        ColumnLayout {
            id: scrollColumn
            width: parent.width
            spacing: 14

            // ── 顶部：页头 + 游戏胶囊栏 + 账号 ──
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
                                iconSource: HusIcon.GiftOutlined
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
                                    text: "抽卡记录"
                                    font.pixelSize: root.fsPx(20)
                                    font.bold: true
                                    color: Theme.text
                                }
                                HusTag {
                                    visible: (root.overview.total_pulls || 0) > 0
                                    text: "共 " + (root.overview.total_pulls || 0) + " 抽"
                                    tagState: HusTag.State_Success
                                }
                            }
                            HusText {
                                text: "统一汇总多游戏抽卡流水、垫数进度、UP 歪率与出金明细，支持日志/缓存/API/文件多方式同步。"
                                font.pixelSize: root.fsPx(12)
                                color: Theme.textSecondary
                                elide: Text.ElideRight
                                Layout.fillWidth: true
                            }
                        }

                        HusSelect {
                            id: uidSelect
                            Layout.preferredWidth: 230
                            clearEnabled: false
                            model: uidModel
                            currentIndex: -1
                            onActivated: {
                                if (currentIndex >= 0 && currentIndex < uidModel.count) {
                                    root.selectedUid = String(uidModel.get(currentIndex).uid)
                                    root.clearRecordCache()
                                    bridge.loadGachaHubAnalysis(root.selectedGame, root.selectedUid)
                                }
                            }
                        }

                        HusButton {
                            text: "刷新"
                            type: HusButton.Type_Outlined
                            onClicked: bridge.loadGachaHub(root.selectedGame)
                        }
                    }

                    // 游戏切换胶囊栏
                    Flow {
                        Layout.fillWidth: true
                        spacing: 7
                        Repeater {
                            model: root.gameDefs
                            delegate: Rectangle {
                                id: gamePill
                                required property var modelData
                                readonly property bool active: root.selectedGame === modelData.code
                                readonly property int recCnt: Number(modelData.record_count || 0)

                                width: gpRow.implicitWidth + 22
                                height: 32
                                radius: 16
                                color: active ? Theme.bgSelected : (gpArea.containsMouse ? Theme.bgHover : Theme.bgSurface)
                                border.color: active ? Theme.accent : (gpArea.containsMouse ? Theme.borderStrong : Theme.border)
                                border.width: 1

                                Row {
                                    id: gpRow
                                    anchors.centerIn: parent
                                    spacing: 6
                                    HusText {
                                        anchors.verticalCenter: parent.verticalCenter
                                        text: gamePill.modelData.label
                                        font.pixelSize: root.fsPx(12)
                                        font.bold: gamePill.active
                                        color: gamePill.active ? Theme.accentStrong : Theme.text
                                    }
                                    Rectangle {
                                        visible: gamePill.recCnt > 0
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: Math.max(20, gpCnt.implicitWidth + 10)
                                        height: 18
                                        radius: 9
                                        color: gamePill.active ? "#d1fae5" : Theme.bgSubtle
                                        HusText {
                                            id: gpCnt
                                            anchors.centerIn: parent
                                            text: String(gamePill.recCnt)
                                            font.pixelSize: Math.max(10, Math.round(10 * root.fs))
                                            font.bold: true
                                            color: gamePill.active ? Theme.accentStrong : Theme.textSecondary
                                        }
                                    }
                                }

                                MouseArea {
                                    id: gpArea
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: root.selectGame(gamePill.modelData.code)
                                }
                            }
                        }
                    }

                    HusText {
                        visible: !!root.hub.error
                        text: root.hub.error || ""
                        color: Theme.danger
                        font.pixelSize: root.fsPx(12)
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }
                }
            }

            // ── KPI 概览 ──
            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                GachaMetricCard { id: totalCard; title: "总抽数"; value: "0"; note: "等待导入"; accent: Theme.info; Layout.fillWidth: true }
                GachaMetricCard { id: highCard; title: "出金数"; value: "0"; note: "等待导入"; accent: "#d4a017"; Layout.fillWidth: true }
                GachaMetricCard { id: rateCard; title: "出货率"; value: "0%"; note: "等待导入"; accent: Theme.success; Layout.fillWidth: true }
                GachaMetricCard { id: avgCard; title: "平均出金"; value: "0"; note: "等待导入"; accent: "#7c3aed"; Layout.fillWidth: true }
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                GachaMetricCard { id: pityCard; title: "当前垫数"; value: "0"; note: "等待导入"; accent: Theme.warning; Layout.fillWidth: true }
                GachaMetricCard { id: luckCard; title: "UP 歪率"; value: "-"; note: "等待导入"; accent: Theme.danger; Layout.fillWidth: true }
                GachaMetricCard { id: rangeCard; title: "记录范围"; value: "-"; note: "等待导入"; accent: "#0891b2"; Layout.fillWidth: true }
                GachaMetricCard { id: catalogCard; title: "图鉴更新"; value: "-"; note: "头像/名称图鉴"; accent: Theme.textSecondary; Layout.fillWidth: true }
            }

            // ── 卡池垫数 ──
            HusCard {
                Layout.fillWidth: true
                padding: 16
                visible: root.pools.length > 0

                contentItem: ColumnLayout {
                    spacing: 12
                    SectionHeader {
                        iconSource: HusIcon.DashboardOutlined
                        titleText: "卡池垫数"
                        subText: "点击卡片跳转并展开对应卡池出金明细"
                    }

                    GridLayout {
                        id: padGrid
                        Layout.fillWidth: true
                        columnSpacing: 10
                        rowSpacing: 10
                        columns: Math.max(1, Math.min(root.pools.length,
                                    Math.floor((padGrid.width + padGrid.columnSpacing)
                                               / (root.padMinCell + padGrid.columnSpacing))))

                        Repeater {
                            model: root.pools
                            delegate: Rectangle {
                                required property var modelData
                                objectName: "gachaPadCard"
                                Layout.fillWidth: true
                                Layout.preferredHeight: 72
                                radius: 10
                                color: padMouse.containsMouse ? Theme.bgHover : Theme.bgSubtle
                                border.color: padMouse.containsMouse ? "#d4a017" : Theme.hairline
                                border.width: 1

                                MouseArea {
                                    id: padMouse
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: root.expandPoolFromRecent(modelData.pool_name, "", "")
                                }

                                Rectangle {
                                    anchors.left: parent.left
                                    anchors.top: parent.top
                                    anchors.bottom: parent.bottom
                                    anchors.leftMargin: 4
                                    anchors.topMargin: 10
                                    anchors.bottomMargin: 10
                                    width: 3
                                    radius: 1.5
                                    color: root.categoryColor(modelData.category)
                                }

                                ColumnLayout {
                                    anchors.fill: parent
                                    anchors.leftMargin: 14
                                    anchors.rightMargin: 10
                                    anchors.topMargin: 8
                                    anchors.bottomMargin: 8
                                    spacing: 4
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6
                                        HusText {
                                            text: modelData.pool_name || "?"
                                            font.pixelSize: root.fsPx(13)
                                            font.bold: true
                                            color: Theme.text
                                            Layout.fillWidth: true
                                            elide: Text.ElideRight
                                        }
                                        Rectangle {
                                            objectName: "gachaPadMechanicTag"
                                            visible: String(modelData.mechanic_tag || "") !== ""
                                            implicitWidth: padMechanicTagText.implicitWidth + 10
                                            implicitHeight: 17
                                            radius: 8
                                            color: Theme.dangerSoft
                                            border.color: "#fecaca"
                                            border.width: 1
                                            HusText {
                                                id: padMechanicTagText
                                                anchors.centerIn: parent
                                                text: String(modelData.mechanic_tag || "")
                                                color: Theme.danger
                                                font.pixelSize: Math.max(10, Math.round(10 * root.fs))
                                                font.bold: true
                                            }
                                        }
                                        Rectangle {
                                            implicitWidth: 36; implicitHeight: 18; radius: 9
                                            color: root.categoryColor(modelData.category)
                                            HusText {
                                                anchors.centerIn: parent
                                                text: root.categoryLabel(modelData.category)
                                                color: "#ffffff"
                                                font.pixelSize: Math.max(10, Math.round(10 * root.fs))
                                                font.bold: true
                                            }
                                        }
                                    }
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6
                                        HusText {
                                            text: "当前 " + (modelData.current_pity_estimated && (modelData.current_pity || 0) > 0 ? "≈" : "")
                                                  + (modelData.current_pity || 0) + " / " + (modelData.pity_cap || 90) + " 抽"
                                            font.family: "Consolas"
                                            font.pixelSize: root.fsPx(12)
                                            color: root.categoryColor(modelData.category)
                                            font.bold: true
                                        }
                                        HusText {
                                            text: (modelData.total_pulls || 0) + " 抽 · "
                                                  + (modelData.high_noun || "出金") + " " + (modelData.high_rarity_count || 0)
                                            font.pixelSize: Math.max(11, Math.round(11 * root.fs))
                                            color: Theme.textSecondary
                                            Layout.fillWidth: true
                                            horizontalAlignment: Text.AlignRight
                                            elide: Text.ElideRight
                                        }
                                    }
                                    Rectangle {
                                        Layout.fillWidth: true
                                        height: 5
                                        radius: 3
                                        color: Theme.border
                                        Rectangle {
                                            width: parent.width * Math.min(1, (modelData.current_pity || 0) / Math.max(1, modelData.pity_cap || 90))
                                            height: parent.height
                                            radius: 3
                                            color: root.categoryColor(modelData.category)
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }

            // ── 卡池统计 ──
            HusCard {
                Layout.fillWidth: true
                padding: 16
                visible: root.pools.length > 0

                contentItem: ColumnLayout {
                    spacing: 6

                    SectionHeader {
                        iconSource: HusIcon.TableOutlined
                        titleText: "卡池统计"
                        subText: "点击卡池行展开 / 收起出金记录"
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        Layout.leftMargin: 10
                        Layout.rightMargin: 10
                        Layout.topMargin: 4
                        spacing: 8
                        HusText { text: "卡池"; font.pixelSize: root.fsPx(12); font.bold: true; color: Theme.textSecondary; Layout.preferredWidth: root.statNameW() }
                        HusText { text: "抽数"; font.pixelSize: root.fsPx(12); font.bold: true; color: Theme.textSecondary; Layout.preferredWidth: root.statNumW(); horizontalAlignment: Text.AlignRight }
                        HusText { text: "出金"; font.pixelSize: root.fsPx(12); font.bold: true; color: Theme.textSecondary; Layout.preferredWidth: root.statNumW(); horizontalAlignment: Text.AlignRight }
                        HusText { text: "出货率"; font.pixelSize: root.fsPx(12); font.bold: true; color: Theme.textSecondary; Layout.preferredWidth: root.statNumW(); horizontalAlignment: Text.AlignRight }
                        HusText { text: "均价"; font.pixelSize: root.fsPx(12); font.bold: true; color: Theme.textSecondary; Layout.preferredWidth: root.statNumW(); horizontalAlignment: Text.AlignRight }
                        HusText { text: "当前垫"; font.pixelSize: root.fsPx(12); font.bold: true; color: Theme.textSecondary; Layout.preferredWidth: root.statNumW(); horizontalAlignment: Text.AlignRight }
                        HusText { text: "最近出金"; font.pixelSize: root.fsPx(12); font.bold: true; color: Theme.textSecondary; Layout.preferredWidth: root.statNumW(); horizontalAlignment: Text.AlignRight }
                        Item { Layout.fillWidth: true }
                    }

                    Column {
                        id: poolRowsColumn
                        Layout.fillWidth: true
                        spacing: 5

                        Repeater {
                            id: poolRowRepeater
                            model: root.pools

                            delegate: Item {
                                id: poolBlock
                                objectName: "gachaPoolBlock"
                                required property var modelData
                                readonly property string poolName: String(modelData.pool_name || "")
                                readonly property bool expanded: root.expandedPool === poolBlock.poolName
                                readonly property var goldRows: root.recordsForPool(poolBlock.poolName)

                                width: poolRowsColumn.width
                                height: rowRect.height + (poolBlock.expanded ? 4 + panel.height : 0)

                                Rectangle {
                                    id: rowRect
                                    width: parent.width
                                    height: 44
                                    radius: 8
                                    color: poolRowMouse.containsMouse || poolBlock.expanded ? Theme.bgHover : Theme.bgSubtle
                                    border.color: poolRowMouse.containsMouse || poolBlock.expanded ? "#d4a017" : Theme.hairline
                                    border.width: 1

                                    MouseArea {
                                        id: poolRowMouse
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: root.togglePool(poolBlock.poolName)
                                    }

                                    RowLayout {
                                        anchors.fill: parent
                                        anchors.leftMargin: 10
                                        anchors.rightMargin: 10
                                        spacing: 8
                                        RowLayout {
                                            Layout.preferredWidth: root.statNameW()
                                            Layout.maximumWidth: root.statNameW()
                                            Layout.minimumWidth: 0
                                            spacing: 6
                                            HusIconText {
                                                iconSource: poolBlock.expanded ? HusIcon.CaretDownOutlined : HusIcon.CaretRightOutlined
                                                iconSize: 11
                                                color: Theme.textSecondary
                                            }
                                            Rectangle {
                                                implicitWidth: 34; implicitHeight: 18; radius: 9
                                                color: root.categoryColor(modelData.category)
                                                HusText {
                                                    anchors.centerIn: parent
                                                    text: root.categoryLabel(modelData.category)
                                                    color: "#ffffff"
                                                    font.pixelSize: Math.max(10, Math.round(10 * root.fs))
                                                    font.bold: true
                                                }
                                            }
                                            HusText {
                                                text: modelData.pool_name || "?"
                                                font.pixelSize: root.fsPx(13)
                                                font.bold: poolBlock.expanded
                                                color: Theme.text
                                                Layout.fillWidth: true
                                                elide: Text.ElideRight
                                            }
                                            Rectangle {
                                                objectName: "gachaPoolMechanicTag"
                                                visible: String(modelData.mechanic_tag || "") !== ""
                                                implicitWidth: poolMechanicTagText.implicitWidth + 10
                                                implicitHeight: 17
                                                radius: 8
                                                color: Theme.dangerSoft
                                                border.color: "#fecaca"
                                                border.width: 1
                                                HusText {
                                                    id: poolMechanicTagText
                                                    anchors.centerIn: parent
                                                    text: String(modelData.mechanic_tag || "")
                                                    color: Theme.danger
                                                    font.pixelSize: Math.max(10, Math.round(10 * root.fs))
                                                    font.bold: true
                                                }
                                            }
                                        }
                                        HusText { text: modelData.total_pulls || 0; font.family: "Consolas"; font.pixelSize: root.fsPx(13); color: Theme.text; Layout.preferredWidth: root.statNumW(); horizontalAlignment: Text.AlignRight }
                                        HusText { text: modelData.high_rarity_count || 0; font.family: "Consolas"; font.pixelSize: root.fsPx(13); font.bold: true; color: "#d4a017"; Layout.preferredWidth: root.statNumW(); horizontalAlignment: Text.AlignRight }
                                        HusText { text: root.fmtRate(modelData.high_rarity_rate); font.family: "Consolas"; font.pixelSize: root.fsPx(13); color: Theme.success; Layout.preferredWidth: root.statNumW(); horizontalAlignment: Text.AlignRight }
                                        HusText { text: root.fmtNum1(modelData.average_pity); font.family: "Consolas"; font.pixelSize: root.fsPx(13); color: Theme.text; Layout.preferredWidth: root.statNumW(); horizontalAlignment: Text.AlignRight }
                                        HusText { text: (modelData.current_pity || 0) + " / " + (modelData.pity_cap || 90); font.family: "Consolas"; font.pixelSize: root.fsPx(13); color: Theme.warning; Layout.preferredWidth: root.statNumW(); horizontalAlignment: Text.AlignRight }
                                        HusText {
                                            text: modelData.latest_time ? root.fmtTime(modelData.latest_time) : "—"
                                            font.family: "Consolas"
                                            font.pixelSize: Math.max(11, Math.round(11 * root.fs))
                                            color: Theme.textSecondary
                                            Layout.preferredWidth: root.statNumW()
                                            horizontalAlignment: Text.AlignRight
                                            elide: Text.ElideRight
                                        }
                                        Item { Layout.fillWidth: true }
                                    }
                                }

                                ColumnLayout {
                                    id: panel
                                    objectName: "gachaPoolPanel"
                                    y: rowRect.height + 4
                                    width: parent.width
                                    height: implicitHeight
                                    visible: poolBlock.expanded
                                    spacing: 4

                                    HusText {
                                        Layout.fillWidth: true
                                        visible: root.recordsLoading
                                        text: "正在读取出金记录…"
                                        font.pixelSize: root.fsPx(12)
                                        color: Theme.textSecondary
                                    }

                                    HusText {
                                        Layout.fillWidth: true
                                        visible: !root.recordsLoading && poolBlock.goldRows.length === 0
                                                 && (root.recordPayload.note || "") !== ""
                                        text: root.recordPayload.note || ""
                                        font.pixelSize: Math.max(11, Math.round(11 * root.fs))
                                        color: Theme.warning
                                        wrapMode: Text.Wrap
                                    }

                                    HusText {
                                        Layout.fillWidth: true
                                        visible: !root.recordsLoading && poolBlock.goldRows.length === 0
                                                 && (root.recordPayload.note || "") === ""
                                        text: modelData.high_noun
                                              ? ("该卡池暂无 " + modelData.high_noun + " 记录")
                                              : "该卡池暂无出金记录"
                                        font.pixelSize: root.fsPx(12)
                                        color: Theme.textSecondary
                                    }

                                    HusText {
                                        objectName: "gachaPoolMechanicNote"
                                        Layout.fillWidth: true
                                        visible: String(modelData.mechanic_note || "") !== ""
                                        text: String(modelData.mechanic_note || "")
                                        font.pixelSize: Math.max(11, Math.round(11 * root.fs))
                                        color: "#b45309"
                                        wrapMode: Text.Wrap
                                    }

                                    HusText {
                                        Layout.fillWidth: true
                                        visible: !root.recordsLoading && root.upStatsFor(poolBlock.poolName).total > 0
                                        text: {
                                            var stats = root.upStatsFor(poolBlock.poolName)
                                            if (!stats.total) return ""
                                            if (stats.summary_text) return stats.summary_text
                                            return "歪 " + stats.lost + " · 中 " + stats.up
                                                    + "（大保底必中 " + stats.guaranteed + "）· 歪率 " + stats.off_rate_text
                                                    + "（50/50 共 " + stats.fifty_fifty_total + " 金）· " + stats.state_text
                                        }
                                        font.pixelSize: Math.max(11, Math.round(11 * root.fs))
                                        color: Theme.textSecondary
                                    }

                                    Column {
                                        Layout.fillWidth: true
                                        spacing: 4

                                        Repeater {
                                            model: poolBlock.goldRows
                                            delegate: Rectangle {
                                                required property var modelData
                                                objectName: "gachaGoldRow"
                                                width: panel.width
                                                height: 42
                                                radius: 7
                                                color: root.isFocusedRecord(modelData) ? Theme.warningSoft : Theme.bgSurface
                                                border.color: root.isFocusedRecord(modelData) ? "#fde68a" : Theme.border
                                                border.width: 1

                                                RowLayout {
                                                    anchors.fill: parent
                                                    anchors.leftMargin: 10
                                                    anchors.rightMargin: 10
                                                    spacing: 8

                                                    Rectangle {
                                                        implicitWidth: 34; implicitHeight: 20; radius: 10
                                                        color: "#d4a017"
                                                        HusText {
                                                            anchors.centerIn: parent
                                                            text: modelData.rank_label || root.highLabel
                                                            color: "#ffffff"
                                                            font.pixelSize: Math.max(10, Math.round(10 * root.fs))
                                                            font.bold: true
                                                        }
                                                    }
                                                    RoundedIcon {
                                                        width: 26
                                                        height: 26
                                                        radius: 13
                                                        bgColor: Theme.bgHover
                                                        source: modelData.icon_path || modelData.icon_url || ""
                                                        fallbackText: (modelData.name || "?").charAt(0)
                                                        fallbackPixelSize: root.fsPx(12)
                                                        fallbackColor: "#d4a017"
                                                    }
                                                    HusText {
                                                        Layout.preferredWidth: 200
                                                        Layout.maximumWidth: 260
                                                        text: modelData.name || "?"
                                                        font.pixelSize: root.fsPx(13)
                                                        font.bold: true
                                                        color: "#b45309"
                                                        elide: Text.ElideRight
                                                    }
                                                    Rectangle {
                                                        Layout.fillWidth: true
                                                        Layout.preferredHeight: 6
                                                        Layout.leftMargin: 4
                                                        Layout.rightMargin: 4
                                                        radius: 3
                                                        color: Theme.bgHover
                                                        Rectangle {
                                                            objectName: "gachaPityBar"
                                                            width: parent.width * Math.min(1, (modelData.pity || 0)
                                                                   / Math.max(1, poolBlock.modelData.pity_cap || 90))
                                                            height: parent.height
                                                            radius: 3
                                                            color: root.pityBarColor(String(modelData.luck_tag || ""))
                                                        }
                                                    }
                                                    Rectangle {
                                                        visible: String(modelData.up_state || "") === "lost"
                                                        implicitWidth: rowUpText.implicitWidth + 12
                                                        implicitHeight: 19
                                                        radius: 9
                                                        color: Theme.dangerSoft
                                                        border.color: "#fecaca"
                                                        border.width: 1
                                                        HusText {
                                                            id: rowUpText
                                                            anchors.centerIn: parent
                                                            text: "歪"
                                                            font.pixelSize: Math.max(10, Math.round(10 * root.fs))
                                                            font.bold: true
                                                            color: Theme.danger
                                                        }
                                                    }
                                                    Rectangle {
                                                        visible: !!modelData.twin
                                                        implicitWidth: rowTwinText.implicitWidth + 12
                                                        implicitHeight: 19
                                                        radius: 9
                                                        color: "#fce7f3"
                                                        HusText {
                                                            id: rowTwinText
                                                            anchors.centerIn: parent
                                                            text: "双黄"
                                                            font.pixelSize: Math.max(10, Math.round(10 * root.fs))
                                                            font.bold: true
                                                            color: "#db2777"
                                                        }
                                                    }
                                                    Rectangle {
                                                        visible: String(modelData.luck_tag || "") !== ""
                                                        implicitWidth: rowLuckText.implicitWidth + 12
                                                        implicitHeight: 19
                                                        radius: 9
                                                        color: root.luckBadgeColors(String(modelData.luck_tag || ""))[0]
                                                        HusText {
                                                            id: rowLuckText
                                                            anchors.centerIn: parent
                                                            text: String(modelData.luck_tag || "")
                                                            font.pixelSize: Math.max(10, Math.round(10 * root.fs))
                                                            font.bold: true
                                                            color: root.luckBadgeColors(String(modelData.luck_tag || ""))[1]
                                                        }
                                                    }
                                                    Rectangle {
                                                        visible: (modelData.pity || 0) > 0
                                                        implicitWidth: rowPityText.implicitWidth + 12
                                                        implicitHeight: 19
                                                        radius: 9
                                                        color: Theme.bgHover
                                                        HusText {
                                                            id: rowPityText
                                                            anchors.centerIn: parent
                                                            text: (modelData.pity || 0) + " 抽"
                                                            font.family: "Consolas"
                                                            font.pixelSize: Math.max(10, Math.round(10 * root.fs))
                                                            font.bold: true
                                                            color: Theme.textSecondary
                                                        }
                                                    }
                                                    HusText {
                                                        Layout.preferredWidth: 132
                                                        horizontalAlignment: Text.AlignRight
                                                        text: modelData.time_label || root.fmtTime(modelData.time) || "—"
                                                        font.family: "Consolas"
                                                        font.pixelSize: Math.max(11, Math.round(11 * root.fs))
                                                        color: Theme.textSecondary
                                                        elide: Text.ElideRight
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

            // ── 最近获得 ──
            HusCard {
                Layout.fillWidth: true
                padding: 16
                visible: root.pools.length > 0

                contentItem: ColumnLayout {
                    spacing: 12

                    SectionHeader {
                        iconSource: HusIcon.StarOutlined
                        iconColor: "#d4a017"
                        iconBg: Theme.warningSoft
                        iconBorder: "#fde68a"
                        titleText: "最近获得"
                        subText: root.recent.length > 0
                                 ? ("最近 " + root.recent.length + " 条 · 共出金 " + (root.overview.high_rarity_count || 0) + " · 点击卡片展开该卡池")
                                 : ""
                    }

                    HusText {
                        visible: root.recent.length === 0
                        text: "暂无出金记录"
                        font.pixelSize: root.fsPx(13)
                        color: Theme.textSecondary
                    }

                    Flow {
                        id: recentFlow
                        Layout.fillWidth: true
                        spacing: 8
                        Repeater {
                            model: root.recent
                            delegate: Rectangle {
                                required property var modelData
                                width: Math.max(root.recentMinW,
                                                Math.min(root.recentMaxW, recentRow.implicitWidth + 18))
                                height: 78
                                radius: 10
                                color: recentMouse.containsMouse ? Theme.warningSoft : Theme.bgSurface
                                border.color: recentMouse.containsMouse ? "#d4a017" : Theme.border
                                border.width: 1

                                MouseArea {
                                    id: recentMouse
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: root.expandPoolFromRecent(modelData.pool_name, modelData.name, modelData.time)
                                }

                                RowLayout {
                                    id: recentRow
                                    anchors.fill: parent
                                    anchors.margins: 9
                                    spacing: 9
                                    RoundedIcon {
                                        width: 54
                                        height: 54
                                        radius: 27
                                        bgColor: root.categoryColor(modelData.category)
                                        source: modelData.icon_path || modelData.icon_url || ""
                                        fallbackText: (modelData.name || "?").charAt(0)
                                        fallbackPixelSize: root.fsPx(20)
                                        fallbackColor: "#ffffff"
                                    }
                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 3
                                        HusText {
                                            text: modelData.name || "?"
                                            font.pixelSize: root.fsPx(14)
                                            font.bold: true
                                            color: "#b45309"
                                            Layout.fillWidth: true
                                            elide: Text.ElideRight
                                        }
                                        RowLayout {
                                            spacing: 6
                                            Rectangle {
                                                implicitWidth: badgeText.implicitWidth + 12
                                                implicitHeight: 19
                                                radius: 9
                                                color: Theme.warningSoft
                                                border.color: "#fde68a"
                                                border.width: 1
                                                HusText {
                                                    id: badgeText
                                                    anchors.centerIn: parent
                                                    text: (modelData.pity || 0) + " 抽"
                                                    font.family: "Consolas"
                                                    font.pixelSize: Math.max(10, Math.round(10 * root.fs))
                                                    font.bold: true
                                                    color: "#b45309"
                                                }
                                            }
                                            HusText {
                                                text: modelData.pool_name || ""
                                                font.pixelSize: Math.max(11, Math.round(11 * root.fs))
                                                color: Theme.textSecondary
                                                Layout.fillWidth: true
                                                elide: Text.ElideRight
                                            }
                                        }
                                        HusText {
                                            text: modelData.time_label || root.fmtTime(modelData.time) || "—"
                                            font.family: "Consolas"
                                            font.pixelSize: Math.max(11, Math.round(11 * root.fs))
                                            color: Theme.textTertiary
                                            Layout.fillWidth: true
                                            elide: Text.ElideRight
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }

            // ── 数据源与导入 ──
            HusCard {
                Layout.fillWidth: true
                padding: 16

                contentItem: ColumnLayout {
                    spacing: 12

                    SectionHeader {
                        iconSource: HusIcon.CloudDownloadOutlined
                        iconColor: Theme.info
                        iconBg: Theme.infoSoft
                        iconBorder: "#bfdbfe"
                        titleText: "数据源与导入"
                    }

                    // 米哈游
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        visible: root.selectedGame === "hk4e" || root.selectedGame === "hkrpg" || root.selectedGame === "nap"
                        HusText {
                            text: "米哈游三款：优先从游戏 webCaches 自动同步（先在游戏里打开一次抽卡记录页刷新链接）；也可以导入 UIGF JSON 或直接读 HoYo.Gacha 本地库。"
                            font.pixelSize: root.fsPx(12)
                            color: Theme.textSecondary
                            wrapMode: Text.Wrap
                            Layout.fillWidth: true
                        }
                        RowLayout {
                            spacing: 8
                            HusButton { text: "导入 UIGF JSON"; type: HusButton.Type_Outlined; onClicked: hoyoFileDialog.open() }
                            HusButton { text: "读 HoYo.Gacha 库"; type: HusButton.Type_Outlined; onClicked: hoyoDbDialog.open() }
                            HusButton {
                                text: "从游戏缓存同步"
                                type: HusButton.Type_Primary
                                onClicked: bridge.syncHoyoGacha(root.selectedGame)
                            }
                        }
                    }

                    // 鸣潮
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        visible: root.selectedGame === "wuwa"
                        HusText {
                            text: "鸣潮：在游戏里打开「抽卡记录 → 分享 → 复制链接」后，日志里会自动出现链接；也可以直接粘贴链接或导入 WutheringWavesTool 的 pool.json。"
                            font.pixelSize: root.fsPx(12)
                            color: Theme.textSecondary
                            wrapMode: Text.Wrap
                            Layout.fillWidth: true
                        }
                        RowLayout {
                            spacing: 8
                            HusButton {
                                text: "从客户端日志同步"
                                type: HusButton.Type_Primary
                                onClicked: {
                                    bridge.saveCredential("wuwa_gacha", "link", wuwaManualLinkInput.text)
                                    bridge.syncWuwaGacha()
                                }
                            }
                            HusButton { text: "导入 pool.json"; type: HusButton.Type_Outlined; onClicked: wuwaFileDialog.open() }
                        }
                        CredentialInput {
                            id: wuwaManualLinkInput
                            Layout.fillWidth: true
                            placeholderText: "可选：手动粘贴鸣潮分享链接..."
                            onEditingFinished: bridge.saveCredential("wuwa_gacha", "link", text)
                        }
                    }

                    // 终末地
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        visible: root.selectedGame === "endfield"
                        HusText {
                            text: "终末地：优先从 HGWebview.log 自动读取 Token；读不到时填长期 token + UID 走官方接口。两种方式都会补齐角色池与武器池。"
                            font.pixelSize: root.fsPx(12)
                            color: Theme.textSecondary
                            wrapMode: Text.Wrap
                            Layout.fillWidth: true
                        }
                        RowLayout {
                            spacing: 8
                            HusButton { text: "日志自动同步"; type: HusButton.Type_Primary; onClicked: bridge.syncEndfieldGachaAuto() }
                            HusButton { text: "导入 JSON"; type: HusButton.Type_Outlined; onClicked: endfieldFileDialog.open() }
                        }
                        CredentialInput {
                            id: endfieldGachaTokenInput
                            Layout.fillWidth: true
                            placeholderText: "终末地长期 token（仅本地保存）..."
                            onEditingFinished: bridge.saveCredential("endfield_gacha", "token", text)
                        }
                        RowLayout {
                            spacing: 8
                            HusInput {
                                id: endfieldGachaUidInput
                                Layout.preferredWidth: 220
                                placeholderText: "UID"
                                onEditingFinished: bridge.saveCredential("endfield_gacha", "uid", text)
                            }
                            HusInput {
                                id: endfieldGachaServerInput
                                Layout.preferredWidth: 120
                                placeholderText: "server_id"
                                text: "1"
                                onEditingFinished: bridge.saveCredential("endfield_gacha", "server_id", text)
                            }
                            HusSelect {
                                id: endfieldGachaProviderSelect
                                Layout.preferredWidth: 130
                                clearEnabled: false
                                model: ListModel {
                                    ListElement { label: "国服"; value: "hypergryph" }
                                    ListElement { label: "国际服"; value: "gryphline" }
                                }
                                currentIndex: 0
                                onActivated: bridge.saveCredential("endfield_gacha", "provider", model.get(currentIndex).value)
                            }
                            HusButton {
                                text: "Token 同步"
                                type: HusButton.Type_Outlined
                                onClicked: {
                                    bridge.saveCredential("endfield_gacha", "token", endfieldGachaTokenInput.text)
                                    bridge.saveCredential("endfield_gacha", "uid", endfieldGachaUidInput.text)
                                    bridge.saveCredential("endfield_gacha", "server_id", endfieldGachaServerInput.text)
                                    bridge.fetchEndfieldGachaByToken()
                                }
                            }
                        }
                    }

                    // 无限暖暖
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        visible: root.selectedGame === "nikki"
                        HusText {
                            text: "无限暖暖：这里读取数据库里已抓到的共鸣记录（原「无限暖暖共鸣」专项页已移除，数据仍在库里）。"
                            font.pixelSize: root.fsPx(12)
                            color: Theme.textSecondary
                            wrapMode: Text.Wrap
                            Layout.fillWidth: true
                        }
                        HusButton {
                            text: "刷新数据库"
                            type: HusButton.Type_Primary
                            onClicked: bridge.loadGachaHub("nikki")
                        }
                    }

                    // 异环
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        visible: root.selectedGame === "nte"
                        HusText {
                            text: "异环：塔吉多官方接口可拉聚合统计与稀有出货明细（凭据复用「塔吉多」页登录）；完整逐抽流水仍需 NTE_Gacha_Exporter 导出 JSON 导入。名称与头像按图鉴自动补齐。弧盘研募是含歪池：S 弧盘 60 抽小保底、当期 UP 80 抽大保底，出金列表只统计 S 弧盘、不区分 UP/歪。"
                            font.pixelSize: root.fsPx(12)
                            color: Theme.textSecondary
                            wrapMode: Text.Wrap
                            Layout.fillWidth: true
                        }
                        RowLayout {
                            spacing: 8
                            HusButton {
                                text: "塔吉多在线同步"
                                type: HusButton.Type_Primary
                                onClicked: bridge.syncNteGachaOnline()
                            }
                            HusButton {
                                text: "导入 NTE_Gacha_Exporter JSON"
                                type: HusButton.Type_Outlined
                                onClicked: nteFileDialog.open()
                            }
                        }
                        Rectangle {
                            visible: (root.hub.official || null) !== null
                                     && (root.hub.official.pools || []).length > 0
                            Layout.fillWidth: true
                            Layout.preferredHeight: officialNote.implicitHeight + 16
                            radius: 8
                            color: Theme.bgSubtle
                            border.color: Theme.hairline
                            border.width: 1

                            HusText {
                                id: officialNote
                                anchors.left: parent.left
                                anchors.right: parent.right
                                anchors.verticalCenter: parent.verticalCenter
                                anchors.margins: 10
                                text: {
                                    var off = root.hub.official || {}
                                    var lines = ["官方口径（" + (off.rolename || "-") + "，拉取于 " + (off.fetched_at || "-") + "）："]
                                    var pools = off.pools || []
                                    for (var i = 0; i < pools.length; i++) {
                                        var p = pools[i]
                                        lines.push("· " + p.pool_name + "：累计 " + p.draw_count + " 抽 / "
                                                   + (p.high_noun || "出金") + " "
                                                   + p.rare_count + " / 平均 " + root.fmtNum1(p.average) + "（保底 " + p.pity_cap + "）"
                                                   + (p.player_over ? "，超越 " + p.player_over + " 玩家" : ""))
                                    }
                                    lines.push("注：官方仅提供聚合与稀有明细（约 180 天滚动期），非逐抽流水；垫数带 ≈ 为按官方聚合估算。")
                                    return lines.join("\n")
                                }
                                font.pixelSize: Math.max(11, Math.round(11 * root.fs))
                                color: Theme.textSecondary
                                wrapMode: Text.Wrap
                            }
                        }
                    }

                    // 蓝色星原
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        visible: root.selectedGame === "azur_promilia"
                        HusText {
                            text: "蓝色星原：抽卡记录是游戏原生页面、没有可复制的记录链接。取数请用「OCR 读屏采集」"
                                  + "（普通权限，先让游戏停在抽卡记录页）或导入「悠悠 data.json」；"
                                  + "提权抓包只能看到 KCP 密文、解不出记录，已停用。"
                                  + "\n首次用 OCR 前请先导入一次悠悠 data.json 建立账号（自动带 uid）；"
                                  + "本程序不下载、不分发外部采集器，可自行获取后在下方选择 exe 启动。"
                            font.pixelSize: root.fsPx(12)
                            color: Theme.textSecondary
                            wrapMode: Text.Wrap
                            Layout.fillWidth: true
                        }
                        RowLayout {
                            spacing: 8
                            HusButton {
                                objectName: "azurOcrCollectButton"
                                text: "OCR 读屏采集"
                                type: HusButton.Type_Primary
                                onClicked: bridge.startAzurGachaOcr()
                            }
                            HusButton {
                                objectName: "azurYoyoImportButton"
                                text: "导入悠悠 data.json"
                                type: HusButton.Type_Outlined
                                onClicked: azurYoyoFileDialog.open()
                            }
                        }
                        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.hairline }
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            HusText {
                                text: "悠悠采集器（外部，自备）"
                                font.pixelSize: root.fsPx(12)
                                font.bold: true
                                color: Theme.text
                            }
                            HusText {
                                Layout.fillWidth: true
                                text: root.azurYoyo.exe_path
                                      || "未选择程序（本程序不提供下载，请自行获取 yoyo-gate-inner.exe）"
                                font.pixelSize: root.fsPx(11)
                                color: root.azurYoyoInstalled ? Theme.textSecondary : Theme.warning
                                elide: Text.ElideMiddle
                            }
                            HusButton {
                                objectName: "azurYoyoExeButton"
                                text: "选择程序"
                                type: HusButton.Type_Outlined
                                enabled: !root.azurYoyoBusy && !root.azurYoyoRunning
                                onClicked: azurYoyoExeDialog.open()
                            }
                            HusSwitch {
                                id: azurYoyoSwitch
                                objectName: "azurYoyoSwitch"
                                text: root.azurYoyoRunning ? "运行中" : "启动"
                                checked: root.azurYoyoRunning
                                loading: root.azurYoyoBusy
                                enabled: !root.azurYoyoBusy
                                onClicked: root.toggleAzurYoyo(checked)
                            }
                        }
                        HusText {
                            text: root.azurYoyo.message
                                  || "启动后按采集器提示在游戏里翻完抽卡记录页，空闲约 25 秒自动收尾；新生成的 data.json 会自动导入。"
                            font.pixelSize: root.fsPx(11)
                            color: Theme.textSecondary
                            wrapMode: Text.Wrap
                            Layout.fillWidth: true
                        }
                        HusText {
                            text: root.hub.source_note || ""
                            visible: !!root.hub.source_note
                            font.pixelSize: Math.max(11, Math.round(11 * root.fs))
                            color: Theme.textSecondary
                            wrapMode: Text.Wrap
                            Layout.fillWidth: true
                        }
                    }

                    Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.hairline }

                    HusText {
                        text: {
                            var catalog = root.hub.catalog || {}
                            if (!catalog.updated_at) return "图鉴尚未初始化，首次加载会自动拉取；失败时会回退旧缓存。"
                            var errors = catalog.errors || []
                            return "图鉴已缓存（24h）；" + (errors.length > 0 ? ("更新失败 " + errors.length + " 项，已用旧缓存。") : "头像/名称自动更新。")
                        }
                        font.pixelSize: Math.max(11, Math.round(11 * root.fs))
                        color: Theme.textTertiary
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }
                }
            }

            // ── 米游社签到 ──
            HusCard {
                Layout.fillWidth: true
                padding: 16
                visible: root.selectedGame === "hk4e" || root.selectedGame === "hkrpg" || root.selectedGame === "nap"

                contentItem: ColumnLayout {
                    spacing: 12

                    SectionHeader {
                        iconSource: HusIcon.CheckCircleOutlined
                        titleText: "米游社签到"
                        subText: "共用 Cookie 执行原神 / 星铁 / 绝区零每日签到"
                    }

                    CredentialInput {
                        id: mihoyoCookieInput
                        Layout.fillWidth: true
                        placeholderText: "粘贴 Cookie 字符串..."
                        onEditingFinished: bridge.saveCredential("mihoyo_sign", "cookie", text)
                    }

                    Flow {
                        Layout.fillWidth: true
                        spacing: 8
                        HusSelect {
                            id: mihoyoBrowserSelect
                            width: 150
                            clearEnabled: false
                            model: ListModel {
                                ListElement { label: "Microsoft Edge"; value: "edge" }
                                ListElement { label: "Google Chrome"; value: "chrome" }
                                ListElement { label: "Brave"; value: "brave" }
                            }
                            currentIndex: 0
                            onActivated: bridge.saveCredential("mihoyo_sign", "browser", model.get(currentIndex).value)
                        }
                        HusButton {
                            text: "打开登录页"
                            type: HusButton.Type_Outlined
                            onClicked: bridge.openMihoyoLoginPage()
                        }
                        HusButton {
                            text: "抓取 Cookie"
                            type: HusButton.Type_Outlined
                            enabled: !bridge.isRunning
                            onClicked: bridge.fetchMihoyoCookie(mihoyoBrowserSelect.model.get(mihoyoBrowserSelect.currentIndex).value)
                        }
                        HusButton {
                            text: "扫码登录"
                            type: HusButton.Type_Outlined
                            enabled: !bridge.isRunning
                            onClicked: bridge.runMihoyoQrLogin(mihoyoBrowserSelect.model.get(mihoyoBrowserSelect.currentIndex).value)
                        }
                        HusButton {
                            text: "执行签到"
                            type: HusButton.Type_Primary
                            enabled: !bridge.isRunning
                            onClicked: bridge.runMihoyoSign(mihoyoCookieInput.text)
                        }
                    }

                    Flow {
                        spacing: 12
                        Layout.fillWidth: true
                        HusCheckBox {
                            id: genshinSignCheck
                            text: "原神签到"
                            checked: true
                            onClicked: bridge.saveCredentialBool("mihoyo_sign", "enabled_games.genshin", checked)
                        }
                        HusCheckBox {
                            id: honkaiSrSignCheck
                            text: "星铁签到"
                            checked: true
                            onClicked: bridge.saveCredentialBool("mihoyo_sign", "enabled_games.honkai_sr", checked)
                        }
                        HusCheckBox {
                            id: zzzSignCheck
                            text: "绝区零签到"
                            checked: true
                            onClicked: bridge.saveCredentialBool("mihoyo_sign", "enabled_games.zzz", checked)
                        }
                        HusCheckBox {
                            id: mihoyoStartupCheck
                            text: "启动时签到"
                            checked: true
                            onClicked: bridge.saveCredentialBool("mihoyo_sign", "startup_sign", checked)
                        }
                    }

                    Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.hairline }

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 4
                        HusText {
                            text: "设备指纹绑定（可选，降低米游社便笺查询 1034 风控）"
                            font.pixelSize: root.fsPx(13)
                            font.bold: true
                            color: Theme.text
                        }
                        HusText {
                            text: "粘贴 copy-device-info APK 复制的字段集合，程序自动识别并保存；留空不影响签到。"
                            font.pixelSize: Math.max(11, Math.round(11 * root.fs))
                            color: Theme.textSecondary
                            wrapMode: Text.Wrap
                            Layout.fillWidth: true
                        }
                    }

                    ScrollView {
                        Layout.fillWidth: true
                        Layout.preferredHeight: root.fsPx(76)
                        clip: true
                        TextArea {
                            id: mihoyoDeviceInput
                            wrapMode: TextArea.Wrap
                            font.family: "Consolas"
                            font.pixelSize: root.fsPx(12)
                            color: Theme.text
                            placeholderText: "{\"deviceModel\":\"…\",\"androidVersion\":\"…\",\"deviceFingerprint\":\"…\",\"oaid\":\"…\"}"
                            background: Rectangle { color: Theme.bgSurface; border.color: Theme.border; radius: 8 }
                        }
                    }
                    RowLayout {
                        spacing: 10
                        Layout.fillWidth: true
                        HusButton {
                            text: "识别并保存"
                            type: HusButton.Type_Primary
                            enabled: !bridge.isRunning && mihoyoDeviceInput.text.length > 0
                            onClicked: bridge.saveMihoyoDevice(mihoyoDeviceInput.text)
                        }
                        HusButton {
                            text: "清除绑定"
                            type: HusButton.Type_Outlined
                            enabled: !bridge.isRunning
                            onClicked: bridge.clearMihoyoDevice()
                        }
                        HusText {
                            id: mihoyoDeviceStatus
                            text: "未绑定"
                            font.pixelSize: root.fsPx(12)
                            color: Theme.textSecondary
                            Layout.fillWidth: true
                        }
                    }
                }
            }
        }
    }
}
