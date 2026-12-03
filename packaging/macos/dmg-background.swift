import AppKit

let arguments = CommandLine.arguments
guard arguments.count == 3, let scale = Int(arguments[2]), scale > 0 else {
    FileHandle.standardError.write("usage: dmg-background.swift <out.png> <scale>\n".data(using: .utf8)!)
    exit(2)
}

let size = NSSize(width: 640, height: 480)
let iconRowY: CGFloat = 190
let labelTopY: CGFloat = 310
let label = "Přetáhněte Blanketu do složky Aplikace"

let image = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size.width) * scale, pixelsHigh: Int(size.height) * scale,
                             bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                             colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
image.size = size
NSGraphicsContext.saveGraphicsState()
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: image)

NSColor(srgbRed: 0.463, green: 0.463, blue: 0.463, alpha: 1).setFill()
NSRect(origin: .zero, size: size).fill()

let arrowY = size.height - iconRowY
let arrow = NSBezierPath()
arrow.move(to: NSPoint(x: 262, y: arrowY))
arrow.line(to: NSPoint(x: 368, y: arrowY))
arrow.move(to: NSPoint(x: 352, y: arrowY + 14))
arrow.line(to: NSPoint(x: 374, y: arrowY))
arrow.line(to: NSPoint(x: 352, y: arrowY - 14))
arrow.lineWidth = 6
arrow.lineCapStyle = .round
arrow.lineJoinStyle = .round
NSColor(white: 1, alpha: 0.9).setStroke()
arrow.stroke()

let attributes: [NSAttributedString.Key: Any] = [.font: NSFont.systemFont(ofSize: 16, weight: .medium), .foregroundColor: NSColor.white]
let text = NSAttributedString(string: label, attributes: attributes)
let textSize = text.size()
text.draw(at: NSPoint(x: (size.width - textSize.width) / 2, y: size.height - labelTopY - textSize.height))

NSGraphicsContext.restoreGraphicsState()
try! image.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: arguments[1]))
