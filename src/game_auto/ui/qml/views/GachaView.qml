import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import QtQuick.Dialogs
import HuskarUI.Basic
import "../components"

// 统一抽卡记录：原神 / 星铁 / 绝区零 / 鸣潮 / 终末地 / 无限暖暖 / 异环
Item {
    id: root
    objectName: "gachaView"
    readonly property real fs: Application.window ? Application.window.fontScale : 1

    // 字号下限：窗口变窄时 fs 会把 11px 小字压到 9px，中文 9px 笔画糊成一团
    function fsPx(base) { return Math.max(12, Math.round(base * root.fs)) }

    // 池卡最小宽度：低于它就换行而不是继续压缩（1630px 宽的窗口约一行 7 张）。
    // 再窄的话「当前 X / Y 抽」和右侧「N 抽 · 出金 M」会互相挤到省略号。
    readonly property int padMinCell: 200
    // 最近获得卡片最小宽度：比池卡宽一档，卡片里要放头像 + 池名 + 时间
    readonly property int recentMinCell: 240

    // 统计表列宽：表头与数据行必须用同一套算法。之前只有池名列 fillWidth、
    // 数字列写死宽度，两边分配规则不同，表头和数据对不齐，中间还空一大片。
    // 宽度按视图宽度估算而不是读 poolRowsColumn.width——后者由同一次布局决定，
    // 拿它算 preferredWidth 会触发绑定循环（实测直接卡死界面）。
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
    // 蓝色星原抽卡采集（提权子进程）状态：bridge.azurCaptureJson 推送
    readonly property var azurCapture: {
        try { return JSON.parse(bridge.azurCaptureJson || "{}") } catch (e) { return ({}) }
    }
    readonly property bool azurCapturing: !!root.azurCapture.running
    readonly property var luckHead: (hub.luck && hub.luck.headline) ? hub.luck.headline : ({})
    readonly property string highLabel: hub.high_label || "5★"
    readonly property bool pageActive: bridge.currentView === "gacha"

    Component.onCompleted: {
        bridge.loadGachaHub(root.selectedGame)
        bridge.loadCredentials()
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
        if (cat === "weapon") return "#d97706"
        if (cat === "standard") return "#2563eb"
        if (cat === "bangboo") return "#7c3aed"
        if (cat === "outfit") return "#db2777"
        return "#16a34a"
    }

    // 数值单元格统一走 fmtRate/fmtNum1：后端偶尔给的是裸浮点（pearpal 平均间隔
    // 40/3 之类），直接绑定会渲染成 13.333333333333334，QML 自己兜一层。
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

    // ── 出金记录逐条标签（歪/中 · 欧非 · 双黄），后端 luck_analysis.mark_record_tags 装配 ──
    // 欧非只留三档（欧 / 正常 / 非），标签与垫数条共用同一组颜色：垫得越少越绿、越多越红。
    function luckBadgeColors(tag) {
        if (tag === "欧") return ["#dcfce7", "#15803d"]
        if (tag === "非") return ["#fee2e2", "#b91c1c"]
        return ["#fef3c7", "#b45309"]  // 正常
    }

    // 垫数条单独取色：标签文字色是给浅底胶囊配的，直接拿来涂条会出现「少抽反而是褐色」
    // 这种反序，所以条按档位走绿→黄→红；未打标签（暖暖等不判欧非）一律灰。
    function pityBarColor(tag) {
        if (tag === "欧") return "#16a34a"
        if (tag === "正常") return "#f59e0b"
        if (tag === "非") return "#dc2626"
        return "#a1a1aa"
    }

    // 某卡池的歪/中汇总与大保底状态：后端 luck_analysis.pool_up_stats 按整条时间线算好，
    // 歪率分母只算真正打 50/50 的金（大保底必中不进分母），前端不再自己推保底链条。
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

    ListModel { id: uidModel }

    Timer {
        id: scrollTimer
        interval: 60
        repeat: false
        property string targetPool: ""
        property bool precise: false
        onTriggered: root.scrollToPool(targetPool, precise)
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
                    mihoyoDeviceStatus.color = "#16a34a"
                } else {
                    mihoyoDeviceStatus.text = "未绑定"
                    mihoyoDeviceStatus.color = "#52525b"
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

            // ── 顶部：游戏 + 账号 ──
            HusCard {
                Layout.fillWidth: true
                padding: 16

                contentItem: ColumnLayout {
                    spacing: 12

                    HusText {
                        text: "抽卡记录"
                        font.pixelSize: root.fsPx(18)
                        font.bold: true
                    }

                    Flow {
                        Layout.fillWidth: true
                        spacing: 8
                        Repeater {
                            model: root.gameDefs
                            delegate: HusButton {
                                required property var modelData
                                text: modelData.label + (modelData.record_count > 0 ? " · " + modelData.record_count : "")
                                type: root.selectedGame === modelData.code ? HusButton.Type_Primary : HusButton.Type_Outlined
                                onClicked: root.selectGame(modelData.code)
                            }
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10
                        HusText { text: "账号:"; font.pixelSize: root.fsPx(14) }
                        HusSelect {
                            id: uidSelect
                            Layout.preferredWidth: 260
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
                            type: HusButton.Type_Text
                            onClicked: bridge.loadGachaHub(root.selectedGame)
                        }
                        HusText {
                            text: (root.hub.accounts || []).length > 0
                                  ? ("UID " + (root.selectedUid || "-") + " · " + (root.hub.overview && root.hub.overview.total_pulls || 0) + " 抽")
                                  : "暂无记录"
                            font.pixelSize: root.fsPx(12)
                            color: "#52525b"
                            Layout.fillWidth: true
                            elide: Text.ElideRight
                        }
                    }

                    HusText {
                        visible: !!root.hub.error
                        text: root.hub.error || ""
                        color: "#b04b44"
                        font.pixelSize: root.fsPx(12)
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }
                }
            }

            // ── KPI ──
            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                GachaMetricCard { id: totalCard; title: "总抽数"; value: "0"; note: "等待导入"; accent: "#2563eb"; Layout.fillWidth: true }
                GachaMetricCard { id: highCard; title: "出金数"; value: "0"; note: "等待导入"; accent: "#d4a017"; Layout.fillWidth: true }
                GachaMetricCard { id: rateCard; title: "出货率"; value: "0%"; note: "等待导入"; accent: "#16a34a"; Layout.fillWidth: true }
                GachaMetricCard { id: avgCard; title: "平均出金"; value: "0"; note: "等待导入"; accent: "#7c3aed"; Layout.fillWidth: true }
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                GachaMetricCard { id: pityCard; title: "当前垫数"; value: "0"; note: "等待导入"; accent: "#d97706"; Layout.fillWidth: true }
                GachaMetricCard { id: luckCard; title: "UP 歪率"; value: "-"; note: "等待导入"; accent: "#dc2626"; Layout.fillWidth: true }
                GachaMetricCard { id: rangeCard; title: "记录范围"; value: "-"; note: "等待导入"; accent: "#0891b2"; Layout.fillWidth: true }
                GachaMetricCard { id: catalogCard; title: "图鉴更新"; value: "-"; note: "头像/名称图鉴"; accent: "#52525b"; Layout.fillWidth: true }
            }

            // ── 卡池垫数 ──
            HusCard {
                Layout.fillWidth: true
                padding: 16
                visible: root.pools.length > 0

                contentItem: ColumnLayout {
                    spacing: 10
                    HusText {
                        text: "卡池垫数"
                        font.pixelSize: root.fsPx(18)
                        font.bold: true
                    }
                    // 池卡按容器宽度自适应列数：一行尽量多铺、放不下再换行，卡片宽度
                    // 始终把整行填满（写死宽度会在右侧留一大片空白）。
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
                                Layout.preferredHeight: 68
                                radius: 8
                                color: padMouse.containsMouse ? "#f4f4f5" : "#fafafa"
                                border.color: padMouse.containsMouse ? "#d4a017" : "#e4e4e7"
                                border.width: 1

                                MouseArea {
                                    id: padMouse
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: root.expandPoolFromRecent(modelData.pool_name, "", "")
                                }

                                // 左侧类别色条：卡片再小也能一眼分出角色/武器/常驻
                                Rectangle {
                                    anchors.left: parent.left
                                    anchors.top: parent.top
                                    anchors.bottom: parent.bottom
                                    anchors.leftMargin: 3
                                    anchors.topMargin: 8
                                    anchors.bottomMargin: 8
                                    width: 3
                                    radius: 1.5
                                    color: root.categoryColor(modelData.category)
                                }

                                ColumnLayout {
                                    anchors.fill: parent
                                    anchors.leftMargin: 12
                                    anchors.rightMargin: 8
                                    anchors.topMargin: 7
                                    anchors.bottomMargin: 7
                                    spacing: 3
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6
                                        HusText {
                                            text: modelData.pool_name || "?"
                                            font.pixelSize: root.fsPx(13)
                                            font.bold: true
                                            Layout.fillWidth: true
                                            elide: Text.ElideRight
                                        }
                                        // 机制标（异环弧盘研募「含歪」）：池卡上直接标出口径，
                                        // 避免 S 弧盘列表被当成「全是当期专武」。
                                        Rectangle {
                                            objectName: "gachaPadMechanicTag"
                                            visible: String(modelData.mechanic_tag || "") !== ""
                                            width: padMechanicTagText.implicitWidth + 10
                                            height: 17
                                            radius: 8
                                            color: "#fee2e2"
                                            HusText {
                                                id: padMechanicTagText
                                                anchors.centerIn: parent
                                                text: String(modelData.mechanic_tag || "")
                                                color: "#dc2626"
                                                font.pixelSize: root.fsPx(10)
                                                font.bold: true
                                            }
                                        }
                                        Rectangle {
                                            width: 36; height: 18; radius: 9
                                            color: root.categoryColor(modelData.category)
                                            HusText {
                                                anchors.centerIn: parent
                                                text: root.categoryLabel(modelData.category)
                                                color: "#ffffff"
                                                font.pixelSize: root.fsPx(10)
                                            }
                                        }
                                    }
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6
                                        HusText {
                                            text: "当前 " + (modelData.current_pity_estimated && (modelData.current_pity || 0) > 0 ? "≈" : "")
                                                  + (modelData.current_pity || 0) + " / " + (modelData.pity_cap || 90) + " 抽"
                                            font.pixelSize: root.fsPx(13)
                                            color: root.categoryColor(modelData.category)
                                            font.bold: true
                                        }
                                        HusText {
                                            text: (modelData.total_pulls || 0) + " 抽 · "
                                                  + (modelData.high_noun || "出金") + " " + (modelData.high_rarity_count || 0)
                                            font.pixelSize: root.fsPx(11)
                                            color: "#52525b"
                                            Layout.fillWidth: true
                                            horizontalAlignment: Text.AlignRight
                                            elide: Text.ElideRight
                                        }
                                    }
                                    Rectangle {
                                        Layout.fillWidth: true
                                        height: 5
                                        radius: 3
                                        color: "#e4e4e7"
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
                    spacing: 4
                    RowLayout {
                        Layout.fillWidth: true
                        Layout.bottomMargin: 6
                        HusText {
                            text: "卡池统计"
                            font.pixelSize: root.fsPx(18)
                            font.bold: true
                        }
                        Item { Layout.fillWidth: true }
                        HusText {
                            text: "点击卡池展开 / 收起出金记录"
                            font.pixelSize: root.fsPx(11)
                            color: "#71717a"
                        }
                    }
                    // 各列宽度走 root.statNameW/statNumW：表头与数据行同宽同边距才对得齐。
                    RowLayout {
                        Layout.fillWidth: true
                        Layout.leftMargin: 10
                        Layout.rightMargin: 10
                        spacing: 8
                        HusText { text: "卡池"; font.pixelSize: root.fsPx(12); color: "#52525b"; Layout.preferredWidth: root.statNameW() }
                        HusText { text: "抽数"; font.pixelSize: root.fsPx(12); color: "#52525b"; Layout.preferredWidth: root.statNumW(); horizontalAlignment: Text.AlignRight }
                        HusText { text: "出金"; font.pixelSize: root.fsPx(12); color: "#52525b"; Layout.preferredWidth: root.statNumW(); horizontalAlignment: Text.AlignRight }
                        HusText { text: "出货率"; font.pixelSize: root.fsPx(12); color: "#52525b"; Layout.preferredWidth: root.statNumW(); horizontalAlignment: Text.AlignRight }
                        HusText { text: "均价"; font.pixelSize: root.fsPx(12); color: "#52525b"; Layout.preferredWidth: root.statNumW(); horizontalAlignment: Text.AlignRight }
                        HusText { text: "当前垫"; font.pixelSize: root.fsPx(12); color: "#52525b"; Layout.preferredWidth: root.statNumW(); horizontalAlignment: Text.AlignRight }
                        HusText { text: "最近出金"; font.pixelSize: root.fsPx(12); color: "#52525b"; Layout.preferredWidth: root.statNumW(); horizontalAlignment: Text.AlignRight }
                        Item { Layout.fillWidth: true }
                    }
                    Column {
                        id: poolRowsColumn
                        Layout.fillWidth: true
                        spacing: 4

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
                                    height: 42
                                    radius: 6
                                    color: poolRowMouse.containsMouse || poolBlock.expanded ? "#f4f4f5" : "#fafafa"
                                    border.color: poolRowMouse.containsMouse || poolBlock.expanded ? "#d4a017" : "#e4e4e7"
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
                                            // 名称列必须和表头同宽：嵌套布局的隐式宽度会把它撑大，
                                            // 不加 maximumWidth 的话表头和数据行会整体错开十几个像素。
                                            Layout.preferredWidth: root.statNameW()
                                            Layout.maximumWidth: root.statNameW()
                                            Layout.minimumWidth: 0
                                            spacing: 6
                                            Rectangle {
                                                width: 34; height: 18; radius: 9
                                                color: root.categoryColor(modelData.category)
                                                HusText {
                                                    anchors.centerIn: parent
                                                    text: root.categoryLabel(modelData.category)
                                                    color: "#ffffff"
                                                    font.pixelSize: root.fsPx(10)
                                                }
                                            }
                                            HusText {
                                                text: (poolBlock.expanded ? "▾ " : "▸ ") + (modelData.pool_name || "?")
                                                font.pixelSize: root.fsPx(13)
                                                Layout.fillWidth: true
                                                elide: Text.ElideRight
                                            }
                                            // 与池卡同一枚机制标：含歪池在列表里也要一眼可见
                                            Rectangle {
                                                objectName: "gachaPoolMechanicTag"
                                                visible: String(modelData.mechanic_tag || "") !== ""
                                                width: poolMechanicTagText.implicitWidth + 10
                                                height: 17
                                                radius: 8
                                                color: "#fee2e2"
                                                HusText {
                                                    id: poolMechanicTagText
                                                    anchors.centerIn: parent
                                                    text: String(modelData.mechanic_tag || "")
                                                    color: "#dc2626"
                                                    font.pixelSize: root.fsPx(10)
                                                    font.bold: true
                                                }
                                            }
                                        }
                                        HusText { text: modelData.total_pulls || 0; font.pixelSize: root.fsPx(13); Layout.preferredWidth: root.statNumW(); horizontalAlignment: Text.AlignRight }
                                        HusText { text: modelData.high_rarity_count || 0; font.pixelSize: root.fsPx(13); color: "#d4a017"; Layout.preferredWidth: root.statNumW(); horizontalAlignment: Text.AlignRight }
                                        HusText { text: root.fmtRate(modelData.high_rarity_rate); font.pixelSize: root.fsPx(13); color: "#16a34a"; Layout.preferredWidth: root.statNumW(); horizontalAlignment: Text.AlignRight }
                                        HusText { text: root.fmtNum1(modelData.average_pity); font.pixelSize: root.fsPx(13); Layout.preferredWidth: root.statNumW(); horizontalAlignment: Text.AlignRight }
                                        HusText { text: (modelData.current_pity || 0) + " / " + (modelData.pity_cap || 90); font.pixelSize: root.fsPx(13); color: "#d97706"; Layout.preferredWidth: root.statNumW(); horizontalAlignment: Text.AlignRight }
                                        HusText {
                                            text: modelData.latest_time ? root.fmtTime(modelData.latest_time) : "—"
                                            font.pixelSize: root.fsPx(12)
                                            color: "#52525b"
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
                                        color: "#52525b"
                                    }

                                    HusText {
                                        Layout.fillWidth: true
                                        visible: !root.recordsLoading && poolBlock.goldRows.length === 0
                                                 && (root.recordPayload.note || "") !== ""
                                        text: root.recordPayload.note || ""
                                        font.pixelSize: root.fsPx(11)
                                        color: "#b66f1f"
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
                                        color: "#52525b"
                                    }

                                    // 池机制口径（异环弧盘研募）：官方明细不标 UP/歪，
                                    // 这里把 60 抽 S 保底 / 80 抽 UP 必出 / 25% UP 率写清楚，
                                    // 避免把「S 弧盘 12 件」误读成「12 把当期专武」。
                                    HusText {
                                        objectName: "gachaPoolMechanicNote"
                                        Layout.fillWidth: true
                                        visible: String(modelData.mechanic_note || "") !== ""
                                        text: String(modelData.mechanic_note || "")
                                        font.pixelSize: root.fsPx(11)
                                        color: "#b45309"
                                        wrapMode: Text.Wrap
                                    }

                                    // 歪/中汇总 + 大保底状态（仅 50/50 机制明确的限定角色池会出标签）
                                    HusText {
                                        Layout.fillWidth: true
                                        visible: !root.recordsLoading && root.upStatsFor(poolBlock.poolName).total > 0
                                        text: {
                                            var stats = root.upStatsFor(poolBlock.poolName)
                                            if (!stats.total) return ""
                                            // 后端按游戏口径拼好文案（终末地是 120 抽大保底·不跨池）
                                            if (stats.summary_text) return stats.summary_text
                                            return "歪 " + stats.lost + " · 中 " + stats.up
                                                    + "（大保底必中 " + stats.guaranteed + "）· 歪率 " + stats.off_rate_text
                                                    + "（50/50 共 " + stats.fifty_fifty_total + " 金）· " + stats.state_text
                                        }
                                        font.pixelSize: root.fsPx(11)
                                        color: "#52525b"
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
                                                height: 40
                                                radius: 6
                                                color: root.isFocusedRecord(modelData) ? "#fef3c7" : "#ffffff"
                                                border.color: "#e4e4e7"
                                                border.width: 1

                                                RowLayout {
                                                    anchors.fill: parent
                                                    anchors.leftMargin: 10
                                                    anchors.rightMargin: 10
                                                    spacing: 8

                                                    Rectangle {
                                                        width: 34; height: 20; radius: 10
                                                        color: "#d4a017"
                                                        HusText {
                                                            anchors.centerIn: parent
                                                            text: modelData.rank_label || root.highLabel
                                                            color: "#ffffff"
                                                            font.pixelSize: root.fsPx(10)
                                                        }
                                                    }
                                                    Rectangle {
                                                        width: 26; height: 26; radius: 13
                                                        color: "#f4f4f5"
                                                        clip: true
                                                        HusText {
                                                            anchors.centerIn: parent
                                                            text: (modelData.name || "?").charAt(0)
                                                            font.pixelSize: root.fsPx(12)
                                                            font.bold: true
                                                            color: "#d4a017"
                                                        }
                                                        Image {
                                                            anchors.fill: parent
                                                            source: modelData.icon_path || modelData.icon_url || ""
                                                            visible: (modelData.icon_path || modelData.icon_url || "") !== ""
                                                            fillMode: Image.PreserveAspectCrop
                                                            asynchronous: true
                                                            cache: true
                                                        }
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
                                                    // 垫数条：名字和右侧标签之间原本是一大片空白，改成「这一金
                                                    // 吃了多少保底」的进度条，颜色按欧非三档走绿→黄→红。
                                                    Rectangle {
                                                        Layout.fillWidth: true
                                                        Layout.preferredHeight: 6
                                                        Layout.leftMargin: 4
                                                        Layout.rightMargin: 4
                                                        radius: 3
                                                        color: "#f4f4f5"
                                                        Rectangle {
                                                            objectName: "gachaPityBar"
                                                            width: parent.width * Math.min(1, (modelData.pity || 0)
                                                                   / Math.max(1, poolBlock.modelData.pity_cap || 90))
                                                            height: parent.height
                                                            radius: 3
                                                            color: root.pityBarColor(String(modelData.luck_tag || ""))
                                                        }
                                                    }
                                                    // 歪标签：只标歪不标中（2026-12-06 拍板：中了看角色名就知道），仅限定角色池出金有值
                                                    Rectangle {
                                                        visible: String(modelData.up_state || "") === "lost"
                                                        width: rowUpText.implicitWidth + 12
                                                        height: 19
                                                        radius: 9
                                                        color: "#fee2e2"
                                                        HusText {
                                                            id: rowUpText
                                                            anchors.centerIn: parent
                                                            text: "歪"
                                                            font.pixelSize: root.fsPx(10)
                                                            font.bold: true
                                                            color: "#dc2626"
                                                        }
                                                    }
                                                    // 双黄标签：同池相邻两金间隔≤2分钟（后端判定）
                                                    Rectangle {
                                                        visible: !!modelData.twin
                                                        width: rowTwinText.implicitWidth + 12
                                                        height: 19
                                                        radius: 9
                                                        color: "#fce7f3"
                                                        HusText {
                                                            id: rowTwinText
                                                            anchors.centerIn: parent
                                                            text: "双黄"
                                                            font.pixelSize: root.fsPx(10)
                                                            font.bold: true
                                                            color: "#db2777"
                                                        }
                                                    }
                                                    // 欧非档位：按该金垫数 / 硬保底上限分档（欧 / 正常 / 非）
                                                    Rectangle {
                                                        visible: String(modelData.luck_tag || "") !== ""
                                                        width: rowLuckText.implicitWidth + 12
                                                        height: 19
                                                        radius: 9
                                                        color: root.luckBadgeColors(String(modelData.luck_tag || ""))[0]
                                                        HusText {
                                                            id: rowLuckText
                                                            anchors.centerIn: parent
                                                            text: String(modelData.luck_tag || "")
                                                            font.pixelSize: root.fsPx(10)
                                                            font.bold: true
                                                            color: root.luckBadgeColors(String(modelData.luck_tag || ""))[1]
                                                        }
                                                    }
                                                    Rectangle {
                                                        visible: (modelData.pity || 0) > 0
                                                        width: rowPityText.implicitWidth + 12
                                                        height: 19
                                                        radius: 9
                                                        // 抽数只是数字，用中性灰：琥珀色留给「正常」档，否则两枚黄胶囊并排会混
                                                        color: "#f4f4f5"
                                                        HusText {
                                                            id: rowPityText
                                                            anchors.centerIn: parent
                                                            text: (modelData.pity || 0) + " 抽"
                                                            font.pixelSize: root.fsPx(10)
                                                            font.bold: true
                                                            color: "#52525b"
                                                        }
                                                    }
                                                    HusText {
                                                        Layout.preferredWidth: 132
                                                        horizontalAlignment: Text.AlignRight
                                                        text: modelData.time_label || root.fmtTime(modelData.time) || "—"
                                                        font.pixelSize: root.fsPx(11)
                                                        color: "#52525b"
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
                    spacing: 10
                    RowLayout {
                        Layout.fillWidth: true
                        HusText {
                            text: "最近获得"
                            font.pixelSize: root.fsPx(18)
                            font.bold: true
                        }
                        HusText {
                            text: root.recent.length > 0
                                  ? ("最近 " + root.recent.length + " 条 · 共出金 " + (root.overview.high_rarity_count || 0) + " · 点击卡片展开该卡池")
                                  : ""
                            font.pixelSize: root.fsPx(11)
                            color: "#71717a"
                            Layout.fillWidth: true
                            elide: Text.ElideRight
                        }
                    }
                    HusText {
                        visible: root.recent.length === 0
                        text: "暂无出金记录"
                        font.pixelSize: root.fsPx(13)
                        color: "#52525b"
                    }
                    GridLayout {
                        id: recentGrid
                        Layout.fillWidth: true
                        columnSpacing: 10
                        rowSpacing: 10
                        columns: Math.max(1, Math.min(root.recent.length,
                                    Math.floor((recentGrid.width + recentGrid.columnSpacing)
                                               / (root.recentMinCell + recentGrid.columnSpacing))))
                        Repeater {
                            model: root.recent
                            delegate: Rectangle {
                                required property var modelData
                                Layout.fillWidth: true
                                Layout.preferredHeight: 78
                                radius: 8
                                color: recentMouse.containsMouse ? "#fffdf5" : "#ffffff"
                                border.color: recentMouse.containsMouse ? "#d4a017" : "#e4e4e7"
                                border.width: 1

                                MouseArea {
                                    id: recentMouse
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: root.expandPoolFromRecent(modelData.pool_name, modelData.name, modelData.time)
                                }

                                RowLayout {
                                    anchors.fill: parent
                                    anchors.margins: 10
                                    spacing: 10
                                    Rectangle {
                                        width: 54; height: 54; radius: 27
                                        color: root.categoryColor(modelData.category)
                                        clip: true
                                        HusText {
                                            anchors.centerIn: parent
                                            text: (modelData.name || "?").charAt(0)
                                            color: "#ffffff"
                                            font.pixelSize: root.fsPx(20)
                                            font.bold: true
                                        }
                                        Image {
                                            anchors.fill: parent
                                            source: modelData.icon_path || modelData.icon_url || ""
                                            visible: (modelData.icon_path || modelData.icon_url || "") !== ""
                                            fillMode: Image.PreserveAspectCrop
                                            asynchronous: true
                                            cache: true
                                        }
                                    }
                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 3
                                        HusText {
                                            text: modelData.name || "?"
                                            font.pixelSize: root.fsPx(14)
                                            font.bold: true
                                            color: "#d4a017"
                                            Layout.fillWidth: true
                                            elide: Text.ElideRight
                                        }
                                        RowLayout {
                                            spacing: 6
                                            Rectangle {
                                                width: badgeText.implicitWidth + 12
                                                height: 19
                                                radius: 9
                                                color: "#fef3c7"
                                                HusText {
                                                    id: badgeText
                                                    anchors.centerIn: parent
                                                    text: (modelData.pity || 0) + " 抽"
                                                    font.pixelSize: root.fsPx(11)
                                                    font.bold: true
                                                    color: "#b45309"
                                                }
                                            }
                                            HusText {
                                                text: modelData.pool_name || ""
                                                font.pixelSize: root.fsPx(11)
                                                color: "#52525b"
                                                Layout.fillWidth: true
                                                elide: Text.ElideRight
                                            }
                                        }
                                        HusText {
                                            text: modelData.time_label || root.fmtTime(modelData.time) || "—"
                                            font.pixelSize: root.fsPx(11)
                                            color: "#71717a"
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

            // ── 数据源 / 导入 ──
            HusCard {
                Layout.fillWidth: true
                padding: 16

                contentItem: ColumnLayout {
                    spacing: 10

                    HusText {
                        text: "数据源与导入"
                        font.pixelSize: root.fsPx(18)
                        font.bold: true
                    }

                    // 米哈游
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        visible: root.selectedGame === "hk4e" || root.selectedGame === "hkrpg" || root.selectedGame === "nap"
                        HusText {
                            text: "米哈游三款：优先从游戏 webCaches 自动同步（先在游戏里打开一次抽卡记录页刷新链接）；也可以导入 UIGF JSON 或直接读 HoYo.Gacha 本地库。"
                            font.pixelSize: root.fsPx(12)
                            color: "#52525b"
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
                            color: "#52525b"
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
                            color: "#52525b"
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
                            text: "无限暖暖：这里读取数据库里已抓到的共鸣记录；新的在线抓取请到「无限暖暖共鸣」页执行，完成后这里会自动刷新。"
                            font.pixelSize: root.fsPx(12)
                            color: "#52525b"
                            wrapMode: Text.Wrap
                            Layout.fillWidth: true
                        }
                        HusButton {
                            text: "刷新数据库"
                            type: HusButton.Type_Primary
                            onClicked: bridge.loadNikkiGacha()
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
                            color: "#52525b"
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
                                onClicked: nteFileDialog.open()
                            }
                        }
                        HusText {
                            visible: (root.hub.official || null) !== null
                                     && (root.hub.official.pools || []).length > 0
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
                            font.pixelSize: root.fsPx(11)
                            color: "#71717a"
                            wrapMode: Text.Wrap
                            Layout.fillWidth: true
                        }
                    }

                    // 蓝色星原：本地 KCP 旁路采集（需管理员权限，UAC 提权一次）
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        visible: root.selectedGame === "azur_promilia"
                        HusText {
                            text: "蓝色星原：抽卡记录是游戏原生页面、没有可复制的记录链接，需在「管理员权限」下旁路抓包。"
                                  + "点「开始采集」并确认 UAC 后，在游戏里打开抽卡记录页并翻到底，再点「完成入库」。"
                                  + "\n外部悠悠采集器导出的 data.json 也可直接只读导入（本程序不下载、不代跑）。"
                            font.pixelSize: root.fsPx(12)
                            color: "#52525b"
                            wrapMode: Text.Wrap
                            Layout.fillWidth: true
                        }
                        RowLayout {
                            spacing: 8
                            HusButton {
                                text: "开始采集"
                                type: HusButton.Type_Primary
                                enabled: !root.azurCapturing
                                onClicked: bridge.startAzurGachaCapture()
                            }
                            HusButton {
                                text: root.azurCapturing ? "完成入库" : "刷新"
                                enabled: root.azurCapturing
                                onClicked: bridge.stopAzurGachaCapture()
                            }
                            // OCR 读屏采集：普通权限，需先在游戏里打开抽卡记录页。
                            // 与抓包互补——抓包解不了密时这条路能出数据。
                            HusButton {
                                objectName: "azurOcrCollectButton"
                                text: "OCR 读屏采集"
                                enabled: !root.azurCapturing
                                onClicked: bridge.startAzurGachaOcr()
                            }
                            HusButton {
                                objectName: "azurYoyoImportButton"
                                text: "导入悠悠 data.json"
                                enabled: !root.azurCapturing
                                onClicked: azurYoyoFileDialog.open()
                            }
                            HusText {
                                text: root.azurCapturing ? (root.azurCapture.detail || "采集中…")
                                                         : (root.azurCapture.error
                                                            ? ("失败：" + root.azurCapture.error)
                                                            : (root.azurCapture.total
                                                               ? ("已入库 " + root.azurCapture.total + " 条（新增 "
                                                                  + (root.azurCapture.inserted || 0) + "）")
                                                               : "未开始采集"))
                                font.pixelSize: root.fsPx(12)
                                color: (root.azurCapture.error && !root.azurCapturing) ? "#b04b44" : "#52525b"
                                Layout.fillWidth: true
                                elide: Text.ElideRight
                            }
                        }
                        HusText {
                            text: root.hub.source_note || ""
                            visible: !!root.hub.source_note
                            font.pixelSize: root.fsPx(11)
                            color: "#71717a"
                            wrapMode: Text.Wrap
                            Layout.fillWidth: true
                        }
                    }

                    HusText {
                        text: {
                            var catalog = root.hub.catalog || {}
                            if (!catalog.updated_at) return "图鉴尚未初始化，首次加载会自动拉取；失败时会回退旧缓存。"
                            var errors = catalog.errors || []
                            return "图鉴已缓存（24h）；" + (errors.length > 0 ? ("更新失败 " + errors.length + " 项，已用旧缓存。") : "头像/名称自动更新。")
                        }
                        font.pixelSize: root.fsPx(11)
                        color: "#71717a"
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }
                }
            }

            // ── 米游社签到（保留原卡片）──
            HusCard {
                Layout.fillWidth: true
                padding: 16
                visible: root.selectedGame === "hk4e" || root.selectedGame === "hkrpg" || root.selectedGame === "nap"

                contentItem: ColumnLayout {
                    spacing: 12

                    HusText {
                        text: "米游社签到"
                        font.pixelSize: root.fsPx(18)
                        font.bold: true
                    }

                    CredentialInput {
                        id: mihoyoCookieInput
                        Layout.fillWidth: true
                        placeholderText: "粘贴 Cookie 字符串..."
                        onEditingFinished: bridge.saveCredential("mihoyo_sign", "cookie", text)
                    }

                    RowLayout {
                        spacing: 10
                        HusSelect {
                            id: mihoyoBrowserSelect
                            Layout.preferredWidth: 150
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
                        spacing: 10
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

                    HusText {
                        text: "设备指纹绑定（可选，降低米游社便笺查询 1034 风控）"
                        font.pixelSize: root.fsPx(14)
                        font.bold: true
                    }
                    HusText {
                        text: "粘贴 copy-device-info APK 复制的字段集合，程序自动识别并保存；留空不影响签到。"
                        font.pixelSize: root.fsPx(12)
                        color: "#52525b"
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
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
                            color: "#18181b"
                            placeholderText: "{\"deviceModel\":\"…\",\"androidVersion\":\"…\",\"deviceFingerprint\":\"…\",\"oaid\":\"…\"}"
                            background: Rectangle { color: "#ffffff"; border.color: "#e4e4e7"; radius: 6 }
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
                            color: "#52525b"
                            Layout.fillWidth: true
                        }
                    }
                }
            }
        }
    }
}