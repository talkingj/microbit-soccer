// Parametric 3D-printed shell for the RCJA micro:bit soccer carrier board.
// Coordinate system matches Untitled.kicad_pcb: origin at board centre, mm, XY plane = board face.
// Geometry/positions sourced from Untitled.kicad_pcb (Edge.Cuts + footprint "at x y rot") and docs/review.md.

/* [Render] */
part = "both"; // "tray", "cover", or "both" (side by side for printing)

/* [Board geometry] */
// Regular hexagon vertices of Edge.Cuts, board-centre origin (mm)
board_verts = [
    [ 51.7638,   0.0000],
    [ 25.8819,  44.8288],
    [-25.8819,  44.8288],
    [-51.7638,   0.0000],
    [-25.8819, -44.8288],
    [ 25.8819, -44.8288],
];
board_t = 1.6; // PCB thickness

/* [Shell] */
wall_t = 2.2;        // perimeter wall thickness
floor_t = 2.0;        // base floor thickness
standoff_h = 12;      // board-to-floor standoff height (>= tallest underside part, ~10mm electrolytics + clearance)
cover_h = 2.4;        // top cover thickness
tolerance = 0.3;      // FDM fit clearance (per side)
lip_h = 3;             // wall height above the board top face, for the cover to seat on

/* [Attachment] */
attach_mode = "screw"; // "screw" or "snap"
boss_od = 6.5;          // screw boss outer diameter
boss_id = 2.6;          // self-tap pilot hole diameter (M3 self-tap into printed plastic)
boss_inset = 4.5;       // inset of boss centre from each hexagon vertex, along the two adjoining edges

/* [Mounting holes -- from Untitled.kicad_pcb footprints H1-H4, M3] */
mount_holes = [
    [-30.05, -22.35], // H1
    [ 30.05, -22.35], // H2
    [ 30.05,  22.35], // H3
    [-30.05,  22.35], // H4
];
mount_hole_d = 3.2;      // M3 clearance
standoff_od = 7;          // printed standoff post outer diameter

/* [IR receivers U1-U6 -- outward-facing, 60 deg spacing] */
ir_positions = [
    // [x, y, rot]  rot = outward-facing angle (deg), 0 = +X
    [ 37.24, -21.50,  120],
    [  0.00, -43.00,  180],
    [-37.24, -21.50, -120],
    [-37.24,  21.50,  -60],
    [  0.00,  43.00,    0],
    [ 37.24,  21.50,   60],
];
ir_window_w = 8;   // tangential width of each IR window slot
ir_window_h = 6;   // vertical height of each IR window slot

/* [micro:bit connector J2 -- vertical, upright micro:bit] */
j2_pos = [-0.725, 1.12];
microbit_w = 53;    // micro:bit board width + clearance
microbit_d = 12;    // slot depth (front-to-back clearance for the edge connector + micro:bit thickness)

/* [Power switch SW1] */
sw1_pos = [16.25, 35.05, -90];
switch_w = 13;   // KCD1 rocker bezel width
switch_h = 19.2; // KCD1 rocker bezel height (through-wall slot is vertical here; swap w/h to taste)

/* [Battery display LED1] */
led1_pos = [39.41, 4.80, 60];
display_w = 22; // 3-digit 7-seg window width
display_h = 10; // 3-digit 7-seg window height

/* [Headers J8, J12] */
j8_pos  = [-34.04, -4.26, 180]; // 2x5
j8_size = [13, 7];
j12_pos = [ 30.26, -13.64,  90]; // 2x4
j12_size = [11, 7];

/* [JST wire exits J1, J3-J6] */
jst_positions = [
    [ 27.73,  30.22, -120], // J1
    [-45.25,   0.28,  120], // J3
    [-40.75,   8.08,  120], // J4
    [-28.13,  29.94,  120], // J5
    [-23.63,  37.74,  120], // J6
];
jst_slot_w = 6;
jst_slot_h = 5;

/* ===================== derived / helpers ===================== */

$fn = 48;

module board_outline() {
    polygon(points = board_verts);
}

