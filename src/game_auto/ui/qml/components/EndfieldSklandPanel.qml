import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import HuskarUI.Basic

// 终末地森空岛数据面板（分区渲染）
//
// 数据来源：clients/skendfield_data.build_endfield_snapshot() 产出的 snapshot，
// 由 bridge 的 endfield_query_result.data.snapshot 推过来。**所有中文标签、
// 百分比、本地时间串都在 Python 侧算好**，这里只做 Repeater 铺格子——不然
// "取数 + 百分比 + 时间格式化"要在 8 个分区里各写一遍。
//
// 分区（section）：
//   overview  便笺总览：昵称/等级/体力/每日活跃/周任务/电台/信用点/成就/干员
//   chars     干员练度列表
//   spaceship 帝江号舱室
//   domain    地区建设（据点资金 + 采集探索进度）
//   achieve   成就奖章
//   season    赛季挑战（战争回响 + 独立硬核）
//   sign      签到日历
//
// 用法：放进一个 Rectangle 里，父级用 Layout.preferredHeight: panel.implicitHeight + 16
// （本组件是 ColumnLayout，implicitHeight 由布局算好；不要再给子项写死 height）。
ColumnLayout {
    id: panel
    property var snap: ({})
    property string section: "overview"
    readonly property real fs: Application.window ? Application.window.fontScale : 1

    readonly property var profile: panel.snap.profile || ({})
    readonly property var metrics: panel.snap.metrics || []
    readonly property var chars: panel.snap.chars || ({})
    readonly property var spaceship: panel.snap.spaceship || ({})
    readonly property var domains: panel.snap.domains || []
    readonly property var achieve: panel.snap.achieve || ({})
    readonly property var season: panel.snap.season || ({})
    readonly property var attendance: panel.snap.attendance || ({})
    readonly property var sign: panel.snap.sign || ({})
    readonly property bool hasData: !!(panel.profile && panel.profile.name)

    spacing: 10

    // 中文小字在窄窗口下会被 fontScale 压到 9px 糊掉，下限钉在 11px
    function fsPx(base) { return Math.max(11, Math.round(base * panel.fs)) }

    function toneColor(tone) {
        if (tone === "ok") return "#16a34a"
        if (tone === "warn") return "#d97706"
        if (tone === "muted") return "#71717a"
        return "#2563eb"
    }

    function rarityColor(rarity) {
        if (rarity >= 6) return "#d97706"
        if (rarity >= 5) return "#a855f7"
        if (rarity >= 4) return "#3b82f6"
        return "#71717a"
    }

    // 干员条目的一行副标题：精英化/潜能/职业/武器
    function charSub(item) {
        var parts = []
        if (item.evolve) parts.push("精英" + item.evolve)
        if (item.potential) parts.push("潜" + item.potential)
        if (item.profession) parts.push(item.profession)
        if (item.weapon) parts.push(item.weapon + (item.weapon_level ? " Lv" + item.weapon_level : ""))
        return parts.join(" · ")
    }

    // 地图条目的一行采集进度："宝箱 22/107 · 谜题 14/43"
    function mapText(map) {
        var parts = []
        var list = map.parts || []
        for (var i = 0; i < list.length; i++) {
            parts.push(list[i].label + " " + list[i].cur + "/" + list[i].total)
        }
        return parts.join(" · ")
    }

    // ── 空态 ────────────────────────────────────────────────────────
    HusText {
        Layout.fillWidth: true
        visible: !panel.hasData
        text: "暂无森空岛数据：点上方「查询每日数据（森空岛）」拉一次（复用下方签到 Token）"
        font.pixelSize: panel.fsPx(12)
        color: "#a1a1aa"
        wrapMode: Text.Wrap
    }

    // ── 角色头部（所有分区共用）────────────────────────────────────
    RowLayout {
        Layout.fillWidth: true
        visible: panel.hasData
        spacing: 10

        Rectangle {
            width: 46
            height: 46
            radius: 23
            color: "#f4f4f5"
            clip: true

            Image {
                anchors.fill: parent
                source: panel.profile.avatar || ""
                visible: !!panel.profile.avatar
                fillMode: Image.PreserveAspectCrop
                asynchronous: true
                cache: true
            }
            HusText {
                anchors.centerIn: parent
                visible: !panel.profile.avatar
                text: (panel.profile.name || "?").charAt(0)
                font.pixelSize: panel.fsPx(16)
                font.bold: true
                color: "#71717a"
            }
        }

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 4

            RowLayout {
                Layout.fillWidth: true
                spacing: 8

                HusText {
                    text: panel.profile.name || "未知角色"
                    font.pixelSize: panel.fsPx(18)
                    font.bold: true
                    color: "#18181b"
                }
                SklandTag {
                    visible: panel.profile.level !== null && panel.profile.level !== undefined
                    text: "Lv." + panel.profile.level
                    tone: "warn"
                }
                SklandTag {
                    visible: panel.profile.world_level !== null && panel.profile.world_level !== undefined
                    text: "世界 Lv." + panel.profile.world_level
                    tone: "info"
                }
                SklandTag {
                    visible: !!panel.profile.server
                    // 空串也要兜住：snap 初始为 {} 时这里拿到 undefined，赋给
                    // SklandTag.text(QString) 会在控制台刷 "Unable to assign [undefined]"
                    text: panel.profile.server || ""
                    tone: "info"
                }
                Item { Layout.fillWidth: true }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 10

                HusText {
                    text: "UID " + (panel.profile.role_id || panel.snap.uid || "-")
                    font.pixelSize: panel.fsPx(11)
                    color: "#a1a1aa"
                }
                HusText {
                    visible: !!panel.profile.last_login_text
                    text: "上次登录 " + panel.profile.last_login_text
                    font.pixelSize: panel.fsPx(11)
                    color: "#a1a1aa"
                }
                HusText {
                    visible: !!panel.profile.created_text
                    text: "创建 " + panel.profile.created_text
                    font.pixelSize: panel.fsPx(11)
                    color: "#a1a1aa"
                }
                Item { Layout.fillWidth: true }
                HusText {
                    visible: !!panel.snap.generated_text
                    text: "游戏数据时间 " + panel.snap.generated_text
                    font.pixelSize: panel.fsPx(11)
                    color: "#d4d4d8"
                }
            }
        }
    }

    // ══ 分区：便笺总览 ══════════════════════════════════════════════
    ColumnLayout {
        Layout.fillWidth: true
        visible: panel.hasData && panel.section === "overview"
        spacing: 10

        GridLayout {
            Layout.fillWidth: true
            columns: 4
            rowSpacing: 8
            columnSpacing: 8

            Repeater {
                model: panel.metrics

                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 82
                    color: "#fafafa"
                    radius: 6
                    border.color: "#ececee"
                    border.width: 1

                    ColumnLayout {
                        anchors.fill: parent
                        anchors.margins: 10
                        spacing: 3

                        HusText {
                            text: modelData.label || ""
                            font.pixelSize: panel.fsPx(11)
                            color: "#a1a1aa"
                            Layout.fillWidth: true
                            elide: Text.ElideRight
                        }
                        HusText {
                            text: modelData.value || "-"
                            font.pixelSize: panel.fsPx(19)
                            font.bold: true
                            color: "#18181b"
                            Layout.fillWidth: true
                            elide: Text.ElideRight
                        }
                        SklandProgressBar {
                            Layout.fillWidth: true
                            visible: modelData.pct !== null && modelData.pct !== undefined
                            ratio: (modelData.pct || 0) / 100
                            barColor: panel.toneColor(modelData.tone)
                        }
                        HusText {
                            text: modelData.sub || ""
                            font.pixelSize: panel.fsPx(10)
                            color: panel.toneColor(modelData.tone)
                            Layout.fillWidth: true
                            elide: Text.ElideRight
                        }
                    }
                }
            }
        }

        // 主线任务（接口只在有进度时给描述）
        HusText {
            Layout.fillWidth: true
            visible: !!panel.profile.main_mission
            text: "主线：" + (panel.profile.main_mission || "")
            font.pixelSize: panel.fsPx(12)
            color: "#2563eb"
            wrapMode: Text.Wrap
        }

        // 签到摘要：本期签到格子 + 本地记录的最近签到结果
        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: signSummary.implicitHeight + 18
            color: "#fafafa"
            radius: 6
            border.color: "#ececee"
            border.width: 1

            ColumnLayout {
                id: signSummary
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: 9
                spacing: 6

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8

                    HusText {
                        text: "本期签到"
                        font.pixelSize: panel.fsPx(12)
                        font.bold: true
                        color: "#18181b"
                    }
                    SklandTag {
                        visible: panel.attendance.cycle_total > 0
                        text: panel.attendance.has_today ? "今日已签" : "今日未签"
                        tone: panel.attendance.has_today ? "ok" : "warn"
                    }
                    HusText {
                        text: {
                            if (!panel.attendance.cycle_total) return "未获取到签到日历"
                            return panel.attendance.cycle_done + " / " + panel.attendance.cycle_total
                        }
                        font.pixelSize: panel.fsPx(12)
                        color: "#d97706"
                    }
                    Item { Layout.fillWidth: true }
                    HusText {
                        visible: !!panel.sign.date
                        text: {
                            var status = panel.sign.status || ""
                            var flag = status === "success" ? "✓ 已签"
                                    : (status === "already" ? "已签过" : (status === "" ? "" : "✗ 失败"))
                            return "上次签到 " + (panel.sign.date || "-") + (flag ? " " + flag : "")
                        }
                        font.pixelSize: panel.fsPx(11)
                        color: panel.sign.status === "success" ? "#16a34a" : "#71717a"
                    }
                }

                Flow {
                    Layout.fillWidth: true
                    Layout.preferredHeight: implicitHeight
                    spacing: 4

                    Repeater {
                        model: panel.attendance.marks || []

                        Rectangle {
                            width: 13
                            height: 13
                            radius: 3
                            color: modelData ? "#16a34a" : "#ececee"
                        }
                    }
                }

                HusText {
                    Layout.fillWidth: true
                    visible: !!panel.attendance.latest_reward
                    text: {
                        var text = "最近奖励：" + (panel.attendance.latest_reward || "")
                        if (panel.attendance.next_reward) {
                            text += "  ·  下一格：" + panel.attendance.next_reward
                        }
                        return text
                    }
                    font.pixelSize: panel.fsPx(10)
                    color: "#71717a"
                    elide: Text.ElideRight
                }

                HusText {
                    Layout.fillWidth: true
                    visible: !!panel.sign.message
                    text: panel.sign.message || ""
                    font.pixelSize: panel.fsPx(10)
                    color: "#a1a1aa"
                    elide: Text.ElideRight
                }
            }
        }
    }

    // ══ 分区：干员练度 ══════════════════════════════════════════════
    ColumnLayout {
        Layout.fillWidth: true
        visible: panel.hasData && panel.section === "chars"
        spacing: 8

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            HusText {
                text: "干员 " + (panel.chars.count || 0) + " 名"
                font.pixelSize: panel.fsPx(13)
                font.bold: true
                color: "#18181b"
            }
            Repeater {
                model: panel.chars.rarity || []

                SklandTag {
                    text: modelData.label + " × " + modelData.count
                    tone: "info"
                }
            }
            HusText {
                visible: panel.chars.avg_level !== null && panel.chars.avg_level !== undefined
                text: "平均 Lv." + (panel.chars.avg_level || 0)
                font.pixelSize: panel.fsPx(11)
                color: "#71717a"
            }
            HusText {
                visible: panel.chars.elite_num > 0
                text: "精英" + (panel.chars.max_evolve || 0) + " " + (panel.chars.elite_num || 0) + " 人"
                font.pixelSize: panel.fsPx(11)
                color: "#71717a"
            }
            Item { Layout.fillWidth: true }
        }

        Repeater {
            model: panel.chars.items || []

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 40
                radius: 4
                color: index % 2 === 0 ? "#ffffff" : "#fafafa"

                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 6
                    anchors.rightMargin: 8
                    spacing: 8

                    Rectangle {
                        width: 28
                        height: 28
                        radius: 6
                        color: "#f4f4f5"
                        clip: true

                        Image {
                            anchors.fill: parent
                            source: modelData.avatar || ""
                            visible: !!modelData.avatar
                            fillMode: Image.PreserveAspectCrop
                            asynchronous: true
                            cache: true
                        }
                    }

                    HusText {
                        text: (modelData.rarity || 0) + "★"
                        font.pixelSize: panel.fsPx(12)
                        font.bold: true
                        color: panel.rarityColor(modelData.rarity)
                    }

                    HusText {
                        Layout.preferredWidth: 84
                        text: modelData.name || ""
                        font.pixelSize: panel.fsPx(13)
                        font.bold: true
                        color: "#18181b"
                        elide: Text.ElideRight
                    }

                    HusText {
                        text: "Lv." + (modelData.level || 0)
                        font.pixelSize: panel.fsPx(12)
                        color: modelData.level >= 90 ? "#16a34a" : "#71717a"
                    }

                    HusText {
                        Layout.fillWidth: true
                        text: panel.charSub(modelData)
                        font.pixelSize: panel.fsPx(11)
                        color: "#71717a"
                        elide: Text.ElideRight
                    }
                }
            }
        }
    }

    // ══ 分区：帝江号建设 ════════════════════════════════════════════
    ColumnLayout {
        Layout.fillWidth: true
        visible: panel.hasData && panel.section === "spaceship"
        spacing: 8

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            HusText {
                text: "帝江号 · " + (panel.spaceship.room_count || 0) + " 个舱室"
                font.pixelSize: panel.fsPx(13)
                font.bold: true
                color: "#18181b"
            }
            HusText {
                text: "派驻干员 " + (panel.spaceship.char_count || 0) + " 人"
                font.pixelSize: panel.fsPx(11)
                color: "#71717a"
            }
            Item { Layout.fillWidth: true }
        }

        GridLayout {
            Layout.fillWidth: true
            columns: 3
            rowSpacing: 8
            columnSpacing: 8

            Repeater {
                model: panel.spaceship.rooms || []

                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 96
                    color: "#fafafa"
                    radius: 6
                    border.color: "#ececee"
                    border.width: 1

                    ColumnLayout {
                        anchors.fill: parent
                        anchors.margins: 9
                        spacing: 5

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 6

                            HusText {
                                Layout.fillWidth: true
                                text: modelData.title || ""
                                font.pixelSize: panel.fsPx(12)
                                font.bold: true
                                color: "#18181b"
                            }
                            SklandTag {
                                text: "Lv." + (modelData.level || 0)
                                tone: "warn"
                            }
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 4

                            Repeater {
                                model: modelData.avatars || []

                                Rectangle {
                                    width: 22
                                    height: 22
                                    radius: 11
                                    color: "#f4f4f5"
                                    clip: true

                                    Image {
                                        anchors.fill: parent
                                        source: modelData || ""
                                        fillMode: Image.PreserveAspectCrop
                                        asynchronous: true
                                        cache: true
                                    }
                                }
                            }
                            HusText {
                                text: (modelData.char_count || 0) > 0
                                      ? ("派驻 " + modelData.char_count + " 人") : "空置"
                                font.pixelSize: panel.fsPx(10)
                                color: "#a1a1aa"
                            }
                            Item { Layout.fillWidth: true }
                        }

                        // 派驻干员名字：接口只给 charId，名字由 Python 侧按天赋/技能
                        // 节点 id 反查（见 clients/skendfield_data._resolve_space_char_names）
                        HusText {
                            Layout.fillWidth: true
                            text: (modelData.chars || []).length > 0
                                  ? (modelData.chars || []).join(" · ")
                                  : "未派驻干员"
                            font.pixelSize: panel.fsPx(11)
                            color: "#52525b"
                            elide: Text.ElideRight
                        }
                    }
                }
            }
        }
    }

    // ══ 分区：地区建设 ══════════════════════════════════════════════
    ColumnLayout {
        Layout.fillWidth: true
        visible: panel.hasData && panel.section === "domain"
        spacing: 8

        HusText {
            Layout.fillWidth: true
            text: "地区等级来自官方建设数据；据点显示剩余资金，探索显示采集进度（宝箱/谜题/黑匣/星标）"
            font.pixelSize: panel.fsPx(10)
            color: "#a1a1aa"
            wrapMode: Text.Wrap
        }

        Repeater {
            model: panel.domains

            Rectangle {
                id: domainCard
                property var domain: modelData

                Layout.fillWidth: true
                Layout.preferredHeight: domainInner.implicitHeight + 20
                color: "#ffffff"
                radius: 6
                border.color: "#e4e4e7"
                border.width: 1

                ColumnLayout {
                    id: domainInner
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: 10
                    spacing: 6

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        HusText {
                            text: domainCard.domain.name || "地区"
                            font.pixelSize: panel.fsPx(14)
                            font.bold: true
                            color: "#18181b"
                        }
                        SklandTag {
                            visible: domainCard.domain.level !== null && domainCard.domain.level !== undefined
                            text: "地区等级 Lv." + domainCard.domain.level
                            tone: "warn"
                        }
                        Item { Layout.fillWidth: true }
                    }

                    // 地区级汇总进度条
                    Repeater {
                        model: domainCard.domain.explore || []

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 3

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 6

                                HusText {
                                    text: modelData.label || ""
                                    font.pixelSize: panel.fsPx(11)
                                    color: "#71717a"
                                }
                                Item { Layout.fillWidth: true }
                                HusText {
                                    text: modelData.cur + " / " + modelData.total
                                          + (modelData.pct !== null ? "  (" + modelData.pct + "%)" : "")
                                    font.pixelSize: panel.fsPx(11)
                                    color: "#18181b"
                                }
                            }
                            SklandProgressBar {
                                Layout.fillWidth: true
                                ratio: (modelData.pct || 0) / 100
                                barColor: "#2563eb"
                            }
                        }
                    }

                    // 据点资金
                    Repeater {
                        model: domainCard.domain.settlements || []

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 3
                            Layout.topMargin: 2

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 6

                                HusText {
                                    text: modelData.name || ""
                                    font.pixelSize: panel.fsPx(11)
                                    color: "#71717a"
                                }
                                SklandTag {
                                    text: "Lv." + (modelData.level || 0)
                                    tone: "muted"
                                }
                                SklandTag {
                                    visible: !!modelData.max_level
                                    text: "满级"
                                    tone: "ok"
                                }
                                Item { Layout.fillWidth: true }
                                HusText {
                                    text: modelData.money + " / " + modelData.money_max
                                    font.pixelSize: panel.fsPx(11)
                                    color: "#18181b"
                                }
                            }
                            SklandProgressBar {
                                Layout.fillWidth: true
                                ratio: (modelData.money_pct || 0) / 100
                                barColor: "#d97706"
                            }
                        }
                    }

                    // 逐图采集进度（文字版，避免几十条进度条把卡片撑爆）
                    HusText {
                        Layout.fillWidth: true
                        Layout.topMargin: 4
                        visible: (domainCard.domain.maps || []).length > 0
                        text: "地图采集"
                        font.pixelSize: panel.fsPx(11)
                        font.bold: true
                        color: "#18181b"
                    }
                    Repeater {
                        model: domainCard.domain.maps || []

                        HusText {
                            Layout.fillWidth: true
                            text: (modelData.name || "") + "  " + panel.mapText(modelData)
                            font.pixelSize: panel.fsPx(10)
                            color: "#71717a"
                            elide: Text.ElideRight
                        }
                    }
                }
            }
        }
    }

    // ══ 分区：成就 ══════════════════════════════════════════════════
    ColumnLayout {
        Layout.fillWidth: true
        visible: panel.hasData && panel.section === "achieve"
        spacing: 8

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            HusText {
                text: "奖章 " + (panel.achieve.count || 0) + " 枚"
                font.pixelSize: panel.fsPx(13)
                font.bold: true
                color: "#18181b"
            }
            HusText {
                visible: panel.achieve.plated > 0
                text: "镀层 " + (panel.achieve.plated || 0)
                font.pixelSize: panel.fsPx(11)
                color: "#d97706"
            }
            Item { Layout.fillWidth: true }
        }

        Flow {
            Layout.fillWidth: true
            Layout.preferredHeight: implicitHeight
            spacing: 6

            Repeater {
                model: panel.achieve.categories || []

                SklandTag {
                    text: modelData.name + " " + modelData.count
                    tone: "info"
                }
            }
        }

        HusText {
            Layout.fillWidth: true
            text: "最近获得"
            font.pixelSize: panel.fsPx(11)
            font.bold: true
            color: "#18181b"
        }

        Repeater {
            model: panel.achieve.recent || []

            RowLayout {
                Layout.fillWidth: true
                spacing: 8

                HusText {
                    text: "🏅"
                    font.pixelSize: panel.fsPx(12)
                }
                HusText {
                    Layout.fillWidth: true
                    text: modelData.name || ""
                    font.pixelSize: panel.fsPx(12)
                    color: "#18181b"
                    elide: Text.ElideRight
                }
                HusText {
                    text: modelData.cate || ""
                    font.pixelSize: panel.fsPx(10)
                    color: "#a1a1aa"
                }
                HusText {
                    text: modelData.date || ""
                    font.pixelSize: panel.fsPx(10)
                    color: "#d4d4d8"
                }
            }
        }
    }

    // ══ 分区：赛季挑战 ══════════════════════════════════════════════
    ColumnLayout {
        Layout.fillWidth: true
        visible: panel.hasData && panel.section === "season"
        spacing: 8

        Repeater {
            model: panel.season.seasons || []

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: seasonInner.implicitHeight + 18
                color: "#fafafa"
                radius: 6
                border.color: "#ececee"
                border.width: 1

                ColumnLayout {
                    id: seasonInner
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: 9
                    spacing: 5

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        HusText {
                            text: modelData.name || "赛季"
                            font.pixelSize: panel.fsPx(13)
                            font.bold: true
                            color: "#18181b"
                        }
                        SklandTag {
                            text: "赛季星 " + (modelData.stars || 0)
                            tone: "ok"
                        }
                        Item { Layout.fillWidth: true }
                        HusText {
                            visible: !!modelData.end_text
                            text: "截止 " + modelData.end_text
                            font.pixelSize: panel.fsPx(10)
                            color: "#a1a1aa"
                        }
                    }

                    HusText {
                        Layout.fillWidth: true
                        text: (modelData.week || "本周") + "：本周星 " + (modelData.week_stars || 0)
                        font.pixelSize: panel.fsPx(11)
                        color: "#71717a"
                    }

                    HusText {
                        Layout.fillWidth: true
                        visible: (modelData.groups || []).length > 0
                        text: "本周关卡：" + (modelData.groups || []).join(" · ")
                        font.pixelSize: panel.fsPx(10)
                        color: "#a1a1aa"
                        wrapMode: Text.Wrap
                    }
                }
            }
        }

        HusText {
            Layout.fillWidth: true
            text: "独立硬核 / 活动挑战"
            font.pixelSize: panel.fsPx(11)
            font.bold: true
            color: "#18181b"
        }

        Repeater {
            model: panel.season.indie || []

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 3
                visible: (modelData.total || 0) > 0

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6

                    HusText {
                        text: modelData.name || ""
                        font.pixelSize: panel.fsPx(12)
                        color: "#18181b"
                    }
                    SklandTag {
                        visible: !!modelData.in_activity
                        text: "进行中"
                        tone: "ok"
                    }
                    Item { Layout.fillWidth: true }
                    HusText {
                        text: (modelData.passed || 0) + " / " + (modelData.total || 0)
                        font.pixelSize: panel.fsPx(11)
                        color: "#18181b"
                    }
                }
                SklandProgressBar {
                    Layout.fillWidth: true
                    ratio: (modelData.total || 0) > 0 ? (modelData.passed || 0) / modelData.total : 0
                    barColor: "#d97706"
                }
            }
        }
    }

    // ══ 分区：签到日历 ══════════════════════════════════════════════
    ColumnLayout {
        Layout.fillWidth: true
        visible: panel.hasData && panel.section === "sign"
        spacing: 8

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            HusText {
                text: "本期已签 " + (panel.attendance.cycle_done || 0) + " / " + (panel.attendance.cycle_total || 0)
                font.pixelSize: panel.fsPx(13)
                font.bold: true
                color: "#18181b"
            }
            SklandTag {
                visible: panel.attendance.cycle_total > 0
                text: panel.attendance.has_today ? "今日已签" : "今日未签"
                tone: panel.attendance.has_today ? "ok" : "warn"
            }
            HusText {
                visible: !!panel.attendance.latest_reward
                text: "最近奖励 " + (panel.attendance.latest_reward || "")
                font.pixelSize: panel.fsPx(11)
                color: "#71717a"
            }
            Item { Layout.fillWidth: true }
            HusText {
                visible: !!panel.sign.date
                text: "上次签到 " + (panel.sign.date || "")
                font.pixelSize: panel.fsPx(11)
                color: "#71717a"
            }
        }

        Flow {
            Layout.fillWidth: true
            Layout.preferredHeight: implicitHeight
            spacing: 5

            Repeater {
                model: panel.attendance.marks || []

                Rectangle {
                    width: 18
                    height: 18
                    radius: 4
                    color: modelData ? "#16a34a" : "#f4f4f5"
                    border.color: modelData ? "#16a34a" : "#e4e4e7"
                    border.width: 1

                    HusText {
                        anchors.centerIn: parent
                        text: modelData ? "✓" : ""
                        font.pixelSize: panel.fsPx(10)
                        color: "#ffffff"
                    }
                }
            }
        }

        HusText {
            Layout.fillWidth: true
            visible: !panel.attendance.ok
            text: "签到日历未获取（签到接口偶发失败不影响便笺数据），可点「执行签到」后再刷新"
            font.pixelSize: panel.fsPx(10)
            color: "#a1a1aa"
            wrapMode: Text.Wrap
        }

        HusText {
            Layout.fillWidth: true
            visible: !!panel.sign.message
            text: "最近一次签到结果：" + (panel.sign.message || "")
            font.pixelSize: panel.fsPx(11)
            color: "#71717a"
            wrapMode: Text.Wrap
        }
    }
}
