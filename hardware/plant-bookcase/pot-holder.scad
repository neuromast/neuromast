// Plant bookcase dry parts. All dimensions are in mm.
// undef requires an owner measurement or decision. Other values are design targets.
// The existing watertight tray and the individual catchers are separate parts.

/* [Part] */
part = "coupon"; // [coupon, holder, collar, tube_clip]

/* [Tray and inserts] */
tray_opening_xy = undef;        // span between the straight inside edges of the tray rim
tray_bearing_xy = undef;        // usable flat rim on each side, using the narrowest side
tray_corner_keepout = undef;    // largest inset from either straight edge to the end of a curve
tray_depth = undef;             // underside of holder to inside tray floor
insert_under_rim_d = undef;     // widest section passing through the hole, including taper
insert_rim_d = undef;           // smallest diameter of the flat load-bearing rim
insert_drop = undef;            // underside of insert rim to insert drain opening
catcher_xy = undef;             // independent catcher footprint, including rim
catcher_height = undef;         // tray floor to top of catcher
insert_clearance = 0.6;         // target diametric clearance, tune with coupon
insert_seat = 2;                // target minimum radial bearing under the insert rim
lift_gap = undef;               // required edge-to-edge clearance for fingers and catchers
tray_overlap = 5;               // target bearing on every side of the tray
plate_thickness = 4;

/* [Reference pot] */
reference_rim_od = undef;       // outside diameter of the flat bearing surface
reference_rim_id = undef;       // minimum clear diameter just below the rim
wet_line_below_rim = undef;     // rim to the maximum owner-marked water line
probe_shaft_xy = undef;         // largest section to pass through the rectangular guide
probe_shoulder_xy = undef;      // bearing shoulder cross-section, including any fitted stop
probe_reach_from_shoulder = undef; // from the seating face to the probe tip
probe_depth_below_rim = undef;  // owner-selected depth to the tip with the collar fitted
cable_od = undef;               // probe cable jacket diameter
tube_od = undef;                // tube jacket diameter
clip_fastener_d = undef;        // clearance for owner-selected removable fastener
reference_clearance = 0.6;      // target diametric clearance for the locating skirt
skirt_depth = 3;
skirt_wall = 2;
probe_clearance_xy = [0.5, 0.5]; // target total clearance along each guide axis
probe_seat = 2;                 // target minimum bearing on each shoulder rail
cable_clearance = 0.7;
clip_clearance = 0.4;
clip_slot = undef;              // owner sets snap gap after checking tube and PETG flex
clip_wall = 2;
clip_height = 5;

/* [Registration] */
engrave = 0.6;
mark_width = 0.9;
mark_radius = 2;
mark_inset = 3.5;
id_size = 4;
scale_tick_mm = 5;              // geometric target, verify engraved spacing with a ruler
scale_intervals = 8;

/* [Hidden] */
$fn = 120;
eps = 0.02;
pot_ids = ["A1", "A2", "B1", "B2"];

function positive(x) = is_num(x) && x > 0;
function pair(x) = is_list(x) && len(x) == 2 && positive(x[0]) && positive(x[1]);
function insert_hole_d() = insert_under_rim_d + insert_clearance;
function guide_xy() = probe_shaft_xy + probe_clearance_xy;
function groove_w() = cable_od + cable_clearance;
function stop_height() = probe_reach_from_shoulder - probe_depth_below_rim;

module insert_fit_inputs() {
    assert(positive(insert_under_rim_d) && positive(insert_rim_d), "Measure the insert diameters");
    assert(insert_rim_d >= insert_hole_d() + 2 * insert_seat, "Insert has too little rim bearing");
    children();
}

module insert_bore() {
    translate([0, 0, -eps])
        cylinder(d=insert_hole_d(), h=plate_thickness + 2 * eps);
}

module cut_line(x, y, width, length, z) {
    translate([x - width/2, y - length/2, z]) cube([width, length, engrave + eps]);
}

