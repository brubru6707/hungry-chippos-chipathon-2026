#!/usr/bin/env python3
"""
Remove the butted-tap (salicide) shorts from comparator/layout/strongarm.gds.

Background (Mitch Bailey, sscs-ose/sscs-chipathon-2026#18, 2026-11-27):
gf180mcu diffusion is salicided, so a well/substrate tap that butts a
source/drain is shorted to it through the silicide. DRC and LVS do not
model that. designs/scripts/check_butted_taps.py found six such shorts in
this block:

  * all five NMOS (M1, M8, M9, M10, M11) share one `nfet` cell whose p+
    substrate tap butts the right-hand diffusion. On every instance that
    diffusion is a signal (VOUT2 / net1 / net2 / net3 / VOUT1), so each of
    those nodes was tied to the substrate. (The tap's contacts were removed
    in July, but the p+ diffusion itself still sits in the p-substrate, so
    it IS the substrate with or without a contact.)
  * one of the six PMOS -- M6, the VOUT2 precharge device at
    (-29.05, 18.4) -- has its nwell tap butted against its VOUT2 diffusion
    instead of its VDD diffusion. The other five PMOS are placed with VDD
    on the tap side and are fine.

Fix:
  1. `nfet` cell: delete the tap's COMP and Pplus, and extend the Nplus
     0.17 um past the right diffusion (the Bulk-Tie PCell stopped the
     implant at the butting edge). The substrate stays tied by the
     dedicated VSS tap at (4.1, -19.2) and the chip-level taps. The tap's
     M1 pad is left in place: some top-level M1 routes overlap it, and
     without the diffusion underneath it is just a piece of that route.
  2. M6: re-place the same `pfet` cell mirrored about its gate axis. The
     source/gate/drain pads land exactly where they were (so every existing
     wire still connects), and the tap moves to the VDD end of the device,
     where its M1 pad lands on the existing VDD M1 strap.
  3. M11 (tail device, source = VSS): give it a substrate tap butted to
     its VSS source -- the one place in this block where a butted tap is
     legal -- with its own contacts and an M1 strap to the source pad. It
     uses a new cell `nfet_srctap` (the tap-less `nfet` plus a left-hand
     tap, i.e. the Bulk-Tie PCell geometry mirrored). Without it the two
     cross-coupled NMOS (M1, M9) are > 20 um from the nearest substrate
     tap once step 1 removes theirs (DF.14_LV); with it the worst case is
     18.5 um.

Idempotent. Run inside the container:
  python3 /foss/designs/comparator/debugging/fix_butted_taps.py
"""

import sys

import klayout.db as db

GDS = "/foss/designs/comparator/layout/strongarm.gds"
COMP, PPLUS, NPLUS = (22, 0), (31, 0), (32, 0)


def main():
    ly = db.Layout()
    ly.read(GDS)
    d = ly.dbu

    def um(v):
        return int(round(v / d))

    top = ly.cell("strongarm")
    nfet = ly.cell("nfet")
    pfet = ly.cell("pfet")
    assert top is not None and nfet is not None and pfet is not None
    changed = False

    # ---- 1. nfet: drop the butted p+ tap --------------------------------
    li_comp, li_pp, li_np = ly.layer(*COMP), ly.layer(*PPLUS), ly.layer(*NPLUS)
    tap_comp = db.Box(um(1.08), um(0.0), um(1.79), um(2.0))
    tap_pp = db.Box(um(1.08), um(-0.17), um(1.96), um(2.17))
    np_old = db.Box(um(-0.59), um(-0.24), um(1.08), um(2.24))
    np_new = db.Box(um(-0.59), um(-0.24), um(1.25), um(2.24))
    found = {"comp": None, "pp": None, "np": None}
    for s in nfet.shapes(li_comp).each():
        if s.bbox() == tap_comp:
            found["comp"] = s
    for s in nfet.shapes(li_pp).each():
        if s.bbox() == tap_pp:
            found["pp"] = s
    for s in nfet.shapes(li_np).each():
        if s.bbox() == np_old:
            found["np"] = s
    if all(found.values()):
        nfet.shapes(li_comp).erase(found["comp"])
        nfet.shapes(li_pp).erase(found["pp"])
        nfet.shapes(li_np).erase(found["np"])
        nfet.shapes(li_np).insert(np_new)
        changed = True
        print("nfet: removed butted p+ tap, Nplus extended to x=1.25")
    elif not any(found.values()):
        print("nfet: tap already removed")
    else:
        raise SystemExit("nfet cell is in an unexpected state: %r" % found)

    # ---- 2. M6: mirror about the gate axis ------------------------------
    old_t = db.Trans(db.Trans.M135, um(-28.84), um(19.09))
    # pad centres are at cell x = -0.23 and 0.89 -> gate axis x = 0.33
    new_t = old_t * db.Trans(db.Trans.M90, um(0.66), 0)
    hit = [i for i in top.each_inst() if i.cell_index == pfet.cell_index() and i.trans == old_t]
    done = [i for i in top.each_inst() if i.cell_index == pfet.cell_index() and i.trans == new_t]
    if hit:
        assert len(hit) == 1
        hit[0].trans = new_t
        changed = True
        print("M6 pfet: %s -> %s" % (old_t.to_s(), new_t.to_s()))
    elif done:
        print("M6 pfet: already mirrored")
    else:
        raise SystemExit("M6 pfet instance not found at %s" % old_t.to_s())

    # ---- 3. M11: substrate tap butted to the VSS source ------------------
    li_con, li_m1 = ly.layer(33, 0), ly.layer(34, 0)
    m11_t = db.Trans(db.Trans.R0, um(3.6), um(-16.14))
    srctap = ly.cell("nfet_srctap")
    if srctap is None:
        srctap = ly.create_cell("nfet_srctap")
        srctap.copy_shapes(nfet)
        # Nplus stops at the butting edge (x = -0.42) instead of running
        # 0.17 past the left diffusion
        for sh in [x for x in srctap.shapes(li_np).each()]:
            if sh.bbox() == np_new:
                srctap.shapes(li_np).erase(sh)
        srctap.shapes(li_np).insert(db.Box(um(-0.42), um(-0.24), um(1.25), um(2.24)))
        srctap.shapes(li_comp).insert(db.Box(um(-1.13), um(0.0), um(-0.42), um(2.0)))
        srctap.shapes(li_pp).insert(db.Box(um(-1.30), um(-0.17), um(-0.42), um(2.17)))
        for y in (0.38, 0.89, 1.40):   # same contact rows as the S/D columns
            srctap.shapes(li_con).insert(db.Box(um(-1.03), um(y), um(-0.81), um(y + 0.22)))
        # tap pad + strap onto the source pad (-0.40..-0.02), one M1 bar
        srctap.shapes(li_m1).insert(db.Box(um(-1.11), um(0.30), um(-0.30), um(1.70)))
        print("created cell nfet_srctap")
        changed = True
    hit = [i for i in top.each_inst() if i.cell_index == nfet.cell_index() and i.trans == m11_t]
    done = [i for i in top.each_inst() if i.cell_index == srctap.cell_index() and i.trans == m11_t]
    if hit:
        assert len(hit) == 1
        hit[0].cell_index = srctap.cell_index()
        changed = True
        print("M11 nfet: now nfet_srctap (tap butted to the VSS source)")
    elif done:
        print("M11 nfet: already nfet_srctap")
    else:
        raise SystemExit("M11 nfet instance not found at %s" % m11_t.to_s())

    if changed:
        ly.write(GDS)
        print("wrote", GDS)
    else:
        print("nothing to do")


if __name__ == "__main__":
    sys.exit(main())
