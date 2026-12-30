// A post with a wide head. The head's underside needs supports, but only near its rim.
use <buildprint.scad>

post_d = 12;
post_h = 12;
head_d = 32;
head_h = 5;

cylinder(d = post_d, h = post_h + 0.01, $fn = 64);
translate([0, 0, post_h]) cylinder(d = head_d, h = head_h, $fn = 96);

// Pads that straddle the underside, where supports should go.
support_enforcer()
    for (i = [0 : 5]) rotate(i * 60)
        translate([head_d / 2 - 3, 0, post_h - 0.5]) cylinder(d = 4, h = 1, $fn = 24);
