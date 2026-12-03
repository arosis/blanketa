import AppKit

struct Layout: Decodable {
    let width, height, icon_size, row_y, app_x, shortcut_x, label_top_y: CGFloat
}

let arguments = CommandLine.arguments
guard arguments.count == 4, let data = FileManager.default.contents(atPath: arguments[1]),
      let layout = try? JSONDecoder().decode(Layout.self, from: data) else {
    FileHandle.standardError.write("usage: dmg-background.swift <layout.json> <out.png> <out@2x.png>\n".data(using: .utf8)!)
    exit(2)
}

let label = "Přetáhněte Blanketu do složky Aplikace"
let size = NSSize(width: layout.width, height: layout.height)
let gapBesideIcon: CGFloat = 40
let headLength: CGFloat = 22
let headHalfWidth: CGFloat = 14

func drawBackground() {
    NSColor(srgbRed: 0.463, green: 0.463, blue: 0.463, alpha: 1).setFill()
    NSRect(origin: .zero, size: size).fill()

    let y = size.height - layout.row_y
    let start = layout.app_x + layout.icon_size / 2 + gapBesideIcon
    let tip = layout.shortcut_x - layout.icon_size / 2 - gapBesideIcon
    let arrow = NSBezierPath()
    arrow.move(to: NSPoint(x: start, y: y))
    arrow.line(to: NSPoint(x: tip - 6, y: y))
    arrow.move(to: NSPoint(x: tip - headLength, y: y + headHalfWidth))
    arrow.line(to: NSPoint(x: tip, y: y))
    arrow.line(to: NSPoint(x: tip - headLength, y: y - headHalfWidth))
    arrow.lineWidth = 6
    arrow.lineCapStyle = .round
    arrow.lineJoinStyle = .round
    NSColor(white: 1, alpha: 0.9).setStroke()
    arrow.stroke()

    let attributes: [NSAttributedString.Key: Any] = [.font: NSFont.systemFont(ofSize: 16, weight: .medium), .foregroundColor: NSColor.white]
    let text = NSAttributedString(string: label, attributes: attributes)
    let textSize = text.size()
    text.draw(at: NSPoint(x: (size.width - textSize.width) / 2, y: size.height - layout.label_top_y - textSize.height))
}

func writeBackground(scale: Int, to path: String) throws {
    let image = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size.width) * scale, pixelsHigh: Int(size.height) * scale,
                                 bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                 colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    image.size = size
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: image)
    drawBackground()
    NSGraphicsContext.restoreGraphicsState()
    try image.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: path))
}

try writeBackground(scale: 1, to: arguments[2])
try writeBackground(scale: 2, to: arguments[3])
