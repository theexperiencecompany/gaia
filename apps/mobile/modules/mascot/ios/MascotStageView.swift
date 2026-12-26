import ExpoModulesCore
import UIKit

/// Where the ball is in its stage, in points.
struct Ball: Record {
  @Field var x: Double = 0
  @Field var y: Double = 0
  @Field var radius: Double = 0
}

/// Holds the animated GAIA. Its room for hats and weather lets touches through; only the ball takes them.
class MascotStageView: ExpoView {
  var ball = Ball()

  override func hitTest(_ point: CGPoint, with event: UIEvent?) -> UIView? {
    let isOnBall = hypot(point.x - ball.x, point.y - ball.y) <= ball.radius
    return isOnBall ? super.hitTest(point, with: event) : nil
  }
}
