import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import HuskarUI.Basic

// 异环「游戏名片」数据面板（分区渲染）
//
// 数据来源：clients/nte_data.build_nte_snapshot() 产出的 snapshot，经 bridge 的
// nteProfileChanged 推给 TajiduoView，再以 snap 传进来。**所有中文标签、百分比、
// 时间串都在 Python 侧算好**（element_label / rarity_label / pct / value …），
// 这里只铺格子——否则 8 个分区要各写一遍「取数 + 百分比 + 格式」。
//
// 分区（section）：
//   overview  总览：角色头部 + 指标网格（每日/体力/城市体力/成就/角色…）+ 警告
//   chars     角色：汇总（人数/均级/稀有度/元素）+ 练度列表（弧盘/驱动盘/主属性）
//   areas     城市探索：总进度 + 逐地区卡片（含 details 小格）
//   achieve   成就：金银铜奖章 + 分类进度条
//   estate    房产：own/total + 逐处房产（家具 x/y、模特角色）
//   vehicles  载具：own/total + 已拥有载具（基础 3 项 + 改装 5 项小进度条）
//   gacha     抽卡：池名/抽数/出金/平均/保底/欧皇度 + 合计
//   raw       原始接口 JSON（Loader 门控，只有真的切到 raw 才 stringify）
//
// 用法：放进一个 Rectangle，父级用 Layout.preferredHeight: panel.implicitHeight + 16
// （本组件是 ColumnLayout，implicitHeight 由布局算好；子项一律不写死 height）。
ColumnLayout {
    id: panel
    property var snap: ({})
    property string section: "overview"
    readonly property real fs: Application.window ? Application.window.fontScale : 1

    // 二次兜底：调用方若把 undefined 传进来，解引用 snap.profile 会抛 TypeError
    readonly property var snapshot: panel.snap || ({})

    // ── 快照分块：全部落成对象/数组，snap 为 {} 时也安全 ──
    readonly property var profile: panel.snapshot.profile || ({})
    readonly property var metricsList: panel.arr(panel.snapshot.metrics)
    readonly property var achievements: panel.snapshot.achievements || ({})
    readonly property var areas: panel.snapshot.areas || ({})
    readonly property var characters: panel.snapshot.characters || ({})
    readonly property var estateData: panel.snapshot.realestate || ({})
    readonly property var vehicleData: panel.snapshot.vehicles || ({})
    readonly property var gacha: panel.snapshot.gacha || ({})
    readonly property var warnings: panel.arr(panel.snapshot.warnings)
    readonly property bool hasData: !!(panel.profile && panel.profile.name)

    spacing: 10

    // 中文小字在窄窗口下会被 fontScale 压到 9px 糊掉，下限钉在 11px
    function fsPx(base) { return Math.max(11, Math.round(base * panel.fs)) }

    // ── 取数兜底（undefined/null 一律落到空值，避免 "Unable to assign [undefined]"）──
    // bridge 推来的 JSON.parse 结果是真 JS 数组；但 Qt 也可能把 QVariantList 透传成
    // "有 length 但 Array.isArray 为 false" 的 list-like（Repeater 吞不下），
    // 这里统一物化成真数组，Repeater 才稳定建出 delegate。
    function arr(value) {
        if (value === undefined || value === null) return []
        if (Array.isArray(value)) return value
        if (typeof value.length === "number") {
            var out = []
            for (var i = 0; i < value.length; i++) out.push(value[i])
            return out
        }
        return []
    }
    // 不依赖原数组的 join（QVariantList 上不一定有）：逐项取文本再拼
    function joinList(value, sep) {
        var list = panel.arr(value)
        var parts = []
        for (var i = 0; i < list.length; i++) parts.push(panel.txt(list[i]))
        return parts.join(sep)
    }
    function txt(value) { return (value === undefined || value === null) ? "" : String(value) }
    function num(value, fallback) {
        var n = Number(value)
        if (!isFinite(n)) return (fallback === undefined ? 0 : fallback)
        return n
    }
    function pctText(value) {
        var n = Number(value)
        if (!isFinite(n)) return "-"
        return (Math.round(n * 10) / 10) + "%"
    }
    function ratio(value) {
        var n = Number(value)
        if (!isFinite(n)) return 0
        return Math.max(0, Math.min(100, n)) / 100
    }
    function ratioOf(value, max) {
        var d = panel.num(max)
        if (d <= 0) return 0
        return Math.max(0, Math.min(1, panel.num(value) / d))
    }
    // 数值型属性值（"24097.9492" → "24097.9"），百分比串原样保留
    function propText(value) {
        if (value === undefined || value === null) return "-"
        var s = String(value)
        if (s === "") return "-"
        if (s.indexOf("%") >= 0) return s
        var n = Number(s)
        if (!isFinite(n)) return s
        if (Math.abs(n) >= 1000) return String(Math.round(n))
        return String(Math.round(n * 10) / 10)
    }

    function toneColor(tone) {
        if (tone === "ok") return "#16a34a"
        if (tone === "warn") return "#d97706"
        if (tone === "muted") return "#71717a"
        return "#2563eb"
    }
    // 稀有度只有橙/紫两档（ITEM_QUALITY_ORANGE / PURPLE），SklandTag 的四档
    // tone 里没有紫，所以这里给稀有度单独配色，其余标签仍用 SklandTag。
    function rarityColor(rarity) {
        if (rarity === "orange") return "#ea580c"
        if (rarity === "purple") return "#9333ea"
        return "#71717a"
    }
    function rarityBg(rarity) {
        if (rarity === "orange") return "#fff7ed"
        if (rarity === "purple") return "#faf5ff"
        return "#f4f4f5"
    }

    // 角色副行：弧盘（fork_name）+ 空幕（suit_name，suit_level 是混频等级）
    function forkText(item) {
        var parts = []
        var fork = panel.txt(item.fork_name)
        if (fork) parts.push("弧盘 " + fork + (panel.num(item.fork_level) > 0 ? " Lv." + panel.num(item.fork_level) : ""))
        var suit = panel.txt(item.suit_name)
        if (suit) parts.push("空幕 " + suit + (panel.num(item.suit_pieces) > 0 ? " ×" + panel.num(item.suit_pieces) : ""))
        if (panel.num(item.suit_level) > 0) parts.push("混频 Lv." + panel.num(item.suit_level))
        return parts.join(" · ")
    }

    // 周本次数：接口缺数据时 Python 侧给「待同步」；万一某版 payload 写成 "0 / 3"，
    // 这里再兜一层——缺数据不等于一次没打，别把「没同步」说成 0。
    function metricValue(metric) {
        if (panel.txt(metric.key) === "week_copies") {
            var weekly = panel.snapshot.weekly_copies || ({})
            if (!weekly.available) return "待同步"
        }
        return panel.txt(metric.value) || "-"
    }
    // 主属性取前 4 项（快照给 6 项，全铺会把行撑爆）
    function mainPropsText(item) {
        var list = panel.arr(item.main_props)
        var parts = []
        for (var i = 0; i < list.length && i < 4; i++) {
            var prop = list[i] || ({})
            parts.push(panel.txt(prop.name) + " " + panel.propText(prop.value))
        }
        return parts.join(" · ")
    }

    // 只铺已拥有的载具（32 行全铺没意义）
    function ownedVehicles() {
        var list = panel.arr(panel.vehicleData.items)
        var out = []
        for (var i = 0; i < list.length; i++) {
            if (list[i] && list[i].own === true) out.push(list[i])
        }
        return out
    }

    function rawText() {
        try {
            var value = panel.snapshot.raw
            if (value === undefined || value === null) return "无原始数据"
            return JSON.stringify(value, null, 2)
        } catch (e) {
            return String(panel.snapshot.raw || "")
        }
    }

    // ── 空态 ────────────────────────────────────────────────────────
    HusText {
        Layout.fillWidth: true
        visible: !panel.hasData && panel.section !== "raw"
        text: "暂无数据，点上方查询"
        font.pixelSize: panel.fsPx(12)
        color: "#a1a1aa"
        wrapMode: Text.Wrap
    }

    // ══ 分区：总览 ══════════════════════════════════════════════════
    ColumnLayout {
        Layout.fillWidth: true
        visible: panel.hasData && panel.section === "overview"
        spacing: 10

        // 角色头部（头像 + 名字 + 等级/鉴定/大亨/区服）
        RowLayout {
            Layout.fillWidth: true
            spacing: 10

            Rectangle {
                // 头像这种固定尺寸块只给 Layout.preferred*，不再写 width/height
                Layout.preferredWidth: 46
                Layout.preferredHeight: 46
                radius: 23
                color: "#f4f4f5"
                clip: true

                Image {
                    id: profileAvatar
                    readonly property bool hasSource: panel.txt(panel.profile.avatar_url) !== ""
                    anchors.fill: parent
                    source: hasSource ? panel.profile.avatar_url : ""
                    fillMode: Image.PreserveAspectCrop
                    asynchronous: true
                    cache: true
                    visible: hasSource && status === Image.Ready
                }
                // 远端图失败/无图 → 名字首字占位（不留空框）
                HusText {
                    anchors.centerIn: parent
                    visible: !profileAvatar.visible
                    text: (panel.txt(panel.profile.name) || "?").charAt(0)
                    font.pixelSize: panel.fsPx(17)
                    font.bold: true
                    color: "#71717a"
                }
            }

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 4

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6

                    HusText {
                        text: panel.txt(panel.profile.name) || "未知角色"
                        font.pixelSize: panel.fsPx(18)
                        font.bold: true
                        color: "#18181b"
                    }
                    SklandTag {
                        visible: panel.num(panel.profile.level) > 0
                        // level_label 由 Python 侧给（异环是「猎人等级」），缺了就退回「等级」
                        text: (panel.txt(panel.profile.level_label) || "等级")
                              + " Lv." + panel.num(panel.profile.level)
                        tone: "warn"
                    }
                    SklandTag {
                        visible: panel.num(panel.profile.world_level) > 0
                        text: (panel.txt(panel.profile.world_level_label) || "鉴定等级")
                              + " Lv." + panel.num(panel.profile.world_level)
                        tone: "info"
                    }
                    SklandTag {
                        visible: panel.num(panel.profile.tycoon_level) > 0
                        text: "大亨 Lv." + panel.num(panel.profile.tycoon_level)
                        tone: "ok"
                    }
                    SklandTag {
                        visible: panel.txt(panel.profile.server) !== ""
                        text: panel.txt(panel.profile.server)
                        tone: "info"
                    }
                    Item { Layout.fillWidth: true }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10

                    HusText {
                        text: "UID " + (panel.txt(panel.profile.role_id) || "-")
                        font.pixelSize: panel.fsPx(11)
                        color: "#a1a1aa"
                    }
                    HusText {
                        visible: panel.num(panel.profile.login_days) > 0
                        text: "活跃 " + panel.num(panel.profile.login_days) + " 天"
                        font.pixelSize: panel.fsPx(11)
                        color: "#a1a1aa"
                    }
                    HusText {
                        visible: panel.num(panel.profile.char_count) > 0
                        text: "角色 " + panel.num(panel.profile.char_count) + " 名"
                        font.pixelSize: panel.fsPx(11)
                        color: "#a1a1aa"
                    }
                    Item { Layout.fillWidth: true }
                    HusText {
                        visible: panel.txt(panel.snapshot.generated_text) !== ""
                        text: "游戏数据时间 " + panel.txt(panel.snapshot.generated_text)
                        font.pixelSize: panel.fsPx(11)
                        color: "#d4d4d8"
                    }
                }
            }
        }

        // 指标网格：窄窗口 3 列、宽窗口 4 列
        GridLayout {
            Layout.fillWidth: true
            columns: panel.width >= 900 ? 4 : 3
            rowSpacing: 8
            columnSpacing: 8

            Repeater {
                model: panel.metricsList

                Rectangle {
                    id: metricCard
                    property var metric: modelData || ({})

                    Layout.fillWidth: true
                    Layout.preferredHeight: metricBody.implicitHeight + 18
                    color: "#fafafa"
                    radius: 6
                    border.color: "#ececee"
                    border.width: 1

                    ColumnLayout {
                        id: metricBody
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.top: parent.top
                        anchors.margins: 9
                        spacing: 3

                        HusText {
                            Layout.fillWidth: true
                            text: panel.txt(metricCard.metric.label)
                            font.pixelSize: panel.fsPx(11)
                            color: "#a1a1aa"
                            elide: Text.ElideRight
                        }
                        HusText {
                            Layout.fillWidth: true
                            text: panel.metricValue(metricCard.metric)
                            font.pixelSize: panel.fsPx(19)
                            font.bold: true
                            color: "#18181b"
                            elide: Text.ElideRight
                        }
                        SklandProgressBar {
                            Layout.fillWidth: true
                            visible: panel.num(metricCard.metric.pct) > 0
                            ratio: panel.ratio(metricCard.metric.pct)
                            barColor: panel.toneColor(panel.txt(metricCard.metric.tone))
                        }
                        HusText {
                            Layout.fillWidth: true
                            visible: panel.txt(metricCard.metric.hint) !== ""
                            text: panel.txt(metricCard.metric.hint)
                            font.pixelSize: panel.fsPx(11)
                            color: panel.toneColor(panel.txt(metricCard.metric.tone))
                            elide: Text.ElideRight
                        }
                    }
                }
            }
        }

        // 快照警告（接口降级时 Python 侧会塞 warning）
        Repeater {
            model: panel.warnings

            HusText {
                Layout.fillWidth: true
                text: "⚠ " + panel.txt(modelData)
                font.pixelSize: panel.fsPx(11)
                color: "#d97706"
                wrapMode: Text.Wrap
            }
        }

        // 官方 H5 自己的脚注：名片不是实时数据，全部以当日 0 点读取值为准
        HusText {
            Layout.fillWidth: true
            visible: panel.txt(panel.snapshot.stale_note) !== ""
            text: panel.txt(panel.snapshot.stale_note)
            font.pixelSize: panel.fsPx(11)
            color: "#a1a1aa"
            wrapMode: Text.Wrap
        }
    }

    // ══ 分区：角色 ══════════════════════════════════════════════════
    ColumnLayout {
        Layout.fillWidth: true
        visible: panel.hasData && panel.section === "chars"
        spacing: 8

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            HusText {
                text: "角色 " + panel.num(panel.characters.count) + " 名"
                font.pixelSize: panel.fsPx(14)
                font.bold: true
                color: "#18181b"
            }
            HusText {
                text: "平均 Lv." + panel.propText(panel.characters.avg_level)
                font.pixelSize: panel.fsPx(11)
                color: "#71717a"
            }
            HusText {
                visible: panel.num(panel.characters.max_level) > 0
                text: "最高 Lv." + panel.num(panel.characters.max_level)
                font.pixelSize: panel.fsPx(11)
                color: "#71717a"
            }
            Item { Layout.fillWidth: true }
        }

        // 稀有度 / 元素分布 chips（放不下自动换行）
        Flow {
            Layout.fillWidth: true
            Layout.preferredHeight: implicitHeight
            spacing: 6

            Repeater {
                model: panel.arr(panel.characters.rarity)

                SklandTag {
                    text: panel.txt(modelData.label) + " × " + panel.num(modelData.count)
                    tone: "warn"
                }
            }
            Repeater {
                model: panel.arr(panel.characters.elements)

                SklandTag {
                    text: panel.txt(modelData.label) + " × " + panel.num(modelData.count)
                    tone: "info"
                }
            }
        }

        Repeater {
            model: panel.arr(panel.characters.items)

            Rectangle {
                id: charCard
                property var charData: modelData || ({})

                Layout.fillWidth: true
                Layout.preferredHeight: charBody.implicitHeight + 14
                radius: 6
                color: index % 2 === 0 ? "#ffffff" : "#fafafa"
                border.color: "#f1f1f3"
                border.width: 1

                RowLayout {
                    id: charBody
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: 7
                    spacing: 9

                    // 头像：失败显示名字首字
                    Rectangle {
                        Layout.preferredWidth: 44
                        Layout.preferredHeight: 44
                        radius: 8
                        color: "#f4f4f5"
                        clip: true

                        Image {
                            id: charAvatar
                            readonly property bool hasSource: panel.txt(charCard.charData.avatar_url) !== ""
                            anchors.fill: parent
                            source: hasSource ? charCard.charData.avatar_url : ""
                            fillMode: Image.PreserveAspectCrop
                            asynchronous: true
                            cache: true
                            visible: hasSource && status === Image.Ready
                        }
                        HusText {
                            anchors.centerIn: parent
                            visible: !charAvatar.visible
                            text: (panel.txt(charCard.charData.name) || "?").charAt(0)
                            font.pixelSize: panel.fsPx(16)
                            font.bold: true
                            color: panel.rarityColor(panel.txt(charCard.charData.rarity))
                        }
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 4

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 6

                            HusText {
                                text: panel.txt(charCard.charData.name) || "未知角色"
                                font.pixelSize: panel.fsPx(14)
                                font.bold: true
                                color: "#18181b"
                            }
                            // 橙/紫标签：SklandTag 没有紫档，这里用同款圆角 chip 单独配色
                            Rectangle {
                                implicitWidth: rarityLabel.implicitWidth + 12
                                implicitHeight: rarityLabel.implicitHeight + 4
                                radius: 4
                                color: panel.rarityBg(panel.txt(charCard.charData.rarity))
                                border.color: panel.rarityColor(panel.txt(charCard.charData.rarity))
                                border.width: 1

                                HusText {
                                    id: rarityLabel
                                    anchors.centerIn: parent
                                    text: panel.txt(charCard.charData.rarity_label) || "-"
                                    font.pixelSize: panel.fsPx(11)
                                    color: panel.rarityColor(panel.txt(charCard.charData.rarity))
                                }
                            }
                            SklandTag {
                                visible: panel.txt(charCard.charData.element_label) !== ""
                                text: panel.txt(charCard.charData.element_label)
                                tone: "info"
                            }
                            SklandTag {
                                text: "Lv." + panel.num(charCard.charData.level)
                                tone: "warn"
                            }
                            HusText {
                                visible: panel.num(charCard.charData.awaken) > 0
                                text: "觉醒 " + panel.num(charCard.charData.awaken)
                                font.pixelSize: panel.fsPx(11)
                                color: "#71717a"
                            }
                            Item { Layout.fillWidth: true }
                            HusText {
                                visible: panel.num(charCard.charData.likeability) > 0
                                // likeability 是羁遇好感累计，官方口径叫「羁遇」
                                text: "羁遇 " + panel.num(charCard.charData.likeability)
                                font.pixelSize: panel.fsPx(11)
                                color: "#a1a1aa"
                            }
                        }

                        HusText {
                            Layout.fillWidth: true
                            visible: panel.forkText(charCard.charData) !== ""
                            text: panel.forkText(charCard.charData)
                            font.pixelSize: panel.fsPx(11)
                            color: "#52525b"
                            elide: Text.ElideRight
                        }

                        HusText {
                            Layout.fillWidth: true
                            visible: panel.mainPropsText(charCard.charData) !== ""
                            text: panel.mainPropsText(charCard.charData)
                            font.pixelSize: panel.fsPx(11)
                            color: "#a1a1aa"
                            elide: Text.ElideRight
                        }
                    }
                }
            }
        }

        HusText {
            Layout.fillWidth: true
            visible: panel.arr(panel.characters.items).length === 0
            text: "没有角色数据（接口未返回角色列表）"
            font.pixelSize: panel.fsPx(11)
            color: "#a1a1aa"
        }
    }

    // ══ 分区：城市探索 ══════════════════════════════════════════════
    ColumnLayout {
        Layout.fillWidth: true
        visible: panel.hasData && panel.section === "areas"
        spacing: 8

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            HusText {
                text: "城市探索"
                font.pixelSize: panel.fsPx(14)
                font.bold: true
                color: "#18181b"
            }
            HusText {
                text: panel.num(panel.areas.cur) + " / " + panel.num(panel.areas.total)
                font.pixelSize: panel.fsPx(12)
                color: "#18181b"
            }
            SklandTag {
                text: panel.pctText(panel.areas.pct)
                tone: "warn"
            }
            Item { Layout.fillWidth: true }
        }

        SklandProgressBar {
            Layout.fillWidth: true
            ratio: panel.ratio(panel.areas.pct)
            barColor: "#2563eb"
        }

        Repeater {
            model: panel.arr(panel.areas.items)

            Rectangle {
                id: areaCard
                property var areaData: modelData || ({})

                Layout.fillWidth: true
                Layout.preferredHeight: areaBody.implicitHeight + 18
                color: "#ffffff"
                radius: 6
                border.color: "#e4e4e7"
                border.width: 1

                RowLayout {
                    id: areaBody
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: 9
                    spacing: 10

                    Rectangle {
                        Layout.preferredWidth: 56
                        Layout.preferredHeight: 56
                        radius: 6
                        color: "#f4f4f5"
                        clip: true

                        Image {
                            id: areaImage
                            readonly property bool hasSource: panel.txt(areaCard.areaData.image) !== ""
                            anchors.fill: parent
                            source: hasSource ? areaCard.areaData.image : ""
                            fillMode: Image.PreserveAspectCrop
                            asynchronous: true
                            cache: true
                            visible: hasSource && status === Image.Ready
                        }
                        HusText {
                            anchors.centerIn: parent
                            visible: !areaImage.visible
                            text: (panel.txt(areaCard.areaData.name) || "?").charAt(0)
                            font.pixelSize: panel.fsPx(16)
                            font.bold: true
                            color: "#a1a1aa"
                        }
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 5

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            HusText {
                                text: panel.txt(areaCard.areaData.name) || "地区"
                                font.pixelSize: panel.fsPx(14)
                                font.bold: true
                                color: "#18181b"
                            }
                            Item { Layout.fillWidth: true }
                            HusText {
                                text: panel.num(areaCard.areaData.cur) + " / " + panel.num(areaCard.areaData.total)
                                font.pixelSize: panel.fsPx(11)
                                color: "#52525b"
                            }
                            SklandTag {
                                text: panel.pctText(areaCard.areaData.pct)
                                tone: panel.num(areaCard.areaData.pct) >= 100 ? "ok" : "muted"
                            }
                        }

                        SklandProgressBar {
                            Layout.fillWidth: true
                            ratio: panel.ratio(areaCard.areaData.pct)
                            barColor: "#2563eb"
                        }

                        // details 小格：名称 + cur/total，放不下自动换行
                        Flow {
                            Layout.fillWidth: true
                            Layout.preferredHeight: implicitHeight
                            spacing: 6

                            Repeater {
                                model: panel.arr(areaCard.areaData.details)

                                SklandTag {
                                    text: panel.txt(modelData.name) + " "
                                          + panel.num(modelData.cur) + "/" + panel.num(modelData.total)
                                    tone: panel.num(modelData.pct) >= 100 ? "ok" : "muted"
                                }
                            }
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
                text: "成就"
                font.pixelSize: panel.fsPx(14)
                font.bold: true
                color: "#18181b"
            }
            HusText {
                text: panel.num(panel.achievements.count) + " / " + panel.num(panel.achievements.total)
                font.pixelSize: panel.fsPx(12)
                color: "#18181b"
            }
            SklandTag {
                text: panel.pctText(panel.achievements.pct)
                tone: "warn"
            }
            Item { Layout.fillWidth: true }
        }

        SklandProgressBar {
            Layout.fillWidth: true
            ratio: panel.ratio(panel.achievements.pct)
            barColor: "#d97706"
        }

        Flow {
            Layout.fillWidth: true
            Layout.preferredHeight: implicitHeight
            spacing: 6

            Repeater {
                model: panel.arr(panel.achievements.medals)

                SklandTag {
                    text: panel.txt(modelData.label) + "奖章 " + panel.num(modelData.count)
                    tone: panel.txt(modelData.key) === "gold" ? "warn"
                          : (panel.txt(modelData.key) === "bronze" ? "muted" : "info")
                }
            }
        }

        Repeater {
            model: panel.arr(panel.achievements.categories)

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 3

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6

                    HusText {
                        text: panel.txt(modelData.name) || "分类"
                        font.pixelSize: panel.fsPx(11)
                        color: "#52525b"
                    }
                    Item { Layout.fillWidth: true }
                    HusText {
                        text: panel.num(modelData.cur) + " / " + panel.num(modelData.total)
                              + "  (" + panel.pctText(modelData.pct) + ")"
                        font.pixelSize: panel.fsPx(11)
                        color: "#18181b"
                    }
                }
                SklandProgressBar {
                    Layout.fillWidth: true
                    ratio: panel.ratio(modelData.pct)
                    barColor: "#d97706"
                }
            }
        }
    }

    // ══ 分区：房产 ══════════════════════════════════════════════════
    ColumnLayout {
        Layout.fillWidth: true
        visible: panel.hasData && panel.section === "estate"
        spacing: 8

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            HusText {
                text: "房产 " + panel.num(panel.estateData.own) + " / " + panel.num(panel.estateData.total)
                font.pixelSize: panel.fsPx(14)
                font.bold: true
                color: "#18181b"
            }
            SklandTag {
                visible: panel.txt(panel.estateData.show_name) !== ""
                text: "展示中 " + panel.txt(panel.estateData.show_name)
                tone: "info"
            }
            Item { Layout.fillWidth: true }
        }

        Repeater {
            model: panel.arr(panel.estateData.items)

            Rectangle {
                id: estateCard
                property var estate: modelData || ({})

                Layout.fillWidth: true
                Layout.preferredHeight: estateBody.implicitHeight + 16
                color: "#ffffff"
                radius: 6
                border.color: "#e4e4e7"
                border.width: 1

                RowLayout {
                    id: estateBody
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: 8
                    spacing: 10

                    Rectangle {
                        Layout.preferredWidth: 56
                        Layout.preferredHeight: 56
                        radius: 6
                        color: "#f4f4f5"
                        clip: true

                        Image {
                            id: estateImage
                            readonly property bool hasSource: panel.txt(estateCard.estate.image) !== ""
                            anchors.fill: parent
                            source: hasSource ? estateCard.estate.image : ""
                            fillMode: Image.PreserveAspectCrop
                            asynchronous: true
                            cache: true
                            visible: hasSource && status === Image.Ready
                        }
                        HusText {
                            anchors.centerIn: parent
                            visible: !estateImage.visible
                            text: (panel.txt(estateCard.estate.name) || "?").charAt(0)
                            font.pixelSize: panel.fsPx(16)
                            font.bold: true
                            color: "#a1a1aa"
                        }
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 4

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            HusText {
                                text: panel.txt(estateCard.estate.name) || "房产"
                                font.pixelSize: panel.fsPx(13)
                                font.bold: true
                                color: "#18181b"
                            }
                            SklandTag {
                                text: estateCard.estate.own === true ? "已拥有" : "未拥有"
                                tone: estateCard.estate.own === true ? "ok" : "muted"
                            }
                            Item { Layout.fillWidth: true }
                            HusText {
                                text: "家具 " + panel.num(estateCard.estate.furniture_own)
                                      + " / " + panel.num(estateCard.estate.furniture_total)
                                      + "  (" + panel.pctText(estateCard.estate.furniture_pct) + ")"
                                font.pixelSize: panel.fsPx(11)
                                color: "#52525b"
                            }
                        }

                        SklandProgressBar {
                            Layout.fillWidth: true
                            ratio: panel.ratio(estateCard.estate.furniture_pct)
                            barColor: "#16a34a"
                        }

                        HusText {
                            Layout.fillWidth: true
                            text: panel.arr(estateCard.estate.char_names).length > 0
                                  ? ("角色：" + panel.joinList(estateCard.estate.char_names, " · "))
                                  : "无角色入驻"
                            font.pixelSize: panel.fsPx(11)
                            color: "#71717a"
                            elide: Text.ElideRight
                        }
                    }
                }
            }
        }
    }

    // ══ 分区：载具 ══════════════════════════════════════════════════
    ColumnLayout {
        Layout.fillWidth: true
        visible: panel.hasData && panel.section === "vehicles"
        spacing: 8

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            HusText {
                text: "载具 " + panel.num(panel.vehicleData.own) + " / " + panel.num(panel.vehicleData.total)
                font.pixelSize: panel.fsPx(14)
                font.bold: true
                color: "#18181b"
            }
            SklandTag {
                visible: panel.txt(panel.vehicleData.show_name) !== ""
                text: "展示中 " + panel.txt(panel.vehicleData.show_name)
                tone: "info"
            }
            Item { Layout.fillWidth: true }
            HusText {
                text: "未拥有 "
                      + Math.max(0, panel.num(panel.vehicleData.total) - panel.num(panel.vehicleData.own))
                      + " 辆不展开"
                font.pixelSize: panel.fsPx(11)
                color: "#a1a1aa"
            }
        }

        Repeater {
            model: panel.ownedVehicles()

            Rectangle {
                id: vehicleCard
                property var vehicle: modelData || ({})

                Layout.fillWidth: true
                Layout.preferredHeight: vehicleBody.implicitHeight + 16
                color: "#ffffff"
                radius: 6
                border.color: "#e4e4e7"
                border.width: 1

                RowLayout {
                    id: vehicleBody
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: 8
                    spacing: 10

                    Rectangle {
                        Layout.preferredWidth: 72
                        Layout.preferredHeight: 48
                        radius: 6
                        color: "#f4f4f5"
                        clip: true

                        Image {
                            id: vehicleImage
                            readonly property bool hasSource: panel.txt(vehicleCard.vehicle.image) !== ""
                            anchors.fill: parent
                            source: hasSource ? vehicleCard.vehicle.image : ""
                            fillMode: Image.PreserveAspectCrop
                            asynchronous: true
                            cache: true
                            visible: hasSource && status === Image.Ready
                        }
                        HusText {
                            anchors.centerIn: parent
                            visible: !vehicleImage.visible
                            text: (panel.txt(vehicleCard.vehicle.name) || "?").charAt(0)
                            font.pixelSize: panel.fsPx(16)
                            font.bold: true
                            color: "#a1a1aa"
                        }
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 5

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            HusText {
                                text: panel.txt(vehicleCard.vehicle.name) || "载具"
                                font.pixelSize: panel.fsPx(13)
                                font.bold: true
                                color: "#18181b"
                            }
                            Item { Layout.fillWidth: true }
                            // 基础属性（最大车速/加速度/耐久）
                            Repeater {
                                model: panel.arr(vehicleCard.vehicle.base)

                                HusText {
                                    text: panel.txt(modelData.name) + " " + panel.propText(modelData.value)
                                    font.pixelSize: panel.fsPx(11)
                                    color: "#52525b"
                                }
                            }
                        }

                        // 改装 5 项：value/max 小进度条
                        GridLayout {
                            Layout.fillWidth: true
                            columns: 5
                            rowSpacing: 4
                            columnSpacing: 8

                            Repeater {
                                model: panel.arr(vehicleCard.vehicle.advanced)

                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 2

                                    HusText {
                                        Layout.fillWidth: true
                                        text: panel.txt(modelData.name)
                                        font.pixelSize: panel.fsPx(11)
                                        color: "#a1a1aa"
                                        elide: Text.ElideRight
                                    }
                                    HusText {
                                        Layout.fillWidth: true
                                        text: panel.propText(modelData.value) + " / " + panel.propText(modelData.max)
                                        font.pixelSize: panel.fsPx(11)
                                        color: "#18181b"
                                    }
                                    SklandProgressBar {
                                        Layout.fillWidth: true
                                        ratio: panel.ratioOf(modelData.value, modelData.max)
                                        barColor: "#0ea5e9"
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    // ══ 分区：抽卡 ══════════════════════════════════════════════════
    ColumnLayout {
        Layout.fillWidth: true
        visible: panel.hasData && panel.section === "gacha"
        spacing: 8

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            HusText {
                text: "抽卡"
                font.pixelSize: panel.fsPx(14)
                font.bold: true
                color: "#18181b"
            }
            HusText {
                text: "合计 " + panel.num(panel.gacha.total_draws) + " 抽 / 出金 "
                      + panel.num(panel.gacha.total_rares) + " 次"
                font.pixelSize: panel.fsPx(12)
                color: "#18181b"
            }
            SklandTag {
                visible: panel.txt(panel.gacha.luck_title) !== ""
                text: panel.txt(panel.gacha.luck_title)
                tone: "ok"
            }
            Item { Layout.fillWidth: true }
        }

        Repeater {
            model: panel.arr(panel.gacha.pools)

            Rectangle {
                id: poolCard
                property var pool: modelData || ({})

                Layout.fillWidth: true
                Layout.preferredHeight: poolBody.implicitHeight + 16
                color: "#fafafa"
                radius: 6
                border.color: "#ececee"
                border.width: 1

                ColumnLayout {
                    id: poolBody
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: 8
                    spacing: 4

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        SklandTag {
                            text: panel.txt(poolCard.pool.tab) || "卡池"
                            tone: "muted"
                        }
                        HusText {
                            text: panel.txt(poolCard.pool.name) || "-"
                            font.pixelSize: panel.fsPx(13)
                            font.bold: true
                            color: "#18181b"
                        }
                        Item { Layout.fillWidth: true }
                        HusText {
                            text: panel.num(poolCard.pool.draws) + " 抽"
                            font.pixelSize: panel.fsPx(12)
                            color: "#18181b"
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10

                        HusText {
                            text: "出金 " + panel.num(poolCard.pool.rares)
                            font.pixelSize: panel.fsPx(11)
                            color: "#d97706"
                        }
                        HusText {
                            text: "平均 " + (panel.txt(poolCard.pool.average) || "-") + " 抽"
                            font.pixelSize: panel.fsPx(11)
                            color: "#52525b"
                        }
                        HusText {
                            text: "保底 " + panel.num(poolCard.pool.pity_cap)
                            font.pixelSize: panel.fsPx(11)
                            color: "#71717a"
                        }
                        Item { Layout.fillWidth: true }
                        HusText {
                            text: "欧皇度 " + (panel.txt(poolCard.pool.player_over) || "-")
                            font.pixelSize: panel.fsPx(11)
                            color: "#16a34a"
                        }
                    }
                }
            }
        }

        HusText {
            Layout.fillWidth: true
            text: "这里只显示官方名片汇总的池子统计；详细流水（每抽记录 / 出货曲线）见「抽卡」页。"
            font.pixelSize: panel.fsPx(11)
            color: "#a1a1aa"
            wrapMode: Text.Wrap
        }
    }

    // ══ 分区：原始数据（Loader 门控）════════════════════════════════
    // 用 Loader 而不是 visible：JSON.stringify 几十 KB 的对象只在真的切到
    // 「原始数据」时才算，并把 ScrollBar 附加属性的初始化推迟到可见之后。
    ColumnLayout {
        Layout.fillWidth: true
        visible: panel.section === "raw"
        spacing: 6

        HusText {
            Layout.fillWidth: true
            text: "原始接口数据（JSON，仅供排查；不参与界面渲染）"
            font.pixelSize: panel.fsPx(11)
            color: "#a1a1aa"
            wrapMode: Text.Wrap
        }

        Loader {
            Layout.fillWidth: true
            Layout.preferredHeight: 420
            active: panel.section === "raw"
            visible: active
            sourceComponent: rawView
        }

        Component {
            id: rawView
            ScrollView {
                anchors.fill: parent
                clip: true
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff

                HusText {
                    text: panel.rawText()
                    font.family: "Consolas, Monaco, monospace"
                    font.pixelSize: panel.fsPx(11)
                    color: "#27272a"
                    wrapMode: Text.WrapAnywhere
                }
            }
        }
    }
}
