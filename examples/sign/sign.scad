// A plate with inlaid text in a second material.
use <buildprint.scad>

module label() material("label", "white")
    translate([0, 0, 2]) linear_extrude(1) text("YARN", halign = "center", valign = "center");

material("body", "black") difference() {
    translate([-30, -10, 0]) cube([60, 20, 3]);
    label();
}
label();
