/** The desktop gone dark and out of focus, one window of lit glass in it, and GAIA's light on both. */
export const ROOM_FRAGMENT = `#version 300 es
precision highp float;
uniform vec2 R,WS;uniform float S,T,show,night,haze,fill,radius,glow,sag;uniform vec4 box;uniform vec3 orb,lamp;uniform sampler2D sharp,soft;out vec4 frag;
float h(vec2 p){p=fract(p*vec2(123.34,456.21));p+=dot(p,p+45.32);return fract(p.x*p.y);}
float n2(vec2 p){vec2 i=floor(p),f=fract(p);f=f*f*f*(f*(f*6.-15.)+10.);return mix(mix(h(i),h(i+vec2(1,0)),f.x),mix(h(i+vec2(0,1)),h(i+1.),f.x),f.y);}
vec3 lin(vec3 c){return pow(c,vec3(2.2));}
vec2 at(vec2 p){float k=max(R.x/WS.x,R.y/WS.y);return (p-R*.5)/(k*WS)+.5;}
vec3 near(vec2 p,float lod){return lin(textureLod(sharp,at(p),lod).rgb);}
vec3 far(vec2 p){return lin(texture(soft,at(p)).rgb);}
// the desktop by blue light: its shapes stay, its own colour goes
vec3 blue(vec3 c){float y=dot(c,vec3(.21,.72,.07));return mix(vec3(y),c,.05)*vec3(.030,.355,.98);}
float dip(vec2 p){float x=(p.x-orb.x)/112.;return sag*exp(-x*x)*(1.-smoothstep(0.,150.,p.y-(box.y-box.w)));}
float sd(vec2 p){p.y-=dip(p);vec2 q=abs(p-box.xy)-box.zw+radius;return length(max(q,0.))+min(max(q.x,q.y),0.)-radius;}
void main(){
 vec2 p=gl_FragCoord.xy/S;p.y=R.y-p.y;
 vec3 raw=mix(near(p,haze*3.6),far(p),smoothstep(.2,1.,haze));
 vec2 cv=(p/R-vec2(.5,.52))*vec2(1.05,1.2);
 vec3 dark=blue(raw)*mix(.135,.060,smoothstep(.05,.62,length(cv)))+vec3(.0004,.0023,.0070);
 // what still shows of the desktop leans to GAIA's blue, so a warm picture does not turn the room brown
 vec3 tint=mix(raw,dot(raw,vec3(.21,.72,.07))*vec3(.34,.86,1.75),.62*smoothstep(.3,.9,night));
 vec3 c=mix(tint,dark,night);
 // the line lights the room as it is written, and GAIA does once it is here
 vec2 l=(p-lamp.xy)/170.;c+=(vec3(.0075,.235,.57)*exp(-dot(l,l))+vec3(.0020,.062,.180)*exp(-length(l)*.75))*lamp.z*.42;
 vec2 g=(p-orb.xy)/max(orb.z,1.);c+=(vec3(.006,.205,.52)*exp(-dot(g,g)*.40)*.26+vec3(.02,.40,.86)*exp(-dot(g,g)*.95)*.10)*glow;
 float d=sd(p);
 // the pane lights the room a little too
 c+=vec3(.0033,.114,.347)*exp(-max(d,0.)/70.)*.20*fill*(1.-smoothstep(.7,-.7,d));
 c*=1.-.40*exp(-max(sd(p-vec2(0.,22.)),0.)/46.)*fill*(1.-smoothstep(.7,-.7,d));
 // the glass spreads from under GAIA; its front is where it is still catching
 vec2 land=vec2(orb.x,box.y-box.w);float front=fill*length(box.zw*2.3)-length((p-land)*vec2(1.,1.08))+16.*n2(p*.0085+T*.6);
 float in_=smoothstep(.7,-.7,d)*smoothstep(-12.,10.,front)*smoothstep(.02,.07,fill);
 if(in_>0.){
  vec2 e=vec2(1.,0.),n=normalize(vec2(sd(p+e.xy)-sd(p-e.xy),sd(p+e.yx)-sd(p-e.yx))+1e-5);
  vec2 u=(p-box.xy)/box.zw*.5+.5;
  float t=clamp(1.+d/28.,0.,1.),throw_=(1.-sqrt(max(0.,1.-t*t)))*42.;
  vec2 bent=p-n*throw_;
  // clearer than the room around it: through the glass the desktop is nearly in focus again
  vec3 seen=mix(far(bent),vec3(near(p-n*throw_*.95,4.).r,near(bent,4.).g,near(p-n*throw_*1.06,4.).b),.42);
  float y0=dot(seen,vec3(.21,.72,.07));
  float tt=T*.13;vec2 q=vec2(u.x*box.z/box.w,u.y);vec2 w=vec2(n2(q*1.2+tt),n2(q*1.2+vec2(4.,-tt)))-.5;
  float y=u.y+w.y*.20;
  vec3 sky=mix(vec3(.0020,.108,.345),vec3(.0045,.235,.630),smoothstep(-.10,.60,y));sky=mix(sky,vec3(.035,.470,.960),smoothstep(.45,1.12,y));
  vec3 k_=sky*mix(.60,.80,u.y)+mix(vec3(y0),seen,.03)*vec3(.004,.43,1.)*mix(.30,.62,smoothstep(.0,1.,u.y));
  float f=q.x*1.1+q.y*.9+w.x*1.3,k=pow(.5+.5*sin(f*3.+tt*2.),4.);
  k_+=vec3(.012,.19,.32)*k*.30;
  vec2 v=(p-orb.xy)/max(orb.z,1.);k_+=vec3(.022,.468,1.)*exp(-dot(v,v)*.34)*.30*glow;
  float face=dot(n,normalize(vec2(-.30,-1.))),hi=pow(max(0.,face),1.8),lo=pow(max(0.,-face),3.);
  k_*=1.-.14*exp(-pow((d+3.4)/2.,2.));
  k_+=vec3(.92,.98,1.)*exp(-pow((d+.8)/.85,2.))*(.20+.90*hi+.34*lo);
  k_+=vec3(.45,.86,1.)*exp(-pow((d+6.5)/1.5,2.))*(.04+.14*hi+.08*lo);
  k_+=vec3(.26,.72,.94)*exp(d/10.)*(.02+.10*hi+.05*lo);
  c=mix(c,k_,in_);
  c+=(vec3(.56,.91,1.)*exp(-pow(front/4.5,2.))*.85+vec3(.022,.468,1.)*exp(-max(front,0.)/46.)*step(0.,front)*.34)*smoothstep(.7,-.7,d)*(1.-smoothstep(.75,1.,fill));
 }
 c=pow(c/(1.+c*.12),vec3(1./2.2));c+=(h(gl_FragCoord.xy+fract(T)*61.)-.5)*.012;
 frag=vec4(clamp(c,0.,1.)*show,show);
}
`;
