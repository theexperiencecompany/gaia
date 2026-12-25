import { ROOM_FRAGMENT } from "./room.frag";
import type { Point } from "./stage";
import type { Wallpaper } from "./wallpaper";

const VERTEX = `#version 300 es
in vec2 a;void main(){gl_Position=vec4(a,0.,1.);}`;

const UNIFORMS = [
  "R",
  "WS",
  "S",
  "T",
  "show",
  "night",
  "haze",
  "fill",
  "radius",
  "glow",
  "sag",
  "box",
  "orb",
  "lamp",
  "sharp",
  "soft",
] as const;

export interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface RoomLook {
  /** All of these run from 0 to 1. `night` and `haze` are how dark and how blurred the desktop is. */
  show: number;
  night: number;
  haze: number;
  /** How far the light has spread through the glass. */
  fill: number;
  glow: number;
  /** How far the window's top edge gives under GAIA, in pixels. */
  sag: number;
  radius: number;
  box: Box;
  orb: Point & { r: number };
  lamp: Point & { power: number };
}

/** The desktop gone dark and out of focus, with one window of lit glass in it. */
export class Room {
  private readonly gl: WebGL2RenderingContext;
  private readonly at = new Map<string, WebGLUniformLocation | null>();
  private readonly sharpness = Math.min(2, devicePixelRatio);

  constructor(
    private readonly canvas: HTMLCanvasElement,
    private readonly wallpaper: Wallpaper,
  ) {
    const gl = canvas.getContext("webgl2", {
      alpha: true,
      premultipliedAlpha: true,
      antialias: false,
    });
    if (!gl) throw new Error("No WebGL2");
    this.gl = gl;
    const program = this.link();
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    const triangle = new Float32Array([-1, -1, 3, -1, -1, 3]);
    gl.bufferData(gl.ARRAY_BUFFER, triangle, gl.STATIC_DRAW);
    const corner = gl.getAttribLocation(program, "a");
    gl.enableVertexAttribArray(corner);
    gl.vertexAttribPointer(corner, 2, gl.FLOAT, false, 0, 0);
    for (const name of UNIFORMS)
      this.at.set(name, gl.getUniformLocation(program, name));
    this.hang(gl.TEXTURE0, wallpaper.sharp);
    this.hang(gl.TEXTURE1, wallpaper.soft);
    gl.uniform1i(this.where("sharp"), 0);
    gl.uniform1i(this.where("soft"), 1);
  }

  /** Fill the page. */
  fit(): void {
    const { canvas, gl } = this;
    canvas.width = innerWidth * this.sharpness;
    canvas.height = innerHeight * this.sharpness;
    gl.viewport(0, 0, canvas.width, canvas.height);
  }

  private where(name: (typeof UNIFORMS)[number]): WebGLUniformLocation | null {
    return this.at.get(name) ?? null;
  }

  private link(): WebGLProgram {
    const { gl } = this;
    const program = gl.createProgram();
    const parts = [
      [gl.VERTEX_SHADER, VERTEX],
      [gl.FRAGMENT_SHADER, ROOM_FRAGMENT],
    ] as const;
    for (const [type, source] of parts) {
      const shader = gl.createShader(type);
      if (!shader) throw new Error("No shader");
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS))
        throw new Error(gl.getShaderInfoLog(shader) ?? "Shader failed");
      gl.attachShader(program, shader);
    }
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS))
      throw new Error(gl.getProgramInfoLog(program) ?? "Shaders do not link");
    gl.useProgram(program);
    return program;
  }

  private hang(unit: number, picture: HTMLImageElement | HTMLCanvasElement) {
    const { gl } = this;
    gl.activeTexture(unit);
    gl.bindTexture(gl.TEXTURE_2D, gl.createTexture());
    gl.texImage2D(
      gl.TEXTURE_2D,
      0,
      gl.RGBA,
      gl.RGBA,
      gl.UNSIGNED_BYTE,
      picture,
    );
    gl.generateMipmap(gl.TEXTURE_2D);
    gl.texParameteri(
      gl.TEXTURE_2D,
      gl.TEXTURE_MIN_FILTER,
      gl.LINEAR_MIPMAP_LINEAR,
    );
    for (const side of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T])
      gl.texParameteri(gl.TEXTURE_2D, side, gl.MIRRORED_REPEAT);
  }

  draw(seconds: number, look: RoomLook): void {
    const { gl } = this;
    const { box, orb, lamp } = look;
    const { naturalWidth, naturalHeight } = this.wallpaper.sharp;
    gl.uniform2f(this.where("R"), innerWidth, innerHeight);
    gl.uniform2f(this.where("WS"), naturalWidth, naturalHeight);
    gl.uniform1f(this.where("S"), this.sharpness);
    gl.uniform1f(this.where("T"), seconds);
    for (const name of [
      "show",
      "night",
      "haze",
      "fill",
      "radius",
      "glow",
      "sag",
    ] as const)
      gl.uniform1f(this.where(name), look[name]);
    gl.uniform4f(
      this.where("box"),
      box.x + box.w / 2,
      box.y + box.h / 2,
      box.w / 2,
      box.h / 2,
    );
    gl.uniform3f(this.where("orb"), orb.x, orb.y, orb.r);
    gl.uniform3f(this.where("lamp"), lamp.x, lamp.y, lamp.power);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }
}
