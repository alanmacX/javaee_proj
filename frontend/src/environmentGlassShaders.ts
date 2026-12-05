export const vertex = `attribute vec2 position;
void main(){gl_Position=vec4(position,0.,1.);}`;
export const fragment = `precision highp float;
uniform vec2 viewport, imageSize;
uniform vec4 bounds;
uniform float radius, dark, pixelRatio, surfaceRole;
uniform sampler2D frosted;
float distanceToGlass(vec2 p){
  vec2 q=abs(p-bounds.xy-bounds.zw*.5)-(bounds.zw*.5-radius);
  return length(max(q,0.))+min(max(q.x,q.y),0.)-radius;
}
vec2 sceneUV(vec2 p){
  float cover=max(viewport.x/imageSize.x,viewport.y/imageSize.y);
  return clamp((p-viewport*.5)/(imageSize*cover)+.5,vec2(.001),vec2(.999));
}
void main(){
  vec2 p=vec2(gl_FragCoord.x/pixelRatio,viewport.y-gl_FragCoord.y/pixelRatio);
  float d=distanceToGlass(p);
  if(d>30.) discard;
  float shadowDistance=max(distanceToGlass(p-vec2(0.,1.5)),0.);
  float shadowAlpha=mix(.095,.11,surfaceRole)*mix(1.,1.1,dark)*exp(-.5*shadowDistance*shadowDistance/49.);
  vec3 shadowColor=vec3(.035,.04,.045);
  if(d>1.) {
    gl_FragColor=vec4(shadowColor*shadowAlpha,shadowAlpha);
    return;
  }
  float inside=max(-d,0.);
  vec2 gradient=vec2(distanceToGlass(p+vec2(.5,0.))-distanceToGlass(p-vec2(.5,0.)),distanceToGlass(p+vec2(0.,.5))-distanceToGlass(p-vec2(0.,.5)));
  // Rounded, rough glass perimeter: thickness stays inside the front surface.
  float curvedEdge=1.-smoothstep(0.,mix(4.5,3.,surfaceRole),inside);
  vec3 normal=normalize(vec3(gradient*curvedEdge*.30,1.));
  vec3 ray=refract(vec3(0.,0.,-1.),normal,1./1.46);
  vec2 hit=p+ray.xy/max(-ray.z,.1)*12.;
  vec3 environment=texture2D(frosted,sceneUV(hit)).rgb;
  // The perimeter scatters a little more light inside the same frosted material.
  float edgeScatter=exp(-inside/5.);
  vec3 diffuse=(texture2D(frosted,sceneUV(hit+vec2(10.,0.))).rgb
    +texture2D(frosted,sceneUV(hit-vec2(10.,0.))).rgb
    +texture2D(frosted,sceneUV(hit+vec2(0.,10.))).rgb
    +texture2D(frosted,sceneUV(hit-vec2(0.,10.))).rgb)*.25;
  environment=mix(environment,diffuse,edgeScatter*.6);
  float luminance=dot(environment,vec3(.2126,.7152,.0722));
  // Adapt luminance for readable labels while keeping spatial warmth and top-lit depth.
  vec3 chroma=environment-vec3(luminance);
  float studioLight=mix(.032,-.022,clamp(p.y/max(viewport.y,1.),0.,1.))*(1.-surfaceRole*.5);
  float materialLuminance=mix(.46+.42*luminance,.098+.40*luminance,dark)+studioLight;
  vec3 color=clamp(vec3(materialLuminance)+chroma*1.08,vec3(.035),vec3(.94));
  // Broad, low-contrast environment reflection on the curved frosted perimeter.
  // Its color comes from the room; there is no white rim or displaced rear plate.
  vec3 roomLight=texture2D(frosted,sceneUV(vec2(viewport.x*.12,viewport.y*.32))).rgb;
  float facingLight=max(dot(gradient,normalize(vec2(-.65,-.76))),0.);
  float facingShade=max(dot(gradient,normalize(vec2(.65,.76))),0.);
  vec3 reflection=mix(roomLight,environment,.35);
  color=mix(color,reflection,curvedEdge*(.10+.06*facingLight));
  // Diffuse, rounded sidewall exists in the resting state as well as on hover.
  color*=1.+curvedEdge*(facingLight*.03-facingShade*.055);
  color=mix(color,vec3(materialLuminance)+chroma*.85,surfaceRole*.10);
  // A softly rolled lip, confined within the arc, carries the finest edge cue.
  float lip=1.-smoothstep(.15,.9,inside);
  color=mix(color,reflection,lip*facingLight*.065);
  float coverage=1.-smoothstep(-.65,.65,d);
  float shadowVisible=shadowAlpha*(1.-coverage);
  gl_FragColor=vec4(color*coverage+shadowColor*shadowVisible,coverage+shadowVisible);
}`;
