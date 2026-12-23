import QtQuick
import QtQuick.Effects
import HuskarUI.Basic

// 严格圆角/圆形裁剪图标组件：
// - Qt Quick 的 Rectangle.clip 只按矩形裁剪、不按圆角裁剪；这里用 MultiEffect 遮罩
//   把透明底或方形图都严格裁进圆角/圆形内（对齐 HusAvatar 做法）。
// - 按 Screen.devicePixelRatio 计算 sourceSize 缩采样，配合 smooth/mipmap 消除大图
//   缩小时的锯齿与断线（软件渲染后端下仅靠 mipmap 不生效，必须依赖 sourceSize）。
// - 加载中或失败时自动回退显示 fallbackText，避免空白块闪烁。
Item {
    id: root

    property string source: ""
    property real radius: Math.min(width, height) / 2
    property color bgColor: "transparent"
    property string fallbackText: ""
    property color fallbackColor: "#ffffff"
    property int fallbackPixelSize: Math.max(10, Math.round(Math.min(width, height) * 0.4))
    property bool fallbackBold: true
    property int fillMode: Image.PreserveAspectCrop
    property bool asynchronous: true
    property bool cache: true

    readonly property bool hasSource: root.source !== ""
    readonly property bool ready: root.hasSource && iconImg.status === Image.Ready
    readonly property real dpr: Math.max(1, Screen.devicePixelRatio)

    Rectangle {
        anchors.fill: parent
        radius: root.radius
        color: root.bgColor
    }

    HusText {
        anchors.centerIn: parent
        visible: !root.ready && root.fallbackText !== ""
        text: root.fallbackText
        color: root.fallbackColor
        font.pixelSize: root.fallbackPixelSize
        font.bold: root.fallbackBold
    }

    Rectangle {
        id: maskRect
        anchors.fill: parent
        radius: root.radius
        layer.enabled: true
        visible: false
    }

    Image {
        id: iconImg
        anchors.fill: parent
        source: root.source
        fillMode: root.fillMode
        sourceSize: (root.width > 0 && root.height > 0)
                    ? Qt.size(Math.round(root.width * root.dpr), Math.round(root.height * root.dpr))
                    : Qt.size(0, 0)
        asynchronous: root.asynchronous
        cache: root.cache
        smooth: true
        mipmap: true
        layer.enabled: true
        visible: false
    }

    MultiEffect {
        anchors.fill: parent
        visible: root.ready
        source: iconImg
        maskEnabled: true
        maskSource: maskRect
    }
}
