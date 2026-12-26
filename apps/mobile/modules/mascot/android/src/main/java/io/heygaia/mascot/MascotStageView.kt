package io.heygaia.mascot

import android.annotation.SuppressLint
import android.content.Context
import android.view.MotionEvent
import expo.modules.kotlin.AppContext
import expo.modules.kotlin.records.Field
import expo.modules.kotlin.records.Record
import expo.modules.kotlin.views.ExpoView
import kotlin.math.hypot

/** Where the ball is in its stage, in points. */
class Ball : Record {
  @Field val x: Double = 0.0
  @Field val y: Double = 0.0
  @Field val radius: Double = 0.0
}

/** Holds the animated GAIA. Its room for hats and weather lets touches through; only the ball takes them. */
@SuppressLint("ViewConstructor")
class MascotStageView(context: Context, appContext: AppContext) : ExpoView(context, appContext) {
  var ball = Ball()

  override fun dispatchTouchEvent(event: MotionEvent): Boolean {
    if (event.actionMasked == MotionEvent.ACTION_DOWN && !isOnBall(event)) return false
    return super.dispatchTouchEvent(event)
  }

  private fun isOnBall(event: MotionEvent): Boolean {
    val density = resources.displayMetrics.density
    return hypot(event.x / density - ball.x, event.y / density - ball.y) <= ball.radius
  }
}
