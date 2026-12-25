package io.heygaia.mascot

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Rect
import android.graphics.Typeface
import android.net.Uri
import android.os.Debug
import expo.modules.kotlin.exception.CodedException
import expo.modules.kotlin.exception.Exceptions
import expo.modules.kotlin.modules.Module
import expo.modules.kotlin.modules.ModuleDefinition
import expo.modules.kotlin.records.Field
import expo.modules.kotlin.records.Record
import java.io.File
import java.security.MessageDigest

/** A name written over a picture; lengths are shares of the picture's width. */
class WrittenName : Record {
  @Field val text: String = ""
  @Field val size: Double = 0.0
  @Field val x: Double = 0.0
  @Field val y: Double = 0.0
  @Field val degrees: Double = 0.0
  @Field val colour: String = "#000000"
}

class UnreadablePictureException(name: String) :
  CodedException("The picture $name could not be read")

class MascotModule : Module() {
  private val context: Context
    get() = appContext.reactContext ?: throw Exceptions.ReactContextLost()

  override fun definition() = ModuleDefinition {
    Name("Mascot")

    // Off the main thread, like every AsyncFunction, so a look is put together without a dropped frame.
    AsyncFunction("flatten") { key: String, pictures: List<Uri>, pixels: Int, name: WrittenName? ->
      val file = pictureFile(context, key)
      if (!file.exists()) {
        val flat = Bitmap.createBitmap(pixels, pixels, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(flat)
        val paint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
        for (uri in pictures) {
          val picture = BitmapFactory.decodeFile(uri.path)
            ?: throw UnreadablePictureException(uri.lastPathSegment ?: uri.toString())
          canvas.drawBitmap(picture, null, Rect(0, 0, pixels, pixels), paint)
          picture.recycle()
        }
        name?.let { write(it, canvas, pixels.toFloat()) }
        savePicture(flat, file)
      }
      Uri.fromFile(file).toString()
    }

    Function("memoryInUse") {
      val info = Debug.MemoryInfo()
      Debug.getMemoryInfo(info)
      info.totalPss * 1024.0
    }

    View(MascotStageView::class) {
      Name("MascotStage")

      Prop("ball") { view: MascotStageView, ball: Ball ->
        view.ball = ball
      }
    }
  }
}

private fun write(name: WrittenName, canvas: Canvas, width: Float) {
  val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
    color = Color.parseColor(name.colour)
    textSize = name.size.toFloat() * width
    textAlign = Paint.Align.CENTER
    typeface = Typeface.DEFAULT_BOLD
  }
  canvas.save()
  canvas.translate(name.x.toFloat() * width, name.y.toFloat() * width)
  canvas.rotate(name.degrees.toFloat())
  canvas.drawText(name.text, 0f, -(paint.ascent() + paint.descent()) / 2, paint)
  canvas.restore()
}

/** Where a picture put together on this phone is kept until the system wants the room back. */
private fun pictureFile(context: Context, key: String): File {
  val name = MessageDigest.getInstance("SHA-256").digest(key.toByteArray())
    .joinToString("") { "%02x".format(it) }
  return File(File(context.cacheDir, "mascot").apply { mkdirs() }, "$name.png")
}

/** Writes beside the file first, so a picture cut short is never found as a whole one. */
private fun savePicture(picture: Bitmap, file: File) {
  val unfinished = File(file.path + ".part")
  unfinished.outputStream().use { picture.compress(Bitmap.CompressFormat.PNG, 100, it) }
  picture.recycle()
  check(unfinished.renameTo(file)) { "The picture could not be saved" }
}
