import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import HuskarUI.Basic
import "../components"

Item {
    id: root
    objectName: "staminaConfigRoot"

    // 对齐 Theme.qml 的中性浅色基调：极浅灰卡面 + 纯白瓷砖块，避免整块纯白刺眼。
    readonly property color cCard: "#f4f5f7"
    readonly property color cTile: "#ffffff"
    readonly property color cTileOn: "#f0fdf4"
    readonly property color cTileOnBorder: "#bbf7d0"
    readonly property color cBorder: "#e4e4e7"
    readonly property color cTitle: "#18181b"
    readonly property color cLabel: "#27272a"
    readonly property color cHelp: "#71717a"

    property real fs: Math.max(0.8, Math.min(1.25, width / 1400))
    function fsPx(base) { return Math.max(12, Math.round(base * root.fs)) }

    property var configs: []
    // 周期门控流程（月商店/周常/版本）开关：2026-12-21 从自动化主页迁来，
    // 统一在「一条龙配置」页改；主页只留开启/顺序/启动方式/运行选项。
    property var periodicFlows: []
    // 纯外部脚本负责的只读周期监控（ok-sp 白银之城每月商店、三月七/OneDragon 周常等）
    property var externalPeriodicItems: []
    // 页签：0 = 游戏一条龙配置；1 = 随日常自动执行（月商店/周常）
    property int pageTab: 0
    property bool showTips: false
    property bool loading: false
    property bool saving: false
    property string statusText: ""
    property bool statusError: false
    property int selectedIndex: 0
    property string gameSearchQuery: ""

    readonly property var filteredConfigs: {
        var list = configs || []
        var q = String(gameSearchQuery || "").trim().toLowerCase()
        var out = []
        for (var i = 0; i < list.length; i++) {
            var item = list[i]
            if (!item) continue
            var hay = (String(item.display_name || "") + " " + String(item.game_key || "") + " " + String(item.app_key || "")).toLowerCase()
            if (!q || hay.indexOf(q) >= 0) {
                out.push({ cfg: item, origIndex: i })
            }
        }
        return out
    }

    function applyPendingTarget(optAppKey, optTabIdx) {
        var win = Application.window
        var hasExplicit = (optAppKey !== undefined || optTabIdx !== undefined)
        var wantApp = hasExplicit ? String(optAppKey || "") : ((win && win.pendingStaminaAppKey !== undefined) ? String(win.pendingStaminaAppKey || "") : "")
        var wantTab = hasExplicit ? Number(optTabIdx) : ((win && win.pendingStaminaTab !== undefined) ? Number(win.pendingStaminaTab) : -1)
        if (!wantApp && wantTab !== 0 && wantTab !== 1) return

        if (wantTab === 0 || wantTab === 1) {
            root.pageTab = wantTab
        }
        if (wantApp && configs && configs.length > 0) {
            for (var i = 0; i < configs.length; i++) {
                var c = configs[i]
                if (!c) continue
                if (String(c.app_key || "") === wantApp || String(c.game_key || "") === wantApp) {
                    root.selectedIndex = i
                    root.pageTab = (wantTab === 1) ? 1 : 0
                    break
                }
            }
        }
        if (win && win.pendingStaminaAppKey !== undefined) {
            win.pendingStaminaAppKey = ""
            win.pendingStaminaTab = -1
        }
    }

    function revertActiveGameDrafts() {
        if (!activeGameKey) return
        clearGameDrafts(activeGameKey)
        if (activeFieldModel) {
            var list = Array.isArray(activeFieldModel) ? activeFieldModel : [activeFieldModel]
            for (var mi = 0; mi < list.length; mi++) {
                var fm = list[mi]
                if (!fm) continue
                for (var j = 0; j < fm.count; j++) fm.setProperty(j, "dirty", false)
            }
        }
        loadConfigs()
    }

    // 底部固定栏绑定的当前活动卡片引用（由 visibleConfigs 的单卡片 delegate 注册）
    property var activeCard: null
    property var activeFieldModel: null
    property int activeDirtyCount: 0
    property int activeEnabledCount: 0
    property int activeBoolCount: 0
    property bool activeLocked: false
    property string activeError: ""
    property string activePrimaryFile: ""
    property string activeGameKey: ""

    // 页面只渲染当前游戏的一张卡：所有卡同时构建是首帧卡顿的主因。
    property var visibleConfigs: {
        if (!configs || configs.length === 0) return []
        var idx = Math.max(0, Math.min(selectedIndex, configs.length - 1))
        return [configs[idx]]
    }
    // 当前选中的游戏数据（供底部栏在 delegate 刚销毁/重建时兜底读元信息）
    property var currentConfig: {
        if (!configs || configs.length === 0) return null
        var idx = Math.max(0, Math.min(selectedIndex, configs.length - 1))
        return configs[idx]
    }
    // ListView 会回收滚出屏幕的卡片，未保存的编辑必须放在页面级草稿里，
    // 否则滚远再滚回来输入就没了。键 = gameKey + 分隔符 + fieldKey。
    property var fieldDrafts: ({})

    function draftKey(gameKey, fieldKey) {
        return String(gameKey || "") + "\u0001" + String(fieldKey || "")
    }

    function setFieldDraft(gameKey, fieldKey, valueText, boolValue, kind) {
        if (!gameKey || !fieldKey) return
        var drafts = fieldDrafts
        drafts[draftKey(gameKey, fieldKey)] = {
            valueText: String(valueText === undefined || valueText === null ? "" : valueText),
            boolValue: !!boolValue,
            kind: String(kind || ""),
            dirty: true
        }
        fieldDrafts = drafts
    }

    function fieldDraft(gameKey, fieldKey) {
        return fieldDrafts[draftKey(gameKey, fieldKey)] || null
    }

    function clearGameDrafts(gameKey) {
        var prefix = String(gameKey || "") + "\u0001"
        var drafts = fieldDrafts
        var next = {}
        for (var key in drafts) {
            if (key.indexOf(prefix) !== 0) next[key] = drafts[key]
        }
        fieldDrafts = next
    }

    // 把 "原神 / BetterGI" 拆成主名 + 脚本名，方便选择器与卡片头做主次分层
    function splitDisplayName(raw) {
        var text = String(raw || "").trim()
        if (!text) return { main: "未知脚本", sub: "" }
        var idx = text.indexOf("/")
        if (idx < 0) return { main: text, sub: "" }
        return {
            main: text.slice(0, idx).trim(),
            sub: text.slice(idx + 1).trim()
        }
    }

    // 去掉「一条龙任务」分组里每个字段重复的「一条龙「...」」外框前缀
    function cleanFieldLabel(label, groupName) {
        var text = String(label || "")
        if (groupName === "onedragon") {
            var m = text.match(/^一条龙「(.+)」$/)
            if (m && m[1]) return m[1]
        }
        return text
    }

    // 统计某个游戏的某份原始数据里是否已有草稿变更（切游戏标签用小点提示）
    function hasGameDraft(gameKey) {
        if (!gameKey) return false
        var prefix = String(gameKey) + "\u0001"
        var drafts = fieldDrafts
        for (var key in drafts) {
            if (key.indexOf(prefix) === 0 && drafts[key] && drafts[key].dirty) return true
        }
        return false
    }

    function loadConfigs() {
        loading = true
        statusError = false
        statusText = "读取中..."
        try {
            var oldKey = (configs.length > selectedIndex && configs[selectedIndex])
                         ? String(configs[selectedIndex].game_key || "") : ""
            var raw = bridge.getStaminaConfigs()
            var parsed = JSON.parse(raw || "[]")
            fieldDrafts = ({})
            configs = Array.isArray(parsed) ? parsed : [parsed]
            var nextIndex = 0
            if (oldKey) {
                for (var i = 0; i < configs.length; i++) {
                    if (String(configs[i].game_key || "") === oldKey) {
                        nextIndex = i
                        break
                    }
                }
            }
            selectedIndex = Math.max(0, Math.min(nextIndex, Math.max(0, configs.length - 1)))
            statusText = "已读取 " + configs.length + " 个脚本配置"
            statusError = false
        } catch (e) {
            configs = []
            statusText = "读取失败: " + e
            statusError = true
        }
        loadPeriodicFlows()
        loading = false
        applyPendingTarget()
    }

    function loadPeriodicFlows() {
        var rows = []
        try {
            rows = JSON.parse(bridge.getPeriodicFlows() || "[]")
        } catch (e) {
            rows = []
        }
        periodicFlows = Array.isArray(rows) ? rows : []
        var ext = []
        if (typeof bridge.getExternalPeriodicStatus === "function") {
            try {
                ext = JSON.parse(bridge.getExternalPeriodicStatus() || "[]")
            } catch (e) {
                ext = []
            }
        }
        externalPeriodicItems = Array.isArray(ext) ? ext : []
    }

    // 周期流程开关切换后同步本地 flows（QVariantList 值语义：整体重建再赋回），
    // 保证连点两次仍是正确状态；落盘由父级接线的 bridge 槽完成。
    function applyPeriodicPayload(payload) {
        var items = []
        try { items = JSON.parse(payload || "[]") } catch (e) { items = [] }
        var next = []
        for (var i = 0; i < periodicFlows.length; i++) {
            var row = periodicFlows[i]
            for (var j = 0; j < items.length; j++) {
                if (items[j].flow_key === row.flow_key) {
                    if (items[j].enabled !== undefined) row.enabled = items[j].enabled
                    if (items[j].close_on_finish !== undefined) row.close_on_finish = items[j].close_on_finish
                }
            }
            next.push(row)
        }
        periodicFlows = next
    }

    function saveGame(card, fieldModels) {
        if (!card || !fieldModels || card.locked || saving) return
        var list = Array.isArray(fieldModels) ? fieldModels : [fieldModels]
        var values = {}
        var changed = 0
        for (var mi = 0; mi < list.length; mi++) {
            var fm = list[mi]
            if (!fm) continue
            for (var i = 0; i < fm.count; i++) {
                var it = fm.get(i)
                if (!it.dirty) continue
                var v = it.boolValue
                if (it.kind !== "bool") v = it.valueText
                if (it.kind === "bool") {
                    v = !!v
                } else if (it.kind === "int") {
                    var n = Number(v)
                    if (!isFinite(n) || Math.floor(n) !== n) {
                        statusText = it.label + " 需要整数"
                        statusError = true
                        return
                    }
                    v = n
                } else if (it.kind === "list") {
                    v = String(v || "").split(/[,，;；\n|]/).map(function (x) {
                        return String(x).trim()
                    }).filter(function (x) {
                        return x.length > 0
                    })
                } else {
                    v = String(v || "")
                }
                values[it.fieldKey] = v
                changed++
            }
        }
        if (changed === 0) {
            statusText = "没有修改需要保存"
            statusError = false
            return
        }
        saving = true
        var raw = bridge.saveStaminaConfig(card.gameKey, JSON.stringify(values))
        saving = false
        try {
            var res = JSON.parse(raw || "{}")
            if (res.ok) {
                for (var mj = 0; mj < list.length; mj++) {
                    var m = list[mj]
                    if (!m) continue
                    for (var j = 0; j < m.count; j++) {
                        m.setProperty(j, "dirty", false)
                    }
                }
                clearGameDrafts(card.gameKey)
                card.refreshDirty()
                statusText = (card.title || "配置") + " 已保存 " + changed + " 项（旧文件已备份）"
                statusError = false
            } else {
                statusText = res.error || "保存失败"
                statusError = true
            }
        } catch (e) {
            statusText = "保存返回解析失败: " + e
            statusError = true
        }
    }

    Component.onCompleted: loadConfigs()
    onVisibleChanged: {
        if (visible) applyPendingTarget()
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 12

        // ── 顶部标题栏：精简一句话副标题 + 右侧状态标签/说明开关/刷新 ──
        RowLayout {
            Layout.fillWidth: true
            spacing: 10

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 3
                HusText {
                    text: "一条龙配置"
                    font.pixelSize: Math.max(20, Math.round(20 * root.fs))
                    font.bold: true
                    color: root.cTitle
                }
                HusText {
                    text: "管理各脚本的一条龙任务开关、刷本/体力参数与月商店/周常流程。"
                    font.pixelSize: root.fsPx(13)
                    color: Theme.textSecondary
                    wrapMode: Text.Wrap
                    Layout.fillWidth: true
                }
            }

            HusTag {
                visible: !!root.statusText
                text: root.statusText
                tagState: root.statusError
                          ? HusTag.State_Error
                          : (root.loading ? HusTag.State_Processing : HusTag.State_Success)
            }

            Rectangle {
                id: tipsToggle
                implicitWidth: tipsRow.implicitWidth + 18
                implicitHeight: 32
                radius: 8
                color: root.showTips ? Theme.bgHover : Theme.bgSurface
                border.color: root.showTips ? Theme.borderStrong : Theme.border
                border.width: 1

                Row {
                    id: tipsRow
                    anchors.centerIn: parent
                    spacing: 4
                    HusText {
                        text: root.showTips ? "收起说明 ▴" : "说明 ▾"
                        font.pixelSize: root.fsPx(12)
                        color: Theme.textSecondary
                    }
                }
                MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    onClicked: root.showTips = !root.showTips
                }
            }

            HusButton {
                text: root.loading ? "读取中..." : "刷新"
                type: HusButton.Type_Outlined
                enabled: !root.loading && !root.saving
                onClicked: root.loadConfigs()
            }
        }

        // ── 可展开说明条（替代原来 4 行文字墙）──
        Rectangle {
            visible: root.showTips
            Layout.fillWidth: true
            implicitHeight: tipsBody.implicitHeight + 16
            radius: 10
            color: Theme.bgSubtle
            border.color: Theme.border
            border.width: 1

            HusText {
                id: tipsBody
                anchors.fill: parent
                anchors.margins: 10
                text: "保存前自动备份旧文件；脚本在跑或 GameAuto 正在执行该游戏任务时禁止写入（只开着游戏不影响）；绝区零 OneDragon 仅支持单账户（固定 config/01）；在脚本自带界面里改过配置后，请点右上角「刷新」同步。"
                font.pixelSize: root.fsPx(12)
                color: Theme.textSecondary
                wrapMode: Text.Wrap
            }
        }

        // ── 一级页签：分段控件（与下方游戏胶囊视觉语法彻底区隔）──
        RowLayout {
            Layout.fillWidth: true
            spacing: 12

            Rectangle {
                implicitWidth: tabRow.implicitWidth + 8
                implicitHeight: 40
                radius: 10
                color: Theme.bgSubtle
                border.color: Theme.border
                border.width: 1

                Row {
                    id: tabRow
                    anchors.centerIn: parent
                    spacing: 4

                    Rectangle {
                        objectName: "staminaTabGames"
                        readonly property bool active: root.pageTab === 0
                        implicitWidth: tabGamesRow.implicitWidth + 24
                        implicitHeight: 32
                        radius: 8
                        color: active ? Theme.bgSurface : (tabGamesArea.containsMouse ? Theme.bgHover : "transparent")
                        border.color: active ? Theme.border : "transparent"
                        border.width: active ? 1 : 0

                        Row {
                            id: tabGamesRow
                            anchors.centerIn: parent
                            spacing: 6
                            Rectangle {
                                width: 6; height: 6; radius: 3
                                anchors.verticalCenter: parent.verticalCenter
                                color: Theme.accent
                                visible: parent.parent.active
                            }
                            HusText {
                                text: "游戏一条龙配置"
                                font.pixelSize: root.fsPx(13)
                                font.bold: parent.parent.active
                                color: parent.parent.active ? Theme.text : Theme.textSecondary
                            }
                        }
                        MouseArea {
                            id: tabGamesArea
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            enabled: !root.saving
                            onClicked: root.pageTab = 0
                        }
                    }

                    Rectangle {
                        objectName: "staminaTabPeriodic"
                        readonly property bool active: root.pageTab === 1
                        implicitWidth: tabPeriodicRow.implicitWidth + 24
                        implicitHeight: 32
                        radius: 8
                        color: active ? Theme.bgSurface : (tabPeriodicArea.containsMouse ? Theme.bgHover : "transparent")
                        border.color: active ? Theme.border : "transparent"
                        border.width: active ? 1 : 0

                        Row {
                            id: tabPeriodicRow
                            anchors.centerIn: parent
                            spacing: 6
                            Rectangle {
                                width: 6; height: 6; radius: 3
                                anchors.verticalCenter: parent.verticalCenter
                                color: Theme.accent
                                visible: parent.parent.active
                            }
                            HusText {
                                text: "随日常自动执行（月商店 / 周常）"
                                font.pixelSize: root.fsPx(13)
                                font.bold: parent.parent.active
                                color: parent.parent.active ? Theme.text : Theme.textSecondary
                            }
                        }
                        MouseArea {
                            id: tabPeriodicArea
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            enabled: !root.saving
                            onClicked: root.pageTab = 1
                        }
                    }
                }
            }

            Item { Layout.fillWidth: true }
        }

        // ── 页签 0：Master-Detail 左右分栏（借鉴图 2：左侧筛选游戏列表 + 右侧配置卡片）──
        GridLayout {
            visible: root.pageTab === 0
            Layout.fillWidth: true
            Layout.fillHeight: true
            columns: root.width >= 820 ? 2 : 1
            columnSpacing: 12
            rowSpacing: 12

            // 左栏：搜索筛选 + 游戏分组列表
            Rectangle {
                Layout.preferredWidth: root.width >= 820 ? 264 : -1
                Layout.fillWidth: root.width < 820
                Layout.fillHeight: root.width >= 820
                Layout.preferredHeight: root.width < 820 ? 210 : -1
                radius: 12
                color: Theme.bgSurface
                border.color: Theme.border
                border.width: 1

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 10
                    spacing: 8

                    HusInput {
                        id: staminaSearchInput
                        objectName: "staminaSearchInput"
                        Layout.fillWidth: true
                        Layout.preferredHeight: 32
                        iconSource: HusIcon.SearchOutlined
                        clearEnabled: true
                        placeholderText: "筛选游戏或脚本"
                        font.pixelSize: root.fsPx(12)
                        onTextChanged: root.gameSearchQuery = text
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        Layout.leftMargin: 4
                        Layout.rightMargin: 4
                        HusText {
                            Layout.fillWidth: true
                            text: "脚本配置"
                            font.pixelSize: 11
                            font.bold: true
                            color: Theme.textTertiary
                        }
                        HusText {
                            text: root.filteredConfigs.length + " / " + root.configs.length + " 项"
                            font.pixelSize: 11
                            color: Theme.textTertiary
                        }
                    }

                    ScrollView {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        clip: true
                        contentWidth: availableWidth

                        ColumnLayout {
                            width: parent.width
                            spacing: 4

                            Repeater {
                                objectName: "staminaGameSelector"
                                model: root.filteredConfigs

                                delegate: Rectangle {
                                    id: gamePill
                                    required property var modelData
                                    readonly property var cfg: modelData.cfg || ({})
                                    readonly property int origIndex: modelData.origIndex
                                    readonly property bool selected: origIndex === root.selectedIndex
                                    readonly property var parts: root.splitDisplayName(cfg.display_name || "")
                                    readonly property string iconUri: cfg.icon_path ? String(cfg.icon_path) : ""
                                    readonly property bool isRunning: !!cfg.running
                                    readonly property bool isDirty: root.fieldDrafts !== null && root.hasGameDraft(cfg.game_key || "")

                                    Layout.fillWidth: true
                                    Layout.preferredHeight: 50
                                    radius: 9
                                    color: selected
                                           ? Theme.bgSelected
                                           : (pillArea.containsMouse ? Theme.bgHover : "transparent")
                                    border.color: selected
                                                  ? Theme.accentSoftBorder
                                                  : "transparent"
                                    border.width: 1

                                    Rectangle {
                                        anchors.left: parent.left
                                        anchors.leftMargin: 3
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: 3
                                        height: 22
                                        radius: 2
                                        color: Theme.accent
                                        visible: gamePill.selected
                                    }

                                    RowLayout {
                                        anchors.fill: parent
                                        anchors.leftMargin: 11
                                        anchors.rightMargin: 10
                                        spacing: 9

                                        Rectangle {
                                            Layout.preferredWidth: 28
                                            Layout.preferredHeight: 28
                                            radius: 7
                                            color: gamePill.iconUri !== ""
                                                   ? "transparent"
                                                   : (gamePill.selected ? "#d1fae5" : Theme.bgSubtle)

                                            HusText {
                                                anchors.centerIn: parent
                                                visible: gamePill.iconUri === ""
                                                text: gamePill.parts.main.charAt(0)
                                                font.pixelSize: 12
                                                font.bold: true
                                                color: gamePill.selected ? Theme.accentStrong : Theme.textSecondary
                                            }
                                            Image {
                                                anchors.fill: parent
                                                visible: gamePill.iconUri !== ""
                                                source: gamePill.iconUri
                                                fillMode: Image.PreserveAspectCrop
                                                sourceSize: Qt.size(
                                                    Math.round(28 * Math.max(1, Screen.devicePixelRatio)),
                                                    Math.round(28 * Math.max(1, Screen.devicePixelRatio))
                                                )
                                                asynchronous: true
                                                cache: true
                                                smooth: true
                                                mipmap: true
                                            }
                                        }

                                        ColumnLayout {
                                            Layout.fillWidth: true
                                            spacing: 1
                                            HusText {
                                                Layout.fillWidth: true
                                                text: gamePill.parts.main
                                                font.pixelSize: root.fsPx(13)
                                                font.bold: gamePill.selected
                                                color: gamePill.selected ? Theme.accentStrong : Theme.text
                                                elide: Text.ElideRight
                                            }
                                            HusText {
                                                Layout.fillWidth: true
                                                text: gamePill.isRunning
                                                      ? "运行中（已锁定）"
                                                      : (gamePill.isDirty ? "有未保存修改" : (gamePill.parts.sub || "脚本配置"))
                                                font.pixelSize: 11
                                                color: (gamePill.isRunning || gamePill.isDirty)
                                                       ? Theme.warning
                                                       : Theme.textTertiary
                                                elide: Text.ElideRight
                                            }
                                        }

                                        Rectangle {
                                            visible: gamePill.isRunning || gamePill.isDirty
                                            implicitWidth: 7
                                            implicitHeight: 7
                                            radius: 4
                                            color: Theme.warning
                                        }
                                    }

                                    MouseArea {
                                        id: pillArea
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        cursorShape: Qt.PointingHandCursor
                                        enabled: !root.saving
                                        onClicked: root.selectedIndex = gamePill.origIndex
                                    }
                                }
                            }
                        }
                    }
                }
            }

            // 右栏：当前游戏配置卡片 + 底部操作栏
            ColumnLayout {
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: 10

                ListView {
                    id: cardList
                    objectName: "staminaCardList"
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    clip: true
                    spacing: 14
                    cacheBuffer: 100
                    // 只渲染当前游戏的一张卡；不复用 delegate，草稿已存到页面级。
                    reuseItems: false
                    model: root.visibleConfigs
                    ScrollBar.vertical: ScrollBar {}

                delegate: HusCard {
                    id: gameCard
                    width: cardList.width
                    property var gameData: modelData
                    property bool locked: !!(modelData && modelData.running)
                    property string gameKey: (modelData && modelData.game_key) || ""
                    property string primaryFile: (modelData && modelData.primary_file) || ""
                    property string errorText: (modelData && modelData.error) ? String(modelData.error) : ""
                    property string iconUri: (modelData && modelData.icon_path) ? String(modelData.icon_path) : ""
                    property var nameParts: root.splitDisplayName(modelData ? modelData.display_name : "")
                    property int dirtyCount: 0
                    property int enabledCount: 0
                    property int boolCount: 0
                    property int visibilityVersion: 0
                    padding: 16
                    colorBg: root.cCard
                    colorBorder: root.cBorder
                    title: (modelData && modelData.display_name) ? modelData.display_name : "未知脚本"

                    property string oneDragonHelp: "开关与跑完后动作"
                    property string staminaHelp: "刷本与体力相关参数"
                    property var allModels: [oneDragonBoolModel, oneDragonOtherModel, staminaModel]

                    function syncActiveState() {
                        if (root.activeCard === gameCard) {
                            root.activeDirtyCount = dirtyCount
                            root.activeEnabledCount = enabledCount
                            root.activeBoolCount = boolCount
                            root.activeLocked = locked
                            root.activeError = errorText
                            root.activePrimaryFile = primaryFile
                            root.activeGameKey = gameKey
                        }
                    }

                    function refreshDirty() {
                        var dirty = 0
                        var on = 0
                        var totalBool = 0
                        for (var mi = 0; mi < allModels.length; mi++) {
                            var fm = allModels[mi]
                            for (var i = 0; i < fm.count; i++) {
                                var row = fm.get(i)
                                if (row.dirty) dirty++
                                if (fm === oneDragonBoolModel && row.kind === "bool") {
                                    totalBool++
                                    if (row.boolValue === true) on++
                                }
                            }
                        }
                        dirtyCount = dirty
                        enabledCount = on
                        boolCount = totalBool
                        syncActiveState()
                    }

                    function dependencyMet(dependsKey, dependsValues) {
                        if (!dependsKey) return true
                        for (var mi = 0; mi < allModels.length; mi++) {
                            var fm = allModels[mi]
                            for (var i = 0; i < fm.count; i++) {
                                var f = fm.get(i)
                                if (f.fieldKey === dependsKey) {
                                    return dependsValues.indexOf(String(f.valueText)) >= 0
                                }
                            }
                        }
                        return true
                    }

                    function refreshVisibility() {
                        visibilityVersion++
                    }

                    onLockedChanged: syncActiveState()
                    onErrorTextChanged: syncActiveState()

                    Component.onCompleted: {
                        root.activeCard = gameCard
                        root.activeFieldModel = allModels
                        syncActiveState()
                    }

                    Component.onDestruction: {
                        if (root.activeCard === gameCard) {
                            root.activeCard = null
                            root.activeFieldModel = null
                            root.activeDirtyCount = 0
                            root.activeEnabledCount = 0
                            root.activeBoolCount = 0
                            root.activeLocked = false
                            root.activeError = ""
                            root.activePrimaryFile = ""
                            root.activeGameKey = ""
                        }
                    }

                    ListModel { id: oneDragonBoolModel; objectName: "fieldModel_od_bool_" + gameCard.gameKey }
                    ListModel { id: oneDragonOtherModel; objectName: "fieldModel_od_other_" + gameCard.gameKey }
                    ListModel { id: staminaModel; objectName: "fieldModel_" + gameCard.gameKey }

                    contentItem: ColumnLayout {
                        id: cardContent
                        spacing: 12
                        Layout.fillWidth: true

                        Component.onCompleted: {
                            var fs = (gameCard.gameData && gameCard.gameData.fields) || []
                            var vals = (gameCard.gameData && gameCard.gameData.values) || {}

                            // 统计各分组里重复出现的 help 文案（>=2 次则提炼到分组标题右侧）
                            var groupHelpCounts = { onedragon: {}, stamina: {} }
                            for (var i = 0; i < fs.length; i++) {
                                var f = fs[i]
                                var g = String(f.group || "stamina") === "onedragon" ? "onedragon" : "stamina"
                                var h = String(f.help || "").trim()
                                if (h) groupHelpCounts[g][h] = (groupHelpCounts[g][h] || 0) + 1
                            }
                            function pickSharedHelp(gName, fallback) {
                                var counts = groupHelpCounts[gName] || {}
                                var best = ""
                                var bestN = 1
                                for (var k in counts) {
                                    if (counts[k] > bestN) { bestN = counts[k]; best = k }
                                }
                                return best || fallback
                            }
                            var odShared = pickSharedHelp("onedragon", "")
                            var stShared = pickSharedHelp("stamina", "")
                            gameCard.oneDragonHelp = odShared || "开关与跑完后动作"
                            gameCard.staminaHelp = stShared || "刷本与体力相关参数"

                            for (var idx = 0; idx < fs.length; idx++) {
                                var itemSpec = fs[idx]
                                var groupName = String(itemSpec.group || "stamina") === "onedragon" ? "onedragon" : "stamina"
                                var v = vals[itemSpec.key]
                                if (itemSpec.kind === "list" && Array.isArray(v)) v = v.join(", ")
                                var isBool = itemSpec.kind === "bool"
                                var boolValue = false
                                if (isBool) {
                                    boolValue = (v === true || v === 1
                                                 || String(v).toLowerCase() === "true"
                                                 || String(v) === "1")
                                }
                                var optLabels = itemSpec.option_labels || []
                                var options = (itemSpec.options || []).map(function (value, oi) {
                                    return { value: value, label: optLabels[oi] || value }
                                })
                                var shared = groupName === "onedragon" ? odShared : stShared
                                var itemHelp = String(itemSpec.help || "").trim()
                                if (shared && itemHelp === shared) itemHelp = ""
                                var rowObj = {
                                    fieldKey: itemSpec.key,
                                    label: root.cleanFieldLabel(itemSpec.label, groupName),
                                    kind: itemSpec.kind,
                                    group: groupName,
                                    help: itemHelp,
                                    optionsJson: JSON.stringify(options),
                                    dependsKey: (itemSpec.depends_on && itemSpec.depends_on.key) || "",
                                    dependsValuesJson: JSON.stringify((itemSpec.depends_on && itemSpec.depends_on.values) || []),
                                    allowEmpty: itemSpec.allow_empty !== false,
                                    valueText: (v === null || v === undefined) ? "" : String(v),
                                    boolValue: boolValue,
                                    fullWidth: groupName === "onedragon" && !isBool,
                                    readonly: !!itemSpec.readonly,
                                    dirty: false
                                }
                                if (groupName === "onedragon") {
                                    if (isBool) oneDragonBoolModel.append(rowObj)
                                    else oneDragonOtherModel.append(rowObj)
                                } else {
                                    staminaModel.append(rowObj)
                                }
                            }

                            // 把页面级草稿灌回三个子模型
                            var drafts = root.fieldDrafts
                            for (var mi = 0; mi < gameCard.allModels.length; mi++) {
                                var fm = gameCard.allModels[mi]
                                for (var j = 0; j < fm.count; j++) {
                                    var item = fm.get(j)
                                    var draft = drafts[root.draftKey(gameCard.gameKey, item.fieldKey)]
                                    if (!draft) continue
                                    fm.setProperty(j, "valueText", draft.valueText)
                                    fm.setProperty(j, "boolValue", draft.boolValue)
                                    fm.setProperty(j, "dirty", true)
                                }
                            }
                            gameCard.refreshDirty()
                            gameCard.refreshVisibility()
                        }

                        // ── 错误 / 锁定提示横幅 ──
                        Rectangle {
                            visible: !!gameCard.errorText
                            Layout.fillWidth: true
                            implicitHeight: errText.implicitHeight + 16
                            radius: 8
                            color: Theme.dangerSoft
                            border.color: "#fecaca"
                            border.width: 1
                            HusText {
                                id: errText
                                anchors.fill: parent
                                anchors.margins: 8
                                text: "读取失败: " + gameCard.errorText
                                color: Theme.danger
                                font.pixelSize: root.fsPx(12)
                                wrapMode: Text.Wrap
                            }
                        }

                        Rectangle {
                            visible: gameCard.locked
                            Layout.fillWidth: true
                            implicitHeight: lockText.implicitHeight + 16
                            radius: 8
                            color: Theme.warningSoft
                            border.color: "#fde68a"
                            border.width: 1
                            HusText {
                                id: lockText
                                anchors.fill: parent
                                anchors.margins: 8
                                text: "脚本正在运行（或 GameAuto 正在执行该游戏任务），暂不允许修改。只开着游戏不影响；关闭脚本/任务后点右上角「刷新」重新检测；仍锁着说明脚本进程没退出。"
                                color: Theme.warning
                                font.pixelSize: root.fsPx(12)
                                wrapMode: Text.Wrap
                            }
                        }

                        // ── 卡片头部：图标 + 游戏名/脚本标签/路径 + 右侧状态与启用计数 ──
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 12

                            Rectangle {
                                Layout.preferredWidth: 38
                                Layout.preferredHeight: 38
                                radius: 9
                                color: gameCard.iconUri !== "" ? "transparent" : Theme.bgSelected
                                border.color: gameCard.iconUri !== "" ? "transparent" : "#bbf7d0"
                                border.width: 1

                                HusText {
                                    anchors.centerIn: parent
                                    visible: gameCard.iconUri === ""
                                    text: gameCard.nameParts.main.charAt(0)
                                    font.pixelSize: 16
                                    font.bold: true
                                    color: Theme.accentStrong
                                }
                                Image {
                                    anchors.fill: parent
                                    visible: gameCard.iconUri !== ""
                                    source: gameCard.iconUri
                                    fillMode: Image.PreserveAspectCrop
                                    sourceSize: Qt.size(
                                        Math.round(38 * Math.max(1, Screen.devicePixelRatio)),
                                        Math.round(38 * Math.max(1, Screen.devicePixelRatio))
                                    )
                                    asynchronous: true
                                    cache: true
                                    smooth: true
                                    mipmap: true
                                }
                            }

                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 2

                                RowLayout {
                                    spacing: 8
                                    HusText {
                                        text: gameCard.nameParts.main
                                        font.pixelSize: root.fsPx(16)
                                        font.bold: true
                                        color: root.cTitle
                                    }
                                    HusTag {
                                        visible: gameCard.nameParts.sub !== ""
                                        text: gameCard.nameParts.sub
                                        tagState: HusTag.State_Default
                                    }
                                }

                                HusText {
                                    visible: !!gameCard.primaryFile
                                    text: gameCard.primaryFile
                                    color: root.cHelp
                                    font.pixelSize: Math.max(11, root.fsPx(11))
                                    elide: Text.ElideMiddle
                                    Layout.fillWidth: true
                                }
                            }

                            HusTag {
                                visible: gameCard.boolCount > 0
                                text: gameCard.enabledCount + " / " + gameCard.boolCount + " 项已启用"
                                tagState: gameCard.enabledCount > 0
                                          ? HusTag.State_Success : HusTag.State_Default
                            }

                            HusTag {
                                visible: gameCard.dirtyCount > 0
                                text: gameCard.dirtyCount + " 项未保存"
                                tagState: HusTag.State_Warning
                            }

                            HusTag {
                                text: gameCard.errorText
                                      ? "异常"
                                      : (gameCard.locked ? "运行中" : "空闲")
                                tagState: gameCard.errorText
                                          ? HusTag.State_Error
                                          : (gameCard.locked ? HusTag.State_Warning : HusTag.State_Processing)
                            }

                            HusButton {
                                objectName: "staminaRunSingleBtn"
                                text: "立即运行"
                                type: HusButton.Type_Primary
                                enabled: !gameCard.locked && !bridge.isRunning
                                         && typeof bridge.runSingleApp === "function"
                                         && !!(gameCard.gameData && gameCard.gameData.app_key)
                                onClicked: {
                                    bridge.runSingleApp(String(gameCard.gameData.app_key || ""), "", false)
                                }
                            }
                        }

                        // ── 1 → 2 → 3 执行阶段指引条（借鉴图 2）──
                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: stageRow.implicitHeight + 14
                            radius: 9
                            color: Theme.bgSurface
                            border.color: Theme.hairline
                            border.width: 1

                            Flow {
                                id: stageRow
                                anchors.left: parent.left
                                anchors.right: parent.right
                                anchors.verticalCenter: parent.verticalCenter
                                anchors.leftMargin: 12
                                anchors.rightMargin: 12
                                spacing: 12

                                Row {
                                    spacing: 6
                                    Rectangle {
                                        width: 18; height: 18; radius: 9
                                        color: Theme.accent
                                        anchors.verticalCenter: parent.verticalCenter
                                        HusText { anchors.centerIn: parent; text: "1"; font.pixelSize: 10; font.bold: true; color: "#ffffff" }
                                    }
                                    HusText {
                                        anchors.verticalCenter: parent.verticalCenter
                                        text: "一条龙任务" + (gameCard.boolCount > 0 ? "（" + gameCard.enabledCount + "/" + gameCard.boolCount + " 已开）" : "")
                                        font.pixelSize: root.fsPx(12)
                                        color: Theme.text
                                    }
                                }
                                HusText { text: "→"; color: Theme.textTertiary; font.pixelSize: 12 }
                                Row {
                                    spacing: 6
                                    Rectangle {
                                        width: 18; height: 18; radius: 9
                                        color: Theme.accent
                                        anchors.verticalCenter: parent.verticalCenter
                                        HusText { anchors.centerIn: parent; text: "2"; font.pixelSize: 10; font.bold: true; color: "#ffffff" }
                                    }
                                    HusText {
                                        anchors.verticalCenter: parent.verticalCenter
                                        text: "刷本与体力参数"
                                        font.pixelSize: root.fsPx(12)
                                        color: Theme.text
                                    }
                                }
                                HusText { text: "→"; color: Theme.textTertiary; font.pixelSize: 12 }
                                Row {
                                    spacing: 6
                                    Rectangle {
                                        width: 18; height: 18; radius: 9
                                        color: Theme.bgSubtle
                                        border.color: Theme.border
                                        border.width: 1
                                        anchors.verticalCenter: parent.verticalCenter
                                        HusText { anchors.centerIn: parent; text: "3"; font.pixelSize: 10; font.bold: true; color: Theme.textSecondary }
                                    }
                                    HusText {
                                        anchors.verticalCenter: parent.verticalCenter
                                        text: "随日常周期流程（月商店 / 周常）"
                                        font.pixelSize: root.fsPx(12)
                                        color: Theme.textSecondary
                                    }
                                    HusText {
                                        anchors.verticalCenter: parent.verticalCenter
                                        text: "去配置 >"
                                        font.pixelSize: root.fsPx(11)
                                        font.bold: true
                                        color: Theme.accent
                                        MouseArea {
                                            anchors.fill: parent
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: root.pageTab = 1
                                        }
                                    }
                                }
                            }
                        }

                        // ── 一条龙任务分组：开关严格 3 等宽列，非布尔项通栏横向 ──
                        ColumnLayout {
                            visible: oneDragonBoolModel.count > 0 || oneDragonOtherModel.count > 0
                            Layout.fillWidth: true
                            spacing: 9

                            SectionHeader {
                                Layout.fillWidth: true
                                titleText: "一条龙任务"
                                helpText: gameCard.oneDragonHelp
                            }

                            GridLayout {
                                visible: oneDragonBoolModel.count > 0
                                Layout.fillWidth: true
                                columns: root.width >= 1060 ? 3 : (root.width >= 740 ? 2 : 1)
                                columnSpacing: 10
                                rowSpacing: 9
                                uniformCellWidths: true

                                Repeater {
                                    model: oneDragonBoolModel
                                    delegate: FieldTile {
                                        ownerCard: gameCard
                                        ownerModel: oneDragonBoolModel
                                        fieldIndex: index
                                        fieldKey: model.fieldKey
                                        labelText: model.label
                                        kind: model.kind
                                        helpText: model.help
                                        optionsJson: model.optionsJson
                                        dependsKey: model.dependsKey
                                        dependsValuesJson: model.dependsValuesJson
                                        allowEmptyFlag: model.allowEmpty !== false
                                        valueText: (model.valueText === null || model.valueText === undefined) ? "" : String(model.valueText)
                                        boolValue: model.boolValue === true
                                        fullWidthFlag: false
                                        readonlyFlag: model.readonly === true
                                        dirtyFlag: model.dirty === true
                                        Layout.fillWidth: true
                                        Layout.fillHeight: true
                                        Layout.preferredWidth: 1
                                    }
                                }
                            }

                            ColumnLayout {
                                visible: oneDragonOtherModel.count > 0
                                Layout.fillWidth: true
                                spacing: 9

                                Repeater {
                                    model: oneDragonOtherModel
                                    delegate: FieldTile {
                                        ownerCard: gameCard
                                        ownerModel: oneDragonOtherModel
                                        fieldIndex: index
                                        fieldKey: model.fieldKey
                                        labelText: model.label
                                        kind: model.kind
                                        helpText: model.help
                                        optionsJson: model.optionsJson
                                        dependsKey: model.dependsKey
                                        dependsValuesJson: model.dependsValuesJson
                                        allowEmptyFlag: model.allowEmpty !== false
                                        valueText: (model.valueText === null || model.valueText === undefined) ? "" : String(model.valueText)
                                        boolValue: model.boolValue === true
                                        fullWidthFlag: true
                                        readonlyFlag: model.readonly === true
                                        dirtyFlag: model.dirty === true
                                        Layout.fillWidth: true
                                    }
                                }
                            }
                        }

                        // ── 刷本 / 体力配置分组：严格 2 等宽列 ──
                        ColumnLayout {
                            visible: staminaModel.count > 0
                            Layout.fillWidth: true
                            Layout.topMargin: (oneDragonBoolModel.count > 0 || oneDragonOtherModel.count > 0) ? 8 : 0
                            spacing: 9

                            SectionHeader {
                                Layout.fillWidth: true
                                titleText: "刷本 / 体力配置"
                                helpText: gameCard.staminaHelp
                            }

                            GridLayout {
                                Layout.fillWidth: true
                                columns: root.width >= 740 ? 2 : 1
                                columnSpacing: 10
                                rowSpacing: 9
                                uniformCellWidths: true

                                Repeater {
                                    model: staminaModel
                                    delegate: FieldTile {
                                        ownerCard: gameCard
                                        ownerModel: staminaModel
                                        fieldIndex: index
                                        fieldKey: model.fieldKey
                                        labelText: model.label
                                        kind: model.kind
                                        helpText: model.help
                                        optionsJson: model.optionsJson
                                        dependsKey: model.dependsKey
                                        dependsValuesJson: model.dependsValuesJson
                                        allowEmptyFlag: model.allowEmpty !== false
                                        valueText: (model.valueText === null || model.valueText === undefined) ? "" : String(model.valueText)
                                        boolValue: model.boolValue === true
                                        fullWidthFlag: false
                                        readonlyFlag: model.readonly === true
                                        dirtyFlag: model.dirty === true
                                        Layout.fillWidth: true
                                        Layout.fillHeight: model.kind !== "bool"
                                        Layout.alignment: model.kind === "bool" ? Qt.AlignVCenter : Qt.AlignTop
                                        Layout.preferredWidth: 1
                                    }
                                }
                            }
                        }
                    }
                }
            }

            // ── 底部固定操作栏：随时可保存或打开配置文件 ──
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: 52
                radius: 10
                color: Theme.bgSurface
                border.color: root.activeDirtyCount > 0 ? "#fde68a" : Theme.border
                border.width: 1

                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 14
                    anchors.rightMargin: 14
                    spacing: 10

                    Rectangle {
                        width: 8
                        height: 8
                        radius: 4
                        color: root.activeDirtyCount > 0
                               ? Theme.warning
                               : (root.activeLocked ? Theme.warning : Theme.accent)
                    }

                    HusText {
                        Layout.fillWidth: true
                        text: root.activeError
                              ? "当前配置读取异常，暂不可保存"
                              : (root.activeLocked
                                 ? "脚本或 GameAuto 任务正在运行中，已锁定写入"
                                 : (root.activeDirtyCount > 0
                                    ? "有 " + root.activeDirtyCount + " 项修改未保存（仅写入改过的字段，保存前自动备份）"
                                    : "当前配置已同步 · 保存前自动备份旧文件"))
                        font.pixelSize: root.fsPx(12)
                        color: (root.activeDirtyCount > 0 || root.activeLocked)
                               ? Theme.warning
                               : (root.activeError ? Theme.danger : Theme.textSecondary)
                        elide: Text.ElideRight
                    }

                    HusButton {
                        visible: root.activeDirtyCount > 0
                        text: "还原修改"
                        type: HusButton.Type_Text
                        enabled: !root.activeLocked && !root.saving
                        onClicked: root.revertActiveGameDrafts()
                    }

                    HusButton {
                        text: "打开配置文件"
                        type: HusButton.Type_Outlined
                        enabled: !!(root.activePrimaryFile || (root.currentConfig && root.currentConfig.primary_file))
                        onClicked: {
                            var key = root.activeGameKey || (root.currentConfig ? root.currentConfig.game_key : "")
                            if (key) bridge.openStaminaConfigFile(key)
                        }
                    }

                    HusButton {
                        text: root.saving
                              ? "保存中..."
                              : (root.activeDirtyCount > 0 ? "保存 (" + root.activeDirtyCount + ")" : "保存")
                        type: HusButton.Type_Primary
                        enabled: !root.activeLocked && !root.saving
                                 && !root.activeError
                                 && root.activeCard !== null
                                 && root.activeDirtyCount > 0
                        onClicked: root.saveGame(root.activeCard, root.activeFieldModel)
                    }
                }
            }
            }
        }

        // ── 随日常自动执行（周期门控流程开关；2026-12-21 从自动化主页迁来）──
        ScrollView {
            visible: root.pageTab === 1
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            contentWidth: availableWidth

            PeriodicFlowSwitchesCard {
                width: parent.width
                uiScale: root.fs
                running: bridge.isRunning
                flows: root.periodicFlows
                externalItems: root.externalPeriodicItems
                onSwitchesChanged: function(payload) {
                    root.applyPeriodicPayload(payload)
                    bridge.savePeriodicSwitches(payload)
                }
                onCloseSwitchesChanged: function(payload) {
                    root.applyPeriodicPayload(payload)
                    bridge.savePeriodicCloseSwitches(payload)
                }
            }
        }
    }

    // ── 内联组件：分组标题（左翡翠竖条 + 标题 + 去重后的组说明 + 细分隔线）──
    component SectionHeader: ColumnLayout {
        property string titleText: ""
        property string helpText: ""
        spacing: 5

        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            Rectangle {
                Layout.preferredWidth: 3
                Layout.preferredHeight: 14
                radius: 2
                color: Theme.accent
            }
            HusText {
                text: titleText
                font.pixelSize: root.fsPx(14)
                font.bold: true
                color: root.cTitle
            }
            HusText {
                visible: !!helpText
                text: helpText
                font.pixelSize: Math.max(11, root.fsPx(11))
                color: Theme.textTertiary
                elide: Text.ElideRight
                Layout.fillWidth: true
            }
        }
        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 1
            color: Theme.hairline
        }
    }

    // ── 内联组件：字段卡片（布尔用 HusSwitch；非布尔支持通栏横向或垂直表单）──
    component FieldTile: Rectangle {
        id: tile
        property var ownerCard: null
        property var ownerModel: null
        property int fieldIndex: -1
        property string fieldKey: ""
        property string labelText: ""
        property string kind: "str"
        property string helpText: ""
        property string optionsJson: "[]"
        property string dependsKey: ""
        property string dependsValuesJson: "[]"
        property bool allowEmptyFlag: true
        property string valueText: ""
        property bool boolValue: false
        property bool fullWidthFlag: false
        property bool readonlyFlag: false
        property bool dirtyFlag: false

        readonly property bool isBool: kind === "bool"
        readonly property bool isLocked: !!(ownerCard && ownerCard.locked)
        readonly property var fieldOptions: JSON.parse(optionsJson || "[]")
        readonly property var dependsValues: JSON.parse(dependsValuesJson || "[]")

        implicitHeight: tileLayout.implicitHeight + 20
        radius: 10
        color: (isBool && boolValue) ? root.cTileOn : root.cTile
        border.color: dirtyFlag
                      ? Theme.warning
                      : ((isBool && boolValue) ? root.cTileOnBorder : root.cBorder)
        border.width: 1
        visible: !ownerCard || (ownerCard.visibilityVersion >= 0
                                && ownerCard.dependencyMet(dependsKey, dependsValues))

        function optionLabelList() {
            var out = []
            for (var i = 0; i < fieldOptions.length; i++) {
                out.push(fieldOptions[i].label || fieldOptions[i].value)
            }
            return out
        }

        function setBool(nextVal) {
            if (!ownerModel || !ownerCard || isLocked || fieldIndex < 0) return
            ownerModel.setProperty(fieldIndex, "boolValue", !!nextVal)
            ownerModel.setProperty(fieldIndex, "dirty", true)
            root.setFieldDraft(ownerCard.gameKey, fieldKey, "", !!nextVal, "bool")
            ownerCard.refreshDirty()
            ownerCard.refreshVisibility()
        }

        function setText(rawVal) {
            if (!ownerModel || !ownerCard || isLocked || fieldIndex < 0) return
            ownerModel.setProperty(fieldIndex, "valueText", rawVal)
            ownerModel.setProperty(fieldIndex, "dirty", true)
            root.setFieldDraft(ownerCard.gameKey, fieldKey, rawVal, false, kind)
            ownerCard.refreshDirty()
            ownerCard.refreshVisibility()
        }

        // 点击整张布尔卡片也可切换开关（位于底层，不拦截 HusSwitch 点击）
        MouseArea {
            anchors.fill: parent
            enabled: tile.isBool && !tile.isLocked
            cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
            onClicked: tile.setBool(!tile.boolValue)
        }

        ColumnLayout {
            id: tileLayout
            anchors.fill: parent
            anchors.leftMargin: 13
            anchors.rightMargin: 13
            anchors.topMargin: 10
            anchors.bottomMargin: 10
            spacing: 4

            // 布尔开关
            RowLayout {
                visible: tile.isBool
                Layout.fillWidth: true
                Layout.alignment: Qt.AlignVCenter
                spacing: 8

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 6
                        HusText {
                            text: tile.labelText
                            font.pixelSize: root.fsPx(13)
                            font.bold: tile.boolValue
                            color: tile.boolValue ? Theme.accentStrong : root.cLabel
                            wrapMode: Text.Wrap
                            Layout.fillWidth: true
                        }
                        StatusPill {
                            visible: tile.dirtyFlag
                            text: "已修改"
                            tone: "warning"
                            showDot: true
                            compact: true
                            fontSize: 10
                        }
                    }
                    HusText {
                        visible: !!tile.helpText
                        text: tile.helpText
                        font.pixelSize: Math.max(11, root.fsPx(11))
                        color: root.cHelp
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }
                }

                HusSwitch {
                    checked: tile.boolValue
                    enabled: !tile.isLocked
                    onClicked: tile.setBool(checked)
                }
            }

            // 非布尔项（fullWidthFlag 时左右横排，否则上下堆叠）
            GridLayout {
                visible: !tile.isBool
                Layout.fillWidth: true
                columns: (tile.fullWidthFlag && root.width >= 760) ? 2 : 1
                columnSpacing: 16
                rowSpacing: 4

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 6
                        HusText {
                            text: tile.labelText
                            font.pixelSize: root.fsPx(13)
                            font.bold: tile.fullWidthFlag
                            color: root.cLabel
                            wrapMode: Text.Wrap
                            Layout.fillWidth: true
                        }
                        StatusPill {
                            visible: tile.dirtyFlag
                            text: "已修改"
                            tone: "warning"
                            showDot: true
                            compact: true
                            fontSize: 10
                        }
                    }
                    HusText {
                        visible: !!tile.helpText
                        text: tile.helpText
                        font.pixelSize: Math.max(11, root.fsPx(11))
                        color: root.cHelp
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }
                }

                Item {
                    Layout.fillWidth: !(tile.fullWidthFlag && root.width >= 760)
                    Layout.preferredWidth: (tile.fullWidthFlag && root.width >= 760)
                                           ? Math.round(280 * root.fs) : -1
                    implicitHeight: controlCol.implicitHeight

                    ColumnLayout {
                        id: controlCol
                        anchors.fill: parent
                        spacing: 0

                        HusText {
                            visible: tile.readonlyFlag
                            text: tile.valueText || "（无）"
                            font.pixelSize: root.fsPx(12)
                            color: root.cLabel
                            wrapMode: Text.Wrap
                            Layout.fillWidth: true
                        }

                        HusSelect {
                            id: fieldSelect
                            visible: !tile.readonlyFlag && tile.kind !== "list" && tile.fieldOptions.length > 0
                            Layout.fillWidth: true
                            enabled: !tile.isLocked
                            clearEnabled: false
                            textRole: "label"
                            model: ListModel { id: optionModel }
                            property bool optionsReady: false
                            property string sourceValue: tile.valueText

                            function syncSelection() {
                                if (!optionsReady) return
                                var cur = String(sourceValue === null || sourceValue === undefined ? "" : sourceValue)
                                var idx = -1
                                for (var j = 0; j < optionModel.count; j++) {
                                    if (String(optionModel.get(j).value) === cur) {
                                        idx = j
                                        break
                                    }
                                }
                                if (idx < 0 && cur.length > 0) {
                                    optionModel.append({ label: cur, value: cur })
                                    idx = optionModel.count - 1
                                } else if (idx < 0 && tile.allowEmptyFlag) {
                                    optionModel.append({ label: "(空/保持当前)", value: "" })
                                    idx = optionModel.count - 1
                                }
                                currentIndex = idx >= 0 ? idx : (optionModel.count > 0 ? 0 : -1)
                            }

                            onSourceValueChanged: {
                                if (optionsReady) syncSelection()
                            }

                            Component.onCompleted: {
                                for (var i = 0; i < tile.fieldOptions.length; i++) {
                                    optionModel.append({
                                        label: tile.fieldOptions[i].label || tile.fieldOptions[i].value,
                                        value: tile.fieldOptions[i].value
                                    })
                                }
                                optionsReady = true
                                syncSelection()
                                Qt.callLater(syncSelection)
                            }
                            onActivated: function (index) {
                                var item = optionModel.get(index)
                                var raw = (item.value === undefined ? item.label : item.value)
                                tile.setText(raw)
                            }
                        }

                        HusInput {
                            visible: !tile.readonlyFlag
                                     && (tile.kind === "list" || tile.fieldOptions.length === 0)
                            Layout.fillWidth: true
                            enabled: !tile.isLocked
                            placeholderText: tile.kind === "int"
                                             ? "整数"
                                             : (tile.kind === "list"
                                                ? (tile.fieldOptions.length > 0
                                                   ? "逗号分隔；可选: " + tile.optionLabelList().join(" / ")
                                                   : "逗号分隔")
                                                : "")
                            Component.onCompleted: text = tile.valueText
                            onTextEdited: tile.setText(text)
                        }
                    }
                }
            }
        }
    }
}
