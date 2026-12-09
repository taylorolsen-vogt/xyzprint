// Draws xyzprint's app icon (1024 px PNG): a light rounded square with a nozzle laying down three blue layers.
// Usage: swiftc -o icon icon.swift -framework Cocoa && ./icon out.png
import Cocoa

let out = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "icon-1024.png"
let S: CGFloat = 1024
let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(S), pixelsHigh: Int(S), bitsPerSample: 8, samplesPerPixel: 4,
                           hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
NSGraphicsContext.saveGraphicsState()
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
let ctx = NSGraphicsContext.current!.cgContext
func rgb(_ h: UInt32, _ a: CGFloat = 1) -> NSColor {
  NSColor(srgbRed: CGFloat((h >> 16) & 255) / 255, green: CGFloat((h >> 8) & 255) / 255, blue: CGFloat(h & 255) / 255, alpha: a)
}
// tile (macOS icon grid: 824 px square, 185 px corners, soft shadow)
let tile = NSRect(x: 100, y: 100, width: 824, height: 824)
ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: -14), blur: 36, color: rgb(0x000000, 0.28).cgColor)
let tilePath = NSBezierPath(roundedRect: tile, xRadius: 185, yRadius: 185)
rgb(0xffffff).setFill(); tilePath.fill()
ctx.restoreGState()
NSGradient(starting: rgb(0xffffff), ending: rgb(0xe3e8ef))!.draw(in: tilePath, angle: -90)
// build plate
rgb(0xc9d2de).setFill()
NSBezierPath(roundedRect: NSRect(x: 230, y: 248, width: 564, height: 34), xRadius: 17, yRadius: 17).fill()
// three printed layers, each a little narrower (blue, darkest at the bottom)
let layers: [(CGFloat, UInt32)] = [(470, 0x1f5fb8), (410, 0x1f6fd1), (350, 0x4a90e2)]
for (i, (w, c)) in layers.enumerated() {
  rgb(c).setFill()
  NSBezierPath(roundedRect: NSRect(x: 512 - w / 2, y: 300 + CGFloat(i) * 92, width: w, height: 76), xRadius: 38, yRadius: 38).fill()
}
// nozzle above the top layer, with a short fresh bead
rgb(0x1d2330).setFill()
let body = NSBezierPath(roundedRect: NSRect(x: 452, y: 690, width: 120, height: 130), xRadius: 22, yRadius: 22); body.fill()
let tip = NSBezierPath()
tip.move(to: NSPoint(x: 472, y: 694)); tip.line(to: NSPoint(x: 552, y: 694)); tip.line(to: NSPoint(x: 524, y: 630)); tip.line(to: NSPoint(x: 500, y: 630)); tip.close()
tip.fill()
rgb(0x4a90e2).setFill()
NSBezierPath(ovalIn: NSRect(x: 497, y: 572, width: 30, height: 46)).fill()
NSGraphicsContext.restoreGraphicsState()
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: out))
print(out)
