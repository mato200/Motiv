"""GLSL user shader: 6 GPU-sculpted 3D trailer cards with rotating edge-locked frames.

Every card's border, corner geometry (rounded, asymmetric cyber chamfer, or
armored bevel), specular rim, holographic band, gilded filigree, molten seam,
or ceramic mat is rendered directly in rotated 3D card-local coordinates
(``q.xy``) hugging the video edge — so the border always sticks tightly to the
video and rotates in true 3D perspective with it, with ZERO outer Qt box.

The region outside the floating 3D card renders the exact window-space backdrop
gradient/grid using each tile's normalized window rect ``(mv_tx0..mv_ty1)`` so
the native MPV surface blends seamlessly and invisibly into the window.

Requires ``--vo=gpu-next`` (libplacebo) - MPV 0.36+.
"""

from __future__ import annotations

import hashlib
import tempfile
from pathlib import Path

from .designs import qcolor
from .qt import QtGui

QColor = QtGui.QColor

PARAMS: dict[str, float] = {
    # live per-frame uniforms (TiltEngine)
    "mv_tx": 0.0,       # tilt X  -1..1  (cursor right = +1)
    "mv_ty": 0.0,       # tilt Y  -1..1  (cursor down  = +1)
    "mv_hover": 0.0,    # 0..1 direct hover (also drives in-video bottom scrim)
    "mv_prox": 0.0,     # 0..1 mouse-nearby proximity field
    "mv_mx": 0.5,       # cursor X in card UV space (may extend past 0..1)
    "mv_my": 0.5,       # cursor Y in card UV space
    # tile normalized bounds in window canvas (for seamless invisible edges)
    "mv_tx0": 0.0, "mv_ty0": 0.0, "mv_tx1": 1.0, "mv_ty1": 1.0,
    # per-design static uniforms
    "mv_style": 0.0,    # 0=obsidian, 1=cyber, 2=prism, 3=cinema, 4=ember, 5=studio
    "mv_inset": 15.0,   # px breathing room for 3D tilt, shadow & outer glow
    "mv_radius": 18.0,  # px corner radius / chamfer size
    "mv_fw": 4.5,       # px sculpted border width hugging the video edge
    "mv_fit": 1.0,      # 1 = cover, 0 = contain
    "mv_angle": 9.0,    # max tilt in degrees
    "mv_lift": 0.028,   # subtle scale lift on hover
    "mv_parallax": 0.048,
    "mv_glare": 0.50,
    "mv_foil": 0.0,
    "mv_shadow": 0.72,
    "mv_glow": 0.32,
    "mv_vignette": 0.14,
    "mv_scan": 0.0,
    "mv_grid": 0.0,     # subtle drafting grid opacity on backdrop
    "mv_light": 0.0,    # 1.0 for daylight studio
    "mv_fa_r": 0.55, "mv_fa_g": 0.72, "mv_fa_b": 1.0,
    "mv_fb_r": 0.13, "mv_fb_g": 0.83, "mv_fb_b": 0.93,
    "mv_glw_r": 0.36, "mv_glw_g": 0.57, "mv_glw_b": 1.0,
    "mv_bgc_r": 0.07, "mv_bgc_g": 0.09, "mv_bgc_b": 0.15,
    "mv_bge_r": 0.02, "mv_bge_g": 0.03, "mv_bge_b": 0.05,
}

