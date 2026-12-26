import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import HuskarUI.Basic
import "../components"

// 活动提醒页：展示各游戏官方公告里进行中/未来的活动与截止倒计时。
// 数据由 bridge.loadGameActivities() 回灌缓存 + refreshGameActivities() 后台智能补抓
// （跳过近期已成功源，米游社限速 1.75s/请求），刷新按钮按 activitiesRefreshing 防重入。
Item {
    id: root
    objectName: "activitiesRoot"
    readonly property real fs: Application.window ? Application.window.fontScale : 1
    function fsPx(base) { return Math.max(11, Math.round(base * root.fs)) }

    property var doc: ({})
    property bool loaded: false
    // 筛选：all / urgent / soon / normal / ignored；按游戏与关键词正交叠加
    property string urgencyFilter: "all"
    property string gameFilter: "all"
    property string searchQuery: ""
    property int selectedActivityIndex: 0

    readonly property var selectedActivity: {
        var list = root.filteredActivities
        if (!list || list.length === 0) return null
        var idx = Math.max(0, Math.min(root.selectedActivityIndex, list.length - 1))
        return list[idx]
    }

    onFilteredActivitiesChanged: {
        if (root.selectedActivityIndex >= root.filteredActivities.length) {
            root.selectedActivityIndex = Math.max(0, root.filteredActivities.length - 1)
        }
    }

    readonly property var knownGameOrder: ["原神", "崩坏：星穹铁道", "绝区零", "无限暖暖", "终末地", "异环", "鸣潮"]
    readonly property bool hasActiveFilter: root.urgencyFilter !== "all"
                                         || root.gameFilter !== "all"
                                         || root.searchQuery.trim() !== ""

    readonly property var reminderConfig: root.doc.reminder_config || ({})
    readonly property int remindDays: Math.max(1, Number(reminderConfig.remind_days || 3))
    readonly property bool excludeCommunity: !!reminderConfig.exclude_community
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

    readonly property var allActivities: {
        var list = root.rawActivities
        var out = []
        for (var i = 0; i < list.length; i++) {
            var a = list[i]
            if (a.is_ignored) continue
            if (root.excludeCommunity && a.is_community) continue
            out.push(a)
        }
        return out
    }

    // 跨年安全解析 "2026-12-14 03:59"（后端保证 ISO 风格，补 T 走 JS Date）
    function parseEnd(s) {
        try { return new Date(String(s).replace(" ", "T") + ":00") } catch (e) { return null }
    }

    // 剩余天数文案：截至今日 24h 内用小时/天级紧急文案（临近阈值跟随 remindDays）
    function remainingLabel(endStr) {
        var end = parseEnd(endStr)
        if (!end || isNaN(end.getTime())) return { text: "?", level: 0 }
        var diffMs = end.getTime() - Date.now()
        if (diffMs <= 0) return { text: "已截止", level: 0 }
        var hours = diffMs / 3600000
        if (hours <= 24) return { text: hours < 1 ? "1 小时内截止" : Math.round(hours) + " 小时后截止", level: 3 }
        var days = Math.ceil(hours / 24)
        if (days <= root.remindDays) return { text: days + " 天后截止", level: 2 }
        return { text: "剩 " + days + " 天", level: 1 }
    }

    function tagState(level) {
        // HusTag 只有 5 个枚举（无 State_Info）：紧急红 Error、临近橙 Warning、宽裕绿 Success
        if (level === 3) return HusTag.State_Error
        if (level === 2) return HusTag.State_Warning
        if (level === 0) return HusTag.State_Default
        return HusTag.State_Success
    }

    function levelAccent(level) {
        if (level === 3) return Theme.danger
        if (level === 2) return Theme.warning
        if (level === 0) return Theme.textTertiary
        return Theme.accent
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
        return ""
    }

    function matchesSearch(item, rawQuery) {
        var q = String(rawQuery || "").trim().toLowerCase()
        if (!q) return true
        var game = String(item.game || "")
        var haystack = (
            game + "\n" +
            gameSearchAliases(game) + "\n" +
            String(item.title || "") + "\n" +
            String(item.context || "")
        ).toLowerCase()
        return haystack.indexOf(q) >= 0
    }

    function matchesUrgency(item, filterKey) {
        if (filterKey === "all") return true
        var lv = root.remainingLabel(item.end).level
        if (filterKey === "urgent") return lv === 3
        if (filterKey === "soon") return lv === 2
        if (filterKey === "normal") return lv === 1
        return true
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
                context: item.ignored_at ? ("已于 " + item.ignored_at.replace("T", " ") + " 忽略") : "",
                is_community: false,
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

    // 分面统计：紧急度胶囊按「当前游戏 + 关键词」计数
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

    // 分面统计：游戏胶囊按「当前紧急度 + 关键词」计数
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

    readonly property var sourceList: {
        var s = root.doc.sources || {}
        var tMap = root.doc.game_fetched_at || {}
        var fallback = root.doc.fetched_at || ""
        var ordered = []
        var seen = {}
        for (var idx = 0; idx < root.knownGameOrder.length; idx++) {
            var kg = root.knownGameOrder[idx]
            if (s[kg] !== undefined) {
                ordered.push(kg)
                seen[kg] = true
            }
        }
        for (var k in s) {
            if (!seen[k]) ordered.push(k)
        }
        var out = []
        for (var i = 0; i < ordered.length; i++) {
            var name = ordered[i]
            var st = String(s[name])
            var ts = tMap[name] || (st === "ok" ? fallback : "")
            out.push({ name: name, status: st, fetchedAt: String(ts || "") })
        }
        return out
    }

    readonly property string cooldownUntilLabel: {
        var raw = String(root.doc.miyousho_cooldown_until || "")
        if (!raw) return ""
        var dt = new Date(raw)
        if (isNaN(dt.getTime()) || dt.getTime() <= Date.now()) return ""
        var hhmm = raw.length >= 16 ? raw.slice(11, 16) : raw
        return "米游社冷却至 " + hhmm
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

    readonly property int cols: root.width >= 1040 ? 2 : 1

    component FilterPill: Rectangle {
        id: fp
        property string label: ""
        property int count: 0
        property color dotColor: "transparent"
        property bool active: false
        property bool dimWhenZero: false
        signal selected()

        implicitWidth: fpRow.implicitWidth + 20
        implicitHeight: 28
        radius: 14
        opacity: (fp.dimWhenZero && fp.count === 0 && !fp.active) ? 0.65 : 1.0
        color: active ? Theme.bgSelected : (fpArea.containsMouse ? Theme.bgHover : Theme.bgSurface)
        border.color: active ? Theme.accent : (fpArea.containsMouse ? Theme.borderStrong : Theme.border)
        border.width: 1

        Row {
            id: fpRow
            anchors.centerIn: parent
            spacing: 6

            Rectangle {
                visible: fp.dotColor !== "transparent" && fp.count > 0
                width: 6
                height: 6
                radius: 3
                anchors.verticalCenter: parent.verticalCenter
                color: fp.dotColor
            }
            HusText {
                anchors.verticalCenter: parent.verticalCenter
                text: fp.label
                font.pixelSize: root.fsPx(12)
                font.bold: fp.active
                color: fp.active ? Theme.accentStrong : Theme.text
            }
            Rectangle {
                anchors.verticalCenter: parent.verticalCenter
                implicitWidth: Math.max(18, cntText.implicitWidth + 10)
                implicitHeight: 18
                radius: 9
                color: fp.active ? "#d1fae5" : Theme.bgSubtle

                HusText {
                    id: cntText
                    anchors.centerIn: parent
                    text: String(fp.count)
                    font.pixelSize: Math.max(10, root.fsPx(10))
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

    ScrollView {
        anchors.fill: parent
        clip: true
        contentWidth: availableWidth

        ColumnLayout {
            width: parent.width
            spacing: 14

            // ── 顶部：标题 + 说明 + 刷新 + 来源状态 + 提醒规则 ──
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
                                iconSource: HusIcon.BellOutlined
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
                                    text: "活动提醒"
                                    font.pixelSize: root.fsPx(20)
                                    font.bold: true
                                    color: Theme.text
                                }
                                HusTag {
                                    visible: root.summary.urgent > 0
                                    text: root.summary.urgent + " 项紧急"
                                    tagState: HusTag.State_Error
                                }
                                HusTag {
                                    visible: root.summary.soon > 0
                                    text: root.summary.soon + " 项临近"
                                    tagState: HusTag.State_Warning
                                }
                            }
                            HusText {
                                text: "自动抓取米游社（原神/星铁/绝区零）、无限暖暖、终末地、异环、鸣潮官方公告中的活动截止时间，临期活动启动即强提醒。"
                                font.pixelSize: root.fsPx(12)
                                color: Theme.textSecondary
                                wrapMode: Text.Wrap
                                Layout.fillWidth: true
                            }
                        }

                        HusText {
                            visible: !bridge.activitiesRefreshing && root.cooldownUntilLabel !== ""
                            text: root.cooldownUntilLabel
                            font.pixelSize: root.fsPx(11)
                            color: Theme.warning
                        }

                        HusText {
                            visible: !bridge.activitiesRefreshing
                            text: {
                                var f = root.doc.fetched_at || ""
                                if (!f) return root.sourceList.length > 0 ? "尚未抓取" : ""
                                return "更新于 " + f.replace("T", " ")
                            }
                            font.pixelSize: root.fsPx(11)
                            color: Theme.textTertiary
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

                    // 摘要 KPI 条
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10
                        visible: root.allActivities.length > 0 || root.rawActivities.length > 0

                        Repeater {
                            model: [
                                { label: "进行中", value: root.summary.total, accent: Theme.accent },
                                { label: "24 小时内截止", value: root.summary.urgent, accent: Theme.danger },
                                { label: root.remindDays + " 天内截止", value: root.summary.soon, accent: Theme.warning },
                                { label: "时间宽裕", value: root.summary.normal, accent: Theme.success }
                            ]

                            delegate: Rectangle {
                                required property var modelData
                                Layout.fillWidth: true
                                Layout.preferredHeight: 54
                                radius: 10
                                color: Theme.bgSubtle
                                border.color: Theme.hairline
                                border.width: 1

                                RowLayout {
                                    anchors.fill: parent
                                    anchors.leftMargin: 12
                                    anchors.rightMargin: 12
                                    spacing: 10

                                    Rectangle {
                                        width: 3
                                        height: 26
                                        radius: 2
                                        color: modelData.accent
                                    }
                                    HusText {
                                        text: modelData.label
                                        font.pixelSize: root.fsPx(12)
                                        color: Theme.textSecondary
                                        Layout.fillWidth: true
                                        elide: Text.ElideRight
                                    }
                                    HusText {
                                        text: String(modelData.value)
                                        font.pixelSize: root.fsPx(18)
                                        font.bold: true
                                        color: modelData.value > 0 && modelData.accent === Theme.danger
                                               ? Theme.danger
                                               : (modelData.value > 0 && modelData.accent === Theme.warning
                                                  ? Theme.warning : Theme.text)
                                    }
                                }
                            }
                        }
                    }

                    // 来源抓取状态胶囊（用矢量图标替代 ✓/✗ 防缺字）
                    Rectangle {
                        Layout.fillWidth: true
                        Layout.preferredHeight: sourceFlow.implicitHeight + 14
                        radius: 8
                        color: Theme.bgSubtle
                        border.color: Theme.hairline
                        border.width: 1
                        visible: root.sourceList.length > 0

                        Flow {
                            id: sourceFlow
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.verticalCenter: parent.verticalCenter
                            anchors.leftMargin: 10
                            anchors.rightMargin: 10
                            spacing: 6

                            HusText {
                                text: "数据源"
                                font.pixelSize: root.fsPx(11)
                                font.bold: true
                                color: Theme.textSecondary
                                height: 22
                                verticalAlignment: Text.AlignVCenter
                            }

                            Repeater {
                                model: root.sourceList

                                delegate: Rectangle {
                                    id: srcPill
                                    required property var modelData
                                    objectName: "sourcePill_" + modelData.name
                                    readonly property bool ok: modelData.status === "ok"
                                    readonly property bool selected: root.gameFilter === modelData.name
                                    width: srcRow.implicitWidth + 14
                                    height: 22
                                    radius: 11
                                    color: selected
                                           ? (ok ? "#d1fae5" : "#fee2e2")
                                           : (ok ? Theme.successSoft : Theme.dangerSoft)
                                    border.color: selected
                                                  ? (ok ? Theme.accent : Theme.danger)
                                                  : (srcHover.containsMouse
                                                     ? (ok ? Theme.accent : Theme.danger)
                                                     : (ok ? "#bbf7d0" : "#fecaca"))
                                    border.width: selected ? 1.5 : 1

                                    MouseArea {
                                        id: srcHover
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: root.toggleGameFilter(srcPill.modelData.name)
                                    }
                                    ToolTip.visible: srcHover.containsMouse
                                    ToolTip.delay: 300
                                    ToolTip.text: (srcPill.ok
                                        ? (srcPill.modelData.name + "：成功" + (srcPill.modelData.fetchedAt ? "（" + srcPill.modelData.fetchedAt.replace("T", " ") + "）" : ""))
                                        : (srcPill.modelData.name + "：" + srcPill.modelData.status))
                                        + "\n" + (srcPill.selected ? "已按该游戏筛选，再次点击查看全部" : "点击按该游戏筛选活动")

                                    Row {
                                        id: srcRow
                                        anchors.centerIn: parent
                                        spacing: 4
                                        HusIconText {
                                            anchors.verticalCenter: parent.verticalCenter
                                            iconSource: ok ? HusIcon.CheckCircleOutlined : HusIcon.CloseCircleOutlined
                                            iconSize: 11
                                            color: ok ? Theme.success : Theme.danger
                                        }
                                        HusText {
                                            anchors.verticalCenter: parent.verticalCenter
                                            text: modelData.name
                                            font.pixelSize: root.fsPx(11)
                                            font.bold: srcPill.selected
                                            color: ok ? Theme.accentStrong : Theme.danger
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // ── 强提醒设置栏（天数阈值 + 社区征集过滤）──
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 14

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
                                Layout.preferredWidth: 108
                                Layout.preferredHeight: 30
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
                            text: "屏蔽社区征集/话题帖（【有奖活动】等）"
                            checked: root.excludeCommunity
                            onClicked: bridge.setActivityExcludeCommunity(checked)
                        }

                        HusText {
                            visible: root.communityHiddenCount > 0
                            text: "已隐藏 " + root.communityHiddenCount + " 条社区帖"
                            font.pixelSize: root.fsPx(11)
                            color: Theme.textTertiary
                        }

                        Item { Layout.fillWidth: true }
                    }
                }
            }

            // ── 紧急度 + 按游戏筛选 + 关键词搜索栏 ──
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 8
                visible: root.rawActivities.length > 0 || root.ignoredItems.length > 0

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8

                    Flow {
                        Layout.fillWidth: true
                        spacing: 8

                        FilterPill {
                            objectName: "urgencyPill_all"
                            label: "全部"
                            count: root.urgencySummary.total
                            active: root.urgencyFilter === "all"
                            onSelected: root.urgencyFilter = "all"
                        }
                        FilterPill {
                            objectName: "urgencyPill_urgent"
                            label: "24h 内截止"
                            count: root.urgencySummary.urgent
                            dotColor: Theme.danger
                            active: root.urgencyFilter === "urgent"
                            onSelected: root.urgencyFilter = "urgent"
                        }
                        FilterPill {
                            objectName: "urgencyPill_soon"
                            label: root.remindDays + " 天内截止"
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
                            label: "已忽略"
                            count: root.urgencySummary.ignored
                            dotColor: Theme.textTertiary
                            active: root.urgencyFilter === "ignored"
                            onSelected: root.urgencyFilter = "ignored"
                        }
                    }

                    HusInput {
                        id: searchInput
                        objectName: "activitySearchInput"
                        focus: false
                        Layout.preferredWidth: Math.min(250, Math.max(160, Math.round(root.width * 0.24)))
                        Layout.preferredHeight: 30
                        iconSource: HusIcon.SearchOutlined
                        clearEnabled: true
                        placeholderText: "按游戏或活动关键词查找"
                        font.pixelSize: root.fsPx(12)
                        onTextChanged: root.searchQuery = text
                    }

                    HusButton {
                        visible: root.urgencyFilter === "ignored" && root.ignoredItems.length > 0
                        text: "全部恢复"
                        type: HusButton.Type_Outlined
                        onClicked: bridge.clearIgnoredActivities()
                    }
                }

                Flow {
                    id: gameFilterFlow
                    objectName: "gameFilterFlow"
                    Layout.fillWidth: true
                    spacing: 7
                    visible: root.gameFilterData.items.length > 1

                    HusText {
                        text: "按游戏"
                        font.pixelSize: root.fsPx(12)
                        font.bold: true
                        color: Theme.textSecondary
                        height: 28
                        verticalAlignment: Text.AlignVCenter
                    }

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
                            required property var modelData
                            objectName: "gameFilterPill_" + modelData.name
                            label: modelData.name
                            count: modelData.count
                            dimWhenZero: true
                            active: root.gameFilter === modelData.name
                            onSelected: root.toggleGameFilter(modelData.name)
                        }
                    }
                }
            }

            // ── 抓取中占位 ──
            HusCard {
                Layout.fillWidth: true
                visible: bridge.activitiesRefreshing
                padding: 20

                contentItem: RowLayout {
                    spacing: 12
                    Rectangle {
                        Layout.preferredWidth: 34
                        Layout.preferredHeight: 34
                        radius: 9
                        color: Theme.infoSoft
                        border.color: "#bfdbfe"
                        border.width: 1

                        HusIconText {
                            anchors.centerIn: parent
                            iconSource: HusIcon.SyncOutlined
                            iconSize: 16
                            color: Theme.info
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        HusText {
                            text: "正在抓取各游戏公告…"
                            font.pixelSize: root.fsPx(14)
                            font.bold: true
                            color: Theme.text
                        }
                        HusText {
                            text: "受米游社限速保护（1.75s/请求，智能跳过近期已成功源），完成或失败后会以通知提示。"
                            font.pixelSize: root.fsPx(12)
                            color: Theme.textSecondary
                            wrapMode: Text.Wrap
                            Layout.fillWidth: true
                        }
                    }
                }
            }

            // ── 活动 Master-Detail 主从分栏（借鉴图 3：左侧分组列表 + 右侧详情/须知面板）──
            GridLayout {
                Layout.fillWidth: true
                columns: root.width >= 920 ? 2 : 1
                columnSpacing: 14
                rowSpacing: 14
                visible: root.filteredActivities.length > 0

                // 左栏：紧凑活动列表 + 可折叠「已处理 / 已忽略」
                Rectangle {
                    Layout.preferredWidth: root.width >= 920 ? 340 : -1
                    Layout.fillWidth: root.width < 920
                    Layout.alignment: Qt.AlignTop
                    implicitHeight: listCol.implicitHeight + 16
                    radius: 12
                    color: Theme.bgSurface
                    border.color: Theme.border
                    border.width: 1

                    ColumnLayout {
                        id: listCol
                        anchors.fill: parent
                        anchors.margins: 8
                        spacing: 4

                        RowLayout {
                            Layout.fillWidth: true
                            Layout.leftMargin: 6
                            Layout.rightMargin: 6
                            Layout.bottomMargin: 2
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
                        }

                        Repeater {
                            model: root.filteredActivities

                            delegate: Rectangle {
                                id: actListItem
                                required property var modelData
                                required property int index
                                readonly property bool isIgnored: !!modelData._ignoredCard
                                readonly property var rem: isIgnored ? { text: "已忽略", level: 0 } : root.remainingLabel(modelData.end)
                                readonly property color accent: root.levelAccent(rem.level)
                                readonly property bool isSelected: actListItem.index === root.selectedActivityIndex

                                Layout.fillWidth: true
                                implicitHeight: rowItemCol.implicitHeight + 16
                                radius: 9
                                color: isSelected ? Theme.bgSelected : (itemHover.containsMouse ? Theme.bgHover : "transparent")
                                border.color: isSelected ? Theme.accentSoftBorder : "transparent"
                                border.width: 1

                                Rectangle {
                                    anchors.left: parent.left
                                    anchors.leftMargin: 3
                                    anchors.top: parent.top
                                    anchors.bottom: parent.bottom
                                    anchors.topMargin: 10
                                    anchors.bottomMargin: 10
                                    width: 3
                                    radius: 2
                                    color: actListItem.accent
                                }

                                ColumnLayout {
                                    id: rowItemCol
                                    anchors.fill: parent
                                    anchors.leftMargin: 13
                                    anchors.rightMargin: 10
                                    anchors.topMargin: 8
                                    anchors.bottomMargin: 8
                                    spacing: 4

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6
                                        HusText {
                                            Layout.fillWidth: true
                                            text: actListItem.modelData.title || ""
                                            font.pixelSize: root.fsPx(12)
                                            font.bold: actListItem.isSelected
                                            color: actListItem.isSelected ? Theme.accentStrong : Theme.text
                                            elide: Text.ElideRight
                                        }
                                        StatusPill {
                                            text: actListItem.rem.text
                                            tone: actListItem.rem.level === 3 ? "danger"
                                                  : (actListItem.rem.level === 2 ? "warning"
                                                  : (actListItem.rem.level === 1 ? "success" : "muted"))
                                            compact: true
                                            fontSize: 10
                                        }
                                    }
                                    HusText {
                                        Layout.fillWidth: true
                                        text: (actListItem.modelData.game || "游戏")
                                              + (actListItem.modelData.is_community ? " · 社区" : "")
                                              + (actListItem.modelData.end ? (" · " + actListItem.modelData.end.slice(5)) : "")
                                        font.pixelSize: 11
                                        color: Theme.textTertiary
                                        elide: Text.ElideRight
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

                        // 底部折叠已处理/已忽略入口
                        Rectangle {
                            visible: root.urgencyFilter !== "ignored" && root.ignoredItems.length > 0
                            Layout.fillWidth: true
                            Layout.topMargin: 6
                            implicitHeight: 34
                            radius: 8
                            color: ignLinkHover.containsMouse ? Theme.bgSubtle : "transparent"
                            border.color: Theme.hairline
                            border.width: 1

                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: 10
                                anchors.rightMargin: 10
                                HusText {
                                    Layout.fillWidth: true
                                    text: "已处理 / 已忽略"
                                    font.pixelSize: 12
                                    color: Theme.textSecondary
                                }
                                HusText {
                                    text: root.ignoredItems.length + " 项 >"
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

                // 右栏：详情与运行/处理须知面板
                ColumnLayout {
                    id: activityDetailPanel
                    objectName: "activityDetailPanel"
                    Layout.fillWidth: true
                    Layout.alignment: Qt.AlignTop
                    spacing: 12
                    visible: root.selectedActivity !== null

                    readonly property var act: root.selectedActivity || ({})
                    readonly property bool isIgnored: !!act._ignoredCard
                    readonly property var rem: isIgnored ? { text: "已忽略", level: 0 } : root.remainingLabel(act.end)

                    // 详情头部卡
                    HusCard {
                        Layout.fillWidth: true
                        padding: 18

                        contentItem: ColumnLayout {
                            spacing: 12

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 12

                                Rectangle {
                                    Layout.preferredWidth: 44
                                    Layout.preferredHeight: 44
                                    Layout.alignment: Qt.AlignTop
                                    radius: 11
                                    color: activityDetailPanel.rem.level === 3 ? Theme.dangerSoft
                                           : (activityDetailPanel.rem.level === 2 ? Theme.warningSoft : Theme.bgSelected)
                                    border.color: activityDetailPanel.rem.level === 3 ? Theme.dangerSoftBorder
                                                  : (activityDetailPanel.rem.level === 2 ? Theme.warningSoftBorder : Theme.accentSoftBorder)
                                    border.width: 1

                                    HusIconText {
                                        anchors.centerIn: parent
                                        iconSource: HusIcon.FlagOutlined
                                        iconSize: 20
                                        color: activityDetailPanel.rem.level === 3 ? Theme.danger
                                               : (activityDetailPanel.rem.level === 2 ? Theme.warning : Theme.accentStrong)
                                    }
                                }

                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 6

                                    HusText {
                                        Layout.fillWidth: true
                                        text: activityDetailPanel.act.title || ""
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
                                            visible: !activityDetailPanel.isIgnored && !!activityDetailPanel.act.end
                                            text: "限时 · " + String(activityDetailPanel.act.end || "").slice(5) + " 截止"
                                            tone: activityDetailPanel.rem.level === 3 ? "danger"
                                                  : (activityDetailPanel.rem.level === 2 ? "warning" : "accent")
                                            showDot: true
                                        }
                                        StatusPill {
                                            text: activityDetailPanel.rem.text
                                            tone: activityDetailPanel.rem.level === 3 ? "danger"
                                                  : (activityDetailPanel.rem.level === 2 ? "warning"
                                                  : (activityDetailPanel.rem.level === 1 ? "success" : "muted"))
                                        }
                                        StatusPill {
                                            visible: !!activityDetailPanel.act.is_community
                                            text: "社区帖"
                                            tone: "muted"
                                        }
                                    }
                                }
                            }

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 10

                                HusButton {
                                    visible: !activityDetailPanel.isIgnored && !!(activityDetailPanel.act.key)
                                    text: "标为已处理"
                                    type: HusButton.Type_Primary
                                    onClicked: bridge.ignoreActivity(activityDetailPanel.act.key)
                                }
                                HusButton {
                                    visible: activityDetailPanel.isIgnored && !!(activityDetailPanel.act.key)
                                    text: "恢复提醒"
                                    type: HusButton.Type_Primary
                                    onClicked: bridge.unignoreActivity(activityDetailPanel.act.key)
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
                    }

                    // 软蓝「活动信息与提醒须知」双列清单（借鉴图 3）
                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: infoBoxCol.implicitHeight + 28
                        radius: 12
                        color: Theme.infoSoft
                        border.color: Theme.infoSoftBorder
                        border.width: 1

                        ColumnLayout {
                            id: infoBoxCol
                            anchors.fill: parent
                            anchors.margins: 14
                            spacing: 10

                            RowLayout {
                                spacing: 6
                                HusIconText {
                                    iconSource: HusIcon.InfoCircleOutlined
                                    iconSize: 15
                                    color: Theme.info
                                }
                                HusText {
                                    text: "活动信息与提醒须知"
                                    font.pixelSize: root.fsPx(13)
                                    font.bold: true
                                    color: Theme.info
                                }
                            }

                            GridLayout {
                                Layout.fillWidth: true
                                columns: root.width >= 760 ? 2 : 1
                                columnSpacing: 18
                                rowSpacing: 6

                                HusText {
                                    Layout.fillWidth: true
                                    text: "• 开始时间：" + (activityDetailPanel.act.start || "版本更新后 / 详见公告")
                                    font.pixelSize: root.fsPx(12)
                                    color: Theme.text
                                    wrapMode: Text.Wrap
                                }
                                HusText {
                                    Layout.fillWidth: true
                                    text: "• 截止时间：" + (activityDetailPanel.act.end || "未知")
                                    font.pixelSize: root.fsPx(12)
                                    color: Theme.text
                                    wrapMode: Text.Wrap
                                }
                                HusText {
                                    Layout.fillWidth: true
                                    text: "• 当前倒计时：" + activityDetailPanel.rem.text
                                    font.pixelSize: root.fsPx(12)
                                    color: activityDetailPanel.rem.level === 3 ? Theme.danger : Theme.text
                                    wrapMode: Text.Wrap
                                }
                                HusText {
                                    Layout.fillWidth: true
                                    text: "• 强提醒窗口：" + root.remindDays + " 天内自动提示（24h 内紧急升级）"
                                    font.pixelSize: root.fsPx(12)
                                    color: Theme.text
                                    wrapMode: Text.Wrap
                                }
                                HusText {
                                    Layout.fillWidth: true
                                    text: "• 来源：" + (activityDetailPanel.act.source || "官方公告")
                                    font.pixelSize: root.fsPx(12)
                                    color: Theme.text
                                    wrapMode: Text.Wrap
                                }
                                HusText {
                                    Layout.fillWidth: true
                                    text: "• 处理后将从角标与启动强弹窗中移除，过期 3 天后自动清理"
                                    font.pixelSize: root.fsPx(12)
                                    color: Theme.text
                                    wrapMode: Text.Wrap
                                }
                            }
                        }
                    }

                    // 公告摘录白卡
                    HusCard {
                        Layout.fillWidth: true
                        padding: 16
                        visible: !!(activityDetailPanel.act.context)

                        contentItem: ColumnLayout {
                            spacing: 6
                            HusText {
                                text: "公告摘录"
                                font.pixelSize: root.fsPx(13)
                                font.bold: true
                                color: Theme.text
                            }
                            HusText {
                                Layout.fillWidth: true
                                text: activityDetailPanel.act.context || ""
                                font.pixelSize: root.fsPx(12)
                                color: Theme.textSecondary
                                wrapMode: Text.Wrap
                            }
                        }
                    }
                }
            }

            // ── 空态 / 筛选空态 ──
            HusCard {
                Layout.fillWidth: true
                visible: root.filteredActivities.length === 0 && !bridge.activitiesRefreshing
                padding: 24

                contentItem: ColumnLayout {
                    spacing: 8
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
                        text: "点上方「立即抓取」拉取官方公告（米游社限速，需 2~4 分钟）；部分游戏公告为图片，文字提取拿不到时会留空。"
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
}
