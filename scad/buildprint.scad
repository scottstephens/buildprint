// Tags for buildprint. Get this file with `buildprint --write-scad`, keep it next to your
// design, and load it with: use <buildprint.scad>
//
// They only do something special during a build, when buildprint sets $buildprint_material
// or $buildprint_support. Otherwise the design looks and exports as if they weren't there.

// What follows is made of the material that print.yaml calls `role`. `preview` is only a color
// for the preview. Inside another material(), the outer one counts.
module material(role, preview = undef) {
    if (!is_undef($buildprint_inside)) children();
    else if (!is_undef($buildprint_material)) {
        echo(BUILDPRINT_MATERIAL = role);
        if ($buildprint_material == role) { $buildprint_inside = true; children(); }
    }
    else if (is_undef(preview)) children();
    else color(preview) children();
}

// A real part of the model, which gets supports where it overhangs.
module supported() {
    if (is_undef($buildprint_support)) children();
    else color([0.125, 0.25, 0.375, 1]) children();
}

// A marker, never printed: overhangs inside this shape get supports. It has to overlap the
// surface, so let it straddle it by half a millimeter or so.
module support_enforcer() {
    if (is_undef($buildprint_support)) %children();
    else color([0.125, 0.25, 0.5, 1]) children();
}

// A marker, never printed: nothing inside this shape gets supports, tagged or not.
module support_blocker() {
    if (is_undef($buildprint_support)) %children();
    else color([0.125, 0.25, 0.625, 1]) children();
}