_BODY = r"""
//!HOOK OUTPUT
//!BIND HOOKED
//!DESC Motiv sculpted 3D trailer card

float mv_sd_round(vec2 p, vec2 b, float r) {
    vec2 q = abs(p) - b + vec2(r);
    return length(max(q, vec2(0.0))) + min(max(q.x, q.y), 0.0) - r;
}

// Symmetrical 4-corner chamfered octagon SDF (for Forged Ember armor plate)
float mv_sd_chamfer_sym(vec2 p, vec2 b, float c) {
    vec2 q = abs(p) - b;
    float box = max(q.x, q.y);
    float cut = (q.x + q.y + c) * 0.70710678;
    return max(box, cut);
}

// Asymmetric cyber visor SDF: bold chamfer on TR/BL, micro-chamfer on TL/BR
float mv_sd_cyber(vec2 p, vec2 b, float c) {
    vec2 q = abs(p) - b;
    float box = max(q.x, q.y);
    float c_big = c;
    float c_sm = c * 0.32;
    // TR: p.x>0, p.y<0 ; BL: p.x<0, p.y>0
    float d_tr = ((p.x - b.x) + (-p.y - b.y) + c_big) * 0.70710678;
    float d_bl = ((-p.x - b.x) + (p.y - b.y) + c_big) * 0.70710678;
    float d_tl = ((-p.x - b.x) + (-p.y - b.y) + c_sm) * 0.70710678;
    float d_br = ((p.x - b.x) + (p.y - b.y) + c_sm) * 0.70710678;
    return max(box, max(max(d_tr, d_bl), max(d_tl, d_br)));
}

float mv_sd_card(vec2 p, vec2 hs, float rad, float style) {
    if (style > 0.5 && style < 1.5)
        return mv_sd_cyber(p, hs, rad);
    if (style > 3.5 && style < 4.5)
        return mv_sd_chamfer_sym(p, hs, rad);
    return mv_sd_round(p, hs, rad);
}

vec3 mv_pearl(float t) {
    return 0.56 + 0.44 * cos(6.2831853 * (vec3(t) + vec3(0.00, 0.27, 0.58)));
}

// Ray from eye (0,0,-D) through screen point s hits rotated card plane
vec3 mv_unproject(vec2 s, mat3 R, float D) {
    vec3 n = R * vec3(0.0, 0.0, 1.0);
    vec3 d = vec3(s, D);
    float nd = dot(n, d);
    if (abs(nd) < 1e-5)
        return vec3(0.0);
    float t = D * n.z / nd;
    if (t <= 0.0)
        return vec3(0.0);
    vec3 H = vec3(0.0, 0.0, -D) + t * d;
    vec3 q = H * R;
    return vec3(q.xy, 1.0);
}

// Seamless window-space backdrop matching Qt's Backdrop widget pixel-for-pixel
vec3 mv_backdrop(vec2 wuv, vec2 screen_px) {
    vec2 c = vec2(0.5, 0.24);
    float dist = length((wuv - c) * vec2(1.0, 1.25));
    float t = clamp(dist / 0.92, 0.0, 1.0);
    t = t * t * (3.0 - 2.0 * t);
    vec3 bgc = vec3(mv_bgc_r, mv_bgc_g, mv_bgc_b);
    vec3 bge = vec3(mv_bge_r, mv_bge_g, mv_bge_b);
    vec3 col = mix(bgc, bge, t);

    if (mv_grid > 0.001) {
        vec2 g = abs(fract(screen_px / 34.0 - 0.5) - 0.5) * 34.0;
        float line = 1.0 - smoothstep(0.0, 1.15, min(g.x, g.y));
        col += vec3(1.0) * line * mv_grid * (1.0 - 0.55 * t);
    }
    return col;
}

vec4 hook() {
    vec2 S = HOOKED_size;
    vec2 p = HOOKED_pos * S - 0.5 * S;
    vec2 wuv = mix(vec2(mv_tx0, mv_ty0), vec2(mv_tx1, mv_ty1), HOOKED_pos);

    float va = input_size.x / max(input_size.y, 1.0);
    if (va < 0.1 || va > 10.0)
        va = 16.0 / 9.0;

    vec2 avail = max(S - vec2(2.0 * mv_inset), vec2(24.0));
    vec2 hs = 0.5 * avail;
    if (mv_fit < 0.5) {
        if (avail.x / avail.y > va)
            hs.x = 0.5 * avail.y * va;
        else
            hs.y = 0.5 * avail.x / va;
    }

    // True 3D perspective camera with natural focal length
    float D = 2.75 * max(S.x, S.y);
    float a = radians(mv_angle) * mv_tx;
    float b = radians(mv_angle) * mv_ty;
    float ca = cos(a), sa = sin(a), cb = cos(b), sb = sin(b);

    float energy = max(mv_hover, 0.42 * mv_prox);
    hs *= 1.0 + mv_lift * (0.28 * mv_prox + 0.72 * mv_hover);

    // Guard only against overflowing the viewport edge
    float zmax = hs.x * abs(sa) + hs.y * abs(sb) * ca;
    float mag = D / max(D - zmax, 1.0);
    vec2 ext = vec2(hs.x * ca + hs.y * abs(sb * sa), hs.y * cb) * mag;
    vec2 lim = 0.5 * S - vec2(2.0);
    hs *= min(1.0, min(lim.x / max(ext.x, 1.0), lim.y / max(ext.y, 1.0)));

    float rad = min(mv_radius, min(hs.x, hs.y) * 0.45);
    float unit = min(hs.x, hs.y);
    mat3 Ry = mat3(ca, 0.0, sa,   0.0, 1.0, 0.0,   -sa, 0.0, ca);
    mat3 Rx = mat3(1.0, 0.0, 0.0,   0.0, cb, sb,   0.0, -sb, cb);
    mat3 R = Ry * Rx;

    // --- 3D card SDF (video + frame rotate as ONE single rigid 3D body) ----
    vec3 q = mv_unproject(p, R, D);
    float d = q.z > 0.5 ? mv_sd_card(q.xy, hs, rad, mv_style) : 1e5;
    float aa = clamp(fwidth(d), 0.65, 2.2);
    float cov = clamp(0.5 - d / aa, 0.0, 1.0);

    // --- Seamless backdrop + true perspective drop shadow + outer aura -----
    vec3 bg = mv_backdrop(wuv, wuv * vec2(1400.0, 820.0));
    vec2 so = vec2(-mv_tx * 0.065, 0.036 + 0.038 * mv_hover - mv_ty * 0.042) * unit;
    vec3 qs = mv_unproject(p - so, R, D);
    float ds = qs.z > 0.5 ? mv_sd_card(qs.xy, hs, rad, mv_style) : 1e5;
    float blur = max(unit * (0.055 + 0.055 * mv_hover), 3.0);
    float sh = mv_shadow * (1.0 - smoothstep(-blur * 0.35, blur * 1.45, ds)) * (0.38 + 0.36 * energy);
    vec3 outside = bg * (1.0 - sh * (mv_light > 0.5 ? 0.36 : 0.84));

    if (mv_glow > 0.001) {
        vec3 gc = vec3(mv_glw_r, mv_glw_g, mv_glw_b);
        if (mv_style > 1.5 && mv_style < 2.5) {
            // Prism: iridescent outer halo
            float ang = atan(q.y, q.x) / 6.2831853 + mv_tx * 0.25 - mv_ty * 0.18;
            gc = mix(gc, mv_pearl(ang), 0.72);
        }
        float spread = max(unit * (0.048 + 0.036 * mv_hover), 3.0);
        float glow = mv_glow * (0.12 + 0.42 * mv_prox + 0.46 * mv_hover) * exp(-max(d, 0.0) / spread);
        outside += gc * glow * 0.42;
    }

    // --- Recessed depth-parallax video surface -----------------------------
    vec2 uv = q.xy / (2.0 * hs) + 0.5;
    float ar = hs.x / hs.y;
    vec2 crop = vec2(min(1.0, ar / va), min(1.0, va / ar));

    float par = mv_parallax;
    float zoom = 1.0 + par * (2.35 + 0.65 * mv_hover);
    vec2 shift = -vec2(mv_tx, mv_ty) * par * 0.92;
    vec2 puv = (uv - 0.5) / zoom + 0.5 + shift;
    vec2 tuv = clamp(0.5 + (puv - 0.5) * crop, vec2(0.0), vec2(1.0));
    vec3 vid = HOOKED_tex(tuv).rgb;

    // Subtle directional tilt lighting across the card face
    vid *= 1.0 + 0.09 * ((0.5 - uv.x) * mv_tx + (0.5 - uv.y) * mv_ty);

    // Subtle cinematic edge vignette
    if (mv_vignette > 0.001) {
        vec2 vc = (uv - 0.5) * 2.0;
        vid *= 1.0 - mv_vignette * clamp(dot(vc, vc) * 0.50, 0.0, 1.0);
    }

    // Hover-only bottom subtitle scrim INSIDE the video (so hover title pops cleanly!)
    if (mv_hover > 0.002) {
        float scrim = smoothstep(0.62, 0.99, uv.y) * mv_hover;
        vid *= 1.0 - scrim * 0.70;
    }

    // Cursor-tracking glass specular sheen
    vec2 cur_v = uv - vec2(mv_mx, mv_my);
    float near_cur = exp(-dot(cur_v, cur_v) * 2.8) * max(mv_hover, mv_prox);
    if (mv_glare > 0.001 && energy > 0.002) {
        float spot = exp(-dot(cur_v, cur_v) * 4.2);
        float bp = (uv.x - 0.5) * 0.78 + (uv.y - 0.5) * 0.48 + mv_tx * 0.44 + mv_ty * 0.28;
        float band = exp(-bp * bp * 18.0);
        float glare_amt = mv_glare * (0.26 * mv_prox + 0.74 * mv_hover);
        vid += vec3(0.95, 0.97, 1.0) * glare_amt * (0.10 * spot + 0.085 * band);
    }

    // Prism crystalline diamond micro-foil shimmer over trailer
    if (mv_foil > 0.001) {
        float lum = dot(vid, vec3(0.299, 0.587, 0.114));
        vec2 cell = fract((q.xy * 0.045) + vec2(mv_tx, -mv_ty) * 0.3) - 0.5;
        float facet = 0.72 + 0.28 * (1.0 - smoothstep(0.15, 0.52, abs(cell.x) + abs(cell.y)));
        float phase = uv.x * 0.7 + uv.y * 0.45 + mv_tx * 0.65 - mv_ty * 0.42 + lum * 0.22;
        float sweep = (uv.x * 0.85 - uv.y * 0.45 - 0.18 - mv_tx * 0.60) * 2.2;
        float mask = mv_foil * (0.12 + 0.30 * mv_prox + 0.58 * mv_hover) * (0.24 + 0.76 * exp(-sweep * sweep)) * facet * 0.34;
        vec3 irid = mv_pearl(phase);
        vid = vec3(1.0) - (vec3(1.0) - vid) * (vec3(1.0) - irid * mask);
    }

    // Subtle visor scan texture (Cyber Visor)
    if (mv_scan > 0.001) {
        float sl = 0.5 + 0.5 * cos(q.y * 1.9);
        vid *= 1.0 - mv_scan * (0.45 + 0.55 * mv_hover) * 0.16 * sl;
    }

    // =======================================================================
    // SCULPTED 3D FRAMES (glued directly to video edge in rotated q.xy space)
    // =======================================================================
    vec3 col = vid;
    float fw = mv_fw;
    vec3 fa = vec3(mv_fa_r, mv_fa_g, mv_fa_b);
    vec3 fb = vec3(mv_fb_r, mv_fb_g, mv_fb_b);
    // Normalized 0 at inner video boundary -> 1 at outer card rim
    float fpos = clamp((d + fw) / max(fw, 0.001), 0.0, 1.0);
    float in_frame = smoothstep(-fw - aa * 0.7, -fw + aa * 0.7, d);
    // Directional light along bevel perimeter following cursor & 3D tilt
    vec2 dir_p = normalize(q.xy + vec2(1e-4));
    vec2 ldir = normalize(vec2(-0.55 - mv_tx * 0.9, -0.65 - mv_ty * 0.9));
    float bevel_lit = 0.55 + 0.45 * dot(dir_p, ldir);
    float top_hi = clamp(1.0 - uv.y * 2.2, 0.0, 1.0);

    if (mv_style < 0.5) {
        // --- 0: LIQUID SAPPHIRE GLASS ---
        // Inner dark glass refraction line + translucent sapphire bevel + liquid light arc
        float inner_groove = 1.0 - smoothstep(0.0, 0.22, fpos);
        float outer_rim = smoothstep(0.72, 0.95, fpos);
        float arc = pow(clamp(near_cur, 0.0, 1.0), 0.85);
        vec3 glass_body = mix(vid * 0.55 + fa * 0.16, mix(fa, fb, uv.x), 0.25 + 0.35 * arc);
        glass_body *= 0.85 + 0.35 * bevel_lit;
        vec3 rim_col = mix(vec3(0.78, 0.88, 1.0), mix(fa, vec3(1.0), 0.45), arc);
        vec3 frame_col = mix(glass_body, rim_col * (0.75 + 0.55 * top_hi + 0.85 * arc), outer_rim);
        frame_col *= 1.0 - 0.52 * inner_groove;
        col = mix(vid, frame_col, in_frame * (0.78 + 0.22 * outer_rim));
    } else if (mv_style < 1.5) {
        // --- 1: CYBER VISOR (chamfered segmented tactical frame + corner clamps) ---
        vec2 edge_dist = hs - abs(q.xy);
        float corner_prox = max(
            1.0 - smoothstep(24.0, 42.0, min(edge_dist.x, edge_dist.y) + max(0.0, min(edge_dist.x, edge_dist.y) - 6.0)),
            0.0
        );
        // Stronger brackets within 46px of corners along either edge
        float near_x = 1.0 - smoothstep(34.0, 46.0, edge_dist.x);
        float near_y = 1.0 - smoothstep(34.0, 46.0, edge_dist.y);
        float bracket = clamp(near_x * near_y, 0.0, 1.0);
        // Chamfer diagonal rails on TR and BL
        float on_chamfer = smoothstep(0.65, 0.92, (abs(q.x) / hs.x + abs(q.y) / hs.y) * 0.52);
        bracket = max(bracket, on_chamfer);

        // Stepped micro-notches along horizontal rails
        float notch = smoothstep(0.35, 0.55, sin(q.x * 0.24)) * (1.0 - bracket) * step(abs(q.y), hs.y) * step(hs.y - fw * 1.4, abs(q.y));
        vec3 base_metal = vec3(0.08, 0.10, 0.13) * (0.8 + 0.4 * bevel_lit);
        vec3 rail_col = mix(fa, fb, clamp(uv.x * 0.7 + (1.0 - uv.y) * 0.3, 0.0, 1.0));
        float outer_line = smoothstep(0.66, 0.92, fpos);
        float inner_line = 1.0 - smoothstep(0.0, 0.22, fpos);

        vec3 frame_col = base_metal;
        frame_col = mix(frame_col, rail_col * (0.42 + 0.65 * energy + 0.65 * near_cur), outer_line * 0.85);
        frame_col = mix(frame_col, rail_col * (0.90 + 0.55 * energy + 0.70 * near_cur), bracket * smoothstep(0.20, 0.85, fpos));
        frame_col += rail_col * notch * (0.28 + 0.35 * energy) * smoothstep(0.35, 0.75, fpos);
        frame_col *= 1.0 - 0.55 * inner_line;
        col = mix(vid, frame_col, in_frame);
    } else if (mv_style < 2.5) {
        // --- 2: PRISM COLLECTOR (3-tier metallic holographic slab frame) ---
        float ang = atan(q.y, q.x) / 6.2831853 + uv.x * 0.35 + mv_tx * 0.45 - mv_ty * 0.32;
        vec3 holo = mv_pearl(ang);
        vec3 plat = vec3(0.76, 0.78, 0.86) * (0.62 + 0.48 * bevel_lit + 0.45 * near_cur);
        float inner_edge = 1.0 - smoothstep(0.0, 0.18, fpos);
        float holo_band = smoothstep(0.18, 0.30, fpos) * (1.0 - smoothstep(0.72, 0.84, fpos));
        float outer_edge = smoothstep(0.78, 0.96, fpos);

        vec3 frame_col = vec3(0.12, 0.12, 0.19);
        frame_col = mix(frame_col, holo * (0.72 + 0.42 * energy + 0.55 * near_cur), holo_band);
        frame_col = mix(frame_col, plat, outer_edge * 0.92);
        frame_col = mix(frame_col, plat * 0.85, inner_edge * 0.75);
        col = mix(vid, frame_col, in_frame);
    } else if (mv_style < 3.5) {
        // --- 3: GILDED CINEMA (double-stepped brushed gold + Art Deco corners) ---
        float brush = 0.92 + 0.08 * sin((q.x + q.y) * 1.4);
        vec3 gold = mix(fb, fa, clamp(0.35 + 0.55 * bevel_lit + 0.40 * near_cur, 0.0, 1.0)) * brush;
        vec3 ebony = vec3(0.08, 0.065, 0.055);
        float inner_pin = 1.0 - smoothstep(0.06, 0.24, fpos);
        float outer_bevel = smoothstep(0.70, 0.90, fpos);
        // Art Deco corner blocks right inside the frame corners
        vec2 ed = hs - abs(q.xy);
        float deco_corner = (1.0 - smoothstep(14.0, 18.0, ed.x)) * (1.0 - smoothstep(14.0, 18.0, ed.y));

        vec3 frame_col = ebony;
        frame_col = mix(frame_col, gold * (0.78 + 0.35 * energy), inner_pin);
        frame_col = mix(frame_col, gold * (0.82 + 0.42 * bevel_lit + 0.45 * near_cur), outer_bevel);
        frame_col = mix(frame_col, gold * (0.95 + 0.35 * energy), deco_corner * smoothstep(0.25, 0.75, fpos));
        col = mix(vid, frame_col, in_frame);
    } else if (mv_style < 4.5) {
        // --- 4: FORGED EMBER (brushed gunmetal armor + live molten inner seam) ---
        float grain = 0.90 + 0.10 * sin(q.x * 2.1 - q.y * 0.7);
        vec3 steel = vec3(0.14, 0.13, 0.14) * (0.75 + 0.45 * bevel_lit) * grain;
        float seam = exp(-pow((fpos - 0.42) * 7.0, 2.0));
        float outer_hi = smoothstep(0.76, 0.96, fpos);
        float heat = 0.45 + 0.55 * energy + 0.95 * near_cur;
        vec3 molten = mix(fa, fb, clamp(heat * 0.65, 0.0, 1.0)) * (0.85 + 0.75 * heat);

        vec3 frame_col = steel;
        frame_col = mix(frame_col, steel * 1.65, outer_hi * 0.70);
        frame_col = mix(frame_col, molten, seam * clamp(0.45 + 0.55 * heat, 0.0, 1.0));
        col = mix(vid, frame_col, in_frame);
    } else {
        // --- 5: CERAMIC GALLERY (sculpted porcelain white mat + recessed inner shadow) ---
        // Soft recessed inner shadow on the video edge right next to the white frame
        float recess_sh = smoothstep(-fw - 6.0, -fw, d) * (1.0 - in_frame);
        vid *= 1.0 - recess_sh * 0.28;
        vec3 ceramic = mix(fb, fa, clamp(0.55 + 0.40 * top_hi + 0.20 * bevel_lit, 0.0, 1.0));
        float inner_lip = 1.0 - smoothstep(0.0, 0.16, fpos);
        float outer_lip = smoothstep(0.84, 0.98, fpos);
        vec3 frame_col = ceramic;
        frame_col *= 1.0 - 0.10 * inner_lip;
        frame_col = mix(frame_col, vec3(1.0), outer_lip * 0.55 * top_hi);
        col = mix(vid, frame_col, in_frame);
    }

    col = clamp(col, 0.0, 1.0);
    return vec4(mix(clamp(outside, 0.0, 1.0), col, cov), 1.0);
}
"""


