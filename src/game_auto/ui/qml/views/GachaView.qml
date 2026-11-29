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

    property var hub: ({})
    property string selectedGame: "hk4e"
    property string selectedUid: ""

    property var fallbackGames: [
        { code: "hk4e", label: "原神", high_label: "5★", record_count: 0 },
        { code: "hkrpg", label: "星穹铁道", high_label: "5★", record_count: 0 },
        { code: "nap", label: "绝区零", high_label: "S级", record_count: 0 },
        { code: "wuwa", label: "鸣潮", high_label: "5★", record_count: 0 },
        { code: "endfield", label: "终末地", high_label: "6★", record_count: 0 },
        { code: "nikki", label: "无限暖暖", high_label: "5★", record_count: 0 },
        { code: "nte", label: "异环", high_label: "5★", record_count: 0 }
    ]

    readonly property var gameDefs: (hub.games && hub.games.length > 0) ? hub.games : fallbackGames
    readonly property var overview: hub.overview || ({})
    readonly property var pools: hub.pools || []
    readonly property var recent: hub.recent || []
    readonly property var topItems: hub.top_items || []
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

    function fmtTime(value) {
        var text = String(value || "")
        return text.length > 16 ? text.substring(0, 16) : text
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
        rateCard.value = ov.high_rarity_rate || "0%"
        avgCard.value = ov.average_pity || 0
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

        if (luckHead.win_rate_text && luckHead.win_rate_text !== "-") {
            luckCard.value = luckHead.win_rate_text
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
        uidModel.clear()
        bridge.loadGachaHub(code)
    }

    ListModel { id: uidModel }

    Connections {
        target: bridge
        function onGachaHubChanged(jsonStr) {
            try { root.applyHub(JSON.parse(jsonStr || "{}")) } catch (e) { root.applyHub({}) }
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
                    mihoyoDeviceStatus.color = "#71717a"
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
        title: "选择异环 NTE_Gacha_Exporter 导出的 JSON"
        nameFilters: ["JSON 文件 (*.json)", "所有文件 (*)"]
        onAccepted: {
            var path = decodeURIComponent(selectedFile.toString().replace(/^file:\/\/\//, ""))
            bridge.importNteGacha(path)
        }
    }

    ScrollView {
        anchors.fill: parent
        clip: true
        contentWidth: availableWidth

        ColumnLayout {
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
                        font.pixelSize: Math.round(18 * root.fs)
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
                        HusText { text: "账号:"; font.pixelSize: Math.round(14 * root.fs) }
                        HusSelect {
                            id: uidSelect
                            Layout.preferredWidth: 260
                            clearEnabled: false
                            model: uidModel
                            currentIndex: -1
                            onActivated: {
                                if (currentIndex >= 0 && currentIndex < uidModel.count) {
                                    root.selectedUid = String(uidModel.get(currentIndex).uid)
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
                            font.pixelSize: Math.round(12 * root.fs)
                            color: "#71717a"
                            Layout.fillWidth: true
                            elide: Text.ElideRight
                        }
                    }

                    HusText {
                        visible: !!root.hub.error
                        text: root.hub.error || ""
                        color: "#b04b44"
                        font.pixelSize: Math.round(12 * root.fs)
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }
                }
            }

            // ── KPI ──
            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                GachaMetricCard { id: totalCard; title: "总抽数"; value: "0"; note: "等待导入"; Layout.fillWidth: true }
                GachaMetricCard { id: highCard; title: "出金数"; value: "0"; note: "等待导入"; Layout.fillWidth: true }
                GachaMetricCard { id: rateCard; title: "出货率"; value: "0%"; note: "等待导入"; Layout.fillWidth: true }
                GachaMetricCard { id: avgCard; title: "平均出金"; value: "0"; note: "等待导入"; Layout.fillWidth: true }
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                GachaMetricCard { id: pityCard; title: "当前垫数"; value: "0"; note: "等待导入"; Layout.fillWidth: true }
                GachaMetricCard { id: luckCard; title: "UP 歪率"; value: "-"; note: "等待导入"; Layout.fillWidth: true }
                GachaMetricCard { id: rangeCard; title: "记录范围"; value: "-"; note: "等待导入"; Layout.fillWidth: true }
                GachaMetricCard { id: catalogCard; title: "图鉴更新"; value: "-"; note: "头像/名称图鉴"; Layout.fillWidth: true }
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
                        font.pixelSize: Math.round(18 * root.fs)
                        font.bold: true
                    }
                    Flow {
                        Layout.fillWidth: true
                        spacing: 10
                        Repeater {
                            model: root.pools
                            delegate: Rectangle {
                                required property var modelData
                                width: 220
                                height: 82
                                radius: 8
                                color: "#fafafa"
                                border.color: "#e4e4e7"
                                border.width: 1

                                ColumnLayout {
                                    anchors.fill: parent
                                    anchors.margins: 10
                                    spacing: 4
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6
                                        HusText {
                                            text: modelData.pool_name || "?"
                                            font.pixelSize: Math.round(13 * root.fs)
                                            font.bold: true
                                            Layout.fillWidth: true
                                            elide: Text.ElideRight
                                        }
                                        Rectangle {
                                            width: 36; height: 18; radius: 9
                                            color: root.categoryColor(modelData.category)
                                            HusText {
                                                anchors.centerIn: parent
                                                text: root.categoryLabel(modelData.category)
                                                color: "#ffffff"
                                                font.pixelSize: Math.round(10 * root.fs)
                                            }
                                        }
                                    }
                                    HusText {
                                        text: "当前 " + (modelData.current_pity || 0) + " / " + (modelData.pity_cap || 90) + " 抽"
                                        font.pixelSize: Math.round(13 * root.fs)
                                        color: root.categoryColor(modelData.category)
                                        font.bold: true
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
                                    HusText {
                                        text: (modelData.total_pulls || 0) + " 抽 · 出金 " + (modelData.high_rarity_count || 0)
                                        font.pixelSize: Math.round(11 * root.fs)
                                        color: "#71717a"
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
                    HusText {
                        text: "卡池统计"
                        font.pixelSize: Math.round(18 * root.fs)
                        font.bold: true
                        Layout.bottomMargin: 6
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        HusText { text: "卡池"; font.pixelSize: Math.round(12 * root.fs); color: "#71717a"; Layout.fillWidth: true }
                        HusText { text: "抽数"; font.pixelSize: Math.round(12 * root.fs); color: "#71717a"; Layout.preferredWidth: 70; horizontalAlignment: Text.AlignRight }
                        HusText { text: "出金"; font.pixelSize: Math.round(12 * root.fs); color: "#71717a"; Layout.preferredWidth: 60; horizontalAlignment: Text.AlignRight }
                        HusText { text: "出货率"; font.pixelSize: Math.round(12 * root.fs); color: "#71717a"; Layout.preferredWidth: 70; horizontalAlignment: Text.AlignRight }
                        HusText { text: "均价"; font.pixelSize: Math.round(12 * root.fs); color: "#71717a"; Layout.preferredWidth: 70; horizontalAlignment: Text.AlignRight }
                        HusText { text: "当前垫"; font.pixelSize: Math.round(12 * root.fs); color: "#71717a"; Layout.preferredWidth: 80; horizontalAlignment: Text.AlignRight }
                    }
                    ListView {
                        Layout.fillWidth: true
                        Layout.preferredHeight: Math.min(root.pools.length, 12) * 46
                        clip: true
                        interactive: root.pools.length > 12
                        model: root.pools
                        spacing: 4
                        delegate: Rectangle {
                            required property var modelData
                            width: ListView.view ? ListView.view.width : 0
                            height: 42
                            radius: 6
                            color: "#fafafa"
                            border.color: "#e4e4e7"
                            border.width: 1

                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: 10
                                anchors.rightMargin: 10
                                spacing: 8
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 6
                                    Rectangle {
                                        width: 34; height: 18; radius: 9
                                        color: root.categoryColor(modelData.category)
                                        HusText {
                                            anchors.centerIn: parent
                                            text: root.categoryLabel(modelData.category)
                                            color: "#ffffff"
                                            font.pixelSize: Math.round(10 * root.fs)
                                        }
                                    }
                                    HusText {
                                        text: modelData.pool_name || "?"
                                        font.pixelSize: Math.round(13 * root.fs)
                                        Layout.fillWidth: true
                                        elide: Text.ElideRight
                                    }
                                }
                                HusText { text: modelData.total_pulls || 0; font.pixelSize: Math.round(13 * root.fs); Layout.preferredWidth: 70; horizontalAlignment: Text.AlignRight }
                                HusText { text: modelData.high_rarity_count || 0; font.pixelSize: Math.round(13 * root.fs); color: "#d4a017"; Layout.preferredWidth: 60; horizontalAlignment: Text.AlignRight }
                                HusText { text: modelData.high_rarity_rate || "0%"; font.pixelSize: Math.round(13 * root.fs); color: "#16a34a"; Layout.preferredWidth: 70; horizontalAlignment: Text.AlignRight }
                                HusText { text: modelData.average_pity || 0; font.pixelSize: Math.round(13 * root.fs); Layout.preferredWidth: 70; horizontalAlignment: Text.AlignRight }
                                HusText { text: (modelData.current_pity || 0) + " / " + (modelData.pity_cap || 90); font.pixelSize: Math.round(13 * root.fs); color: "#d97706"; Layout.preferredWidth: 80; horizontalAlignment: Text.AlignRight }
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
                    HusText {
                        text: "最近获得"
                        font.pixelSize: Math.round(18 * root.fs)
                        font.bold: true
                    }
                    HusText {
                        visible: root.recent.length === 0
                        text: "暂无出金记录"
                        font.pixelSize: Math.round(13 * root.fs)
                        color: "#71717a"
                    }
                    Flow {
                        Layout.fillWidth: true
                        spacing: 10
                        Repeater {
                            model: root.recent
                            delegate: Rectangle {
                                required property var modelData
                                width: 250
                                height: 78
                                radius: 8
                                color: "#ffffff"
                                border.color: "#e4e4e7"
                                border.width: 1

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
                                            font.pixelSize: Math.round(20 * root.fs)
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
                                            font.pixelSize: Math.round(14 * root.fs)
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
                                                    font.pixelSize: Math.round(11 * root.fs)
                                                    font.bold: true
                                                    color: "#b45309"
                                                }
                                            }
                                            HusText {
                                                text: modelData.pool_name || ""
                                                font.pixelSize: Math.round(11 * root.fs)
                                                color: "#71717a"
                                                Layout.fillWidth: true
                                                elide: Text.ElideRight
                                            }
                                        }
                                        HusText {
                                            text: modelData.time_label || root.fmtTime(modelData.time) || "—"
                                            font.pixelSize: Math.round(11 * root.fs)
                                            color: "#a1a1aa"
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
                        font.pixelSize: Math.round(18 * root.fs)
                        font.bold: true
                    }

                    // 米哈游
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        visible: root.selectedGame === "hk4e" || root.selectedGame === "hkrpg" || root.selectedGame === "nap"
                        HusText {
                            text: "米哈游三款：优先从游戏 webCaches 自动同步（先在游戏里打开一次抽卡记录页刷新链接）；也可以导入 UIGF JSON 或直接读 HoYo.Gacha 本地库。"
                            font.pixelSize: Math.round(12 * root.fs)
                            color: "#71717a"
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
                            font.pixelSize: Math.round(12 * root.fs)
                            color: "#71717a"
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
                            font.pixelSize: Math.round(12 * root.fs)
                            color: "#71717a"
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
                            font.pixelSize: Math.round(12 * root.fs)
                            color: "#71717a"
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
                            text: "异环：没有公开抽卡接口，请用 NTE_Gacha_Exporter 导出 JSON 后在这里导入；名称与头像会按导出器图鉴和官网素材自动补齐。"
                            font.pixelSize: Math.round(12 * root.fs)
                            color: "#71717a"
                            wrapMode: Text.Wrap
                            Layout.fillWidth: true
                        }
                        HusButton {
                            text: "导入 NTE_Gacha_Exporter JSON"
                            type: HusButton.Type_Primary
                            onClicked: nteFileDialog.open()
                        }
                    }

                    HusText {
                        text: {
                            var catalog = root.hub.catalog || {}
                            if (!catalog.updated_at) return "图鉴尚未初始化，首次加载会自动拉取；失败时会回退旧缓存。"
                            var errors = catalog.errors || []
                            return "图鉴已缓存（24h）；" + (errors.length > 0 ? ("更新失败 " + errors.length + " 项，已用旧缓存。") : "头像/名称自动更新。")
                        }
                        font.pixelSize: Math.round(11 * root.fs)
                        color: "#a1a1aa"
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
                        font.pixelSize: Math.round(18 * root.fs)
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
                        font.pixelSize: Math.round(14 * root.fs)
                        font.bold: true
                    }
                    HusText {
                        text: "粘贴 copy-device-info APK 复制的字段集合，程序自动识别并保存；留空不影响签到。"
                        font.pixelSize: Math.round(12 * root.fs)
                        color: "#71717a"
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }
                    ScrollView {
                        Layout.fillWidth: true
                        Layout.preferredHeight: Math.round(76 * root.fs)
                        clip: true
                        TextArea {
                            id: mihoyoDeviceInput
                            wrapMode: TextArea.Wrap
                            font.family: "Consolas"
                            font.pixelSize: Math.round(12 * root.fs)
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
                            font.pixelSize: Math.round(12 * root.fs)
                            color: "#71717a"
                            Layout.fillWidth: true
                        }
                    }
                }
            }
        }
    }
}