// grow the board outline outward by d (mm), robust for any polygon
module hex_grown(d) {
    offset(r = d) board_outline();
}

module tray_cavity_2d()  { hex_grown(tolerance); }
module tray_outer_2d()   { hex_grown(tolerance + wall_t); }
module cover_outer_2d()  { hex_grown(tolerance + wall_t); } // cover matches tray outer footprint

wall_total_h = standoff_h + board_t + lip_h;

// A generic through-wall cut: a box centred at (x,y) at board level, rotated so
// its long (radial) axis points along `rot` degrees, sized w (tangential) x h (vertical).
module wall_cut(x, y, rot, w, h, z_center) {
    translate([x, y, z_center])
        rotate([0, 0, rot])
            cube([wall_t * 4, w, h], center = true);
}

// A generic top-cover cut: a box centred at (x,y), rotated by rot, sized [sx, sy] in plan.
module cover_cut(x, y, rot, sx, sy) {
    translate([x, y, 0])
        rotate([0, 0, rot])
            cube([sx, sy, cover_h * 4], center = true);
}

/* ===================== base tray ===================== */

module standoffs() {
    for (p = mount_holes) {
        translate([p[0], p[1], floor_t])
            difference() {
                cylinder(h = standoff_h, d = standoff_od);
                translate([0, 0, -0.1])
                    cylinder(h = standoff_h + 0.2, d = mount_hole_d);
            }
    }
}

module screw_bosses(h) {
    if (attach_mode == "screw") {
        for (v = board_verts) {
            // inset boss toward hex centre along the vertex's radial direction
            r = norm(v);
            dir = v / r;
            p = v - dir * boss_inset;
            translate([p[0], p[1], 0])
                difference() {
                    cylinder(h = h, d = boss_od);
                    translate([0, 0, -0.1])
                        cylinder(h = h + 0.2, d = boss_id);
                }
        }
    }
}

module tray_shell() {
    z_wall_mid = floor_t + wall_total_h / 2;
    difference() {
        union() {
            // floor slab
            linear_extrude(height = floor_t) tray_outer_2d();
            // perimeter wall
            translate([0, 0, floor_t])
                linear_extrude(height = wall_total_h)
                    difference() {
                        tray_outer_2d();
                        tray_cavity_2d();
                    }
            // screw bosses (full wall height, engaging the floor)
            screw_bosses(floor_t + wall_total_h);
        }
        // IR receiver windows through the wall
        for (p = ir_positions)
            wall_cut(p[0], p[1], p[2], ir_window_w, ir_window_h, floor_t + standoff_h + board_t / 2);
        // power switch cutout
        wall_cut(sw1_pos[0], sw1_pos[1], sw1_pos[2], switch_w, switch_h, floor_t + standoff_h + board_t / 2);
        // JST wire exits
        for (p = jst_positions)
            wall_cut(p[0], p[1], p[2], jst_slot_w, jst_slot_h, floor_t + 4);
    }
    standoffs();
}

/* ===================== top cover ===================== */

module cover_shell() {
    difference() {
        linear_extrude(height = cover_h) cover_outer_2d();
        // central micro:bit opening (upright module + J2 connector)
        cover_cut(j2_pos[0], j2_pos[1], 0, microbit_w, microbit_d);
        // header windows
        cover_cut(j8_pos[0], j8_pos[1], j8_pos[2], j8_size[0], j8_size[1]);
        cover_cut(j12_pos[0], j12_pos[1], j12_pos[2], j12_size[0], j12_size[1]);
        // 7-seg battery display window
        cover_cut(led1_pos[0], led1_pos[1], led1_pos[2], display_w, display_h);
        // screw boss clearance holes
        for (v = board_verts) {
            r = norm(v);
            dir = v / r;
            p = v - dir * boss_inset;
            translate([p[0], p[1], -0.1])
                cylinder(h = cover_h + 0.2, d = boss_id + tolerance * 2);
        }
    }
}

/* ===================== render ===================== */

if (part == "tray") {
    tray_shell();
} else if (part == "cover") {
    cover_shell();
} else {
    tray_shell();
    translate([0, 130, 0]) cover_shell();
}
