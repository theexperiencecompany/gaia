/** The animated file's canvas, and where the ball sits on it. Everything around the ball is room for hats, props and weather. */
const CANVAS = { width: 720, height: 790 };
const BALL = { x: 360, y: 480, diameter: 400 };

/** The canvas box around a ball of `size` pixels, placed so the ball fills the size-by-size square it hangs from. */
export function figureBox(size: number) {
  const scale = size / BALL.diameter;
  return {
    width: CANVAS.width * scale,
    height: CANVAS.height * scale,
    left: -(BALL.x - BALL.diameter / 2) * scale,
    top: -(BALL.y - BALL.diameter / 2) * scale,
  };
}

/** An accessory's picture in the same units: 800 across, its middle a little below the ball's. */
const LAYER = { left: -400, top: -440, width: 800 };
/** A skin's thumbnail: the ball with a narrow edge round it. */
const THUMB_WIDTH = 500;

/** Where the pictures of a still go on a ball of `size` pixels, from its corner; `skinSize` is the skin's own size. */
export function stillBoxes(size: number, skinSize: number) {
  const box = (left: number, top: number, width: number, scale: number) => ({
    left: size / 2 + left * scale,
    top: size / 2 + top * scale,
    width: width * scale,
    height: width * scale,
  });
  const plain = size / BALL.diameter;
  const worn = plain * skinSize;
  return {
    // A thumbnail is drawn with its skin's size already in it.
    thumb: box(-THUMB_WIDTH / 2, -THUMB_WIDTH / 2, THUMB_WIDTH, plain),
    face: box(-THUMB_WIDTH / 2, -THUMB_WIDTH / 2, THUMB_WIDTH, worn),
    layer: box(LAYER.left, LAYER.top, LAYER.width, worn),
  };
}

/** Where the ball is inside the canvas box of `figureBox`. */
export function figureBall(size: number) {
  const scale = size / BALL.diameter;
  return { x: BALL.x * scale, y: BALL.y * scale, radius: size / 2 };
}
