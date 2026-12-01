// A Minecraft player drawn in 3D with the plain 2D canvas (no WebGL needed).
// Every face of every box is a flat parallelogram on screen (orthographic view), so each
// one is the matching piece of the skin texture drawn with an affine transform, back to
// front. Drag to turn, scroll to zoom; optional cape and walking animation.
(function () {
  'use strict';

  // Box faces: which part of the texture (u, v, w, h in texture pixels, from the box's
  // texture corner and size) and which corners (top-left, top-right, bottom-left) as seen
  // from outside. Box spans -w/2..w/2 (x), -h/2..h/2 (y), -d/2..d/2 (z); the player faces +z.
  function faces(w, h, d) {
    const X = w / 2, Y = h / 2, Z = d / 2;
    return [
      { n: [0, 0, 1], uv: [d, d, w, h], c: [[-X, Y, Z], [X, Y, Z], [-X, -Y, Z]] },            // front
      { n: [0, 0, -1], uv: [d + w + d, d, w, h], c: [[X, Y, -Z], [-X, Y, -Z], [X, -Y, -Z]] }, // back
      { n: [-1, 0, 0], uv: [0, d, d, h], c: [[-X, Y, -Z], [-X, Y, Z], [-X, -Y, -Z]] },        // right side
      { n: [1, 0, 0], uv: [d + w, d, d, h], c: [[X, Y, Z], [X, Y, -Z], [X, -Y, Z]] },         // left side
      { n: [0, 1, 0], uv: [d, 0, w, d], c: [[-X, Y, -Z], [X, Y, -Z], [-X, Y, Z]] },           // top
      { n: [0, -1, 0], uv: [d + w, 0, w, d], c: [[-X, -Y, Z], [X, -Y, Z], [-X, -Y, -Z]] },    // bottom
    ];
  }

  function parts(slim, old) {
    const aw = slim ? 3 : 4;
    const P = [];
    // name, size, texture corner, centre, pivot (for swinging), overlay texture corner, overlay inflate
    const add = (name, size, uv, at, pivot, over, inflate, swing) => P.push({ name, size, uv, at, pivot, over, inflate, swing });
    add('head', [8, 8, 8], [0, 0], [0, 28, 0], null, [32, 0], 0.5, 0);
    add('body', [8, 12, 4], [16, 16], [0, 18, 0], null, old ? null : [16, 32], 0.25, 0);
    add('rarm', [aw, 12, 4], [40, 16], [-(4 + aw / 2), 18, 0], [-(4 + aw / 2), 24, 0], old ? null : [40, 32], 0.25, 1);
    add('larm', [aw, 12, 4], old ? [40, 16] : [32, 48], [4 + aw / 2, 18, 0], [4 + aw / 2, 24, 0], old ? null : [48, 48], 0.25, -1);
    add('rleg', [4, 12, 4], [0, 16], [-2, 6, 0], [-2, 12, 0], old ? null : [0, 32], 0.25, -1);
    add('lleg', [4, 12, 4], old ? [0, 16] : [16, 48], [2, 6, 0], [2, 12, 0], old ? null : [0, 48], 0.25, 1);
    return P;
  }

  const rotX = (p, a) => { const c = Math.cos(a), s = Math.sin(a); return [p[0], p[1] * c - p[2] * s, p[1] * s + p[2] * c]; };
  const rotY = (p, a) => { const c = Math.cos(a), s = Math.sin(a); return [p[0] * c + p[2] * s, p[1], -p[0] * s + p[2] * c]; };
  const add3 = (a, b) => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
  const sub3 = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];

  class SkinBox {
    constructor(width = 220, height = 300) {
      this.canvas = document.createElement('canvas');
      this.canvas.className = 'skinbox';
      this.ratio = window.devicePixelRatio || 1;
      this.canvas.width = width * this.ratio;
      this.canvas.height = height * this.ratio;
      this.canvas.style.width = `${width}px`;
      this.canvas.style.height = `${height}px`;
      this.canvas.style.touchAction = 'none';
      this.yaw = 0.55;     // a slight turn, like the WebGL viewer
      this.pitch = -0.12;
      this.zoom = 1;
      this.walk = false;
      this.skin = null;
      this.cape = null;
      this.slim = false;
      this.t = 0;
      this._drag = null;
      this.canvas.addEventListener('pointerdown', (e) => {
        this._drag = { x: e.clientX, y: e.clientY, yaw: this.yaw, pitch: this.pitch };
        this.canvas.setPointerCapture(e.pointerId);
        this.canvas.style.cursor = 'grabbing';
      });
      this.canvas.addEventListener('pointermove', (e) => {
        if (!this._drag) return;
        this.yaw = this._drag.yaw + (e.clientX - this._drag.x) * 0.012;
        this.pitch = Math.max(-1.2, Math.min(1.2, this._drag.pitch + (e.clientY - this._drag.y) * 0.008));
        this.draw();
      });
      const end = () => { this._drag = null; this.canvas.style.cursor = ''; };
      this.canvas.addEventListener('pointerup', end);
      this.canvas.addEventListener('pointercancel', end);
      this.canvas.addEventListener('wheel', (e) => {
        e.preventDefault();
        this.zoom = Math.max(0.5, Math.min(2.5, this.zoom * (e.deltaY < 0 ? 1.1 : 1 / 1.1)));
        this.draw();
      }, { passive: false });
    }

    _load(src) {
      return new Promise((resolve) => {
        if (!src) { resolve(null); return; }
        const img = new Image();
        img.onload = () => resolve(img);
        img.onerror = () => resolve(null);
        img.src = src;
      });
    }

    async loadSkin(src, slim) {
      this.slim = !!slim;
      this.skin = await this._load(src);
      this.noHat = this.skin ? this._solidOldHat(this.skin) : false;
      this.draw();
    }

    // Old 64x32 skins often have a solid hat area; Minecraft ignores the hat layer then.
    _solidOldHat(img) {
      if (img.height !== img.width / 2) return false;
      try {
        const k = img.width / 64;
        const c = document.createElement('canvas');
        c.width = 32 * k; c.height = 16 * k;
        const g = c.getContext('2d');
        g.drawImage(img, 32 * k, 0, 32 * k, 16 * k, 0, 0, 32 * k, 16 * k);
        const a = g.getImageData(0, 0, c.width, c.height).data;
        for (let i = 3; i < a.length; i += 4) if (a[i] < 128) return false;
        return true;
      } catch (_) {
        return true;  // can't check: leave the hat off (safer for old skins)
      }
    }
    async loadCape(src) { this.cape = await this._load(src); this.draw(); }

    setWalk(on) {
      this.walk = !!on;
      if (on && !this._raf) {
        let last = performance.now();
        const tick = (now) => {
          this.t += (now - last) / 1000; last = now;
          this.draw();
          this._raf = this.walk && this.canvas.isConnected ? requestAnimationFrame(tick) : null;
        };
        this._raf = requestAnimationFrame(tick);
      }
      if (!on) { this.t = 0; this.draw(); }
    }

    draw() {
      const g = this.canvas.getContext('2d');
      g.setTransform(1, 0, 0, 1, 0, 0);
      g.clearRect(0, 0, this.canvas.width, this.canvas.height);
      if (!this.skin) return;
      g.imageSmoothingEnabled = false;
      const W = this.canvas.width, H = this.canvas.height;
      const scale = Math.min(W / 26, H / 40) * this.zoom;
      const cx = W / 2, cy = H / 2;
      const swing = this.walk ? Math.sin(this.t * 6) * 0.6 : 0;
      const k = this.skin.width / 64;   // HD skins
      const old = this.skin.height === this.skin.width / 2;
      const quads = [];
      const view = (p) => rotX(rotY(sub3(p, [0, 16, 0]), this.yaw), this.pitch);  // centre the figure

      const box = (img, tk, size, uv, at, pivot, angle, inflate, capeTilt) => {
        const [w, h, d] = size.map((s) => s + inflate * 2);
        for (const f of faces(size[0], size[1], size[2])) {
          // corners in the box, scaled out for overlays
          const sc = (p) => [p[0] * w / size[0], p[1] * h / size[1], p[2] * d / size[2]];
          let pts = f.c.map(sc);
          let n = f.n;
          const place = (p) => {
            let q = add3(p, at);
            if (pivot) {
              q = add3(rotX(sub3(q, pivot), angle), pivot);
            }
            if (capeTilt) q = add3(rotX(sub3(q, capeTilt.pivot), capeTilt.angle), capeTilt.pivot);
            return view(q);
          };
          pts = pts.map(place);
          let nn = n;
          if (pivot) nn = rotX(nn, angle);
          if (capeTilt) nn = rotX(nn, capeTilt.angle);
          nn = rotX(rotY(nn, this.yaw), this.pitch);
          if (nn[2] <= 0.001) continue;  // facing away
          const [u, v, tw, th] = f.uv;
          const depth = (pts[1][2] + pts[2][2]) / 2;
          quads.push({ img, tk, pts, src: [(uv[0] + u) * tk, (uv[1] + v) * tk, tw * tk, th * tk], depth });
        }
      };

      for (const p of parts(this.slim, old)) {
        const angle = p.swing ? swing * p.swing : 0;
        box(this.skin, k, p.size, p.uv, p.at, p.pivot, angle, 0, null);
        if (p.over && !(p.name === 'head' && this.noHat)) box(this.skin, k, p.size, p.over, p.at, p.pivot, angle, p.inflate, null);
      }
      if (this.cape) {
        // A 10x16x1 box on the back, hanging from the shoulders (its outer design faces away).
        const ck = this.cape.width / 64;
        const tilt = { pivot: [0, 24, -2.5], angle: 0.18 + (this.walk ? Math.abs(swing) * 0.4 : 0) };  // swings out behind
        const capeFaces = { size: [10, 16, 1], uv: [0, 0] };
        const first = quads.length;
        box(this.cape, ck, capeFaces.size, capeFaces.uv, [0, 16, -2.5], null, 0, 0, tilt);
        // Like Minecraft (which turns the cape round): the texture's front (1,1) is the outside,
        // seen from behind; its back (12,1) is the inside, against the player.
        for (let i = first; i < quads.length; i++) {
          const q = quads[i];
          if (q.src[1] !== 1 * ck) continue;
          if (q.src[0] === 1 * ck) q.src[0] = 12 * ck;
          else if (q.src[0] === 12 * ck) q.src[0] = 1 * ck;
        }
      }

      quads.sort((a, b) => a.depth - b.depth);
      for (const q of quads) {
        const [p0, p1, p2] = q.pts.map((p) => [cx + p[0] * scale, cy - p[1] * scale]);
        const [sx, sy, sw, sh] = q.src;
        g.setTransform((p1[0] - p0[0]) / sw, (p1[1] - p0[1]) / sw, (p2[0] - p0[0]) / sh, (p2[1] - p0[1]) / sh, p0[0], p0[1]);
        // a hair bigger than the face hides the seams between faces
        g.drawImage(q.img, sx, sy, sw, sh, -0.02 * sw, -0.02 * sh, sw * 1.04, sh * 1.04);
      }
      g.setTransform(1, 0, 0, 1, 0, 0);
    }
  }

  window.SkinBox = SkinBox;
}());
