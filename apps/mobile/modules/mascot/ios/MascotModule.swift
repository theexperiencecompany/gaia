import CryptoKit
import ExpoModulesCore
import UIKit

/// A name written over a picture; lengths are shares of the picture's width.
struct WrittenName: Record {
  @Field var text: String = ""
  @Field var size: Double = 0
  @Field var x: Double = 0
  @Field var y: Double = 0
  @Field var degrees: Double = 0
  @Field var colour: UIColor = .black
}

public class MascotModule: Module {
  public func definition() -> ModuleDefinition {
    Name("Mascot")

    // Off the main thread, like every AsyncFunction, so a look is put together without a dropped frame.
    AsyncFunction("flatten") { (key: String, pictures: [URL], pixels: Int, name: WrittenName?) throws -> String in
      let file = try pictureFile(for: key)
      if !FileManager.default.fileExists(atPath: file.path) {
        let size = CGSize(width: pixels, height: pixels)
        let layers = try pictures.map { url in
          guard let picture = UIImage(contentsOfFile: url.path) else {
            throw UnreadablePictureException(url.lastPathComponent)
          }
          return picture
        }
        let format = UIGraphicsImageRendererFormat()
        format.scale = 1
        format.opaque = false
        format.preferredRange = .standard
        let flat = UIGraphicsImageRenderer(size: size, format: format).pngData { context in
          for layer in layers {
            layer.draw(in: CGRect(origin: .zero, size: size))
          }
          if let name {
            write(name, in: context.cgContext, width: size.width)
          }
        }
        try flat.write(to: file, options: .atomic)
      }
      return file.absoluteString
    }

    Function("memoryInUse") { () -> Double in
      memoryInUse()
    }

    View(MascotStageView.self) {
      ViewName("MascotStage")

      Prop("ball") { (view: MascotStageView, ball: Ball) in
        view.ball = ball
      }
    }
  }
}

private func write(_ name: WrittenName, in context: CGContext, width: CGFloat) {
  let plain = UIFont.systemFont(ofSize: name.size * width, weight: .heavy)
  let font = plain.fontDescriptor.withDesign(.rounded).map { UIFont(descriptor: $0, size: 0) } ?? plain
  let text = NSAttributedString(
    string: name.text, attributes: [.font: font, .foregroundColor: name.colour])
  let size = text.size()
  context.saveGState()
  context.translateBy(x: name.x * width, y: name.y * width)
  context.rotate(by: name.degrees * .pi / 180)
  text.draw(at: CGPoint(x: -size.width / 2, y: -size.height / 2))
  context.restoreGState()
}

/// What iOS counts against the app, in bytes: the number it is closed for when it grows too large.
private func memoryInUse() -> Double {
  var info = task_vm_info_data_t()
  var count = mach_msg_type_number_t(
    MemoryLayout<task_vm_info_data_t>.size / MemoryLayout<natural_t>.size)
  let result = withUnsafeMutablePointer(to: &info) {
    $0.withMemoryRebound(to: integer_t.self, capacity: Int(count)) {
      task_info(mach_task_self_, task_flavor_t(TASK_VM_INFO), $0, &count)
    }
  }
  return result == KERN_SUCCESS ? Double(info.phys_footprint) : 0
}

/// Where a picture put together on this phone is kept until the system wants the room back.
private func pictureFile(for key: String) throws -> URL {
  let folder = try FileManager.default
    .url(for: .cachesDirectory, in: .userDomainMask, appropriateFor: nil, create: true)
    .appendingPathComponent("mascot", isDirectory: true)
  try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  let name = SHA256.hash(data: Data(key.utf8)).map { String(format: "%02x", $0) }.joined()
  return folder.appendingPathComponent("\(name).png")
}

final class UnreadablePictureException: GenericException<String> {
  override var reason: String {
    "The picture \(param) could not be read"
  }
}
