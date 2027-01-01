// The view and the hands' directions, fixed to the room (NERO_FIXED_VIEW=on). No browser objects here: the page passes
// plain values, so this file also runs under node (tests/test_fixed_view.py).
//
// The page's own space (WebXR "local") turns and moves whenever the headset resets its view: by a long press of the
// Meta button, or by itself. The pictures then jumped in front of the head and the arms' directions turned with it.
// Here the operator's place is held as a FRAME (a turn about the vertical and a position) in that space:
//   - it is fixed when a side grip is first pressed (as the view stands then), or by holding X alone (setHere);
//   - after a reset it is carried over, from where the head was just before and just after it (one displayed frame);
//   - an anchor (a point the headset keeps in place in the room, also through a reset) corrects it all the time.
// `shown` places the pictures. `sent` is what the hands' poses are measured in: it never moves while a side grip is
// pressed, so a correction cannot move an arm. When the place is not known after a reset, lost is true: the page
// then sends no hand poses (no arm can follow) until the anchor is seen again or X is held.
(function (root) {
  "use strict";
  const GRIP = 0.1, PRESSED = 0.5;    // a side grip counts as released below GRIP, and fixes the view from PRESSED
  const HOLD_MS = 1500;               // X alone, held this long
  const CARRY_MS = 300;               // the head's last place is good for a carry-over only this long
  const SETTLE_MS = 500;              // after a carry-over the anchor is read again only from here on
  const LEVEL = 0.5;                  // setHere needs the headset within 60 deg of level: looking down it has no clear direction

  const IDENT = { yaw: 0, p: [0, 0, 0] };
  const turn = (a, v) => { const c = Math.cos(a), s = Math.sin(a); return [c * v[0] + s * v[2], v[1], -s * v[0] + c * v[2]]; };
  const mul = (a, b) => { const r = turn(a.yaw, b.p); return { yaw: a.yaw + b.yaw, p: [r[0] + a.p[0], r[1] + a.p[1], r[2] + a.p[2]] }; };
  const inv = (a) => ({ yaw: -a.yaw, p: turn(-a.yaw, [-a.p[0], -a.p[1], -a.p[2]]) });
  const qmul = (a, b) => [a[3] * b[0] + a[0] * b[3] + a[1] * b[2] - a[2] * b[1], a[3] * b[1] - a[0] * b[2] + a[1] * b[3] + a[2] * b[0],
    a[3] * b[2] + a[0] * b[1] - a[1] * b[0] + a[2] * b[3], a[3] * b[3] - a[0] * b[0] - a[1] * b[1] - a[2] * b[2]];
  const yawOf = (q) => 2 * Math.atan2(q[1], q[3]);   // the part of a rotation that turns about the vertical
  const matrix = (f) => { const c = Math.cos(f.yaw), s = Math.sin(f.yaw); return new Float32Array([c, 0, -s, 0, 0, 1, 0, 0, s, 0, c, 0, f.p[0], f.p[1], f.p[2], 1]); };
  const seen = (x) => !!x && !x.emulated && x.p.every(Number.isFinite) && x.q.every(Number.isFinite);

  function carry(before, after) {   // the head barely moves in one frame: what changed is the space. Old coordinates -> new
    const a = before.q, yaw = yawOf(qmul(after.q, [-a[0], -a[1], -a[2], a[3]])), r = turn(yaw, before.p);
    return { yaw: yaw, p: [after.p[0] - r[0], after.p[1] - r[1], after.p[2] - r[2]] };
  }

  function make() {
    let head = null, headMs = 0, wasReset = false, carriedMs = -1e9, xSince = null, xDone = false;
    const v = {
      fixed: false, lost: false, shown: IDENT, sent: IDENT,
      start() { Object.assign(v, { fixed: false, lost: false, shown: IDENT, sent: IDENT }); head = null; wasReset = false; carriedMs = -1e9; xSince = null; xDone = false; },
      // the space was reset. True: the page places its pictures anew (not fixed yet, as it always did)
      reset() { if (v.fixed) wasReset = true; else head = null; return !v.fixed; },
      // every displayed frame. head, anchor: {p, q, emulated} or null; grips: both side grips (0 to 1); x, y: the left
      // controller's buttons. Returns "fixed" (just fixed: make the anchor), "here" (X held: call setHere) or null
      step(f) {
        const grip = Math.max(f.grips[0] || 0, f.grips[1] || 0);
        if (wasReset && f.head) {
          wasReset = false;
          if (seen(head) && seen(f.head) && f.tMs - headMs <= CARRY_MS) {
            const d = carry(head, f.head);
            v.shown = mul(d, v.shown); v.sent = mul(d, v.sent); carriedMs = f.tMs;
          } else v.lost = true;
        }
        if (f.head) { head = f.head; headMs = f.tMs; }
        if (v.fixed && !wasReset && seen(f.anchor) && f.tMs - carriedMs >= SETTLE_MS) {
          v.shown = { yaw: yawOf(f.anchor.q), p: f.anchor.p.slice() };
          if (v.lost) { v.sent = v.shown; v.lost = false; }   // no hand pose was sent meanwhile: no arm follows
        }
        if (v.fixed && !v.lost && grip < GRIP) v.sent = v.shown;
        if (!f.x) { xSince = null; xDone = false; }
        else if (f.y || grip >= GRIP) xDone = true;   // X with Y is the acknowledgement; a held grip may be moving an arm
        else if (xSince === null) xSince = f.tMs;
        if (f.x && !xDone && f.tMs - xSince >= HOLD_MS) { xDone = true; return "here"; }
        if (!v.fixed && f.head && grip >= PRESSED) { v.fixed = true; return "fixed"; }
        return null;
      },
      setHere(h) {   // the place and direction of the headset now. False: not seen, or looking too steeply up or down
        if (!seen(h)) return false;
        const q = h.q, z = [2 * (q[0] * q[2] + q[3] * q[1]), 1 - 2 * (q[0] * q[0] + q[1] * q[1])];   // its back, along the floor
        if (Math.hypot(z[0], z[1]) < LEVEL) return false;
        v.shown = v.sent = { yaw: Math.atan2(z[0], z[1]), p: h.p.slice() };
        v.fixed = true; v.lost = wasReset = false; carriedMs = -1e9;
        return true;
      },
      hidden() { return v.lost || wasReset; },   // the place is not known now: no hand poses
      toSent(x) {   // a pose of the page's space, measured in the fixed frame
        if (!x) return x;
        const i = inv(v.sent), r = turn(i.yaw, x.p);
        return { p: [r[0] + i.p[0], r[1] + i.p[1], r[2] + i.p[2]], q: qmul([0, Math.sin(i.yaw / 2), 0, Math.cos(i.yaw / 2)], x.q), emulated: x.emulated };
      },
      fromSent(p) { const r = turn(v.sent.yaw, p); return [r[0] + v.sent.p[0], r[1] + v.sent.p[1], r[2] + v.sent.p[2]]; },
      pose() { return { p: v.shown.p.slice(), q: [0, Math.sin(v.shown.yaw / 2), 0, Math.cos(v.shown.yaw / 2)] }; },   // for the anchor
      view(placed) { return mul(inv(v.shown), placed); },   // where the pictures were placed, kept in the frame
      matrixOf(rel) { return matrix(mul(v.shown, rel)); },
    };
    return v;
  }

  const api = { make: make, matrix: matrix, IDENT: IDENT };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.FixedView = api;
})(typeof self !== "undefined" ? self : this);
