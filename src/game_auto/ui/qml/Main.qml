import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import HuskarUI.Basic
import "components"

HusWindow {
    id: mainWindow
    objectName: "mainWindow"

    width: 1400
    height: 900
    minimumWidth: 860
    minimumHeight: 600

    title: "游戏自动化助手"
    color: Theme.bgApp

    // 全局字体缩放系数：窗口 1400px 时为 1.0，范围 [0.8, 1.25]
    property real fontScale: Math.max(0.8, Math.min(1.25, width / 1400))

    // ── 全局命令面板与跨页深链状态 ──
    property bool commandPaletteOpen: false
    property string pendingStaminaAppKey: ""
    property int pendingStaminaTab: -1
    property var cachedAppItems: []

    // ── 活动强提醒弹窗状态 ──
    property bool activityModalOpen: false
    property var activityReminderDoc: ({})

    function applyActivityReminderJson(jsonStr) {
        try { mainWindow.activityReminderDoc = JSON.parse(jsonStr || "{}") }
        catch (e) { mainWindow.activityReminderDoc = ({}) }
    }

    function applyAppListJson(jsonStr) {
        try {
            var parsed = JSON.parse(jsonStr || "[]")
            mainWindow.cachedAppItems = Array.isArray(parsed) ? parsed : []
        } catch (e) {
            mainWindow.cachedAppItems = []
        }
    }

    // 跨页跳转到「一条龙配置」的指定游戏或指定页签（tabIdx: 0=游戏配置, 1=周期流程）
    function openStaminaConfigFor(appKey, tabIdx) {
        var keyStr = String(appKey || "")
        var tabVal = (tabIdx === 0 || tabIdx === 1) ? tabIdx : -1
        mainWindow.pendingStaminaAppKey = keyStr
        mainWindow.pendingStaminaTab = tabVal
        if (staminaConfigLoader.item && typeof staminaConfigLoader.item.applyPendingTarget === "function") {
            staminaConfigLoader.item.applyPendingTarget(keyStr, tabVal)
            mainWindow.pendingStaminaAppKey = ""
            mainWindow.pendingStaminaTab = -1
        }
        bridge.switchView("stamina_config")
    }

    function handleCommandAction(actionId) {
        if (actionId === "run_all") {
            if (typeof bridge.runPendingApps === "function") {
                bridge.switchView("automation")
                bridge.runPendingApps(false, false)
            }
        } else if (actionId === "run_pending") {
            if (typeof bridge.runPendingApps === "function") {
                bridge.runPendingApps(false, false)
            }
        } else if (actionId === "run_sign") {
            if (typeof bridge.runAllStartupSign === "function") {
                bridge.runAllStartupSign()
            }
        } else if (actionId === "refresh_daily") {
            bridge.loadDailyProgress()
            if (typeof bridge.loadOverviewSnapshot === "function") {
                bridge.loadOverviewSnapshot()
            }
        } else if (actionId === "stop_run") {
            bridge.stopAutomation()
        } else if (actionId === "open_config") {
            bridge.openConfigFile()
        } else if (actionId === "open_logs") {
            bridge.openLogDir()
        }
    }

    // ── 分层导航配置（单一真相，同时供侧栏与 Ctrl+K 命令面板消费）──
    readonly property var navGroups: [
        {
            title: "核心",
            items: [
                { key: "automation",     label: "总览",       iconSource: HusIcon.HomeOutlined,          keywords: "zonglan overview home shouye" },
                { key: "stamina_config", label: "一条龙配置", iconSource: HusIcon.CheckSquareOutlined,   keywords: "yitiaolong peizhi stamina config renwu" },
                { key: "activities",     label: "专项与活动", iconSource: HusIcon.FlagOutlined,          keywords: "huodong zhuanxiang activities bell tixing" },
                { key: "run_console",    label: "运行与日志", iconSource: HusIcon.CodeOutlined,          keywords: "yunxing rizhi console log queue dingshi" }
            ]
        },
        {
            title: "数据",
            items: [
                { key: "daily",           label: "每日进度",       iconSource: HusIcon.CalendarOutlined,    keywords: "meiri jindu daily progress" },
                { key: "gacha",           label: "抽卡记录",       iconSource: HusIcon.GiftOutlined,        keywords: "chouka gacha record" },
                { key: "wuwa",            label: "鸣潮专项",       iconSource: HusIcon.ThunderboltOutlined, keywords: "mingchao wuwa kujiequ" },
                { key: "endfield_center", label: "终末地数据中心", iconSource: HusIcon.CloudServerOutlined, keywords: "zhongmodi endfield skland" },
                { key: "tajiduo",         label: "塔吉多签到",     iconSource: HusIcon.CheckCircleOutlined, keywords: "yihuan nte tajiduo qiandao" }
            ]
        },
        {
            title: "工具",
            items: [
                { key: "wool",           label: "薅羊毛集合", iconSource: HusIcon.WalletOutlined,      keywords: "haoyangmao wool fuli" },
                { key: "tool_manager",   label: "脚本管理",   iconSource: HusIcon.AppstoreOutlined,    keywords: "jiaoben script tool install update" },
                { key: "disk_manager",   label: "磁盘管理",   iconSource: HusIcon.HddOutlined,         keywords: "cipan disk space size" },
                { key: "click_sequence", label: "点击录制",   iconSource: HusIcon.VideoCameraOutlined, keywords: "dianji luzhi click sequence" }
            ]
        }
    ]

    readonly property var bottomNavItems: [
        { key: "webui",        label: "WebUI 远程", iconSource: HusIcon.LinkOutlined,    group: "系统", keywords: "webui remote yuancheng" },
        { key: "setup_wizard", label: "路径配置",   iconSource: HusIcon.SettingOutlined, group: "系统", keywords: "lujing setup wizard path settings shezhi" }
    ]

    readonly property var flatNavItems: {
        var out = []
        for (var g = 0; g < navGroups.length; g++) {
            var grp = navGroups[g]
            for (var i = 0; i < grp.items.length; i++) {
                var it = grp.items[i]
                out.push({
                    key: it.key,
                    label: it.label,
                    group: grp.title,
                    iconSource: it.iconSource,
                    keywords: it.keywords || ""
                })
            }
        }
        for (var j = 0; j < bottomNavItems.length; j++) {
            out.push(bottomNavItems[j])
        }
        return out
    }

    // ── 视图懒加载标志：切到过一次后保持 active，避免状态丢失 ──
    property bool woolEverLoaded: false
    property bool dailyEverLoaded: false
    property bool gachaEverLoaded: false
    property bool wuwaEverLoaded: false
    property bool tajiduoEverLoaded: false
    property bool activitiesEverLoaded: false
    property bool endfieldCenterEverLoaded: false
    property bool setupWizardEverLoaded: false
    property bool clickSequenceEverLoaded: false
    property bool webUIEverLoaded: false
    property bool toolManagerEverLoaded: false
    property bool diskManagerEverLoaded: false
    property bool staminaConfigEverLoaded: false
    property bool runConsoleEverLoaded: false

    // ── 重页面内存回收（2026-11-01）──
    // 只挑重页面（每日/抽卡/鸣潮/一条龙配置），延迟 3 分钟后释放非当前页。
    // 任务运行中不释放：DailyView 有轮询、GachaView 可能在导入，销毁会中断。
    property int viewReleaseDelayMs: 180000

    function touchViewActivity() {
        viewReleaseTimer.restart()
    }

    function releaseInactiveHeavyViews() {
        if (viewReleaseDelayMs <= 0) return   // 0 = 关闭回收
        if (bridge.isRunning) {
            viewReleaseTimer.restart()
            return
        }
        var cur = bridge.currentView
        if (cur !== "daily") dailyEverLoaded = false
        if (cur !== "gacha") gachaEverLoaded = false
        if (cur !== "wuwa") wuwaEverLoaded = false
        if (cur !== "stamina_config") staminaConfigEverLoaded = false
    }

    Timer {
        id: viewReleaseTimer
        interval: mainWindow.viewReleaseDelayMs
        repeat: false
        onTriggered: mainWindow.releaseInactiveHeavyViews()
    }

    // 全局 Ctrl+K 命令面板快捷键
    Shortcut {
        sequence: "Ctrl+K"
        context: Qt.WindowShortcut
        onActivated: mainWindow.commandPaletteOpen = !mainWindow.commandPaletteOpen
    }

    // ── 性能优先：默认关闭 Mica/Acrylic 毛玻璃（5700X 切页卡顿），仅保留主题色 ──
    Component.onCompleted: {
        HusTheme.installThemePrimaryColorBase("#059669")
        HusTheme.installThemePrimaryRadiusBase(8)
        HusTheme.installThemeColorTextBase("#18181b|#f4f4f5")
        HusTheme.installThemeColorBgBase("#ffffff|#181818")
        HusTheme.installComponentToken("HusCard", "colorBorder", "#ececee")
        mainWindow.applyActivityReminderJson(bridge.activityReminderJson)
        mainWindow.applyAppListJson(bridge.appListJson)
    }

    // ── Toast & activity reminder signal handlers ──────────────────
    Connections {
        target: bridge
        function onToastRequested(message, color) {
            if (color === "#dc2626" || color === "#b04b44") {
                globalNotification.error("提示", message)
            } else if (color === "#d97706" || color === "#b66f1f") {
                globalNotification.warning("提示", message)
            } else if (color === "#16a34a" || color === "#2f7d4a") {
                globalNotification.success("提示", message)
            } else {
                globalNotification.info("提示", message)
            }
        }
        function onActivityReminderChanged(jsonStr) {
            mainWindow.applyActivityReminderJson(jsonStr)
            if (mainWindow.activityModalOpen && bridge.activityAlertCount <= 0) {
                mainWindow.activityModalOpen = false
            }
        }
        function onActivityReminderModalRequested(jsonStr) {
            mainWindow.applyActivityReminderJson(jsonStr)
            mainWindow.activityModalOpen = true
        }
        function onAppListChanged(jsonStr) {
            mainWindow.applyAppListJson(jsonStr)
        }
    }

    // ── 侧栏导航项内联组件 ──
    component SidebarNavItem: Rectangle {
        id: navItem
        property var itemData: ({})
        readonly property string itemKey: String((itemData && itemData.key) || "")
        readonly property bool selected: bridge.currentView === itemKey || (itemKey === "automation" && bridge.currentView === "")

        Layout.fillWidth: true
        Layout.preferredHeight: 36
        radius: 8
        color: selected ? Theme.bgSelected : (navMouse.containsMouse ? "#efeff2" : "transparent")

        // 选中态左侧翡翠竖条
        Rectangle {
            anchors.left: parent.left
            anchors.leftMargin: 3
            anchors.verticalCenter: parent.verticalCenter
            width: 3
            height: 18
            radius: 2
            color: Theme.accent
            visible: navItem.selected
        }

        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 12
            anchors.rightMargin: 10
            spacing: 9

            HusIconText {
                iconSource: navItem.itemData.iconSource || HusIcon.RightOutlined
                iconSize: 15
                color: navItem.selected ? Theme.accentStrong : Theme.textSecondary
            }

            HusText {
                Layout.fillWidth: true
                text: navItem.itemData.label || ""
                font.pixelSize: 13
                font.bold: navItem.selected
                color: navItem.selected ? Theme.accentStrong : Theme.text
                elide: Text.ElideRight
            }

            // 运行控制台运行态指示圆点
            Rectangle {
                visible: navItem.itemKey === "run_console" && bridge.isRunning
                implicitWidth: 8
                implicitHeight: 8
                radius: 4
                color: Theme.info
            }

            // 「专项与活动」临期数字角标（保持既有 objectName 契约）
            Rectangle {
                objectName: navItem.itemKey === "activities" ? "activitiesNavBadge" : ""
                visible: navItem.itemKey === "activities" && bridge.activityAlertCount > 0
                implicitWidth: Math.max(18, actNavBadgeText.implicitWidth + 10)
                implicitHeight: 18
                radius: 9
                color: bridge.activityUrgentCount > 0 ? Theme.danger : Theme.warning

                HusText {
                    id: actNavBadgeText
                    anchors.centerIn: parent
                    text: bridge.activityAlertCount > 99 ? "99+" : String(bridge.activityAlertCount)
                    font.pixelSize: 10
                    font.bold: true
                    color: "#ffffff"
                }
            }
        }

        MouseArea {
            id: navMouse
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: bridge.switchView(navItem.itemKey)
        }
    }

    // ── Global notification overlay ───────────────────────────────
    // 必须给出非零尺寸（铺满标题栏下方的内容区）：HusNotification 内部按
    // control.width 算通知宽度（Math.min(300, width - padding)）。只写 top/right
    // 锚点时 Item 宽高为 0 → 内层 RowLayout 宽 -24、内容 clip 掉，所有 toast
    // 都不可见（2026-12-27 用户实报「点了没反应」）。
    HusNotification {
        id: globalNotification
        anchors.top: mainWindow.captionBar.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        position: HusNotification.Position_TopRight
        z: 999
    }

    // ── Root layout: sidebar + content (避开 captionBar) ─────────
    RowLayout {
        anchors.top: mainWindow.captionBar.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        spacing: 0

        // ==== 分层 SIDEBAR ====
        Rectangle {
            Layout.fillHeight: true
            Layout.preferredWidth: 236
            color: Theme.bgSidebar

            ColumnLayout {
                anchors.fill: parent
                spacing: 0

                // 品牌区
                Item {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 62

                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 16
                        anchors.rightMargin: 14
                        spacing: 10

                        Rectangle {
                            Layout.preferredWidth: 34
                            Layout.preferredHeight: 34
                            radius: 9
                            gradient: Gradient {
                                GradientStop { position: 0; color: "#10b981" }
                                GradientStop { position: 1; color: "#047857" }
                            }
                            HusText {
                                anchors.centerIn: parent
                                text: "G"
                                color: "#ffffff"
                                font.pixelSize: 18
                                font.bold: true
                            }
                        }

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 0
                            HusText {
                                text: "GameAuto"
                                font.pixelSize: 15
                                font.bold: true
                                color: Theme.text
                            }
                            HusText {
                                text: bridge.isRunning ? "任务执行中…" : "游戏自动化助手"
                                font.pixelSize: 11
                                color: bridge.isRunning ? Theme.accent : Theme.textSecondary
                                elide: Text.ElideRight
                            }
                        }

                        Rectangle {
                            implicitWidth: 8
                            implicitHeight: 8
                            radius: 4
                            color: bridge.isRunning ? Theme.info : Theme.success
                        }
                    }
                }

                // Ctrl+K 全局搜索触发条
                Rectangle {
                    id: sidebarSearchTrigger
                    objectName: "sidebarSearchTrigger"
                    Layout.fillWidth: true
                    Layout.leftMargin: 12
                    Layout.rightMargin: 12
                    Layout.bottomMargin: 10
                    Layout.preferredHeight: 34
                    radius: 8
                    color: searchTriggerMouse.containsMouse ? Theme.bgSurface : "#f0f1f4"
                    border.color: searchTriggerMouse.containsMouse ? Theme.borderStrong : Theme.border
                    border.width: 1

                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 10
                        anchors.rightMargin: 8
                        spacing: 6

                        HusIconText {
                            iconSource: HusIcon.SearchOutlined
                            iconSize: 13
                            color: Theme.textSecondary
                        }
                        HusText {
                            Layout.fillWidth: true
                            text: "搜索功能、游戏、操作"
                            font.pixelSize: 12
                            color: Theme.textSecondary
                            elide: Text.ElideRight
                        }
                        Rectangle {
                            implicitWidth: kbdText.implicitWidth + 10
                            implicitHeight: 19
                            radius: 4
                            color: Theme.bgSurface
                            border.color: Theme.border
                            border.width: 1

                            HusText {
                                id: kbdText
                                anchors.centerIn: parent
                                text: "Ctrl K"
                                font.pixelSize: 10
                                font.bold: true
                                color: Theme.textTertiary
                            }
                        }
                    }

                    MouseArea {
                        id: searchTriggerMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: mainWindow.commandPaletteOpen = true
                    }
                }

                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 1
                    color: Theme.hairline
                }

                // 主导航分组（支持小屏滚动）
                ScrollView {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    clip: true
                    contentWidth: availableWidth

                    ColumnLayout {
                        width: parent.width
                        spacing: 2

                        Item { Layout.preferredHeight: 8 }

                        Repeater {
                            model: mainWindow.navGroups

                            delegate: ColumnLayout {
                                required property var modelData
                                Layout.fillWidth: true
                                Layout.leftMargin: 10
                                Layout.rightMargin: 10
                                Layout.bottomMargin: 8
                                spacing: 2

                                HusText {
                                    Layout.leftMargin: 10
                                    Layout.bottomMargin: 2
                                    text: modelData.title || ""
                                    font.pixelSize: 11
                                    font.bold: true
                                    color: Theme.textTertiary
                                }

                                Repeater {
                                    model: modelData.items || []
                                    delegate: SidebarNavItem {
                                        required property var modelData
                                        itemData: modelData
                                    }
                                }
                            }
                        }

                        Item { Layout.preferredHeight: 8 }
                    }
                }

                // 底部固定系统区
                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 1
                    color: Theme.hairline
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.leftMargin: 10
                    Layout.rightMargin: 10
                    Layout.topMargin: 8
                    Layout.bottomMargin: 10
                    spacing: 2

                    Repeater {
                        model: mainWindow.bottomNavItems
                        delegate: SidebarNavItem {
                            required property var modelData
                            itemData: modelData
                        }
                    }
                }
            }
        }

        // ==== DIVIDER ====
        Rectangle {
            Layout.fillHeight: true
            Layout.preferredWidth: 1
            color: Theme.hairline
        }

        // ==== CONTENT AREA ====
        Item {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.margins: 18

            Loader {
                id: automationLoader
                anchors.fill: parent
                active: true
                asynchronous: true
                visible: bridge.currentView === "automation" || bridge.currentView === ""
                source: "views/AutomationView.qml"
            }
            Loader {
                id: runConsoleLoader
                objectName: "runConsoleLoader"
                anchors.fill: parent
                asynchronous: true
                active: bridge.currentView === "run_console" || mainWindow.runConsoleEverLoaded
                visible: bridge.currentView === "run_console"
                source: "views/RunConsoleView.qml"
                onLoaded: mainWindow.runConsoleEverLoaded = true
            }
            Loader {
                id: woolLoader
                anchors.fill: parent
                asynchronous: true
                active: bridge.currentView === "wool" || mainWindow.woolEverLoaded
                visible: bridge.currentView === "wool"
                source: "views/WoolView.qml"
                onLoaded: mainWindow.woolEverLoaded = true
            }
            Loader {
                id: staminaConfigLoader
                objectName: "staminaConfigLoader"
                anchors.fill: parent
                asynchronous: true
                active: bridge.currentView === "stamina_config" || mainWindow.staminaConfigEverLoaded
                visible: bridge.currentView === "stamina_config"
                source: "views/StaminaConfigView.qml"
                onLoaded: mainWindow.staminaConfigEverLoaded = true
                onVisibleChanged: mainWindow.touchViewActivity()
            }
            Loader {
                id: dailyLoader
                objectName: "dailyLoader"
                anchors.fill: parent
                asynchronous: true
                active: bridge.currentView === "daily" || mainWindow.dailyEverLoaded
                visible: bridge.currentView === "daily"
                source: "views/DailyView.qml"
                onLoaded: mainWindow.dailyEverLoaded = true
                onVisibleChanged: mainWindow.touchViewActivity()
            }
            Loader {
                id: gachaLoader
                objectName: "gachaLoader"
                anchors.fill: parent
                asynchronous: true
                active: bridge.currentView === "gacha" || mainWindow.gachaEverLoaded
                visible: bridge.currentView === "gacha"
                source: "views/GachaView.qml"
                onLoaded: mainWindow.gachaEverLoaded = true
                onVisibleChanged: mainWindow.touchViewActivity()
            }
            Loader {
                id: wuwaLoader
                objectName: "wuwaLoader"
                anchors.fill: parent
                asynchronous: true
                active: bridge.currentView === "wuwa" || mainWindow.wuwaEverLoaded
                visible: bridge.currentView === "wuwa"
                source: "views/WuwaView.qml"
                onLoaded: mainWindow.wuwaEverLoaded = true
                onVisibleChanged: mainWindow.touchViewActivity()
            }
            Loader {
                id: tajiduoLoader
                anchors.fill: parent
                asynchronous: true
                active: bridge.currentView === "tajiduo" || mainWindow.tajiduoEverLoaded
                visible: bridge.currentView === "tajiduo"
                source: "views/TajiduoView.qml"
                onLoaded: mainWindow.tajiduoEverLoaded = true
            }
            Loader {
                id: activitiesLoader
                anchors.fill: parent
                asynchronous: true
                active: bridge.currentView === "activities" || mainWindow.activitiesEverLoaded
                visible: bridge.currentView === "activities"
                source: "views/ActivitiesView.qml"
                onLoaded: mainWindow.activitiesEverLoaded = true
            }
            Loader {
                id: endfieldCenterLoader
                anchors.fill: parent
                asynchronous: true
                active: bridge.currentView === "endfield_center" || mainWindow.endfieldCenterEverLoaded
                visible: bridge.currentView === "endfield_center"
                source: "views/EndfieldCenterView.qml"
                onLoaded: mainWindow.endfieldCenterEverLoaded = true
            }
            Loader {
                id: clickSequenceLoader
                anchors.fill: parent
                active: bridge.currentView === "click_sequence" || mainWindow.clickSequenceEverLoaded
                visible: bridge.currentView === "click_sequence"
                source: "views/ClickSequenceView.qml"
                onLoaded: mainWindow.clickSequenceEverLoaded = true
            }
            Loader {
                id: setupWizardLoader
                anchors.fill: parent
                asynchronous: true
                active: bridge.currentView === "setup_wizard" || mainWindow.setupWizardEverLoaded
                visible: bridge.currentView === "setup_wizard"
                source: "views/SetupWizardView.qml"
                onLoaded: mainWindow.setupWizardEverLoaded = true
            }
            Loader {
                id: toolManagerLoader
                anchors.fill: parent
                asynchronous: true
                active: bridge.currentView === "tool_manager" || mainWindow.toolManagerEverLoaded
                visible: bridge.currentView === "tool_manager"
                source: "views/ToolManagerView.qml"
                onLoaded: mainWindow.toolManagerEverLoaded = true
            }
            Loader {
                id: diskManagerLoader
                anchors.fill: parent
                asynchronous: true
                active: bridge.currentView === "disk_manager" || mainWindow.diskManagerEverLoaded
                visible: bridge.currentView === "disk_manager"
                source: "views/DiskManagerView.qml"
                onLoaded: mainWindow.diskManagerEverLoaded = true
            }
            Loader {
                id: webUILoader
                anchors.fill: parent
                asynchronous: true
                active: bridge.currentView === "webui" || mainWindow.webUIEverLoaded
                visible: bridge.currentView === "webui"
                source: "views/WebUISettingsView.qml"
                onLoaded: mainWindow.webUIEverLoaded = true
            }
        }
    }

    // ── Ctrl+K 全局命令面板 ──
    CommandPalette {
        open: mainWindow.commandPaletteOpen
        navItems: mainWindow.flatNavItems
        appItems: mainWindow.cachedAppItems
        onClosed: mainWindow.commandPaletteOpen = false
        onNavigateRequested: function(viewKey) { bridge.switchView(viewKey) }
        onOpenGameConfigRequested: function(appKey) { mainWindow.openStaminaConfigFor(appKey, 0) }
        onRunSingleRequested: function(appKey, scriptChoice) {
            if (typeof bridge.runSingleApp === "function") {
                bridge.switchView("run_console")
                bridge.runSingleApp(appKey, scriptChoice, false)
            }
        }
        onActionRequested: function(actionId) { mainWindow.handleCommandAction(actionId) }
    }

    // ── 活动强提醒全局弹窗（覆盖全窗口，需手动确认/处理）──
    ActivityReminderModal {
        open: mainWindow.activityModalOpen
        reminderData: mainWindow.activityReminderDoc
        onClosed: mainWindow.activityModalOpen = false
        onSnoozeToday: {
            bridge.snoozeActivityReminderToday()
            mainWindow.activityModalOpen = false
        }
        onGoToActivities: {
            mainWindow.activityModalOpen = false
            bridge.switchView("activities")
        }
        onIgnoreItem: function(key) {
            bridge.ignoreActivity(key)
        }
        onOpenUrl: function(url) {
            bridge.openActivityUrl(url)
        }
    }
}