def build_shader_source() -> str:
    parts = []
    for name, default in PARAMS.items():
        parts.append(f"//!PARAM {name}\n//!TYPE DYNAMIC float\n{default:.4f}\n")
    return "\n".join(parts) + _BODY


_cached_path: Path | None = None


def shader_path() -> str:
    """Write the shader to a temp location (once per content version)."""
    global _cached_path
    if _cached_path and _cached_path.exists():
        return str(_cached_path)
    src = build_shader_source()
    digest = hashlib.sha1(src.encode("utf-8")).hexdigest()[:10]
    folder = Path(tempfile.gettempdir()) / "motiv"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"motiv_tilt_{digest}.glsl"
    if not path.exists():
        path.write_text(src, encoding="utf-8")
    _cached_path = path
    return str(path)


def _rgb(color: str | QColor) -> tuple[float, float, float]:
    c = qcolor(color)
    return c.redF(), c.greenF(), c.blueF()


def static_opts(design: dict, dpr: float, tile_uv: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)) -> str:
    """Per-design + tile-position parameters formatted for ``glsl-shader-opts``."""
    s = design["shader"]
    far, fag, fab = _rgb(s.get("frame_a", design["accent"]))
    fbr, fbg, fbb = _rgb(s.get("frame_b", design["accent2"]))
    gr, gg, gb = _rgb(s.get("glow_color", design["accent"]))
    bcr, bcg, bcb = _rgb(design.get("bg_center", design["plate"]))
    ber, beg, beb = _rgb(design.get("bg_edge", design["plate"]))
    tx0, ty0, tx1, ty1 = tile_uv
    vals = {
        "mv_style": design.get("style_id", 0),
        "mv_inset": s.get("inset", 15) * dpr,
        "mv_radius": s.get("radius", 16) * dpr,
        "mv_fw": s.get("frame_w", 5.0) * dpr,
        "mv_fit": s.get("fit", 1),
        "mv_angle": s.get("angle", 9.0),
        "mv_lift": s.get("lift", 0.026),
        "mv_parallax": s.get("parallax", 0.046),
        "mv_glare": s.get("glare", 0.48),
        "mv_foil": s.get("foil", 0.0),
        "mv_shadow": s.get("shadow", 0.72),
        "mv_glow": s.get("glow", 0.30),
        "mv_vignette": s.get("vignette", 0.14),
        "mv_scan": s.get("scan", 0.0),
        "mv_grid": design.get("bg_grid", 0.0),
        "mv_light": 1.0 if design.get("light_mode") else 0.0,
        "mv_fa_r": far, "mv_fa_g": fag, "mv_fa_b": fab,
        "mv_fb_r": fbr, "mv_fb_g": fbg, "mv_fb_b": fbb,
        "mv_glw_r": gr, "mv_glw_g": gg, "mv_glw_b": gb,
        "mv_bgc_r": bcr, "mv_bgc_g": bcg, "mv_bgc_b": bcb,
        "mv_bge_r": ber, "mv_bge_g": beg, "mv_bge_b": beb,
        "mv_tx0": tx0, "mv_ty0": ty0, "mv_tx1": tx1, "mv_ty1": ty1,
    }
    return ",".join(f"{k}={float(v):.4f}" for k, v in vals.items())


def live_opts(tx: float, ty: float, hover: float, prox: float, mx: float, my: float) -> str:
    return (
        f"mv_tx={tx:.4f},mv_ty={ty:.4f},mv_hover={hover:.4f},"
        f"mv_prox={prox:.4f},mv_mx={mx:.4f},mv_my={my:.4f}"
    )
