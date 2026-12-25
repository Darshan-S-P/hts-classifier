// The opening scene. The containers of a ship become the world map, then the codes of the schedule, then the duty on $100.
// Everything is drawn here: no video, no pictures. Scrolling moves the scene, `at` runs from 0 to 1.
(() => {
  const $ = id => document.getElementById(id), root = $('voyage'), scene = root.firstElementChild, acts = [...root.querySelectorAll('.act')];
  const still = matchMedia('(prefers-reduced-motion: reduce)').matches, cargo = $('cargo').getContext('2d');
  const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v)), mix = (a, b, k) => a + (b - a) * k;
  const step = (v, a, b) => { const k = clamp((v - a) / (b - a)); return k * k * (3 - 2 * k); };
  const PAINT = [[232, 93, 74], [244, 239, 226], [58, 148, 201], [255, 208, 46], [47, 122, 96], [232, 93, 74], [196, 214, 209], [23, 74, 104]];
  const PALE = [226, 243, 236], YELLOW = [255, 208, 46], COLS = 18, ROWS = 5, BOX = 38; // BOX: the container the story follows
  let w = 0, h = 0, small = false, at = 0, clock = 0, last = 0, landed = 0, paused = still, data = null, dots = [], shown = 0, turn = 0, tripStart = 0, asleep = false, held = -1, quality = 1, slow = 0;

  // ---- the sea ----
  const SEA = `precision highp float; uniform vec2 size; uniform float t, day, shore; uniform vec4 ship; uniform vec2 dir;
    float hash(vec2 p){ p = fract(p * vec2(123.34, 345.45)); p += dot(p, p + 34.345); return fract(p.x * p.y); }
    float noise(vec2 p){ vec2 i = floor(p), f = fract(p); f = f * f * (3. - 2. * f);
      return mix(mix(hash(i), hash(i + vec2(1, 0)), f.x), mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), f.x), f.y); }
    float waves(vec2 p){ float v = 0., a = .5; for (int i = 0; i < 5; i++) { v += a * abs(noise(p + t * .12 * float(i + 1)) * 2. - 1.); p = mat2(1.6, 1.2, -1.2, 1.6) * p; a *= .52; } return v; }
    void main(){
      vec2 px = vec2(gl_FragCoord.x, size.y - gl_FragCoord.y), uv = px / size, p = px / 190. + dir * t * .16;
      float e = .035, a = waves(p), b = waves(p + vec2(e, 0)), c = waves(p + vec2(0, e));
      vec3 n = normalize(vec3(a - b, a - c, .085));
      float swell = noise(p * .32 + 7.) * .65 + noise(p * .9) * .35;
      vec3 deep = mix(vec3(.010, .080, .112), vec3(.020, .235, .262), day), high = mix(vec3(.025, .250, .285), vec3(.090, .455, .440), day);
      vec3 col = mix(deep, high, swell * .85 + (.45 - a) * .5);
      float sun = smoothstep(1.15, 0., distance(uv, vec2(.86, .02)));
      float glint = pow(max(dot(n, normalize(vec3(.55, -.62, .56))), 0.), 22.);
      col += glint * mix(vec3(.24, .36, .34), vec3(.95, .74, .42), sun) * (.16 + .75 * sun) + sun * sun * vec3(.16, .085, .03);
      // the wake, in lengths of the ship: x runs back from the stern
      vec2 q = px - ship.xy; vec2 s = vec2(-dot(q, dir), dot(q, vec2(-dir.y, dir.x))) / ship.z; s.x -= .42;
      vec2 r = mat2(.8, .6, -.6, .8) * (px + dir * t * 58.) + noise(px / 26.) * 14.; float foam = noise(r / 13.) * .45 + noise(r.yx / 6.1 + 3.) * .35 + noise(r / 2.9) * .2;
      float behind = smoothstep(-.02, .05, s.x) * exp(-max(s.x, 0.) * 1.5), wide = .055 + max(s.x, 0.) * .1;
      float trail = behind * (smoothstep(wide, wide * .3, abs(s.y)) * .5 + smoothstep(.03, 0., abs(abs(s.y) - wide * 1.25)) * .5);
      float bow = smoothstep(.022, 0., abs(abs(s.y) - .085 - max(s.x + .84, 0.) * .11)) * smoothstep(-.9, -.75, s.x) * exp(-max(s.x + .84, 0.) * 2.2);
      col = mix(col, vec3(.86, .96, .93), clamp((trail + bow * .6) * smoothstep(.3, .75, foam) * ship.w, 0., .85));
      // the shore, in the color of the page below
      float edge = (1. - uv.y) - shore + (noise(vec2(px.x / 170., t * .25)) - .5) * .09 * smoothstep(0., .1, shore) + (noise(vec2(px.x / 38., t * .4)) - .5) * .018;
      vec3 sand = vec3(.914, .945, .925);
      col = mix(col, vec3(.45, .78, .72), smoothstep(.2, 0., edge) * .55 * step(.001, shore));
      col = mix(col, vec3(.95, .985, .97), smoothstep(.03, .0, edge) * step(.001, shore) * (.55 + .45 * foam));
      col = mix(col, sand, smoothstep(.004, -.004, edge) * step(.001, shore));
      col += (hash(px + fract(t)) - .5) * .018;
      gl_FragColor = vec4(col, 1.);
    }`;
  const gl = $('sea').getContext('webgl', { antialias: false, alpha: false }), uni = {};
  const shader = (type, code) => { const s = gl.createShader(type); gl.shaderSource(s, code); gl.compileShader(s); return s; };
  let sea = !!gl;
  if (gl) {
    const prog = gl.createProgram();
    gl.attachShader(prog, shader(gl.VERTEX_SHADER, 'attribute vec2 p; void main(){ gl_Position = vec4(p, 0., 1.); }'));
    gl.attachShader(prog, shader(gl.FRAGMENT_SHADER, SEA)); gl.linkProgram(prog);
    sea = gl.getProgramParameter(prog, gl.LINK_STATUS);
    if (sea) {
      gl.useProgram(prog); gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
      const p = gl.getAttribLocation(prog, 'p'); gl.enableVertexAttribArray(p); gl.vertexAttribPointer(p, 2, gl.FLOAT, false, 0, 0);
      ['size', 't', 'day', 'shore', 'ship', 'dir'].forEach(n => { uni[n] = gl.getUniformLocation(prog, n); });
    }
  }
  $('sea').hidden = !sea; // the color behind it is enough
  $('sea').addEventListener('webglcontextlost', () => { sea = false; $('sea').hidden = true; });

  // ---- places on the screen ----
  let mapBox, viewBox, seaScale = 1;
  function resize() {
    w = scene.clientWidth; h = scene.clientHeight; small = w < 900;
    const dpr = Math.min(devicePixelRatio || 1, 2);
    $('cargo').width = w * dpr; $('cargo').height = h * dpr; cargo.setTransform(dpr, 0, 0, dpr, 0, 0);
    seaScale = Math.min(1, Math.sqrt(9e5 / (w * h))) * quality; // water is soft: about 900,000 pixels are enough for any screen
    $('sea').width = Math.round(w * seaScale); $('sea').height = Math.round(h * seaScale);
    if (gl) gl.viewport(0, 0, $('sea').width, $('sea').height);
    const mw = small ? w * .94 : Math.min(w * .58, h * 1.25), mh = mw * 42 / 96;
    mapBox = { x: small ? w * .03 : w * .975 - mw, y: small ? h * .2 : h * .15, w: mw, h: mh };
    const side = small ? Math.min(w * .84, h * .3) : Math.min(w * .38, h * .62);
    viewBox = { x: small ? (w - side) / 2 : w * .74 - side / 2, y: small ? h * .15 : h * .53 - side / 2, side };
    held = -1;
  }
  // the ship: middle, length, visibility. It waits at the lower right, comes close, then sails away.
  function shipAt() {
    const near = step(at, .13, .3), away = step(at, .4, .56), L = small ? Math.min(w * .62, 340) : Math.min(w * .36, 620);
    const x = mix(mix(small ? w * .4 : w * .77, small ? w * .5 : w * .72, near), w * 1.35, away), y = mix(mix(small ? h * .92 : h * .83, small ? h * .33 : h * .5, near), h * .1, away);
    return { x: x + Math.sin(clock * .5) * 4, y: y + Math.cos(clock * .4) * 3, L: L * mix(1, small ? 1.45 : 1.3, near), a: -.2 + Math.sin(clock * .33) * .008, on: away < 1 };
  }
  const deck = (s, i) => { // container i, in screen pixels
    const u = (i % COLS - (COLS - 1) / 2) / COLS * .7 + .055, v = ((i / COLS | 0) - (ROWS - 1) / 2) / ROWS * .122, c = Math.cos(s.a), n = Math.sin(s.a);
    return [s.x + (u * c - v * n) * s.L, s.y + (u * n + v * c) * s.L];
  };
  function drawShip(s) {
    const L = s.L, c = cargo; c.save(); c.translate(s.x, s.y); c.rotate(s.a);
    const hull = (g, dx, dy) => { c.beginPath(); c.moveTo(-L * .48 + dx, -L * g * .86 + dy); c.lineTo(L * .36 + dx, -L * g + dy); c.quadraticCurveTo(L * .47 + dx, -L * g * .75 + dy, L * .52 + dx, dy); c.quadraticCurveTo(L * .47 + dx, L * g * .75 + dy, L * .36 + dx, L * g + dy); c.lineTo(-L * .48 + dx, L * g * .86 + dy); c.closePath(); };
    c.fillStyle = 'rgb(0 18 24 / .38)'; hull(.082, L * .012, L * .034); c.fill();
    c.fillStyle = '#7d2f2b'; hull(.081, 0, 0); c.fill();
    c.fillStyle = '#2d3f45'; hull(.073, 0, 0); c.fill();
    c.fillStyle = '#eef3ee'; c.fillRect(-L * .435, -L * .07, L * .075, L * .14); // bridge
    c.fillStyle = '#9fb4b3'; c.fillRect(-L * .418, -L * .05, L * .025, L * .1);
    c.fillStyle = '#e85d4a'; c.fillRect(-L * .468, -L * .018, L * .022, L * .036); // funnel
    c.strokeStyle = '#dfe9e5'; c.lineWidth = Math.max(1, L * .003); c.beginPath(); c.moveTo(L * .43, -L * .022); c.lineTo(L * .47, 0); c.lineTo(L * .43, L * .022); c.stroke();
    c.restore();
  }
  function box(x, y, bw, bh, a, color, alpha) {
    const c = cargo; c.globalAlpha = alpha; c.fillStyle = `rgb(${color[0] | 0} ${color[1] | 0} ${color[2] | 0})`;
    if (!a) return c.fillRect(x - bw / 2, y - bh / 2, bw, bh);
    c.save(); c.translate(x, y); c.rotate(a); c.fillRect(-bw / 2, -bh / 2, bw, bh);
    if (bw > 9) { c.fillStyle = 'rgb(255 255 255 / .22)'; c.fillRect(-bw / 2, -bh / 2, bw, bh * .22); c.fillStyle = 'rgb(0 20 26 / .16)'; for (let i = 1; i < 5; i++) c.fillRect(-bw / 2 + bw * i / 5, -bh / 2, .7, bh); }
    c.restore();
  }

  // ---- one picture ----
  function draw() {
    const s = shipAt(), dir = [Math.cos(s.a), Math.sin(s.a)], e = data && data.examples[shown];
    const day = step(at, .1, .95), shore = step(at, .93, 1) * .12;
    if (sea) {
      const k = seaScale; // the shader works in the pixels of its canvas, so sizes are given in them too
      gl.uniform2f(uni.size, w * k, h * k); gl.uniform1f(uni.t, clock); gl.uniform1f(uni.day, day); gl.uniform1f(uni.shore, shore);
      gl.uniform4f(uni.ship, s.x * k, s.y * k, s.L * k, s.on ? 1 : 0); gl.uniform2f(uni.dir, dir[0], dir[1]);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    }
    cargo.clearRect(0, 0, w, h); cargo.globalAlpha = 1;
    const cw = s.L * .7 / COLS * .9, ch = s.L * .122 / ROWS * .86, out = data ? step(at, .12, .3) : 0, field = step(at, .42, .56), hundred = step(at, .74, .86);
    if (s.on) {
      drawShip(s);
      for (let i = 0; i < COLS * ROWS; i++) { const [x, y] = deck(s, i), pulse = i === BOX && out > .8 ? 1 : 0; box(x, y, cw, ch, s.a, i === BOX ? YELLOW : PAINT[(i * 7 + (i / COLS | 0) * 3) % 8], pulse || out < .8 ? 1 : mix(1, .62, step(at, .26, .34))); }
      cargo.globalAlpha = 1;
      if (at > .26 && at < .5) { const [x, y] = deck(s, BOX), r = step(at, .26, .33) * (1 - step(at, .42, .46)); cargo.save(); cargo.translate(x, y); cargo.rotate(s.a); cargo.globalAlpha = r; cargo.strokeStyle = '#fff'; cargo.lineWidth = 2; const g = 5 + Math.sin(clock * 2.4) * 1.5; cargo.strokeRect(-cw / 2 - g, -ch / 2 - g, cw + g * 2, ch + g * 2); cargo.restore(); }
    }
    if (!data) return;
    const cell = mapBox.w / 96, side = viewBox.side, across = Math.ceil(Math.sqrt(dots.length)), fc = side / across, hc = side / 10;
    const lv = e ? [data.codes, ...e.levels.map(l => l.left)] : [1], pos = clamp((at - .52) / .14) * (lv.length - 1), li = Math.min(lv.length - 1, Math.floor(pos)), lk = step(pos - li, .25, 1);
    const left = n => Math.max(1, Math.round(dots.length * n / data.codes)), n0 = left(lv[li]), n1 = left(lv[Math.min(li + 1, lv.length - 1)]);
    const flown = clock - landed;
    if (out < 1 || field > 0) for (const d of dots) {
      const go = still ? 1 : step(flown, .5 + d.far * 1.5, 1.7 + d.far * 1.7), back = step(out, d.lag * .45, .55 + d.lag * .45), k = go * (1 - back);
      const f = step(field, d.lag * .4, .6 + d.lag * .4), g = step(hundred, d.lag * .35, .65 + d.lag * .35);
      if (k <= 0 && f <= 0) continue;
      const [dx, dy] = deck(s, d.slot);
      const mx = mapBox.x + (d.x + .5) * cell, my = mapBox.y + (d.y + .5) * cell, curve = Math.sin(k * Math.PI) * (d.lag - .5) * h * .25;
      let x = mix(dx, mx, k) + curve * .5, y = mix(dy, my, k) - Math.sin(k * Math.PI) * h * .1 + curve, bw = mix(cw, cell * .74, k), bh = mix(ch, cell * .74, k), a = s.a * (1 - k), alpha = mix(1, d.us ? .95 : .34, k), color = d.paint.map((v, i) => mix(v, PALE[i], k));
      if (f > 0) {
        const fx = viewBox.x + (d.col + .5) * fc, fy = viewBox.y + (d.row + .5) * fc, kept = mix(d.rank < n0 ? 1 : 0, d.rank < n1 ? 1 : 0, lk), one = d.rank === 0;
        x = mix(x, fx, f); y = mix(y, fy, f) - Math.sin(f * Math.PI) * h * .06; a *= 1 - f;
        const big = one ? 1 + step(pos, lv.length - 1.8, lv.length - 1) * 1.6 : 1;
        bw = mix(bw, fc * mix(.34, .8, kept) * big, f); bh = mix(bh, fc * mix(.34, .8, kept) * big, f); alpha = mix(alpha, mix(.28, 1, kept), f);
        const tone = one ? YELLOW : kept > .5 && li ? [168, 226, 208] : PALE; color = color.map((v, i) => mix(v, tone[i], f));
        if (g > 0) {
          const j = d.rank % 100, due = clamp((e ? e.duty : 0) - j);
          x = mix(x, viewBox.x + (j % 10 + .5) * hc, g); y = mix(y, viewBox.y + ((j / 10 | 0) + .5) * hc, g);
          bw = mix(bw, hc * .84, g); bh = mix(bh, hc * .84, g); alpha = mix(alpha, d.rank < 100 ? 1 : 0, g);
          color = color.map((v, i) => mix(v, mix([33, 120, 116][i], YELLOW[i], due), g));
        }
      }
      if (alpha > .01) box(x, y, bw, bh, Math.abs(a) < .01 ? 0 : a, color, alpha);
    }
    if (e && hundred > .98) { // the cents
      const j = Math.floor(e.duty), part = e.duty - j;
      if (part && j < 100) { cargo.globalAlpha = 1; cargo.fillStyle = 'rgb(33 120 116)'; const x = viewBox.x + (j % 10 + .08) * hc, y = viewBox.y + ((j / 10 | 0) + .08) * hc; cargo.fillRect(x, y, hc * .84, hc * .84); cargo.fillStyle = 'rgb(255 208 46)'; cargo.fillRect(x, y, hc * .84 * part, hc * .84); }
    }
    // a shipment on its way to the United States
    if (e && out < .5 && flown > 3) {
      const since = still ? 9 : clock - tripStart, k = step(since, .1, 1.7), fade = (1 - step(out, 0, .3)) * step(flown, 3, 3.4), P = ([x, y]) => [mapBox.x + x * cell, mapBox.y + y * cell], a = P(e.at), b = P(data.map.to), m = [(a[0] + b[0]) / 2, Math.min(a[1], b[1]) - Math.abs(a[0] - b[0]) / 5 - 14];
      const point = q => [0, 1].map(i => (1 - q) * (1 - q) * a[i] + 2 * q * (1 - q) * m[i] + q * q * b[i]);
      cargo.globalAlpha = fade; cargo.strokeStyle = 'rgb(255 208 46)'; cargo.lineWidth = 2.5; cargo.lineCap = 'round'; cargo.beginPath(); cargo.moveTo(...a);
      for (let i = 1; i <= 40; i++) cargo.lineTo(...point(k * i / 40)); cargo.stroke();
      const [x, y] = point(k); cargo.fillStyle = '#fff'; cargo.beginPath(); cargo.arc(...a, 4, 0, 7); cargo.fill(); cargo.fillStyle = 'rgb(255 208 46)'; cargo.fillRect(x - 6, y - 6, 12, 12);
    }
    cargo.globalAlpha = 1;
  }

  // ---- the words ----
  const el = (tag, text, cls) => { const e = document.createElement(tag); if (text != null) e.textContent = text; if (cls) e.className = cls; return e; };
  function words() {
    const e = data.examples[shown], n = x => x.toLocaleString('en-US');
    $('load').replaceChildren(el('p', `From ${e.from}`, 'soft'), el('b', e.product), el('p', e.levels.at(-1).code, 'code'), el('p', `Duty ${e.duty}%`));
    const cell = mapBox.w / 96, x = mapBox.x + e.at[0] * cell, y = mapBox.y + e.at[1] * cell;
    if (small) { $('load').style.left = '1rem'; $('load').style.top = `${mapBox.y + mapBox.h + 8}px`; } else { $('load').style.left = `${clamp(x + 14, 16, w - 270)}px`; $('load').style.top = `${y + 18}px`; }
    $('product').textContent = `${e.product}, from ${e.from}`; $('ruling').textContent = `Customs ruled on it in ${e.ruling}.`;
    $('levels').replaceChildren(...[[null, 'The whole schedule', data.codes], ...e.levels.map((l, i) => [l.code, i ? l.text : 'Its chapter', l.left])].map(([code, text, count]) => { const li = el('li'); li.append(el('b', code || 'All', 'code'), el('span', text), el('span', count === 1 ? '1 code' : `${n(count)} codes`, 'left')); return li; }));
    $('due').textContent = `$${e.duty.toLocaleString('en-US', { minimumFractionDigits: e.duty % 1 ? 2 : 0 })} on every $100.`;
    $('parts').replaceChildren(...e.parts.map(p => el('li', p)));
  }
  const SPANS = [[-1, .12], [.24, .42], [.5, .74], [.81, 1.1]];
  function place() {
    acts.forEach((a, i) => {
      const [from, to] = SPANS[i], on = i && !data ? 0 : step(at, from, from + .05) * (1 - step(at, to, to + .05)), o = i ? on : 1 - step(at, .05, .14);
      a.style.opacity = o; a.style.visibility = o < .02 ? 'hidden' : 'visible'; if (!still) a.style.translate = `0 ${at < from + .05 && i ? (1 - o) * 40 : (o - 1) * 40}px`;
    });
    const seen = data && at < .1 && clock - landed > (still ? 0 : 3.2) && (still || clock - tripStart > .9);
    $('load').classList.toggle('on', !!seen);
    const rows = [...$('levels').children], pos = clamp((at - .52) / .14) * (rows.length - 1); rows.forEach((li, i) => li.classList.toggle('on', pos >= i - .3));
  }

  // ---- time ----
  function goal() { const r = root.getBoundingClientRect(), run = r.height - h; return run > 0 ? clamp(-r.top / run) : 0; }
  function frame(now) {
    const dt = Math.min(.05, (now - last) / 1000 || 0); last = now;
    slow = clamp(slow + (dt > .03 ? 1 : -1), 0, 60); // a device that cannot keep up gets fewer pixels of water
    if (slow === 60 && !paused && quality > .4) { quality *= .7; slow = 0; resize(); }
    if (!paused) clock += dt;
    const to = goal(); at = still || Math.abs(to - at) < .0004 ? to : at + (to - at) * (1 - Math.exp(-dt * 9));
    if (data && !paused && at < .02 && clock - tripStart > 6.5) next();
    if (!paused || at !== held) { place(); draw(); held = at; }
    if (!asleep) requestAnimationFrame(frame);
  }
  function next() { turn++; shown = turn % data.examples.length; tripStart = clock; words(); }
  const wake = off => { if (asleep && !off) { asleep = false; last = performance.now(); requestAnimationFrame(frame); } else asleep = off; };
  let visible = true;
  new IntersectionObserver(([x]) => { visible = x.isIntersecting; wake(!visible || document.hidden); }).observe(root);
  document.addEventListener('visibilitychange', () => wake(!visible || document.hidden));
  new ResizeObserver(() => { resize(); if (data) words(); }).observe(scene);
  const label = () => { $('pause').textContent = paused ? 'Play' : 'Pause'; };
  $('pause').onclick = () => { paused = !paused; label(); };
  resize(); label(); at = goal(); requestAnimationFrame(frame);

  window.opening = d => { // the answer of /api/hts/examples
    if (!d.examples.length) return;
    const land = [...d.map.land.map(p => [...p, 0]), ...d.map.us.map(p => [...p, 1])], [ux, uy] = d.map.to, across = Math.ceil(Math.sqrt(land.length)), slot = i => i * 37 % (COLS * ROWS);
    const cells = land.map((_, i) => [i % across, i / across | 0]).sort((a, b) => Math.hypot(a[0] - across * .62, a[1] - across * .4) - Math.hypot(b[0] - across * .62, b[1] - across * .4));
    // the dot of the followed container comes first: it is the one code left at the end
    const list = land.map((p, i) => ({ x: p[0], y: p[1], us: p[2], slot: slot(i), lag: (i * 7919 % 997) / 997, far: Math.min(1, Math.hypot(p[0] - ux, p[1] - uy) / 66) })).sort((a, b) => (b.slot === BOX) - (a.slot === BOX) || a.lag - b.lag);
    dots = list.map((o, i) => ({ ...o, rank: i, col: cells[i][0], row: cells[i][1], paint: o.slot === BOX ? YELLOW : PAINT[(o.slot * 7 + (o.slot / COLS | 0) * 3) % 8] }));
    data = d; landed = still ? clock - 9 : clock; tripStart = landed + 3; held = -1; words(); $('counts').textContent = `We search ${d.rulings.toLocaleString('en-US')} customs rulings and the wording of the schedule.`; $('notes').textContent = `The wording is the official one. The legal notes, ${d.notes.toLocaleString('en-US')} paragraphs, can overrule it.`;
  };
})();
