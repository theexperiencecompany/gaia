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
