/** How many past moments of the voice are on their way outwards. */
export const RIPPLES = 16;

export const VERTEX = `#version 300 es
void main() {
  vec2 corner = vec2(float((gl_VertexID << 1) & 2), float(gl_VertexID & 2));
  gl_Position = vec4(corner * 2.0 - 1.0, 0.0, 1.0);
}`;

/**
 * Light lying in the bottom of the message box, in CSS pixels from its bottom middle: three soft swells, one
 * in front of the other, from azure at the back to the lightest blue in front. Each follows its own part of the
 * voice, low tones at the back and high ones in front, and all of them wander by themselves.
 */
export const FRAGMENT = `#version 300 es
precision highp float;

uniform vec2 uSize;
uniform float uScale;
uniform float uTime;
uniform float uOpen;
uniform float uLit;
uniform float uWork;
uniform float uGaia;
uniform float uDay;
uniform float uShift;
uniform vec3 uAccent;
uniform vec3 uTones;
uniform float uPast[${RIPPLES}];

out vec4 light;

const vec3 AZURE = vec3(0.0, 0.47, 1.0);
const vec3 SKY = vec3(0.47, 0.87, 1.0);

float hash(vec2 p) {
  vec3 q = fract(vec3(p.xyx) * 0.1031);
  q += dot(q, q.yzx + 33.33);
  return fract((q.x + q.y) * q.z);
}

// Through a cubic curve, so the light has no corners however few moments it is made of.
float voiceAt(float away) {
  float at = clamp(away * float(${RIPPLES - 1}) - uShift, 0.0, float(${RIPPLES - 2}));
  int i = int(floor(at));
  float t = fract(at);
  float a = uPast[max(i - 1, 0)];
  float b = uPast[i];
  float c = uPast[i + 1];
  float d = uPast[min(i + 2, ${RIPPLES - 1})];
  float s = 1.0 - t;
  return (s * s * s * a + (3.0 * t * t * t - 6.0 * t * t + 4.0) * b
    + (-3.0 * t * t * t + 3.0 * t * t + 3.0 * t + 1.0) * c + t * t * t * d) / 6.0;
}

// A slow wide wave between 0 and 1 that never repeats; smooth everywhere, so it leaves no edges.
float veil(float x, float t, float seed) {
  return 0.5 + 0.2 * sin(x * 1.0 + t + seed) + 0.17 * sin(x * 1.73 - t * 0.71 + seed * 2.3)
    + 0.13 * sin(x * 2.91 + t * 0.53 + seed * 4.1);
}
void main() {
  vec2 p = gl_FragCoord.xy / uScale - vec2(uSize.x * 0.5, 0.0);
  float side = p.x / (uSize.x * 0.5);
  // The brightest place is never quite the middle, and never stays.
  float from = side - 0.16 * sin(uTime * 0.37) - 0.09 * sin(uTime * 0.83 + 1.7);
  float middle = exp(-pow(abs(from) / 0.76, 2.4));
  float voice = voiceAt(min(abs(side), 1.0)) * exp(-pow(abs(side) / 0.86, 3.0));
  float swell = exp(-pow((side - sin(uTime * 1.7) * 0.58) / 0.3, 2.0)) * uWork;
  float breath = 0.46 + 0.07 * sin(uTime * 0.9) + 0.04 * sin(uTime * 1.61 + 2.0);

  vec3 colour = vec3(0.0);
  float alpha = 0.0;
  for (int n = 0; n < 3; n++) {
    float near = float(n) * 0.5;
    float way = n == 1 ? -1.0 : 1.0;
    float tone = n == 0 ? uTones.x : n == 1 ? uTones.y : uTones.z;
    float loud = voice * (0.95 + 0.7 * tone) + tone * 0.16 * middle;
    float power = (breath + 0.85 * loud + 0.42 * swell) * uLit;

    // Its shape: long waves that run past each other, faster and higher the louder it is.
    float x = p.x * mix(0.0088, 0.0165, near);
    float shape = veil(x + way * uTime * mix(0.32, 0.6, near), uTime * mix(0.41, 0.7, near), float(n) * 2.7 + 1.0);
    float run = sin(abs(side) * mix(7.0, 12.0, near) - uTime * mix(3.4, 5.2, near) + float(n) * 1.9);
    float rise = mix(46.0, 11.0, near) + loud * mix(58.0, 30.0, near) + swell * mix(24.0, 13.0, near);
    float crest = rise + (shape - 0.5) * mix(62.0, 26.0, near) * (0.7 + 0.8 * power) + run * loud * mix(13.0, 7.0, near);
    crest *= (0.3 + 0.7 * middle) * uOpen;
    float soft = mix(46.0, 15.0, near) * (0.7 + 0.75 * power) * (0.45 + 1.1 * shape);
    float d = p.y - crest;
    float body = d > 0.0 ? exp(-pow(d / soft, 1.35)) : 1.0;

    float inner = 0.62 + 0.72 * veil(p.x * 0.012 - way * uTime * 0.5, uTime * 0.6 + p.y * 0.03, float(n) * 5.3 + 3.0);
    float strong = clamp(body * inner * (0.14 + 0.86 * middle) * mix(0.62, 0.8, near) * (0.55 + 0.7 * power) * uOpen, 0.0, 1.0);
    // Darker right behind GAIA, so its edge is seen against the light.
    if (n == 0) strong *= 1.0 - 0.42 * exp(-pow(p.x / 66.0, 2.0)) * uOpen;
    // It thins out where the words are, and is gone before the canvas ends.
    strong *= mix(1.0, 0.22, smoothstep(46.0, 150.0, p.y)) * (1.0 - smoothstep(150.0, 218.0, p.y)) * (1.0 - 0.14 * uDay);

    // The blue itself drifts a little, from azure to nearly turquoise and back.
    float shift = veil(p.x * 0.006 + uTime * 0.21, -uTime * 0.17, float(n) * 3.1 + 6.0);
    vec3 hue = n == 0 ? mix(AZURE, uAccent, 0.5 * shift) : n == 1 ? mix(AZURE, uAccent, 0.45 + 0.6 * shift) : mix(uAccent, SKY, 0.5 + 0.5 * shift);
    hue = mix(hue, n == 2 ? SKY : uAccent, 0.3 * (1.0 - uGaia));
    // By day the box is pale: only a deeper blue reads as light on it.
    hue = mix(hue, mix(AZURE, uAccent, 0.35 + 0.65 * near), 0.75 * uDay);
    // The crest catches a little white, only where it is bright and only when it is loud.
    float glint = exp(-pow(d / (3.5 + soft * 0.36), 2.0)) * smoothstep(0.42, 0.95, power) * middle;
    hue = mix(hue, vec3(1.0), glint * mix(0.1, 0.55, near) * (1.0 - 0.6 * uDay));

    colour = hue * strong + colour * (1.0 - strong);
    alpha = strong + alpha * (1.0 - strong);
  }
  // Fine grain, so long fades never show steps.
  float grain = (hash(gl_FragCoord.xy + fract(uTime) * 61.0) - 0.5) / 130.0 * step(0.004, alpha);
  light = vec4(clamp(colour + grain, 0.0, 1.0), clamp(alpha + grain, 0.0, 1.0));
}`;