module registration(size) {
    z = plate_thickness - engrave;
    for (sx = [-1, 1], sy = [-1, 1]) {
        x = sx * (size.x/2 - mark_inset);
        y = sy * (size.y/2 - mark_inset);
        cut_line(x, y, mark_width, 2 * mark_radius, z);
        cut_line(x, y, 2 * mark_radius, mark_width, z);
    }
    scale_length = scale_tick_mm * scale_intervals;
    strip_y = -size.y/2 + mark_inset;
    cut_line(0, strip_y, scale_length, mark_width, z);
    for (i = [0 : scale_intervals]) {
        tick = (i == 0 || i == scale_intervals) ? 2 * mark_radius : mark_radius;
        cut_line(i * scale_tick_mm - scale_length/2, strip_y, mark_width, tick, z);
    }
}

module holder() {
    insert_fit_inputs() {
        assert(pair(tray_opening_xy) && pair(tray_bearing_xy) && positive(tray_depth),
               "Measure the opening, bearing rim and depth of the existing tray");
        assert(is_num(tray_corner_keepout) && tray_corner_keepout >= 0,
               "Measure the tray corner inset or enter zero for square corners");
        assert(pair(catcher_xy) && positive(catcher_height) && positive(insert_drop)
               && positive(lift_gap), "Measure drains, catcher and lift-out clearance");
        assert(min(tray_bearing_xy) >= tray_overlap, "Tray rim is too narrow for this holder");
        assert(tray_depth + plate_thickness > insert_drop + catcher_height,
               "Drain must hang above the separate catcher");
        pitch = [max(insert_rim_d, catcher_xy.x) + lift_gap,
                 max(insert_rim_d + 2 * id_size, catcher_xy.y) + lift_gap];
        size = tray_opening_xy + [2 * tray_overlap, 2 * tray_overlap];
        clear_xy = tray_opening_xy - [2 * tray_corner_keepout, 2 * tray_corner_keepout];
        assert(pitch.x + max(insert_rim_d, catcher_xy.x) < clear_xy.x
               && pitch.y + max(insert_rim_d, catcher_xy.y) < clear_xy.y,
               "Pots and catchers must fit completely inside the tray opening");
        assert(mark_inset + mark_radius < tray_overlap
               || (size.y - pitch.y - insert_rim_d)/2 > mark_inset + mark_radius,
               "Leave room for the registration and scale marks");
        assert(scale_tick_mm * scale_intervals + 2 * (mark_inset + mark_radius) < size.x,
               "Scale strip collides with the corner marks");
        difference() {
            translate([-size.x/2, -size.y/2, 0]) cube([size.x, size.y, plate_thickness]);
            for (i = [0 : len(pot_ids) - 1]) {
                x = (i % 2 - 0.5) * pitch.x;
                side = i < 2 ? 1 : -1;
                translate([x, side * pitch.y/2, 0]) insert_bore();
                translate([x, side * (pitch.y - insert_rim_d)/4, plate_thickness - engrave])
                    linear_extrude(engrave + eps)
                        text(pot_ids[i], size=id_size, halign="center", valign="center");
            }
            registration(size);
        }
    }
}

module probe_fit_inputs() {
    assert(pair(probe_shaft_xy) && pair(probe_shoulder_xy) && positive(cable_od)
           && positive(probe_reach_from_shoulder) && positive(probe_depth_below_rim),
           "Measure probe, shoulder and cable and set the installed depth");
    assert(probe_shoulder_xy.x > guide_xy().x
           && probe_shoulder_xy.y >= max(guide_xy().y, groove_w()) + 2 * probe_seat,
           "Probe shoulder must rest on both guide rails");
    assert(stop_height() >= cable_od + plate_thickness,
           "Chosen depth leaves too little collar below the cable exit");
    children();
}

