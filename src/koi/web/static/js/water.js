// ---- The pond's water (T-563): a WebGL shader seen from above, with ripples and the fish bent by the waves.
// The light is calmer behind the words.
// All places are CSS pixels of the stage. Without WebGL pondWater() answers null and the fish canvas is shown as it is.
const WATER_FS = `precision highp float;uniform vec2 R;uniform float T,D,S;uniform sampler2D F;uniform vec4 P[10],Q;
float h(vec2 p){p=fract(p*vec2(123.34,456.21));p+=dot(p,p+45.32);return fract(p.x*p.y);}
float n(vec2 p){vec2 i=floor(p),f=fract(p);f=f*f*f*(f*(f*6.-15.)+10.);return mix(mix(h(i),h(i+vec2(1,0)),f.x),mix(h(i+vec2(0,1)),h(i+vec2(1,1)),f.x),f.y);}
float w(vec2 p){return n(p+vec2(T*.11,T*.05))*.6+n(p*2.1-vec2(T*.09,-T*.12))*.3+n(p*4.3+T*.1)*.1;}
float ca(vec2 p){vec2 q=p+1.3*vec2(w(p*.8),w(p*.8+7.3));float a=1.-abs(2.*n(q*1.7+T*.07)-1.),b=1.-abs(2.*n(q*2.3-T*.06+4.)-1.);return pow(a*b,5.);}
vec4 fs(vec2 p){return texture2D(F,p/R);}
void main(){vec2 p=vec2(gl_FragCoord.x/S,R.y-gl_FragCoord.y/S);vec2 q=p/230.;float e=.03;
float w0=w(q);vec2 G=vec2(w(q+vec2(e,0))-w0,w(q+vec2(0,e))-w0)/e;float rip=0.;
for(int i=0;i<10;i++){if(P[i].w>0.){vec2 d=p-P[i].xy;float r=length(d)+.01,a=P[i].z,x=r-a*105.;float k=sin(x*.13)*exp(-x*x*.0011)*exp(-a*1.1)*P[i].w;G+=d/r*k*1.1;rip+=k*(-d.x-d.y)/r;}}
vec2 u=p+G*9.;vec4 f=fs(u);
float sh=0.;vec2 o=vec2(16.,30.);for(int i=0;i<8;i++){float a=float(i)*.785;sh+=fs(u-o+vec2(cos(a),sin(a))*(4.+4.*mod(float(i),2.))).a;}sh/=8.;
float m=smoothstep(0.,180.,length(max(max(Q.xy-p,p-Q.zw),0.)));
float y=p.y/R.y,c=ca(q+G*.05)*mix(.08,1.,m);rip*=mix(.2,1.,m);
vec3 L=mix(vec3(.855,.910,.885),vec3(.690,.800,.765),smoothstep(0.,1.1,y+w0*.35-.1));
vec3 N=mix(vec3(.085,.185,.215),vec3(.050,.115,.140),smoothstep(0.,1.1,y+w0*.3-.1));
vec3 col=mix(L,N,D);col*=1.-sh*mix(.30,.45,D);col+=c*mix(.15,.075,D)*mix(vec3(1),vec3(.6,.95,1.),D);
vec3 fc=f.rgb*mix(1.,.86,D);col=col*(1.-f.a)+fc+f.a*c*.07;
col+=rip*mix(.17,.13,D);col+=(h(p+fract(T)*61.)-.5)*mix(.035,.03,D);gl_FragColor=vec4(col,1.);}`;
const WATER_VS = "attribute vec2 a;void main(){gl_Position=vec4(a,0,1);}";

function pondWater(canvas){
  const gl = canvas.getContext("webgl", {antialias:false, alpha:false});
  if (!gl) return null;
  const program = gl.createProgram();
  for (const [type, source] of [[gl.VERTEX_SHADER, WATER_VS], [gl.FRAGMENT_SHADER, WATER_FS]]){
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source); gl.compileShader(shader); gl.attachShader(program, shader);
  }
  gl.bindAttribLocation(program, 0, "a");
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return null;
  gl.useProgram(program);
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1,-1, 3,-1, -1,3]), gl.STATIC_DRAW);  // one triangle over everything
  gl.enableVertexAttribArray(0);
  gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
  const U = {};
  for (const name of ["R","T","D","S","P","Q"]) U[name] = gl.getUniformLocation(program, name);
  gl.bindTexture(gl.TEXTURE_2D, gl.createTexture());
  for (const [key, value] of [[gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE],
                              [gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR]])
    gl.texParameteri(gl.TEXTURE_2D, key, value);
  gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
  return {
    // fish: the 2D canvas; night: 0 day .. 1 night; drops: [x, y, born (ms), strength]
    draw({fish, width, height, scale, time, night, drops, now, words}){
      gl.viewport(0, 0, canvas.width, canvas.height);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, fish);
      gl.uniform2f(U.R, width, height);
      gl.uniform1f(U.S, scale);
      gl.uniform1f(U.T, time);
      gl.uniform1f(U.D, night);
      const ripples = new Float32Array(40);
      drops.forEach((d, i)=>ripples.set([d[0], d[1], (now - d[2]) / 1000, d[3]], i * 4));
      gl.uniform4fv(U.P, ripples);
      // behind the words the light is calm; it comes back over a wide soft step, so no edge shows
      if (words) gl.uniform4f(U.Q, words.x0, words.y0, words.x1, words.y1);
      else gl.uniform4f(U.Q, -999, -999, -999, -999);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    },
  };
}
