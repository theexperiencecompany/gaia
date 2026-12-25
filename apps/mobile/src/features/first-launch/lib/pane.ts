/**
 * Every blue is one of GAIA's own, in linear light: shell #0b5f9f #1583c7, light #59c6f7 #8bdcf8, glow #29b6ff.
 * A dark room with one window of lit glass in it. The window's top edge is a line under tension: it
 * sags where GAIA sits. The glass fills outwards from where GAIA lands.
 * The numbers are the desktop's; there, a blurred picture stood where `ROOM` is.
 */
export const PANE = `
uniform float2 R;
uniform float T, night, fill, radius, glow, sag, dipw;
uniform float4 box;
uniform float3 orb, lamp;
uniform float rim, rimw;
uniform float4 ink;
uniform float2 tilt;
uniform float turned;
uniform float3 page;

const float3 ROOM = float3(.00064, .00785, .02545);

float h(float2 p) { p = fract(p * float2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
float n2(float2 p) {
  float2 i = floor(p), f = fract(p);
  f = f * f * f * (f * (f * 6. - 15.) + 10.);
  return mix(mix(h(i), h(i + float2(1, 0)), f.x), mix(h(i + float2(0, 1)), h(i + 1.), f.x), f.y);
}
float dip(float2 p) {
  float x = (p.x - orb.x) / dipw;
  return sag * exp(-x * x) * (1. - smoothstep(0., 150., p.y - (box.y - box.w)));
}
float sd(float2 p) {
  p.y -= dip(p);
  float2 q = abs(p - box.xy) - box.zw + radius;
  return length(max(q, float2(0))) + min(max(q.x, q.y), 0.) - radius;
}
// the light stays where it is in the room, so on a tipped phone it is seen going the other way
float2 orbLight() { return orb.xy - tilt * float2(18., 12.); }
// the line lights the room as it is written, and GAIA does once it is here
float3 lit(float2 p) {
  float2 cv = (p / R - float2(.5, .52)) * float2(1.05, 1.2);
  float3 c = ROOM * mix(1., mix(1.40, .66, smoothstep(.05, .62, length(cv))), night);
  float2 l = (p - lamp.xy) / 170.;
  c += (float3(.0075, .235, .57) * exp(-dot(l, l)) + float3(.0020, .062, .180) * exp(-length(l) * .75)) * lamp.z * .42;
  float2 g = (p - orbLight()) / max(orb.z, 1.);
  return c + (float3(.006, .205, .52) * exp(-dot(g, g) * .40) * .26 + float3(.02, .40, .86) * exp(-dot(g, g) * .95) * .10) * glow;
}
// from where GAIA lands the room turns into the app's own page, as the glass fills; GAIA still tints it
float3 paged(float2 p, float2 land, float3 c, float inside) {
  // it reaches the far corners of the room as the glass reaches the bottom
  float far = length(float2(R.x * .5, land.y)) + 70.;
  float reach = turned * far - length(p - land) + 20. * (n2(p * .0075 + T * .5) - .5);
  float pale = dot(page, float3(1. / 3.));
  float2 g = (p - orb.xy) / max(orb.z, 1.);
  float3 to = mix(page, mix(float3(.03, .25, .46), float3(.70, .89, 1.), pale), exp(-dot(g, g) * .38) * .75 * glow);
  float going = (1. - smoothstep(.8, 1., turned)) * (1. - inside) * smoothstep(0., .05, turned);
  // its edge is GAIA's blue on both sides, so the two rooms never mix to grey
  c += float3(.05, .42, .80) * exp(-max(-reach, 0.) / 24.) * going;
  to = mix(to, float3(.42, .82, 1.), exp(-max(reach, 0.) / 20.) * going);
  return mix(c, to, smoothstep(-1.5, 1.5, reach) * (1. - inside) * smoothstep(0., .05, turned));
}
half4 main(float2 p) {
  float3 c = lit(p);
  float d = sd(p), inside = smoothstep(.7, -.7, d);
  // the pane lights the room a little too
  c += float3(.0033, .114, .347) * exp(-max(d, 0.) / 70.) * .20 * fill * (1. - inside);
  c *= 1. - .40 * exp(-max(sd(p - float2(0., 22.)), 0.) / 46.) * fill * (1. - inside);
  // the glass spreads from under GAIA; its front is where it is still catching
  float2 land = float2(orb.x, box.y - box.w);
  float front = fill * length(box.zw * 2.3) - length((p - land) * float2(1., 1.08)) + 16. * n2(p * .0085 + T * .6);
  float glass = inside * smoothstep(-12., 10., front) * smoothstep(.02, .07, fill);
  if (glass > 0.) {
    float2 n = normalize(float2(sd(p + float2(1, 0)) - sd(p - float2(1, 0)), sd(p + float2(0, 1)) - sd(p - float2(0, 1))) + 1e-5);
    float2 u = (p - box.xy) / box.zw * .5 + .5;
    float t = clamp(1. + d / 28., 0., 1.);
    float bend = (1. - sqrt(max(0., 1. - t * t))) * 42.;
    float seen = dot(lit(p - n * bend), float3(.21, .72, .07));
    float tt = T * .13;
    float2 q = float2(u.x * box.z / box.w, u.y);
    float2 w = float2(n2(q * 1.2 + tt), n2(q * 1.2 + float2(4., -tt))) - .5;
    float y = u.y + w.y * .20 + tilt.y * .08;
    float3 sky = mix(float3(.0010, .125, .620), float3(.0015, .205, .900), smoothstep(-.10, .60, y));
    sky = mix(sky, float3(.020, .640, 1.300), smoothstep(.45, 1.12, y));
    float3 k = sky * mix(.70, .92, u.y) + (BEHIND + seen) * float3(.004, .43, 1.) * mix(.30, .62, smoothstep(.0, 1., u.y));
    float f = q.x * 1.1 + q.y * .9 + w.x * 1.3 + tilt.x * .32 + tilt.y * .20;
    k += float3(.012, .19, .32) * pow(.5 + .5 * sin(f * 3. + tt * 2.), 4.) * .30;
    float2 v = (p - orbLight()) / max(orb.z, 1.);
    k += float3(.022, .468, 1.) * exp(-dot(v, v) * .34) * .30 * glow;
    float face = dot(n, normalize(float2(-.30 - tilt.x * .75, -1. + tilt.y * .35)));
    float hi = pow(max(0., face), 1.8), lo = pow(max(0., -face), 3.);
    k *= 1. - .14 * exp(-pow((d + 3.4) / 2., 2.));
    k += float3(.92, .98, 1.) * exp(-pow((d + .8) / .85, 2.)) * (.20 + .90 * hi + .34 * lo);
    k += float3(.45, .86, 1.) * exp(-pow((d + 6.5) / 1.5, 2.)) * (.04 + .14 * hi + .08 * lo);
    k += float3(.26, .72, .94) * exp(d / 10.) * (.02 + .10 * hi + .05 * lo);
    c = mix(c, k, glass);
    c += (float3(.56, .91, 1.) * exp(-pow(front / 4.5, 2.)) * .85 + float3(.022, .468, 1.) * exp(-max(front, 0.) / 46.) * step(0., front) * .34) * inside * (1. - smoothstep(.75, 1., fill));
  }
  c = pow(c / (1. + c * .12), float3(1. / 2.2)) + (h(p * 3. + fract(T) * 61.) - .5) * .012 * night;
  if (turned > 0.) c = paged(p, land, c, inside);
  // the line, once it is the edge: what the pen's coats come to on a straight line, without a stroke to blur
  if (rim > 0.) {
    float3 halo = float3(.102, .608, .902);
    c = mix(c, halo, rim * .50 * rimw * 1.15 / 42.6 * exp(-d * d / 578.));
    c = mix(c, halo, rim * .55 * rimw * 1.05 / 15.0 * exp(-d * d / 72.));
    float along = clamp(dot(p - ink.xy, ink.zw) / dot(ink.zw, ink.zw), 0., 1.);
    float3 line = along < .5 ? mix(float3(1), float3(.769, .957, 1.), along * 2.) : mix(float3(.769, .957, 1.), float3(.161, .714, 1.), along * 2. - 1.);
    c = mix(c, line, rim * smoothstep(.5, -.5, abs(d) - rimw * .5));
  }
  return half4(half3(clamp(c, 0., 1.)), 1);
}`.replace("BEHIND", "0.12");