// In assembly coordinates the pot rim is at z=0 and the shoulder meets z=stop_height().
module probe_cut(beam_length) {
    translate([-guide_xy().x/2, -guide_xy().y/2, -eps])
        cube([guide_xy().x, guide_xy().y, stop_height() + 2 * eps]);
    translate([0, -groove_w()/2, stop_height() - cable_od])
        cube([beam_length/2 + eps, groove_w(), cable_od + eps]);
}

module collar() {
    probe_fit_inputs() {
        assert(positive(reference_rim_id) && positive(reference_rim_od)
               && reference_rim_od > reference_rim_id && positive(clip_fastener_d),
               "Measure the reference pot rim and the clip fastener");
        assert(positive(wet_line_below_rim) && wet_line_below_rim > skirt_depth,
               "Keep the collar skirt and both exits above the marked wet line");
        d = reference_rim_od;
        skirt_d = reference_rim_id - reference_clearance;
        beam = max(probe_shoulder_xy.y, groove_w() + 2 * probe_seat) + 2 * skirt_wall;
        mount_y = d/2 + clip_fastener_d/2 + clip_wall/2;
        assert(skirt_d > 2 * skirt_wall && beam < reference_rim_id
               && probe_shoulder_xy.x < reference_rim_id, "Probe and collar must fit the pot");
        // Print with the shoulder face down. Check the short cable-channel bridge in the slicer.
        translate([0, 0, stop_height()]) rotate([180, 0, 0]) difference() {
            union() {
                difference() {
                    cylinder(d=d, h=stop_height());
                    translate([0, 0, -eps])
                        cylinder(d=skirt_d - 2 * skirt_wall, h=stop_height() + 2 * eps);
                }
                translate([0, mount_y, 0])
                    cylinder(r=clip_fastener_d/2 + clip_wall, h=stop_height());
                intersection() {
                    translate([-d/2, -beam/2, 0]) cube([d, beam, stop_height()]);
                    cylinder(d=d, h=stop_height());
                }
                translate([0, 0, -skirt_depth]) difference() {
                    cylinder(d=skirt_d, h=skirt_depth + eps);
                    translate([0, 0, -eps])
                        cylinder(d=skirt_d - 2 * skirt_wall, h=skirt_depth + 3 * eps);
                }
            }
            probe_cut(d);
            translate([0, mount_y, -eps]) cylinder(d=clip_fastener_d, h=stop_height() + 2 * eps);
        }
    }
}

module tube_clip() {
    assert(positive(tube_od) && positive(clip_slot) && clip_slot < tube_od
           && positive(clip_fastener_d), "Measure the tube and fastener and set the snap gap");
    bore = tube_od + clip_clearance;
    tube_r = bore/2 + clip_wall;
    ear_r = clip_fastener_d/2 + clip_wall;
    arm = tube_r + ear_r;
    difference() {
        hull() {
            cylinder(r=ear_r, h=clip_height);
            translate([0, arm, 0]) cylinder(r=tube_r, h=clip_height);
        }
        translate([0, 0, -eps]) cylinder(d=clip_fastener_d, h=clip_height + 2 * eps);
        translate([0, arm, -eps]) cylinder(d=bore, h=clip_height + 2 * eps);
        translate([0, arm - clip_slot/2, -eps])
            cube([tube_r + eps, clip_slot, clip_height + 2 * eps]);
    }
}

// Check full-diameter clearance with the same bore and thickness as the holder.
module coupon() {
    insert_fit_inputs() {
        difference() {
            cylinder(d=insert_rim_d + 2 * insert_seat, h=plate_thickness);
            insert_bore();
        }
    }
}

assert(engrave > 0 && engrave < plate_thickness, "The marks must leave a solid plate");
if (part == "coupon") coupon();
else if (part == "holder") holder();
else if (part == "collar") collar();
else if (part == "tube_clip") tube_clip();
else assert(false, "Choose coupon, holder, collar or tube_clip");
