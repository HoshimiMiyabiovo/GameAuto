import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import HuskarUI.Basic
import "../components"

// 活动提醒页（固定视口主从分栏版）：
// - 顶部压缩为两行：标题/搜索/设置/抓取 + 紧急度与游戏筛选合并条（数据源状态并入游戏胶囊图标与 tooltip）
// - 下方固定视口高度、左右独立滚动：左栏 ListView 虚拟滚动，右栏详情与阶段时间线常驻可视区
Item {
    id: root
    objectName: "activitiesRoot"
    readonly property real fs: Application.window ? Application.window.fontScale : 1
    function fsPx(base) { return Math.max(11, Math.round(base * root.fs)) }

    property var doc: ({})
    property bool loaded: false
    property bool settingsOpen: false
    // 筛选：all / urgent / soon / normal / ignored；按游戏与关键词正交叠加
    property string urgencyFilter: "all"
    property string gameFilter: "all"
    property string searchQuery: ""
    property int selectedActivityIndex: 0
    property int selectedStageIndex: 0

    readonly property var selectedActivity: {
        var list = root.filteredActivities
        if (!list || list.length === 0) return null
        var idx = Math.max(0, Math.min(root.selectedActivityIndex, list.length - 1))
        return list[idx]
    }

    readonly property var selectedStages: {
        var act = root.selectedActivity
        if (!act) return []
        if (act.stages && act.stages.length > 0) return act.stages
        return [{
            key: act.key || "",
            start: act.start || "",
            end: act.end || "",
            context: act.context || "",
            stage_label: act.stage_label || "",
            is_ignored: !!act.is_ignored,
            end_estimated: !!act.end_estimated
        }]
    }

    readonly property var activeStage: {
        var list = root.selectedStages
        if (!list || list.length === 0) return null
        var idx = Math.max(0, Math.min(root.selectedStageIndex, list.length - 1))
        return list[idx]
    }

    onSelectedActivityChanged: {
        var list = root.selectedStages || []
        var nextIdx = 0
        for (var i = 0; i < list.length; i++) {
            if (!list[i].is_ignored) { nextIdx = i; break }
        }
        root.selectedStageIndex = nextIdx
    }

    onFilteredActivitiesChanged: {
        if (root.selectedActivityIndex >= root.filteredActivities.length) {
            root.selectedActivityIndex = Math.max(0, root.filteredActivities.length - 1)
        }
    }

    readonly property var knownGameOrder: ["原神", "崩坏：星穹铁道", "绝区零", "无限暖暖", "终末地", "异环", "鸣潮", "蓝色星原：旅谣", "白银之城"]
    readonly property bool hasActiveFilter: root.urgencyFilter !== "all"
                                         || root.gameFilter !== "all"
                                         || root.searchQuery.trim() !== ""

    readonly property var reminderConfig: root.doc.reminder_config || ({})
    readonly property int remindDays: Math.max(1, Number(reminderConfig.remind_days || 3))
    readonly property bool excludeCommunity: reminderConfig.exclude_community !== undefined ? !!reminderConfig.exclude_community : true
    readonly property bool excludeNoise: reminderConfig.exclude_noise !== undefined ? !!reminderConfig.exclude_noise : true
    readonly property var rawActivities: root.doc.activities || []
    readonly property var ignoredItems: root.doc.ignored_items || []

    readonly property int communityHiddenCount: {
        if (!root.excludeCommunity) return 0
        var n = 0
        for (var i = 0; i < root.rawActivities.length; i++) {
            var a = root.rawActivities[i]
            if (!a.is_ignored && a.is_community) n++
        }
        return n
    }

    readonly property int noiseHiddenCount: {
        if (!root.excludeNoise) return 0
        var n = 0
        for (var i = 0; i < root.rawActivities.length; i++) {
            var a = root.rawActivities[i]
            if (!a.is_ignored && !a.is_community && a.is_noise) n++
        }
        return n
    }

    readonly property var allActivities: {
        var list = root.rawActivities
        var out = []
        for (var i = 0; i < list.length; i++) {
            var a = list[i]
            if (a.is_ignored) continue
            if (root.excludeCommunity && a.is_community) continue
            if (root.excludeNoise && a.is_noise) continue
            out.push(a)
        }
        return out
    }

    // 跨年安全解析 "2026-12-14 03:59"
    function parseEnd(s) {
        try { return new Date(String(s).replace(" ", "T") + ":00") } catch (e) { return null }
    }

    function remainingLabel(endStr) {
        var end = parseEnd(endStr)
        if (!end || isNaN(end.getTime())) return { text: "?", level: 0 }
        var diffMs = end.getTime() - Date.now()
        if (diffMs <= 0) return { text: "已截止", level: 0 }
        var hours = diffMs / 3600000
        if (hours <= 24) return { text: hours < 1 ? "1 小时内" : Math.round(hours) + " 小时后", level: 3 }
        var days = Math.ceil(hours / 24)
        if (days <= root.remindDays) return { text: days + " 天后截止", level: 2 }
        return { text: "剩 " + days + " 天", level: 1 }
    }

    function levelAccent(level) {
        if (level === 3) return Theme.danger
        if (level === 2) return Theme.warning
        if (level === 0) return Theme.textTertiary
        return Theme.accent
    }

    function levelTone(level) {
        if (level === 3) return "danger"
        if (level === 2) return "warning"
        if (level === 1) return "success"
        return "muted"
    }

    // 同一篇公告按 [活动名] 拆出的条目：活动名放最前（列表标题会右侧省略），后面跟公告标题
    function activityTitle(item) {
        if (!item) return ""
        var name = String(item.activity_name || "")
        var title = String(item.title || "")
        if (!name) return title
        return title ? (name + " · " + title) : name
    }

    function friendlySource(act) {
        if (!act) return "官方公告"
        if (act.source_label) return String(act.source_label)
        var s = String(act.source || "")
        if (s === "miyoushe") return "米游社官方公告"
        if (s === "nikki_official") return "无限暖暖官网"
        if (s === "nikki_official_ocr") return "无限暖暖官网（长图识别）"
        if (s === "endfield_official") return "终末地官网"
        if (s === "tajiduo_official") return "塔吉多官方社区"
        if (s === "tajiduo_calendar") return "塔吉多活动日历"
        if (s === "wuwa_cms") return "鸣潮官网"
        if (s === "wuwa_cms_ocr") return "鸣潮官网（长图识别）"
        if (s === "azur_promilia_official") return "蓝色星原官方公告"
        if (s === "silver_palace_official") return "白银之城官网"
        return s || "官方公告"
    }

    function toggleGameFilter(name) {
        var target = String(name || "all").trim()
        if (!target || target === "all" || root.gameFilter === target) {
            root.gameFilter = "all"
            return
        }
        if (root.rawActivities.length === 0 && root.ignoredItems.length === 0) {
            return
        }
        root.gameFilter = target
    }

    function resetFilters() {
        root.urgencyFilter = "all"
        root.gameFilter = "all"
        root.searchQuery = ""
        if (searchInput && searchInput.text !== "") {
            searchInput.text = ""
        }
    }

    function gameSearchAliases(gameName) {
        var g = String(gameName || "")
        if (g === "原神") return "ys gs genshin"
        if (g === "崩坏：星穹铁道") return "星铁 崩铁 sr hsr starrail"
        if (g === "绝区零") return "zzz nap"
        if (g === "无限暖暖") return "暖暖 nikki"
        if (g === "终末地") return "明日方舟 终末地 endfield zmd"
        if (g === "异环") return "nte yh"
        if (g === "鸣潮") return "ww wuwa mc"
        if (g === "蓝色星原：旅谣") return "蓝色星原 蓝原 azur promilia ok-ap"
        if (g === "白银之城") return "白银之城 白银 silver palace sp ok-sp"
        return ""
    }

    function matchesSearch(item, rawQuery) {
        var q = String(rawQuery || "").trim().toLowerCase()
        if (!q) return true
        var game = String(item.game || "")
        var haystack = (
            game + "\n" +
            gameSearchAliases(game) + "\n" +
            String(item.activity_name || "") + "\n" +
            String(item.title || "") + "\n" +
            String(item.context || "")
        ).toLowerCase()
        if (haystack.indexOf(q) >= 0) return true
        var stages = item.stages || []
        for (var i = 0; i < stages.length; i++) {
            var s = stages[i]
            if ((String(s.stage_label || "") + " " + String(s.context || "")).toLowerCase().indexOf(q) >= 0) {
                return true
            }
        }
        return false
    }

    function matchesUrgency(item, filterKey) {
        if (filterKey === "all") return true
        var lv = root.remainingLabel(item.end).level
        if (filterKey === "urgent") return lv === 3
        if (filterKey === "soon") return lv === 2
        if (filterKey === "normal") return lv === 1
        return true
    }

    readonly property var sourceStatusMap: {
        var s = root.doc.sources || {}
        var tMap = root.doc.game_fetched_at || {}
        var fallback = root.doc.fetched_at || ""
        var out = {}
        for (var k in s) {
            var st = String(s[k] || "")
            var ts = tMap[k] || (st === "ok" ? fallback : "")
            out[k] = {
                status: st,
                ok: st === "ok",
                fetchedAt: String(ts || "")
            }
        }
        return out
    }

    readonly property var ignoredCardItems: {
        var ign = root.ignoredItems
        var res = []
        for (var j = 0; j < ign.length; j++) {
            var item = ign[j]
            res.push({
                key: item.key || "",
                game: item.game || "",
                title: item.title || "",
                start: "",
                end: item.end || "",
                url: "",
                source_label: "已忽略记录",
                context: item.ignored_at ? ("已于 " + item.ignored_at.replace("T", " ") + " 标为已处理") : "",
                is_community: false,
                is_noise: false,
                _ignoredCard: true
            })
        }
        return res
    }

    readonly property var availableGames: {
        var present = {}
        var s = root.doc.sources || {}
        for (var k in s) {
            if (k) present[k] = true
        }
        var acts = root.allActivities
        for (var i = 0; i < acts.length; i++) {
            var g = String(acts[i].game || "").trim()
            if (g) present[g] = true
        }
        var ign = root.ignoredItems
        for (var j = 0; j < ign.length; j++) {
            var ig = String(ign[j].game || "").trim()
            if (ig) present[ig] = true
        }
        var seen = {}
        var out = []
        for (var idx = 0; idx < root.knownGameOrder.length; idx++) {
            var kg = root.knownGameOrder[idx]
            if (present[kg]) {
                out.push(kg)
                seen[kg] = true
            }
        }
        for (var name in present) {
            if (!seen[name]) {
                out.push(name)
                seen[name] = true
            }
        }
        return out
    }

    readonly property var summary: {
        var list = root.allActivities
        var urgent = 0, soon = 0, normal = 0
        for (var i = 0; i < list.length; i++) {
            var lv = root.remainingLabel(list[i].end).level
            if (lv === 3) urgent++
            else if (lv === 2) soon++
            else if (lv === 1) normal++
        }
        return {
            total: list.length,
            urgent: urgent,
            soon: soon,
            normal: normal,
            ignored: root.ignoredItems.length
        }
    }

    readonly property var urgencySummary: {
        var list = root.allActivities
        var total = 0, urgent = 0, soon = 0, normal = 0
        for (var i = 0; i < list.length; i++) {
            var a = list[i]
            if (root.gameFilter !== "all" && String(a.game || "") !== root.gameFilter) continue
            if (!root.matchesSearch(a, root.searchQuery)) continue
            total++
            var lv = root.remainingLabel(a.end).level
            if (lv === 3) urgent++
            else if (lv === 2) soon++
            else if (lv === 1) normal++
        }
        var ignList = root.ignoredCardItems
        var ignored = 0
        for (var j = 0; j < ignList.length; j++) {
            var ig = ignList[j]
            if (root.gameFilter !== "all" && String(ig.game || "") !== root.gameFilter) continue
            if (!root.matchesSearch(ig, root.searchQuery)) continue
            ignored++
        }
        return {
            total: total,
            urgent: urgent,
            soon: soon,
            normal: normal,
            ignored: ignored
        }
    }

    readonly property var gameFilterData: {
        var src = root.urgencyFilter === "ignored" ? root.ignoredCardItems : root.allActivities
        var counts = {}
        var total = 0
        for (var i = 0; i < src.length; i++) {
            var a = src[i]
            if (root.urgencyFilter !== "ignored" && !root.matchesUrgency(a, root.urgencyFilter)) continue
            if (!root.matchesSearch(a, root.searchQuery)) continue
            var g = String(a.game || "").trim()
            if (g) counts[g] = (counts[g] || 0) + 1
            total++
        }
        var games = root.availableGames
        var items = []
        for (var j = 0; j < games.length; j++) {
            var name = games[j]
            items.push({ name: name, count: counts[name] || 0 })
        }
        return { total: total, items: items }
    }

    readonly property string cooldownUntilLabel: {
        var raw = String(root.doc.miyousho_cooldown_until || "")
        if (!raw) return ""
        var dt = new Date(raw)
        if (isNaN(dt.getTime()) || dt.getTime() <= Date.now()) return ""
        var hhmm = raw.length >= 16 ? raw.slice(11, 16) : raw
        return "米游社冷却至 " + hhmm
    }

    readonly property int failedSourceCount: {
        var map = root.sourceStatusMap
        var n = 0
        for (var k in map) {
            if (!map[k].ok) n++
        }
        return n
    }

    readonly property var filteredActivities: {
        var f = root.urgencyFilter
        var src = (f === "ignored") ? root.ignoredCardItems : root.allActivities
        var out = []
        for (var i = 0; i < src.length; i++) {
            var a = src[i]
            if (f !== "ignored" && !root.matchesUrgency(a, f)) continue
            if (root.gameFilter !== "all" && String(a.game || "") !== root.gameFilter) continue
            if (!root.matchesSearch(a, root.searchQuery)) continue
            out.push(a)
        }
        return out
    }

    readonly property int leftPaneWidth: Math.min(370, Math.max(290, Math.round(root.width * 0.33)))
    readonly property int totalHiddenCount: root.communityHiddenCount + root.noiseHiddenCount

    component FilterPill: Rectangle {
        id: fp
        property string label: ""
        property int count: 0
        property color dotColor: "transparent"
        property bool active: false
        property bool dimWhenZero: false
        property bool hasSourceStatus: false
        property bool sourceOk: true
        property string sourceObjectName: ""
        property string tooltipText: ""
        signal selected()

        implicitWidth: fpRow.implicitWidth + 16
        implicitHeight: 26
        radius: 13
        opacity: (fp.dimWhenZero && fp.count === 0 && !fp.active) ? 0.68 : 1.0
        color: active ? Theme.bgSelected : (fpArea.containsMouse ? Theme.bgHover : Theme.bgSurface)
        border.color: active ? Theme.accent
                    : (fp.hasSourceStatus && !fp.sourceOk ? Theme.dangerSoftBorder
                    : (fpArea.containsMouse ? Theme.borderStrong : Theme.border))
        border.width: 1

        Row {
            id: fpRow
            anchors.centerIn: parent
            spacing: 5

            HusIconText {
                objectName: fp.sourceObjectName
                visible: fp.hasSourceStatus
                anchors.verticalCenter: parent.verticalCenter
                iconSource: fp.sourceOk ? HusIcon.CheckCircleOutlined : HusIcon.CloseCircleOutlined
                iconSize: 11
                color: fp.sourceOk ? Theme.success : Theme.danger
            }

            Rectangle {
                visible: !fp.hasSourceStatus && fp.dotColor !== "transparent" && fp.count > 0
                width: 6
                height: 6
                radius: 3
                anchors.verticalCenter: parent.verticalCenter
                color: fp.dotColor
            }

            HusText {
                anchors.verticalCenter: parent.verticalCenter
                text: fp.label
                font.pixelSize: Math.max(11, root.fsPx(11))
                font.bold: fp.active
                color: fp.active ? Theme.accentStrong
                     : (fp.hasSourceStatus && !fp.sourceOk ? Theme.danger : Theme.text)
            }

            Rectangle {
                anchors.verticalCenter: parent.verticalCenter
                implicitWidth: Math.max(16, cntText.implicitWidth + 8)
                implicitHeight: 16
                radius: 8
                color: fp.active ? "#d1fae5" : Theme.bgSubtle

                HusText {
                    id: cntText
                    anchors.centerIn: parent
                    text: String(fp.count)
                    font.pixelSize: 10
                    font.bold: true
                    color: fp.active ? Theme.accentStrong : Theme.textSecondary
                }
            }
        }

        MouseArea {
            id: fpArea
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: fp.selected()
        }

        ToolTip.visible: fpArea.containsMouse && fp.tooltipText !== ""
        ToolTip.delay: 300
        ToolTip.text: fp.tooltipText
    }

    Component.onCompleted: {
        if (!loaded) {
            loaded = true
            bridge.loadGameActivities()
        }
    }

    Connections {
        target: bridge
        function onGameActivitiesChanged(jsonStr) {
            try { root.doc = JSON.parse(jsonStr || "{}") }
            catch (e) { root.doc = ({}) }
            if (root.urgencyFilter === "ignored" && root.ignoredItems.length === 0) {
                root.urgencyFilter = "all"
            }
            if (root.gameFilter !== "all" && root.availableGames.indexOf(root.gameFilter) < 0) {
                root.gameFilter = "all"
            }
        }
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 10

        // ── 顶部紧凑双行工具与筛选栏（去除了重复 KPI 大卡与独立数据源行）──
        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: headerCol.implicitHeight + 20
            radius: 12
            color: Theme.bgSurface
            border.color: Theme.border
            border.width: 1

            ColumnLayout {
                id: headerCol
                anchors.fill: parent
                anchors.margins: 10
                anchors.leftMargin: 14
                anchors.rightMargin: 14
                spacing: 8

                // 第 1 行：标题 + 抓取状态 + 搜索 + 设置开关 + 操作按钮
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
                            iconSource: HusIcon.BellOutlined
                            iconSize: 15
                            color: Theme.accent
                        }
                    }

                    RowLayout {
                        spacing: 8
                        HusText {
                            text: "活动提醒"
                            font.pixelSize: root.fsPx(16)
                            font.bold: true
                            color: Theme.text
                        }
                        HusText {
                            visible: !bridge.activitiesRefreshing && root.cooldownUntilLabel !== ""
                            text: root.cooldownUntilLabel
                            font.pixelSize: 11
                            color: Theme.warning
                        }
                        HusText {
                            visible: !bridge.activitiesRefreshing && root.cooldownUntilLabel === ""
                            text: {
                                var f = root.doc.fetched_at || ""
                                if (!f) return Object.keys(root.sourceStatusMap).length > 0 ? "尚未抓取" : ""
                                return "更新于 " + f.slice(5, 16).replace("T", " ")
                            }
                            font.pixelSize: 11
                            color: Theme.textTertiary
                        }
                        StatusPill {
                            visible: !bridge.activitiesRefreshing && root.failedSourceCount > 0
                            text: root.failedSourceCount + " 源待重试"
                            tone: "danger"
                            compact: true
                            fontSize: 10
                        }
                    }

                    Item { Layout.fillWidth: true }

                    HusInput {
                        id: searchInput
                        objectName: "activitySearchInput"
                        focus: false
                        Layout.preferredWidth: Math.min(230, Math.max(150, Math.round(root.width * 0.2)))
                        Layout.preferredHeight: 30
                        iconSource: HusIcon.SearchOutlined
                        clearEnabled: true
                        placeholderText: "搜索游戏 / 活动 / 阶段"
                        font.pixelSize: Math.max(11, root.fsPx(12))
                        onTextChanged: root.searchQuery = text
                    }

                    HusButton {
                        id: settingsBtn
                        objectName: "activitySettingsButton"
                        text: root.totalHiddenCount > 0 ? ("提醒设置 · 已滤 " + root.totalHiddenCount) : "提醒设置"
                        type: root.settingsOpen ? HusButton.Type_Primary : HusButton.Type_Outlined
                        onClicked: root.settingsOpen = !root.settingsOpen
                    }

                    HusButton {
                        visible: (root.summary.urgent + root.summary.soon) > 0
                        text: "弹窗查看"
                        type: HusButton.Type_Outlined
                        onClicked: bridge.openActivityReminderModal()
                    }

                    HusButton {
                        text: bridge.activitiesRefreshing ? "抓取中..."
                             : (bridge.activitiesLastRequest !== "" ? "重新抓取" : "立即抓取")
                        type: HusButton.Type_Primary
                        enabled: !bridge.activitiesRefreshing
                        onClicked: bridge.refreshGameActivities()
                    }
                }

                // 可折叠的提醒设置面板（Popover 形态内嵌，避免 Popup 惰性创建导致控件不可查）
                Rectangle {
                    id: settingsPopover
                    objectName: "activitySettingsPopover"
                    visible: root.settingsOpen
                    Layout.fillWidth: true
                    Layout.preferredHeight: settingsRow.implicitHeight + 16
                    radius: 8
                    color: Theme.bgSubtle
                    border.color: Theme.border
                    border.width: 1

                    RowLayout {
                        id: settingsRow
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.verticalCenter: parent.verticalCenter
                        anchors.leftMargin: 12
                        anchors.rightMargin: 12
                        spacing: 16

                        RowLayout {
                            spacing: 6
                            HusText {
                                text: "强提醒窗口"
                                font.pixelSize: root.fsPx(12)
                                color: Theme.textSecondary
                            }
                            HusSelect {
                                id: remindDaysSelect
                                objectName: "remindDaysSelect"
                                Layout.preferredWidth: 100
                                Layout.preferredHeight: 28
                                clearEnabled: false
                                textRole: "label"
                                model: ListModel {
                                    id: remindDaysModel
                                    ListElement { label: "1 天内"; daysValue: 1 }
                                    ListElement { label: "2 天内"; daysValue: 2 }
                                    ListElement { label: "3 天内"; daysValue: 3 }
                                    ListElement { label: "5 天内"; daysValue: 5 }
                                    ListElement { label: "7 天内"; daysValue: 7 }
                                }
                                currentIndex: {
                                    var vals = [1, 2, 3, 5, 7]
                                    var idx = vals.indexOf(root.remindDays)
                                    return idx >= 0 ? idx : 2
                                }
                                onActivated: {
                                    if (currentIndex >= 0 && currentIndex < remindDaysModel.count) {
                                        bridge.setActivityRemindDays(remindDaysModel.get(currentIndex).daysValue)
                                    }
                                }
                            }
                        }

                        HusCheckBox {
                            objectName: "excludeCommunityCheck"
                            text: "屏蔽社区征集/话题帖" + (root.communityHiddenCount > 0 ? ("（" + root.communityHiddenCount + "）") : "")
                            checked: root.excludeCommunity
                            onClicked: bridge.setActivityExcludeCommunity(checked)
                        }

                        HusCheckBox {
                            objectName: "excludeNoiseCheck"
                            text: "过滤礼包/兑换/视频帖" + (root.noiseHiddenCount > 0 ? ("（" + root.noiseHiddenCount + "）") : "")
                            checked: root.excludeNoise
                            onClicked: bridge.setActivityExcludeNoise(checked)
                        }

                        Item { Layout.fillWidth: true }

                        HusText {
                            visible: root.width >= 1060
                            text: "同公告多阶段已聚合；过滤项同步作用于弹窗与角标"
                            font.pixelSize: 11
                            color: Theme.textTertiary
                        }
                    }
                }

                // 第 2 行：紧急度筛选 + 分隔线 + 按游戏筛选（含数据源状态图标与 tooltip）
                Flow {
                    id: combinedFilterFlow
                    Layout.fillWidth: true
                    spacing: 6
                    visible: root.rawActivities.length > 0 || root.ignoredItems.length > 0 || root.availableGames.length > 0

                    FilterPill {
                        objectName: "urgencyPill_all"
                        label: "全部"
                        count: root.urgencySummary.total
                        active: root.urgencyFilter === "all"
                        onSelected: root.urgencyFilter = "all"
                    }
                    FilterPill {
                        objectName: "urgencyPill_urgent"
                        label: "24h"
                        count: root.urgencySummary.urgent
                        dotColor: Theme.danger
                        active: root.urgencyFilter === "urgent"
                        onSelected: root.urgencyFilter = "urgent"
                    }
                    FilterPill {
                        objectName: "urgencyPill_soon"
                        label: root.remindDays + " 天内"
                        count: root.urgencySummary.soon
                        dotColor: Theme.warning
                        active: root.urgencyFilter === "soon"
                        onSelected: root.urgencyFilter = "soon"
                    }
                    FilterPill {
                        objectName: "urgencyPill_normal"
                        label: "宽裕"
                        count: root.urgencySummary.normal
                        dotColor: Theme.success
                        active: root.urgencyFilter === "normal"
                        onSelected: root.urgencyFilter = "normal"
                    }
                    FilterPill {
                        objectName: "urgencyPill_ignored"
                        visible: root.summary.ignored > 0 || root.urgencyFilter === "ignored"
                        label: "已处理"
                        count: root.urgencySummary.ignored
                        dotColor: Theme.textTertiary
                        active: root.urgencyFilter === "ignored"
                        onSelected: root.urgencyFilter = "ignored"
                    }

                    Rectangle {
                        width: 1
                        height: 18
                        color: Theme.border
                        visible: root.gameFilterData.items.length > 1
                    }

                    Flow {
                        id: gameFilterFlow
                        objectName: "gameFilterFlow"
                        spacing: 6
                        visible: root.gameFilterData.items.length > 1

                        FilterPill {
                            objectName: "gameFilterPill_all"
                            label: "全部游戏"
                            count: root.gameFilterData.total
                            active: root.gameFilter === "all"
                            onSelected: root.toggleGameFilter("all")
                        }

                        Repeater {
                            model: root.gameFilterData.items

                            delegate: FilterPill {
                                id: gpItem
                                required property var modelData
                                readonly property var srcInfo: root.sourceStatusMap[modelData.name] || null
                                objectName: "gameFilterPill_" + modelData.name
                                sourceObjectName: "sourcePill_" + modelData.name
                                label: modelData.name
                                count: modelData.count
                                dimWhenZero: true
                                hasSourceStatus: srcInfo !== null
                                sourceOk: srcInfo ? !!srcInfo.ok : true
                                active: root.gameFilter === modelData.name
                                tooltipText: {
                                    var lines = []
                                    if (srcInfo) {
                                        lines.push(srcInfo.ok
                                            ? (modelData.name + "：抓取正常" + (srcInfo.fetchedAt ? "（" + srcInfo.fetchedAt.replace("T", " ") + "）" : ""))
                                            : (modelData.name + "：" + srcInfo.status))
                                    }
                                    lines.push(active ? "再次点击显示全部游戏" : "点击按该游戏筛选")
                                    return lines.join("\n")
                                }
                                onSelected: root.toggleGameFilter(modelData.name)
                            }
                        }
                    }

                    HusButton {
                        visible: root.hasActiveFilter
                        text: "重置"
                        type: HusButton.Type_Text
                        onClicked: root.resetFilters()
                    }
                }
            }
        }

        // ── 抓取中轻提示条 ──
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: 42
            radius: 10
            visible: bridge.activitiesRefreshing
            color: Theme.infoSoft
            border.color: Theme.infoSoftBorder
            border.width: 1

            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 14
                anchors.rightMargin: 14
                spacing: 10

                HusIconText {
                    iconSource: HusIcon.SyncOutlined
                    iconSize: 15
                    color: Theme.info
                }
                HusText {
                    Layout.fillWidth: true
                    text: "正在后台抓取各游戏公告（受米游社限速保护 1.75s/请求，智能跳过近期已成功源）…"
                    font.pixelSize: root.fsPx(12)
                    color: Theme.info
                    elide: Text.ElideRight
                }
            }
        }

        // ── 固定视口高度、左右独立滚动的主从分栏 ──
        RowLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: 12
            visible: root.filteredActivities.length > 0

            // 左栏：独立滚动 ListView
            Rectangle {
                Layout.preferredWidth: root.leftPaneWidth
                Layout.fillHeight: true
                radius: 12
                color: Theme.bgSurface
                border.color: Theme.border
                border.width: 1
                clip: true

                ColumnLayout {
                    anchors.fill: parent
                    spacing: 0

                    // 列表头
                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: 36
                        color: Theme.bgSubtle

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 12
                            anchors.rightMargin: 10
                            spacing: 8

                            HusText {
                                Layout.fillWidth: true
                                text: root.urgencyFilter === "ignored" ? "已处理 / 已忽略" : "进行中活动"
                                font.pixelSize: root.fsPx(12)
                                font.bold: true
                                color: Theme.textSecondary
                            }
                            HusText {
                                text: root.filteredActivities.length + " 项"
                                font.pixelSize: 11
                                color: Theme.textTertiary
                            }
                            HusButton {
                                visible: root.urgencyFilter === "ignored" && root.ignoredItems.length > 0
                                text: "全部恢复"
                                type: HusButton.Type_Text
                                onClicked: bridge.clearIgnoredActivities()
                            }
                        }
                    }

                    Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.hairline }

                    ListView {
                        id: activityListView
                        objectName: "activityListView"
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        clip: true
                        boundsBehavior: Flickable.StopAtBounds
                        spacing: 3
                        topMargin: 6
                        bottomMargin: 6
                        leftMargin: 6
                        rightMargin: 6
                        model: root.filteredActivities

                        ScrollBar.vertical: ScrollBar {
                            policy: ScrollBar.AsNeeded
                        }

                        delegate: Rectangle {
                            id: actListItem
                            required property var modelData
                            required property int index
                            readonly property bool isIgnored: !!modelData._ignoredCard
                            readonly property var rem: isIgnored ? { text: "已处理", level: 0 } : root.remainingLabel(modelData.end)
                            readonly property color accent: root.levelAccent(rem.level)
                            readonly property bool isSelected: actListItem.index === root.selectedActivityIndex
                            readonly property int stageCount: Number(modelData.stage_count || 1)

                            width: activityListView.width - 12
                            implicitHeight: rowItemCol.implicitHeight + 14
                            radius: 8
                            color: isSelected ? Theme.bgSelected : (itemHover.containsMouse ? Theme.bgHover : "transparent")
                            border.color: isSelected ? Theme.accentSoftBorder : "transparent"
                            border.width: 1

                            Rectangle {
                                anchors.left: parent.left
                                anchors.leftMargin: 3
                                anchors.top: parent.top
                                anchors.bottom: parent.bottom
                                anchors.topMargin: 9
                                anchors.bottomMargin: 9
                                width: 3
                                radius: 2
                                color: actListItem.accent
                            }

                            ColumnLayout {
                                id: rowItemCol
                                anchors.fill: parent
                                anchors.leftMargin: 12
                                anchors.rightMargin: 8
                                anchors.topMargin: 7
                                anchors.bottomMargin: 7
                                spacing: 4

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 6

                                    HusText {
                                        Layout.fillWidth: true
                                        text: root.activityTitle(actListItem.modelData)
                                        font.pixelSize: root.fsPx(12)
                                        font.bold: actListItem.isSelected
                                        color: actListItem.isSelected ? Theme.accentStrong : Theme.text
                                        elide: Text.ElideRight
                                    }

                                    StatusPill {
                                        text: actListItem.rem.text
                                        tone: root.levelTone(actListItem.rem.level)
                                        compact: true
                                        fontSize: 10
                                    }
                                }

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 6

                                    HusText {
                                        Layout.fillWidth: true
                                        text: (actListItem.modelData.game || "游戏")
                                              + (actListItem.modelData.is_community ? " · 社区" : "")
                                              + (actListItem.modelData.is_noise ? " · 宣发/礼包" : "")
                                              + (actListItem.modelData.end
                                                 ? (" · " + String(actListItem.modelData.end).slice(5)
                                                    + (actListItem.modelData.end_estimated ? "（预计）" : ""))
                                                 : "")
                                        font.pixelSize: 11
                                        color: Theme.textTertiary
                                        elide: Text.ElideRight
                                    }

                                    Rectangle {
                                        visible: actListItem.stageCount > 1
                                        implicitWidth: stBadgeTxt.implicitWidth + 8
                                        implicitHeight: 16
                                        radius: 4
                                        color: actListItem.isSelected ? "#d1fae5" : Theme.bgSubtle
                                        border.color: actListItem.isSelected ? Theme.accentSoftBorder : Theme.border
                                        border.width: 1

                                        HusText {
                                            id: stBadgeTxt
                                            anchors.centerIn: parent
                                            text: actListItem.stageCount + " 阶段"
                                            font.pixelSize: 10
                                            color: actListItem.isSelected ? Theme.accentStrong : Theme.textSecondary
                                        }
                                    }
                                }
                            }

                            MouseArea {
                                id: itemHover
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: root.selectedActivityIndex = actListItem.index
                            }
                        }
                    }

                    // 固定底栏：快速切换已处理列表
                    Rectangle {
                        visible: root.urgencyFilter !== "ignored" && root.ignoredItems.length > 0
                        Layout.fillWidth: true
                        implicitHeight: 36
                        color: ignLinkHover.containsMouse ? Theme.bgHover : Theme.bgSubtle

                        Rectangle {
                            anchors.top: parent.top
                            anchors.left: parent.left
                            anchors.right: parent.right
                            height: 1
                            color: Theme.hairline
                        }

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 12
                            anchors.rightMargin: 12

                            HusText {
                                Layout.fillWidth: true
                                text: "已处理 / 已忽略"
                                font.pixelSize: 12
                                color: Theme.textSecondary
                            }
                            HusText {
                                text: root.ignoredItems.length + " 项 ›"
                                font.pixelSize: 11
                                color: Theme.textTertiary
                            }
                        }

                        MouseArea {
                            id: ignLinkHover
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: root.urgencyFilter = "ignored"
                        }
                    }
                }
            }

            // 右栏：常驻视口、独立滚动的活动详情 + 阶段时间线
            Rectangle {
                id: activityDetailPanel
                objectName: "activityDetailPanel"
                Layout.fillWidth: true
                Layout.fillHeight: true
                radius: 12
                color: Theme.bgSurface
                border.color: Theme.border
                border.width: 1
                clip: true
                visible: root.selectedActivity !== null

                readonly property var act: root.selectedActivity || ({})
                readonly property var stg: root.activeStage || ({})
                readonly property bool isIgnored: !!act._ignoredCard || !!stg.is_ignored
                readonly property bool multiStage: root.selectedStages.length > 1
                readonly property string effEnd: stg.end || act.end || ""
                readonly property string effStart: stg.start || act.start || ""
                readonly property string effKey: stg.key || act.key || ""
                readonly property string effContext: stg.context || act.context || ""
                // 终末地「版本更新维护前」在没有官方日期时按历次更新均值估算（43 天）
                readonly property bool effEstimated: stg.end_estimated !== undefined
                                                     ? !!stg.end_estimated : !!act.end_estimated
                readonly property var rem: isIgnored ? { text: "已处理", level: 0 } : root.remainingLabel(effEnd)

                ScrollView {
                    anchors.fill: parent
                    clip: true
                    contentWidth: availableWidth

                    ColumnLayout {
                        width: parent.width
                        spacing: 14
                        anchors.left: undefined
                        anchors.right: undefined

                        Item { Layout.preferredHeight: 4 }

                        // 详情头部 + 操作栏
                        ColumnLayout {
                            Layout.fillWidth: true
                            Layout.leftMargin: 20
                            Layout.rightMargin: 20
                            spacing: 12

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 12

                                Rectangle {
                                    Layout.preferredWidth: 42
                                    Layout.preferredHeight: 42
                                    Layout.alignment: Qt.AlignTop
                                    radius: 10
                                    color: activityDetailPanel.rem.level === 3 ? Theme.dangerSoft
                                         : (activityDetailPanel.rem.level === 2 ? Theme.warningSoft : Theme.bgSelected)
                                    border.color: activityDetailPanel.rem.level === 3 ? Theme.dangerSoftBorder
                                                : (activityDetailPanel.rem.level === 2 ? Theme.warningSoftBorder : Theme.accentSoftBorder)
                                    border.width: 1

                                    HusIconText {
                                        anchors.centerIn: parent
                                        iconSource: HusIcon.FlagOutlined
                                        iconSize: 19
                                        color: activityDetailPanel.rem.level === 3 ? Theme.danger
                                             : (activityDetailPanel.rem.level === 2 ? Theme.warning : Theme.accentStrong)
                                    }
                                }

                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 6

                                    HusText {
                                        Layout.fillWidth: true
                                        text: root.activityTitle(activityDetailPanel.act)
                                        font.pixelSize: root.fsPx(17)
                                        font.bold: true
                                        color: Theme.text
                                        wrapMode: Text.Wrap
                                    }

                                    Flow {
                                        Layout.fillWidth: true
                                        spacing: 6

                                        StatusPill {
                                            text: activityDetailPanel.act.game || "游戏"
                                            tone: "info"
                                        }
                                        StatusPill {
                                            visible: !!(activityDetailPanel.stg.stage_label)
                                            text: String(activityDetailPanel.stg.stage_label || "")
                                            tone: "accent"
                                        }
                                        StatusPill {
                                            visible: !activityDetailPanel.isIgnored && !!activityDetailPanel.effEnd
                                            text: "截止 " + String(activityDetailPanel.effEnd).slice(5)
                                                  + (activityDetailPanel.effEstimated ? "（预计）" : "")
                                            tone: root.levelTone(activityDetailPanel.rem.level)
                                            showDot: true
                                        }
                                        StatusPill {
                                            text: activityDetailPanel.rem.text
                                            tone: root.levelTone(activityDetailPanel.rem.level)
                                        }
                                        StatusPill {
                                            visible: !!activityDetailPanel.act.is_community
                                            text: "社区帖"
                                            tone: "muted"
                                        }
                                        StatusPill {
                                            visible: !!activityDetailPanel.act.is_noise
                                            text: "宣发/礼包"
                                            tone: "muted"
                                        }
                                    }
                                }
                            }

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8

                                HusButton {
                                    visible: !activityDetailPanel.isIgnored && !!activityDetailPanel.effKey
                                    text: activityDetailPanel.multiStage ? "标为已处理（当前阶段）" : "标为已处理"
                                    type: HusButton.Type_Primary
                                    onClicked: bridge.ignoreActivity(activityDetailPanel.effKey)
                                }
                                HusButton {
                                    visible: activityDetailPanel.multiStage && !activityDetailPanel.act._ignoredCard
                                    text: "忽略整篇（" + root.selectedStages.length + " 阶段）"
                                    type: HusButton.Type_Outlined
                                    onClicked: {
                                        var keys = []
                                        for (var i = 0; i < root.selectedStages.length; i++) {
                                            if (root.selectedStages[i].key && !root.selectedStages[i].is_ignored) {
                                                keys.push(root.selectedStages[i].key)
                                            }
                                        }
                                        bridge.ignoreActivityGroup(JSON.stringify(keys))
                                    }
                                }
                                HusButton {
                                    visible: activityDetailPanel.isIgnored && !!activityDetailPanel.effKey
                                    text: "恢复提醒"
                                    type: HusButton.Type_Primary
                                    onClicked: bridge.unignoreActivity(activityDetailPanel.effKey)
                                }
                                HusButton {
                                    visible: !!(activityDetailPanel.act.url)
                                    text: "打开官方公告"
                                    type: HusButton.Type_Outlined
                                    onClicked: bridge.openActivityUrl(activityDetailPanel.act.url)
                                }
                                Item { Layout.fillWidth: true }
                                HusButton {
                                    visible: !!(activityDetailPanel.act.game) && root.gameFilter !== activityDetailPanel.act.game
                                    text: "筛选该游戏"
                                    type: HusButton.Type_Text
                                    onClicked: root.toggleGameFilter(activityDetailPanel.act.game)
                                }
                            }
                        }

                        // 关键时间与来源速览条（只放当前条目事实，不堆静态说明书）
                        Rectangle {
                            Layout.fillWidth: true
                            Layout.leftMargin: 20
                            Layout.rightMargin: 20
                            implicitHeight: metaGrid.implicitHeight + 20
                            radius: 10
                            color: Theme.bgSubtle
                            border.color: Theme.hairline
                            border.width: 1

                            GridLayout {
                                id: metaGrid
                                anchors.fill: parent
                                anchors.margins: 10
                                anchors.leftMargin: 14
                                anchors.rightMargin: 14
                                columns: root.width >= 1060 ? 4 : 2
                                columnSpacing: 16
                                rowSpacing: 8

                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 2
                                    HusText { text: "开始时间"; font.pixelSize: 11; color: Theme.textTertiary }
                                    HusText {
                                        Layout.fillWidth: true
                                        text: activityDetailPanel.effStart || "详见公告正文"
                                        font.pixelSize: root.fsPx(12)
                                        font.bold: true
                                        color: Theme.text
                                        elide: Text.ElideRight
                                    }
                                }
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 2
                                    HusText {
                                        text: activityDetailPanel.effEstimated ? "截止时间（预计）" : "截止时间"
                                        font.pixelSize: 11
                                        color: Theme.textTertiary
                                    }
                                    HusText {
                                        Layout.fillWidth: true
                                        text: activityDetailPanel.effEnd || "未知"
                                        font.pixelSize: root.fsPx(12)
                                        font.bold: true
                                        color: activityDetailPanel.rem.level === 3 ? Theme.danger : Theme.text
                                        elide: Text.ElideRight
                                    }
                                    HusText {
                                        visible: activityDetailPanel.effEstimated
                                        Layout.fillWidth: true
                                        text: "版本更新维护前（预计）"
                                        font.pixelSize: 10
                                        color: Theme.textTertiary
                                        elide: Text.ElideRight
                                    }
                                }
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 2
                                    HusText { text: "当前倒计时"; font.pixelSize: 11; color: Theme.textTertiary }
                                    HusText {
                                        Layout.fillWidth: true
                                        text: activityDetailPanel.rem.text
                                        font.pixelSize: root.fsPx(12)
                                        font.bold: true
                                        color: root.levelAccent(activityDetailPanel.rem.level)
                                        elide: Text.ElideRight
                                    }
                                }
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 2
                                    HusText { text: "公告来源"; font.pixelSize: 11; color: Theme.textTertiary }
                                    HusText {
                                        Layout.fillWidth: true
                                        text: root.friendlySource(activityDetailPanel.act)
                                        font.pixelSize: root.fsPx(12)
                                        font.bold: true
                                        color: Theme.text
                                        elide: Text.ElideRight
                                    }
                                }
                            }
                        }

                        // 多阶段时间线 / 子阶段切换（仅当同公告包含 ≥2 个时间段时显示）
                        ColumnLayout {
                            id: stageTimelineSection
                            objectName: "activityStageTimeline"
                            visible: activityDetailPanel.multiStage
                            Layout.fillWidth: true
                            Layout.leftMargin: 20
                            Layout.rightMargin: 20
                            spacing: 8

                            RowLayout {
                                Layout.fillWidth: true
                                HusText {
                                    text: "公告阶段时间线（共 " + root.selectedStages.length + " 段，点击切换查看）"
                                    font.pixelSize: root.fsPx(13)
                                    font.bold: true
                                    color: Theme.text
                                }
                                Item { Layout.fillWidth: true }
                            }

                            Repeater {
                                model: root.selectedStages

                                delegate: Rectangle {
                                    id: stageCard
                                    required property var modelData
                                    required property int index
                                    readonly property bool selected: stageCard.index === root.selectedStageIndex
                                    readonly property bool stageIgnored: !!modelData.is_ignored
                                    readonly property var stRem: stageIgnored ? { text: "已处理", level: 0 } : root.remainingLabel(modelData.end)

                                    Layout.fillWidth: true
                                    implicitHeight: stageRow.implicitHeight + 16
                                    radius: 9
                                    opacity: stageIgnored && !selected ? 0.65 : 1.0
                                    color: selected ? Theme.bgSelected : (stageHover.containsMouse ? Theme.bgHover : Theme.bgSubtle)
                                    border.color: selected ? Theme.accent : Theme.hairline
                                    border.width: selected ? 1.5 : 1

                                    RowLayout {
                                        id: stageRow
                                        anchors.fill: parent
                                        anchors.leftMargin: 12
                                        anchors.rightMargin: 12
                                        spacing: 10

                                        // 时间线圆点与序号
                                        Rectangle {
                                            Layout.preferredWidth: 22
                                            Layout.preferredHeight: 22
                                            radius: 11
                                            color: stageCard.selected ? Theme.accent : root.levelAccent(stageCard.stRem.level)
                                            opacity: stageCard.stageIgnored ? 0.45 : 1.0

                                            HusText {
                                                anchors.centerIn: parent
                                                text: String(stageCard.index + 1)
                                                font.pixelSize: 10
                                                font.bold: true
                                                color: "#ffffff"
                                            }
                                        }

                                        ColumnLayout {
                                            Layout.fillWidth: true
                                            spacing: 2

                                            HusText {
                                                Layout.fillWidth: true
                                                text: modelData.stage_label || ("阶段 " + (stageCard.index + 1))
                                                font.pixelSize: root.fsPx(12)
                                                font.bold: true
                                                color: stageCard.selected ? Theme.accentStrong : Theme.text
                                                elide: Text.ElideRight
                                            }
                                            HusText {
                                                Layout.fillWidth: true
                                                text: (modelData.start ? (modelData.start + " ~ ") : "版本更新后 ~ ")
                                                      + (modelData.end || "未知")
                                                      + (modelData.end_estimated ? "（预计）" : "")
                                                font.pixelSize: 11
                                                color: Theme.textSecondary
                                                elide: Text.ElideRight
                                            }
                                        }

                                        StatusPill {
                                            text: stageCard.stRem.text
                                            tone: root.levelTone(stageCard.stRem.level)
                                            compact: true
                                            fontSize: 10
                                        }
                                    }

                                    MouseArea {
                                        id: stageHover
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: root.selectedStageIndex = stageCard.index
                                    }
                                }
                            }
                        }

                        // 公告摘录卡（放大版，可换行阅读，可随阶段切换）
                        Rectangle {
                            Layout.fillWidth: true
                            Layout.leftMargin: 20
                            Layout.rightMargin: 20
                            visible: !!(activityDetailPanel.effContext)
                            implicitHeight: excerptCol.implicitHeight + 28
                            radius: 10
                            color: Theme.infoSoft
                            border.color: Theme.infoSoftBorder
                            border.width: 1

                            ColumnLayout {
                                id: excerptCol
                                anchors.fill: parent
                                anchors.margins: 14
                                spacing: 8

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 6
                                    HusIconText {
                                        iconSource: HusIcon.FileTextOutlined
                                        iconSize: 14
                                        color: Theme.info
                                    }
                                    HusText {
                                        text: activityDetailPanel.multiStage && activityDetailPanel.stg.stage_label
                                              ? ("公告摘录 · " + activityDetailPanel.stg.stage_label)
                                              : "公告摘录"
                                        font.pixelSize: root.fsPx(13)
                                        font.bold: true
                                        color: Theme.info
                                    }
                                }

                                TextEdit {
                                    Layout.fillWidth: true
                                    text: activityDetailPanel.effContext
                                    readOnly: true
                                    selectByMouse: true
                                    wrapMode: Text.Wrap
                                    font.pixelSize: root.fsPx(13)
                                    color: Theme.text
                                    selectionColor: "#bbf7d0"
                                }
                            }
                        }

                        // 底部轻提示
                        HusText {
                            Layout.fillWidth: true
                            Layout.leftMargin: 20
                            Layout.rightMargin: 20
                            Layout.bottomMargin: 18
                            text: "提醒规则：截止前 " + root.remindDays + " 天内提示（24h 内升级紧急）；已处理条目会从角标和启动弹窗中移除，过期 3 天后自动清理。"
                            font.pixelSize: 11
                            color: Theme.textTertiary
                            wrapMode: Text.Wrap
                        }
                    }
                }
            }
        }

        // ── 空态 / 筛选空态 ──
        Rectangle {
            Layout.fillWidth: true
            Layout.fillHeight: true
            radius: 12
            color: Theme.bgSurface
            border.color: Theme.border
            border.width: 1
            visible: root.filteredActivities.length === 0 && !bridge.activitiesRefreshing

            ColumnLayout {
                anchors.centerIn: parent
                width: Math.min(460, parent.width - 48)
                spacing: 10

                HusEmpty {
                    Layout.alignment: Qt.AlignHCenter
                    description: {
                        if (root.rawActivities.length === 0 && root.ignoredItems.length === 0) {
                            return "暂无进行中的活动数据"
                        }
                        var q = root.searchQuery.trim()
                        if (root.gameFilter !== "all" && q !== "") {
                            return "「" + root.gameFilter + "」中没有匹配「" + q + "」的活动"
                        }
                        if (root.gameFilter !== "all") {
                            return "「" + root.gameFilter + "」在当前筛选条件下没有活动"
                        }
                        if (q !== "") {
                            return "没有匹配「" + q + "」的活动"
                        }
                        return "当前筛选条件下没有活动"
                    }
                }
                HusText {
                    visible: root.rawActivities.length === 0 && root.ignoredItems.length === 0
                    text: "点击右上角「立即抓取」拉取官方公告；米游社限速保护下需 2~4 分钟。"
                    font.pixelSize: root.fsPx(12)
                    color: Theme.textTertiary
                    wrapMode: Text.Wrap
                    horizontalAlignment: Text.AlignHCenter
                    Layout.fillWidth: true
                }
                HusButton {
                    visible: (root.rawActivities.length > 0 || root.ignoredItems.length > 0) && root.hasActiveFilter
                    Layout.alignment: Qt.AlignHCenter
                    text: "显示全部活动"
                    type: HusButton.Type_Outlined
                    onClicked: root.resetFilters()
                }
            }
        }
    }
}
